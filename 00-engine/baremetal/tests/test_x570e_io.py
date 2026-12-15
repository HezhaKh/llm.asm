"""Exercise UEFI save, list and preview on disposable FAT32 images under OVMF."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]

# Test-only entry after the firmware tables are captured, before the GPU or
# diagnostic log starts. Debug ports belong only to the disposable VM.
PROBE = """
    call open_volume
    test eax,eax
    jz .io_failed
    call close_volume
    call files_volumes
    lea rsi,[files_text]
    call .io_print
    lea rdi,[.io_name]
    lea rsi,[.io_body]
    call save_text
    mov ebx,eax
    lea rsi,[save_result]
    call .io_print
    cmp ebx,1
    jne .io_failed
    lea rdi,[.io_alias]
    lea rsi,[.io_replace]
    call save_text
    mov ebx,eax
    lea rsi,[save_result]
    call .io_print
    test ebx,ebx
    jnz .io_failed
    lea rdi,[.io_root]
    call files_list
    call .io_show
    lea rdi,[.io_name]
    call files_read
    call .io_show
    lea rdi,[.io_usb]
    call files_read
    call .io_show
    lea rdi,[.io_disk]
    call files_read
    call .io_show
    mov eax,16
    out 0xf4,eax
    jmp $
.io_failed:
    mov eax,17
    out 0xf4,eax
    jmp $
.io_show:
    lea rsi,[files_text]
    call .io_print
    cmp byte [files_ok],1
    jne .io_failed
    ret
.io_print:
    lodsb
    test al,al
    jz .io_end
    out 0xe9,al
    jmp .io_print
.io_end:
    ret
.io_name: db 'NEWFILE.TXT',0
.io_alias: db 'newfile.txt',0
.io_body: db 'First line',10,'Second line',10,0
.io_replace: db 'Replacement',10,0
.io_root: db '0:/',0
.io_usb: db '1:/OTHER.TXT',0
.io_disk: db 'D0:/OTHER.TXT',0
"""


def build(tmp):
    src = (ROOT / "drivers/nvidia_gb20x/bmb.asm").read_text()
    anchor = "    mov [bs],rax\n"
    assert src.count(anchor) == 1
    test = tmp / "io.asm"
    test.write_text(src.replace(anchor, anchor + PROBE))
    subprocess.run(["nasm", "-Werror", "-f", "bin", "-Ibuild/bmb-fw-610/", "-Ibuild/x570e/",
                    "-I../kernels/sm86/dense/", "-DBMB_STEP=9", "-DBMB_FW=610", "-DBMB_ENGINE",
                    "-DBM_M5", "-DX570E", "-DX570E_DIRECT", "-DX570E_OS",
                    test, "-o", tmp / "BOOTX64.EFI"],
                   cwd=ROOT, check=True)


def image(tmp, name, content=None):
    path = tmp / f"{name}.img"
    with path.open("xb") as f:
        f.truncate(64 << 20)
    subprocess.run(["mformat", "-i", path, "-F", "-v", name, "::"], check=True)
    if content:
        subprocess.run(["mcopy", "-i", path, "-", "::/OTHER.TXT"], input=content, check=True)
    else:
        subprocess.run(["mmd", "-i", path, "::/EFI", "::/EFI/BOOT"], check=True)
        subprocess.run(["mcopy", "-i", path, tmp / "BOOTX64.EFI", "::/EFI/BOOT/"], check=True)
    return path


def firmware(name):
    if name in os.environ:
        return Path(os.environ[name])
    root = Path("/usr/share/OVMF")
    return next(root / (name + ext) for ext in ("_4M.fd", ".fd") if (root / (name + ext)).is_file())


def test_io():
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        build(tmp)
        boot = image(tmp, "BOOT")
        usb = image(tmp, "USB", b"Second USB\n")
        disk = image(tmp, "DISK", b"Other disk\n")
        code = firmware("OVMF_CODE")
        nvram = shutil.copyfile(firmware("OVMF_VARS"), tmp / "vars.fd")
        cmd = ["qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "max", "-m", "1024",
               "-display", "none", "-serial", "none", "-monitor", "none", "-no-reboot", "-nic", "none",
               "-debugcon", "stdio", "-device", "isa-debug-exit,iobase=0xf4,iosize=4",
               "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={code}",
               "-drive", f"if=pflash,unit=1,format=raw,file={nvram}",
               "-device", "qemu-xhci,id=xhci",
               "-drive", f"if=none,id=stick,format=raw,file={boot}",
               "-device", "usb-storage,bus=xhci.0,drive=stick,bootindex=1",
               "-drive", f"if=none,id=usb,format=raw,readonly=on,file={usb}",
               "-device", "usb-storage,bus=xhci.0,drive=usb,bootindex=2",
               "-drive", f"if=none,id=disk,format=raw,readonly=on,file={disk}",
               "-device", "virtio-blk-pci,drive=disk,bootindex=3"]
        run = subprocess.run(cmd, capture_output=True, timeout=50)
        assert run.returncode == 33, (run.returncode, run.stdout, run.stderr)
        assert b"1: USB volume\n" in run.stdout and b"D0: non-USB volume\n" in run.stdout, run.stdout
        assert b"File exists." in run.stdout and b"NEWFILE.TXT\n" in run.stdout, run.stdout
        expected = b"First line\nSecond line\n"
        assert run.stdout.endswith(expected + b"Second USB\nOther disk\n"), run.stdout
        saved = subprocess.check_output(["mcopy", "-i", boot, "::/NEWFILE.TXT", "-"])
        assert saved == expected, saved
        print("PASS OVMF USB create, no replacement, listing, USB and non-USB previews")


if __name__ == "__main__":
    test_io()
