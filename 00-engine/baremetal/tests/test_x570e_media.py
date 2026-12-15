"""Exercise the UEFI manifest formats, limits and model selection without downloads."""
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "x570e"))
import build as media


def gguf(arch=b"qwen35"):
    key = b"general.architecture"
    return (struct.pack("<4sIQQQ", b"GGUF", 3, 1, 1, len(key)) + key
            + struct.pack("<IQ", 8, len(arch)) + arch)


class Media(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, media, "OUT", media.OUT)
        media.OUT = self.temp = Path(tmp.name)
        self.small = self.temp / "small.gguf"
        self.small.write_bytes(gguf())
        self.pro = self.temp / "large.gguf"
        self.pro.write_bytes(gguf(b"qwen35moe"))

    def assemble(self, pro=False):
        source = self.temp / "tables.asm"
        source.write_text('%include "manifest_defs.inc"\n%include "ampere.inc"\n'
                          'align 8, db 0\n%define BM_PARSER_QWEN35 2\n%include "manifest.inc"\n')
        subprocess.run(["nasm", "-Werror", "-f", "bin", "tables.asm", "-o", "tables.bin"],
                       check=True, cwd=self.temp)
        buf = (self.temp / "tables.bin").read_bytes()
        self.assertEqual(struct.unpack_from("<4sIQ", buf),
                         (b"GGUF", zlib.crc32(gguf()), len(gguf())))
        self.assertEqual(buf[16:34], "QWEN.GGU\0".encode("utf-16-le"))
        model = (self.pro if pro else self.small).read_bytes()
        self.assertEqual(struct.unpack_from("<Q32sI", buf, 40),
                         (len(model), hashlib.sha256(model).digest(), 2))
        flags = (self.temp / "manifest_defs.inc").read_text()
        self.assertIn("%define LOAD_FILES 1\n", flags)
        self.assertEqual("X570E_PRO_PARTS" in flags, pro)
        self.assertEqual("X570E_RTL_FIRST" in flags, pro)
        self.assertEqual(len(buf), 40 + 128)  # one M5 manifest, even on dual-model media
        if pro:
            self.assertNotIn(hashlib.sha256(self.small.read_bytes()).digest(), buf)
            self.assertIn("%define X570E_PRO_PARTS 1\n", flags)
            self.assertIn("%define X570E_PART_BYTES 536870912\n", flags)

    def test_part_boundaries(self):
        self.assertEqual(media.part_count(36_903_139_968), 69)
        size = 22_016_023_168  # Qwen3.5-35B-A3B Q4_K_M
        self.assertEqual(media.part_count(size), 42)
        self.assertEqual(size % media.PART, 4_315_776)
        self.assertEqual(media.part_count(41 * media.PART), 41)
        self.assertEqual(media.part_count(41 * media.PART + 1), 42)

    def test_both_then_shared(self):
        both = len(self.small.read_bytes()) + len(self.pro.read_bytes())
        self.assertEqual(media.manifests(self.small, self.pro, True), both)
        self.assemble(True)
        self.assertEqual(media.manifests(self.small, None, False), len(gguf()))
        self.assemble()

    def test_incompatible_files(self):
        for data in (b"", b"X" * 100, gguf(b"llama"), gguf(b"qwen4exp")):
            self.small.write_bytes(data)
            with self.assertRaises(ValueError):
                media.check_model(self.small)

    def test_size_limits(self):
        with self.small.open("r+b") as f:
            f.truncate(1 << 32)
            with self.assertRaises(ValueError):
                media.check_model(self.small)
            self.assertEqual(media.check_model(self.small, True), 1 << 32)
            f.truncate(36_903_139_968)
            self.assertEqual(media.check_model(self.small, True), 36_903_139_968)
            f.truncate(36_903_139_969)
            with self.assertRaises(ValueError):
                media.check_model(self.small, True)


if __name__ == "__main__":
    unittest.main()
