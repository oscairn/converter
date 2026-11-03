import math
import unittest

from perfconv import levels, performance, pfm
from perfconv.waves import Waves
from tests import fixtures as fx


def convert(perf):
    rep, (doc, states), sounds, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []),
                                                       performance.Plugins(), None, None)
    return rep, doc, states, sounds


def octet_values(states, key="node-1"):
    text = states[key].state
    return {int(a): int(b) for a, b in (ln.split()[1:] for ln in text.splitlines() if ln.startswith("p "))}


def box(part, k, source, dest, ratio, bipolar=False, curve=(0, 0)):
    fx.set_values(part, ("ctrlbox", k), "part.ctrlbox", _={
        "Controller Set Switch": 1, "Controller Set Source": source, "Controller Set Destination": dest,
        "Controller Set Polarity": int(bipolar), "Controller Set Ratio": ratio + 128,
        "Controller Set Curve Bank": curve[0], "Controller Set Curve Type": curve[1]})


def apply(t, x):
    """Oscairn's MacroTarget::map for a linear target, as a fraction of the range."""
    if t["relative"]:
        return min(1, max(0, t["base"] + (x - 0.5) * (t["end"] - t["start"])))
    return min(1, max(0, t["start"] + (t["end"] - t["start"]) * x))


class Law(unittest.TestCase):
    def test_measured_law(self):
        # s x ratio x c(x), c = 2x unipolar, 2x - 1 bipolar, with s measured per destination: Part
        # Volume 1, an operator's level 0.75, the FM-X cutoff 8. Checked where it lands: the stored
        # knob position's effect in the converted state and level.
        x = 256 / 1023
        for bipolar, c in ((False, 2 * x), (True, 2 * x - 1)):
            p = fx.part(2)
            fx.set_values(p, ("fmx", "op", 0, "op"), "fmx.op", _={"Operator Level": 50})
            for n in range(1, 8):
                fx.set_values(p, ("fmx", "op", n, "sw"), "fmx.opsw", _={"Controller Set 1 Switch": 0})
            fx.set_values(p, ("fmx", "filter"), "fmx.filter", _={"Filter Cutoff Frequency": 500})
            fx.set_values(p, ("p2",), "part.p2", _={"Volume": 64, "Assignable Knob 1 Value": 256})
            box(p, 0, 8, 106, 20, bipolar)
            box(p, 1, 8, 102, 20, bipolar)
            box(p, 2, 8, 55, 20, bipolar)
            _, doc, states, _ = convert(fx.performance(p))
            v = octet_values(states)
            self.assertEqual(v[1051], round(50 + 0.75 * 20 * c))
            self.assertEqual(v[61], round(500 + 8 * 20 * c))
            self.assertAlmostEqual(doc["parts"][0]["level"], levels.part_level(round(64 + 20 * c), 127, 64)[0])


class OperatorLevel(unittest.TestCase):
    def setUp(self):
        self.part = fx.part(2)
        fx.set_values(self.part, ("fmx", "op", 0, "op"), "fmx.op", _={"Operator Level": 40})
        for n in range(1, 8):  # the box reaches operator 1 only
            fx.set_values(self.part, ("fmx", "op", n, "sw"), "fmx.opsw", _={"Controller Set 1 Switch": 0})

    def test_stored_knob_position_is_in_the_state(self):
        box(self.part, 0, 8, 106, 20)
        fx.set_values(self.part, ("p2",), "part.p2", _={"Assignable Knob 1 Value": 512})
        rep, doc, states, sounds = convert(fx.performance(self.part))
        v = octet_values(states)
        self.assertEqual(v[1051], round(40 + 0.75 * 20 * 2 * 512 / 1023))
        self.assertEqual(v[2051], 0)
        (c,) = doc["controls"]
        self.assertEqual((c["name"], c["part"]), ("Assign 1", 1))
        self.assertAlmostEqual(c["value"], 512 / 1023)
        (t,) = c["targets"]
        self.assertEqual((t["kind"], t["node"], t["param"], t["relative"]), ("parameter", "node-1", 1051, True))
        # moving the knob: the law, in Octet's 0..99
        for x in (0.0, 512 / 1023, 1.0):
            self.assertAlmostEqual(apply(t, x) * 99, min(99, 40 + 0.75 * 20 * 2 * x), places=6)
        self.assertEqual(doc["assignments"], [{"control": "knob:1", "kind": "control", "id": 1, "part": 1}])
        sdoc = sounds[0][0]
        self.assertEqual(sdoc["assignments"], [{"control": "knob:1", "kind": "control", "id": 1}])
        self.assertEqual(sdoc["controls"][0]["targets"][0]["node"], "node-1")

    def test_bipolar_mod_wheel_rests_at_minus_full(self):
        box(self.part, 0, 1, 106, 8, bipolar=True)
        _, doc, states, _ = convert(fx.performance(self.part))
        self.assertEqual(octet_values(states)[1051], 40 - 6)  # the wheel at 0: c = -1
        self.assertEqual(doc["assignments"][0]["control"], "wheel:2")
        t = doc["controls"][0]["targets"][0]
        self.assertAlmostEqual(apply(t, 1.0) * 99, 46)

    def test_unmeasured_destinations_and_sources_are_reported(self):
        box(self.part, 0, 8, 104, 20)  # feedback: no law yet
        box(self.part, 1, 2, 106, 20)  # aftertouch: no Oscairn control
        box(self.part, 2, 8, 106, 20, curve=(0, 2))
        rep, doc, _, _ = convert(fx.performance(self.part))
        items = [(i["status"], i["block"], i["param"]) for i in rep.parts[0]["items"] if "ctrlbox" in i["block"]]
        self.assertIn(("dropped", "part.ctrlbox[1]", "Controller Set Destination"), items)
        self.assertIn(("dropped", "part.ctrlbox[2]", "Controller Set Source"), items)
        self.assertIn(("approximated", "part.ctrlbox[3]", "Controller Set Curve Type"), items)


    def test_filter_cutoff(self):
        fx.set_values(self.part, ("fmx", "filter"), "fmx.filter", _={"Filter Cutoff Frequency": 500})
        box(self.part, 0, 8, 102, 16, bipolar=True)
        fx.set_values(self.part, ("p2",), "part.p2", _={"Assignable Knob 1 Value": 1023})
        _, doc, states, _ = convert(fx.performance(self.part))
        self.assertEqual(octet_values(states)[61], 500 + 8 * 16)
        t = doc["controls"][0]["targets"][0]
        self.assertAlmostEqual(apply(t, 0.0) * 1023, 500 - 8 * 16)


