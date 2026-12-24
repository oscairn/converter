import copy
import math
import unittest

from perfconv import controls, effects, levels, performance, pfm
from perfconv.waves import Waves
from tests import fixtures as fx


def convert(perf):
    rep, (doc, states), sounds, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []),
                                                       performance.Plugins(), None, None)
    return rep, doc, states, sounds


def octet_values(states, key="node-1"):
    text = states[key].state
    return {int(a): int(b) for a, b in (ln.split()[1:] for ln in text.splitlines() if ln.startswith("p "))}


def box(part, k, source, dest, ratio, bipolar=False, curve=(0, 0), p1=5):
    fx.set_values(part, ("ctrlbox", k), "part.ctrlbox", _={
        "Controller Set Switch": 1, "Controller Set Source": source, "Controller Set Destination": dest,
        "Controller Set Polarity": int(bipolar), "Controller Set Ratio": ratio + 128,
        "Controller Set Curve Bank": curve[0], "Controller Set Curve Type": curve[1], "Controller Set Curve Parameter 1": p1})


def shape(t, x):
    """Oscairn's MacroTarget::shape."""
    c = t["curve"]
    if isinstance(c, dict) and c["kind"] == "table":
        return controls.table_at(c["points"], x)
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
    def test_the_box_curves_are_the_sample_engines_145(self):
        # (bank, type, parameter 1, parameter 2): one of the 64 curves the table gained (type 2's second parameter counts)
        points = controls.curve_points((0, 2, 5, 0))
        self.assertEqual((len(controls._BOX_CURVES), len(points), points[0], points[-1]), (145, 128, 0.0, 1.0))
        self.assertIsNone(controls.curve_points((0, 4, 5, 0)))  # not measured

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


def analog_patch(states, key="node-1"):
    """The patch inside an Oscairn Analog node's state (its plugin's snapshot of one sound, or the patch itself)."""
    from perfconv import surge
    data = states[key].state
    if data.startswith(b"oscairn-analog-sounds"):
        data = bytes.fromhex(data.decode().split("\n")[1].split(" ")[-1])
    root = surge.parse_state(data)
    return lambda n: float(root.find(f"parameters/{n}").get("value")), root


def cutoff_param(name):
    from perfconv.anxcontrols import param_id
    return param_id(name)


