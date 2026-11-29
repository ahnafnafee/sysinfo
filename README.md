<h1 align="center">sysinfo</h1>

<p align="center"><strong>A live Linux system dashboard for your terminal.</strong></p>
<p align="center">See what’s using your CPU, RAM, and NVIDIA GPUs, down to the process and its owner.</p>

<p align="center">
  <img alt="Platform: Linux" src="https://img.shields.io/badge/Platform-Linux-191f31?style=flat-square">
  <img alt="Python 3.9 or newer" src="https://img.shields.io/badge/Python-3.9%2B-5549b7?style=flat-square">
  <img alt="NVIDIA GPU metrics" src="https://img.shields.io/badge/GPU-NVIDIA-274e47?style=flat-square">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#features">Features</a> ·
  <a href="#live-dashboard">Keyboard controls</a> ·
  <a href="#snapshots-and-json">CLI examples</a>
</p>

<p align="center">
  <a href="assets/dashboard.webp"><img width="100%" src="assets/dashboard.webp" alt="sysinfo live dashboard with CPU and RAM history graphs, two NVIDIA GPUs, and process tables with color-coded owners"></a><br>
  <sub>Live dashboard rendered with sample workstation data.</sub>
</p>

## Quick start

Use Linux with Python 3.9 or newer at `/usr/bin/python3` and either `uv` or `python3-pip`.

```bash
git clone https://github.com/ahnafnafee/sysinfo.git
cd sysinfo
./install.sh
sysinfo --live
```

The default installer puts `sysinfo` in `~/.local/bin`. Add that directory to your `PATH` if needed, or run `~/.local/bin/sysinfo --live` directly. Dependencies go in `~/.local/share/sysinfo/vendor` so system Python packages are unaffected. Use `./install.sh --prefix DIRECTORY` for a custom location or `sudo ./install.sh --system` to install in `/usr/bin` for all users.

`lscpu`, `lsblk`, and `lspci` provide additional hardware details. NVIDIA GPU metrics require the NVIDIA driver.

## Features

| | |
| --- | --- |
| **Live resource graphs**<br>Watch CPU, memory, GPU, storage, and network activity in a keyboard-driven dashboard. Smaller terminals use sparklines. | **Process ownership**<br>Find the processes using the most resources and see who owns them. Owners keep the same colors across views. |
| **NVIDIA utilization and VRAM**<br>See device activity and per-process GPU memory with native NVML sampling and an `nvidia-smi` fallback. | **Snapshots and JSON**<br>Get a compact overview, inspect hardware and full process commands, or export a machine snapshot for scripts. |

## Live dashboard

```bash
sysinfo --live                     # CPU, RAM, and GPU overview
sysinfo gpu --live -i 0.5          # GPU view, refreshed twice a second
sysinfo cpu,ram --live --history 120
```

The default refresh is one second, with a minimum of 0.2 seconds. Graphs retain 60 samples by default and keep their history as you switch views. `--watch`, `-w`, and `--tui` also start the dashboard.

| Key | Action |
| --- | --- |
| `1`–`7` | Overview, GPU, CPU, RAM, users, storage, network |
| `f` / `g` / `b` | Toggle full detail, graphs, or percentage bars |
| `←` / `→` or `h` / `l` | Scroll the focused process table |
| `Shift` + `←` / `→` | Scroll 32 columns at a time |
| `Home` / `End` | Jump to the first or last column (`0` also goes home) |
| `Tab` | Switch between process tables in the overview |
| `q` / `Ctrl+C` | Quit and restore the terminal |

Scroll right for process state, thread count, executable paths, and command arguments. Process tables remember their scroll positions as the dashboard refreshes and keep PID and owner visible where width permits.

## Snapshots and JSON

```bash
sysinfo                           # Short hardware and resource overview
sysinfo --full                    # Detailed inventory, network, and users
sysinfo gpu --full                # GPU owners, executable paths, and arguments
sysinfo cpu,ram --top 10          # CPU and RAM process leaders
sysinfo gpu --user "$(id -un)"    # Filter process and owner tables
sysinfo storage,network --full
sysinfo --json > system.json      # Complete snapshot for other tools
```

Select sections with commas or spaces. Use `--sort cpu|ram|both` to choose process leaders. Full snapshots wrap executable paths and shell-quoted arguments to fit the terminal. Use `--no-bars` for numeric percentages, `--no-color` or `NO_COLOR` to disable color, and `--plain` for ASCII without color.

<details>
<summary><strong>Metric definitions and caching</strong></summary>

- **CPU.** Percentages use the whole machine's logical CPU capacity. With `--cpu-per-core`, 100% is one logical CPU. CPU graphs always use whole-machine capacity.
- **RAM.** Process memory uses resident set size (RSS) relative to physical RAM. Shared pages can appear under several processes.
- **GPU.** GPU% is streaming multiprocessor activity, while VRAM% is allocated memory relative to device capacity. Summed process activity can overlap. Other GPU vendors appear in hardware inventory. Live GPU metrics and process attribution are available for NVIDIA. Protected process details and unsupported metrics display as unavailable.
- **Network.** Graphs show bytes per second. Utilization percentages use the reported link speed when available.
- **Cache.** Hardware inventory is cached for five minutes and invalidated on reboot. Live startup may briefly show a labeled recent snapshot. Use `--refresh` to bypass existing caches or `--no-cache` to disable cache reads and writes.

</details>

## Development

The test suite exercises terminal interaction, process scrolling, and attribution without GPU hardware. Run it from the repo root with Python 3.9 or newer.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python tests/test_process_view.py
```
