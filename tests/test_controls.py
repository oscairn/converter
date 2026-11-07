import copy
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


def shape(t, x):
    """Oscairn's MacroTarget::shape."""
    c = t["curve"]
    if isinstance(c, dict):
        return x ** c["exponent"] if c["kind"] == "power" else (0.0 if x == 0 else 10 ** ((c["min"] + (c["max"] - c["min"]) * x) / 20))
    return {"linear": x, "exponential": math.expm1(4 * x) / math.expm1(4), "logarithmic": math.log1p(math.expm1(4) * x) / 4,
            "s-curve": x * x * (3 - 2 * x)}[c]


def drive(*pairs):
    """Oscairn's summing rule (RFC 0011): one destination's value with each (target, x), as a
    fraction of its range: the base plus each relative target's point less 0.5 and each absolute
    target's point less the base, clamped."""
    base = pairs[0][0]["base"]
    assert all(t["base"] == base for t, _ in pairs)
    fixed, absolute = 0.0, 0
    for t, x in pairs:
        point = t["start"] + (t["end"] - t["start"]) * shape(t, x)
        fixed += point - 0.5 if t["relative"] else point
        absolute += not t["relative"]
    return min(1, max(0, fixed + (1 - absolute) * base))


def apply(t, x):
    return drive((t, x))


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
            # the level at rest is Oscairn's for the knob where it stands (Jacob's decision: no jump on
            # the first touch), within 0.5 dB of the reference's
            level = drive((doc["controls"][0]["targets"][2], x))
            self.assertAlmostEqual(doc["parts"][0]["level"], level)
            self.assertAlmostEqual(20 * math.log10(level / levels.part_level(round(64 + 20 * c), 127, 64)[0]), 0, delta=0.5)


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

    def test_aftertouch_breath_and_assign_switches_rest_at_0(self):
        # format 11: aftertouch:N, breath:N and button:1 up (the assignable switches)
        for k, src in enumerate((2, 7, 16, 17)):
            box(self.part, k, src, 106, 5)
        _, doc, states, _ = convert(fx.performance(self.part))
        self.assertEqual([a["control"] for a in doc["assignments"]], ["aftertouch:1", "breath:1", "button:1", "button:2"])
        self.assertEqual([c["value"] for c in doc["controls"]], [0.0] * 4)
        self.assertEqual(octet_values(states)[1051], 40)  # unipolar boxes at rest: no change
        self.assertAlmostEqual(drive(*((c["targets"][0], 1.0) for c in doc["controls"])) * 99, 40 + 4 * 0.75 * 5 * 2)

    def test_assign_switches_set_the_sample_engines_switches(self):
        # A.SW elements: the part's Assign Switch 1 control sets the sampler's switch parameter
        p = fx.part(0)
        fx.set_values(p, ("elements", 0, "osc"), "el.osc", _={"XA Control": 6})
        _, doc, _, sounds = convert(fx.performance(p))
        (c,) = doc["controls"]
        self.assertEqual(doc["assignments"], [{"control": "button:1", "kind": "control", "id": c["id"], "part": 1}])
        node = next(n["key"] for n in doc["nodes"] if n["plugin"]["id"] == "org.oscairn.sampler")
        (t,) = c["targets"]
        self.assertEqual((t["kind"], t["node"], t["param"], c["value"]), ("parameter", node, 2, 0.0))
        self.assertEqual((apply(t, 0.0), apply(t, 1.0)), (0.0, 1.0))
        sdoc = sounds[0][0]
        self.assertEqual(sdoc["controls"][0]["targets"][0]["param"], 2)

    def test_unmeasured_destinations_and_sources_are_reported(self):
        box(self.part, 0, 8, 104, 20)  # feedback: no law yet
        box(self.part, 1, 40, 106, 20)  # no Oscairn control stands for this source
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


class Summing(unittest.TestCase):
    """Several boxes on one destination add, as Oscairn's summing rule adds their targets."""

    def setUp(self):
        self.part = fx.part(2)
        fx.set_values(self.part, ("fmx", "op", 0, "op"), "fmx.op", _={"Operator Level": 40})
        for n in range(1, 8):
            fx.set_values(self.part, ("fmx", "op", n, "sw"), "fmx.opsw", _={"Controller Set 1 Switch": 0})

    def test_relative_targets_follow_the_measured_law(self):
        # a unipolar box with a negative ratio changes nothing at rest and moves the full amount at
        # the top (start 0.5, end 0.5 - u), as measured, not the RFC note's swapped ends (Jacob's decision)
        for ratio, bipolar, start, end in ((20, False, 0.5, 0.5 + 0.75 * 40 / 99), (20, True, 0.5 - 0.75 * 20 / 99, 0.5 + 0.75 * 20 / 99),
                                           (-20, True, 0.5 + 0.75 * 20 / 99, 0.5 - 0.75 * 20 / 99),
                                           (-20, False, 0.5, 0.5 - 0.75 * 40 / 99)):
            p = copy.deepcopy(self.part)
            box(p, 0, 8, 106, ratio, bipolar)
            _, doc, _, _ = convert(fx.performance(p))
            t = doc["controls"][0]["targets"][0]
            self.assertTrue(t["relative"])
            self.assertAlmostEqual(t["base"], 40 / 99)  # the stored value without the box
            self.assertAlmostEqual((t["start"], t["end"]), (start, end))

    def test_boxes_from_several_sources_add(self):
        box(self.part, 0, 8, 106, 20)  # knob 1, unipolar
        box(self.part, 1, 1, 106, -8, bipolar=True)  # mod wheel, bipolar, resting at -1
        fx.set_values(self.part, ("p2",), "part.p2", _={"Assignable Knob 1 Value": 300})
        rep, doc, states, _ = convert(fx.performance(self.part))
        knob, wheel = doc["controls"]
        tk, tw = knob["targets"][0], wheel["targets"][0]
        self.assertEqual(tk["base"], tw["base"])
        law = lambda xk, xw: min(99, max(0, 40 + 0.75 * 20 * 2 * xk + 0.75 * -8 * (2 * xw - 1)))  # noqa: E731
        for xk, xw in ((0, 0), (300 / 1023, 0), (1, 1), (0.5, 0.25)):
            self.assertAlmostEqual(drive((tk, xk), (tw, xw)) * 99, law(xk, xw), places=6)
        # at rest (the knob where it is stored, the wheel at 0) the state holds the sum
        self.assertEqual(octet_values(states)[1051], round(law(300 / 1023, 0)))
        self.assertFalse([i for i in rep.parts[0]["items"] if "several boxes" in i.get("note", "")])

    def test_a_box_reaching_past_half_the_range_is_absolute(self):
        fx.set_values(self.part, ("fmx", "filter"), "fmx.filter", _={"Filter Cutoff Frequency": 200})
        box(self.part, 0, 8, 102, 50)  # 8 x 50 x 2 = 800 of 1023: more than a relative target reaches
        box(self.part, 1, 9, 102, 10)
        _, doc, _, _ = convert(fx.performance(self.part))
        (t1,), (t2,) = (c["targets"] for c in doc["controls"])
        self.assertFalse(t1["relative"])
        self.assertTrue(t2["relative"])
        for x1, x2 in ((0, 0), (1, 0), (0.3, 1), (1, 1)):
            self.assertAlmostEqual(drive((t1, x1), (t2, x2)) * 1023, min(1023, 200 + 800 * x1 + 160 * x2), places=6)


