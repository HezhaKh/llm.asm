"""Exercise the actual EFI upload and SHA routines with simulated disk and DMA.
Optional GGUF argument also runs against a complete 35B Q8_0 model.
"""
import ctypes as c
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'x570e'))
from build import PART, PRO_SHA

ASM = """
bits 64
default rel
%include "load/bm_model.inc"
%define X570E_USB_WD_S 300
%define WD_CODE_XFER 0
%macro say 1
%endmacro
section .text
global x570e_upload, sha256_detect, bm_models, stream_size, stream_sha256, reader
%include "load/sha256.inc"
%include "x570e/stream.inc"
print_dec:
watchdog:
nl:
x570e_part_path:
close_volume:
    ret
open_volume:
    mov eax,1
    ret
load_file:
    mov edx,ebx
    jmp [reader]
section .data
%include "load/sha256_data.inc"
section .bss
bm_models: resb BM_MODEL_SIZE
stream_size: resq 1
stream_sha256: resb 32
reader: resq 1
sha256_ctx: resd 8
sha256_pad: resb 128
sha256_use_ni: resb 1
x570e_model_path: resb 1
"""

RD = c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_size_t, c.c_uint)
DMA = c.CFUNCTYPE(None, c.c_uint64, c.c_void_p, c.c_size_t)


def exercise(file, size, part_size, prefix, offset, pin, tmp, real=False):
    count = (size + part_size - 1) // part_size
    src = tmp / f"test-{size}.asm"
    obj, lib = src.with_suffix(".o"), src.with_suffix(".so")
    src.write_text(ASM)
    subprocess.run(["nasm", "-f", "elf64", "-Werror", f"-DX570E_PRO_PARTS={count}",
                    f"-DX570E_PART_BYTES={part_size}", f"-DX570E_PREFIX={prefix}",
                    src, "-o", obj], cwd=ROOT, check=True)
    subprocess.run(["ld", "-shared", "-Bsymbolic", obj, "-o", lib], check=True)
    code = c.CDLL(str(lib))
    code.sha256_detect()
    code.x570e_upload.argtypes = [c.c_uint64, c.c_size_t, c.c_size_t, DMA]
    buf = c.create_string_buffer(prefix + part_size)
    start = c.addressof(buf)
    record = (c.c_uint64 * 2).in_dll(code, "bm_models")
    record[:] = start, part_size
    c.c_uint64.in_dll(code, "stream_size").value = size
    digest = (c.c_ubyte * 32).in_dll(code, "stream_sha256")
    digest[:] = pin
    assert file.readinto(memoryview(buf)[:part_size]) == part_size
    header = buf[:prefix]
    destination = 0x201a000000
    missing = corrupt = None
    copied = 0
    reads = []
    errors = []

    @RD
    def read(ptr, n, i):
        if ptr != start + prefix or n != min(part_size, size-i*part_size):
            errors.append(("read", ptr, n, i))
            return 0
        reads.append(i)
        if i == missing:
            return 0
        file.seek(i*part_size)
        target = (c.c_ubyte * n).from_address(ptr)
        if file.readinto(target) != n:
            return 0
        if i == corrupt:
            target[n-1] ^= 128
        return 1

    @DMA
    def send(dest, ptr, n):
        nonlocal copied
        if (dest != destination + copied or n > size - offset - copied or
                ptr != start + (prefix if copied else offset) or buf[:prefix] != header):
            errors.append(("DMA", dest, ptr, n))
            return
        if not real:
            file.seek(offset + copied)
            if c.string_at(ptr, n) != file.read(n) and corrupt is None:
                errors.append("wrong DMA contents")
        copied += n

    c.c_void_p.in_dll(code, "reader").value = c.cast(read, c.c_void_p).value

    def run(off=offset, length=size-offset):
        nonlocal copied
        copied = 0
        reads.clear()
        result = code.x570e_upload(destination, off, length, send)
        assert not errors, errors
        assert buf[:prefix] == header
        return result

    assert run(0, size) != 0 and not reads
    assert run(prefix+1, size-prefix-1) != 0 and not reads
    assert run(length=size-offset-1) != 0 and not reads
    assert run() == 0 and copied == size-offset
    assert reads == list(range(1, count))
    if not real:
        # Refresh part zero, which the production loader authenticates.
        for missing, corrupt in [(1, None), (None, 1), (None, count-1)]:
            file.seek(0)
            assert file.readinto(memoryview(buf)[:part_size]) == part_size
            assert run() != 0 and copied < size-offset
    print(f"PASS stream: {size} bytes, {count} parts, {prefix}-byte prefix, SHA-256 {pin.hex()}")


def main():
    with tempfile.TemporaryDirectory() as work:
        for tail in (0, 1, 63, 64, 129):
            data = (bytes(range(251)) * 105)[:24576 + tail]
            exercise(io.BytesIO(data), len(data), 8192, 2048, 1976,
                     hashlib.sha256(data).digest(), Path(work))
        if len(sys.argv) == 2:
            with open(sys.argv[1], "rb", buffering=0) as f:
                assert f.seek(0, 2) == 36_903_139_968
                f.seek(0)
                exercise(f, 36_903_139_968, PART, 16 << 20, 10_989_696,
                         bytes.fromhex(PRO_SHA), Path(work), real=True)


if __name__ == "__main__":
    main()
