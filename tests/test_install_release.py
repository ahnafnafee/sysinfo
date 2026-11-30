"""Exercise the piped Unix installer using local release archives."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest


INSTALLER = Path(__file__).resolve().parents[1] / "install-release.sh"


@unittest.skipIf(os.name == "nt", "Unix shell installer")
class UnixReleaseInstallerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="sysinfo installer test ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.assets = self.root / "assets"
        self.bin = self.root / "bin"
        self.prefix = self.root / "install location"
        self.assets.mkdir()
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                        TEST_ASSETS=str(self.assets), TEST_SYSTEM="Darwin", TEST_MACHINE="arm64")
        self.script("uname", 'case "$1" in -s) echo "$TEST_SYSTEM";; -m) echo "$TEST_MACHINE";; esac')
        self.script("curl", '''
output=
url=
while [ "$#" -gt 0 ]; do
    case "$1" in
        -o) output=$2; shift 2 ;;
        https://*) url=$1; shift ;;
        *) shift ;;
    esac
done
case "$url" in
    */latest) printf '%s/tag/v0.1.2' "${url%/latest}" ;;
    *) cp "$TEST_ASSETS/${url##*/}" "$output" ;;
esac
''')
        # Use the host's real checksum implementation for either simulated OS.
        if not shutil.which("sha256sum"):
            self.script("sha256sum", 'exec shasum -a 256 "$@"')
        if not shutil.which("shasum"):
            self.script("shasum", 'shift 2; exec sha256sum "$@"')

    def script(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)

    def archive(self, platform="macos", arch="arm64", *, version="v0.1.2", runtime=False):
        name = f"sysinfo-v0.1.2-{platform}-{arch}"
        package = self.root / name
        package.mkdir()
        binary = package / "sysinfo"
        binary.write_text(f"#!/bin/sh\nprintf 'sysinfo {version}\\n'\n", encoding="utf-8")
        binary.chmod(0o755)
        if runtime:
            bundled = package / "sysinfo-runtime-v0.1.2"
            bundled.mkdir()
            (bundled / "runtime.dat").write_bytes(b"bundled runtime")
            (bundled / "runtime-link").symlink_to("runtime.dat")
        (package / "LICENSE").write_text("app license", encoding="utf-8")
        notices = package / "third-party-licenses"
        notices.mkdir()
        (notices / "Python.txt").write_text("Python license", encoding="utf-8")
        archive = self.assets / f"{name}.tar.gz"
        with tarfile.open(archive, "w:gz") as output:
            output.add(package, arcname=name)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (self.assets / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
        return archive

    def run_installer(self, *args):
        # Supplying the source on stdin matches curl | sh, including upgrade runs.
        return subprocess.run(["sh", "-s", "--", "--prefix", str(self.prefix), *args],
                              input=INSTALLER.read_text(), env=self.env,
                              text=True, capture_output=True, timeout=15)

    def test_platforms_and_architecture_aliases(self):
        for system, platform in (("Darwin", "macos"), ("Linux", "linux")):
            for machine, arch in (("arm64", "arm64"), ("aarch64", "arm64"),
                                  ("x86_64", "x64"), ("amd64", "x64")):
                with self.subTest(system=system, machine=machine):
                    if not (self.assets / f"sysinfo-v0.1.2-{platform}-{arch}.tar.gz").exists():
                        self.archive(platform, arch)
                    self.env.update(TEST_SYSTEM=system, TEST_MACHINE=machine)
                    result = self.run_installer("--version", "v0.1.2")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    installed = self.prefix / "bin/sysinfo"
                    self.assertEqual(subprocess.check_output([str(installed)], text=True), "sysinfo v0.1.2\n")
                    self.assertEqual((self.prefix / "share/sysinfo/third-party-licenses/Python.txt").read_text(),
                                     "Python license")
                    self.assertFalse(list(installed.parent.glob(".sysinfo.*")))

    def test_latest_install_and_explicit_upgrade(self):
        self.archive()
        for args in ((), ("--version", "v0.1.2")):
            result = self.run_installer(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Installed sysinfo v0.1.2", result.stdout)

    def test_checksum_failure_preserves_existing_executable(self):
        archive = self.archive()
        archive.write_bytes(archive.read_bytes() + b"tampered")
        installed = self.prefix / "bin/sysinfo"
        installed.parent.mkdir(parents=True)
        installed.write_text("previous executable")
        result = self.run_installer("--version", "v0.1.2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("checksum did not match", result.stderr)
        self.assertEqual(installed.read_text(), "previous executable")

    def test_macos_bundled_runtime_install_and_reinstall(self):
        self.archive(runtime=True)
        installed = self.prefix / "bin/sysinfo"
        installed.parent.mkdir(parents=True)
        installed.write_text("old single-file installation")
        previous = None
        for _ in range(2):
            result = self.run_installer("--version", "v0.1.2")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(installed.is_symlink())
            target = installed.resolve()
            runtime = target.parent / "sysinfo-runtime-v0.1.2"
            self.assertEqual((runtime / "runtime-link").read_bytes(), b"bundled runtime")
            self.assertTrue((runtime / "runtime-link").is_symlink())
            self.assertEqual(subprocess.check_output([str(installed)], text=True), "sysinfo v0.1.2\n")
            if previous is not None:
                self.assertNotEqual(previous, target)
                self.assertTrue(previous.exists(), "Running dashboards still need their previous runtime")
            previous = target

    def test_failed_macos_publication_removes_partial_runtime(self):
        self.archive(runtime=True)
        self.script("mv", "exit 1")
        result = self.run_installer("--version", "v0.1.2")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list((self.prefix / "share/sysinfo/releases").iterdir()), [])
        self.assertFalse(list((self.prefix / "bin").iterdir()))

    def test_interrupt_after_publication_preserves_active_runtime(self):
        self.archive(runtime=True)
        self.script("mv", '/bin/mv "$@"\nkill -TERM "$PPID"')
        result = self.run_installer("--version", "v0.1.2")
        self.assertNotEqual(result.returncode, 0)
        installed = self.prefix / "bin/sysinfo"
        self.assertTrue(installed.is_symlink())
        self.assertTrue(installed.resolve().is_file())
        self.assertEqual(subprocess.check_output([str(installed)], text=True), "sysinfo v0.1.2\n")

    @unittest.skipUnless(sys.platform == "darwin" and os.environ.get("SYSINFO_TEST_MACOS_ARCHIVE"),
                         "A built macOS archive is supplied by release CI")
    def test_native_macos_archive(self):
        source = Path(os.environ["SYSINFO_TEST_MACOS_ARCHIVE"]).resolve()
        tag = source.name.split("-")[1]
        self.env["TEST_MACHINE"] = "arm64" if source.name.endswith("-arm64.tar.gz") else "x86_64"
        shutil.copy2(source, self.assets / source.name)
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        (self.assets / "SHA256SUMS").write_text(f"{digest}  {source.name}\n")
        installed = self.prefix / "bin/sysinfo"
        installed.parent.mkdir(parents=True)
        installed.write_text("old single-file installation")
        for _ in range(2):
            result = self.run_installer("--version", tag)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(installed.is_symlink())
            self.assertEqual(subprocess.check_output([str(installed), "--version"], text=True).strip(),
                             f"sysinfo {tag}")
        snapshot = subprocess.check_output([str(installed), "--no-cache", "--json"], text=True, timeout=30)
        self.assertGreater(json.loads(snapshot)["memory"]["total_bytes"], 0)

    def test_invalid_macos_runtime_preserves_previous_install(self):
        self.archive(runtime=True, version="v0.0.0")
        installed = self.prefix / "bin/sysinfo"
        installed.parent.mkdir(parents=True)
        installed.write_text("previous executable")
        result = self.run_installer("--version", "v0.1.2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("version check", result.stderr)
        self.assertEqual(installed.read_text(), "previous executable")
        self.assertEqual(list((self.prefix / "share/sysinfo/releases").iterdir()), [])

    def test_version_failure_does_not_install(self):
        self.archive(version="v0.0.0")
        result = self.run_installer("--version", "v0.1.2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("executable failed its version check", result.stderr)
        self.assertNotIn("glibc", result.stderr)
        self.assertFalse(self.prefix.exists())

    def test_directory_destination_is_rejected(self):
        self.archive()
        installed = self.prefix / "bin/sysinfo"
        installed.mkdir(parents=True)
        result = self.run_installer("--version", "v0.1.2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is a directory", result.stderr)
        self.assertEqual(list(installed.iterdir()), [])

    def test_unsupported_platform_and_architecture(self):
        for system, machine, message in (("FreeBSD", "x86_64", "requires Linux or macOS"),
                                         ("Darwin", "ppc", "unsupported macos architecture")):
            with self.subTest(system=system, machine=machine):
                self.env.update(TEST_SYSTEM=system, TEST_MACHINE=machine)
                result = self.run_installer("--version", "v0.1.2")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.prefix.exists())


if __name__ == "__main__":
    unittest.main()
