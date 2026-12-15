"""Exercise the stock WM's NASM presentation and counters on an in-memory GOP."""
import ctypes as C
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
U64, U32 = C.c_uint64, C.c_uint32
STUB = """
bits 64
default rel
%define X570E_OS
%define BY_PROTOCOL 2
%define WIDTH_UINT32 2
%define PCI_IO_PCI_READ 48
%define EH_VRAM_VA 0x2000000000
%define reserve_align alignb
%macro boot_call 1
    call mock_%1
%endmacro
global hud_init,hud_present,tui_probe_hw_info,tui_push_gpu_sample
global mode,info,fb,bar_base,bar_len,now,eh_seq,hud_gpu_hist,hud_peak
global m1_usable_fb,m2_vram_cur,m2_vram_limit,hud_temp_c,hud_pcie_gen,hud_pcie_width
section .text
mock_BS_LOCATE_HANDLE_BUFFER:
    mov eax,-1
    cmp dword [rsi],0x9042a9de         ; one GOP, no PCI inventory
    jne .out
    mov qword [rcx],1
    lea rax,[handle]
    mov [r8],rax
    xor eax,eax
.out:
    ret
mock_BS_HANDLE_PROTOCOL:
    mov [rdx],rdi
mock_BS_FREE_POOL:
    xor eax,eax
    ret
mock_184:                            ; no PCI parent for the mock GOP
efi_call:
    ud2
cfg_read32:
    mov eax,0x68
    cmp edx,0x34
    je .out
    mov eax,0x10
    cmp edx,0x68
    je .out
    mov eax,0x00840000                 ; negotiated Gen4 x8
.out:
    ret
net_now_ms:
    mov rax,[now]
    ret
%include "x570e/display.inc"
%include "x570e/hud.inc"
section .data
DISPLAY_DATA
HUD_DATA
pci_io_guid: dd 0x4cf5b200
handle: dq gop
gop: dq 0,0,0,mode
mode: dq 1,info,36,0,0
pci_io: dq 1
net_tsc_per_ms: dq 3000000
eh_vram_base: dq 2<<30
eh_vram_limit: dq 47<<30
eh_vram_va_cur: dq EH_VRAM_VA+(22<<30)
section .bss
fb: resq 1
now: resq 1
eh_seq: resq 2
net_tsc_base: resq 1
hud_uptime_ticks: resq 1
bar_base: resq 3
bar_len: resq 3
info: resd 9
width: resd 1
height: resd 1
stride: resd 1
hud_temp_c: resd 1
hud_pcie_gen: resd 1
hud_pcie_width: resd 1
draw_enabled: resb 1
hud_gpu_hist: resb 40
DISPLAY_BSS
HUD_BSS
"""


def test_hud():
    with tempfile.TemporaryDirectory() as tmp:
        asm, obj, lib = (Path(tmp) / f"hud.{ext}" for ext in ("asm", "o", "so"))
        asm.write_text(STUB)
        subprocess.run(["nasm", "-Werror", "-f", "elf64", asm, "-o", obj], cwd=ROOT, check=True)
        subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", obj, "-o", lib], check=True)
        ui = C.CDLL(str(lib))
    mode, info = (U64 * 5).in_dll(ui, "mode"), (U32 * 9).in_dll(ui, "info")
    bar, size = (U64 * 3).in_dll(ui, "bar_base"), (U64 * 3).in_dll(ui, "bar_len")
    now = U64.in_dll(ui, "now")
    for w, h, ow, oh in [(800, 600, 800, 500), (1024, 768, 1024, 640),
                         (1280, 800, 1280, 800), (1920, 1080, 1280, 800), (2560, 1600, 2560, 1600)]:
        pitch = w + 8
        buf = (U32 * (pitch * h + 2))()
        mode[3], mode[4] = C.addressof(buf) + 4, pitch * h * 4
        info[1], info[2], info[8] = w, h, pitch
        bar[1], size[1] = mode[3] - 4, 8
        assert ui.hud_init() == 0        # overlap with PRO BAR1
        size[1] = 4                      # adjacent is fine
        for fmt in (0, 1):
            info[3] = fmt
            C.memset(buf, 0xaa, C.sizeof(buf))
            assert ui.hud_init() == 1
            canvas = (U32 * (1280 * 800)).from_address(U64.in_dll(ui, "fb").value)
            canvas[:1280 * 2] = [0x112233] * 2560
            canvas[-1280 * 2:] = [0x112233] * 2560
            ui.hud_present()
            color = 0x112233 if fmt else 0x332211
            x, y = (w - ow) // 2, (h - oh) // 2
            start = 1 + y * pitch + x
            assert buf[start] == buf[start + pitch * (oh - 1) + ow - 1] == color
            assert buf[start + pitch * (oh // 2)] == 0
            assert buf[0] == buf[-1] == 0xaaaaaaaa
            assert all(buf[1 + i * pitch + w] == 0xaaaaaaaa for i in range(h))
            canvas[:1280] = [0] * 1280
            now.value += 40
            ui.hud_present()
            assert (0 < buf[start] < color) if ow < 1280 else (buf[start] == 0)
    ui.tui_probe_hw_info()
    assert [U32.in_dll(ui, n).value for n in ("hud_pcie_gen", "hud_pcie_width", "hud_temp_c")] == [4, 8, 0xffffffff]
    assert U64.in_dll(ui, "m1_usable_fb").value == 45 << 30
    assert U64.in_dll(ui, "m2_vram_limit").value - U64.in_dll(ui, "m2_vram_cur").value == 25 << 30
    for ms, commands in [(500, 300), (250, 75)]:
        now.value += ms
        U64.in_dll(ui, "eh_seq").value += commands
        ui.tui_push_gpu_sample()
    assert U32.in_dll(ui, "hud_peak").value == 600
    assert (C.c_uint8 * 40).in_dll(ui, "hud_gpu_hist")[-2:] == [100, 50]


if __name__ == "__main__":
    test_hud()
    print("PASS X570-E display scaling, BAR1 exclusion, VRAM and compute telemetry")
