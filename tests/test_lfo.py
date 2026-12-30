"""The Part LFO on insertion parameters (perfconv/lfo.py): Oscairn LFO nodes and the controls they move."""
import os
import tempfile
import unittest

from perfconv import arp, effects, fm2, lfo, pcm, performance, pfm, va
from perfconv.sources.yamaha.waves import Waves
from tests import fixtures as fx
from tests.test_controls import box, drive
from tests.test_effects import ins

LEVEL = effects.PRESENCE_SET << 8 | 2  # Presence's Parameter 3, 0-120 in steps of 0.1 dB from -6: the one the law was measured on
VERSIONS = {effects.PACKAGE_ID: "0.7.5", fm2.PLUGIN_ID: "0.6.16"}


def presence(engine=2, slot=1, destination=2, depth=48, raw=60, p1=(), **values):
    """A Part with Presence in Insertion A or B (LFO destinations 0-23, 32-55) and one LFO slot on it."""
    p = fx.part(engine, "Lead")
    ins(p, int(destination >= 32), effects.PRESENCE, **{"1": 5, "2": 5, "3": raw})
    fx.set_values(p, ("lfo",), "part.lfo", _={"LFO Key On Reset": 0, f"LFO Destination {slot}": destination, f"LFO Depth {slot}": depth,
                                             **{k.replace("_", " "): v for k, v in values.items()}})
    fx.set_values(p, ("p1",), "part.p1", _=dict(p1))
    return p


def convert(part, common=(), **kw):
    perf = fx.performance(part)
    fx.set_values(perf["common"], ("c2",), "common.c2", _=dict(common))
    rep, (doc, states), sounds, _ = fx.convert(pfm.write(perf), "t.pfm", Waves(None, None, []), performance.Plugins(versions=VERSIONS), **kw)
    return rep.parts[0], doc, states, sounds


def lfos(doc):
    return [n["key"] for n in doc["nodes"] if n["plugin"]["id"] == lfo.PLUGIN_ID]


def values(state):
    return {int(k): float(v) for k, v in (line.split("=") for line in state.state.splitlines())}


def control(doc, name="Part LFO"):
    return next(c for c in doc["controls"] if c["name"] == name)


def step(*pairs):
    """Presence's Parameter 3 (raw) with each (target, control position)."""
    lo, hi, _ = effects.PARAMS[effects.EQ][LEVEL]
    return round((lo + drive(*pairs) * (hi - lo) + 6) * 10, 6)


def notes(section, status):
    return {(i["param"], i["note"]) for i in section["items"] if i["block"] == "part.lfo" and i["status"] == status}


