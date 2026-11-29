# sysinfo

A Linux system overview and live terminal dashboard built with Rich. Shows
hardware, current usage, processes, and owning users, with percentage bars in
both snapshots and live views. NVIDIA GPUs use native NVML bindings for fast
sampling, with an `nvidia-smi` fallback. The command uses `/usr/bin/python3` so
activating a Python environment does not change its interpreter.

## Install

Requires Linux, Python 3.9 or newer at `/usr/bin/python3`, and either `uv` or
`python3-pip`. `lscpu`, `lsblk`, and `lspci` provide additional inventory detail;
NVIDIA GPUs need their driver. Other GPUs appear in the hardware inventory,
but their live utilization and process attribution are not implemented.

From this repository:

```bash
scripts/sysinfo/install.sh             # ~/.local/bin/sysinfo
sudo scripts/sysinfo/install.sh --system  # /usr/bin/sysinfo, for all users
```

The installer pins its direct dependencies in `requirements.txt` and installs
them under the selected prefix's `share/sysinfo/vendor`. It leaves system
Python packages alone. The default install needs `~/.local/bin` on `PATH`.
`--prefix DIRECTORY` supports another installation location.

## Views

```bash
sysinfo                           # short system, CPU, RAM, GPU, storage overview
sysinfo --full                    # detailed inventory, network, and users too
sysinfo gpu --full                # devices, owners, executable paths, full arguments
sysinfo cpu,ram                   # comma-separated sections (spaces also work)
sysinfo users --full              # totals per owner and per GPU/owner
sysinfo storage,network --full
sysinfo gpu --user "$(id -un)"     # filter process and owner tables
sysinfo --json                    # complete machine snapshot for other tools
```

Sections are `system`, `cpu`, `ram`, `gpu`, `storage`, `network`, and `users`;
`overview` and `all` expand to groups. `--short` is the default. `--top N`
controls process rows and `--sort cpu|ram|both` chooses leaders.

`--full` terminal snapshots include each displayed process's executable path and full
command line, with shell quoting that preserves argument boundaries. Details
use the available terminal width and word-wrap long arguments and paths;
wider terminals fit more text on each line. They have no live-table column
length limit. A PID appearing in several tables gets one details block, with
its GPU allocations included. Protected or exited processes show unavailable
fields. `--top` and `--user` also apply to these details.

Each known owner has a distinct color, used consistently in CPU/RAM and GPU
process tables, user totals, user graph labels, and command details. Colors are
assigned from usernames with collision checks and stay fixed during a run;
the full owner list is registered before applying view or user filters.
`--plain`, `--no-color`, and `NO_COLOR` disable color as usual.

Percentages include numeric values and bars that adapt to terminal width.
`--no-bars` keeps just the numbers; `--plain` uses ASCII without color, and
`--no-color` or `NO_COLOR` disables color. Piped output does not include ANSI
color codes. Protected process details and unsupported metrics show as
unavailable rather than zero. Device totals still cover the whole machine when
`--user` filters the tables.

## Live dashboard

```bash
sysinfo --live
sysinfo gpu --live -i 0.5
sysinfo cpu,ram --live --history 120
```

`--watch`, `-w`, and `--tui` also start live mode. Default refresh is one second;
the minimum is 0.2 seconds. The dashboard keeps 60 graph samples by default,
retains history when changing views, and uses sparklines in small terminals.

| Key | Action |
| --- | --- |
| `1`–`7` | Overview, GPU, CPU, RAM, users, storage, network |
| `f` | Toggle full/short detail |
| `g` | Toggle graphs (`--no-graphs` to start hidden) |
| `b` | Toggle percentage bars |
| Left/Right, `h`/`l` | Scroll the focused process table horizontally |
| Shift+Left/Right | Scroll 32 columns at a time |
| Home/End (`0` also goes Home) | Jump to the table's left/right edge |
| Tab | Focus the other process table in the overview |
| `q`, Ctrl+C | Exit and restore the terminal |

CPU/RAM and GPU process tables have independently scrollable rows, with a
position indicator in their titles. PID and owner (plus the GPU index) stay
visible where terminal width permits. Scroll right to inspect additional
CPU/RAM readings for GPU processes, compute/graphics type, process state,
thread count, executable paths, and command arguments. The command column
label stays visible when scrolling through long arguments. Each field supports
up to 4,096 terminal cells. Graphs and hardware summaries remain in place.

Offsets persist across refreshes and view changes, and adapt when the terminal
resizes. Process details are fetched only for live leader rows; executable and
argument metadata is cached for five seconds with process-identity checks.
Scrolling redraws the current sample immediately.

The scrolling and terminal interaction checks run without GPU hardware:

```bash
/usr/bin/python3 scripts/sysinfo/tests/test_process_view.py
```

## Accounting and caching

CPU percentages use the whole machine's logical CPU capacity. `--cpu-per-core`
uses top/htop accounting instead: 100% is one logical CPU and a process can
exceed 100%. CPU graphs always use whole-machine capacity. RAM percentages
use RSS relative to physical RAM; shared pages can repeat across processes.
GPU% is SM activity, and VRAM% is allocated memory relative to capacity.
Summed process SM reports can overlap and are labeled `SM sum%`. User VRAM
totals use the combined capacity of all GPUs. Network graphs show bytes/sec;
available link-speed percentages use the reported interface speed.

Hardware inventory is cached for five minutes and invalidated after reboot.
Live startup can briefly display the last snapshot, labeled with its age,
before collecting a fresh sample. Non-live usage is always sampled fresh.
Files live in `${XDG_CACHE_HOME:-~/.cache}/sysinfo`, with private permissions;
live snapshot writes are limited to once every five seconds and on exit.
`--refresh` bypasses existing hardware/startup caches; `--no-cache` disables
cache reads and writes. No hardware configuration or processes are changed.
