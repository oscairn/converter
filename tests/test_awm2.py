import hashlib
import math
import os
import tempfile
import unittest

from perfconv import awm2, waves
from tests import fixtures as fx

SFZ = """// a test waveform
<control>
default_path=../samples/
<group>
ampeg_release=0.3
<region> sample=low.wav lokey=0 hikey=59 pitch_keycenter=48 lovel=1 hivel=127 volume=-3
<region> sample=high one.wav lokey=60 hikey=127 pitch_keycenter=72 lovel=1 hivel=127 loop_mode=loop_continuous loop_start=10 loop_end=99
"""


def played(text):
    """Each region of a patch with its group's opcodes as sfizz plays them: a region's opcode
    replaces its group's."""
    out, group = [], {}
    for line in text.splitlines():
        if line.startswith(("<group>", "<region>")):
            ops = dict(t.split("=", 1) for t in line.split(" sample=")[0].split()[1:])
            if line.startswith("<group>"):
                group = ops
            else:
                out.append({**group, **ops})
    return out


def fx_default(part, key, block="amp"):
    from perfconv import pfm
    return pfm.decode(part["elements"][0][block], "el." + block)[key]


def volume_db(region):
    """sfizz's base volume of a region: its volume plus group_volume (RegionStateful.cpp)."""
    return float(region.get("volume", 0)) + float(region.get("group_volume", 0))


