#!/usr/bin/env python3
"""Apply a patch series while verifying required D2S hunks individually."""

import argparse
import hashlib
import re
import subprocess
import tempfile
from pathlib import Path


DIFF_START = re.compile(rb"^diff --git ", re.MULTILINE)
HUNK_START = re.compile(rb"^@@ ", re.MULTILINE)


class PatchApplyError(RuntimeError):
    pass


def patch_hunks(patch_data, patch_name):
    sections = list(DIFF_START.finditer(patch_data))
    if not sections:
        raise PatchApplyError(f"{patch_name}: no git diff sections found")

    hunks = []
    for section_index, section_start in enumerate(sections):
        section_end = (
            sections[section_index + 1].start()
            if section_index + 1 < len(sections)
            else len(patch_data)
        )
        section = patch_data[section_start.start() : section_end]
        matches = list(HUNK_START.finditer(section))
        if not matches:
            raise PatchApplyError(f"{patch_name}: diff section has no text hunks")
        prefix = section[: matches[0].start()]
        for hunk_index, match in enumerate(matches):
            hunk_end = (
                matches[hunk_index + 1].start()
                if hunk_index + 1 < len(matches)
                else len(section)
            )
            diff_header = section.splitlines()[0]
            path_match = re.match(rb"diff --git a/(.*?) b/", diff_header)
            if not path_match:
                raise PatchApplyError(f"{patch_name}: invalid git diff header")
            path = path_match.group(1).decode()
            hunks.append((path, prefix + section[match.start() : hunk_end]))
    return hunks


def git_apply(root, patch_data, reverse=False, check=False):
    with tempfile.NamedTemporaryFile(suffix=".patch") as patch_file:
        patch_file.write(patch_data)
        patch_file.flush()
        command = ["git", "apply"]
        if reverse:
            command.append("--reverse")
        if check:
            command.append("--check")
        command.append(patch_file.name)
        return subprocess.run(
            command,
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )


def hunk_added_lines(hunk):
    lines = []
    in_hunk = False
    for line in hunk.splitlines():
        if line.startswith(b"@@ "):
            in_hunk = True
            continue
        if not in_hunk or line.startswith(b"+++"):
            continue
        if line.startswith(b"+"):
            lines.append(line[1:])
    return lines


def added_lines_are_present(root, path, hunk):
    target = (root / path).read_bytes().splitlines()
    additions = hunk_added_lines(hunk)
    if not additions:
        return False
    position = 0
    for addition in additions:
        try:
            position = target.index(addition, position) + 1
        except ValueError:
            return False
    return True


