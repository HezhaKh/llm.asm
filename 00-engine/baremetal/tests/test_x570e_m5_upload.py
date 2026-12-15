"""Run the M5 upload ABI with Q8_0 geometry, no GPU or model download.

On x86-64 Linux run python3 tests/test_x570e_m5_upload.py [Q8_0.gguf].
Optional input is the real GGUF or its first 16 MiB. Only the header and
tokenizer are consumed. GPU memory, submissions and the USB reader are mocked.
"""
from pathlib import Path
import struct
import subprocess
import tempfile
import sys

from mk_synth_qwen35 import array, byte_vocab, gstr, scalar, tensor_bytes

ROOT = Path(__file__).resolve().parents[1]
FILE_BYTES = 36_903_139_968
DATA_OFFSET = 10_989_696
PREFIX = 16 << 20
OBJECTS = "bm_qwen35_main kernels nvrm_weak syscalls tokenizer math pretok".split()


def synthetic_header():
    # Same 733 tensor extents as Qwen3.5-35B-A3B-Q8_0. Use a padded byte
    # vocabulary and a metadata string to reproduce the exact data offset.
    params = {
        "context_length": 262144, "block_count": 40, "full_attention_interval": 4, "embedding_length": 2048,
        "attention.head_count": 16, "attention.head_count_kv": 2,
        "attention.key_length": 256, "rope.dimension_count": 64,
        "rope.freq_base": 1.0e7, "attention.layer_norm_rms_epsilon": 1.0e-6,
        "ssm.state_size": 128, "ssm.conv_kernel": 4, "ssm.group_count": 16,
        "ssm.time_step_rank": 32, "expert_count": 256, "expert_used_count": 8,
        "expert_feed_forward_length": 512, "expert_shared_feed_forward_length": 512,
    }
    tokens = byte_vocab()
    tokens += ["x"] * (248320 - len(tokens))
    meta = {
        "general.architecture": scalar("qwen35moe"),
        "general.name": scalar("Qwen3.5-35B-A3B-Q8_0"),
        "tokenizer.ggml.tokens": array(tokens, 8),
        "tokenizer.ggml.merges": array(["a b", "ab c"], 8),
        "tokenizer.ggml.token_type": array([1] * len(tokens), 5),
    }
    meta.update(("qwen35moe." + k, scalar(v)) for k, v in params.items())
    index = bytearray()
    count = size = 0

    def add(name, dims, dtype=8):
        nonlocal count, size
        index.extend(gstr(name) + struct.pack(f"<I{len(dims)}QIQ", len(dims), *dims, dtype, size))
        count += 1
        size += tensor_bytes(dims, dtype)

    add("output.weight", (2048, len(tokens)))
    add("output_norm.weight", (2048,), 0)
    add("token_embd.weight", (2048, len(tokens)))
    for n in range(40):
        block = f"blk.{n}."
        for name in ("attn_norm", "post_attention_norm", "ffn_gate_inp_shexp"):
            add(block + name + ".weight", (2048,), 0)
        add(block + "ffn_gate_inp.weight", (2048, 256), 0)
        for name in ("gate", "up", "down"):
            shape = (512, 2048) if name == "down" else (2048, 512)
            add(block + f"ffn_{name}_exps.weight", (*shape, 256))
            add(block + f"ffn_{name}_shexp.weight", shape)
        if n % 4 == 3:
            for name, cols in (("q", 8192), ("k", 512), ("v", 512)):
                add(block + f"attn_{name}.weight", (2048, cols))
            add(block + "attn_output.weight", (4096, 2048))
            for name in ("q", "k"):
                add(block + f"attn_{name}_norm.weight", (256,), 0)
        else:
            add(block + "attn_qkv.weight", (2048, 8192))
            add(block + "attn_gate.weight", (2048, 4096))
            add(block + "ssm_out.weight", (4096, 2048))
            for name in ("alpha", "beta"):
                add(block + f"ssm_{name}.weight", (2048, 32))
            add(block + "ssm_conv1d.weight", (4, 8192), 0)
            add(block + "ssm_a", (32,), 0)
            add(block + "ssm_dt.bias", (32,), 0)
            add(block + "ssm_norm.weight", (128,), 0)
    assert count == 733 and size + DATA_OFFSET == FILE_BYTES
    data = struct.pack("<4sIQQ", b"GGUF", 3, count, len(meta) + 1)
    data += b"".join(gstr(k) + v for k, v in meta.items()) + gstr("padding")
    return data + scalar(" " * (DATA_OFFSET - len(data) - len(index) - 12)) + index


