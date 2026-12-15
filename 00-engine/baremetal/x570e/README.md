# X570-E UEFI desktop

Select the USB's UEFI entry on the ROG Strix X570-E Gaming. The launcher starts **RTX PRO 5000 Blackwell 48 GB** offline chat automatically. There is no numbered menu, mode prompt or model fallback. The target needs a Ryzen 7 3700X, 32 GB DDR4, a keyboard and firmware that permits the unsigned EFI programs. No installed OS, network connection or CUDA installation is required.

![Offline desktop running the stopwatch in the Apps panel](workspace.png)

*Earlier desktop build running the stopwatch with a simulated keyboard, clock and display. The current header reads LOCAL because wired networking is optional.*

## First boot

1. For a newly built image, verify its checksum and write the raw disk image to a spare USB drive of at least 32 GB. Imaging erases the selected drive. An already prepared drive can boot as it is.
2. For the dual-card setup, attach the monitor to the RTX 3080. Select the USB through the board's one-time UEFI boot picker. Firmware determines where preboot text appears. The desktop prefers a usable active UEFI Graphics Output Protocol (GOP) framebuffer on the 3080. It can also use another active framebuffer. Without a supported framebuffer, only text chat and file commands are available.
3. Watch for `Selected offline chat.`, the 3080 check and `USB part 1/42` through `42/42`. Allow several minutes for the 22 GB read, checksum verification, GPU initialization and self-tests. The screen can pause during GPU initialization. Keep the boot drive connected.
4. At the desktop, check **F1** for the active model, device role and effort. Ask a short question. Try **F2**, `/read notes.txt` with an existing text file and then “Summarize the attached file.” Try `/demo` to run the stopwatch.

This is experimental bare-metal software. The 35B model passed its checksum and self-test on the physical PRO 5000. The RTX 3080 supplied the desktop display. The new action interface and Ethernet client have been tested with simulated firmware and devices. A physical test of those features is still needed. A hardware or firmware failure can cause a stall or reset.

## What's implemented

