"""Boot the interactive or direct launcher in QEMU on one private image copy."""
import argparse
import hashlib
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import tempfile
import time

MENU = b"Press 1, 2, 3 or Esc."
MODE = b"Local chat (offline)"
LOGFILE = "::/PRO5000.LOG"
MARKER = b"[2] Starting PRO5000.EFI"
CHECKS = {
    "3": b"nvprobe: read-only NVIDIA GPU probe",
    "2": b"no accessible RTX PRO 5000 Blackwell 48 GB",
    "1": b"GGUF v3 loaded into RAM OK!",
    "sim": b"Model verified. Starting GPU",
    "m2": b"M2 ok: compute and copy channels, semaphores seen, hello kernel 256/256, copy 256/256.",
    "ram": b"Cannot reserve one contiguous RAM region for this model.",
}
# Wait beyond the diagnostic so the test never depends on its final serial
# write racing the subsequent file flush. Stop before returning to the menu.
AFTER = {
    "2": b"Holding for capture:",
    "sim": b"REPLAY START:",
    "m2": b"M5: PERF_BOOST_2X",
    "ram": b"Holding for capture:",
    "3": b"Press any key to return to firmware",
}


def read_log(fat):
    return subprocess.check_output(["mcopy", "-i", fat, LOGFILE, "-"])


def check_log(key, before, after, os_session=False):
    if key in ("1", "3"):
        if before != after:
            raise SystemExit(f"Key {key} changed {LOGFILE}")
        return
    if not after.startswith(before):
        raise SystemExit(f"Key {key} overwrote previous log entries")
    added = after[len(before):]
    if (added.count(MARKER) != 1 or added.count(CHECKS[key]) != 1
            or added.index(MARKER) > added.index(CHECKS[key])):
        raise SystemExit(f"Key {key} did not append exactly one menu marker and diagnostic")
    if key == "2" and b"Exit X0." not in added.split(CHECKS[key], 1)[1]:
        raise SystemExit("Missing no-GPU exit record on the USB image")
    if key == "ram":
        if b"M5 stopped before GPU startup." not in added or any(
                v in added for v in (b"USB part ", b"Model verified.", b"QWEN.GGU")):
            raise SystemExit("Large model allocation failure did not stop cleanly")
    if key == "m2":
        # Follow the failing hardware transcript through RPC 0036 and
        # require the next allocation and the actual M2 test results.
        for line in (CHECKS["sim"], b"golden channel accepted, shape 4",
                     b"event 0036 len 00000020 result 00000000",
                     b"alloc class A06C handle C100000A", CHECKS["m2"]):
            if line not in added:
                raise SystemExit(f"Missing PRO startup record {line!r}")
            added = added.split(line, 1)[1]
    if key == "sim":
        # Stop at the start of replay. These lines must have been captured
        # while the firmware console was suppressed, before replay began.
        mode = b"Direct boot to llm.asm." if os_session else b"Selected offline chat."
        for line in (mode, b"B8: GSP-RM init failed, NV_STATUS 00000040",
                     b"B10 ok: unload reply result 0", b"PCI command after restore 0003"):
            if added.count(line) != 1:
                raise SystemExit(f"Expected one on-disk record for {line!r}")


def sim_parts(private, tmp):
    # Exercise the actual 512 MiB boundary in a 4 GiB VM. Work only on the
    # disposable copy, freeing QWEN.GGU there for smaller test fixtures.
    fat = f"{private}@@1048576"
    small = tmp / "model"
    subprocess.run(["mcopy", "-i", fat, "::/QWEN.GGU", small], check=True)
    with small.open("rb") as f:
        sha = hashlib.sha256()
        while block := f.read(4 << 20):
            sha.update(block)
    if sha.hexdigest() != SIM_SHA or small.stat().st_size != 811843840:
        raise SystemExit("The simulation requires the pinned 0.8B QWEN.GGU")
    subprocess.run(["mdel", "-i", fat, "::/QWEN.GGU"], check=True)
    with small.open("rb") as f:
        for i in range(2):
            part = tmp / f"M{i:02d}.GGU"
            with part.open("wb") as out:
                for _ in range(128):
                    block = f.read(4 << 20)
                    if not block:
                        break
                    out.write(block)
            subprocess.run(["mcopy", "-o", "-i", fat, part, "::/BMB/"], check=True)
            part.unlink()