class AnalogBoxes(unittest.TestCase):
    """Boxes on an AN-X Part's Filter1-2 Cutoff (142) and Oscillator1-3 Pitch LFO Depth (124). Law, measured on the
    reference: the box adds s x ratio x c(x) to the raw value (s 8 on the cutoff, 1.93 on the depth), the sum
    stopping at the raw range; the plugin parameter is the fitted table's value there."""

    def part(self, cutoff=560, ftype=1):
        from perfconv import anx
        p = fx.part(3)
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=ftype, Filter_Cutoff=cutoff)
        fx.set_values(p, ("anx", "filt", 1, "filt"), "anx.filt", Filter_Type=0)
        self.table = anx.TABLES[anx.FILTERS[ftype][4]]["values"]
        return p

    def at(self, raw):
        i = min(int(raw), 1022)
        return self.table[i] + (self.table[i + 1] - self.table[i]) * (raw - i)

    def test_unipolar_cutoff_box_from_the_mod_wheel(self):
        p = self.part()
        box(p, 0, 1, 142, 32)
        rep, doc, states, sounds = convert(fx.performance(p))
        v, _ = analog_patch(states)
        self.assertAlmostEqual(v("a_filter1_cutoff"), self.at(560), 5)  # the wheel at 0: nothing added
        (c,) = doc["controls"]
        self.assertEqual((c["name"], c["value"]), ("Mod Wheel", 0.0))
        (t,) = c["targets"]
        self.assertEqual((t["kind"], t["node"], t["param"]), ("parameter", "node-1", cutoff_param("a_filter1_cutoff")))
        to_value = lambda f: -60 + 130 * f  # the plugin's range, semitones  # noqa: E731
        self.assertAlmostEqual(to_value(apply(t, 0.0)), self.at(560), 5)
        self.assertAlmostEqual(to_value(apply(t, 1.0)), self.at(1023), 5)  # 8 x 32 x 2 = 512 more, stopping at 1023
        want = self.at(560 + 8 * 32 * 2 * 0.5)  # half way: 8 x 32 x 2 x 0.5 raw steps
        self.assertAlmostEqual(to_value(apply(t, 0.5)), want, delta=3.0)
        self.assertEqual(sounds[0][0]["controls"][0]["targets"][0]["node"], "node-1")

    def test_bipolar_cutoff_box_and_a_knob_at_its_stored_position(self):
        p = self.part(700)
        box(p, 0, 8, 142, 64, bipolar=True)
        fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": 767})
        _, doc, states, _ = convert(fx.performance(p))
        x = 767 / 1023
        v, _ = analog_patch(states)
        self.assertAlmostEqual(v("a_filter1_cutoff"), self.at(700 + 8 * 64 * (2 * x - 1)), 5)  # in the state, as the reference plays it
        (t,) = doc["controls"][0]["targets"]
        to_value = lambda f: -60 + 130 * f  # noqa: E731
        self.assertAlmostEqual(to_value(apply(t, 0.0)), self.at(700 - 512), 5)
        self.assertAlmostEqual(to_value(apply(t, 1.0)), self.at(1023), 5)
        self.assertAlmostEqual(to_value(apply(t, 0.5)), self.at(700), delta=3.0)

    def test_boxes_on_one_cutoff_add_and_a_negative_ratio_closes_it(self):
        p = self.part(800)
        box(p, 0, 1, 142, 10)
        box(p, 1, 2, 142, -20)
        rep, doc, states, _ = convert(fx.performance(p))
        wheel, at = doc["controls"]
        to_value = lambda f: -60 + 130 * f  # noqa: E731
        self.assertAlmostEqual(to_value(drive((wheel["targets"][0], 1.0), (at["targets"][0], 1.0))),
                               self.at(800 + 160 - 320), delta=6.0)  # offsets add in the plugin's units
        self.assertIn(("approximated", "Controller Set Destination"),
                      {(i["status"], i["param"]) for i in rep.parts[0]["items"]})  # the reference adds raw steps

    def test_the_switch_blocks_say_which_filter_takes_a_box(self):
        p = self.part()
        fx.set_values(p, ("anx", "filt", 0, "sw"), "anx.filtsw", _={"Filter Controller Box1 Switch": 0})
        box(p, 0, 1, 142, 32)
        rep, doc, _, _ = convert(fx.performance(p))
        self.assertEqual(doc["controls"], [])
        self.assertIn("Controller Set Destination", [i["param"] for i in rep.parts[0]["items"] if i["status"] == "dropped"])

    def vibrato(self, base=247, depth_ratio=14, bipolar=False, source=1):
        p = fx.part(3)
        fx.set_values(p, ("anx", "common"), "anx.common", _={"Pitch LFO Wave": 3, "Pitch LFO Speed": 176, "Pitch LFO Key On Reset": 1})
        fx.set_values(p, ("anx", "osc", 0, "osc"), "anx.osc", _={"Oscillator Pitch LFO Depth": base})
        box(p, 0, source, 124, depth_ratio, bipolar)
        return convert(fx.performance(p))

    def test_pitch_lfo_depth_box_is_the_amplitude_of_the_oscillators_own_lfo(self):
        from perfconv import anx
        rep, doc, states, _ = self.vibrato()
        v, root = analog_patch(states)
        full = 247 + 1.93 * 14 * 2
        cents = anx.pitch_depth(full) / 2
        route = root.find("parameters/a_osc1_pitch/modrouting")
        self.assertEqual(route.get("source"), "18")  # voice LFO 2: the oscillator's own
        self.assertAlmostEqual(float(route.get("depth")) * 100, cents, 4)
        self.assertEqual((v("a_lfo1_shape"), v("a_lfo1_rate")), (0, anx.TABLES["lfoSpeed"]["values"][176]))
        self.assertEqual(v("a_lfo1_magnitude"), 0.0)  # the wheel at rest: no vibrato
        (t,) = doc["controls"][0]["targets"]
        self.assertEqual(t["param"], cutoff_param("a_lfo1_magnitude"))
        self.assertAlmostEqual(apply(t, 0.0), 0.0)
        self.assertAlmostEqual(apply(t, 1.0), 1.0)
        self.assertAlmostEqual(apply(t, 0.5) * cents, anx.pitch_depth(247 + 1.93 * 14) / 2, delta=0.1 * cents)  # half travel: the law's depth

    def test_pitch_lfo_depth_added_to_a_stored_depth(self):
        from perfconv import anx
        _, doc, states, _ = self.vibrato(base=309, depth_ratio=14)
        v, root = analog_patch(states)
        cents = anx.pitch_depth(309 + 1.93 * 28) / 2
        self.assertAlmostEqual(float(root.find("parameters/a_osc1_pitch/modrouting").get("depth")) * 100, cents, 4)
        self.assertAlmostEqual(v("a_lfo1_magnitude"), anx.pitch_depth(309) / 2 / cents, 5)  # at rest: the stored depth
        (t,) = doc["controls"][0]["targets"]
        self.assertAlmostEqual(apply(t, 1.0), 1.0)

    def test_a_depth_box_through_zero_holds_the_inverted_side_at_none_and_says_so(self):
        # +-77 raw steps (bipolar 40) around no depth: the LFO's amplitude cannot invert the vibrato
        rep, doc, states, _ = self.vibrato(depth_ratio=40, bipolar=True)
        (t,) = doc["controls"][0]["targets"]
        self.assertEqual(sorted((round(apply(t, 0.0), 6), round(apply(t, 1.0), 6))), [0.0, 1.0])
        self.assertIn(("approximated", "Controller Set Destination"), {(i["status"], i["param"]) for i in rep.parts[0]["items"]})

    def test_aftertouch_rests_at_zero_and_the_lfo_is_not_shared(self):
        _, doc, states, _ = self.vibrato(source=2)
        v, root = analog_patch(states)
        self.assertEqual(v("a_lfo1_magnitude"), 0.0)
        self.assertEqual(doc["assignments"][0]["control"], "aftertouch:1")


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
        node = next(n["key"] for n in doc["nodes"] if n["plugin"]["id"] == "org.oscairn.sfizz")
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
        # the level at each controller value is the Part Volume law's, not a curve near it
        for v in range(1, 128):
            want = levels.part_level(min(127, round(128 * v / 127)), 127, 64)[0]
            self.assertAlmostEqual(drive((t, v / 127)), want)

    def test_a_part_volume_knob_from_a_level_is_a_level_curve(self):
        p = fx.part(3)
        fx.set_values(p, ("p2",), "part.p2", _={"Volume": 32, "Assignable Knob 1 Value": 0})
        box(p, 0, 8, 55, 40)
        rep, doc, _, _ = convert(fx.performance(p))
        t = doc["controls"][0]["targets"][0]
        for v in range(128):
            self.assertAlmostEqual(drive((t, v / 127)), levels.part_level(round(32 + 80 * v / 127), 127, 64)[0])
        self.assertFalse([i for i in rep.parts[0]["items"] if "ctrlbox" in i["block"]])  # nothing approximated

    def test_volume_boxes_of_one_knob_add_their_volumes(self):
        p = fx.part(2)
        fx.set_values(p, ("p2",), "part.p2", _={"Volume": 40, "Assignable Knob 1 Value": 512})
        box(p, 0, 8, 55, 32)
        box(p, 1, 8, 55, -16, bipolar=True)
        rep, doc, _, _ = convert(fx.performance(p))
        (t,) = doc["controls"][0]["targets"]
        for v in range(128):
            x = v / 127
            self.assertAlmostEqual(drive((t, x)), levels.part_level(round(40 + 64 * x - 16 * (2 * x - 1)), 127, 64)[0])
        self.assertAlmostEqual(doc["parts"][0]["level"], drive((t, 512 / 1023)))
        self.assertFalse([i for i in rep.parts[0]["items"] if "ctrlbox" in i["block"]])

    def test_a_box_of_ratio_0_moves_nothing(self):
        p = fx.part(2)
        box(p, 0, 8, 55, 0)
        rep, doc, _, _ = convert(fx.performance(p))
        self.assertEqual(doc["controls"], [])
        self.assertFalse([i for i in rep.parts[0]["items"] if "ctrlbox" in i["block"]])

    def test_a_part_volume_box_takes_its_curve(self):
        # measured: Part Volume 33, a +48 box from knob 1 stored at 406 through Standard at parameter 7 plays as
        # Part Volume 50 (the box taken as linear would be 71, 6 dB louder; the same box at parameter 5 plays as 71)
        for p1, volume in ((7, 50), (5, 71)):
            p = fx.part(2)
            fx.set_values(p, ("p2",), "part.p2", _={"Volume": 33, "Assignable Knob 1 Value": 406})
            box(p, 0, 8, 55, 48, p1=p1)
            rep, doc, _, _ = convert(fx.performance(p))
            self.assertAlmostEqual(20 * math.log10(doc["parts"][0]["level"] / levels.part_level(volume, 127, 64)[0]), 0, delta=0.2)
            t = doc["controls"][0]["targets"][0]
            self.assertAlmostEqual(drive((t, 406 / 1023)), doc["parts"][0]["level"], delta=0.01)
            self.assertAlmostEqual(drive((t, 1.0)), levels.part_level(127, 127, 64)[0], delta=0.01)
            items = {(i["block"], i["param"]) for i in rep.parts[0]["items"]}
            self.assertNotIn(("part.ctrlbox[1]", "Controller Set Curve Type"), items)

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
        self.assertIn("several controllers", " ".join(i.get("note", "") for i in rep.parts[0]["items"]))


