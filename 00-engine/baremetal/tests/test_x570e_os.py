"""Run the original X570-E OS under OVMF using a scripted model HAL.

Run after building the PRO image. Only a disposable FAT file is attached.
Use --screenshots DIR to keep the unmodified QEMU framebuffer captures.
"""

import argparse
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time

from test_x570e_io import ROOT, firmware, image


def build(tmp):
    # Jump in before PCI enumeration and model loading, after EFI setup.
    src = (ROOT / "drivers/nvidia_gb20x/bmb.asm").read_text()
    for anchor, insert in (
        ("    call trace_open\n", "    jmp probe_desktop\n"),
        ("allow_end:\n", '%include "tests/x570e_os_fixture.inc"\n'),
        ("    dq PREFERRED_BASE+entry-image\n", "probe_next: dq 0\n"),
    ):
        assert src.count(anchor) == 1, anchor
        src = src.replace(anchor, anchor + insert)
    probe = tmp / "probe.asm"
    probe.write_text(src)
    subprocess.run(["nasm", "-Werror", "-f", "bin", "-Ibuild/bmb-fw-610/", "-Ibuild/x570e/",
                    "-I../kernels/sm86/dense/", "-DBMB_STEP=9", "-DBMB_FW=610", "-DBMB_ENGINE",
                    "-DBM_M5", "-DX570E", "-DX570E_DIRECT", "-DX570E_OS", "-DX570E_INTEL",
                    probe, "-o", tmp / "BOOTX64.EFI"], cwd=ROOT, check=True)


class Monitor:
    def __init__(self, proc, tmp, sock):
        self.proc, self.tmp = proc, tmp
        self.wait_for(lambda: (tmp / "qmp").exists())
        sock.settimeout(10)
        sock.connect(str(tmp / "qmp"))
        self.wire = sock.makefile("rwb", buffering=0)
        # Ignore asynchronous status notifications during VM startup.
        while True:
            greeting = json.loads(self.wire.readline())
            if "event" not in greeting:
                assert "QMP" in greeting, greeting
                break
        self.send("qmp_capabilities")

    def wait_for(self, condition):
        end = time.monotonic() + 60
        while not condition():
            if self.proc.poll() is not None or time.monotonic() >= end:
                debug = self.tmp / "debug"
                raise AssertionError((self.proc.poll(), debug.read_bytes() if debug.exists() else b""))
            time.sleep(0.04)

    def send(self, command, **arguments):
        request = {"execute": command, "arguments": arguments}
        self.wire.write(json.dumps(request).encode() + b"\n")
        while True:
            result = json.loads(self.wire.readline())
            if "event" not in result:
                assert "return" in result, result
                return

    def keys(self, *codes):
        for code in codes:
            self.send("send-key", keys=[{"type": "qcode", "data": code}], **{"hold-time": 35})
            time.sleep(0.09)

    def stage(self, marker, capture=None):
        self.wait_for(lambda: b"@" + marker + b"\n" in (self.tmp / "debug").read_bytes())
        time.sleep(0.7)  # let the OVMF keyboard poll resume and present the new frame
        if capture:
            path = self.tmp / (capture + ".png")
            self.send("screendump", filename=str(path), format="png")
            assert path.read_bytes().startswith(b"\x89PNG") and path.stat().st_size > 4096


def boot(tmp, disk):
    nvram = shutil.copyfile(firmware("OVMF_VARS"), tmp / "vars.fd")
    cmd = ["qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "max", "-m", "1024",
           "-vga", "std", "-display", "none", "-serial", "none", "-monitor", "none",
           "-no-reboot", "-nic", "none", "-qmp", f"unix:{tmp}/qmp,server=on,wait=off",
           "-debugcon", f"file:{tmp}/debug", "-device", "isa-debug-exit,iobase=0xf4,iosize=4",
           "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={firmware('OVMF_CODE')}",
           "-drive", f"if=pflash,unit=1,format=raw,file={nvram}",
           "-device", "qemu-xhci,id=xhci",
           "-drive", f"if=none,id=boot,format=raw,cache=writethrough,file={disk}",
           "-device", "usb-storage,bus=xhci.0,drive=boot,bootindex=1"]
    with subprocess.Popen(cmd) as proc, socket.socket(socket.AF_UNIX) as sock:
        try:
            monitor = Monitor(proc, tmp, sock)
            monitor.stage(b"S", "startup")
            monitor.keys("f2", *"usb", "ret")
            monitor.stage(b"Y", "approval")
            monitor.keys("y")
            monitor.stage(b"N")
            monitor.keys("n")
            monitor.stage(b"W", "save")
            monitor.keys("y")
            monitor.stage(b"U", "launcher")
            monitor.keys("f1", *"theme", "ret")
            monitor.stage(b"H", "hud")
            monitor.keys("f2", "tab", "1", "esc", *"sysmon", "ret")
            monitor.stage(b"A", "app")
            monitor.keys("slash", *"exit", "ret")
            assert proc.wait(timeout=15) == 33, (tmp / "debug").read_bytes()
        finally:
            if proc.poll() is None:
                proc.kill()


