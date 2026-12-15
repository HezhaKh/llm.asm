"""Check the assembled SNP selection table without booting or touching a NIC."""
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
INTEL = (0x15398086, b"I211-AT (SNP)")
REALTEK = (0x812510EC, b"RTL8125 (SNP)")


def assemble(source, flags):
    with tempfile.TemporaryDirectory() as work:
        binary = Path(work) / "out.bin"
        subprocess.run(["nasm", "-Werror", *flags, "-f", "bin", source, "-o", binary],
                       cwd=ROOT, check=True)
        return binary.read_bytes()


class X570ESnp(unittest.TestCase):
    def read_table(self, *flags):
        table = assemble("drivers/net_snp/pci_ids.inc", flags)
        image = assemble("bmnet.asm", flags)
        offset = image.index(table)
        if "-DX570E" in flags:
            # In bmnet the first SNP GUID follows the PCI table in .data.
            data = image.index(b".data\0\0\0")
            size, start = struct.unpack_from("<II", image, data + 16)
            self.assertGreaterEqual(offset, start)
            self.assertLessEqual(offset + len(table), start + size)
        result = []
        for offset in range(0, len(table), 16):
            pci_id, bar, name, ops = struct.unpack_from("<IIII", table, offset)
            self.assertEqual((bar, ops), (0, 0))
            if not pci_id:
                self.assertEqual(name, 0)
                return result
            result.append((pci_id, table[name:table.index(b"\0", name)]))
        self.fail("SNP table has no terminator")

    def test_board_priorities(self):
        stock = self.read_table()
        self.assertTrue({INTEL[0], REALTEK[0]}.isdisjoint(row[0] for row in stock))
        self.assertEqual(self.read_table("-DX570E_RTL_FIRST"), stock)
        self.assertEqual(self.read_table("-DX570E"), [INTEL, REALTEK] + stock)
        self.assertEqual(self.read_table("-DX570E", "-DX570E_RTL_FIRST"),
                         [REALTEK, INTEL] + stock)


if __name__ == "__main__":
    unittest.main()
