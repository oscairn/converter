"""Analog Parts on Oscairn VA (perfconv/va.py): the choice per Part, the patch and the node state, the switch."""
import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from perfconv import cli, performance, pfm, published, report, va
from perfconv.waves import Waves
from tests import fixtures as fx

COVERED = lambda text: []  # noqa: E731
SEEN = []


def blocks(reason="no measured law", param="Filter1FilterCutoff", value=1023):
    """A stand-in for the engine's report: the gap on the first patch, none on the fixed one."""
    seen = []
    return lambda text: seen.append(text) or ([{"param": param, "value": value, "why": reason}] if len(seen) == 1 else [])


def convert(part, mode="va", coverage=COVERED, contexts=False, **kw):
    """(report, the Part's NodeState, the Performance doc); `contexts`: whether the builds host their own sound contexts
    (else each is pooled and loads its plain state)"""
    perf = pfm.write(fx.performance(part))
    plugins = performance.Plugins(contexts={va.PLUGIN_ID: contexts, "org.oscairn.analog": contexts})
    rep, (doc, states), _, _ = performance.convert(perf, "t.pfm", Waves(None, None, []), plugins, None, None,
                                                   analog_engine=mode, va_coverage=coverage, **kw)
    node = next(n for n in doc["nodes"] if n["plugin"]["id"] in (va.PLUGIN_ID, "org.oscairn.analog"))
    return rep, states[node["key"]], doc


def analog(boxes=(), **common):
    """An AN-X Part with these common values and these controller boxes (1-based number: {values})."""
    p = fx.part(3, "Lead")
    fx.set_values(p, ("anx", "common"), "anx.common", **common)
    for n, v in dict(boxes).items():
        fx.set_values(p, ("ctrlbox", n - 1), "part.ctrlbox", Controller_Set_Switch=1, **v)
    return p


def patch_of(state):
    """{id: value} of the patch text in a VA state."""
    text = state.decode().split('"')[1]
    assert text.startswith("vcore-patch/1")
    return dict(t.split("=") for t in text.split()[1:])


class Table(unittest.TestCase):
    def test_every_engine_parameter_comes_from_a_block(self):
        p = fx.part(3)
        vals = va.values(p["anx"], p, 1)
        self.assertEqual(len(va.PARAMS), 671)
        self.assertEqual(set(vals), set(va.PARAMS))

    def test_the_table_matches_the_engine_source(self):
        root = os.environ.get("VA_SOURCE")
        if not root:
            self.skipTest("VA_SOURCE (a checkout or export of the engine) is not set")
        data = open(os.path.join(root, "core", "params.inc"), "rb").read()
        self.assertEqual(hashlib.sha256(data).hexdigest(), va.TABLE["params_sha256"],
                         "va_params.json is stale: run tools/import_va_params.py against the engine")

    def test_the_text_is_what_the_engine_writes(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "common"), "anx.common", Voltage_Drift=0, Amplitude_Level=300)
        text, outside = va.patch_text(va.values(p["anx"], p, 0))
        self.assertEqual(outside, [])
        self.assertEqual(text.split()[0], "vcore-patch/1")
        ids = [t.split("=")[0] for t in text.split()[1:]]
        order = [r[0] for r in va.TABLE["params"]]
        self.assertEqual(ids, sorted(ids, key=order.index))  # the engine's order
        self.assertIn("AmplitudeLevel=300", text)
        self.assertIn("VoltageDrift=0", text)  # the engine's default is 64, the converter's too: only a value away from it is named
        self.assertNotIn("Unison", text)


