"""Verify scrolling, attribution, and terminal interaction without GPU hardware."""
from contextlib import nullcontext
import io
import os
from pathlib import Path
import re
import select
import struct
import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

if os.name != "nt":
    import fcntl
    import termios

from rich.console import Console
from rich.segment import Segment


SOURCE = Path(__file__).resolve().parents[1] / "sysinfo"
sys.path.insert(0, str(SOURCE.parent))
app = ModuleType("sysinfo")
app.__file__ = str(SOURCE)
exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), app.__dict__)


def arguments(**overrides):
    values = dict(sections=["cpu", "ram", "gpu"], plain=False, bars=True,
                  graphs=True, full=False, cpu_per_core=False, user=None,
                  top=5, auto_top=True, sort="both", history=60)
    values.update(overrides)
    return SimpleNamespace(**values)


def fixture():
    gib = 1024 ** 3
    processes = []
    for i in range(6):
        processes.append(dict(pid=1001 + i, name="worker-模型", user="demo-user",
                              cpu_percent=12.5 - i, cpu_core_percent=100 - 8 * i,
                              ram_bytes=(6 - i) * gib, ram_percent=6 - i,
                              status="running", threads=12 + i,
                              exe="/opt/very-long-directory/模型/e\u0301/bin/worker",
                              cmdline=["/opt/very-long-directory/模型/e\u0301/bin/worker", "--model",
                                       "/models/模型/model.gguf", "--context", "65536",
                                       "--tail", f"COMMAND_END_{1001 + i}"]))
    devices, gpu_processes = [], []
    for i in range(3):
        devices.append(dict(index=i, uuid=f"GPU-{i}", name="NVIDIA Test GPU", driver="580",
                            gpu_percent=20.0 + i, vram_total_bytes=80 * gib,
                            vram_used_bytes=20 * gib, temperature_c=45, power_watts=100))
        gpu_processes.append({**processes[i], "gpu_index": i, "type": "C", "gpu_percent": 30.0,
                              "vram_bytes": (10 - i) * gib, "vram_percent": 12.5,
                              "command": processes[i]["exe"]})
    return dict(timestamp="2026-10-05T12:00:00-04:00", sample_seconds=1,
                system=dict(hostname="demo-host", manufacturer="Example", model="Server",
                            os="Linux", architecture="x86_64", kernel="6.17", board="Example",
                            shell="/bin/bash", cpu_model="Test CPU", sockets=1, physical_cores=4,
                            logical_cpus=8, numa_nodes=1, cpu_max_mhz=3000,
                            display_devices=[], disks=[dict(device="/dev/test", model="Test SSD",
                                                            kind="SSD", transport="nvme", size_bytes=1000 * gib)]),
                uptime_seconds=3600, load_average=[1.0, 2.0, 3.0], cpu_percent=40.0,
                memory=dict(total_bytes=100 * gib, used_bytes=35 * gib,
                            available_bytes=65 * gib, cached_bytes=5 * gib, percent=35.0),
                swap=dict(total_bytes=10 * gib, used_bytes=0, percent=0),
                gpus=devices, gpu_processes=gpu_processes, processes=processes,
                filesystems=[dict(mount="/", device="/dev/test", type="ext4", total_bytes=1000 * gib,
                                  used_bytes=600 * gib, free_bytes=400 * gib, percent=60.0)],
                network=[dict(name="eth0", ipv4=["192.0.2.1"], speed_mbps=10000,
                              rx_bytes_per_second=1024, tx_bytes_per_second=2048)], notes=[])


def render(view, width=80, height=24):
    console = Console(width=width, height=height, color_system=None, legacy_windows=False, file=io.StringIO())
    lines = console.render_lines(view, console.options, pad=False)
    return lines, "\n".join("".join(segment.text for segment in line) for line in lines)