| Area | Behavior and remaining checks |
| --- | --- |
| Startup | `BOOTX64.EFI` starts `PRO5000.EFI` once. It never asks for a GPU or starts the wired API. The independent RTX 3080 image, small model and read-only probe remain on the drive. The direct launcher never selects them. |
| Model | The default PRO build pins [Qwen3.5-35B-A3B Q4_K_M](https://huggingface.co/unsloth/Qwen3.5-35B-A3B-GGUF/tree/bc014a17be43adabd7066b7a86075ff935c6a4e2). It needs one contiguous 22,016,023,168-byte host allocation before upload. Fragmentation can prevent this even on a 32 GB system. Allocation, read and hash errors stop startup and are reported. |
| Reasoning | 16,384-token context. High effort allows up to 2,048 reasoning tokens, low up to 256, off skips reasoning. Answers have a separate cap of 2,048 tokens and 16,384 displayed bytes. Only the answer streams to the conversation. |
| Desktop | Keyboard-driven chat with scrollback, GPU stats, USB preview, help and one Tiny C app panel. Requires an active RGBx or BGRx framebuffer at 800×600 or larger. This is a subset of the upstream desktop. |
| USB access | Read-only previews on the boot volume, up to nine additional USB filesystems and ten other filesystems identified by firmware. Create new plain text documents on the boot USB only. No raw disk access, native shell or drivers for devices unseen by UEFI. |
| Dual GPU | The model receives the 3080 detection and display status. The PRO handles inference. Concurrent compute and VRAM pooling are unsupported. The separate SM86 engine takes over after ExitBootServices, while the PRO engine depends on live UEFI services. Sharing work would need an Ampere driver and a scheduler compatible with the PRO runtime. |

## Using Qwen to operate the desktop

Ask in normal English. For example, try “List attached USB hardware with vendor and product IDs”, “Read 1:/notes.txt and summarize it”, “Switch to low reasoning effort”, “Launch the stopwatch” or “Create a text note called PLAN.TXT with three steps to organize my files”.

The system prompt includes the local CPU, GPU roles, framebuffer, VRAM and effort. For a supported action, Qwen emits one `LOCAL` request. The desktop checks the completed reply, executes a recognized request and shows the actual result after `Local>`. Qwen then receives the result to answer the question. Only the original question and final answer go into conversation history. One action is allowed per turn. A model reply alone does not prove that a task ran. Use the keyboard equivalents below if the model misunderstands or only explains the steps.

**Access is on by default.** Qwen can inspect hardware, list files, read short text previews and operate the desktop without another keypress. `/access ask` prompts for model-initiated file reads. `/access off` disables model actions and drops the current attachment. Use `/new` to clear prior answers too. A model-initiated save or outbound HTTP request always shows the target and waits up to 60 seconds for **Y**. Use **N** or **Esc** to cancel. Review the actual target before approving. A URL can contain information from a conversation. Never approve an unfamiliar address or one containing personal or confidential information.

The action interface cannot reflash firmware, control arbitrary PCI registers, execute native programs, replace boot files or format drives. Tiny C code runs within limited drawing and input APIs. Untrusted text may still influence the model. Disconnect sensitive drives that should never be read.

## Wired Ethernet to a router

Connect a cable to the motherboard's Intel I211 or Realtek RTL8125 port and a router providing IPv4 DHCP. The firmware needs to expose a compatible Simple Network Protocol (SNP) adapter. If none appears, check the firmware's network stack and onboard LAN settings. Continue booting from USB. No PXE server is required.

1. Type `/net` or ask “Check your wired network connection.” Look for an IPv4 address, gateway and DNS server. A DHCP lease proves local connectivity only.
2. Try `/fetch http://example.com/` or ask “Fetch http://example.com/ and summarize its text.” A successful response shows `HTTP 200` with the host name and a short, unverified text excerpt. A site can require HTTPS or redirect, which this client rejects.
3. Type `/disconnect` to stop the network. Use `/net` again to renew a stale lease. No network is started on boot and the desktop does not listen for incoming HTTP connections.

The client supports **plain HTTP only** to a public IPv4 address on port 80. It uses the DHCP-provided DNS resolver for host names. A URL can contain a simple path and at most 400 ASCII characters. No HTTPS, automatic redirects, credentials, queries, compressed or chunked transfers, browser scripting, search engine or Wi-Fi. Text, HTML and JSON are treated as untrusted data. HTTP is unencrypted and unauthenticated. Do not use it for private data, software updates or accounts.

## Keyboard and chat

| Key or command | Action |
| --- | --- |
| **F1** or `/gpu` | Show GPU, VRAM allocation, effort, recent token counts and speed. |
| **F2** or `/usb` | Refresh filesystem slots and list the boot root. Slot 0 is the boot USB. |
| `/system`, `/devices`, `/peripherals` | Inspect CPU and GPU state, PCI controllers and firmware-visible USB interfaces. One USB device can expose several interfaces. |
| `/access on`, `/access ask`, `/access off` | Allow model actions, ask before opening a file, or disable model actions. |
| `/net`, `/fetch http://example.com/`, `/disconnect` | Obtain a wired lease, attach an HTTP text excerpt, or shut down the adapter. |
| `/ls D0:/` | List the first firmware-visible non-USB filesystem. D0 through D9 are UEFI slots, unrelated to Windows drive letters. |
| `/save NOTES.TXT` | Save the last displayed answer to a new text file on the boot USB. Choose 1–8 letters, digits, hyphens or underscores followed by .TXT. |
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

Chat accepts up to 1,024 printable ASCII characters per prompt. Non-ASCII output is replaced with question marks. Up to eight previous turns fit in the history, subject to an 11,264-byte combined input budget. Manual previews persist until replaced or detached. Mentioning the word “USB” without an attachment includes a one-turn volume list and boot root. Manual web previews and file reads are capped at 2,048 bytes. Save accepts up to 16,384 ASCII bytes. A name that already exists is refused. As UEFI has no exclusive creation mode, this assumes the firmware session is the only writer. A failed write can leave a partial file.

For an app, ask “Build and start a Tiny C app that draws a counter and increments it on each key.” If Qwen returns only code in a C block, type `/run` to try it. The interpreter limits execution and clips drawing to the app pane. Apps do not have filesystem, firmware or network APIs.

After 30 minutes idle or a manual exit the loader unloads GSP, displays diagnostic pages and can reset the system. Use the firmware's prompts to advance. A USB that stays first in the boot order can launch again.

## Troubleshooting with PRO5000.LOG

The launcher appends the historical `[2] Starting PRO5000.EFI` marker for compatibility. Start at the last marker. Look for these milestones in order.

- The PCI and VRAM checks must find the [48 GB PRO 5000](https://www.nvidia.com/en-us/products/workstations/professional-desktop-gpus/rtx-pro-5000/) with device `10de:2bb3`, subsystem device `204d`. The loader checks GB202, usable VRAM and BAR1 coverage. It expects memory decoding enabled, bus mastering off at entry and a cold GPU. A 64 GiB aperture is separate from physical VRAM.
- `RTX 3080 PCI ID` checks for `220610DE`, `221610DE` or `220A10DE` across the display handles. Zero means no recognized 3080. A nonzero ID with `matched display 0` means UEFI did not expose a usable display associated with that card. Check which monitor shows UEFI setup. The post-init desktop also reports its final choice.
- A contiguous RAM error occurs before GPU startup. Otherwise the loader reads 42 pieces and checks their combined SHA-256. The last complete part helps locate a USB interruption. Wait for activity to stop and power off before removing the drive.
- `event 0036 len 00000020 result 00000000` can be a valid 32-byte page-directory acknowledgement. Look next for `alloc class A06C`, `M2 ok`, M5 status and `Desktop active`. An M5 failure or a missing framebuffer message identifies a later stage.

The logger only appends to the existing file on the boot volume. It flushes complete lines and full 4 KiB buffers and stops at 64 MiB or on an I/O failure. A hard reset can lose the last messages. A missing log disables logging. Create an empty `PRO5000.LOG` at the root to enable it again. Device addresses and firmware versions may appear. The desktop adds network success or failure stages and a session summary of replies, tool results, declined requests and interruptions. Typed messages, generated answers, app code, file paths, URLs and preview text are excluded.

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
python3 tests/test_x570e_io.py
python3 tests/test_x570e_client.py
python3 tests/test_x570e_boot.py --direct --keys 22 --missing-log --low-ram --simulate-pro
python3 tests/bmb_sim_suite.py --fw 610 --synth --jobs 2 \
  --only s9-x570e s9-x570e-error s9-x570e-short s8-fault-26 x570e-vram x570e-bar s9
```

QEMU boots a disposable image with no keyboard input, checks repeated logging and tests a missing log. A 4 GiB VM checks the production allocation failure. For simulated GPU startup, the test splits the pinned 0.8B GGUF into two parts on the private copy and builds a test-only manifest. It exercises the real split-file loader, a simulated GSP error and M2 startup. A separate disposable test exercises save, overwrite refusal and file reads. The Ethernet test uses a private virtual network for DHCP, DNS, TCP and HTTP, including missing adapter, missing gateway and DHCP timeout cases. These tests do not exercise live Internet access or physical GPU inference.