class Forms(unittest.TestCase):
    def test_the_states_are_the_shells_own_text(self):
        # as the shell saves them (src/plugin.cpp saveState; the SDK's saveSnapshot): shell values, then the patch text quoted, then the Output Bus
        self.assertEqual(va.state("vcore-patch/1 Ageing=90"), b'oscairn-va-state 5\n 1 0 16 ' + b"0.500488758 " * 8 + b'0 0 0 "vcore-patch/1 Ageing=90" 0\n')
        self.assertEqual(va.state("vcore-patch/1", ribbon=0.5), b'oscairn-va-state 5\n 1 0 16 ' + b"0.500488758 " * 8 + b'0.5 0 0 "vcore-patch/1" 0\n')
        self.assertEqual(va.snapshot("vcore-patch/1", 'He said "hi"'),
                         b'oscairn-va-contexts/5\n1 "He said \\"hi\\"" 1 0 16 ' + b"0.5004887580871582 " * 8 + b'0 0 0 "vcore-patch/1" 0\n' + b"0\n" * 7 + b"0 " * 16 + b"\n")

    def test_a_va_with_models_gets_the_yamaha_an_x_model_and_an_older_one_is_unchanged(self):
        plain = va.state("vcore-patch/1")
        for old in ("0.11.6", "0.12.1"):
            self.assertEqual(va.state("vcore-patch/1", version=old), plain)
            self.assertTrue(plain.endswith(b'" 0\n'))
        for legacy in ("0.13.0", "0.14.0"):
            self.assertEqual(va.state("vcore-patch/1", version=legacy), plain[:-1] + b" 1\n")
            self.assertTrue(va.snapshot("vcore-patch/1", "x", version=legacy).split(b"\n")[1].endswith(b'" 0 1'))
        new = va.state("vcore-patch/1", version="0.14.1")  # the model ID follows the Output Bus
        self.assertEqual(new, plain[:-1] + b" org.oscairn.va.yamaha-an-x\n")
        self.assertTrue(va.snapshot("vcore-patch/1", "x", version="0.14.1").split(b"\n")[1].endswith(b'" 0 org.oscairn.va.yamaha-an-x'))
        self.assertTrue(va.snapshot("vcore-patch/1", "x", version="0.12.1").split(b"\n")[1].endswith(b'" 0'))

    def test_a_converted_part_names_the_model_by_the_target_version(self):
        for version, tail in (("0.12.1", b'" 0\n'), ("0.13.0", b'" 0 1\n'), ("0.14.0", b'" 0 1\n'),
                              ("0.14.1", b'" 0 org.oscairn.va.yamaha-an-x\n')):
            perf = pfm.write(fx.performance(analog()))
            plugins = performance.Plugins(versions={va.PLUGIN_ID: version}, contexts={va.PLUGIN_ID: False})
            _, (doc, states), _, _ = performance.convert(perf, "t.pfm", Waves(None, None, []), plugins, None, None,
                                                         analog_engine="va", va_coverage=COVERED)
            node = next(n for n in doc["nodes"] if n["plugin"]["id"] == va.PLUGIN_ID)
            self.assertTrue(states[node["key"]].state.endswith(tail))