class ScrollTests(unittest.TestCase):
    def viewport(self, data=None, args=None, scroll=None):
        return app.process_table((data or fixture())["processes"][:2], "CPU processes",
                                 args or arguments(), compact=True, scroll=scroll)

    def test_pinned_identity_and_full_command_tail(self):
        scroll = app.ProcessScroll()
        scroll.sync(["processes"])
        view = self.viewport(scroll=scroll)
        left_lines, left = render(view)
        self.assertIn("12.5%", left)
        self.assertNotIn("COMMAND_END_1001", left)
        self.assertTrue(scroll.handle("end"))
        right_lines, right = render(view)
        self.assertIn("Command line", right)
        self.assertIn("COMMAND_END_1001", right)
        self.assertIn("COMMAND_END_1002", right)
        for before, after in zip(left_lines[1:], right_lines[1:]):
            self.assertEqual(app.slice_cells(before, 0, 21), app.slice_cells(after, 0, 21))
        self.assertIn("demo-user", right)
        self.assertIn("1001", right)
        self.assertTrue(all(Segment.get_line_length(line) == 80 for line in right_lines))
        scroll.handle("home")
        self.assertEqual(render(view)[1], left)

    def test_focus_and_offsets_are_independent_and_bounded(self):
        scroll = app.ProcessScroll()
        scroll.sync(["gpu", "processes"])
        gpu = app.gpu_tables(fixture(), arguments(), compact=True, scroll=scroll)[1]
        cpu = self.viewport(scroll=scroll)
        render(gpu)
        render(cpu)
        scroll.handle("right")
        gpu_offset = scroll.offsets["gpu"]
        self.assertGreater(gpu_offset, 0)
        scroll.handle("tab")
        scroll.handle("end")
        self.assertEqual(scroll.offsets["gpu"], gpu_offset)
        self.assertEqual(scroll.offsets["processes"], scroll.limits["processes"])
        scroll.sync(["gpu"])
        self.assertEqual(scroll.offsets["gpu"], gpu_offset)
        scroll.handle("home")
        scroll.handle("left")
        self.assertEqual(scroll.offsets["gpu"], 0)
        scroll.handle("end")
        render(gpu, width=1200)
        self.assertEqual(scroll.offsets["gpu"], 0)
        self.assertEqual(scroll.limits["gpu"], 0)

    def test_unicode_and_control_characters_do_not_break_rows(self):
        data = fixture()
        data["processes"][0]["cmdline"] += ["[bold]literal[/bold]\n\t\x1b[2J"]
        scroll = app.ProcessScroll()
        scroll.sync(["processes"])
        view = self.viewport(data=data, scroll=scroll)
        render(view)
        for offset in range(scroll.limits["processes"] + 1):
            scroll.offsets["processes"] = offset
            lines, text = render(view)
            self.assertEqual(len(lines), 4)
            self.assertTrue(all(Segment.get_line_length(line) == 80 for line in lines))
            self.assertNotIn("\x1b", text)
            self.assertNotIn("\t", text)
        scroll.handle("end")
        _, text = render(view)
        self.assertIn("[bold]literal[/bold]", text)
        self.assertIn(r"\x0a\x09\x1b[2J", text)

    def test_snapshot_table_keeps_percentage_bars(self):
        view = app.process_table(fixture()["processes"][:2], "Processes", arguments(), scroll=app.ProcessScroll())
        self.assertIsInstance(view, app.ResourceTable)
        _, text = render(view, width=100)
        self.assertIn("12.5%", text)
        self.assertIn("░", text)

    def test_live_layouts_leave_controls_visible(self):
        data = fixture()
        for width, height in [(80, 24), (100, 32), (144, 48)]:
            for full in (False, True):
                for sections in [["cpu", "ram", "gpu"], ["gpu"], ["cpu"], ["ram"], ["users"], ["storage"], ["network"]]:
                    with self.subTest(width=width, full=full, sections=sections):
                        args = arguments(sections=sections, full=full, top=10 if full else 5)
                        history = app.LiveHistory()
                        history.record(data, args)
                        console = Console(width=width, height=height, file=io.StringIO(), color_system=None)
                        view = app.watch_view(data, args, console, history, app.ProcessScroll())
                        lines = console.render_lines(view, console.options, pad=False)
                        text = "\n".join("".join(s.text for s in line) for line in lines)
                        self.assertLessEqual(len(lines), height - 1)
                        self.assertTrue(all(Segment.get_line_length(line) <= width for line in lines))
                        self.assertIn("q Quit", text)
                        if set(sections) & {"cpu", "ram", "gpu"}:
                            self.assertIn("Home/End", text)

    def test_plain_viewport_is_ascii(self):
        data = fixture()
        for row in data["processes"]:
            row.update(name="worker", exe="/bin/worker", cmdline=["worker", "--tail", "END"])
        scroll = app.ProcessScroll()
        scroll.sync(["processes"])
        _, text = render(self.viewport(data=data, args=arguments(plain=True), scroll=scroll))
        self.assertTrue(text.isascii())


