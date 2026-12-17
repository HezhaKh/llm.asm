# Ubuntu SSD installer for the X570-E

Already running Ubuntu on your SSD? [Add the RoadWarrior model manager,
CUDA Qwen3.6, thinking controls and coding agent](roadwarrior/README.md).
The update keeps your installed Qwen3.5 model and partitions.

Boot the prepared LLMASM stick once to install a local Linux console on a
dedicated SSD. It uses [Ubuntu Base 24.04 LTS](https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/)
and Ubuntu's kernel, precompiled NVIDIA 580 open modules, firmware and
NetworkManager packages. The offline installer and console are specific to
this fork. A network connection is optional during setup.

The target is the ASUS ROG Strix X570-E Gaming with a Ryzen 7 3700X, 32 GiB
RAM, an RTX 3080 for the monitor and one RTX PRO 5000 Blackwell 48 GB for the
[Linux SM120 assembly engine](engine/README.md). The NVIDIA
[driver's supported devices](https://download.nvidia.com/XFree86/Linux-x86_64/580.196.07/README/supportedchips.html)
include both GPUs. The profile reserves the PRO for inference and keeps the
3080 available for the firmware console. It does not pool their VRAM.

## Install

1. Connect the monitor to the 3080. Use the Ryzen PC's boot menu to select
   the USB in UEFI mode. The USB and SSD bootloaders are unsigned and require
   Secure Boot off. The text console uses a US keyboard layout.
2. Check the **model, capacity, serial and existing partitions**. Enter the
   number of a dedicated internal NVMe or SATA SSD of at least 60 GB. There is
   no default. USB drives, hard disks and devices already in use are excluded.
   An unmounted disk with another OS can still be listed. Press `R` to rescan
   or `Q` to quit. If unsure, disconnect other disks before starting.
3. Choose a local administrator name (default `owner`) and enter a hidden
   password twice. Let the installer check every part of the 36.9 GB model.
4. **Typing the exact displayed erase phrase destroys all partitions and
   files on the selected SSD.** A different response cancels. The installer
   checks disk identity again immediately before partitioning. Keep USB
   and SSD connected and powered until shutdown.
5. After the success message, press Enter to shut down. Remove the USB, boot
   the SSD's UEFI entry, and log in. If necessary choose the SSD as the first
   UEFI disk in the motherboard boot menu. The installer leaves the firmware
   boot order alone and uses the SSD's own `EFI/BOOT/BOOTX64.EFI`.

The SSD has a 768 MiB EFI partition, ext4 root and a 4 GiB swap file. The
installation is unencrypted. The model is copied and checked as it streams
onto the SSD. The installed OS has no dependency on the USB. The boot USB
stays read-only throughout installation.

## Use the console

Qwen opens after a local login on tty1. The server starts separately as
`llm-asm`. Large model uploads take time. Console commands work during loading.

| In Qwen | What it does |
| --- | --- |
| `/devices` | Inspect GPUs, USB devices, disks, mounts, PCI and networking |
| `/net` | Inspect addresses and routes |
| `/status` | Check GPU activity and the local HTTP listener |
| `/shell` | Open Bash. Use `exit` to return to chat |
| `/quit` | Return to your login shell. Run `qwen` to reopen chat |
| `/tools off` | Disable model actions and clear the current conversation |
| `/clear` or `/help` | Clear the chat or show help |

Try *List the USB drives, then show the files on my flash drive.* The client
gives the model Linux device discovery, file operations, public HTTPS and
commands. Review each tool request before typing `yes`. Commands run with
your user permissions and can change files or send data over the network.
Use the shell and `sudo` yourself for administrative changes. Never give a
password to the model. You can switch to another text console with Ctrl+Alt+F2.

Plug either Ethernet port into the router. NetworkManager uses DHCP. The
kernel includes `igb` and `r8169`, with firmware installed. Use `nmtui` for
connection settings. You can check networking and model startup from Bash.

```sh
llm-status
nmcli device status
getent ahostsv4 example.com
curl -I https://example.com/
journalctl -u llm-asm -b --no-pager
```

Confirm the journal lists the PRO at the expected PCI address and reports
`Qwen3.5-35B-A3B Q8_0 upload and FP16 KV allocation complete`. Then ask
a short question to confirm generation. The service binds to localhost on
port 8080. The model uses up to 262,144 tokens of FP16 context and a limit
of 8,192 generated tokens per reply. The chat template uses direct answers.
Actual limits also depend on the size of the JSON request.

## Build the medium

Use a disposable x86-64 Ubuntu 24.04 Linux build VM with root access, an
ext4 work directory, internet access to Ubuntu, and this repository checked
out with LF line endings. From the repository root run

```sh
sudo apt-get update
sudo apt-get install build-essential nasm curl ca-certificates squashfs-tools \
    grub-efi-amd64-bin grub-common util-linux python3
sudo bash linux-ssd/build/image /var/tmp/llm-build
cd /var/tmp/llm-build/media
sha256sum -c SHA256SUMS
```

The work directory must be new. The builder verifies the pinned Ubuntu Base
archive, installs packages into a separate chroot, builds the native engine
and creates a FAT32-compatible file tree. Package updates may change the
kernel and driver patch releases. The build consumes several GiB, plus space
for the model. Source control contains no OS image, model, login or password.

Use the existing X570-E Q8 USB or a FAT32 UEFI stick with the same 69
model parts. See the [model reference](../00-engine/baremetal/x570e/README.md).
To prepare a new set of parts from the exact GGUF, run this in an empty
staging directory with the model present.

```sh
model=Qwen3.5-35B-A3B-Q8_0.gguf
echo "3808866c016ab02b4adb26b873f7008a2cdd2c0704a39704050119ab0631db46  $model" | sha256sum -c - &&
mkdir BMB &&
split -b 536870912 -d -a 2 --additional-suffix=.GGU "$model" BMB/Q
```

Copy the `BMB/Q00.GGU` through `BMB/Q68.GGU` parts if needed. Copy the
`LINUX` directory to the USB root and verify it. Replace the USB's
`EFI/BOOT/BOOTX64.EFI` with the new one last. Verify against `SHA256SUMS`
from the USB root. The loader starts the installer directly.

## Tests

From the repository root, use the following checks on Linux. The first
three run without root or access to real disks. See the [engine tests](engine/README.md)
for native HTTP, simulated GPU selection and the full model metadata test.

```sh
python3 -IB linux-ssd/tests/test_disks.py
python3 -IB linux-ssd/tests/test_installer.py
python3 -B linux-ssd/chat/test_qwen.py
```

QEMU with OVMF can exercise the UEFI boot and SSD flow. Use only disposable
image files. The build-only `--serial` option on `boot/build.sh` routes the
installer to ttyS0 for a test harness. The normal installer uses the monitor.
A CPU-only VM cannot verify either NVIDIA card or run the model.
