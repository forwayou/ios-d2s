#!/usr/bin/env python3
"""Tests for idempotent application of required D2S patch hunks."""

import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.ci.apply_d2s_patch_series import (
    PatchApplyError,
    added_lines_are_present,
    apply_required_patch,
    apply_series,
    known_aggregate_equivalent,
    known_overlay_equivalent,
    overlay_paths_from_manifest,
    patch_hunks,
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

ORDERED_FIRST = b"""diff --git a/board.txt b/board.txt
--- a/board.txt
+++ b/board.txt
@@ -1 +1 @@
-base
+staged
"""

ORDERED_SECOND = b"""diff --git a/board.txt b/board.txt
--- a/board.txt
+++ b/board.txt
@@ -1 +1 @@
-staged
+final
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

    def test_verifies_added_lines_when_non_overlay_context_changed(self):
        (self.root / "board.txt").write_text(
            "different context\nafter one\nmiddle\nafter two\n"
        )
        status = apply_required_patch(self.root, PATCH, "0131-d2s-test.patch")
        self.assertEqual(status, "CONTENT_VERIFIED")

    def test_accepts_aggregated_d2s_exec_environment_implementation(self):
        path = self.root / "bsd/kern/kern_exec.c"
        path.parent.mkdir(parents=True)
        path.write_text(
            'if (PE_parse_boot_argn("d2senv", rule, sizeof(rule)))\n'
            "d2s_files_wait(20000)\n"
            "hakios_mali_ready()\n"
            "while (pos < n && rule[pos] != ',')\n"
            'static const char dyld_insert[] = "DYLD_INSERT_LIBRARIES=";\n'
            "bool done = d2s_files_wait(15000);\n"
            "vnode_lookup(one, 0, &vp, vfs_context_current()) != 0\n"
            "int error = exec_add_user_string(imgp, CAST_USER_ADDR_T(var), UIO_SYSSPACE, TRUE);\n"
            "imgp->ip_argspace -= ptr_size;\n"
            "imgp->ip_envc++;\n"
            "error = d2s_exec_env(imgp, new_ptr_size);\n"
            "goto bad;\n"
        )
        hunk = b"""diff --git a/bsd/kern/kern_exec.c b/bsd/kern/kern_exec.c
--- a/bsd/kern/kern_exec.c
+++ b/bsd/kern/kern_exec.c
@@ -1,2 +1,4 @@
 context
+static int
+d2s_exec_env(struct image_params *imgp, int ptr_size)
 end
"""
        self.assertTrue(
            known_aggregate_equivalent(
                self.root,
                "0133-d2s-boot-files-and-env.patch",
                "bsd/kern/kern_exec.c",
                hunk,
            )
        )
        self.assertEqual(
            apply_required_patch(
                self.root, hunk, "0133-d2s-boot-files-and-env.patch"
            ),
            "CONTENT_VERIFIED",
        )

    def test_apply_series_runs_only_required_d2s_patches_in_order(self):
        patch_dir = self.root / "d2s-patches"
        patch_dir.mkdir()
        (patch_dir / "0125-d2s-first.patch").write_bytes(ORDERED_FIRST)
        (patch_dir / "0126-d2s-second.patch").write_bytes(ORDERED_SECOND)
        (self.root / "board.txt").write_text("base\n")
        overlay_file = self.root / "overlay.txt"
        overlay_file.write_text("verified overlay\n")
        digest = hashlib.sha256(overlay_file.read_bytes()).hexdigest()
        manifest = self.root / "overlay-manifest.txt"
        manifest.write_text(f"{digest}  overlay.txt\n")
        status = self.root / "patch-status.txt"

        apply_series(
            self.root,
            patch_dir,
            {"0125-d2s-first.patch", "0126-d2s-second.patch"},
            status,
            manifest,
        )

        self.assertEqual((self.root / "board.txt").read_text(), "final\n")
        self.assertEqual(
            status.read_text(),
            "APPLIED 0125-d2s-first.patch\nAPPLIED 0126-d2s-second.patch\n",
        )

    def test_apply_series_rejects_non_d2s_patch_before_applying_anything(self):
        patch_dir = self.root / "d2s-patches"
        patch_dir.mkdir()
        (patch_dir / "0125-d2s-first.patch").write_bytes(ORDERED_FIRST)
        (patch_dir / "0003-sweet-board.patch").write_bytes(b"not a patch")
        (self.root / "board.txt").write_text("base\n")
        overlay_file = self.root / "overlay.txt"
        overlay_file.write_text("verified overlay\n")
        digest = hashlib.sha256(overlay_file.read_bytes()).hexdigest()
        manifest = self.root / "overlay-manifest.txt"
        manifest.write_text(f"{digest}  overlay.txt\n")
        status = self.root / "patch-status.txt"

        with self.assertRaisesRegex(PatchApplyError, "unexpected=.*0003-sweet-board"):
            apply_series(
                self.root,
                patch_dir,
                {"0125-d2s-first.patch"},
                status,
                manifest,
            )

        self.assertEqual((self.root / "board.txt").read_text(), "base\n")
        self.assertFalse(status.exists())

    def test_rejects_aggregate_missing_exec_environment_features(self):
        path = self.root / "bsd/kern/kern_exec.c"
        path.parent.mkdir(parents=True)
        path.write_text("d2s_exec_env\n")
        hunk = b"""diff --git a/bsd/kern/kern_exec.c b/bsd/kern/kern_exec.c
--- a/bsd/kern/kern_exec.c
+++ b/bsd/kern/kern_exec.c
@@ -1,2 +1,4 @@
 context
+static int
+d2s_exec_env(struct image_params *imgp, int ptr_size)
 end
"""
        with self.assertRaisesRegex(PatchApplyError, "neither applicable nor"):
            apply_required_patch(
                self.root, hunk, "0133-d2s-boot-files-and-env.patch"
            )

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

    def test_all_repository_d2s_overlay_hunks_are_content_verified(self):
        repository = Path(__file__).resolve().parents[2]
        overlay = repository / "xnu/d2s"
        overlay_paths = {
            path.relative_to(overlay).as_posix()
            for path in overlay.rglob("*")
            if path.is_file()
        }
        patches = sorted((repository / "xnu/patches").glob("*-d2s-*.patch"))
        checked = 0
        for patch in patches:
            for path, hunk in patch_hunks(patch.read_bytes(), patch.name):
                if path not in overlay_paths:
                    continue
                checked += 1
                self.assertTrue(
                    added_lines_are_present(overlay, path, hunk)
                    or known_overlay_equivalent(overlay, patch.name, path, hunk),
                    f"{patch.name} has an unverified overlay hunk for {path}",
                )
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