class PartVolume(unittest.TestCase):
    def test_a_part_faded_in_by_a_knob_starts_at_the_knob(self):
        p, q = fx.part(3), fx.part(2)
        fx.set_values(p, ("p2",), "part.p2", _={"Volume": 0, "Assignable Knob 1 Value": 256})
        fx.set_values(q, ("p2",), "part.p2", _={"Volume": 0, "Assignable Knob 1 Value": 0})
        box(p, 0, 8, 55, 64)
        box(q, 0, 8, 55, 64)
        _, doc, _, _ = convert(fx.performance(p, q))
        volume = round(64 * 2 * 256 / 1023)
        t = doc["controls"][0]["targets"][0]
        self.assertAlmostEqual(doc["parts"][0]["level"], drive((t, 256 / 1023)))  # Oscairn's level for the knob
        self.assertAlmostEqual(20 * math.log10(doc["parts"][0]["level"] / levels.part_level(volume, 127, 64)[0]), 0, delta=0.5)
        self.assertEqual(doc["parts"][1]["level"], 0.0)  # its knob at 0: silent until it moves
        self.assertEqual((t["kind"], t["part"]), ("partLevel", 1))
        self.assertEqual(t["start"], 0.0)
        self.assertAlmostEqual(t["end"], levels.part_level(127, 127, 64)[0])
        # Part Volume from 0 is a square law of the knob (40 log10(v / 127) dB): power 2 (RFC 0011)
        self.assertEqual(t["curve"]["kind"], "power")
        self.assertAlmostEqual(t["curve"]["exponent"], 2.0, delta=0.05)
        for x in (0.25, 0.5, 0.75, 1.0):
            want = levels.part_level(min(127, round(128 * x)), 127, 64)[0]
            self.assertAlmostEqual(20 * math.log10(drive((t, x)) / want), 0, delta=0.5)

    def test_a_part_volume_knob_from_a_level_is_a_level_curve(self):
        p = fx.part(3)
        fx.set_values(p, ("p2",), "part.p2", _={"Volume": 32, "Assignable Knob 1 Value": 0})
        box(p, 0, 8, 55, 40)
        _, doc, _, _ = convert(fx.performance(p))
        t = doc["controls"][0]["targets"][0]
        self.assertIn(t["curve"]["kind"], ("db", "power"))
        for x in (0.25, 0.5, 0.75):  # within 1 dB of the Part Volume law along the knob
            want = levels.part_level(round(32 + 80 * x), 127, 64)[0]
            self.assertAlmostEqual(20 * math.log10(drive((t, x)) / want), 0, delta=1.0)

    def test_volume_boxes_sum_around_the_stored_volume(self):
        p = fx.part(2)
        fx.set_values(p, ("p2",), "part.p2", _={"Volume": 80, "Assignable Knob 1 Value": 512, "Assignable Knob 2 Value": 0})
        box(p, 0, 8, 55, 20, bipolar=True)
        box(p, 1, 9, 55, -16)
        rep, doc, _, _ = convert(fx.performance(p))
        (t1,), (t2,) = (c["targets"] for c in doc["controls"])
        base = levels.part_level(80, 127, 64)[0]
        self.assertEqual((t1["base"], t2["base"]), (base, base))
        self.assertAlmostEqual(doc["parts"][0]["level"], drive((t1, 512 / 1023), (t2, 0)))
        level = lambda v: levels.part_level(v, 127, 64)[0]  # noqa: E731
        for x in (0.0, 0.5, 1.0):  # each alone follows the law within 0.5 dB
            self.assertAlmostEqual(20 * math.log10(drive((t1, x), (t2, 0)) / level(round(80 + 20 * (2 * x - 1)))), 0, delta=0.5)
            self.assertAlmostEqual(20 * math.log10(drive((t1, 0.5), (t2, x)) / level(round(80 - 32 * x))), 0, delta=0.5)
        self.assertIn("several boxes", " ".join(i.get("note", "") for i in rep.parts[0]["items"]))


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
