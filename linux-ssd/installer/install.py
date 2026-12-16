#!/usr/bin/python3
"""Interactive, offline installation to a dedicated SSD from the live USB."""
from contextlib import contextmanager
import getpass
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess

import disks
import model

MEDIA = Path(disks.MEDIA)
TARGET = Path("/mnt/llm-target")
IMAGE = MEDIA / "LINUX/system.squashfs"


def command(*args, capture=False, data=None):
    return subprocess.run([str(x) for x in args], input=data, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def heading(text):
    print(f"\n\033[1;36m{text}\033[0m", flush=True)


def target_disk():
    while True:
        command("udevadm", "settle", "--timeout=30")
        rows = disks.candidates()
        heading("01   Choose a dedicated SSD")
        for i, disk in enumerate(rows, 1):
            print(f" [{i}] {disk.path}    {disk.model}    {disk.size / 1e9:.1f} GB")
            print(f"     Serial {disk.serial}   |   {disk.summary}")
        if not rows:
            print(" No eligible SSD. Check the NVMe/SATA controller and drive size.")
        print(" Internal, unused NVMe or SATA SSDs of 60 GB or more are eligible.")
        print(" USB drives, spinning disks and devices in use are excluded.")
        ans = input(" SSD number, R to rescan or Q to power off > ").strip().lower()
        if ans == "q":
            return None
        if ans.isascii() and ans.isdecimal() and len(ans) < 4 and 1 <= int(ans) <= len(rows):
            return rows[int(ans) - 1]
        if ans != "r":
            print(" Make an explicit selection by number.")


def account():
    heading("02   Create your local Linux administrator account")
    while True:
        user = input(" Username [owner] > ").strip() or "owner"
        if re.fullmatch(r"[a-z][a-z0-9_-]{0,29}", user):
            try:
                pwd.getpwnam(user)
            except KeyError:
                import grp
                try:
                    grp.getgrnam(user)
                except KeyError:
                    break
        print(" Choose a new lowercase username starting with a letter.")
    while True:
        pw = getpass.getpass(" Password (at least 8 characters, hidden) > ")
        if len(pw) < 8 or any(ch in pw for ch in "\r\n\0"):
            print(" Enter a password with at least 8 characters.")
            continue
        if pw == getpass.getpass(" Confirm password > "):
            return user, pw
        print(" Passwords did not match.")


def erase_phrase(disk):
    return "ERASE " + Path(disk.path).name


def confirm(disk, user):
    heading("04   Review your installation")
    print(f" Target     {disk.path}   {disk.model}   {disk.size / 1e9:.1f} GB")
    print(f" Serial     {disk.serial}\n Existing   {disk.summary}")
    print(f" Account    {user} on llm-x570")
    print(" Layout     768 MiB EFI partition, remaining space for Ubuntu and Qwen")
    print("\n\033[1;31m ALL partitions and files on this SSD will be erased.\033[0m")
    print(" Other disks will stay untouched. Any other answer cancels.")
    return input(f" Type {erase_phrase(disk)} to continue > ") == erase_phrase(disk)


@contextmanager
def mounted(device, directory, *options):
    directory.mkdir(parents=True, exist_ok=True)
    command("mount", *options, device, directory)
    try:
        yield
    finally:
        command("umount", directory)


def partition(disk):
    disk.check()
    command("sgdisk", "--zap-all", disk.path)
    command("sgdisk", "--clear", "--new=1:0:+768M", "--typecode=1:ef00",
            "--change-name=1:Linux EFI", "--new=2:0:0", "--typecode=2:8300",
            "--change-name=2:Ubuntu Qwen", disk.path)
    command("partprobe", disk.path)
    command("udevadm", "settle", "--timeout=30")
    for number in (1, 2):
        dev = Path(disk.part(number))
        entry = (Path("/sys/class/block") / dev.name).resolve(strict=True)
        parent = (Path("/sys/class/block") / Path(disk.path).name).resolve(strict=True)
        if (not dev.is_block_device() or entry.parent != parent or
                int((entry / "partition").read_text()) != number or
                disks._devno(str(dev)) != (entry / "dev").read_text().strip()):
            raise RuntimeError(f"Cannot verify partition {dev}")
    command("mkfs.fat", "-F", "32", "-n", "LLMEFI", disk.part(1))
    command("mkfs.ext4", "-q", "-F", "-m", "1", "-L", "LLMROOT", disk.part(2))


def uuid(dev):
    value = command("blkid", "-p", "-s", "UUID", "-o", "value", dev, capture=True).strip()
    if not re.fullmatch("[a-fA-F0-9-]{9,36}", value):
        raise RuntimeError(f"Invalid filesystem UUID for {dev}")
    return value


def inside(*args, **kwargs):
    return command("chroot", TARGET, *args, **kwargs)


def configure(disk, user, pw):
    fstab = (f"UUID={uuid(disk.part(2))} / ext4 defaults,noatime 0 1\n"
             f"UUID={uuid(disk.part(1))} /boot/efi vfat umask=0077 0 1\n"
             "/swapfile none swap sw 0 0\n")
    (TARGET / "etc/fstab").write_text(fstab)
    swap = TARGET / "swapfile"
    with swap.open("xb") as fp:
        os.fchmod(fp.fileno(), 0o600)
        os.posix_fallocate(fp.fileno(), 0, 4 << 30)
    command("mkswap", swap)
    inside("useradd", "-m", "-s", "/bin/bash", "-G",
           "sudo,adm,video,render,plugdev,netdev", user)
    inside("chpasswd", data=f"{user}:{pw}\n")
    with (TARGET / f"home/{user}/.profile").open("a") as f:
        f.write("""
# Start the local assistant after an interactive login on the physical console.
if [ "$(tty 2>/dev/null)" = /dev/tty1 ] && [ -x /usr/local/bin/qwen ]; then
    /usr/local/bin/qwen
fi
""")
    # Use the standard removable EFI path so the SSD is self-contained.
    # Do not modify the USB, other operating systems or NVRAM boot order.
    inside("grub-install", "--target=x86_64-efi", "--efi-directory=/boot/efi",
           "--no-nvram", "--removable", "--no-uefi-secure-boot", "--recheck")
    inside("update-grub")
    for name in ("boot/efi/EFI/BOOT/BOOTX64.EFI", "boot/grub/grub.cfg",
                 "usr/local/bin/qwen", "opt/llm-asm/engine/launch.py"):
        if (TARGET / name).stat().st_size == 0:
            raise RuntimeError(f"Empty installation file {name}")
    if uuid(disk.part(2)) not in (TARGET / "boot/grub/grub.cfg").read_text():
        raise RuntimeError("GRUB does not reference the new SSD root UUID.")
    if (TARGET / model.DEST).stat().st_size != model.SIZE:
        raise RuntimeError("Incomplete GGUF on SSD")


def install(disk, user, pw):
    heading("05   Partitioning the selected SSD")
    command("udevadm", "settle", "--timeout=30")
    partition(disk)
    with mounted(disk.part(2), TARGET):
        heading("06   Installing Ubuntu, drivers and console tools")
        command("unsquashfs", "-f", "-no-progress", "-d", TARGET, IMAGE)
        # The live installer is only for the USB. It must not run from the SSD.
        for unit in ("llm-install.service", "llm-install.target"):
            (TARGET / "etc/systemd/system" / unit).unlink()
        shutil.rmtree(TARGET / "usr/local/lib/llm-installer")
        if shutil.disk_usage(TARGET).free < model.SIZE + (8 << 30):
            raise RuntimeError("Insufficient space for model, swap and system updates.")
        model.transfer(MEDIA, TARGET)
        heading("07   Creating your login and the SSD bootloader")
        with mounted(disk.part(1), TARGET / "boot/efi", "-o", "umask=0077"), \
             mounted("/dev", TARGET / "dev", "--bind"), \
             mounted("proc", TARGET / "proc", "-t", "proc"), \
             mounted("/sys", TARGET / "sys", "--bind"), \
             mounted("/run/udev", TARGET / "run/udev", "--bind"):
            configure(disk, user, pw)
        os.sync()
    heading("Installation complete")
    print(f" Ubuntu and Qwen are installed on {disk.path}. Log in as {user}.")
    print(" After shutdown, remove this USB and start the SSD's UEFI entry.")
    print(" Qwen starts after login. Use /shell for Bash or /quit to stay in Bash.")
    print(" Use llm-status to check the GPU, network and model server.")


def run():
    if (os.geteuid() or "boot=llmssd" not in Path("/proc/cmdline").read_text().split()
            or not Path("/sys/firmware/efi").is_dir() or not os.isatty(0)
            or not IMAGE.is_file() or not os.path.ismount(MEDIA)):
        raise RuntimeError("Start this installer from its UEFI USB console.")
    heading("llm.asm    /    Ubuntu 24.04 LTS    /    Offline SSD installer")
    print(" Qwen3.5 35B Q8_0    |    RTX PRO 5000 compute    |    RTX 3080 display")
    print(" Use a dedicated SSD. Nothing is erased until you confirm the disk.")
    print(" The console uses a US keyboard layout. Keep the USB connected until shutdown.")
    while True:
        disk = target_disk()
        if disk is None:
            return
        user, pw = account()
        heading("03   Verifying all model files before any disk changes")
        model.transfer(MEDIA)
        if confirm(disk, user):
            install(disk, user, pw)
            return
        print(" Cancelled. The SSD has not been modified.")
        del pw


if __name__ == "__main__":
    try:
        run()
    except (Exception, KeyboardInterrupt) as error:
        print(f"\n Installation stopped. {type(error).__name__} {error}")
        print(" If formatting had already started, the selected SSD is incomplete.")
    try:
        input("\n Press Enter to power off > ")
    except (EOFError, KeyboardInterrupt):
        pass
    command("systemctl", "--no-block", "poweroff")