class Provider(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = os.path.join(self.tmp.name, "sfz")
        os.makedirs(d)
        with open(os.path.join(d, "0006 Test Wave.sfz"), "w") as f:
            f.write(SFZ)
        self.waves = waves.Waves(preset=d)

    def tearDown(self):
        self.tmp.cleanup()

    def sec(self):
        return {"converted": 0, "items": []}

    def test_parse_sfz(self):
        control, regions = waves.parse_sfz(SFZ)
        self.assertEqual(control["default_path"], "../samples/")
        self.assertEqual(regions[1]["sample"], "high one.wav")
        self.assertEqual(regions[0]["ampeg_release"], "0.3")
        self.assertEqual(regions[1]["loop_end"], "99")

    def test_provider_resolves_samples(self):
        r, why = self.waves.regions(0, 6)
        self.assertEqual(why, "")
        self.assertEqual(r[0]["sample"], os.path.join(self.tmp.name, "samples", "low.wav"))
        self.assertEqual(self.waves.regions(0, 7)[0], None)
        self.assertIn("--user-waves", self.waves.regions(1, 1)[1])

    def test_wave_index(self):
        import json
        with open(os.path.join(self.tmp.name, "index.json"), "w") as f:
            json.dump({"waveforms": [{"wave_select": 14, "number": 2, "sfz": "sfz/0006 Test Wave.sfz"}]}, f)
        w = waves.Waves(indexes=[os.path.join(self.tmp.name, "index.json")])
        self.assertEqual(len(w.regions(14, 2)[0]), 2)
        self.assertIsNone(w.regions(14, 3)[0])

    def test_element_clips_regions(self):
        p = fx.part(0)  # element 1 plays wave 6 by default
        fx.set_values(p, ("elements", 0, "osc"), "el.osc", Note_Limit_Low=50, Note_Limit_High=70)
        fx.set_values(p, ("elements", 0, "pitch"), "el.pitch", Coarse_Tune=64 + 12)
        groups = awm2.convert_elements(p["elements"], self.sec(), self.waves)
        g, regions = groups[0]
        self.assertEqual(g["transpose"], 12)
        self.assertEqual([(r["lokey"], r["hikey"]) for r in regions], [(50, 70)])  # at +12 the bank of keys 60-127 serves keys 48-115
        self.assertEqual(regions[0]["pitch_keycenter"], "72")

    def test_switched_off_elements_are_left_out(self):
        p = fx.part(0, elements=2)
        fx.set_values(p, ("elements", 1, "e1"), "el.e1", Element_Switch=0)
        self.assertEqual(len(awm2.convert_elements(p["elements"], self.sec(), self.waves)), 1)

    def test_xa_control_goes_to_the_element_selection(self):
        # Cycle, Random, Legato and A.SW elements: every element carries its number, XA Control,
        # group and limits for the fork's selection, Key Off stays a release region
        p = fx.part(0, elements=4)
        for i, (xa, group, limits) in enumerate([(0, 0, {}), (3, 1, {"Note Limit Low": 48, "Note Limit High": 72}),
                                                 (2, 0, {}), (6, 7, {"Velocity Limit Low": 20, "Velocity Limit High": 100})]):
            fx.set_values(p, ("elements", i, "e1"), "el.e1", Element_Switch=1)
            fx.set_values(p, ("elements", i, "osc"), "el.osc", _={"XA Control": xa, "Element Group Number": group, **limits})
        sec = self.sec()
        (normal, _), (cycle, _), (key_off, _), (switch, _) = awm2.convert_elements(p["elements"], sec, self.waves)
        self.assertEqual({k: v for k, v in normal.items() if k.startswith(("oscairn_element", "oscairn_xa", "trigger", "seq_", "lorand"))},
                         {"oscairn_element": 1})
        self.assertEqual((cycle["oscairn_element"], cycle["oscairn_xa"], cycle["oscairn_element_group"]), (2, 3, 2))
        self.assertEqual((cycle["oscairn_element_lokey"], cycle["oscairn_element_hikey"]), (48, 72))
        self.assertNotIn("seq_length", cycle)
        self.assertEqual((key_off["trigger"], key_off["rt_dead"], key_off["oscairn_keyoff"]), ("release", 1, 1))
        self.assertNotIn("oscairn_element", key_off)
        self.assertEqual((switch["oscairn_element"], switch["oscairn_xa"], switch["oscairn_element_group"]), (4, 6, 8))
        self.assertEqual((switch["oscairn_element_lovel"], switch["oscairn_element_hivel"]), (20, 100))
        self.assertFalse([i for i in sec["items"] if i["param"] == "XA Control" and i["status"] != "converted"])
        self.assertEqual(awm2.switches_used([(switch, [])]), [1])
        self.assertEqual(awm2.switches_used([({"oscairn_xa": 5}, [])]), [1, 2])
        self.assertEqual(awm2.switches_used([({"oscairn_xa": 7}, []), (normal, [])]), [2])

    def test_inverted_limits_play_outside_them(self):
        p = fx.part(0)
        fx.set_values(p, ("elements", 0, "osc"), "el.osc", _={"Note Limit Low": 72, "Note Limit High": 48})
        (g, rs), = awm2.convert_elements(p["elements"], self.sec(), self.waves)
        self.assertEqual(sorted((r["lokey"], r["hikey"]) for r in rs), [(0, 48), (72, 127)])

    def test_a_mono_part_selects_its_elements_and_a_poly_part_without_xa_is_unchanged(self):
        p = fx.part(0, elements=2)
        fx.set_values(p, ("elements", 1, "e1"), "el.e1", Element_Switch=1)
        poly = awm2.convert_elements(p["elements"], self.sec(), self.waves)
        self.assertFalse([k for g, _ in poly for k in g if k.startswith(("oscairn_element", "oscairn_mono", "oscairn_xa"))])
        mono = awm2.convert_elements(p["elements"], self.sec(), self.waves, mono=True)
        self.assertEqual([(g["oscairn_element"], g["oscairn_mono"]) for g, _ in mono], [(1, 1), (2, 1)])

    def test_key_on_delay(self):
        p = fx.part(0, elements=3)
        fx.set_values(p, ("elements", 0, "osc"), "el.osc", _={"Key On Delay Time Length": 40})
        for i in (1, 2):
            fx.set_values(p, ("elements", i, "e1"), "el.e1", _={"Element Switch": 1, "Key On Delay Tempo Sync Switch": i - 1})
        fx.set_values(p, ("elements", 2, "osc"), "el.osc", _={"Key On Delay Note Length": 14, "Key On Delay Time Length": 40})
        sec = self.sec()
        (timed, _), (none, _), (synced, _) = awm2.convert_elements(p["elements"], sec, self.waves)
        self.assertEqual((timed.get("oscairn_delay"), timed.get("oscairn_delay_note")), (40, None))
        self.assertFalse([k for k in none if k.startswith("oscairn_delay")])
        self.assertEqual((synced.get("oscairn_delay"), synced.get("oscairn_delay_note")), (None, 14))
        self.assertFalse([i for i in sec["items"] if i["param"].startswith("Key On Delay") and i["status"] != "converted"])

    def test_missing_wave_is_reported(self):
        p = fx.part(0)
        fx.set_values(p, ("elements", 0, "osc"), "el.osc", Wave_Number=99)
        sec = self.sec()
        groups = awm2.convert_elements(p["elements"], sec, self.waves)
        self.assertEqual(groups[0][1], [])
        self.assertTrue(any(i["status"] == "todo" and i["param"] == "Wave Number" for i in sec["items"]))

    def test_drum_keys(self):
        p = fx.part(1)
        for k in range(73):
            fx.set_values(p, ("keys", k), "drum.key", Drum_Key_Switch=1 if k == 12 else 0, Wave_Number=6, Alternate_Group=3)
        groups = awm2.convert_drum(p["keys"], self.sec(), self.waves)
        self.assertEqual(len(groups), 1)
        g, regions = groups[0]
        self.assertEqual((g["group"], g["off_by"]), (3, 3))
        self.assertEqual([(r["lokey"], r["hikey"], r["pitch_keycenter"], r["sample"][-12:]) for r in regions],
                         [(36, 36, 36, "high one.wav")])

    def test_element_level_adds_to_a_key_banks_own_level(self):
        p = fx.part(0)
        fx.set_values(p, ("elements", 0, "amp"), "el.amp", _={"Element Level": 100})
        level = awm2.grid_db(100)
        played_ = played(awm2.sfz_text("T", awm2.convert_elements(p["elements"], self.sec(), self.waves)))
        self.assertEqual([volume_db(r) for r in played_], [-3 + level, level])  # the low bank has volume=-3

    def test_drum_key_level_adds_to_a_key_banks_own_level(self):
        p = fx.part(1)
        for k in range(73):
            fx.set_values(p, ("keys", k), "drum.key", Drum_Key_Switch=1 if k == 12 else 0, Wave_Number=6, Drum_Key_Level=100)
        with open(os.path.join(self.tmp.name, "sfz", "0006 Test Wave.sfz"), "w") as f:
            f.write(SFZ.replace("hikey=59", "hikey=127").replace("lokey=60", "lokey=128"))  # the bank at C3 has volume=-3
        w = waves.Waves(preset=os.path.join(self.tmp.name, "sfz"))
        played_ = played(awm2.sfz_text("T", awm2.convert_drum(p["keys"], self.sec(), w)))
        self.assertEqual([volume_db(r) for r in played_], [-3 + awm2.grid_db(100)])

    def test_fine_tune_adds_to_a_key_banks_own_tune(self):
        with open(os.path.join(self.tmp.name, "sfz", "0006 Test Wave.sfz"), "w") as f:
            f.write(SFZ.replace("volume=-3", "volume=-3 tune=-21.5"))
        w = waves.Waves(preset=os.path.join(self.tmp.name, "sfz"))
        p = fx.part(0)
        fx.set_values(p, ("elements", 0, "pitch"), "el.pitch", Fine_Tune=64 + 10)
        played_ = played(awm2.sfz_text("T", awm2.convert_elements(p["elements"], self.sec(), w)))
        self.assertEqual([float(r.get("tune", 0)) for r in played_], [-11.5, 10])
        d = fx.part(1)
        for k in range(73):
            fx.set_values(d, ("keys", k), "drum.key", Drum_Key_Switch=1 if k == 12 else 0, Wave_Number=6, Fine_Tune=64 - 5)
        played_ = played(awm2.sfz_text("T", awm2.convert_drum(d["keys"], self.sec(), w)))
        self.assertEqual([float(r.get("tune", 0)) for r in played_], [-5])  # the bank at C3 has no tune of its own

    def test_a_drum_key_without_note_off_plays_its_sample_out(self):
        for loop, expect in (("loop_mode=no_loop", "one_shot"), ("loop_mode=loop_continuous loop_start=1 loop_end=9", "loop_continuous")):
            with open(os.path.join(self.tmp.name, "sfz", "0006 Test Wave.sfz"), "w") as f:
                f.write(SFZ.replace("loop_mode=loop_continuous loop_start=10 loop_end=99", loop))  # the bank at C3
            w = waves.Waves(preset=os.path.join(self.tmp.name, "sfz"))
            d = fx.part(1)
            for k in range(73):
                fx.set_values(d, ("keys", k), "drum.key", Drum_Key_Switch=1 if k == 12 else 0, Wave_Number=6, Receive_Note_Off=0)
            sec = self.sec()
            played_ = played(awm2.sfz_text("T", awm2.convert_drum(d["keys"], sec, w)))
            self.assertEqual([r["loop_mode"] for r in played_], [expect])
            self.assertEqual(any(i["param"] == "Receive Note Off" for i in sec["items"]), expect != "one_shot")

    def test_coarse_tune_adds_to_a_key_banks_own_transpose(self):
        with open(os.path.join(self.tmp.name, "sfz", "0006 Test Wave.sfz"), "w") as f:
            f.write(SFZ.replace("pitch_keycenter=72", "pitch_keycenter=72 transpose=-12"))
        w = waves.Waves(preset=os.path.join(self.tmp.name, "sfz"))
        p = fx.part(0)
        fx.set_values(p, ("elements", 0, "pitch"), "el.pitch", Coarse_Tune=64 + 2)
        played_ = played(awm2.sfz_text("T", awm2.convert_elements(p["elements"], self.sec(), w)))
        self.assertEqual([int(r["transpose"]) for r in played_], [2, -10])

    def test_coarse_tune_picks_the_key_bank_by_key_plus_coarse(self):
        # banks 0-59 (root 48) and 60-127 (root 72): at -12 key k reads the bank of key k-12,
        # the ends reach the keyboard's; at +12 key k reads the bank of key k+12
        for coarse, expect in ((-12, [(0, 71), (72, 127)]), (12, [(0, 47), (48, 127)]), (0, [(0, 59), (60, 127)])):
            p = fx.part(0)
            fx.set_values(p, ("elements", 0, "pitch"), "el.pitch", Coarse_Tune=64 + coarse)
            played_ = played(awm2.sfz_text("T", awm2.convert_elements(p["elements"], self.sec(), self.waves)))
            self.assertEqual([(int(r["lokey"]), int(r["hikey"])) for r in played_], expect)
            self.assertEqual([int(r["transpose"]) for r in played_], [coarse, coarse])
            self.assertEqual([int(r["pitch_keycenter"]) for r in played_], [48, 72])

    def test_part_and_performance_offsets_reach_every_element(self):
        from perfconv import performance, pfm
        part = fx.part(0, "PCM", elements=2)
        fx.set_values(part, ("elements", 1, "e1"), "el.e1", Element_Switch=1)
        for i in range(2):
            fx.set_values(part, ("elements", i, "amp"), "el.amp", _={"AEG Release Time": 40, "AEG Decay 1 Time": 120})
            fx.set_values(part, ("elements", i, "filter"), "el.filter", _={"Filter Cutoff Frequency": 700})
        fx.set_values(part, ("p2",), "part.p2", _={"AEG Release Time": 64 + 8, "AEG Decay Time": 64 + 20,
                                                  "Filter Cutoff Frequency": 64 - 16, "FEG Attack Time": 64 + 3})
        perf = fx.performance(part)
        fx.set_values(perf, ("common", "c2"), "common.c2", _={"AEG Release Time": 64 + 9, "FEG Attack Time": 64 + 1})
        sfz = os.path.join(self.tmp.name, "out")
        rep, _, _, _ = performance.convert(pfm.write(perf), "x.pfm", self.waves, performance.Plugins(), sfz)
        text = open(rep.outputs[0]).read()
        groups = [dict(t.split("=", 1) for t in l.split()[1:]) for l in text.splitlines() if l.startswith("<group>")]
        self.assertEqual(len(groups), 2)
        for g in groups:
            self.assertEqual(g["oscairn_ampeg_release"], str(40 + 8 + 9))
            self.assertEqual((g["oscairn_ampeg_decay1"], g["oscairn_ampeg_decay2"]), ("127", str(fx_default(part, "AEG Decay 2 Time") + 20)))
            self.assertEqual(g["oscairn_fil_cutoff"], "700")  # its step on sample Parts is not known
            self.assertEqual(g["oscairn_fileg_attack"], str(fx_default(part, "FEG Attack Time", "filter") + 4))
        items = [i["param"] for p in rep.parts for i in p["items"] if i["block"] == "part.p2"]
        self.assertIn("AEG Release Time", items)  # reported: the step is not measured
        self.assertTrue(any(i["param"] == "Filter Cutoff Frequency" and i["status"] == "dropped" and i["value"] == -16
                            for p in rep.parts for i in p["items"]))

    def test_element_level_boxes_at_their_sources_positions(self):
        from perfconv import performance, pfm
        part = fx.part(0, "Vibes", elements=2)
        fx.set_values(part, ("elements", 1, "e1"), "el.e1", Element_Switch=1)
        for i in range(2):  # both silent unless a box raises them; box 1 reaches element 1 only
            fx.set_values(part, ("elements", i, "amp"), "el.amp", _={"Element Level": 0})
            fx.set_values(part, ("elements", i, "e1"), "el.e1", _={f"Controller Set {k} Switch": int(k == 1 and i == 0) for k in range(1, 33)})
        fx.set_values(part, ("p2",), "part.p2", _={"Assignable Knob 1 Value": 512})
        fx.set_values(part, ("ctrlbox", 0), "part.ctrlbox", _={"Controller Set Switch": 1, "Controller Set Source": 8,
                                                              "Controller Set Destination": 60, "Controller Set Ratio": 128 + 64})
        rep, _, _, _ = performance.convert(pfm.write(fx.performance(part)), "x.pfm", self.waves, performance.Plugins(),
                                           os.path.join(self.tmp.name, "out"))
        groups = [l for l in open(rep.outputs[0]).read().splitlines() if l.startswith("<group>")]
        self.assertEqual(len(groups), 1)  # element 2 stays silent
        self.assertIn(f" group_volume={awm2.grid_db(64)}", groups[0])  # 64 x 2 x 512 / 1023
        self.assertFalse([i for p in rep.parts for i in p["items"] if i["block"].startswith("part.ctrlbox") and i["status"] == "dropped"])

    def test_sfz_text(self):
        text = awm2.sfz_text("T", [({"transpose": 2}, [{"sample": "/a b.wav", "lokey": 1, "hikey": 2}])])
        self.assertIn("<group> transpose=2", text)
        self.assertIn("<region> lokey=1 hikey=2 sample=/a b.wav", text)


    def test_element_profile_opcodes(self):
        p = fx.part(0)
        fx.set_values(p, ("elements", 0, "amp"), "el.amp", _={"Element Level": 100, "AEG Attack Time": 30,
                                                              "Level Velocity Sensitivity": 64 + 20, "AEG Decay 1 Level": 90})
        fx.set_values(p, ("elements", 0, "osc"), "el.osc", _={"Element Pan": 40})
        fx.set_values(p, ("elements", 0, "pitch"), "el.pitch", _={"PEG Attack Level": 128 + 30, "PEG Depth": 64 - 4})
        fx.set_values(p, ("elements", 0, "filter"), "el.filter", _={"Filter Type": 4, "Filter Cutoff Frequency": 700,
                                                                    "FEG Depth": 64 + 10})
        sec = self.sec()
        g, _ = awm2.convert_elements(p["elements"], sec, self.waves, [(1, 64, 30), (8, 64, 40), None])[0]
        self.assertEqual(g["group_volume"], -0.375 * round(40 * math.log10(127 / 100) / 0.375))
        self.assertEqual((g["oscairn_ampeg_attack"], g["oscairn_ampeg_decay1_level"], g["oscairn_amp_velsens"]), (30, 90, 20))
        self.assertEqual(g["amp_veltrack"], 0)
        self.assertEqual(g["oscairn_pan"], 40)
        self.assertEqual((g["oscairn_pitcheg_attack_level"], g["oscairn_pitcheg_depth"]), (158, -4))
        self.assertEqual((g["oscairn_fil_type"], g["oscairn_fil_cutoff"], g["oscairn_fileg_depth"]), (4, 700, 10))
        self.assertEqual(g["oscairn_elfo_mode"], 0)
        self.assertEqual(g["oscairn_elfo_pitch_oncc1"], 30)  # the mod wheel box only
        self.assertNotIn("pan", g)

    def test_level_scaling_is_written_when_it_changes_anything(self):
        p = fx.part(0, elements=2)
        fx.set_values(p, ("elements", 1, "e1"), "el.e1", Element_Switch=1)
        fx.set_values(p, ("elements", 0, "amp"), "el.amp", _={
            "Element Level": 100, "Level Scaling Break Point 1": 36, "Level Scaling Break Point 4": 96,
            "Level Scaling Offset 1": 128 - 20, "Level Scaling Offset 4": 128 + 5, "Level Key Follow Sensitivity": 64 + 8})
        sec = self.sec()
        (g, _), (flat, _) = awm2.convert_elements(p["elements"], sec, self.waves)
        self.assertEqual((g["oscairn_amp_scaling_key1"], g["oscairn_amp_scaling_key4"]), (36, 96))
        self.assertEqual((g["oscairn_amp_scaling_offset1"], g["oscairn_amp_scaling_offset4"]), (-20, 5))
        self.assertEqual((g["oscairn_amp_keyfollow"], g["oscairn_amp_level"]), (8, 100))
        self.assertIn("group_volume", g)  # the element level stays in group_volume
        self.assertFalse([k for k in flat if k.startswith(("oscairn_amp_scaling", "oscairn_amp_keyfollow", "oscairn_amp_level"))])
        self.assertFalse([i for i in sec["items"] if i["param"].startswith(("Level Scaling", "Level Key Follow"))])

    def test_pitch_envelope_sensitivities(self):
        p = fx.part(0)
        fx.set_values(p, ("elements", 0, "pitch"), "el.pitch", _={
            "PEG Time Velocity Sensitivity Segment": 2, "PEG Time Velocity Sensitivity": 64 + 10,
            "PEG Time Key Follow Sensitivity": 64 - 7, "PEG Time Key Follow Sensitivity Center Note": 60,
            "PEG Depth Velocity Sensitivity": 64 + 3, "PEG Depth Velocity Sensitivity Curve": 4})
        sec = self.sec()
        g, _ = awm2.convert_elements(p["elements"], sec, self.waves)[0]
        self.assertEqual([g[f"oscairn_pitcheg_{k}"] for k in ("veltime_segments", "veltime", "keytime", "keytime_center",
                                                                "veldepth", "veldepth_curve")], [2, 10, -7, 60, 3, 4])
        self.assertFalse([i for i in sec["items"] if i["param"].startswith("PEG")])

    def test_key_off_elements_play_without_another_voice(self):
        p = fx.part(0)
        fx.set_values(p, ("elements", 0, "osc"), "el.osc", XA_Control=2)
        g, _ = awm2.convert_elements(p["elements"], self.sec(), self.waves)[0]
        self.assertEqual((g["trigger"], g["rt_dead"], g["oscairn_keyoff"]), ("release", 1, 1))

    def test_unbuilt_filter_and_silent_element(self):
        p = fx.part(0, elements=2)
        fx.set_values(p, ("elements", 0, "filter"), "el.filter", _={"Filter Type": 20})  # does not load on the reference
        fx.set_values(p, ("elements", 1, "e1"), "el.e1", Element_Switch=1)
        fx.set_values(p, ("elements", 1, "amp"), "el.amp", _={"Element Level": 0})
        sec = self.sec()
        groups = awm2.convert_elements(p["elements"], sec, self.waves)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0][0]["oscairn_fil_type"], 20)
        self.assertIn(("approximated", "Filter Type"), [(i["status"], i["param"]) for i in sec["items"]])

    def test_filter_codes_are_written_as_stored(self):
        for code in (10, 17, 19, 21):  # the sfizz fork reads the reference's codes (its decision 22)
            p = fx.part(0)
            fx.set_values(p, ("elements", 0, "filter"), "el.filter", _={"Filter Type": code})
            sec = self.sec()
            (g, _), = awm2.convert_elements(p["elements"], sec, self.waves)
            self.assertEqual(g["oscairn_fil_type"], code)
            self.assertFalse([i for i in sec["items"] if i["param"] == "Filter Type"])

    def test_profile_header_and_state(self):
        groups = [({"transpose": 2}, [{"sample": "/x/s/a b.wav", "lokey": 1, "hikey": 2},
                                       {"sample": "/x/s/sub/c.wav", "lokey": 3, "hikey": 4}])]
        text = awm2.sfz_text("T", groups)
        self.assertLess(text.index("<control> oscairn_profile=1"), text.index("<group>"))
        self.assertIn("<control> oscairn_profile=1 set_cc7=127\n", text)  # sfizz's volume at full: the part holds the Part Volume
        state, used = awm2.state("T", groups)
        self.assertEqual(used, [])
        directory, library, base, patch, bus = sfizz_fields(state)
        self.assertEqual((directory, library, base, bus), ("/x/s", "", "", "0"))
        self.assertIn("sample=a b.wav", patch)
        self.assertIn("sample=sub/c.wav", patch)

    def test_packed_samples_resolve_through_the_user_library(self):
        # state 4: with a base library, sample= paths are asset paths under it (RFC 0009: user
        # library files at <first 16 hex digits of the SHA-256>/<name>)
        with tempfile.TemporaryDirectory() as d:
            a, c = os.path.join(d, "a b.wav"), os.path.join(d, "c.wav")
            for path, data in ((a, b"A"), (c, b"C")):
                with open(path, "wb") as f:
                    f.write(data)
            groups = [({"transpose": 0}, [{"sample": a, "lokey": 1}, {"sample": c, "lokey": 2}, {"sample": a, "lokey": 3}])]
            state, used = awm2.state("T", groups, pack=True)
        ha, hc = (hashlib.sha256(x).hexdigest() for x in (b"A", b"C"))
        directory, library, base, patch, _ = sfizz_fields(state)
        self.assertEqual((directory, library, base), ("", "user", ""))
        self.assertIn(f"lokey=1 sample={ha[:16]}/a b.wav\n", patch)
        self.assertIn(f"lokey=2 sample={hc[:16]}/c.wav\n", patch)
        self.assertEqual(used, [({"library": "user", "path": f"{ha[:16]}/a b.wav", "sha256": ha}, f"Assets/{ha[:16]}/a b.wav", a),
                                ({"library": "user", "path": f"{hc[:16]}/c.wav", "sha256": hc}, f"Assets/{hc[:16]}/c.wav", c)])

    def test_samples_can_resolve_through_another_asset_library(self):
        with tempfile.TemporaryDirectory() as d:
            a = os.path.join(d, "a.wav")
            with open(a, "wb") as f:
                f.write(b"A")
            state, used = awm2.state("T", [({"transpose": 0}, [{"sample": a, "lokey": 1}])], pack="local.samples")
        h = hashlib.sha256(b"A").hexdigest()
        directory, library, base, patch, _ = sfizz_fields(state)
        self.assertEqual((directory, library, base), ("", "local.samples", ""))
        self.assertIn(f"lokey=1 sample={h[:16]}/a.wav\n", patch)
        self.assertEqual(used, [({"library": "local.samples", "path": f"{h[:16]}/a.wav", "sha256": h}, f"Assets/{h[:16]}/a.wav", a)])

    def test_contexts_snapshot_holds_the_state_as_its_one_sound(self):
        groups = [({"transpose": 0}, [{"sample": "/w/a.wav", "lokey": 1}])]
        plain, _ = awm2.state("T", groups)
        snap, _ = awm2.state("T", groups, context="Pad é" + "x" * 70)
        fields = sfizz_fields(snap, b"oscairn-sampler-contexts-3\n", 8 * 7 + 1)
        self.assertEqual(fields[:2], ["1", ("Pad é" + "x" * 70).encode()[:63].decode()])
        self.assertEqual(fields[2:7], sfizz_fields(plain))
        self.assertEqual(fields[7:56], ["", "", "", "", "", "", "0"] * 7)  # seven free slots
        self.assertEqual(fields[56], "0" * 16)  # every channel plays slot 0

    def test_part_without_regions_has_an_empty_patch(self):
        self.assertEqual(awm2.state("T", [({"transpose": 0}, [])]), (b"oscairn-sampler-4\n0\n\n0\n\n0\n\n0\n\n1\n0\n", []))


def sfizz_fields(state, head=b"oscairn-sampler-4\n", count=5):
    """The fields of an "oscairn-sampler-4" state (or another `head`), checking each length."""
    assert state.startswith(head)
    at, out = len(head), []
    for _ in range(count):
        nl = state.index(b"\n", at)
        n = int(state[at:nl])
        out.append(state[nl + 1:nl + 1 + n].decode())
        assert state[nl + 1 + n:nl + 2 + n] == b"\n"
        at = nl + 2 + n
    assert at == len(state)
    return out


if __name__ == "__main__":
    unittest.main()
