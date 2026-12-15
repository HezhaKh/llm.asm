"""Execute the NASM text saver against in-memory UEFI protocols only."""
import ctypes as c
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

if __package__:
    from .test_x570e_files import ASM, ROOT, U64, OUT, ADDR, USB, PCI, END, info
else:
    from test_x570e_files import ASM, ROOT, U64, OUT, ADDR, USB, PCI, END, info

SOURCE = ASM + """
section .text
global save_text,save_result,files_slot
%include "x570e/save.inc"
section .data
SAVE_DATA
section .bss
SAVE_BSS
"""
NOT_FOUND = 0x800000000000000E
CREATE = 0x8000000000000003


class Save(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        source, obj, library = (Path(temp.name) / ("mock." + suffix) for suffix in ("asm", "o", "so"))
        source.write_text(SOURCE)
        subprocess.run(["nasm", "-Werror", "-f", "elf64", source, "-o", obj], cwd=ROOT, check=True)
        subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", obj, "-o", library], check=True)
        cls.lib = c.CDLL(str(library))
        cls.lib.save_text.argtypes = [c.c_char_p, c.c_char_p]
        cls.message = (c.c_char * 128).in_dll(cls.lib, "save_result")

    def setUp(self):
        self.callbacks, self.events, self.opens = [], [], []
        self.disk, self.fault = {}, None
        self.path = PCI + USB + END
        self.image = (U64 * 4)(0, 0, 0, 42)
        self.bs, self.boot = (U64 * 20)(), (U64 * 2)()
        self.root, self.file = (U64 * 11)(), (U64 * 11)()
        U64.in_dll(self.lib, "bs").value = ADDR(self.bs)
        U64.in_dll(self.lib, "loaded_image").value = ADDR(self.image)
        U64.in_dll(self.lib, "sfs").value = ADDR(self.boot)
        c.c_uint32.in_dll(self.lib, "files_slot").value = 11  # user browsing a different drive

        def bind(table, slot, method, *args):
            fn = c.CFUNCTYPE(U64, U64, *args)(method)
            self.callbacks.append(fn)
            table[slot // 8] = c.cast(fn, c.c_void_p).value

        bind(self.bs, 152, self.protocol, U64, OUT)
        bind(self.boot, 8, self.volume, OUT)
        bind(self.root, 8, self.open_file, OUT, U64, U64, U64)
        bind(self.file, 64, self.get_info, U64, OUT, U64)
        bind(self.file, 40, self.write, OUT, U64)
        bind(self.file, 80, self.flush)
        for table in self.root, self.file:
            bind(table, 16, self.close)

    def guid(self, name):
        return ADDR(U64.in_dll(self.lib, name))

    def protocol(self, handle, guid, output):
        self.events.append("protocol")
        if handle != 42:
            return 1
        if guid == self.guid("files_dp_guid"):
            output[0] = c.cast(self.path, c.c_void_p).value
            return int(self.fault == "device path")
        if guid == self.guid("sfs_guid"):
            output[0] = ADDR(self.boot) + int(self.fault == "changed volume")
            return int(self.fault == "sfs")
        return 1

    def volume(self, this, output):
        self.events.append("volume")
        if self.fault != "null root":
            output[0] = ADDR(self.root)
        return int(self.fault == "volume")

    def open_file(self, this, output, path, mode, attrs):
        self.name = c.string_at(path, 28).decode("utf-16-le").split("\0")[0]
        self.opens.append((self.name, mode, attrs))
        if mode == 1:
            self.events.append("lookup")
            if self.fault == "lookup":
                return 0x800000000000000F  # access denied
            if self.fault == "warning":
                return 14  # missing the EFI error bit
            if self.fault == "null lookup":
                return 0
            if self.fault == "ambiguous":
                output[0] = ADDR(self.file)
                return NOT_FOUND
            if self.name not in self.disk:
                return NOT_FOUND
        elif mode == CREATE:
            self.events.append("create")
            if self.fault == "create":
                return 1
            if self.fault == "null creation":
                return 0
            self.disk.setdefault(self.name, bytearray())
        else:
            return 1
        output[0] = ADDR(self.file)
        return 0

    def get_info(self, this, guid, count, buf):
        self.events.append("info")
        name = "OTHER.TXT" if self.fault == "alias" else self.name[1:]
        record = bytearray(info(name, self.fault == "directory", int(self.fault == "nonempty")))
        if guid != self.guid("file_info_guid") or count[0] < len(record):
            return 1
        if self.fault != "directory":
            struct.pack_into("<Q", record, 72, 0x24 if self.fault == "system" else 0x20)
        if self.fault == "invalid size":
            struct.pack_into("<Q", record, 0, 81)
        if self.fault != "missing info":
            c.memmove(buf, bytes(record), len(record))
        count[0] = {"short info": len(record) - 1, "overflow": 4097}.get(self.fault, len(record))
        return int(self.fault == "info")

    def write(self, this, count, buf):
        self.events.append("write")
        if self.fault == "write" or count[0] > 16384:
            return 1
        if self.fault == "oversize":
            count[0] += 1
        elif self.fault == "zero":
            count[0] = 0
        elif self.fault == "wrap" and self.disk[self.name]:
            count[0] = 2**64 - 1
        else:
            count[0] = min(321, count[0])  # exercise continuation after short writes
            self.disk[self.name].extend(c.string_at(buf, count[0]))
        return 0

    def flush(self, this):
        self.events.append("flush")
        return int(self.fault == "flush")

    def close(self, this):
        event = "close file" if this == ADDR(self.file) else "close root"
        self.events.append(event)
        return int(self.fault == event)

    def save(self, name=b"log.txt", body=b"hello\n", ok=False):
        self.events.clear()
        self.opens.clear()
        result = self.lib.save_text(name, body)
        self.assertEqual(result, int(ok), (self.fault, self.events, self.message.value))
        self.assertTrue(self.message.value.endswith(b"\n"))
        self.assertEqual(self.message.value.startswith(b"Saved "), ok)
        return self.message.value

    def test_save_and_repeat(self):
        body = b"output\t\n" * 2048
        self.save(b"a9_-1234.tXt", body, True)
        name = "\\A9_-1234.TXT"
        self.assertEqual(self.opens, [(name, 1, 0), (name, CREATE, 0)])
        self.assertEqual(self.disk, {name: body})
        self.assertGreater(self.events.count("write"), 1)
        self.assertEqual(self.events[-3:], ["flush", "close file", "close root"])
        self.assertIn(b"exists", self.save(b"A9_-1234.TXT"))
        self.assertEqual(self.opens, [(name, 1, 0)])
        self.assertEqual(self.disk, {name: body})
        self.disk["\\LOG.TXT"] = b""
        self.assertIn(b"exists", self.save())
        self.assertNotIn("create", self.events)
        self.assertEqual(self.disk["\\LOG.TXT"], b"")
        self.save(b"x.txt", b"~", True)

    def test_invalid_input_never_opens_media(self):
        for name in (None, b"", b".TXT", b"a", b"a.tx", b"123456789.txt", b"A.TXT ", b"A.TXT.",
                     b"a.txt.efi", b"A.TXT:B", b"BOOTX64.EFI", b"PRO5000.LOG", b"EFI\\A.TXT",
                     b"../x.txt", b"/A.TXT", b"0:/A.TXT", b"D0:A.TXT", b"A~1.TXT", b"A B.TXT",
                     b"A\x80.txt", b"CON.txt", b"prn.TXT", b"NuL.txt", b"AUX.txt", b"lpt9.txt", b"com0.txt"):
            with self.subTest(name=name):
                self.save(name)
                self.assertEqual(self.events, [])
        for body in (None, b"", b"x" * 16385, b"abc\r\n", b"\x1b", b"\x7f", b"\xff", b"\x01"):
            self.save(body=body)
            self.assertEqual(self.events, [])

    def test_requires_current_boot_usb(self):
        for path in (PCI + END, USB + b"\x7f\x01\x04\x00" + END, USB + b"\x01\x01\0\0"):
            self.path = path
            self.save()
            self.assertNotIn("volume", self.events)
        self.path = PCI + USB + END
        for self.fault in "device path", "sfs", "changed volume", "volume", "null root":
            self.save()
            self.assertEqual(self.opens, [])
        self.assertEqual(self.disk, {})

    def test_fail_closed(self):
        for self.fault in "lookup", "warning", "null lookup", "ambiguous":
            self.save()
            self.assertNotIn("create", self.events)
            self.assertEqual(self.events[-1], "close root")
        for self.fault in ("create", "null creation", "nonempty", "directory", "system", "alias",
                           "info", "short info", "missing info", "invalid size", "overflow"):
            self.disk.clear()
            self.save()
            self.assertNotIn("write", self.events)
            self.assertEqual(self.events[-1], "close root")

    def test_partial_failure(self):
        for self.fault in "write", "zero", "oversize", "wrap", "flush", "close file", "close root":
            self.disk.clear()
            self.assertIn(b"partial", self.save(body=b"z" * 500))
            self.assertEqual(self.events[-2:], ["close file", "close root"])
            self.assertIn("\\LOG.TXT", self.disk)
            if self.fault == "wrap":
                self.assertEqual(self.disk["\\LOG.TXT"], b"z" * 321)


if __name__ == "__main__":
    unittest.main()
