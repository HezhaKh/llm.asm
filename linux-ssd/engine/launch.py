"""Select the PRO by PCI ID and start the local NASM HTTP engine."""
import csv
import os
from pathlib import Path
import re
import subprocess
import sys

MODEL = Path("/var/lib/llm-asm/models/Qwen3.5-35B-A3B-Q8_0.gguf")
ENGINE = Path(__file__).resolve().parent
PROFILE_BYTES = 36_903_139_968
CONTEXT = 262_144
PRO = 0x2BB310DE


def select_gpu(inventory):
    # NV_ESC_CARD_INFO in nvrm.asm is ranked by domain, bus, slot, function.
    # A CUDA index or device minor can put the 3080 first on a different boot.
    cards = {}
    for row in csv.reader(inventory.splitlines(), skipinitialspace=True):
        bdf, identifier, memory, name, display = (field.strip() for field in row)
        match = re.fullmatch(r"([0-9a-f]{4,8}):([0-9a-f]{2}):([0-9a-f]{2})\.([0-7])", bdf, re.I)
        if not match:
            raise ValueError(f"Invalid NVIDIA PCI address {bdf!r}")
        address = tuple(int(n, 16) for n in match.groups())
        if address in cards:
            raise ValueError(f"Duplicate NVIDIA PCI address {bdf}")
        cards[address] = (int(identifier, 16), int(memory))
        print(f"{bdf} {name}, PCI {identifier}, {memory} MiB, display active {display}", flush=True)
    ordered = sorted(cards)
    targets = [addr for addr in ordered if cards[addr][0] == PRO]
    if len(targets) != 1:
        raise ValueError("Expected one RTX PRO 5000 Blackwell (10de:2bb3)")
    target, = targets
    if cards[target][1] < 44 * 1024:
        raise ValueError("RTX PRO 5000 reports less than 44 GiB of VRAM")
    return ordered.index(target)


def command(index):
    # The server forwards --model qwen35 first. The final -m binds that
    # public API name to the local GGUF path in qwen35's option parser.
    args = [str(ENGINE / "asm-llm-server"), "--engine", str(ENGINE / "qwen35"),
            "--model", "qwen35", "--template", "qwen3",
            "--host", "127.0.0.1", "--port", "8080"]
    for token in ("-m", str(MODEL), "--serve-abi", "--gpu", str(index),
                  "--kv-fp16", "--max-seq", str(CONTEXT)):
        args.extend(("--engine-arg", token))
    return args


def main():
    if not MODEL.is_file() or MODEL.stat().st_size != PROFILE_BYTES:
        raise ValueError(f"Missing or incomplete Q8_0 file {MODEL}")
    with MODEL.open("rb") as model:
        if model.read(4) != b"GGUF":
            raise ValueError(f"Invalid GGUF header in {MODEL}")
    inventory = subprocess.check_output(
        ["/usr/bin/nvidia-smi", "--query-gpu=pci.bus_id,pci.device_id,memory.total,name,display_active",
         "--format=csv,noheader,nounits"], text=True, timeout=45)
    index = select_gpu(inventory)
    print(f"Loading {MODEL.name} on RTX PRO 5000, PCI rank {index}, FP16 KV, context {CONTEXT}",
          flush=True)
    args = command(index)
    os.execv(args[0], args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"llm.asm startup failed: {exc}")
