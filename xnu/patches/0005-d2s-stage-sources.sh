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

# The aggregate patch covers edits to tracked XNU files. Seed source files that
# the numbered series adds separately, applying only those file sections so
# overlapping historical edits do not block the aggregate.
support_files=(
    bsd/dev/sweet_ufs.c
    bsd/pthread/sweet_pthread_compat.h
    bsd/pthread/sweet_pthread_init.c
    bsd/pthread/sweet_pthread_support.c
    bsd/pthread/sweet_pthread_synch.c
    bsd/sweet_hfs/sweet_hfs_compat.h
    bsd/sweet_hfs/sweet_hfs_iokit.c
    config/MASTER.arm64.a5xelte
    iokit/Kernel/arm/SweetCPU.cpp
    iokit/Kernel/arm/SweetPlatformExpert.cpp
    libkern/crypto/sweet_aes.c
    libkern/crypto/sweet_aes_ct.c
    libkern/crypto/sweet_aes_ct_cbcdec.c
    libkern/crypto/sweet_aes_ct_cbcenc.c
    libkern/crypto/sweet_aes_ct_dec.c
    libkern/crypto/sweet_aes_ct_enc.c
    libkern/crypto/sweet_dec32le.c
    libkern/crypto/sweet_enc32le.c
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
