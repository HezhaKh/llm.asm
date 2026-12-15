# ROG Strix X570-E Gaming UEFI image

One USB drive boots either GPU on a Ryzen 7 3700X with 32 GB DDR4. The included build recipe uses a single [Qwen3.5-0.8B Q8_0 GGUF](https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/tree/6ab461498e2023f6e3c1baea90a8f0fe38ab64d0) for both entries. The target reads the model locally. It needs no installed OS, CUDA toolkit or network connection for local chat.

**Experimental.** QEMU and binary audits cover the boot menu, media loading and simulated device behavior. The physical board, USB controllers, firmware, GPU startup and generated text still require a hardware test. Either GPU path can hang or reset the machine. Save your work before booting. The two cards run separate engines, one per boot. VRAM is never pooled.

## First boot

1. Verify the image checksum. Write the raw `.img` as a disk image to a **spare USB drive of at least 2 GB**. Imaging erases the selected drive. Check the drive name and size first. Copying the file into an existing filesystem will not boot it.
2. Connect a keyboard directly to the board and use the monitor that shows UEFI setup. Use the one-time firmware boot menu to select the UEFI entry for the USB. The EFI programs are unsigned, so the firmware must permit them. The image does not change boot order or install anything on an internal drive.
3. Press **3** first. Photograph the output if troubleshooting. This read-only program lists PCI displays, subsystem IDs, PCI command and BAR ranges. It also reads Blackwell status registers on device `2bb3`. Press a key to return to the menu.
4. Press **1** for the RTX 3080 desktop or **2**, then **Enter**, for the RTX PRO 5000 console. Try asking `Name the capital of France.` The PRO path verifies the model, initializes the GPU and runs the M5 self-test and benchmark before showing `You>`. The display may pause during GSP initialization. Switching GPUs requires another boot.

| Key | GPU and PCI device | What to expect |
| --- | --- | --- |
| **1** | RTX 3080 10/12 GB, `10de:2206`, `2216` or `220a` | Ampere SM86 framebuffer desktop, USB keyboard, local chat and the upstream app interface. Use `/help` and `/shutdown`. |
| **2** | RTX PRO 5000 Blackwell 48 GB, `10de:2bb3`, subdevice `204d` | GB202 SM120. Enter or **L** selects offline single-turn chat. **N** selects the wired HTTP service. Choose within 60 seconds. |
| **3** | All display adapters | PCI inventory. No disk or GPU writes by the probe. |
| **Esc** | Boot menu | Exit to the firmware boot manager. |

The PRO console accepts up to 512 printable ASCII characters per prompt and returns up to 256 tokens or 4096 displayed bytes. Non-ASCII output is replaced with `?`. Each prompt starts fresh. **Esc** or 30 minutes idle ends local chat. Network serving ends after 30 minutes or on **Q** or **Esc**. The Blackwell loader unloads GSP, shows diagnostic pages and cold-resets the system. Follow the prompts to advance pages. If left unattended the exit sequence can take several minutes.

### Option 2 diagnostics

Press **2** and, if the local chat prompt appears, press **Enter** or **L** within 60 seconds. Leave the USB connected until the machine shuts down or returns to the menu. If the machine stops responding, wait for any USB activity to finish and power it off before removing the drive.

Each press of **2** appends a new section to `PRO5000.LOG` at the root of the boot volume. The menu records the launch before loading the child and includes the EFI status if launch fails. The PRO loader records detected NVIDIA PCI IDs, startup checks, the mode selection, model verification, GPU firmware messages and shutdown diagnostics. It also records messages while the screen is silent. Open the file on another computer and start at the last `[2] Starting PRO5000.EFI`. No Ethernet connection is needed.

Options **1** and **3** leave this file alone. Local prompts, generated replies and the network bearer token are excluded. The log can include device addresses, firmware versions and local network addresses. Review it before sharing publicly.

The logger appends only to the existing file on the boot volume. It flushes completed lines and full 4 KiB buffers and stops at 64 MiB or on an I/O failure. A hard reset, stalled firmware or a disconnected USB can lose the last messages. If logging is unavailable the engine can still run. Removing the log file disables logging. Create an empty `PRO5000.LOG` at the same location to enable it again.

On the 48 GB card, a successful page-directory setup can produce `event 0036 len 00000020 result 00000000`. This is a complete 32-byte acknowledgement. Older builds incorrectly stopped at `M2 FAIL at step 10` when the firmware omitted the 48-byte request body from the reply. In the latest log section, look for `alloc class A06C` next and `M2 ok` after the compute and copy tests.

### Firmware checks

