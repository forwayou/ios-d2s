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
        overlay_file.write_text("before one\nafter one\nbefore two\nafter two\n")
        digest = hashlib.sha256(overlay_file.read_bytes()).hexdigest()
        manifest = self.root / "overlay-manifest.txt"
        manifest.write_text(f"{digest}  board.txt\n")
        paths = overlay_paths_from_manifest(self.root, manifest)
        self.assertEqual(
            apply_required_patch(self.root, PATCH, "0125-d2s-test.patch", paths),
            "OVERLAY_EQUIVALENT",
        )

        manifest.write_text(f"{'0' * 64}  board.txt\n")
        with self.assertRaisesRegex(PatchApplyError, "differs from its manifest"):
            overlay_paths_from_manifest(self.root, manifest)

    def test_rejects_manifest_file_when_added_patch_lines_are_missing(self):
        overlay_file = self.root / "board.txt"
        overlay_file.write_text("later D2S implementation\n")
        digest = hashlib.sha256(overlay_file.read_bytes()).hexdigest()
        manifest = self.root / "overlay-manifest.txt"
        manifest.write_text(f"{digest}  board.txt\n")
        paths = overlay_paths_from_manifest(self.root, manifest)
        with self.assertRaisesRegex(PatchApplyError, "verified in the D2S overlay"):
            apply_required_patch(self.root, PATCH, "0125-d2s-test.patch", paths)

    def test_accepts_explicit_d2s_framebuffer_equivalent(self):
        path = self.root / "iokit/Kernel/arm/SweetFramebuffer.cpp"
        path.parent.mkdir(parents=True)
        path.write_text(
            "#if defined(D2S)\n"
            "\t\tif (step == 0) {\n"
            "\t\t\tfb->fFadeStep = 7;\n"
            "\t\t\tmemset((void *)fb->fPixels, 0, (size_t)fb->fHeight * fb->fRowBytes);\n"
            "\t\t}\n"
            "\t\tIOLockUnlock(fb->fLock);\n"
            "\t\tsender->setTimeoutUS(SWEET_FB_VSYNC_US);\n"
            "\t\treturn;\n"
            "#endif\n"
        )
        hunk = b"""diff --git a/iokit/Kernel/arm/SweetFramebuffer.cpp b/iokit/Kernel/arm/SweetFramebuffer.cpp
--- a/iokit/Kernel/arm/SweetFramebuffer.cpp
+++ b/iokit/Kernel/arm/SweetFramebuffer.cpp
@@ -1,2 +1,5 @@
 context
+#if defined(D2S)
+\tstep = 7;
+#endif
 end
"""
        self.assertEqual(
            apply_required_patch(
                self.root,
                hunk,
                "0125-d2s-note10-board.patch",
                {"iokit/Kernel/arm/SweetFramebuffer.cpp"},
            ),
            "OVERLAY_EQUIVALENT",
        )

    def test_rejects_unrecognized_framebuffer_overlay_variant(self):
        path = self.root / "iokit/Kernel/arm/SweetFramebuffer.cpp"
        path.parent.mkdir(parents=True)
        path.write_text("unrelated\n")
        hunk = b"""diff --git a/iokit/Kernel/arm/SweetFramebuffer.cpp b/iokit/Kernel/arm/SweetFramebuffer.cpp
--- a/iokit/Kernel/arm/SweetFramebuffer.cpp
+++ b/iokit/Kernel/arm/SweetFramebuffer.cpp
@@ -1,2 +1,5 @@
 context
+#if defined(D2S)
+\tstep = 7;
+#endif
 end
"""
        with self.assertRaisesRegex(PatchApplyError, "verified in the D2S overlay"):
            apply_required_patch(
                self.root,
                hunk,
                "0125-d2s-note10-board.patch",
                {"iokit/Kernel/arm/SweetFramebuffer.cpp"},
            )

    def test_accepts_explicit_d2s_touch_status_equivalent(self):
        path = self.root / "bsd/dev/a5xelte_touch.c"
        path.parent.mkdir(parents=True)
        path.write_text(
            '#if defined(D2S)\n\t(void)PE_parse_boot_argn("d2sfb_scale", &s8ts_scale, sizeof(s8ts_scale));\n'
            "\t/* sec_ts: 0x20 = application mode, 0x10 = boot loader. Report, do not\n"
            "\t * stop: the loader probe logs the same read before XNU. */\n"
            "\tif (!s8ts_cmd_read(0x55, b, 1)) {                      /* BOOT_STATUS */\n"
            "#else\n"
            "\tif (!s8ts_cmd_read(0x55, b, 1) || b[0] != 0x20) {     /* BOOT_STATUS */\n"
            "#endif\n"
            '\tprintf("S8 TOUCH: S6SY771 boot status %#x (0x20 = app mode)\\n", b[0]);\n'
        )
        hunk = b"""diff --git a/bsd/dev/a5xelte_touch.c b/bsd/dev/a5xelte_touch.c
--- a/bsd/dev/a5xelte_touch.c
+++ b/bsd/dev/a5xelte_touch.c
@@ -1,2 +1,7 @@
 context
+#if defined(D2S)
+/* S6SY771 reports a different boot status; only require the read. */
+if (!s8ts_cmd_read(0x55, b, 1)) {                      /* BOOT_STATUS */
+#else
+#endif
 end
"""
        self.assertEqual(
            apply_required_patch(
                self.root,
                hunk,
                "0125-d2s-note10-board.patch",
                {"bsd/dev/a5xelte_touch.c"},
            ),
            "OVERLAY_EQUIVALENT",
        )

    def test_rejects_unrecognized_d2s_touch_status_variant(self):
        path = self.root / "bsd/dev/a5xelte_touch.c"
        path.parent.mkdir(parents=True)
        path.write_text("unrelated\n")
        hunk = b"""diff --git a/bsd/dev/a5xelte_touch.c b/bsd/dev/a5xelte_touch.c
--- a/bsd/dev/a5xelte_touch.c
+++ b/bsd/dev/a5xelte_touch.c
@@ -1,2 +1,7 @@
 context
+#if defined(D2S)
+/* S6SY771 reports a different boot status; only require the read. */
+if (!s8ts_cmd_read(0x55, b, 1)) {                      /* BOOT_STATUS */
+#else
+#endif
 end
"""
        with self.assertRaisesRegex(PatchApplyError, "verified in the D2S overlay"):
            apply_required_patch(
                self.root,
                hunk,
                "0125-d2s-note10-board.patch",
                {"bsd/dev/a5xelte_touch.c"},
            )


if __name__ == "__main__":
    unittest.main()