class Slot(unittest.TestCase):
    def test_the_node_is_first_and_lets_the_part_by(self):
        for engine, plugin in ((2, fm2.PLUGIN_ID), (3, va.PLUGIN_ID)):
            _, doc, states, sounds = convert(presence(engine))
            nodes = {n["key"]: n for n in doc["nodes"]}
            wave, sound, effect = doc["parts"][0]["chain"]
            self.assertEqual([nodes[k]["plugin"]["id"] for k in (wave, sound, effect)], [lfo.PLUGIN_ID, plugin, effects.EQ])
            self.assertEqual([nodes[wave][k] for k in ("inputs", "outputs", "noteInputs", "noteOutputs")], [[], [], 1, 0])
            wires = [(w["kind"], w["from"], w["to"]) for w in doc["wires"] if w["part"] == 1]
            self.assertEqual(wires, [("notes", "input", wave), ("notes", "input", sound), ("audio", sound, effect), ("audio", effect, "output")])
            c = control(doc)
            self.assertEqual((c["part"], c["value"], c["source"]), (1, 0.5, {"node": wave, "lane": 0}))
            self.assertEqual([(t["node"], t["param"], t["relative"]) for t in c["targets"]], [(effect, LEVEL, True)])
            self.assertEqual(doc["assignments"], [])
            sdoc, sstates = sounds[0]  # the Sound holds it alike
            keys = sdoc["part"]["chain"]
            self.assertEqual([n["plugin"]["id"] for n in sdoc["nodes"]], [lfo.PLUGIN_ID, plugin, effects.EQ])
            self.assertEqual((sdoc["controls"][0]["source"]["node"], sdoc["controls"][0]["targets"][0]["node"]), (keys[0], keys[2]))
            self.assertEqual(sstates[keys[0]].state, states[wave].state)

    def test_the_snapshot_is_the_hosts_parameter_form(self):
        _, _, states, _ = convert(presence())
        with tempfile.TemporaryDirectory() as tmp:
            states["node-1"].write(tmp)
            self.assertEqual(os.listdir(tmp), ["snapshot"])
            lines = open(os.path.join(tmp, "snapshot")).read().splitlines()
        self.assertEqual(lines[0], "parameters 1")
        self.assertEqual([line.split()[0] for line in lines[1:]], [str(k) for k in range(1, 9)])

    def test_the_measured_depths(self):
        # measured on the reference (N = 121 values): the steps a square of depth d adds, either way
        for depth, steps in ((2, 1), (3, 2), (5, 4), (9, 8), (16, 15), (32, 30), (48, 45)):
            _, doc, _, _ = convert(presence(depth=depth))
            (t,) = control(doc)["targets"]
            self.assertEqual([step((t, x)) for x in (0.0, 0.5, 1.0)], [60 - steps, 60, 60 + steps], depth)

    def test_a_depth_under_one_step_makes_no_node(self):
        sec, doc, _, _ = convert(presence(depth=1))
        self.assertEqual((lfos(doc), doc["controls"], notes(sec, "dropped")), ([], [], set()))

    def test_the_parameters_ends_hold_it(self):
        _, doc, _, _ = convert(presence(depth=127, raw=110))
        (t,) = control(doc)["targets"]
        self.assertEqual([step((t, x)) for x in (0.0, 1.0)], [0, 120])

    def test_two_slots_on_one_parameter_add_and_insertion_b_is_32_up(self):
        p = presence(destination=34, depth=16, LFO_Destination_2=34, LFO_Depth_2=16)
        _, doc, _, _ = convert(p)
        (t,) = control(doc)["targets"]
        self.assertEqual((len(lfos(doc)), step((t, 1.0))), (1, 90))

    def test_an_engines_own_slot_stays_its_own(self):
        p = presence(LFO_Destination_2=65, LFO_Depth_2=20)
        seen = []
        convert(p, fm2_coverage=lambda text: seen.append(text) or [])
        self.assertIn("slfo_depth2=20", seen[0])
        self.assertNotIn("slfo_depth1", seen[0])

    def test_no_node_without_an_effect_to_move(self):
        off = presence()
        fx.set_values(off, ("p1",), "part.p1", _={"Insertion FX A Switch": 0})
        sec, doc, _, _ = convert(off)
        self.assertEqual((lfos(doc), doc["controls"], notes(sec, "dropped")), ([], [], set()))  # silent on the reference too
        sec, doc, _, _ = convert(presence(destination=9))
        self.assertEqual((lfos(doc), [k for k, _ in notes(sec, "dropped")]), ([], ["LFO Destination 1"]))
        _, doc, _, _ = convert(presence(), with_effects=False)
        self.assertEqual((lfos(doc), doc["controls"]), ([], []))

    def test_a_sample_part_s_engine_does_not_get_the_slot(self):
        p = presence(0, LFO_Destination_2=65)
        box(p, 0, 1, 57, 20)
        box(p, 1, 1, 58, 20)  # slot 2 is the engine's
        q = lfo.engine_part(p, lfo.slots(p))
        self.assertEqual(pcm.build(q, Waves(None, None, []), {}, 1)[0]["part"]["plfo_depth1"], 0)
        self.assertEqual([dst for _, _, dst in pcm.engine_boxes(q, "0.13.4")], [58])
        self.assertEqual(lfo.slots({**p, "engine": 1}), {})  # a Drum Part's has no destinations

    def test_after_the_lfo_the_arpeggiator_keeps_its_scenes_and_the_note_limits(self):
        class Phrases:
            def get(self, number, extra=0):
                return "Up", 'oscairn-phrase 1\nname "Up"\nppq 480\nlength 480\nmeter 4 4\n', []
        p = presence()
        fx.set_values(p, ("arp",), "part.arp", _={"Arp 1 Number": 7})
        fx.set_values(p, ("p2",), "part.p2", _={"Note Limit Low": 40})
        _, doc, _, sounds = convert(p, arps=Phrases())
        wave, arpeggio, sound, _ = doc["parts"][0]["chain"]
        self.assertEqual([n["plugin"]["id"] for n in sounds[0][0]["nodes"]][:3], [lfo.PLUGIN_ID, arp.PLUGIN_ID, fm2.PLUGIN_ID])
        self.assertEqual(control(doc, "Arpeggio")["targets"][0]["node"], arpeggio)
        wires = {(w["from"], w["to"]): w for w in doc["wires"] if w["kind"] == "notes"}
        self.assertEqual(set(wires), {("input", wave), ("input", arpeggio), (arpeggio, sound)})
        self.assertEqual(wires[arpeggio, sound]["zones"][0]["keys"], [40, 127])


