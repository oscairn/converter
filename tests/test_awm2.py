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
        self.assertEqual([(r["lokey"], r["hikey"]) for r in regions], [(50, 59), (60, 70)])
        self.assertEqual(regions[0]["volume"], "-3")

    def test_switched_off_elements_are_left_out(self):
        p = fx.part(0, elements=2)
        fx.set_values(p, ("elements", 1, "e1"), "el.e1", Element_Switch=0)
        self.assertEqual(len(awm2.convert_elements(p["elements"], self.sec(), self.waves)), 1)

    def test_xa_cycle_is_a_round_robin(self):
        p = fx.part(0, elements=2)
        for i in range(2):
            fx.set_values(p, ("elements", i, "e1"), "el.e1", Element_Switch=1)
            fx.set_values(p, ("elements", i, "osc"), "el.osc", XA_Control=3, Element_Group_Number=1)
        groups = awm2.convert_elements(p["elements"], self.sec(), self.waves)
        self.assertEqual([(g["seq_length"], g["seq_position"]) for g, _ in groups], [(2, 1), (2, 2)])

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

    def test_sfz_text(self):
        text = awm2.sfz_text("T", [({"transpose": 2}, [{"sample": "/a b.wav", "lokey": 1, "hikey": 2}])])
        self.assertIn("<group> transpose=2", text)
        self.assertIn("<region> lokey=1 hikey=2 sample=/a b.wav", text)


if __name__ == "__main__":
    unittest.main()
