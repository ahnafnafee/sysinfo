<div align="center">
  <img src="assets/sysinfo.png" width="104" height="104" alt="">
  <h1>sysinfo</h1>
  <p><strong>See what’s using your machine.</strong><br>
  A live terminal dashboard for CPU, memory, GPU, disk, and network activity.</p>
  <p>
    <a href="#install"><img alt="Linux" src="https://img.shields.io/badge/Linux-FCC624?style=flat-square&logo=linux&logoColor=242424"></a>
    <a href="#install"><img alt="macOS" src="https://img.shields.io/badge/macOS-292930?style=flat-square&logo=apple&logoColor=white"></a>
    <a href="#install"><img alt="Windows" src="https://img.shields.io/badge/Windows-0078D4?style=flat-square"></a>
    <a href="LICENSE"><img alt="License: AGPL v3" src="https://img.shields.io/badge/License-AGPL--3.0-5549b7?style=flat-square"></a>
    <a href="https://github.com/ahnafnafee/sysinfo/actions/workflows/verify.yml"><img alt="Verify workflow" src="https://github.com/ahnafnafee/sysinfo/actions/workflows/verify.yml/badge.svg"></a>
  </p>
  <p>
    <a href="#install"><strong>Get started</strong></a> &nbsp;·&nbsp;
    <a href="#features">Features</a> &nbsp;·&nbsp;
    <a href="#keyboard-controls">Keyboard controls</a> &nbsp;·&nbsp;
    <a href="#gpu-metrics">GPU support</a> &nbsp;·&nbsp;
    <a href="https://github.com/ahnafnafee/sysinfo/releases">Releases</a>
  </p>
  <a href="assets/dashboard.webp"><img src="assets/dashboard.webp" width="100%" alt="Actual sysinfo live terminal dashboard with CPU, RAM, and GPU history, NVIDIA device totals, and owner-colored process rows"></a>
  <p><sub><code>sysinfo --live</code> captured on Linux. Host and process identifiers are anonymized.</sub></p>
</div>

## Features

<table>
  <tr>
    <td width="50%"><strong>📈 Follow the load</strong><br>Watch live history for CPU, RAM, GPU, disk, and network activity. Switch views with a keystroke.</td>
    <td width="50%"><strong>🔎 Find the process</strong><br>Trace resource use to a PID and its color-coded owner. Scroll for the executable, arguments, state, and thread count.</td>
  </tr>
  <tr>
    <td width="50%"><strong>⚡ Inspect your GPU</strong><br>Compare device activity and memory in the GPU view. See which processes and users account for the usage where the driver reports it.</td>
    <td width="50%"><strong>📦 Take a snapshot</strong><br>Read hardware inventory and process details in the terminal, or export the entire snapshot as JSON.</td>
  </tr>
</table>

## Install

### Linux and macOS with sh

```sh
curl -fsSL https://github.com/ahnafnafee/sysinfo/releases/latest/download/install-sysinfo.sh | sh
~/.local/bin/sysinfo --live
```

The same command works on Linux and macOS, including Apple Silicon and Intel Macs. The installer selects the native x64 or ARM64 archive, verifies its SHA-256 checksum, and installs to `~/.local/bin`. Python and dependencies are bundled; Homebrew is optional. Run the command again to upgrade.

To run `sysinfo` by name, add `~/.local/bin` to your shell profile (for example, `~/.zshrc` on macOS):

```sh
export PATH="$HOME/.local/bin:$PATH"
```

Use `sh -s -- --prefix DIRECTORY` in the install pipeline to choose a different install location.

On macOS, the installer keeps the bundled runtime under `~/.local/share/sysinfo/releases` and links `~/.local/bin/sysinfo` to it. This avoids unpacking Python on every launch. Keep the runtime directory with the launcher; older runtimes remain available to dashboards already running during an upgrade.

### Windows with PowerShell

```powershell
& { irm 'https://github.com/ahnafnafee/sysinfo/releases/latest/download/install-sysinfo.ps1' | iex }
sysinfo --live
```

