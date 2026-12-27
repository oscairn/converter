"""Eight-operator FM Parts on org.oscairn.fm (perfconv/fm2.py): the sound text, ranges, the state, the report."""
import os
import subprocess
import tempfile
import types
import unittest

from perfconv import fm2, performance, pfm, report
from perfconv.report import Block
from perfconv.sources.yamaha.waves import Waves
from tests import fixtures as fx

# the engine's offline tool (a scratch build of fm_clap::state), when there is one: PERFCONV_FM2TOOL
TOOL = os.environ.get("PERFCONV_FM2TOOL")


def section():
    return {"converted": 0, "items": []}


def convert(part, master=1, offsets=None, shift=0):
    sec = section()
    pb = {k: Block(sec, "part." + k, part[k]) for k in ("p1", "p2", "p3", "lfo")}
    return fm2.convert(part["fmx"], pb, sec, master, offsets, shift, fm2.engine_boxes(part)), sec


def fm_part(**blocks):
    """An FM-X Part with values set in these blocks: {"common"|"filter"|"op2": {key: stored value}} (op2: operator 2)."""
    p = fx.part(2, "Tines")
    for name, vals in blocks.items():
        if name.startswith("op"):
            fx.set_values(p, ("fmx", "op", int(name[2:]) - 1, "op"), "fmx.op", _=vals)
        else:
            fx.set_values(p, ("fmx", name), "fmx." + name, _=vals)
    return p


