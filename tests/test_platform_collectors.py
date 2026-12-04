"""Check collector decoding and platform-specific keyboard controls."""

import ctypes as C
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
from types import SimpleNamespace
from unittest import TestCase, main, skipUnless
from unittest.mock import Mock, call, patch

from test_process_view import app, arguments, fixture, render
from sysinfo_platform import (Adapter, AdapterLuid, DisplayAdapterName, KeyEvent, MacGPU, MacRegistry, WindowsProcesses,
                              gpu_instances, virtual_display, windows_gpu_sample, windows_key)


class StorageTests(TestCase):
    def test_linux_includes_mergerfs_alongside_block_filesystems(self):
        disk = SimpleNamespace(device="/dev/nvme1n1p1", mountpoint="/srv/disks/one", fstype="ext4")
        pool = SimpleNamespace(device="storage-pool", mountpoint="/srv/storage", fstype="fuse.mergerfs")
        portal = SimpleNamespace(device="portal", mountpoint="/run/user/1000/doc", fstype="fuse.portal")
        usage = SimpleNamespace(total=28 * 1024 ** 4, used=1024 ** 3, free=27 * 1024 ** 4, percent=0.1)
        with patch.object(app.sys, "platform", "linux"), \
                patch.object(app.psutil, "disk_partitions", side_effect=[[disk], [disk, pool, portal, pool]]) as partitions, \
                patch.object(app.psutil, "disk_usage", return_value=usage) as disk_usage, \
                patch.object(app.os, "getxattr", create=True,
                             side_effect=[b"none", b"/srv/disks/one=RW,1024:/srv/other/subdir=RO:/srv/name=with=NC"]) as xattr:
            filesystems = app.mounted_filesystems()

        self.assertEqual(xattr.call_args_list, [
            call("/srv/storage/.mergerfs", "user.mergerfs.statfs_ignore"),
            call("/srv/storage/.mergerfs", "user.mergerfs.branches"),
        ])
        self.assertEqual(filesystems[1]["backing_mounts"], ["/srv/disks/one", "/srv/other/subdir", "/srv/name=with"])

        self.assertEqual(partitions.call_args_list, [call(), call(all=True)])
        self.assertEqual(disk_usage.call_args_list, [call(disk.mountpoint), call(pool.mountpoint)])
        self.assertEqual([(row["mount"], row["type"]) for row in filesystems],
                         [(disk.mountpoint, disk.fstype), (pool.mountpoint, pool.fstype)])
        self.assertEqual(filesystems[1]["total_bytes"], usage.total)

    def test_storage_views_nest_only_complete_mergerfs_backing_mounts(self):
        data = fixture()
        base = data["filesystems"][0]
        data["filesystems"].extend([
            {**base, "mount": "/srv/disks/one", "percent": 80},
            {**base, "mount": "/srv/disks/two"},
            {**base, "mount": "/srv/other"},
            {**base, "mount": "/srv/storage", "device": "pool", "type": "fuse.mergerfs",
             "backing_mounts": ["/srv/disks/one", "/srv/disks/two", "/srv/other/subdir"]},
        ])
        args = arguments(sections=["storage"], full=True)
        tables = app.storage_tables(data, args)
        _, output = render(app.Group(*tables), width=130)
        self.assertEqual(tables[-1].row_count, 3)
        self.assertIn("/srv/storage", output)
        self.assertIn("/srv/other", output)
        self.assertNotIn("/srv/other/subdir", output)
        member_lines = [line for line in output.splitlines() if "/srv/disks/" in line]
        self.assertEqual(len(member_lines), 2)
        self.assertIn("  ├─ /srv/disks/one", member_lines[0])
        self.assertIn("  └─ /srv/disks/two", member_lines[1])
        for line in member_lines:
            self.assertFalse(any(cell.strip() for cell in line.split("│")[2:-1]))

        plain = arguments(sections=["storage"], full=True, plain=True)
        _, plain_output = render(app.Group(*app.storage_tables(data, plain)), width=130)
        self.assertIn("  +- /srv/disks/one", plain_output)
        self.assertIn("  '- /srv/disks/two", plain_output)

        keys = {metric["key"] for metric in app.graph_metrics(data, args)}
        self.assertIn(("storage", "/srv/storage"), keys)
        self.assertNotIn(("storage", "/srv/disks/one"), keys)
        self.assertEqual(len(data["filesystems"]), 5)

    def test_mergerfs_mounts_remain_visible_when_capacity_coverage_is_unknown(self):
        with patch.object(app.os, "getxattr", side_effect=OSError, create=True):
            self.assertEqual(app.mergerfs_branches("/srv/storage"), [])
        with patch.object(app.os, "getxattr", return_value=b"ro", create=True):
            self.assertEqual(app.mergerfs_branches("/srv/storage"), [])
        data = {"filesystems": [
            {"mount": "/srv/storage", "type": "fuse.mergerfs"},
            {"mount": "/srv/disks/one", "type": "ext4"},
        ]}
        self.assertEqual(app.displayed_filesystems(data), data["filesystems"])


