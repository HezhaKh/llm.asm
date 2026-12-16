"""Mock all Linux device discovery. Tests never open a real block device."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "installer"))
import disks


class Storage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.proc = root / "proc"
        self.mounts = self.proc / "self/mountinfo"
        self.mounts.parent.mkdir(parents=True)
        self.media = "32 21 8:17 / /run/llm-media ro,nosuid - vfat /dev/sdb1 ro\n"
        self.mounts.write_text(self.media)
        self.swaps = self.proc / "swaps"
        self.swaps.write_text("Filename Type Size Used Priority\n")
        self.tree = root / "sys/devices/pci0000_00/0000_00_04.0"
        self.paths = {}
        self.numbers = {}
        self.rows = []
        self.nv = self.drive("nvme0n1", "259:0", "nvme/nvme0")
        self.nvpart = self.partition(self.nv, "nvme0n1p1", "259:1")
        self.sata = self.drive("sda", "8:0", "ata1/host1/target1_0_0/1_0_0_0/block")
        self.usb = self.drive("sdb", "8:16", "usb1/1-6/host2/block")
        self.partition(self.usb, "sdb1", "8:17")
        # Avoid symlinks and colon-bearing directory names on Windows.
        class Entry(type(root)):
            @property
            def parts(self):
                return tuple(p.replace("pci0000_00", "pci0000:00") for p in super().parts)

        class FakeSys:
            def __truediv__(_, name):
                return Entry(self.paths[name])

        for replacement in (
            patch.object(disks, "SYS", FakeSys()), patch.object(disks, "PROC", self.proc),
            patch.object(disks, "_devno", side_effect=self.numbers.__getitem__),
            patch.object(disks, "_blocks", return_value=self.rows),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)

    def node(self, directory, name, devno):
        self.paths[name] = directory
        self.numbers["/dev/" + name] = devno
        (directory / "holders").mkdir(parents=True)
        (directory / "dev").write_text(devno + "\n")
        return {"name": name, "maj:min": devno, "mountpoints": [None], "ro": False}

    def drive(self, name, devno, ancestry):
        folder = self.tree / ancestry / name
        row = self.node(folder, name, devno)
        row.update(type="disk", tran="nvme" if name.startswith("nvme") else "sata",
                   size=64_000_000_000, rm=False, rota=False, serial="serial", model="SSD")
        (folder / "queue").mkdir()
        for key, value in {"removable": 0, "queue/rotational": 0, "ro": 0,
                           "size": row["size"] // 512, "diskseq": 75}.items():
            (folder / key).write_text(str(value))
        self.rows.append(row)
        return row

    def partition(self, drive, name, devno):
        folder = self.paths[drive["name"]] / name
        row = self.node(folder, name, devno)
        row.update(type="part", size=4 * 2**30, fstype="ext4", label="sample")
        (folder / "partition").write_text("1\n")
        drive.setdefault("children", []).append(row)
        return row

    def names(self):
        return [d.path for d in disks.candidates()]

    def test_internal_nvme_and_sata(self):
        nv, sata = disks.candidates()
        self.assertEqual(nv.part(1), "/dev/nvme0n1p1")
        self.assertEqual(sata.part(2), "/dev/sda2")
        self.assertIn("nvme0n1p1 4.0 GiB ext4 sample", nv.summary)
        self.assertEqual(nv.size, 64_000_000_000)
        with self.assertRaises(ValueError):
            sata.part(3)
        nv.check()
        sata.check()

    def test_wrong_transport_and_nonphysical(self):
        self.drive("sdc", "8:32", "usb2/2-1/ata1/block")
        self.drive("sdd", "8:48", "host5/target0_0/block")
        self.drive("nvme2n1", "259:40", "virtual/nvme/nvme2")
        self.drive("loop0", "7:0", "ata1/block")
        self.drive("md0", "9:0", "ata1/block")
        self.drive("dm-0", "253:0", "ata1/block")
        self.sata["tran"] = "usb"
        self.nv["tran"] = "tcp"
        self.assertEqual(self.names(), [])

    def test_installer_drive_and_missing_media(self):
        self.mounts.write_text(self.media.replace("8:17", "259:1"))
        self.assertEqual(self.names(), ["/dev/sda"])
        self.mounts.write_text(self.media.replace("8:17", "8:0"))
        self.assertEqual(self.names(), ["/dev/nvme0n1"])
        for bad in ("", self.media.replace(" ro,", " rw,"), self.media * 2,
                    self.media.replace("8:17", "8:45")):
            self.mounts.write_text(bad)
            with self.assertRaises(RuntimeError):
                disks.candidates()
        with patch.object(disks, "_blocks", side_effect=subprocess.TimeoutExpired("lsblk", 2)):
            with self.assertRaises(RuntimeError):
                disks.candidates()

    def test_busy_parent_or_partition(self):
        picked = disks.candidates()[0]
        for dev in ("259:0", "259:1"):
            self.mounts.write_text(self.media + f"33 21 {dev} / /data rw - ext4 /dev/test rw\n")
            with self.assertRaises(RuntimeError):
                picked.check()
        self.mounts.write_text(self.media)
        for row in (self.nv, self.nvpart):
            holder = self.paths[row["name"]] / "holders" / "dm-0"
            holder.touch()
            self.assertEqual(self.names(), ["/dev/sda"])
            holder.unlink()
            row["mountpoints"] = [None, "[SWAP]"]
            self.assertEqual(self.names(), ["/dev/sda"])
            row["mountpoints"] = [None]
            row["ro"] = True
            self.assertEqual(self.names(), ["/dev/sda"])
            row["ro"] = False
            with patch.object(disks.os.path, "realpath", side_effect=lambda p, **kw: p):
                self.swaps.write_text("Filename Type Size Used Priority\n"
                                      f"/dev/{row['name']} partition 4000 0 -2\n")
                with self.assertRaises(RuntimeError):
                    picked.check()
            self.swaps.write_text("Filename Type Size Used Priority\n")
        picked.check()

    def test_disk_replaced_or_repartitioned(self):
        picked = disks.candidates()[0]
        for row, field, change in (
                (self.nv, "serial", "different"), (self.nv, "model", "different"),
                (self.nvpart, "partuuid", "new"), (self.nvpart, "size", 1 << 30),
                (self.nv, "children", []), (self.nvpart, "children", [{"type": "lvm"}])):
            with self.subTest(field=field):
                with patch.dict(row, {field: change}):
                    with self.assertRaises(RuntimeError):
                        picked.check()
        self.numbers["/dev/nvme0n1p1"] = "8:1"
        with self.assertRaises(RuntimeError):
            picked.check()
        self.numbers["/dev/nvme0n1p1"] = "259:1"
        (self.paths["nvme0n1"] / "diskseq").write_text("76")
        self.assertIn(picked.path, self.names())
        with self.assertRaises(RuntimeError):
            picked.check()

    def test_stale_sysfs_and_size(self):
        for key in ("rm", "rota", "ro"):
            with patch.dict(self.nv, {key: True}):
                self.assertEqual(self.names(), ["/dev/sda"])
        for key in ("removable", "queue/rotational", "ro"):
            node = self.paths["nvme0n1"] / key
            node.write_text("1")
            self.assertEqual(self.names(), ["/dev/sda"])
            node.write_text("0")
        self.nv["size"] = 58_000_000_000
        (self.paths["nvme0n1"] / "size").write_text(str(self.nv["size"] // 512))
        self.assertEqual(self.names(), ["/dev/sda"])
        (self.paths["sda"] / "diskseq").unlink()
        self.assertEqual(self.names(), [])

    def test_untrusted_labels_cannot_control_tty(self):
        self.nvpart["label"] = "\x1b[2J\nERASE\x00"
        self.nv["model"] = "Example\x07"
        picked = disks.candidates()[0]
        self.assertTrue(picked.summary.isprintable())
        self.assertEqual(picked.model, "Example")


if __name__ == "__main__":
    unittest.main()