class WheelPasses(unittest.TestCase):
    """A part's wheel:2 assignment passes CC 1 on to the engine when the source's wheel also did something the engine plays."""

    def wheel(self, part):
        _, doc, _, sounds = convert(fx.performance(part))
        return [a for a in doc["assignments"] if a["control"] == "wheel:2"], \
            [a for a in sounds[0][0]["assignments"] if a["control"] == "wheel:2"]

    def test_a_wheel_used_only_for_a_host_control_does_not_pass(self):
        p = fx.part(2)
        box(p, 0, 1, 106, 8)  # operator level: a host target on the engine's parameter
        box(p, 1, 1, 1, 8)  # Insertion Effect A Parameter 1: a host destination, dropped
        (a,), (s,) = self.wheel(p)
        self.assertNotIn("passes", a)
        self.assertNotIn("passes", s)

    def test_a_wheel_box_dropped_for_an_engine_destination_still_passes(self):
        p = fx.part(2)
        box(p, 0, 1, 106, 8)
        box(p, 1, 1, 104, 8)  # feedback: no law, the engine's destination
        (a,), (s,) = self.wheel(p)
        self.assertEqual((a["part"], a.get("passes"), s.get("passes")), (1, True, True))

    def test_a_wheel_box_the_engine_takes_passes_beside_a_part_volume_box(self):
        p = fx.part(0)
        box(p, 0, 1, 55, -20)  # Part Volume: the part's level
        box(p, 1, 1, 64, 30)  # element LFO depth: in the sound
        (a,), (s,) = self.wheel(p)
        self.assertEqual((a["part"], a.get("passes"), s.get("passes")), (1, True, True))
        q = fx.part(0)
        box(q, 1, 1, 64, 30)  # the engine's only: no assignment
        self.assertEqual(self.wheel(q), ([], []))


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
            "Controller Set Ratio": 128 + 20})  # another knob on the same Part knob, at another ratio
        fx.set_values(perf, ("common", "ctrl"), "common.ctrl", _={"Assignable Knob 1 Value": 300})
        fx.set_values(perf, ("common", "superknob"), "common.superknob", _={
            "Super Knob Value": 700, "Assignable Knob 1 Destination Left Value": 100,
            "Assignable Knob 1 Destination Right Value": 900})
        rep, doc, _, _ = convert(perf)
        part_knob, sk, common_knob, second = doc["controls"]  # the Super Knob first of the Performance's own controls
        self.assertEqual((common_knob["name"], common_knob["part"]), ("Assign 1", 0))
        self.assertAlmostEqual(common_knob["value"], 300 / 1023)
        self.assertEqual(common_knob["targets"][0]["kind"], "control")
        self.assertEqual(common_knob["targets"][0]["control"], part_knob["id"])
        self.assertEqual(sk["name"], "Super Knob")
        self.assertAlmostEqual(sk["value"], 700 / 1023)
        t = sk["targets"][0]
        self.assertEqual((t["control"], round(t["start"] * 1023), round(t["end"] * 1023)), (common_knob["id"], 100, 900))
        self.assertIn({"control": "knob:1", "kind": "control", "id": common_knob["id"], "part": 0}, doc["assignments"])
        self.assertEqual((second["name"], second["targets"]), ("Assign 2", common_knob["targets"]))
        self.assertFalse([i for i in rep.items if "ctrlbox" in i["block"]])

    def common_box(self, perf, k, source, dest, ratio, bipolar=False, p1=5):
        fx.set_values(perf, ("common", "ctrlbox", k), "common.ctrlbox", _={
            "Controller Set Switch": 1, "Controller Set Source": source, "Controller Set Destination": dest, "Controller Set Ratio": 128 + ratio,
            "Controller Set Polarity": int(bipolar), "Controller Set Curve Parameter 1": p1})

    def test_a_link_to_a_part_knob_ignores_its_ratio_polarity_and_curve(self):
        # measured: ratios -128..127 (0 too), bipolar ones and Standard at parameter 7 all set the Part knob to the common knob's position
        for ratio, bipolar, p1 in ((64, False, 5), (0, False, 5), (-64, False, 5), (127, True, 5), (6, True, 7)):
            q = fx.part(2)
            box(q, 0, 8, 106, 10)
            perf = fx.performance(q)
            self.common_box(perf, 0, 8, 226, ratio, bipolar, p1)
            rep, doc, _, _ = convert(perf)
            (t,) = next(c for c in doc["controls"] if c["part"] == 0 and c["name"] == "Assign 1")["targets"]
            self.assertEqual((t["kind"], t["start"], t["end"], t["curve"], t["relative"]), ("control", 0.0, 1.0, "linear", False))
            self.assertFalse([i for i in rep.items if "ctrlbox" in i["block"]])

    def test_the_mod_wheel_moves_no_part_knob(self):  # measured
        q = fx.part(2)
        box(q, 0, 8, 106, 10)
        perf = fx.performance(q)
        self.common_box(perf, 0, 1, 226, 64)
        self.common_box(perf, 1, 6, 226, 64)  # the ribbon is not measured
        rep, doc, _, _ = convert(perf)
        self.assertEqual([c["part"] for c in doc["controls"]], [1])
        self.assertEqual([i["block"] for i in rep.items if "ctrlbox" in i["block"]], ["common.ctrlbox[2]"])

    def system(self, *boxes, knob=0, **c2):
        """Boxes (source, destination, ratio, bipolar) of a Performance with an HD Hall, a Cross Delay, its Master Effect off."""
        perf = fx.performance(fx.part(2))
        for k, b in enumerate(boxes):
            self.common_box(perf, k, *b)
        fx.set_values(perf, ("common", "ctrl"), "common.ctrl", _={"Assignable Knob 1 Value": knob})
        fx.set_values(perf["common"], ("reverb",), "common.reverb", _={"Reverb Type": effects.REVERB_01_03, "Reverb Parameter 1": 20})
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.CROSS_DELAY, "Variation Parameter 3": 64})
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Reverb Switch": 1, "Variation Switch": 1, "Master Effect Switch": 0})
        fx.set_values(perf["common"], ("c2",), "common.c2", _={"Reverb Return": 40, **c2})
        return convert(perf)

    @staticmethod
    def values(states, key):
        return {int(a): float(b) for a, b in (ln.split("=") for ln in states[key].state.splitlines() if "=" in ln and ln[0].isdigit())}

    def test_boxes_on_system_effects_move_their_parameters_from_load_on(self):
        # measured on HD Hall's Reverb Time (70 values): stored 20, +32 from the knob at half plays as 37; the stored knob acts at load
        rep, doc, states, _ = self.system((8, 151, 32), knob=512)
        (c,) = [c for c in doc["controls"] if c["part"] == 0 and c["name"] != "Super Knob"]
        (t,) = c["targets"]
        node = next(n["key"] for n in doc["nodes"] if n.get("role") == "reverb")
        self.assertEqual((t["kind"], t["node"], t["param"] & 255), ("parameter", node, 0))
        lo, hi, _ = effects.PARAMS[effects.REVERB][t["param"]]
        for v, raw in ((0, 20), (64, 37), (127, 55)):
            self.assertAlmostEqual(lo + (hi - lo) * drive((t, v / 127)), effects.TANK_SECONDS[raw], places=4)
        self.assertAlmostEqual(self.values(states, node)[t["param"]], effects.TANK_SECONDS[37])
        self.assertIn({"control": "knob:1", "kind": "control", "id": c["id"], "part": 0}, doc["assignments"])
        self.assertFalse([i for i in rep.items if "ctrlbox" in i["block"]])
        rep, doc, _, _ = self.system((8, 199, 32))  # the Master Effect is off: the box moves nothing on the reference either
        self.assertEqual([i["note"] for i in rep.items if "ctrlbox" in i["block"]], [])
        self.assertFalse([c for c in doc["controls"] if c["part"] == 0 and c["name"] != "Super Knob" and c["targets"]])

    def test_a_box_on_a_switched_off_effects_return_moves_nothing(self):
        perf = fx.performance(fx.part(2))
        self.common_box(perf, 0, 8, 358, 32)
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Variation Switch": 0})
        rep, doc, _, _ = convert(perf)
        self.assertFalse([i for i in rep.items if "ctrlbox" in i["block"]])
        self.assertFalse([t for c in doc["controls"] for t in c["targets"] if t.get("kind") != "control"])

    def test_boxes_on_a_return_move_the_bus(self):
        # measured: Reverb Return 40, +32 from the knob at controller value 96 plays as 88
        rep, doc, _, _ = self.system((8, 359, 32), knob=800)
        (c,) = [c for c in doc["controls"] if c["part"] == 0 and c["name"] != "Super Knob"]
        (t,) = c["targets"]
        bus = next(p for p in doc["parts"] if p["input"]["kind"] == "bus" and p["name"].startswith("Reverb"))
        self.assertEqual((t["kind"], t["part"]), ("partLevel", bus["id"]))
        for v, want in ((0, 40), (96, 88), (127, 104)):
            self.assertAlmostEqual(drive((t, v / 127)), effects.return_gain(want))
        self.assertAlmostEqual(bus["level"], effects.return_gain(40 + int(64 * 800 / 1023)))

    def test_a_boxed_return_leaves_the_bus_gain_to_the_sends(self):
        # a control's level stops at 1: the Variation bus' 2x goes on what is sent into it, in the Part, its scenes and its own send to the Reverb
        def convert_with(box_dst, send, part_box=False):
            q = fx.part(2)
            fx.set_values(q, ("p2",), "part.p2", _={"Variation Send": send, "Dry Level": 127, "Pan": 64})
            if part_box:
                box(q, 0, 8, 51, 64)
            perf = fx.performance(q)
            fx.set_values(perf, ("common", "ctrl"), "common.ctrl", _={"Assignable Knob 1 Value": 0})
            if box_dst:
                self.common_box(perf, 0, 8, box_dst, 32)
            fx.set_values(perf["common"], ("reverb",), "common.reverb", _={"Reverb Type": effects.REVERB_01_03})
            fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.CROSS_DELAY})
            fx.set_values(perf["common"], ("c1",), "common.c1", _={"Reverb Switch": 1, "Variation Switch": 1})
            fx.set_values(perf["common"], ("c2",), "common.c2", _={"Variation Return": 64, "Variation Pan": 64, "Send Variation To Reverb": 127})
            fx.set_values(perf["common"], ("scenes", 0, "s1"), "common.scene1", _={"Scene Mixing Memorize Switch": 1})
            fx.set_values(perf["common"], ("scenes", 0, "s2"), "common.scene2", _={"Variation Return": 127})
            fx.set_values(q, ("scenes", 0), "part.scene", _={"Variation Send": send, "Dry Level": 127, "Pan": 64, "Volume": 127})
            rep, doc, _, _ = convert(perf)
            var = next(p for p in doc["parts"] if p["name"] == "Variation")
            rows = {e["part"]: e for e in doc["scenes"][0]["parts"]}
            own = lambda sends: next(s["level"] for s in sends if s["bus"] == var["id"])  # noqa: E731
            return (own(doc["parts"][0]["sends"]), var["level"], own(rows[1]["sends"]), rows[var["id"]]["level"],
                    var["level"] * var["sends"][0]["level"], [i for i in rep.items + rep.parts[0]["items"] if "own gain" in i["note"]])
        g, r = effects.send_gain, effects.return_gain
        for dst, sends, bus, wet in ((None, 1.0, 2.0, 2 ** 0.5), (358, 2.0, 1.0, 0.5 ** 0.5)):
            got = convert_with(dst, 100)
            for a, b in zip(got, (g(100) * sends, r(64) * bus, g(100) * sends, r(127) * bus, wet)):
                self.assertAlmostEqual(a, b)
            self.assertEqual(got[-1], [])
        self.assertEqual(len(convert_with(358, 100, part_box=True)[-1]), 1)  # its own control stops at 1 too
        self.assertEqual(convert_with(None, 100, part_box=True)[-1], [])

    def test_the_wheel_on_a_system_effect_keeps_its_own_function(self):
        _, doc, _, _ = self.system((1, 359, 32))
        (c,) = [c for c in doc["controls"] if c["part"] == 0 and c["name"] != "Super Knob"]
        self.assertIn({"control": "wheel:2", "kind": "control", "id": c["id"], "part": 0, "passes": True}, doc["assignments"])

    def test_two_knobs_on_one_system_parameter(self):
        # Feedback (127 values, -63..63) is straight in the stored value: the two add as the reference's steps do
        rep, doc, _, _ = self.system((8, 177, 16), (9, 177, -32))
        a, b = (c["targets"][0] for c in doc["controls"] if c["part"] == 0 and c["name"] != "Super Knob")
        for x, y in ((0, 0), (64, 0), (127, 64), (0, 127)):
            q = lambda v: controls.LINEAR_POINTS[v]  # noqa: E731
            want = min(127, max(1, 64 + int(127 * 16 / 64 * q(x)) - int(127 * 32 / 64 * q(y))))
            self.assertAlmostEqual(drive((a, x / 127), (b, y / 127)) * 126 + 1, want, places=4)
        self.assertFalse([i for i in rep.items if "ctrlbox" in i["block"]])
        rep, _, _, _ = self.system((8, 151, 16), (9, 151, -32))  # a table of seconds is not
        self.assertEqual([i["note"].split(":")[1] for i in rep.items if "ctrlbox" in i["block"]], [" several controllers move it"])