def known_overlay_equivalent(root, patch_name, path, hunk):
    source = (root / path).read_text()
    additions = hunk_added_lines(hunk)
    normalized_additions = [line.lstrip() for line in additions]
    if patch_name == "0125-d2s-note10-board.patch":
        if (
            path == "iokit/Kernel/arm/SweetFramebuffer.cpp"
            and len(normalized_additions) == 3
            and normalized_additions[0] == b"#if defined(D2S)"
            and normalized_additions[1].startswith(b"step = 7;")
            and normalized_additions[2] == b"#endif"
        ):
            required = (
                "#if defined(D2S)\n\t\tif (step == 0) {",
                "\t\t\tfb->fFadeStep = 7;",
                "\t\t\tmemset((void *)fb->fPixels, 0, (size_t)fb->fHeight * fb->fRowBytes);",
                "\t\tIOLockUnlock(fb->fLock);\n\t\tsender->setTimeoutUS(SWEET_FB_VSYNC_US);\n\t\treturn;\n#endif",
            )
            return all(fragment in source for fragment in required)
        if (
            path == "bsd/dev/a5xelte_touch.c"
            and b"/* S6SY771 reports a different boot status; only require the read. */"
            in normalized_additions
            and b"if (!s8ts_cmd_read(0x55, b, 1)) {                      /* BOOT_STATUS */"
            in normalized_additions
        ):
            required = (
                '#if defined(D2S)\n\t(void)PE_parse_boot_argn("d2sfb_scale", &s8ts_scale, sizeof(s8ts_scale));',
                "\t/* sec_ts: 0x20 = application mode, 0x10 = boot loader. Report, do not\n"
                "\t * stop: the loader probe logs the same read before XNU. */\n"
                "\tif (!s8ts_cmd_read(0x55, b, 1)) {                      /* BOOT_STATUS */",
                "\tif (!s8ts_cmd_read(0x55, b, 1) || b[0] != 0x20) {     /* BOOT_STATUS */\n#endif",
                'printf("S8 TOUCH: S6SY771 boot status %#x (0x20 = app mode)\\n", b[0]);',
            )
            return all(fragment in source for fragment in required)

    requirements = {
        (
            "0128-d2s-panel-size-scale.patch",
            "iokit/Kernel/arm/SweetFramebuffer.cpp",
        ): (
            'PE_parse_boot_argn("d2sfb_scale", &d2s_fb_scale, sizeof(d2s_fb_scale));',
            "d2s_present_scaled(",
            "if (d2s_fb_scale == 2)",
            "if (d2s_fb_scale != 0 && (fLogicalW != fWidth || fLogicalH != fHeight))",
            "d2s_present_scaled(fPixels, fRowBytes, fWidth, fHeight",
        ),
        ("0131-d2s-mali-g76-core.patch", "bsd/dev/d2s_gpu.c"): (
            "#define GPU_PA\t\t\t0x18500000ull",
            "d2s_gpu_ctx_init(struct d2s_gpu_ctx *c)",
            "d2s_gpu_map_kva(",
            "d2s_gpu_run(",
            "d2s_gpu_get_param(",
            "D2S GPU: SELF-TEST",
            "info.gpu_id >> 16) != 0x7211",
        ),
        ("0131-d2s-mali-g76-core.patch", "bsd/dev/d2s_gpu.h"): (
            "struct d2s_gpu_ctx",
            "d2s_gpu_ctx_destroy(",
            "d2s_gpu_map_pages(",
            'extern "C" {',
        ),
        ("0132-d2s-gpu-userclient.patch", "bsd/dev/d2s_gpu.c"): (
            "d2s_gpu_ctx_destroy(",
            "d2s_gpu_map_kva(",
            "d2s_gpu_get_param(",
            "d2s_gpu_flush(",
        ),
        ("0132-d2s-gpu-userclient.patch", "bsd/dev/d2s_gpu.h"): (
            "d2s_gpu_ctx_destroy(",
            "d2s_gpu_map_pages(",
            'extern "C" {',
        ),
        ("0132-d2s-gpu-userclient.patch", "iokit/Kernel/arm/D2SGPU.cpp"): (
            "class D2SGPUUserClient",
            "D2SGPUSpace::importSurface(",
            "D2SGPUSpace::syncBuf(",
            "D2SGPUSpace::submit(",
            "clientMemoryForType(",
            "D2S GPU UC: BOOT TEST",
        ),
        ("0133-d2s-boot-files-and-env.patch", "bsd/kern/d2s_files.c"): (
            '"D2SFiles"',
            '"D2SFILE1"',
            "d2s_files_start(void)",
            "d2s_files_wait(uint32_t ms)",
            "d2s_kernel_rename(",
            "SYSCTL_PROC(_kern, OID_AUTO, d2s_reboot_mode",
        ),
        ("0133-d2s-boot-files-and-env.patch", "bsd/kern/sweet_amfi.c"): (
            "d2s_amfi_syscall(",
            "AMFI_OP_DYLD_POLICY_SELF",
            "DYLD_ALLOW_FAILED_INSERTION",
            ".mpo_policy_syscall = d2s_amfi_syscall",
        ),
        ("0134-d2s-battery-max77705-bbi2c.patch", "bsd/dev/a5xelte_touch.c"): (
            "#define D2S_BATT_SCL",
            "d2s_bb_read(",
            "d2s_bb_read(S8BAT_FG, 0x06",
            "d2s_bb_read(S8BAT_CHG, 0xb2",
        ),
        ("0134-d2s-battery-max77705-bbi2c.patch", "iokit/Kernel/arm/SweetBattery.cpp"): (
            "#define SWEET_BAT_MAH 4300u",
            "dreamlte_battery_read(",
            "setMaxCapacity(SWEET_BAT_MAH)",
        ),
    }
    required = requirements.get((patch_name, path))
    return required is not None and all(fragment in source for fragment in required)


