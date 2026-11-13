import json
import os
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO

from perfconv import cli, liveset, pfm
from tests import fixtures as fx


def build(slots, page_names=("Set A",), bank="Test Bank"):
    """A synthetic Live Set file: {(page, slot): (name, color, msb, lsb, number, volume)} are switched on."""
    d = bytearray(liveset.SIZE)
    d[:4] = b"\0\x01Je"
    d[4:4 + len(bank)] = bank.encode()
    for p in range(16):
        base = 25 + p * liveset.PAGE_SIZE
        name = (page_names[p] if p < len(page_names) else f"Live Set Page {p + 1}").encode()
        d[base:base + len(name)] = name
        for s in range(16):
            o = base + 21 + s * liveset.SLOT_SIZE
            nm, color, msb, lsb, num, vol = slots.get((p, s), ("", 0, 0, 0, 0, 100))
            d[o:o + len(nm)] = nm.encode()
            d[o + 21:o + 39] = struct.pack("<9H", color, msb, lsb, num, vol, (p, s) in slots, 0, 0, 32)
    return bytes(d)


class LiveSet(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = os.path.join(self.tmp.name, "user")
        os.makedirs(self.user)
        self.data = build({(0, 0): ("Opener", 4, 66, 1, 2, 77), (1, 15): ("", 1, 65, 0, 5, 100),
                           (1, 0): ("", 0, 66, 0, 9, 90)})

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse(self):
        ls = liveset.parse(self.data)
        self.assertEqual((ls["name"], len(ls["pages"])), ("Test Bank", 16))
        self.assertEqual([p["name"] for p in ls["pages"][:3]], ["Set A", "Live Set Page 2", "Live Set Page 3"])
        s = ls["pages"][0]["slots"][0]
        self.assertEqual((s["slot"], s["name"], s["colorName"], s["bankMsb"], s["bankLsb"], s["number"], s["volume"],
                          s["on"], s["type"]), (1, "Opener", "Blue", 66, 1, 2, 77, True, "Performance"))
        self.assertEqual(liveset.locate(s), ("user", 130))
        self.assertFalse(ls["pages"][0]["slots"][1]["on"])
        self.assertEqual(sum(s["on"] for p in ls["pages"] for s in p["slots"]), 3)

    def test_rejects_other_files(self):
        with self.assertRaises(ValueError):
            liveset.parse(self.data[:-1])

    def test_resolve(self):
        with open(os.path.join(self.user, "400102-Performance.pfm"), "wb") as f:  # user LSB 1, number 2: index 130
            f.write(pfm.write(fx.performance(fx.part(0), name="Opener Perf")))
        ls = liveset.resolve(liveset.parse(self.data), self.user)
        refs = [s["performance"] for p in ls["pages"] for s in p["slots"] if "performance" in s]
        self.assertEqual([(r["bank"], r["index"], os.path.basename(r["file"] or ""), r["name"]) for r in refs],
                         [("user", 130, "400102-Performance.pfm", "Opener Perf"), ("user", 9, "", None),
                          ("preset", 5, "", None)])

    def test_cli(self):
        path = os.path.join(self.tmp.name, "010000-LiveSet.lst")
        with open(path, "wb") as f:
            f.write(self.data)
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["liveset", path, "--performances", self.user, "--factory", self.user]), 0)
        self.assertEqual(json.loads(out.getvalue())["pages"][0]["name"], "Set A")