class FilterEgDepth(unittest.TestCase):
    """Boxes on an AN-X Part's Filter1-2 Cutoff EG Depth (143). Law, measured on the reference: the box adds
    1.5 x ratio x c(x) raw steps (0-511, centred on 256) to the depth; the plugin's `envmod` is the static law
    (raw - 256) x 0.5025 semitones, -96..96."""

    def part(self, depth=256, ftype=1):
        p = fx.part(3)
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=ftype, Filter_Cutoff=560, Filter_Cutoff_EG_Depth=depth)
        fx.set_values(p, ("anx", "filt", 1, "filt"), "anx.filt", Filter_Type=0)
        return p

    @staticmethod
    def env(raw):
        return max(-96.0, min(96.0, (raw - 256) * 0.5025))

    @staticmethod
    def semis(f):
        return -96 + 192 * f

    def target(self, ratio, bipolar, depth=256, knob=None):
        p = self.part(depth)
        box(p, 0, 8 if knob is not None else 1, 143, ratio, bipolar=bipolar)
        if knob is not None:
            fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": knob})
        _, doc, states, _ = convert(fx.performance(p))
        v, _ = analog_patch(states)
        (t,) = doc["controls"][0]["targets"]
        self.assertEqual(t["param"], cutoff_param("a_filter1_envmod"))
        return t, v("a_filter1_envmod")

    def test_unipolar_ratios(self):
        for ratio in (16, 32, 64):
            t, rest = self.target(ratio, False)
            self.assertAlmostEqual(rest, 0.0, 5)
            for x in (0.0, 0.25, 0.5, 1.0):
                self.assertAlmostEqual(self.semis(apply(t, x)), self.env(256 + 1.5 * ratio * 2 * x), delta=2.0)

    def test_bipolar_and_negative_ratios(self):
        t, _ = self.target(64, True)
        for x in (0.0, 0.25, 0.5, 0.75, 1.0):
            self.assertAlmostEqual(self.semis(apply(t, x)), self.env(256 + 1.5 * 64 * (2 * x - 1)), delta=0.6)
        t, _ = self.target(-32, False)
        self.assertAlmostEqual(self.semis(apply(t, 1.0)), self.env(256 - 96), delta=0.6)

    def test_stored_depth_and_knob_position_are_in_the_state(self):
        _, rest = self.target(64, True, depth=300, knob=767)
        self.assertAlmostEqual(rest, self.env(300 + 1.5 * 64 * (2 * 767 / 1023 - 1)), 3)

    def test_the_depth_stops_at_the_plugin_range(self):
        t, _ = self.target(127, False)  # 1.5 x 127 x 2 = 381 more: past envmod's 96 semitones
        self.assertAlmostEqual(self.semis(apply(t, 1.0)), 96.0, 3)