class Mapping(unittest.TestCase):
    def test_every_source_key_exists_and_every_name_is_the_engines(self):
        for block, names in (("fmx.common", fm2.COMMON), ("fmx.filter", fm2.FILTER), ("fmx.op", fm2.OPERATOR),
                             ("part.p2", fm2.PART_P2), ("part.p3", fm2.PART_P3), ("part.lfo", fm2.PART_LFO)):
            keys = pfm.defaults(block)
            for key, name in names.items():
                self.assertIn(key, keys, f"{block}: {key}")
                self.assertIn(name if block != "fmx.op" else "op1." + name, fm2.PARAMS)
            self.assertEqual(len(set(names.values())), len(names), block)
        self.assertEqual(len(fm2.PARAMS), 41 + 35 + 67 + 256 + 8 * 77)
        self.assertEqual(fm2.PARAMS["op3.level"][0], 1000 + 200 + 40 + 24)  # ids: 1000 + 100 op + k

    def test_the_table_is_the_released_plugins(self):
        self.assertEqual((fm2.TABLE["commit"], fm2.TABLE["plugin_version"]), ("8302e06", "0.6.16"))
        self.assertEqual(performance.RELEASED[fm2.PLUGIN_ID], fm2.TABLE["plugin_version"])

    def test_the_part_converted_at_its_defaults_sounds_as_the_stored_defaults(self):
        values, sec = convert(fx.part(2))
        self.assertEqual(values["algorithm"], 69)  # stored 68 is number 69
        self.assertEqual((values["bend_up"], values["bend_down"], values["detune"]), (2, -2, 0))
        self.assertEqual((values["key_on_delay_length"], values["slfo_tempo_speed"]), (14 + 0, 11))  # stored values
        self.assertEqual(values["op1.pitch_ctrl_sens"], 0)  # stored 7
        self.assertEqual([i for i in sec["items"] if i["status"] != "converted"], [])

    def test_sound_text_holds_the_values_away_from_the_defaults(self):
        p = fm_part(common={"Algorithm Number": 11, "Feedback Level": 5, "FM Depth": 128 + 30, "PEG Initial Level": 50 - 10},
                    filter={"Filter Cutoff Frequency": 500, "FEG Attack Level": 128 + 40},
                    op2={"Operator Level": 90, "Detune": 15 - 3, "Tune Coarse": 2})
        fx.set_values(p, ("lfo",), "part.lfo", LFO_Destination_1=75, LFO_Depth_1=20, User_LFO_Step_Value_2=64 + 5)
        fx.set_values(p, ("fmx", "op", 1, "sw"), "fmx.opsw", Controller_Set_3_Switch=0, LFO_Box_2_Switch=0)
        values, _ = convert(p)
        text = fm2.sound_text(values)
        lines = text.splitlines()
        self.assertEqual(lines[0], "fm-sound/1")
        part_wide = dict(t.split("=") for t in lines[1].split())
        self.assertEqual(part_wide["algorithm"], "12")
        self.assertEqual((part_wide["feedback"], part_wide["macro_depth"], part_wide["pitch_eg_level_initial"]), ("5", "30", "-10"))
        self.assertEqual((part_wide["cutoff"], part_wide["filter_eg_level_attack"]), ("500", "40"))
        self.assertEqual((part_wide["slfo_dest1"], part_wide["slfo_depth1"], part_wide["slfo_step2"]), ("75", "20", "5"))
        op2 = next(l for l in lines if l.startswith("op2."))
        self.assertEqual(dict(t.split("=") for t in op2.split()),
                         {"op2.coarse": "2", "op2.detune": "-3", "op2.level": "90", "op2.ctrl_set3": "0", "op2.slfo_box2": "0"})
        self.assertIn("op8.level=0", text)  # the last operator's engine default is 85
        self.assertNotIn("op1.", text.replace("op1.level=0", ""))  # operator 1 is at the stored defaults (its default level is 0)

    def test_boxes_are_the_engines_raw_fields_and_the_knobs_their_stored_values(self):
        p = fm_part()
        fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=1,  # mod wheel -> operator level
                      Controller_Set_Destination=106, Controller_Set_Ratio=128 + 64)
        fx.set_values(p, ("ctrlbox", 2), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=8,  # knob 1 -> cutoff, bipolar
                      Controller_Set_Destination=102, Controller_Set_Ratio=128 - 20, Controller_Set_Polarity=1,
                      Controller_Set_Curve_Bank=0, Controller_Set_Curve_Type=2, Controller_Set_Curve_Parameter_1=10,
                      Controller_Set_Curve_Parameter_2=4)
        fx.set_values(p, ("ctrlbox", 3), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=1,  # a host destination: not here
                      Controller_Set_Destination=55, Controller_Set_Ratio=128 + 5)
        fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": 300})
        values, _ = convert(p)
        self.assertEqual({k: v for k, v in values.items() if k.startswith("box")},
                         {"box1_src": 1, "box1_dst": 106, "box1_ratio": 64, "box1_pol": 0, "box1_bank": 0, "box1_curve": 0,
                          "box1_p1": 5, "box1_p2": 0,
                          "box3_src": 8, "box3_dst": 102, "box3_ratio": -20, "box3_pol": 1, "box3_bank": 0, "box3_curve": 2,
                          "box3_p1": 10, "box3_p2": 4})
        self.assertEqual(values["knob1"], 300)
        text = fm2.sound_text(values)
        self.assertIn("box1_dst=106 box1_ratio=64", text)  # source 1 is the engine's default: not written
        self.assertIn("box3_src=8 box3_dst=102 box3_ratio=-20 box3_pol=1 box3_curve=2 box3_p1=10 box3_p2=4", text)
        self.assertIn("knob1=300", text)
        self.assertNotIn("ribbon", text)

    def test_a_box_value_outside_the_engines_range_is_an_error(self):
        p = fm_part()
        fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=60,
                      Controller_Set_Destination=106)
        with self.assertRaisesRegex(ValueError, r"box1_src=60 is outside its range 0\.\.41"):
            convert(p)

    def test_a_value_outside_the_engines_range_is_an_error(self):
        p = fm_part()
        fx.set_values(p, ("p3",), "part.p3", Pitch_Bend_Range_Upper=64 + 30)  # +30 semitones, the engine's range ends at 24
        with self.assertRaisesRegex(ValueError, r"bend_up=30 is outside its range -48\.\.24"):
            convert(p)

    def test_the_sums_with_the_performances_offsets_are_clamped_and_reported(self):
        values, sec = convert(fx.part(2), offsets={"AEG Attack Time": 40}, shift=60)
        self.assertEqual((values["amp_eg_attack_offset"], values["note_shift"]), (40, 48))
        items = [(i["param"], i["status"], i["value"]) for i in sec["items"] if i["block"] == "fm2"]
        self.assertEqual(items, [("note_shift", "approximated", 60)])

    def test_every_default_lies_inside_its_range(self):
        for name, (_, lo, hi, df) in fm2.PARAMS.items():
            self.assertTrue(lo <= df <= hi, name)