- The [NVIDIA PCI table](https://download.nvidia.com/XFree86/Linux-x86_64/580.126.09/README/supportedchips.html) lists the 48 GB and 72 GB PRO 5000 under the same PCI device. The profile skips subdevice `227a` and checks GB202 identity, framebuffer size and BAR1 coverage before proceeding.
- The Blackwell driver expects memory decoding enabled, bus mastering off on entry, a cold GPU and BAR1 of at least 512 MiB. If the loader reports a short BAR, check the board firmware's Above 4G Decoding and Re-Size BAR settings. A 64 GiB PCI aperture is distinct from the card's physical VRAM. If GSP was already running, try a full shutdown before booting again.
- The 3080 entry uses the first GOP framebuffer and scans up to four xHCI controllers. If the keyboard is missing, try another rear USB port without a hub. Firmware display selection and PCI enumeration can differ between BIOS versions.
- Optional PRO networking uses firmware SNP on the [X570-E's wired controllers](https://rog.asus.com/motherboards/rog-strix/rog-strix-x570-e-gaming-model/spec/). By default Intel I211-AT precedes Realtek RTL8125. Selection happens before link detection. Use the Intel port first when both expose SNP. Wi-Fi is unsupported. The firmware must supply a compatible driver. The image does not bundle iPXE. Use **N** only on a trusted LAN. The service uses plaintext HTTP at port 8080 and displays a per-boot bearer token. See the [LAN API guide](../README.md#lan-console-and-api).

## Build on a separate x86-64 Linux host

Use a Linux filesystem and Python 3.10 or newer. The default build requires about 4 GB free. Only the package installation command requires administrator access.

```bash
sudo apt-get install git make bash nasm binutils python3 gawk mtools gdisk curl zstd coreutils tar
git clone https://github.com/HezhaKh/llm.asm.git
cd llm.asm/00-engine/baremetal
bash x570e/fetch.sh
make test-x570e
make x570e-usb
(cd build/x570e && sha256sum -c llm-asm-x570e.img.sha256)
```

The output is `build/x570e/llm-asm-x570e.img`. The builder creates a regular file with GPT and one FAT32 EFI system partition. It never writes to a physical device. The checksum is specific to each build because the partition GUIDs and filesystem timestamps can change.

[fetch.sh](fetch.sh) checks SHA-256 pins for the GGUF, four NVIDIA source files and the NVIDIA 610.43.02 Linux driver archive. It extracts just the GSP binary without executing the installer. Downloads and build products stay under the ignored `build/` directory. Review the [model](https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF) and [NVIDIA source](https://github.com/NVIDIA/open-gpu-kernel-modules/tree/610.43.02) terms before redistributing any generated image.

### Other models

Rebuild to change models. The embedded checksums reject swapped or corrupt files. Stick to trusted, complete Qwen3.5 GGUF v3 files supported by the engine. The size checks are limits for the media and host memory. They cannot guarantee that a given quantization, tokenizer or tensor layout works.

```bash
# Keep the small model on the 3080 and use a separate model on the PRO.
make x570e-usb PRO_GGUF=/path/to/Qwen3.5-35B-A3B-Q4_K_M.gguf

# Prefer Realtek when both wired adapters have firmware SNP drivers.
make x570e-usb RTL_FIRST=1

# Reuse existing firmware and NVIDIA sources without the fetch script.
python3 x570e/build.py --nvidia /path/to/open-gpu-kernel-modules-610.43.02 \
  --firmware /path/to/gsp_ga10x.bin --gguf /path/to/Qwen3.5-0.8B-Q8_0.gguf
```

- The 3080 and shared model must be smaller than 4 GiB. Its FAT file is `QWEN.GGU`. The 3080 checks size, GGUF header and CRC32. The PRO checks a full SHA-256 digest.
- A separate PRO model can be up to 21 GiB. The builder stores it in 512 MiB pieces under `BMB/` and the firmware reads them into one contiguous allocation. Fragmented UEFI memory can prevent that allocation even with 32 GB installed. Use a smaller model if `AllocatePages` fails. Allow enough build space and USB capacity for both models.
- The Qwen4 plus PLE example from upstream is outside this profile. The PRO engine uses an 8192-token context and the 3080 engine chooses a context from its memory budget.

## Verification

`make test-x570e` checks the RTX 3080 PCI table, firmware SNP selection, media manifests, size limits and local chat with a mock streaming engine. Building the image also runs the read-only probe audit and the Blackwell S9 binary audit. To repeat the boot tests, install QEMU x86, OVMF, dosfstools and xorriso. Set `OVMF_CODE` and `OVMF_VARS` to matching firmware files when their names differ from the Ubuntu defaults.

```bash
sudo apt-get install qemu-system-x86 ovmf dosfstools xorriso
python3 tests/test_x570e_boot.py --keys 3221 --missing-log --simulate-pro
python3 tests/bmb_sim_suite.py --fw 610 --synth --jobs 2 \
  --only s9-x570e s9-x570e-error s9-x570e-short s8-fault-26 x570e-vram x570e-bar s9
```

The first test boots each menu item under QEMU's Zen 2 CPU model on a disposable writable image. It checks that only option 2 appends diagnostics, earlier attempts survive reboot, and the loader can run without a log file. Two simulated boots verify the real model file. One injects a GSP failure with the console suppressed and checks the saved log before replay. The other reproduces the PRO 5000 acknowledgement and checks that M2 runs through compute and copy.

The second test checks simulated GPU startup, teardown and rejection of unsupported VRAM or BAR size. It covers both a status-only page-directory reply and a full echo, rejects a partial echo or firmware error, and verifies that an allocation still requires a reply body. Physical GPU inference requires a hardware test.
