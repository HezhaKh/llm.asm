# RoadWarrior for the RTX PRO 5000

This Linux adaptation follows the [LLM-Roadwarrior model manager](https://github.com/Hamid-K/LLM-Roadwarrior)
and its [Qwen3.6 recipe](https://github.com/Hamid-K/LLM-Roadwarrior/tree/main/recipes#qwen36).
It uses the [Ubuntu CUDA 12.8 build of llama.cpp](https://github.com/ggml-org/llama.cpp/releases/tag/b13368)
and stock GGUFs. It shares the Ubuntu SSD's existing systemd service, chat and
loopback API. No macOS components, disk repartitioning, boot changes, CUDA
toolkit installation or compiler are needed.

## Update an installed Ubuntu SSD

On the Ryzen PC, type `/quit` to leave chat and use the login shell. Finish
any in-progress requests before updating. From a directory without an existing
`rw` folder, run

```bash
git clone --depth 1 https://github.com/HezhaKh/llm.asm rw && bash rw/upgrade
```

Enter your Ubuntu administrator password when sudo prompts. The speed profile
needs Internet access, about 23.4 GB of downloads including Oh My Pi (OMP),
and at least 28 GiB free on the SSD. The installer checks the PCI ID, hardware,
disk space and SHA-256 hashes before switching inference. Your Qwen3.5 Q8 file
stays on disk. Run `bash rw/upgrade` again to resume an interrupted model download.
A pre-staged offline copy with the `assets` directory beside `upgrade` works
with `bash upgrade` from that directory, including on a noexec USB mount.

You can inspect the plan or install just the manager over your existing
assembly engine with no extra model downloads.

```bash
python3 rw/linux-ssd/roadwarrior/roadwarrior.py plan
bash rw/upgrade qwen35
```

The update keeps the existing login and model service. A systemd override
runs the selected model at boot as `llm-asm`. Switching first unloads the
previous model. If the new service fails the on-device generation check,
the controller restores the prior selection. A customized chat executable
is preserved. Run `qwen-rw` to ensure you are using the updated client.

## Profiles

| Model key | Model and runtime | Context | Purpose |
| --- | --- | ---: | --- |
| `qwen36` | Qwen3.6 35B Q4_K_M, Q4_0 MTP, Q8 vision, FP16 KV | 262,144 | Default speed profile |
| `qwen36-q8` | Qwen3.6 35B Q8_0, Q8 MTP, Q8 vision, Q8 KV | 131,072 | Higher weight precision |
| `qwen4` | Stock Qwen4 35B Q4_K_M | 65,536 | Alternative text and coding profile |
| `qwen35` | Installed Qwen3.5 35B Q8_0, native assembly | 262,144 | Reuse the SSD model |

These are individual configurations. Only one runs at a time. The launcher
identifies the 48 GB PRO by PCI device ID and exposes its UUID to CUDA.
Within that process only, CUDA0 means the PRO regardless of the physical
slot. It disables layer splitting and checks the inference process against
the GPU inventory during activation. Keep the monitor connected to the 3080.

The [Mac benchmark](https://github.com/Hamid-K/LLM-Roadwarrior#m5-max-benchmarks)
uses 128 GB unified memory. Its model speeds and million-token memory figures
apply to that machine. The Linux profiles use separate VRAM and host RAM.
The speed profile has about 19.1 GiB of main weights and 5 GiB of attention
KV cache at the full context, plus the draft head, vision and runtime buffers.
The model files are pinned in [profiles.py](profiles.py) from
[ggml-org Qwen3.6](https://huggingface.co/ggml-org/Qwen3.6-35B-A3B-GGUF/tree/52f9f9b8052fb9c8b69bba4a95eda0f319ac3d2a)
and [stock Qwen4](https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF/tree/3491e7cd686ae33d406931faf76db98fc6cb9c06).

## Use it

| Command in Bash | Action |
| --- | --- |
| `qwen-rw` | Chat with the selected local model |
| `roadwarrior` | Interactive model menu |
| `roadwarrior advisor` | Inspect both GPUs, host memory and inventory |
| `roadwarrior current` | Check the configured model and API |
| `roadwarrior models` | List installed and available profiles |
| `roadwarrior plan qwen4` | Show disk and download requirements |
| `sudo roadwarrior install qwen4` | Verify, install and activate stock Qwen4 |
| `roadwarrior switch qwen35` | Switch to the existing native model |
| `roadwarrior switch qwen36` | Switch back to the CUDA speed profile |
| `roadwarrior start`, `stop`, `restart` | Control the shared service |
| `roadwarrior logs` | Read the current boot's model logs |
| `roadwarrior watch` | Monitor VRAM, GPU utilization, rates and queue in the terminal |
| `roadwarrior dashboard` | Run the read-only web monitor on 127.0.0.1 port 18799 |
| `roadwarrior bench` | Warm up, run a short prompt and save local timings |
| `roadwarrior agent` | Wire and launch the dedicated OMP coding profile |

Inside chat, use `/rw` for the menu. `/think off`, `/think low`,
`/think high` (default) and `/think xhigh` set CUDA reasoning budgets of
0, 1,024, 4,096 and 16,384 tokens. The last setting permits 32,768 total
output tokens. The native assembly profile keeps its direct answer template.
Use the API or OMP for image input on Qwen3.6. The terminal chat is text only.

OMP is an independent coding client with its own permission controls.
It can run commands as your user. Start it in a project you trust.
The pinned [OMP binary](https://github.com/can1357/oh-my-pi/releases/tag/v19.7.1)
and its provider profile are installed under your login account.
`roadwarrior install-agent` retries a failed optional download.
`roadwarrior wire` refreshes that profile after a switch. The existing native
Qwen3.5 profile uses the chat client's own tools and doesn't support OMP.

## Measure and troubleshoot

The benchmark warms the model then requests a number sequence. This repetitive
prompt can favor multi-token prediction (MTP), which checks proposed tokens
against the main model. The dashboard distinguishes server timings from
streaming estimates. It records counts and rates without prompts or replies
under `~/.local/state/roadwarrior/bench.json`. Use the terminal monitor on a
console-only machine. A browser on another computer requires an existing SSH
tunnel to the local dashboard. Both services listen only on loopback.

For a startup issue, use `llm-status`, `roadwarrior logs` and `nvidia-smi`.
Check the actual process allocation and successful generation before assuming
a model is ready. You can still use Bash when inference is unavailable.

Run the offline unit tests on Ubuntu from this directory with
`python3 -B -m unittest -v` and `python3 -B ../chat/test_qwen.py`.
