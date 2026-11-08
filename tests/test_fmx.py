import unittest

from perfconv import fmx, pfm
from perfconv.report import Block
from tests import fixtures as fx


def section():
    return {"converted": 0, "items": []}


def convert(part, master=0):
    sec = section()
    pb = {k: Block(sec, "part." + k, part[k]) for k in ("p1", "p2", "p3", "lfo")}
    return fmx.convert(part["fmx"], pb, sec, master), sec


class Mapping(unittest.TestCase):
    def test_every_mapped_key_exists_in_the_layout(self):
        for block, rows in (("fmx.common", fmx.COMMON), ("fmx.filter", fmx.FILTER), ("fmx.op", fmx.OPERATOR),
                            ("part.p2", fmx.PART_P2), ("part.p3", fmx.PART_P3), ("part.lfo", fmx.PART_LFO)):
            keys = pfm.defaults(block)
            for key, _, _ in rows:
                self.assertIn(key, keys, f"{block}: {key}")

    def test_defaults_give_an_extended_sound_within_octet_ranges(self):
        values, sec = convert(fx.part(2))
        self.assertEqual(values[fmx.PROFILE], fmx.EXTENDED)
        self.assertEqual(values[40], 69)  # algorithm: stored 68 is number 69
        self.assertEqual(values[60], 18)  # Thru
        self.assertEqual(values[253], 2)
        self.assertEqual(values[254], -2)
        self.assertEqual(values[246], 0)  # macro centre "01 00" is 128
        self.assertEqual([i for i in sec["items"] if i["status"] == "approximated"], [])

    def test_filter_types_skip_the_unused_values(self):
        self.assertEqual(fmx.FILTER_TYPES[8], 8)
        self.assertEqual(fmx.FILTER_TYPES[10], 9)
        self.assertEqual(fmx.FILTER_TYPES[17], 16)
        self.assertEqual(fmx.FILTER_TYPES[19], 17)
        self.assertEqual(fmx.FILTER_TYPES[21], 18)
        self.assertNotIn(9, fmx.FILTER_TYPES)
        p = fx.part(2)
        fx.set_values(p, ("fmx", "filter"), "fmx.filter", Filter_Type=10, Filter_Cutoff_Frequency=500)
        values, _ = convert(p)
        self.assertEqual(values[60], 9)
        self.assertEqual(values[61], 500)

    def test_bipolar_offsets(self):
        p = fx.part(2)
        fx.set_values(p, ("fmx", "filter"), "fmx.filter", FEG_Attack_Level=128 + 40, FEG_Depth=64 - 10)
        fx.set_values(p, ("fmx", "op", 2, "op"), "fmx.op", Detune=15 - 3, _={"Level Velocity Sensitivity": 7 + 5})
        fx.set_values(p, ("fmx", "common"), "fmx.common", Algorithm_Number=0, FM_Depth=128 - 99)
        values, _ = convert(p)
        self.assertEqual(values[74], 40)
        self.assertEqual(values[78], -10)
        self.assertEqual(values[3034], -3)  # operator 3 detune
        self.assertEqual(values[3057], 5)
        self.assertEqual(values[40], 1)
        self.assertEqual(values[246], -99)

    def test_part_lfo_destinations(self):
        self.assertEqual(fmx.lfo_destination(70), 1)
        self.assertEqual(fmx.lfo_destination(78), 9)
        self.assertIsNone(fmx.lfo_destination(2))
        p = fx.part(2)
        fx.set_values(p, ("lfo",), "part.lfo", _={"LFO Destination 1": 72, "LFO Depth 1": 30,
                                                   "LFO Destination 2": 5, "LFO Depth 2": 10, "LFO Tempo Speed": 11})
        values, sec = convert(p)
        self.assertEqual(values[210], 3)
        self.assertEqual(values[211], 30)
        self.assertEqual(values[212], 0)
        self.assertEqual(values[204], 6)
        self.assertTrue(any(i["param"] == "LFO Destination 2" and i["status"] == "dropped" for i in sec["items"]))

    def test_portamento_needs_both_switches(self):
        p = fx.part(2)  # the part's switch is on by default
        self.assertEqual(convert(p, master=0)[0][257], 0)
        self.assertEqual(convert(p, master=1)[0][257], 1)

    def test_controller_sensitivity_is_reported(self):
        p = fx.part(2)
        fx.set_values(p, ("fmx", "op", 0, "op"), "fmx.op", _={"Pitch Controller Sensitivity": 10})
        _, sec = convert(p)
        self.assertTrue(any(i["param"] == "Pitch Controller Sensitivity" for i in sec["items"]))

    def test_out_of_range_values_are_clamped_and_reported(self):
        p = fx.part(2)
        fx.set_values(p, ("p3",), "part.p3", Note_Shift=127)
        sec = section()
        pb = {k: Block(sec, "part." + k, p[k]) for k in ("p1", "p2", "p3", "lfo")}
        values = fmx.convert(p["fmx"], pb, sec, 0, note_shift=100)  # 63 + 100
        self.assertEqual(values[244], 127)
        self.assertTrue(any(i["status"] == "approximated" and i["param"] == "244" for i in sec["items"]))