class Boxes(unittest.TestCase):
    def test_the_mod_wheel_on_the_same_parameter_shares_the_base(self):
        # measured: the wheel's +30 steps and the LFO's +-15 give 45 and 15
        for engine in (2, 3):
            p = presence(engine, depth=16, raw=40)
            box(p, 0, 1, 3, 16)  # 121 x 16 / 64 = 30
            _, doc, states, _ = convert(p)
            (a,), (b,) = control(doc)["targets"], control(doc, "Mod Wheel")["targets"]
            self.assertEqual((a["relative"], b["relative"], a["base"]), (True, True, b["base"]))
            self.assertEqual((a["node"], a["param"]), (b["node"], b["param"]))
            self.assertEqual([step((a, x), (b, 1.0)) for x in (0.0, 0.5, 1.0)], [55, 70, 85])
            self.assertEqual([step((a, x), (b, 0.0)) for x in (0.0, 1.0)], [25, 55])
            _, still, plain, _ = convert(presence(engine, depth=0, raw=40))
            self.assertEqual(states[a["node"]].state, plain[still["parts"][0]["chain"][1]].state)  # neither moves it at rest

    def test_on_a_rotary(self):
        p = fx.part(3, "Organ")
        ins(p, 0, effects.ROTARY_SPEAKER_1, **{str(n): v for n, v in enumerate([16, 21, 93, 96, 36, 23, 38, 39, 65, 0, 20, 73, 47, 67, 60, 0], 1)})
        fx.set_values(p, ("lfo",), "part.lfo", _={"LFO Destination 1": 5, "LFO Depth 1": 20})  # Parameter 6
        box(p, 0, 1, 6, 10)
        box(p, 1, 1, 16, 64)  # the wheel's Speed Control
        _, doc, _, _ = convert(p)
        rotary = doc["parts"][0]["chain"][2]
        wave, wheel = control(doc)["targets"], control(doc, "Mod Wheel")["targets"]
        self.assertTrue(wave)
        self.assertEqual({t["node"] for t in wave + wheel}, {rotary})
        for t in wave:
            (other,) = [u for u in wheel if u["param"] == t["param"]]
            self.assertEqual((t["relative"], other["relative"], other["base"]), (True, True, t["base"]))

    def test_a_box_on_the_depth_moves_that_slots_own_node(self):
        p = presence(depth=0, LFO_Destination_2=1, LFO_Depth_2=30)
        box(p, 0, 1, 57, 32)  # 128 x 32 / 64 = 64
        _, doc, states, _ = convert(p)
        own, shared = lfos(doc)
        self.assertEqual((control(doc, "Part LFO 1")["source"]["node"], control(doc)["source"]["node"]), (own, shared))
        self.assertEqual((values(states[own])[lfo.DEPTH], values(states[shared])[lfo.DEPTH]), (0.0, 0.5))
        (t,), (depth,) = control(doc, "Part LFO 1")["targets"], control(doc, "Mod Wheel")["targets"]
        self.assertEqual((depth["node"], depth["param"]), (own, lfo.DEPTH))
        swing = drive((depth, 1.0))
        self.assertAlmostEqual(swing, 0.5 * 64 / 127)
        self.assertAlmostEqual(step((t, 0.5 + swing)) - 60, 60, delta=1)  # 121 x 64 / 128, between two of the curve's points
        self.assertEqual(step((t, 0.5 + drive((depth, 0.0)))), 60)

    def test_a_box_on_the_depth_of_a_wave_made_of_a_curve_is_reported(self):
        p = presence(LFO_Wave=9)
        box(p, 0, 1, 57, 32)
        sec, doc, _, _ = convert(p)
        self.assertEqual(len(lfos(doc)), 1)
        (item,) = [i for i in sec["items"] if i["block"] == "part.ctrlbox[1]"]
        self.assertEqual((item["status"], item["value"], item["note"][:17]), ("dropped", 57, "Part LFO Depth 1:"))

    def test_a_box_on_the_speed_moves_the_node_and_the_engine(self):
        p = presence(LFO_Speed=20)
        box(p, 0, 8, 56, 16)  # 64 x 16 / 64 = 16 steps
        fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": 1023})
        seen = []
        _, doc, states, _ = convert(p, fm2_coverage=lambda text: seen.append(text) or [])
        self.assertIn("box1_dst=56", seen[0])
        self.assertAlmostEqual(values(states["node-1"])[lfo.RATE], lfo.rate(lfo.hertz(36)))  # at the knob
        t = [t for t in control(doc, "Assign 1")["targets"] if t["node"] == "node-1"]
        self.assertEqual([x["param"] for x in t], [lfo.RATE])
        self.assertAlmostEqual(drive((t[0], 0.0)), lfo.rate(lfo.hertz(20)))
        # in tempo the speed does nothing
        fx.set_values(p, ("p1",), "part.p1", _={"LFO Tempo Sync": 1})
        _, doc, _, _ = convert(p)
        self.assertEqual({t["node"] for t in control(doc, "Assign 1")["targets"]}, {"node-2"})


