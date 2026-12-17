"""Local HTTP fixtures. No model, driver or external connection required."""
from contextlib import contextmanager, redirect_stdout
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import monitor as m


class Engine(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        text = {
            "/v1/models": json.dumps({"data": [{"id": self.server.model}]}),
            "/metrics": ("completion_tokens_total 9\n" if self.server.model == "qwen35" else
                         "llamacpp:requests_processing 0\nllamacpp:tokens_predicted_total 9\n"
                         "llamacpp:predicted_tokens_seconds 102.5\n"
                         "llamacpp:spec_decode_num_draft_tokens_total 8\n"
                         "llamacpp:spec_decode_num_accepted_tokens_total 6\n"
                         "llamacpp:invalid_metric 42\n"),
        }
        self.send_response(200)
        self.end_headers()
        self.wfile.write(text[self.path].encode())

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(req)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        usage = {"prompt_tokens": 15, "completion_tokens": req["max_tokens"]}
        data = {"usage": usage, "choices": []}
        if self.server.model != "qwen35":
            data["timings"] = {"predicted_per_second": 114.4, "prompt_per_second": 909.1,
                               "draft_n": 10, "draft_n_accepted": 6}
        for event in ({"choices": [{"delta": {"content": "HIDDEN"}}]}, data):
            self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
        if self.server.complete:
            self.wfile.write(b"data: [DONE]\n\n")


@contextmanager
def running(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield httpd
        finally:
            httpd.shutdown()
            thread.join()


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.api = self.enterContext(running(Engine))
        self.api.model, self.api.complete, self.api.requests = "qwen36", True, []
        self.enterContext(patch.object(m, "API", self.api.server_address))
        self.enterContext(patch.object(m, "HISTORY", Path(self.enterContext(tempfile.TemporaryDirectory())) / "bench.json"))
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_benchmarks(self):
        result = m.benchmark()
        self.assertEqual([8, 128], [r["max_tokens"] for r in self.api.requests])
        self.assertTrue(self.api.requests[-1]["stream_options"]["include_usage"])
        self.assertFalse(self.api.requests[-1]["cache_prompt"])
        self.assertEqual((result["decode"], result["prefill"], result["mtp_pct"]), (114.4, 909.1, 60))
        self.api.model = "qwen35"
        native = m.benchmark(45)
        self.assertNotIn("cache_prompt", self.api.requests[-1])
        self.assertEqual(native["output"], 45)
        self.assertIsNone(native["decode"])
        self.assertIsNone(native["prefill"])
        self.assertIsNotNone(native["stream_estimate"])
        self.assertEqual(len(m.history()), 2)
        self.assertNotIn("HIDDEN", m.HISTORY.read_text())

    def test_idle_rates(self):
        raw = (b"llamacpp:prompt_tokens_total 15\nllamacpp:prompt_seconds_total 0.522766\n"
               b"llamacpp:tokens_predicted_total 10\nllamacpp:tokens_predicted_seconds_total 0.063615\n"
               b"llamacpp:prompt_tokens_seconds 0\nllamacpp:predicted_tokens_seconds 0\n")
        with patch.object(m, "get", return_value=raw):
            self.assertEqual(m.metrics()["prefill"], round(15 / 0.522766, 2))
            self.assertEqual(m.metrics()["decode"], round(10 / 0.063615, 2))
        self.assertEqual(m.metrics()["decode"], 102.5)

    def test_incomplete_or_busy(self):
        with patch.object(m, "metrics", return_value={"active": 1}), self.assertRaises(RuntimeError):
            m.benchmark()
        self.assertFalse(self.api.requests)
        self.api.complete = False
        with self.assertRaisesRegex(RuntimeError, "stream ended"):
            m.benchmark()
        self.assertFalse(m.HISTORY.exists())

    def test_workloads(self):
        for workload in m.WORKLOADS:
            m.benchmark(256, workload)
            request = self.api.requests[-1]
            self.assertEqual(request["messages"][0]["content"], m.benchmark_prompt(workload))
            self.assertEqual(request["max_tokens"], 256)
        self.assertGreater(len(m.benchmark_prompt("long")), 18000)
        self.assertEqual([r["workload"] for r in m.history()], list(m.WORKLOADS))
        self.assertNotRegex(m.HISTORY.read_text(), "stargazing|Station|integers")
        rows = m.history()
        rows[0].pop("workload")
        rows[1]["workload"] = "private"
        m.HISTORY.write_text(json.dumps(rows))
        self.assertEqual([r["workload"] for r in m.history()], ["count", "long"])
        with self.assertRaises(ValueError):
            m.benchmark(128, "invalid")

    def test_console_gpu(self):
        device = Path("/sys/devices/pci0000:00/0000:00:03.1/0000:0c:00.0")
        with patch.object(Path, "resolve", autospec=True, return_value=device) as resolve:
            self.assertTrue(m.console_gpu("00000000:0C:00.0"))
            resolve.assert_called_once_with(Path("/sys/class/graphics/fb0/device"), strict=True)
            self.assertTrue(m.console_gpu("0000:0c:00.0"))
            for bus in ("0000:00:03.1", "0001:0c:00.0", "00010000:0c:00.0", "0000:0c:00.1", "0c:00.0", None):
                self.assertFalse(m.console_gpu(bus))
            resolve.return_value = Path("/sys/devices/platform/simple-framebuffer.0")
            self.assertFalse(m.console_gpu("00000000:0C:00.0"))
            resolve.side_effect = FileNotFoundError
            self.assertFalse(m.console_gpu("00000000:0C:00.0"))

    def test_sanitized_sample(self):
        raw = ("NVIDIA RTX 3080, 0x221610DE, 00000000:0C:00.0, 100, 10240, 2, 48, N/A, Disabled\n"
               "NVIDIA RTX PRO 5000, 0x2BB310DE, 00000000:0A:00.0, 28000, 49152, 65, 62, 188, Disabled")
        m.HISTORY.write_text('[{"model":"qwen36","utc":"2026-01-01","output":"private","content":"secret"}]')
        with patch.object(m.subprocess, "check_output", return_value=raw) as smi, \
                patch.object(Path, "resolve", return_value=Path("/sys/devices/0000:0c:00.0")):
            snap = m.Sampler().sample()
        self.assertIn("pci.bus_id", smi.call_args.args[0][1])
        self.assertEqual([(g["console"], g["display"]) for g in snap["gpus"]], [(False, False), (True, False)])
        self.assertIn("Linux console (fb0)  NVIDIA display flag off", m.terminal(snap))
        self.assertNotIn("00000000:0C:00.0", json.dumps(snap))
        self.assertEqual(snap["mtp_pct"], 75)
        self.assertEqual(snap["generated"], 9)
        self.assertIn("RTX PRO 5000", m.terminal(snap))
        self.assertNotRegex(json.dumps(snap), "invalid_metric|private|secret")
        self.api.model = "other"
        self.assertIsNone(m.model_id())

    def test_read_only_loopback(self):
        with running(m.Dashboard) as httpd, patch.object(m.subprocess, "check_output") as smi:
            httpd.cached = b'{"generated": 12}'
            for path, method, headers, code in [
                ("/", "GET", {}, 200), ("/snapshot", "GET", {}, 200), ("/snapshot", "POST", {}, 501),
                ("/", "GET", {"Host": "evil.test"}, 403), ("/", "GET", {"Origin": "https://evil.test"}, 403),
                ("/", "GET", {"Sec-Fetch-Site": "cross-site"}, 403), ("/metrics", "GET", {}, 404)
            ]:
                conn = http.client.HTTPConnection(*httpd.server_address, timeout=2)
                conn.request(method, path, headers=headers)
                with conn.getresponse() as resp:
                    self.assertEqual(resp.status, code)
                    if code == 200:
                        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
                        self.assertIn("frame-ancestors 'none'", resp.getheader("Content-Security-Policy"))
                        self.assertEqual(resp.read(), httpd.cached if path == "/snapshot" else m.PAGE.encode())
                conn.close()
            smi.assert_not_called()


if __name__ == "__main__":
    unittest.main()
