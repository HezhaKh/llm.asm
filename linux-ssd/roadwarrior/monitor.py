"""Read-only local telemetry and a separate, explicit streaming benchmark."""
import csv
from datetime import datetime, timezone
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time

API = ("127.0.0.1", 8080)
MODELS = {"qwen35", "qwen36", "qwen36-q8", "qwen4"}
HISTORY = Path.home() / ".local/state/roadwarrior/bench.json"
FIELDS = ("requested", "input", "cached", "output", "ttft_ms", "prefill", "decode",
          "stream_estimate", "mtp_pct", "drafted", "accepted", "elapsed_s")
LIMIT = 256 * 1024
WORKLOADS = ("count", "prose", "long")


def benchmark_prompt(workload):
    """Fixed prompts keep comparisons repeatable without using any local files."""
    if workload == "count":
        return "List the integers from 1 to 5000 in order, separated by commas. No explanation."
    if workload == "prose":
        return ("Write a 600-word field guide for a new astronomer planning a winter night of "
                "stargazing in a dark rural area. Explain how to find suitable targets, adapt "
                "to the dark and keep equipment clear of dew. Write in continuous prose.")
    if workload == "long":
        records = (f"Station {i:03}: elevation {i * 13 % 1733} m, temperature {i * 17 % 34} C, "
                   f"rainfall {i * 23 % 91} mm." for i in range(384))
        return ("Here are synthetic daily weather readings.\n" + "\n".join(records)
                + "\nWrite a detailed 600-word weather report for the region. Compare specific "
                "low and high stations and explain what cannot be inferred from one day.")
    raise ValueError("Unknown workload")


def number(value, digits=2):
    try:
        n = float(value)
        return round(n, digits) if math.isfinite(n) and 0 <= n < 1e16 else None
    except (TypeError, ValueError, OverflowError):
        return None


def pct(used, total):
    return round(100 * used / total, 2) if total and used is not None and used <= total else None


def get(path):
    conn = http.client.HTTPConnection(*API, timeout=1.5)
    try:
        conn.request("GET", path)
        with conn.getresponse() as response:
            data = response.read(LIMIT + 1)
            return data if response.status == 200 and len(data) <= LIMIT else b""
    except (OSError, http.client.HTTPException):
        return b""
    finally:
        conn.close()


def model_id():
    try:
        key = json.loads(get("/v1/models"))["data"][0]["id"]
        return key if key in MODELS else None
    except (KeyError, IndexError, ValueError, TypeError):
        return None


def metrics():
    fields = {}
    for line in get("/metrics").decode(errors="replace").splitlines():
        pair = line.removeprefix("llamacpp:").split()
        if len(pair) == 2:
            fields[pair[0]] = number(pair[1], 9)

    def average(tokens, duration, fallback):
        # The rates since the last /metrics scrape reset to zero on idle polls.
        # Use the process totals so two open monitors see the same averages.
        count, seconds = fields.get(tokens), fields.get(duration)
        if count is not None and seconds:
            return number(count / seconds)
        return fields.get(fallback)

    drafted = fields.get("spec_decode_num_draft_tokens_total")
    accepted = fields.get("spec_decode_num_accepted_tokens_total")
    return dict(active=fields.get("requests_processing"), queued=fields.get("requests_deferred"),
                generated=fields.get("tokens_predicted_total", fields.get("completion_tokens_total")),
                prefill=average("prompt_tokens_total", "prompt_seconds_total", "prompt_tokens_seconds"),
                decode=average("tokens_predicted_total", "tokens_predicted_seconds_total",
                               "predicted_tokens_seconds"),
                mtp_pct=pct(accepted, drafted))


def console_gpu(bus_id):
    """Match the Linux fb0 device to a PCI address, independently of NVML."""
    if not isinstance(bus_id, str):
        return False
    # NVIDIA prints an eight-digit domain. Linux uses four digits in sysfs.
    addr = re.fullmatch(r"(?:0000)?([0-9a-f]{4}:[0-9a-f]{2}:[01][0-9a-f]\.[0-7])", bus_id.strip().lower())
    if not addr:
        return False
    try:
        return Path("/sys/class/graphics/fb0/device").resolve(strict=True).name.lower() == addr[1]
    except (OSError, RuntimeError):
        return False


