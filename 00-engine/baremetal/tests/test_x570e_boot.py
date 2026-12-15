"""Boot each real menu entry in QEMU. No network, host storage or GPU passthrough."""
import argparse
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import tempfile
import time

MENU = b"Press 1, 2, 3 or Esc."
CHECKS = {
    "3": b"nvprobe: read-only NVIDIA GPU probe",
    "2": b"no accessible RTX PRO 5000 Blackwell 48 GB",
    "1": b"GGUF v3 loaded into RAM OK!",
}


def boot(image, key, code, variables, seconds):
    with tempfile.TemporaryDirectory() as tmp:
        vars_copy = shutil.copyfile(variables, Path(tmp) / "vars.fd")
        args = ["qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "EPYC-Rome",
                "-m", "4096", "-display", "none", "-vga", "std", "-serial", "stdio",
                "-monitor", "none", "-net", "none", "-no-reboot",
                "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={code}",
                "-drive", f"if=pflash,unit=1,format=raw,file={vars_copy}"]
        if key == "sim":
            # Replace only the PRO child on a disposable copy with the edu
            # simulator. Use the real boot volume, model, digest and menu.
            private = Path(tmp) / "copy.img"
            shutil.copyfile(image, private)
            child = Path(tmp) / "PRO5000.EFI"
            subprocess.run(["nasm", "-Werror", "-f", "bin", "-Ibuild/bmb-fw-610/",
                            "-Ibuild/x570e/", "-I../kernels/sm86/dense/", "-DBMB_STEP=9",
                            "-DBMB_FW=610", "-DBMB_ENGINE", "-DBM_M5", "-DX570E", "-DBMB_SIM",
                            "drivers/nvidia_gb20x/bmb.asm", "-o", child], check=True)
            subprocess.run(["mcopy", "-o", "-i", f"{private}@@1048576", child, "::/EFI/BOOT/"], check=True)
            image = private
            args.extend(["-device", "edu"])
        args.extend(["-device", "qemu-xhci", "-drive", f"if=none,id=usb,format=raw,snapshot=on,file={image}",
                     "-device", "usb-storage,drive=usb,bootindex=1"])
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as proc, selectors.DefaultSelector() as poll:
            try:
                poll.register(proc.stdout, selectors.EVENT_READ)
                start = time.monotonic()
                sent = local = False
                target = b"Model verified. Starting GPU" if key == "sim" else CHECKS[key]
                log = bytearray()
                while time.monotonic() - start < seconds:
                    if not poll.select(1):
                        continue
                    data = os.read(proc.stdout.fileno(), 8192)
                    if not data:
                        break
                    log += data
                    if not sent and MENU in log:
                        proc.stdin.write(b"2" if key == "sim" else key.encode("ascii"))
                        proc.stdin.flush()
                        sent = True
                    if key == "sim" and not local and b"Local chat (offline)" in log:
                        proc.stdin.write(b"l")
                        proc.stdin.flush()
                        local = True
                    if sent and target in log:
                        print(f"PASS key {key}: {target.decode()}", flush=True)
                        return
                raise SystemExit(f"UEFI boot failed for key {key}\n{log[-3000:]!r}")
            finally:
                proc.kill()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", type=Path, nargs="?", default=Path("build/x570e/llm-asm-x570e.img"))
    ap.add_argument("--keys", default="321")
    ap.add_argument("--simulate-pro", action="store_true", help="also verify the local GGUF via QEMU edu")
    ap.add_argument("--timeout", type=int, default=240)
    opts = ap.parse_args()
    code = os.getenv("OVMF_CODE", "/usr/share/OVMF/OVMF_CODE_4M.fd")
    variables = os.getenv("OVMF_VARS", "/usr/share/OVMF/OVMF_VARS_4M.fd")
    for key in opts.keys:
        boot(opts.image.resolve(), key, code, variables, opts.timeout)
    if opts.simulate_pro:
        boot(opts.image.resolve(), "sim", code, variables, opts.timeout)
