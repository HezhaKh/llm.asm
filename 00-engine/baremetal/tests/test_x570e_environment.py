"""Run the NASM environment report on x86-64 Linux with cached loader fixtures."""
from pathlib import Path
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
HARNESS = """
bits 64
default rel
global _start
%define CHAT_TEMP 8192
%define HTTP_MSG_TEXT_CAP 16384
%define EH_VRAM_VA 0x2000000000
%define X570E_SMALL_NAME 'Qwen3.5-0.8B Q8_0'
%define X570E_LARGE_NAME 'Qwen3.5-35B-A3B Q4_K_M'
%define WIDTH_UINT32 2
%define BY_PROTOCOL 2
%define PCI_IO_PCI_READ 48
%define BS_LOCATE_HANDLE_BUFFER mock_locate
%define BS_HANDLE_PROTOCOL mock_protocol
%define BS_FREE_POOL mock_free
%macro boot_call 1
    call %1
%endmacro
%ifdef NO_BRAND
%imacro cpuid 0
    xor eax,eax
%endmacro
%elifdef LONG_BRAND
%imacro cpuid 0
    cmp eax,0x80000000
    jne %%leaf
    mov eax,0x80000004
    jmp %%done
%%leaf:
    mov eax,'ABCD'
    mov ebx,'EFGH'
    mov ecx,'IJKL'
    mov edx,'MNOP'
%%done:
%endmacro
%endif
section .text
_start:
    mov byte [chat_temp+OUTPUT],0xa5
    mov rbx,0x123456789abcdef0
%if COUNT
    call env_devices
    cmp byte [freed],EXPECT_FREE
    jne .bad
%else
    call env_report
%endif
    mov rax,0x123456789abcdef0
    cmp rbx,rax
    jne .bad
    lea rsi,[chat_temp]
    cmp rdi,rsi
    jne .bad
    cmp byte [chat_temp+OUTPUT],0xa5
    jne .bad
    mov edx,OUTPUT
    mov edi,1
    mov eax,1
    syscall
    xor edi,edi
    jmp .exit
.bad:
    mov edi,1
.exit:
    mov eax,60
    syscall

; Fake firmware objects. Reject anything except PCI handle enumeration,
; 12-byte config reads from offset zero, and one matching FreePool.
mock_locate:
    cmp edi,BY_PROTOCOL
    jne _start.bad
    lea rax,[pci_io_guid]
    cmp rsi,rax
    jne _start.bad
    test rdx,rdx
    jnz _start.bad
%if COUNT < 0
    mov rax,-1
    ret
%endif
    mov qword [rcx],COUNT
    lea rax,[handles]
    mov [r8],rax
    xor eax,eax
    ret
mock_free:
    lea rax,[handles]
    cmp rdi,rax
    jne _start.bad
    inc byte [freed]
    xor eax,eax
    ret
mock_protocol:
    lea rax,[pci_io_guid]
    cmp rsi,rax
    jne _start.bad
    mov [mock_io],rdi
    lea rax,[mock_io]
    mov [rdx],rax
    cmp edi,3
    sete al
    movzx eax,al
    ret
efi_call:
    lea r9,[mock_read]
    cmp rax,r9
    jne _start.bad
mock_read:
    cmp esi,WIDTH_UINT32
    jne _start.bad
    test edx,edx
    jnz _start.bad
    cmp ecx,3
    jne _start.bad
    mov eax,[rdi]
    cmp eax,4
    je .fail
    lea rsi,[cards]
    mov rax,[rsi+rax*8]
    mov [r8],eax
    shr rax,32
    mov [r8+8],eax
    xor eax,eax
    ret
.fail:
    mov rax,-1
    ret
; HELPERS
%include "x570e/environment.inc"
section .data
ENV_DATA
; STRINGS
pci_io_guid: dd 0x4cf5b200
mock_io: times 6 dq 0
    dq mock_read
handles:
%rep 40
    dq 1,2,3,4,5,6,7,8
%endrep
cards: dq 0
    dd 0x220610de,0x03000001,0x2bb310de,0x030200ab
    dq 0,0,-1
    dd 0x149c1022,0x0c033001,0x00011234,0x01080211,0x00021234,0xffabcd00
m_sum: dq 48991 << 20
eh_vram_base: dq 384 << 20
eh_vram_limit: dq 47500 << 20
desk_w: dd 3840
desk_h: dd 2160
desk_3080_id: dd 0x220a10de
desk_active: db ACTIVE
desk_3080: db FOUND
desk_on_3080: db MATCHED
chat_effort: db EFFORT
x570e_large: db LARGE
eh_vram_va_cur: dq EH_VRAM_VA+(CURSOR << 20)
section .bss
ENV_BSS
freed: resb 1
chat_temp: resb CHAT_TEMP
chat_decimal: resb 22
http_msg_text_buf: resb HTTP_MSG_TEXT_CAP
"""


