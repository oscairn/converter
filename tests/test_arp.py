"""Arpeggios: synthetic .arp files and indexes built from the layout in perfconv/arp.py."""
import os
import struct
import tempfile
import unittest

from perfconv import arp


def chunk(kind, data):
    return kind + struct.pack(">I", len(data)) + data


def vlq(v):
    out = [v & 0x7F]
    v >>= 7
    while v:
        out.append(0x80 | v & 0x7F)
        v >>= 7
    return bytes(reversed(out))


def config(mode, keys=0, accent=0, held=(1, 128), lift=255, template=(), key=60, randomize=(), v2=True,
           roots=0xFFF, types=0x7FFFFFFFF, style=(0, 2), source_range=(0, 127), rules=((0, 0, 0, 6, 0, 127, 1),) * 3):
    c = bytes([accent, keys, held[0], held[1], mode, lift, 0, 255]) + struct.pack(">H", roots) + types.to_bytes(5, "big")
    c += bytes(style)
    c += bytes(source_range) + b"".join(bytes(r) for r in rules) + b"\0" if v2 else bytes(rules[0])
    c += bytes([key, len(template)]) + b"".join(bytes(t) for t in template)
    c += bytes([len(randomize)]) + b"".join(bytes(w) for w in randomize)
    return c


def track(cfg, events, v2=True):
    """events: [(delta, status bytes...)] as raw bytes after the delta."""
    body = b"".join(vlq(d) + bytes(e) for d, e in events) + vlq(0) + b"\xff\x2f\x00"
    return chunk(b"ATr2" if v2 else b"ATrk", struct.pack(">I", len(cfg)) + cfg + body)


def note(pos, vel, gate):
    return bytes([0x91, pos, vel, 0]) + vlq(gate)


def arp_file(name, tracks, length=1920, meter=(4, 2), accent=False, sfx=(), ppq=480):
    r = bytearray(26)
    r[11:15] = length.to_bytes(4, "big")
    r[17], r[18] = meter
    r[24] = 3 if accent else 0
    r[25] = len(sfx)
    for s in sfx:
        r += bytes(s[:4]) + s[4].to_bytes(4, "big") + s[5].to_bytes(4, "big")
    n = name.encode()
    head = chunk(b"PHhd", b"\0\0\0\0" + struct.pack(">H", ppq) + bytes(16))
    return head + b"".join(tracks) + chunk(b"ARPa", struct.pack(">I", len(n)) + n + b"\0" + bytes(r)) + chunk(b"TRKa", bytes(4))


def index_file(entries):
    body = b"".join(chunk(b"Entr", num.to_bytes(4, "big") + bytes(15) + f"{cat}:{name}".encode() + b"\0")
                    for num, cat, name in entries)
    return b"PChd" + struct.pack(">II", 4, len(entries)) + body


SIMPLE = arp_file("Up Test", [track(config(6), [(0, note(0, 100, 60)), (120, note(0, 90, 60))])])


class Numbers(unittest.TestCase):
    def test_numbers_find_their_files(self):
        self.assertIsNone(arp.locate(0))
        self.assertEqual(arp.locate(1), ("preset", 1))
        self.assertEqual(arp.locate(10922), ("preset", 10922))
        self.assertIsNone(arp.locate(10923))
        self.assertEqual(arp.locate(12037), ("user", 0x010005))
        self.assertEqual(arp.locate(12288), ("user", 0x020000))  # Library 1
        self.assertEqual(arp.locate(15360), ("user", 0x0E0000))  # Library 13
        self.assertEqual(arp.locate(16382), ("user", 0x1100FE))
        self.assertEqual(arp.locate(16383, 0), ("user", 0x1100FF))  # Library 16, 256th
        self.assertEqual(arp.locate(16383, 1), ("user", 0x120000))  # Library 17
        self.assertEqual(arp.locate(16383, 257), ("user", 0x130000))  # Library 18
        self.assertEqual(arp.locate(16383, 2048), ("user", 0x1900FF))  # Library 24, 256th
        self.assertIsNone(arp.locate(16383, 2049))
        self.assertEqual(arp.file_name(0x0E0000), "0E0000-Arpeggio.arp")


