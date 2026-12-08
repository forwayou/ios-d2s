#!/usr/bin/env bash
set -euo pipefail

source_root="../d2s-source"
for component in bsd iokit; do
    if [[ ! -d "${source_root}/${component}" ]]; then
        echo "D2S source overlay is missing ${source_root}/${component}" >&2
        exit 1
    fi
    cp -R "${source_root}/${component}/." "${component}/"
done

python3 - <<'PY'
import hashlib
from pathlib import Path

source_root = Path("../d2s-source")
verified = 0
manifest = []
for component in ("bsd", "iokit"):
    source_dir = source_root / component
    target_dir = Path(component)
    sources = sorted(path for path in source_dir.rglob("*") if path.is_file())
    if not sources:
        raise SystemExit(f"D2S overlay component is empty: {source_dir}")
    for source in sources:
        target = target_dir / source.relative_to(source_dir)
        if not target.is_file() or source.read_bytes() != target.read_bytes():
            raise SystemExit(f"D2S overlay copy mismatch: {source} -> {target}")
        relative = f"{component}/{source.relative_to(source_dir).as_posix()}"
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        manifest.append(f"{digest}  {relative}")
        verified += 1
Path("../d2s-overlay-manifest.txt").write_text("\n".join(manifest) + "\n")
print(f"D2S overlay copy verified byte-for-byte: {verified} files")
PY

# The aggregate patch covers edits to tracked XNU files. Seed source files that
# the numbered series adds separately, applying only those file sections so
# overlapping historical edits do not block the aggregate.
support_files=(
    bsd/dev/sweet_sample.c
    bsd/dev/sweet_keys.c
    bsd/dev/sweet_touch.c
    bsd/dev/sweet_rpmh.c
    bsd/dev/sweet_spmi.c
    bsd/dev/sweet_usb.c
    bsd/dev/a5xelte_emmc.c
    bsd/dev/sweet_ufs.c
    bsd/pthread/sweet_pthread_compat.h
    bsd/pthread/sweet_pthread_init.c
    bsd/pthread/sweet_pthread_support.c
    bsd/pthread/sweet_pthread_synch.c
    config/MASTER.arm64.a5xelte
    iokit/Kernel/arm/SweetEntitlements.cpp
    iokit/Kernel/arm/SweetCPU.cpp
    iokit/Kernel/arm/SweetPlatformExpert.cpp
    iokit/Kernel/arm/SweetWatchdog.cpp
    # Shared HID event-service sources and headers required by D2S SweetHID.
    iokit/Kernel/arm/hid/IOGraphicsTypes.h
    iokit/Kernel/arm/hid/IOHIDDebug.h
    iokit/Kernel/arm/hid/IOHIDDeviceKeys.h
    iokit/Kernel/arm/hid/IOHIDDeviceTypes.h
    iokit/Kernel/arm/hid/IOHIDEvent.cpp
    iokit/Kernel/arm/hid/IOHIDEvent.h
    iokit/Kernel/arm/hid/IOHIDEventData.h
    iokit/Kernel/arm/hid/IOHIDEventFieldDefs.h
    iokit/Kernel/arm/hid/IOHIDEventMacroDefs.h
    iokit/Kernel/arm/hid/IOHIDEventService.h
    iokit/Kernel/arm/hid/IOHIDEventServiceKeys.h
    iokit/Kernel/arm/hid/IOHIDEventServiceKeys_Private.h
    iokit/Kernel/arm/hid/IOHIDEventServiceQueue.cpp
    iokit/Kernel/arm/hid/IOHIDEventServiceQueue.h
    iokit/Kernel/arm/hid/IOHIDEventServiceTypes.h
    iokit/Kernel/arm/hid/IOHIDEventServiceUserClient.cpp
    iokit/Kernel/arm/hid/IOHIDEventServiceUserClient.h
    iokit/Kernel/arm/hid/IOHIDEventStructDefs.h
    iokit/Kernel/arm/hid/IOHIDEventTypes.h
    iokit/Kernel/arm/hid/IOHIDFamilyTrace.h
    iokit/Kernel/arm/hid/IOHIDKeys.h
    iokit/Kernel/arm/hid/IOHIDParameter.h
    iokit/Kernel/arm/hid/IOHIDPrivateKeys.h
    iokit/Kernel/arm/hid/IOHIDProperties.h
    iokit/Kernel/arm/hid/IOHIDShared.h
    iokit/Kernel/arm/hid/IOHIDTypes.h
    iokit/Kernel/arm/hid/IOHIDUsageTables.h
    iokit/Kernel/arm/hid/IOLLEvent.h
    iokit/Kernel/arm/hid/ev_keymap.h
    libkern/crypto/sweet_aes.c
    libkern/crypto/sweet_aes_ct.c
    libkern/crypto/sweet_aes_ct_cbcdec.c
    libkern/crypto/sweet_aes_ct_cbcenc.c
    libkern/crypto/sweet_aes_ct_dec.c
    libkern/crypto/sweet_aes_ct_enc.c
    libkern/crypto/sweet_dec32le.c
    libkern/crypto/sweet_enc32le.c
    libkern/crypto/sweet_sha1.c
    libkern/crypto/sweet_dec32be.c
    libkern/crypto/sweet_enc32be.c
    libkern/crypto/sweet_sha2big.c
    libkern/crypto/sweet_dec64be.c
    libkern/crypto/sweet_enc64be.c
    libkern/crypto/sweet_md5.c
    osfmk/arm64/amcc_rorgn_common.c
    osfmk/arm64/amcc_rorgn_ppl.c
    osfmk/arm64/kpc.c
    osfmk/arm64/ppl/sart.h
    osfmk/arm64/ppl/uat.h
    osfmk/arm64/sweet_early.c
    osfmk/arm64/sweet_early.h
    osfmk/arm64/tunables/tunables.s
    pexpert/pexpert/arm64/A5XELTE.h
    pexpert/pexpert/arm64/SWEET.h
)

preexisting_files=("__none__")
for source in "${support_files[@]}"; do
    if [[ -e "${source}" ]]; then
        preexisting_files+=("${source}")
    fi
done

is_preexisting() {
    local candidate="$1"
    local source
    for source in "${preexisting_files[@]}"; do
        [[ "${source}" == "__none__" ]] && continue
        if [[ "${source}" == "${candidate}" ]]; then
            return 0
        fi
    done
    return 1
}

patch_root="../patches"
for source in "${support_files[@]}"; do
    is_preexisting "${source}" && continue
    patches=$(grep -lF \
        -e "diff --git a/${source} b/${source}" \
        -e "diff --git ${source} ${source}" \
        -e "+++ b/${source}" \
        -e "+++ ${source}" \
        "${patch_root}"/[0-9][0-9][0-9][0-9]-*.patch || true)
    if [[ -z "${patches}" ]]; then
        echo "No numbered patch provides required source: ${source}" >&2
        exit 1
    fi
    for patch in ${patches}; do
        if [[ "${patch}" == *-d2s-*.patch ]]; then
            continue
        fi
        if [[ "${source}" == "bsd/dev/sweet_ufs.c" &&
            "${patch}" == *"/0124-dreamlte-s8.patch" ]]; then
            continue
        fi
        if ! git -c apply.whitespace=nowarn apply --check --include="${source}" "${patch}"; then
            echo "Cannot stage ${source} from ${patch}" >&2
            exit 1
        fi
        git -c apply.whitespace=nowarn apply --include="${source}" "${patch}"
    done
    if [[ ! -e "${source}" ]]; then
        echo "Required XNU support source was not staged: ${source}" >&2
        exit 1
    fi
done
