"""Assemble the two GA10x PCI tables without firmware, a model or a GPU."""
from pathlib import Path
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def assemble(target, tmp):
    flags = subprocess.check_output(
        ["make", "-s", "--no-print-directory", "-f", "Makefile", "-f", "-",
         f"TARGET={target}", "print-defines"],
        cwd=ROOT, input="print-defines:\n\t@echo $(TARGET_DEFINES)\n", text=True,
    ).split()
    src = tmp / "ids.asm"
    src.write_text('bits 64\n%include "gpu_strings.inc"\n'
                   '%include "drivers/nvidia_ga10x/pci_ids.inc"\n'
                   'db GPU_CARD,0\n')
    out = tmp / "ids.bin"
    subprocess.run(["nasm", "-Werror", "-f", "bin", *flags, str(src), "-o", str(out)],
                   cwd=ROOT, check=True)
    data = out.read_bytes()
    rows = {}
    for offset in range(0, len(data), 24):
        pci, _, name, arch, _, _ = struct.unpack_from("<6I", data, offset)
        if not pci:
            return rows, data
        assert pci not in rows
        assert b"SM86" in data[arch:].split(b"\0", 1)[0]
        rows[pci] = data[name:].split(b"\0", 1)[0]
    raise AssertionError("missing PCI table terminator")


def test_rtx3080():
    with tempfile.TemporaryDirectory() as folder:
        profile, data = assemble("nvidia-rtx3080", Path(folder))
        generic, _ = assemble("nvidia-ga10x", Path(folder))
    assert set(profile) == {0x220610DE, 0x221610DE, 0x220A10DE}
    assert data.endswith(b"RTX 3080\0")
    assert b"12G" in profile[0x220A10DE]
    assert all(b"RTX 3080 " in sku and sku == generic[pci] for pci, sku in profile.items())
    assert b"RTX 3090 " in generic[0x220410DE]


if __name__ == "__main__":
    test_rtx3080()
    print("PASS RTX 3080 UEFI profile and generic GA10x PCI tables")
