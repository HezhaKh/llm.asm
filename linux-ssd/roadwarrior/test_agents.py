"""Offline checks for the user-owned OMP profile and verified download."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agents


class Wiring(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        self.enterContext(patch.object(os, "geteuid", return_value=1000, create=True))
        self.enterContext(patch.dict(os.environ, {"PI_CONFIG_DIR": ".omp"}))
        self.profile = self.root / agents.PROFILE

    def test_dry_run_and_unsupported_targets(self):
        agents.wire("qwen36", 131072, dry_run=True)
        agents.install(dry_run=True)
        for model, ctx in (("qwen35", 131072), ("qwen36", 512), ("qwen36", 262145)):
            with self.assertRaises(ValueError):
                agents.wire(model, ctx)
        with patch.object(os, "geteuid", return_value=0), self.assertRaises(RuntimeError):
            agents.wire("qwen36", 131072)
        self.assertFalse(any(self.root.iterdir()))

    def test_change_profile(self):
        default = self.root / ".omp/agent/models.yml"
        default.parent.mkdir(parents=True)
        default.write_text("# existing")
        for key, ctx in (("qwen36", 262144), ("qwen36-q8", 131072), ("qwen4", 65536)):
            message = agents.wire(key, ctx)
            self.assertIn("--profile roadwarrior --offline --model roadwarrior/" + key, message)
            p = json.loads(self.profile.read_text())["providers"]["roadwarrior"]
            self.assertEqual(p["baseUrl"], "http://127.0.0.1:8080/v1")
            self.assertEqual(p["api"], "openai-completions")
            m, = p["models"]
            self.assertEqual("image" in m["input"], key.startswith("qwen36"))
            self.assertEqual((m["id"], m["contextWindow"], m["maxTokens"]), (key, ctx, 8192))
        self.assertEqual(default.read_text(), "# existing")

    def test_preserve_custom(self):
        self.profile.parent.mkdir(parents=True)
        self.profile.write_text("providers: {}")
        with self.assertRaises(RuntimeError):
            agents.wire("qwen36", 131072)
        self.assertEqual(self.profile.read_text(), "providers: {}")

    def test_console_and_bench(self):
        base = agents.launch_args("qwen36")
        self.assertNotIn("--auto-approve", base)
        live = agents.launch_args("qwen36", automatic=True)
        bench = agents.launch_args("qwen36", automatic=True, benchmark=True)
        self.assertEqual(live[:-2], bench[:-2])
        self.assertEqual(live[-2:], ["--cwd", str(Path.cwd())])
        self.assertEqual(bench[-2:], ["--no-session", "-p"])
        self.assertIn("--auto-approve", live)
        self.assertIn("--offline", live)
        self.assertEqual(live[live.index("--model") + 1], "roadwarrior/qwen36")
        self.assertEqual(live[live.index("--thinking") + 1], "high")

    @unittest.skipUnless(sys.platform == "linux", "Linux x86-64 client")
    @patch.object(agents.urllib.request, "urlopen")
    def test_pin_and_no_overwrite(self, fetch):
        path = self.root / agents.BINARY
        payload = b"dummy"
        with patch.multiple(agents, SIZE=len(payload), SHA256=hashlib.sha256(payload).hexdigest()):
            fetch.return_value = io.BytesIO(b"other")
            with self.assertRaises(RuntimeError):
                agents.install()
            self.assertFalse(path.exists())
            fetch.return_value = io.BytesIO(payload)
            agents.install()
            self.assertTrue(os.access(path, os.X_OK))
            agents.install()
            path.write_bytes(b"user")
            with self.assertRaises(RuntimeError):
                agents.install()
            self.assertEqual(path.read_bytes(), b"user")
            self.assertEqual(fetch.call_count, 2)


if __name__ == "__main__":
    unittest.main()
