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
            with self.assertRaisesRegex(SystemExit, "Missing release archives"):
                release["package_files"](directory, tag)
            for os_name, arch in release["TARGET_RUNNERS"]:
                filename = release["archive_name"](tag, os_name, arch)
                (directory / filename).write_bytes(filename.encode())
            archives = release["package_files"](directory, tag)
            self.assertEqual(len(archives), 7)
            lines = (directory / "SHA256SUMS").read_text().splitlines()
            self.assertEqual({line.split("  ", 1)[1] for line in lines}, {f.name for f in archives[:-1]})
            for line in lines:
                digest, filename = line.split("  ", 1)
                self.assertEqual(digest, hashlib.sha256(filename.encode()).hexdigest())


if __name__ == "__main__":
    unittest.main()