class State(unittest.TestCase):
    def test_state_is_the_documented_text_with_the_sound_in_slot_0(self):
        text = fm2.sound_text({"algorithm": 3, "op1.level": 70})
        state = fm2.state(text, "Tines").decode()
        self.assertEqual(state, "fm-state 1\nselected " + " ".join(["0"] * 16) + "\nsound 0 bus 0 Tines\nfm-sound/1\n"
                         "algorithm=3\nop1.level=70\nend\n")

    def test_an_fm_with_models_gets_the_yamaha_fm_x_model_and_an_older_one_is_unchanged(self):
        text = fm2.sound_text({"algorithm": 3})
        plain = fm2.state(text, "Tines")
        for old in ("0.6.8", "0.6.9"):
            self.assertEqual(fm2.state(text, "Tines", version=old), plain)
            self.assertNotIn(b"\nmodel ", plain)
        new = fm2.state(text, "Tines", version="0.6.10").decode()
        self.assertEqual(new, "fm-state 1\nselected " + " ".join(["0"] * 16) +
                         "\nmodel org.oscairn.fm.yamaha-fm-x\nsound 0 bus 0 Tines\nfm-sound/1\nalgorithm=3\nend\n")

    @unittest.skipUnless(TOOL, "the engine's state tool (PERFCONV_FM2TOOL) is not here")
    def test_the_engine_reads_the_state_and_writes_it_back_unchanged(self):
        values, _ = convert(fm_part(common={"Algorithm Number": 11}, op2={"Operator Level": 90, "Detune": 12}))
        state = fm2.state(fm2.sound_text(values), "Tines")
        with tempfile.NamedTemporaryFile(suffix=".state") as f:
            f.write(state)
            f.flush()
            r = subprocess.run([TOOL, "state", f.name], capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(r.stdout.encode(), state)


class Selection(unittest.TestCase):
    def run_perf(self, part, **kw):
        plugins = performance.Plugins(contexts={fm2.PLUGIN_ID: True})
        rep, (doc, states), _, _ = fx.convert(pfm.write(fx.performance(part)), "t.pfm", Waves(None, None, []), plugins,
                                              **kw)
        node = doc["nodes"][0]
        return rep.parts[0], node, states[node["key"]]

    def test_fm2_writes_the_engines_state_and_lists_what_it_does_not_play(self):
        p = fm_part(common={"Algorithm Number": 11}, op2={"Operator Level": 90})
        fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=1,  # the mod wheel
                      Controller_Set_Destination=102, Controller_Set_Ratio=128 + 64)
        seen = []
        gaps = [{"param": "op2.ctrl_set3", "value": 0, "why": "M7 (controllers, tuning)"},
                {"param": "slfo_tempo_sync", "value": 1, "why": "not covered (no tempo input)"}]
        sec, node, ns = self.run_perf(p, fm2_coverage=lambda t: seen.append(t) or gaps)
        self.assertEqual((node["plugin"]["id"], ns.plugin_id, sec["target"]), ("org.oscairn.fm", "org.oscairn.fm", "Oscairn FM"))
        self.assertEqual(ns.state, fm2.state(seen[0], sec["name"], version=performance.RELEASED[fm2.PLUGIN_ID]))
        self.assertIn("algorithm=12", seen[0])
        self.assertEqual(sec["fm2_blocked"], ["op2.ctrl_set3", "slfo_tempo_sync"])
        dropped = {(i["block"], i["param"]): i for i in sec["items"] if i["status"] == "dropped"}
        self.assertEqual(dropped[("fm2.op[2]", "ctrl_set3")]["note"], "M7 (controllers, tuning)")
        self.assertEqual(dropped[("fm2", "slfo_tempo_sync")]["value"], 1)
        self.assertNotIn(("part.ctrlbox[1]", "Controller Set Destination"), dropped)  # the mod wheel to cutoff box is the engine's
        self.assertIn("box1_dst=102", seen[0])

    def test_a_converted_part_names_the_model_by_the_target_version(self):
        for version, has_model in (("0.6.9", False), ("0.6.10", True)):
            plugins = performance.Plugins(versions={fm2.PLUGIN_ID: version}, contexts={fm2.PLUGIN_ID: True})
            _, (doc, states), _, _ = fx.convert(pfm.write(fx.performance(fm_part())), "t.pfm", Waves(None, None, []),
                                                plugins, fm2_coverage=lambda t: [])
            node = next(n for n in doc["nodes"] if n["plugin"]["id"] == fm2.PLUGIN_ID)
            self.assertEqual(b"\nmodel org.oscairn.fm.yamaha-fm-x\n" in states[node["key"]].state, has_model)

    def test_key_controller_sets_are_emitted_from_0_6_12(self):
        p = fm_part()
        fx.set_values(p, ("keyctrl",), "part.keyctrl", Key_Controller_Set_1_Switch=1, Key_Controller_Set_1_Destination=12,
                      Key_Controller_Set_1_Ratio=128 + 30, Key_Controller_Set_1_Polarity=1, Key_Controller_Set_1_Curve_Type=2)
        for version, has_kb in (("0.6.11", False), ("0.6.12", True)):
            plugins = performance.Plugins(versions={fm2.PLUGIN_ID: version}, contexts={fm2.PLUGIN_ID: True})
            seen = []
            fx.convert(pfm.write(fx.performance(p)), "t.pfm", Waves(None, None, []),
                       plugins, fm2_coverage=lambda t: seen.append(t) or [])
            self.assertEqual("key_box1_dst=12" in seen[0], has_kb)
            self.assertEqual("key_box1_ratio=30" in seen[0], has_kb)

    def test_key_assign_defaults_to_the_source_and_single_option_is_reported_for_multi(self):
        for mode in (0, 1):
            p = fm_part()
            fx.set_values(p, ("p1",), "part.p1", Key_Assign_Mode=mode)
            for kw, written, reported in (({"key_assign": "single"}, 0, bool(mode)), ({}, mode, False)):
                sec, _, ns = self.run_perf(p, fm2_coverage=lambda t: [], **kw)
                self.assertEqual(b"key_assign=0" in ns.state, written == 0)  # the default, multi, is left out of the text
                items = [i for i in sec["items"] if i["param"] == "Key Assign Mode"]
                self.assertEqual([i["status"] for i in items], ["approximated"] if reported else [])

    def test_boxes_the_engine_does_not_play_are_reported_not_played_with_counts(self):
        p = fm_part()
        for k, (src, dst, bipolar) in enumerate(((1, 106, 0), (8, 107, 0), (5, 102, 0), (1, 102, 0))):
            fx.set_values(p, ("ctrlbox", k), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=src,
                          Controller_Set_Destination=dst, Controller_Set_Ratio=128 + 10, Controller_Set_Polarity=bipolar)
        gaps = [{"param": "box2_dst", "value": 107, "why": "not covered (a destination without a law, or not the engine's)"},
                {"param": "box3_dst", "value": 102, "why": "not covered (a source the host does not send)"},
                {"param": "box4_dst", "value": 102, "why": "not covered (a curve not measured: played as linear)"}]
        sec, _, _ = self.run_perf(p, fm2_coverage=lambda t: gaps)
        self.assertEqual(sec["fm2_boxes"], {"played": [106, 102], "not_played": [107, 102]})
        items = {(i["block"], i["param"]): i for i in sec["items"] if i["status"] != "converted"}
        self.assertEqual(items[("part.ctrlbox[2]", "Controller Set Destination")]["value"], 107)
        self.assertTrue(items[("part.ctrlbox[2]", "Controller Set Destination")]["note"].startswith("not played by the engine"))
        self.assertEqual(items[("part.ctrlbox[3]", "Controller Set Source")]["value"], 5)
        self.assertEqual(items[("part.ctrlbox[4]", "Controller Set Curve Type")]["status"], "approximated")
        self.assertNotIn("no measured law", " ".join(i.get("note", "") for i in sec["items"]))
        s = report.summary([types.SimpleNamespace(error=None, parts=[sec], items=[], source="t")])
        self.assertEqual(s["fm2_boxes"], {"played": [(102, 1), (106, 1)], "not_played": [(102, 1), (107, 1)]})

    def test_the_host_drives_the_knobs_and_the_ribbon_through_the_engines_parameters(self):
        p = fm_part()
        fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=8 + 1,
                      Controller_Set_Destination=102, Controller_Set_Ratio=128 + 10)
        fx.set_values(p, ("ctrlbox", 1), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=6,
                      Controller_Set_Destination=106, Controller_Set_Ratio=128 + 10)
        fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 2 Value": 700})
        sec, node, ns = self.run_perf(p, fm2_coverage=lambda t: [])
        self.assertIn(b"knob2=700", ns.state)
        self.assertIn(b"ribbon=64", ns.state)  # the ribbon rests centred, as for the sibling engines
        self.assertEqual((fm2.source_param(9), fm2.source_param(6), fm2.source_param(16), fm2.source_param(1)), (257, 264, 265, None))

    def test_0_6_17_motion_lanes(self):
        sources = (17, 18, 19, 20, 21, 22)
        self.assertEqual([fm2.motion_lane_param(s, "0.6.17") for s in sources], [None, 267, 268, 269, 270, None])
        self.assertEqual([fm2.motion_lane_param(s, "0.7.0") for s in sources], [None, 267, 268, 269, 270, None])
        self.assertEqual([fm2.motion_lane_param(s, "0.6.16") for s in sources], [None] * 6)

    def test_0_7_0_slfo_lane_version_gate(self):
        self.assertEqual(fm2.SLFO_LANE, 0)
        self.assertFalse(fm2.has_slfo_lane("0.6.16"))
        self.assertFalse(fm2.has_slfo_lane("0.6.17"))
        self.assertTrue(fm2.has_slfo_lane("0.7.0"))
        self.assertTrue(fm2.has_slfo_lane("0.7.1"))