class Choice(unittest.TestCase):
    def test_key_assign_defaults_to_the_source_and_single_option_is_reported_for_multi(self):
        for mode in (0, 1):
            p = analog()
            fx.set_values(p, ("p1",), "part.p1", Key_Assign_Mode=mode)
            rep, ns, _ = convert(p, key_assign="single")
            self.assertEqual(patch_of(ns.state)["PartKeyAssignMode"], "0")
            items = [i for i in rep.parts[0]["items"] if i["param"] == "Key Assign Mode"]
            self.assertEqual([i["status"] for i in items], ["approximated"] if mode else [])
            rep, ns, _ = convert(p)
            self.assertEqual(patch_of(ns.state).get("PartKeyAssignMode", "1"), str(mode))
            self.assertEqual([i for i in rep.parts[0]["items"] if i["param"] == "Key Assign Mode"], [])

    def test_a_covered_part_goes_to_va_with_its_patch_in_the_engines_state(self):
        p = analog(Amplitude_Level=300, Voltage_Drift=0)
        fx.set_values(p, ("p2",), "part.p2", Volume=90, Pan=20)
        fx.set_values(p, ("p2",), "part.p2", Note_Limit_Low=36)
        rep, ns, doc = convert(p)
        self.assertEqual(rep.parts[0]["target"], "Oscairn VA")
        self.assertEqual(rep.parts[0]["va_blocked"], [])
        self.assertEqual(ns.plugin_id, va.PLUGIN_ID)
        self.assertTrue(ns.pool)  # the build says it does not host its own contexts
        state = ns.state.decode() if isinstance(ns.state, bytes) else ns.state
        self.assertTrue(state.startswith('oscairn-va-state 5\n 1 0 16 0.500488758 '))
        self.assertTrue(state.endswith('" 0 org.oscairn.va.yamaha-an-x\n'))
        v = patch_of(ns.state)
        self.assertEqual((v["AmplitudeLevel"], v["VoltageDrift"]), ("300", "0"))
        for held in ("PartVolume", "PartPan", "PartNoteLimitLow"):  # the Part's level, pan and limits are Oscairn's, not the engine's
            self.assertNotIn(held, v)
        self.assertEqual(doc["parts"][0]["level"], performance.levels.part_level(90, pfm.defaults("part.p2")["Dry Level"], 20)[0])
        self.assertEqual(doc["nodes"][0]["plugin"]["version"], "0.18.2")

    def test_a_build_with_its_own_contexts_gets_the_contexts_snapshot(self):
        _, ns, _ = convert(analog(Voltage_Drift=0), contexts=True)
        self.assertFalse(ns.pool)
        lines = ns.state.decode().split("\n")
        self.assertEqual(lines[0], "oscairn-va-contexts/5")
        self.assertTrue(lines[1].startswith('1 "Lead" 1 0 16 0.5004887580871582 '))
        self.assertEqual(lines[2:], ["0"] * 7 + ["0 " * 16, ""])  # eight sounds
        _, plain, _ = convert(analog(Voltage_Drift=0))
        self.assertEqual(lines[1].split(" ", 13)[13], plain.state.decode().split("\n")[1].split(" ", 12)[12])  # the same patch text

    def test_an_uncovered_part_still_goes_to_va_and_the_report_lists_what_was_neutralised(self):
        seen = []
        cov = blocks("drift over 64: not measured", "VoltageDrift", 100)
        rep, ns, _ = convert(analog(Voltage_Drift=100), coverage=lambda t: seen.append(t) or cov(t))
        sec = rep.parts[0]
        self.assertEqual((sec["target"], ns.plugin_id), ("Oscairn VA", va.PLUGIN_ID))
        self.assertIn("VoltageDrift=100", seen[0])
        self.assertNotIn("VoltageDrift", seen[1])  # the engine's default, 64, is not written; checked again
        self.assertNotIn("VoltageDrift", patch_of(ns.state))
        self.assertEqual([(i["status"], i["block"], i["param"], i["note"]) for i in sec["items"] if i["block"] == "va"],
                         [("dropped", "va", "VoltageDrift", "drift over 64: not measured; set to the engine's default 64")])
        self.assertEqual(report.summary([rep])["va_blocked"], [("VoltageDrift", 1)])

    def test_a_value_outside_a_measured_range_is_clamped_into_it_and_a_box_is_switched_off(self):
        vals = {"Filter Cutoff EG Decay Time": (100, "anx.common", "Filter Cutoff EG Decay Time"),
                "Box2 Controller Set Switch": (1, "part.ctrlbox", "Controller Set Switch")}
        gaps = [{"param": "FilterCutoffEGDecayTime", "value": 100, "why": "decay (with its boxes): law measured 144-255"},
                {"param": "Box2ControllerSetDestination", "value": 99, "why": "controller box destination: not built"}]
        va.fix(vals, gaps)
        self.assertEqual((vals["Filter Cutoff EG Decay Time"][0], vals["Box2 Controller Set Switch"][0]), (144, 0))
        self.assertEqual([g["fix"] for g in gaps], ["clamped to 144, the range its law was measured over", "box 2 switched off"])

    def test_a_box_on_an_envelope_follower_is_switched_off_though_the_engine_plays_it(self):
        for src, on in ((21, True), (22, False), (37, False)):
            p = analog(Voltage_Drift=0)
            fx.set_values(p, ("ctrlbox", 2), "part.ctrlbox", _={"Controller Set Switch": 1, "Controller Set Source": src,
                                                                "Controller Set Destination": 131, "Controller Set Polarity": 1})
            rep, ns, _ = convert(p)  # an engine that covers everything
            self.assertEqual(patch_of(ns.state).get("Box3ControllerSetSwitch", "0") == "1", on)
            self.assertEqual([(i["status"], i["param"], i["value"]) for i in rep.parts[0]["items"] if i["block"] == "va"],
                             [] if on else [("dropped", "Box3ControllerSetSource", src)])

    def test_surge_never_asks_the_engine(self):
        def never(text):
            raise AssertionError("asked")
        self.assertEqual(convert(analog(Voltage_Drift=0), mode="surge", coverage=never)[0].parts[0]["target"], "Oscairn Analog")

    def test_a_value_still_reported_at_the_engines_default_is_kept_and_noted(self):
        p = analog(Voltage_Drift=0)
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Resonance=50)
        gap = {"param": "Filter1FilterResonance", "value": 0, "why": "resonance at high cutoffs: the fit misses by over 1 dB"}
        rep, ns, _ = convert(p, coverage=lambda text: [dict(gap)])  # whatever the resonance, the engine reports it
        fixes = [b["fix"] for b in rep.parts[0]["va_blocked"]]
        self.assertEqual(fixes, ["set to the engine's default 0", "kept at the Part's 50: the engine still reports it at its default"])
        self.assertEqual(patch_of(ns.state)["Filter1FilterResonance"], "50")

    def test_a_value_outside_the_engines_range_is_clamped(self):
        p = analog(Voltage_Drift=0)
        fx.set_values(p, ("anx", "common"), "anx.common", Ageing=300)
        text, outside = va.patch_text(va.values(p["anx"], p, 0))
        self.assertEqual(outside, ["Ageing"])
        rep, ns, _ = convert(p)
        self.assertEqual(rep.parts[0]["target"], "Oscairn VA")
        b = rep.parts[0]["va_blocked"][0]
        self.assertEqual((b["param"], b["value"], b["status"]), ("Ageing", 300, "approximated"))
        self.assertEqual(patch_of(ns.state)["Ageing"], str(va.PARAMS["Ageing"][2]))


