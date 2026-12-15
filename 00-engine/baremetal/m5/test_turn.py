"""Run the M5 ChatML and decoding code on x86-64 Linux without firmware or a GPU."""

import ctypes as c
from pathlib import Path
import subprocess
import tempfile


# One ID per ASCII byte, four distinct control IDs, and scripted greedy
# predictions. Capture both the full GPU input sequence and streamed output.
STUBS = """
global bm_qwen35_generate, max_seq, inputs, output, predictions, position
section .data
tok_start: dd 256
tok_end: dd 257
tok_think: dd 258
tok_think_end: dd 259
max_seq: dq M5_CONTEXT
section .bss
text_ids: resd M5_TEXT_CAP+32
inputs: resd M5_CONTEXT
output: resd M5_CONTEXT
predictions: resd M5_CONTEXT
position: resq 1
pred_cur: resq 1
out_cur: resq 1
section .text
encode_text:
    mov rcx,rdx
    jrcxz .done
.next:
    movzx eax,byte [rsi]
    inc rsi
    stosd
    loop .next
.done:
    ret
m5_clear_state:
    mov qword [position],0
    lea rax,[predictions]
    mov [pred_cur],rax
    lea rax,[output]
    mov [out_cur],rax
    ret
m5_prefill_ids:
    mov rcx,rdx
    lea rdi,[inputs]
    mov rax,[position]
    lea rdi,[rdi+rax*4]
    add [position],rdx
    rep movsd
    ret
m5_decode_step:
    lea rcx,[inputs]
    mov rax,[position]
    mov [rcx+rax*4],edi
    inc qword [position]
m5_greedy_head:
    mov rcx,[pred_cur]
    mov eax,[rcx]
    add qword [pred_cur],4
    ret
m5_write_token:
    mov rcx,[out_cur]
    mov [rcx],edi
    add qword [out_cur],4
    ret
sys_clock_ns:
    xor eax,eax
    ret
"""


def build(folder):
    source = Path(__file__).with_name("bm_qwen35_main.asm").read_text()

    def part(start, stop):
        i = source.index(start)
        return source[i:source.index(stop, i)]

    # Assemble the production entry, prefix and decode loop unchanged. Leave
    # out the hardware-specific includes and the unrelated startup benchmark.
    asm = "\n".join((
        part("bits 64\n", "%include"),
        part("%define SELFTEST_N", "; Auto-generated"),
        part("section .rodata", "bm_qwen35_entry:"),
        part("blob_out:", "m5_print_vram_map:"),
        part("m5_push_msg:\n", "m5_selftest:\n"),
        part("bm_qwen35_generate:\n", "usage_error:\n"),
        STUBS,
    ))
    path = Path(folder) / "turn.asm"
    path.write_text(asm)
    obj = path.with_suffix(".o")
    lib = path.with_suffix(".so")
    subprocess.run(["nasm", "-Werror", "-f", "elf64", path, "-o", obj], check=True)
    subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", "-o", lib, obj],
                   check=True)
    return c.CDLL(str(lib))


def test_turn():
    with tempfile.TemporaryDirectory() as directory:
        engine = build(directory)
        qword = c.c_uint64
        ids = c.c_uint32 * 16384
        seq = qword.in_dll(engine, "max_seq")
        assert seq.value == 16384
        ptr = lambda buf: c.cast(buf, c.c_void_p).value
        texts = [c.create_string_buffer(s) for s in (b"S", b"1", b"A", b"2")]
        msgs = (qword * 12)()
        prefix = []
        for i, (role, buf) in enumerate(zip((0, 1, 2, 1), texts)):
            msgs[3*i:3*i+3] = role, ptr(buf), 1
            prefix += [256, *(b"system", b"user", b"assistant")[role], 10,
                       *buf.value, 257, 10]
        prefix += [256, *b"assistant\n", 258, 10]
        closed = [259, 10, 10]
        events = []

        def turn(effort, tokens, limit=12, capacity=16384, cancel=False):
            @c.CFUNCTYPE(c.c_int, qword, qword)
            def progress(used, budget):
                events.append((used, budget))
                return int(not cancel)

            events.clear()
            seq.value = capacity
            req = (qword * 8)(ptr(msgs), 4, limit, 0, 0, effort, 999, ptr(progress))
            stats = (qword * 4)()
            ids.in_dll(engine, "predictions")[:len(tokens)] = tokens
            assert engine.bm_qwen35_generate(req, stats) == 0
            n = qword.in_dll(engine, "position").value
            assert n <= capacity
            actual = ids.in_dll(engine, "inputs")[:n]
            out = ids.in_dll(engine, "output")[:stats[1]]
            return actual, out, req[6], stats[3]

        off = prefix + [10] + closed
        assert turn(0, [65, 257]) == (off + [65], [65], 0, 0)
        assert turn(3, [65, 257]) == (off + [65], [65], 0, 0)
        assert turn(1, [88, 259, 65, 257]) == (prefix + [88] + closed + [65], [65], 1, 0)
        for effort, budget in ((1, 256), (2, 2048)):
            hidden = [88] * budget
            assert turn(effort, hidden + [88, 65], limit=1) == (
                prefix + hidden + [10] + closed, [65], budget, 1)
            assert events == [(k, budget) for k in range(16, budget+1, 16)]
        assert turn(2, [88]*17, cancel=True) == (prefix + [88]*16, [], 16, 2)
        assert turn(1, [257, 65, 257]) == (prefix + [10] + closed + [65], [65], 0, 0)
        assert turn(2, [88, 88, 65], capacity=len(prefix)+6) == (
            prefix + [88, 10] + closed, [65], 1, 1)
        assert turn(2, [], capacity=len(prefix)+5) == ([], [], 0, 1)
        assert turn(0, [], capacity=len(off)) == ([], [], 0, 1)


if __name__ == "__main__":
    test_turn()
    print("PASS M5 system and history, effort budgets, callback, cancellation, context limits")
