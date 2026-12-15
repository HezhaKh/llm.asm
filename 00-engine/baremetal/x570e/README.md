# X570-E offline UEFI desktop

Select the USB's UEFI entry on the ROG Strix X570-E Gaming. The launcher starts **RTX PRO 5000 Blackwell 48 GB** offline chat automatically. There is no numbered menu, mode prompt or model fallback. The target needs a Ryzen 7 3700X, 32 GB DDR4, a keyboard and firmware that permits the unsigned EFI programs. No installed OS, network connection or CUDA installation is required.

![Offline desktop running the stopwatch in the Apps panel](workspace.png)

*Test capture of the actual desktop and Tiny C renderer with simulated keyboard, clock, GPU and display information. No physical GPU inference was involved in this capture.*

## First boot

1. For a newly built image, verify its checksum and write the raw disk image to a spare USB drive of at least 32 GB. Imaging erases the selected drive. An already prepared drive can boot as it is.
2. For the dual-card setup, attach the monitor to the RTX 3080. Select the USB through the board's one-time UEFI boot picker. Firmware determines where preboot text appears. The desktop prefers a usable active UEFI Graphics Output Protocol (GOP) framebuffer on the 3080. It can also use another active framebuffer. Without a supported framebuffer, only text chat and file commands are available.
3. Watch for `Selected offline chat.`, the 3080 check and `USB part 1/42` through `42/42`. At 35–85 MB/s the 22 GB model takes **about 4–11 minutes to read**, plus checksum verification, GPU initialization and self-tests. The screen can pause during GPU initialization. Keep the boot drive connected.
4. At the desktop, check **F1** for the active model, device role and effort. Ask a short question. Try **F2**, `/read notes.txt` with an existing text file and then “Summarize the attached file.” Try `/demo` to run the stopwatch.

This is experimental bare-metal software. The earlier small-model build reached M5 on physical PRO hardware. The new 35B build still needs a physical boot to confirm the memory layout, throughput, display path and answer quality. A hardware or firmware failure can cause a stall or reset.

## What's implemented

