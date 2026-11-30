"""Native inventory, GPU, and console input used on macOS and Windows."""

from collections import defaultdict
from contextlib import contextmanager
import ctypes as C
import json
import math
import mmap
import os
import platform
import plistlib
import re
import struct
import sys
import time
from typing import NamedTuple, Optional
from uuid import UUID
from xml.parsers.expat import ExpatError

import psutil


def command_json(run, command, timeout=8):
    text, _ = run(command, timeout=timeout)
    try:
        return json.loads(text) if text else {}
    except ValueError:
        return {}


def powershell(run, script, timeout=8):
    return command_json(run, ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                              "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script], timeout)


def plist(run, command, default):
    text, _ = run(command)
    try:
        result = plistlib.loads(text.encode("utf-8")) if text else None
    except (ValueError, TypeError, OverflowError, ExpatError):
        return default
    return result if isinstance(result, type(default)) else default


def mac_sysctl(name):
    """Read a small sysctl value without launching a subprocess."""
    libc = C.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    query = libc.sysctlbyname
    query.argtypes = [C.c_char_p, C.c_void_p, C.POINTER(C.c_size_t), C.c_void_p, C.c_size_t]
    query.restype = C.c_int
    size = C.c_size_t()
    if query(name.encode(), None, C.byref(size), None, 0) or not 0 < size.value <= 4096:
        return None
    data = C.create_string_buffer(size.value)
    if query(name.encode(), data, C.byref(size), None, 0):
        return None
    raw = data.raw[:size.value]
    return raw.rstrip(b"\0").decode("utf-8", "replace") if name in {
        "hw.model", "machdep.cpu.brand_string"} else int.from_bytes(raw, sys.byteorder)


class MacRegistry:
    """Read the IOService registry directly; every CF object and Mach port is released."""

    def __init__(self):
        self.io = C.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
        self.cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self.keys = {}
        signatures = {
            "IOServiceMatching": (C.c_void_p, [C.c_char_p]),
            "IOServiceGetMatchingServices": (C.c_int, [C.c_uint, C.c_void_p, C.POINTER(C.c_uint)]),
            "IOIteratorNext": (C.c_uint, [C.c_uint]),
            "IOObjectRelease": (C.c_int, [C.c_uint]),
            "IORegistryEntryGetRegistryEntryID": (C.c_int, [C.c_uint, C.POINTER(C.c_uint64)]),
            "IORegistryEntryGetName": (C.c_int, [C.c_uint, C.c_void_p]),
            "IORegistryEntryFromPath": (C.c_uint, [C.c_uint, C.c_char_p]),
            "IORegistryEntryGetChildIterator": (C.c_int, [C.c_uint, C.c_char_p, C.POINTER(C.c_uint)]),
            "IORegistryEntryCreateCFProperty": (C.c_void_p, [C.c_uint, C.c_void_p, C.c_void_p, C.c_uint]),
        }
        for name, (result, args) in signatures.items():
            function = getattr(self.io, name)
            function.restype, function.argtypes = result, args
        signatures = {
            "CFStringCreateWithCString": (C.c_void_p, [C.c_void_p, C.c_char_p, C.c_uint32]),
            "CFPropertyListCreateData": (C.c_void_p, [C.c_void_p, C.c_void_p, C.c_long, C.c_ulong, C.c_void_p]),
            "CFDataGetLength": (C.c_long, [C.c_void_p]),
            "CFDataGetBytePtr": (C.c_void_p, [C.c_void_p]),
            "CFRelease": (None, [C.c_void_p]),
        }
        for name, (result, args) in signatures.items():
            function = getattr(self.cf, name)
            function.restype, function.argtypes = result, args

    def close(self):
        for key in self.keys.values():
            self.cf.CFRelease(key)
        self.keys.clear()

    def product_name(self):
        entry = self.io.IORegistryEntryFromPath(0, b"IODeviceTree:/product")
        if not entry:
            return None
        try:
            return mac_text(self.property(entry, "product-name"))
        finally:
            self.io.IOObjectRelease(entry)

    def property(self, entry, name):
        if name not in self.keys:
            key = self.cf.CFStringCreateWithCString(None, name.encode(), 0x08000100)
            if not key:
                return None
            self.keys[name] = key
        value = self.io.IORegistryEntryCreateCFProperty(entry, self.keys[name], None, 0)
        if not value:
            return None
        data = None
        try:
            data = self.cf.CFPropertyListCreateData(None, value, 200, 0, None)
            if data:
                raw = C.string_at(self.cf.CFDataGetBytePtr(data), self.cf.CFDataGetLength(data))
                return plistlib.loads(raw)
        except (ValueError, TypeError, OverflowError, ExpatError):
            return None
        finally:
            if data:
                self.cf.CFRelease(data)
            self.cf.CFRelease(value)

    @contextmanager
    def entries(self, iterator):
        """Release both the iterator and entries, including on exceptions."""
        entries = []
        try:
            while True:
                entry = self.io.IOIteratorNext(iterator)
                if not entry:
                    break
                entries.append(entry)
            yield entries
        finally:
            for entry in entries:
                self.io.IOObjectRelease(entry)
            self.io.IOObjectRelease(iterator)

    def snapshot(self, class_name="IOAccelerator", clients=True):
        iterator = C.c_uint()
        matching = self.io.IOServiceMatching(class_name.encode())
        if not matching:
            raise OSError("IOKit service matching is unavailable")
        if self.io.IOServiceGetMatchingServices(0, matching, C.byref(iterator)):
            raise OSError("IOKit services are unavailable")
        result = []
        with self.entries(iterator.value) as entries:
            for entry in entries:
                identity, name = C.c_uint64(), C.create_string_buffer(128)
                self.io.IORegistryEntryGetRegistryEntryID(entry, C.byref(identity))
                self.io.IORegistryEntryGetName(entry, name)
                row = {"IORegistryEntryID": identity.value, "IORegistryEntryName": name.value.decode("utf-8", "replace")}
                keys = ("model", "PerformanceStatistics") if class_name == "IOAccelerator" else ("model", "product-name")
                row.update((key, self.property(entry, key)) for key in keys)
                if clients:
                    children = C.c_uint()
                    if not self.io.IORegistryEntryGetChildIterator(entry, b"IOService", C.byref(children)):
                        with self.entries(children.value) as child_entries:
                            rows = []
                            for child in child_entries:
                                self.io.IORegistryEntryGetRegistryEntryID(child, C.byref(identity))
                                creator = self.property(child, "IOUserClientCreator")
                                if creator:
                                    rows.append({"IORegistryEntryID": identity.value, "IOUserClientCreator": creator,
                                                 "AppUsage": self.property(child, "AppUsage"),
                                                 "accumulatedGPUTime": self.property(child, "accumulatedGPUTime")})
                            row["IORegistryEntryChildren"] = rows
                result.append(row)
        return result


def mac_text(value):
    return value.rstrip(b"\0").decode("utf-8", "replace") if isinstance(value, bytes) else value


def mac_inventory(run):
    registry = None
    try:
        registry = MacRegistry()
        machine = next(iter(registry.snapshot("IOPlatformExpertDevice", clients=False)), {})
        chip, board = mac_sysctl("machdep.cpu.brand_string"), mac_sysctl("hw.model")
        displays = [{"bus": "Metal", "vendor": "Apple" if str(mac_text(g.get("model"))).startswith("Apple") else "",
                     "name": mac_text(g.get("model")) or g["IORegistryEntryName"]}
                    for g in registry.snapshot(clients=False)]
        identity = {"model": registry.product_name() or mac_text(machine.get("product-name")) or board or "Mac",
                    "board": board or "", "cpu_model": chip or platform.machine(),
                    "sockets": mac_sysctl("hw.packages") or 1}
    except (OSError, AttributeError):
        profiler = command_json(run, ["/usr/sbin/system_profiler", "-json", "SPHardwareDataType", "SPDisplaysDataType"])
        machine = next(iter(profiler.get("SPHardwareDataType", [])), {})
        displays = [{"bus": "Metal", "vendor": str(g.get("spdisplays_vendor", "")),
                     "name": g.get("sppci_model") or g.get("_name", "Graphics adapter")}
                    for g in profiler.get("SPDisplaysDataType", [])]
        identity = {"model": machine.get("machine_name", ""), "board": machine.get("machine_model", ""),
                    "cpu_model": machine.get("chip_type") or machine.get("cpu_type") or platform.machine(),
                    "sockets": machine.get("number_processors", "?")}
    finally:
        if registry is not None:
            registry.close()
    partitions = plist(run, ["/usr/sbin/diskutil", "list", "-plist", "physical"], {})
    disks = [{"device": "/dev/" + d["DeviceIdentifier"], "model": "", "kind": "Disk",
              "transport": "", "size_bytes": d.get("Size", 0)}
             for d in partitions.get("AllDisksAndPartitions", []) if "DeviceIdentifier" in d]
    return {"os": "macOS " + platform.mac_ver()[0], "manufacturer": "Apple",
            **identity, "disks": disks, "display_devices": displays}


def windows_inventory(run):
    queries = {
        "system": ("Win32_ComputerSystem", "Manufacturer,Model,NumberOfProcessors"),
        "cpus": ("Win32_Processor", "Name,MaxClockSpeed"),
        "disks": ("Win32_DiskDrive", "DeviceID,Model,MediaType,InterfaceType,Size"),
    }
    try:
        import _wmi  # CPython 3.12+; older source installs use PowerShell.
    except ImportError:
        fields = [f"{key} = @(Get-CimInstance {table} | Select-Object {columns})"
                  for key, (table, columns) in queries.items()]
        info = powershell(run, "@{" + ";".join(fields) + "} | ConvertTo-Json -Depth 3 -Compress")
    else:
        info = {}
        for key, (table, columns) in queries.items():
            try:
                result = _wmi.exec_query(f"SELECT {columns} FROM {table}")
            except OSError:
                continue
            info[key] = [dict(field.split("=", 1) for field in row.split("\0") if "=" in field)
                         for row in result.split("\0\0") if row]
    machine = next(iter(info.get("system", [])), {})
    cpu = next(iter(info.get("cpus", [])), {})
    return {"os": "Windows " + platform.release(), "manufacturer": machine.get("Manufacturer") or "",
            "model": machine.get("Model") or "", "cpu_model": cpu.get("Name") or platform.processor(),
            "sockets": reading(machine, "NumberOfProcessors") or "?", "cpu_max_mhz": reading(cpu, "MaxClockSpeed"),
            "disks": [{"device": d["DeviceID"], "model": d.get("Model") or "", "kind": d.get("MediaType") or "Disk",
                       "transport": d.get("InterfaceType") or "", "size_bytes": reading(d, "Size") or 0}
                      for d in info.get("disks", []) if d.get("DeviceID")],
            "display_devices": [{"bus": "WDDM", "vendor": gpu.vendor, "name": gpu.name}
                                for gpu in dxgi_adapters().values()]}


def valid_number(value):
    if isinstance(value, str) and value.isdecimal():
        value = int(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
        return value
    return None


def reading(values, *names):
    for name in names:
        value = valid_number(values.get(name))
        if value is not None:
            return value
    return None


def gpu_device(index, identity, name, backend, percent=None, total=None, used=None, **extra):
    return dict(index=index, uuid=identity, name=name, driver=backend, gpu_percent=percent,
                vram_total_bytes=total, vram_used_bytes=used, temperature_c=None, power_watts=None, **extra)


def gpu_process(device, pid, activity, allocation, kind, **extra):
    total = device["vram_total_bytes"]
    return dict(gpu_index=device["index"], pid=pid, type=kind, command="unknown",
                gpu_percent=activity, vram_bytes=allocation,
                vram_percent=100 * allocation / total if total and allocation is not None else None, **extra)


class MacGPU:
    backend = "IOKit"

    def __init__(self, run, displays, *, native=False, memory_total=None):
        self.run = run
        self.displays = displays
        self.previous = {}
        self.timestamp = None
        self.memory_total = memory_total
        self.registry = None
        if native:
            try:
                self.registry = MacRegistry()
            except (OSError, AttributeError):
                pass

    def close(self):
        if self.registry is not None:
            self.registry.close()
            self.registry = None

    def snapshot(self):
        # The IOService tree associates each client with its physical adapter.
        try:
            adapters = self.registry.snapshot() if self.registry is not None else None
        except OSError:
            self.close()
            adapters = None
        if adapters is None:
            adapters = plist(self.run, ["/usr/sbin/ioreg", "-a", "-l", "-r", "-d", "2", "-c", "IOAccelerator"], [])
        devices, processes, clients = [], [], {}
        stamp = time.monotonic_ns()
        interval = stamp - self.timestamp if self.timestamp is not None else 0
        for index, adapter in enumerate(adapters):
            if not isinstance(adapter, dict):
                continue
            identity = str(adapter.get("IORegistryEntryID", index))
            model = mac_text(adapter.get("model")) or (self.displays[index]["name"] if len(self.displays) == len(adapters)
                                                       else (adapter.get("IORegistryEntryName") or "Metal GPU"))
            stats = adapter.get("PerformanceStatistics") or {}
            if not isinstance(stats, dict):
                stats = {}
            used = reading(stats, "vramUsedBytes")
            free = reading(stats, "vramFreeBytes")
            # Alloc system memory is a reservation counter, often far larger than
            # resident GPU memory. Missing in-use data must remain unavailable.
            shared = reading(stats, "In use system memory") if used is None else None
            unified = model.startswith("Apple") and used is None
            device = gpu_device(index, identity, model, self.backend,
                                reading(stats, "Device Utilization %", "GPU Core Utilization"),
                                used + free if used is not None and free is not None else None,
                                used, shared_memory_bytes=shared, memory_kind="unified" if unified else "dedicated",
                                unified_memory_total_bytes=self.memory_total if unified else None)
            devices.append(device)
            activity = defaultdict(float)
            for entry in adapter.get("IORegistryEntryChildren", []):
                if not isinstance(entry, dict):
                    continue
                match = re.match(r"^pid\s+(\d+),", str(entry.get("IOUserClientCreator", "")))
                client = entry.get("IORegistryEntryID")
                if match is None or client is None:
                    continue
                usages = entry.get("AppUsage")
                if isinstance(usages, list):
                    times = [reading(item, "accumulatedGPUTime") for item in usages if isinstance(item, dict)]
                    elapsed = sum(x for x in times if x is not None) if any(x is not None for x in times) else None
                else:
                    elapsed = reading(entry, "accumulatedGPUTime")
                if elapsed is None:
                    continue
                pid = int(match[1])
                key = (identity, client, pid)
                clients[key] = elapsed
                previous = self.previous.get(key)
                if interval and previous is not None and elapsed >= previous:
                    activity[pid] += 100 * (elapsed - previous) / interval
            pids = {pid for gpu, _, pid in clients if gpu == identity}
            processes.extend(gpu_process(device, pid, activity.get(pid), None, "Metal") for pid in sorted(pids))
        self.previous, self.timestamp = clients, stamp
        if not devices:
            return [], [], ["IOKit GPU metrics are unavailable on this Mac."]
        notes = ["macOS does not expose per-process GPU memory here. Metal client activity depends on the driver and permissions."]
        if any(d["memory_kind"] == "unified" for d in devices):
            notes.append("Apple Silicon GPU memory is shared with the CPU. The total is physical RAM, not dedicated VRAM or a GPU allocation limit.")
        if not clients:
            notes.append("No measurable GPU clients exposed by IOKit.")
        return devices, processes, notes


class UnicodeString(C.Structure):
    _fields_ = [("length", C.c_uint16), ("capacity", C.c_uint16), ("buffer", C.c_void_p)]


def windows_swap():
    """Sum page-file size and usage directly from SystemPageFileInformation."""
    buffer = C.create_string_buffer(65536)
    size = C.c_uint32()
    if C.windll.ntdll.NtQuerySystemInformation(18, buffer, len(buffer), C.byref(size)) == 0:
        pages = used = offset = 0
        while offset + 16 <= size.value:
            step, capacity, occupied, _ = struct.unpack_from("<4I", buffer, offset)
            pages += capacity
            used += occupied
            if not step:
                break
            offset += step
        return {"total_bytes": pages * mmap.PAGESIZE, "used_bytes": used * mmap.PAGESIZE,
                "percent": round(100 * used / pages, 1) if pages else 0.0}
    swap = psutil.swap_memory()
    return {"total_bytes": swap.total, "used_bytes": swap.used, "percent": swap.percent}


class MemoryStatus(C.Structure):
    _fields_ = [("length", C.c_uint32), ("load", C.c_uint32),
                ("total", C.c_uint64), ("available", C.c_uint64), ("remaining_fields", C.c_uint64 * 5)]


def physical_memory():
    if os.name == "nt":
        status = MemoryStatus(C.sizeof(MemoryStatus))
        if C.windll.kernel32.GlobalMemoryStatusEx(C.byref(status)) and status.total:
            used = status.total - status.available
            return {"total_bytes": status.total, "used_bytes": used, "available_bytes": status.available,
                    "cached_bytes": 0, "percent": round(100 * used / status.total, 1)}
    vm = psutil.virtual_memory()
    return {"total_bytes": vm.total, "used_bytes": vm.total - vm.available, "available_bytes": vm.available,
            "cached_bytes": getattr(vm, "cached", 0), "percent": vm.percent}


class SystemProcessInfo(C.Structure):
    """Leading fields of SYSTEM_PROCESS_INFORMATION through WorkingSetSize."""

    _fields_ = [("next", C.c_uint32), ("threads", C.c_uint32), ("reserved", C.c_byte * 24),
                ("created", C.c_int64), ("user", C.c_int64), ("kernel", C.c_int64),
                ("image", UnicodeString), ("priority", C.c_int32), ("pid", C.c_size_t),
                ("parent", C.c_size_t), ("handles", C.c_uint32), ("session", C.c_uint32),
                ("key", C.c_size_t), ("peak_virtual", C.c_size_t), ("virtual", C.c_size_t),
                ("faults", C.c_uint32), ("peak_working_set", C.c_size_t), ("rss", C.c_size_t)]


def windows_process_times():
    """Read CPU ticks, names and working sets for every PID in one kernel query."""
    capacity = 4 * 1024 * 1024
    required = C.c_uint32()
    while capacity <= 256 * 1024 * 1024:
        buffer = C.create_string_buffer(capacity)
        status = C.windll.ntdll.NtQuerySystemInformation(5, buffer, capacity, C.byref(required))
        if status == 0:
            break
        if status & 0xffffffff != 0xc0000004:  # STATUS_INFO_LENGTH_MISMATCH
            raise OSError(f"SystemProcessInformation failed ({status:#x})")
        capacity = max(capacity * 2, required.value + 65536)
    else:
        raise OSError("SystemProcessInformation exceeded buffer limit")

    rows = {}
    offset = 0
    while offset + C.sizeof(SystemProcessInfo) <= required.value:
        info = SystemProcessInfo.from_buffer(buffer, offset)
        if info.pid:
            name = C.wstring_at(info.image.buffer, info.image.length // 2) if info.image.buffer else "unknown"
            rows[info.pid, info.created] = (name, info.user + info.kernel, info.rss)
        if not info.next:
            break
        offset += info.next
    return rows


class WtsProcess(C.Structure):
    _fields_ = [("session", C.c_uint32), ("pid", C.c_uint32), ("name", C.c_wchar_p), ("sid", C.c_void_p)]


def windows_owners():
    """Enumerate owners together and resolve each distinct account only once."""
    entries = C.POINTER(WtsProcess)()
    count = C.c_uint32()
    wts, security = C.windll.wtsapi32, C.windll.advapi32
    if not wts.WTSEnumerateProcessesW(None, 0, 1, C.byref(entries), C.byref(count)):
        return {}
    owners, accounts = {}, {}
    try:
        for entry in entries[:count.value]:
            if not entry.sid:
                continue
            sid = C.c_void_p(entry.sid)
            key = C.string_at(sid, security.GetLengthSid(sid))
            if key not in accounts:
                name, domain = C.create_unicode_buffer(256), C.create_unicode_buffer(256)
                n, d, kind = C.c_uint32(len(name)), C.c_uint32(len(domain)), C.c_uint32()
                if security.LookupAccountSidW(None, sid, name, C.byref(n), domain, C.byref(d), C.byref(kind)):
                    accounts[key] = (domain.value + "\\" if domain.value else "") + name.value
                else:
                    accounts[key] = None
            owners[entry.pid] = accounts[key]
    finally:
        wts.WTSFreeMemory(entries)
    return owners


def windows_executable(pid):
    api = C.windll.kernel32
    api.OpenProcess.restype = C.c_void_p
    handle = C.c_void_p(api.OpenProcess(0x1000, False, pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if handle:
        try:
            size = C.c_uint32(32768)
            name = C.create_unicode_buffer(size.value)
            if api.QueryFullProcessImageNameW(handle, 0, name, C.byref(size)):
                return name.value
        finally:
            api.CloseHandle(handle)
    return None


class WindowsProcesses:
    def __init__(self):
        self.previous = windows_process_times()
        self.timestamp = time.monotonic()

    def sample(self, logical_cpus, total_ram):
        owners = windows_owners()
        current = windows_process_times()
        stamp = time.monotonic()
        elapsed = stamp - self.timestamp
        rows = []
        for key, (name, ticks, rss) in current.items():
            pid, _ = key
            previous = self.previous.get(key)
            cpu = (ticks - previous[1]) / (100000 * elapsed) if previous and elapsed > 0 else None
            owner = owners.get(pid)
            if owner is None:
                try:
                    owner = psutil.Process(pid).username()
                except psutil.Error:
                    owner = "?"
            rows.append({"pid": pid, "name": name, "user": owner, "cpu_core_percent": cpu,
                         "cpu_percent": cpu / logical_cpus if cpu is not None else None,
                         "ram_bytes": rss, "ram_percent": 100 * rss / total_ram})
        self.previous, self.timestamp = current, stamp
        return rows


class Adapter(NamedTuple):
    name: str
    dedicated_bytes: Optional[int]
    vendor: str = ""


class AdapterLuid(C.Structure):
    _fields_ = [("low", C.c_uint32), ("high", C.c_int32)]


class AdapterDescription(C.Structure):
    _fields_ = [("name", C.c_wchar * 128), ("vendor", C.c_uint32), ("device", C.c_uint32),
                ("subsystem", C.c_uint32), ("revision", C.c_uint32),
                ("dedicated_video", C.c_size_t), ("dedicated_system", C.c_size_t),
                ("shared_system", C.c_size_t), ("luid", AdapterLuid), ("flags", C.c_uint32)]


class DisplayAdapterName(C.Structure):
    _fields_ = [("type", C.c_uint32), ("size", C.c_uint32), ("luid", AdapterLuid),
                ("id", C.c_uint32), ("path", C.c_wchar * 128)]


def virtual_display(luid):
    info = DisplayAdapterName(4, C.sizeof(DisplayAdapterName), luid)
    status = C.windll.user32.DisplayConfigGetDeviceInfo(C.byref(info))
    return status == 0 and info.path.upper().startswith(r"\\?\ROOT#DISPLAY#")


def dxgi_adapters():
    # IDXGIFactory1 and IDXGIAdapter1 use their documented COM vtable order.
    try:
        dxgi = C.WinDLL("dxgi")
    except OSError:
        return {}
    factory = C.c_void_p()
    iid = UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le
    if dxgi.CreateDXGIFactory1(C.byref(C.create_string_buffer(iid)), C.byref(factory)) != 0:
        return {}

    def method(pointer, index, result, *args):
        vtable = C.cast(pointer, C.POINTER(C.POINTER(C.c_void_p)))[0]
        return C.WINFUNCTYPE(result, C.c_void_p, *args)(vtable[index])

    adapters = {}
    try:
        enum = method(factory, 12, C.c_long, C.c_uint32, C.POINTER(C.c_void_p))
        for index in range(64):
            adapter = C.c_void_p()
            if enum(factory, index, C.byref(adapter)) != 0:
                break
            try:
                desc = AdapterDescription()
                describe = method(adapter, 10, C.c_long, C.POINTER(AdapterDescription))
                if describe(adapter, C.byref(desc)) == 0 and not desc.flags & 3 and not virtual_display(desc.luid):
                    key = (desc.luid.high & 0xffffffff, desc.luid.low)
                    vendors = {0x10de: "NVIDIA", 0x8086: "Intel", 0x1002: "AMD"}
                    adapters[key] = Adapter(desc.name, desc.dedicated_video or None,
                                            vendors.get(desc.vendor, f"0x{desc.vendor:04x}"))
            finally:
                method(adapter, 2, C.c_ulong)(adapter)
    finally:
        method(factory, 2, C.c_ulong)(factory)
    return adapters


_WINDOWS_INSTANCE = re.compile(r"^(?:pid_(\d+)_)?luid_0x([a-f0-9]+)_0x([a-f0-9]+)_phys_(\d+)(?:_eng_(\d+)_engtype_(.+))?$", re.I)


def windows_gpu_sample(adapters, counters):
    def items(group, *keys):
        for row in counters.get(group, []):
            match = _WINDOWS_INSTANCE.fullmatch(row.get("Name") or "")
            if match:
                pid, high, low, physical, engine, kind = match.groups()
                physical_key = (int(high, 16), int(low, 16), int(physical))
                if physical_key[:2] not in adapters:
                    continue
                yield physical_key, int(pid) if pid else None, engine, kind, [reading(row, key) for key in keys]

    adapter_memory = {key: values for key, _, _, _, values in items("adapters", "DedicatedUsage", "SharedUsage")}
    process_memory = {(key, pid): values for key, pid, _, _, values in items("processes", "DedicatedUsage", "SharedUsage")
                      if pid is not None}
    engine_totals = defaultdict(lambda: defaultdict(float))
    activity = {}
    for key, pid, engine, kind, (utilization,) in items("engines", "UtilizationPercentage"):
        if utilization is None or pid is None or engine is None:
            continue
        engine_totals[key][engine] += utilization
        utilization = min(utilization, 100)
        if (key, pid) not in activity or utilization > activity[key, pid][0]:
            activity[key, pid] = (utilization, kind)
    keys = (set(adapter_memory) | set(engine_totals) | {key for key, _ in process_memory})
    keys.update((*luid, 0) for luid in adapters if not any(key[:2] == luid for key in keys))
    devices, processes = {}, []
    for index, key in enumerate(sorted(keys)):
        adapter = adapters[key[:2]]
        dedicated, shared = adapter_memory.get(key, (None, None))
        engines = engine_totals.get(key)
        load = min(max(engines.values()), 100) if engines else None
        identity = f"luid_{key[0]:08x}_{key[1]:08x}_phys_{key[2]}"
        devices[key] = gpu_device(index, identity, adapter.name, "WDDM", load, adapter.dedicated_bytes,
                                  dedicated, shared_memory_bytes=shared)
    for key, pid in sorted(set(process_memory) | set(activity)):
        dedicated, shared = process_memory.get((key, pid), (None, None))
        load, kind = activity.get((key, pid), (None, "WDDM"))
        if pid and (dedicated or shared or load):
            processes.append(gpu_process(devices[key], pid, load, dedicated, kind, shared_memory_bytes=shared))
    notes = [] if adapter_memory or engine_totals else ["Windows GPU performance counters are unavailable."]
    return list(devices.values()), processes, notes


def gpu_instances(data):
    """Decode one PERF_MULTIPLE_INSTANCES result with 64-bit counter values."""
    if len(data) < 72:
        return 0, {}
    total, count, _, timestamp = struct.unpack_from("<IIqq", data)
    status, kind, block_size, _, instance_size, instances = struct.unpack_from("<6I", data, 48)
    if (count != 1 or status or kind != 4 or total != len(data)
            or block_size != total - 48 or instance_size != block_size - 16):
        return 0, {}
    values = {}
    offset = 72
    for _ in range(instances):
        if offset + 8 > total:
            return 0, {}
        header, _ = struct.unpack_from("<II", data, offset)
        value_at = offset + header
        if header < 10 or header % 2 or value_at + 16 > total:
            return 0, {}
        name = data[offset + 8:value_at].decode("utf-16le", errors="replace").partition("\0")[0]
        width, length, value = struct.unpack_from("<IIQ", data, value_at)
        if width != 8 or length < 16 or value_at + length > total:
            return 0, {}
        values[name] = value
        offset = value_at + length
    return timestamp, values


class WindowsGPUCounters:
    """Query the Windows GPU provider directly, without loading the PDH catalog."""

    def __init__(self):
        self.api = C.windll.advapi32
        self.handles = {}
        self.buffer = C.create_string_buffer(256 * 1024)
        # Windows GPU Performance Counters provider counterset GUIDs and IDs.
        engine = "978c167d-4764-4d9c-9824-14747351dc81"
        adapter = "be2139c7-ab81-424d-b107-d87f7c9322ac"
        process = "f802502b-77b4-4713-81b3-3be05759da5d"
        for group, field, guid, counter in (
            ("engines", "UtilizationPercentage", engine, 2),
            ("adapters", "DedicatedUsage", adapter, 2), ("adapters", "SharedUsage", adapter, 3),
            ("processes", "DedicatedUsage", process, 4), ("processes", "SharedUsage", process, 5),
        ):
            query = C.c_void_p()
            if self.api.PerfOpenQueryHandle(None, C.byref(query)):
                continue
            # PERF_COUNTER_IDENTIFIER followed by a padded UTF-16 wildcard.
            request = bytearray(struct.pack("<16s6I8s", UUID(guid).bytes_le, 0, 48, counter, 0xffffffff, 0, 0, b"*"))
            identifier = (C.c_char * len(request)).from_buffer(request)
            if self.api.PerfAddCounters(query, identifier, len(request)) or struct.unpack_from("<I", request, 16)[0]:
                self.api.PerfCloseQueryHandle(query)
            else:
                self.handles[group, field] = query
        self.previous = self.read(self.handles.get(("engines", "UtilizationPercentage")))

    def read(self, handle):
        if handle:
            size = C.c_uint32()
            while True:
                status = self.api.PerfQueryCounterData(handle, self.buffer, len(self.buffer), C.byref(size))
                if status == 0 and size.value <= len(self.buffer):
                    return gpu_instances(self.buffer[:size.value])
                if status != 8 or not len(self.buffer) < size.value <= 64 * 1024 * 1024:
                    break
                self.buffer = C.create_string_buffer(size.value + 4096)
        return 0, {}

    def sample(self):
        groups = defaultdict(dict)
        for (group, field), handle in self.handles.items():
            timestamp, values = self.read(handle)
            if group == "engines":
                then, previous = self.previous
                self.previous = timestamp, values
                elapsed = timestamp - then
                values = {name: 100 * (ticks - previous[name]) / elapsed for name, ticks in values.items()
                          if elapsed > 0 and name in previous and ticks >= previous[name]}
            for name, value in values.items():
                groups[group].setdefault(name, {"Name": name})[field] = value
        return {group: rows.values() for group, rows in groups.items()}

    def close(self):
        for handle in self.handles.values():
            self.api.PerfCloseQueryHandle(handle)
        self.handles.clear()


class WindowsGPU:
    backend = "WDDM"

    def __init__(self, nvidia_reader, sensors=True):
        self.counters = WindowsGPUCounters()
        self.adapters = dxgi_adapters()
        self.nvidia = nvidia_reader() if sensors or not self.adapters else None

    def snapshot(self):
        devices, processes, notes = windows_gpu_sample(self.adapters, self.counters.sample())
        if self.nvidia and self.nvidia.native:
            native_devices, native_processes, native_notes = self.nvidia.snapshot(include_processes=not devices)
            if not devices:
                self.backend = self.nvidia.backend
                return native_devices, native_processes, native_notes
            # WDDM owns process accounting. Supplement readings only when an
            # adapter name identifies the same single card in both APIs.
            for device in devices:
                matches = [gpu for gpu in native_devices if gpu["name"].casefold() == device["name"].casefold()]
                if len(matches) == 1 and sum(gpu["name"] == device["name"] for gpu in devices) == 1:
                    for key in ("temperature_c", "power_watts"):
                        device[key] = matches[0][key]
        self.backend = "WDDM"
        return devices, processes, notes

    def close(self):
        self.counters.close()
        if self.nvidia:
            self.nvidia.close()


class KeyEvent(C.Structure):
    _fields_ = [("down", C.c_int32), ("repeat", C.c_uint16), ("virtual", C.c_uint16),
                ("scan", C.c_uint16), ("character", C.c_uint16), ("modifiers", C.c_uint32)]


class InputRecord(C.Structure):
    _fields_ = [("type", C.c_uint16), ("event", KeyEvent)]


def windows_key(event):
    names = {0x09: "tab", 0x23: "end", 0x24: "home", 0x25: "left", 0x27: "right"}
    key = names.get(event.virtual)
    if key in ("left", "right") and event.modifiers & 0x10:
        return "page_" + key
    if key is not None:
        return key
    return chr(event.character).lower() if 32 <= event.character < 127 else None


class WindowsKeys:
    def __enter__(self):
        import msvcrt

        self.api = C.WinDLL("kernel32", use_last_error=True)
        self.get_count = self.api.GetNumberOfConsoleInputEvents
        self.get_mode = self.api.GetConsoleMode
        self.set_mode = self.api.SetConsoleMode
        self.read = self.api.ReadConsoleInputW
        self.handle = C.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
        self.mode = C.c_uint32()
        if not self.get_mode(self.handle, C.byref(self.mode)):
            raise C.WinError(C.get_last_error())
        # Keep processed input (Ctrl+C) and disable echo, line input, and VT input.
        if not self.set_mode(self.handle, self.mode.value & ~(0x2 | 0x4 | 0x200)):
            raise C.WinError(C.get_last_error())
        return self

    def __exit__(self, *exc):
        self.set_mode(self.handle, self.mode.value)

    def poll(self, timeout):
        deadline = time.monotonic() + timeout
        count = C.c_uint32()
        while self.get_count(self.handle, C.byref(count)):
            if count.value:
                records = (InputRecord * min(count.value, 64))()
                if not self.read(self.handle, records, len(records), C.byref(count)):
                    break
                return [key for record in records[:count.value] if record.type == 1 and record.event.down
                        if (key := windows_key(record.event)) is not None
                        for _ in range(min(record.event.repeat, 64))]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.01, remaining))
        return []
