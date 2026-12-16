# Linux engine for the X570-E

Build and test from the repository root on x86-64 Linux with Bash, GNU make,
NASM, binutils, awk and Python 3. The staging directory can be empty. Neither
step starts GPU inference. Supply the optional GGUF path to verify the model
geometry and tokenizer on the CPU.

```sh
stage="$PWD/build/ssd-stage"
bash linux-ssd/engine/build.sh "$stage"
python3 -B linux-ssd/engine/test_engine.py "$stage" build/x570e/Qwen3.5-35B-A3B-Q8_0.gguf
```

The SSD installer supplies the model under `/var/lib/llm-asm/models`, the
`llm-asm` system user and group, access to `video` and `render`, the NVIDIA
open kernel driver, `nvidia-modprobe` and `nvidia-smi`. It enables
`llm-asm.service`. This service uses the project's SM120 assembly kernels
and direct NVIDIA driver interface. The launch script ranks cards by PCI
address. The engine checks the vendor and device ID again using the
[NVIDIA card record](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/580.95.05/kernel-open/common/inc/nv-ioctl.h)
before opening the RTX PRO 5000. The RTX 3080 remains available for display.

The engine maps the read-only Q8_0 file and transfers the weights into VRAM
through a 16 MiB staging buffer. Linux can reclaim the mapped file pages on
the 32 GiB host. Ten full attention layers use 5 GiB of FP16 KV memory at
262,144 tokens. The SSD profile also expands the sampling history and
tokenizer buffers. The server accepts at most 1 MiB of JSON, 8,192 generated
tokens per request and a combined sequence that fits in the native context.
The 1 MiB limit can restrict the effective length depending on the input.
Each new request reprocesses the conversation. Chat accepts system, user
and assistant text with Qwen's non-thinking template. The client handles tools.

## Verify on the installed PC

```sh
journalctl -u llm-asm -b --no-pager
nvidia-smi
curl --fail --max-time 300 http://127.0.0.1:8080/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen35","messages":[{"role":"user","content":"Say hello."}],"temperature":0,"max_tokens":32}'
```

The journal records detected GPUs, the selected PCI rank and a line after
the Q8_0 transfer and FP16 KV allocation. The listener can answer `/health`
while the model is loading. A successful chat request confirms generation.
The server listens on IPv4 loopback and has no API authentication.