class Chain(unittest.TestCase):
    """A Super Knob -> common knob -> Part knob -> an AN-X filter's EG depth chain, as a user performance builds it
    (measured: the Super Knob on CC95 sets the common knob to its position between the Left and Right values; the common
    box (+64 unipolar) sets the Part knob to that position, replacing its stored one)."""

    def perf(self, part_box=True, knob_dst=226):
        p = fx.part(3)
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=1, Filter_Cutoff=560, Filter_Cutoff_EG_Depth=257)
        fx.set_values(p, ("anx", "filt", 1, "filt"), "anx.filt", Filter_Type=0)
        if part_box:
            box(p, 0, 8, 143, 64, bipolar=True)
        perf = fx.performance(p)
        fx.set_values(perf, ("common", "ctrlbox", 0), "common.ctrlbox", _={
            "Controller Set Switch": 1, "Controller Set Source": 8, "Controller Set Destination": knob_dst, "Controller Set Ratio": 128 + 64})
        fx.set_values(perf, ("common", "superknob"), "common.superknob", _={"Super Knob Value": 512})
        return perf

    def test_the_chain_reaches_the_filter_depth(self):
        rep, doc, _, _ = convert(self.perf())
        by = {c["name"]: c for c in doc["controls"]}
        self.assertEqual(doc["controls"][1]["name"], "Super Knob")  # the first of the Performance's own controls
        sk, common_knob, part_knob = by["Super Knob"], by["Assign 1"], by["Assign 1"]
        part_knob = next(c for c in doc["controls"] if c["part"] != 0)
        self.assertEqual(sk["targets"][0]["control"], common_knob["id"])
        self.assertEqual(common_knob["targets"][0]["control"], part_knob["id"])
        (t,) = part_knob["targets"]
        self.assertEqual(t["param"], cutoff_param("a_filter1_envmod"))
        self.assertEqual([i for i in rep.items if i["status"] == "dropped" and "ctrlbox" in i["block"]], [])

    def test_an_inert_link_is_reported_by_name(self):
        # nothing in the Part takes its knob: the link moves nothing on the reference either
        rep, doc, _, _ = convert(self.perf(part_box=False))
        self.assertEqual([c["name"] for c in doc["controls"]], [])
        self.assertFalse([i for i in rep.items if "ctrlbox" in i["block"]])
        # the Part's box is one the converter drops: the link is lost with it
        perf = self.perf(part_box=False)
        box(perf["parts"][0], 0, 8, 151, 64)
        rep, doc, _, _ = convert(perf)
        self.assertEqual([c["name"] for c in doc["controls"]], [])
        drops = [i for i in rep.items if i["status"] == "dropped" and i["block"] == "common.ctrlbox[1]"]
        self.assertEqual(len(drops), 1)
        self.assertIn("Part 1 Assignable Knob 1", drops[0]["note"])

    def test_the_mid_value_bends_the_super_knobs_travel(self):
        for mid, bent in ((512, False), (700, True)):
            perf = self.perf()
            fx.set_values(perf, ("common", "superknob"), "common.superknob", _={
                "Super Knob Mid Position": 512, "Assignable Knob 1 Destination Left Value": 0,
                "Assignable Knob 1 Destination Mid Value": mid, "Assignable Knob 1 Destination Right Value": 1023})
            rep, doc, _, _ = convert(perf)
            (t,) = next(c for c in doc["controls"] if c["name"] == "Super Knob")["targets"]
            self.assertEqual(bent, t["curve"] != "linear")
            for x, want in ((0, 0), (0.25, mid / 2), (0.5, mid), (0.75, (mid + 1023) / 2), (1, 1023)):
                self.assertAlmostEqual((t["start"] + (t["end"] - t["start"]) * shape(t, x)) * 1023, want, delta=2)
            self.assertFalse([i for i in rep.items if i["param"] == "Super Knob Mid Position"])


