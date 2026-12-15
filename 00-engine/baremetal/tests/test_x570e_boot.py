"""Boot the menu in QEMU and check persistent USB logs on one private image copy."""
import argparse
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import tempfile
import time

MENU = b"Press 1, 2, 3 or Esc."
LOGFILE = "::/PRO5000.LOG"
MARKER = b"[2] Starting PRO5000.EFI"
CHECKS = {
    "3": b"nvprobe: read-only NVIDIA GPU probe",
    "2": b"no accessible RTX PRO 5000 Blackwell 48 GB",
    "1": b"GGUF v3 loaded into RAM OK!",
    "sim": b"Model verified. Starting GPU",
    "m2": b"M2 ok: compute and copy channels, semaphores seen, hello kernel 256/256, copy 256/256.",
}
# Wait beyond the diagnostic so the test never depends on its final serial
# write racing the subsequent file flush. Stop before returning to the menu.
AFTER = {
    "2": b"Holding for capture:",
    "sim": b"REPLAY START:",
    "m2": b"M5: PERF_BOOST_2X",
    "3": b"Press any key to return to firmware",
}


def read_log(fat):
    return subprocess.check_output(["mcopy", "-i", fat, LOGFILE, "-"])


def check_log(key, before, after):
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
        for line in (b"Selected offline chat.", b"B8: GSP-RM init failed, NV_STATUS 00000040",
                     b"B10 ok: unload reply result 0", b"PCI command after restore 0003"):
            if added.count(line) != 1:
                raise SystemExit(f"Expected one on-disk record for {line!r}")


def boot(private, key, code, variables, seconds, missing=False):
    fat = f"{private}@@1048576"
    if not missing:
        before = read_log(fat)
    with tempfile.TemporaryDirectory() as tmp:
        vars_copy = shutil.copyfile(variables, Path(tmp) / "vars.fd")
        args = ["qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "EPYC-Rome",
                "-m", "4096", "-display", "none", "-vga", "std", "-serial", "stdio",
                "-monitor", "none", "-net", "none", "-no-reboot",
                "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={code}",
                "-drive", f"if=pflash,unit=1,format=raw,file={vars_copy}"]
        simulated = key in ("sim", "m2")
        if simulated:
            # Only replace the child on the disposable copy. Exercise both
            # an early GSP fault and startup through the M2 self-test.
            faults = ["-DBMB_FAULT=17", "-DDUMP_MAX_PAGES=3"] if key == "sim" else []
            child = Path(tmp) / "PRO5000.EFI"
            subprocess.run(["nasm", "-Werror", "-f", "bin", "-Ibuild/bmb-fw-610/",
                            "-Ibuild/x570e/", "-I../kernels/sm86/dense/", "-DBMB_STEP=9",
                            "-DBMB_FW=610", "-DBMB_ENGINE", "-DBM_M5", "-DX570E", "-DBMB_SIM",
                            *faults,
                            "drivers/nvidia_gb20x/bmb.asm", "-o", child], check=True)
            subprocess.run(["mcopy", "-o", "-i", fat, child, "::/EFI/BOOT/"], check=True)
            args.extend(["-device", "edu"])
        args.extend(["-device", "qemu-xhci", "-drive",
                     f"if=none,id=usb,format=raw,snapshot=off,cache=writethrough,file={private}",
                     "-device", "usb-storage,drive=usb,bootindex=1"])
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as proc, selectors.DefaultSelector() as poll:
            try:
                poll.register(proc.stdout, selectors.EVENT_READ)
                start = time.monotonic()
                sent = local = complete = False
                target = CHECKS[key]
                log = bytearray()
                while time.monotonic() - start < seconds:
                    if not poll.select(1):
                        continue
                    data = os.read(proc.stdout.fileno(), 8192)
                    if not data:
                        break
                    log += data
                    if not sent and MENU in log:
                        proc.stdin.write(b"2" if simulated else key.encode("ascii"))
                        proc.stdin.flush()
                        sent = True
                    if simulated and not local and b"Local chat (offline)" in log:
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
        check_log(key, before, read_log(fat))
    result = "missing-log fallback" if missing else "USB log checked"
    print(f"PASS key {key}: {target.decode()} ({result})", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", type=Path, nargs="?", default=Path("build/x570e/llm-asm-x570e.img"))
    ap.add_argument("--keys", default="321", help="entries to boot in order, e.g. 22 checks appending across boots")
    ap.add_argument("--simulate-pro", action="store_true", help="test local GGUF, an early GSP error and M2 startup")
    ap.add_argument("--missing-log", action="store_true", help="also boot option 2 with the log file removed")
    ap.add_argument("--timeout", type=int, default=240)
    opts = ap.parse_args()
    code = os.getenv("OVMF_CODE", "/usr/share/OVMF/OVMF_CODE_4M.fd")
    variables = os.getenv("OVMF_VARS", "/usr/share/OVMF/OVMF_VARS_4M.fd")
    if not opts.image.is_file() or any(key not in "123" for key in opts.keys):
        ap.error("expected a regular image file and a sequence of keys 1, 2, 3")
    with tempfile.TemporaryDirectory() as d:
        # Only this copy is ever attached to QEMU or opened by mtools. Reuse
        # it across boots to catch accidental truncation without extra copies.
        private = shutil.copyfile(opts.image, Path(d) / "copy.img")
        for key in opts.keys:
            boot(private, key, code, variables, opts.timeout)
        if opts.missing_log:
            fat = f"{private}@@1048576"
            subprocess.run(["mren", "-i", fat, LOGFILE, "::/SAVED.LOG"], check=True)
            boot(private, "2", code, variables, opts.timeout, missing=True)
            subprocess.run(["mren", "-i", fat, "::/SAVED.LOG", LOGFILE], check=True)
        if opts.simulate_pro:
            boot(private, "sim", code, variables, opts.timeout)
            boot(private, "m2", code, variables, opts.timeout)
