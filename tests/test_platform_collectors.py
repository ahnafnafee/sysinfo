"""Check collector decoding and platform-specific keyboard controls."""

import ctypes as C
import os
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
from types import SimpleNamespace
from unittest import TestCase, main, skipUnless
from unittest.mock import patch

from test_process_view import app, arguments, fixture, render
from sysinfo_platform import (Adapter, AdapterLuid, DisplayAdapterName, KeyEvent, MacGPU, WindowsProcesses,
                              gpu_instances, virtual_display, windows_gpu_sample, windows_key)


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
    def test_inventory_without_cpu_frequency_api(self):
        psutil = SimpleNamespace(cpu_count=lambda logical=True: 8 if logical else 4)
        with patch.object(app, "psutil", psutil), patch.object(app.sys, "platform", "darwin"), \
             patch.object(app, "mac_inventory", return_value={"os": "macOS", "disks": [], "display_devices": []}):
            inventory = app.hardware()
        self.assertEqual(inventory["logical_cpus"], 8)
        self.assertIsNone(inventory["cpu_max_mhz"])

    def test_iokit_rates_and_unified_memory(self):
        first = [{"IORegistryEntryID": 19, "PerformanceStatistics": {
            "Device Utilization %": 24, "Alloc system memory": 4096},
            "IORegistryEntryChildren": [{"IORegistryEntryID": 99, "IOUserClientCreator": "pid 9, WindowServer",
                                         "AppUsage": [{"accumulatedGPUTime": 150_000_000}]}]}]
        second = [{"IORegistryEntryID": 19, "PerformanceStatistics": {
            "Device Utilization %": 35, "Alloc system memory": 8192},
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
