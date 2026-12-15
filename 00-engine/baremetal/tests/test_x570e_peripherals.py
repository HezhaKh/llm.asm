"""Exercise the real USB report and EFI calling convention against mock handles."""
import ctypes as C
from pathlib import Path
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
GUID = bytes.fromhex("d6682f2bd20ccf448e8bbba20b1b5b75")
NOT_FOUND = 0x800000000000000E
U64 = C.c_uint64
ASM = """
bits 64
default rel
global usb_report,chat_temp,mock,usb_io,no_method
%define reserve_align alignb
%define HTTP_MSG_TEXT_CAP 16384
%define CHAT_TEMP 8192
section .text
@EFI@
@CHAT@
%include "x570e/peripherals.inc"
usb_report:
    call peripheral_report
    mov rax,rdi
    ret
; Convert Microsoft's x64 EFI arguments back to SysV for Python.
locate: mov eax,312
    jmp dispatch
lookup: mov eax,152
    jmp dispatch
release: mov eax,72
    jmp dispatch
descriptor: mov eax,48
    jmp dispatch
unexpected: xor eax,eax
dispatch:
    mov rdi,rcx
    mov rsi,rdx
    mov rdx,r8
    mov rcx,r9
    mov r8,[rsp+40]
    mov r9d,eax
    jmp [mock]
section .data
bs: dq services
services:
    times 9 dq unexpected
    dq release
    times 9 dq unexpected
    dq lookup
    times 19 dq unexpected
    dq locate
usb_io:
    times 6 dq unexpected
    dq descriptor
    times 6 dq unexpected
PERIPHERAL_DATA
section .bss
mock: resq 1
no_method: resq 13
chat_temp: resb CHAT_TEMP
chat_decimal: resb 22
http_msg_text_buf: resb HTTP_MSG_TEXT_CAP
PERIPHERAL_BSS
"""


def build():
    bmb = (ROOT / "drivers/nvidia_gb20x/bmb.asm").read_text()
    chat = (ROOT / "x570e/chat.inc").read_text()
    constants = ("BY_PROTOCOL", "BS_FREE_POOL", "BS_HANDLE_PROTOCOL", "BS_LOCATE_HANDLE_BUFFER")
    efi = "".join(line for line in bmb.splitlines(True) if line.startswith(
        tuple("%define " + key + " " for key in constants)))
    efi += bmb[bmb.index("efi_call:"):bmb.index("%macro say ")]
    helpers = chat[chat.index("%macro chat_add "):chat.index("%macro chat_num ")]
    helpers += chat[chat.index("chat_append:"):chat.index("chat_match:")]
    with tempfile.TemporaryDirectory() as tmp:
        src, obj, lib = [Path(tmp) / ("usb." + ext) for ext in ("asm", "o", "so")]
        src.write_text(ASM.replace("@EFI@", efi).replace("@CHAT@", helpers))
        subprocess.run(["nasm", "-Werror", "-f", "elf64", src, "-o", obj], cwd=ROOT, check=True)
        subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", obj, "-o", lib], check=True)
        return C.CDLL(str(lib))


def device(code, vid=0x1234, pid=0x00AB):
    return struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x200, code, 0, 0, 64, vid, pid, 0x100, 1, 2, 3, 1)


def test_peripherals():
    asm = build()
    asm.usb_report.restype = C.c_void_p
    buf = C.addressof(U64.in_dll(asm, "chat_temp"))
    io = C.addressof(U64.in_dll(asm, "usb_io"))
    empty = C.addressof(U64.in_dll(asm, "no_method"))

    def run(rows=(), status=0, null=False):
        handles = (U64 * len(rows))(*range(1, len(rows) + 1))
        calls = []

        @C.CFUNCTYPE(U64, *([U64] * 6))
        def firmware(a, b, c, d, e, slot):
            if slot == 312 and a == 2 and c == 0 and C.string_at(b, 16) == GUID:
                calls.append("locate")
                if not status:
                    U64.from_address(d).value = len(rows)
                    U64.from_address(e).value = 0 if null else C.addressof(handles)
                return status
            if slot == 152 and 1 <= a <= len(rows) and C.string_at(b, 16) == GUID:
                calls.append(a)
                row = rows[a - 1]
                if row == "failed":
                    return NOT_FOUND
                U64.from_address(c).value = {"null": 0, "empty": empty}.get(row, io)
                return 0
            if slot == 48 and a == io:
                row = rows[calls[-1] - 1]
                calls.append("descriptor")
                if row == "error":
                    return NOT_FOUND
                C.memmove(b, row, len(row))
                return 0
            if slot == 72 and a == C.addressof(handles):
                calls.append("free")
                return 0
            calls.append("unexpected")
            return NOT_FOUND

        U64.in_dll(asm, "mock").value = C.cast(firmware, C.c_void_p).value
        C.memset(buf, 0xA5, 8192)
        assert asm.usb_report() == buf
        expected = ["locate"]
        if not status and not null:
            for index, row in enumerate(rows[:64], 1):
                expected.append(index)
                if isinstance(row, bytes) or row == "error":
                    expected.append("descriptor")
            expected.append("free")
        assert calls == expected
        report, end, tail = C.string_at(buf, 8192).partition(b"\0")
        assert end and len(report) < 3000 and tail == b"\xA5" * len(tail)
        assert max(map(len, report.splitlines())) <= 33
        return report.decode("ascii")

    report = run([device(0), device(0), device(9, 0x0424, 0), device(0x42), device(0xFF)])
    assert "Interfaces  5" in report and "One device may use several rows." in report
    assert report.count("1234:00ab  00 per interface") == 2
    assert "0424:0000  09 hub" in report and "42 unknown" in report and "ff vendor specific" in report
    valid = device(3)
    report = run([valid, "failed", "null", "empty", "error", valid[:8], b"\x11" + valid[1:],
                  b"\x12\x02" + valid[2:], device(0, 0), device(0, 0xFFFF)])
    assert report.count("Descriptor unavailable") == 4
    assert report.count("Invalid device descriptor") == 5
    assert report.count("1234:00ab  03 human interface") == 1
    assert "none reported" in run() and "none reported" in run(status=NOT_FOUND)
    assert "unavailable" in run(status=NOT_FOUND - 1) and "unavailable" in run([valid], null=True)
    report = run([valid] * 65)
    assert report.count("human interface") == 64 and "Only the first 64" in report


if __name__ == "__main__":
    test_peripherals()
    print("X570-E UEFI USB report tests passed")