class PerformanceOffsets(unittest.TestCase):
    def test_performance_offsets_add_to_the_parts(self):
        q = fx.part(2)
        fx.set_values(q, ("p2",), "part.p2", _={"AEG Attack Time": 64 + 10, "Filter Cutoff Frequency": 64 + 60})
        perf = fx.performance(q)
        fx.set_values(perf, ("common", "c2"), "common.c2", _={"AEG Attack Time": 64 + 5, "Cutoff Frequency": 64 + 20,
                                                              "Resonance": 64 - 3})
        rep, (_, states), _, _ = fx.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), performance.Plugins())
        text = states["node-1"].state
        self.assertIn(b"amp_eg_attack_offset=15", text)
        self.assertIn(b"cutoff_offset=63", text)  # 60 + 20, held at the top of the range (reported)
        self.assertIn(b"resonance_offset=-3", text)
        self.assertIn("cutoff_offset", [i["param"] for i in rep.parts[0]["items"] if i["status"] == "approximated"])
        self.assertFalse([i for i in rep.items if i["param"] in ("AEG Attack Time", "Cutoff Frequency")])

    def test_reported_where_a_part_cannot_take_them(self):
        perf = fx.performance(fx.part(2), fx.part(3))
        fx.set_values(perf, ("common", "c2"), "common.c2", _={"Resonance": 64 - 3})
        rep, _, _, _ = fx.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), performance.Plugins())
        self.assertEqual([(i["status"], i["param"]) for i in rep.items if i["param"] == "Resonance"], [("dropped", "Resonance")])

    def test_performance_note_shift_adds(self):
        q, a = fx.part(2), fx.part(3)
        for x in (q, a):
            fx.set_values(x, ("p3",), "part.p3", _={"Note Shift": 64 + 40})
        perf = fx.performance(q, a)
        fx.set_values(perf, ("common", "c2"), "common.c2", _={"Performance Note Shift": 64 + 30})
        rep, (doc, states), _, _ = fx.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), performance.Plugins())
        self.assertIn(b"note_shift=48", states["node-1"].state)  # 70, held at the top of the engine's range (reported)
        self.assertIn("note_shift", [i["param"] for i in rep.parts[0]["items"] if i["status"] == "approximated"])
        self.assertEqual(doc["parts"][1]["input"]["zones"][0]["transpose"], 70)
        self.assertFalse([i for i in rep.items if i["param"] == "Performance Note Shift"])


if __name__ == "__main__":
    unittest.main()
