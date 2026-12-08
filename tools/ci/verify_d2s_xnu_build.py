#!/usr/bin/env python3
"""Verify the D2S XNU source, compiled overlay objects, and kernel artifact."""

import argparse
import hashlib
import os
import re
import shutil
import struct
from pathlib import Path


EXPECTED_BOARD = {
    "D2S_PMU_PHYS": "0x15860000",
    "D2S_DECON_PHYS": "0x19030000",
    "D2S_SD_PHYS": "0x13d00000",
    "D2S_ALIVE_PHYS": "0x15850000",
    "D2S_TOUCH_HSI2C_PHYS": "0x104b0000",
}
REQUIRED_D2S_OBJECTS = (
    "b2lwifi",
    "d2sgpu",
    "a5xelte_touch",
    "d2s_files",
    "sweet_amfi",
    "sweetbattery",
    "sweetframebuffer",
    "sweethid",
    "iohidevent",
    "iohideventservicequeue",
    "iohideventserviceuserclient",
)


def fail(message):
    raise SystemExit(f"D2S verification failed: {message}")


def require_file(path, description):
    if not path.is_file():
        fail(f"missing {description}: {path}")


def verify_target(args):
    if os.environ.get("MACOS_VERSION") != "13.5":
        fail("MACOS_VERSION must be pinned to 13.5 / XNU 8796.141.3")
    if os.environ.get("KERNEL_CONFIG") != "DEVELOPMENT":
        fail("KERNEL_CONFIG must be DEVELOPMENT")
    if os.environ.get("ARCH_CONFIG") != "ARM64":
        fail("ARCH_CONFIG must be ARM64")
    if os.environ.get("MACHINE_CONFIG") != "A5XELTE":
        fail("MACHINE_CONFIG must use the shared A5XELTE XNU base config")

    board_header = args.xnu / "pexpert/pexpert/arm64/A5XELTE.h"
    require_file(board_header, "patched D2S board header")
    board = board_header.read_text()
    if not re.search(r"^\s*#define\s+D2S\s+1\s*$", board, re.MULTILINE):
        fail("patched board header does not define the D2S target")
    if "SM-N975F" not in board or "Exynos 9825" not in board:
        fail("patched board header lacks the Note 10+ / Exynos 9825 identity")
    for name, value in EXPECTED_BOARD.items():
        if not re.search(
            rf"^\s*#define\s+{name}\s+{re.escape(value)}(?:\s|$)",
            board,
            re.MULTILINE,
        ):
            fail(f"patched board header has no expected {name}={value}")

    bsd_files = args.xnu / "bsd/conf/files"
    iokit_files = args.xnu / "iokit/conf/files"
    require_file(bsd_files, "BSD XNU file list")
    require_file(iokit_files, "IOKit XNU file list")
    bsd_manifest = bsd_files.read_text()
    iokit_manifest = iokit_files.read_text()
    for source in (
        "bsd/kern/d2s_files.c",
        "bsd/dev/b2l_hakios_net.c",
        "bsd/dev/b2l_hakios_sta.c",
        "bsd/dev/b2l_hakios_apple80211.c",
        "bsd/dev/b2l_wpa.c",
    ):
        if source not in bsd_manifest:
            fail(f"D2S BSD source is not registered: {source}")
        require_file(args.xnu / source, f"staged D2S source {source}")
    for source in (
        "iokit/Kernel/arm/B2LWifi.cpp",
        "iokit/Kernel/arm/B2LHakiosWLAN.cpp",
        "iokit/Kernel/arm/D2SGPU.cpp",
    ):
        if source not in iokit_manifest:
            fail(f"D2S IOKit source is not registered: {source}")
        require_file(args.xnu / source, f"staged D2S source {source}")

    arm64_iokit_files = args.xnu / "iokit/conf/files.arm64"
    require_file(arm64_iokit_files, "ARM64 IOKit XNU file list")
    arm64_iokit_manifest = arm64_iokit_files.read_text()
    for source in (
        "iokit/Kernel/arm/hid/SweetHID.cpp",
        "iokit/Kernel/arm/hid/IOHIDEvent.cpp",
        "iokit/Kernel/arm/hid/IOHIDEventServiceQueue.cpp",
        "iokit/Kernel/arm/hid/IOHIDEventServiceUserClient.cpp",
    ):
        if source not in arm64_iokit_manifest:
            fail(f"D2S HID source is not registered: {source}")
        require_file(args.xnu / source, f"staged D2S HID source {source}")
    require_file(
        args.xnu / "iokit/Kernel/arm/hid/IOHIDEventService.h",
        "D2S HID event-service interface",
    )

    for stem in REQUIRED_D2S_OBJECTS:
        if not any(
            path.is_file() and path.name.lower().startswith(stem) and path.suffix == ".o"
            for path in args.objects.rglob("*")
        ):
            fail(f"required D2S object {stem} was not compiled")

    expected_patches = {
        path.name for path in args.patch_source.glob("*-d2s-*.patch")
    }
    require_file(args.required_patches, "required D2S patch manifest")
    required_patches = {
        line.strip()
        for line in args.required_patches.read_text().splitlines()
        if line.strip()
    }
    if required_patches != expected_patches:
        missing = sorted(expected_patches - required_patches)
        unexpected = sorted(required_patches - expected_patches)
        fail(f"required patch manifest mismatch (missing={missing}, unexpected={unexpected})")

    require_file(args.patch_status, "D2S patch application record")
    patch_status = {}
    for line in args.patch_status.read_text().splitlines():
        status, separator, name = line.partition(" ")
        if not separator or status not in {
            "APPLIED",
            "ALREADY_APPLIED",
            "CONTENT_VERIFIED",
            "OVERLAY_EQUIVALENT",
        }:
            fail(f"invalid patch application record: {line!r}")
        if name in patch_status:
            fail(f"duplicate patch application record: {name}")
        patch_status[name] = status
    if set(patch_status) != expected_patches:
        missing = sorted(expected_patches - set(patch_status))
        unexpected = sorted(set(patch_status) - expected_patches)
        fail(f"not all required D2S patches were applied (missing={missing}, unexpected={unexpected})")

    require_file(args.overlay_manifest, "D2S overlay copy manifest")
    expected_overlay = []
    for component in ("bsd", "iokit"):
        source_dir = args.overlay_source / component
        if not source_dir.is_dir():
            fail(f"missing D2S overlay component: {source_dir}")
        sources = sorted(path for path in source_dir.rglob("*") if path.is_file())
        if not sources:
            fail(f"empty D2S overlay component: {source_dir}")
        for source in sources:
            relative = f"{component}/{source.relative_to(source_dir).as_posix()}"
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            expected_overlay.append(f"{digest}  {relative}")
            staged_source = args.xnu / relative
            require_file(staged_source, f"staged D2S overlay source {relative}")
            if staged_source.read_bytes() != source.read_bytes():
                fail(f"staged D2S overlay source differs from xnu/d2s/{relative}")
    overlay_manifest = args.overlay_manifest.read_text().splitlines()
    if overlay_manifest != expected_overlay:
        fail("D2S overlay manifest does not match the repository source tree")

    require_file(args.kernel, "base-config kernel output")
    kernel_data = args.kernel.read_bytes()
    if kernel_data[:4] != b"\xcf\xfa\xed\xfe":
        fail("kernel output is not a little-endian 64-bit Mach-O")
    if struct.unpack_from("<I", kernel_data, 4)[0] != 0x0100000C:
        fail("kernel Mach-O is not ARM64")
    for marker in (b"D2S WIFI:", b"D2S GPU UC:"):
        if marker not in kernel_data:
            fail(f"linked kernel is missing target marker {marker.decode()!r}")

    args.out.mkdir(parents=True, exist_ok=True)
    artifact = args.out / "kernel.development.d2s"
    shutil.copy2(args.kernel, artifact)
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    (args.out / "SHA256SUMS").write_text(f"{digest}  {artifact.name}\n")
    (args.out / "D2S_PATCHES.txt").write_text(
        "\n".join(f"{patch_status[name]} {name}" for name in sorted(patch_status)) + "\n"
    )
    shutil.copy2(args.overlay_manifest, args.out / "D2S_OVERLAY_FILES.txt")

    info = [
        "Target: Samsung Galaxy Note 10+ (SM-N975F, d2s, Exynos 9825)",
        "XNU source: xnu-8796.141.3 (MACOS_VERSION=13.5)",
        "XNU configuration: DEVELOPMENT / ARM64",
        "Shared XNU MACHINE_CONFIG: A5XELTE",
        "D2S board overrides: verified in patched A5XELTE.h",
        f"Required shared/D2S patches applied or verified against the D2S overlay: {len(expected_patches)}",
        f"D2S overlay files copied byte-for-byte and inventoried: {len(expected_overlay)}",
        "D2S BSD/IOKit registrations and compiled network, GPU, board, battery, and framebuffer objects: verified",
        f"darwin-xnu-build revision: {os.environ.get('DXB_SHA', 'not recorded')}",
        f"repository revision: {os.environ.get('GITHUB_SHA', 'local')}",
        f"workflow run: {os.environ.get('GITHUB_RUN_ID', 'local')}",
        f"Xcode: {os.environ.get('XCODE_VERSION', 'not recorded')}",
        f"Artifact: {artifact.name}",
        f"SHA-256: {digest}",
        "Build/compile verification only; no device boot, Wi-Fi, or Internet claim.",
    ]
    (args.out / "BUILD_INFO.txt").write_text("\n".join(info) + "\n")
    print("\n".join(info))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xnu", type=Path, required=True)
    parser.add_argument("--objects", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--overlay-source", type=Path, required=True)
    parser.add_argument("--overlay-manifest", type=Path, required=True)
    parser.add_argument("--patch-source", type=Path, required=True)
    parser.add_argument("--required-patches", type=Path, required=True)
    parser.add_argument("--patch-status", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    verify_target(parser.parse_args())


if __name__ == "__main__":
    main()
