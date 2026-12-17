#!/usr/bin/python3 -I
"""Local model management for the Ubuntu llm.asm SSD."""
import argparse
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import artifacts as files
from profiles import (ARCHIVES, MODELS, NATIVE, PROFILES, ROOT, RUNTIME, TAG,
                      inventory, pro, server_args)

UNIT = "llm-asm.service"
DROPIN = Path("/etc/systemd/system/llm-asm.service.d/40-roadwarrior.conf")
SELECTED = ROOT / "active"
BIN = Path("/usr/local/bin")
QWEN = BIN / "qwen"
OLD_CLIENT = "b61841a1cf45d1c419fcf2f7c8988ce7b754ec660bd43674e0a47b2da084e939"
MOTD = Path("/etc/motd")
OLD_MOTD = "84c0131f9e4eb29149cca512cf1d45def93dc22adeb8247d45292c08bd466e48"
GREETING = b"""
  RoadWarrior   /   Ubuntu LTS   /   RTX PRO 5000
  qwen-rw              Local chat with Linux tools
  roadwarrior agent    Coding agent in your current directory
  roadwarrior watch    GPUs, token rates and recent benchmarks
  roadwarrior current  Selected model and server status
  llm-status           Diagnostics     nmtui   Network settings

"""
OVERRIDE = f"""[Unit]
Description=RoadWarrior local inference on RTX PRO 5000

[Service]
ExecStart=
ExecStart=/usr/bin/python3 -I -B {ROOT}/roadwarrior.py serve
"""
MODULES = ("profiles.py", "artifacts.py", "roadwarrior.py", "monitor.py", "agents.py", "agent_bench.py")


def selected():
    key = SELECTED.read_text().strip() if SELECTED.exists() else "qwen35"
    if key not in PROFILES:
        raise RuntimeError("Invalid active model in " + str(SELECTED))
    return key


def control(*args, capture=False, check=True):
    res = subprocess.run(["systemctl", *args, UNIT], check=check, text=True,
                         stdout=subprocess.PIPE if capture else None, timeout=180)
    return res.stdout.strip() if capture else res.returncode


