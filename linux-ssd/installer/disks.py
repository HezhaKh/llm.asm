"""Read-only SSD discovery and final identity check for the live installer."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import stat
import subprocess


MIN_BYTES = 60_000_000_000
MEDIA = "/run/llm-media"
SYS = Path("/sys/class/block")
PROC = Path("/proc")
FIELDS = ("NAME,MAJ:MIN,TYPE,SIZE,RO,RM,ROTA,TRAN,MODEL,SERIAL,WWN,"
          "FSTYPE,LABEL,UUID,PTTYPE,PTUUID,PARTUUID,MOUNTPOINTS")


@dataclass(frozen=True)
class Disk:
    path: str
    model: str
    serial: str
    size: int
    summary: str
    _identity: tuple = field(repr=False)

    def part(self, number):
        if number not in (1, 2):
            raise ValueError("Only ESP and Linux partition numbers are valid")
        return self.path + ("p" if self.path[-1].isdigit() else "") + str(number)

    def check(self):
        """Raise before the first destructive step if anything has changed."""
        if self not in candidates():
            raise RuntimeError(f"{self.path} changed or is in use. Select a disk again.")


def _blocks():
    data = subprocess.run(
        ["lsblk", "--bytes", "--json", "--tree", "--output", FIELDS],
        stdout=subprocess.PIPE, check=True, timeout=30,
        env={**os.environ, "LC_ALL": "C"},
    )
    return json.loads(data.stdout)["blockdevices"]


def _devno(path):
    info = os.stat(path, follow_symlinks=False)
    if not stat.S_ISBLK(info.st_mode):
        raise ValueError(f"{path} is not a block device")
    return f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"


def _busy():
    """Use kernel device numbers so an alternate /dev name cannot hide a mount."""
    occupied = set()
    media = []
    for line in (PROC / "self/mountinfo").read_text().splitlines():
        fields = line.split()
        occupied.add(fields[2])
        if fields[4] == MEDIA and "ro" in fields[5].split(","):
            media.append(fields[2])
    if len(media) != 1:
        raise RuntimeError("Cannot verify the read-only installer drive. Boot the USB again.")
    # A swap file's filesystem is already in mountinfo. Check block swap too.
    for line in (PROC / "swaps").read_text().splitlines()[1:]:
        path, kind = line.split()[:2]
        if kind != "file":
            occupied.add(_devno(os.path.realpath(path)))
    return occupied, media[0]


def _text(value):
    # Model, serial and labels can contain untrusted terminal control bytes.
    return " ".join(re.sub(r"[^ -~]", " ", str(value or "")).split())[:80]


def _summary(disk, parts):
    def label(row):
        return " ".join(filter(None, (_text(row.get("fstype")), _text(row.get("label")))))

    table = _text(disk.get("pttype"))
    if not parts:
        return label(disk) or table or "No partitions reported"
    items = [f"{part['name']} {int(part['size']) / (1 << 30):.1f} GiB {label(part)}".strip()
             for part in parts[:3]]
    if len(parts) > 3:
        items.append(f"+ {len(parts) - 3} more")
    return " | ".join(filter(None, [table, *items]))


def _candidate(row, occupied):
    name = row["name"]
    nvme = re.fullmatch(r"nvme[0-9]+n[0-9]+", name)
    if not nvme and not re.fullmatch(r"sd[a-z]+", name):
        return None
    if row["type"] != "disk" or int(row["size"]) < MIN_BYTES:
        return None
    if any(row[key] not in (0, "0") for key in ("rm", "ro", "rota")):
        return None
    # Some fixed USB bridges report RM=0 and an empty TRAN. Check the
    # controller ancestry too, including when the reported transport is SATA.
    sysdir = (SYS / name).resolve(strict=True)
    ancestry = sysdir.parts
    if (not any(re.fullmatch(r"pci[0-9a-fA-F]{4}:[0-9a-fA-F]{2}", p) for p in ancestry)
            or any(p.startswith("usb") or p == "virtual" for p in ancestry)):
        return None
    transport = (row.get("tran") or "").lower()
    if nvme:
        if transport not in ("", "nvme", "pcie") or "nvme" not in ancestry:
            return None
    elif transport not in ("", "ata", "sata") or not any(
            re.fullmatch("ata[0-9]+", p) for p in ancestry):
        return None

    def number(key):
        return int((sysdir / key).read_text())

    # diskseq changes on unplug/replug, even if the path and serial recur.
    sequence = number("diskseq")
    if (sequence <= 0 or number("removable") or number("ro") or number("queue/rotational")
            or number("size") * 512 != int(row["size"]) or (sysdir / "partition").exists()):
        return None
    parts = row.get("children", [])
    prefix = name + ("p" if nvme else "")
    part_names = {p.name for p in sysdir.iterdir() if re.fullmatch(prefix + r"[0-9]+", p.name)}
    if part_names != {part["name"] for part in parts}:
        return None
    for node in [row, *parts]:
        child = node is not row
        if child and (node["type"] != "part" or node.get("children")):
            return None
        directory = sysdir / node["name"] if child else sysdir
        if child and not (directory / "partition").is_file():
            return None
        devno = node["maj:min"]
        if (node["ro"] not in (0, "0") or devno in occupied
                or any(node["mountpoints"] or []) or any((directory / "holders").iterdir())
                or (directory / "dev").read_text().strip() != devno
                or _devno("/dev/" + node["name"]) != devno):
            return None
    if sequence != number("diskseq"):
        return None
    identity = (str(sysdir), sequence, json.dumps(row, sort_keys=True))
    return Disk("/dev/" + name, _text(row.get("model")) or "Unknown model",
                _text(row.get("serial") or row.get("wwn")) or "Unavailable",
                int(row["size"]), _summary(row, parts), identity)


def candidates():
    """Return all eligible SSDs. The caller must ask which disk to erase."""
    try:
        blocks = _blocks()
        occupied, source = _busy()
        if not any(source == dev["maj:min"] for row in blocks
                   for dev in [row, *row.get("children", [])]):
            raise RuntimeError("Cannot identify the mounted installer partition.")
    except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Cannot verify disk inventory and active mounts.") from exc
    result = []
    for row in blocks:
        try:
            disk = _candidate(row, occupied)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # Missing sysfs data, a disappearing partition or an incomplete row.
            continue
        if disk:
            result.append(disk)
    return result
