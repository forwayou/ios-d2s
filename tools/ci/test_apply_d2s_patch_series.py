#!/usr/bin/env python3
"""Tests for idempotent application of required D2S patch hunks."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.ci.apply_d2s_patch_series import PatchApplyError, apply_required_patch


PATCH = b"""diff --git a/board.txt b/board.txt
index 1111111..2222222 100644
--- a/board.txt
+++ b/board.txt
@@ -1,2 +1,2 @@
-before one
+after one
 stable
@@ -4,2 +4,2 @@
-before two
+after two
 tail
"""


class ApplyD2SPatchSeriesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        (self.root / "board.txt").write_text(
            "after one\nstable\ngap\nbefore two\ntail\n"
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_applies_missing_hunks_and_accepts_present_hunks(self):
        status = apply_required_patch(self.root, PATCH, "0125-d2s-test.patch")
        self.assertEqual(status, "APPLIED")
        self.assertEqual(
            (self.root / "board.txt").read_text(),
            "after one\nstable\ngap\nafter two\ntail\n",
        )
        status = apply_required_patch(self.root, PATCH, "0125-d2s-test.patch")
        self.assertEqual(status, "ALREADY_APPLIED")

    def test_rejects_hunks_that_are_neither_applicable_nor_present(self):
        (self.root / "board.txt").write_text("unrelated\n")
        with self.assertRaisesRegex(PatchApplyError, "neither applicable nor"):
            apply_required_patch(self.root, PATCH, "0125-d2s-test.patch")
        self.assertEqual((self.root / "board.txt").read_text(), "unrelated\n")


if __name__ == "__main__":
    unittest.main()
