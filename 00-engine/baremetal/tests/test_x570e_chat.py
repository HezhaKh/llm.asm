"""Exercise the offline Blackwell chat on x86-64 Linux without a GPU."""

from pathlib import Path
from io import BytesIO
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def requests(raw):
    data = BytesIO(raw)

    def number():
        return struct.unpack("<Q", data.read(8))[0]

    calls = []
    while data.tell() < len(raw):
        count, effort = number(), number()
        messages = [(number(), data.read(number())) for _ in range(count)]
        assert [role for role, _ in messages] == [0] + [1, 2] * ((count - 2) // 2) + [1]
        assert b"RTX PRO 5000" in messages[0][1]
        assert sum(len(body) for _, body in messages) <= 11264
        calls.append((effort, [body for _, body in messages]))
    return calls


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
            return run.stdout, requests(run.stderr)

        # A NUL models no key during each of the two stream callbacks.
        out, calls = chat(b"\rHx\bi\r\0\0q\r\0\0\x1b")
        assert b"Qwen> Hi?!\n" in out and b"Qwen> q?!\n" in out
        assert b"\x1b" not in out and b"Idle timeout." not in out
        assert calls[1][1][1:] == [b"Hi", b"Hi?!\n", b"q"]
        assert b"Qwen> " + b"x" * 1024 + b"?!" in chat(b"x" * 1025 + b"\r")[0]
        out, calls = chat(b"+\r\0after limit\r")
        assert b"Qwen> " + b"A" * 16384 + b" [reply or context limit]" in out
        assert calls[1][1][1:] == [b"after limit"]  # skip a pair larger than the budget
        _, calls = chat(b"".join(str(i).encode() + b"\r\0\0" for i in range(12)))
        assert calls[-1][1][1::2] == [str(i).encode() for i in range(3, 12)]

        # Only the word USB may trigger an automatic inventory attachment.
        for phrase in (b"My husband", b"libusb", b"usbmux"):
            out, calls = chat(phrase + b"\r")
            assert b"USB> " not in out and calls[0][1][-1] == phrase
        _, calls = chat(b"(uSb)?\r")
        assert b"QWEN.GGU" in calls[0][1][-1]

        out, calls = chat(b"List UsB\r\0\0/read   my notes.txt\rsummarize\r\0\0"
                          b"/detach\rno files\r\0\0/new\rstart fresh\r")
        assert b"USB> 0: boot USB" in out and b"USB> my notes.txt" in out
        assert b"Attached USB data" in calls[0][1][-1] and b"QWEN.GGU" in calls[0][1][-1]
        assert calls[1][1][1] == b"List UsB"  # attachment is not part of the saved question
        assert b"my notes.txt" in calls[1][1][-1] and b"QWEN.GGU" not in calls[1][1][-1]
        assert calls[2][1][-1] == b"no files"
        assert calls[3][1][1:] == [b"start fresh"]
        _, calls = chat(b"\xf2list\r\0\0/clear\rnext\r", "graphics")
        assert b"QWEN.GGU" in calls[0][1][-1] and calls[1][1][1:] == [b"next"]

        # Nonzero effort invokes one progress callback before streaming.
        out, calls = chat(b"/effort low\rfirst\r\0\0\0/EFFORT HIGH\rsecond\r\0\0\0"
                          b"/effort off\rlast\r", "graphics")
        assert [effort for effort, _ in calls] == [1, 2, 0]
        assert b"Qwen> second?!\n" in out
        _, calls = chat(b"large\r", "large")
        assert calls[0][0] == 2 and b"Qwen3.5-35B" in calls[0][1][0]
        out, calls = chat(b"hello\r\x1bnext\r")
        assert b"Qwen> hello [stopped]" in out and calls[1][1][1:] == [b"next"]
        out, calls = chat(b"/effort high\rhello\r\x1bnext\r")
        assert b"Qwen>  [stopped]" in out and calls[1][1][1:] == [b"next"]
        assert chat(b"")[0].endswith(b"Idle timeout.\n")
        assert chat(b"", "dark", status=8)[0] == b""
        chat(b"!\r", status=7)


if __name__ == "__main__":
    test_chat()
    print("PASS X570-E M5 offline chat with mock firmware and streaming engine")