class WindowsTests(TestCase):
    def test_perflib_instance_bounds_and_64_bit_reading(self):
        name = "adapter".encode("utf-16le") + b"\0\0"
        instance = struct.pack("<II", 8 + len(name), 1) + name + struct.pack("<IIQ", 8, 16, 9 << 30)
        size = 72 + len(instance)
        data = struct.pack("<IIqqq16x", size, 1, 0, 123, 1000)
        data += struct.pack("<6I", 0, 4, size - 48, 0, size - 64, 1) + instance
        self.assertEqual(gpu_instances(data), (123, {"adapter": 9 << 30}))
        self.assertEqual(gpu_instances(data[:-1]), (0, {}))
        self.assertEqual(gpu_instances(data[:72] + b"\xff" * 4 + data[76:]), (0, {}))

    def test_wddm_merges_engines_memory_and_adapters(self):
        prefix = "luid_0x00000000_0x0000192A_phys_0"
        engine = lambda pid, idx, kind, value: {
            "Name": f"pid_{pid}_{prefix}_eng_{idx}_engtype_{kind}", "UtilizationPercentage": value}
        counters = {
            "engines": [engine(5, 0, "3D", 40), engine(6, 0, "3D", 20),
                        engine(5, 1, "Compute", 45), engine(7, 0, "3D", None)],
            "adapters": [{"Name": prefix, "DedicatedUsage": "2048", "SharedUsage": 1536}],
            "processes": [{"Name": "pid_5_" + prefix, "DedicatedUsage": 512, "SharedUsage": 256},
                          {"Name": "pid_8_" + prefix, "DedicatedUsage": 0, "SharedUsage": 768}],
        }
        devices, processes, notes = windows_gpu_sample({(0, 0x192a): Adapter("Test GPU", 4096)}, counters)
        self.assertFalse(notes)
        self.assertEqual(devices[0]["gpu_percent"], 60)
        self.assertEqual(devices[0]["vram_used_bytes"], 2048)
        self.assertEqual(devices[0]["shared_memory_bytes"], 1536)
        by_pid = {p["pid"]: p for p in processes}
        self.assertEqual((by_pid[5]["gpu_percent"], by_pid[5]["type"], by_pid[5]["vram_percent"]), (45, "Compute", 12.5))
        self.assertIsNone(by_pid[8]["gpu_percent"])
        self.assertEqual(by_pid[8]["shared_memory_bytes"], 768)

        for process in processes:
            process.update(user="tester", cpu_percent=0.0, ram_bytes=0, ram_percent=0.0)
        data = {**fixture(), "gpus": devices, "gpu_processes": processes, "gpu_backend": "WDDM"}
        _, text = render(app.view(data, arguments(sections=["gpu", "users"], full=True), app.Console(width=140)), width=140)
        self.assertIn("Shared GPU RAM", text)
        self.assertIn("GPU sum%", text)
        self.assertIn("busiest engine", text)

    def test_unavailable_counters_are_not_zero(self):
        devices, processes, notes = windows_gpu_sample({(0, 1): Adapter("Integrated graphics", None)}, {})
        self.assertIsNone(devices[0]["gpu_percent"])
        self.assertIsNone(devices[0]["vram_used_bytes"])
        self.assertEqual(processes, [])
        self.assertTrue(notes)

    def test_virtual_monitor_identity_uses_device_path(self):
        paths = {1: r"\\?\PCI#VEN_10DE#physical", 2: r"\\?\ROOT#DISPLAY#0001"}

        def describe(pointer):
            request = C.cast(pointer, C.POINTER(DisplayAdapterName)).contents
            request.path = paths[request.luid.low]
            return 0

        api = SimpleNamespace(user32=SimpleNamespace(DisplayConfigGetDeviceInfo=describe))
        with patch.object(C, "windll", api, create=True):
            self.assertFalse(virtual_display(AdapterLuid(1, 0)))
            self.assertTrue(virtual_display(AdapterLuid(2, 0)))

    def test_stale_counters_and_identical_physical_cards(self):
        adapters = {(0, i): Adapter("Same model", 4096) for i in (1, 2)}
        counters = {"adapters": [{"Name": "luid_0x0_0x3_phys_0", "DedicatedUsage": 4096}],
                    "processes": [{"Name": "pid_7_luid_0x0_0x3_phys_0", "SharedUsage": 128}]}
        devices, processes, _ = windows_gpu_sample(adapters, counters)
        self.assertEqual([gpu["name"] for gpu in devices], ["Same model", "Same model"])
        self.assertNotEqual(devices[0]["uuid"], devices[1]["uuid"])
        self.assertFalse(processes)

    def test_windows_cpu_rates_respect_process_lifetime(self):
        initial = {(7, 100): ("first", 0, 100), (8, 200): ("old", 100, 500)}
        current = {(7, 100): ("first", 5000000, 200), (8, 300): ("new", 0, 600)}
        with patch("sysinfo_platform.windows_process_times", side_effect=[initial, current]), \
             patch("sysinfo_platform.time.monotonic", side_effect=[10, 11]), \
             patch("sysinfo_platform.windows_owners", return_value={7: "tester", 8: "tester"}):
            first, new = WindowsProcesses().sample(2, 1000)
        self.assertEqual((first["cpu_core_percent"], first["cpu_percent"], first["ram_percent"]), (50, 25, 20))
        self.assertIsNone(new["cpu_percent"])

    def test_windows_keyboard_keys(self):
        self.assertEqual(windows_key(KeyEvent(1, 1, 0x25, 0, 0, 0x10)), "page_left")
        self.assertEqual(windows_key(KeyEvent(1, 1, 0x27, 0, 0, 0)), "right")
        self.assertEqual(windows_key(KeyEvent(1, 1, 0x23, 0, 0, 0)), "end")
        self.assertEqual(windows_key(KeyEvent(1, 1, 0, 0, ord("Q"), 0)), "q")


    @skipUnless(os.name == "nt", "Windows console required")
    def test_native_windows_console_input_and_restore(self):
        script = '''
import ctypes as C
import msvcrt
import sys

from sysinfo_platform import InputRecord, KeyEvent, WindowsKeys

api = C.WinDLL("kernel32", use_last_error=True)
handle = C.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
original = C.c_uint32()
assert api.GetConsoleMode(handle, C.byref(original))
with WindowsKeys() as keys:
    assert api.FlushConsoleInputBuffer(handle)
    records = (InputRecord * 2)(
        InputRecord(1, KeyEvent(1, 1, 0x25, 0, 0, 0x10)),
        InputRecord(1, KeyEvent(1, 1, 0x51, 0, ord("q"), 0)),
    )
    written = C.c_uint32()
    assert api.WriteConsoleInputW(handle, records, len(records), C.byref(written))
    assert written.value == len(records)
    assert keys.poll(0.5) == ["page_left", "q"]
restored = C.c_uint32()
assert api.GetConsoleMode(handle, C.byref(restored))
assert restored.value == original.value
'''
        startup = subprocess.STARTUPINFO()
        startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        child = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
                               creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=startup, timeout=10)
        self.assertEqual(child.returncode, 0)


