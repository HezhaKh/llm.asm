"""Exercise Tiny C against the real M5 desktop with a deterministic clock."""
import ctypes as C
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STUB = """
bits 64
default rel
global app_load, app_key, app_stop, app_pump, app_redraw, app_error
global app_running, app_focus, now
global desk_start, desk_tab, desk_panel, desk_fb, desk_w, desk_h, desk_pitch
global ds_side_x, ds_side_cols, ds_u, ds_x0, ds_y0, ds_rows, ds_line
section .text
%define APPS_TEST_CLOCK
app_clock:
    mov rax,[now]
    ret
desk_find_display:
    mov eax,1
    ret
%include "x570e/desktop.inc"
%include "x570e/apps.inc"
APPS_TABLE
section .data
DESKTOP_DATA
APPS_DATA
section .bss
%macro reserve_align 1
    alignb %1
%endmacro
now: resq 1
desk_fb: resq 1
desk_w: resd 1
desk_h: resd 1
desk_pitch: resd 1
desk_rgb: resb 1
desk_on_3080: resb 1
DESKTOP_BSS
APPS_BSS
"""


def test_apps():
    with tempfile.TemporaryDirectory() as tmp:
        src, obj, lib = [Path(tmp) / ("apps." + ext) for ext in ("asm", "o", "so")]
        src.write_text(STUB)
        subprocess.run(["nasm", "-Werror", "-f", "elf64", src, "-o", obj], cwd=ROOT, check=True)
        subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", obj, "-o", lib], check=True)
        asm = C.CDLL(str(lib))

    def var(name, kind=C.c_uint32):
        return kind.in_dll(asm, name)

    asm.app_load.argtypes = [C.c_char_p]
    error = var("app_error", C.c_char * 128)
    focus = var("app_focus", C.c_ubyte)
    running = var("app_running", C.c_ubyte)
    tab = var("desk_tab", C.c_ubyte)
    now = var("now", C.c_uint64)
    assert not asm.app_load(None) and b"framebuffer" in error.value
    pitch = 800 * 4 + 16
    fb = C.create_string_buffer(pitch * 602)
    var("desk_fb", C.c_void_p).value = C.addressof(fb) + pitch
    var("desk_w").value, var("desk_h").value = 800, 600
    var("desk_pitch").value = pitch
    assert asm.desk_start() == 1
    tab.value = 4
    asm.desk_panel(b"")
    blank = fb.raw
    assert asm.app_load(None) == 1, error.value
    initial = fb.raw
    assert running.value and initial != blank
    now.value = 99
    asm.app_pump()
    assert fb.raw == initial
    now.value = 250
    asm.app_pump()
    elapsed = fb.raw
    assert elapsed != initial
    asm.app_key(32)
    assert fb.raw == elapsed             # ignored until focused
    focus.value = 1
    asm.app_key(32)
    paused = fb.raw
    now.value += 500
    asm.app_pump()
    assert fb.raw == paused != elapsed
    asm.app_key(ord("l"))
    assert fb.raw != paused
    asm.app_key(ord("r"))
    assert fb.raw == initial

    assert asm.app_load(b"int t; void on_tick(){t++;} void on_draw(){clear(t);}") == 1
    first = fb.raw
    now.value += 100
    asm.app_pump()
    assert fb.raw != first

    demo = b"int k; void on_key(int c){k=c;} void on_draw(){clear(k);}"
    assert asm.app_load(b"Example\n\x60\x60\x60c\r\n" + demo + b"\n\x60\x60\x60\nDone.") == 1
    asm.app_key(65)
    preserved = fb.raw
    for bad in [b"int main(){return 1;}", b"\x60\x60\x60c\n" + demo, b"!" * 16385, b"int x = ;"]:
        assert asm.app_load(bad) == 0 and error.value
        asm.app_redraw()
        assert running.value and fb.raw == preserved
    tab.value = 1
    asm.app_key(66)
    asm.app_pump()
    tab.value = 4
    asm.app_redraw()
    assert fb.raw == preserved

    # Cover the whole canvas from a negative origin. Text at either invalid
    # extreme must have no effect, and all bytes outside the panel stay put.
    assert asm.app_load(b"""void on_draw(){
        rect(-9,-4,2147483647,2147483647,0xabcdef);
        text(-1,0,"hi",42); text(win_w()-1,0,"hi",42);
        text(0,win_h()-1,"hi",42); text(0,0,32768,42);
    }""") == 1, error.value
    u = var("ds_u").value
    x = var("ds_x0").value + var("ds_side_x").value * u
    y = var("ds_y0").value + 10 * u
    w = var("ds_side_cols").value * u
    h = var("ds_rows").value * var("ds_line").value
    expected = bytearray(blank)
    for row in range(y, y + h):
        off = (1 + row) * pitch + 4 * x
        expected[off:off + 4 * w] = b"\xef\xcd\xab\0" * w
    assert fb.raw == expected

    for body, reason in [(b"while(1){}", b"Step limit"), (b"int z=0; num(0,0,1/z,12);", b"Division"),
                         (b"clear(1);clear(2);clear(3);clear(4);", b"drawing budget")]:
        assert not asm.app_load(b"void on_draw(){" + body + b"}"), error.value
        assert not running.value and not focus.value and reason in error.value, error.value
    assert asm.app_load(demo) == 1, error.value
    asm.app_stop()
    assert not running.value and not focus.value


if __name__ == "__main__":
    test_apps()
    print("PASS X570-E Tiny C demo, keyboard, redraw, clipped canvas, reload and VM limits")
