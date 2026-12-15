"""Exercise the actual NASM USB browser with in-memory UEFI protocol tables."""
import ctypes as c
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ASM = """
bits 64
default rel
global files_list,files_read,files_volumes,files_text,files_ok,sfs,bs,loaded_image
global sfs_guid,files_dp_guid,file_info_guid
%define BS_FREE_POOL 72
%define BS_HANDLE_PROTOCOL 152
%define BS_LOCATE_HANDLE_BUFFER 312
%define BY_PROTOCOL 2
%define LOADED_IMAGE_DEVICE 24
%define SFS_OPEN_VOLUME 8
%define FILE_OPEN 8
%define FILE_CLOSE 16
%define FILE_GET_INFO 64
%define FILE_READ 32
%define FILE_INFO_SIZE 8
%define FILE_MODE_READ 1
%macro boot_call 1
    mov rax,[bs]
    mov rax,[rax+%1]
    call efi_call
%endmacro
section .text
; Keep the SysV arguments for the mock firmware callbacks.
efi_call:
    push rbp
    mov rbp,rsp
    and rsp,-16
    call rax
    leave
    ret
close_file:
    mov rdi,[file]
    mov rax,[rdi+FILE_CLOSE]
    jmp efi_call
close_volume:
    mov rdi,[root_dir]
    mov rax,[rdi+FILE_CLOSE]
    jmp efi_call
%include "x570e/files.inc"
section .data
file_info_guid: times 16 db 0
sfs_guid: times 16 db 0
FILES_DATA
section .bss
file: resq 1
root_dir: resq 1
sfs: resq 1
bs: resq 1
loaded_image: resq 1
FILES_BSS
"""

U64 = c.c_uint64
OUT = c.POINTER(U64)
ADDR = c.addressof
USB = bytes.fromhex("030506000301")
PCI = bytes.fromhex("010106000001")
END = bytes.fromhex("7fff0400")


def info(name, directory=False, size=0):
    name = (name + "\0").encode("utf-16-le")
    return struct.pack("<QQQ48xQ", 80 + len(name), size, size, 16 if directory else 0) + name


