"""--drawbar-organ: AWM2 Parts built from the drawbar waveforms -> Oscairn Organ (perfconv/organ.py)."""
import io
import json
import os
import struct
import tempfile
import unittest
from contextlib import redirect_stdout

from perfconv import cli, organ, performance, pfm, report
from perfconv.sources.yamaha.waves import Waves
from tests import fixtures as fx


def drawbar_part(levels, extra=(), name="Organ"):
    """An AWM2 Part with one drawbar element per (waveform number, level), then `extra` (number, level) elements."""
    els = [*levels, *extra]
    p = fx.part(0, name, elements=len(els))
    for i, (number, level) in enumerate(els):
        fx.set_values(p, ("elements", i, "e1"), "el.e1", Element_Switch=1)
        fx.set_values(p, ("elements", i, "osc"), "el.osc", _={"Wave Select": 0, "Wave Number": number})
        fx.set_values(p, ("elements", i, "amp"), "el.amp", _={"Element Level": level})
    return p


def words(state):
    assert state[:4] == organ.STATE_MAGIC
    version, *v = struct.unpack_from("<I25I", state, 4)
    at = 4 + 4 * 26
    n, = struct.unpack_from("<I", state, at)
    model = state[at + 4:at + 4 + n].decode()
    sha_len, = struct.unpack_from("<I", state, at + 4 + n)
    return version, v, model, sha_len, len(state) == at + 8 + n + sha_len


class Recognise(unittest.TestCase):
    def test_drawbar_elements_are_an_organ(self):
        found, why = organ.recognise(drawbar_part([(491, 127), (493, 127), (521, 60)]))
        self.assertEqual((found, why), ([(1, 491), (2, 493), (3, 521)], None))

    def test_the_second_footage_set_is_drawbars_too(self):
        found, _ = organ.recognise(drawbar_part([(500, 127), (508, 127)]))
        self.assertEqual([organ.DRAWBARS[n] for _, n in found], [0, 8])

    def test_a_part_without_drawbars_is_not_one(self):
        self.assertEqual(organ.recognise(drawbar_part([(6, 127)])), (None, None))
        self.assertEqual(organ.recognise(drawbar_part([(521, 127)])), (None, None))  # percussion alone

    def test_off_and_silent_elements_do_not_count(self):
        p = drawbar_part([(491, 127)], extra=[(6, 0), (7, 127)])
        fx.set_values(p, ("elements", 2, "e1"), "el.e1", Element_Switch=0)
        self.assertEqual(organ.recognise(p), ([(1, 491)], None))

    def test_what_keeps_a_part_on_the_sample_engine(self):
        def with_(block, **values):
            p = drawbar_part([(491, 127), (493, 100)])
            fx.set_values(p, ("elements", 1, block), "el." + block, _={k.replace("_", " "): v for k, v in values.items()})
            return organ.recognise(p)
        for (block, values), said in [(("osc", {"Wave_Number": 543}), "another waveform (0:543)"),
                                      (("osc", {"Wave_Select": 1}), "another waveform (1:493)"),
                                      (("osc", {"XA_Control": 2}), "XA Control 2"),
                                      (("pitch", {"Coarse_Tune": 64 + 12}), "tuned 12 semitones"),
                                      (("osc", {"Note_Limit_Low": 36}), "key or velocity limits"),
                                      (("osc", {"Velocity_Limit_Low": 64}), "key or velocity limits")]:
            with self.subTest(said=said):
                found, why = with_(block, **values)
                self.assertIsNone(found)
                self.assertEqual(why, "element 2 " + ("plays " if "waveform" in said else "has " if "tuned" not in said else "is ") + said)


