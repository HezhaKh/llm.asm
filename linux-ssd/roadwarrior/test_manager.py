"""CPU-only tests for provisioning, rollback, profile and process guards."""
from contextlib import redirect_stdout
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import artifacts
import profiles
import roadwarrior as rw


UUID = "GPU-01234567-8901-2345-6789-0123456789ab"
PRO = [UUID, "0x2BB310DE", "48960", "47930", "NVIDIA RTX PRO 5000 Blackwell",
       "580.196.07", "Disabled", "00000000:0B:00.0"]
DISPLAY = ["GPU-11111111-1111-1111-1111-111111111111", "0x221610DE", "10240",
           "9800", "NVIDIA GeForce RTX 3080", "580.196.07", "Disabled", "00000000:0C:00.0"]


class Management(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.multiple(rw, SELECTED=self.temp / "active",
                                         DROPIN=self.temp / "unit.d/test.conf"))

    def test_gpu_identity(self):
        self.assertEqual(profiles.pro([DISPLAY, PRO]), UUID)
        self.assertEqual(profiles.pro([PRO, DISPLAY]), UUID)
        for bad in ([], [DISPLAY], [PRO, PRO], [PRO[:2] + ["12000"] + PRO[3:]],
                    [PRO[:5] + ["550.54"] + PRO[6:]], [["0"] + PRO[1:]]):
            with self.assertRaises(RuntimeError):
                profiles.pro(bad)

    def test_advisor_console(self):
        with (patch.object(rw, "inventory", return_value=[DISPLAY, PRO]),
              patch("monitor.console_gpu", side_effect=lambda bus: bus == DISPLAY[-1]),
              patch.object(rw, "board", return_value="Actual board"),
              redirect_stdout(io.StringIO()) as output):
            rw.advisor()
        text = output.getvalue()
        self.assertIn("Actual board", text)
        self.assertIn("0C:00.0    Linux console (fb0)    NVIDIA display flag Disabled", text)
        self.assertIn("0B:00.0    Inference", text)
        self.assertIn("MemAvailable:", text)

    def test_only_stock_greeting_changes(self):
        path = self.temp / "motd"
        config = (Path(__file__).resolve().parents[1] / "build/configure").read_text()
        default = config.split("cat >/etc/motd <<'EOF'\n")[1].split("EOF\n")[0].encode()
        with patch.object(rw, "MOTD", path):
            rw.update_greeting()
            self.assertFalse(path.exists())
            path.write_bytes(default + b"MOTD customized")
            rw.update_greeting()
            self.assertEqual(path.read_bytes(), default + b"MOTD customized")
            path.write_bytes(default)
            rw.update_greeting()
            self.assertEqual(path.read_bytes(), rw.GREETING)

    def test_process(self):
        rows = f"5, {DISPLAY[0]}, 300\n123, {UUID}, 23142\n"
        with patch.object(rw.subprocess, "check_output", return_value=rows):
            rw.confirm_gpu(UUID, 123)
            for bad in (5, 174):
                with self.assertRaises(RuntimeError):
                    rw.confirm_gpu(UUID, bad)
        with patch.object(rw.subprocess, "check_output", return_value=rows + f"123, {DISPLAY[0]}, 540\n"):
            with self.assertRaises(RuntimeError):
                rw.confirm_gpu(UUID, 123)

    def test_flags(self):
        for key in ("qwen36", "qwen36-q8", "qwen4"):
            args = profiles.server_args(key)
            self.assertEqual(args[args.index("--host") + 1], "127.0.0.1")
            self.assertEqual(args[args.index("--ctx-size") + 1], str(profiles.PROFILES[key].context))
            self.assertEqual(args[args.index("--device") + 1], "CUDA0")
            self.assertEqual(args[args.index("--split-mode") + 1], "none")
            self.assertEqual(args[args.index("--gpu-layers") + 1], "all")
            self.assertEqual("--spec-draft-model" in args, key.startswith("qwen36"))
            self.assertEqual("--mmproj" in args, key.startswith("qwen36"))
        with patch.dict("os.environ", {"CUDA_VISIBLE_DEVICES": "0,1"}):
            self.assertEqual(artifacts.runtime_env(self.temp, UUID)["CUDA_VISIBLE_DEVICES"], UUID)

    def test_import(self):
        data = b"GGUF0123456"
        name = "local.gguf"
        src = self.temp / "src"
        src.mkdir()
        asset = profiles.Asset(name, len(data), hashlib.sha256(data).hexdigest(), "https://invalid/")
        with patch.object(artifacts, "PART_SIZE", 4):
            for i, start in enumerate(range(0, len(data), 4)):
                (src / f"{name}.{i:03}").write_bytes(data[start:start+4])
            path = artifacts.fetch(asset, self.temp, src)
            self.assertEqual(path.read_bytes(), data)
            path.unlink()
            (src / f"{name}.001").write_bytes(b"evil")
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                artifacts.fetch(asset, self.temp, src)
            self.assertFalse(path.exists())

    def test_invalid_existing_file_kept(self):
        f = self.temp / "x"
        f.write_bytes(b"my data")
        with self.assertRaises(RuntimeError):
            artifacts.fetch(profiles.Asset("x", 9, "0" * 64, ""), self.temp)
        self.assertEqual(f.read_bytes(), b"my data")

    def test_failed_switch_restores_selection(self):
        with patch.object(rw, "control", return_value=0) as control, patch.object(rw.subprocess, "run"), \
                patch.object(rw, "health", side_effect=RuntimeError("bad model")), \
                patch("sys.stderr", io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "bad model"):
                rw.activate("qwen36", UUID)
            self.assertFalse(rw.DROPIN.exists())
            self.assertFalse(rw.SELECTED.exists())
            self.assertEqual(rw.selected(), "qwen35")
            rw.put(rw.SELECTED, b"qwen4\n")
            rw.put(rw.DROPIN, rw.OVERRIDE.encode())
            with self.assertRaisesRegex(RuntimeError, "bad model"):
                rw.activate("qwen36", UUID)
            self.assertEqual(rw.selected(), "qwen4")
            self.assertTrue(rw.DROPIN.exists())
            control.assert_called_with("start")

    def test_launch(self):
        with (patch.object(rw, "selected", return_value="qwen36"),
              patch.object(rw, "ready", return_value=True),
              patch.object(rw, "inventory", return_value=[DISPLAY, PRO]),
              patch.object(artifacts, "check_runtime"),
              patch.object(rw.os, "execve") as start):
            rw.serve()
            _, args, env = start.call_args.args
            self.assertEqual(env["CUDA_VISIBLE_DEVICES"], UUID)
            self.assertIn("qwen36", args)

    def test_health(self):
        with (patch.object(rw, "pid", return_value=123), patch.object(rw, "online", return_value="qwen36"),
              patch.object(rw, "confirm_gpu") as gpu, patch.object(rw, "api") as api):
            api.side_effect = [{"status": "ok"}, {"choices": [{"message": {"content": "hello"}}]}]
            rw.health("qwen36", UUID)
            gpu.assert_called_once_with(UUID, 123)
            self.assertEqual(api.call_args.args[0], "/v1/chat/completions")
            api.side_effect = [{"status": "ok"}, {"choices": [{"message": {"content": ""}}]}]
            with self.assertRaises(RuntimeError):
                rw.health("qwen36", UUID)

    def test_wait_for_agent(self):
        with (patch.object(rw, "online", side_effect=[ConnectionRefusedError(), "qwen4", "qwen36", "qwen36"]),
              patch.object(rw, "api", side_effect=[{"status": "loading"}, {"status": "ok"}]),
              patch.object(rw.time, "sleep") as sleep):
            rw.await_agent_server("qwen36")
            self.assertEqual(sleep.call_count, 3)
            with self.assertRaisesRegex(RuntimeError, "Timed out"):
                rw.await_agent_server("qwen36", timeout=0)


if __name__ == "__main__":
    unittest.main()
