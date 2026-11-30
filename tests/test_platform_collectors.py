"""Check collector decoding and platform-specific keyboard controls."""

import os
from pathlib import Path
import plistlib
import subprocess
import sys
from types import SimpleNamespace
from unittest import TestCase, main, skipUnless
from unittest.mock import patch

from test_process_view import app, arguments, fixture, render
from sysinfo_platform import KeyEvent, MacGPU, windows_gpu_sample, windows_key


class WindowsTests(TestCase):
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
        devices, processes, notes = windows_gpu_sample({(0, 0x192a): ("Test GPU", 4096)}, counters)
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
        devices, processes, notes = windows_gpu_sample({(0, 1): ("Integrated graphics", None)}, {})
        self.assertIsNone(devices[0]["gpu_percent"])
        self.assertIsNone(devices[0]["vram_used_bytes"])
        self.assertEqual(processes, [])
        self.assertTrue(notes)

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