class Values(unittest.TestCase):
    def values(self, p):
        sec = {"converted": 0, "items": []}
        found, _ = organ.recognise(p)
        return organ.values(sec, p, found), sec["items"]

    def test_levels_to_drawbar_positions_by_the_n_8_law(self):
        # 127 full; 90 is -6.0 dB (0.501 -> 4); 64 is -12.0 dB (0.251 -> 2); 13 is -39.8 dB (-> 0)
        v, items = self.values(drawbar_part([(491, 127), (492, 90), (493, 64), (494, 13)]))
        self.assertEqual(v[:9], [8, 4, 2, 0, 0, 0, 0, 0, 0])
        approx = {i["param"]: i for i in items if i["block"] == "organ"}
        self.assertNotIn("Drawbar 16'", approx)  # exact
        self.assertIn("-6.0 dB to position 4", approx["Drawbar 5 1/3'"]["note"])
        self.assertIn("to position 0", approx["Drawbar 4'"]["note"])
        self.assertEqual(approx["Volume"]["status"], "approximated")

    def test_elements_of_one_footage_add_and_clamp(self):
        v, _ = self.values(drawbar_part([(493, 90), (502, 90), (491, 127), (500, 127)]))
        self.assertEqual((v[0], v[2]), (8, 8))  # 2 x 0.501 -> 8.02 -> 8; 2 x 1.0 clamped to 8

    def test_percussion_and_key_click(self):
        v, items = self.values(drawbar_part([(493, 127)]))
        self.assertEqual((v[organ.PERCUSSION_ON], v[organ.KEY_CLICK_LEVEL]), (0, 0))  # no click element: no click
        v, items = self.values(drawbar_part([(493, 127)], extra=[(521, 127), (524, 90)]))
        self.assertEqual((v[organ.PERCUSSION_ON], v[organ.KEY_CLICK_LEVEL]), (1, 5))
        self.assertEqual(v[organ.CANCEL_1FT], 0)  # the source's 1' keeps sounding with its percussion
        params = {i["param"] for i in items if i["block"] == "organ"}
        self.assertTrue({"Percussion", "Key Click"} <= params)

    def test_the_measured_percussion_waveform_is_the_3rd_harmonic(self):
        v, items = self.values(drawbar_part([(493, 127)], extra=[(521, 60)]))
        self.assertEqual((v[organ.PERCUSSION_ON], v[organ.PERCUSSION_HARMONIC], v[11], v[12]), (1, 1, 0, 0))  # 3rd, fast, soft
        self.assertIn("3rd harmonic", next(i for i in items if i["param"] == "Percussion")["note"])
        v, items = self.values(drawbar_part([(493, 127)], extra=[(522, 60)]))  # not measured: the organ's defaults
        self.assertEqual((v[organ.PERCUSSION_ON], v[organ.PERCUSSION_HARMONIC]), (1, 0))
        self.assertIn("not measured", next(i for i in items if i["param"] == "Percussion")["note"])

    def test_element_level_boxes_count_at_their_sources_positions(self):
        # knob 1 (source 8) stored at full, a unipolar box +63 on element level (60): element 2 at level 0 rests at 126
        p = drawbar_part([(491, 127), (493, 0)])
        fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": 1023})
        fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", _={"Controller Set Switch": 1, "Controller Set Source": 8,
                                                            "Controller Set Destination": 60, "Controller Set Ratio": 128 + 63,
                                                            "Controller Set Polarity": 0})
        fx.set_values(p, ("elements", 0, "e1"), "el.e1", _={"Controller Set 1 Switch": 0})  # element 1 does not follow it
        fx.set_values(p, ("elements", 1, "e1"), "el.e1", _={"Controller Set 1 Switch": 1})
        self.assertEqual(organ.recognise(p), ([(1, 491)], None))  # without the boxes element 2 is silent
        boxes = performance._raw_boxes(p, report.Block({"converted": 0, "items": []}, "part.p2", p["p2"]))
        found, why = organ.recognise(p, boxes)
        self.assertEqual((found, why), ([(1, 491), (2, 493)], None))
        sec = {"converted": 0, "items": []}
        v = organ.values(sec, p, found, boxes)
        self.assertEqual(v[:3], [8, 0, 8])  # 126 is -0.1 dB: position 8
        held = [i for i in sec["items"] if i["block"] == "el[2].e1" and i["param"] == "Controller Set 1 Switch"]
        self.assertEqual((held[0]["status"], held[0]["value"]), ("approximated", 63))
        self.assertFalse([i for i in sec["items"] if i["block"] == "el[1].e1"])

    def test_no_robbing_and_the_other_parameters_at_their_defaults(self):
        v, _ = self.values(drawbar_part([(493, 127)]))
        self.assertEqual(v[organ.ROBBING], 0.0)
        self.assertEqual([v[i] for i in (10, 11, 12, 13, 14, 15, 16, 18, 19, 20, 23)], [0, 0, 0, 0, 0, 0.7, 0, 0, 0, 0, -3.0])

    def test_what_the_organ_does_not_have_is_reported_per_element(self):
        p = drawbar_part([(493, 127)])
        fx.set_values(p, ("elements", 0, "amp"), "el.amp", _={"AEG Attack Time": 90})
        _, items = self.values(p)
        attack = [i for i in items if i["block"] == "el[1].amp" and i["param"] == "AEG Attack Time"]
        self.assertEqual(attack[0]["status"], "dropped")
        self.assertIn("its own envelope", attack[0]["note"])
        self.assertFalse([i for i in items if i["param"] in organ.RECOGNISED or i["param"] == "Element Level"])


