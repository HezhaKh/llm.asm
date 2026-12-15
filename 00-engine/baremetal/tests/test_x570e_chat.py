"""Exercise the offline Blackwell chat on x86-64 Linux without a GPU."""

from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def test_chat():
    with tempfile.TemporaryDirectory() as folder:
        exe = Path(folder) / "chat"
        obj = exe.with_suffix(".o")
        subprocess.run(["nasm", "-Werror", "-f", "elf64", "tests/native_x570e_chat.asm",
                        "-o", obj], cwd=ROOT, check=True)
        subprocess.run(["ld", "-z", "noexecstack", "-o", exe, obj], check=True)

        def chat(keys, *args, status=0):
            run = subprocess.run([exe, *args], input=keys, capture_output=True, timeout=5)
            assert run.returncode == status, (run.returncode, run.stdout[-100:])
            return run.stdout

        # Each generated chunk also checks for Escape.
        out = chat(b"\rHx\bi\r\0\0q\r\0\0\x1b")
        assert b"Qwen> Hi?!\n" in out and b"Qwen> q?!\n" in out
        assert b"\x1b" not in out and b"Idle timeout." not in out
        assert b"Qwen> " + b"x" * 512 + b"?!" in chat(b"x" * 513 + b"\r")
        assert b"Qwen> " + b"A" * 4096 + b" [reply limit]" in chat(b"+\r")
        assert chat(b"hello\r\x1b").endswith(b"Qwen> hello")
        assert chat(b"").endswith(b"Idle timeout.\n")
        assert chat(b"", "dark", status=8) == b""
        chat(b"!\r", status=7)


if __name__ == "__main__":
    test_chat()
    print("PASS X570-E M5 offline chat with mock firmware and streaming engine")
