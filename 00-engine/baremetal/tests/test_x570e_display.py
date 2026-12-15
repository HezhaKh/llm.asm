"""Exercise the real NASM display selection with in-memory EFI handles."""
import ctypes as C
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PCI, GOP, PATH = 0x4CF5B200, 0x9042A9DE, 0x09576E91
AMPERE, PRO = 0x220610DE, 0x2BB310DE
U64, U32, U8 = C.c_uint64, C.c_uint32, C.c_uint8
ERROR = 0x800000000000000E
STUB = """
bits 64
default rel
global desk_find_display,desk_fb,desk_w,desk_h,desk_pitch,desk_rgb
global desk_3080,desk_on_3080,desk_3080_id,mock
%define BY_PROTOCOL 2
%define WIDTH_UINT32 2
%define PCI_IO_PCI_READ 48
%define BS_FREE_POOL 72
%define BS_HANDLE_PROTOCOL 152
%define BS_LOCATE_HANDLE_BUFFER 312
%macro boot_call 1
    mov r9d,%1
    mov rax,[mock]
    call efi_call
%endmacro
%define reserve_align alignb
section .text
efi_call:
    push rbp
    mov rbp,rsp
    and rsp,-16
    call rax
    leave
    ret
%include "x570e/display.inc"
section .data
pci_io_guid: dd 0x4cf5b200
DISPLAY_DATA
section .bss
mock: resq 1
DISPLAY_BSS
"""


def test_display():
    with tempfile.TemporaryDirectory() as tmp:
        src, obj, lib = [Path(tmp) / ("display." + ext) for ext in ("asm", "o", "so")]
        src.write_text(STUB)
        subprocess.run(["nasm", "-Werror", "-f", "elf64", src, "-o", obj], cwd=ROOT, check=True)
        subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", obj, "-o", lib], check=True)
        asm = C.CDLL(str(lib))

    # The first GOP is on the PRO, the second is a child of the 3080.
    pci = (U64 * 2)(1, 2)
    gops = (U64 * 2)(3, 4)
    ids = {1: PRO, 2: AMPERE}
    parents = {3: 1, 4: 2}
    info = [(U32 * 9)(0, 1024, 768, fmt, 0, 0, 0, 0, 1088) for fmt in (1, 0)]
    mode = [(U64 * 5)(1, C.addressof(item), 36, base, 1088 * 4 * 768)
            for item, base in zip(info, (0x100000000, 0x200000000))]
    outputs = [(U64 * 4)(0, 0, 0, C.addressof(m)) for m in mode]
    outstanding = set()
    bad_calls = []

    @C.CFUNCTYPE(U64, *([U64] * 5))
    def read(io, width, offset, count, buf):
        if (width, offset, count) != (2, 0, 3):
            bad_calls.append("PCI read")
            return ERROR
        (U32 * 3).from_address(buf)[:] = (ids[U64.from_address(io).value], 2, 3 << 24)
        return 0

    cards = [(U64 * 7)(i, 0, 0, 0, 0, 0, C.cast(read, C.c_void_p).value) for i in pci]

    @C.CFUNCTYPE(U64, *([U64] * 6))
    def boot(a, b, c, d, e, slot):
        if slot == 312:
            handles = {PCI: pci, GOP: gops}[U32.from_address(b).value]
            U64.from_address(d).value = len(handles)
            U64.from_address(e).value = C.addressof(handles)
            outstanding.add(C.addressof(handles))
        elif slot == 72:
            outstanding.remove(a)
        elif slot == 152:
            guid = U32.from_address(b).value
            if guid == PCI:
                value = C.addressof(cards[a - 1])
            elif guid == GOP:
                value = C.addressof(outputs[a - 3])
            elif guid == PATH:
                value = parents.get(a, 0)
                if not value:
                    return ERROR
            else:
                bad_calls.append(guid)
                return ERROR
            U64.from_address(c).value = value
        elif slot == 184 and U32.from_address(a).value == PCI:
            U64.from_address(c).value = U64.from_address(b).value
        else:
            bad_calls.append(slot)
            return ERROR
        return 0

    U64.in_dll(asm, "mock").value = C.cast(boot, C.c_void_p).value

    def check(which, card):
        assert asm.desk_find_display() == int(which is not None)
        assert not outstanding and not bad_calls
        assert U8.in_dll(asm, "desk_3080").value == bool(card)
        assert U32.in_dll(asm, "desk_3080_id").value == card
        assert U8.in_dll(asm, "desk_on_3080").value == (which == 1)
        assert U64.in_dll(asm, "desk_fb").value == (mode[which][3] if which is not None else 0)
        if which is not None:
            assert U8.in_dll(asm, "desk_rgb").value == which
            assert [U32.in_dll(asm, "desk_" + k).value for k in ("w", "h", "pitch")] == [1024, 768, 4352]

    for card in (AMPERE, 0x221610DE, 0x220A10DE):
        ids[2] = card
        check(1, card)
    ids[2] = 0x220810DE                 # 3080 Ti is not an eligible 3080
    check(0, 0)
    ids[2] = AMPERE
    parents.pop(4)
    check(0, AMPERE)
    parents[4] = 2
    for row, col, value in [(info[1], 1, 799), (info[1], 2, 599), (info[1], 2, 16385),
                            (info[1], 8, 1023), (info[1], 8, 16385), (info[1], 3, 2),
                            (mode[1], 0, 0), (mode[1], 1, 0), (mode[1], 2, 35),
                            (mode[1], 3, 0), (mode[1], 3, 2**64 - 4), (mode[1], 4, 4352 * 768 - 1)]:
        old, row[col] = row[col], value
        check(0, AMPERE)
        row[col] = old
    info[0][3] = info[1][3] = 3         # PixelBltOnly
    check(None, AMPERE)


if __name__ == "__main__":
    test_display()
    print("PASS X570-E GOP selection, fallback and bounds")