class State(unittest.TestCase):
    def test_the_plugins_version_9_state_with_the_built_in_model(self):
        v = list(organ.DEFAULTS)
        v[0], v[organ.ROBBING] = 5, -12.0
        version, got, model, sha_len, whole = words(organ.state(v))
        self.assertEqual((version, model, sha_len, whole), (9, "org.oscairn.organ.oscairn", 0, True))
        self.assertEqual(got[0], 5)
        self.assertEqual(got[15], 700000)  # Volume 0.7 in millionths
        self.assertEqual(struct.unpack("<i", struct.pack("<I", got[21]))[0], -12_000_000)  # signed millionths
        self.assertEqual(len(organ.DEFAULTS), 25)


class Convert(unittest.TestCase):
    def convert(self, perf, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            waves = Waves(preset=fx.write_waves(tmp, 6, 491, 493))
            rep, (doc, states), sounds, _ = fx.convert(pfm.write(perf), "x.pfm", waves, performance.Plugins(), pcm_packs=fx.FakePacks(), **kw)
        return rep, doc, states

    def test_off_by_default_the_sample_engine_plays_it(self):
        rep, doc, _ = self.convert(fx.performance(drawbar_part([(491, 127), (493, 127)])))
        self.assertEqual(rep.parts[0]["target"], "Oscairn Sampler")
        self.assertNotIn(organ.PLUGIN_ID, [n["plugin"]["id"] for n in doc["nodes"]])
        self.assertNotIn("organ_not_mapped", rep.parts[0])

    def test_the_option_writes_an_organ_node(self):
        perf = fx.performance(drawbar_part([(491, 127), (493, 90)]), fx.part(0, "Piano"))
        rep, doc, states = self.convert(perf, drawbar_organ=True)
        self.assertEqual(rep.parts[0]["target"], "Oscairn Organ")
        node = next(n for n in doc["nodes"] if n["plugin"]["id"] == organ.PLUGIN_ID)
        self.assertEqual(node["plugin"]["version"], "0.3.3")
        self.assertEqual(node.get("assets", []), [])  # the built-in voicing model: nothing to install
        _, v, _, _, _ = words(states[node["key"]].state)
        self.assertEqual(v[:3], [8, 0, 4])
        self.assertEqual(rep.parts[1]["target"], "Oscairn Sampler")  # not a drawbar organ

    def test_a_part_it_cannot_map_is_reported_and_stays(self):
        rep, doc, _ = self.convert(fx.performance(drawbar_part([(491, 127)], extra=[(540, 60)])), drawbar_organ=True)
        self.assertEqual(rep.parts[0]["organ_not_mapped"], "element 2 plays another waveform (0:540)")
        self.assertNotIn(organ.PLUGIN_ID, [n["plugin"]["id"] for n in doc["nodes"]])

    def test_supported_series_and_plugin_file(self):
        self.assertEqual(performance.SUPPORTED[organ.PLUGIN_ID], "0.3")
        self.assertEqual(performance.PLUGIN_FILES[organ.PLUGIN_ID], "oscairn-organ.clap")
        self.assertEqual(performance.ENGINE_NAMES[organ.PLUGIN_ID], "Oscairn Organ")


class Flag(unittest.TestCase):
    def run_cli(self, *flags):
        fx.stand_in_engines(self)
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "400001-Performance.pfm")
            with open(src, "wb") as f:
                f.write(pfm.write(fx.performance(drawbar_part([(491, 127), (493, 127)]))))
            with redirect_stdout(io.StringIO()):
                cli.main(["convert", src, "--out", os.path.join(tmp, "out"), "--plugin-dir", tmp, "--no-archive",
                          "--waves", fx.write_waves(tmp, 491, 493), *flags])
            with open(os.path.join(tmp, "out", "report.json")) as f:
                return json.load(f)["performances"][0]["parts"][0]["target"]

    def test_drawbar_organ_flag(self):
        self.assertEqual(self.run_cli("--drawbar-organ"), "Oscairn Organ")
        self.assertEqual(self.run_cli(), "Oscairn Sampler")


if __name__ == "__main__":
    unittest.main()