def gpus():
    fields = ("name,pci.device_id,pci.bus_id,memory.used,memory.total,utilization.gpu,"
              "temperature.gpu,power.draw,display_active")
    try:
        raw = subprocess.check_output(["/usr/bin/nvidia-smi", "--query-gpu=" + fields,
                                       "--format=csv,noheader,nounits"], timeout=3,
                                      stderr=subprocess.DEVNULL, text=True)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return []
    cards = []
    for row in csv.reader(raw.splitlines(), skipinitialspace=True):
        if len(row) != 9:
            continue
        name, pci, bus_id, *values, display = row
        if pci.lower() == "0x2bb310de":
            label = "RTX PRO 5000"
        elif "RTX 3080" in name:
            label = "RTX 3080"
        else:
            continue
        used, total, busy, temp, watts = map(number, values)
        cards.append(dict(name=label, used=used, total=total, busy=busy, temp=temp, watts=watts,
                          console=console_gpu(bus_id), display=display.lower() in ("enabled", "yes", "active", "1")))
    return sorted(cards, key=lambda c: c["name"] != "RTX PRO 5000")


def history():
    """Only publish known measurement fields, even if the local file was edited."""
    try:
        with HISTORY.open("rb") as f:
            items = json.loads(f.read(LIMIT))
        rows = []
        for item in items[-50:]:
            if item["model"] in MODELS:
                stamp = datetime.fromisoformat(item["utc"]).isoformat(timespec="seconds")
                values = {k: number(item.get(k)) for k in FIELDS}
                workload = item.get("workload", "count")
                if workload in WORKLOADS:
                    rows.append(dict(utc=stamp, model=item["model"], workload=workload, **values))
        return rows
    except (OSError, ValueError, TypeError, KeyError):
        return []


class Sampler:
    def __init__(self):
        self.cpu = self.tokens = None

    def sample(self):
        data = dict(model=model_id(), gpus=gpus(), history=history()[-6:], utc=time.time())
        if data["model"]:
            data.update(metrics())
        # Interval rate is approximate. The native server has cumulative counters only.
        now, generated = time.monotonic(), data.get("generated")
        if generated is not None and self.tokens and self.tokens[0] == data["model"]:
            _, then, old = self.tokens
            if now > then and generated >= old:
                data["interval"] = number((generated - old) / (now - then))
        self.tokens = (data["model"], now, generated) if generated is not None else None
        try:
            clocks = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
            total, idle = sum(clocks), sum(clocks[3:5])
            if self.cpu:
                elapsed = total - self.cpu[0]
                data["cpu"] = pct(elapsed - (idle - self.cpu[1]), elapsed)
            self.cpu = total, idle
            mem = {line.split(":")[0]: int(line.split()[1]) for line in
                   Path("/proc/meminfo").read_text().splitlines() if line.startswith(("MemTotal:", "MemAvailable:"))}
            data.update(ram=number((mem["MemTotal"] - mem["MemAvailable"]) / 2**20),
                        capacity=number(mem["MemTotal"] / 2**20))
        except (OSError, ValueError, IndexError, KeyError):
            pass
        return data


def stream(model, tokens, prompt):
    """Discard content. Token counts come from server usage, never SSE chunk counts."""
    payload = dict(model=model, messages=[dict(role="user", content=prompt)], temperature=0,
                   max_tokens=tokens, stream=True, stream_options={"include_usage": True})
    if model != "qwen35":
        payload.update(cache_prompt=False, chat_template_kwargs={"enable_thinking": False})
    conn = http.client.HTTPConnection(*API, timeout=300)
    timing, usage, first, size = {}, {}, None, 0
    start = time.monotonic()
    try:
        conn.request("POST", "/v1/chat/completions", json.dumps(payload),
                     {"Content-Type": "application/json"})
        with conn.getresponse() as response:
            if response.status != 200:
                raise RuntimeError(f"Benchmark failed with HTTP {response.status}")
            for line in response:
                size += len(line)
                if size > 4 * 1024**2:
                    raise RuntimeError("Oversized benchmark response")
                if not line.startswith(b"data:"):
                    continue
                raw = line[5:].strip()
                if raw == b"[DONE]":
                    break
                item = json.loads(raw)
                if "error" in item:
                    raise RuntimeError("Inference failed during the benchmark")
                timing.update(item.get("timings") or {})
                usage.update(item.get("usage") or {})
                for choice in item.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if first is None and (delta.get("content") or delta.get("reasoning_content")):
                        first = time.monotonic()
            else:
                raise RuntimeError("Inference stream ended before completion")
    except (http.client.HTTPException, KeyError, TypeError, AttributeError) as exc:
        raise RuntimeError("Invalid benchmark stream") from exc
    finally:
        conn.close()
    end = time.monotonic()
    count = number(usage.get("completion_tokens", timing.get("predicted_n")))
    if not count or first is None:
        raise RuntimeError("No measurable streamed tokens returned")
    estimated = (count - 1) / (end - first) if count > 1 and end > first else None
    draft, accepted = number(timing.get("draft_n")), number(timing.get("draft_n_accepted"))
    cached = number(timing.get("cache_n", (usage.get("prompt_tokens_details") or {}).get("cached_tokens")))
    return dict(requested=tokens, input=number(usage.get("prompt_tokens", timing.get("prompt_n"))),
                output=int(count), cached=cached, ttft_ms=number((first - start) * 1000),
                prefill=number(timing.get("prompt_per_second")), decode=number(timing.get("predicted_per_second")),
                stream_estimate=number(estimated), elapsed_s=number(end - start),
                drafted=draft, accepted=accepted, mtp_pct=pct(accepted, draft))