class Controls(unittest.TestCase):
    BOX = {"Controller_Set_Source": 8, "Controller_Set_Destination": 143, "Controller_Set_Ratio": 128 + 64}

    def test_a_knob_box_targets_the_plugins_knob_parameter(self):
        p = analog({1: self.BOX, 2: {**self.BOX, "Controller_Set_Source": 10, "Controller_Set_Destination": 140}},
                   Voltage_Drift=0)
        fx.set_values(p, ("p2",), "part.p2", Assignable_Knob_1_Value=1023, Assignable_Knob_3_Value=200)
        rep, ns, doc = convert(p)
        sec = rep.parts[0]
        self.assertEqual(sec["target"], "Oscairn VA")
        node = next(n["key"] for n in doc["nodes"] if n["plugin"]["id"] == va.PLUGIN_ID)
        by_name = {c["name"]: c for c in doc["controls"]}
        self.assertEqual(sorted(by_name), ["Assign 1", "Assign 3"])
        for name, param in (("Assign 1", 3), ("Assign 3", 5)):  # ids 3-10 are knobs 1-8 (the engine's docs/parameters.md)
            t = by_name[name]["targets"]
            self.assertEqual([(x["kind"], x["node"], x["param"], x["start"], x["end"]) for x in t], [("parameter", node, param, 0.0, 1.0)])
        self.assertEqual(by_name["Assign 3"]["value"], 200 / 1023)
        self.assertEqual({a["control"] for a in doc["assignments"]}, {"knob:1", "knob:3"})
        v = patch_of(ns.state)
        self.assertEqual((v["PartAssignableKnob1Value"], v["PartAssignableKnob3Value"], v["Box1ControllerSetSwitch"]), ("1023", "200", "1"))
        state = ns.state.decode().split("\n")[1].split()
        self.assertEqual((state[3], state[5]), ("1", "0.195503429"))  # the knob parameters start at the patch's own values
        warned = [i for i in sec["items"] if i["block"].startswith("part.ctrlbox[")]
        self.assertEqual([i["value"] for i in warned], [143, 140])  # judged at the stored values: a warning, not a block
        self.assertEqual([i["status"] for i in warned], ["approximated"] * 2)

    def convert_with_common(self, part, mode="auto", **c2):
        perf = fx.performance(part)
        fx.set_values(perf["common"], ("c2",), "common.c2", **c2)
        rep, (doc, states), _, _ = performance.convert(pfm.write(perf), "t.pfm", Waves(None, None, []),
                                                       performance.Plugins(contexts={va.PLUGIN_ID: False}), None, None,
                                                       analog_engine=mode, va_coverage=COVERED)
        return rep, states[next(n for n in doc["nodes"] if n["plugin"]["id"] in (va.PLUGIN_ID, "org.oscairn.analog"))["key"]]

    def test_the_performances_filter_offsets_are_folded_into_the_parts_unit_for_unit(self):
        p = analog(Voltage_Drift=0)
        fx.set_values(p, ("p2",), "part.p2", FEG_Depth=70, Filter_Cutoff_Frequency=64)
        _, ns = self.convert_with_common(p, FEG_Depth=65, Cutoff_Frequency=63)  # the performance's +1 and -1
        v = patch_of(ns.state)
        self.assertEqual((v["PartFEGDepth"], v["PartFilterCutoffFrequency"]), ("71", "63"))
        _, ns = self.convert_with_common(p, FEG_Depth=64, Cutoff_Frequency=64)  # neutral: the part's own
        v = patch_of(ns.state)
        self.assertEqual((v["PartFEGDepth"], "PartFilterCutoffFrequency" in v), ("70", False))
        fx.set_values(p, ("p2",), "part.p2", FEG_Depth=127)
        _, ns = self.convert_with_common(p, FEG_Depth=127)  # clamped to the parameter's range
        self.assertEqual(patch_of(ns.state)["PartFEGDepth"], "127")

    def test_each_part_gets_the_offsets_once_on_whichever_engine_it_lands(self):
        p = analog(Voltage_Drift=0)
        fx.set_values(p, ("p2",), "part.p2", FEG_Depth=70, Filter_Cutoff_Frequency=64)
        for mode in ("va", "surge"):
            rep, ns = self.convert_with_common(p, mode, FEG_Depth=65, Cutoff_Frequency=63)
            _, plain = self.convert_with_common(p, mode)
            self.assertNotEqual(ns.state, plain.state, mode)  # the Performance's offsets reach the node
            items = [(i["block"], i["param"], i["status"]) for i in rep.parts[0]["items"] if i["block"] == "part.p2"]
            self.assertNotIn(("part.p2", "FEG Depth", "dropped"), items, mode)  # and neither engine drops them
            self.assertNotIn(("part.p2", "Filter Cutoff Frequency", "dropped"), items, mode)
        _, a = self.convert_with_common(p, "va", FEG_Depth=65, Cutoff_Frequency=63)
        self.assertEqual(patch_of(a.state)["PartFEGDepth"], "71")  # the Part's 70 plus 1, once

    def test_the_super_knob_chain_ends_on_the_knob_parameter(self):
        p = analog({1: self.BOX}, Voltage_Drift=0)
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("ctrlbox", 0), "common.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=8,
                      Controller_Set_Destination=226, Controller_Set_Ratio=128 + 64, Controller_Set_Polarity=0)
        fx.set_values(perf["common"], ("c1",), "common.c1", Assignable_Knob1_Link_Switch=1)
        rep, (doc, states), _, _ = performance.convert(pfm.write(perf), "t.pfm", Waves(None, None, []),
                                                       performance.Plugins(contexts={va.PLUGIN_ID: False}), None, None,
                                                       analog_engine="auto", va_coverage=COVERED)
        by_id = {c["id"]: c for c in doc["controls"]}
        sk = next(c for c in doc["controls"] if c["name"] == "Super Knob")
        common = by_id[sk["targets"][0]["control"]]
        part_knob = by_id[common["targets"][0]["control"]]
        self.assertEqual((part_knob["name"], part_knob["targets"][0]["param"], part_knob["targets"][0]["node"]), ("Assign 1", 3, "node-1"))

    def test_a_box_the_engine_refuses_is_switched_off(self):
        p = analog({1: {**self.BOX, "Controller_Set_Source": 1}}, Voltage_Drift=0)  # the mod wheel
        rep, ns, _ = convert(p, coverage=blocks("controller box source: only the assignable knobs (static) are built", "Box1ControllerSetSource", 1))
        self.assertEqual(rep.parts[0]["target"], "Oscairn VA")
        self.assertNotIn("Box1ControllerSetSwitch", patch_of(ns.state))  # off: the engine's default
        self.assertEqual(va.engine_boxes(p), [(1, 1, 143)])

    def test_a_midi_source_box_is_the_engines_and_makes_no_control(self):
        p = analog({1: {**self.BOX, "Controller_Set_Source": 3}}, Voltage_Drift=0)  # foot controller 1 reaches the plugin as MIDI
        rep, ns, doc = convert(p)
        self.assertEqual(rep.parts[0]["target"], "Oscairn VA")
        self.assertEqual(doc["controls"], [])
        self.assertEqual(patch_of(ns.state)["Box1ControllerSetSource"], "3")
        self.assertEqual([i for i in rep.parts[0]["items"] if i["block"] == "part.ctrlbox[1]" and i["status"] == "dropped"], [])

    def test_the_ribbon_and_the_switches_are_the_plugins_parameters_11_to_13(self):
        p = analog({1: {**self.BOX, "Controller_Set_Source": 6}, 2: {**self.BOX, "Controller_Set_Source": 16, "Controller_Set_Destination": 140},
                    3: {**self.BOX, "Controller_Set_Source": 17, "Controller_Set_Destination": 141}}, Voltage_Drift=0)
        rep, ns, doc = convert(p)
        self.assertEqual(rep.parts[0]["target"], "Oscairn VA")
        node = next(n["key"] for n in doc["nodes"] if n["plugin"]["id"] == va.PLUGIN_ID)
        got = {c["name"]: [(t["node"], t["param"], t["start"], t["end"]) for t in c["targets"]] for c in doc["controls"]}
        self.assertEqual(got, {"Ribbon": [(node, 11, 0.0, 1.0)], "Assign Switch 1": [(node, 12, 0.0, 1.0)], "Assign Switch 2": [(node, 13, 0.0, 1.0)]})
        shell = ns.state.decode().split("\n")[1].split()
        self.assertEqual(shell[11:14], ["0.5", "0", "0"])  # the ribbon rests where its control does, the switches off

    def test_a_box_on_the_part_volume_is_the_parts_level_and_does_not_block(self):
        p = analog({1: {"Controller_Set_Source": 8, "Controller_Set_Destination": 55, "Controller_Set_Ratio": 128 + 20}}, Voltage_Drift=0)
        seen = []
        rep, ns, doc = convert(p, coverage=lambda t: seen.append(t) or [])
        self.assertEqual(rep.parts[0]["target"], "Oscairn VA")
        self.assertNotIn("Box1ControllerSetSwitch", seen[0])  # the engine does not see the box: Oscairn's part level holds it
        self.assertEqual([t["kind"] for c in doc["controls"] for t in c["targets"]], ["partLevel"])


