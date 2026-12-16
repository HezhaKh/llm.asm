#!/usr/bin/env bash
# Build on Linux and stage files into an offline root. Never start the engine here.
set -euo pipefail
if [[ $# != 1 || -z $1 || $(realpath -m -- "$1") == / ]]; then
    echo "Usage: bash linux-ssd/engine/build.sh STAGING_ROOT" >&2
    exit 2
fi
stage=$(realpath -m -- "$1")
root=$(cd "$(dirname "$0")/../.." && pwd)
kernel="$root/00-engine/kernels/sm86/qwen35-moe"
http="$root/00-engine/runtime/http-server"
engine="$stage/opt/llm-asm/engine"
out=build/x570e-linux

# Keep the profile separate from ordinary Linux and bare-metal build products.
make -B -C "$kernel" -j2 BUILD="$out" SASS_DEFINES="-DSASS_SM120 -DX570E_LINUX_Q8"
(
    cd "$http"
    mkdir -p "$out"
    nasm -Werror -DX570E_LINUX_Q8 -f elf64 -o "$out/server.o" server.asm
    ld -nostdlib -static -z noexecstack -o "$out/asm-llm-server" "$out/server.o"
)
install -Dm755 "$kernel/$out/qwen35" "$engine/qwen35"
install -Dm755 "$http/$out/asm-llm-server" "$engine/asm-llm-server"
install -Dm644 "$root/linux-ssd/engine/launch.py" "$engine/launch.py"
install -Dm644 "$root/linux-ssd/engine/llm-asm.service" "$stage/etc/systemd/system/llm-asm.service"