class KeyboardTests(unittest.TestCase):
    def test_fragmented_and_batched_keys(self):
        keys = app.TerminalKeys()
        self.assertEqual(keys.feed(b"\x1b["), [])
        self.assertEqual(keys.feed(b"C\x1b["), ["right"])
        self.assertEqual(keys.feed(b"Dl\t\x1bOH\x1b[4~"), ["left", "l", "tab", "home", "end"])
        self.assertEqual(keys.feed(b"\x1b[1;2C\x1b[1;5D"), ["page_right", "page_left"])

    def test_unsupported_escape_sequences_do_not_trigger_view_keys(self):
        keys = app.TerminalKeys()
        self.assertEqual(keys.feed(b"\x1b[3~\x1b[15~\x1b[<0;12;1M"), [])
        self.assertEqual(keys.feed(b"\x1b[H\x1b[Fhq"), ["home", "end", "h", "q"])
        self.assertEqual(keys.feed(b"\x1bq"), ["q"])


class MetadataTests(unittest.TestCase):
    def test_cached_commands_refresh_on_pid_reuse_and_status_is_current(self):
        current = dict(create_time=100, status="running", num_threads=12,
                       exe="/bin/worker", cmdline=["worker", "--original"])
        command_reads = []

        class Process:
            def __init__(self, pid):
                self.pid = pid

            def oneshot(self):
                return nullcontext()

            def as_dict(self, attrs, ad_value=None):
                if "cmdline" in attrs:
                    command_reads.append(self.pid)
                return {name: current[name] for name in attrs}

        def fresh():
            data = fixture()
            for row in data["processes"] + data["gpu_processes"]:
                for key in ("exe", "cmdline", "status", "threads"):
                    row.pop(key, None)
            return data

        sampler = app.Sampler.__new__(app.Sampler)
        sampler.process_details = {}
        args = arguments(sections=["cpu"], top=1)
        with patch.object(app.psutil, "Process", Process):
            data = fresh()
            sampler.enrich_processes(data, args)
            self.assertEqual(command_reads, [1001])
            sampler.enrich_processes(data, args)
            self.assertEqual(command_reads, [1001])
            current.update(status="sleeping", num_threads=3)
            data = fresh()
            sampler.enrich_processes(data, args)
            self.assertEqual(command_reads, [1001])
            self.assertEqual(data["processes"][0]["status"], "sleeping")
            self.assertEqual(data["processes"][0]["threads"], 3)
            current.update(create_time=200, cmdline=["worker", "--replacement"])
            data = fresh()
            sampler.enrich_processes(data, args)
            self.assertEqual(command_reads, [1001, 1001])
            self.assertEqual(data["processes"][0]["cmdline"], ["worker", "--replacement"])

    def test_protected_process_details_are_unavailable(self):
        sampler = app.Sampler.__new__(app.Sampler)
        sampler.process_details = {}
        data = fixture()
        for row in data["processes"] + data["gpu_processes"]:
            for key in ("exe", "cmdline", "status", "threads"):
                row.pop(key, None)
        with patch.object(app.psutil, "Process", side_effect=app.psutil.AccessDenied(1001)):
            sampler.enrich_processes(data, arguments(sections=["cpu"], top=1))
        self.assertIsNone(data["processes"][0]["exe"])
        self.assertIsNone(data["processes"][0]["cmdline"])