class Switch(unittest.TestCase):
    def test_the_version_is_pinned_to_the_one_tested(self):
        self.assertEqual(performance.SUPPORTED[va.PLUGIN_ID], "0.18.2")
        self.assertTrue(published.supported(va.PLUGIN_ID, "0.18.2"))
        self.assertFalse(published.supported(va.PLUGIN_ID, "0.8.0"))
        self.assertFalse(published.supported(va.PLUGIN_ID, "0.17.0"))
        self.assertEqual(cli.pins(["org.oscairn.va=0.18.2"]), {va.PLUGIN_ID: "0.18.2"})
        self.assertEqual(va.TABLE["plugin"], "0.18.2")

    def test_va_needs_the_engines_coverage_tool_and_auto_is_gone(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "400001-Performance.pfm")
            open(src, "wb").write(pfm.write(fx.performance(analog(Voltage_Drift=0))))
            with mock_env({"PERFCONV_VCBENCH": "", "PATH": tmp}), self.assertRaises(SystemExit) as e:  # va is the default
                cli.main(["convert", src, "--out", os.path.join(tmp, "out"), "--plugin-dir", tmp, "--sample-engine", "sfizz"])
            self.assertIn("vcbench", str(e.exception))
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                cli.main(["convert", src, "--out", os.path.join(tmp, "out"), "--analog-engine", "auto"])

    def test_surge_stays_selectable(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "400001-Performance.pfm")
            open(src, "wb").write(pfm.write(fx.performance(analog(Voltage_Drift=0))))
            with redirect_stdout(io.StringIO()):
                cli.main(["convert", src, "--out", os.path.join(tmp, "out"), "--plugin-dir", tmp, "--no-archive", "--analog-engine", "surge",
                          "--sample-engine", "sfizz", "--fm-engine", "fm"])
            rep = json.load(open(os.path.join(tmp, "out", "report.json")))
            self.assertEqual(rep["performances"][0]["parts"][0]["target"], "Oscairn Analog")

    def test_0_18_2_part_scene_offsets_and_motion_lanes(self):
        # VA 0.18.2 adds Part Scene offset parameters 79-85 (Cutoff, Resonance, FEG Depth, AEG A/D/S/R)
        # and Motion Lane parameters 86-89 (box sources 18-21).
        self.assertEqual([va.motion_lane_param(s) for s in (17, 18, 19, 20, 21, 22)],
                         [None, 86, 87, 88, 89, None])
        perf = fx.performance(analog())
        fx.set_values(perf["common"], ("scenes", 0, "s1"), "common.scene1",
                      Scene_Mixing_Memorize_Switch=1, Scene_AEG_Memorize_Switch=1)
        fx.set_values(perf["parts"][0], ("scenes", 0), "part.scene",
                      _={"Filter Cutoff Frequency": 74, "Filter Resonance/ Width": 60, "FEG Depth": 70,
                         "AEG Attack Time": 68, "AEG Decay Time": 62, "AEG Sustain Level": 66, "AEG Release Time": 58})
        raw = pfm.write(perf)
        # On 0.18.2: all 7 offsets become scene parameter values (ids 79-85)
        plugins = performance.Plugins(versions={va.PLUGIN_ID: "0.18.2"})
        rep, (doc, _), _, _ = performance.convert(raw, "t.pfm", Waves(None, None, []), plugins, None, None,
                                                  analog_engine="va", va_coverage=COVERED)
        node_key = next(n["key"] for n in doc["nodes"] if n["plugin"]["id"] == va.PLUGIN_ID)
        scene1 = doc["scenes"][0]
        self.assertIn("parameters", scene1["scope"])
        got = {v["param"]: v["value"] for v in scene1["values"] if v["node"] == node_key}
        self.assertEqual(got, {79: 10, 80: -4, 81: 6, 82: 4, 83: -2, 84: 2, 85: -6})
        # On 0.17.0: offsets are dropped, not emitted as scene parameters
        old_plugins = performance.Plugins(versions={va.PLUGIN_ID: "0.17.0"})
        old_rep, (old_doc, _), _, _ = performance.convert(raw, "t.pfm", Waves(None, None, []), old_plugins, None, None,
                                                          analog_engine="va", va_coverage=COVERED)
        self.assertEqual([v for v in old_doc["scenes"][0]["values"] if v["param"] in range(79, 86)], [])
        self.assertTrue(any(i["status"] == "dropped" and i["param"] == "Filter Cutoff Frequency"
                            for i in old_rep.parts[0]["items"]))

    def test_va_coverage_counts_and_ranks_anx_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tool = os.path.join(tmp, "vcbench")
            with open(tool, "w") as f:
                f.write("#!/bin/sh\n"
                        "rc=0\n"
                        "if grep -q 'Filter1FilterType=2' \"$2\"; then echo 'not covered: Filter1FilterType=2: band-pass'; rc=1; fi\n"
                        "if grep -q 'Box1ControllerSetSwitch=1' \"$2\" && grep -q 'Box1ControllerSetDestination=99' \"$2\"; then echo 'not covered: Box1ControllerSetDestination=99: unknown dest'; rc=1; fi\n"
                        "exit $rc\n")
            os.chmod(tool, 0o755)
            p_ok = analog()
            p_bp = analog()
            fx.set_values(p_bp, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=2)
            p_both = analog({1: {"Controller_Set_Source": 1, "Controller_Set_Destination": 99, "Controller_Set_Ratio": 192}})
            fx.set_values(p_both, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=2)
            src = os.path.join(tmp, "400001-Performance.pfm")
            with open(src, "wb") as f:
                f.write(pfm.write(fx.performance(p_ok, p_bp, p_both)))
            lst = os.path.join(tmp, "list.txt")
            with open(lst, "w") as f:
                f.write(src + "\n")
            out = os.path.join(tmp, "va-cov.json")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["va-coverage", "@" + lst, "--va-coverage", tool, "--json", out])
            self.assertEqual(rc, 0)
            with open(out) as f:
                data = json.load(f)
            s = data["summary"]
            self.assertEqual((s["parts"], s["covered"], s["best_effort"]), (3, 1, 2))
            self.assertEqual(s["reasons"], [
                ["Filter1FilterType=2", 2, 1],
                ["BoxNControllerSetDestination=99", 1, 0],
            ])
            self.assertEqual(s["combinations"], [[["BoxNControllerSetDestination=99", "Filter1FilterType=2"], 1]])
            self.assertIn("1 / 3 fully covered, 2 best effort", buf.getvalue())
            self.assertIn("Filter1FilterType=2", buf.getvalue())