class PartVolume(unittest.TestCase):
    def test_a_part_faded_in_by_a_knob_starts_at_the_knob(self):
        p, q = fx.part(3), fx.part(2)
        fx.set_values(p, ("p2",), "part.p2", _={"Volume": 0, "Assignable Knob 1 Value": 256})
        fx.set_values(q, ("p2",), "part.p2", _={"Volume": 0, "Assignable Knob 1 Value": 0})
        box(p, 0, 8, 55, 64)
        box(q, 0, 8, 55, 64)
        _, doc, _, _ = convert(fx.performance(p, q))
        volume = round(64 * 2 * 256 / 1023)
        self.assertAlmostEqual(doc["parts"][0]["level"], levels.part_level(volume, 127, 64)[0])
        self.assertEqual(doc["parts"][1]["level"], 0.0)  # its knob at 0: silent until it moves
        t = doc["controls"][0]["targets"][0]
        self.assertEqual((t["kind"], t["part"]), ("partLevel", 1))
        self.assertEqual(t["start"], 0.0)
        self.assertAlmostEqual(t["end"], levels.part_level(127, 127, 64)[0])
        # Part Volume from 0 is a square law of the knob (40 log10(v / 127) dB): power 2 (RFC 0011)
        self.assertEqual(t["curve"]["kind"], "power")
        self.assertAlmostEqual(t["curve"]["exponent"], 2.0, delta=0.05)

    def test_a_part_volume_knob_from_a_level_is_a_level_curve(self):
        p = fx.part(3)
        fx.set_values(p, ("p2",), "part.p2", _={"Volume": 32, "Assignable Knob 1 Value": 0})
        box(p, 0, 8, 55, 40)
        _, doc, _, _ = convert(fx.performance(p))
        t = doc["controls"][0]["targets"][0]
        self.assertIn(t["curve"]["kind"], ("db", "power"))
        for x in (0.25, 0.5, 0.75):  # within 1 dB of the Part Volume law along the knob
            want = levels.part_level(round(32 + 80 * x), 127, 64)[0]
            c = t["curve"]
            shape = x ** c["exponent"] if c["kind"] == "power" else 10 ** ((c["min"] + (c["max"] - c["min"]) * x) / 20)
            self.assertAlmostEqual(20 * math.log10((t["start"] + (t["end"] - t["start"]) * shape) / want), 0, delta=1.0)


class Common(unittest.TestCase):
    def test_super_knob_drives_common_knobs_driving_part_knobs(self):
        q = fx.part(2)
        box(q, 0, 8, 106, 10)
        perf = fx.performance(q)
        fx.set_values(perf, ("common", "ctrlbox", 0), "common.ctrlbox", _={
            "Controller Set Switch": 1, "Controller Set Source": 8, "Controller Set Destination": 226,  # Part 1 Knob 1
            "Controller Set Ratio": 128 + 64})
        fx.set_values(perf, ("common", "ctrlbox", 1), "common.ctrlbox", _={
            "Controller Set Switch": 1, "Controller Set Source": 9, "Controller Set Destination": 226,
            "Controller Set Ratio": 128 + 20})  # not the default box: reported
        fx.set_values(perf, ("common", "ctrl"), "common.ctrl", _={"Assignable Knob 1 Value": 300})
        fx.set_values(perf, ("common", "superknob"), "common.superknob", _={
            "Super Knob Value": 700, "Assignable Knob 1 Destination Left Value": 100,
            "Assignable Knob 1 Destination Right Value": 900})
        rep, doc, _, _ = convert(perf)
        part_knob, common_knob, sk = doc["controls"]
        self.assertEqual((common_knob["name"], common_knob["part"]), ("Assign 1", 0))
        self.assertAlmostEqual(common_knob["value"], 300 / 1023)
        self.assertEqual(common_knob["targets"][0]["kind"], "control")
        self.assertEqual(common_knob["targets"][0]["control"], part_knob["id"])
        self.assertEqual(sk["name"], "Super Knob")
        self.assertAlmostEqual(sk["value"], 700 / 1023)
        t = sk["targets"][0]
        self.assertEqual((t["control"], round(t["start"] * 1023), round(t["end"] * 1023)), (common_knob["id"], 100, 900))
        self.assertIn({"control": "knob:1", "kind": "control", "id": common_knob["id"], "part": 0}, doc["assignments"])
        self.assertIn(("dropped", "common.ctrlbox[2]"), [(i["status"], i["block"]) for i in rep.items])