def api(path, body=None, timeout=4):
    client = http.client.HTTPConnection("127.0.0.1", 8080, timeout=timeout)
    try:
        client.request("POST" if body is not None else "GET", path,
                       json.dumps(body) if body is not None else None,
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        raw = response.read(65536)
        if response.status != 200:
            raise RuntimeError(f"Local API {path} returned HTTP {response.status}")
        return json.loads(raw)
    finally:
        client.close()


def online():
    return api("/v1/models")["data"][0]["id"]


def await_agent_server(key, timeout=420):
    deadline = time.monotonic() + timeout
    announced = False
    while time.monotonic() < deadline:
        try:
            if online() == key and api("/health").get("status") == "ok":
                return
        except (OSError, http.client.HTTPException, ValueError, RuntimeError, KeyError, IndexError):
            pass
        if not announced:
            print(f"Loading {key} on the RTX PRO 5000. Ctrl+C opens Bash.", flush=True)
            announced = True
        time.sleep(2)
    raise RuntimeError(f"Timed out loading {key}. Check roadwarrior logs and retry.")


def status():
    print(f"Selected   {selected()}     http://127.0.0.1:8080/v1")
    try:
        model = online()
        if model != "qwen35":
            api("/health")
        print("Listening ", model)
    except (OSError, RuntimeError, http.client.HTTPException, KeyError, IndexError, ValueError) as exc:
        print(f"Offline or loading ({exc})")


def ready(key):
    return ((NATIVE.exists() if key == "qwen35" else files.runtime_ready())
            and all(files.matches(MODELS / a.name, a) for a in PROFILES[key].assets()))


def models():
    print("  MODEL         FILES       CONTEXT    PROFILE")
    for key, profile in PROFILES.items():
        state = "installed" if ready(key) else "missing"
        print(f"{'*' if key == selected() else ' '} {key:13} {state:10}  {profile.context:7,}    {profile.name}")


def plan(key):
    profile = PROFILES[key]
    print(f"{key}    {profile.name}    {profile.context:,} tokens")
    print(f"Storage    {MODELS}")
    assets = list(profile.assets())
    runtime = key != "qwen35" and not files.runtime_ready()
    if runtime:
        assets.extend(ARCHIVES)
    for a in assets:
        where = "present" if files.matches(MODELS / a.name, a) else ("download" if a.source else "required")
        print(f"  {where:8}  {a.size / files.GIB:6.2f} GiB   {a.name}")
    want = files.needed(profile)
    if runtime:
        want += sum(a.size for a in ARCHIVES)
    print(f"Remaining data    {want / files.GIB:.2f} GiB")
    if MODELS.is_dir():
        print(f"Free on SSD       {shutil.disk_usage(MODELS).free / files.GIB:.2f} GiB")
        files.check_space(key, profile)
    if key != "qwen35":
        print(f"llama.cpp {TAG}    CUDA 12.8    PRO 5000 only    one active request")
    print("Switching restarts llm-asm on loopback port 8080. Existing model files are kept.")


def board():
    try:
        return "".join(c for c in Path("/sys/class/dmi/id/board_name").read_text()
                       if c.isprintable()).strip()[:60] or "Ubuntu"
    except (OSError, UnicodeError):
        return "Ubuntu"


def advisor():
    from monitor import console_gpu
    print(board())
    for row in Path("/proc/meminfo").read_text().splitlines():
        if row.startswith(("MemTotal:", "MemAvailable:")):
            print(row)
    cards = inventory()
    compute = pro(cards)
    for uuid, _, total, free, name, driver, display, bus in cards:
        print(f"{name}    {free}/{total} MiB free    driver {driver}")
        roles = []
        if uuid == compute:
            roles.append("Inference")
        if console_gpu(bus):
            roles.append("Linux console (fb0)")
        print("    " + "    ".join([bus, *roles, f"NVIDIA display flag {display}"]))
    models()


def put(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(stream.name, mode)
    os.replace(stream.name, path)


def update_greeting():
    # Only replace the stock message generated by linux-ssd/build/configure.
    if (not MOTD.is_symlink() and MOTD.is_file()
            and hashlib.sha256(MOTD.read_bytes()).hexdigest() == OLD_MOTD):
        put(MOTD, GREETING)


def install_code():
    for name in MODULES:
        put(ROOT / name, (HERE / name).read_bytes())
    put(BIN / "roadwarrior", f'#!/bin/sh\nexec /usr/bin/python3 -I -B {ROOT}/roadwarrior.py "$@"\n'.encode(), 0o755)
    # Keep a customized login client intact. Install the enhanced client alongside it.
    client = HERE.parent / "chat/qwen.py" if HERE != ROOT else ROOT / "qwen.py"
    new = client.read_bytes()
    current = hashlib.sha256(QWEN.read_bytes()).hexdigest()
    marker = ROOT / "client.sha256"
    known = marker.read_text().strip() if marker.exists() else OLD_CLIENT
    put(ROOT / "qwen.py", new)
    put(BIN / "qwen-rw", new, 0o755)
    if current in (OLD_CLIENT, known, hashlib.sha256(new).hexdigest()):
        put(QWEN, new, 0o755)
        put(marker, hashlib.sha256(new).hexdigest().encode())
    else:
        print("Preserved your modified qwen. Run qwen-rw to use the enhanced console.")
    update_greeting()


def enforce_target():
    if os.geteuid() != 0:
        raise RuntimeError("Run deployment or model switching with sudo.")
    if (platform.machine() != "x86_64" or platform.freedesktop_os_release().get("ID") != "ubuntu"
            or not Path("/run/systemd/system").is_dir() or not NATIVE.is_file()
            or not MODELS.is_dir() or not QWEN.is_file()
            or not Path("/etc/systemd/system/llm-asm.service").exists()):
        raise RuntimeError("This command requires the installed Ubuntu llm.asm SSD on the Ryzen workstation.")
    if DROPIN.exists() and DROPIN.read_text() != OVERRIDE:
        raise RuntimeError(f"Unexpected custom service override at {DROPIN}. Left unchanged.")
    return pro(inventory())


def pid():
    return int(control("show", "--property=MainPID", "--value", capture=True))


def confirm_gpu(uuid, process):
    rows = subprocess.check_output(
        ["/usr/bin/nvidia-smi", "--query-compute-apps=pid,gpu_uuid,used_memory",
         "--format=csv,noheader,nounits"], text=True, timeout=20)
    found = []
    for row in rows.splitlines():
        fields = [s.strip() for s in row.split(",")]
        if len(fields) == 3 and fields[0] == str(process):
            found.append(fields)
    if not found or {item[1] for item in found} != {uuid}:
        raise RuntimeError("Could not verify exclusive placement of the server on the RTX PRO 5000.")
    print(f"Confirmed server PID {process} on {uuid}, VRAM {found[0][2]} MiB.")


def health(key, uuid):
    process = pid()
    if process < 1:
        raise RuntimeError("The inference service did not start.")
    deadline = time.monotonic() + 420
    print("Waiting for local model startup", end="", flush=True)
    while time.monotonic() < deadline:
        if pid() != process:
            raise RuntimeError("The service exited during model loading.")
        try:
            if online() == key and (key == "qwen35" or api("/health").get("status") == "ok"):
                break
        except (OSError, http.client.HTTPException, ValueError, RuntimeError, KeyError, IndexError):
            pass
        print(".", end="", flush=True)
        time.sleep(3)
    else:
        raise RuntimeError("The selected model did not become ready within seven minutes.")
    print()
    if key != "qwen35":
        confirm_gpu(uuid, process)
    payload = {"model": key, "messages": [{"role": "user", "content": "Say hello."}],
               "max_tokens": 32, "temperature": 0, "stream": False}
    if key != "qwen35":
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    result = api("/v1/chat/completions", payload, 360)
    if not result["choices"][0]["message"]["content"].strip() or process != pid():
        raise RuntimeError("The local generation check failed.")
    print(f"Generation verified on {key}. Use qwen or roadwarrior bench.")


def activate(key, uuid):
    before = SELECTED.read_bytes() if SELECTED.exists() else None
    previous = DROPIN.exists()
    active = control("is-active", "--quiet", check=False) == 0
    try:
        put(SELECTED, (key + "\n").encode())
        put(DROPIN, OVERRIDE.encode())
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        control("reset-failed", check=False)
        control("restart")
        health(key, uuid)
    except (Exception, KeyboardInterrupt):
        print("\nActivation failed. Restoring the prior service selection.", file=sys.stderr)
        control("stop", check=False)
        if before is None:
            SELECTED.unlink(missing_ok=True)
        else:
            put(SELECTED, before)
        if not previous:
            DROPIN.unlink(missing_ok=True)
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        if active:
            control("reset-failed", check=False)
            control("start")
        print("Check journalctl -u llm-asm -b -n 100 --no-pager", file=sys.stderr)
        raise


def deploy(key, source=None, install=True):
    os.umask(0o022)
    uuid = enforce_target()
    profile = PROFILES[key]
    with open("/run/lock/llm-roadwarrior.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if install:
            plan(key)
            if key != "qwen35":
                files.install_runtime(uuid, source)
            for asset in profile.assets():
                files.fetch(asset, MODELS, source)
            install_code()
        elif not ready(key) or not (ROOT / "roadwarrior.py").exists():
            raise RuntimeError(f"First run sudo roadwarrior install {key}")
        activate(key, uuid)


def serve():
    key = selected()
    if not ready(key):
        raise RuntimeError(f"Incomplete installation of {key}")
    uuid = pro(inventory())
    if key == "qwen35":
        os.execv("/usr/bin/python3", ["python3", "-I", "-B", str(NATIVE)])
    files.check_runtime(RUNTIME, uuid)
    args = server_args(key)
    print(f"Starting {key} on {uuid} with {PROFILES[key].context} tokens", flush=True)
    os.execve(args[0], args, files.runtime_env(RUNTIME, uuid))


def manage(command, key):
    if os.geteuid() == 0:
        if command in ("install", "switch"):
            deploy(key, install=(command == "install"))
        else:
            control(command)
    else:
        args = ["sudo", str(BIN / "roadwarrior"), command]
        if command in ("install", "switch"):
            args.append(key)
        subprocess.run(args, check=True)


def menu():
    while True:
        print(f"\n  ROADWARRIOR    /    {board()}    /    RTX PRO 5000\n")
        status()
        models()
        pick = input("\n  Model key to select    m  monitor    b  benchmark    l  logs\n"
                     "  a  advisor    c  chat    w  web dashboard    q  quit\n\n  > ").strip()
        if pick in PROFILES:
            plan(pick)
            action = "switch" if ready(pick) else "install"
            if input(f"  {action.title()} {pick} now? [y/N] ").lower() == "y":
                manage(action, pick)
        elif pick == "q":
            return
        elif pick in ("b", "m", "w", "a", "l", "c"):
            try:
                main([dict(b="bench", m="watch", w="dashboard", a="advisor", l="logs", c="chat")[pick]])
            except KeyboardInterrupt:
                print()


def main(argv=None):
    import monitor
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action")
    for name in ("advisor", "models", "current", "watch", "logs", "start", "stop",
                 "restart", "serve", "chat", "wire"):
        sub.add_parser(name)
    for name in ("agent", "agent-bench"):
        p = sub.add_parser(name)
        p.add_argument("--auto-approve", action="store_true", help="Approve ordinary OMP tool calls automatically")
        if name == "agent":
            p.add_argument("--wait-ready", action="store_true", help="Wait for the inference service at login")
    sub.add_parser("install-agent").add_argument("--file", type=Path)
    for name in ("install", "switch", "plan"):
        p = sub.add_parser(name)
        p.add_argument("model", choices=PROFILES, **({} if name == "switch" else {"nargs": "?", "default": "qwen36"}))
        if name == "install":
            p.add_argument("--from-dir", type=Path, help="local directory of verified model files and runtime archives")
    bench = sub.add_parser("bench")
    bench.add_argument("--tokens", type=int, default=128)
    bench.add_argument("--workload", choices=monitor.WORKLOADS, default="count")
    sub.add_parser("dashboard").add_argument("--port", type=int, default=18799)
    args = parser.parse_args(argv)
    action = args.action
    if not action:
        menu()
    elif action == "serve":
        serve()
    elif action == "advisor":
        advisor()
    elif action == "current":
        status()
    elif action == "models":
        models()
    elif action == "plan":
        plan(args.model)
    elif action == "install":
        deploy(args.model, args.from_dir)
    elif action in ("switch", "start", "stop", "restart"):
        manage(action, getattr(args, "model", None))
    elif action == "logs":
        subprocess.run(["journalctl", "--no-pager", "-n", "70", "-b", "-u", UNIT], check=True)
    elif action == "chat":
        subprocess.run([str(BIN / "qwen-rw")], check=True)
    elif action in ("watch", "dashboard", "bench"):
        if action == "watch":
            monitor.watch()
        elif action == "dashboard":
            monitor.serve(args.port)
        else:
            monitor.benchmark(args.tokens, args.workload)
    else:
        import agents
        if action == "install-agent":
            print(agents.install(source=args.file))
        key = selected()
        wired = agents.wire(key, PROFILES[key].context)
        if action in ("agent", "agent-bench"):
            bench = action == "agent-bench"
            cmd = agents.launch_args(key, automatic=args.auto_approve, benchmark=bench)
            if bench or args.wait_ready:
                await_agent_server(key)
            if bench:
                import agent_bench
                summary = agent_bench.benchmark(cmd)
                if summary["passed"] != summary["total"]:
                    raise SystemExit(1)
            else:
                os.execv(cmd[0], cmd)
        else:
            print(wired)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit(130)
    except (RuntimeError, OSError, ValueError, KeyError, IndexError, TypeError,
            http.client.HTTPException, subprocess.SubprocessError) as exc:
        sys.exit(f"RoadWarrior: {exc}")
