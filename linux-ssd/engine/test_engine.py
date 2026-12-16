#!/usr/bin/python3
"""CPU-only Linux smoke test. Run after build.sh with STAGING_ROOT [GGUF]."""
import contextlib
import io
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from urllib.error import HTTPError


def abi_stub():
    """Check the real server's child arguments and framed request."""
    assert sys.argv[1:] == [
        "--model", "qwen35", "-m", "/var/lib/llm-asm/models/Qwen3.5-35B-A3B-Q8_0.gguf",
        "--serve-abi", "--gpu", "1", "--kv-fp16", "--max-seq", "262144"]
    source = sys.stdin.buffer
    while header := source.read(16):
        kind, size, ticket = struct.unpack("<IIQ", header)
        body = source.read(size)
        if kind == 0x1001:
            assert struct.unpack_from("<If", body) == (8192, 0.5)
            assert body[8:].startswith(b"<|im_start|>system\nLocal<|im_end|>\n<|im_start|>user\n")
            assert body.endswith(b"Hello<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n")
            assert size > 262144
            reply, data = 0x1101, struct.pack("<II", 70000, 0)
            pieces = iter([b"Hello", b"!"])
        elif kind == 0x1002:
            data = next(pieces, b"")
            reply = 0x1102 if data else 0x1103
        else:
            assert kind == 0x1003
            reply, data = 0x1104, b""
        sys.stdout.buffer.write(struct.pack("<IIQ", reply, len(data), ticket) + data)
        sys.stdout.buffer.flush()


def test_profile():
    directory = Path(sys.argv[1]).resolve() / "opt/llm-asm/engine"
    sys.path.insert(0, str(directory))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "00-engine/runtime/http-server"))
    import launch
    import test_server

    assert launch.ENGINE == directory
    pro = "00000000:0A:00.0, 0x2BB310DE, 48252, NVIDIA RTX PRO 5000 Blackwell, Disabled\n"
    rtx = "00000000:01:00.0, 0x221610DE, 10240, NVIDIA GeForce RTX 3080, Enabled\n"
    with contextlib.redirect_stdout(io.StringIO()):
        assert launch.select_gpu(pro + rtx) == launch.select_gpu(rtx + pro) == 1
        assert launch.select_gpu(rtx.replace("01:", "11:") + pro) == 0
        for bad in (rtx, pro + pro, pro.replace("48252", "8192"), pro + pro.replace("0A:", "0B:")):
            try:
                launch.select_gpu(bad)
            except ValueError:
                continue
            raise AssertionError("Unsafe GPU selection")
    args = launch.command(1)
    assert args[7:11] == ["--host", "127.0.0.1", "--port", "8080"]
    test_server.BINARY = Path(args[0])
    test_server.check_elf()
    with tempfile.TemporaryDirectory() as temp:
        # The upstream harness binds a random loopback port and reaps both processes.
        stub = Path(temp) / "qwen35"
        shutil.copyfile(__file__, stub)
        stub.chmod(0o755)
        args[2] = str(stub)
        del args[7:11]
        with test_server.server(*args[1:]) as api:
            assert api.json("/health") == {"status": "ok"}
            assert api.json("/v1/models")["data"][0]["id"] == "qwen35"
            body = {"model": "qwen35", "messages": [{"role": "system", "content": "Local"},
                    {"role": "user", "content": " test" * 69000 + "Hello"}],
                    "max_tokens": 8192, "temperature": 0.5}
            assert api.json(test_server.CHAT, body)["choices"][0]["message"]["content"] == "Hello!"
            assert api.frames(test_server.CHAT, body)[0] == "Hello!"
            try:
                api.json(test_server.CHAT, dict(body, max_tokens=8193))
            except HTTPError as exc:
                assert exc.code == 400
            else:
                raise AssertionError("Missing generation limit")
            assert api.raw(b"POST /v1/completions HTTP/1.1\r\nHost: test\r\n"
                           b"Content-Length: 1048577\r\n\r\n").startswith(b"HTTP/1.1 413")
    print("PASS GPU ordering, refusal cases, native HTTP, IPC, Qwen3 formatting, SSE and limits")

    if len(sys.argv) == 3:
        command = [directory / "qwen35", "--model", "qwen35", "-m", sys.argv[2]]
        inspect = command + ["--inspect", "--kv-fp16", "--max-seq", "262144"]
        assert subprocess.check_output(inspect).strip() == b"tensor count = 733"
        for invalid in (["--max-seq", "262145"], ["--kv-fp32"]):
            assert subprocess.run(inspect + invalid, capture_output=True).returncode == 1
        prompt = "<|im_start|>user\nHello<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
        ids = subprocess.check_output(command + ["--raw", "--tokenize", "-p", prompt])
        assert list(map(int, ids.split())) == [
            248045, 846, 198, 9419, 248046, 198, 248045, 74455, 198, 248068, 271, 248069, 271]
        print("PASS exact Q8_0 metadata, 262144 FP16 shape guard and ChatML tokenization")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--model"]:
        abi_stub()
    elif len(sys.argv) in (2, 3):
        test_profile()
    else:
        sys.exit("Usage: test_engine.py STAGING_ROOT [GGUF]")
