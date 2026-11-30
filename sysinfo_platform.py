"""Native inventory, GPU, and console input used on macOS and Windows."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import ctypes as C
import json
import math
import os
import platform
import plistlib
import re
import sys
import time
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


def mac_inventory(run):
    profiler = command_json(run, ["/usr/sbin/system_profiler", "-json", "SPHardwareDataType", "SPDisplaysDataType"])
    machine = next(iter(profiler.get("SPHardwareDataType", [])), {})
    displays = [{"bus": "Metal", "vendor": str(g.get("spdisplays_vendor", "")),
                 "name": g.get("sppci_model") or g.get("_name", "Graphics adapter")}
                for g in profiler.get("SPDisplaysDataType", [])]
    partitions = plist(run, ["/usr/sbin/diskutil", "list", "-plist", "physical"], {})
    disks = [{"device": "/dev/" + d["DeviceIdentifier"], "model": "", "kind": "Disk",
              "transport": "", "size_bytes": d.get("Size", 0)}
             for d in partitions.get("AllDisksAndPartitions", []) if "DeviceIdentifier" in d]
    return {"os": "macOS " + platform.mac_ver()[0], "manufacturer": "Apple",
            "model": machine.get("machine_name", ""), "board": machine.get("machine_model", ""),
            "cpu_model": machine.get("chip_type") or machine.get("cpu_type") or platform.machine(),
            "sockets": machine.get("number_processors", "?"), "disks": disks, "display_devices": displays}


def windows_inventory(run):
    info = powershell(run, """
        @{
            system = @(Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer,Model,NumberOfProcessors)
            cpus = @(Get-CimInstance Win32_Processor | Select-Object Name,MaxClockSpeed)
            disks = @(Get-CimInstance Win32_DiskDrive | Select-Object DeviceID,Model,MediaType,InterfaceType,Size)
            displays = @(Get-CimInstance Win32_VideoController | Select-Object Name,AdapterCompatibility)
        } | ConvertTo-Json -Depth 3 -Compress
    """)
    machine = next(iter(info.get("system", [])), {})
    cpu = next(iter(info.get("cpus", [])), {})
    return {"os": "Windows " + platform.release(), "manufacturer": machine.get("Manufacturer") or "",
            "model": machine.get("Model") or "", "cpu_model": cpu.get("Name") or platform.processor(),
            "sockets": machine.get("NumberOfProcessors") or "?", "cpu_max_mhz": cpu.get("MaxClockSpeed"),
            "disks": [{"device": d["DeviceID"], "model": d.get("Model") or "", "kind": d.get("MediaType") or "Disk",
                       "transport": d.get("InterfaceType") or "", "size_bytes": d.get("Size") or 0}
                      for d in info.get("disks", []) if d.get("DeviceID")],
            "display_devices": [{"bus": "WDDM", "vendor": d.get("AdapterCompatibility") or "",
                                 "name": d.get("Name") or "Graphics adapter"} for d in info.get("displays", [])]}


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

    def __init__(self, run, displays):
        self.run = run
        self.displays = displays
        self.previous = {}
        self.timestamp = None

    def close(self):
        pass

    def snapshot(self):
        # The IOService tree associates each client with its physical adapter.
        adapters = plist(self.run, ["/usr/sbin/ioreg", "-a", "-l", "-r", "-d", "2", "-c", "IOAccelerator"], [])
        devices, processes, clients = [], [], {}
        stamp = time.monotonic_ns()
        interval = stamp - self.timestamp if self.timestamp is not None else 0
        for index, adapter in enumerate(adapters):
            identity = str(adapter.get("IORegistryEntryID", index))
            model = self.displays[index]["name"] if len(self.displays) == len(adapters) else (adapter.get("IORegistryEntryName") or "Metal GPU")
            stats = adapter.get("PerformanceStatistics") or {}
            used = reading(stats, "vramUsedBytes")
            free = reading(stats, "vramFreeBytes")
            shared = reading(stats, "Alloc system memory", "In use system memory") if used is None else None
            device = gpu_device(index, identity, model, self.backend,
                                reading(stats, "Device Utilization %", "GPU Core Utilization"),
                                used + free if used is not None and free is not None else None,
                                used, shared_memory_bytes=shared)
            devices.append(device)
            activity = defaultdict(float)
            for entry in adapter.get("IORegistryEntryChildren", []):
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
        if not clients:
            notes.append("No measurable GPU clients exposed by IOKit.")
        return devices, processes, notes


class AdapterLuid(C.Structure):
    _fields_ = [("low", C.c_uint32), ("high", C.c_int32)]


class AdapterDescription(C.Structure):
    _fields_ = [("name", C.c_wchar * 128), ("vendor", C.c_uint32), ("device", C.c_uint32),
                ("subsystem", C.c_uint32), ("revision", C.c_uint32),
                ("dedicated_video", C.c_size_t), ("dedicated_system", C.c_size_t),
                ("shared_system", C.c_size_t), ("luid", AdapterLuid), ("flags", C.c_uint32)]


def dxgi_adapters():
    # IDXGIFactory1 and IDXGIAdapter1 use their documented COM vtable order.
    dxgi = C.WinDLL("dxgi")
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
                if describe(adapter, C.byref(desc)) == 0 and not desc.flags & 2:
                    key = (desc.luid.high & 0xffffffff, desc.luid.low)
                    adapters[key] = (desc.name, desc.dedicated_video or None)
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
        name, total = adapters.get(key[:2], ("WDDM GPU", None))
        dedicated, shared = adapter_memory.get(key, (None, None))
        engines = engine_totals.get(key)
        load = min(max(engines.values()), 100) if engines else None
        identity = f"luid_{key[0]:08x}_{key[1]:08x}_phys_{key[2]}"
        devices[key] = gpu_device(index, identity, name, "WDDM", load, total, dedicated, shared_memory_bytes=shared)
    for key, pid in sorted(set(process_memory) | set(activity)):
        dedicated, shared = process_memory.get((key, pid), (None, None))
        load, kind = activity.get((key, pid), (None, "WDDM"))
        if pid and (dedicated or shared or load):
            processes.append(gpu_process(devices[key], pid, load, dedicated, kind, shared_memory_bytes=shared))
    notes = [] if adapter_memory or engine_totals else ["Windows GPU performance counters are unavailable."]
    return list(devices.values()), processes, notes


class WindowsGPU:
    backend = "WDDM"

    def __init__(self, run, nvidia):
        self.run = run
        self.nvidia = nvidia
        try:
            self.adapters = dxgi_adapters()
        except OSError:
            self.adapters = {}
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sysinfo-wddm")
        self.previous = None
        self.next = self.worker.submit(self.collect)

    def collect(self):
        return powershell(self.run, """
            $ErrorActionPreference = 'SilentlyContinue'
            @{
              engines = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine |
                Select-Object Name,UtilizationPercentage)
              adapters = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory |
                Select-Object Name,DedicatedUsage,SharedUsage)
              processes = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory |
                Select-Object Name,DedicatedUsage,SharedUsage)
            } | ConvertTo-Json -Depth 3 -Compress
        """, timeout=5)

    def snapshot(self):
        if self.next is None:
            self.next = self.worker.submit(self.collect)
        if self.previous is None or self.next.done():
            self.previous = self.next.result()
            self.next = None
        devices, processes, notes = windows_gpu_sample(self.adapters, self.previous)
        if self.nvidia.native:
            native_devices, native_processes, native_notes = self.nvidia.snapshot()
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
        self.worker.shutdown(wait=False, cancel_futures=True)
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