class mock_env:
    def __init__(self, env):
        self.env, self.old = env, {}

    def __enter__(self):
        for k, v in self.env.items():
            self.old[k] = os.environ.get(k)
            os.environ[k] = v

    def __exit__(self, *a):
        for k, v in self.old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


@unittest.skipUnless(os.environ.get("VCBENCH"), "VCBENCH (the engine's vcbench) is not set")
class TheEngine(unittest.TestCase):
    """The engine's own report, from the vcbench built with the plugin."""

    @staticmethod
    def covered(boxes=(), drift=0):
        p = analog(boxes, Voltage_Drift=drift)  # a filter cutoff of 500 is inside what the engine measured
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Cutoff=500)
        fx.set_values(p, ("anx", "filt", 1, "filt"), "anx.filt", Filter_Type=0)  # the engine does not build a controller box that moves an active filter 2
        return p

    def test_its_verdict_decides(self):
        cov = va.Coverage(os.environ["VCBENCH"])
        rep, _, _ = convert(self.covered(), coverage=cov)
        self.assertEqual(rep.parts[0]["target"], "Oscairn VA", rep.parts[0].get("va_blocked"))
        p = self.covered(drift=100)
        fx.set_values(p, ("anx", "common"), "anx.common", Ageing=40)  # ageing under 100 is not covered: best effort
        rep, _, _ = convert(p, coverage=cov)
        self.assertEqual(rep.parts[0]["target"], "Oscairn VA")
        self.assertEqual(rep.parts[0]["va_blocked"], [])  # 0.15.1 covers ageing

    def test_0_8_0_covers_the_saturators(self):
        p = self.covered()
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Saturator_Drive=8)  # a measured drive
        rep, ns, _ = convert(p, coverage=va.Coverage(os.environ["VCBENCH"]))
        self.assertEqual(rep.parts[0]["va_blocked"], [])
        self.assertEqual(patch_of(ns.state)["Filter1FilterSaturatorDrive"], "8")

    def test_0_9_0_covers_unison_mode_1(self):
        p = self.covered()
        fx.set_values(p, ("anx", "common"), "anx.common", Unison=1, Unison_Detune=3)
        rep, ns, _ = convert(p, coverage=va.Coverage(os.environ["VCBENCH"]))
        self.assertEqual(rep.parts[0]["va_blocked"], [])
        self.assertEqual(patch_of(ns.state)["Unison"], "1")

    def test_a_knob_box_on_the_filter_envelope_is_covered_by_the_engine(self):
        p = self.covered({1: {"Controller_Set_Source": 8, "Controller_Set_Destination": 143, "Controller_Set_Ratio": 128 + 64}})
        vals = va.values(p["anx"], p, 0)
        self.assertEqual(va.Coverage(os.environ["VCBENCH"])(va.patch_text(vals)[0]), [])
        self.assertEqual(va.engine_boxes(p), [(1, 8, 143)])

    def test_moving_the_knob_parameter_through_the_abi_changes_the_sound(self):
        src, plugin = os.environ.get("VA_SOURCE"), os.environ.get("VA_PLUGIN")
        if not (src and plugin):
            self.skipTest("VA_SOURCE and VA_PLUGIN (the built plugin) are not set")
        p = self.covered({1: {"Controller_Set_Source": 8, "Controller_Set_Destination": 143, "Controller_Set_Ratio": 128 + 10}})
        fx.set_values(p, ("anx", "common"), "anx.common", Filter_Cutoff_EG_Sustain_Level=511)
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Cutoff=400)
        fx.set_values(p, ("p2",), "part.p2", Assignable_Knob_1_Value=0)
        fx.set_values(p, ("anx", "common"), "anx.common", Voltage_Drift=100, Ageing=40)  # best effort: ageing neutralised, drift 100 covered
        rep, ns, doc = convert(p, coverage=va.Coverage(os.environ["VCBENCH"]))
        self.assertEqual(rep.parts[0]["va_blocked"], [])  # 0.15.1 covers ageing
        self.assertEqual(ns.plugin_id, va.PLUGIN_ID)
        with tempfile.TemporaryDirectory() as tmp:
            exe, state = os.path.join(tmp, "check"), os.path.join(tmp, "state")
            open(state, "wb").write(ns.state)
            here = os.path.dirname(os.path.abspath(__file__))
            subprocess.run(["c++", "-std=c++17", "-O1", "-I", os.path.join(src, "tests"), "-I", os.path.join(src, "third_party/clap/include"),
                            "-I", os.path.join(src, "third_party/oscairn-clap/include"), os.path.join(here, "va_knob_check.cpp"), "-o", exe],
                           check=True)
            param = next(t["param"] for c in doc["controls"] for t in c["targets"])
            r = subprocess.run([exe, plugin, state, str(param)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
