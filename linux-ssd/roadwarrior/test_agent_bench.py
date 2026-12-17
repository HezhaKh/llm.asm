"""Exercise the verifier with synthetic subprocesses, without running OMP or the GPU."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import agent_bench as bench


FIXTURE = r"""
from pathlib import Path
import subprocess, sys
assert sys.argv[1:3] == ["--test-option", "-p"]
if Path("challenge.txt").exists():
    print(Path("challenge.txt").read_text())
elif Path("job.ini").exists():
    job = Path("job.ini")
    text = job.read_text().replace("pending", "ready")
    job.write_text(text)
    Path("ready.txt").write_text(text.splitlines()[0].split("=")[1])
else:
    subprocess.run([sys.executable, "total.py"], check=True)
"""
CLIENT = [sys.executable, "-c", FIXTURE, "--test-option", "-p"]


class AgentBenchTest(unittest.TestCase):
    def test_subprocess_argv_and_receipts(self):
        proc = subprocess.run([sys.executable, str(Path(bench.__file__)), "--timeout", "10", "--", *CLIENT],
                              capture_output=True, text=True, timeout=35)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([r["task"] for r in rows[:-1]], ["read", "edit", "command"])
        self.assertEqual(rows[-1]["passed"], 3)
        self.assertTrue(all(r["elapsed_s"] >= 0 for r in rows))

    def test_prompt_echo_and_claims_do_not_pass(self):
        with redirect_stdout(io.StringIO()):
            summary = bench.benchmark([sys.executable, "-c", "import sys; print(sys.argv[-1], 'Done')"])
        self.assertEqual(summary["passed"], 0)
        self.assertTrue(all(row["result"] == "verification failed" for row in summary["results"]))

    def test_fresh_challenges_and_wrong_sum(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _, verify = bench.challenge(folder, "read")
            original = (folder / "challenge.txt").read_text()
            self.assertTrue(verify(original))
            _, new_verify = bench.challenge(folder, "read")
            self.assertFalse(new_verify(original))
            _, check = bench.challenge(folder, "command")
            fake = "0 " + "a" * 24
            (folder / "result.txt").write_text(fake)
            self.assertFalse(check(fake))

    def test_timeout_and_error(self):
        bad = bench.run_task([sys.executable, "-c", "exit(4)"], "edit", 10)
        self.assertEqual(bad["result"], "exit 4")
        slow = bench.run_task([sys.executable, "-c", "import time; time.sleep(10)"], "read", 0.1)
        self.assertEqual(slow["result"], "timeout")


if __name__ == "__main__":
    unittest.main()