class SendBoxes(unittest.TestCase):
    """Boxes on a Part's Reverb (50) and Variation (51) Send: sendLevel targets on the part's own control, naming the bus part."""

    def perf(self, reverb_box=(8, 20, False), variation_box=(1, -30, True)):
        p = fx.part(2)
        fx.set_values(p, ("p2",), "part.p2", _={"Reverb Send": 100})
        for k, dst, b in ((0, 50, reverb_box), (1, 51, variation_box)):
            if b:
                box(p, k, b[0], dst, b[1], b[2])
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("reverb",), "common.reverb", _={"Reverb Type": effects.REV_X_HALL})
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.VCM_EQ_501})
        return perf

    def buses(self, doc):
        return {b["name"].split()[0]: b["id"] for b in doc["parts"] if b["input"]["kind"] == "bus"}

    def test_the_boxes_are_send_targets_naming_part_and_bus(self):
        rep, doc, _, sounds = convert(self.perf())
        buses = self.buses(doc)
        knob, wheel = doc["controls"]
        sends = {s["bus"]: s["level"] for s in doc["parts"][0]["sends"]}
        (tr,), (tv,) = knob["targets"], wheel["targets"]
        self.assertEqual((tr["kind"], tr["part"], tr["bus"]), ("sendLevel", 1, buses["Reverb"]))
        self.assertEqual((tv["kind"], tv["part"], tv["bus"]), ("sendLevel", 1, buses["Variation"]))
        self.assertEqual(knob["part"], 1)
        # the box adds 128 x ratio / 64 whole steps to the stored send (measured; bipolar half of it either way), and the
        # send law gives the level: an absolute target whose table is the level at each controller value
        def at(t, x):
            return t["start"] + (t["end"] - t["start"]) * controls.table_at(t["curve"]["points"], x)
        self.assertFalse(tr["relative"])
        self.assertAlmostEqual(tr["base"], effects.send_gain(100))
        self.assertAlmostEqual(at(tr, 0), effects.send_gain(100))  # no offset with the knob at 0
        self.assertAlmostEqual(at(tr, 1), effects.send_gain(127))  # 100 + 40 is past the top
        self.assertAlmostEqual(at(tr, knob["value"]), sends[buses["Reverb"]], delta=0.005)  # within a step: the send at rest holds the box at the knob
        self.assertAlmostEqual(at(tr, 64 / 127), effects.send_gain(120))  # controller value 64: half on the linear curve
        self.assertEqual(tv["base"], 0.0)  # no send without the box
        self.assertIn(buses["Variation"], sends)  # a target needs one of the part's sends
        self.assertAlmostEqual(sends[buses["Variation"]], effects.send_gain(30))  # the wheel rests at 0: a bipolar box of -30 there adds 30
        self.assertAlmostEqual(at(tv, 0), sends[buses["Variation"]])
        self.assertFalse(sounds[0][0]["controls"][0]["targets"])  # a Sound has no sends
        items = [(i["status"], i["block"], i["note"]) for i in rep.parts[0]["items"] if "ctrlbox" in i["block"]]
        self.assertEqual(items, [])

    def test_the_boxed_send_is_the_measured_one(self):
        # measured, the send of the same level: stored send, ratio, bipolar, knob (0-1023) -> Reverb Send
        for stored, ratio, bipolar, knob, want in ((64, 16, False, 1023, 96), (64, -16, False, 1023, 32), (64, 8, False, 1023, 80), (0, 32, False, 1023, 64),
                                                   (0, 64, False, 512, 64), (64, 16, True, 0, 48), (0, 16, False, 1023, 32), (20, 40, False, 700, 74)):
            perf = self.perf((8, ratio, bipolar), None)
            fx.set_values(perf["parts"][0], ("p2",), "part.p2", _={"Reverb Send": stored, "Assignable Knob 1 Value": knob})
            _, doc, _, _ = convert(perf)
            self.assertAlmostEqual(doc["parts"][0]["sends"][0]["level"], effects.send_gain(want), msg=(stored, ratio, bipolar, knob))

    def test_two_boxes_on_a_send_are_reported(self):
        perf = self.perf((8, 20, False), None)
        box(perf["parts"][0], 1, 1, 50, 10)
        rep, _, _, _ = convert(perf)
        items = [(i["status"], i["note"].split(":")[0]) for i in rep.parts[0]["items"] if "ctrlbox" in i["block"]]
        self.assertEqual(items, [("approximated", "several controllers move the send")])

    def test_two_boxes_of_one_knob_on_a_send_are_one_target(self):
        perf = self.perf((8, 20, False), None)
        box(perf["parts"][0], 1, 8, 50, -30)
        fx.set_values(perf["parts"][0], ("p2",), "part.p2", _={"Assignable Knob 1 Value": 1023})
        rep, doc, _, _ = convert(perf)
        (t,) = doc["controls"][0]["targets"]
        self.assertAlmostEqual(drive((t, 1.0)), effects.send_gain(80))  # 100 + 40 - 60
        self.assertAlmostEqual(doc["parts"][0]["sends"][0]["level"], effects.send_gain(80))
        self.assertFalse([i for i in rep.parts[0]["items"] if "ctrlbox" in i["block"]])

    def test_a_box_on_an_unbuilt_effect_has_no_send_no_target_and_no_bus(self):
        perf = self.perf()
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": 0x04 * 128})  # not built
        rep, doc, _, _ = convert(perf)
        self.assertEqual(list(self.buses(doc)), ["Reverb"])  # no placeholder Variation bus
        self.assertEqual([t["bus"] for c in doc["controls"] for t in c["targets"]], [self.buses(doc)["Reverb"]])
        self.assertEqual([s["bus"] for s in doc["parts"][0]["sends"]], [self.buses(doc)["Reverb"]])
        part_out = [w for w in doc["wires"] if w["part"] == 1 and w["kind"] == "audio" and w["to"] == "output"]
        self.assertEqual([w["send"] for w in part_out], [0])  # the fader only: no send wire to where an empty bus plays
        items = [(i["status"], i["block"], i["note"]) for i in rep.parts[0]["items"] if "ctrlbox" in i["block"]]
        self.assertIn(("dropped", "part.ctrlbox[2]", "the Variation type is not built yet, so it works once the effect exists"), items)

    def test_negative_ratio_reverses_and_the_knob_rests_at_its_stored_position(self):
        perf = self.perf((8, -20, False), None)
        fx.set_values(perf["parts"][0], ("p2",), "part.p2", _={"Assignable Knob 1 Value": 512})
        base = convert(self.perf(None, None))[1]["parts"][0]["sends"][0]["level"]
        _, doc, _, _ = convert(perf)
        t = doc["controls"][0]["targets"][0]
        sends = doc["parts"][0]["sends"]
        self.assertAlmostEqual(t["base"], base)
        rest = 512 / 1023  # the knob's stored position; a ratio of -20 lowers the stored send by 2 x 20 / 64 of the range at the top
        v = 100 - 127 * 20 / 64 * controls.table_at(controls.LINEAR_POINTS, rest)
        self.assertAlmostEqual(sends[0]["level"], effects.send_gain(v), places=2)  # the send law, not a gain offset
        self.assertLess(t["curve"]["points"][127], t["curve"]["points"][0])  # reversed: more knob, less send

    def test_with_the_effect_off_the_box_moves_nothing(self):
        # a send to a switched-off effect is heard nowhere on the reference either: neither the box nor the send is a drop
        perf = self.perf((8, 20, False), None)
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Reverb Switch": 0})
        rep, doc, _, _ = convert(perf)
        self.assertEqual(doc["controls"], [])
        self.assertEqual(doc["parts"][0]["sends"], [])
        self.assertEqual([i for i in rep.parts[0]["items"] if "ctrlbox" in i["block"] or i["param"] == "Reverb Send"], [])

    def test_a_performance_without_send_boxes_is_unchanged(self):
        _, doc, _, _ = convert(self.perf(None, None))
        self.assertEqual(doc["controls"], [])
        self.assertEqual([len(p["sends"]) for p in doc["parts"]], [1, 0, 0])