class FullSnapshotTests(unittest.TestCase):
    def test_full_details_wrap_expand_and_deduplicate_pids(self):
        data = fixture()
        args = arguments(full=True, top=3)
        details = app.full_process_details(data, args)
        previous_count = None
        for width in (80, 120, 200):
            lines, text = render(details, width=width)
            self.assertTrue(all(Segment.get_line_length(line) <= width for line in lines))
            self.assertTrue(any(Segment.get_line_length(line) == width for line in lines))
            for pid in (1001, 1002, 1003):
                self.assertEqual(text.count(f"PID {pid} ·"), 1)
                self.assertIn(f"COMMAND_END_{pid}", text)
            self.assertIn("Executable", text)
            self.assertIn("Command", text)
            if previous_count is not None:
                self.assertLessEqual(len(lines), previous_count)
            previous_count = len(lines)

    def test_full_arguments_are_not_limited_to_live_column_width(self):
        data = fixture()
        row = data["processes"][0]
        row["exe"] = "/opt/" + "z" * 600 + "/EXECUTABLE_TAIL"
        row["cmdline"] = ["worker", "--literal", "[bold]literal[/bold]", "--long", "q" * 5000, "COMMAND_TAIL"]
        details = app.full_process_details(data, arguments(full=True, sections=["cpu"], top=1))
        for width in (80, 200):
            lines, text = render(details, width=width)
            self.assertEqual(text.count("z"), 600)
            self.assertEqual(text.count("q"), 5000)
            self.assertIn("EXECUTABLE_TAIL", text)
            self.assertIn("COMMAND_TAIL", text)
            self.assertIn("[bold]literal[/bold]", text)
            self.assertTrue(all(Segment.get_line_length(line) <= width for line in lines))

    def test_gpu_full_details_respect_owner_and_explicit_top(self):
        data = fixture()
        data["gpu_processes"][0]["user"] = "other-owner"
        args = arguments(full=True, sections=["gpu"], user="demo-user", top=1, auto_top=False)
        _, text = render(app.full_process_details(data, args))
        self.assertIn("PID 1002", text)
        self.assertNotIn("PID 1001", text)
        self.assertNotIn("PID 1003", text)

    def test_full_cli_collects_paths_and_arguments_before_printing(self):
        for sections in (["gpu"], []):
            with self.subTest(sections=sections):
                data = fixture()
                for row in data["processes"] + data["gpu_processes"]:
                    for key in ("exe", "cmdline", "status", "threads"):
                        row.pop(key, None)

                class Process:
                    def __init__(self, pid):
                        self.pid = pid

                    def oneshot(self):
                        return nullcontext()

                    def as_dict(self, attrs, ad_value=None):
                        info = dict(create_time=100, status="running", num_threads=12,
                                    exe=f"/opt/bin/EXECUTABLE_{self.pid}",
                                    cmdline=["worker", "--model", "model with spaces.gguf", f"ARGUMENT_TAIL_{self.pid}"])
                        return {name: info[name] for name in attrs}

                class Sampler:
                    enrich_processes = app.Sampler.enrich_processes

                    def __init__(self, specs, short_sections=None):
                        self.gpu = SimpleNamespace(close=lambda: None)
                        self.process_details = {}

                    def sample(self, interval, on_summary=None):
                        if on_summary:
                            on_summary(data)
                        return data

                output = io.StringIO()
                console = Console(width=80, file=output, color_system=None)
                with patch.object(app, "Sampler", Sampler), patch.object(app, "hardware", return_value=data["system"]), \
                     patch.object(app, "Console", return_value=console), patch.object(app.psutil, "Process", Process), \
                     patch.object(sys, "argv", ["sysinfo", *sections, "--full", "--no-cache", "--no-bars"]):
                    app.main()
                text = output.getvalue()
                self.assertIn("EXECUTABLE_1001", text)
                self.assertIn("ARGUMENT_TAIL_1001", text)
                quote = '"' if os.name == "nt" else "'"
                self.assertIn(f"{quote}model with spaces.gguf{quote}", text)
                self.assertNotIn("\x1b", text)


class OwnerColorTests(unittest.TestCase):
    def test_distinct_owner_colors_are_consistent_across_views_and_filters(self):
        data = fixture()
        users = ("alice", "bob", "carol")
        for i, row in enumerate(data["processes"]):
            row["user"] = users[i % len(users)]
        by_pid = {row["pid"]: row["user"] for row in data["processes"]}
        for row in data["gpu_processes"]:
            row["user"] = by_pid[row["pid"]]
        app.prepare_user_colors(data)
        console = Console(width=120, file=io.StringIO(), color_system="256")
        expected = {user: console.get_style(app.user_style(user)).color for user in users}
        self.assertEqual(len(set(expected.values())), len(users))
        for sections in (["cpu", "ram", "gpu"], ["gpu"], ["users"]):
            for full in (False, True):
                args = arguments(sections=sections, full=full)
                lines = console.render_lines(app.view(data, args, console), console.options, pad=False)
                for user in users:
                    matches = [segment.style.color for line in lines for segment in line
                               if user in segment.text and segment.style is not None]
                    self.assertTrue(matches, (sections, full, user))
                    self.assertTrue(all(color == expected[user] for color in matches))
        args = arguments(sections=["gpu"], full=True, user="alice")
        lines = console.render_lines(app.view(data, args, console), console.options)
        matches = [segment.style.color for line in lines for segment in line
                   if "alice" in segment.text and segment.style is not None]
        self.assertTrue(all(color == expected["alice"] for color in matches))
        self.assertEqual(console.get_style(app.user_style("alice")).color, expected["alice"])

    def test_collision_resolution_and_colorless_output(self):
        styles = {app.user_style(f"color-owner-{i}") for i in range(200)}
        self.assertEqual(len(styles), 200)
        data = fixture()
        args = arguments(full=True, sections=["gpu"], plain=True)
        output = io.StringIO()
        console = Console(width=80, file=output, color_system=None)
        console.print(app.view(data, args, console))
        self.assertNotIn("\x1b", output.getvalue())
        self.assertIn("demo-user", output.getvalue())