def apply_required_patch(root, patch_data, patch_name, overlay_paths=frozenset()):
    hunks = patch_hunks(patch_data, patch_name)
    applied_any = False
    overlay_equivalent = False
    content_verified = False
    for hunk_number, (path, hunk) in enumerate(hunks, start=1):
        forward = git_apply(root, hunk, check=True)
        if forward.returncode == 0:
            applied = git_apply(root, hunk)
            if applied.returncode != 0:
                raise PatchApplyError(
                    f"{patch_name} hunk {hunk_number}: apply failed: "
                    f"{applied.stderr.strip()}"
                )
            applied_any = True
            continue

        reverse = git_apply(root, hunk, reverse=True, check=True)
        if reverse.returncode != 0:
            if added_lines_are_present(root, path, hunk):
                if path in overlay_paths:
                    overlay_equivalent = True
                    print(
                        f"OVERLAY_EQUIVALENT {patch_name} hunk {hunk_number}: "
                        f"added lines are present in {path}"
                    )
                else:
                    content_verified = True
                    print(
                        f"CONTENT_VERIFIED {patch_name} hunk {hunk_number}: "
                        f"added lines are present in {path}"
                    )
                continue
            if path in overlay_paths and known_overlay_equivalent(
                root, patch_name, path, hunk
            ):
                overlay_equivalent = True
                print(
                    f"OVERLAY_EQUIVALENT {patch_name} hunk {hunk_number}: "
                    f"explicit D2S behavior is present in {path}"
                )
                continue
            detail = forward.stderr.strip() or reverse.stderr.strip()
            raise PatchApplyError(
                f"{patch_name} hunk {hunk_number} is neither applicable "
                f"nor verified in the D2S overlay: {detail}"
            )
    if overlay_equivalent:
        return "OVERLAY_EQUIVALENT"
    if content_verified:
        return "CONTENT_VERIFIED"
    return "APPLIED" if applied_any else "ALREADY_APPLIED"


def overlay_paths_from_manifest(xnu, manifest_path):
    paths = set()
    for line in manifest_path.read_text().splitlines():
        digest, separator, relative_path = line.partition("  ")
        if not separator or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise PatchApplyError(f"invalid D2S overlay manifest entry: {line!r}")
        source = xnu / relative_path
        if not source.is_file():
            raise PatchApplyError(f"D2S overlay file is missing: {relative_path}")
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise PatchApplyError(
                f"D2S overlay file differs from its manifest: {relative_path}"
            )
        paths.add(relative_path)
    if not paths:
        raise PatchApplyError("D2S overlay manifest is empty")
    return paths


def apply_series(xnu, patch_dir, required_names, status_path, overlay_manifest):
    overlay_paths = overlay_paths_from_manifest(xnu, overlay_manifest)
    patch_status = {}
    for patch in sorted(patch_dir.glob("*.patch")):
        if patch.name in required_names:
            patch_status[patch.name] = apply_required_patch(
                xnu, patch.read_bytes(), patch.name, overlay_paths
            )
            print(f"{patch_status[patch.name]} {patch.name}")
            continue

        check = git_apply(xnu, patch.read_bytes(), check=True)
        if check.returncode == 0:
            applied = git_apply(xnu, patch.read_bytes())
            if applied.returncode != 0:
                raise PatchApplyError(
                    f"{patch.name}: apply failed: {applied.stderr.strip()}"
                )
            print(f"Applying patch: {patch}")
        else:
            print(
                f"Skipping patch {patch} (already upstream, previously "
                f"applied, or malformed): {check.stderr.strip()}"
            )

    missing = sorted(required_names - set(patch_status))
    if missing:
        raise PatchApplyError(f"required D2S patches were not found: {missing}")
    status_path.write_text(
        "".join(f"{patch_status[name]} {name}\n" for name in sorted(patch_status))
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xnu", type=Path, required=True)
    parser.add_argument("--patch-dir", type=Path, required=True)
    parser.add_argument("--required-patches", type=Path, required=True)
    parser.add_argument("--status", type=Path, required=True)
    parser.add_argument("--overlay-manifest", type=Path, required=True)
    args = parser.parse_args()

    required_names = set(args.required_patches.read_text().splitlines())
    if not required_names:
        raise SystemExit("required D2S patch manifest is empty")
    try:
        apply_series(
            args.xnu,
            args.patch_dir,
            required_names,
            args.status,
            args.overlay_manifest,
        )
    except PatchApplyError as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
