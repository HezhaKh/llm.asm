#!/usr/bin/env python3
"""Build a GPT USB image for the X570-E. No physical disk access or root needed."""
import argparse
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import bmb_blobs
import bmload_manifest

OUT = ROOT / "build/x570e"
INPUT = OUT / "inputs"
MIB = 1 << 20
PART = 512 * MIB
SMALL = "Qwen3.5-0.8B-Q8_0.gguf"
PRO = "Qwen3.5-35B-A3B-Q8_0.gguf"
PRO_SHA = "3808866c016ab02b4adb26b873f7008a2cdd2c0704a39704050119ab0631db46"
MODEL_NAMES = {
    PRO_SHA: "Qwen3.5-35B-A3B Q8_0",
    "0ad885ffd4bb022fc4f0d33a3308fa108ef8613159d3b3a67e23abca056b7a6c": "Qwen3.5-0.8B Q8_0",
    "3b46d1066bc91cc2d613e3bc22ce691dd77e6f0d33c9060690d24ce6de494375": "Qwen3.5-35B-A3B Q4_K_M",
}


def run(*args):
    subprocess.run(args, check=True, cwd=ROOT)


def check_model(path, pro=False):
    # The verified 35B Q8_0 has a 16 MiB resident prefix and one part buffer.
    limit = 36_903_139_968 if pro else (1 << 32) - 1
    size = path.stat().st_size
    if not path.is_file() or not 24 <= size <= limit:
        raise ValueError(f"{path}: expected a regular GGUF of 24..{limit} bytes")
    with path.open("rb") as f:
        magic, version, tensors, _ = struct.unpack("<4sIQQ", f.read(24))
    if magic != b"GGUF" or version != 3 or not tensors:
        raise ValueError(f"{path}: expected GGUF v3 with tensors")
    if bmload_manifest.architecture(path) not in (b"qwen35", b"qwen35moe"):
        raise ValueError(f"{path}: need a single Qwen3.5 GGUF, no PLE or vision projector")
    return size


def part_count(size):
    return (size + PART - 1) // PART


