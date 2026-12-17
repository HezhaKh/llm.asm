"""Immutable inputs for the Linux x86-64 RTX PRO 5000 profiles."""
import csv
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess

ROOT = Path("/opt/llm-asm/roadwarrior")
MODELS = Path("/var/lib/llm-asm/models")
NATIVE = Path("/opt/llm-asm/engine/launch.py")
TAG = "b13368"
RUNTIME = ROOT / TAG
BASE = "https://github.com/ggml-org/llama.cpp/releases/download/" + TAG + "/"
HF = "https://huggingface.co/ggml-org/"
Q36 = HF + "Qwen3.6-35B-A3B-GGUF/resolve/52f9f9b8052fb9c8b69bba4a95eda0f319ac3d2a/"
Q4 = HF + "Qwen4-35B-A3B-GGUF/resolve/3491e7cd686ae33d406931faf76db98fc6cb9c06/"


@dataclass(frozen=True)
class Asset:
    name: str
    size: int
    sha: str
    source: str


ARCHIVES = (
    Asset("llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz", 242645820,
          "ded84158a9ea5af84349398dee449a17ab266584a2aa77ddfd1cf8dd7729cf82", BASE),
    Asset("cudart-llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz", 594379620,
          "c9bd3c9415eecbd5295e160845264d153e6715977be83b3469130d2900f5bc22", BASE),
)
VISION = Asset("mmproj-Qwen3.6-35B-A3B-Q8_0.gguf", 614194304,
               "904cbf8c8e876220066ab3bf676c7efa40f3da372276fdaf8b01d2fb2a37a51d", Q36)


@dataclass(frozen=True)
class Profile:
    name: str
    context: int
    weights: tuple
    draft: Asset | None = None
    vision: Asset | None = None
    cache: str = "f16"

    def assets(self):
        return self.weights + tuple(a for a in (self.draft, self.vision) if a)


PROFILES = {
    "qwen36": Profile("Qwen3.6 35B Q4_K_M + MTP + vision", 262144, (
        Asset("Qwen3.6-35B-A3B-Q4_K_M.gguf", 20542732576,
              "f4ffe03c9139e6a905a5d346f77d9fabdd179367c3280dfd005d1e75ca5ed8c8", Q36),),
        Asset("mtp-Qwen3.6-35B-A3B-Q4_0.gguf", 1060038720,
              "44464ffa579a6607aebb99ef2ed34eb486a30e5ac2285a27ed0217eb2550c9f1", Q36), VISION),
    "qwen36-q8": Profile("Qwen3.6 35B Q8_0 + MTP + vision", 131072, (
        Asset("Qwen3.6-35B-A3B-Q8_0.gguf", 36903139616,
              "f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570", Q36),),
        Asset("mtp-Qwen3.6-35B-A3B-Q8_0.gguf", 1990649920,
              "8c59eac56ba630eeba657700fc7c4d252a8c9eea8dd4eb793e46558c14762ed0", Q36),
        VISION, "q8_0"),
    "qwen4": Profile("Qwen4 35B stock Q4_K_M", 65536, (
        Asset("Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf", 10948032,
              "3541f3a49fa532033534566924d059f408365636fb0bb7e43743e3a1868e972c", Q4),
        Asset("Qwen4-35B-A3B-Q4_K_M-00002-of-00003.gguf", 27989660224,
              "5adee87dac6970b651dae0221d822f8ffbe99f3dbd49b9f654c750ae091a0634", Q4),
        Asset("Qwen4-35B-A3B-Q4_K_M-00003-of-00003.gguf", 4897230240,
              "70d8ede707bb6c36bdd91c3d728b76378e61a991177cdcc7b65bee70dde5f5e7", Q4))),
    "qwen35": Profile("Qwen3.5 35B Q8_0 native assembly", 262144, (
        Asset("Qwen3.5-35B-A3B-Q8_0.gguf", 36903139968,
              "3808866c016ab02b4adb26b873f7008a2cdd2c0704a39704050119ab0631db46", ""),)),
}


def inventory():
    result = subprocess.check_output([
        "/usr/bin/nvidia-smi",
        "--query-gpu=uuid,pci.device_id,memory.total,memory.free,name,driver_version,display_active,pci.bus_id",
        "--format=csv,noheader,nounits"], text=True, timeout=30)
    return list(csv.reader(result.splitlines(), skipinitialspace=True))


def pro(cards):
    matches = [c for c in cards if len(c) == 8 and c[1].lower() == "0x2bb310de"]
    if len(matches) != 1:
        raise RuntimeError("Expected exactly one RTX PRO 5000 Blackwell (10de:2bb3). Check nvidia-smi.")
    uuid, _, total, _, name, driver, _, _ = matches[0]
    if not re.fullmatch(r"GPU-[a-fA-F0-9]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", uuid):
        raise RuntimeError("Expected a physical NVIDIA GPU UUID.")
    if "RTX PRO 5000" not in name or not (44 * 1024 <= int(total) <= 50 * 1024):
        raise RuntimeError("Expected the 48 GB RTX PRO 5000.")
    if int(driver.split(".")[0]) < 570:
        raise RuntimeError(f"Driver {driver} is too old for this profile.")
    return uuid


def server_args(key):
    profile = PROFILES[key]
    args = [str(RUNTIME / "llama-server"), "--model", str(MODELS / profile.weights[0].name),
            "--alias", key, "--host", "127.0.0.1", "--port", "8080",
            "--device", "CUDA0", "--split-mode", "none", "--main-gpu", "0",
            "--gpu-layers", "all", "--fit", "off", "--flash-attn", "on",
            "--ctx-size", str(profile.context), "--parallel", "1", "--threads", "8",
            "--batch-size", "2048", "--ubatch-size", "512", "--cache-ram", "512",
            "--cache-type-k", profile.cache, "--cache-type-v", profile.cache,
            "--jinja", "--reasoning", "auto", "--reasoning-budget", "4096",
            "--metrics", "--slots", "--no-ui", "--cors-origins", "localhost", "--offline"]
    if profile.draft:
        args.extend(["--spec-type", "draft-mtp", "--spec-draft-model", str(MODELS / profile.draft.name),
                     "--spec-draft-n-max", "2", "--spec-draft-ngl", "all"])
    if profile.vision:
        args.extend(["--mmproj", str(MODELS / profile.vision.name),
                     "--image-min-tokens", "1024", "--image-max-tokens", "4096"])
    return args