def test_environment():
    # Assemble the actual helpers without the full chat loop or its stub report.
    chat = (ROOT / "x570e/chat.inc").read_text()
    helpers = [re.search(rf"^%macro {name} .*?^%endmacro", chat, re.M | re.S)[0]
               for name in ("chat_add", "chat_num")]
    helpers += [re.search(rf"^{name}:\n(?:[ .;].*\n|\n)+", chat, re.M)[0]
                for name in ("chat_append", "chat_uint", "chat_model", "chat_hardware", "chat_effort_name")]
    strings = [re.search(rf"^{name}: +db .*", chat, re.M)[0] for name in
               ("chat_engine", "chat_lf", "chat_small", "chat_large", "chat_off", "chat_low",
                "chat_high", "chat_monitor", "chat_missing", "chat_spare")]
    with tempfile.TemporaryDirectory() as tmp:
        src, obj, exe = [Path(tmp) / name for name in ("env.asm", "env.o", "env")]
        src.write_text(HARNESS.replace("; HELPERS", "\n".join(helpers))
                       .replace("; STRINGS", "\n".join(strings)))

        def report(**changes):
            flags = dict(ACTIVE=1, FOUND=1, MATCHED=1, EFFORT=2, LARGE=1, CURSOR=22000, COUNT=0)
            flags.update(changes)
            flags.update(OUTPUT=3072 if flags["COUNT"] else 600, EXPECT_FREE=int(flags["COUNT"] > 0))
            subprocess.run(["nasm", "-Werror", "-f", "elf64", src, "-o", obj,
                            *(f"-D{k}={v}" for k, v in flags.items())], cwd=ROOT, check=True)
            subprocess.run(["ld", "-z", "noexecstack", obj, "-o", exe], check=True)
            data = subprocess.check_output([exe], timeout=5)
            text, nul, tail = data.partition(b"\0")
            assert nul and not any(tail) and text.endswith(b"\n")
            assert max(map(len, text.splitlines())) <= 33
            return " ".join(text.decode("ascii").split())

        live = report()
        assert "No installed OS in use CPU " in live and "RTX PRO 5000 Blackwell" in live
        assert "Qwen3.5-35B-A3B Q4_K_M Effort high" in live
        assert "48991 MiB Engine usable 47116 MiB Allocated 21616 MiB" in live
        assert "3840 x 2160 RTX 3080 drives display." in live and "10de:220a" in live
        spare = report(MATCHED=0, LARGE=0, EFFORT=1, LONG_BRAND=1, CURSOR=384)
        assert "ABCDEFGHIJKLMNOP" * 3 in spare.replace(" ", "")
        assert "Qwen3.5-0.8B Q8_0 Effort low" in spare and "Allocated 0 MiB" in spare
        assert "Idle for inference." in spare and "10de:220a" in spare
        text = report(ACTIVE=0, FOUND=0, MATCHED=0, EFFORT=0, NO_BRAND=1, CURSOR=0)
        assert "brand unavailable" in text and "Allocated unknown" in text
        assert "Effort off" in text and "UEFI text console" in text and "10de:" not in text
        pci = report(COUNT=8)
        assert "10de:2206 030000 Display" in pci and "10de:2bb3 030200 Display" in pci
        assert "1022:149c 0c0330 USB" in pci and "1234:0001 010802 NVM storage" in pci
        assert "1234:0002 ffabcd Other" in pci and "Unreadable handles 3" in pci
        assert "[PCI list truncated]" in report(COUNT=320)
        assert "inventory unavailable" in report(COUNT=-1)
        assert "inventory unavailable" in report(COUNT=4097)


if __name__ == "__main__":
    test_environment()
    print("PASS local environment, CPU brand, VRAM, display roles and PCI inventory")