@unittest.skipUnless(os.name == "posix", "Unix pseudoterminal required")
class TerminalInteractionTests(unittest.TestCase):
    def test_scroll_switch_resize_and_terminal_restore(self):
        master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        original = termios.tcgetattr(slave)
        child_code = f"""
import runpy, sys
ns = runpy.run_path({str(Path(__file__).resolve())!r}, run_name='sysinfo_fixture')
app = ns['app']
class Sampler:
    instances = []
    def __init__(self, specs):
        self.gpu = ns['SimpleNamespace'](close=lambda: None)
        self.samples = 0
        self.instances.append(self)
    def sample(self, interval):
        self.samples += 1
        return ns['fixture']()
    def enrich_processes(self, data, args):
        pass
app.Sampler = Sampler
app.hardware = lambda: ns['fixture']()['system']
sys.argv = ['sysinfo', 'gpu', '--live', '--no-graphs', '--no-cache', '-i', '30']
app.main()
print('SAMPLES=' + str(Sampler.instances[0].samples), flush=True)
"""
        environment = {k: v for k, v in os.environ.items() if k not in {"COLUMNS", "LINES"}}
        environment["TERM"] = "xterm-256color"
        child = subprocess.Popen([sys.executable, "-c", child_code], stdin=slave, stdout=slave, stderr=slave,
                                 env=environment, start_new_session=True)

        def drain(timeout=2, wait_for_exit=False):
            end = time.monotonic() + timeout
            output = bytearray()
            while time.monotonic() < end:
                ready, _, _ = select.select([master], [], [], 0.15)
                if not ready:
                    if child.poll() is not None or (output and not wait_for_exit):
                        break
                    continue
                try:
                    output.extend(os.read(master, 65536))
                except OSError:
                    break
            text = output.decode(errors="replace")
            return re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)

        try:
            initial = drain()
            self.assertIn("Home/End", initial)
            self.assertNotIn("COMMAND_END_1001", initial)
            os.write(master, b"\x1b[")
            self.assertEqual(drain(timeout=0.25), "")
            os.write(master, b"F")
            right = drain()
            self.assertIn("Command line", right)
            self.assertIn("COMMAND_END_1001", right)
            self.assertIn("demo-user", right)
            os.write(master, b"\x1b[H")
            self.assertNotIn("COMMAND_END_1001", drain())
            # A view change and End can arrive in one terminal read.
            os.write(master, b"3\x1b[F")
            cpu = drain()
            self.assertIn("Top CPU processes", cpu)
            self.assertIn("COMMAND_END_1001", cpu)
            os.write(master, b"2")
            self.assertNotIn("COMMAND_END_1001", drain())
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 120, 0, 0))
            self.assertIn("Home/End", drain())
            os.write(master, b"q")
            final = drain(timeout=5, wait_for_exit=True)
            child.wait(timeout=3)
            self.assertEqual(child.returncode, 0)
            self.assertIn("SAMPLES=1", final)
            restored = termios.tcgetattr(slave)
            if sys.platform == "darwin":
                # Darwin marks pending input for reprocessing on return to canonical mode.
                pending = getattr(termios, "PENDIN", 0x20000000)
                restored[3] &= ~pending
                original[3] &= ~pending
            self.assertEqual(restored, original)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)
            os.close(master)
            os.close(slave)


if __name__ == "__main__":
    unittest.main()
