"""Exercise the Bash upgrade source selection without invoking sudo or networking."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


UPGRADE = Path(__file__).resolve().parents[2] / "upgrade"
BASH = shutil.which("bash")
if os.name == "nt":
    git_bash = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe"
    BASH = str(git_bash) if git_bash.exists() else None


@unittest.skipUnless(BASH, "Requires Bash")
class Upgrade(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.assets = self.root / "assets"
        self.assets.mkdir()
        shutil.copyfile(UPGRADE, self.root / "upgrade")

    def options(self, *args, fails=False):
        # Relative names keep the fixture independent of the host path format.
        run = subprocess.run([BASH, "-euc", """
            source ./upgrade
            upgrade_options "$@"
            printf '%s\n' "$model" "${extra[@]}" "${agent_options[@]}"
        """, "test-upgrade", *args], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(run.returncode, 2 if fails else 0, run.stderr)
        return run.stdout.splitlines()

    def assert_offline(self, options, model="qwen36", directory="assets"):
        key, source_flag, source, agent_flag, agent = options
        self.assertEqual((key, source_flag, agent_flag), (model, "--from-dir", "--file"))
        self.assertTrue(source.endswith("/" + directory))
        self.assertEqual(agent, source + "/omp-linux-x64")

    def test_checkout_with_only_artwork_uses_network(self):
        (self.assets / "baremetal-vga.png").touch()
        self.assertEqual(self.options(), ["qwen36"])

    def test_offline_bundle(self):
        for name in ("Qwen3.6-35B-A3B-Q4_K_M.gguf.000", "llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz",
                     "cudart-llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz", "omp-linux-x64"):
            (self.assets / name).touch()
        self.assert_offline(self.options())

    def test_partial_copy_never_uses_network(self):
        for name in ("model.gguf.005", "model.gguf.part", "mtp-model.gguf",
                     "cudart-llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz", "omp-linux-x64"):
            with self.subTest(name=name):
                marker = self.assets / name
                marker.touch()
                self.assert_offline(self.options())
                marker.unlink()
        (self.root / "START.txt").touch()
        self.assert_offline(self.options())
        self.assets.rmdir()
        self.assertEqual(self.options(fails=True), [])

    def test_explicit_arguments_override_detection(self):
        (self.assets / "model.gguf").touch()
        self.assertEqual(self.options("qwen36"), ["qwen36"])
        self.assertEqual(self.options("qwen35"), ["qwen35"])
        (self.root / "other files").mkdir()
        self.assert_offline(self.options("qwen4", "other files"), "qwen4", "other files")
        for args in (("qwen36", "missing"), ("qwen36", "assets", "extra"), ("--help",)):
            self.assertEqual(self.options(*args, fails=True), [])


if __name__ == "__main__":
    unittest.main()