def exercise(screenshots=None):
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        build(tmp)
        disk = image(tmp, "DESKTOP")
        sample = b"Private fixture contents"
        for name, data in (("PRO5000.LOG", b"Desktop test\n"), ("NOTES.TXT", sample)):
            subprocess.run(["mcopy", "-i", disk, "-", "::/" + name], input=data, check=True)
        boot(tmp, disk)
        debug = (tmp / "debug").read_bytes()
        replies = [json.loads(line[1:]) for line in debug.splitlines() if line.startswith(b"#")]
        assert len(replies) == 8, debug
        listing, note, denied, created, devices, theme, info, apps = replies
        assert listing["ok"] and "NOTES.TXT" in listing["text"]
        assert note["ok"] and sample.decode() in note["text"]
        assert not denied["ok"] and "declined" in denied["error"]
        root = subprocess.check_output(["mdir", "-b", "-i", disk, "::/"])
        assert b"DENIED.TXT" not in root.upper(), root
        saved = subprocess.check_output(["mcopy", "-i", disk, "::/SAVED.TXT", "-"])
        assert created["ok"] and saved == b"New document\nLine two.\n", (created, saved)
        labels = ("UEFI USB", "PCI devices seen by UEFI", "Host bridge", "Display", "0: boot USB")
        assert devices["ok"] and all(label in devices["text"] for label in labels), devices
        assert re.search(r"VID:PID +Device class\n[0-9a-f]{4}:[0-9a-f]{4}", devices["text"]), devices
        assert theme["ok"] and info["gpu_temp_c"] is None and info["port"] is None
        assert info["theme"]["accent"] == "#55ddff" and info["right_pane"] == "hud"
        assert any(app["name"] == "sysmon" and app["lang"] == "c" for app in apps["apps"])
        log = subprocess.check_output(["mcopy", "-i", disk, "::/PRO5000.LOG", "-"])
        if "X570E_STREAM" in (ROOT / "build/x570e/manifest_defs.inc").read_text():
            assert b"M5 context tokens 262144" in log and b"M5 KV MiB 5120" in log, log
        assert b"WM ready after startup turn" in log and b"Local turn generated tokens " in log, log
        for name in (b"usb_list", b"usb_read", b"usb_save", b"devices", b"set_theme",
                     b"inspect_os", b"app_list"):
            assert log.count(b" local tool " + name + b" ok\n") == 1, log
        assert log.count(b" local tool usb_save failed\n") == 1, log
        # Cross-check against real OVMF responses and the one attached FAT volume.
        pci = re.findall(r"(?m)^([0-9a-f]{4}:[0-9a-f]{4}) [0-9a-f]{6} ", devices["text"])
        usb = re.findall(r"(?m)^([0-9a-f]{4}:[0-9a-f]{4})  [0-9a-f]{2} ", devices["text"])
        assert pci and usb, devices
        counts = f"Inventory PCI rows={len(pci)} ok USB interfaces={len(usb)} ok SFS volumes=1 ok\n"
        assert log.count(counts.encode()) == 1, log
        assert all(identifier.encode() not in log for identifier in pci + usb), log
        for label, payload in ((b"usb_list result bytes ", listing["text"].encode()),
                               (b"usb_read bytes read ", sample),
                               (b"usb_save bytes written ", saved)):
            assert log.count(label) == 1 and label + str(len(payload)).encode() + b"\n" in log, log
        private = (sample, b"NOTES.TXT", b"DENIED.TXT", b"Never write this.",
                   b"SAVED.TXT", b"New document", b"55ddff")
        assert all(item not in log for item in private), log
        if screenshots:
            screenshots.mkdir(parents=True, exist_ok=True)
            for path in tmp.glob("*.png"):
                shutil.copyfile(path, screenshots / path.name)
        print("PASS OVMF desktop, VM keyboard, USB tools, private trace, theme, SysMon and exit")


def test_os():
    exercise()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    exercise(parser.parse_args().screenshots)