class MacTests(TestCase):
    @skipUnless(os.name != "nt", "macOS sampler initialization")
    def test_users_snapshot_keeps_gpu_collection(self):
        for sections, expected in ((["users"], True), (["gpu"], True), (["cpu"], False)):
            with self.subTest(sections=sections):
                reader = Mock()
                psutil = Mock()
                psutil.process_iter.return_value = []
                with patch.object(app.sys, "platform", "darwin"), patch.object(app, "psutil", psutil), \
                     patch.object(app, "MacGPU", return_value=reader):
                    sampler = app.Sampler({"display_devices": []}, short_sections=sections)
                self.assertEqual(sampler.collect_gpu, expected)
                self.assertEqual(reader.snapshot.call_count, int(expected))

    @skipUnless(os.name != "nt", "macOS snapshot defaults")
    def test_macos_snapshot_sampling_and_complete_json(self):
        for flags, expected_interval, expected_sections in ((["gpu"], 0.2, ["gpu"]),
                                                          (["gpu", "-i", "1.5"], 1.5, ["gpu"]),
                                                          (["gpu", "--json"], 0.2, None)):
            with self.subTest(flags=flags):
                sampler = Mock()
                sampler.sample.return_value = fixture()
                cache = Mock()
                cache.load.return_value = (fixture()["system"], 0)
                with patch.object(app.sys, "platform", "darwin"), \
                     patch.object(app.sys, "argv", ["sysinfo", *flags]), \
                     patch.object(app, "Sampler", return_value=sampler) as factory, \
                     patch.object(app, "SnapshotCache", return_value=cache), \
                     patch.object(app, "Console"), patch.object(app, "view"), redirect_stdout(io.StringIO()):
                    app.main()
                self.assertEqual(factory.call_args.kwargs["short_sections"], expected_sections)
                sampler.sample.assert_called_once_with(expected_interval)
                sampler.gpu.close.assert_called_once()

    def test_native_inventory_avoids_system_profiler(self):
        from sysinfo_platform import mac_inventory
        registry = Mock()
        registry.snapshot.side_effect = [[{"model": b"Mac15,14\0"}], [{"model": "Apple M3 Ultra"}]]
        registry.product_name.return_value = "Mac Studio (2025)"
        values = {"machdep.cpu.brand_string": "Apple M3 Ultra", "hw.model": "Mac15,14", "hw.packages": 1}
        run = Mock(return_value=(plistlib.dumps({"AllDisksAndPartitions": []}).decode(), None))
        with patch("sysinfo_platform.MacRegistry", return_value=registry), \
             patch("sysinfo_platform.mac_sysctl", side_effect=values.get):
            data = mac_inventory(run)
        self.assertEqual(data["cpu_model"], "Apple M3 Ultra")
        self.assertEqual(data["model"], "Mac Studio (2025)")
        self.assertEqual(data["display_devices"][0]["name"], "Apple M3 Ultra")
        self.assertEqual(run.call_args.args[0][0], "/usr/sbin/diskutil")
        self.assertEqual(run.call_count, 1)
        registry.close.assert_called_once()

    def test_native_registry_releases_resources_on_error(self):
        registry = MacRegistry.__new__(MacRegistry)
        registry.io = Mock()
        registry.io.IOIteratorNext.side_effect = [11, 12, 0]
        with self.assertRaisesRegex(RuntimeError, "test failure"):
            with registry.entries(10) as entries:
                self.assertEqual(entries, [11, 12])
                raise RuntimeError("test failure")
        self.assertEqual(registry.io.IOObjectRelease.call_args_list, [call(11), call(12), call(10)])

        registry.keys = {"test": 20}
        registry.io.IORegistryEntryCreateCFProperty.return_value = 21
        registry.cf = Mock()
        registry.cf.CFPropertyListCreateData.return_value = 22
        raw = C.create_string_buffer(b"invalid plist")
        registry.cf.CFDataGetLength.return_value = len(raw)
        registry.cf.CFDataGetBytePtr.return_value = C.addressof(raw)
        self.assertIsNone(registry.property(11, "test"))
        self.assertEqual(registry.cf.CFRelease.call_args_list, [call(22), call(21)])
        registry.close()
        self.assertEqual(registry.keys, {})
        self.assertEqual(registry.cf.CFRelease.call_args_list[-1], call(20))

    def test_native_gpu_failure_falls_back_to_ioreg(self):
        registry = Mock()
        registry.snapshot.side_effect = OSError("unavailable")
        run = Mock(return_value=(plistlib.dumps([]).decode(), None))
        with patch("sysinfo_platform.MacRegistry", return_value=registry):
            reader = MacGPU(run, [], native=True)
            reader.snapshot()
        registry.close.assert_called_once()
        self.assertEqual(run.call_args.args[0][0], "/usr/sbin/ioreg")
        reader.close()
        registry.close.assert_called_once()

    def test_unified_memory_never_uses_reservations_as_usage(self):
        for stats, expected in (({"Alloc system memory": 80 << 30, "In use system memory": 3 << 30}, 3 << 30),
                                ({"Alloc system memory": 80 << 30}, None),
                                ({"In use system memory": 0, "Alloc system memory": 80 << 30}, 0),
                                ({"In use system memory": -1}, None)):
            with self.subTest(stats=stats):
                adapter = {"model": "Apple M3 Ultra", "PerformanceStatistics": stats}
                run = lambda _: (plistlib.dumps([adapter]).decode(), None)
                device = MacGPU(run, [], memory_total=256 << 30).snapshot()[0][0]
                self.assertEqual(device["shared_memory_bytes"], expected)
                self.assertEqual(device["memory_kind"], "unified")
                self.assertEqual(device["unified_memory_total_bytes"], 256 << 30)
                self.assertIsNone(device["vram_total_bytes"])
                self.assertIsNone(device["vram_used_bytes"])

    def test_dedicated_mac_gpu_preserves_vram_readings(self):
        adapter = {"model": b"AMD Radeon\0", "PerformanceStatistics": {
            "vramUsedBytes": 2 << 30, "vramFreeBytes": 6 << 30, "In use system memory": 3 << 30}}
        reader = MacGPU(lambda _: (plistlib.dumps([adapter]).decode(), None), [])
        device = reader.snapshot()[0][0]
        self.assertEqual(device["name"], "AMD Radeon")
        self.assertEqual((device["vram_used_bytes"], device["vram_total_bytes"]), (2 << 30, 8 << 30))
        self.assertIsNone(device["shared_memory_bytes"])

    def test_unified_gpu_table_and_history_use_physical_ram(self):
        data = fixture()
        gpu = data["gpus"][0]
        gpu.update(name="Apple GPU", memory_kind="unified", shared_memory_bytes=10 << 30,
                   unified_memory_total_bytes=100 << 30, vram_total_bytes=None, vram_used_bytes=None)
        data["gpus"] = [gpu]
        data["gpu_processes"] = [data["gpu_processes"][0]]
        data["gpu_processes"][0].update(vram_bytes=None, vram_percent=None)
        args = arguments(sections=["gpu"])
        tables = app.gpu_tables(data, args, terminal_width=120)
        text = render(app.Group(*tables), width=120)[1]
        self.assertIn("Unified GPU / RAM", text)
        self.assertIn("10.0 GiB / 100.0 GiB", text)
        self.assertNotIn("VRAM", text)
        history = app.LiveHistory()
        history.record(data, args)
        self.assertEqual(history.series(("gpu", gpu["uuid"], "vram")), [10.0])
        metrics = app.graph_metrics(data, args)
        self.assertIn("GPU 0 unified RAM", [m["label"] for m in metrics])

    def test_inventory_without_cpu_frequency_api(self):
        psutil = SimpleNamespace(cpu_count=lambda logical=True: 8 if logical else 4,
                                 virtual_memory=lambda: SimpleNamespace(total=16 * 1024 ** 3))
        with patch.object(app, "psutil", psutil), patch.object(app.sys, "platform", "darwin"), \
             patch.object(app, "mac_inventory", return_value={"os": "macOS", "disks": [], "display_devices": []}):
            inventory = app.hardware()
        self.assertEqual(inventory["logical_cpus"], 8)
        self.assertIsNone(inventory["cpu_max_mhz"])

    def test_iokit_rates_and_unified_memory(self):
        first = [{"IORegistryEntryID": 19, "PerformanceStatistics": {
            "Device Utilization %": 24, "Alloc system memory": 409600, "In use system memory": 4096},
            "IORegistryEntryChildren": [{"IORegistryEntryID": 99, "IOUserClientCreator": "pid 9, WindowServer",
                                         "AppUsage": [{"accumulatedGPUTime": 150_000_000}]}]}]
        second = [{"IORegistryEntryID": 19, "PerformanceStatistics": {
            "Device Utilization %": 35, "Alloc system memory": 819200, "In use system memory": 8192},
            "IORegistryEntryChildren": [{"IORegistryEntryID": 99, "IOUserClientCreator": "pid 9, WindowServer",
                                         "AppUsage": [{"accumulatedGPUTime": 450_000_000}]}]}]
        outputs = iter((first, second))
        reader = MacGPU(lambda _: (plistlib.dumps(next(outputs)).decode(), None), [{"name": "Apple GPU"}])
        with patch("sysinfo_platform.time.monotonic_ns", side_effect=[1_000_000_000, 2_000_000_000]):
            _, initial, _ = reader.snapshot()
            devices, processes, notes = reader.snapshot()
        self.assertIsNone(initial[0]["gpu_percent"])
        self.assertEqual((devices[0]["gpu_percent"], devices[0]["shared_memory_bytes"]), (35, 8192))
        self.assertIsNone(devices[0]["vram_total_bytes"])
        self.assertEqual((processes[0]["pid"], processes[0]["gpu_percent"]), (9, 30.0))
        self.assertIsNone(processes[0]["vram_bytes"])
        self.assertTrue(notes)

    def test_missing_or_malformed_registry(self):
        for response in (None, "not a plist", "<plist><array>"):
            with self.subTest(response=response):
                devices, processes, notes = MacGPU(lambda _: (response, None), []).snapshot()
                self.assertFalse(devices)
                self.assertFalse(processes)
                self.assertTrue(notes)


if __name__ == "__main__":
    main()
