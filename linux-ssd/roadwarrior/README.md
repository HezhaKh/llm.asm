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
For an offline package, run `bash upgrade` from the package directory, including
on a noexec USB mount. The launcher checks for the offline guide, model files
or runtime archives. Screenshots in a Git checkout don't trigger offline mode.
Use `bash upgrade qwen36` to choose online mode explicitly. To use a specific
offline directory, run `bash upgrade qwen36 /path/to/assets`.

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
The stock login message changes to a short command guide. Custom messages stay intact.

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
On a Linux text console, NVIDIA can report its display flag as disabled.
`roadwarrior advisor` and the monitors separately match the PCI address of
the Linux framebuffer (`fb0`) to identify the console GPU. This identifies the
GPU that owns the console even when monitor power or cable status is unknown.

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
| `roadwarrior bench --workload prose --tokens 256` | Measure ordinary writing with a short prompt |
| `roadwarrior bench --workload long --tokens 256` | Measure a longer synthetic weather report prompt |
| `roadwarrior agent` | Wire and launch the dedicated OMP coding profile |
| `roadwarrior agent --wait-ready --auto-approve` | Wait for the local model and start OMP with ordinary tool calls approved |
| `roadwarrior agent-bench --auto-approve` | Check real agent reads, file edits and a shell command in fresh temporary directories |

Inside chat, use `/rw` for the menu. `/think off`, `/think low`,
`/think high` (default) and `/think xhigh` set CUDA reasoning budgets of
0, 1,024, 4,096 and 16,384 tokens. The last setting permits 32,768 total
output tokens. The native assembly profile keeps its direct answer template.
Use the API or OMP for image input on Qwen3.6. The terminal chat is text only.

OMP is an independent coding client with its own permission controls.
It can run commands as your user. Start it in a project you trust.
In chat, type `/agent ~/my-project` with an existing project directory.
You can use a path with spaces directly after `/agent`. The agent opens a
separate session. Exiting it returns you to chat.
The pinned [OMP binary](https://github.com/can1357/oh-my-pi/releases/tag/v19.7.1)
and its provider profile are installed under your login account.
`roadwarrior install-agent` retries a failed optional download.
`roadwarrior wire` refreshes that profile after a switch. The existing native
Qwen3.5 profile uses the chat client's own tools and doesn't support OMP.

### Starting the agent on a dedicated console

The agent uses your Ubuntu account. The `--auto-approve` option applies
[OMP's automatic approval mode](https://github.com/can1357/oh-my-pi/blob/v19.7.1/docs/approval-mode.md)
for that session. Explicit tool policies can still block actions. An account with
passwordless sudo gives the agent administrative control. Automatic console login
would also give that control to anyone at the keyboard. Keep such a workstation
physically secure and treat external files and web pages as untrusted input.
The installer leaves authentication settings unchanged.

For a dedicated console, the launch command is
`roadwarrior agent --wait-ready --auto-approve`. Start it from a trusted working
directory. It waits up to seven minutes for the selected local CUDA model, then
starts the interactive client with high thinking. Use `/exit` for Bash.

The agent benchmark uses that same runtime, model and reasoning level. Each
task starts a fresh process with no session saved and no input from the terminal.
It checks a random file value, a two-file change and the receipt and total
from a generated Python program. Timings include process startup, tool calls
and the final reply. The benchmark creates scratch files and checks results.
Those directories are working locations, not a sandbox. The agent retains
the permissions of the account running it.

## Measure and troubleshoot

The default benchmark warms the model then requests a number sequence. This
repetitive prompt can favor multi-token prediction (MTP), which checks proposed
tokens against the main model. The `prose` and `long` workloads use fixed
synthetic prompts. The CUDA benchmarks disable thinking and prompt caching.
Use the same workload and token limit for each comparison. For a comparison
with the assembly engine use the stream estimate, since that engine omits
server timings. The dashboard distinguishes the two measurements.
The benchmark records workload names, counts and rates without prompts or replies
under `~/.local/state/roadwarrior/bench.json`. Use the terminal monitor on a
console-only machine. A browser on another computer requires an existing SSH
tunnel to the local dashboard. Both services listen only on loopback.

For a startup issue, use `llm-status`, `roadwarrior logs` and `nvidia-smi`.
Check the actual process allocation and successful generation before assuming
a model is ready. You can still use Bash when inference is unavailable.

Run the offline unit tests on Ubuntu from this directory with
`python3 -B -m unittest -v` and `python3 -B ../chat/test_qwen.py`.