SIM_SHA = "0ad885ffd4bb022fc4f0d33a3308fa108ef8613159d3b3a67e23abca056b7a6c"


def sim_manifest(tmp):
    production = Path("build/x570e")
    flags = (production / "manifest_defs.inc").read_text()
    if "X570E_PRO_PARTS" not in flags:
        return production
    # This fixture verifies its entire 0.8B model before GPU initialization.
    (tmp / "manifest_defs.inc").write_text(flags + "\n%undef X570E_STREAM\n"
                                            "%undef X570E_PRO_PARTS\n%define X570E_PRO_PARTS 2\n"
                                            "%undef X570E_LARGE_NAME\n%define X570E_LARGE_NAME X570E_SMALL_NAME\n")
    sha = bytes.fromhex(SIM_SHA)
    (tmp / "manifest.inc").write_text(
        "align 8, db 0\nload_manifest:\n    dq 811843840\n    db " +
        ",".join(map(str, sha)) + "\n    dd BM_PARSER_QWEN35,0\n    times 80 db 0\n")
    return tmp


def boot(private, key, code, variables, seconds, missing=False, direct=False, os_session=False, intel=False):
    fat = f"{private}@@1048576"
    if not missing:
        before = read_log(fat)
    with tempfile.TemporaryDirectory() as tmp:
        vars_copy = shutil.copyfile(variables, Path(tmp) / "vars.fd")
        # Streaming only allocates one 512 MiB part and a 16 MiB prefix.
        # Make the allocation fail before attempting any reads in that case.
        streamed = key == "ram" and "X570E_STREAM" in Path("build/x570e/manifest_defs.inc").read_text()
        args = ["qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "EPYC-Rome",
                "-m", "512" if streamed else "4096", "-display", "none", "-vga", "std", "-serial", "stdio",
                "-monitor", "none", "-net", "none", "-no-reboot",
                "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={code}",
                "-drive", f"if=pflash,unit=1,format=raw,file={vars_copy}"]
        simulated = key in ("sim", "m2", "ram")
        if simulated:
            # Only replace the child on the disposable copy. Exercise both
            # an early GSP fault and startup through the M2 self-test.
            faults = ["-DBMB_FAULT=17", "-DDUMP_MAX_PAGES=3"] if key == "sim" else []
            child = Path(tmp) / "PRO5000.EFI"
            manifest = Path("build/x570e") if key == "ram" else sim_manifest(child.parent)
            mode = ["-DX570E_DIRECT"] if direct else []
            if os_session:
                mode.append("-DX570E_OS")
            if intel:
                # The small test manifest can live outside the driver directory.
                mode.extend(["-DX570E_INTEL", "-Ibuild/x570e/"])
            subprocess.run(["nasm", "-Werror", "-f", "bin", "-Ibuild/bmb-fw-610/",
                            f"-I{manifest}/", "-I../kernels/sm86/dense/", "-DBMB_STEP=9",
                            "-DBMB_FW=610", "-DBMB_ENGINE", "-DBM_M5", "-DX570E", "-DBMB_SIM",
                            *mode, *faults,
                            "drivers/nvidia_gb20x/bmb.asm", "-o", child], check=True)
            subprocess.run(["mcopy", "-o", "-i", fat, child, "::/EFI/BOOT/"], check=True)
            args.extend(["-device", "edu"])
        args.extend(["-device", "qemu-xhci", "-drive",
                     f"if=none,id=usb,format=raw,snapshot=off,cache=writethrough,file={private}",
                     "-device", "usb-storage,drive=usb,bootindex=1"])
        with subprocess.Popen(args, stdin=subprocess.DEVNULL if direct else subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as proc, selectors.DefaultSelector() as poll:
            try:
                poll.register(proc.stdout, selectors.EVENT_READ)
                start = time.monotonic()
                sent = local = direct
                complete = False
                target = CHECKS[key]
                log = bytearray()
                while time.monotonic() - start < seconds:
                    if not poll.select(1):
                        continue
                    data = os.read(proc.stdout.fileno(), 8192)
                    if not data:
                        break
                    log += data
                    if direct and (MENU in log or MODE in log):
                        raise SystemExit("Direct launch unexpectedly prompted for a GPU or chat mode")
                    if not sent and MENU in log:
                        proc.stdin.write(b"2" if simulated else key.encode("ascii"))
                        proc.stdin.flush()
                        sent = True
                    if simulated and not local and MODE in log:
                        proc.stdin.write(b"l")
                        proc.stdin.flush()
                        local = True
                    if sent and target in log and AFTER.get(key, b"") in log.split(target, 1)[1]:
                        complete = True
                        break
                if not complete:
                    raise SystemExit(f"UEFI boot failed for key {key}\n{log[-3000:]!r}")
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    # Inspect the FAT after QEMU releases the drive, never its serial output alone.
    if missing:
        if b"USB logging unavailable" not in log:
            raise SystemExit("Missing warning when the log file is absent")
        if b"PRO5000.LOG" in subprocess.check_output(["mdir", "-b", "-i", fat, "::/"]).upper():
            raise SystemExit("The missing log was unexpectedly recreated")
    else:
        check_log(key, before, read_log(fat), os_session)
    result = "missing-log fallback" if missing else "USB log checked"
    print(f"PASS key {key}: {target.decode()} ({result})", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", type=Path, nargs="?", default=Path("build/x570e/llm-asm-x570e.img"))
    ap.add_argument("--direct", action="store_true", help="require automatic PRO launch without keyboard input")
    ap.add_argument("--keys", help="entries to boot in order, e.g. 22 checks appending across boots")
    ap.add_argument("--simulate-pro", action="store_true", help="test local GGUF, an early GSP error and M2 startup")
    ap.add_argument("--os", action="store_true", dest="os_session", help="build simulated PRO with the desktop")
    ap.add_argument("--intel", action="store_true", help="embed the Intel driver in simulated PRO builds")
    ap.add_argument("--low-ram", action="store_true", help="require a clean allocation failure with insufficient RAM")
    ap.add_argument("--missing-log", action="store_true", help="also boot option 2 with the log file removed")
    ap.add_argument("--timeout", type=int, default=240)
    opts = ap.parse_args()
    if opts.keys is None:
        opts.keys = "2" if opts.direct else "321"
    if opts.direct and any(key != "2" for key in opts.keys):
        ap.error("--direct boots only the PRO image (entry 2)")
    if (opts.simulate_pro or opts.low_ram) and not (opts.direct and opts.os_session):
        ap.error("simulated PRO builds require --direct --os")
    profile = dict(direct=opts.direct, os_session=opts.os_session, intel=opts.intel)
    suffix = "_4M.fd" if Path("/usr/share/OVMF/OVMF_CODE_4M.fd").exists() else ".fd"
    code = os.getenv("OVMF_CODE", "/usr/share/OVMF/OVMF_CODE" + suffix)
    variables = os.getenv("OVMF_VARS", "/usr/share/OVMF/OVMF_VARS" + suffix)
    if not opts.image.is_file() or any(key not in "123" for key in opts.keys):
        ap.error("expected a regular image file and a sequence of keys 1, 2, 3")
    with tempfile.TemporaryDirectory() as d:
        # Only this copy is ever attached to QEMU or opened by mtools. Reuse
        # it across boots to catch accidental truncation without extra copies.
        private = shutil.copyfile(opts.image, Path(d) / "copy.img")
        for key in opts.keys:
            boot(private, key, code, variables, opts.timeout, direct=opts.direct)
        if opts.missing_log:
            fat = f"{private}@@1048576"
            subprocess.run(["mren", "-i", fat, LOGFILE, "::/SAVED.LOG"], check=True)
            boot(private, "2", code, variables, opts.timeout, missing=True, direct=opts.direct)
            subprocess.run(["mren", "-i", fat, "::/SAVED.LOG", LOGFILE], check=True)
        if opts.low_ram:
            boot(private, "ram", code, variables, opts.timeout, **profile)
        if opts.simulate_pro:
            if "X570E_PRO_PARTS" in Path("build/x570e/manifest_defs.inc").read_text():
                sim_parts(private, Path(d))
            boot(private, "sim", code, variables, opts.timeout, **profile)
            boot(private, "m2", code, variables, opts.timeout, **profile)
