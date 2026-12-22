import math
import unittest

from perfconv import effects, levels, performance, pfm
from perfconv.waves import Waves
from tests import fixtures as fx


def db(x):
    return 20 * math.log10(x)


class Levels(unittest.TestCase):
    def test_measured_volumes(self):
        self.assertAlmostEqual(levels.part_volume_db(100), -4.125)
        # the law (v / 127)^2 on the 0.375 dB grid, between the measured points too (118 was -1.40 dB)
        self.assertAlmostEqual(levels.part_volume_db(118), -1.125)
        for v, want in {16: -36.0, 32: -24.0, 64: -12.0, 80: -7.875, 90: -6.0, 112: -2.25, 120: -1.125, 127: 0.0}.items():
            self.assertAlmostEqual(levels.part_volume_db(v), want, delta=0.01)
        self.assertAlmostEqual(levels.performance_volume_db(127), 0.0)
        self.assertIsNone(levels.part_volume_db(0))
        self.assertIsNone(levels.performance_volume_db(0))

    def test_part_volume_under_a_performance_volume(self):
        # measured with the Part at 100, against Performance Volume 127
        for v, want in {8: -48.80, 16: -36.76, 32: -24.01, 48: -17.25, 64: -12.00, 80: -8.25, 96: -4.87, 100: -4.50,
                        112: -2.62, 120: -1.13, 127: 0.0}.items():
            self.assertAlmostEqual(levels.part_volume_db(100, v) - levels.part_volume_db(100), want, delta=0.06)
        self.assertIsNone(levels.part_volume_db(100, 1))  # silent on the reference
        # measured under Performance Volume 118, against the Part at 127
        for v, want in {71: -10.50, 50: -16.50, 33: -24.00}.items():
            self.assertAlmostEqual(levels.part_volume_db(v, 118) - levels.part_volume_db(127, 118), want)
        self.assertAlmostEqual(levels.performance_volume_db(118), -1.125)  # -1.11 to -1.13 measured

    def test_the_part_level_and_the_master_multiply_to_the_joint_volume(self):
        for part, performance_volume in ((71, 118), (100, 100), (33, 64), (127, 90)):
            total = db(levels.part_level(part, 127, 64, performance_volume)[0]) + db(levels.master(performance_volume, 64)[0])
            self.assertAlmostEqual(total, levels.part_volume_db(part, performance_volume))
        self.assertEqual(levels.part_level(100, 127, 64, 1)[0], 0.0)
        self.assertEqual(levels.master(0, 64)[0], 0.0)
        self.assertAlmostEqual(db(levels.part_level(100, 127, 64, 0)[0]), -4.125)  # the master alone is silent

    def test_send_and_return_laws_at_the_measured_points(self):
        # data/measurements/send-law-2026-11-28: dB against 127, the same on the Reverb and the Variation
        for v, want in {2: -42.15, 3: -36.14, 5: -30.10, 11: -22.21, 49: -8.65, 64: -6.03, 96: -2.63, 120: -0.75, 127: 0.0}.items():
            self.assertAlmostEqual(levels.send_db(v), want, delta=0.005)
        for v, want in {1: -42.15, 3: -32.75, 5: -28.23, 11: -21.46, 49: -8.28, 64: -6.02, 96: -2.29, 120: -0.39, 127: 0.0}.items():
            self.assertAlmostEqual(levels.return_db(v), want, delta=0.005)
        self.assertIsNone(levels.send_db(0))
        self.assertIsNone(levels.send_db(1))  # a send of 1 is silent on the reference, a return of 1 is not
        self.assertIsNone(levels.return_db(0))
        self.assertAlmostEqual(levels.send_db(9), (-25.21 - 22.94) / 2)  # straight in dB between the points
        self.assertAlmostEqual(effects.send_gain(64), 10 ** (-6.03 / 20))
        self.assertEqual(effects.send_gain(1), 0.0)
        self.assertAlmostEqual(effects.return_gain(127), 1.0)

    def test_dry_level(self):
        self.assertAlmostEqual(levels.dry_level_db(64), -6.02)
        self.assertAlmostEqual(levels.dry_level_db(100), -2.26)
        self.assertIsNone(levels.dry_level_db(0))

    def test_equal_power_pan_as_a_balance(self):
        # The engines' levels are fitted at centre pan, so centre is unity, not -3.01 dB.
        self.assertEqual(levels.pan(64), (1.0, 0.0))
        gain, p = levels.pan(1)  # hard left: left 3.01 dB over centre, right silent
        self.assertAlmostEqual(db(gain), 3.0103, places=3)
        self.assertEqual(p, -1.0)
        centre = math.cos(math.pi / 4)
        for value in (20, 32, 96, 110):  # each channel as cos / sin against centre, through Oscairn's balance
            gain, p = levels.pan(value)
            theta = math.pi / 2 * (value - 1) / 126
            self.assertAlmostEqual(gain * min(1, 1 - p), math.cos(theta) / centre)
            self.assertAlmostEqual(gain * min(1, 1 + p), math.sin(theta) / centre)
        # 32: left +2.34, right -5.47 dB against centre (measured)
        gain, p = levels.pan(32)
        self.assertAlmostEqual(db(gain * min(1, 1 - p)), 2.34, delta=0.05)
        self.assertAlmostEqual(db(gain * min(1, 1 + p)), -5.47, delta=0.05)

    def test_volumes_add(self):
        level, _ = levels.part_level(127, 64, 64)
        self.assertAlmostEqual(db(level), -6.02)
        level, _ = levels.part_level(0, 127, 64)
        self.assertEqual(level, 0.0)

    def test_master(self):
        level, pan = levels.master(64, 64)
        self.assertAlmostEqual(db(level), -12.00)
        self.assertEqual(pan, 0.0)
        self.assertEqual(levels.master(127, 1), (1.0, -1.0))
        self.assertEqual(levels.master(0, 127), (0.0, 1.0))