class Phrases(unittest.TestCase):
    def test_a_walker(self):
        text, problems = arp.phrase(arp.read(SIMPLE))
        self.assertEqual(text, 'oscairn-phrase 1\nname "Up Test"\nppq 480\nlength 1920\nmeter 4 4\n'
                               "track\n  select up\n  note 0 p0 v100 g60\n  note 120 p0 v90 g60\nend\n")
        self.assertEqual(problems, [])

    def test_every_track_setting(self):
        t1 = track(config(2, v2=False, keys=2, accent=1, held=(2, 3), lift=3, template=((64, 1), (36, 0)), key=60,
                          randomize=((60, 72, 1, 127, 0xFE, 2, 0xF6, 10),), roots=0x00F, types=0x1),
                   [(0, note(0x12, 100, 60)), (10, note(0x51, 80, 0xFFFFFFFF)), (10, note(0, 0, 5)),
                    (0, (0xB0, 1, 64)), (5, (0xE0, 0, 0x40)), (0, (0xD0, 7)), (0, (0xB2, 1, 2, 3, 4)),
                    (0, (0x99, 1, 2, 3, 4, 5, 6, 30)), (2000, note(0, 100, 10))], v2=False)
        t2 = track(config(23, keys=1), [(0, note(1, 50, 10))])
        t3 = track(config(26, style=(14, 40), source_range=(40, 90), rules=((0, 3, 1, 7, 0, 127, 2), (1, 12, 0, 6, 36, 96, 9),
                                                                            (2, 0, 0, 6, 0, 127, 1))), [(0, note(64, 70, 30))])
        t4 = track(config(27), [(0, note(0, 100, 10))])
        a = arp.read(arp_file("Many", [t1, t2, t3, t4], length=960, meter=(3, 3), accent=True, sfx=((60, 72, 10, 100, 0, 3),)))
        text, problems = arp.phrase(a)
        self.assertEqual(text.splitlines(), [
            "oscairn-phrase 1", 'name "Many"', "ppq 480", "length 960", "meter 3 8",
            "sfx 60 72 10 100 1",
            "track", "  select index-first", "  keys template+held", "  accent", "  held 2 3", "  lift 3",
            "  template 60 c64 a36", "  randomize 60 72 1 127 -2 2 -10 10", "  chords 0x00f 0x000000001",
            "  note 0 p2+1 v100 g60", "  note 10 p1-3 v80 g1", "  cc 20 1 64", "  bend 25 0", "  pressure 25 7", "end",
            "track", "  select random", "  keys template+upper", "  octaves 2", "  note 0 p1 v50 g10", "end",
            "track", "  select style", "  style 2 34", "  style-range 40 90", "  rule low 0 3 1 7 0 127 2",
            "  rule mid 1 10 0 6 36 96 4", "  rule high 2 0 0 6 0 127 1", "  note 0 k64 v70 g30", "end"])
        self.assertEqual(problems, ["event B2 skipped", "negative gate played as one tick", "random-SFX second value 3 ignored",
                                    "recorded-note event 99 not converted", "style track: transposition approximated",
                                    "track mode 27 plays nothing; left out"])

    def test_broken_files_are_refused(self):
        for data in (SIMPLE[:-3], SIMPLE[:40], b"PHhd\0\0\0\x02xx"):
            with self.assertRaises((arp.FormatError, struct.error, IndexError)):
                arp.read(data)

    def test_the_index_names_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "arpeggio.cfg")
            with open(path, "wb") as f:
                f.write(index_file([(1, "0", "First"), (0x010005, "271", "Mine")]))
            self.assertEqual(arp.read_index(path), {1: ("0", "First"), 0x010005: ("271", "Mine")})


class Library(unittest.TestCase):
    def test_numbers_give_phrases_or_say_why_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            fac, usr = os.path.join(tmp, "f", "arpeggio"), os.path.join(tmp, "u", "arpeggio")
            os.makedirs(fac)
            os.makedirs(usr)
            with open(os.path.join(fac, "000002-Arpeggio.arp"), "wb") as f:
                f.write(SIMPLE)
            with open(os.path.join(usr, "010005-Arpeggio.arp"), "wb") as f:
                f.write(b"junk")
            with open(os.path.join(tmp, "f", "arpeggio.cfg"), "wb") as f:
                f.write(index_file([(2, "0", "Listed Name")]))
            lib = arp.Library(fac, usr)
            name, text, problems = lib.get(2)
            self.assertEqual((name, problems), ("Listed Name", []))
            self.assertTrue(text.startswith("oscairn-phrase 1\n"))
            self.assertIn("is not on this machine", lib.get(3)[2][0])
            self.assertIn("unreadable", lib.get(12037)[2][0])
            self.assertIn("not a preset, user or library number", lib.get(11000)[2][0])
