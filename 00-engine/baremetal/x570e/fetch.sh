#!/usr/bin/env bash
# Download only the build inputs. Never execute the driver installer.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/x570e/inputs
cd build/x570e/inputs
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

check() {
    printf '%s  %s\n' "$2" "$1" | sha256sum -c -
}

fetch() {
    local url=$1 dest=$2 sha=$3
    if [[ -f "$dest" ]]; then
        check "$dest" "$sha"
        return
    fi
    curl --proto '=https' --proto-redir '=https' --retry 3 -fLSs "$url" -o "$work/file"
    check "$work/file" "$sha"
    mv "$work/file" "$dest"
    echo "Verified $dest"
}

ver=610.43.02
tree=open-gpu-kernel-modules-$ver/src/nvidia/generated
mkdir -p "$tree"
while read -r suffix sha; do
    name="g_bindata_kgspGetBinArchive$suffix.c"
    fetch "https://raw.githubusercontent.com/NVIDIA/open-gpu-kernel-modules/$ver/src/nvidia/generated/$name" "$tree/$name" "$sha"
done <<'PINS'
BooterLoadUcode_GA102 04cd3db7f670adc4efd79d2e76217bb809fffddfbd6f1af884cde2af26dd39af
GspRmBoot_GA102 35e5aa9075ad3898b6022ffd5820c953d809caa7dabd530cfc1a83dc2a67c5bd
GspRmBoot_GB202 ba14ae304f4eaf7199bc9f00df93667e0ee9acf1f75c16a96320e560e05340f3
GspRmFmcGfwProdSigned_GB202 bdca34c507d1b6a81acbb974cffda6dbd37c8bb1f9ce91e4578a6ec53f59a94b
PINS

gsp=00da3fd9b41db8afd661c9dcec2a32a31d3c14b93e6d7112d4fb3f46876525ce
if [[ ! -f gsp_ga10x.bin ]]; then
    fetch "https://us.download.nvidia.com/XFree86/Linux-x86_64/$ver/NVIDIA-Linux-x86_64-$ver.run" \
        "$work/nvidia.run" 3034a054bb4cdf7752ff8dc272564cb105513804bff53538945901b16ca77463
    # Byte 160636 starts the zstd archive in this exact SHA-256-pinned release.
    tail -c +160636 "$work/nvidia.run" | zstd -dc | tar -xOf - firmware/gsp_ga10x.bin > "$work/gsp"
    check "$work/gsp" "$gsp"
    mv "$work/gsp" gsp_ga10x.bin
fi
check gsp_ga10x.bin "$gsp"

model=Qwen3.5-0.8B-Q8_0.gguf
fetch "https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/resolve/6ab461498e2023f6e3c1baea90a8f0fe38ab64d0/$model" \
    "$model" 0ad885ffd4bb022fc4f0d33a3308fa108ef8613159d3b3a67e23abca056b7a6c

model=Qwen3.5-35B-A3B-Q4_K_M.gguf
fetch "https://huggingface.co/unsloth/Qwen3.5-35B-A3B-GGUF/resolve/bc014a17be43adabd7066b7a86075ff935c6a4e2/$model" \
    "$model" 3b46d1066bc91cc2d613e3bc22ce691dd77e6f0d33c9060690d24ce6de494375
