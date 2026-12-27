import hashlib
"""Arpeggios: synthetic .arp files and indexes built from the layout in perfconv/arp.py."""
import io
import json
import os
import struct
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout

from perfconv import arp, cli, oscairn, pfm
from tests import fixtures as fx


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
            cfg = config(0)  # a track whose events end two bytes into a note
            cut = chunk(b"ATr2", struct.pack(">I", len(cfg)) + cfg + vlq(0) + bytes([0x91, 1, 64]))
            with open(os.path.join(usr, "010006-Arpeggio.arp"), "wb") as f:
                f.write(arp_file("Cut", [cut]))
            with open(os.path.join(tmp, "f", "arpeggio.cfg"), "wb") as f:
                f.write(index_file([(2, "0", "Listed Name")]))
            lib = arp.Library(fac, usr)
            name, text, problems = lib.get(2)
            self.assertEqual((name, problems), ("Listed Name", []))
            self.assertTrue(text.startswith("oscairn-phrase 1\n"))
            self.assertIn("is not on this machine", lib.get(3)[2][0])
            self.assertIn("unreadable", lib.get(12037)[2][0])
            self.assertIn("unreadable", lib.get(12038)[2][0])
            self.assertIn("not a preset, user or library number", lib.get(11000)[2][0])


class Convert(unittest.TestCase):
    def setUp(self):
        fx.stand_in_engines(self)
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.src, self.fac, self.usr = (os.path.join(t, d) for d in ("src", "fac/arpeggio", "usr/arpeggio"))
        for d in (self.src, self.fac, self.usr):
            os.makedirs(d)
        with open(os.path.join(self.fac, "000007-Arpeggio.arp"), "wb") as f:
            f.write(SIMPLE)
        with open(os.path.join(self.usr, "010005-Arpeggio.arp"), "wb") as f:
            f.write(arp_file("Mine", [track(config(0), [(0, note(1, 64, 30))])]))

    def tearDown(self):
        self.tmp.cleanup()

    def convert(self, perf, *extra):
        with open(os.path.join(self.src, "400001-Performance.pfm"), "wb") as f:
            f.write(pfm.write(perf))
        out = os.path.join(self.tmp.name, "out")
        with redirect_stdout(io.StringIO()):
            code = cli.main(["convert", self.src, "--out", out, "--plugin-dir", self.tmp.name, "--factory-arps", self.fac,
                            "--user-arps", self.usr, *extra])
        self.assertEqual(code, 0)
        return out

    def test_parts_get_the_arpeggiator_first_with_settings_and_phrases(self):
        fm, kit, plain = fx.part(2, "Lead"), fx.part(1, "Kit"), fx.part(2, "Plain")
        fx.set_values(fm, ("arp",), "part.arp", _={"Arp 1 Number": 7, "Arp 3 Number": 12037, "Arp 4 Number": 9,
                                                   "Arp Unit Multiply": 10, "Arp Octave Range": 66, "Arp Quantize Value": 7,
                                                   "Arp 3 Velocity Rate Offset": 100, "Arp Hold": 2})
        fx.set_values(fm, ("p2",), "part.p2", Swing=140)
        fx.set_values(fm, ("p1",), "part.p1", _={"Arp Fixed SD/BD": 1})
        fx.set_values(kit, ("arp",), "part.arp", _={"Arp 1 Number": 7})
        fx.set_values(kit, ("p1",), "part.p1", _={"Arp Fixed SD/BD": 1})
        fx.set_values(kit, ("p2",), "part.p2", _={"Note Limit Low": 36, "Note Limit High": 59, "Velocity Limit Low": 20})
        fx.set_values(kit, ("zone",), "part.zone", _={"Zone Octave Shift": 65, "Zone Note Limit Low": 24})
        perf = fx.performance(fm, kit, plain)
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Arpeggio Master Switch": 1})
        fx.set_values(perf["common"], ("c2",), "common.c2", _={"Unit Multiply": 6, "Swing Offset": 120})
        fx.set_values(perf["common"], ("arp",), "common.arp", _={"Arpeggio Select": 2, "Arpeggio Octave Range Offset": 66,
                                                                "Arpeggio Synchro Quantize Value": 7})
        out = self.convert(perf, "--waves", fx.write_waves(self.tmp.name, 5148))  # the kit's waveform
        lib = os.path.join(out, "library")
        folder = os.path.join(lib, "Performances", os.listdir(os.path.join(lib, "Performances"))[0])
        doc = json.load(open(os.path.join(folder, "performance.json")))
        lead, kit_part, plain_part = [p for p in doc["parts"] if p["input"]["kind"] != "bus"]
        nodes = {n["key"]: n for n in doc["nodes"]}
        a, engine = lead["chain"]
        self.assertEqual((nodes[a]["plugin"]["id"], nodes[a]["noteOutputs"], nodes[a]["outputs"], nodes[a]["role"]),
                         (arp.PLUGIN_ID, 1, [], "arpeggiator"))
        self.assertEqual(nodes[engine]["plugin"]["id"], "org.oscairn.fm")
        part_wires = [(w["kind"], w["from"], w["to"]) for w in doc["wires"] if w["part"] == lead["id"]]
        self.assertEqual(part_wires, [("notes", "input", a), ("notes", a, engine), ("audio", engine, "output")])
        # the sample part plays through the sample engine, after its arpeggio
        self.assertEqual([nodes[k]["plugin"]["id"] for k in kit_part["chain"]], [arp.PLUGIN_ID, "org.oscairn.sampler"])
        self.assertEqual(len(plain_part["chain"]), 1)  # no arpeggio, no arpeggiator
        state = open(os.path.join(folder, "nodes", a, "state", "state.clap")).read()
        params = dict(tuple(map(int, l.split()[1:])) for l in state.splitlines() if l.startswith("param "))
        P = arp.PARAMS
        self.assertEqual(params[P["Switch"]], 1)
        self.assertEqual(params[P["Hold"]], 2)
        self.assertEqual(params[P["Unit Multiply"]], 6)  # Common
        self.assertEqual(params[P["Quantize Value"]], 6)  # 480
        self.assertEqual(params[P["Swing"]], 4)  # +12 part, -8 Common
        self.assertEqual(params[P["Octave Range"]], 3)  # +2 and +2, limited
        self.assertEqual(params[P["Sync Quantize"]], 7)
        self.assertEqual(params[P["Slot"]], 2)
        self.assertEqual(params[P["Fixed SD/BD"]], 0)  # acts on Drum Parts only (measured)
        kit_state = open(os.path.join(folder, "nodes", kit_part["chain"][0], "state", "state.clap")).read()
        self.assertIn("param %d 1\n" % P["Fixed SD/BD"], kit_state)
        # The kit's note limits act on what its arpeggio plays: on the wire after it, not at its input.
        kit_wires = {(w["from"], w["to"]): w["zones"] for w in doc["wires"] if w["part"] == kit_part["id"] and w["kind"] == "notes"}
        self.assertEqual([z["keys"] for z in kit_wires[tuple(kit_part["chain"])]], [[36, 59]])
        self.assertEqual([z["transpose"] for z in kit_wires[tuple(kit_part["chain"])]], [0])
        # Its Zone acts on the keys played, before its arpeggio.
        self.assertEqual([(z["keys"], round(z["velocities"][0] * 127), z["transpose"]) for z in kit_part["input"]["zones"]],
                         [([24, 127], 20, 12)])
        self.assertEqual(params[arp.SLOT_VELOCITY + 2], -28)
        self.assertIn('slot 0 ', state)
        self.assertIn('name "Up Test"', state)
        self.assertIn('slot 2 ', state)
        self.assertIn('name "Mine"', state)
        self.assertNotIn("slot 3 ", state)  # preset 9 is not there: reported
        rep = json.load(open(os.path.join(out, "report.json")))["performances"][0]["parts"][0]
        notes = {(i["status"], i["param"]): i.get("note", "") for i in rep["items"]}
        self.assertIn("not on this machine", notes[("dropped", "Arp 4 Number")])
        self.assertIn("limited", notes[("approximated", "Arp Octave Range")])
        self.assertNotIn("Arp Fixed SD/BD", {param for _, param in notes})  # a no-op outside Drum Parts, as on the source
        self.assertTrue(rep["target"].endswith("with the arpeggiator"))
        # Phrases are assets the archive carries, referenced by the node.
        refs = nodes[a]["assets"]
        self.assertEqual(len(refs), 2)
        _, files = oscairn.read_archive(os.path.join(out, "Converted Performances.olib"))
        for r in refs:
            # optional: the arpeggiator plays its embedded copy when the asset is missing
            self.assertIs(r["optional"], True)
            self.assertTrue(any(ln.startswith("asset ") and ln.endswith(f" user {r['sha256']} {r['path']}")
                                for ln in state.splitlines()))
            self.assertIn("Assets/" + r["path"], files)
            self.assertTrue(files["Assets/" + r["path"]].startswith(b"oscairn-phrase 1\n"))
        sound = [s for s in os.listdir(os.path.join(lib, "Sounds")) if s.startswith("Lead")][0]
        sdoc = json.load(open(os.path.join(lib, "Sounds", sound, "sound.json")))
        self.assertEqual([n["plugin"]["id"] for n in sdoc["nodes"]], [arp.PLUGIN_ID, "org.oscairn.fm"])
        self.assertEqual(sdoc["part"]["chain"], ["node-1", "node-2"])

    def test_master_switch_is_one_performance_control_on_every_arpeggiator(self):
        parts = [fx.part(2, "Lead"), fx.part(2, "Pad"), fx.part(2, "Plain")]
        for q in parts[:2]:
            fx.set_values(q, ("arp",), "part.arp", _={"Arp 1 Number": 7})
        perf = fx.performance(*parts)  # the Common master switch is off by default
        out = self.convert(perf)
        lib = os.path.join(out, "library", "Performances")
        folder = os.path.join(lib, os.listdir(lib)[0])
        doc = json.load(open(os.path.join(folder, "performance.json")))
        keys = [p["chain"][0] for p in doc["parts"][:2]]
        for k in keys:  # the part's own switch is the part's: the master switch is not folded into it
            state = open(os.path.join(folder, "nodes", k, "state", "state.clap")).read()
            self.assertIn("param %d 1\n" % arp.PARAMS["Switch"], state)
            self.assertIn("param %d 0\n" % arp.PARAMS["Performance Arp Switch"], state)
        ctl = [x for x in doc["controls"] if x["name"] == "Arpeggio"]
        self.assertEqual(len(ctl), 1)
        self.assertEqual((ctl[0]["part"], ctl[0]["value"]), (0, 0.0))
        self.assertEqual([(t["kind"], t["node"], t["param"], t["start"], t["end"], t["relative"]) for t in ctl[0]["targets"]],
                         [("parameter", k, arp.PARAMS["Performance Arp Switch"], 0.0, 1.0, False) for k in keys])
        rep = json.load(open(os.path.join(out, "report.json")))["performances"][0]["parts"][0]
        self.assertFalse(any(i["param"] == "Arpeggio Master Switch" for i in rep["items"]))

    def test_swing_sum_is_not_limited_at_120(self):
        # measured on the reference: a Part swing of 120 plus a Common offset of +47 swings 167 ticks
        fm = fx.part(2, "Lead")
        fx.set_values(fm, ("arp",), "part.arp", _={"Arp 1 Number": 7})
        fx.set_values(fm, ("p2",), "part.p2", Swing=128 + 120)
        perf = fx.performance(fm)
        fx.set_values(perf["common"], ("c2",), "common.c2", _={"Swing Offset": 128 + 47})
        out = self.convert(perf)
        lib = os.path.join(out, "library", "Performances")
        folder = os.path.join(lib, os.listdir(lib)[0])
        doc = json.load(open(os.path.join(folder, "performance.json")))
        state = open(os.path.join(folder, "nodes", doc["parts"][0]["chain"][0], "state", "state.clap")).read()
        self.assertIn("param %d 167\n" % arp.PARAMS["Swing"], state)
        rep = json.load(open(os.path.join(out, "report.json")))["performances"][0]["parts"][0]
        self.assertFalse(any(i["param"] == "Swing" and i["status"] == "approximated" for i in rep["items"]))

    def test_measured_rate_and_quantize_sums_clamp_without_approximated(self):
        # measured on the reference (oscairn/arpeggiator#4): Velocity Rate, Gate Rate and Quantize Strength
        # sums clamp at the end of their range (200, 200, 100)
        fm = fx.part(2, "Lead")
        fx.set_values(fm, ("arp",), "part.arp", _={"Arp 1 Number": 7, "Arp Quantize Strength": 100,
                                                   "Arp Velocity Rate": 200, "Arp Gate Time Rate": 200})
        perf = fx.performance(fm)
        fx.set_values(perf["common"], ("arp",), "common.arp", _={
            "Arpeggio Quantize Strength Offset": 128 + 50,
            "Arpeggio Velocity Rate Offset": 128 + 40,
            "Arpeggio Gate Time Rate Offset": 128 + 35,
        })
        out = self.convert(perf)
        lib = os.path.join(out, "library", "Performances")
        folder = os.path.join(lib, os.listdir(lib)[0])
        doc = json.load(open(os.path.join(folder, "performance.json")))
        state = open(os.path.join(folder, "nodes", doc["parts"][0]["chain"][0], "state", "state.clap")).read()
        self.assertIn("param %d 100\n" % arp.PARAMS["Quantize Strength"], state)
        self.assertIn("param %d 200\n" % arp.PARAMS["Velocity Rate"], state)
        self.assertIn("param %d 200\n" % arp.PARAMS["Gate Rate"], state)
        rep = json.load(open(os.path.join(out, "report.json")))["performances"][0]["parts"][0]
        for param in ("Arp Quantize Strength", "Arp Velocity Rate", "Arp Gate Time Rate"):
            self.assertFalse(any(i["param"] == param and i["status"] == "approximated" for i in rep["items"]), param)

    def test_no_arpeggiator_no_arpeggio_control(self):
        out = self.convert(fx.performance(fx.part(2, "Plain")))
        lib = os.path.join(out, "library", "Performances")
        doc = json.load(open(os.path.join(lib, os.listdir(lib)[0], "performance.json")))
        self.assertFalse([x for x in doc["controls"] if x["name"] == "Arpeggio"])

    def test_no_arps_leaves_them_out(self):
        fm = fx.part(2, "Lead")
        fx.set_values(fm, ("arp",), "part.arp", _={"Arp 1 Number": 7})
        out = self.convert(fx.performance(fm), "--no-arps")
        lib = os.path.join(out, "library", "Performances")
        doc = json.load(open(os.path.join(lib, os.listdir(lib)[0], "performance.json")))
        self.assertEqual(len(doc["parts"][0]["chain"]), 1)


class State(unittest.TestCase):
    def test_state_text(self):
        h = hashlib.sha256(b"x\n").hexdigest()
        self.assertEqual(arp.state({2: 1, 1: 0}, {3: ("My Arp", "x\n")}),
                         "oscairn-arpeggiator 1\nparam 1 0\nparam 2 1\n"
                         f"asset 3 user {h} {h[:16]}/My Arp.ophr\nslot 3 2\nx\n\n")