class Files(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        directory = Path(temp.name)
        source, obj, library = (directory / ("mock." + suffix) for suffix in ("asm", "o", "so"))
        source.write_text(ASM)
        subprocess.run(["nasm", "-Werror", "-f", "elf64", source, "-o", obj], cwd=ROOT, check=True)
        subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", obj, "-o", library], check=True)
        cls.lib = c.CDLL(str(library))
        cls.ok = c.c_ubyte.in_dll(cls.lib, "files_ok")
        cls.text = (c.c_char * 2049).in_dll(cls.lib, "files_text")

    def setUp(self):
        self.callbacks = []
        self.events = []
        self.data = b"abc\r\ndef\rghi\t\x1b\x80\x7f"
        self.entries = [info(".", True), info("..", True), info("notes", True), info("readme.txt")]
        self.fault = None
        self.bs = (U64 * 40)()
        self.root = (U64 * 9)()
        self.child = (U64 * 9)()
        self.boot, self.external, self.internal = (U64 * 2)(), (U64 * 2)(), (U64 * 2)()
        self.volumes = {1: self.boot, 2: self.internal, 3: self.external, 7: self.external}
        self.paths = {
            1: PCI + USB + END,          # boot, do not duplicate
            2: PCI + END,                # internal drive
            3: PCI + USB + END,          # second USB
            4: USB + b"\x01\x01\0\0",  # malformed node after USB
            5: USB + b"\x7f\x01\x04\0" + END,  # multiple instances
            6: PCI * 64 + USB + END,     # excessive depth
            7: PCI + USB + END,          # duplicate SFS
            8: END,                      # empty device path
            9: b"\x03\x05\x04\0" + END,  # malformed USB node
            10: b"\x00\x01\x04\0" + END,  # invalid device type
            11: b"\x03\x01\x02\0" + END,  # short node
        }
        self.handles = (U64 * len(self.paths))(*self.paths)
        self.loaded_image = (U64 * 4)(0, 0, 0, 1)
        U64.in_dll(self.lib, "loaded_image").value = ADDR(self.loaded_image)
        U64.in_dll(self.lib, "bs").value = ADDR(self.bs)
        U64.in_dll(self.lib, "sfs").value = ADDR(self.boot)

        def bind(table, slot, method, *args):
            fn = c.CFUNCTYPE(U64, *args)(method)
            self.callbacks.append(fn)
            table[slot // 8] = c.cast(fn, c.c_void_p).value

        bind(self.bs, 312, self.locate, U64, U64, U64, OUT, OUT)
        bind(self.bs, 152, self.protocol, U64, U64, OUT)
        bind(self.bs, 72, self.free, U64)
        for volume in self.boot, self.external, self.internal:
            bind(volume, 8, self.open_volume, U64, OUT)
        bind(self.root, 8, self.open_child, U64, OUT, U64, U64, U64)
        bind(self.child, 64, self.get_info, U64, U64, OUT, U64)
        for table in self.root, self.child:
            bind(table, 16, self.close, U64)
            bind(table, 32, self.read, U64, OUT, U64)
        self.result("volumes")
        self.events.clear()

    def guid(self, name):
        return ADDR(U64.in_dll(self.lib, name))

    def locate(self, search, guid, key, count, handles):
        self.events.append(("locate", search, guid, key))
        count[0], handles[0] = len(self.handles), ADDR(self.handles)
        return 0

    def protocol(self, handle, guid, output):
        if not self.paths.get(handle):
            return 1
        if guid == self.guid("files_dp_guid"):
            output[0] = c.cast(self.paths[handle], c.c_void_p).value
        elif guid == self.guid("sfs_guid"):
            self.events.append(("sfs", handle))
            if handle not in self.volumes:
                return 1
            output[0] = ADDR(self.volumes[handle])
            if self.fault == "changed sfs":
                output[0] = ADDR(self.external)
            if self.fault == "failed sfs":
                return 1
        else:
            return 1
        return 0

    def free(self, handles):
        self.events.append(("free", handles))
        return 0

    def open_volume(self, this, output):
        self.events.append(("volume", this))
        output[0] = 0 if self.fault == "null volume" else ADDR(self.root)
        self.directory, self.pos = True, 0
        return 0

    def open_child(self, this, output, path, mode, attrs):
        name = c.string_at(path, 514).decode("utf-16-le").split("\0")[0]
        self.events.append(("open", name, mode, attrs))
        self.directory = name == "\\notes"
        output[0] = 0 if self.fault == "null child" else ADDR(self.child)
        return int(name == "\\missing")

    def get_info(self, this, guid, count, buf):
        record = info("item", self.directory, len(self.data))
        if guid != self.guid("file_info_guid") or count[0] < len(record):
            return 1
        c.memmove(buf, record, len(record))
        count[0] = 8 if self.fault == "short info" else len(record)
        return 0

    def read(self, this, count, buf):
        if self.directory:
            chunk = self.entries[self.pos] if self.pos < len(self.entries) else b""
            self.pos += 1
        else:
            chunk = self.data[self.pos:self.pos + min(count[0], 7)]  # force short reads
            self.pos += len(chunk)
        if len(chunk) > count[0]:
            return 1
        c.memmove(buf, chunk, len(chunk))
        if self.fault == "overflow":
            count[0] += 1
        else:
            count[0] = 0 if self.fault == "stall" else len(chunk)
        return 0

    def close(self, this):
        self.events.append(("close", this))
        return 0

    def result(self, command, path=None, ok=True):
        args = [] if path is None else [path]
        n = getattr(self.lib, "files_" + command)(*args)
        result = self.text.value
        self.assertEqual(len(result), n)
        self.assertLessEqual(n, 2048)
        self.assertTrue(all(b == 10 or 32 <= b <= 126 for b in result))
        self.assertEqual(self.ok.value, ok, result)
        return result

    def test_volume_filter(self):
        self.assertEqual(self.result("volumes"), b"0: boot USB\n1: USB volume\nD0: non-USB volume\n")
        self.assertEqual(self.events, [
            ("locate", 2, self.guid("sfs_guid"), 0),
            ("sfs", 2), ("sfs", 3), ("sfs", 7), ("free", ADDR(self.handles)),
        ])
        self.result("list", b"1:/")
        self.assertIn(("volume", ADDR(self.external)), self.events)
        self.events.clear()
        self.paths[3] = PCI + END
        self.result("read", b"1:/file", False)
        self.result("list", b"2:/", False)
        self.assertEqual(self.events, [("sfs", 3)])

    def test_explicit_non_usb(self):
        for command, path in (("list", b"D0:/"), ("read", b"d0:/notes/my file.txt"),
                              ("read", b"D0:\\other.txt")):
            self.events.clear()
            self.result(command, path)
            self.assertEqual(self.events[:2], [("sfs", 2), ("volume", ADDR(self.internal))])
            if command == "read":
                self.assertEqual(self.events[2][2:], (1, 0))
        self.events.clear()
        self.result("read", b"D0/notes")
        self.assertIn(("volume", ADDR(self.boot)), self.events)
        self.events.clear()
        for path in b"D:/", b"D0:", b"D0:test", b"D00:/", b"D10:/", b"D0://", b"d0:/../bad", b"D1:/":
            self.result("list", path, False)
        self.assertEqual(self.events, [])
        self.paths[2] = PCI + PCI + END  # handle and SFS address reused
        self.result("read", b"D0:/file", False)
        self.assertEqual(self.events, [("sfs", 2)])
        self.paths[2] = PCI + END
        self.volumes[2] = self.external
        self.result("list", b"D0:/", False)
        self.assertEqual(self.events, [("sfs", 2), ("sfs", 2)])

    def test_slot_limits(self):
        for handle in range(20, 44):
            volume = (U64 * 2)()
            volume[1] = self.boot[1]
            self.volumes[handle] = volume
            self.paths[handle] = PCI[:-1] + bytes([handle]) + (USB if handle % 2 else b"") + END
        self.handles = (U64 * len(self.paths))(*self.paths)
        self.result("list", b"D1:/", False)  # new drives require a refresh
        listing = self.result("volumes")
        self.assertEqual(len(listing.splitlines()), 20)
        self.assertIn(b"9: USB volume\n", listing)
        self.assertTrue(listing.endswith(b"D9: non-USB volume\n"))
        self.result("list", b"D9:/")
        self.assertIn(("volume", ADDR(self.volumes[36])), self.events)
        self.result("list", b"9:/")
        self.assertIn(("volume", ADDR(self.volumes[35])), self.events)

    def test_directory(self):
        for path in b"", b"/", b"0:/", b"\\notes\\", b"1:/notes/":
            self.assertEqual(self.result("list", path), b"notes/\nreadme.txt\n")
        self.entries = []
        self.assertEqual(self.result("list", b"notes"), b"[empty directory]")
        self.entries = [info("a\x1b\u263a" + "X" * 252)] * 12
        listing = self.result("list", b"/")
        self.assertTrue(listing.startswith(b"a??X"))
        self.assertTrue(listing.endswith(b"\n[truncated]"))
        self.entries = [info(".")] * 300
        self.assertIn(b"[truncated]", self.result("list", b""))
        self.assertEqual(self.pos, 256)
        for entry in info("unt")[:-2], info("unt")[:-2] + b"ab", info(""):
            self.entries = [entry]
            self.result("list", b"/", False)

    def test_boot_revalidation(self):
        for fault in "changed sfs", "failed sfs":
            self.fault = fault
            self.result("list", b"0:/", False)
            self.result("read", b"x", False)
            self.assertEqual(self.events, [("sfs", 1), ("sfs", 1)])
            self.events.clear()
        self.fault = None
        self.paths[1] = None
        self.result("list", b"", False)
        self.loaded_image[3] = 0
        self.result("read", b"x", False)
        U64.in_dll(self.lib, "loaded_image").value = 0
        self.result("list", b"0:/", False)
        self.assertEqual(self.events, [])

    def test_read(self):
        self.assertEqual(self.result("read", b"notes/my file.txt"), b"abc\ndef\nghi ???")
        self.assertEqual(self.events, [
            ("sfs", 1), ("volume", ADDR(self.boot)), ("open", "\\notes\\my file.txt", 1, 0),
            ("close", ADDR(self.child)), ("close", ADDR(self.root)),
        ])
        self.data = b""
        self.assertEqual(self.result("read", b"x"), b"[empty file]")
        self.data = b"x" * 2048
        self.assertEqual(self.result("read", b"x"), self.data)
        self.data += b"y" * 32
        self.assertEqual(self.result("read", b"x"), b"x" * 2036 + b"\n[truncated]")
        self.assertEqual(self.pos, 2048)
        self.data = b"abc\0def"
        self.assertIn(b"Binary", self.result("read", b"x", False))

    def test_errors(self):
        for path in b".", b"..", b"a/../b", b"/./x", b"//x", b"x//y", b"1:x", b"10:/x", \
                b"c:\\x", b"x*", b"a\x1b", b"x ", b"x" * 256, b"x\x80", b"abc./x", \
                b" x", b"/ x", b"1:/ x", b"foo/ bar", b"foo\\ bar", b"foo /bar":
            self.result("list", path, False)
        for path in b"", b"/", b"1:/", b"x/":
            self.result("read", path, False)
        self.assertEqual(self.events, [])
        self.result("read", b"missing", False)
        self.assertEqual(self.events[-1], ("close", ADDR(self.root)))
        self.result("read", b"notes", False)
        self.result("list", b"file", False)
        for fault in "null volume", "null child":
            self.fault = fault
            self.result("read", b"file", False)
        for fault in "stall", "overflow", "short info":
            self.fault = fault
            self.result("read", b"file", False)
            self.assertEqual(self.events[-2:], [("close", ADDR(self.child)), ("close", ADDR(self.root))])


if __name__ == "__main__":
    unittest.main()
