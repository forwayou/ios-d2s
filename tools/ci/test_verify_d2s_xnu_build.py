#!/usr/bin/env python3
"""Focused tests for the D2S XNU artifact verifier."""

import hashlib
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("verify_d2s_xnu_build.py")


class VerifyD2SXNUBuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.xnu = self.root / "xnu"
        self.objects = self.root / "objects"
        self.kernel = self.root / "kernel.development.a5xelte"
        self.out = self.root / "out"
        self.overlay_source = self.root / "overlay-source"
        self.overlay_manifest = self.root / "overlay-manifest.txt"
        self.patch_source = self.root / "patch-source"
        self.required_patches = self.root / "required-patches.txt"
        self.patch_status = self.root / "patch-status.txt"
        (self.xnu / "pexpert/pexpert/arm64").mkdir(parents=True)
        (self.xnu / "bsd/conf").mkdir(parents=True)
        (self.xnu / "iokit/conf").mkdir(parents=True)
        (self.xnu / "bsd/kern").mkdir(parents=True)
        (self.xnu / "bsd/dev").mkdir(parents=True)
        (self.xnu / "iokit/Kernel/arm").mkdir(parents=True)
        (self.xnu / "iokit/Kernel/arm/hid").mkdir(parents=True)
        self.objects.mkdir()
        self.patch_source.mkdir()
        (self.overlay_source / "bsd").mkdir(parents=True)
        (self.overlay_source / "iokit").mkdir(parents=True)

        (self.xnu / "pexpert/pexpert/arm64/A5XELTE.h").write_text(
            "/* Samsung Galaxy Note 10+ SM-N975F, Exynos 9825 */\n"
            "#define D2S 1\n"
            "#define D2S_PMU_PHYS 0x15860000\n"
            "#define D2S_DECON_PHYS 0x19030000\n"
            "#define D2S_SD_PHYS 0x13d00000\n"
            "#define D2S_ALIVE_PHYS 0x15850000\n"
            "#define D2S_TOUCH_HSI2C_PHYS 0x104b0000\n"
        )
        bsd_sources = (
            "bsd/kern/d2s_files.c",
            "bsd/kern/sweet_amfi.c",
            "bsd/dev/d2s_gpu.c",
            "bsd/dev/b2l_hakios_net.c",
            "bsd/dev/b2l_hakios_sta.c",
            "bsd/dev/b2l_hakios_apple80211.c",
            "bsd/dev/b2l_wpa.c",
        )
        iokit_sources = (
            "iokit/Kernel/arm/B2LWifi.cpp",
            "iokit/Kernel/arm/B2LHakiosWLAN.cpp",
            "iokit/Kernel/arm/D2SGPU.cpp",
        )
        hid_sources = (
            "iokit/Kernel/arm/hid/SweetHID.cpp",
            "iokit/Kernel/arm/hid/IOHIDEvent.cpp",
            "iokit/Kernel/arm/hid/IOHIDEventServiceQueue.cpp",
            "iokit/Kernel/arm/hid/IOHIDEventServiceUserClient.cpp",
        )
        (self.xnu / "bsd/conf/files").write_text("\n".join(bsd_sources))
        (self.xnu / "iokit/conf/files").write_text("\n".join(iokit_sources))
        (self.xnu / "iokit/conf/files.arm64").write_text("\n".join(hid_sources))
        for source in bsd_sources + iokit_sources:
            path = self.xnu / source
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("test source\n")
        for source in hid_sources[1:]:
            (self.xnu / source).write_text("test source\n")
        (self.xnu / "iokit/Kernel/arm/hid/IOHIDEventService.h").write_text(
            "test interface\n"
        )
        for name in (
            "B2LWifi.o",
            "D2SGPU.o",
            "a5xelte_touch.o",
            "d2s_files.o",
            "sweet_amfi.o",
            "SweetBattery.o",
            "SweetFramebuffer.o",
            "SweetHID.o",
            "IOHIDEvent.o",
            "IOHIDEventServiceQueue.o",
            "IOHIDEventServiceUserClient.o",
        ):
            (self.objects / name).write_bytes(b"object")
        (self.overlay_source / "bsd/b2l_hakios_net.c").write_text("d2s network\n")
        (self.overlay_source / "iokit/B2LWifi.cpp").write_text("bcm4375 driver\n")
        hid_overlay = self.overlay_source / "iokit/Kernel/arm/hid/SweetHID.cpp"
        hid_overlay.parent.mkdir(parents=True)
        hid_overlay.write_text("D2S HID driver\n")
        for component in ("bsd", "iokit"):
            for source in (self.overlay_source / component).rglob("*"):
                if source.is_file():
                    destination = self.xnu / component / source.relative_to(
                        self.overlay_source / component
                    )
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(source.read_bytes())
        overlay_entries = []
        for component in ("bsd", "iokit"):
            source_dir = self.overlay_source / component
            for source in sorted(path for path in source_dir.rglob("*") if path.is_file()):
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                relative = f"{component}/{source.relative_to(source_dir).as_posix()}"
                overlay_entries.append(f"{digest}  {relative}")
        self.overlay_manifest.write_text("\n".join(overlay_entries) + "\n")
        patch_names = [f"01{number}-d2s-test.patch" for number in range(25, 35)]
        for name in patch_names:
            (self.patch_source / name).write_text("test patch\n")
        self.required_patches.write_text("\n".join(sorted(patch_names)) + "\n")
        self.patch_status.write_text(
            "\n".join(f"APPLIED {name}" for name in sorted(patch_names)) + "\n"
        )
        self.kernel.write_bytes(
            b"\xcf\xfa\xed\xfe"
            + struct.pack("<I", 0x0100000C)
            + b"\0" * 24
            + b"D2S WIFI:\0D2S GPU UC:\0"
        )

    def tearDown(self):
        self.temp.cleanup()

    def run_verifier(self, board_config="A5XELTE"):
        env = os.environ.copy()
        env.update(
            MACOS_VERSION="13.5",
            KERNEL_CONFIG="DEVELOPMENT",
            ARCH_CONFIG="ARM64",
            MACHINE_CONFIG=board_config,
        )
        return subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--xnu",
                str(self.xnu),
                "--objects",
                str(self.objects),
                "--kernel",
                str(self.kernel),
                "--overlay-source",
                str(self.overlay_source),
                "--overlay-manifest",
                str(self.overlay_manifest),
                "--patch-source",
                str(self.patch_source),
                "--required-patches",
                str(self.required_patches),
                "--patch-status",
                str(self.patch_status),
                "--out",
                str(self.out),
            ],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_valid_d2s_build_is_named_and_documented(self):
        result = self.run_verifier()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.out / "kernel.development.d2s").is_file())
        self.assertIn("SM-N975F, d2s, Exynos 9825", (self.out / "BUILD_INFO.txt").read_text())
        self.assertTrue((self.out / "D2S_PATCHES.txt").is_file())
        self.assertTrue((self.out / "D2S_OVERLAY_FILES.txt").is_file())
        self.assertTrue((self.out / "SHA256SUMS").is_file())

    def test_rejects_other_machine_config(self):
        result = self.run_verifier("DREAMLTE")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MACHINE_CONFIG", result.stderr)
        self.assertFalse((self.out / "kernel.development.d2s").exists())

    def test_rejects_kernel_without_d2s_marker(self):
        self.kernel.write_bytes(
            b"\xcf\xfa\xed\xfe"
            + struct.pack("<I", 0x0100000C)
            + b"\0" * 24
        )
        result = self.run_verifier()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("D2S WIFI", result.stderr)
        self.assertFalse((self.out / "kernel.development.d2s").exists())

    def test_rejects_build_missing_d2s_source_object(self):
        (self.objects / "d2s_files.o").unlink()
        result = self.run_verifier()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("d2s_files was not compiled", result.stderr)
        self.assertFalse((self.out / "kernel.development.d2s").exists())

    def test_rejects_build_missing_d2s_hid_object(self):
        (self.objects / "IOHIDEventServiceUserClient.o").unlink()
        result = self.run_verifier()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("iohideventserviceuserclient was not compiled", result.stderr)
        self.assertFalse((self.out / "kernel.development.d2s").exists())

    def test_rejects_missing_d2s_hid_service_interface(self):
        (self.xnu / "iokit/Kernel/arm/hid/IOHIDEventService.h").unlink()
        result = self.run_verifier()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("D2S HID event-service interface", result.stderr)
        self.assertFalse((self.out / "kernel.development.d2s").exists())

    def test_rejects_unregistered_d2s_hid_source(self):
        manifest = self.xnu / "iokit/conf/files.arm64"
        manifest.write_text(
            manifest.read_text().replace(
                "iokit/Kernel/arm/hid/IOHIDEventServiceUserClient.cpp", ""
            )
        )
        result = self.run_verifier()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("D2S HID source is not registered", result.stderr)
        self.assertFalse((self.out / "kernel.development.d2s").exists())

    def test_rejects_unapplied_d2s_patch(self):
        self.patch_status.write_text("APPLIED 0125-d2s-test.patch\n")
        result = self.run_verifier()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not all required D2S patches were applied", result.stderr)
        self.assertFalse((self.out / "kernel.development.d2s").exists())

    def test_accepts_overlay_equivalent_d2s_patch(self):
        names = sorted(self.patch_source.glob("*.patch"))
        self.patch_status.write_text(
            "\n".join(
                f"{'OVERLAY_EQUIVALENT' if index == 0 else 'APPLIED'} {path.name}"
                for index, path in enumerate(names)
            )
            + "\n"
        )
        result = self.run_verifier()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_accepts_content_verified_d2s_patch(self):
        names = sorted(self.patch_source.glob("*.patch"))
        self.patch_status.write_text(
            "\n".join(
                f"{'CONTENT_VERIFIED' if index == 0 else 'APPLIED'} {path.name}"
                for index, path in enumerate(names)
            )
            + "\n"
        )
        result = self.run_verifier()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_changed_overlay_manifest(self):
        self.overlay_manifest.write_text("0" * 64 + "  bsd/b2l_hakios_net.c\n")
        result = self.run_verifier()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("overlay manifest does not match", result.stderr)
        self.assertFalse((self.out / "kernel.development.d2s").exists())

    def test_rejects_changed_staged_overlay_source(self):
        (self.xnu / "iokit/B2LWifi.cpp").write_text("wrong device source\n")
        result = self.run_verifier()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("staged D2S overlay source differs", result.stderr)
        self.assertFalse((self.out / "kernel.development.d2s").exists())


if __name__ == "__main__":
    unittest.main()