class InThePerformance(unittest.TestCase):
    def convert(self, perf):
        rep, (doc, _), _, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []),
                                                  performance.Plugins(), None, None)
        return rep, doc

    def test_part_level_and_pan(self):
        loud, quiet = fx.part(2, "A"), fx.part(3, "B")
        fx.set_values(loud, ("p2",), "part.p2", Volume=127, Pan=1, Dry_Level=127)
        fx.set_values(quiet, ("p2",), "part.p2", Volume=0)
        perf = fx.performance(loud, quiet)
        fx.set_values(perf, ("common", "c2"), "common.c2", Performance_Volume=64)
        rep, doc = self.convert(perf)
        a, b = [p for p in doc["parts"] if p["input"]["kind"] != "bus"]
        self.assertAlmostEqual(db(a["level"]), 3.0103, places=3)  # Performance Volume is the master's, not the part's
        self.assertAlmostEqual(db(doc["master"]["level"]), -12.00)
        self.assertEqual(doc["master"]["pan"], 0.0)
        self.assertAlmostEqual(a["pan"], -1.0)
        self.assertEqual(b["level"], 0.0)  # stored at volume 0: silent
        # Oscairn plays the wires as written: the fader wire carries the part's level and pan
        fader = {w["part"]: w for w in doc["wires"] if w["fader"]}
        self.assertEqual((fader[a["id"]]["level"], fader[a["id"]]["pan"]), (a["level"], a["pan"]))
        self.assertEqual(fader[b["id"]]["level"], 0.0)
        for sec in rep.parts:
            self.assertFalse(any(it["param"] in ("Volume", "Pan") for it in sec["items"]), sec["items"])

    def test_the_performance_volume_reaches_the_part_and_its_scenes(self):
        p = fx.part(2)
        fx.set_values(p, ("p2",), "part.p2", Volume=71)
        fx.set_values(p, ("scenes", 0), "part.scene", Volume=50)
        perf = fx.performance(p)
        fx.set_values(perf, ("common", "c2"), "common.c2", Performance_Volume=118)
        fx.set_values(perf, ("common", "scenes", 0, "s1"), "common.scene1", Scene_Mixing_Memorize_Switch=1)
        _, doc = self.convert(perf)
        self.assertAlmostEqual(db(doc["master"]["level"]), -1.125)
        self.assertAlmostEqual(db(doc["parts"][0]["level"]), -10.50)
        self.assertAlmostEqual(db(doc["scenes"][0]["parts"][0]["level"]), -16.50)

    def test_default_part_at_volume_100_centred(self):
        _, doc = self.convert(fx.performance(fx.part(2)))
        self.assertAlmostEqual(db(doc["parts"][0]["level"]), -4.125, places=3)  # no pan law at centre

    def test_performance_pan_is_the_masters_balance(self):
        perf = fx.performance(fx.part(2))
        fx.set_values(perf, ("common", "c2"), "common.c2", Performance_Pan=96)
        rep, doc = self.convert(perf)
        self.assertAlmostEqual(doc["master"]["pan"], 32 / 63)
        self.assertEqual(doc["master"]["level"], 1.0)
        self.assertIn(("approximated", "Performance Pan"), [(i["status"], i["param"]) for i in rep.items])

    def test_unmeasured_dry_level_is_reported(self):
        p = fx.part(2)
        fx.set_values(p, ("p2",), "part.p2", Dry_Level=90)
        rep, _ = self.convert(fx.performance(p))
        self.assertIn(("approximated", "Dry Level"), [(i["status"], i["param"]) for i in rep.parts[0]["items"]])


if __name__ == "__main__":
    unittest.main()