def fmt(n, unit=""):
    return "—" if n is None else f"{n:,.1f}{unit}"


def benchmark(tokens=128, workload="count"):
    if not 8 <= tokens <= 2048:
        raise ValueError("Choose between 8 and 2048 output tokens")
    prompt = benchmark_prompt(workload)
    model = model_id()
    if not model:
        raise RuntimeError("Start a local Qwen model before benchmarking")
    if metrics().get("active"):
        raise RuntimeError("Wait for the active request to finish before benchmarking")
    print(f"Warming {model} on 127.0.0.1:8080 …", flush=True)
    stream(model, 8, "Say hello in one short sentence.")
    result = stream(model, tokens, prompt)
    result.update(model=model, workload=workload, utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    rows = history()[-49:] + [result]
    with tempfile.NamedTemporaryFile("w", dir=HISTORY.parent, delete=False) as tmp:
        json.dump(rows, tmp, indent=2, allow_nan=False)
    os.replace(tmp.name, HISTORY)
    print(f"{model} · {workload} · {fmt(result['input'])} input · {result['output']} output tokens"
          f" · first text {fmt(result['ttft_ms'], ' ms')}")
    print(f"Server prefill {fmt(result['prefill'], ' tok/s')}   decode {fmt(result['decode'], ' tok/s')}")
    print(f"Stream estimate {fmt(result['stream_estimate'], ' tok/s')}   MTP acceptance {fmt(result['mtp_pct'], '%')}")
    print(f"Saved {HISTORY}")
    return result


def terminal(data):
    f = lambda key, unit="": fmt(data.get(key), unit)
    lines = ["ROADWARRIOR    " + (data["model"] or "Connecting") + "    127.0.0.1:8080",
             f"CPU {f('cpu', '%')}    RAM {f('ram')} / {f('capacity', ' GiB')}",
             f"Active {f('active')}    Queued {f('queued')}    Output {f('generated', ' tokens')}",
             f"Avg prefill {f('prefill')}    Avg decode {f('decode')}    Interval {f('interval', ' tok/s')}",
             f"Draft acceptance {f('mtp_pct', '%')}", ""]
    for card in data["gpus"]:
        mem = [fmt(card[k] / 1024 if card[k] is not None else None) for k in ("used", "total")]
        lines.append(f"{card['name']:14}  {' / '.join(mem)} GiB  {fmt(card['busy'], '%')}  "
                     f"{fmt(card['temp'], '°C')}  {fmt(card['watts'], ' W')}")
        console = "Linux console (fb0)  " if card["console"] else ""
        lines.append(f"                {console}NVIDIA display flag {'on' if card['display'] else 'off'}")
    if not data["gpus"]:
        lines.append("GPU telemetry unavailable")
    lines.extend(["", "Model         Test     Server decode    Stream estimate"])
    for row in reversed(data["history"]):
        lines.append(f"{row['model']:14}{row['workload']:9}{fmt(row['decode'], ' tok/s'):17}"
                     f"{fmt(row['stream_estimate'], ' tok/s')}")
    return "\n".join(lines)


def watch():
    source = Sampler()
    try:
        while True:
            data = terminal(source.sample())
            if not sys.stdout.isatty():
                print(data)
                return
            print("\033[2J\033[H" + data + "\n\nCtrl+C to return", flush=True)
            time.sleep(2)
    except KeyboardInterrupt:
        print()


class Dashboard(BaseHTTPRequestHandler):
    """Only serve the static page and the latest cached measurement."""
    def log_message(self, *args):
        pass

    def do_GET(self):
        host = self.headers.get("Host")
        if (host not in {f"{h}:{self.server.server_port}" for h in ("localhost", "127.0.0.1")}
                or self.headers.get("Origin", "http://" + host) != "http://" + host
                or self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin")):
            return self.send_error(403)
        if self.path == "/":
            mime, data = "text/html", PAGE.encode()
        elif self.path == "/snapshot":
            mime, data = "application/json", self.server.cached
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve(port=18799):
    source = Sampler()
    stopping = threading.Event()
    with ThreadingHTTPServer(("127.0.0.1", port), Dashboard) as server:
        server.cached = b"{}"

        def poll():
            while not stopping.is_set():
                server.cached = json.dumps(source.sample(), allow_nan=False).encode()
                stopping.wait(2)

        print(f"Read-only dashboard at http://127.0.0.1:{server.server_port}  ·  Ctrl+C to stop", flush=True)
        threading.Thread(target=poll, daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print()
        finally:
            stopping.set()


PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>RoadWarrior · Local inference</title>
<style>
*{box-sizing:border-box}body{background:#0c1215;color:#edf2f0;font:15px system-ui;margin:0}
main{max-width:1080px;margin:auto;padding:38px 5%}header,footer,.line{display:flex;gap:12px;justify-content:space-between;align-items:baseline;flex-wrap:wrap}
header{border-bottom:1px solid #344246;padding-bottom:16px}header b{letter-spacing:2px}small,footer,#clock,p,th{color:#a7babf;font-size:13px}
i{display:inline-block;background:#66edd3;transform:skewX(-22deg);width:6px;height:15px;margin-right:4px}i+i{opacity:.55;margin-right:12px}
h1{margin:0;font-size:clamp(28px,4vw,45px);letter-spacing:-1px}h2{font-size:17px;margin:30px 0 14px}
#state{color:#6ce9c9}p{margin:0}.numbers,#cards{display:grid;gap:12px;grid-template-columns:repeat(4,1fr);margin-top:20px}
.numbers>div,article{background:#151f23;padding:17px;border:1px solid #263438;border-radius:9px}
strong{display:block;font-size:clamp(23px,3vw,34px);font-weight:550;font-variant-numeric:tabular-nums}
#cards{grid-template-columns:repeat(2,minmax(0,1fr));margin-top:0}article p{margin-top:10px}
progress{margin-top:18px;background:#314146;border:0;width:100%;height:7px;accent-color:#70dbc6}
progress::-webkit-progress-bar{background:#314146}progress::-webkit-progress-value{background:#70dbc6}
svg{width:100%;height:96px;background:repeating-linear-gradient(to top,#2a363a 0 1px,transparent 1px 32px);margin:12px 0 8px}
table{width:100%;text-align:right;border-collapse:collapse;font-variant-numeric:tabular-nums;white-space:nowrap}td,th{padding:10px 9px;border-bottom:1px solid #2a373b}th{font-weight:500}
td:first-child,th:first-child{text-align:left;padding-left:0}footer{margin:28px 0}
@media(max-width:670px){.numbers{grid-template-columns:1fr 1fr}#cards{grid-template-columns:1fr}main{padding-top:20px}}
</style>
<main>
<header><b><i></i><i></i>ROADWARRIOR</b><span id="clock">Connecting…</span></header>
<div class="line" style="margin-top:26px"><h1 id="model">Local inference</h1><span id="state">Waiting for telemetry</span></div>
<p id="sessions"></p>
<div class="numbers">
<div><small>Avg decode · tok/s</small><strong id="decode">—</strong></div>
<div><small>Avg prefill · tok/s</small><strong id="prefill">—</strong></div>
<div><small>Draft acceptance</small><strong id="mtp_pct">—</strong></div>
<div><small>Output tokens</small><strong id="generated">—</strong></div>
</div>
<div class="line"><h2>Output over time</h2><small id="recent"></small></div>
<svg viewBox="0 0 600 96" preserveAspectRatio="none" role="img" aria-label="Recent token rates">
<polyline id="trace" stroke="#6ce9c9" stroke-width="2" fill="none" vector-effect="non-scaling-stroke"/></svg>
<div class="line"><p>Last 30 samples · estimated from server counters</p><p id="scale"></p></div>
<div class="line"><h2>Hardware</h2><p id="host"></p></div><div id="cards"></div>
<div class="line"><h2>Recent benchmarks</h2><small>Rates in tokens per second</small></div>
<div style="overflow:auto"><table><thead><tr><th>Local time</th><th>Model</th><th>Test</th><th>Input</th><th>Output</th><th>First text</th><th>Prefill</th><th>Decode</th><th>Stream est.</th><th>MTP</th></tr></thead><tbody id="runs"></tbody></table></div>
<p id="empty"></p><footer><span>Read only · 127.0.0.1:8080</span><span>— means unavailable</span></footer>
</main>
<script>
const $=id=>document.getElementById(id), set=(id,text)=>$(id).textContent=text;
const fmt=(n,unit='')=>n==null?'—':n.toLocaleString(undefined,{maximumFractionDigits:1})+unit;
function add(parent,tag,text){const el=document.createElement(tag);el.textContent=text;parent.append(el);return el}
let last=null,model=null,points=[];
function draw(s){
  if(!s.utc)return;
  if(s.utc===last){if(Date.now()-last*1000>15000)set('clock','Telemetry delayed');return}
  last=s.utc;
  if(model!==s.model){model=s.model;points=[]}
  set('clock','Updated '+new Date(last*1000).toLocaleTimeString());
  set('model',model||'Local inference');
  set('state',!model?'Waiting for server':model==='qwen35'?'Native API online':'CUDA API online');
  set('sessions','Active requests '+fmt(s.active)+'    ·    Queued '+fmt(s.queued));
  for(const id of ['prefill','decode','generated','mtp_pct'])set(id,fmt(s[id],id==='mtp_pct'?'%':''));
  if(s.interval==null)points=[];else points=points.concat(s.interval).slice(-30);
  const max=Math.max(1,...points);
  $('trace').setAttribute('points',points.map((v,i)=>[600*(30-points.length+i)/29,94-v/max*92].join(',')).join(' '));
  set('recent',fmt(s.interval,' tok/s')+' this interval');set('scale',points.length?'Peak '+fmt(Math.max(...points),' tok/s'):'');
  set('host','CPU '+fmt(s.cpu,'%')+'   ·   RAM '+fmt(s.ram)+' / '+fmt(s.capacity,' GiB'));
  set('cards',s.gpus.length?'':'GPU telemetry unavailable');
  for(const g of s.gpus){
    const box=add($('cards'),'article',''), title=add(box,'div','');title.className='line';
    add(title,'b',g.name);
    add(title,'small',(g.console?'Linux console (fb0) · ':'')+'NVIDIA display flag '+(g.display?'on':'off'));
    if(g.total&&g.used!=null){const bar=add(box,'progress','');bar.max=g.total;bar.value=g.used;bar.setAttribute('aria-label','Video memory used');add(box,'p',fmt(g.used/1024)+' / '+fmt(g.total/1024,' GiB VRAM'))}
    add(box,'p',fmt(g.busy,'% load')+'   ·   '+fmt(g.temp,' °C')+'   ·   '+fmt(g.watts,' W'));
  }
  set('runs','');set('empty',s.history.length?'':'No local benchmark recorded yet.');
  for(const r of s.history.reverse()){
    const tr=add($('runs'),'tr','');
    for(const v of [new Date(r.utc).toLocaleString(),r.model,r.workload,fmt(r.input),fmt(r.output),fmt(r.ttft_ms,' ms'),fmt(r.prefill),fmt(r.decode),fmt(r.stream_estimate),fmt(r.mtp_pct,'%')])add(tr,'td',v)
  }
}
async function refresh(){
  try{const response=await fetch('/snapshot',{cache:'no-store'});if(!response.ok)throw Error();draw(await response.json())}
  catch{set('clock','Dashboard disconnected');set('state','Last sample shown')}
  setTimeout(refresh,2000)
}
refresh();
</script></html>"""
