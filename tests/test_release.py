"""Cover the automatic version numbering rules."""

import hashlib
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest

release = runpy.run_path(str(Path(__file__).resolve().parents[1] / ".github/scripts/release.py"))
bump = release["bump"]


class ReleaseVersionTests(unittest.TestCase):
    def test_patch_is_default(self):
        self.assertEqual(bump((0, 1, 2), ["docs: update README", "fix(cli): handle errors"]), (0, 1, 3))

    def test_feat_bumps_minor(self):
        self.assertEqual(bump((0, 1, 2), ["Merge pull request #5", "feat(cli): add a view"]), (0, 2, 0))

    def test_breaking_markers_take_precedence(self):
        for message in ("fix(cli)!: remove flag", "fix: remove flag\n\nBREAKING CHANGE: flag removed",
                        "docs: remove flag\n\nBREAKING-CHANGE: flag removed"):
            with self.subTest(message=message):
                self.assertEqual(bump((0, 1, 2), ["feat: add view", message]), (1, 0, 0))


class ReleaseAssetTests(unittest.TestCase):
    def test_requires_every_target_and_writes_checksums(self):
        tag = "v0.1.2"
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with self.assertRaisesRegex(SystemExit, "Missing release assets"):
                release["package_files"](directory, tag)
            for os_name, arch in release["TARGET_RUNNERS"]:
                filename = release["archive_name"](tag, os_name, arch)
                (directory / filename).write_bytes(filename.encode())
            for installer in release["INSTALLER_SOURCES"]:
                (directory / installer).write_bytes(installer.encode())
            archives = release["package_files"](directory, tag)
            self.assertEqual(len(archives), 9)
            lines = (directory / "SHA256SUMS").read_text().splitlines()
            self.assertEqual({line.split("  ", 1)[1] for line in lines}, {f.name for f in archives[:-1]})
            for line in lines:
                digest, filename = line.split("  ", 1)
                self.assertEqual(digest, hashlib.sha256(filename.encode()).hexdigest())
            self.assertEqual(release["package_files"](directory, tag, verify=True), archives)
            archives[0].write_bytes(b"changed")
            with self.assertRaisesRegex(SystemExit, "changed after"):
                release["package_files"](directory, tag, verify=True)


class ReleaseNotesTests(unittest.TestCase):
    def test_notes_group_changes_and_link_to_downloads_and_verification(self):
        repo = "https://github.com/ahnafnafee/sysinfo"
        sha = "0123456789abcdef0123456789abcdef01234567"
        notes = release["release_notes"]("v0.1.3", "v0.1.2", repo, [
            (sha, "feat(cli): Export metrics\n\nRelease-Note: JSON includes GPU activity."),
            (sha, "fix: Correct a label\n\nBREAKING CHANGE: Old flag removed"),
            (sha, "docs: Fix install steps"),
        ])
        self.assertIn("## Features\n\n- Export metrics", notes)
        self.assertIn("  - JSON includes GPU activity.", notes)
        self.assertIn("## Breaking changes\n\n- Correct a label", notes)
        self.assertIn("## Documentation\n\n- Fix install steps", notes)
        self.assertIn(f"{repo}/commit/{sha}", notes)
        self.assertIn(f"{repo}/releases/download/v0.1.3/sysinfo-v0.1.3-windows-arm64.zip", notes)
        self.assertIn("gh release verify v0.1.3 --repo ahnafnafee/sysinfo", notes)
        self.assertIn(f"{repo}/releases/download/v0.1.3/install-sysinfo.ps1", notes)
        self.assertIn(f"curl -fsSL {repo}/releases/download/v0.1.3/install-sysinfo.sh | sh", notes)
        self.assertIn("On Linux and macOS:", notes)
        self.assertIn("brew install ahnafnafee/sysinfo/sysinfo", notes)
        self.assertIn(f"{repo}/compare/v0.1.2...v0.1.3", notes)


if __name__ == "__main__":
    unittest.main()
