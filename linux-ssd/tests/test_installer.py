"""Installer checks use temporary files and fake disks only."""
import contextlib
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "installer"))
import install
import model


class InstallerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.media = Path(tmp.name)
        self.dest = self.media / "target"
        (self.media / "BMB").mkdir()
        blob = b"GGUF" + bytes(range(227))
        self.blob = blob
        for i, start in enumerate(range(0, len(blob), 32)):
            (self.media / "BMB" / f"Q{i:02}.GGU").write_bytes(blob[start:start + 32])
        self.enterContext(patch.multiple(model, CHUNK=32, SIZE=len(blob),
                                         SHA256=hashlib.sha256(blob).hexdigest()))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_copy_and_verify(self):
        model.transfer(self.media)
        self.assertFalse(self.dest.exists())
        model.transfer(self.media, self.dest)
        copied = self.dest / model.DEST
        self.assertEqual(copied.read_bytes(), self.blob)
        self.assertEqual(copied.stat().st_mode & 0o777, 0o444)
        with self.assertRaises(FileExistsError):
            model.transfer(self.media, self.dest)

    def test_bad_digest_or_missing_part(self):
        part = self.media / "BMB" / "Q02.GGU"
        part.write_bytes(bytes(32))
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            model.transfer(self.media)
        part.unlink()
        with self.assertRaises(FileNotFoundError):
            model.transfer(self.media)

    def test_wrong_size_rejected_before_copy(self):
        (self.media / "BMB" / "Q00.GGU").write_bytes(b"short")
        with self.assertRaisesRegex(RuntimeError, "size"):
            model.transfer(self.media, self.dest)
        self.assertFalse(self.dest.exists())

    def test_confirmation_is_exact(self):
        disk = Mock(path="/dev/nvme1n1", size=61000000000)
        for reply in ("", "yes", "ERASE", "ERASE nvme0n1", "ERASE nvme1n1 ", "ERASE nvme1n1"):
            with patch("builtins.input", return_value=reply):
                self.assertEqual(install.confirm(disk, "owner"), reply == "ERASE nvme1n1")

    def test_recheck_before_any_writes(self):
        disk = Mock()
        disk.check.side_effect = RuntimeError("device changed")
        with patch.object(install, "command") as command:
            with self.assertRaisesRegex(RuntimeError, "changed"):
                install.partition(disk)
            command.assert_not_called()

    def test_empty_input_never_selects(self):
        disk = Mock(path="/dev/nvme1n1", size=61000000000)
        with patch.object(install, "command"), patch.object(install.disks, "candidates", return_value=[disk]):
            with patch("builtins.input", side_effect=["", "0", "r", "q"]):
                self.assertIsNone(install.target_disk())


if __name__ == "__main__":
    unittest.main()
