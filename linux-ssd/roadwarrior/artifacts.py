"""Fetch and verify pinned Linux artifacts before changing any running service."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

from profiles import ARCHIVES, MODELS, ROOT, RUNTIME

GIB = 1024 ** 3
PART_SIZE = 2 * GIB


def import_asset(source, temp, asset):
    # A FAT32 stick can hold 2 GiB segments. Check the final digest before use.
    src = source / asset.name
    if matches(src, asset):
        if src.resolve() != temp.resolve():
            shutil.copyfile(src, temp)
        return
    with temp.open("wb") as out:
        for n, start in enumerate(range(0, asset.size, PART_SIZE)):
            part = source / f"{asset.name}.{n:03d}"
            if (part.is_symlink() or not part.is_file()
                    or part.stat().st_size != min(PART_SIZE, asset.size - start)):
                raise RuntimeError(f"Missing or incomplete local asset {src} or segment {part.name}")
            with part.open("rb") as inp:
                shutil.copyfileobj(inp, out, length=4 << 20)


def matches(path, asset):
    return path.is_file() and not path.is_symlink() and path.stat().st_size == asset.size


def verify(path, asset):
    print(f"Verifying {asset.name}...", flush=True)
    if not matches(path, asset):
        raise RuntimeError(f"Wrong file type or length for {path}")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != asset.sha:
            raise RuntimeError(f"SHA-256 mismatch for {path}")


def fetch(asset, directory, source=None):
    """Resume a partial download, or import a file from offline media."""
    dest = directory / asset.name
    if dest.exists() or dest.is_symlink():
        verify(dest, asset)
        return dest
    if not asset.source:
        raise RuntimeError(f"Expected the installed SSD model at {dest}")
    temp = directory / (asset.name + ".part")
    if temp.is_symlink() or (temp.exists() and not temp.is_file()):
        raise RuntimeError(f"Unexpected partial file {temp}")
    if source:
        print(f"Importing {asset.name}", flush=True)
        import_asset(source, temp, asset)
    elif not matches(temp, asset):
        print(f"Downloading {asset.name} ({asset.size / GIB:.2f} GiB)", flush=True)
        subprocess.run(["/usr/bin/curl", "-q", "--fail", "--location", "--proto", "=https",
                        "--retry", "5", "--connect-timeout", "30", "--speed-time", "90",
                        "--speed-limit", "1024", "--continue-at", "-", "--progress-bar",
                        "--output", str(temp), asset.source + asset.name], check=True)
    try:
        verify(temp, asset)
    except RuntimeError:
        temp.unlink(missing_ok=True)
        raise
    temp.chmod(0o444)
    os.replace(temp, dest)
    return dest


def unpack(archives, target):
    """Both tagged release archives use a single, different, top-level directory."""
    for archive in archives:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar:
                if member.isdir():
                    continue
                parts = Path(member.name).parts
                if (len(parts) != 2 or parts[0] in ("/", "..") or parts[1] == ".." or
                        not (member.isfile() or member.issym()) or
                        (member.issym() and (Path(member.linkname).name != member.linkname
                                           or member.linkname in ("", ".", "..")))):
                    raise RuntimeError(f"Invalid runtime archive member {member.name}")
                member.name = parts[1]
                tar.extract(member, target, filter="data")


def runtime_env(folder, uuid):
    return dict(os.environ, CUDA_VISIBLE_DEVICES=uuid, CUDA_DEVICE_ORDER="PCI_BUS_ID",
                LD_LIBRARY_PATH=str(folder), CUDA_CACHE_DISABLE="1", LLAMA_OFFLINE="1")


def check_runtime(folder, uuid):
    """CUDA0 must refer to the single UUID exposed to this process."""
    env = runtime_env(folder, uuid)
    result = subprocess.run([str(folder / "llama-server"), "--list-devices"], env=env,
                            text=True, capture_output=True, timeout=90, check=True)
    output = result.stdout + result.stderr
    print(output.strip(), flush=True)
    if ("CUDA0: NVIDIA RTX PRO 5000" not in output or "CUDA1:" in output
            or "RTX 3080" in output):
        raise RuntimeError("The pinned CUDA backend could not isolate the RTX PRO 5000.")


def runtime_ready():
    return all((RUNTIME / name).is_file() for name in (
        "llama-server", "libggml-cuda.so", "libcublas.so.12", "libcudart.so.12", ".verified"))


def install_runtime(uuid, source):
    if runtime_ready():
        check_runtime(RUNTIME, uuid)
        return
    if RUNTIME.exists():
        raise RuntimeError(f"Unrecognized installation at {RUNTIME}")
    ROOT.mkdir(mode=0o755, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as work:
        temp = Path(work)
        archives = [fetch(a, temp, source) for a in ARCHIVES]
        target = temp / "runtime"
        target.mkdir(mode=0o755)
        unpack(archives, target)
        check_runtime(target, uuid)
        (target / ".verified").write_text("\n".join(a.sha for a in ARCHIVES) + "\n")
        target.rename(RUNTIME)


def needed(profile):
    size = 0
    for asset in profile.assets():
        if not matches(MODELS / asset.name, asset):
            part = MODELS / (asset.name + ".part")
            already = part.stat().st_size if part.is_file() else 0
            size += asset.size - min(asset.size, already)
    return size


def check_space(key, profile):
    if not MODELS.is_dir():
        raise RuntimeError("Run this on the installed llm.asm Ubuntu SSD.")
    want = needed(profile)
    runtime = (3 * GIB if key != "qwen35" and not runtime_ready() else 0)
    same = MODELS.stat().st_dev == ROOT.parent.stat().st_dev
    if runtime and not same and shutil.disk_usage(ROOT.parent).free < runtime + GIB:
        raise RuntimeError("Allow 4 GiB free on the filesystem containing /opt.")
    required = want + (runtime if same else 0) + 4 * GIB
    if want + runtime and shutil.disk_usage(MODELS).free < required:
        raise RuntimeError(f"Need {required / GIB:.2f} GiB available at {MODELS}, including headroom. "
                           "No installed models have been removed.")
