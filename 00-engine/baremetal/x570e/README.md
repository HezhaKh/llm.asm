# llm.asm on the X570-E

This UEFI build connects the [upstream desktop at db1c051](https://github.com/alesha-pro/llm.asm/tree/db1c05124aa4dfb250560f8518cd8adb46e703fe/00-engine/baremetal/os) to the GB202 M5 engine. The target is a Ryzen 7 3700X with 32 GB of DDR4, an RTX 3080 driving the monitor, and an RTX PRO 5000 Blackwell 48 GB running Qwen. It boots from USB without an installed operating system.

![Original llm.asm HUD and chat in the scripted OVMF test](workspace.png)

*QEMU capture with scripted model replies, simulated VRAM and synthetic timing. The window manager, tool parser, USB filesystem operations and Tiny C runtime run in the test.*

## First boot

1. Connect the display to the RTX 3080. Check that firmware setup appears there. For the first network test, connect a LAN port on the router to the [Intel I211-AT 1 Gb port](https://rog.asus.com/motherboards/rog-strix/rog-strix-x570-e-gaming-model/spec/). The [ASUS rear panel diagram on page 2-14](https://dlcdnets.asus.com/pub/ASUS/mb/SocketAM4/ROG_STRIX_X570-E_GAMING/E15826_ROG_STRIX_X570-E_GAMING_UM_v2_WEB.pdf#page=50) marks it as **4**. Port **3** is the Realtek RTL8125 2.5 Gb port, which requires a firmware Simple Network Protocol (SNP) driver.
2. Start the USB's UEFI entry. The firmware must permit these unsigned EFI programs. The launcher enters `PRO5000.EFI` directly with no menu or automatic fallback. The 3080 payload remains separate. Chat works with the cable unplugged.
3. Allow several minutes for 69 model parts, GPU initialization and the model self-test. Leave the USB connected. After the first part passes verification, the PRO initializes and the loader transfers the remaining parts. The desktop starts only after the full checksum matches.
4. Use **F1** for the HUD, **F2** for apps, **F3** for the running app, **Tab** to switch focus, **Esc** to return to chat. Try `/stats` and `/help`. Use `/shutdown` for an orderly shutdown before removing the USB.

Two physical X570-E boots verified all 69 Q8 parts, Blackwell inference, the RTX 3080 display and the desktop. On `4fb0102` the Intel network obtained a lease but DNS failed. On `87709f7` four attempts alternated between reported link loss and no DHCP lease, so DNS was never reached. The adapter recovery changes below still need a retest on the board. This is experimental firmware. Use a dedicated drive.

## What to test

| Action | Evidence to look for |
| --- | --- |
| Type `/net` | A live adapter, DHCP address, gateway and up to two DNS servers. A lease alone does not establish Internet access. |
| Type `/net intel` | Select the Intel I211 and request a fresh lease. If already selected, it stays open during the retry. |
| Type `/net realtek` | Select the RTL8125 if firmware supplies an SNP handle. If unavailable, return to `/net intel`. |
| Type `/net auto` | Reinitialize and select an available adapter automatically. This is the default at every boot. |
| Type `/net test` and approve with **Y** | A DNS lookup and plain HTTP GET to `http://example.com/`. A valid text reply produces `Public HTTP: 200 text response.` No public probe runs automatically. |
| Ask “Use devices to show the PCI GPUs and the connected USB interfaces.” | A local `devices` result from the firmware. Check for both GPUs and actual USB IDs. |
| Ask “Use usb_list to list the boot USB root.” | A real directory listing that includes `EFI`, `BMB` and the log. |
| Ask “Use usb_save to create CHECK.TXT containing blue lantern 417.” | Confirm the displayed name. The boot USB receives a new text file. Existing names are refused. |
| Type `/clear`, then ask “Use usb_read to tell me what is in /CHECK.TXT.” | After approval, the answer should contain the saved text in a fresh conversation. |
| Ask “Create a Tiny C clock app and run it.” | The upstream compiler and app pane show the result. Apps and themes live in RAM for this boot. |

The desktop starts with tools enabled. `/tools` toggles them. The original agent controls the theme, C apps, and Web UI. The hardware extension binds five local tools to the same dispatcher. `devices` reports UEFI, memory, display, PCI, USB and network state. `usb_list` and `usb_read` use firmware-visible filesystems. The boot volume is `/`, other USB volumes use `1:/` through `9:/`, and other readable volumes use `D0:/` through `D9:/`. Enumerate first. The read tool returns a text excerpt. `usb_save` can create a new 8.3 text file in the boot root. `http_get` reads bounded public IPv4 HTTP text responses. Reads of file contents, writes and outbound GETs require a fresh local **Y**.

These tools do not provide raw disk writes, arbitrary firmware control, TLS, a general browser, or drivers for every peripheral. Device discovery shows what firmware exposes. The 3080 supplies display and does not share inference. The HUD reports compute submissions and allocated VRAM. Unsupported sensors show N/A.

### LAN sharing

Wired networking starts automatically. If firmware does not expose a suitable adapter, the image can bind its embedded [iPXE Intel EFI driver](build_intel.sh) to the Intel controller. It keeps firmware Boot Services active. The client uses one port at a time. Use `/lan off` before changing ports if the LAN server is running. The embedded Intel driver cannot run the Realtek NIC.

If Ethernet fails, leave the cable connected and try `/net intel` and then `/net test`. An ordinary `/net` or `/net test` retries DHCP on an unconfigured adapter without stopping it. This lets link negotiation finish. DHCP uses a nine-second budget per acquisition, starts by requesting broadcast replies, retries unicast, and can restart once after a rejection from the selected server. A valid DHCP exchange is accepted even if the driver reports a stale link flag. Port changes and fresh leases clear any manual DNS choice.

The client waits for a stable link, preserves an offered subnet mask if the DHCP acknowledgment omits it, and ignores unrelated broadcasts when learning the gateway MAC. It tries a second DHCP resolver after a timeout, send failure or server error. A negative answer such as NXDOMAIN is terminal. DNS supports IPv4 A queries over UDP with responses up to 512 bytes.

If `/net test` reports a DNS failure, use `/net dns <IPv4>` with a trusted DNS server allowed on your network. Run `/net test` again and approve with **Y**. The selected resolver receives the hostnames of subsequent approved web requests. The setting sends no query by itself. Use `/net dns auto` to restore DHCP DNS. A detected disconnect, new lease or reboot clears the selection.

The upstream Web UI and OpenAI-compatible HTTP server are off at boot. On a trusted LAN, `/lan on` enables port 8080 and displays the per-session token. `/lan off` closes it. LAN traffic is unencrypted. A remote request uses the single inference context and resets local chat history. Remote OS tools require separate `/httptools on` opt-in. Physical device, file and web-fetch tools stay local.

## Model and memory

The pinned [Qwen3.5-35B-A3B Q8_0 GGUF](https://huggingface.co/unsloth/Qwen3.5-35B-A3B-GGUF/blob/bc014a17be43adabd7066b7a86075ff935c6a4e2/Qwen3.5-35B-A3B-Q8_0.gguf) is 36,903,139,968 bytes. Its SHA-256 is `3808866c016ab02b4adb26b873f7008a2cdd2c0704a39704050119ab0631db46`. The loader authenticates the first 512 MiB part before parsing, keeps a 16 MiB metadata and tokenizer prefix, and reuses a 512 MiB transfer window. All 69 parts from `BMB/Q00.GGU` to `BMB/Q68.GGU` feed one SHA-256 calculation. A missing part, wrong size, bad digest or failed DMA prevents inference.

The [model configuration](https://huggingface.co/Qwen/Qwen3.5-35B-A3B/blob/main/config.json) supports 262,144 positions. The larger context is gated by the pinned file and validated geometry. On the physical board M5 reported 42,182 MiB allocated from a 48,252 MiB pool, including a 5,120 MiB FP16 KV cache. The 128-token decode benchmark measured 104.40 tokens/s. This short test does not predict sustained long-context performance.

The context covers conversation history, input, tools, reasoning and replies together. The original desktop keeps its input buffer, 16,384-token prompt staging buffer, ten tool steps and 12,288-token local generation budget per step. This Q8 build starts at high effort. Use `/effort off`, `/effort low`, `/effort high` or `/effort xhigh` before the first prompt in a fresh chat. The setting guides the model, with no guarantee of a particular reasoning length.

## Diagnostics

Start at the last `[2] Starting PRO5000.EFI` in `/PRO5000.LOG`. This historical marker still identifies the direct launch.

- Expect GPU ID `10de:2bb3`, subsystem device `204d`, memory decoding enabled and bus mastering off on entry. Check the 3080 PCI ID and `matched display 1`. The selected GOP range must be distinct from the PRO aperture.
- Look for `M2 PASS`, `Streamed model SHA-256 MATCH`, actual context, KV, weights, pool and allocated VRAM, and `WM ready after startup turn`. An M5 error or missing milestone identifies where startup stopped.
- The Ethernet log identifies the selected adapter, the Intel and Realtek SNP handles seen by the firmware, and the carrier flag before and after each DHCP attempt. TX and RX count all frames during the attempt. The DHCP line counts discoveries, matching offers, requests, acknowledgments, rejections, received replies before transaction matching, and failed transmissions. No matching offer means the client cannot yet test DNS. An offer without an acknowledgment points to a later stage of DHCP.
- Each DNS attempt records the selected resolver slot, whether it used the gateway, and a fixed outcome. Look for `IPv4 answer received.` and then `Public HTTP: 200 text response.` to confirm both steps of the public test.
- Tool entries record elapsed milliseconds, local or HTTP origin, the tool name and result. The inventory line counts usable PCI rows, USB interfaces and firmware filesystem handles. A single device can have several interfaces. A partial scan means some handles were unavailable or omitted. Successful USB tools log listing length, bytes read or bytes written. Check the file or the answer separately.
- The logger appends to an existing file, flushes complete lines and stops at 64 MiB or on I/O error. Hardware IDs and firmware addresses can appear. Tool arguments, prompts, replies, file contents, URLs and remote access tokens are excluded from the tool trace. A missing log disables recording. A hard reset can lose the final messages.

## Build from source

Use x86-64 Linux, Python 3.10+, a large-file filesystem and about 90 GB free for a fresh build. QEMU boot tests need extra space for a disposable image copy. The image builder writes a regular file. Writing a raw GPT image to a physical drive replaces that drive's contents. Use a dedicated 64 GB or larger drive.

```bash
sudo apt-get install git build-essential bash nasm binutils python3 gawk mtools gdisk curl zstd coreutils tar perl liblzma-dev zlib1g-dev
git clone https://github.com/HezhaKh/llm.asm.git
cd llm.asm/00-engine/baremetal
TMPDIR="$PWD" bash x570e/fetch.sh
make test-x570e
make x570e-usb
(cd build/x570e && sha256sum -c llm-asm-x570e.img.sha256)
```

[fetch.sh](fetch.sh) verifies both model downloads and the pinned NVIDIA 610.43.02 inputs. It extracts firmware without running the NVIDIA installer. [build_intel.sh](build_intel.sh) builds a driver-only EFI image from a pinned iPXE source archive and saves the corresponding source and license beside the output. Review upstream licensing before distributing built images.

## Reproduce the tests

```bash
sudo apt-get install qemu-system-x86 ovmf dosfstools xorriso
make m5bridge-test
python3 tests/test_x570e_m5_upload.py build/x570e/inputs/Qwen3.5-35B-A3B-Q8_0.gguf
python3 tests/test_x570e_stream.py build/x570e/inputs/Qwen3.5-35B-A3B-Q8_0.gguf
python3 tests/test_x570e_io.py
python3 tests/test_x570e_client.py --intel
python3 tests/test_x570e_os.py --screenshots build/x570e/screenshots
python3 tests/test_x570e_boot.py --direct --os --intel --keys 22 --missing-log --low-ram --simulate-pro
```

Set `OVMF_CODE` and `OVMF_VARS` if the matching firmware files have different paths. The client tests use a private network fixture. The desktop test boots OVMF with scripted tokens, checks file operations and app state, and captures the actual framebuffer. The graph and streaming tests exercise the production host code with simulated GPU operations. None of these tests prove physical inference speed, Internet reachability or the quality of model-generated tool calls.
