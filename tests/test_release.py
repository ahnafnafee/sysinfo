"""Cover the automatic version numbering rules."""

from pathlib import Path
import runpy
import unittest

bump = runpy.run_path(str(Path(__file__).resolve().parents[1] / ".github/scripts/release.py"))["bump"]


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


if __name__ == "__main__":
    unittest.main()
