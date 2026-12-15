"""Exercise the offline Blackwell chat on x86-64 Linux without a GPU."""

from pathlib import Path
from io import BytesIO
import struct
import subprocess
import tempfile
from typing import NamedTuple


ROOT = Path(__file__).resolve().parents[1]


class Request(NamedTuple):
    effort: int
    messages: list
    tab: int
    running: int


def requests(raw):
    data = BytesIO(raw)

    def number():
        return struct.unpack("<Q", data.read(8))[0]

    calls = []
    while data.tell() < len(raw):
        count, effort = number(), number()
        tab, running = data.read(2)
        messages = [(number(), data.read(number())) for _ in range(count)]
        assert [role for role, _ in messages] == [0] + [1, 2] * ((count - 2) // 2) + [1]
        assert b"RTX PRO 5000" in messages[0][1]
        assert sum(len(body) for _, body in messages) <= 11264
        calls.append(Request(effort, [body for _, body in messages], tab, running))
    return calls


def check_actions(chat):
    # Each scripted reply is split across two callbacks. Supply no keys until
    # both chunks have arrived, then respond to the firmware approval prompt.
    ask = b"Inspect the drive\r\0\0"
    gate = b"/access ask\r"
    note = b"LOCAL READ notes.txt"
    save = b"LOCAL SAVE NOTES.TXT\nNew file contents"
    fetch = b"LOCAL FETCH http://example.com/"
    result = b"Final answer"
    private = b"Test note contents"

    def retry(request, prefix=b"", answer=b""):
        out, calls = chat(prefix + ask + answer, "graphics", replies=(request, result))
        assert len(calls) == 2, (request, out)
        assert calls[0].messages[-1] == b"Inspect the drive"
        assert len(calls[1].messages) == 2
        last = calls[1].messages[-1]
        assert b"Inspect the drive" in last and last != calls[0].messages[-1]
        assert result in out
        return out, calls[1]

    out, calls = chat(b"/system\r/devices\r/peripherals\r", "large")
    assert b"Qwen3.5-35B / RTX PRO 5000 / mock firmware" in out and not calls
    assert b"Mock PCI inventory" in out and b"Mock peripheral report" in out

    for request, expected in (
        (b"LOCAL USB", b"QWEN.GGU"), (b"LOCAL FILES", b"QWEN.GGU"),
        (b"LOCAL LIST 1:/", b"photos"), (note, private),
        (b"LOCAL READ missing.txt", b"Test file unavailable"),
    ):
        # The default allows listing and reading. Only the final model answer
        # and original question belong in history, never a transient attachment.
        out, calls = chat(ask + b"\0\0again\r", replies=(request, result))
        assert out.count(b"<mock read>" if b"READ" in request else b"<mock list>") == 1
        assert len(calls) == 3 and expected not in calls[0].messages[-1]
        messages = calls[1].messages
        assert len(messages) == 2 and b"Inspect the drive" in messages[-1] and expected in messages[-1]
        assert calls[2].messages[1:] == [b"Inspect the drive", result, b"again"]

    # An explicit prior attachment survives a transient action.
    _, calls = chat(b"/read my notes.txt\r" + ask + b"\0\0again\r",
                    replies=(b"LOCAL USB", result))
    assert b"QWEN.GGU" in calls[1].messages[-1]
    assert b"my notes.txt" in calls[2].messages[-1] and b"QWEN.GGU" not in calls[2].messages[-1]

    # Listing remains available in ask mode. File creation always needs a Y.
    assert b"photos" in retry(b"LOCAL LIST 1:/", gate)[1].messages[-1]
    assert private in retry(note, gate, b"Y")[1].messages[-1]
    out, saved = retry(save, answer=b"Y")
    assert b"<mock save> NOTES.TXT\n<mock body> New file contents\n" in out
    assert b"Simulated save complete" in saved.messages[-1]
    out, calls = chat(b"Write a note\r\0\0/save NOTES.TXT\r", replies=(result,))
    assert len(calls) == 1 and b"<mock save> NOTES.TXT\n<mock body> Final answer\n" in out

    assert b"Mock DHCP address" in retry(b"LOCAL NET")[1].messages[-1]
    out, fetched = retry(fetch, answer=b"Y")
    assert out.count(b"<mock fetch> http://example.com/\n") == 1
    assert b"Text from simulated page" in fetched.messages[-1]
    out, calls = chat(b"/net\r/fetch http://example.com/\r/disconnect\rsummarize\r")
    assert b"Mock DHCP address" in out and b"Ethernet stopped." in out
    assert out.count(b"<mock fetch> http://example.com/\n") == 1
    assert len(calls) == 1 and b"Text from simulated page" in calls[0].messages[-1]

    for command, prefix in ((note, gate), (save, b""), (fetch, b"")):
        for key in (b"N", b"\x1b"):
            out, calls = chat(prefix + ask + key + b"next\r", replies=(command,))
            assert b"<mock" not in out and private not in out
            assert len(calls) == 2 and calls[1].messages[1:] == [b"next"]
        for key in (b"", b"\r", b" ", b"X", b"\xf2"):
            out, calls = chat(prefix + ask + key, "graphics", replies=(command,))
            assert len(calls) == 1 and b"<mock" not in out and private not in out
            assert b"Idle timeout." in out

    for command in (note, save, fetch, b"LOCAL NET", b"LOCAL USB", b"LOCAL DEMO",
                    b"LOCAL DEVICES", b"LOCAL HIGH"):
        out, calls = chat(b"/access off\r" + ask + b"Y", "graphics", replies=(command,))
        assert len(calls) == 1 and b"<mock" not in out
    _, calls = chat(b"/read notes.txt\r/access off\rList USB\r", replies=(result,))
    assert calls[0].messages[-1] == b"List USB"
    assert private in retry(note, b"/access off\r/access on\r")[1].messages[-1]

    assert b"mock firmware" in retry(b"LOCAL SYSTEM")[1].messages[-1]
    assert b"Mock PCI inventory" in retry(b"LOCAL DEVICES")[1].messages[-1]
    assert b"Mock peripheral report" in retry(b"LOCAL PERIPHERALS")[1].messages[-1]
    assert retry(b"LOCAL HELP")[1].tab == 3
    assert retry(b"LOCAL GPU", b"\xf3")[1].tab == 1
    assert retry(b"LOCAL FILES")[1].tab == 2
    for mode, effort in ((b"HIGH", 2), (b"LOW", 1)):
        assert retry(b"LOCAL " + mode)[1].effort == effort
    _, calls = chat(b"/effort high\r" + ask + b"\0", replies=(b"LOCAL OFF", result))
    assert [call.effort for call in calls] == [2, 0]
    for command, source in ((b"LOCAL DEMO", b"stopwatch"),
                            (b"LOCAL APP\nvoid on_draw(){}", b"void on_draw(){}")):
        out, app = retry(command)
        assert app.tab == 4 and app.running and b"<mock app> " + source in out
    assert not retry(b"LOCAL STOP", b"/demo\r\xf4")[1].running

    # No chaining, even if a second response is itself a well-formed request.
    out, calls = chat(ask, replies=(b"LOCAL LIST 1:/", b"LOCAL USB"))
    assert len(calls) == 2 and out.count(b"<mock list>") == 1
    assert b"<mock volumes>" not in out

    # Embedded, unsupported, incomplete and interrupted actions must do nothing.
    for reply in (b"LOCAL USB now", b"Please run LOCAL USB", b"LOCAL USB\nExtra",
                  b"LOCAL READ", b"LOCAL READ ../notes.txt", note + b"\nLOCAL USB",
                  b"LOCAL WRITE notes.txt", b"LOCAL RUN", b"LOCAL SAVE NOTES.TXT",
                  save + b"\x1b", b"LOCAL FETCH http://example.com/" + b"x" * 448,
                  b"LOCAL APP", b"#LOCAL USB", b"#" + save, b"#" + fetch, b"#" + note):
        out, calls = chat(ask + b"Y", "graphics", replies=(reply,))
        assert len(calls) == 1 and b"<mock" not in out, (reply, out)
    out, calls = chat(b"Inspect\r\0\x1bY", replies=(note,))
    assert len(calls) == 1 and b"[stopped]" in out and b"<mock" not in out


def test_chat():
    with tempfile.TemporaryDirectory() as folder:
        exe = Path(folder) / "chat"
        obj = exe.with_suffix(".o")
        subprocess.run(["nasm", "-Werror", "-f", "elf64", "tests/native_x570e_chat.asm",
                        "-o", obj], cwd=ROOT, check=True)
        subprocess.run(["ld", "-z", "noexecstack", "-o", exe, obj], check=True)

        def chat(keys, mode="small", *, status=0, replies=()):
            run = subprocess.run([exe, mode, *replies], input=keys, capture_output=True, timeout=5)
            assert run.returncode == status, (run.returncode, run.stdout[-100:])
            return run.stdout, requests(run.stderr)

        # A NUL models no key during each of the two stream callbacks.
        out, calls = chat(b"\rHx\bi\r\0\0q\r\0\0\x1b")
        assert b"Qwen> Hi?!\n" in out and b"Qwen> q?!\n" in out
        assert b"\x1b" not in out and b"Idle timeout." not in out
        assert calls[1].messages[1:] == [b"Hi", b"Hi?!\n", b"q"]
        assert b"Qwen> " + b"x" * 1024 + b"?!" in chat(b"x" * 1025 + b"\r")[0]
        out, calls = chat(b"+\r\0after limit\r")
        assert b"Qwen> " + b"A" * 16384 + b" [reply or context limit]" in out
        assert calls[1].messages[1:] == [b"after limit"]  # skip a pair larger than the budget
        _, calls = chat(b"".join(str(i).encode() + b"\r\0\0" for i in range(12)))
        assert calls[-1].messages[1::2] == [str(i).encode() for i in range(3, 12)]

        # Only the word USB may trigger an automatic inventory attachment.
        for phrase in (b"My husband", b"libusb", b"usbmux"):
            out, calls = chat(phrase + b"\r")
            assert b"USB> " not in out and calls[0].messages[-1] == phrase
        _, calls = chat(b"(uSb)?\r\0\0next\r", replies=(b"Okay",))
        assert b"QWEN.GGU" in calls[0].messages[-1]
        assert calls[1].messages[1:] == [b"(uSb)?", b"Okay", b"next"]

        out, calls = chat(b"List UsB\r\0\0/read   my notes.txt\rsummarize\r\0\0"
                          b"/detach\rno files\r\0\0/new\rstart fresh\r")
        assert b"USB> 0: boot USB" in out and b"USB> my notes.txt" in out
        assert b"Attached USB data" in calls[0].messages[-1] and b"QWEN.GGU" in calls[0].messages[-1]
        assert calls[1].messages[1] == b"List UsB"  # attachments are excluded from saved questions
        assert b"my notes.txt" in calls[1].messages[-1] and b"QWEN.GGU" not in calls[1].messages[-1]
        assert calls[2].messages[-1] == b"no files"
        assert calls[3].messages[1:] == [b"start fresh"]
        _, calls = chat(b"\xf2list\r\0\0/clear\rnext\r", "graphics")
        assert b"QWEN.GGU" in calls[0].messages[-1] and calls[1].messages[1:] == [b"next"]

        # Nonzero effort invokes one progress callback before streaming.
        out, calls = chat(b"/effort low\rfirst\r\0\0\0/EFFORT HIGH\rsecond\r\0\0\0"
                          b"/effort off\rlast\r", "graphics")
        assert [call.effort for call in calls] == [1, 2, 0]
        assert b"Qwen> second?!\n" in out
        _, calls = chat(b"large\r", "large")
        assert calls[0].effort == 2 and b"Qwen3.5-35B" in calls[0].messages[0]
        out, calls = chat(b"hello\r\x1bnext\r")
        assert b"Qwen> hello [stopped]" in out and calls[1].messages[1:] == [b"next"]
        out, calls = chat(b"/effort high\rhello\r\x1bnext\r")
        assert b"Qwen>  [stopped]" in out and calls[1].messages[1:] == [b"next"]
        assert chat(b"")[0].endswith(b"Idle timeout.\n")
        assert chat(b"", "dark", status=8)[0] == b""
        chat(b"!\r", status=7)
        check_actions(chat)


if __name__ == "__main__":
    test_chat()
    print("PASS X570-E M5 offline chat with mock firmware and streaming engine")
