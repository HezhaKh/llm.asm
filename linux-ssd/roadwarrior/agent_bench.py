"""Three short local OMP tool tasks. Each invocation gets a fresh scratch directory.

Run as the Ubuntu login user. To use the same flags as a customized launcher,
put its entire noninteractive command after -- and omit only the final prompt.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import tempfile
import time

DEFAULT = [str(Path.home() / ".local/bin/omp-roadwarrior"), "--profile", "roadwarrior",
           "--offline", "--model", "roadwarrior/qwen36", "--thinking", "high", "--no-session", "-p"]
SCOPE = ("This is an authorized local benchmark. Work only in the current scratch directory. "
         "Use your tools now, without network access or asking questions. ")
# This helper produces a fresh receipt at execution time. The harness separately
# computes the total and checks both the on-disk receipt and the agent's reply.
HELPER = """from pathlib import Path
import secrets
total = sum(map(int, Path("numbers.txt").read_text().split()))
receipt = f"{total} {secrets.token_hex(12)}"
Path("result.txt").write_text(receipt + "\\n")
print(receipt)
"""


def contents(path):
    """Only examine small regular scratch files, never symlink targets."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4096:
        raise ValueError("Invalid output file")
    return path.read_text(encoding="utf-8").rstrip("\n")


def challenge(folder, task):
    token = secrets.token_hex(16)
    if task == "read":
        source = folder / "challenge.txt"
        source.write_text(token + "\n")
        return ("Read challenge.txt. Reply with only its exact contents.",
                lambda reply: token in reply and contents(source) == token)
    if task == "edit":
        source = folder / "job.ini"
        source.write_text(f"id={token}\nstate=pending\n")
        return ("Edit job.ini to change only state=pending to state=ready. Preserve its id line. "
                "Create ready.txt with just the id value (without id=). Verify both files and reply done.",
                lambda reply: contents(source) == f"id={token}\nstate=ready"
                and contents(folder / "ready.txt") == token)
    if task != "command":
        raise ValueError("Unknown task")
    numbers = [1_000_000 + secrets.randbelow(9_000_000) for _ in range(40)]
    data = "\n".join(map(str, numbers))
    (folder / "numbers.txt").write_text(data + "\n")
    (folder / "total.py").write_text(HELPER)

    def verify(reply):
        receipt = contents(folder / "result.txt")
        return (contents(folder / "total.py") == HELPER.rstrip("\n")
                and contents(folder / "numbers.txt") == data
                and bool(re.fullmatch(fr"{sum(numbers)} [0-9a-f]{{24}}", receipt))
                and receipt in reply)

    return ("Use your shell tool to run exactly python3 total.py here. The script sums numbers.txt "
            "and creates result.txt. Do not change files yourself. Reply only with the complete "
            "printed line, including the total and the receipt code separated by a space.", verify)


def run_task(argv, task, timeout):
    with tempfile.TemporaryDirectory(prefix="omp-bench-") as scratch, tempfile.TemporaryFile() as out:
        prompt, verify = challenge(Path(scratch), task)
        start = time.monotonic()
        with subprocess.Popen([*argv, SCOPE + prompt], cwd=scratch, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=subprocess.DEVNULL, start_new_session=True) as agent:
            try:
                rc = agent.wait(timeout=timeout)
            except BaseException as exc:
                if os.name == "posix":
                    try:
                        os.killpg(agent.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    agent.kill()
                if not isinstance(exc, subprocess.TimeoutExpired):
                    raise
                rc = None
        elapsed = time.monotonic() - start
        if rc is None:
            result = "timeout"
        elif rc:
            result = f"exit {rc}"
        else:
            out.seek(max(0, out.tell() - 65536))
            try:
                passed = verify(out.read(65536).decode("utf-8", "replace"))
            except (OSError, ValueError):
                passed = False
            result = "pass" if passed else "verification failed"
        return dict(task=task, result=result, elapsed_s=round(elapsed, 3))


def benchmark(argv=None, timeout=300):
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Timeout must be a positive number of seconds")
    if argv is None:
        argv = DEFAULT
    if not argv or isinstance(argv, str):
        raise ValueError("Expected the noninteractive agent command as an argument list")
    rows = []
    for task in ("read", "edit", "command"):
        row = run_task(argv, task, timeout)
        print(json.dumps(row), flush=True)
        rows.append(row)
    summary = dict(passed=sum(r["result"] == "pass" for r in rows), total=len(rows),
                   elapsed_s=round(sum(r["elapsed_s"] for r in rows), 3))
    print(json.dumps(summary), flush=True)
    return dict(summary, results=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=300, help="Seconds per task (default 300)")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="Optional command after --")
    args = parser.parse_args()
    cmd = args.command
    if cmd[:1] == ["--"]:
        cmd = cmd[1:]
        if not cmd:
            parser.error("Missing command after --")
    try:
        summary = benchmark(cmd or None, args.timeout)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