def manifests(small, pro, rtl):
    size = check_model(small)
    large = check_model(pro, True) if pro else size
    digest = hashlib.sha256()
    crc = 0
    with small.open("rb") as f:
        while buf := f.read(8 * MIB):
            crc = zlib.crc32(buf, crc)
            digest.update(buf)
    (OUT / "ampere.inc").write_text(
        f"x570e_model: dd 'GGUF',0x{crc:08x}\n    dq {size}\n    dw __utf16__('QWEN.GGU'),0\n")
    # Option 2 pins exactly one model. Use the shared GGUF only in builds
    # without a separate PRO model. Names are derived from the actual hash.
    shared = digest.digest()
    sha = bmload_manifest.sha256(pro) if pro else shared
    streaming = pro is not None and sha.hex() == PRO_SHA
    if large > 21 << 30 and not streaming:
        raise ValueError("Only the pinned 35B Q8_0 has a validated streaming layout")
    small_name = MODEL_NAMES.get(shared.hex(), "Shared GGUF")
    large_name = MODEL_NAMES.get(sha.hex(), "PRO GGUF")
    flags = "%define LOAD_SRV_IP 0\n%define LOAD_SRV_PORT 0\n%define LOAD_FILES 1\n"
    flags += f"%define X570E_SMALL_NAME '{small_name}'\n%define X570E_LARGE_NAME '{large_name}'\n"
    if pro:
        flags += f"%define X570E_PRO_PARTS {part_count(large)}\n"
        flags += f"%define X570E_PART_BYTES {PART}\n"
    if rtl:
        flags += "%define X570E_RTL_FIRST 1\n"
    # The existing authenticated load path verifies part zero before parsing.
    # The upload callback hashes the entire original GGUF before inference.
    first_size, first_sha, tail = large, sha, ""
    if streaming:
        flags += "%define X570E_STREAM 1\n"
        first_size = PART
        h = hashlib.sha256()
        with pro.open("rb") as f:
            for _ in range(PART // (8 * MIB)):
                h.update(f.read(8 * MIB))
        first_sha = h.digest()
        tail = f"stream_size: dq {large}\nstream_sha256: db " + ",".join(map(str, sha)) + "\n"
    (OUT / "manifest_defs.inc").write_text(flags)
    (OUT / "manifest.inc").write_text(
        f"align 8, db 0\nload_manifest:\n    dq {first_size}\n    db " +
        ",".join(map(str, first_sha)) + "\n    dd BM_PARSER_QWEN35,0\n    times 80 db 0\n" + tail)
    print(f"QWEN.GGU CRC32 {crc:08x} / SHA256 {shared.hex()}", flush=True)
    if pro:
        print(f"PRO SHA256 {sha.hex()}", flush=True)
    return size + (large if pro else 0)


def compile_efi(nvidia, gsp):
    run("bash", "x570e/build_intel.sh")
    # Rebuild both payloads so no previous board flags or firmware survive.
    run("make", "-B", "qwen35-efi", "TARGET=nvidia-rtx3080", "NASMFLAGS=-DX570E_USB",
        f"NVIDIA={nvidia}", f"FIRMWARE={gsp}")
    shutil.copyfile(ROOT / "build/BOOTX64_QWEN35.EFI", OUT / "RTX3080.EFI")
    run("make", "-B", "m5blob", "build/bmb-fw-610/bmb-pins.inc")
    run("make", "nvprobe-audit", "NASMFLAGS=-DX570E")
    shutil.copyfile(ROOT / "build/nvprobe/BOOTX64.EFI", OUT / "PROBE.EFI")
    run("nasm", "-Werror", "-f", "bin", "-DX570E_DIRECT", "x570e/menu.asm", "-o", OUT / "BOOTX64.EFI")
    run("nasm", "-Werror", "-f", "bin", "-Ibuild/bmb-fw-610/", "-Ibuild/x570e/",
        "-I../kernels/sm86/dense/", "-DBMB_STEP=9", "-DBMB_FW=610", "-DBMB_ENGINE",
        "-DBM_M5", "-DX570E", "-DX570E_DIRECT", "-DX570E_OS", "-DX570E_INTEL",
        "drivers/nvidia_gb20x/bmb.asm", "-o", OUT / "PRO5000.EFI")
    run(sys.executable, "tests/bmb_audit.py", "9", OUT / "PRO5000.EFI", "--fw", "610",
        "--engine", OUT, "--x570e", "--direct", "--os", "--intel", "--blob", "build/m5blob/m5_blob.bin",
        "build/m5blob/m5_blob.elf", "bm_qwen35_entry")


def package(temp, small, pro, gsp, model_bytes):
    # Write FAT directly at LBA 2048 in a fresh regular file. Leave room for
    # two GSP copies, apps, FAT tables and the backup GPT beyond the partition.
    mib = 256 + (model_bytes + MIB - 1) // MIB + model_bytes // (40 * MIB)
    image = temp / "llm-asm-x570e.img"
    with image.open("xb") as f:
        f.truncate((mib + 2) * MIB)
    run("sgdisk", "-o", "-n", f"1:2048:+{mib}M", "-t", "1:ef00", "-c", "1:LLM-ASM", image)
    fat = f"{image}@@{MIB}"
    run("mformat", "-i", fat, "-F", "-H", "2048", "-T", str(mib * 2048), "-v", "LLMASM", "::")
    run("mmd", "-i", fat, "::/EFI", "::/EFI/BOOT", "::/BMB")
    apps = ["BOOTX64.EFI", "RTX3080.EFI", "PRO5000.EFI", "PROBE.EFI"]
    run("mcopy", "-i", fat, *(OUT / name for name in apps), "::/EFI/BOOT/")
    # Option 2 appends only to a log already present on this boot volume.
    log = OUT / "PRO5000.LOG"
    log.write_bytes(b"llm.asm X570-E / RTX PRO 5000 UEFI diagnostics\r\n")
    run("mcopy", "-i", fat, log, "::/PRO5000.LOG")
    run("mcopy", "-i", fat, *sorted((temp / "BMB").iterdir()), "::/BMB/")
    run("mcopy", "-i", fat, gsp, "::/GSP.DAT")
    run("mcopy", "-i", fat, small, "::/QWEN.GGU")
    if pro:
        prefix = "Q" if "X570E_STREAM" in (OUT / "manifest_defs.inc").read_text() else "M"
        with pro.open("rb") as f:
            for i in range(part_count(pro.stat().st_size)):
                part = temp / f"{prefix}{i:02d}.GGU"
                with part.open("wb") as out:
                    for _ in range(PART // (8 * MIB)):
                        buf = f.read(8 * MIB)
                        if not buf:
                            break
                        out.write(buf)
                run("mcopy", "-i", fat, part, "::/BMB/")
                part.unlink()
    run("sgdisk", "-v", image)
    dest = OUT / image.name
    sha = bmload_manifest.sha256(image).hex()
    image.replace(dest)
    dest.with_suffix(".img.sha256").write_text(f"{sha}  {dest.name}\n")
    print(f"{dest}\nSHA256 {sha}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gguf", type=Path, default=INPUT / SMALL, help="shared or 3080 GGUF")
    ap.add_argument("--pro-gguf", type=Path, default=INPUT / PRO,
                    help="PRO GGUF (pinned Qwen3.5-35B-A3B Q8_0 or resident model up to 21 GiB)")
    ap.add_argument("--nvidia", type=Path, default=INPUT / "open-gpu-kernel-modules-610.43.02")
    ap.add_argument("--firmware", type=Path, default=INPUT / "gsp_ga10x.bin")
    ap.add_argument("--rtl-first", action="store_true", help="prefer RTL8125 for optional LAN mode")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    small = args.gguf.resolve()
    pro = args.pro_gguf.resolve()
    gsp, nvidia = args.firmware.resolve(), args.nvidia.resolve()
    total = manifests(small, pro, args.rtl_first)
    with tempfile.TemporaryDirectory(dir=OUT) as d:
        temp = Path(d)
        bmb_blobs.cmd_media("610", nvidia, gsp, temp)
        compile_efi(nvidia, gsp)
        package(temp, small, pro, gsp, total)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as e:
        sys.exit(str(e))