class Oscillator(unittest.TestCase):
    def state(self, common=(), **kw):
        sec, doc, states, _ = convert(presence(**kw), common)
        return values(states["node-1"]), control(doc), notes(sec, "approximated")

    def test_the_waves(self):
        # the plugin's lane (its README): a triangle is -1 at phase 0, a saw rises from -1, unipolar puts the wave in 0..Depth
        def played(v, p):
            p = (p + v[lfo.PHASE]) % 1
            w = {1: 4 * p - 1 if p < 0.5 else 3 - 4 * p, 2: 2 * p - 1, 3: 1 if p < 0.5 else -1}[v[lfo.SHAPE]]
            return v[lfo.DEPTH] * ((w + 1) / 2 if v[lfo.POLARITY] else w)

        def triangle(p):
            return 4 * p if p < 0.25 else 2 - 4 * p if p < 0.75 else 4 * p - 4
        steps = [127, 64, 0, 96]
        reference = {  # the sample engine's measured shapes, by the phase
            0: triangle, 1: lambda p: 1 - abs(2 * p - 1), 2: lambda p: p, 3: lambda p: -p, 4: lambda p: 1 if p < 1 / 4 else -1,
            5: lambda p: 1 if p < 1 / 3 else -1, 6: lambda p: 1 if p < 1 / 2 else -1, 7: lambda p: 1 if p < 2 / 3 else -1,
            8: lambda p: 1 if p < 3 / 4 else -1, 9: lambda p: min(1, max(-1, 2 * triangle(p))), 12: lambda p: (1, 0, -1, 0.5)[int(4 * p)]}
        for wave, at in reference.items():
            v, c, _ = self.state(LFO_Wave=wave, User_LFO_Cycle=2, **{f"User_LFO_Step_Value_{n}": s for n, s in enumerate(steps, 1)})
            for p in (0.03, 0.2, 0.3, 0.4, 0.45, 0.55, 0.7, 0.8, 0.95):
                x = min(1, max(0, c["value"] + played(v, p)))
                self.assertAlmostEqual(step((c["targets"][0], x)) - 60, 121 * 48 / 128 * at(p), delta=1.6, msg=(wave, p))

    def test_the_user_waves_slopes(self):
        steps = {"User LFO Cycle": 0, "User LFO Step Value 1": 64, "User LFO Step Value 2": 96}
        base = pfm.defaults("part.lfo", 0)
        for slope, want in ((0, (0, 0.5)), (1, (0.25, 0.5)), (2, (0, 0.25)), (3, (0.25, 0.25))):
            at = lfo._user({**base, **steps, "User LFO Slope": slope})
            self.assertEqual((at(0.25), at(0.75)), want)

    def test_the_speed_phase_and_reset(self):
        v, _, told = self.state(LFO_Speed=32, LFO_Phase=1)
        self.assertAlmostEqual(0.01 * 135700 ** v[lfo.RATE], 2 ** (-4.26258 + 0.124591 * 32))
        self.assertEqual((v[lfo.PHASE], v[lfo.RETRIGGER], v[lfo.SYNC], told), (0.5, 0, 0, set()))
        self.assertEqual(self.state(LFO_Key_On_Reset=1)[0][lfo.RETRIGGER], 1)
        v, _, told = self.state(LFO_Key_On_Reset=2)
        self.assertEqual((v[lfo.RETRIGGER], [k for k, _ in told]), (1, ["LFO Key On Reset"]))
        v, _, told = self.state(LFO_Speed=1)
        self.assertEqual((v[lfo.RATE], [k for k, _ in told]), (0.0, ["LFO Speed"]))

    def test_the_tempo(self):
        sync = {"LFO Tempo Sync": 1}
        v, _, told = self.state(LFO_Tempo_Speed=11, p1=sync)  # a quarter note
        self.assertEqual((v[lfo.SYNC], lfo.DIVISIONS[int(v[lfo.DIVISION])], told), (1, 1, set()))
        v, _, told = self.state(LFO_Tempo_Speed=9, p1=sync, common={"Tempo": 90})  # a triplet quarter: 2/3 of a beat, at 90 a minute
        self.assertEqual((v[lfo.SYNC], [k for k, _ in told]), (0, ["LFO Tempo Speed"]))
        self.assertAlmostEqual(0.01 * 135700 ** v[lfo.RATE], 2.25)

    def test_what_the_plugin_does_not_have_is_reported(self):
        _, _, told = self.state(LFO_Wave=11, LFO_Delay_Time=9, LFO_Fade_In_Time=9, LFO_Hold_Time=9, Part_LFO_Random_Speed_Depth=9,
                                p1={"LFO Loop Switch": 1})
        self.assertEqual({k for k, _ in told}, {"LFO Wave", "LFO Delay Time", "LFO Fade In Time", "LFO Hold Time", "Part LFO Random Speed Depth",
                                                "LFO Loop Switch"})
        self.assertEqual(self.state()[2], set())


