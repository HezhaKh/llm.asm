#!/bin/sh
# Build the native Intel UEFI boot-services driver for X570E_INTEL.
# Run from 00-engine/baremetal on Linux x86-64:
#   sh x570e/build_intel.sh [build/x570e]
# Alpine 3.22: build-base binutils linux-headers perl xz-dev zlib-dev
#              python3 curl ca-certificates
# Set IPXE_ARCHIVE to a cached copy of the pinned source to build offline.
set -eu
commit=2a565762995e8c9267d9b883d257d79454b1adfa
sha=e48ac5d1b0fe883ea4668ff49450bc773a54bf4ed3414a0d77d9a4754d533c90
out=${1:-build/x570e}
mkdir -p "$out"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
archive="$work/ipxe-$commit.tar.gz"
if [ -n "${IPXE_ARCHIVE:-}" ]; then
    cp "$IPXE_ARCHIVE" "$archive"
else
    curl --fail --location --retry 2 --output "$archive" \
        "https://codeload.github.com/ipxe/ipxe/tar.gz/$commit"
fi
printf '%s  %s\n' "$sha" "$archive" | sha256sum -c -
tar -xzf "$archive" -C "$work"
src="$work/ipxe-$commit/src"
target=bin-x86_64-efi/intel--efi_snp.efidrv
# Retain the native network driver and UEFI SNP binding. The desktop supplies
# its own clients, so omit iPXE commands, downloads, images, EFI variable
# settings and SAN boot. These are upstream-supported local configuration files.
printf '#undef SANBOOT_EFI\n#define SANBOOT_NULL\n' > "$src/config/local/sanboot.h"
printf '#undef EFI_SETTINGS\n' > "$src/config/local/settings.h"
printf '#undef NAP_EFI\n#define NAP_NULL\n' > "$src/config/local/nap.h"
sed -nE 's/^[[:space:]]*#define[[:space:]]+([A-Z0-9_]+_CMD|SANBOOT_PROTO_[A-Z0-9_]+|DOWNLOAD_PROTO_[A-Z0-9_]+|IMAGE_[A-Z0-9_]+|CERTS_EFI)([[:space:]].*)?$/#undef \1/p' \
    "$src/config/general.h" > "$src/config/local/general.h"
# The upstream build ID hashes object files containing the temporary build
# directory. Use the pinned revision prefix across clean rebuilds.
export SOURCE_DATE_EPOCH=1796650686
make -C "$src" -j"${JOBS:-6}" GITVERSION= BUILD_ID_CMD='echo 0x2a565762' \
    "$target" "$target.licence" > "$out/intel-build.log" 2>&1 || {
        tail -40 "$out/intel-build.log" >&2
        exit 1
    }
python3 - "$src/$target" <<'PY'
from pathlib import Path
from struct import unpack_from
from uuid import UUID
import sys

image = Path(sys.argv[1]).read_bytes()
pe, = unpack_from("<I", image, 60)
if (image[:2] != b"MZ" or image[pe:pe+6] != b"PE\0\0\x64\x86" or
        unpack_from("<H", image, pe+24)[0] != 0x20b or
        unpack_from("<H", image, pe+24+68)[0] != 11 or
        UUID("a19832b9-ac25-11d3-9a2d-0090273fc14d").bytes_le not in image or
        not all(name in image for name in (b"i211", b"82540em", b"82574l"))):
    raise SystemExit("Expected an x64 Intel EFI boot-services driver")
for guid in ("964e5b21-6459-11d2-8e39-00a0c969723b",  # Block I/O
             "ce345171-ba0b-11d2-8e4f-00a0c969723b",  # Disk I/O
             "8be4df61-93ca-11d2-aa0d-00e098032b8c"): # EFI global variables
    if UUID(guid).bytes_le in image:
        raise SystemExit(f"Unexpected storage or variable GUID in Intel driver: {guid}")
PY
# Keep the exact source and licence beside the local build output.
cp "$archive" "$out/"
cp "$src/../COPYING.GPLv2" "$out/intel-COPYING.GPLv2"
cp "$src/$target" "$out/intel.efidrv"
sha256sum "$out/intel.efidrv"