| Area | Behavior and remaining checks |
| --- | --- |
| Startup | `BOOTX64.EFI` starts `PRO5000.EFI` once. It never asks for a GPU or starts the wired API. The independent RTX 3080 image, small model and read-only probe remain on the drive. The direct launcher never selects them. |
| Model | The default PRO build pins [Qwen3.5-35B-A3B Q4_K_M](https://huggingface.co/unsloth/Qwen3.5-35B-A3B-GGUF/tree/bc014a17be43adabd7066b7a86075ff935c6a4e2). It needs one contiguous 22,016,023,168-byte host allocation before upload. Fragmentation can prevent this even on a 32 GB system. Allocation, read and hash errors stop startup and are reported. |
| Reasoning | 16,384-token context. High effort allows up to 2,048 reasoning tokens, low up to 256, off skips reasoning. Answers have a separate cap of 2,048 tokens and 16,384 displayed bytes. Only the answer streams to the conversation. |
| Desktop | Keyboard-driven chat with scrollback, GPU stats, USB preview, help and one Tiny C app panel. Requires an active RGBx or BGRx framebuffer at 800×600 or larger. This is a subset of the upstream desktop. |
| USB access | Read-only directory and short text previews from the boot filesystem and up to nine other USB filesystems identified by UEFI. No shell, automatic file edits, arbitrary internal disk access or filesystem driver for devices unseen by UEFI. |
| Dual GPU | The model receives the 3080 detection and display status. The PRO handles inference. Concurrent compute and VRAM pooling are unsupported. The separate SM86 engine takes over after ExitBootServices, while the PRO engine depends on live UEFI services. Sharing work would need an Ampere driver and a scheduler compatible with the PRO runtime. |

## Keyboard and chat

| Key or command | Action |
| --- | --- |
| **F1** or `/gpu` | Show GPU, VRAM allocation, effort, recent token counts and speed. |
| **F2** or `/usb` | Refresh available USB volumes and list the boot root. Slot 0 is the boot volume. |
| `/ls BMB`, `/ls 1:/` | Attach a directory listing. Refresh with F2 after connecting another drive. |
| `/read notes.txt`, `/read 1:/work/log.txt` | Attach a printable text preview, up to 2,048 bytes. Use root-relative ASCII paths. |
| `/detach` | Drop the current attachment. Earlier answers remain in chat. |
| `/new` or `/clear` | Clear visible chat, remembered turns and attachment. |
| `/effort high`, `/effort low`, `/effort off` | Set the reasoning budget for subsequent questions. |
| **F3** or `/help` | Show command help. |
| `/demo` | Start a stopwatch. Space pauses it, L marks a lap and R resets it. |
| `/run` | Compile and start the last answer as Tiny C. Review the code first. |
| **F4**, `/stop` | Switch input between the app and chat. Type `/stop` in chat to end the app. |
| **PgUp**, **PgDn** | Scroll chat history. |
| **Esc**, `/exit` | Esc during generation stops a reply at a callback. At the prompt, Esc or /exit ends the session. |

Chat accepts up to 1,024 printable ASCII characters per prompt. Non-ASCII output is replaced with question marks. Up to eight previous turns fit in the history, subject to an 11,264-byte combined input budget. Attachments are supplied with the current question until replaced or detached. Mentioning the word “USB” without an attachment automatically attaches the volume list and boot root. Only an explicit read opens file contents. Treat attached text and suggestions from the model as untrusted.

For an app, ask “Write a Tiny C app that draws a counter and increments it on each key. Give one fenced C block with void on_draw() and void on_key(int k).” Type `/run` to try it. The interpreter limits execution and clips drawing to the app pane. Apps do not have filesystem, firmware or network APIs.

After 30 minutes idle or a manual exit the loader unloads GSP, displays diagnostic pages and can reset the system. Use the firmware's prompts to advance. A USB that stays first in the boot order can launch again.

## Troubleshooting with PRO5000.LOG

The launcher appends the historical `[2] Starting PRO5000.EFI` marker for compatibility. Start at the last marker. Look for these milestones in order.

- The PCI and VRAM checks must find the [48 GB PRO 5000](https://www.nvidia.com/en-us/products/workstations/professional-desktop-gpus/rtx-pro-5000/) with device `10de:2bb3`, subsystem device `204d`. The loader checks GB202, usable VRAM and BAR1 coverage. It expects memory decoding enabled, bus mastering off at entry and a cold GPU. A 64 GiB aperture is separate from physical VRAM.
- `RTX 3080 PCI ID` checks for `220610DE`, `221610DE` or `220A10DE` across the display handles. Zero means no recognized 3080. A nonzero ID with `matched display 0` means UEFI did not expose a usable display associated with that card. Check which monitor shows UEFI setup. The post-init desktop also reports its final choice.
- A contiguous RAM error occurs before GPU startup. Otherwise the loader reads 42 pieces and checks their combined SHA-256. The last complete part helps locate a USB interruption. Wait for activity to stop and power off before removing the drive.
- `event 0036 len 00000020 result 00000000` can be a valid 32-byte page-directory acknowledgement. Look next for `alloc class A06C`, `M2 ok`, M5 status and `Desktop active`. An M5 failure or a missing framebuffer message identifies a later stage.

The logger only appends to the existing file on the boot volume. It flushes complete lines and full 4 KiB buffers and stops at 64 MiB or on an I/O failure. A hard reset can lose the last messages. A missing log disables logging. Create an empty `PRO5000.LOG` at the root to enable it again. Device addresses and firmware versions may appear. Typed messages, generated answers, app code and file previews are excluded.

## Build on a separate x86-64 Linux machine

Use Python 3.10 or later and a filesystem that supports large files. Allow 55 GB free for downloads, build files and the image. A complete QEMU test also needs room for a temporary copy of the image. Place TMPDIR on a filesystem with sufficient space.

```bash
sudo apt-get install git make bash nasm binutils python3 gawk mtools gdisk curl zstd coreutils tar
git clone https://github.com/HezhaKh/llm.asm.git
cd llm.asm/00-engine/baremetal
TMPDIR="$PWD" bash x570e/fetch.sh
make test-x570e
make x570e-usb
(cd build/x570e && sha256sum -c llm-asm-x570e.img.sha256)
```

[fetch.sh](fetch.sh) checks pinned downloads for both models, four NVIDIA source files and the 610.43.02 driver archive. It extracts GSP without executing the installer. Review the terms for both models and [NVIDIA code](https://github.com/NVIDIA/open-gpu-kernel-modules/tree/610.43.02) before redistributing images.

The builder creates a GPT image with a FAT32 EFI partition in `build/x570e/llm-asm-x570e.img`. It never writes to physical media. Timestamps and GUIDs can make checksums differ between builds. The PRO GGUF SHA-256 is `3b46d1066bc91cc2d613e3bc22ce691dd77e6f0d33c9060690d24ce6de494375`. The loader verifies the whole model across `BMB/M00.GGU` to `BMB/M41.GGU`. The separate 3080 uses the [0.8B Q8_0 file](https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/tree/6ab461498e2023f6e3c1baea90a8f0fe38ab64d0) at `QWEN.GGU`.

To change the PRO model, rebuild with `make x570e-usb PRO_GGUF=/path/to/model.gguf`. The media builder accepts complete Qwen3.5 or Qwen3.5 MoE GGUF v3 files up to 21 GiB. File format and size checks alone do not ensure that a tensor layout, quantization or tokenizer is supported.

## Verification

`make test-x570e` runs native tests for GPU and display selection, rendering, USB access, apps, model manifests, chat history, reasoning and cancellation. Building the image audits the EFI binaries. For QEMU, set `OVMF_CODE` and `OVMF_VARS` if your matching firmware files use different names.

```bash
sudo apt-get install qemu-system-x86 ovmf dosfstools xorriso
python3 tests/test_x570e_boot.py --direct --keys 22 --missing-log --low-ram --simulate-pro
python3 tests/bmb_sim_suite.py --fw 610 --synth --jobs 2 \
  --only s9-x570e s9-x570e-error s9-x570e-short s8-fault-26 x570e-vram x570e-bar s9
```

QEMU boots a disposable image with no keyboard input, checks repeated logging and tests a missing log. A 4 GiB VM checks the production allocation failure. For simulated GPU startup, the test splits the pinned 0.8B GGUF into two parts on the private copy and builds a test-only manifest. It exercises the real split-file loader, a simulated GSP error and M2 startup. These tests cannot validate 35B inference or two physical GPUs.