This runs the installer from the latest immutable release. It selects the native Windows archive, checks its SHA-256 digest against GitHub’s release metadata, and installs under `%LOCALAPPDATA%\sysinfo` with `sysinfo` on your user `PATH`. Run it again to upgrade.

### macOS with Homebrew (alternative)

```bash
brew install ahnafnafee/sysinfo/sysinfo
sysinfo --live
```

The tap uses the signed macOS release archive for your CPU. Run `brew upgrade sysinfo` to update. [Homebrew tap](https://github.com/ahnafnafee/homebrew-sysinfo)

### Manual download

Download the archive for your OS and CPU under [latest release assets](https://github.com/ahnafnafee/sysinfo/releases/latest). Linux, macOS, and Windows each have **x64** and **ARM64** builds. The executable bundles Python and its dependencies.

| Platform | Archive | Start from the extracted folder |
| --- | --- | --- |
| Linux | `sysinfo-vVERSION-linux-ARCH.tar.gz` | `./sysinfo --live` |
| macOS | `sysinfo-vVERSION-macos-ARCH.tar.gz` | `./sysinfo --live`. Keep the adjacent runtime folder with the executable. |
| Windows | `sysinfo-vVERSION-windows-ARCH.zip` | `.\sysinfo.exe --live` in PowerShell. Keep the adjacent runtime folder with the executable. |

Use `--version` to check the executable’s release. Verify the archive using the release’s `SHA256SUMS` file. Linux builds target glibc 2.35 and later. macOS executables use ad-hoc signatures, and Windows executables are unsigned.

### Build or install from source

You’ll need **Python 3.9 or newer** and either **pip** or **uv**. The installers keep dependencies in their own directory and require no administrator privileges for a user install.

<details open>
<summary><strong>Linux and macOS</strong></summary>

```bash
git clone https://github.com/ahnafnafee/sysinfo.git
cd sysinfo
./install.sh
sysinfo --live
```

Add `~/.local/bin` to `PATH` if needed, or run `~/.local/bin/sysinfo --live`. Linux uses `/usr/bin/python3`. macOS uses the `python3` selected during install. Use `./install.sh --prefix DIRECTORY` for a custom install. Linux also supports `sudo ./install.sh --system`.

</details>

<details open>
<summary><strong>Windows PowerShell</strong></summary>

```powershell
git clone https://github.com/ahnafnafee/sysinfo.git
cd sysinfo
.\install.ps1 -AddToPath
sysinfo --live
```

The default install is under `%LOCALAPPDATA%\sysinfo`. Use `-Prefix DIRECTORY` for a custom location. Use Windows Terminal or another terminal with virtual-terminal support for the live dashboard.

</details>

## Use sysinfo

```text
sysinfo                           Short hardware and resource snapshot
sysinfo --full                    Detailed inventory, process paths, commands
sysinfo gpu --live                Live GPU view
sysinfo cpu,ram --live -i 0.5     CPU and RAM, refreshed twice per second
sysinfo users --full              Resource usage grouped by process owner
sysinfo gpu --user OWNER          GPU process and owner tables for one account
sysinfo storage,network --full    Disk space and network interfaces
sysinfo --json                    Full machine snapshot for scripts
```

Sections accept commas or spaces. Use `--top N` and `--sort cpu|ram|both` to choose process leaders. Full snapshots wrap executable paths and command arguments. `--no-bars` keeps percentage values, `--no-color` disables color, and `--plain` uses ASCII.

### Keyboard controls

| Key | Action |
| --- | --- |
| `1`–`7` | Overview, GPU, CPU, RAM, users, storage, network |
| `f` / `g` / `b` | Toggle full detail, graphs, or percentage bars |
| `←` / `→` or `h` / `l` | Scroll the focused process table |
| `Shift` + `←` / `→` | Scroll 32 columns at a time |
| `Home` / `End` | Jump to the first or last column (`0` also goes home) |
| `Tab` | Switch process tables in the overview |
| `q` / `Ctrl+C` | Quit and restore the terminal |

Graphs refresh every second by default and retain 60 samples. Set the interval with `-i` and the history length with `--history`. Smaller terminals use sparklines. PID and owner stay visible while process tables scroll where the terminal has room.

On Windows, a one-shot report measures activity during startup. Use `sysinfo -i 1` for a longer sample. Windows supplies load averages through a background counter, so one-shot reports show them as unavailable.

On macOS, snapshots use a 0.2-second sampling window by default; live mode refreshes every second. Use `-i 1` for a longer snapshot sample. Hardware and GPU collectors use native macOS APIs, with command-line fallbacks when those APIs are unavailable.

## GPU metrics

| Platform | Source | Device readings | Process readings |
| --- | --- | --- | --- |
| **Linux** | NVIDIA NVML or `nvidia-smi` | Activity, VRAM, temperature, power | Activity and VRAM on supported NVIDIA drivers |
| **macOS** | Native IOKit accelerator statistics and Metal clients | Activity, dedicated VRAM on supported Intel/AMD GPUs, and in-use unified GPU memory on Apple Silicon | GPU activity for visible Metal clients with consecutive samples |
| **Windows** | WDDM performance counters and DXGI | Busiest-engine activity, dedicated VRAM, shared GPU RAM, and NVIDIA temperature and power on identifiable adapters | Engine activity, dedicated VRAM, and shared GPU RAM |

GPU data depends on the driver and permissions. Linux lists other GPU hardware in inventory. Per-process GPU memory is unavailable through the macOS collector. GPU temperature and power are shown where the backend reports them. Unavailable readings display as `—`.

Apple Silicon shares physical RAM between CPU and GPU. The GPU table shows the driver's **in-use GPU memory** against physical RAM, with a matching history graph. This is neither total system RAM usage nor a dedicated VRAM capacity or GPU allocation limit. Driver reservation counters are excluded. JSON retains `null` for dedicated VRAM and exposes GPU usage as `shared_memory_bytes`, with `memory_kind: "unified"` and `unified_memory_total_bytes` for the physical RAM denominator. If the driver does not expose in-use memory, usage stays unavailable.

<details>
<summary><strong>Metric definitions and caching</strong></summary>

- **CPU.** Percentages use the whole machine’s logical CPU capacity. With `--cpu-per-core`, 100% is one logical CPU. CPU graphs always use whole-machine capacity.
- **RAM.** Process memory uses resident set size (RSS) relative to physical RAM. Shared pages can appear under several processes.
- **GPU.** GPU activity and memory allocation are separate readings. Windows activity uses the busiest engine. Summed activity can overlap across processes. Shared GPU RAM is tracked separately from dedicated VRAM where available.
- **Network.** Graphs show bytes per second. Utilization percentages use the reported link speed where available.
- **Cache.** Hardware inventory is cached for five minutes. Live startup may briefly show a labeled recent snapshot. Use `--refresh` to bypass existing caches or `--no-cache` to disable cache reads and writes.

</details>

## Development

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python sysinfo --no-cache --json
```

GitHub Actions runs the tests and installer smoke checks on Linux, macOS, and Windows. GPU collector tests use hardware-independent fixtures.

## Releases

CI publishes tested revisions of `main` with six platform archives, SHA-256 checksums, source archives, and release notes grouped by change type. If `main` supersedes a run whose workflow files differ, a later passing run releases its changes. A `feat:` commit bumps the minor version, a breaking-change marker such as `feat!:` or `BREAKING CHANGE:` bumps the major version, and other commits bump the patch version. Use a `Release-Note:` line in the commit body to add a user-facing detail.

Starting with `v0.1.3`, GitHub signs an immutable release attestation covering the tag, commit, and uploaded files. Each release also includes a signed Sigstore build provenance bundle for the platform archives, the platform installers when included, and `SHA256SUMS`.

```bash
gh release verify --repo ahnafnafee/sysinfo
```

To verify a local download, run `gh release verify-asset TAG FILE --repo ahnafnafee/sysinfo` with the version tag and archive path.

## License

Licensed under the [GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0-only`).