class State(unittest.TestCase):
    def test_patch_text(self):
        text = fmx.patch_text({5: 1, 61: 500, 130: 0.25}, "Brass")
        lines = text.splitlines()
        self.assertEqual(lines[0], "oscairn-fm-state 2")
        self.assertEqual(lines[1], "name " + b"Brass     ".hex())
        self.assertIn("p 5 1", lines)
        self.assertIn("p 130 0.25", lines)
        self.assertEqual(lines[2:], sorted(lines[2:], key=lambda l: int(l.split()[1])))

    def test_voice_name_is_ten_ascii_characters(self):
        self.assertEqual(fmx.voice_name("Électrique Piano"), " lectrique")

    def test_snapshot_counts_its_lines(self):
        snap = fmx.snapshot({5: 1, 61: 500}, "Brass", "Brass Part")
        lines = snap.splitlines()
        self.assertEqual(lines[0], "oscairn-fm-contexts 2")
        _, c, name, count = lines[1].split()
        self.assertEqual(c, "0")
        self.assertEqual(bytes.fromhex(name).decode(), "Brass Part")
        self.assertEqual(lines[2:2 + int(count)][0], "oscairn-fm-state 2")
        self.assertEqual(lines[2 + int(count)], "channels " + " ".join(["0"] * 16))


if __name__ == "__main__":
    unittest.main()


class PerformanceOffsets(unittest.TestCase):
    def test_performance_offsets_add_to_the_parts(self):
        from perfconv import performance
        from perfconv.waves import Waves
        q = fx.part(2)
        fx.set_values(q, ("p2",), "part.p2", _={"AEG Attack Time": 64 + 10, "Filter Cutoff Frequency": 64 + 60})
        perf = fx.performance(q)
        fx.set_values(perf, ("common", "c2"), "common.c2", _={"AEG Attack Time": 64 + 5, "Cutoff Frequency": 64 + 20,
                                                              "Resonance": 64 - 3})
        rep, (_, states), _, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []),
                                                    performance.Plugins(), None, None)
        text = states["node-1"].state
        values = {int(a): int(b) for a, b in (ln.split()[1:] for ln in text.splitlines() if ln.startswith("p "))}
        self.assertEqual(values[237], 15)
        self.assertEqual(values[242], 63)  # 60 + 20, held at the top of the range (reported)
        self.assertEqual(values[243], -3)
        self.assertIn("242", [i["param"] for i in rep.parts[0]["items"] if i["status"] == "approximated"])
        self.assertFalse([i for i in rep.items if i["param"] in ("AEG Attack Time", "Cutoff Frequency")])

    def test_reported_where_a_part_cannot_take_them(self):
        from perfconv import performance
        from perfconv.waves import Waves
        perf = fx.performance(fx.part(2), fx.part(3))
        fx.set_values(perf, ("common", "c2"), "common.c2", _={"Resonance": 64 - 3})
        rep, _, _, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), performance.Plugins(), None, None)
        self.assertEqual([(i["status"], i["param"]) for i in rep.items if i["param"] == "Resonance"], [("dropped", "Resonance")])

    def test_performance_note_shift_adds_and_ranges_reach_127(self):
        from perfconv import performance
        from perfconv.waves import Waves
        q, a = fx.part(2), fx.part(3)
        for x in (q, a):
            fx.set_values(x, ("p3",), "part.p3", _={"Note Shift": 64 + 40})
        fx.set_values(q, ("p3",), "part.p3", _={"Pitch Bend Range Upper": 64 + 30})
        perf = fx.performance(q, a)
        fx.set_values(perf, ("common", "c2"), "common.c2", _={"Performance Note Shift": 64 + 30})
        rep, (doc, states), _, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []),
                                                      performance.Plugins(), None, None)
        text = states["node-1"].state
        values = {int(x): int(y) for x, y in (ln.split()[1:] for ln in text.splitlines() if ln.startswith("p "))}
        self.assertEqual((values[244], values[253]), (70, 30))  # past the reference's 48 and 24, not clamped
        self.assertEqual(doc["parts"][1]["input"]["zones"][0]["transpose"], 70)
        self.assertFalse([i for i in rep.items if i["param"] == "Performance Note Shift"])
