import math
import os
import tempfile
import unittest

from perfconv import awm2, waves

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


class Element(unittest.TestCase):
    def test_coarse_tune_picks_the_key_bank_by_key_plus_coarse(self):
        low, high = {"lokey": "0", "hikey": "59", "lovel": "1", "hivel": "127"}, {"lokey": "60", "hikey": "127"}
        self.assertEqual(awm2._clip(low, 50, 70, 1, 127), (50, 59, 1, 127))
        self.assertIsNone(awm2._clip(low, 50, 70, 1, 127, coarse=12))  # at +12 the bank of keys 60-127 serves keys 48 up
        self.assertEqual(awm2._clip(high, 50, 70, 20, 100, coarse=12), (50, 70, 20, 100))
        self.assertEqual(awm2._clip(high, 0, 127, 1, 127, coarse=12), (48, 127, 1, 127))  # the last bank reaches the end

    def test_element_level_is_on_the_references_grid(self):
        self.assertEqual(awm2.grid_db(127), 0)
        for level in (1, 64, 100):
            db = awm2.grid_db(level)
            self.assertEqual(db / 0.375, round(db / 0.375))
            self.assertLessEqual(abs(db - 40 * math.log10(level / 127)), 0.1875)

    def test_level_boxes_are_held_at_their_sources_positions(self):
        e1 = {"Controller Set 1 Switch": 1, "Controller Set 2 Switch": 0, "Controller Set 3 Switch": 1}
        box = (1, awm2.ELEMENT_LEVEL, 32, 0, 1.0)
        level, held = awm2.rest_level(50, e1, [box, box, (1, awm2.ELEMENT_LEVEL, 32, 0, None)])
        self.assertGreater(level, 50)
        self.assertEqual(held, [(0, 32, True), (2, 32, False)])  # the second box is off for this element
        self.assertEqual(awm2.rest_level(127, e1, [box])[0], 127)


if __name__ == "__main__":
    unittest.main()
