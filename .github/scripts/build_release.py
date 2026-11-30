"""Build and smoke-test a standalone executable on the target OS and CPU."""

import argparse
from importlib import metadata
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory

from release import STABLE_TAG, TARGET_RUNNERS, archive_name


ROOT = Path(__file__).resolve().parents[2]
RUNTIME_PACKAGES = ("rich", "psutil", "nvidia-ml-py", "markdown-it-py", "mdurl", "pygments", "pyinstaller")


def copy_notices(destination):
    stdlib = Path(sysconfig.get_path("stdlib"))
    for path in (stdlib / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE.txt"):
        if path.is_file():
            destination.mkdir()
            shutil.copy2(path, destination / "Python.txt")
            break
    for name in RUNTIME_PACKAGES:
        try:
            package = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        for entry in package.files or []:
            if not any(part.endswith(".dist-info") for part in entry.parts):
                continue
            if entry.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                target = destination / name
                target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(package.locate_file(entry), target / entry.name)
        if name == "nvidia-ml-py":
            # This wheel carries its notice in the source header.
            lines = []
            with package.locate_file("pynvml.py").open(encoding="utf-8") as source:
                for line in source:
                    if not line.startswith("#"):
                        break
                    if line.rstrip() != "#####":
                        lines.append(line.removeprefix("#").removeprefix(" ").rstrip())
            target = destination / name
            target.mkdir(parents=True, exist_ok=True)
            (target / "LICENSE").write_text("\n".join(lines) + "\n", encoding="utf-8")


def smoke_test(binary, tag, work, os_name):
    output = subprocess.check_output([str(binary), "--version"], cwd=work, encoding="utf-8", timeout=30).strip()
    if output != f"sysinfo {tag}":
        raise RuntimeError(f"Unexpected version output {output!r}")
    cli = [str(binary), "--no-cache", "-i", "0.2"]
    raw = subprocess.check_output([*cli, "--json"], cwd=work, encoding="utf-8", timeout=45)
    data = json.loads(raw)
    expected_os = {"macos": "macOS", "windows": "Windows"}.get(os_name)
    if (not data["system"]["logical_cpus"] or not data["memory"]["total_bytes"] or not data["processes"]
            or not {"gpus", "filesystems", "network", "users"} <= data.keys()
            or (expected_os and not data["system"]["os"].startswith(expected_os))):
        raise RuntimeError("Standalone executable returned an incomplete system snapshot")
    subprocess.run([*cli, "--full", "--plain"], cwd=work, stdout=subprocess.DEVNULL, check=True, timeout=45)
    print(f"Verified {output} on {platform.system()} {platform.machine()}", flush=True)


def build(tag, os_name, arch, output):
    machine = platform.machine().lower()
    native_arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    native_os = {"darwin": "macos"}.get(sys.platform, sys.platform)
    native_os = "windows" if native_os == "win32" else native_os
    if (native_os, native_arch) != (os_name, arch):
        raise SystemExit(f"Expected {os_name}/{arch}, running on {native_os}/{native_arch}")

    output.mkdir(parents=True, exist_ok=True)
    filename = archive_name(tag, os_name, arch)
    format_name = "zip" if os_name == "windows" else "gztar"
    archive_root = filename.removesuffix(".zip" if os_name == "windows" else ".tar.gz")
    with TemporaryDirectory(prefix="sysinfo-build-") as directory:
        work = Path(directory)
        entry = work / "sysinfo.py"
        shutil.copy2(ROOT / "sysinfo", entry)
        (work / "sysinfo_build_version.py").write_text(f"VERSION = {tag!r}\n", encoding="utf-8")
        layout = ["--onedir", "--contents-directory", f"sysinfo-runtime-{tag}"] if os_name in {"windows", "macos"} else ["--onefile"]
        subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", *layout, "--console",
                        "--noupx", "--name", "sysinfo", "--paths", str(ROOT), "--paths", str(work),
                        "--distpath", str(work / "dist"), "--specpath", str(work), "--workpath", str(work / "build"),
                        str(entry)], check=True, cwd=work)
        name = "sysinfo.exe" if os_name == "windows" else "sysinfo"
        package = work / archive_root
        binary = package / name
        if os_name in {"windows", "macos"}:
            (work / "dist" / "sysinfo").rename(package)
        else:
            package.mkdir()
            shutil.copy2(work / "dist" / name, binary)
        smoke_test(binary, tag, work, os_name)
        shutil.copy2(ROOT / "LICENSE", package)
        copy_notices(package / "third-party-licenses")
        shutil.make_archive(str(output / archive_root), format_name, root_dir=work, base_dir=archive_root)
    print(f"Built {output / filename}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", required=True)
    parser.add_argument("--os", required=True)
    parser.add_argument("--arch", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not STABLE_TAG.fullmatch(args.tag) or (args.os, args.arch) not in TARGET_RUNNERS:
        parser.error("expected a stable version tag and a supported target")
    build(args.tag, args.os, args.arch, args.output.resolve())


if __name__ == "__main__":
    main()
