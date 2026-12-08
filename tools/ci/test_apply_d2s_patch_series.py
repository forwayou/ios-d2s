#!/usr/bin/env python3
"""Tests for idempotent application of required D2S patch hunks."""

import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.ci.apply_d2s_patch_series import (
    PatchApplyError,
    apply_required_patch,
    overlay_paths_from_manifest,
)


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

    def test_accepts_overlay_hunk_only_when_manifest_hash_matches(self):
        overlay_file = self.root / "board.txt"
        overlay_file.write_text("later D2S implementation\n")
        digest = hashlib.sha256(overlay_file.read_bytes()).hexdigest()
        manifest = self.root / "overlay-manifest.txt"
        manifest.write_text(f"{digest}  board.txt\n")
        paths = overlay_paths_from_manifest(self.root, manifest)
        self.assertEqual(
            apply_required_patch(self.root, PATCH, "0125-d2s-test.patch", paths),
            "OVERLAY_VERIFIED",
        )

        manifest.write_text(f"{'0' * 64}  board.txt\n")
        with self.assertRaisesRegex(PatchApplyError, "differs from its manifest"):
            overlay_paths_from_manifest(self.root, manifest)


if __name__ == "__main__":
    unittest.main()