MOCK = r"""
bits 64
default rel
%include "m3/m3_env.inc"
extern bm_qwen35_entry
global _start
section .data
cfg:
    dq prefix, FILE_SIZE, alloc, dma, submit, noop, noop, ok
    dq log, pages, noop, 3000000, 0, hud, ops, run, 0, upload
next_gpu: dq 0x2020000000
next_cpu: dq sysmem
prefix: incbin "prefix.gguf"
section .bss
hud: resb 128
ops: resq 8
mode: resq 1
stats:
rc: resq 1
uploads: resq 1
gpu: resq 1
offset: resq 1
length: resq 1
sample_bytes: resq 1
submits: resq 1
desktop: resq 1
used: resq 1
stats_end:
alignb 4096
sysmem: resb 32<<20
source: resb (16<<20)+64
section .text
_start:
    mov rax,[rsp+16]
    mov al,[rax]
    mov [mode],al
    cmp al,'w'
    jne .truncate
    inc qword [cfg+M3E_GGUF_SIZE]       ; legal GGUF with a different length
.truncate:
    cmp al,'t'
    jne .prefix
    dec qword [cfg+M3E_GGUF_SIZE]       ; truncated final tensor
.prefix:
    cmp al,'p'
    jne .geometry
    mov qword [prefix+24],16<<20        ; first key exceeds resident prefix
.geometry:
    cmp al,'g'
    jne .start
    mov dword [prefix+CONTEXT_OFFSET],65536
.start:
    lea rdi,[cfg]
    call bm_qwen35_entry
    mov [rc],rax
    mov rax,[next_gpu]
    mov rdx,0x2020000000
    sub rax,rdx
    mov [used],rax
    mov eax,1
    mov edi,2
    lea rsi,[stats]
    mov edx,stats_end-stats
    syscall
    xor edi,edi
    mov eax,60
    syscall

; Mirror eh_alloc rounding. GPU addresses are virtual and never dereferenced.
alloc:
    test esi,3
    jnz pages
    mov ecx,4096
    cmp rdi,8<<20
    jb .small
    mov ecx,2<<20
.small:
    mov rax,[next_gpu]
    lea rax,[rax+rcx-1]
    lea rdx,[rdi+rcx-1]
    neg rcx
    and rax,rcx
    and rdx,rcx
    add rdx,rax
    mov [next_gpu],rdx
    ret
pages:
    mov rax,[next_cpu]
    lea rdx,[rax+rdi+4095]
    and rdx,-4096
    cmp rdx,source
    ja fail
    mov [next_cpu],rdx
    ret
upload:
    inc qword [uploads]
    mov [gpu],rdi
    mov [offset],rsi
    mov [length],rdx
    cmp byte [mode],'e'
    je ok
    ; Exercise a split at 16 MiB and the final partial transfer.
    lea rsi,[source]
    mov byte [rsi+(16<<20)-1],0x55
    mov byte [rsi+(16<<20)+63],0xAA
    mov edx,(16<<20)+64
    sub rsp,8
    call rcx
    add rsp,8
    xor eax,eax
    ret
dma:
    mov rax,[gpu]
    test rax,rax
    jz noop
    add rax,[sample_bytes]
    cmp rax,rdi
    jne noop
    cmp rdx,16<<20
    jne .tail
    cmp byte [rsi+rdx-1],0x55
    jne fail
    jmp .count
.tail:
    cmp rdx,64
    jne fail
    cmp byte [rsi+rdx-1],0xAA
    jne fail
.count:
    add [sample_bytes],rdx
    ret
submit:
    inc qword [submits]
noop:
    ret
run:
    inc qword [desktop]
    cmp byte [mode],'w'
    jne .full
    cmp qword [hud+8],65536
    jne fail
    cmp qword [hud+72],1280
    jne fail
    jmp ok
.full:
    cmp qword [hud+8],262144            ; HM_CTX_MAX
    jne fail
    cmp qword [hud+72],5120             ; HM_KV_MB
    jne fail
    ; Traverse every prefill window and decode exactly the last token.
    lea rdi,[source]
    mov esi,262143
    call [ops+24]
    xor edi,edi
    call [ops+40]
    cmp qword [hud],262144              ; HM_CTX_POS
    jne fail
ok:
    mov eax,1
    ret
log:
    mov rdx,rsi
    mov rsi,rdi
    mov edi,1
    mov eax,1
    syscall
    ret
fail:
    mov edi,1
    mov eax,60
    syscall
"""


def main():
    subprocess.run(["make", "m5blob"], cwd=ROOT, check=True)
    if len(sys.argv) > 1:
        with Path(sys.argv[1]).open("rb") as f:
            prefix = f.read(PREFIX)
        assert len(prefix) == PREFIX
    else:
        prefix = synthetic_header().ljust(PREFIX, b"\0")
    key = gstr("qwen35moe.context_length")
    ctx = prefix.index(key) + len(key) + 4
    assert struct.unpack_from("<I", prefix, ctx)[0] == 262144
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "prefix.gguf").write_bytes(prefix)
        (d / "mock.asm").write_text(MOCK)
        subprocess.run(["nasm", "-f", "elf64", "-Werror", f"-I{ROOT}/", f"-DFILE_SIZE={FILE_BYTES}",
                        f"-DCONTEXT_OFFSET={ctx}", "mock.asm", "-o", "mock.o"], cwd=d, check=True)
        blobs = [ROOT / f"build/m5blob/{name}.o" for name in OBJECTS]
        subprocess.run(["ld", "-static", "-nostdlib", "-z", "noexecstack", "-o", "mock",
                        "mock.o", *blobs], cwd=d, check=True)
        for mode in ("prefix", "truncated", "geometry", "error", "wrong_size", "success"):
            p = subprocess.run([d / "mock", mode], cwd=d, capture_output=True, timeout=30)
            assert p.returncode == 0, (mode, p.returncode, p.stdout, p.stderr)
            rc, uploads, gpu, offset, length, sample, submits, ran, used = struct.unpack("<9q", p.stderr)
            if mode in ("prefix", "truncated", "geometry"):
                assert (rc, uploads, submits, ran) == (-2, 0, 0, 0), mode
                continue
            assert uploads == 1 and gpu >= 0x2000000000
            assert offset == DATA_OFFSET and length == FILE_BYTES - DATA_OFFSET + (mode == "wrong_size")
            if mode == "error":
                assert (rc, sample, submits, ran) == (-2, 0, 0, 0)
                assert b"upload failed" in p.stdout
                continue
            assert (rc, sample, ran) == (0, PREFIX + 64, 1)
            if mode == "wrong_size":
                assert submits and (37 << 30) < used < (38 << 30)
                continue
            assert submits >= 2048 and (41 << 30) < used < (42 << 30)
            print(f"Q8_0 graph OK, {used:,} virtual VRAM bytes with 262144 tokens and 5120 MiB FP16 KV")


if __name__ == "__main__":
    main()
