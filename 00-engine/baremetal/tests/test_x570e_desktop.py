"""Run the M5 framebuffer UI on guarded RAM with a mock GOP."""

import ctypes as C
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STUB = """
bits 64
default rel
global desk_start, desk_stop, desk_panel, desk_scroll, desk_write, desk_clear
global desk_w, desk_h, desk_pitch, desk_fb, desk_rgb, desk_on_3080, desk_tab
global ds_chat_cols, ds_side_cols, ds_col, ds_count, ds_shift, ds_rows
global ds_rect, ds_glyph, ds_history, available
section .text
desk_find_display:
    movzx eax,byte [available]
    ret
%include "x570e/desktop.inc"
section .data
DESKTOP_DATA
section .bss
available: resb 1
desk_w: resd 1
desk_h: resd 1
desk_pitch: resd 1
desk_fb: resq 1
desk_rgb: resb 1
desk_on_3080: resb 1
DESKTOP_BSS
"""


def test_desktop():
    with tempfile.TemporaryDirectory() as tmp:
        src, obj, lib = [Path(tmp) / ("desktop." + ext) for ext in ("asm", "o", "so")]
        src.write_text(STUB)
        subprocess.run(["nasm", "-Werror", "-f", "elf64", src, "-o", obj], cwd=ROOT, check=True)
        subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", obj, "-o", lib], check=True)
        asm = C.CDLL(str(lib))

    def var(name, kind=C.c_uint32):
        return kind.in_dll(asm, name)

    assert asm.desk_start() == 0
    asm.desk_write(b"no framebuffer")
    var("available", C.c_ubyte).value = 1
    tab = var("desk_tab", C.c_ubyte)
    for width, height, rgb in [(800, 600, 0), (1280, 800, 1), (1920, 1080, 0),
                               (1280, 2160, 0), (3840, 2160, 1)]:
        pitch = 4 * width + 32
        fb = C.create_string_buffer(pitch * (height + 2))
        C.memset(fb, 0xCD, len(fb))
        var("desk_fb", C.c_void_p).value = C.addressof(fb) + pitch
        var("desk_w").value, var("desk_h").value = width, height
        var("desk_pitch").value = pitch
        var("desk_rgb", C.c_ubyte).value = rgb
        assert asm.desk_start() == 1
        assert var("ds_side_cols").value >= 32 and 20 <= var("ds_rows").value <= 80
        assert (bytes.fromhex("58e7ff00" if rgb else "ffe75800") in fb.raw)
        cols = var("ds_chat_cols").value
        asm.desk_write(b"x" * cols + b"z\x08\x08")
        assert var("ds_col").value == cols - 1 and var("ds_count").value == 1
        asm.desk_clear()
        asm.desk_write(b"".join(f"You> {i}\nQwen> {i}\n".encode() for i in range(180)))
        assert var("ds_count").value == 256
        current = fb.raw
        asm.desk_scroll(1)
        assert var("ds_shift").value and fb.raw != current
        asm.desk_scroll(-1)
        assert fb.raw == current
        asm.desk_panel(b"GPU\nLoad 100%")
        current = fb.raw
        tab.value = 4
        asm.desk_panel(b"")
        app = fb.raw
        asm.desk_panel(b"must not overwrite app")
        assert app != current and fb.raw == app
        tab.value = 1
        asm.desk_panel(b"GPU\nLoad 100%")
        assert fb.raw == current
        asm.ds_rect(width - 1, 0, 2, 1, 0)
        asm.ds_glyph(0, height - 1, 65, 0, 0)
        assert fb.raw == current
        asm.desk_stop()
        assert not any((C.c_ubyte * 65536).in_dll(asm, "ds_history"))
        assert fb[:pitch] == fb[-pitch:] == b"\xCD" * pitch
        assert all(fb[pitch * i - 32:pitch * i] == b"\xCD" * 32 for i in range(2, height + 2))


if __name__ == "__main__":
    test_desktop()
    print("PASS X570-E framebuffer, scrollback, app switching and RGB/BGR guards")
