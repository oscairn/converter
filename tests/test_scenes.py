import os
import tempfile
import unittest

from perfconv import arp, effects, fm2, levels, performance, pfm, va
from perfconv.sources.yamaha.waves import Waves
from tests import fixtures as fx
from tests.test_arp import SIMPLE
from tests.test_controls import box


def scene(perf, i, s1=None, s2=None):
    if s1:
        fx.set_values(perf["common"]["scenes"][i], ("s1",), "common.scene1", _=s1)
    if s2:
        fx.set_values(perf["common"]["scenes"][i], ("s2",), "common.scene2", _=s2)


class Scenes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fac, self.usr = (os.path.join(self.tmp.name, d) for d in ("fac", "usr"))
        for d in (self.fac, self.usr):
            os.makedirs(d)
        with open(os.path.join(self.fac, "000007-Arpeggio.arp"), "wb") as f:
            f.write(SIMPLE)

    def tearDown(self):
        self.tmp.cleanup()

    def convert(self, perf, plugins=None):
        rep, (doc, _), _, _ = fx.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), plugins or performance.Plugins(), arp.Library(self.fac, self.usr))
        return rep, doc

    def test_no_memorize_switch_no_scenes(self):
        perf = fx.performance(fx.part(2))
        scene(perf, 1, s2={"Scene Arpeggio Select": 3})  # stored, but nothing memorizes it
        rep, doc = self.convert(perf)
        self.assertEqual((doc["scenes"], doc["scene"]), ([], 0))
        self.assertFalse([i for i in rep.items if i["block"].startswith("common.scene")], rep.items)

    def test_mixing(self):
        a, b = fx.part(2, "A"), fx.part(3, "B")
        fx.set_values(b, ("scenes", 1), "part.scene", _={"Volume": 127, "Pan": 1, "Part Mute": 1})
        perf = fx.performance(a, b)
        scene(perf, 1, s1={"Scene Mixing Memorize Switch": 1})
        fx.set_values(perf["common"], ("c2",), "common.c2", _={"Scene Select": 1, "Performance Volume": 64})
        scene(perf, 1, s2={"Pan": 1})
        _, doc = self.convert(perf)
        self.assertEqual(len(doc["scenes"]), 8)
        self.assertEqual(doc["scene"], 2)
        one, two = doc["scenes"][:2]
        self.assertEqual((one["scope"], one["parts"]), ([], []))
        self.assertEqual(two["scope"], ["mix", "mutes"])
        pa, pb = two["parts"][:2]
        self.assertEqual((pa["part"], pa["mute"]), (1, False))
        self.assertAlmostEqual(pa["level"], levels.part_level(100, 127, 64)[0])  # the scene's defaults
        self.assertEqual((pb["part"], pb["mute"], pb["pan"]), (2, True, -1.0))
        self.assertAlmostEqual(pb["level"], levels.part_level(127, 127, 1)[0])
        # the mix holds the master: the Performance's level, the scene's pan
        self.assertEqual(two["master"], {"level": levels.master(64, 64)[0], "pan": -1.0})
        self.assertEqual(one["master"], doc["master"])

    def test_arpeggio_select_and_switch(self):
        p = fx.part(2, "Lead")
        fx.set_values(p, ("arp",), "part.arp", _={"Arp 1 Number": 7, "Arp 3 Number": 7})
        fx.set_values(p, ("p1",), "part.p1", _={"Part Arp Switch": 1})
        perf = fx.performance(p)
        scene(perf, 0, s1={"Scene Arpeggio Memorize Switch": 1, "Scene Arpeggio Master Switch": 1},
              s2={"Scene Arpeggio Select": 2})
        scene(perf, 4, s1={"Scene Arpeggio Memorize Switch": 1, "Scene Arpeggio Master Switch": 0})
        _, doc = self.convert(perf)
        node = doc["parts"][0]["chain"][0]
        vals = lambda s: {(v["node"], v["param"]): v["value"] for v in doc["scenes"][s]["values"]}  # noqa: E731
        self.assertEqual(doc["scenes"][0]["scope"], ["parameters"])
        self.assertEqual(vals(0), {(node, arp.PARAMS["Slot"]): 2, (node, arp.PARAMS["Switch"]): 1})
        self.assertEqual(vals(4)[(node, arp.PARAMS["Switch"])], 1)  # the Part's own switch: the master switch is the control's
        ctl = next(x["id"] for x in doc["controls"] if x["name"] == "Arpeggio")
        self.assertEqual(doc["scenes"][0]["controls"], [{"control": ctl, "value": 1.0}])
        self.assertEqual(doc["scenes"][4]["controls"], [{"control": ctl, "value": 0.0}])

    def test_arpeggio_scene_values_with_no_arpeggiator_are_not_reported(self):
        for arp_number in (0, 7):  # a Part with no arpeggio, then one with
            p = fx.part(2, "Lead")
            fx.set_values(p, ("arp",), "part.arp", _={"Arp 1 Number": arp_number})
            perf = fx.performance(p)
            scene(perf, 0, s1={"Scene Arpeggio Memorize Switch": 1, "Scene Arp/MS FX Memorize Switch": 1},
                  s2={"Scene Arpeggio Select": 2, "Arpeggio Velocity Rate Offset": 128 + 28, "Arpeggio Gate Time Rate Offset": 128 + 5})
            fx.set_values(p, ("scenes", 0), "part.scene", _={"Swing": 140})
            rep, doc = self.convert(perf)
            left = [i["param"] for part in rep.parts for i in part["items"]] + [i["param"] for i in rep.items]
            for name in ("Scene Arpeggio Select", "Arpeggio Velocity Rate Offset", "Arpeggio Gate Time Rate Offset"):
                self.assertEqual(name in left, False, (arp_number, name))
            self.assertEqual(any(v["param"] == arp.PARAMS["Slot"] for v in doc["scenes"][0]["values"]), bool(arp_number))

    def test_scene_rate_sums_clamp_without_approximated(self):
        p = fx.part(2, "Lead")
        fx.set_values(p, ("arp",), "part.arp", _={"Arp 1 Number": 7})
        perf = fx.performance(p)
        scene(perf, 0, s1={"Scene Arp/MS FX Memorize Switch": 1},
              s2={"Arpeggio Velocity Rate Offset": 128 + 40, "Arpeggio Gate Time Rate Offset": 128 + 35})
        fx.set_values(p, ("scenes", 0), "part.scene", _={"Arp Velocity Rate": 200, "Arp Gate Time Rate": 200})
        rep, doc = self.convert(perf)
        node = doc["parts"][0]["chain"][0]
        vals = {(v["node"], v["param"]): v["value"] for v in doc["scenes"][0]["values"]}
        self.assertEqual(vals[(node, arp.PARAMS["Velocity Rate"])], 200)
        self.assertEqual(vals[(node, arp.PARAMS["Gate Rate"])], 200)
        approx = [i["param"] for part in rep.parts for i in part["items"] if i["status"] == "approximated"]
        self.assertNotIn("Velocity Rate", approx)
        self.assertNotIn("Gate Rate", approx)

    def arp_chain(self, switch, master, scene_on=False, option=True, engine=2):
        p = fx.part(engine, "Lead")
        fx.set_values(p, ("arp",), "part.arp", _={"Arp 1 Number": 7})
        fx.set_values(p, ("p1",), "part.p1", _={"Part Arp Switch": switch})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Arpeggio Master Switch": master})
        if scene_on:
            scene(perf, 2, s1={"Scene Arpeggio Memorize Switch": 1, "Scene Arpeggio Master Switch": 1})
        rep, (doc, _), _, _ = fx.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), performance.Plugins(),
                                         arp.Library(self.fac, self.usr), arp_only_when_on=option)
        return rep, [n["plugin"]["id"] for n in doc["nodes"]]

    def test_arp_only_when_on(self):
        for switch, master, scene_on, node in ((0, 1, False, False), (1, 0, False, False), (1, 1, False, True),
                                               (0, 1, True, False), (1, 0, True, True)):
            for engine in (2, 3):
                rep, plugins = self.arp_chain(switch, master, scene_on, engine=engine)
                self.assertEqual(arp.PLUGIN_ID in plugins, node, (switch, master, scene_on, engine))
                self.assertEqual(bool(rep.parts[0]["items"] and [i for i in rep.parts[0]["items"] if i["block"] == "part.arp" and "arp_only_when_on" in i.get("note", "")]), not node)
                self.assertEqual(rep.parts[0]["target"].endswith("with the arpeggiator"), node)
                # without the option nothing changes: the node is there whatever the switches
                self.assertIn(arp.PLUGIN_ID, self.arp_chain(switch, master, scene_on, option=False, engine=engine)[1])

    def test_super_knob_and_unconverted_kinds(self):
        q = fx.part(2)
        box(q, 0, 8, 106, 10)
        perf = fx.performance(q)
        fx.set_values(perf, ("common", "ctrlbox", 0), "common.ctrlbox", _={
            "Controller Set Switch": 1, "Controller Set Source": 8, "Controller Set Destination": 226,  # Part 1 Knob 1
            "Controller Set Ratio": 128 + 64})
        fx.set_values(perf, ("common", "superknob"), "common.superknob", _={"Assignable Knob 1 Destination Right Value": 900})
        scene(perf, 2, s1={"Scene Super Knob Memorize Switch": 1, "Scene AEG Memorize Switch": 1},
              s2={"Scene Super Knob Value": 1023})
        rep, doc = self.convert(perf)
        sk = next(x["id"] for x in doc["controls"] if x["name"] == "Super Knob")
        self.assertEqual(doc["scenes"][2]["controls"], [{"control": sk, "value": 1.0}])

    def linked(self, own, memorized, selected=0):
        """The Super Knob's targets by knob for Assignable Knobs 1-2, `own` the links outside scenes, `memorized` {scene: links}."""
        q = fx.part(2)
        for n in range(2):
            box(q, n, 8 + n, 106, 10)
        perf = fx.performance(q)
        for n in range(2):
            fx.set_values(perf, ("common", "ctrlbox", n), "common.ctrlbox", _={
                "Controller Set Switch": 1, "Controller Set Source": 8 + n, "Controller Set Destination": 226 + n,
                "Controller Set Ratio": 128 + 64})
        fx.set_values(perf, ("common", "c1"), "common.c1", _={f"Assignable Knob{n} Link Switch": int(n in own) for n in (1, 2)})
        fx.set_values(perf, ("common", "c2"), "common.c2", _={"Scene Select": selected})
        for i, on in memorized.items():
            scene(perf, i - 1, s1={"Scene Super Knob Link Memorize Switch": 1, **{f"Scene Super Knob Link Switch{n}": int(n in on) for n in (1, 2)}})
        rep, doc = self.convert(perf)
        names = {x["id"]: x["name"] for x in doc["controls"]}
        targets = [t for x in doc["controls"] if x["name"] == "Super Knob" for t in x["targets"]]
        items = [(i["status"], i["param"]) for i in rep.items if "Link" in i["param"]]
        return {names[t["control"]]: t["offIn"] for t in targets}, [s["scope"] for s in doc["scenes"]], items

    def test_super_knob_links_in_scenes(self):
        links, scopes, items = self.linked({1, 2}, {1: {1, 2}, 3: {2}, 4: set()})
        self.assertEqual(links, {"Assign 1": [3, 4], "Assign 2": [4]})
        self.assertEqual(scopes, [["mappings"], [], ["mappings"], ["mappings"], [], [], [], []])  # a scene without them keeps the last ones
        self.assertEqual(items, [])

    def test_a_link_in_scenes_only(self):
        # stored on a scene that memorizes it off, as outside scenes: off until scene 2
        self.assertEqual(self.linked({1}, {1: {1}, 2: {1, 2}})[::2], ({"Assign 1": [], "Assign 2": [1]}, []))
        # stored on a scene that does not memorize the links: Oscairn would start with it on
        self.assertEqual(self.linked({1}, {2: {1, 2}})[::2], ({"Assign 1": []}, [("dropped", "Scene Super Knob Link Switch2")]))
        # stored on a scene whose links differ from the Performance's own
        self.assertEqual(self.linked({1}, {1: {1, 2}})[::2], ({"Assign 1": [], "Assign 2": []}, [("approximated", "Scene Super Knob Link Switch2")]))

    def test_returns(self):
        perf = fx.performance(fx.part(2))
        fx.set_values(perf["common"], ("c2",), "common.c2", _={"Reverb Return": 64, "Variation Return": 100, "Variation Pan": 1})
        for i, (reverb, variation) in enumerate(((64, 100), (127, 0))):
            scene(perf, i, s1={"Scene Mixing Memorize Switch": 1}, s2={"Reverb Return": reverb, "Variation Return": variation})
        rep, doc = self.convert(perf)
        buses = {p["name"]: p for p in doc["parts"] if p["name"] in ("Reverb", "Variation")}
        self.assertEqual(len(buses), 2)
        rows = [{e["part"]: e for e in s["parts"]} for s in doc["scenes"]]
        for name, bus in buses.items():
            same = rows[0][bus["id"]]
            self.assertAlmostEqual(same["level"], bus["level"])  # the Performance's own return: the bus as it is
            self.assertEqual({k: same[k] for k in ("pan", "mute", "sends")}, {k: bus[k] for k in ("pan", "mute", "sends")})
        self.assertAlmostEqual(rows[1][buses["Reverb"]["id"]]["level"], effects.return_gain(127))
        self.assertEqual(rows[1][buses["Variation"]["id"]]["level"], 0.0)
        self.assertEqual(rows[2], {})
        self.assertFalse([i for i in rep.items if "Return" in i["param"]])

    def test_a_send_at_dry_level_0_is_reported(self):
        p = fx.part(2)
        fx.set_values(p, ("scenes", 0), "part.scene", _={"Dry Level": 0, "Reverb Send": 90})
        perf = fx.performance(p)
        scene(perf, 0, s1={"Scene Mixing Memorize Switch": 1})
        rep, doc = self.convert(perf)
        self.assertEqual(doc["scenes"][0]["parts"][0]["sends"], [])
        (item,) = [i for i in rep.parts[0]["items"] if i["block"] == "part.scene[1]" and i["param"] == "Reverb Send"]
        self.assertIn("Dry Level 0", item["note"])

    def test_the_value_mode_is_not_reported(self):  # measured: both modes recall the same values
        perf = fx.performance(fx.part(2))
        fx.set_values(perf, ("common", "c1"), "common.c1", _={"Scene Mixing / AEG Value Mode": 1})
        rep, _ = self.convert(perf)
        self.assertFalse([i for i in rep.items if "Value Mode" in i["param"]])

    def test_offsets_of_an_fm_part(self):
        p = fx.part(2)
        fx.set_values(p, ("p2",), "part.p2", _={"AEG Decay Time": 70})
        fx.set_values(p, ("scenes", 0), "part.scene", _={"AEG Attack Time": 54, "AEG Release Time": 127, "Filter Cutoff Frequency": 80})
        perf = fx.performance(p)
        scene(perf, 0, s1={"Scene Mixing Memorize Switch": 1, "Scene AEG Memorize Switch": 1},
              s2={"AEG Attack Time": 60, "AEG Release Time": 74, "Filter Resonance/Width": 69})
        scene(perf, 1, s1={"Scene AEG Memorize Switch": 1})
        rep, doc = self.convert(perf)
        ids = {name: fm2.PARAMS[name][0] for name in ("cutoff_offset", "resonance_offset", "amp_eg_attack_offset", "amp_eg_decay_offset",
                                                      "amp_eg_release_offset")}
        self.assertEqual(list(ids.values()), [254, 255, 249, 250, 252])  # Oscairn FM's docs/parameters.md
        def values(s):
            return {v["param"]: v["value"] for v in doc["scenes"][s]["values"]}
        # the Part's and the Performance's added, in place of the ones outside the scene; limited to the parameter's range
        self.assertEqual(values(0), {254: 16, 255: 5, 249: -14, 250: 0, 252: 63})
        self.assertEqual(values(1), {249: 0, 250: 0, 252: 0})  # memorizes the envelope only
        self.assertEqual({v["node"] for v in doc["scenes"][0]["values"]}, {doc["parts"][0]["chain"][0]})
        self.assertEqual([(i["status"], i["block"], i["param"]) for i in rep.parts[0]["items"] if i["block"].startswith("part.scene")],
                         [("approximated", "part.scene[1]", "AEG Release Time")])

    def test_offsets_of_an_engine_without_the_parameters_are_reported_when_they_differ(self):
        for own, scened, dropped in ((64, 64, 0), (80, 80, 0), (64, 80, 2)):
            p = fx.part(3)
            keys = ("AEG Attack Time", "Filter Cutoff Frequency")
            fx.set_values(p, ("p2",), "part.p2", _=dict.fromkeys(keys, own))
            fx.set_values(p, ("scenes", 0), "part.scene", _=dict.fromkeys(keys, scened))
            perf = fx.performance(p)
            scene(perf, 0, s1={"Scene Mixing Memorize Switch": 1, "Scene AEG Memorize Switch": 1})
            rep, doc = self.convert(perf, performance.Plugins(versions={va.PLUGIN_ID: "0.18.1"}))
            self.assertEqual(doc["scenes"][0]["values"], [])
            self.assertEqual(len([i for i in rep.parts[0]["items"] if i["block"] == "part.scene[1]" and i["param"] in keys]), dropped, (own, scened))

    def test_super_knob_driving_nothing_is_reported(self):
        perf = fx.performance(fx.part(2))
        scene(perf, 0, s1={"Scene Super Knob Memorize Switch": 1}, s2={"Scene Super Knob Value": 100})
        rep, doc = self.convert(perf)
        self.assertEqual(doc["scenes"][0]["controls"], [])
        self.assertIn(("common.scene[1]", "Scene Super Knob Value"), [(i["block"], i["param"]) for i in rep.items])

    def test_keyboard_control_off_takes_no_keyboard_notes(self):
        a, b = fx.part(2, "A"), fx.part(3, "B")
        fx.set_values(b, ("p1",), "part.p1", _={"Keyboard Control Switch": 0})
        rep, doc = self.convert(fx.performance(a, b))
        inputs = {w["part"]: w["enabled"] for w in doc["wires"] if w["kind"] == "notes" and w["from"] == "input"}
        self.assertEqual(inputs, {1: True, 2: False})
        self.assertNotIn("Keyboard Control Switch", [i["param"] for i in rep.items])

    def test_with_no_unmuted_part_on_the_keyboard_each_part_with_it_off_is_reported_and_stays_off(self):
        a = fx.part(2, "A")
        fx.set_values(a, ("p1",), "part.p1", _={"Keyboard Control Switch": 0})
        rep, doc = self.convert(fx.performance(a))
        self.assertEqual([w["enabled"] for w in doc["wires"] if w["kind"] == "notes" and w["from"] == "input"], [False])
        (item,) = [i for i in rep.parts[0]["items"] if i["param"] == "Keyboard Control Switch"]
        self.assertEqual(item["status"], "approximated")
        self.assertIn("silent from the keyboard", item["note"])
        # the only part with it on is muted: the same, for the part with it off only
        a, b = fx.part(2, "A"), fx.part(3, "B")
        fx.set_values(a, ("p1",), "part.p1", _={"Keyboard Control Switch": 0})
        fx.set_values(b, ("p1",), "part.p1", _={"Mute Switch": 1})
        rep, doc = self.convert(fx.performance(a, b))
        inputs = {w["part"]: w["enabled"] for w in doc["wires"] if w["kind"] == "notes" and w["from"] == "input"}
        self.assertEqual(inputs, {1: False, 2: True})
        self.assertEqual([[i["param"] for i in sec["items"] if i["param"] == "Keyboard Control Switch"] for sec in rep.parts],
                         [["Keyboard Control Switch"], []])

    def test_keyboard_control_in_scenes(self):
        a, b = fx.part(2, "A"), fx.part(3, "B")
        fx.set_values(a, ("scenes", 0), "part.scene", _={"Keyboard Control Switch": 1})
        fx.set_values(b, ("scenes", 1), "part.scene", _={"Keyboard Control Switch": 1})
        perf = fx.performance(a, b)
        for i in (0, 1):
            scene(perf, i, s1={"Scene Keyboard Control Switch Memorize Switch": 1})
        rep, doc = self.convert(perf)
        one, two, three = doc["scenes"][:3]
        self.assertEqual((one["scope"], two["scope"], three["scope"]), (["enabled"], ["enabled"], []))
        self.assertEqual([(w["part"], w["kind"], w["from"], w["to"]) for w in one["offWires"]],
                         [(2, "notes", "input", doc["parts"][1]["chain"][0])])
        self.assertEqual([w["part"] for w in two["offWires"]], [1])
        wire = next(w for w in doc["wires"] if w["part"] == 2 and w["from"] == "input")
        self.assertEqual(one["offWires"][0], {k: wire[k] for k in one["offWires"][0]})
        self.assertEqual(set(one["offWires"][0]), {"kind", "part", "from", "to", "fromPort", "toPort", "send", "split", "lane", "fader"})
        self.assertNotIn("Scene Keyboard Control Switch Memorize Switch", [i["param"] for i in rep.items])

    def test_note_range_in_scenes(self):
        a, b = fx.part(2, "A"), fx.part(3, "B")
        fx.set_values(a, ("scenes", 0), "part.scene", _={"Zone Note Limit Low": 68, "Zone Note Limit High": 127})
        fx.set_values(b, ("scenes", 0), "part.scene", _={"Zone Note Limit Low": 0, "Zone Note Limit High": 59,
                                                         "Note Shift": 76, "Zone Note Shift": 40})
        perf = fx.performance(a, b)
        scene(perf, 0, s1={"Scene Note Range Memorize Switch": 1})
        rep, doc = self.convert(perf)
        one, two = doc["scenes"][:2]
        self.assertEqual((one["scope"], two["scope"]), (["zones"], []))
        zones = {e["part"]: e["zones"] for e in one["parts"]}
        self.assertEqual((zones[1][0]["keys"], zones[1][0]["transpose"]), ([68, 127], 0))
        # Part limits 0..127 act on the moved note: moved back by the Zone's -24 they cut the Zone's 0..59 to 24..59
        self.assertEqual((zones[2][0]["keys"], zones[2][0]["transpose"]), ([24, 59], -24 + 12))
        self.assertFalse([e for e in two["parts"] if "zones" in e])
        self.assertNotIn("Scene Note Range Memorize Switch", [i["param"] for i in rep.items])

    def test_multi_engine_scene_roundtrip_offsets_returns_and_super_knob_links(self):
        fm_part = fx.part(2, "FM Lead")
        va_part = fx.part(3, "AN Pad")
        # Assignable Knob 1 & 2 drive Part 1 Knob 1 & Part 2 Knob 2 so the Super Knob links both
        box(fm_part, 0, 8, 106, 10)
        box(va_part, 0, 9, 55, 10)
        fx.set_values(fm_part, ("p2",), "part.p2", _={"AEG Attack Time": 70, "Filter Cutoff Frequency": 68})
        fx.set_values(va_part, ("p2",), "part.p2", _={"AEG Release Time": 60, "FEG Depth": 72})
        # Scene 1: Mixing + AEG + Super Knob + Super Knob Links
        fx.set_values(fm_part, ("scenes", 0), "part.scene", _={
            "Filter Cutoff Frequency": 80, "Filter Resonance/ Width": 70, "FEG Depth": 68,
            "AEG Attack Time": 58, "AEG Decay Time": 66, "AEG Sustain Level": 62, "AEG Release Time": 74})
        fx.set_values(va_part, ("scenes", 0), "part.scene", _={
            "Filter Cutoff Frequency": 54, "Filter Resonance/ Width": 68, "FEG Depth": 58,
            "AEG Attack Time": 72, "AEG Decay Time": 60, "AEG Sustain Level": 68, "AEG Release Time": 50})
        # Scene 2: restores neutral offsets under AEG and unlinks Knob 2
        fx.set_values(fm_part, ("scenes", 1), "part.scene", _={"AEG Attack Time": 70})
        perf = fx.performance(fm_part, va_part)
        for n, dst in ((0, 226), (1, 235)):
            fx.set_values(perf, ("common", "ctrlbox", n), "common.ctrlbox", _={
                "Controller Set Switch": 1, "Controller Set Source": 8 + n, "Controller Set Destination": dst,
                "Controller Set Ratio": 128 + 64})
        fx.set_values(perf, ("common", "c1"), "common.c1", _={
            "Assignable Knob1 Link Switch": 1, "Assignable Knob2 Link Switch": 1})
        fx.set_values(perf, ("common", "c2"), "common.c2", _={"Reverb Return": 64, "Variation Return": 80})
        scene(perf, 0,
              s1={"Scene Mixing Memorize Switch": 1, "Scene AEG Memorize Switch": 1,
                  "Scene Super Knob Memorize Switch": 1, "Scene Super Knob Link Memorize Switch": 1,
                  "Scene Super Knob Link Switch1": 1, "Scene Super Knob Link Switch2": 1},
              s2={"Reverb Return": 110, "Variation Return": 40, "Scene Super Knob Value": 512,
                  "Filter Cutoff Frequency": 68, "AEG Attack Time": 66})
        scene(perf, 1,
              s1={"Scene AEG Memorize Switch": 1, "Scene Super Knob Link Memorize Switch": 1,
                  "Scene Super Knob Link Switch1": 1, "Scene Super Knob Link Switch2": 0})
        plugins = performance.Plugins(versions={va.PLUGIN_ID: "0.18.2"})
        rep, (doc, _), _, _ = fx.convert(pfm.write(perf), "multi.pfm", Waves(None, None, []), plugins,
                                         arp.Library(self.fac, self.usr), va_coverage=lambda _: [])
        fm_node = doc["parts"][0]["chain"][0]
        va_node = doc["parts"][1]["chain"][0]
        s1_vals = {(v["node"], v["param"]): v["value"] for v in doc["scenes"][0]["values"]}
        s2_vals = {(v["node"], v["param"]): v["value"] for v in doc["scenes"][1]["values"]}
        # FM-X offsets: Part + Common (-128)
        self.assertEqual(s1_vals[(fm_node, fm2.PARAMS["cutoff_offset"][0])], 80 + 68 - 128)
        self.assertEqual(s1_vals[(fm_node, fm2.PARAMS["resonance_offset"][0])], 6)
        self.assertEqual(s1_vals[(fm_node, fm2.PARAMS["filter_eg_depth_offset"][0])], 4)
        self.assertEqual(s1_vals[(fm_node, fm2.PARAMS["amp_eg_attack_offset"][0])], 58 + 66 - 128)
        self.assertEqual(s1_vals[(fm_node, fm2.PARAMS["amp_eg_release_offset"][0])], 10)
        # Scene 2 restores FM-X attack offset to +6 (70 + 64 - 128)
        self.assertEqual(s2_vals[(fm_node, fm2.PARAMS["amp_eg_attack_offset"][0])], 6)
        # AN-X (VA 0.18.2+) offsets: ids 79-85
        self.assertEqual(s1_vals[(va_node, 79)], 54 + 68 - 128)
        self.assertEqual(s1_vals[(va_node, 80)], 4)
        self.assertEqual(s1_vals[(va_node, 81)], -6)
        self.assertEqual(s1_vals[(va_node, 82)], 72 + 66 - 128)
        self.assertEqual(s1_vals[(va_node, 85)], -14)
        # Reverb and Variation returns in Scene 1 (preserving each bus's own gain factor)
        buses = {p["name"]: p for p in doc["parts"] if p["name"] in ("Reverb", "Variation")}
        s1_parts = {e["part"]: e for e in doc["scenes"][0]["parts"]}
        self.assertAlmostEqual(s1_parts[buses["Reverb"]["id"]]["level"],
                               buses["Reverb"]["level"] * effects.return_gain(110) / effects.return_gain(64))
        self.assertAlmostEqual(s1_parts[buses["Variation"]["id"]]["level"],
                               buses["Variation"]["level"] * effects.return_gain(40) / effects.return_gain(80))
        # Super Knob value and links across scenes
        sk = next(x for x in doc["controls"] if x["name"] == "Super Knob")
        self.assertEqual(doc["scenes"][0]["controls"], [{"control": sk["id"], "value": 512 / 1023}])
        self.assertIn("mappings", doc["scenes"][0]["scope"])
        self.assertIn("mappings", doc["scenes"][1]["scope"])
        names = {x["id"]: x["name"] for x in doc["controls"]}
        off_in = {names[t["control"]]: t["offIn"] for t in sk["targets"]}
        self.assertEqual(off_in, {"Assign 1": [], "Assign 2": [2]})
        # No unexpected scene drops
        scene_drops = [i for i in rep.items if i["status"] == "dropped" and i["block"].startswith("common.scene")]
        self.assertEqual(scene_drops, [])


if __name__ == "__main__":
    unittest.main()
