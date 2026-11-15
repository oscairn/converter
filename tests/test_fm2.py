"""Eight-operator FM Parts on org.oscairn.fm2 (perfconv/fm2.py): the sound text, ranges, the state, the report."""
import os
import subprocess
import tempfile
import unittest

from perfconv import controls, fm2, performance, pfm
from perfconv.report import Block
from perfconv.waves import Waves
from tests import fixtures as fx

# the engine's offline tool (a scratch build of fm_clap::state), when there is one: PERFCONV_FM2TOOL
TOOL = os.environ.get("PERFCONV_FM2TOOL")


def section():
    return {"converted": 0, "items": []}


def convert(part, master=1, offsets=None, shift=0):
    sec = section()
    pb = {k: Block(sec, "part." + k, part[k]) for k in ("p1", "p2", "p3", "lfo")}
    return fm2.convert(part["fmx"], pb, sec, master, offsets, shift), sec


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
        self.assertEqual(len(fm2.PARAMS), 41 + 35 + 56 + 8 * 77)
        self.assertEqual(fm2.PARAMS["op3.level"][0], 1000 + 200 + 40 + 24)  # ids: 1000 + 100 op + k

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
        plugins = performance.Plugins(contexts={fm2.PLUGIN_ID: True, "org.oscairn.fm": True})
        rep, (doc, states), _, _ = performance.convert(pfm.write(fx.performance(part)), "t.pfm", Waves(None, None, []), plugins, None, None,
                                                       **kw)
        node = doc["nodes"][0]
        return rep.parts[0], node, states[node["key"]]

    def test_the_default_is_octet(self):
        sec, node, ns = self.run_perf(fx.part(2))
        self.assertEqual((node["plugin"]["id"], ns.plugin_id), ("org.oscairn.fm", "org.oscairn.fm"))
        self.assertNotIn("fm2_blocked", sec)

    def test_fm2_writes_the_engines_state_and_lists_what_it_does_not_play(self):
        p = fm_part(common={"Algorithm Number": 11}, op2={"Operator Level": 90})
        fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=1,  # the mod wheel
                      Controller_Set_Destination=controls.FMX_CUTOFF, Controller_Set_Ratio=128 + 64)
        seen = []
        gaps = [{"param": "op2.ctrl_set3", "value": 0, "why": "M7 (controllers, tuning)"},
                {"param": "slfo_tempo_sync", "value": 1, "why": "not covered (no tempo input)"}]
        sec, node, ns = self.run_perf(p, fm_engine="fm2", fm2_coverage=lambda t: seen.append(t) or gaps)
        self.assertEqual((node["plugin"]["id"], ns.plugin_id, sec["target"]), ("org.oscairn.fm2", "org.oscairn.fm2", "Oscairn FM (preview)"))
        self.assertEqual(ns.state, fm2.state(seen[0], sec["name"]))
        self.assertIn("algorithm=12", seen[0])
        self.assertEqual(sec["fm2_blocked"], ["op2.ctrl_set3", "slfo_tempo_sync"])
        dropped = {(i["block"], i["param"]): i for i in sec["items"] if i["status"] == "dropped"}
        self.assertEqual(dropped[("fm2.op[2]", "ctrl_set3")]["note"], "M7 (controllers, tuning)")
        self.assertEqual(dropped[("fm2", "slfo_tempo_sync")]["value"], 1)
        route = dropped[("part.ctrlbox[1]", "Controller Set Destination")]  # the mod wheel route: no target on a plugin without modulation
        self.assertEqual(route["value"], controls.FMX_CUTOFF)


if __name__ == "__main__":
    unittest.main()
