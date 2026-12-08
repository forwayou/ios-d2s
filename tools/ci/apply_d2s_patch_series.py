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


def apply_required_patch(root, patch_data, patch_name, overlay_paths=frozenset()):
    hunks = patch_hunks(patch_data, patch_name)
    applied_any = False
    overlay_verified = False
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
            if path in overlay_paths:
                overlay_verified = True
                print(
                    f"OVERLAY_VERIFIED {patch_name} hunk {hunk_number}: "
                    f"{path} is byte-verified against the D2S overlay"
                )
                continue
            detail = forward.stderr.strip() or reverse.stderr.strip()
            raise PatchApplyError(
                f"{patch_name} hunk {hunk_number} is neither applicable nor "
                f"already present: {detail}"
            )
    if overlay_verified:
        return "OVERLAY_VERIFIED"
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