class FMSoundLfo(unittest.TestCase):
    """Oscairn FM 0.7.0+ exports its own Sound LFO on param-target lane 0 (oscairn/fm#53)."""

    def convert_fm(self, part, fm_version="0.7.0", common=(), **kw):
        perf = fx.performance(part)
        fx.set_values(perf["common"], ("c2",), "common.c2", _=dict(common))
        versions = {**VERSIONS, fm2.PLUGIN_ID: fm_version}
        rep, (doc, states), sounds, _ = fx.convert(pfm.write(perf), "t.pfm", Waves(None, None, []),
                                                   performance.Plugins(versions=versions), **kw)
        return rep.parts[0], doc, states, sounds

    def test_routes_from_engine_lane_0_without_external_lfo_node(self):
        _, doc, _, sounds = self.convert_fm(presence(engine=2, depth=48))
        nodes = {n["key"]: n for n in doc["nodes"]}
        self.assertEqual(lfos(doc), [])
        sound, effect = doc["parts"][0]["chain"]
        self.assertEqual([nodes[k]["plugin"]["id"] for k in (sound, effect)], [fm2.PLUGIN_ID, effects.EQ])
        wires = [(w["kind"], w["from"], w["to"]) for w in doc["wires"] if w["part"] == 1]
        self.assertEqual(wires, [("notes", "input", sound), ("audio", sound, effect), ("audio", effect, "output")])
        c = control(doc, "Sound LFO")
        self.assertEqual((c["part"], c["value"], c["source"]), (1, 0.5, {"node": sound, "lane": 0}))
        self.assertEqual([(t["node"], t["param"], t["relative"]) for t in c["targets"]], [(effect, LEVEL, True)])
        self.assertEqual([step((c["targets"][0], x)) for x in (0.0, 0.5, 1.0)], [15, 60, 105])
        sdoc, _ = sounds[0]
        skeys = sdoc["part"]["chain"]
        self.assertEqual([n["plugin"]["id"] for n in sdoc["nodes"]], [fm2.PLUGIN_ID, effects.EQ])
        self.assertEqual((sdoc["controls"][0]["name"], sdoc["controls"][0]["source"], sdoc["controls"][0]["targets"][0]["node"]),
                         ("Sound LFO", {"node": skeys[0], "lane": 0}, skeys[1]))

    def test_older_fm_keeps_external_lfo_node(self):
        for old in ("0.6.16", "0.6.17"):
            _, doc, _, _ = self.convert_fm(presence(engine=2), fm_version=old)
            self.assertEqual(len(lfos(doc)), 1)
            self.assertEqual(control(doc, "Part LFO")["source"], {"node": lfos(doc)[0], "lane": 0})

    def test_unipolar_and_bipolar_wave_curves(self):
        for wave, rest, ends in (
            (0, 0.5, [(0.0, 15), (0.5, 60), (1.0, 105)]),
            (1, 0.0, [(0.0, 60), (1.0, 105)]),
            (2, 0.0, [(0.0, 60), (1.0, 105)]),
            (3, 1.0, [(0.0, 15), (1.0, 60)]),
        ):
            _, doc, _, _ = self.convert_fm(presence(engine=2, depth=48, LFO_Wave=wave))
            c = control(doc, "Sound LFO")
            self.assertEqual(c["value"], rest, wave)
            for x, want in ends:
                self.assertEqual(step((c["targets"][0], x)), want, (wave, x))

    def test_engine_handles_lfo_envelope_and_waves_without_approximations(self):
        p = presence(engine=2, depth=48, LFO_Wave=11, LFO_Delay_Time=9, LFO_Fade_In_Time=9, LFO_Hold_Time=9,
                     Part_LFO_Random_Speed_Depth=9, LFO_Key_On_Reset=2, LFO_Destination_2=75, LFO_Depth_2=20,
                     p1={"LFO Loop Switch": 1})
        seen = []
        sec, doc, _, _ = self.convert_fm(p, fm2_coverage=lambda text: seen.append(text) or [])
        self.assertEqual(lfos(doc), [])
        self.assertEqual(notes(sec, "approximated"), set())
        self.assertNotIn("slfo_depth1", seen[0])
        self.assertIn("slfo_depth2=20", seen[0])

    def test_speed_box_stays_engine_only_and_depth_box_uses_dedicated_lfo(self):
        p = presence(engine=2, LFO_Speed=20)
        box(p, 0, 8, 56, 16)
        fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": 1023})
        seen = []
        _, doc, _, _ = self.convert_fm(p, fm2_coverage=lambda text: seen.append(text) or [])
        self.assertEqual(lfos(doc), [])
        self.assertIn("box1_dst=56", seen[0])
        self.assertEqual({t["node"] for t in control(doc, "Assign 1")["targets"]}, {doc["parts"][0]["chain"][0]})

        # Slot 1 has a depth box -> dedicated external LFO; slot 2 has none -> engine lane 0
        p2 = presence(engine=2, depth=0, LFO_Destination_2=1, LFO_Depth_2=30)
        box(p2, 0, 1, 57, 32)
        _, doc2, _, _ = self.convert_fm(p2)
        self.assertEqual(len(lfos(doc2)), 1)
        own = lfos(doc2)[0]
        fm_node = next(n["key"] for n in doc2["nodes"] if n["plugin"]["id"] == fm2.PLUGIN_ID)
        self.assertEqual(control(doc2, "Part LFO 1")["source"], {"node": own, "lane": 0})
        self.assertEqual(control(doc2, "Sound LFO")["source"], {"node": fm_node, "lane": 0})

    def test_mod_wheel_on_same_param_and_two_slots_add(self):
        p = presence(engine=2, depth=16, raw=40)
        box(p, 0, 1, 3, 16)
        _, doc, _, _ = self.convert_fm(p)
        (a,), (b,) = control(doc, "Sound LFO")["targets"], control(doc, "Mod Wheel")["targets"]
        self.assertEqual((a["relative"], b["relative"], a["base"]), (True, True, b["base"]))
        self.assertEqual([step((a, x), (b, 1.0)) for x in (0.0, 0.5, 1.0)], [55, 70, 85])

        p2 = presence(engine=2, destination=34, depth=16, LFO_Destination_2=34, LFO_Depth_2=16)
        _, doc2, _, _ = self.convert_fm(p2)
        self.assertEqual(lfos(doc2), [])
        (t,) = control(doc2, "Sound LFO")["targets"]
        self.assertEqual(step((t, 1.0)), 90)

    def test_shallow_depth_and_off_insertion_emit_no_control(self):
        sec, doc, _, _ = self.convert_fm(presence(engine=2, depth=1))
        self.assertEqual((lfos(doc), doc["controls"], notes(sec, "dropped")), ([], [], set()))
        off = presence(engine=2)
        fx.set_values(off, ("p1",), "part.p1", _={"Insertion FX A Switch": 0})
        sec, doc, _, _ = self.convert_fm(off)
        self.assertEqual((lfos(doc), doc["controls"], notes(sec, "dropped")), ([], [], set()))
