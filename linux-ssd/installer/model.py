"""Reconstruct the verified Qwen GGUF from the existing FAT32 model parts."""
import hashlib
import os
from pathlib import Path
import stat
import time

NAME = "Qwen3.5-35B-A3B-Q8_0.gguf"
SIZE = 36_903_139_968
CHUNK = 536_870_912
SHA256 = "3808866c016ab02b4adb26b873f7008a2cdd2c0704a39704050119ab0631db46"
DEST = Path("var/lib/llm-asm/models") / NAME


def pieces(media):
    for i, start in enumerate(range(0, SIZE, CHUNK)):
        path = media / "BMB" / f"Q{i:02}.GGU"
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size != min(CHUNK, SIZE - start):
            raise RuntimeError(f"Wrong size or type for {path.name}")
        yield path


def transfer(media, target=None):
    """Check every byte both before the erase prompt and during installation."""
    parts = list(pieces(media))
    path = target / DEST if target is not None else None
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("xb") if path else None
    label = "Writing Qwen to SSD" if stream else "Checking Qwen on USB"
    digest = hashlib.sha256()
    received = 0
    started = time.monotonic()
    update = 0
    try:
        for part in parts:
            with part.open("rb", buffering=0) as src:
                while block := src.read(4 << 20):
                    digest.update(block)
                    if stream and stream.write(block) != len(block):
                        raise OSError("Incomplete model write")
                    received += len(block)
                    now = time.monotonic()
                    if now >= update or received == SIZE:
                        seconds = max(now - started, .001)
                        print(f"\r  {label}  {received * 100 / SIZE:5.1f}%  "
                              f"{received / 2**30:5.2f} GiB  {received / seconds / 2**20:5.1f} MiB/s   ",
                              end="", flush=True)
                        update = now + 1
        print()
        if received != SIZE or digest.hexdigest() != SHA256:
            raise RuntimeError("Qwen SHA-256 mismatch. Check the installer USB.")
        if stream:
            stream.flush()
            os.fsync(stream.fileno())
            if os.fstat(stream.fileno()).st_size != SIZE:
                raise OSError("SSD model length mismatch")
            os.fchmod(stream.fileno(), 0o444)
    finally:
        if stream:
            stream.close()
    print("  Qwen SHA-256 verified.")
