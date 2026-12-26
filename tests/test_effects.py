import math
import os
import tempfile
import unittest

from perfconv import controls, effects, fm2, levels, oscairn, pcm, performance, pfm, published, va
from perfconv.waves import Waves
from tests import fixtures as fx


class Laws(unittest.TestCase):
    def test_five_band(self):
        # frequency index 12 and 124 are the ends of the documented 31.5 Hz - 20 kHz range
        self.assertAlmostEqual(effects.vcm_hz(12), 31.62, places=2)
        self.assertAlmostEqual(effects.vcm_hz(124), 19952.6, places=1)
        self.assertAlmostEqual(effects.vcm_hz(32), 100.0)
        self.assertAlmostEqual(effects.vcm_q(0), 0.5)
        self.assertAlmostEqual(effects.vcm_q(60), 16.0)
        self.assertAlmostEqual(effects.vcm_db(300), 12.0)
        self.assertAlmostEqual(effects.vcm_db(0), -18.0)

    def test_two_band(self):
        self.assertAlmostEqual(effects.two_band_hz(48), 63.1, places=1)
        self.assertAlmostEqual(effects.two_band_hz(244), 17782.8, places=1)
        v, out = effects.two_band((5, 3), (48, 244), (88, 40), (120, 1), 64)
        self.assertEqual(v, [5, v[1], 12.0, 12.0, 3, v[5], -12.0, 0.1, 0.0])
        self.assertEqual(out, [])

    def test_three_band(self):
        # the documented ends of the scale: 50.1 Hz at 46, 139.7 Hz at 83, 503.8 Hz at 131,
        # which the closed form meets within its 1.52%
        for i, hz in ((46, 50.1), (83, 139.7), (131, 503.8)):
            self.assertAlmostEqual(effects.three_band_hz(i) / hz, 1, delta=0.0152)
        # the measured table (the effects fork's decision 17) for 46-241, its closed form above
        self.assertEqual([effects.three_band_hz(i) for i in (40, 46, 83, 241)], [50.1, 50.1, 139.99, 14273.67])
        self.assertAlmostEqual(effects.three_band_hz(242) / 15128.78, 1, delta=0.0001)
        self.assertAlmostEqual(effects.three_band_q(0), 0.7)
        self.assertAlmostEqual(effects.three_band_q(31), 10.3)
        v, _ = effects.three_band(54, 96, 141, 32, 0, 231, 64)
        self.assertAlmostEqual(v[0], 2 * effects.three_band_hz(54))
        self.assertEqual((v[1], v[3], v[6]), (12.0, -12.0, 0.0))
        # the high shelf's corner is above its half-gain point by the 12 dB shelf's factor
        h, c = effects.three_band_high_half_gain_hz(231), effects.three_band_high_corner_hz(231)
        self.assertAlmostEqual(math.tan(math.pi * c / 44100) / math.tan(math.pi * h / 44100), 10 ** 0.3)

    def test_master(self):
        self.assertAlmostEqual(effects.master_hz(40), 2000.0)
        # the displayed scale, which the formula 20 x 10^(i / 20) misses by up to 5.16%
        self.assertEqual([effects.master_hz(i) for i in (0, 23, 36, 56, 60)], [20, 280, 1200, 12000, 20000])
        v, out = effects.master_eq([(76, 41, 7, 0), (52, 14, 120, None), (64, 28, 7, None), (64, 44, 7, None),
                                    (64, 60, 7, 1)])
        self.assertEqual(len(v), 17)
        self.assertEqual((v[0], v[2], v[3], v[4]), (12, 0.7, 0, -12))
        self.assertEqual(v[16], 1)
        self.assertEqual(out, [("Band 1 Frequency", effects.master_hz(41))])  # past the low shelf's 2 kHz
        self.assertEqual(v[1], 2000)

    def test_compressor(self):
        # the displayed ends: off and 0 dB, 0.022-50.40 ms attack, 10.88-544.22 ms release
        self.assertEqual((effects.comp_db(0), effects.comp_db(200)), (-139.0, 0.0))
        self.assertAlmostEqual(effects.comp_db(20), -60.0)
        self.assertAlmostEqual(effects.comp_attack_ms(0), 0.022)
        self.assertAlmostEqual(effects.comp_attack_ms(200), 50.4)
        self.assertAlmostEqual(effects.comp_release_ms(0), 10.88)
        self.assertAlmostEqual(effects.comp_release_ms(200), 544.22)
        v, out = effects.compressor([200, 20, 9, 0, 200] + [0] * 11)
        self.assertEqual(v[:3], [0.0, v[1], 4])
        self.assertEqual(out, [])

    def test_rev_x_hall(self):
        # reverb time: 0.1 s steps to 5.0 s, 0.5 s steps to 14.0 s, then 1 s steps to 18.0 s
        self.assertEqual([effects.hall_seconds(i) for i in (0, 32, 40, 47, 48, 56, 64, 65, 66, 69)],
                         [0.3, 3.5, 4.3, 5.0, 5.5, 9.5, 13.5, 14.0, 15.0, 18.0])
        self.assertAlmostEqual(effects.initial_delay_ms(0), 0.1)
        self.assertAlmostEqual(effects.initial_delay_ms(43), 67.78, places=2)
        self.assertAlmostEqual(effects.initial_delay_ms(127), 200.0)
        v, out = effects.rev_x_hall([32, 10, 43, 8, 50, 29, 8, 7, 55] + [0] * 7)
        self.assertEqual(v[0:2] + v[3:], [3.5, 10, 50, 6300, 29, 0.8, 0.7, 55])
        self.assertEqual(out, [])
        _, out = effects.rev_x_hall([0, 10, 0, 60, 10, 0, 1, 1, 0] + [0] * 7)  # HPF past 8 kHz, LPF below 1 kHz
        self.assertEqual([n for n, _ in out], ["HPF Cutoff", "LPF Cutoff"])

    def test_tank_reverbs(self):
        # (type, mode, parameters 1-16) -> the plugin's nine values, from the fit's own mapping
        for t, mode, raw, want in (
                (effects.REVERB_01_02, 4, "48,3,0,0,51,0,0,0,0,64,5,4,127,10,64", [5.5, 3, 0.1, 20, 7000, 7.97007874015748, 4, 63, 1.0, 0]),
                (effects.REVERB_01_02, 4, "32,10,63,23,43,0,0,0,0,26,29,4,68,9,70", [3.5, 10, 99.26299212598425, 280, 2800, 45.74645669291339, 4, 4, 0.9, -38]),
                (effects.REVERB_01_30, 5, "2,7,35,25,59,0,0,0,0,9,29,4,33,6,61", [0.5, 7, 55.190551181102364, 355, 18000, 45.74645669291339, 4, -31, 0.6, -55]),
                (effects.REVERB_01_01, 6, "69,0,127,52,34,0,0,0,0,127,0,0,1,1,64", [30, 0, 200.0, 8000, 1000, 0.1, 0, -63, 0.1, 63]),
                (effects.REVERB_01_01, 6, "18,10,8,13,49,0,0,0,0,1,0,4,50,8,64", [2.1, 10, 12.692125984251968, 90, 5600, 0.1, 4, -14, 0.8, -63])):
            plugin, m, _, fn = effects.BUILT[t]
            values, out = fn([int(v) for v in raw.split(",")] + [0])
            self.assertEqual((plugin, m, out), (effects.REVERB, mode, []))
            for got, w in zip(values, want):
                self.assertAlmostEqual(got, w, places=9)
            self.assertEqual(len(values), 10)

    def test_hd_reverbs(self):
        # (type, mode, parameters 1-16) -> the plugin's nine values: the reference's defaults give the plugin's own,
        # then values off the defaults (size and the shelf gains past the plugin's ranges are limited)
        for t, mode, raw, want in (
                (effects.REVERB_01_03, 7, "21,2,24,50,0,8,0,0,0,0,0,0,7,65,58,66", [2.4, 2, 37.87, 6300, 0.8, 45, 1, 16000, 2]),
                (effects.REVERB_01_13, 8, "9,2,4,50,0,6,0,0,0,0,0,0,6,65,59,66", [1.2, 2, 6.4, 6300, 0.6, 40, 1, 18000, 2]),
                (effects.REVERB_01_21, 9, "21,1,8,52,0,8,0,0,0,0,0,0,12,63,42,65", [2.4, 1, 12.7, 8000, 0.8, 80, -1, 2500, 1]),
                (effects.REVERB_01_03, 7, "69,4,127,60,0,10,0,0,0,0,0,0,34,76,28,52", [30, 4, 200, 20000, 1, 1000, 12, 500, -12]),
                (effects.REVERB_01_21, 9, "0,4,0,34,0,0,0,0,0,0,0,0,1,64,59,127", [0.3, 2, 0.1, 1000, 0, 22, 0, 18000, 12])):
            plugin, m, read, fn = effects.BUILT[t]
            values, out = fn([int(v) for v in raw.split(",")])
            self.assertEqual((plugin, m, len(values), read), (effects.REVERB, mode, 9, (1, 2, 3, 4, 6, 13, 14, 15, 16)))
            for got, w in zip(values, want):
                self.assertAlmostEqual(got, w, delta=0.01)
        self.assertEqual([n for n, _ in out], ["Room Size", "EQ High Gain"])  # plate type 4 and gain +63

    def test_tank_reverb_mix_is_the_dry_wet_on_the_delays_scale(self):
        for stored, want in ((64, 0), (34, -30), (1, -63), (127, 63)):
            raw = [0] * 16
            raw[9] = stored
            self.assertEqual(effects.tank_reverb(raw)[0][9], want)

    def law(self, t, raw):
        plugin, mode, _, fn = effects.BUILT[t]
        values, out = fn(raw)
        self.assertEqual(out, [])
        return effects.state(plugin, mode, values)

    def test_cross_delay(self):
        # ST Final's Insertion B: times in tenths of a ms, feedback and dry/wet around 64, damping
        # in tenths; the EQ by Table #3 (22: 250 Hz, 46: 4.0 kHz) and v - 64 dB
        self.assertEqual(self.law(effects.CROSS_DELAY, [3800, 3800, 98, 0, 10, 0, 0, 0, 0, 32, 0, 0, 22, 70, 46, 52]),
                         "oscairn-effects-1 org.oscairn.effects.delay\n1=2\n512=380.0\n513=380.0\n514=34.0\n515=0.0\n"
                         "516=1.0\n517=-32.0\n518=250.0\n519=6.0\n520=4000.0\n521=-12.0\n")

    def test_tempo_cross_delay_eq(self):
        # Jump's Variation: note indices as stored, lag; its EQ (13-16) is now the delay's output EQ
        self.assertEqual(self.law(effects.TEMPO_CROSS_DELAY, [8, 8, 32, 0, 6, 69, 0, 0, 0, 50, 0, 0, 28, 58, 58, 76]),
                         "oscairn-effects-1 org.oscairn.effects.delay\n1=1\n256=8.0\n257=8.0\n258=-32.0\n259=0.0\n"
                         "260=0.6\n261=5.0\n262=-14.0\n263=500.0\n264=-6.0\n265=16000.0\n266=12.0\n")

    def test_tempo_delays(self):
        # the stereo and mono types share their parameter list: note index, feedback, damping,
        # L/R diffusion and lag (ms around 64), dry/wet, the EQ
        raw = [12, 23, 5, 1, 127, 0, 0, 0, 0, 127, 0, 0, 4, 76, 58, 64]
        body = "=12.0\n{}=-41.0\n{}=0.5\n{}=-63.0\n{}=63.0\n{}=63.0\n{}=32.0\n{}=12.0\n{}=16000.0\n{}=0.0\n"
        for t, mode in ((effects.TEMPO_DELAY_STEREO, 3), (effects.TEMPO_DELAY_MONO, 6)):
            ids = [mode << 8 | i for i in range(10)]
            self.assertEqual(self.law(t, raw), f"oscairn-effects-1 org.oscairn.effects.delay\n1={mode}\n{ids[0]}"
                             + body.format(*ids[1:]))

    def test_delay_lr(self):
        # Just Like Heaven's Insertion B
        self.assertEqual(self.law(effects.DELAY_LR, [2500, 3750, 3752, 3750, 87, 10, 0, 0, 0, 25, 0, 0, 28, 64, 46, 64]),
                         "oscairn-effects-1 org.oscairn.effects.delay\n1=4\n1024=250.0\n1025=375.0\n1026=375.2\n"
                         "1027=375.0\n1028=23.0\n1029=1.0\n1030=-39.0\n1031=500.0\n1032=0.0\n1033=4000.0\n1034=0.0\n")

    def test_delay_lcr(self):
        # level C as stored, the factory EQ 22/64/46/64 flat
        self.assertEqual(self.law(effects.DELAY_LCR, [2000, 3000, 5600, 1500, 74, 64, 1, 0, 0, 85, 0, 0, 22, 64, 46, 64]),
                         "oscairn-effects-1 org.oscairn.effects.delay\n1=5\n1280=200.0\n1281=300.0\n1282=560.0\n"
                         "1283=150.0\n1284=10.0\n1285=64.0\n1286=0.1\n1287=21.0\n1288=250.0\n1289=0.0\n"
                         "1290=4000.0\n1291=0.0\n")

    def test_speeds(self):
        # the platform's speed law, against the rates the effects fork measured
        for i, hz in ((16, 0.67291), (64, 2.6917), (80, 4.3739), (91, 6.7291), (93, 7.4020), (100, 9.7572)):
            self.assertAlmostEqual(effects.speed_hz(i), hz, places=4)
        self.assertAlmostEqual(effects.speed_hz(63), 2.65, places=2)
        self.assertEqual(effects.speed_hz(127), 39.7)  # 39.7018, held to the plugins' range

    def test_rotary(self):
        # a common setting: speeds by the speed law, ramps 0.1 s a step, depths
        # 100 v / 127 %, balance 100 (v - 64) / 63 %, shelves 200 Hz +9 dB and 4.5 kHz +3 dB, mic 180 deg
        self.assertEqual(self.law(effects.ROTARY_SPEAKER_1, [16, 21, 93, 96, 36, 23, 38, 39, 65, 0, 20, 73, 47, 67, 60, 0]),
                         "oscairn-effects-1 org.oscairn.effects.tremolo-rotary\n1=1\n256=0.0\n257=0.67291259765625\n"
                         "258=0.8831977844238281\n259=7.40203857421875\n260=8.411407470703125\n261=3.6\n262=2.3\n"
                         "263=29.921259842519685\n264=30.708661417322833\n265=1.5873015873015872\n266=200.0\n"
                         "267=9.0\n268=4500.0\n269=3.0\n270=180.0\n")
        self.assertTrue(self.law(effects.ROTARY_SPEAKER_1, [16, 21, 93, 96, 36, 23, 38, 39, 65, 0, 20, 73, 47, 67, 60, 1])
                        .startswith("oscairn-effects-1 org.oscairn.effects.tremolo-rotary\n1=1\n256=1.0\n"))

    def test_auto_pan(self):
        # Rd 73 dirty's Insertion B: L/R depth in 1/32768 steps, F/R depth in 31 steps
        self.assertEqual(effects.am_depth(63), 100 * 16254 / 32768)  # trunc(32768 x 63 / 127)
        self.assertEqual(effects.stepped_depth(64), 1600 / 31)
        self.assertEqual(self.law(effects.AUTO_PAN, [31, 63, 64, 5, 20, 22, 64, 48, 64, 0, 38, 64, 7, 0, 1, 0]),
                         "oscairn-effects-1 org.oscairn.effects.tremolo-rotary\n1=2\n512=1.3037681579589844\n"
                         "513=49.603271484375\n514=51.61290322580645\n515=5.0\n516=20.0\n517=250.0\n518=0.0\n"
                         "519=5000.0\n520=0.0\n521=1600.0\n522=0.0\n523=0.7\n524=1.0\n")

    def test_tremolo(self):
        # the phase difference snapped to the sixteen phases, as the effects fork tabulates them
        expect = {4: 180, 8: 180, 9: -150, 16: -150, 17: -135, 21: -135, 22: -120, 28: -120, 29: -90, 38: -90,
                  39: -60, 45: -60, 46: -45, 50: -45, 51: -30, 57: -30, 58: 0, 63: 0, 64: 0, 69: 0, 70: 30, 76: 30,
                  77: 45, 81: 45, 82: 60, 89: 60, 90: 90, 99: 90, 100: 120, 106: 120, 107: 135, 111: 135, 112: 150,
                  119: 150, 120: 180, 124: 180}
        self.assertEqual({v: effects.phase_degrees(v) for v in expect}, expect)
        self.assertEqual(self.law(effects.TREMOLO, [80, 100, 101, 0, 0, 20, 70, 47, 58, 0, 34, 66, 7, 100, 0, 0]),
                         "oscairn-effects-1 org.oscairn.effects.tremolo-rotary\n1=3\n768=4.373931884765625\n"
                         "769=78.7384033203125\n770=80.64516129032258\n771=200.0\n772=6.0\n773=4500.0\n"
                         "774=-6.0\n775=1000.0\n776=2.0\n777=0.7\n778=120.0\n779=0.0\n")

    def test_amp_chain(self):
        # the plan's mapping law (section 15): sustain, drive, tone and presence v / 10, the options by the built lists,
        # delay control, delay time and output level as stored; ids are mode << 8 | index
        head = "oscairn-effects-1 org.oscairn.effects.amp-chain\n1=1\n"
        main = [20, 0, 0, 4, 18, 0, 15, 50, 109, 0, 2, 0, 0, 10, 40, 48]
        self.assertEqual(self.law(effects.AMP_CHAIN, main),
                         head + "256=2.0\n257=1.0\n258=1.8\n259=0.0\n260=1.5\n261=5.0\n262=1.0\n263=1.0\n264=40.0\n"
                         "265=48.0\n266=109.0\n")
        other = [0, 0, 0, 5, 100, 5, 70, 0, 127, 0, 1, 0, 0, 1, 0, 127]  # Crunch 1, Pre-EQ B, Speaker B, Mono Delay A
        self.assertEqual(self.law(effects.AMP_CHAIN, other),
                         head + "256=0.0\n257=2.0\n258=10.0\n259=1.0\n260=7.0\n261=0.0\n262=2.0\n263=2.0\n264=0.0\n"
                         "265=127.0\n266=127.0\n")
        # the pins accept the plugins' own versions in bundle 0.7.4: the amp chain 0.6.1, the chorus 0.6.1
        self.assertTrue(published.supported(effects.AMP_CHAIN_PLUGIN, "0.6.1"))
        self.assertTrue(published.supported(effects.CHORUS, "0.6.1"))
        self.assertFalse(published.supported(effects.AMP_CHAIN_PLUGIN, "0.7.0"))

    def test_chorus_family(self):
        # the plan's mapping law (section 15): ids are mode << 8 | index; the speed is uncapped, the offsets
        # Table #2 in ms, the feedback v - 64, Mix clamp(v - 64, -63, 63), the EQ the tremolo's
        self.assertEqual((effects.TABLE2_MS[30], effects.TABLE2_MS[74], effects.TABLE2_MS[127]), (3.0, 7.4, 50.0))
        raw = [80, 20, 74, 60, 30, 20, 70, 47, 58, 0, 34, 66, 7, 90, 1, 0]
        head, speed = "oscairn-effects-1 org.oscairn.effects.chorus\n", "4.373931884765625"
        eq = lambda at: "".join(f"{at + i}={v}\n" for i, v in enumerate(  # noqa: E731
            ("200.0", "6.0", "4500.0", "-6.0", "1000.0", "2.0", "0.7")))
        self.assertEqual(self.law(effects.CHORUS_A, raw),
                         head + f"1=1\n256={speed}\n257=74.0\n258=-4.0\n259=3.0\n" + eq(260) + "267=-63.0\n268=1.0\n")
        self.assertEqual(self.law(effects.CHORUS_B, raw),
                         head + f"1=2\n512={speed}\n513=20.0\n514=10.0\n515=6.0\n" + eq(516) + "523=-63.0\n524=1.0\n")
        self.assertEqual(self.law(effects.DUAL_MODULATOR, raw),
                         head + f"1=3\n768={speed}\n769=20.0\n770=74.0\n771=-4.0\n772=3.0\n" + eq(773) + "780=-63.0\n781=1.0\n")
        self.assertEqual(self.law(effects.CHORUS_C, raw),
                         head + f"1=4\n1024={speed}\n1025=20.0\n1026=7.4\n" + eq(1027) + "1034=-63.0\n")
        self.assertEqual(effects.chorus_hz(127), 39.70184326171875)  # not held to the tremolo's 39.7
        # Ensemble Detune: detune v - 64 cents, the delays Table #2, the shelves Table #3, Mix as the family's
        self.assertEqual(self.law(effects.ENSEMBLE_DETUNE, [80, 30, 60, 40, 0, 0, 0, 0, 0, 99, 22, 70, 46, 52, 0, 0]),
                         head + "1=5\n1280=16.0\n1281=3.0\n1282=6.0\n1283=40.0\n1284=250.0\n1285=6.0\n1286=4000.0\n"
                         "1287=-12.0\n1288=35.0\n")

    def test_state(self):
        text = effects.state(effects.EQ, effects.TWO_BAND, [5, 1000.0])
        self.assertEqual(text, "oscairn-effects-1 org.oscairn.effects.eq\n1=2\n512=5.0\n513=1000.0\n")


def ins(part, i, t, on=1, **params):
    letter = "AB"[i]
    fx.set_values(part, ("ins", i), f"part.ins.{i}", _={f"Insertion-{letter} Type": t,
                                                        **{f"Insertion-{letter} Parameter {n}": v for n, v in params.items()}})
    fx.set_values(part, ("p1",), "part.p1", _={f"Insertion FX {letter} Switch": on})


def effect_items(doc):
    """A document's model items but the FM engine's own."""
    return [i for i in doc["dependencies"]["items"] if i["type"] != "org.oscairn.fm.model"]


class InThePart(unittest.TestCase):
    def convert(self, perf, **kw):
        rep, (doc, states), sounds, _ = fx.convert(pfm.write(perf), "x.pfm", Waves(None, None, []),
                                                   performance.Plugins(), **kw)
        return rep, doc, states, sounds

    def chain(self, doc, states, part=0):
        by_key = {n["key"]: n for n in doc["nodes"]}
        return [(by_key[k]["plugin"]["id"], states[k].state.splitlines()[1] if by_key[k]["plugin"]["id"] == effects.EQ else None)
                for k in doc["parts"][part]["chain"]]

    def test_insertion_eq_and_unbuilt_type(self):
        p = fx.part(2, "Lead")
        ins(p, 0, effects.VCM_EQ_501, **{"1": 52, "3": 7, "4": 60, "6": 7, "7": 76, "9": 7, "10": 100, "12": 100,
                                         **{str(n): 180 for n in (2, 5, 8, 11, 13, 14)}})
        ins(p, 1, 0x02 * 128 + 0x01)  # a delay type: not built yet
        rep, doc, states, sounds = self.convert(fx.performance(p))
        self.assertEqual(self.chain(doc, states), [("org.oscairn.fm", None), (effects.EQ, "1=1")])
        eq = states[doc["parts"][0]["chain"][1]].state
        self.assertIn("256=316.22776601683796\n", eq)  # Parameter 1, index 52
        self.assertIn("269=0.0\n", eq)  # output level 180: 0 dB
        items = [(i["block"], i["note"]) for i in rep.parts[0]["items"]]
        self.assertIn(("part.ins.1", "type 02 01 is not built in the effects plugins yet; 1 values away from defaults, "
                                     "e.g. Insertion-B Type"), items)
        self.assertFalse(any(b == "part.ins.0" for b, _ in items), items)
        # the Sound carries the chain too, wired as Oscairn wires it
        sdoc, _ = sounds[0]
        self.assertEqual([n["plugin"]["id"] for n in sdoc["nodes"]], ["org.oscairn.fm", effects.EQ])
        audio = [(w["from"], w["to"], w["fader"]) for w in doc["wires"] if w["kind"] == "audio" and w["part"] == 1]
        self.assertEqual(audio, [tuple(doc["parts"][0]["chain"]) + (False,), (doc["parts"][0]["chain"][1], "output", True)])

    def test_tempo_cross_delay(self):
        # stored values to the delay's displayed ones: times as the note list's index, feedback,
        # lag and dry/wet centred on 64, damping in tenths; the EQ (13-16) by Table #3 and v - 64 dB
        p = fx.part(2, "Lead")
        ins(p, 1, effects.TEMPO_CROSS_DELAY, **{"1": 8, "2": 10, "3": 90, "4": 2, "5": 3, "6": 40, "10": 80,
                                                 "13": 22, "14": 70, "15": 46, "16": 52})
        rep, doc, states, _ = self.convert(fx.performance(p))
        key = doc["parts"][0]["chain"][1]
        node = next(n for n in doc["nodes"] if n["key"] == key)
        self.assertEqual((node["plugin"]["id"], node["role"]), (effects.DELAY, "insertion-b"))
        self.assertEqual(states[key].state, "oscairn-effects-1 org.oscairn.effects.delay\n1=1\n256=8.0\n257=10.0\n"
                                            "258=26.0\n259=2.0\n260=0.3\n261=-24.0\n262=16.0\n263=250.0\n"
                                            "264=6.0\n265=4000.0\n266=-12.0\n")
        self.assertFalse([i for i in rep.parts[0]["items"] if i["block"] == "part.ins.1"])

    def organ(self, stored=0, boxes=((1, 16, 64, False),), knob=None, t=None):
        """A Part with Rotary A in Insertion A (Speed stored `stored`) and boxes (source, destination, ratio, bipolar)."""
        p = fx.part(2, "Organ")
        raw = [16, 21, 93, 96, 36, 23, 38, 39, 65, 0, 20, 73, 47, 67, 60, stored]
        ins(p, 0, t or effects.ROTARY_SPEAKER_1, **{str(n): v for n, v in enumerate(raw, 1)})
        for k, (src, dst, ratio, bipolar) in enumerate(boxes):
            fx.set_values(p, ("ctrlbox", k), "part.ctrlbox", _={
                "Controller Set Switch": 1, "Controller Set Source": src, "Controller Set Destination": dst,
                "Controller Set Polarity": int(bipolar), "Controller Set Ratio": 128 + ratio})
        if knob is not None:
            fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": knob})
        return self.convert(fx.performance(p))

    def test_rotary_speed_from_the_mod_wheel_is_the_documents_organ(self):
        # docs/performance-format.md (Oscairn 83503140), "Controller boxes": the wheel's +64 unipolar box on Insertion A
        # Parameter 16 (Speed Control), linear curve, is this target on Rotary A's Speed (the document names it parameter 0
        # of the mode; its ID is 256, mode 1 << 8 | 0)
        rep, doc, states, sounds = self.organ()
        key = doc["parts"][0]["chain"][1]
        self.assertTrue(states[key].state.startswith("oscairn-effects-1 org.oscairn.effects.tremolo-rotary\n1=1\n256=0.0\n"))
        (wheel,) = [c for c in doc["controls"] if c["name"] == "Mod Wheel"]
        self.assertEqual((wheel["part"], wheel["value"]), (1, 0.0))
        self.assertEqual(wheel["targets"], [
            {"kind": "parameter", "node": key, "param": 256, "start": 0.5, "end": 1.5, "relative": True, "base": 0, "offIn": [],
             "curve": {"kind": "table", "points": DOCUMENT_LINEAR}}])
        self.assertIn({"control": "wheel:2", "kind": "control", "id": wheel["id"], "part": 1}, doc["assignments"])
        sdoc, _ = sounds[0]
        self.assertEqual(sdoc["controls"][0]["targets"][0]["node"], sdoc["nodes"][1]["key"])
        items = [(i["status"], i["param"]) for i in rep.parts[0]["items"] if i["block"] == "part.ctrlbox[1]"]
        self.assertEqual(items, [])

    def test_rotary_speed_other_ratios_and_stored_speeds(self):
        # measured on the reference: +60 from slow turns at wheel 68-69, +127 from slow at wheel 32, -60 from fast runs down
        # from the stored 1, +60 from fast and -60 from slow stay where they are; the host rounds the switch
        for stored, ratio, end, turns in ((0, 60, 1.4375, 69), (0, 127, 2.5, 32), (1, -60, -0.4375, 69),
                                          (1, 60, 1.4375, None), (0, -60, -0.4375, None)):
            _, doc, _, _ = self.organ(stored, ((1, 16, ratio, False),))
            (t,) = [c for c in doc["controls"] if c["name"] == "Mod Wheel"][0]["targets"]
            self.assertEqual((t["start"], t["end"], t["base"]), (0.5, end, stored), (stored, ratio))
            speed = [math.floor(min(1, max(0, stored + (t["end"] - 0.5) * t["curve"]["points"][v])) + 0.5) for v in range(128)]
            self.assertEqual(speed.index(1 - stored) if turns else None, turns, (stored, ratio))

    def test_a_bipolar_knob_box_on_a_depth_rests_at_the_knob(self):
        # Assignable Knob 1 at 512, bipolar +32, on Parameter 8 (Horn Depth, 100 x 39 / 127 %, the plugin's 0..100)
        rep, doc, states, _ = self.organ(boxes=((8, 8, 32, True),), knob=512)
        key = doc["parts"][0]["chain"][1]
        (t,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
        self.assertEqual((t["param"], t["start"], t["end"], t["relative"]), (264, 0.0, 1.0, False))
        # 128 values x 32 / 64, half of it either way of the stored 39: whole steps, limited to 0
        for v, raw in ((0, 7), (32, 23), (64, 39), (127, 39 + 32)):
            self.assertAlmostEqual(t["curve"]["points"][v], raw / 127)
        at_rest = 100 * (39 + 0) / 127  # 512 is the middle: no offset
        self.assertAlmostEqual(float(dict(ln.split("=") for ln in states[key].state.splitlines()[1:])["264"]), at_rest)

    def test_every_documented_range_is_what_the_type_takes(self):
        for t, ranges in effects.RAW_RANGES.items():
            if t == effects.ROTARY_SPEAKER_2:
                fn, read = effects.rotary_speaker_2, set(effects.RS2_ROTARY_BOX) | {4, 6, 7, 8}
            else:
                _, _, read, fn = effects.built(t, effects.TYPE_MODELS)
            self.assertEqual(set(ranges), set(read), hex(t))
            for n in ranges:
                for v in ranges[n]:
                    fn([ranges.get(i, (0, 0))[0] if i != n else v for i in range(1, 25)][:18 if t == effects.ROTARY_SPEAKER_2 else max(16, *read)])

    def test_every_boxed_parameter_has_its_range(self):
        for t, ranges in {**effects.RAW_RANGES, **effects.REVERB_RAW_RANGES}.items():
            raw = [ranges.get(n, (0, 0))[1] for n in range(1, 25)]
            for n, found in effects._type_boxes(t, raw, ranges, "x", True, effects.TYPE_MODELS).items():
                for _, pid, lo, hi, _, law, stored, span in found if not isinstance(found, str) else ():
                    self.assertEqual((stored, span), (raw[n - 1], ranges[n]))
                    for v in span:
                        self.assertTrue(lo - 0.02 * (hi - lo) <= law(v) <= hi + 0.02 * (hi - lo), (effects.type_name(t), n, v, law(v), lo, hi))

    def test_a_box_on_the_rotary_balance_moves_both_levels(self):
        raw = [0, 0, 50, 64, 127, 1, 64, 0, 0, 0, 64, 64, 65, 65, 64, 64, 64, 64]
        found = effects._type_boxes(effects.ROTARY_SPEAKER_2, raw, (4, 8, 9, 11), "Insertion A", True, effects.TYPE_MODELS)
        self.assertEqual({n: [s[1] for s in f] for n, f in found.items() if n != 9}, {4: [3, 4], 8: [15], 11: [7]})
        self.assertIn("has no parameter for it", found[9])
        horn, drum = found[4]
        for v in (1, 64, 127):
            self.assertEqual((horn[5](v), drum[5](v)), effects._rotary_balance(v))

    def test_a_box_on_the_eqs_output_level_is_the_measured_one(self):
        # measured, the level of the same Output Level: stored 180 (0 dB) under a knob box at the top, and at the middle
        for ratio, bipolar, knob, want in ((16, False, 1023, 240), (-16, False, 1023, 120), (16, False, 512, 210), (16, True, 0, 150)):
            p = fx.part(2, "Lead")
            ins(p, 0, effects.VCM_EQ_501, **{"1": 40, "2": 180, "3": 0, "4": 49, "5": 180, "6": 30, "7": 84, "8": 180, "9": 30, "10": 100, "11": 180,
                                             "12": 100, "13": 180, "14": 180})
            fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", _={"Controller Set Switch": 1, "Controller Set Source": 8, "Controller Set Destination": 14,
                                                                "Controller Set Polarity": int(bipolar), "Controller Set Ratio": 128 + ratio})
            fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": knob})
            rep, doc, states, _ = self.convert(fx.performance(p))
            (t,) = doc["controls"][0]["targets"]
            state = dict(ln.split("=") for ln in states[t["node"]].state.splitlines()[1:])
            self.assertAlmostEqual(float(state[str(t["param"])]), (want - 180) / 10)
            self.assertFalse([i for i in rep.parts[0]["items"] if i["block"] == "part.ctrlbox[1]"])

    def test_two_boxes_on_one_parameter_are_two_targets_on_it(self):
        # the wheel +64 and Assignable Knob 1 (at 0) -32, both unipolar, on Parameter 7 (Rotor Depth): one base, the offsets
        # add and the sum is clamped to the range
        _, doc, _, _ = self.organ(boxes=((1, 7, 64, False), (8, 7, -32, False)), knob=0)
        ts = {c["name"]: c["targets"] for c in doc["controls"]}
        (w,), (k,) = ts["Mod Wheel"], ts["Assign 1"]
        self.assertEqual((w["param"], k["param"]), (263, 263))
        self.assertEqual(w["base"], k["base"])
        # whole raw steps: 128 and 64 of the parameter's 0-127
        moved = lambda t, x: (t["start"] + (t["end"] - t["start"]) * controls.table_at(t["curve"]["points"], x) - 0.5) * 127  # noqa: E731
        for x, up, down in ((0, 0, 0), (64 / 127, 64, -32), (1, 128, -64)):
            self.assertAlmostEqual(moved(w, x), up)
            self.assertAlmostEqual(moved(k, x), down)

    def test_unbuilt_types_bus_effects_and_unconvertible_sources_stay_dropped(self):
        # an effect type not built, a system effect's parameter, a motion sequence lane and an envelope follower
        rep, doc, _, _ = self.organ(boxes=((1, 3, 64, False),), t=0x04 * 128)
        self.assertFalse([c for c in doc["controls"] if c["targets"]])
        self.assertIn(("dropped", "Controller Set Destination",
                       "Insertion Effect A Parameter 3: type 04 00 is not built in the effects plugins yet"),
                      [(i["status"], i["param"], i["note"]) for i in rep.parts[0]["items"] if i["block"] == "part.ctrlbox[1]"])
        rep, doc, _, _ = self.organ(boxes=((1, 151, 64, False), (18, 16, 64, False), (22, 16, 64, False), (1, 24, 64, False)))
        notes = [i["note"] for i in rep.parts[0]["items"] if i["block"].startswith("part.ctrlbox") and i["status"] == "dropped"]
        self.assertEqual(notes, ["Reverb Effect Parameter 1: a system effect's parameter (the host's controller boxes are "
                                 "written for insertion parameters and sends only)",
                                 "a motion sequence lane: no Oscairn control stands for it",
                                 "an envelope follower: no Oscairn control stands for it",
                                 "Insertion Effect A Parameter 24: the Rotary Speaker 1 plugin has no parameter for it"])

    def test_rotary_speed_box_without_the_rotary(self):
        # the same box with the insertion off has nothing to drive, on the reference either: not a drop
        p = fx.part(2, "Organ")
        ins(p, 0, effects.ROTARY_SPEAKER_1, on=0, **{"16": 0})
        fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", _={
            "Controller Set Switch": 1, "Controller Set Source": 1, "Controller Set Destination": 16,
            "Controller Set Ratio": 128 + 60})
        rep, doc, _, _ = self.convert(fx.performance(p))
        self.assertFalse([c for c in doc["controls"] if c["name"] == "Mod Wheel"])
        self.assertFalse([i for i in rep.parts[0]["items"] if i["block"] == "part.ctrlbox[1]"])

    def test_compressor_insertion(self):
        p = fx.part(2, "Lead")
        ins(p, 0, effects.VCM_COMPRESSOR_376, **{"1": 200, "2": 20, "3": 2, "4": 0, "5": 200, "11": 79})
        fx.set_values(p, ("p3",), "part.p3", _={"Insertion-A Side Chain Part": 127})  # off
        rep, doc, states, _ = self.convert(fx.performance(p))
        key = doc["parts"][0]["chain"][1]
        node = next(n for n in doc["nodes"] if n["key"] == key)
        self.assertEqual((node["plugin"]["id"], node["role"]), (effects.DYNAMICS, "insertion-a"))
        lines = states[key].state.splitlines()
        self.assertEqual(lines[:2], ["oscairn-effects-1 org.oscairn.effects.dynamics", "1=1"])
        self.assertEqual(lines[2], "256=0.0")  # input level 200: 0 dB
        self.assertEqual(lines[4], "258=2.0")  # ratio index 2 (8:1)
        self.assertFalse([i for i in rep.parts[0]["items"] if i["block"] in ("part.ins.0", "part.p3")])

    def test_classic_compressor_laws(self):
        # attack 0-19 and release 0-15 as the Data List's tables 8 and 9 print them, ratio table 10, threshold v - 127 dB
        v, out = effects.compressor_a([19, 15, 121, 7, 127] + [0] * 11)
        self.assertEqual((v, out), ([40, 680, -6, 20.0, 0.0], []))
        v, out = effects.compressor_a([10, 9, 79, 3, 0] + [0] * 11)
        self.assertEqual((v, out), ([12, 100, -48, 3.0, -90], []))
        v, out = effects.compressor_a([0, 0, 60, 0, 64] + [0] * 11)  # a threshold below the plugin's -48 dB is limited
        self.assertEqual((v[:2], v[2], v[3], out), ([1, 10], -48, 1.0, [("Threshold", -67)]))
        self.assertAlmostEqual(v[4], 40 * math.log10(64 / 127))

    def test_classic_compressor_insertion(self):
        p = fx.part(2, "Lead")
        ins(p, 0, effects.CLASSIC_COMPRESSOR, **{"1": 7, "2": 8, "3": 91, "4": 7, "5": 100, "11": 79})
        fx.set_values(p, ("p3",), "part.p3", _={"Insertion-A Side Chain Part": 127})  # off
        rep, doc, states, _ = self.convert(fx.performance(p))
        key = doc["parts"][0]["chain"][1]
        node = next(n for n in doc["nodes"] if n["key"] == key)
        self.assertEqual((node["plugin"]["id"], node["role"]), (effects.DYNAMICS, "insertion-a"))
        self.assertEqual(states[key].state.splitlines(), ["oscairn-effects-1 org.oscairn.effects.dynamics", "1=2", "512=8.0",
                         "513=85.0", "514=-36.0", "515=20.0", f"516={40 * math.log10(100 / 127)!r}"])
        self.assertFalse([i for i in rep.parts[0]["items"] if i["block"] in ("part.ins.0", "part.p3")])

    def test_classic_compressor_side_chain_is_reported(self):
        p = fx.part(2, "Lead")
        ins(p, 0, effects.CLASSIC_COMPRESSOR)
        fx.set_values(p, ("p3",), "part.p3", _={"Insertion-A Side Chain Part": 3})
        rep, _, _, _ = self.convert(fx.performance(p))
        (item,) = [i for i in rep.parts[0]["items"] if i["param"] == "Insertion-A Side Chain Part"]
        self.assertIn("Side Chain Input Level (parameter 11) has no target", item["note"])

    def test_compressor_side_chain_is_reported(self):
        p = fx.part(2, "Lead")
        ins(p, 0, effects.VCM_COMPRESSOR_376, **{"1": 100})
        fx.set_values(p, ("p3",), "part.p3", _={"Insertion-A Side Chain Part": 3})
        rep, _, _, _ = self.convert(fx.performance(p))
        (item,) = [i for i in rep.parts[0]["items"] if i["param"] == "Insertion-A Side Chain Part"]
        self.assertEqual(item["status"], "approximated")
        self.assertTrue(item["note"].startswith("side-chain from Part 4"), item)

    def test_connection_order(self):
        p = fx.part(3, "Pad")
        ins(p, 0, effects.VCM_EQ_501, **{"14": 200})
        ins(p, 1, effects.VCM_EQ_501, **{"14": 160})
        fx.set_values(p, ("p3",), "part.p3", _={"Insertion Connection Type": 2})
        _, doc, states, _ = self.convert(fx.performance(p))
        outs = [states[k].state.split("269=")[1].split("\n")[0] for k in doc["parts"][0]["chain"][1:]]
        self.assertEqual(outs, ["-2.0", "2.0"])  # B (Parameter 14 = 160) first

    def test_part_eqs(self):
        flat, shaped = fx.part(2, "Flat"), fx.part(2, "Shaped")
        fx.set_values(flat, ("p3",), "part.p3", _={"3-band EQ Low Frequency": 80})  # flat: no effect
        fx.set_values(shaped, ("p3",), "part.p3", _={"3-band EQ Mid Gain": 96, "2-band EQ 2 Type": 5,
                                                    "2-band EQ 2 Frequency": 200, "2-band EQ 2 Gain": 70})
        rep, doc, states, _ = self.convert(fx.performance(flat, shaped))
        self.assertEqual(self.chain(doc, states, 0), [("org.oscairn.fm", None)])
        self.assertEqual(self.chain(doc, states, 1), [("org.oscairn.fm", None), (effects.EQ, "1=3"), (effects.EQ, "1=2")])
        three, two = (states[k].state for k in doc["parts"][1]["chain"][1:])
        self.assertIn("771=12.0\n", three)  # mid gain (96 - 64) x 0.375
        self.assertIn("516=5.0\n", two)  # band 2: peak
        self.assertIn("518=3.0\n", two)  # +3 dB
        for sec in rep.parts:
            self.assertFalse([i for i in sec["items"] if "EQ" in i["param"]], sec["items"])

    def test_effects_can_be_left_out(self):
        p = fx.part(2, "Lead")
        ins(p, 0, effects.VCM_EQ_501)
        rep, doc, states, _ = self.convert(fx.performance(p), with_effects=False)
        self.assertEqual(self.chain(doc, states), [("org.oscairn.fm", None)])
        self.assertIn("part.ins.0", [i["block"] for i in rep.parts[0]["items"]])


class Roles(unittest.TestCase):
    convert = InThePart.convert

    def test_every_built_type_has_its_name(self):
        self.assertEqual([effects.type_name(t) for t in effects.BUILT if effects.type_name(t) not in effects.TYPE_NAMES], [])
        self.assertEqual((effects.display_name(effects.REVERB_01_02), effects.display_name(effects.ROTARY_SPEAKER_1)),
                         ("SPX Hall", "Rotary Speaker 1"))

    def test_effect_nodes_carry_their_roles(self):
        # RFC 0016's node roles, in the Performance and in the Sound
        p = fx.part(2, "Lead")
        ins(p, 0, effects.VCM_EQ_501)
        ins(p, 1, effects.VCM_EQ_501)
        fx.set_values(p, ("p3",), "part.p3", _={"3-band EQ Mid Gain": 96, "2-band EQ 2 Type": 5})
        fx.set_values(p, ("p2",), "part.p2", _={"Variation Send": 100})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("meq",), "common.meq", _={"Master EQ Mid Gain": 70})
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.VCM_EQ_501})
        _, doc, _, sounds = self.convert(perf)
        roles = {n["name"]: n.get("role") for n in doc["nodes"]}
        # named by the effect each is (the reference's type name), two of one numbered
        self.assertEqual(roles, {"Lead": None, "VCM EQ 501": "insertion-a", "VCM EQ 501 2": "insertion-b",
                                 "3-band EQ": "part-eq", "2-band EQ": "part-eq", "REV-X Hall": "reverb",
                                 "VCM EQ 501 3": "variation", "Master EQ": "master-eq"})
        self.assertEqual([(n["name"], n.get("role")) for n in sounds[0][0]["nodes"]],
                         [("Lead", None), ("VCM EQ 501", "insertion-a"), ("VCM EQ 501 2", "insertion-b"),
                          ("3-band EQ", "part-eq"), ("2-band EQ", "part-eq")])
        self.assertEqual({p["name"] for p in doc["parts"] if p["input"]["kind"] == "bus"}, {"Reverb", "Variation", "Master"})


class InThePerformance(unittest.TestCase):
    convert = InThePart.convert

    def buses(self, doc):
        return {p["name"]: p for p in doc["parts"] if p["input"]["kind"] == "bus"}

    def test_unbuilt_reverb_and_variation_get_no_bus_and_no_sends(self):
        p = fx.part(2, "Lead")
        fx.set_values(p, ("p2",), "part.p2", _={"Reverb Send": 40})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": 0x04 * 128})
        fx.set_values(perf["common"], ("reverb",), "common.reverb", _={"Reverb Type": 0x01 * 128 + 0x10})  # REV-X Room
        rep, doc, _, _ = self.convert(perf)
        buses = self.buses(doc)
        self.assertEqual(buses, {})
        self.assertEqual(doc["parts"][0]["sends"], [])
        self.assertFalse([w for w in doc["wires"] if w.get("send")])
        self.assertIn(("common.reverb", "Reverb Type"), [(i["block"], i["param"]) for i in rep.items])
        self.assertIn(("Reverb Send", "the Reverb type is not built yet"),
                      [(i["param"], i["note"]) for i in rep.parts[0]["items"]])

    def test_master_eq_bus(self):
        p = fx.part(2, "Lead")
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("meq",), "common.meq", _={"Master EQ Mid Gain": 70, "Master EQ Mid Frequency": 40})
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Master Effect Switch": 1})
        rep, doc, states, _ = self.convert(perf)
        master = self.buses(doc)["Master"]
        self.assertEqual(states[master["chain"][0]].state.splitlines()[1], "1=4")
        self.assertIn("1031=6.0\n1032=2000.0\n", states[master["chain"][0]].state)  # band 3: +6 dB at index 40
        self.assertTrue(all(q["bus"] == master["id"] for q in doc["parts"] if q is not master))
        fader = [w for w in doc["wires"] if w["part"] == 1 and w["fader"]]
        self.assertEqual([w["to"] for w in fader], master["chain"])
        self.assertIn(("common.mfx", "Master Effect Type"), [(i["block"], i["param"]) for i in rep.items])

    def test_rev_x_hall_reverb_bus(self):
        p = fx.part(2, "Lead")
        fx.set_values(p, ("p2",), "part.p2", _={"Reverb Send": 100})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("reverb",), "common.reverb", _={"Reverb Type": effects.REV_X_HALL,
                                                                       "Reverb Parameter 1": 69, "Reverb Parameter 3": 127})
        rep, doc, states, _ = self.convert(perf)
        rev = self.buses(doc)["Reverb"]
        self.assertFalse(rev["mute"])
        node = next(n for n in doc["nodes"] if n["key"] == rev["chain"][0])
        self.assertEqual((node["plugin"]["id"], node["role"]), (effects.REVERB, "reverb"))
        text = states[rev["chain"][0]].state
        self.assertTrue(text.startswith("oscairn-effects-1 org.oscairn.effects.reverb\n1=3\n768=18.0\n"), text)
        self.assertIn("770=200.0\n", text)
        self.assertEqual(doc["parts"][0]["sends"][0]["bus"], rev["id"])
        self.assertIn(("common.reverb", "Reverb Type", "approximated"), [(i["block"], i["param"], i["status"]) for i in rep.items])
        for version, reported in (("0.7.4", True), ("0.7.5", False), ("0.8.0", False)):
            with self.subTest(version=version):
                rep, (doc2, _), _, _ = fx.convert(pfm.write(perf), "x.pfm", Waves(None, None, []),
                                                  performance.Plugins(versions={effects.PACKAGE_ID: version}))
                self.assertEqual(any((i["block"], i["param"]) == ("common.reverb", "Reverb Type") for i in rep.items), reported)
                self.assertFalse(self.buses(doc2)["Reverb"]["mute"])

    def test_master_effect_compressor_before_the_master_eq(self):
        p = fx.part(2, "Lead")
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("meq",), "common.meq", _={"Master EQ Mid Gain": 70})
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Master Effect Switch": 1})
        fx.set_values(perf["common"], ("mfx",), "common.mfx", _={"Master Effect Type": effects.VCM_COMPRESSOR_376,
                                                                 "Master Effect Parameter 1": 150})
        rep, doc, states, _ = self.convert(perf)
        master = self.buses(doc)["Master"]
        roles = [next(n for n in doc["nodes"] if n["key"] == k)["role"] for k in master["chain"]]
        self.assertEqual(roles, ["master-effect", "master-eq"])
        self.assertEqual([next(n for n in doc["nodes"] if n["key"] == k)["name"] for k in master["chain"]],
                         ["VCM Compressor 376", "Master EQ"])
        self.assertTrue(states[master["chain"][0]].state.startswith("oscairn-effects-1 org.oscairn.effects.dynamics\n1=1\n"))
        self.assertNotIn("common.mfx", [i["block"] for i in rep.items])

    def test_classic_compressor_variation_is_built_and_reported_master_effect_is_not(self):
        p = fx.part(2, "Lead")
        fx.set_values(p, ("p2",), "part.p2", _={"Variation Send": 100})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.CLASSIC_COMPRESSOR})
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Master Effect Switch": 1})
        fx.set_values(perf["common"], ("mfx",), "common.mfx", _={"Master Effect Type": effects.CLASSIC_COMPRESSOR})
        rep, doc, states, _ = self.convert(perf)
        var = self.buses(doc)["Variation"]
        self.assertTrue(states[var["chain"][0]].state.startswith("oscairn-effects-1 org.oscairn.effects.dynamics\n1=2\n"))
        items = [(i["block"], i["param"], i["status"]) for i in rep.items]
        self.assertIn(("common.variation", "Variation Type", "approximated"), items)
        self.assertIn(("common.mfx", "Master Effect Type", "dropped"), items)

    def _versions(self, perf, version):
        """`convert` with the effects of package `version`, or of {plugin ID: its package's version} (0.7.4 for the rest)."""
        class Plugins(performance.Plugins):
            def package_version(self, plugin_id):
                return version.get(plugin_id, "0.7.4") if isinstance(version, dict) else version
        rep, (doc, states), _, _ = fx.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), Plugins())
        return rep, doc, states

    def test_classic_compressor_and_multi_fx_variation_models_from_075(self):
        for t, plugin, raw, old, new in (
                (effects.CLASSIC_COMPRESSOR, effects.DYNAMICS, {"1": 7, "2": 8, "3": 91, "4": 7, "5": 100},
                 "org.oscairn.dynamics.yamaha-classic-compressor", "org.oscairn.dynamics.yamaha-classic-compressor-variation"),
                (effects.AMP_CHAIN, effects.AMP_CHAIN_PLUGIN, self.AMP_MAIN,
                 "org.oscairn.amp.yamaha-multi-fx-full", "org.oscairn.amp.yamaha-multi-fx-full-variation")):
            p = fx.part(2, "Lead")
            fx.set_values(p, ("p2",), "part.p2", _={"Variation Send": 100})
            perf = fx.performance(p)
            fx.set_values(perf["common"], ("variation",), "common.variation",
                          _={"Variation Type": t, **{f"Variation Parameter {n}": v for n, v in raw.items()}})
            values = {}
            for version, want in (("0.7.4", old), ("0.7.5", new), ("0.8.0", new), ({plugin: "0.7.5"}, new),
                                  ({q: "0.7.5" for q in effects.PACKAGE_PLUGINS if q != plugin}, old)):
                with self.subTest(type=effects.type_name(t), version=version):
                    rep, doc, states = self._versions(perf, version)
                    key = self.buses(doc)["Variation"]["chain"][0]
                    _, model, sha = effects.decode_mode_model_body(effects.decode_oscs_body(states[key].state))
                    self.assertEqual((model, effects.plugin_of(states[key].state)), (want, plugin))
                    self.assertIn({"type": effects._MODE_MODEL_INFO[want][2], "id": want, "sha256": sha},
                                  [{k: i[k] for k in ("type", "id", "sha256")} for i in doc["dependencies"]["items"]])
                    self.assertEqual(any((i["block"], i["param"]) == ("common.variation", "Variation Type") for i in rep.items), want == old)
                    values[want] = {k: v for k, v in oscs(states[key].state)[1].items() if k > 2}
            self.assertEqual(values[old], values[new])  # the same parameters
            q = fx.part(2, "Lead")
            ins(q, 0, t, **raw)
            _, doc, states = self._versions(fx.performance(q), "0.7.5")  # an insertion keeps its own
            self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(states[doc["parts"][0]["chain"][1]].state))[1], old)

    def test_the_buses_own_gain(self):
        # measured at Send and Return 127: the Variation bus is 6.02 dB over the insertion; the reverb models hold it but the rebuilt Hall A
        perf = fx.performance(fx.part(2, "Lead"))
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Reverb Switch": 1, "Variation Switch": 1})
        fx.set_values(perf["common"], ("c2",), "common.c2", _={"Reverb Return": 127, "Variation Return": 127, "Reverb Pan": 64, "Variation Pan": 64})
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.CROSS_DELAY})
        for t, version, want in ((effects.REV_X_HALL, "0.7.4", 1.0), (effects.REV_X_HALL, "0.7.5", 2.0), (effects.REVERB_01_03, "0.7.5", 1.0)):
            fx.set_values(perf["common"], ("reverb",), "common.reverb", _={"Reverb Type": t})
            _, doc, _ = self._versions(perf, version)
            buses = {p["name"]: p["level"] for p in doc["parts"] if p["input"]["kind"] == "bus"}
            self.assertEqual((buses["Reverb"], buses["Variation"]), (want, 2.0))

    def test_types_whose_drive_on_the_variation_is_not_measured_are_reported(self):
        for t, there in ((effects.JAZZ_COMBO, True), (effects.MULTI_BAND_COMP, False)):
            perf = fx.performance(fx.part(2, "Lead"))
            fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": t})
            rep, _, _ = self._versions(perf, "0.7.5")
            self.assertEqual(any("its drive on the Variation bus" in i["note"] for i in rep.items), there)

    def test_g_chorus_depth_is_exact_from_075(self):
        p = fx.part(2, "Lead")
        ins(p, 0, effects.CHORUS_A, **{"3": 74, "10": 100})
        fx.set_values(p, ("p2",), "part.p2", _={"Variation Send": 100})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.CHORUS_A, "Variation Parameter 3": 54})
        for version, reported in (("0.7.4", True), ("0.7.5", False), ({effects.CHORUS: "0.7.5"}, False), ({effects.REVERB: "0.7.5"}, True)):
            with self.subTest(version=version):
                rep, _, _ = self._versions(perf, version)
                self.assertEqual(any(i["param"] == "Insertion-A Parameter 3" for i in rep.parts[0]["items"]), reported)
                self.assertEqual(any(i["param"] == "Variation Parameter 3" for i in rep.items), reported)

    def test_tank_reverb_insertion_writes_the_mix_and_is_reported_approximated(self):
        p = fx.part(2, "Lead")
        ins(p, 0, effects.REVERB_01_02, **{"10": 34})
        rep, doc, states, _ = self.convert(fx.performance(p))
        text = states[doc["parts"][0]["chain"][1]].state
        self.assertTrue(text.startswith("oscairn-effects-1 org.oscairn.effects.reverb\n1=4\n"))
        self.assertEqual(len(text.splitlines()), 2 + 10)  # the mode and its ten parameters, Mix last (id 4 << 8 | 9)
        self.assertIn("\n1033=-30.0\n", text)
        self.assertEqual([i["status"] for i in rep.parts[0]["items"] if i["param"] == "Insertion-A Parameter 10"],
                         ["approximated"])

    def test_hd_reverb_buses_are_unmuted_with_their_sends_and_round_trip(self):
        for t, mode in ((effects.REVERB_01_03, 7), (effects.REVERB_01_13, 8), (effects.REVERB_01_21, 9)):
            with self.subTest(type=t):
                p = fx.part(2, "Lead")
                fx.set_values(p, ("p2",), "part.p2", _={"Reverb Send": 100})
                perf = fx.performance(p)
                fx.set_values(perf["common"], ("reverb",), "common.reverb", _={
                    "Reverb Type": t, "Reverb Parameter 1": 30, "Reverb Parameter 2": 1, "Reverb Parameter 14": 70})
                rep, doc, states, _ = self.convert(perf)
                bus = self.buses(doc)["Reverb"]
                text = states[bus["chain"][0]].state
                self.assertTrue(text.startswith(f"oscairn-effects-1 org.oscairn.effects.reverb\n1={mode}\n"))
                self.assertEqual(len(text.splitlines()), 2 + 9)  # the mode and its nine parameters, no Mix
                self.assertIn(f"\n{mode << 8 | 6}=6.0\n", text)  # EQ Low Gain: 70 - 64
                self.assertFalse(bus["mute"])
                self.assertEqual(doc["parts"][0]["sends"][0]["bus"], bus["id"])

    def test_tank_reverb_buses_are_fully_wet_whatever_parameter_10_holds(self):
        for kind, block, send in (("Reverb", "common.reverb", "Reverb Send"), ("Variation", "common.variation", "Variation Send")):
            for stored in (0, 64, 100):
                with self.subTest(bus=kind, stored=stored):
                    p = fx.part(2, "Lead")
                    fx.set_values(p, ("p2",), "part.p2", _={send: 100})
                    perf = fx.performance(p)
                    fx.set_values(perf["common"], (kind.lower(),), block, _={
                        f"{kind} Type": effects.REVERB_01_01, f"{kind} Parameter 10": stored})
                    rep, doc, states, _ = self.convert(perf)
                    text = states[self.buses(doc)[kind]["chain"][0]].state
                    self.assertTrue(text.startswith("oscairn-effects-1 org.oscairn.effects.reverb\n1=6\n"))
                    self.assertIn("\n1545=63.0\n", text)  # 6 << 8 | 9
                    self.assertFalse([i for i in rep.items if i["block"] == block and i["param"].endswith("Parameter 10")])

    def test_variation_delay_bus(self):
        p = fx.part(2, "Lead")
        fx.set_values(p, ("p2",), "part.p2", _={"Variation Send": 100})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.TEMPO_CROSS_DELAY})
        _, doc, states, _ = self.convert(perf)
        var = self.buses(doc)["Variation"]
        self.assertFalse(var["mute"])
        self.assertTrue(states[var["chain"][0]].state.startswith("oscairn-effects-1 org.oscairn.effects.delay\n1=1\n"))
        self.assertEqual(doc["parts"][0]["sends"][0]["bus"], var["id"])

    def test_variation_dry_wet_stored_as_zero_is_wet_only(self):
        # measured on the reference: a Variation delay's Dry/Wet stored as 0 (below the printed range
        # of 1-127) plays as wet only, like 127; it is not reported as limited
        p = fx.part(2, "Lead")
        fx.set_values(p, ("p2",), "part.p2", _={"Variation Send": 100})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("variation",), "common.variation", _={
            "Variation Type": effects.CROSS_DELAY, "Variation Parameter 1": 3800, "Variation Parameter 2": 3800,
            "Variation Parameter 3": 64, "Variation Parameter 10": 0})
        rep, doc, states, _ = self.convert(perf)
        state = states[self.buses(doc)["Variation"]["chain"][0]].state
        self.assertIn("\n517=63.0\n", state)
        self.assertFalse([i for i in rep.items if i["block"] == "common.variation" and i["param"] == "Mix"])

    def test_variation_chorus_bus_is_always_wet(self):
        # the reference plays the chorus family wet only on the variation bus, whatever is stored; an insertion keeps it
        for stored in (0, 64, 100):
            perf = fx.performance(fx.part(2, "Lead"))
            fx.set_values(perf["common"], ("variation",), "common.variation", _={
                "Variation Type": effects.CHORUS_A, "Variation Parameter 10": stored})
            _, doc, states, _ = self.convert(perf)
            state = states[self.buses(doc)["Variation"]["chain"][0]].state
            self.assertTrue(state.startswith("oscairn-effects-1 org.oscairn.effects.chorus\n1=1\n"))
            self.assertIn("\n267=63.0\n", state)

    def test_chorus_insertion_keeps_its_stored_mix_and_reports_the_depth_fit(self):
        p = fx.part(2, "Lead")
        ins(p, 0, effects.CHORUS_A, **{"3": 74, "10": 100})
        rep, doc, states, _ = self.convert(fx.performance(p))
        self.assertIn("\n267=36.0\n", states[doc["parts"][0]["chain"][1]].state)
        self.assertIn(("approximated", "Insertion-A Parameter 3"),
                      [(i["status"], i["param"]) for i in rep.parts[0]["items"]])

    AMP_MAIN = {"1": 20, "4": 4, "5": 18, "7": 15, "8": 50, "9": 109, "11": 2, "14": 10, "15": 40, "16": 48}

    def test_amp_chain_insertion_converts(self):
        p = fx.part(2, "Lead")
        ins(p, 0, effects.AMP_CHAIN, **self.AMP_MAIN)
        rep, doc, states, _ = self.convert(fx.performance(p))
        self.assertTrue(states[doc["parts"][0]["chain"][1]].state.startswith(
            "oscairn-effects-1 org.oscairn.effects.amp-chain\n1=1\n256=2.0\n257=1.0\n"))
        self.assertFalse([i for i in rep.parts[0]["items"] if i["block"] == "part.ins.0"])

    def test_amp_chain_with_an_unbuilt_option_stays_not_built(self):
        for n, v, said in (("2", 1, "wah mode 1"), ("4", 7, "distortion type 7"), ("6", 3, "pre-EQ type 3"),
                           ("11", 5, "speaker type 5"), ("13", 1, "phaser mode 1"), ("14", 4, "delay mode 4")):
            p = fx.part(2, "Lead")
            ins(p, 0, effects.AMP_CHAIN, **{**self.AMP_MAIN, n: v})
            rep, doc, states, _ = self.convert(fx.performance(p))
            self.assertEqual(len(doc["parts"][0]["chain"]), 1, said)  # the insertion is left out
            self.assertTrue([i for i in rep.parts[0]["items"] if i["note"].startswith(f"amp chain: {said} not built")], said)

    def test_variation_amp_chain_is_not_built(self):
        # the plan (register 72): the bus use is not verified, so no bus is written
        perf = fx.performance(fx.part(2, "Lead"))
        fx.set_values(perf["common"], ("variation",), "common.variation", _={
            "Variation Type": effects.AMP_CHAIN, **{f"Variation Parameter {n}": v for n, v in self.AMP_MAIN.items()}})
        rep, doc, _, _ = self.convert(perf)
        self.assertFalse([n for n in self.buses(doc) if n.startswith("Variation")])
        self.assertTrue([i for i in rep.items if "amp chain" in i["note"]])

    def test_variation_eq_bus_with_sends(self):
        p = fx.part(2, "Lead")
        fx.set_values(p, ("p2",), "part.p2", _={"Variation Send": 127, "Dry Level": 64, "Pan": 64})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.VCM_EQ_501})
        fx.set_values(perf["common"], ("c2",), "common.c2", _={"Variation Return": 127})
        _, doc, states, _ = self.convert(perf)
        var = self.buses(doc)["Variation"]
        self.assertFalse(var["mute"])
        self.assertEqual(states[var["chain"][0]].state.splitlines()[1], "1=1")
        (send,) = doc["parts"][0]["sends"]
        self.assertEqual(send["bus"], var["id"])
        self.assertEqual(var["level"], 2.0)  # measured: 6.02 dB over the same effect as an insertion
        # after the fader (Dry Level 64, centred: unity pan): the send makes up for the Dry Level
        self.assertAlmostEqual(send["level"], 1 / 10 ** (-6.02 / 20))
        sw = [w for w in doc["wires"] if w["send"] == var["id"]]
        self.assertEqual(len(sw), 1)
        self.assertAlmostEqual(sw[0]["level"], send["level"] * doc["parts"][0]["level"])

    def drum(self, keys, scene=None, boxed=False, **p):
        """(levels of a Drum Part's sends by bus name, the document, the report's items on the sends). `keys`: {key: (connection, reverb, variation)};
        the other keys are off."""
        part = fx.part(1, "Kit")
        for i in range(73):
            connection, reverb, variation = keys.get(i, (0, 90, 0))
            fx.set_values(part, ("keys", i), "drum.key", _={"Drum Key Switch": int(i in keys), "Drum Key Connection Switch": connection,
                                                            "Drum Key Reverb Send Level": reverb, "Drum Key Variation Send Level": variation})
        fx.set_values(part, ("p2",), "part.p2", _={"Reverb Send": p.get("reverb", 127), "Variation Send": p.get("variation", 127)})
        fx.set_values(part, ("p3",), "part.p3", _={"Insertion to Reverb Send Level": p.get("ins_reverb", 0),
                                                   "Insertion to Variation Send Level": p.get("ins_variation", 0)})
        if boxed:
            fx.set_values(part, ("ctrlbox", 0), "part.ctrlbox", _={"Controller Set Switch": 1, "Controller Set Source": 8,
                                                                   "Controller Set Destination": 50, "Controller Set Ratio": 128 + 32})
        perf = fx.performance(part)
        fx.set_values(perf["common"], ("reverb",), "common.reverb", _={"Reverb Type": effects.REVERB_01_21})
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.CROSS_DELAY})
        if scene is not None:
            fx.set_values(part, ("scenes", 0), "part.scene", _={"Reverb Send": scene, "Variation Send": 0})
            fx.set_values(perf, ("common", "scenes", 0, "s1"), "common.scene1", _={"Scene Mixing Memorize Switch": 1})
        rep, doc, _, _ = self.convert(perf)
        names = {b["id"]: n for n, b in self.buses(doc).items()}
        return {names[s["bus"]]: s["level"] for s in doc["parts"][0]["sends"]}, doc, [i for i in rep.parts[0]["items"] if "Send" in i["param"]]

    def test_a_drum_keys_send_multiplies_the_parts(self):
        # measured: Part 127 with the key at 64 plays as Part 64 with the key at 127, whatever the insertion's send is; a key at 0 sends nothing
        g = effects.send_gain
        for part, key in ((127, 64), (64, 127), (100, 90)):
            sends, _, items = self.drum({0: (0, key, 0), 5: (0, key, 0)}, reverb=part, ins_reverb=127)
            self.assertEqual((set(sends), items), ({"Reverb"}, []))  # the keys' Variation sends are 0
            self.assertAlmostEqual(sends["Reverb"], g(part) * g(key))

    def test_a_key_through_an_insertion_takes_the_insertions_send(self):
        # measured: the key's own send does nothing there, for insertion A and B and with the insertion switched off
        g = effects.send_gain
        for connection in (1, 2):
            sends, _, _ = self.drum({0: (connection, 0, 127)}, reverb=64, ins_reverb=64)
            self.assertEqual(set(sends), {"Reverb"})
            self.assertAlmostEqual(sends["Reverb"], g(64) * g(64))
        self.assertAlmostEqual(self.drum({0: (1, 0, 0)}, ins_variation=64)[0]["Variation"], g(64))

    def test_keys_that_differ_send_their_mean_and_are_reported(self):
        g = effects.send_gain
        sends, _, items = self.drum({0: (0, 0, 0), 1: (0, 127, 0), 2: (1, 127, 0)}, ins_reverb=64)
        self.assertAlmostEqual(sends["Reverb"], (0 + 1 + g(64)) / 3)
        self.assertEqual([(i["status"], i["param"]) for i in items], [("approximated", "Drum Key Reverb Send Level")])

    def test_drum_sends_in_scenes_and_under_a_box(self):
        g = effects.send_gain
        _, doc, _ = self.drum({0: (0, 64, 0)}, scene=100)
        (send,) = doc["scenes"][0]["parts"][0]["sends"]
        self.assertAlmostEqual(send["level"], g(100) * g(64))
        _, doc, _ = self.drum({0: (0, 64, 0)}, boxed=True, reverb=0)
        (target,) = [t for c in doc["controls"] for t in c["targets"] if t["kind"] == "sendLevel"]
        self.assertAlmostEqual(target["end"], g(64) * g(64))  # 128 values x 32 / 64 at the top of the box, under the key's 64

    def test_other_parts_do_not_take_the_insertion_send(self):
        p = fx.part(2, "Lead")
        fx.set_values(p, ("p2",), "part.p2", _={"Reverb Send": 100})
        fx.set_values(p, ("p3",), "part.p3", _={"Insertion to Reverb Send Level": 50})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("reverb",), "common.reverb", _={"Reverb Type": effects.REVERB_01_21})
        rep, doc, _, _ = self.convert(perf)
        self.assertAlmostEqual(doc["parts"][0]["sends"][0]["level"], effects.send_gain(100))
        self.assertFalse([i for i in rep.parts[0]["items"] if "Insertion to" in i["param"]])

    def variation_to_reverb(self, send, returned=127, pan=64, scenes=(), **types):
        """(the Variation bus, the Reverb bus, the document, the report's items on the send) at a Send Variation To Reverb."""
        perf = fx.performance(fx.part(2, "Lead"))
        for kind, t in {"reverb": effects.REVERB_01_21, "variation": effects.CROSS_DELAY, **types}.items():
            fx.set_values(perf["common"], (kind,), "common." + kind, _={f"{kind.capitalize()} Type": t})
        fx.set_values(perf["common"], ("c2",), "common.c2", _={"Send Variation To Reverb": send, "Variation Return": returned, "Variation Pan": pan})
        for i, value in enumerate(scenes):
            fx.set_values(perf, ("common", "scenes", i, "s1"), "common.scene1", _={"Scene Mixing Memorize Switch": 1})
            fx.set_values(perf, ("common", "scenes", i, "s2"), "common.scene2", _={"Variation Return": value})
        rep, doc, _, _ = self.convert(perf)
        buses = self.buses(doc)
        return buses.get("Variation"), buses.get("Reverb"), doc, [i for i in rep.items if i["param"] in ("Send Variation To Reverb", "Variation Return")]

    def test_the_variation_sends_to_the_reverb_whatever_its_return(self):
        # measured: the Reverb's tail is the same at Variation Return 127 and 64, and follows the send law, 3.01 dB over a Part's own send
        for send, returned, pan in ((127, 127, 64), (127, 64, 64), (64, 127, 64), (16, 20, 1)):  # hard panned: the louder side stays louder
            loud = levels.pan(pan)[0]
            var, rev, doc, items = self.variation_to_reverb(send, returned, pan)
            (s,) = var["sends"]
            self.assertEqual((s["bus"], items), (rev["id"], []))
            self.assertAlmostEqual(s["level"] * var["level"], effects.send_gain(send) * math.sqrt(2) * loud)
            (wire,) = [w for w in doc["wires"] if w["send"] == rev["id"]]
            self.assertAlmostEqual(wire["level"], effects.send_gain(send) * math.sqrt(2) * loud)
            self.assertEqual(wire["from"], var["chain"][-1])

    def test_no_send_from_the_variation(self):
        self.assertEqual([x["sends"] for x in self.variation_to_reverb(0)[:2]], [[], []])
        var, _, _, items = self.variation_to_reverb(100, returned=0)
        self.assertEqual((var["sends"], [i["status"] for i in items]), ([], ["dropped"]))
        for kind in ("reverb", "variation"):  # off
            self.assertEqual(self.variation_to_reverb(100, **{kind: 0})[3], [])

    def test_the_variation_keeps_its_send_when_a_scene_moves_its_return(self):
        var, rev, doc, items = self.variation_to_reverb(100, returned=64, scenes=(64, 127, 0))
        rows = [{e["part"]: e for e in s["parts"]} for s in doc["scenes"]]
        self.assertAlmostEqual(rows[0][var["id"]]["sends"][0]["level"], var["sends"][0]["level"])
        for i in (0, 1):
            (s,) = rows[i][var["id"]]["sends"]
            self.assertEqual(s["bus"], rev["id"])
            self.assertAlmostEqual(s["level"] * rows[i][var["id"]]["level"], effects.send_gain(100) * math.sqrt(2))
        self.assertEqual(rows[2][var["id"]]["sends"], [])
        self.assertEqual([(i["block"], i["param"]) for i in items], [("common.scene[3]", "Variation Return")])


if __name__ == "__main__":
    unittest.main()


# the box law's linear curve as docs/performance-format.md (Oscairn 83503140) writes it for the organ
DOCUMENT_LINEAR = [
    0,0.0078125,0.015625,0.0234375,0.03125,0.0390625,0.046875,0.0546875,0.0625,0.0703125,0.078125,0.0859375,
    0.09375,0.1015625,0.109375,0.1171875,0.125,0.1328125,0.140625,0.1484375,0.15625,0.1640625,0.171875,
    0.1796875,0.1875,0.1953125,0.203125,0.2109375,0.21875,0.2265625,0.234375,0.2421875,0.25,0.2578125,
    0.265625,0.2734375,0.28125,0.2890625,0.296875,0.3046875,0.3125,0.3203125,0.328125,0.3359375,0.34375,
    0.3515625,0.359375,0.3671875,0.375,0.3828125,0.390625,0.3984375,0.40625,0.4140625,0.421875,0.4296875,
    0.4375,0.4453125,0.453125,0.4609375,0.46875,0.4765625,0.484375,0.4921875,0.5,0.5078125,0.515625,
    0.5234375,0.53125,0.5390625,0.546875,0.5546875,0.5634765625,0.5712890625,0.5791015625,0.5869140625,
    0.5947265625,0.6025390625,0.6103515625,0.6181640625,0.626953125,0.634765625,0.642578125,0.650390625,
    0.658203125,0.666015625,0.673828125,0.681640625,0.6904296875,0.6982421875,0.7060546875,0.7138671875,
    0.7216796875,0.7294921875,0.7373046875,0.7451171875,0.75390625,0.76171875,0.76953125,0.77734375,
    0.78515625,0.79296875,0.80078125,0.80859375,0.8173828125,0.8251953125,0.8330078125,0.8408203125,
    0.8486328125,0.8564453125,0.8642578125,0.8720703125,0.880859375,0.888671875,0.896484375,0.904296875,
    0.912109375,0.919921875,0.927734375,0.935546875,0.9443359375,0.9521484375,0.9599609375,0.9677734375,
    0.9755859375,0.9833984375,0.9912109375,1]


# The owner's Fake Plastic Trees (400 00F): VCM Rotary Speaker Studio, Parameters 1-17, and the mod wheel's +60 box on
# its Speed Control (VCM Rotary Parameter 3, destination 379)
FAKE_PLASTIC_TREES = [18, 92, 0, 64, 64, 64, 64, 72, 81, 0, 64, 83, 64, 83, 30, 48, 1]


def oscs(state):
    """The SDK state's (version, {ID: value})."""
    import struct
    assert state[:5] == b"OSCS\x01"
    version, n = struct.unpack_from("<II", state, 5)
    return version, {struct.unpack_from("<I", state, 13 + 12 * i)[0]: struct.unpack_from("<d", state, 17 + 12 * i)[0] for i in range(n)}


def oscs_model(state):
    """The SDK v4 rotary state's MDL1 model ID string, or None."""
    import struct
    assert state[:5] == b"OSCS\x01"
    _, n = struct.unpack_from("<II", state, 5)
    body_len = struct.unpack_from("<I", state, 13 + 12 * n)[0]
    body = state[17 + 12 * n: 17 + 12 * n + body_len]
    if len(body) >= 6 and body[:4] == b"MDL1":
        mlen = struct.unpack_from("<H", body, 4)[0]
        return body[6: 6 + mlen].decode("utf-8")
    return None


class VcmRotary(unittest.TestCase):
    def perf(self, raw=FAKE_PLASTIC_TREES, t=0x06 * 128 + 0x42, on=1, ins_b=1, box_ratio=60, parts=1):
        ps = [fx.part(0 if i == 0 else 2, f"Part {i + 1}") for i in range(parts)]
        fx.set_values(ps[0], ("elements", 0, "osc"), "el.osc", _={"Wave Number": 493})  # a drawbar organ, played by Oscairn Organ
        fx.set_values(ps[0], ("p1",), "part.p1", _={"Insertion FX B Switch": ins_b})
        if box_ratio is not None:
            fx.set_values(ps[0], ("ctrlbox", 0), "part.ctrlbox", _={
                "Controller Set Switch": 1, "Controller Set Source": 1, "Controller Set Destination": 379,
                "Controller Set Polarity": 0, "Controller Set Ratio": 128 + box_ratio})
        perf = fx.performance(*ps)
        fx.set_values(perf["common"], ("c2",), "common.c2", _={"VCM Rotary Speaker Switch": on})
        fx.set_values(perf["common"], ("rotary",), "common.rotary", _={
            "VCM Rotary Speaker Type": t, **{f"VCM Rotary Speaker Parameter {n}": v for n, v in enumerate(raw, 1)}})
        return perf

    def convert(self, perf, plugins=None):
        rep, (doc, states), sounds, _ = fx.convert(pfm.write(perf), "x.pfm", Waves(None, None, []),
                                                   plugins or performance.Plugins(), drawbar_organ=True)
        return rep, doc, states

    def items(self, rep, block=None):
        return [(i["status"], i["param"], i["note"]) for i in rep.items + [i for p in rep.parts for i in p["items"]]
                if block is None or i["block"] == block]

    def test_the_owner_s_values_map_to_the_vcm_model(self):
        values, clamped = effects.vcm_rotary(FAKE_PLASTIC_TREES)
        self.assertEqual(clamped, [])
        want = {1: 2, 2: 1, 24: 0, 25: 0, 13: 400.0, 14: 0.7, 15: 0.7, 16: 0.42, 19: 1.0, 20: 0.0, 22: 1.0, 23: 1.0,
                5: 45.4 / 60, 6: 413.8 / 60, 9: 44.8 / 60, 10: 373.5 / 60,  # Speeds 64 (tables #65-68)
                7: 1 / (0.56 * 1.30), 8: 1 / (0.919 * 1.30), 11: 1 / 0.12, 12: 1 / 0.228,  # 83 is x1.30, 64 x1.00
                3: (81 / 127) ** 2, 4: 0.7071067811865476 * (72 / 127) ** 2, 17: 90, 18: 92 / 127, 21: 18 / 127,
                26: 20 * math.log10(32 / 30048)}  # Background Noise Level 48 on: the level table's 32 against its 30048 at 127
        self.assertEqual(set(values), set(want))
        for k, v in want.items():
            self.assertAlmostEqual(values[k], v, msg=k)
        # Speed Control 1 is Stop, 2 Fast; the hidden old control agrees
        self.assertEqual([effects.vcm_rotary([0, 0, s] + [64] * 14)[0][k] for s in (1, 2) for k in (24, 25, 2)], [0, 1, 0, 1, 0, 2])

    def test_the_tables_ends(self):
        self.assertEqual((effects.VCM_ROTOR_SLOW_RPM[1], effects.VCM_HORN_SLOW_RPM[127], effects.VCM_ROTOR_FAST_RPM[0],
                          effects.VCM_HORN_FAST_RPM[126]), (22.7, 89.6, 189.3, 817.6))
        self.assertEqual((effects.vcm_multiplier(14), effects.vcm_multiplier(64), effects.vcm_multiplier(127)), (0.21, 1.0, 2.0))

    def test_it_goes_last_in_part_1_with_its_wheel_box(self):
        rep, doc, states = self.convert(self.perf(parts=2))
        by_key = {n["key"]: n for n in doc["nodes"]}
        chain = doc["parts"][0]["chain"]
        self.assertEqual(by_key[chain[-1]]["plugin"]["id"], effects.ROTARY)
        self.assertEqual(by_key[chain[-1]]["role"], "insertion-b")
        self.assertNotIn(effects.ROTARY, [by_key[k]["plugin"]["id"] for k in doc["parts"][1]["chain"]])
        version, values = oscs(states[chain[-1]].state)
        self.assertEqual((version, values[1], values[24], values[25]), (4, 2.0, 0.0, 0.0))
        self.assertEqual(oscs_model(states[chain[-1]].state), "org.oscairn.rotary.yamaha-vcm-studio")
        # the wheel: Speed and Stop as tables over its travel; +60 from Slow: Stop from wheel 46, Fast from 91
        (wheel,) = [c for c in doc["controls"] if c["name"] == "Mod Wheel"]
        speed, stop = wheel["targets"]
        self.assertEqual((speed["param"], stop["param"], speed["node"], speed["relative"]), (24, 25, chain[-1], False))
        state = [2 if speed["curve"]["points"][v] else 1 if stop["curve"]["points"][v] else 0 for v in range(128)]
        self.assertEqual((state.index(1), state.index(2), state[127]), (46, 91, 2))
        self.assertAlmostEqual(values[26], 20 * math.log10(32 / 30048))
        self.assertEqual(self.items(rep, "common.rotary"), [])

    def test_it_takes_insertion_b_s_slot(self):
        # measured: while the VCM Rotary is on, Part 1's Insertion B (here Rotary A, the owner's Fake Plastic Trees has it)
        # is not heard; Insertion A stays before it, and B to A puts it first
        perf = self.perf(box_ratio=None)
        ins(perf["parts"][0], 1, effects.ROTARY_SPEAKER_1)
        ins(perf["parts"][0], 0, effects.VCM_EQ_501)
        rep, doc, _ = self.convert(perf)
        by_key = {n["key"]: n for n in doc["nodes"]}
        self.assertEqual([by_key[k]["plugin"]["id"] for k in doc["parts"][0]["chain"][1:]], [effects.EQ, effects.ROTARY])
        self.assertIn(("dropped", "(block)", "Part 1's Insertion B plays the VCM Rotary, not its own type; "
                       "1 values away from defaults, e.g. Insertion-B Type"), self.items(rep, "part.ins.1"))
        fx.set_values(perf["parts"][0], ("p3",), "part.p3", _={"Insertion Connection Type": 2})
        _, doc, _ = self.convert(perf)
        by_key = {n["key"]: n for n in doc["nodes"]}
        self.assertEqual([by_key[k]["plugin"]["id"] for k in doc["parts"][0]["chain"][1:]], [effects.ROTARY, effects.EQ])

    def test_its_boxes_reach_it_from_every_engine(self):
        # Speed Control (Speed and Stop), Horn Level and Drive: the same targets whichever engine plays Part 1, none in its sound
        with tempfile.TemporaryDirectory() as tmp:
            waves = Waves(preset=fx.write_waves(tmp, 6))
            for engine, plugin_id in ((0, pcm.PLUGIN_ID), (2, fm2.PLUGIN_ID), (3, va.PLUGIN_ID)):
                with self.subTest(plugin_id):
                    perf = self.perf(box_ratio=None)
                    p = perf["parts"][0] = fx.part(engine)
                    if engine == 0:
                        fx.set_values(p, ("elements", 0, "osc"), "el.osc", _={"Wave Number": 6})
                    fx.set_values(p, ("p1",), "part.p1", _={"Insertion FX B Switch": 1})
                    for k, (src, dst, ratio) in enumerate(((1, 379, 60), (controls.KNOB_FIRST, 385, -64), (controls.KNOB_FIRST + 1, 377, 64))):
                        fx.set_values(p, ("ctrlbox", k), "part.ctrlbox", _={
                            "Controller Set Switch": 1, "Controller Set Source": src, "Controller Set Destination": dst,
                            "Controller Set Polarity": 0, "Controller Set Ratio": 128 + ratio})
                    sounds = []
                    cover = lambda text, store=None: sounds.append(text) or []  # noqa: E731
                    rep, (doc, _), _, _ = fx.convert(pfm.write(perf), "x.pfm", waves, performance.Plugins(), pcm_packs=fx.FakePacks(),
                                                     va_coverage=cover, pcm_coverage=cover, fm2_coverage=cover)
                    chain = doc["parts"][0]["chain"]
                    ids = {n["key"]: n["plugin"]["id"] for n in doc["nodes"]}
                    self.assertEqual((ids[chain[0]], ids[chain[-1]]), (plugin_id, effects.ROTARY))
                    targets = {c["name"]: c["targets"] for c in doc["controls"]}
                    self.assertEqual({name: [(t["node"], t["param"], t["relative"]) for t in ts] for name, ts in targets.items()},
                                     {"Mod Wheel": [(chain[-1], 24, False), (chain[-1], 25, False)],
                                      "Assign 1": [(chain[-1], 3, False)], "Assign 2": [(chain[-1], 21, False)]})
                    speed, stop = (t["curve"]["points"] for t in targets["Mod Wheel"])
                    self.assertEqual((speed, stop), ([float(v >= 91) for v in range(128)], [float(46 <= v < 91) for v in range(128)]))
                    self.assertEqual(self.items(rep, "part.ctrlbox[1]"), [])
                    self.assertTrue(sounds)
                    self.assertNotRegex(sounds[0], r"box1_dst|Box1ControllerSetSwitch")

    def test_the_wheel_at_plus_63_splits_into_thirds_as_measured(self):
        # measured (oscairn/effects data/measurements/vcm-rotary): stored Slow, +63: Slow at 39, Stop at 47 and 79, Fast at 87
        _, doc, _ = self.convert(self.perf(box_ratio=63))
        speed, stop = [c for c in doc["controls"] if c["name"] == "Mod Wheel"][0]["targets"]
        state = [2 if speed["curve"]["points"][v] else 1 if stop["curve"]["points"][v] else 0 for v in range(128)]
        self.assertEqual([state[v] for v in (39, 47, 79, 87)], [0, 1, 1, 2])

    def test_it_is_left_out_with_insertion_b_off_or_unpublished(self):
        rep, doc, _ = self.convert(self.perf(ins_b=0))
        self.assertNotIn(effects.ROTARY, [n["plugin"]["id"] for n in doc["nodes"]])
        self.assertIn(("dropped", "VCM Rotary Speaker Type", "the VCM Rotary plays only while Part 1's Insertion B switch is "
                       "on (measured), and it is off"), self.items(rep))
        self.assertIn(("dropped", "Controller Set Destination", "VCM Rotary Parameter 3: the VCM Rotary plays only while Part 1's "
                       "Insertion B switch is on (measured), and it is off"), self.items(rep, "part.ctrlbox[1]"))

        class Unpublished(performance.Plugins):
            def available(self, plugin_id):
                return plugin_id != effects.ROTARY
        rep, doc, _ = self.convert(self.perf(), Unpublished())
        self.assertNotIn(effects.ROTARY, [n["plugin"]["id"] for n in doc["nodes"]])
        self.assertIn(("dropped", "VCM Rotary Speaker Type", f"{effects.ROTARY} is not published yet (a local build with "
                       "--plugin-dir includes it)"), self.items(rep))

    def test_a_repository_without_the_rotary_leaves_it_out(self):
        class Repository:
            def find(self, plugin_id, pinned=None, newest=False):
                raise published.NotPublished(f"{plugin_id}: no release holds it")
        plugins = published.Plugins(Repository())
        self.assertFalse(plugins.available(effects.ROTARY))

    def test_each_type_takes_its_own_model(self):
        for t, model, model_id in (
            (0x06 * 128 + 0x40, 3, "org.oscairn.rotary.yamaha-vcm-classic"),
            (0x06 * 128 + 0x41, 4, "org.oscairn.rotary.yamaha-vcm-overdrive"),
            (0x06 * 128 + 0x42, 2, "org.oscairn.rotary.yamaha-vcm-studio"),
        ):
            rep, doc, states = self.convert(self.perf(t=t))
            (key,) = [n["key"] for n in doc["nodes"] if n["plugin"]["id"] == effects.ROTARY]
            self.assertEqual(oscs(states[key].state)[1][1], model)
            self.assertEqual(oscs_model(states[key].state), model_id)
            self.assertEqual(self.items(rep, "common.rotary"), [])

    def test_the_background_noise_follows_the_level_table(self):
        # measured (oscairn/effects data/measurements/vcm-rotary-gaps): -95.1 dBFS at 48, -58.9 at 96, -35.7 at 127 (Stop)
        self.assertEqual([round(effects.vcm_noise_db(v, 1), 2) for v in (1, 48, 64, 96, 127)], [-89.56, -59.45, -47.41, -23.33, 0.0])
        self.assertEqual(effects.vcm_noise_db(127, 0), -120.0)

    def speed(self, stored, ratio, bipolar=0):
        """The Speed Control states (0 Slow, 1 Stop, 2 Fast) over the wheel's 128 values with one box on it."""
        raw = list(FAKE_PLASTIC_TREES)
        raw[2] = stored
        perf = self.perf(raw=raw, box_ratio=ratio)
        fx.set_values(perf["parts"][0], ("ctrlbox", 0), "part.ctrlbox", _={"Controller Set Polarity": bipolar})
        _, doc, _ = self.convert(perf)
        speed, stop = [c for c in doc["controls"] if c["name"] == "Mod Wheel"][0]["targets"]
        return [2 if speed["curve"]["points"][v] else 1 if stop["curve"]["points"][v] else 0 for v in range(128)]

    def test_the_speed_box_at_every_measured_ratio(self):
        # box_speed_* (the wheel up in steps of 4 every 2.5 s): each change falls between the last step that held the old
        # state and the first that took the new one. (stored, ratio, bipolar, [(state, after step, by step)])
        for stored, ratio, bipolar, changes in ((0, 127, 0, [(1, 20, 24), (2, 40, 44)]), (0, 64, 0, [(1, 40, 44), (2, 84, 88)]),
                                                (0, 32, 0, [(1, 84, 88)]), (0, 60, 0, [(1, 44, 48), (2, 88, 92)]),
                                                (2, -48, 0, [(1, 56, 60), (0, 112, 116)]), (1, 64, 1, [(1, 20, 24), (2, 104, 108)])):
            states = self.speed(stored, ratio, bipolar)
            for state, after, by in changes:
                first = next(v for v in range(128) if states[v] == state and (state != stored or v > 0))
                self.assertTrue(after < first <= by, f"{stored} {ratio:+d}{' bipolar' if bipolar else ''}: state {state} from {first}")
        self.assertEqual(self.speed(0, 32)[127], 1)  # +32 never reaches Fast

    def box(self, dst, ratio, bipolar=0, raw=FAKE_PLASTIC_TREES):
        perf = self.perf(raw=raw, box_ratio=None)
        fx.set_values(perf["parts"][0], ("ctrlbox", 0), "part.ctrlbox", _={
            "Controller Set Switch": 1, "Controller Set Source": 1, "Controller Set Destination": dst,
            "Controller Set Polarity": bipolar, "Controller Set Ratio": 128 + ratio})
        rep, doc, states = self.convert(perf)
        (target,) = [c for c in doc["controls"] if c["name"] == "Mod Wheel"][0]["targets"]
        return target, rep, doc, states

    def test_a_box_on_another_parameter_moves_it_as_measured(self):
        # box_hlvl_* (Horn Level 78, the wheel in steps of 8): the effective level at wheel values, its law (v / 127)^2
        raw = list(FAKE_PLASTIC_TREES)
        raw[8] = 78
        for ratio, bipolar, points in ((32, 0, [(0, 78), (64, 110), (104, 127)]), (64, 1, [(0, 14), (8, 22), (64, 78), (112, 126)]),
                                       (-64, 0, [(64, 14), (72, 6), (80, 0)]), (127, 0, [(8, 94), (24, 126)])):
            target, rep, _, _ = self.box(385, ratio, bipolar, raw)
            self.assertEqual((target["param"], target["relative"]), (3, False))
            for v, level in points:
                self.assertAlmostEqual(target["curve"]["points"][v], (level / 127) ** 2, msg=f"{ratio} {v}")
        # box_drive_p64 (Drive 0, +64): the 220 Hz level at each step is the drive grid's at v = the wheel value
        target, _, _, _ = self.box(377, 64, 0, [0] + FAKE_PLASTIC_TREES[1:])
        self.assertEqual(target["param"], 21)
        self.assertEqual([round(target["curve"]["points"][v] * 127) for v in (24, 64, 96, 127)], [24, 64, 96, 127])
        # box_noise_p32 (Background Noise Level 32, +32): 48 at wheel 32, 64 at 64, 96 at 127
        raw = list(FAKE_PLASTIC_TREES)
        raw[15] = 32
        target, _, _, _ = self.box(392, 32, 0, raw)
        self.assertEqual(target["param"], 26)
        self.assertEqual([round(-120 + 120 * target["curve"]["points"][v], 2) for v in (32, 64, 127)], [-59.45, -47.41, -23.33])
        # the noise switched off: a box on its level is dropped
        raw[16] = 0
        perf = self.perf(raw=raw, box_ratio=None)
        fx.set_values(perf["parts"][0], ("ctrlbox", 0), "part.ctrlbox", _={
            "Controller Set Switch": 1, "Controller Set Source": 1, "Controller Set Destination": 392, "Controller Set Ratio": 160})
        rep, _, _ = self.convert(perf)
        self.assertIn(("dropped", "Controller Set Destination", "VCM Rotary Parameter 16: VCM Rotary Parameter 16 (Background Noise "
                       "Level): the background noise is switched off"), self.items(rep, "part.ctrlbox[1]"))

    def test_a_bipolar_box_s_rest_is_in_the_state(self):
        # a knob resting at its middle holds a bipolar box at the stored value; at its top the state holds that value
        raw = list(FAKE_PLASTIC_TREES)
        raw[8] = 78
        perf = self.perf(raw=raw, box_ratio=None)
        fx.set_values(perf["parts"][0], ("p2",), "part.p2", _={"Assignable Knob 1 Value": 1023})
        fx.set_values(perf["parts"][0], ("ctrlbox", 0), "part.ctrlbox", _={
            "Controller Set Switch": 1, "Controller Set Source": controls.KNOB_FIRST, "Controller Set Destination": 385,
            "Controller Set Polarity": 1, "Controller Set Ratio": 128 + 32})
        _, doc, states = self.convert(perf)
        (key,) = [n["key"] for n in doc["nodes"] if n["plugin"]["id"] == effects.ROTARY]
        self.assertAlmostEqual(oscs(states[key].state)[1][3], (110 / 127) ** 2)  # 78 + trunc(128 x 32 / 64 x 0.5)
        self.assertEqual(oscs_model(states[key].state), "org.oscairn.rotary.yamaha-vcm-studio")


class RotarySpeakerABAndVersionGating(unittest.TestCase):
    RS1_DEFAULT = [19, 26, 91, 93, 77, 14, 49, 56, 64, 0, 24, 64, 36, 64, 30, 0]
    RS2_DEFAULT = [1, 0, 50, 64, 127, 1, 64, 0, 0, 0, 64, 64, 65, 65, 64, 64, 64, 64]

    def convert(self, perf, effects_version=None):
        versions = {effects.PACKAGE_ID: effects_version} if effects_version is not None else None
        rep, (doc, states), sounds, _ = fx.convert(
            pfm.write(perf), "x.pfm", Waves(None, None, []), performance.Plugins(versions=versions), drawbar_organ=True)
        return rep, doc, states

    def ins_perf(self, t, raw, slot=0, boxes=(), knob=None):
        p = fx.part(2, "Organ")
        ins(p, slot, t, **{str(n): v for n, v in enumerate(raw, 1)})
        for k, (src, dst, ratio, bipolar) in enumerate(boxes):
            fx.set_values(p, ("ctrlbox", k), "part.ctrlbox", _={
                "Controller Set Switch": 1, "Controller Set Source": src, "Controller Set Destination": dst,
                "Controller Set Polarity": int(bipolar), "Controller Set Ratio": 128 + ratio})
        if knob is not None:
            fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": knob})
        return fx.performance(p)

    def test_published_holds_rotary_under_effects(self):
        self.assertTrue(published.holds("org.oscairn.effects", effects.ROTARY))
        self.assertFalse(published.holds("org.oscairn.sampler", effects.ROTARY))

    def test_rotary_speaker_2_parameter_mapping(self):
        values, clamped = effects.rotary_speaker_2(self.RS2_DEFAULT)
        self.assertEqual(clamped, [])
        self.assertEqual(values[1], 6)
        self.assertEqual((values[24], values[25], values[2]), (1, 0, 2))
        self.assertAlmostEqual(values[3], 0.8)
        self.assertAlmostEqual(values[4], 0.8)
        self.assertAlmostEqual(values[9], 45.4 / 60)
        self.assertAlmostEqual(values[5], 46.1 / 60)
        self.assertAlmostEqual(values[10], 373.5 / 60)
        self.assertAlmostEqual(values[6], 413.8 / 60)
        self.assertAlmostEqual(values[7], 0.55)
        self.assertAlmostEqual(values[8], 0.65)
        self.assertAlmostEqual(values[11], 6.0)
        self.assertAlmostEqual(values[12], 3.8)
        self.assertEqual(values[13], 600.0)
        self.assertAlmostEqual(values[14], 0.7)
        self.assertAlmostEqual(values[15], 0.7)
        self.assertEqual(values[17], 90.0)
        self.assertAlmostEqual(values[18], 0.5)
        self.assertAlmostEqual(values[20], 0.0)
        self.assertAlmostEqual(values[21], 0.0)
        self.assertEqual(values[26], effects.VCM_NOISE_OFF)
        # Custom drive, tone, mic angle 180 deg, input +3 dB, mod depth 63, x2.00 accel/decel
        custom = [0, 75, 80, 1, 127, 3, 70, 63, 0, 0, 127, 127, 65, 65, 64, 64, 127, 127]
        v2, _ = effects.rotary_speaker_2(custom)
        self.assertEqual((v2[24], v2[25], v2[2]), (0, 0, 1))
        self.assertAlmostEqual(v2[21], 0.75)
        self.assertAlmostEqual(v2[18], 0.80)
        self.assertAlmostEqual(v2[3], 0.8 * (1 / 64.0) ** 2)
        self.assertAlmostEqual(v2[4], 0.8)
        self.assertEqual(v2[17], 180.0)
        self.assertAlmostEqual(v2[20], 3.0)
        self.assertAlmostEqual(v2[14], 0.7)
        self.assertAlmostEqual(v2[15], 1.0)
        # Half-output (40 log10 law) and asymmetric balance (square law)
        half = list(self.RS2_DEFAULT)
        half[3], half[4] = 96, 64
        v3, _ = effects.rotary_speaker_2(half)
        self.assertAlmostEqual(v3[3], 0.8)
        self.assertAlmostEqual(v3[4], 0.8 * ((127 - 96) / 63.0) ** 2)
        self.assertAlmostEqual(v3[20], 40 * math.log10(64 / 127.0))
        self.assertAlmostEqual(v2[7], 0.275)
        self.assertAlmostEqual(v2[8], 0.325)
        self.assertAlmostEqual(v2[11], 3.0)
        self.assertAlmostEqual(v2[12], 1.9)

    def test_version_gating_039_vs_041_vs_042(self):
        # VCM Rotary (06 42 Studio): dropped at 0.3.9, org.oscairn.rotary at 0.4.1 and 0.4.2
        vcm_perf = VcmRotary().perf(t=0x06 * 128 + 0x42)
        rep39, doc39, _ = self.convert(vcm_perf, "0.3.9")
        self.assertNotIn(effects.ROTARY, [n["plugin"]["id"] for n in doc39["nodes"]])
        for ver in ("0.4.1", "0.4.2"):
            _, doc, states = self.convert(vcm_perf, ver)
            (key,) = [n["key"] for n in doc["nodes"] if n["plugin"]["id"] == effects.ROTARY]
            self.assertEqual(oscs(states[key].state)[0], 4)
            self.assertEqual(oscs_model(states[key].state), "org.oscairn.rotary.yamaha-vcm-studio")

        # Rotary Speaker 1 (06 20): tremolo-rotary at every version, its EQ gains (-3 and +5 dB here) converted
        raw = list(self.RS1_DEFAULT)
        raw[11], raw[13] = 61, 69
        rs1_perf = self.ins_perf(effects.ROTARY_SPEAKER_1, raw)
        for ver in ("0.3.9", "0.4.1", "0.4.2", "0.7.5"):
            rep, doc, states = self.convert(rs1_perf, ver)
            self.assertNotIn(effects.ROTARY, [n["plugin"]["id"] for n in doc["nodes"]])
            (key,) = [n["key"] for n in doc["nodes"] if n["plugin"]["id"] == effects.TREMOLO_ROTARY]
            self.assertFalse([i for i in rep.parts[0]["items"] if i["block"] == "part.ins.0"])
            state = states[key].state
            values = oscs(state)[1] if isinstance(state, bytes) else {int(k): float(v) for k, v in (ln.split("=") for ln in state.splitlines()[1:])}
            self.assertEqual((values[267], values[269]), (-3, 5))

        # Rotary Speaker 2 (06 30): dropped at 0.3.9 and 0.4.1, org.oscairn.rotary at 0.4.2
        rs2_perf = self.ins_perf(effects.ROTARY_SPEAKER_2, self.RS2_DEFAULT)
        for ver in ("0.3.9", "0.4.1"):
            _, doc, _ = self.convert(rs2_perf, ver)
            self.assertNotIn(effects.ROTARY, [n["plugin"]["id"] for n in doc["nodes"]])
        _, doc42, states42 = self.convert(rs2_perf, "0.4.2")
        (key,) = [n["key"] for n in doc42["nodes"] if n["plugin"]["id"] == effects.ROTARY]
        self.assertEqual(oscs(states42[key].state)[0], 4)
        self.assertEqual(oscs(states42[key].state)[1][1], 6.0)
        self.assertEqual(oscs_model(states42[key].state), "org.oscairn.rotary.yamaha-rotary-speaker-2")

    def test_rotary_ab_boxes_and_rest_state_preserve_model_id(self):
        # RS1 Speed Control box (p16 -> Rotary A's Speed, 256) at 0.7.5
        perf1 = self.ins_perf(effects.ROTARY_SPEAKER_1, self.RS1_DEFAULT, boxes=((1, 16, 64, False),))
        _, doc1, states1 = self.convert(perf1, "0.7.5")
        (key1,) = [n["key"] for n in doc1["nodes"] if n["plugin"]["id"] == effects.TREMOLO_ROTARY]
        (wheel,) = [c for c in doc1["controls"] if c["name"] == "Mod Wheel"]
        self.assertEqual((wheel["targets"][0]["node"], wheel["targets"][0]["param"]), (key1, 256))
        self.assertIn(b"org.oscairn.rotary.yamaha-rotary-speaker-1", states1[key1].state)

        # RS2 Speed Control (p1 -> param 24) and Drive (p2 -> param 21) with bipolar knob at top
        raw2 = list(self.RS2_DEFAULT)
        raw2[1] = 40  # Drive 0.4
        perf2 = self.ins_perf(effects.ROTARY_SPEAKER_2, raw2, boxes=((1, 1, 64, False), (8, 2, 32, True)), knob=1023)
        _, doc2, states2 = self.convert(perf2, "0.4.2")
        (key2,) = [n["key"] for n in doc2["nodes"] if n["plugin"]["id"] == effects.ROTARY]
        by_name = {c["name"]: c["targets"][0] for c in doc2["controls"]}
        self.assertEqual((by_name["Mod Wheel"]["node"], by_name["Mod Wheel"]["param"]), (key2, 24))
        self.assertEqual((by_name["Assign 1"]["node"], by_name["Assign 1"]["param"]), (key2, 21))
        self.assertAlmostEqual(oscs(states2[key2].state)[1][21], 0.65)
        self.assertEqual(oscs_model(states2[key2].state), "org.oscairn.rotary.yamaha-rotary-speaker-2")

    def test_rotary_speaker_2_speed_turns_where_the_reference_does(self):
        # measured on the reference (the wheel held, the horn's rate read): +64 from slow is fast from wheel 64, +60 from 69, +127 from
        # 32, and -60 from fast is slow from 69
        for stored, ratio, turns in ((0, 64, 64), (0, 60, 69), (0, 127, 32), (1, -60, 69)):
            raw = [stored, *self.RS2_DEFAULT[1:]]
            _, doc, states = self.convert(self.ins_perf(effects.ROTARY_SPEAKER_2, raw, boxes=((1, 1, ratio, False),)), "0.4.2")
            ((t,),) = [c["targets"] for c in doc["controls"] if c["name"] == "Mod Wheel"]
            self.assertEqual((t["param"], t["base"]), (24, stored))
            fast = [math.floor(min(1, max(0, stored + (t["end"] - 0.5) * x)) + 0.5) for x in t["curve"]["points"]]
            self.assertEqual(fast, [stored] * turns + [1 - stored] * (128 - turns), (stored, ratio))

    def test_rotary_ab_in_variation_and_master_effect_at_042(self):
        perf = fx.performance(fx.part(2, "Organ"))
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Variation Switch": 1, "Master Effect Switch": 1})
        fx.set_values(perf["common"], ("variation",), "common.variation", _={
            "Variation Type": effects.ROTARY_SPEAKER_1,
            **{f"Variation Parameter {n}": v for n, v in enumerate(self.RS1_DEFAULT, 1)}})
        fx.set_values(perf["common"], ("mfx",), "common.mfx", _={
            "Master Effect Type": effects.ROTARY_SPEAKER_2,
            **{f"Master Effect Parameter {n}": v for n, v in enumerate(self.RS2_DEFAULT, 1)}})
        _, doc, states = self.convert(perf, "0.4.2")
        rotaries = {n["role"]: n["key"] for n in doc["nodes"] if n["plugin"]["id"] in (effects.ROTARY, effects.TREMOLO_ROTARY)}
        self.assertEqual(set(rotaries), {"variation", "master-effect"})
        self.assertEqual(effects.plugin_of(states[rotaries["variation"]].state), effects.TREMOLO_ROTARY)
        self.assertEqual(oscs_model(states[rotaries["master-effect"]].state), "org.oscairn.rotary.yamaha-rotary-speaker-2")


@unittest.skipUnless(os.path.isdir(cli_factory := "/Library/Audio/Plug-Ins/Components/Expanded Softsynth Plugin for MONTAGE M.component/"
                                                   "Contents/Resources/contents/performance"), "the instrument plugin is not installed")
class VcmRotaryRealPerformances(unittest.TestCase):
    """Real Performances that use the VCM Rotary: factory 3F016D (VCM Rotary Speaker Studio) and, when the user folder holds
    them, the user's own (the owner's Fake Plastic Trees, Letdown 1 and 2, fpt 2)."""

    def check(self, path):
        with open(path, "rb") as f:
            data = f.read()
        perf = pfm.read(data)
        c2 = pfm.decode(perf["common"]["c2"], "common.c2")
        r = pfm.decode(perf["common"]["rotary"], "common.rotary")
        with tempfile.TemporaryDirectory() as tmp:
            waves = Waves(preset=fx.write_waves(tmp, 6))
            one = waves.regions(0, 6)
            waves.regions = lambda select, number: one  # every waveform is the same short sample
            rep, (doc, states), _, _ = fx.convert(data, path, waves, performance.Plugins(), pcm_packs=fx.FakePacks())
        rot = [k for k in doc["parts"][0]["chain"] if next(n for n in doc["nodes"] if n["key"] == k)["plugin"]["id"] == effects.ROTARY]
        p1 = pfm.decode(perf["parts"][0]["p1"], "part.p1")
        if not (c2["VCM Rotary Speaker Switch"] and p1["Insertion FX B Switch"]):
            self.assertEqual(rot, [])
            return False
        self.assertEqual(len(rot), 1)  # in Insertion B's slot, whatever B held
        self.assertEqual(next(n for n in doc["nodes"] if n["key"] == rot[0])["role"], "insertion-b")
        self.assertEqual(sum(next(n for n in doc["nodes"] if n["key"] == k).get("role") == "insertion-b" for k in doc["parts"][0]["chain"]), 1)
        _, values = oscs(states[rot[0]].state)
        raw = [r[f"VCM Rotary Speaker Parameter {n}"] for n in range(1, 18)]
        self.assertEqual(values, {k: float(v) for k, v in effects.vcm_rotary(raw)[0].items()})
        self.assertEqual(values[1], 2)
        return True

    def test_factory_3f016d(self):
        self.assertTrue(self.check(os.path.join(cli_factory, "3F016D-Performance.pfm")))

    def test_the_user_s_own(self):
        user = "/Library/Yamaha/Expanded Softsynth Plugin for MONTAGE M/contents/current/performance"
        if not os.path.isdir(user):
            self.skipTest("no user performances here")
        found = 0
        for f in sorted(os.listdir(user)):
            if f.endswith(".pfm"):
                with open(os.path.join(user, f), "rb") as fh:
                    perf = pfm.read(fh.read())
                if pfm.decode(perf["common"]["c2"], "common.c2")["VCM Rotary Speaker Switch"]:
                    found += self.check(os.path.join(user, f))
        if not found:
            self.skipTest("no user performance plays the VCM Rotary")


class Rfc52ModelDependenciesAndModeSplit(unittest.TestCase):
    """RFC 0052 model item dependencies and effects >= 0.5.0 Mode -> Type + Model (MDL2)."""

    def _convert(self, perf, versions=None, **kw):
        plugins = performance.Plugins(versions=versions or {})
        return fx.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), plugins, **kw)

    def test_all_yamaha_effect_modes_map_to_type_model_item_type_and_picker(self):
        # Complete mapping of all 28 multi-mode Yamaha effects matching oscairn/effects plugin/src/modes.rs
        # plus the 5 Yamaha rotary models in org.oscairn.rotary (32 distinct Yamaha effect models total).
        expected = {
            # Reverb (7 Yamaha modes; Types 0 Hall, 1 Room, 2 Plate)
            (effects.REVERB, effects.HALL_A): (0, "org.oscairn.reverb.yamaha-rev-x-hall", "org.oscairn.effects.reverb-model", "model"),
            (effects.REVERB, effects.HALL_B): (0, "org.oscairn.reverb.yamaha-spx-hall", "org.oscairn.effects.reverb-model", "model"),
            (effects.REVERB, effects.STAGE_A): (0, "org.oscairn.reverb.yamaha-spx-stage", "org.oscairn.effects.reverb-model", "model"),
            (effects.REVERB, effects.HALL_C): (0, "org.oscairn.reverb.yamaha-r3-hall", "org.oscairn.effects.reverb-model", "model"),
            (effects.REVERB, effects.HD_HALL): (0, "org.oscairn.reverb.yamaha-hd-hall", "org.oscairn.effects.reverb-model", "model"),
            (effects.REVERB, effects.HD_ROOM): (1, "org.oscairn.reverb.yamaha-hd-room", "org.oscairn.effects.reverb-model", "model"),
            (effects.REVERB, effects.HD_PLATE): (2, "org.oscairn.reverb.yamaha-hd-plate", "org.oscairn.effects.reverb-model", "model"),
            # Delay (6 Yamaha modes; Types 0 Cross, 1 Stereo, 2 LCR, 3 Mono)
            (effects.DELAY, effects.TEMPO_CROSS): (0, "org.oscairn.delay.yamaha-tempo-cross-delay", "org.oscairn.effects.delay-model", "model"),
            (effects.DELAY, effects.CROSS): (0, "org.oscairn.delay.yamaha-cross-delay", "org.oscairn.effects.delay-model", "model"),
            (effects.DELAY, effects.TEMPO_STEREO): (1, "org.oscairn.delay.yamaha-tempo-delay-stereo", "org.oscairn.effects.delay-model", "model"),
            (effects.DELAY, effects.LR): (1, "org.oscairn.delay.yamaha-delay-lr", "org.oscairn.effects.delay-model", "model"),
            (effects.DELAY, effects.LCR): (2, "org.oscairn.delay.yamaha-delay-lcr", "org.oscairn.effects.delay-model", "model"),
            (effects.DELAY, effects.TEMPO_MONO): (3, "org.oscairn.delay.yamaha-tempo-delay-mono", "org.oscairn.effects.delay-model", "model"),
            # EQ (4 Yamaha modes; Type 0 Parametric EQ)
            (effects.EQ, effects.FIVE_BAND): (0, "org.oscairn.eq.yamaha-vcm-eq-501", "org.oscairn.effects.eq-model", "model"),
            (effects.EQ, effects.TWO_BAND): (0, "org.oscairn.eq.yamaha-2-band-eq", "org.oscairn.effects.eq-model", "model"),
            (effects.EQ, effects.THREE_BAND): (0, "org.oscairn.eq.yamaha-3-band-eq", "org.oscairn.effects.eq-model", "model"),
            (effects.EQ, effects.MASTER_EQ): (0, "org.oscairn.eq.yamaha-5-band-eq", "org.oscairn.effects.eq-model", "model"),
            # Dynamics (2 Yamaha modes; Type 0 Compressor)
            (effects.DYNAMICS, effects.CIRCUIT_COMPRESSOR): (0, "org.oscairn.dynamics.yamaha-vcm-compressor-376", "org.oscairn.effects.dynamics-model", "model"),
            (effects.DYNAMICS, effects.COMPRESSOR_A_MODE): (0, "org.oscairn.dynamics.yamaha-classic-compressor", "org.oscairn.effects.dynamics-model", "model"),
            # Tremolo & Rotary (3 Yamaha modes; Types 0 Rotary, 1 Auto Pan, 2 Tremolo)
            (effects.TREMOLO_ROTARY, effects.ROTARY_A): (0, "org.oscairn.rotary.yamaha-rotary-speaker-1", "org.oscairn.effects.rotary-model", "rotary"),
            (effects.TREMOLO_ROTARY, effects.AUTO_PAN_MODE): (1, "org.oscairn.tremolo.yamaha-auto-pan", "org.oscairn.effects.tremolo-model", "tremolo"),
            (effects.TREMOLO_ROTARY, effects.TREMOLO_MODE): (2, "org.oscairn.tremolo.yamaha-tremolo", "org.oscairn.effects.tremolo-model", "tremolo"),
            # Chorus (5 Yamaha modes; Types 0 Chorus, 1 Dual Modulator, 2 Detune)
            (effects.CHORUS, effects.CHORUS_A_MODE): (0, "org.oscairn.chorus.yamaha-g-chorus", "org.oscairn.effects.chorus-model", "model"),
            (effects.CHORUS, effects.CHORUS_B_MODE): (0, "org.oscairn.chorus.yamaha-spx-chorus", "org.oscairn.effects.chorus-model", "model"),
            (effects.CHORUS, effects.DUAL_MODULATOR_MODE): (1, "org.oscairn.chorus.yamaha-2-modulator", "org.oscairn.effects.chorus-model", "model"),
            (effects.CHORUS, effects.CHORUS_C_MODE): (0, "org.oscairn.chorus.yamaha-symphonic", "org.oscairn.effects.chorus-model", "model"),
            (effects.CHORUS, effects.ENSEMBLE_DETUNE_MODE): (2, "org.oscairn.chorus.yamaha-ensemble-detune", "org.oscairn.effects.chorus-model", "model"),
            # Amp Chain (1 Yamaha mode; Type 0 Amp)
            (effects.AMP_CHAIN_PLUGIN, effects.AMP_CHAIN_A_MODE): (0, "org.oscairn.amp.yamaha-multi-fx", "org.oscairn.effects.amp-model", "model"),
        }
        self.assertEqual(len(effects.MODE_MODELS), 28)
        self.assertEqual(set(effects.MODE_MODELS), set(expected))
        for key, (want_type, want_id, want_item_type, want_picker) in expected.items():
            et, mid, it, picker, sha = effects.MODE_MODELS[key]
            self.assertEqual((et, mid, it, picker), (want_type, want_id, want_item_type, want_picker), key)
            self.assertRegex(sha, r"^[0-9a-f]{64}$", key)
            # Round-trip state(mode_models=True) -> OSCS v2 + Type (id 2) + Mode (id 1) + MDL2 body + plugin_of
            raw = effects.state(key[0], key[1], [1.5, 2.5], mode_models=True)
            self.assertIsInstance(raw, bytes)
            ver, params = oscs(raw)
            self.assertEqual(ver, 2)
            self.assertEqual(params[1], float(key[1]))
            self.assertEqual(params[2], float(want_type))
            self.assertEqual(params[key[1] << 8 | 0], 1.5)
            self.assertEqual(params[key[1] << 8 | 1], 2.5)
            self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(raw)), (want_type, want_id, sha))
            self.assertEqual(effects.plugin_of(raw), key[0])
        # Plus the 4 rotary models used in org.oscairn.rotary (32 distinct Yamaha models total)
        self.assertEqual(len(effects.ROTARY_MODEL_SHAS), 4)
        self.assertEqual(len({v[1] for v in effects.MODE_MODELS.values()} | set(effects.ROTARY_MODEL_SHAS)), 32)
        for mid, sha in effects.ROTARY_MODEL_SHAS.items():
            self.assertRegex(sha, r"^[0-9a-f]{64}$", mid)

    def test_effects_045_vs_050_state_format_and_dependencies(self):
        # Build a Performance with all 7 multi-mode plugins + VCM Rotary (8 effect categories)
        p1 = fx.part(2, "Part1")
        fx.set_values(p1, ("p1",), "part.p1", _={"Insertion FX A Switch": 1, "Insertion FX B Switch": 1})
        fx.set_values(p1, ("ins", 0), "part.ins.0", _={"Insertion-A Type": effects.CHORUS_A})
        fx.set_values(p1, ("p3",), "part.p3", _={"3-band EQ Mid Gain": 70})  # EQ (3-band)
        p2 = fx.part(2, "Part2")
        fx.set_values(p2, ("p1",), "part.p1", _={"Insertion FX A Switch": 1, "Insertion FX B Switch": 1})
        fx.set_values(p2, ("ins", 0), "part.ins.0", _={"Insertion-A Type": effects.VCM_COMPRESSOR_376})  # Dynamics
        fx.set_values(p2, ("ins", 1), "part.ins.1", _={"Insertion-B Type": effects.TREMOLO})  # Tremolo & Rotary
        p3 = fx.part(2, "Part3")
        fx.set_values(p3, ("p1",), "part.p1", _={"Insertion FX A Switch": 1})
        fx.set_values(p3, ("ins", 0), "part.ins.0", _={"Insertion-A Type": effects.AMP_CHAIN, "Insertion-A Parameter 4": 0})
        perf = fx.performance(p1, p2, p3)
        fx.set_values(perf["common"], ("c1",), "common.c1", _={"Reverb Switch": 1, "Variation Switch": 1, "Master EQ Switch": 1})
        fx.set_values(perf["common"], ("reverb",), "common.reverb", _={"Reverb Type": effects.REVERB_01_02})  # Reverb
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": effects.DELAY_LR})  # Delay
        fx.set_values(perf["common"], ("meq",), "common.meq", _={"Master EQ Mid Gain": 70})  # Master EQ
        fx.set_values(perf["common"], ("c2",), "common.c2", _={"VCM Rotary Speaker Switch": 1})
        fx.set_values(perf["common"], ("rotary",), "common.rotary", _={"VCM Rotary Speaker Type": 0x06 * 128 + 0x40})

        # At 0.4.5: Rotary emits org.oscairn.effects.rotary-model dependency; multi-mode plugins stay text states
        _, (doc45, states45), sounds45, _ = self._convert(perf, versions={effects.PACKAGE_ID: "0.4.5"})
        self.assertEqual(effect_items(doc45), [{
            "type": "org.oscairn.effects.rotary-model",
            "id": "org.oscairn.rotary.yamaha-vcm-classic",
            "sha256": effects.ROTARY_MODEL_SHAS["org.oscairn.rotary.yamaha-vcm-classic"],
        }])
        self.assertEqual(effect_items(sounds45[0][0]), effect_items(doc45))
        for n in doc45["nodes"]:
            if n["plugin"]["id"] in effects.PACKAGE_PLUGINS and n["plugin"]["id"] != effects.ROTARY:
                self.assertIsInstance(states45[n["key"]].state, str)
                self.assertNotIn("itemChoices", n)

        # At 0.4.1 / 0.4.2: pre-RFC 0052 rotary (0.1.0) emits no model item dependency
        _, (doc41, _), _, _ = self._convert(perf, versions={effects.PACKAGE_ID: "0.4.1", effects.ROTARY: "0.1.0"})
        self.assertEqual(effect_items(doc41), [])

        # At 0.5.0: all 7 multi-mode plugins emit OSCS v2 MDL2 + itemChoices + dependencies.items
        _, (doc50, states50), sounds50, _ = self._convert(perf, versions={effects.PACKAGE_ID: "0.5.0"})
        got_pairs = [(i["type"], i["id"]) for i in effect_items(doc50)]
        expected_pairs = sorted([
            ("org.oscairn.effects.amp-model", "org.oscairn.amp.yamaha-multi-fx"),
            ("org.oscairn.effects.chorus-model", "org.oscairn.chorus.yamaha-g-chorus"),
            ("org.oscairn.effects.delay-model", "org.oscairn.delay.yamaha-delay-lr"),
            ("org.oscairn.effects.dynamics-model", "org.oscairn.dynamics.yamaha-vcm-compressor-376"),
            ("org.oscairn.effects.eq-model", "org.oscairn.eq.yamaha-3-band-eq"),
            ("org.oscairn.effects.eq-model", "org.oscairn.eq.yamaha-5-band-eq"),
            ("org.oscairn.effects.reverb-model", "org.oscairn.reverb.yamaha-spx-hall"),
            ("org.oscairn.effects.rotary-model", "org.oscairn.rotary.yamaha-vcm-classic"),
            ("org.oscairn.effects.tremolo-model", "org.oscairn.tremolo.yamaha-tremolo"),
        ])
        self.assertEqual(got_pairs, expected_pairs)
        # Check Sound 2 carries its own part's Dynamics + Tremolo model deps (sorted)
        self.assertEqual([(i["type"], i["id"]) for i in effect_items(sounds50[1][0])], [
            ("org.oscairn.effects.dynamics-model", "org.oscairn.dynamics.yamaha-vcm-compressor-376"),
            ("org.oscairn.effects.tremolo-model", "org.oscairn.tremolo.yamaha-tremolo"),
        ])
        # Verify Tremolo node uses picker "tremolo" and Type 2
        trem_node = next(n for n in doc50["nodes"] if n["plugin"]["id"] == effects.TREMOLO_ROTARY)
        self.assertEqual(trem_node["itemChoices"][0]["picker"], "tremolo")
        self.assertEqual(trem_node["itemChoices"][0]["value"], 2)
        ver, vals = oscs(states50[trem_node["key"]].state)
        self.assertEqual((ver, vals[1], vals[2]), (2, 3.0, 2.0))

    def test_instrument_model_dependencies_and_deduplication(self):
        from perfconv import fm2, pcm, va
        # VA >= 0.16.0 emits org.oscairn.va.model; < 0.16.0 does not
        va_perf = fx.performance(fx.part(3, "Lead"), fx.part(3, "Pad"))
        _, (doc_va, _), sounds_va, _ = self._convert(va_perf, versions={va.PLUGIN_ID: "0.16.0"})
        self.assertEqual(doc_va["dependencies"]["items"], [{
            "type": "org.oscairn.va.model",
            "id": "org.oscairn.va.yamaha-an-x",
            "sha256": va.MODEL_AN_X_SHA256,
        }])  # deduplicated across both VA parts
        self.assertEqual(sounds_va[0][0]["dependencies"]["items"], doc_va["dependencies"]["items"])
        _, (doc_va_old, _), _, _ = self._convert(va_perf, versions={va.PLUGIN_ID: "0.15.2"})
        self.assertEqual(doc_va_old["dependencies"]["items"], [])

        # FM >= 0.6.13 emits org.oscairn.fm.model; 0.6.12 does not
        fm_perf = fx.performance(fx.part(2, "FM1"), fx.part(2, "FM2"))
        _, (doc_fm_old, _), _, _ = self._convert(fm_perf, versions={fm2.PLUGIN_ID: "0.6.12"})
        self.assertEqual(doc_fm_old["dependencies"]["items"], [])
        _, (doc_fm, _), sounds_fm, _ = self._convert(fm_perf, versions={fm2.PLUGIN_ID: "0.6.13"})
        self.assertEqual(doc_fm["dependencies"]["items"], [{
            "type": "org.oscairn.fm.model",
            "id": "org.oscairn.fm.yamaha-fm-x",
            "sha256": fm2.MODEL_FM_X_SHA256,
        }])  # deduplicated across both FM parts
        self.assertEqual(sounds_fm[0][0]["dependencies"]["items"], doc_fm["dependencies"]["items"])

        # Sampler >= 0.12.0 emits org.oscairn.sampler.model; 0.11.3 does not
        self.assertEqual(pcm.model_assets("0.11.3"), [])
        self.assertEqual(pcm.model_assets("0.12.0"), [
            oscairn.model_asset("org.oscairn.sampler.model", "org.oscairn.sampler.yamaha-awm2", pcm.MODEL_AWM2_SHA256)
        ])

    def test_mdl2_controller_box_rest_state_preserves_body(self):
        p = fx.part(2, "Keys")
        fx.set_values(p, ("p1",), "part.p1", _={"Insertion FX A Switch": 1})
        fx.set_values(p, ("ins", 0), "part.ins.0", _={"Insertion-A Type": effects.DELAY_LR, "Insertion-A Parameter 10": 64})
        fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", _={
            "Controller Set Switch": 1, "Controller Set Source": 8,  # Assignable Knob 1
            "Controller Set Destination": 291,  # Insertion-A Parameter 10 (Dry/Wet)
            "Controller Set Ratio": 128 + 32, "Controller Set Polarity": 1,
        })
        fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": 1023})
        perf = fx.performance(p)
        _, (doc, states), _, _ = self._convert(perf, versions={effects.PACKAGE_ID: "0.5.0"})
        dly_node = next(n for n in doc["nodes"] if n["plugin"]["id"] == effects.DELAY)
        raw = states[dly_node["key"]].state
        ver, vals = oscs(raw)
        self.assertEqual((ver, vals[1], vals[2]), (2, float(effects.LR), 1.0))
        self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(raw)),
                         (1, "org.oscairn.delay.yamaha-delay-lr", effects.MODE_MODELS[(effects.DELAY, effects.LR)][4]))


class TypesWithoutAMode(unittest.TestCase):
    """Multi-band Comp, Jazz Combo and the two Analog Delays: effects >= 0.6.0 (oscairn/effects#70)."""

    MB = [16, 90, 3, 41, 15, 84, 3, 40, 4, 84, 3, 40, 52, 96, 6, 79]
    JC = [50, 60, 0, 100, 45, 40, 70, 0, 84, 0, 8, 1, 1, 2, 75, 50]
    AD = [64, 70, 127, 2, 0, 0, 0, 0, 0, 64, 0, 0, 0, 0, 0, 0]
    AMP, DYN, DLY = "org.oscairn.effects.amp-model", "org.oscairn.effects.dynamics-model", "org.oscairn.effects.delay-model"
    # type: (raw, plugin, parameter set, Type, model, item type, values, node name)
    CASES = {
        effects.MULTI_BAND_COMP: (MB, effects.DYNAMICS, 3, 1, "org.oscairn.dynamics.yamaha-multi-band-comp", DYN,
                                  [26, -37, 3, 4, 23, -43, 3, 3, 5, -43, 3, 3, 315, 4000, 65], "Multi-band Comp"),
        effects.JAZZ_COMBO: (JC, effects.AMP_CHAIN_PLUGIN, 2, 1, "org.oscairn.amp.yamaha-jazz-combo", AMP,
                             [5, 6, 0, 10, 4.5, 4, 7, 8, 1, 1, 2, 7.5, 5, 84], "Jazz Combo"),
        effects.ANALOG_DELAY_RETRO: (AD, effects.DELAY, 7, 4, "org.oscairn.delay.yamaha-analog-delay-retro", DLY,
                                     [143.4, 70, 127, 2, 0], "Analog Delay Retro"),
        effects.ANALOG_DELAY_MODERN: (AD, effects.DELAY, 7, 4, "org.oscairn.delay.yamaha-analog-delay-modern", DLY,
                                      [226.3, 70, 127, 2, 0], "Analog Delay Modern"),
    }

    def convert(self, perf, version="0.6.0"):
        rep, (doc, states), sounds, _ = fx.convert(
            pfm.write(perf), "x.pfm", Waves(None, None, []),
            performance.Plugins(versions={effects.PACKAGE_ID: version} if version else None))
        return rep, doc, states, sounds

    def insertion(self, t, raw, box=None, knob=0, side_chain=127):
        p = fx.part(2, "Lead")
        ins(p, 0, t, **{str(n): v for n, v in enumerate(raw, 1)})
        fx.set_values(p, ("p3",), "part.p3", _={"Insertion-A Side Chain Part": side_chain})
        if box:
            fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", _={
                "Controller Set Switch": 1, "Controller Set Source": 8, "Controller Set Destination": box, "Controller Set Ratio": 128 + 32})
            fx.set_values(p, ("p2",), "part.p2", _={"Assignable Knob 1 Value": knob})
        return fx.performance(p)

    def bus(self, kind, t, raw):
        perf = fx.performance(fx.part(2, "Lead"))
        fx.set_values(perf["common"], ("c1",), "common.c1", _={f"{kind} Switch": 1})
        block = {"Reverb": "reverb", "Variation": "variation", "Master Effect": "mfx"}[kind]
        fx.set_values(perf["common"], (block,), f"common.{block}", _={
            f"{kind} Type": t, **{f"{kind} Parameter {n}": v for n, v in enumerate(raw, 1)}})
        return perf

    def test_each_insertion_is_its_type_and_model_at_060(self):
        for t, (raw, plugin, pset, type_, model, item_type, values, name) in self.CASES.items():
            with self.subTest(name):
                _, doc, states, sounds = self.convert(self.insertion(t, raw))
                (node,) = [n for n in doc["nodes"] if n.get("role") == "insertion-a"]
                self.assertEqual((node["plugin"]["id"], node["name"]), (plugin, name))
                state = states[node["key"]].state
                version, params = oscs(state)
                # the Type, no legacy Mode (1), and the parameter set
                self.assertEqual((version, params), (2, {2: float(type_), **{pset << 8 | i: float(v) for i, v in enumerate(values)}}))
                sha = effects.TYPE_MODELS[t][-1]
                self.assertRegex(sha, r"^[0-9a-f]{64}$")
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                self.assertEqual(effects.plugin_of(state), plugin)
                self.assertEqual(node["itemChoices"], [{"picker": "model", "value": type_, "type": item_type, "id": model, "sha256": sha}])
                self.assertEqual(node["assets"], [oscairn.model_asset(item_type, model, sha)])
                item = {"type": item_type, "id": model, "sha256": sha}
                self.assertIn(item, doc["dependencies"]["items"])  # beside those of the Performance's default buses
                self.assertEqual(effect_items(sounds[0][0]), [item])

    def test_before_060_they_stay_not_built(self):
        for t, (raw, *_) in self.CASES.items():
            for version in (None, "0.4.5", "0.5.1", "0.5.9"):
                with self.subTest(t=effects.type_name(t), version=version):
                    rep, doc, _, _ = self.convert(self.insertion(t, raw, box=1), version)
                    self.assertFalse([n for n in doc["nodes"] if n.get("role") == "insertion-a"])
                    self.assertNotIn(self.CASES[t][4], [i["id"] for i in doc["dependencies"]["items"]])
                    self.assertFalse([c for c in doc["controls"] if c["targets"]])
                    self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                        for i in rep.parts[0]["items"]))
                    for switch, role in (("Variation", "variation"), ("Master Effect", "master-effect")):
                        _, doc, _, _ = self.convert(self.bus(switch, t, raw), version)
                        self.assertFalse([n for n in doc["nodes"] if n.get("role") == role])

    def test_a_060_rotary_beside_an_older_delay_does_not_open_them(self):
        class Mixed(performance.Plugins):
            def package_version(self, plugin_id):
                return "0.5.2" if plugin_id == effects.DELAY else "0.6.0"
        _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(effects.ANALOG_DELAY_RETRO, self.AD)), "x.pfm",
                                       Waves(None, None, []), Mixed())
        self.assertFalse([n for n in doc["nodes"] if n.get("role") == "insertion-a"])

    def test_multiband_laws(self):
        law = effects.BUILT[effects.MULTI_BAND_COMP][3]
        self.assertEqual(law([0, 73, 0, 0] * 3 + [0, 0, 0, 0]), ([1, -54, 1.0, -90] * 3 + [16, 16, 10], []))
        self.assertEqual(law([29, 121, 7, 55] * 3 + [124, 124, 23, 0]), ([200, -6, 20.0, 18] * 3 + [20000, 20000, 3000], []))
        self.assertEqual([effects.multiband_gain_db(i) for i in (1, 2, 12, 13, 14, 37)], [-60, -57, -27, -24, -23, 0])
        self.assertEqual([effects.divide_hz(i) for i in (4, 5, 31, 32, 72, 73, 112)], [20, 21.2, 95, 100, 1000, 1060, 10000])
        self.assertEqual(law([0, 60, 0, 0] + [0, 73, 0, 0] * 2 + [0] * 4)[1], [("Low Threshold", -67)])

    def test_jazz_combo_and_analog_delay_ends(self):
        law = effects.BUILT[effects.JAZZ_COMBO][3]
        self.assertEqual(law([0] * 16), ([0] * 14, []))
        self.assertEqual(law([100] * 7 + [0, 127, 0, 10, 2, 1, 2, 100, 100]), ([10] * 7 + [10, 2, 1, 2, 10, 10, 127], []))
        for t, ends in ((effects.ANALOG_DELAY_RETRO, (25.0, 25.7, 778.5, 800.0)), (effects.ANALOG_DELAY_MODERN, (50.0, 51.2, 976.7, 1000.0))):
            law = effects.BUILT[t][3]
            self.assertEqual(tuple(law([v, 0, 0, 0] + [0] * 5 + [1])[0][0] for v in (0, 1, 126, 127)), ends)
            self.assertEqual(law([0, 127, 0, 4] + [0] * 5 + [127])[0][1:], [127, 0, 4, 63])

    def test_boxes_move_the_new_parameters_and_keep_the_model(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values, on each type
        for t, n, pid, want in ((effects.MULTI_BAND_COMP, 4, 771, 18), (effects.JAZZ_COMBO, 3, 514, 5.0), (effects.JAZZ_COMBO, 9, 525, 127),
                                (effects.ANALOG_DELAY_RETRO, 10, 1796, 63), (effects.ANALOG_DELAY_MODERN, 1, 1792, 1000.0)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                state = states[target["node"]].state
                self.assertAlmostEqual(oscs(state)[1][pid], want)
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], self.CASES[t][4])
        rep, _, _, _ = self.convert(self.insertion(effects.MULTI_BAND_COMP, self.MB, box=16))
        self.assertIn("Insertion Effect A Parameter 16: the Multi-band Comp plugin has no parameter for it", [i["note"] for i in rep.parts[0]["items"]])

    def test_what_the_models_lack_is_reported(self):
        def notes(perf, common=False):
            rep = self.convert(perf)[0]
            return [i["note"] for i in (rep.items if common else rep.parts[0]["items"]) if i["status"] == "approximated"]
        self.assertTrue(any("(parameter 16) has no target" in n for n in notes(self.insertion(effects.MULTI_BAND_COMP, self.MB, side_chain=3))))
        self.assertFalse(any("side-chain" in n for n in notes(self.insertion(effects.MULTI_BAND_COMP, self.MB))))
        for distortion, reported in ((25, False), (26, True)):
            raw = self.JC[:2] + [distortion] + self.JC[3:]
            self.assertEqual(any("likeness" in n for n in notes(self.insertion(effects.JAZZ_COMBO, raw))), reported)
        self.assertTrue(any("the repeats are a fit" in n for n in notes(self.insertion(effects.ANALOG_DELAY_RETRO, self.AD))))
        self.assertTrue(any("measured as an insertion only" in n
                            for n in notes(self.bus("Variation", effects.JAZZ_COMBO, self.JC), common=True)))

    def test_variation_and_master_effect(self):
        for t, (raw, plugin, _, _, model, *_) in self.CASES.items():
            _, doc, states, _ = self.convert(self.bus("Variation", t, raw))
            (node,) = [n for n in doc["nodes"] if n.get("role") == "variation"]
            self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(states[node["key"]].state))[1], model)
            rep, doc, _, _ = self.convert(self.bus("Master Effect", t, raw))
            master = [n["plugin"]["id"] for n in doc["nodes"] if n.get("role") == "master-effect"]
            self.assertEqual(master, [plugin] if t == effects.MULTI_BAND_COMP else [])
            self.assertEqual(any("has no Master Effect use" in i["note"] for i in rep.items), not master)
        # a stored Dry/Wet of 0 on the Variation is wet only, as on the other delays
        _, doc, states, _ = self.convert(self.bus("Variation", effects.ANALOG_DELAY_RETRO, self.AD[:9] + [0] + self.AD[10:]))
        (node,) = [n for n in doc["nodes"] if n.get("role") == "variation"]
        self.assertEqual(oscs(states[node["key"]].state)[1][1796], 63)


class ReverbsWithoutAMode(unittest.TestCase):
    """The eight reverb types from effects >= 0.6.0 (oscairn/effects#73)."""

    convert, insertion, bus = TypesWithoutAMode.convert, TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    BURST = [1, 19, 8, 3, 60, 4, 47, 0, 0, 32, 6, 3, 9, 0, 0, 0]
    # type: (raw, parameter set, Type, model, values on its own bus or as an insertion, node name, the block it is measured in)
    CASES = {
        effects.REV_X_ROOM: ([2, 10, 0, 8, 50, 19, 7, 10, 26], 10, 1, "rev-x-room", [0.5, 10, 0.1, 50, 6300, 19, 0.7, 1, 26], "REV-X Room", "Reverb"),
        effects.R3_ROOM: ([5, 10, 1, 4, 49, 0, 0, 0, 0, 0, 2, 3, 56, 8, 60], 11, 1, "r3-room",
                          [0.8, 10, 1.7, 32, 5600, 3.2, 3, -8, 0.8, -4, 63], "R3 Room", "Reverb"),
        effects.SPX_ROOM: ([5, 10, 16, 4, 49, 0, 0, 0, 0, 0, 5, 3, 64, 8, 68], 11, 1, "spx-room",
                           [0.8, 10, 25.3, 32, 5600, 8, 3, 0, 0.8, 4, 63], "SPX Room", "Reverb"),
        effects.R3_PLATE: ([23, 10, 6, 8, 49, 0, 0, 0, 0, 0, 2, 4, 64, 5, 64], 12, 2, "r3-plate",
                           [2.6, 10, 9.5, 50, 5600, 3.2, 4, 0, 0.5, 0, 63], "R3 Plate", "Reverb"),
        effects.SPACE_SIMULATOR: ([48, 6, 19, 0, 44, 33, 52, 70, 16, 0, 20, 4, 64, 7, 64, 1], 13, 6, "space-simulator",
                                  [5.5, 6, 30, 20, 3200, 31.6, 4, 0, 0.7, 0, 63, 9.1, 14.2, 19.4, 16, 1], "Space Simulator", "Reverb"),
        effects.GATED_REVERB: ([0] + BURST[1:], 14, 3, "gated-reverb", [0, 3.1, 8, 4.8, -4, 32, 4500, 6, 3, 0.9, -32], "Gated Reverb", "Insertion"),
        effects.REVERSE_REVERB: (BURST, 15, 4, "reverse-reverb", [1, 3.1, 8, 4.8, -4, 32, 4500, 6, 3, 0.9, -32], "Reverse Reverb", "Insertion"),
        effects.SHIMMER_REVERB: ([436, 569, 36, 91, 36, 117, 500, 0, 601, 0, 215, 62, 101, 83, 321, 976, 6, 628, 345, 301, 95, 279, 1, 1], 16, 5,
                                 "shimmer-reverb", [-10, 0.569, 12, -9, 12, 17, 0.5, 0, 0.601, 63, 7720, 95, 50.5, 8.4, 32.8, 0.976, 6, 0.628,
                                                    0.345, 0.301, 0.095, 696 * 44100 / 2 ** 24, 1, 1], "Shimmer Reverb", "Reverb"),
    }
    USES = {effects.SPX_ROOM: {"Reverb", "Variation", "Insertion"}, effects.GATED_REVERB: {"Variation", "Insertion"},
            effects.REVERSE_REVERB: {"Variation", "Insertion"}}  # the others: the Reverb only
    ROLE = {"Insertion": "insertion-a", "Reverb": "reverb", "Variation": "variation", "Master Effect": "master-effect"}

    def block(self, kind, t, raw):
        return self.insertion(t, raw) if kind == "Insertion" else self.bus(kind, t, raw)

    def node(self, doc, kind):
        return next((n for n in doc["nodes"] if n.get("role") == self.ROLE[kind]), None)

    def test_each_is_its_type_and_model_at_060(self):
        for t, (raw, pset, type_, model, values, name, kind) in self.CASES.items():
            with self.subTest(name):
                _, doc, states, _ = self.convert(self.block(kind, t, raw))
                node = self.node(doc, kind)
                self.assertEqual((node["plugin"]["id"], node["name"]), (effects.REVERB, name))
                state = states[node["key"]].state
                version, params = oscs(state)
                self.assertEqual((version, set(params)), (2, {2, *(pset << 8 | i for i in range(len(values)))}))  # no legacy Mode (1)
                self.assertEqual(params[2], type_)
                for i, v in enumerate(values):
                    self.assertAlmostEqual(params[pset << 8 | i], v, places=4, msg=f"parameter {pset << 8 | i}")
                item_type, model, sha = "org.oscairn.effects.reverb-model", f"org.oscairn.reverb.yamaha-{model}", effects.TYPE_MODELS[t][-1]
                self.assertRegex(sha, r"^[0-9a-f]{64}$")
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                self.assertEqual(node["itemChoices"], [{"picker": "model", "value": type_, "type": item_type, "id": model, "sha256": sha}])
                self.assertEqual(node["assets"], [oscairn.model_asset(item_type, model, sha)])
                self.assertIn({"type": item_type, "id": model, "sha256": sha}, doc["dependencies"]["items"])

    def test_before_060_they_stay_not_built(self):
        for t, (raw, _, _, model, _, name, _) in self.CASES.items():
            for version in (None, "0.4.5", "0.5.0", "0.5.2", "0.5.9"):
                for kind in self.ROLE:
                    with self.subTest(name, version=version, kind=kind):
                        rep, doc, states, _ = self.convert(self.block(kind, t, raw), version)
                        self.assertNotIn(name, [n["name"] for n in doc["nodes"]])
                        self.assertNotIn(f"org.oscairn.reverb.yamaha-{model}", [i["id"] for i in doc["dependencies"].get("items", [])])
                        items = rep.parts[0]["items"] if kind == "Insertion" else rep.items
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet") for i in items))

    def test_a_060_package_beside_an_older_reverb_does_not_open_them(self):
        class Mixed(performance.Plugins):
            def package_version(self, plugin_id):
                return "0.5.2" if plugin_id == effects.REVERB else "0.6.0"
        _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(effects.SPX_ROOM, self.CASES[effects.SPX_ROOM][0])), "x.pfm",
                                       Waves(None, None, []), Mixed())
        self.assertIsNone(self.node(doc, "Insertion"))

    def test_only_in_the_blocks_the_instrument_has_them_in(self):
        for t, (raw, *_, name, _) in self.CASES.items():
            for kind in self.ROLE:
                with self.subTest(name, kind=kind):
                    rep, doc, states, _ = self.convert(self.block(kind, t, raw))
                    built = kind in self.USES.get(t, {"Reverb"})
                    self.assertEqual(name in [n["name"] for n in doc["nodes"]], built)
                    items = rep.parts[0]["items"] if kind == "Insertion" else rep.items
                    self.assertEqual(any(f"{name}: the type has no " in i["note"] for i in items), not built)

    def test_a_bus_is_fully_wet_and_an_insertion_keeps_its_dry_wet(self):
        for t, mix in ((effects.SPX_ROOM, 2826), (effects.GATED_REVERB, 3594), (effects.REVERSE_REVERB, 3850)):
            raw = self.CASES[t][0]
            raw = raw[:9] + [40] + raw[10:]
            for kind, want in (("Variation", 63), ("Insertion", -24)):
                _, doc, states, _ = self.convert(self.block(kind, t, raw))
                self.assertEqual(oscs(states[self.node(doc, kind)["key"]].state)[1][mix], want)

    def test_law_ends(self):
        def law(t, raw):
            return effects.BUILT[t][3](raw + [0] * (24 - len(raw)))
        room = lambda i: law(effects.REV_X_ROOM, [i, 0, 0, 0, 34, 0, 1, 1])[0][0]  # noqa: E731
        self.assertEqual([room(i) for i in (0, 47, 48, 67, 68, 69)], [0.3, 5.0, 5.1, 7.0, 8, 10])
        lo, hi = [0, 0, 0, 0, 34, 0, 0, 0, 0, 1, 0, 0, 1, 1, 1, 0], [69, 10, 127, 52, 60, 104, 104, 104, 30, 127, 127, 4, 127, 10, 127, 1]
        ends = ([0.3, 0, 0.1, 20, 1000, 0.1, 0, -63, 0.1, -63, -63], [30, 10, 200, 8000, 20000, 200, 4, 63, 1, 63, 63])
        for t in (effects.R3_ROOM, effects.SPX_ROOM, effects.R3_PLATE):
            self.assertEqual((law(t, lo), law(t, hi)), ((ends[0], []), (ends[1], [])))
        self.assertEqual(law(effects.SPACE_SIMULATOR, lo), (ends[0] + [0.5, 0.5, 0.5, 0, 0], []))
        self.assertEqual(law(effects.SPACE_SIMULATOR, hi), (ends[1] + [30.2, 30.2, 30.2, 30, 1], []))
        self.assertEqual(len(effects.SPACE_METRES), 105)
        for t in (effects.GATED_REVERB, effects.REVERSE_REVERB):
            self.assertEqual(law(t, [0, 0, 0, 0, 1, 0, 34, 0, 0, 1, 0, 0, 1]), ([0, 0.1, 0, 0.1, -63, 20, 1000, 0, 0, 0.1, -63], []))
            self.assertEqual(law(t, [1, 127, 10, 127, 127, 52, 60, 0, 0, 127, 10, 3, 10]), ([1, 20, 10, 200, 63, 8000, 20000, 10, 3, 1, 63], []))
        self.assertEqual(law(effects.SHIMMER_REVERB, [0] * 9 + [1, 120, 8] + [0] * 9 + [4])[0],
                         [-60.5, 0, -24, -100, -24, -100, 0, 0, 0, -63, 500, 20, 0, 0.1, 0.1, 0, 0, 0, 0, 0, 0, 4 * 44100 / 2 ** 24, 0, 0])
        top = law(effects.SHIMMER_REVERB, [536, 990, 48, 200, 48, 200, 1000, 1000, 1000, 127, 248, 168, 1000, 280, 965, 1000, 10, 1000, 1000, 1000,
                                           1000, 1023, 6, 1])
        self.assertEqual(top, ([0, 0.99, 24, 100, 24, 100, 1, 1, 1, 63, 20000, 2000, 500, 101, 500, 1, 10, 1, 1, 1, 1, top[0][21], 6, 1], []))
        self.assertEqual(round(top[0][21]), 5469)
        # one past an end is limited and reported
        self.assertEqual(law(effects.SPX_ROOM, lo[:9] + [0] + lo[10:])[1], [("Mix", -64)])

    def test_shimmer_tables_at_their_step_changes(self):
        self.assertEqual([effects.shimmer_gain_db(i) for i in (1, 2, 11, 12, 36, 37, 535)], [-60, -59.5, -55, -54.8, -50, -49.9, -0.1])
        self.assertEqual([effects.shimmer_seconds(i) for i in (0, 198, 199, 200, 279, 280)], [0.1, 19.9, 20, 21, 100, 101])
        self.assertEqual([effects.shimmer_pre_delay_ms(i) for i in (0, 315, 316, 657, 658, 873, 874, 965)], [0.1, 31.6, 31.8, 100, 101, 316, 318, 500])
        self.assertEqual([effects.shimmer_hz(i) for i in (8, 9, 64, 65, 144, 145, 215, 248)], [20, 20.5, 100, 103, 1000, 1030, 7720, 20000])
        self.assertEqual([round(effects.shimmer_am_hz(i), 3) for i in (4, 127, 128, 129, 192, 193)], [0.011, 0.334, 0.336, 0.342, 0.673, 0.683])

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.SPX_ROOM, 10, 2826, -1), (effects.SPX_ROOM, 15, 2825, 63), (effects.GATED_REVERB, 2, 3585, 13.1),
                                (effects.REVERSE_REVERB, 11, 3847, 10)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want, places=4)
        for t in (effects.SPX_ROOM, effects.GATED_REVERB, effects.REVERSE_REVERB):
            raw = self.CASES[t][0] + [0] * (16 - len(self.CASES[t][0]))
            for n in effects.RAW_RANGES[t]:  # each documented parameter moves one plugin parameter, whose range is known
                index, _ = effects.plugin_param(t, n, raw)
                self.assertIn(effects.BUILT[t][1] << 8 | index, effects.PARAMS[effects.REVERB])

    def test_what_the_models_lack_is_reported(self):
        def notes(kind, t, change=()):
            raw = list(self.CASES[t][0])
            for n, v in change:
                raw[n - 1] = v
            rep = self.convert(self.block(kind, t, raw))[0]
            return " | ".join(i["note"] for i in (rep.parts[0]["items"] if kind == "Insertion" else rep.items) if i["status"] == "approximated")
        self.assertIn("as an insertion the reference's is another version", notes("Insertion", effects.SPX_ROOM))
        self.assertIn("not measured as the Variation", notes("Variation", effects.SPX_ROOM))
        self.assertIn("Gated Reverb is measured as an insertion only, not as the Variation", notes("Variation", effects.GATED_REVERB))
        for t in (effects.SPX_ROOM, effects.R3_ROOM, effects.R3_PLATE, effects.SPACE_SIMULATOR, effects.REV_X_ROOM):
            self.assertNotIn(self.CASES[t][5], notes("Reverb", t))
        for change in ((1, 47), (6, 4), (6, 13)):
            self.assertIn("REV-X Room is further from the reference", notes("Reverb", effects.REV_X_ROOM, [change]))
        self.assertIn("matched by levels, decay and pitch only", notes("Reverb", effects.SHIMMER_REVERB))
        self.assertIn("a sample off", notes("Insertion", effects.REVERSE_REVERB))
        self.assertNotIn("a sample off", notes("Insertion", effects.REVERSE_REVERB, [(1, 0)]))


class FlangersAndPhasers(unittest.TestCase):
    """The flangers and phasers from effects >= 0.6.0 (oscairn/effects#72)."""

    convert, insertion, bus = TypesWithoutAMode.convert, TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    EQ = [22, 64, 48, 70]  # parameters 6-9: 250 Hz, 0 dB, 5 kHz, +6 dB
    # type: (raw, parameter set, Type, model, values, node name)
    CASES = {
        effects.VCM_FLANGER: ([86, 65, 74, 50, 1, 90, 64], 6, 3, "vcm-flanger", [0.4, 65, 74, 50, 2, 90, 64], "VCM Flanger"),
        effects.CLASSIC_FLANGER: ([26, 34, 1, 24, 151, *EQ, 40, 38, 60, 7, 15, 9, 3], 7, 3, "classic-flanger",
                                  [26 * 16 * 44100 / 2 ** 24, 34, 1, 157.5, 0.65, 51, 0.9, 3, 250, 0, 5000, 6, 1600, -4, 0.7, -24], "Classic Flanger"),
        effects.TEMPO_FLANGER: ([17, 77, 60, 47, 0, *EQ, 40, 38, 60, 7, 107], 8, 3, "tempo-flanger",
                                [17, 77, 129, 4.7, -4, 250, 0, 5000, 6, 1600, -4, 0.7, -24], "Tempo Flanger"),
        effects.VCM_PHASER_STEREO: ([25, 55, 89, 106, 3, 0, 52, 127], 9, 4, "vcm-phaser-stereo", [0.166, 55, 89, 106, 3, 1, 52, 127],
                                    "VCM Phaser Stereo"),
        effects.VCM_PHASER_MONO: ([45, 40, 45, 79, 5, 2, 38], 10, 4, "vcm-phaser-mono", [0.237, 40, 45, 79, 5, 3, 38], "VCM Phaser Mono"),
    }

    def node(self, doc, role):
        return next((n for n in doc["nodes"] if n.get("role") == role), None)

    def test_each_insertion_is_its_type_and_model_at_060(self):
        item_type = "org.oscairn.effects.chorus-model"
        for t, (raw, pset, type_, model, values, name) in self.CASES.items():
            with self.subTest(name):
                rep, doc, states, sounds = self.convert(self.insertion(t, raw))
                node = self.node(doc, "insertion-a")
                self.assertEqual((node["plugin"]["id"], node["name"]), (effects.CHORUS, name))
                state = states[node["key"]].state
                version, params = oscs(state)
                self.assertEqual((version, set(params)), (2, {2, *(pset << 8 | i for i in range(len(values)))}))  # no legacy Mode (1)
                self.assertEqual(params[2], type_)
                for i, v in enumerate(values):
                    self.assertAlmostEqual(params[pset << 8 | i], v, msg=f"parameter {pset << 8 | i}")
                model, sha = f"org.oscairn.chorus.yamaha-{model}", effects.TYPE_MODELS[t][-1]
                self.assertRegex(sha, r"^[0-9a-f]{64}$")
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                self.assertEqual(node["itemChoices"], [{"picker": "model", "value": type_, "type": item_type, "id": model, "sha256": sha}])
                self.assertEqual(node["assets"], [oscairn.model_asset(item_type, model, sha)])
                self.assertEqual(effect_items(sounds[0][0]), [{"type": item_type, "id": model, "sha256": sha}])
                self.assertFalse([i for i in rep.parts[0]["items"] if i["block"].startswith("part.ins")])

    def test_before_060_they_stay_not_built(self):
        for t, (raw, _, _, model, _, name) in self.CASES.items():
            for version in (None, "0.4.5", "0.5.1", "0.5.9"):
                for perf, role in ((self.insertion(t, raw, box=1), "insertion-a"), (self.bus("Variation", t, raw), "variation")):
                    with self.subTest(name, version=version, role=role):
                        rep, doc, _, _ = self.convert(perf, version)
                        self.assertIsNone(self.node(doc, role))
                        self.assertNotIn(f"org.oscairn.chorus.yamaha-{model}", [i["id"] for i in doc["dependencies"].get("items", [])])
                        self.assertFalse([c for c in doc["controls"] if c["targets"]])
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                            for i in rep.items + rep.parts[0]["items"]))

    def test_a_060_package_beside_an_older_chorus_does_not_open_them(self):
        class Mixed(performance.Plugins):
            def package_version(self, plugin_id):
                return "0.5.2" if plugin_id == effects.CHORUS else "0.6.0"
        for t, (raw, *_) in self.CASES.items():
            _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(t, raw)), "x.pfm", Waves(None, None, []), Mixed())
            self.assertIsNone(self.node(doc, "insertion-a"))

    def test_the_other_flangers_and_phasers_stay_not_built_at_060(self):
        for t in (0x04 * 128 + 0x08, 0x04 * 128 + 0x30, 0x05 * 128 + 0x18, 0x05 * 128 + 0x20, 0x05 * 128 + 0x30):  # Tempo Phaser is 05 20
            rep, doc, _, _ = self.convert(self.insertion(t, [5, 0, 0, 64]))
            self.assertIsNone(self.node(doc, "insertion-a"))
            self.assertTrue(any(f"type {effects.type_name(t)} is not built" in i["note"] for i in rep.parts[0]["items"]))

    def test_law_ends(self):
        def law(t, raw):
            return effects.BUILT[t][3](raw + [0] * (16 - len(raw)))
        self.assertEqual([len(x) for x in (effects.CLASSIC_FLANGER_MS, effects.VCM_FLANGER_HZ, effects.VCM_PHASER_HZ)], [140, 236, 253])
        for x in (effects.CLASSIC_FLANGER_MS, effects.VCM_FLANGER_HZ, effects.VCM_PHASER_HZ):
            self.assertEqual(list(x), sorted(set(x)))
        self.assertEqual(law(effects.VCM_FLANGER, [0] * 7), ([0.04, 0, 0, 0, 1, 0, 0], []))
        self.assertEqual(law(effects.VCM_FLANGER, [235, 127, 127, 127, 2, 127, 127]), ([10, 127, 127, 127, 3, 127, 127], []))
        self.assertEqual(law(effects.VCM_PHASER_STEREO, [0] * 8), ([0.1, 0, 0, 0, 0, 1, 0, 0], []))
        self.assertEqual(law(effects.VCM_PHASER_STEREO, [252, 127, 127, 127, 3, 1, 127, 127]), ([10, 127, 127, 127, 3, 2, 127, 127], []))
        self.assertEqual(law(effects.VCM_PHASER_MONO, [252, 127, 127, 127, 5, 2, 127]), ([10, 127, 127, 127, 5, 3, 127], []))
        lo, hi = [4, 52, 28, 52, 1, 14, 52, 1], [40, 76, 58, 76, 127, 54, 76, 120]
        eq = ([32, -12, 500, -12, 100, -12, 0.1, -63], [2000, 12, 16000, 12, 10000, 12, 12, 63])
        self.assertEqual(law(effects.CLASSIC_FLANGER, [0, 0, 0, 0, 0, *lo, 0, 1, 0]), ([0, 0, 0, -180, 0.09, -100, 0.1, 0, *eq[0]], []))
        top = law(effects.CLASSIC_FLANGER, [127, 127, 2, 139, 200, *hi, 16, 10, 10])
        self.assertEqual(top, ([top[0][0], 127, 2, 180, 36.21, 100, 1, 10, *eq[1]], []))
        self.assertAlmostEqual(top[0][0], 39.70, places=2)
        self.assertEqual(law(effects.TEMPO_FLANGER, [5, 0, 1, 0, 0, *lo, 4]), ([5, 0, -180, 0, -63, *eq[0]], []))
        self.assertEqual(law(effects.TEMPO_FLANGER, [29, 127, 127, 127, 0, *hi, 124]), ([29, 127, 180, 50, 63, *eq[1]], []))

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.VCM_FLANGER, 1, 1536, effects.VCM_FLANGER_HZ[86 + 118]), (effects.VCM_FLANGER, 7, 1542, 127),
                                (effects.CLASSIC_FLANGER, 4, 1796, effects.CLASSIC_FLANGER_MS[24 + 70]), (effects.TEMPO_FLANGER, 3, 2052, 59),
                                (effects.VCM_PHASER_STEREO, 2, 2305, 119), (effects.VCM_PHASER_MONO, 1, 2560, effects.VCM_PHASER_HZ[45 + 126])):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want)
        for t, (raw, pset, _, _, values, _) in self.CASES.items():
            raw = raw + [0] * (16 - len(raw))
            moved = {effects.plugin_param(t, n, raw)[0] for n in effects.RAW_RANGES[t] if (t, n) != (effects.TEMPO_FLANGER, 5)}
            self.assertEqual(moved, set(range(len(values))))  # each parameter moves its own, whose range is known
            self.assertLessEqual({pset << 8 | i for i in moved}, set(effects.PARAMS[effects.CHORUS]))
        rep, _, _, _ = self.convert(self.insertion(effects.TEMPO_FLANGER, self.CASES[effects.TEMPO_FLANGER][0], box=5))
        self.assertIn("Insertion Effect A Parameter 5: the Tempo Flanger plugin has no parameter for it", [i["note"] for i in rep.parts[0]["items"]])

    def test_variation_and_master_effect(self):
        for t, (raw, pset, _, model, values, name) in self.CASES.items():
            with self.subTest(name):
                mix = {effects.VCM_FLANGER: 7, effects.CLASSIC_FLANGER: 10, effects.TEMPO_FLANGER: 10}.get(t)
                stored = [0 if n == mix else v for n, v in enumerate(raw, 1)]  # as nearly every factory one is stored
                rep, doc, states, _ = self.convert(self.bus("Variation", t, stored))
                state = states[self.node(doc, "variation")["key"]].state
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], f"org.oscairn.chorus.yamaha-{model}")
                if mix:  # wet only
                    self.assertEqual(oscs(state)[1][pset << 8 | len(values) - 1], 127 if t == effects.VCM_FLANGER else 63)
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Variation" in i["note"] for i in rep.items))
                rep, doc, _, _ = self.convert(self.bus("Master Effect", t, raw))
                self.assertIsNone(self.node(doc, "master-effect"))
                self.assertTrue(any(f"{name}: the type has no Master Effect use" in i["note"] for i in rep.items))

    def test_what_the_models_lack_is_reported(self):
        def notes(t, change=()):
            raw = list(self.CASES[t][0])
            for n, v in change:
                raw[n - 1] = v
            return " | ".join(i["note"] for i in self.convert(self.insertion(t, raw))[0].parts[0]["items"] if i["status"] == "approximated")
        self.assertIn("random wave", notes(effects.CLASSIC_FLANGER, [(3, 2)]))
        self.assertIn("LFO runs free", notes(effects.TEMPO_FLANGER, [(5, 1)]))
        for change, reported in ((((4, 114),), True), (((4, 113),), False), (((4, 127), (2, 0), (3, 80)), False), (((4, 127), (2, 0), (3, 81)), True)):
            self.assertEqual("just below ringing" in notes(effects.VCM_FLANGER, change), reported, change)


class LoFiEnhancerAndPitchChange(unittest.TestCase):
    """Lo-Fi, Harmonic Enhancer and Pitch Change: effects >= 0.6.0 (oscairn/effects#77)."""

    convert, insertion, bus = TypesWithoutAMode.convert, TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    AMP, CHO = "org.oscairn.effects.amp-model", "org.oscairn.effects.chorus-model"
    # type: (raw, plugin, parameter set, Type, item type, model, model hash, values, node name)
    CASES = {
        effects.LO_FI: ([2, 100, 5, 57, 1, 115, 3, 1, 0, 40, 0, 0, 0, 0, 1, 0], effects.AMP_CHAIN_PLUGIN, 3, 2, AMP, "org.oscairn.amp.yamaha-lo-fi",
                        "58363d53c007470982ea88a9cfd781fe09f95cc2e34308f5b8b8e5a59f03a652",
                        [14700, 100, -1, 14000, 1, 11.5, 3, 1, -24, 1], "Lo-Fi"),
        effects.HARMONIC_ENHANCER: ([44, 10, 65] + [0] * 13, effects.AMP_CHAIN_PLUGIN, 4, 3, AMP, "org.oscairn.amp.yamaha-harmonic-enhancer",
                                    "2a6d06e93ec98382d4ca2365d37b2938c282af661d58fbfc084acfb736057068", [3200, 10, 65], "Harmonic Enhancer"),
        effects.PITCH_CHANGE: ([76, 67, 50, 87, 59, 60, 1, 34, 0, 70, 25, 120, 103, 90, 0, 0], effects.CHORUS, 11, 5, CHO,
                               "org.oscairn.chorus.yamaha-pitch-change", "c5884ab493557acb5ce7d0a6b283b181279d9744a5566ce32cf1f813bd549dcb",
                               [12, 3, 157.5, 23, -5, -4, 3.2, -30, -39, 120, 39, 90, 6], "Pitch Change"),
    }

    def node(self, doc, role="insertion-a"):
        return next((n for n in doc["nodes"] if n.get("role") == role), None)

    def test_each_insertion_is_its_type_and_model_at_060(self):
        for t, (raw, plugin, pset, type_, item_type, model, sha, values, name) in self.CASES.items():
            for version in ("0.6.0", "0.6.1", "0.10.0"):
                with self.subTest(name, version=version):
                    rep, doc, states, sounds = self.convert(self.insertion(t, raw), version)
                    node = self.node(doc)
                    self.assertEqual((node["plugin"]["id"], node["name"]), (plugin, name))
                    state = states[node["key"]].state
                    # the Type, no legacy Mode (1), and the parameter set
                    self.assertEqual(oscs(state), (2, {2: type_, **{pset << 8 | i: v for i, v in enumerate(values)}}))
                    self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                    item = {"type": item_type, "id": model, "sha256": sha}
                    self.assertEqual(node["itemChoices"], [{"picker": "model", "value": type_, **item}])
                    self.assertEqual(node["assets"], [oscairn.model_asset(item_type, model, sha)])
                    self.assertIn(item, doc["dependencies"]["items"])
                    self.assertEqual(effect_items(sounds[0][0]), [item])
                    self.assertFalse([i for i in rep.parts[0]["items"] if i["block"].startswith("part.ins")])

    def test_before_060_they_stay_not_built(self):
        for t, (raw, *_, model, _, _, name) in self.CASES.items():
            for version in (None, "0.4.5", "0.5.0", "0.5.1", "0.5.9"):
                for perf, role in ((self.insertion(t, raw, box=1), "insertion-a"), (self.bus("Variation", t, raw), "variation"),
                                   (self.bus("Master Effect", t, raw), "master-effect")):
                    with self.subTest(name, version=version, role=role):
                        rep, doc, _, _ = self.convert(perf, version)
                        self.assertNotIn(name, [n["name"] for n in doc["nodes"]])
                        self.assertNotIn(model, [i["id"] for i in doc["dependencies"].get("items", [])])
                        self.assertFalse([c for c in doc["controls"] if c["targets"]])
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                            for i in rep.items + rep.parts[0]["items"]))

    def test_a_060_package_beside_an_older_plugin_does_not_open_them(self):
        for t, (raw, plugin, *_) in self.CASES.items():
            class Mixed(performance.Plugins):
                def package_version(self, plugin_id, old=plugin):
                    return "0.5.2" if plugin_id == old else "0.6.0"
            _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(t, raw)), "x.pfm", Waves(None, None, []), Mixed())
            self.assertIsNone(self.node(doc))

    def test_law_ends(self):
        def law(t, raw):
            return effects.BUILT[t][3](raw + [0] * (16 - len(raw)))
        self.assertEqual(law(effects.LO_FI, [0, 1, 0, 10, 0, 10, 0, 0, 0, 1]), ([44100, 1, -6, 63, 0, 1, 0, 0, -63, 0], []))
        self.assertEqual(law(effects.LO_FI, [127, 127, 42, 60, 5, 120, 6, 1, 0, 127, 0, 0, 0, 0, 1]),
                         ([344.53125, 127, 36, 20000, 5, 12, 6, 1, 63, 1], []))
        self.assertEqual(law(effects.LO_FI, [0, 0, 43, 9, 0, 9, 7, 0, 0, 0])[1],
                         [("Word Length", 0), ("Output Level", 37), ("Low-pass Cutoff", 56), ("Resonance", 0.9), ("Bit Assign", 7), ("Mix", -64)])
        self.assertEqual(law(effects.HARMONIC_ENHANCER, [28, 0, 0]), ([500, 0, 0], []))
        self.assertEqual(law(effects.HARMONIC_ENHANCER, [58, 127, 127]), ([16000, 127, 127], []))
        self.assertEqual(law(effects.PITCH_CHANGE, [40, 14, 0, 1] * 2 + [0, 1, 1, 0, 1, 0]), ([-24, -50, 0.1, -63] * 2 + [-63, 0, -63, 0, -63], []))
        self.assertEqual(law(effects.PITCH_CHANGE, [88, 114, 127, 127] * 2 + [0] + [127] * 5), ([24, 50, 400, 63] * 2 + [63, 127, 63, 127, 63], []))
        # Table #7 as printed, where its steps of 3.1 and 3.2 ms change
        self.assertEqual([law(effects.PITCH_CHANGE, [64, 64, i, 64] * 2 + [0] + [64] * 5)[0][2] for i in (1, 2, 3, 31, 32, 64, 84, 85, 126)],
                         [3.2, 6.4, 9.5, 97.7, 100.9, 201.6, 264.6, 267.7, 396.9])

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.LO_FI, 1, 768, 44100 / 67), (effects.LO_FI, 10, 776, 39), (effects.HARMONIC_ENHANCER, 2, 1025, 74),
                                (effects.PITCH_CHANGE, 5, 2820, 19), (effects.PITCH_CHANGE, 10, 2828, 63)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want)
        for t, (raw, plugin, pset, *_, values, _) in self.CASES.items():
            moved = [effects.plugin_param(t, n, raw)[0] for n in effects.RAW_RANGES[t]]
            self.assertEqual(sorted(moved), list(range(len(values))))  # each parameter moves its own, whose range is known
            self.assertLessEqual({pset << 8 | i for i in moved}, set(effects.PARAMS[plugin]))
            self.assertEqual(set(effects.RAW_RANGES[t]), set(effects.BUILT[t][2]))

    def test_variation_and_master_effect(self):
        for t, (raw, plugin, pset, _, _, model, _, values, name) in self.CASES.items():
            with self.subTest(name):
                wet = {effects.LO_FI: 8, effects.PITCH_CHANGE: 12}.get(t)
                rep, doc, states, _ = self.convert(self.bus("Variation", t, raw[:9] + [0] + raw[10:]))  # as every factory one is stored
                state = states[self.node(doc, "variation")["key"]].state
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], model)
                self.assertEqual([oscs(state)[1][pset << 8 | i] for i in range(len(values))], [63 if i == wet else v for i, v in enumerate(values)])
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Variation" in i["note"] for i in rep.items))
                rep, doc, states, _ = self.convert(self.bus("Master Effect", t, raw))
                node = self.node(doc, "master-effect")
                self.assertEqual(node is not None, t == effects.LO_FI)
                if node:  # it keeps its Dry/Wet
                    self.assertEqual(oscs(states[node["key"]].state)[1][776], -24)
                    self.assertTrue(any("Lo-Fi is measured as an insertion only, not as the Master Effect" in i["note"] for i in rep.items))
                else:
                    self.assertTrue(any(f"{name}: the type has no Master Effect use" in i["note"] for i in rep.items))

    def test_what_the_lo_fi_model_lacks_is_reported(self):
        for n, value, note in ((4, 22, "250 Hz"), (4, 23, None), (3, 24, "+18 dB"), (3, 23, None)):
            raw = list(self.CASES[effects.LO_FI][0])
            raw[n - 1] = value
            items = [i for i in self.convert(self.insertion(effects.LO_FI, raw))[0].parts[0]["items"] if i["block"].startswith("part.ins")]
            self.assertEqual([(i["param"], i["status"]) for i in items], [(f"Insertion-A Parameter {n}", "approximated")] if note else [])
            self.assertTrue(all(note in i["note"] for i in items))


class FiveAmplifiers(unittest.TestCase):
    """U.S. Combo, British Combo, British Lead, Small Stereo and Amp Simulator 1: effects >= 0.6.0 (oscairn/effects#78)."""

    convert, insertion, bus = TypesWithoutAMode.convert, TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    ITEM = "org.oscairn.effects.amp-model"
    # type: (raw, parameter set, Type, model, model hash, values, node name)
    CASES = {
        effects.US_COMBO: ([0, 37, 30, 70, 42, 60, 25, 31, 80, 0, 1, 2, 1, 85, 0, 0], 5, 4, "org.oscairn.amp.yamaha-us-combo",
                           "c215c49f1758929e0bd40cf1fa004fd5269fd3ee2f937c4c6dd845caa97d1bf3",
                           [0, 3.7, 3, 7, 4.2, 6, 2.5, 3.1, 8.5, 1, 2, 1, 80], "U.S. Combo"),
        effects.BRITISH_COMBO: ([0, 36, 54, 50, 0, 62, 10, 0, 77, 0, 3, 2, 1, 0, 0, 0], 6, 5, "org.oscairn.amp.yamaha-british-combo",
                                "010d4b0864775f07e5e0a640586a8a0a076e427de25b58f1f265bf06f688493e",
                                [0, 3.6, 5.4, 5, 6.2, 1, 3, 2, 1, 77], "British Combo"),
        effects.BRITISH_LEAD: ([0, 24, 2, 20, 51, 9, 30, 80, 48, 0, 9, 2, 1, 0, 0, 0], 7, 6, "org.oscairn.amp.yamaha-british-lead",
                               "1c600ec59132e590cd189740813808696613b5ce65596e074fc686a857fdc023",
                               [0, 2.4, 2, 2, 5.1, 0.9, 3, 8, 9, 2, 1, 48], "British Lead"),
        effects.SMALL_STEREO: ([1, 40, 60, 5, 34, 1, 46, 73, 92, 0, 2, 0, 0, 0, 0, 0], 8, 7, "org.oscairn.amp.yamaha-small-stereo",
                               "7a794f58cced53e1392779092b641e1b67feb5b6d1d5bea7dcd648624717c408",
                               [1, 4, 6, 5, 3.4, 1, 4.6, 7.3, 2, 92], "Small Stereo"),
        effects.AMP_SIMULATOR_1: ([18, 2, 3, 17, 26, 0, 0, 0, 0, 90, 0, 0, 0, 0, 0, 0], 9, 8, "org.oscairn.amp.yamaha-amp-simulator-1",
                                  "ef1043f8de4f26a9c6fc79c2ed70a738424131e23a275678af96c7a9758608ad",
                                  [18, 2, 3, 7, 26, 26], "Amp Simulator 1"),
    }

    def node(self, doc, role="insertion-a"):
        return next((n for n in doc["nodes"] if n.get("role") == role), None)

    def test_type_numbers(self):
        self.assertEqual([effects.type_name(t) for t in self.CASES], ["07 40", "07 46", "07 43", "07 45", "07 00"])

    def test_each_insertion_is_its_type_and_model_at_060(self):
        for t, (raw, pset, type_, model, sha, values, name) in self.CASES.items():
            for version in ("0.6.0", "0.6.1", "0.10.0"):
                with self.subTest(name, version=version):
                    rep, doc, states, sounds = self.convert(self.insertion(t, raw), version)
                    node = self.node(doc)
                    self.assertEqual((node["plugin"]["id"], node["name"]), (effects.AMP_CHAIN_PLUGIN, name))
                    state = states[node["key"]].state
                    # the Type, no legacy Mode (1), and the parameter set
                    self.assertEqual(oscs(state), (2, {2: type_, **{pset << 8 | i: v for i, v in enumerate(values)}}))
                    self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                    item = {"type": self.ITEM, "id": model, "sha256": sha}
                    self.assertEqual(node["itemChoices"], [{"picker": "model", "value": type_, **item}])
                    self.assertEqual(node["assets"], [oscairn.model_asset(self.ITEM, model, sha)])
                    self.assertIn(item, doc["dependencies"]["items"])
                    self.assertEqual(effect_items(sounds[0][0]), [item])
                    self.assertFalse([i for i in rep.parts[0]["items"] if i["block"].startswith("part.ins")])

    def test_before_060_they_stay_not_built(self):
        for t, (raw, _, _, model, _, _, name) in self.CASES.items():
            for version in (None, "0.4.5", "0.5.0", "0.5.1", "0.5.9"):
                for perf in (self.insertion(t, raw, box=1), self.bus("Variation", t, raw), self.bus("Master Effect", t, raw)):
                    with self.subTest(name, version=version):
                        rep, doc, _, _ = self.convert(perf, version)
                        self.assertNotIn(name, [n["name"] for n in doc["nodes"]])
                        self.assertNotIn(model, [i["id"] for i in doc["dependencies"].get("items", [])])
                        self.assertFalse([c for c in doc["controls"] if c["targets"]])
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                            for i in rep.items + rep.parts[0]["items"]))

    def test_law_ends(self):
        def law(t, raw):
            return effects.BUILT[t][3](raw + [0] * (16 - len(raw)))
        top = [127] * 16
        self.assertEqual(law(effects.US_COMBO, []), ([0] * 13, []))
        self.assertEqual(law(effects.US_COMBO, [1] + [100] * 7 + [127, 0, 10, 2, 1, 100]), ([1] + [10] * 9 + [2, 1, 127], []))
        self.assertEqual(law(effects.BRITISH_COMBO, []), ([0] * 10, []))
        self.assertEqual(law(effects.BRITISH_COMBO, [1, 100, 100, 100, 0, 100, 100, 0, 127, 0, 10, 2, 1]), ([1] + [10] * 6 + [2, 1, 127], []))
        self.assertEqual(law(effects.BRITISH_LEAD, []), ([0] * 12, []))
        self.assertEqual(law(effects.BRITISH_LEAD, [2, 100, 2, 100, 100, 100, 100, 100, 127, 0, 10, 2, 1]),
                         ([2, 10, 2] + [10] * 6 + [2, 1, 127], []))
        self.assertEqual(law(effects.SMALL_STEREO, [0, 0, 0, 1]), ([0, 0, 0, 1] + [0] * 6, []))
        self.assertEqual(law(effects.SMALL_STEREO, [1, 100, 100, 7, 100, 8, 100, 100, 127, 0, 12]), ([1, 10, 10, 7, 10, 8, 10, 10, 12, 127], []))
        self.assertEqual(law(effects.SMALL_STEREO, []), ([0, 0, 0, 1] + [0] * 6, [("Distortion", 0)]))
        self.assertEqual(law(effects.AMP_SIMULATOR_1, [0] * 9 + [1]), ([0, 0, 0, -10, 0, -63], []))
        self.assertEqual(law(effects.AMP_SIMULATOR_1, [100, 4, 5, 20, 100, 0, 0, 0, 0, 127]), ([100, 4, 5, 10, 100, 63], []))
        for t in self.CASES:  # past the ends: held to the plugin's range, and every one that was is said
            values, out = law(t, top)
            ranges = [effects.PARAMS[effects.AMP_CHAIN_PLUGIN][effects.BUILT[t][1] << 8 | i] for i in range(len(values))]
            self.assertEqual(values, [hi for _, hi, _ in ranges])
            self.assertEqual(len(out), sum(hi not in (63, 127) for hi in values))

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.US_COMBO, 2, 1281, 8.7), (effects.US_COMBO, 14, 1288, 10), (effects.BRITISH_COMBO, 6, 1540, 10),
                                (effects.BRITISH_LEAD, 8, 1799, 10), (effects.SMALL_STEREO, 5, 2052, 8.4), (effects.AMP_SIMULATOR_1, 1, 2304, 68)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want)
        for t, (raw, *_, values, _) in self.CASES.items():
            moved = [effects.plugin_param(t, n, raw)[0] for n in effects.RAW_RANGES[t]]
            self.assertEqual(sorted(moved), list(range(len(values))))  # each parameter moves its own
            self.assertEqual(set(effects.RAW_RANGES[t]), set(effects.BUILT[t][2]))

    def test_variation_and_master_effect(self):
        for t, (raw, pset, _, model, _, values, name) in self.CASES.items():
            with self.subTest(name):
                rep, doc, states, _ = self.convert(self.bus("Variation", t, raw))
                state = states[self.node(doc, "variation")["key"]].state
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], model)
                want = values[:-1] + [63] if t == effects.AMP_SIMULATOR_1 else values  # the only one with a dry sound: wet only there
                self.assertEqual([oscs(state)[1][pset << 8 | i] for i in range(len(values))], want)
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Variation" in i["note"] for i in rep.items))
                rep, doc, _, _ = self.convert(self.bus("Master Effect", t, raw))
                self.assertIsNone(self.node(doc, "master-effect"))
                self.assertTrue(any(f"{name}: the type has no Master Effect use" in i["note"] for i in rep.items))

    def test_likenesses_are_reported(self):
        for t, change, param in (
                (effects.US_COMBO, {2: 60}, None), (effects.US_COMBO, {2: 61}, 2), (effects.US_COMBO, {1: 1}, 1),
                (effects.BRITISH_COMBO, {3: 100}, None), (effects.BRITISH_COMBO, {1: 1, 3: 36}, None), (effects.BRITISH_COMBO, {1: 1, 3: 37}, 3),
                (effects.BRITISH_LEAD, {1: 1}, 1), (effects.BRITISH_LEAD, {1: 2}, 1),
                (effects.SMALL_STEREO, {2: 70}, None), (effects.SMALL_STEREO, {2: 71}, 2), (effects.SMALL_STEREO, {1: 0, 2: 100}, None),
                (effects.SMALL_STEREO, {4: 6}, None), (effects.SMALL_STEREO, {4: 7}, 4),
                (effects.AMP_SIMULATOR_1, {1: 100, 2: 0}, None), (effects.AMP_SIMULATOR_1, {1: 100, 2: 1}, None),
                (effects.AMP_SIMULATOR_1, {1: 40}, None), (effects.AMP_SIMULATOR_1, {1: 41}, 1),
                (effects.AMP_SIMULATOR_1, {1: 30, 2: 3}, None), (effects.AMP_SIMULATOR_1, {1: 31, 2: 3}, 1),
                (effects.AMP_SIMULATOR_1, {1: 30, 2: 4}, None), (effects.AMP_SIMULATOR_1, {1: 31, 2: 4}, 1)):
            with self.subTest(effects.display_name(t), change=change):
                raw = [change.get(n, v) for n, v in enumerate(self.CASES[t][0], 1)]
                items = [i for i in self.convert(self.insertion(t, raw))[0].parts[0]["items"] if i["block"].startswith("part.ins")]
                self.assertEqual([(i["param"], i["status"]) for i in items], [(f"Insertion-A Parameter {param}", "approximated")] if param else [])


class ControlFilterTechModulationAndDistortionDelay(unittest.TestCase):
    """Control Filter, Tech Modulation and Comp Distortion Delay: effects >= 0.6.0 (oscairn/effects#80)."""

    convert, insertion, bus = TypesWithoutAMode.convert, TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    # type: (raw, plugin, parameter set, Type, item type, model, model hash, values, node name)
    CASES = {
        effects.CONTROL_FILTER: ([2, 81, 58, 61, 0, 0, 0, 0, 0, 66, 0, 0, 0, 0, 0, 0], effects.EQ, 6, 1, "org.oscairn.effects.eq-model",
                                 "org.oscairn.eq.yamaha-control-filter", "543bf524531840df28f8beaeee21ed2ca68b6dcb30b88f177660a6bf1cd13f64",
                                 [2, 81, 58, -3, 2], "Control Filter"),
        effects.TECH_MODULATION: ([110, 68, 68, 47, 10, 53, 88, 1401, 334, 60, 100, 73, 1, 12, 0, 0], effects.CHORUS, 12, 6,
                                  "org.oscairn.effects.chorus-model", "org.oscairn.chorus.yamaha-tech-modulation",
                                  "ac15d1c019ffdbf18a2babe465fb8c3a9c2d0015e9934a56258b1b8f477efb8d",
                                  [110, 68, 4, -17, 63, 9000, 8.8, 140.1, 334, 36, 9, 0.1, 0.2, -4], "Tech Modulation"),
        effects.COMP_DISTORTION_DELAY: ([9, 1, 3, 17, 35, 684, 1025, 1030, 79, 100, 40, 8, 115, 0, 0, 0], effects.AMP_CHAIN_PLUGIN, 10, 9,
                                        "org.oscairn.effects.amp-model", "org.oscairn.amp.yamaha-comp-distortion-delay",
                                        "bbce9bbe58e741654e2bb82f389f059d2fc7fb2de5a9c5db1c97aafd3128252a",
                                        [9, 1, 3, 7, 35, -12, 68.4, 102.5, 103, 15, 0.8, 40, 36], "Comp Distortion Delay"),
    }

    def node(self, doc, role="insertion-a"):
        return next((n for n in doc["nodes"] if n.get("role") == role), None)

    def said(self, t, change={}):
        """The parameters reported on an insertion of type `t`, its raw values changed by {number: value}."""
        raw = [change.get(n, v) for n, v in enumerate(self.CASES[t][0], 1)]
        items = [i for i in self.convert(self.insertion(t, raw))[0].parts[0]["items"] if i["block"].startswith("part.ins")]
        self.assertEqual({i["status"] for i in items}, {"approximated"} if items else set())
        return [i["param"] for i in items]

    def test_type_numbers(self):
        self.assertEqual([effects.type_name(t) for t in self.CASES], ["0C 28", "0C 60", "07 30"])

    def test_each_insertion_is_its_type_and_model_at_060(self):
        for t, (raw, plugin, pset, type_, item_type, model, sha, values, name) in self.CASES.items():
            for version in ("0.6.0", "0.6.1", "0.10.0"):
                with self.subTest(name, version=version):
                    _, doc, states, sounds = self.convert(self.insertion(t, raw), version)
                    node = self.node(doc)
                    self.assertEqual((node["plugin"]["id"], node["name"]), (plugin, name))
                    state = states[node["key"]].state
                    # the Type, no legacy Mode (1), and the parameter set
                    self.assertEqual(oscs(state), (2, {2: type_, **{pset << 8 | i: v for i, v in enumerate(values)}}))
                    self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                    item = {"type": item_type, "id": model, "sha256": sha}
                    self.assertEqual(node["itemChoices"], [{"picker": "model", "value": type_, **item}])
                    self.assertEqual(node["assets"], [oscairn.model_asset(item_type, model, sha)])
                    self.assertIn(item, doc["dependencies"]["items"])
                    self.assertEqual(effect_items(sounds[0][0]), [item])

    def test_before_060_they_stay_not_built(self):
        for t, (raw, *_, model, _, _, name) in self.CASES.items():
            for version in (None, "0.4.5", "0.5.0", "0.5.1", "0.5.9"):
                for perf in (self.insertion(t, raw, box=1), self.bus("Variation", t, raw), self.bus("Master Effect", t, raw)):
                    with self.subTest(name, version=version):
                        rep, doc, _, _ = self.convert(perf, version)
                        self.assertNotIn(name, [n["name"] for n in doc["nodes"]])
                        self.assertNotIn(model, [i["id"] for i in doc["dependencies"].get("items", [])])
                        self.assertFalse([c for c in doc["controls"] if c["targets"]])
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                            for i in rep.items + rep.parts[0]["items"]))

    def test_a_060_package_beside_an_older_plugin_does_not_open_them(self):
        for t, (raw, plugin, *_) in self.CASES.items():
            class Mixed(performance.Plugins):
                def package_version(self, plugin_id, old=plugin):
                    return "0.5.2" if plugin_id == old else "0.6.0"
            _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(t, raw)), "x.pfm", Waves(None, None, []), Mixed())
            self.assertIsNone(self.node(doc))

    def test_law_ends(self):
        for t, (_, plugin, pset, *_, values, _) in self.CASES.items():
            ranges = [effects.PARAMS[plugin][pset << 8 | i] for i in range(len(values))]
            for end in (0, 1):  # the printed ends are the plugin's, and none is clamped
                raw = [effects.RAW_RANGES[t].get(n, (0, 0))[end] for n in range(1, 17)]
                self.assertEqual(effects.BUILT[t][3](raw), ([r[end] for r in ranges], []))
        self.assertEqual(effects.BUILT[effects.CONTROL_FILTER][3]([5, 128, 128, 77] + [0] * 12),
                         ([4, 127, 127, 12, -63], [("Filter Type", 5), ("Cutoff", 128), ("Resonance", 128), ("Output Level", 13), ("Mix", -64)]))

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.CONTROL_FILTER, 2, 1537, 127), (effects.CONTROL_FILTER, 10, 1540, 63), (effects.TECH_MODULATION, 11, 3081, 63),
                                (effects.TECH_MODULATION, 10, 3085, 59), (effects.COMP_DISTORTION_DELAY, 1, 2560, 59),
                                (effects.COMP_DISTORTION_DELAY, 11, 2571, 104)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want)
        for t, (raw, *_, values, _) in self.CASES.items():
            moved = [effects.plugin_param(t, n, raw)[0] for n in effects.RAW_RANGES[t]]
            self.assertEqual(sorted(moved), list(range(len(values))))  # each parameter moves its own
            self.assertEqual(set(effects.RAW_RANGES[t]), set(effects.BUILT[t][2]))

    def test_variation_and_master_effect(self):
        for t, (raw, _, pset, _, _, model, _, values, name) in self.CASES.items():
            with self.subTest(name):
                rep, doc, states, _ = self.convert(self.bus("Variation", t, raw[:9] + [0] + raw[10:]))  # as every factory one is stored
                state = states[self.node(doc, "variation")["key"]].state
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], model)
                self.assertEqual([oscs(state)[1][pset << 8 | i] for i in range(len(values))], values[:-1] + [63])
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Variation" in i["note"] for i in rep.items))
                rep, doc, states, _ = self.convert(self.bus("Master Effect", t, raw))
                node = self.node(doc, "master-effect")
                self.assertEqual(node is not None, t == effects.COMP_DISTORTION_DELAY)
                if node:  # it keeps its Dry/Wet
                    self.assertEqual(oscs(states[node["key"]].state)[1][2572], 36)
                    self.assertTrue(any(f"{name} is measured as an insertion only, not as the Master Effect" in i["note"] for i in rep.items))
                else:
                    self.assertTrue(any(f"{name}: the type has no Master Effect use" in i["note"] for i in rep.items))

    def test_likenesses_are_reported(self):
        for t, change, param in (
                (effects.CONTROL_FILTER, {}, None), (effects.CONTROL_FILTER, {2: 71, 3: 112}, None), (effects.CONTROL_FILTER, {2: 71, 3: 113}, 3),
                (effects.CONTROL_FILTER, {2: 72, 3: 127}, None), (effects.CONTROL_FILTER, {1: 3, 2: 72, 3: 127}, 3),
                (effects.TECH_MODULATION, {}, 2), (effects.TECH_MODULATION, {2: 0}, None), (effects.TECH_MODULATION, {4: 1}, None),
                (effects.COMP_DISTORTION_DELAY, {}, None), (effects.COMP_DISTORTION_DELAY, {1: 100}, None),
                (effects.COMP_DISTORTION_DELAY, {1: 70, 2: 4}, None), (effects.COMP_DISTORTION_DELAY, {1: 71, 2: 4}, 1),
                (effects.COMP_DISTORTION_DELAY, {13: 90}, None), (effects.COMP_DISTORTION_DELAY, {13: 89}, 13)):
            with self.subTest(effects.display_name(t), change=change):
                self.assertEqual(self.said(t, change), [f"Insertion-A Parameter {param}"] if param else [])


class TypesFrom061(unittest.TestCase):
    """Tempo Phaser, Dynamic Phaser and Flanger, GS1 Ensemble & Tremolo and Control Delay: effects >= 0.6.1 (oscairn/effects#85)."""

    insertion, bus = TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    CHORUS_ITEM, DELAY_ITEM = "org.oscairn.effects.chorus-model", "org.oscairn.effects.delay-model"
    # type: (raw, plugin, parameter set, Type, item type, model, model hash, values, node name)
    CASES = {
        effects.TEMPO_PHASER: ([21, 111, 74, 97, 0, 24, 66, 46, 70, 37, 5, 1, 0, 0, 0, 0], effects.CHORUS, 16, 4, CHORUS_ITEM,
                               "org.oscairn.chorus.yamaha-tempo-phaser", "90a8d0294592ebd61b60c8b498cdb6d44d8ff07863a7e1b62f640099c1adfc0f",
                               [21, 111, 74, 33, 5, 1, 315, 2, 4000, 6, -27], "Tempo Phaser"),
        effects.DYNAMIC_PHASER: ([81, 16, 107, 37, 61, 24, 1, 98, 0, 88, 4, 79, 28, 60, 46, 67], effects.CHORUS, 17, 4, CHORUS_ITEM,
                                 "org.oscairn.chorus.yamaha-dynamic-phaser", "2b4cdefe59c0594de78f4e281db35d1b788e12d74231e03ba1e4551335a27de0",
                                 [81, 16, 43, 700 / 11, 304, 24, 1, 98, 4, 0.2, 500, -4, 4000, 3, 24], "Dynamic Phaser"),
        effects.DYNAMIC_FLANGER: ([95, 104, 4, 9, 60, 8, 1, 15, 108, 40, 0, 60, 15, 69, 48, 61], effects.CHORUS, 17, 3, CHORUS_ITEM,
                                  "org.oscairn.chorus.yamaha-dynamic-flanger", "44d0fde4c7eb96fbb087e74a9fbe989fff0c5c0ba1cfcd79bfe38137e0e9e782",
                                  [95, 108, -60, 140 / 11, 282, 8, 1, 15, 6, 14.4, 110, 5, 5000, -3, -24], "Dynamic Flanger"),
        effects.GS1_ENSEMBLE: ([164, 64, 60, 15, 56, 1, 0, 73, 16, 0, 0, 0, 0, 0, 0, 0], effects.CHORUS, 18, 10, CHORUS_ITEM,
                               "org.oscairn.chorus.yamaha-gs1-ensemble-tremolo", "ce94952d95a7fce7ab34ae3698eca614477f3aba9525f3f137ca76245aa5012f",
                               [164, 6.4, 60, 15, 56, 1, 0, 73, 1.6], "GS1 Ensemble & Tremolo"),
        effects.CONTROL_DELAY: ([1858, 27, 80, 6, 0, 22, 57, 46, 52, 14, 0, 0, 0, 0, 0, 0], effects.DELAY, 8, 5, DELAY_ITEM,
                                "org.oscairn.delay.yamaha-control-delay", "e1a752d21fdec353020ecbeb05f5b4b1f00ffa887155be2b0b18b3dacb866492",
                                [185.8, 27, 16, 0.6, -50, 250, -7, 4000, -12], "Control Delay"),
    }

    def convert(self, perf, version="0.6.1"):
        return TypesWithoutAMode.convert(self, perf, version)

    def node(self, doc, role="insertion-a"):
        return next((n for n in doc["nodes"] if n.get("role") == role), None)

    def said(self, t, change={}, **kwargs):
        """{parameter: note} of what is reported on an insertion of type `t`, its raw values changed by {number: value}."""
        raw = [change.get(n, v) for n, v in enumerate(self.CASES[t][0], 1)]
        return {i["param"]: i["note"] for i in self.convert(self.insertion(t, raw, **kwargs))[0].parts[0]["items"]
                if i["block"].startswith("part.ins") or "Side Chain" in i["param"]}

    def assertValues(self, params, pset, type_, values):
        self.assertEqual(set(params), {2, *(pset << 8 | i for i in range(len(values)))})  # the Type, no legacy Mode (1)
        self.assertEqual(params[2], type_)
        for i, v in enumerate(values):
            self.assertAlmostEqual(params[pset << 8 | i], v, places=4, msg=f"parameter {pset << 8 | i}")

    def test_type_numbers(self):
        self.assertEqual([effects.type_name(t) for t in self.CASES], ["05 20", "05 30", "04 30", "03 50", "02 30"])
        self.assertEqual(set(self.CASES), set(effects.TYPES_061))

    def test_each_insertion_is_its_type_and_model_at_061(self):
        for t, (raw, plugin, pset, type_, item_type, model, sha, values, name) in self.CASES.items():
            for version in ("0.6.1", "0.6.2", "0.10.0"):
                with self.subTest(name, version=version):
                    _, doc, states, sounds = self.convert(self.insertion(t, raw), version)
                    node = self.node(doc)
                    self.assertEqual((node["plugin"]["id"], node["name"]), (plugin, name))
                    state = states[node["key"]].state
                    self.assertValues(oscs(state)[1], pset, type_, values)
                    self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                    item = {"type": item_type, "id": model, "sha256": sha}
                    self.assertEqual(node["itemChoices"], [{"picker": "model", "value": type_, **item}])
                    self.assertEqual(node["assets"], [oscairn.model_asset(item_type, model, sha)])
                    self.assertIn(item, doc["dependencies"]["items"])
                    self.assertEqual(effect_items(sounds[0][0]), [item])
            self.assertEqual(self.said(t), {})

    def test_before_061_they_stay_not_built(self):
        for t, (raw, *_, model, _, _, name) in self.CASES.items():
            for version in (None, "0.4.5", "0.5.2", "0.6", "0.6.0"):
                for perf in (self.insertion(t, raw, box=1), self.bus("Variation", t, raw), self.bus("Master Effect", t, raw)):
                    with self.subTest(name, version=version):
                        rep, doc, _, _ = self.convert(perf, version)
                        self.assertNotIn(name, [n["name"] for n in doc["nodes"]])
                        self.assertNotIn(model, [i["id"] for i in doc["dependencies"].get("items", [])])
                        self.assertFalse([c for c in doc["controls"] if c["targets"]])
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                            for i in rep.items + rep.parts[0]["items"]))

    def test_the_gate_leaves_the_060_types_as_they_were(self):
        self.assertEqual(effects.type_models_enabled("0.6.0"), set(effects.TYPE_MODELS) - set(effects.TYPES_061) - set(effects.TYPES_070))
        self.assertEqual(effects.type_models_enabled("0.6.1"), set(effects.TYPE_MODELS) - set(effects.TYPES_070))
        for version in (None, "0.5.9"):
            self.assertFalse(effects.type_models_enabled(version))

    def test_a_061_package_beside_an_older_plugin_does_not_open_them(self):
        for t, (raw, plugin, *_) in self.CASES.items():
            class Mixed(performance.Plugins):
                def package_version(self, plugin_id, old=plugin):
                    return "0.6.0" if plugin_id == old else "0.6.1"
            _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(t, raw)), "x.pfm", Waves(None, None, []), Mixed())
            self.assertIsNone(self.node(doc))

    def test_law_ends(self):
        for t, (_, plugin, pset, *_, values, _) in self.CASES.items():
            other = {effects.DYNAMIC_PHASER: 9, effects.DYNAMIC_FLANGER: 8}.get(t)  # the set's parameter the type does not have
            for end in (0, 1):  # the printed ends are the plugin's, and none is clamped
                got, out = effects.BUILT[t][3]([effects.RAW_RANGES[t].get(n, (0, 0))[end] for n in range(1, 17)])
                self.assertEqual((len(got), out), (len(values), []))
                for i, v in enumerate(got):
                    if i != other:
                        self.assertAlmostEqual(v, effects.PARAMS[plugin][pset << 8 | i][end], msg=f"{effects.type_name(t)} {i}")

    def test_attack_and_release_tables(self):
        self.assertEqual([round(effects.dyna_attack_ms(v), 2) for v in (0, 1, 4, 5, 8, 13, 57, 126, 127)], [0.3, 0.91, 3.64, 5.45, 10.91, 20, 100, 225.45, 227])
        self.assertEqual((len(effects.DYNA_RELEASE_MS), list(effects.DYNA_RELEASE_MS)), (128, sorted(set(effects.DYNA_RELEASE_MS))))
        self.assertEqual([effects.DYNA_RELEASE_MS[v] for v in (14, 15, 56, 104)], [8.6, 13, 195, 1238])

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.TEMPO_PHASER, 10, 4106, 36), (effects.DYNAMIC_PHASER, 2, 4353, 80), (effects.DYNAMIC_FLANGER, 1, 4352, 127),
                                (effects.DYNAMIC_FLANGER, 2, 4361, 50), (effects.GS1_ENSEMBLE, 2, 4609, 16.4), (effects.GS1_ENSEMBLE, 5, 4612, 100),
                                (effects.CONTROL_DELAY, 1, 2048, 928.8), (effects.CONTROL_DELAY, 10, 2052, 13)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want, places=3)
        lacks = {effects.TEMPO_PHASER: (5,), effects.DYNAMIC_PHASER: (12,), effects.DYNAMIC_FLANGER: (12,), effects.CONTROL_DELAY: (11,)}
        for t, (raw, *_, values, name) in self.CASES.items():
            moved = [effects.plugin_param(t, n, raw)[0] for n in effects.RAW_RANGES[t] if n not in lacks.get(t, ())]
            other = {effects.DYNAMIC_PHASER: 9, effects.DYNAMIC_FLANGER: 8}.get(t)
            self.assertEqual(sorted(moved), [i for i in range(len(values)) if i != other])  # each parameter moves its own
            for n in lacks.get(t, ()):
                rep, _, _, _ = self.convert(self.insertion(t, raw, box=n))
                self.assertIn(f"Insertion Effect A Parameter {n}: the {name} plugin has no parameter for it", [i["note"] for i in rep.parts[0]["items"]])

    def test_variation_and_master_effect(self):
        for t, (raw, _, pset, type_, _, model, _, values, name) in self.CASES.items():
            with self.subTest(name):
                stored, want = raw, values
                if t != effects.GS1_ENSEMBLE:  # its mix is no Dry/Wet Balance; the others' is stored 0 there, and plays wet only
                    mix = 4 if t == effects.CONTROL_DELAY else len(values) - 1
                    stored, want = raw[:9] + [0] + raw[10:], values[:mix] + [63] + values[mix + 1:]
                rep, doc, states, _ = self.convert(self.bus("Variation", t, stored))
                state = states[self.node(doc, "variation")["key"]].state
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], model)
                self.assertValues(oscs(state)[1], pset, type_, want)
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Variation" in i["note"] for i in rep.items))
                rep, doc, _, _ = self.convert(self.bus("Master Effect", t, raw))
                self.assertIsNone(self.node(doc, "master-effect"))
                self.assertTrue(any(f"{name}: the type has no Master Effect use" in i["note"] for i in rep.items))

    def test_what_the_models_lack_is_reported(self):
        for t, change, param, said in (
                (effects.TEMPO_PHASER, {5: 2}, 5, "LFO runs free"), (effects.CONTROL_DELAY, {11: 1}, 11, "Scratch"),
                (effects.DYNAMIC_PHASER, {2: 0, 3: 1}, 3, "likeness"), (effects.DYNAMIC_PHASER, {3: 1}, None, ""),
                (effects.DYNAMIC_PHASER, {2: 0, 3: 2}, None, "")):
            with self.subTest(effects.display_name(t), change=change):
                notes = self.said(t, change)
                self.assertEqual(list(notes), [f"Insertion-A Parameter {param}"] if param else [])
                self.assertTrue(all(said in n for n in notes.values()))
        for t in (effects.DYNAMIC_PHASER, effects.DYNAMIC_FLANGER):
            (note,) = self.said(t, side_chain=3).values()
            self.assertEqual(note, "side-chain from Part 4: the chorus plugin has no side-chain input yet, so it follows its own input; "
                                   "its Side Chain Input Level (parameter 12) has no target")


class EarlyReflectionAndDynamicsFrom070(unittest.TestCase):
    """Early Reflection, Uni Comp Down and Up, Parallel Comp, M/S EQ Compressor and Noise Gate+Comp+EQ: effects >= 0.7.0
    (oscairn/effects#88)."""

    insertion, bus = TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    node, said = TypesFrom061.node, TypesFrom061.said
    REV, DYN = "org.oscairn.effects.reverb-model", "org.oscairn.effects.dynamics-model"
    # type: (raw, plugin, parameter set, Type, item type, model, model hash, values by the tables as printed, node name)
    CASES = {
        effects.EARLY_REFLECTION: ([4, 46, 7, 22, 84, 13, 47, 0, 0, 41, 3, 2, 6, 0, 0, 0], effects.REVERB, 18, 8, REV,
                                   "org.oscairn.reverb.yamaha-early-reflection",
                                   "db62e3909c5b56141edb8e1050fdcd07fe13d108c56c0cc7359d38b384b24370",
                                   [4, 7.3, 7, 34.7, 20, 90, 4500, 3, 2, 0.6, -23], "Early Reflection"),
        effects.UNI_COMP_DOWN: ([74, 5, 61, 77, 44, 1, 38, 69, 82, 96, 47, 71, 53, 35, 0, 0, 79], effects.DYNAMICS, 4, 2, DYN,
                                "org.oscairn.dynamics.yamaha-uni-comp-down",
                                "746f4ebae3cfc91e0051964918a17c6be63464d0d6a2f9c9f11da049d6eb4791",
                                [-23, 5, 0.749, 135.5, 3.2, 1, 0.401, 631, 11, 32, 3.5, 15.5, 6.24, 35, 0], "Uni Comp Down"),
        effects.UNI_COMP_UP: ([91, 2, 101, 58, 83, 1, 71, 88, 41, 109, 35, 29, 24, 18, 1, 67, 79], effects.DYNAMICS, 5, 3, DYN,
                              "org.oscairn.dynamics.yamaha-uni-comp-up",
                              "4f4556ac6519d62bacf1ed03bb8a8e95d7253d28b65dbac667e8c4488f868082",
                              [-14.5, 2, 12.71, 63.43, 8, 1, 1.34, 1884, -9.5, 45, -2.5, -5.5, 2.29, 18, 1, 6.7], "Uni Comp Up"),
        effects.PARALLEL_COMP: ([3, 62, 41, 75, 52, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], effects.DYNAMICS, 6, 4, DYN,
                                "org.oscairn.dynamics.yamaha-parallel-comp",
                                "a14784d33988aa95ae214e106b4b3e47eab7b7aba9c3caf9df742def6014a0fa", [3, 62, 41, 4.5, -2.4], "Parallel Comp"),
        effects.MS_EQ_COMPRESSOR: ([87, 91, 70, 3, 8, 52, 63, 45, 71, 38, 33, 5, 57, 231, 44, 176, 162, 72, 102, 268, 0, 199, 143, 95],
                                   effects.DYNAMICS, 7, 5, DYN, "org.oscairn.dynamics.yamaha-ms-eq-compressor",
                                   "762bd08f12f6db5b989172eacc372a789aa415b1e281d592c512b955bd0725b6",
                                   [-13, 6, -4.5, 3, 8, -34, 63, 2.5, -24.5, 38, -3.5, 5, 81.8, 3.1, 0.48067, 2500, -3.8, 1.33612, 300, 6.8, 0,
                                    4870, -5.7, 3.09427], "M/S EQ Compressor"),
        effects.NOISE_GATE_COMP_EQ: ([6, 11, 97, 5, 88, 12, 68, 51, 59, 0, 4, 9, 73, 31, 70, 24], effects.DYNAMICS, 8, 6, DYN,
                                     "org.oscairn.dynamics.yamaha-noise-gate-comp-eq",
                                     "518967cedc0ff3331a36a3d498a5e95afe83cb26c64ca0d146ad604e934d0f84",
                                     [5, 100, -54, 7, 140, -30, 7, -6.37284, 80, 4, 700, 6, 2.4, 7000, -5], "NoiseGate + Comp + Eq"),
    }
    UNI = (effects.UNI_COMP_DOWN, effects.UNI_COMP_UP)

    def convert(self, perf, version="0.7.0"):
        return TypesWithoutAMode.convert(self, perf, version)

    def assertValues(self, params, pset, type_, values):
        self.assertEqual(set(params), {2, *(pset << 8 | i for i in range(len(values)))})  # the Type, no legacy Mode (1)
        self.assertEqual(params[2], type_)
        for i, v in enumerate(values):  # the tables are printed to four figures at most
            self.assertAlmostEqual(params[pset << 8 | i], v, delta=max(1e-5, 6e-4 * abs(v)), msg=f"parameter {pset << 8 | i}")

    def test_type_numbers(self):
        self.assertEqual([effects.type_name(t) for t in self.CASES], ["0D 50", "08 30", "08 38", "08 40", "08 50", "0D 70"])
        self.assertLessEqual(set(self.CASES), set(effects.TYPES_070))

    def test_each_insertion_is_its_type_and_model_at_070(self):
        for t, (raw, plugin, pset, type_, item_type, model, sha, values, name) in self.CASES.items():
            for version in ("0.7.0", "0.7.1", "0.10.0"):
                with self.subTest(name, version=version):
                    _, doc, states, sounds = self.convert(self.insertion(t, raw), version)
                    node = self.node(doc)
                    self.assertEqual((node["plugin"]["id"], node["name"]), (plugin, name))
                    state = states[node["key"]].state
                    self.assertValues(oscs(state)[1], pset, type_, values)
                    self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                    item = {"type": item_type, "id": model, "sha256": sha}
                    self.assertEqual(node["itemChoices"], [{"picker": "model", "value": type_, **item}])
                    self.assertEqual(node["assets"], [oscairn.model_asset(item_type, model, sha)])
                    self.assertIn(item, doc["dependencies"]["items"])
                    self.assertEqual(effect_items(sounds[0][0]), [item])
            self.assertEqual(self.said(t), {})

    def test_before_070_they_stay_not_built(self):
        for t, (raw, *_, model, _, _, name) in self.CASES.items():
            self.assertNotIn(t, effects.type_models_enabled("0.6.9"))
            self.assertIn(t, effects.type_models_enabled("0.7.0"))
            for version in (None, "0.5.2", "0.6.0", "0.6.1", "0.6.9"):
                for perf in (self.insertion(t, raw, box=1), self.bus("Variation", t, raw), self.bus("Master Effect", t, raw)):
                    with self.subTest(name, version=version):
                        rep, doc, _, _ = self.convert(perf, version)
                        self.assertNotIn(name, [n["name"] for n in doc["nodes"]])
                        self.assertNotIn(model, [i["id"] for i in doc["dependencies"].get("items", [])])
                        self.assertFalse([c for c in doc["controls"] if c["targets"]])
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                            for i in rep.items + rep.parts[0]["items"]))

    def test_a_070_package_beside_an_older_plugin_does_not_open_them(self):
        for t, (raw, plugin, *_) in self.CASES.items():
            class Mixed(performance.Plugins):
                def package_version(self, plugin_id, old=plugin):
                    return "0.6.1" if plugin_id == old else "0.7.0"
            _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(t, raw)), "x.pfm", Waves(None, None, []), Mixed())
            self.assertIsNone(self.node(doc))

    def test_law_ends(self):
        for t, (_, plugin, pset, *_, values, _) in self.CASES.items():
            for end in (0, 1):  # the printed ends are the plugin's, and none is clamped
                got, out = effects.BUILT[t][3]([effects.RAW_RANGES[t].get(n, (0, 0))[end] for n in range(1, 25)])
                self.assertEqual((len(got), out), (len(values), []))
                for i, v in enumerate(got):
                    want = effects.PARAMS[plugin][pset << 8 | i][end]
                    if t == effects.EARLY_REFLECTION and i == 3 and end:
                        want = 99.3  # measured: an insertion's Initial Delay stops there
                    if t == effects.NOISE_GATE_COMP_EQ and i in (0, 1, 3, 4) and end:
                        want = (40, 680)[i % 3]  # the plugin has the whole tables
                    self.assertAlmostEqual(v, want, msg=f"{effects.type_name(t)} {i}")

    def test_tables(self):
        ratios = effects.UNI_COMP_RATIOS
        self.assertEqual((len(ratios), list(ratios)), (128, sorted(ratios)))
        for i, v in ((62, 4.1), (63, 4.2), (71, 5), (72, 5.2), (81, 7), (82, 7.5), (89, 11), (90, 12), (100, 22), (101, 24), (109, 40), (110, 45),
                     (121, 100), (122, 120), (126, 500), (127, 500)):
            self.assertAlmostEqual(ratios[i], v)
        self.assertEqual([effects.ms_gain_db(i) for i in (0, 1, 3, 4, 7, 8, 31, 32, 79, 127)], [-62.5, -62, -56, -54, -48, -47, -24, -23.5, 0, 24])
        self.assertEqual([effects.ms_eq_hz(i, 0, 240) for i in (0, 1, 79, 80, 112, 144, 224, 240)], [16, 16.3, 154, 160, 400, 1000, 10000, 16000])

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.EARLY_REFLECTION, 2, 4609, 17.3), (effects.UNI_COMP_DOWN, 12, 1035, 40), (effects.UNI_COMP_UP, 16, 1295, 12),
                                (effects.PARALLEL_COMP, 2, 1537, 100), (effects.MS_EQ_COMPRESSOR, 2, 1793, 24),
                                (effects.MS_EQ_COMPRESSOR, 20, 1811, 18), (effects.NOISE_GATE_COMP_EQ, 13, 2050, -32)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want, places=3)
        for t, (raw, *_, values, name) in self.CASES.items():
            lacks = (17,) if t in self.UNI else ()
            moved = [effects.plugin_param(t, n, raw)[0] for n in effects.RAW_RANGES[t] if n not in lacks]
            self.assertEqual(sorted(moved), list(range(len(values))))  # each parameter moves its own
            for n in lacks:
                rep, _, _, _ = self.convert(self.insertion(t, raw, box=n))
                self.assertIn(f"Insertion Effect A Parameter {n}: the {name} plugin has no parameter for it", [i["note"] for i in rep.parts[0]["items"]])

    def test_variation(self):
        for t, (raw, _, pset, type_, _, model, _, values, name) in self.CASES.items():
            with self.subTest(name):
                stored, want = raw, list(values)
                if t in (effects.EARLY_REFLECTION, *self.UNI):  # those with a Dry/Wet: stored 0 there, and taken as wet only
                    stored = raw[:9] + [0] + raw[10:]
                    want[10 if t == effects.EARLY_REFLECTION else 9] = 63
                if t in self.UNI:
                    want[14] = 1  # the Clipper Source is fixed to Wet
                rep, doc, states, _ = self.convert(self.bus("Variation", t, stored))
                state = states[self.node(doc, "variation")["key"]].state
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], model)
                self.assertValues(oscs(state)[1], pset, type_, want)
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Variation" in i["note"] for i in rep.items))

    def test_master_effect(self):
        for t, (raw, _, pset, type_, _, _, _, values, name) in self.CASES.items():
            with self.subTest(name):
                rep, doc, states, _ = self.convert(self.bus("Master Effect", t, raw))
                node = self.node(doc, "master-effect")
                if t in (effects.EARLY_REFLECTION, effects.NOISE_GATE_COMP_EQ):
                    self.assertIsNone(node)
                    self.assertTrue(any(f"{name}: the type has no Master Effect use" in i["note"] for i in rep.items))
                else:
                    self.assertValues(oscs(states[node["key"]].state)[1], pset, type_, values)
                    self.assertTrue(any(f"{name} is measured as an insertion only, not as the Master Effect" in i["note"] for i in rep.items))

    def test_what_the_models_lack_is_reported(self):
        for t, change, param in (
                (effects.EARLY_REFLECTION, {4: 19}, 4), (effects.EARLY_REFLECTION, {4: 20}, None),
                (effects.UNI_COMP_DOWN, {9: 90}, 9), (effects.UNI_COMP_UP, {9: 30}, 9), (effects.UNI_COMP_DOWN, {9: 90, 6: 0}, None),
                (effects.UNI_COMP_DOWN, {9: 89}, None), (effects.PARALLEL_COMP, {1: 1, 3: 100}, 3), (effects.PARALLEL_COMP, {3: 100}, None),
                (effects.MS_EQ_COMPRESSOR, {6: 30}, 6), (effects.MS_EQ_COMPRESSOR, {9: 30}, 9), (effects.MS_EQ_COMPRESSOR, {5: 0, 6: 30}, None),
                (effects.MS_EQ_COMPRESSOR, {6: 31}, None), (effects.NOISE_GATE_COMP_EQ, {6: 5}, 7), (effects.NOISE_GATE_COMP_EQ, {6: 5, 7: 64}, None)):
            with self.subTest(effects.display_name(t), change=change):
                self.assertEqual(list(self.said(t, change)), [f"Insertion-A Parameter {param}"] if param else [])
        for t in self.CASES:
            notes = list(self.said(t, side_chain=3).values())
            self.assertEqual(notes, ["side-chain from Part 4: the dynamics plugin has no side-chain input yet, so it compresses on its own input; "
                                     "its Side Chain Input Level (parameter 17) has no target"] if t in self.UNI else [])


class FiltersAndWahsFrom070(unittest.TestCase):
    """Mini Filter, the wahs, Dynamic Filter, Talking Modulator, Isolator, Stereophonic Optimizer and Presence: effects >= 0.7.0
    (oscairn/effects#87), all the EQ plugin's."""

    insertion, bus = TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    node, said, assertValues = TypesFrom061.node, TypesFrom061.said, TypesFrom061.assertValues
    ITEM = "org.oscairn.effects.eq-model"
    # type: (raw, parameter set, Type, model, model hash, values, node name)
    CASES = {
        effects.VCM_MINI_FILTER: ([5800, 242, 0, 1, 2, 0, 0, 0, 89, 100, 64, 0, 0, 0, 0, 0], 7, 2, "org.oscairn.eq.yamaha-vcm-mini-filter",
                                  "3cfc742f08e33d6b74bb5f151184787df88addce4685f37a34fcfb08c3fb4e03",
                                  [58, 0.484, 1, 2, 8.5, -8, 36], "VCM Mini Filter"),
        effects.VCM_AUTO_WAH: ([112, 10, 106, 55, 1, 2, 53, 71, 0, 0, 0, 0, 0, 0, 0, 0], 8, 3, "org.oscairn.eq.yamaha-vcm-auto-wah",
                               "7e58996c711fc582083bf193fc7245497e3ae8aad1cb26145cfeacd243ffc9c4",
                               [1.051, 10, 106, -4.5, 1, 2, 26.5, 3.5], "VCM Auto Wah"),
        effects.VCM_TOUCH_WAH: ([63, 23, 124, 73, 1, 3, 65, 62, 0, 0, 69, 0, 0, 0, 0, 0], 9, 4, "org.oscairn.eq.yamaha-vcm-touch-wah",
                                "6e1a55725d07fa8c4ac1879f7b6f1e33a13ff28f59285e7bcca03cc877a61f11",
                                [63, 23, 124, 4.5, 1, 3, 32.5, -1, 5], "VCM Touch Wah"),
        effects.VCM_PEDAL_WAH: ([105, 4, 124, 65, 0, 2, 62, 63, 0, 0, 0, 0, 0, 0, 0, 0], 10, 5, "org.oscairn.eq.yamaha-vcm-pedal-wah",
                                "897177045535b68776dbccf87055dd4646d74f08bea8d9bb57ff2d3c68f13dcc",
                                [105, 4, 124, 0.5, 0, 2, 31, -0.5], "VCM Pedal Wah"),
        effects.DYNAMIC_FILTER: ([5, 65, 17, 27, 86, 64, 77, 1, 79, 96, 0, 79, 28, 60, 46, 67], 11, 6, "org.oscairn.eq.yamaha-dynamic-filter",
                                 "5ac881c7d2887127c9654832f16fb448da08a41b0aec820b9bebb1dce6bed00c",
                                 [5, 65, 17, 27, 1680 / 11, 369, 77, 1, 79, 500, -4, 4000, 3, 32], "Dynamic Filter"),
        effects.TALKING_MODULATOR: ([4, 34, 105, 51, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], 12, 7, "org.oscairn.eq.yamaha-talking-modulator",
                                    "428b97dc1fbd40c45b95fbeab7132f7d60078e464c078434d9a49bb47d0b2d7c",
                                    [4, 34, 105, 51], "Talking Modulator"),
        effects.ISOLATOR: ([1, 64, 73, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0], 13, 8, "org.oscairn.eq.yamaha-isolator",
                           "9c5203b8e713ba70af06d57470f41b85f21d7bfd125daf55203aff1e8efa1144",
                           [0, 9, -64, 1, 0, 1], "Isolator"),
        effects.STEREOPHONIC_OPTIMIZER: ([7201, 6801, 7402, 6356, 7801, 5801, 7200, 7101, 7544, 6875, 79, 0, 100, 35, 50, 1], 14, 9,
                                         "org.oscairn.eq.yamaha-stereophonic-optimizer",
                                         "6a3239eeb95c01f0b4fc94d0997547cf8c090bebbd1cd9554204d1f3a3e14737",
                                         [0, -4, 2.01, -8.45, 6, -14, -0.01, -1, 3.43, -3.26, 0.79, 0, 1, 0.35, 0.5], "Stereophonic Optimizer"),
        effects.PRESENCE: ([80, 30, 89, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], 15, 10, "org.oscairn.eq.yamaha-presence",
                           "22ca70cf420ff962d0ba2c4027e5296b2931fd3131b52c82167cb8943981ff5f",
                           [80, 30, 2.9], "Presence"),
    }
    MASTER = (effects.VCM_MINI_FILTER, effects.DYNAMIC_FILTER, effects.ISOLATOR, effects.PRESENCE)  # those the instrument has there
    SWITCH = {effects.ISOLATOR: 1, effects.STEREOPHONIC_OPTIMIZER: 16}

    def convert(self, perf, version="0.7.0"):
        return TypesWithoutAMode.convert(self, perf, version)

    def test_type_numbers(self):
        self.assertEqual([effects.type_name(t) for t in self.CASES], ["0D 29", "0A 00", "0A 10", "0A 20", "0C 20", "0D 20", "0C 40", "0D 18", "0D 08"])
        self.assertLessEqual(set(self.CASES), set(effects.TYPES_070))

    def test_each_insertion_is_its_type_and_model_at_070(self):
        for t, (raw, pset, type_, model, sha, values, name) in self.CASES.items():
            for version in ("0.7.0", "0.7.1", "0.10.0", "1.0.0"):
                with self.subTest(name, version=version):
                    _, doc, states, sounds = self.convert(self.insertion(t, raw), version)
                    node = self.node(doc)
                    self.assertEqual((node["plugin"]["id"], node["name"]), (effects.EQ, name))
                    state = states[node["key"]].state
                    self.assertValues(oscs(state)[1], pset, type_, values)
                    self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                    item = {"type": self.ITEM, "id": model, "sha256": sha}
                    self.assertEqual(node["itemChoices"], [{"picker": "model", "value": type_, **item}])
                    self.assertEqual(node["assets"], [oscairn.model_asset(self.ITEM, model, sha)])
                    self.assertIn(item, doc["dependencies"]["items"])
                    self.assertEqual(effect_items(sounds[0][0]), [item])
            self.assertEqual(self.said(t), {})

    def test_before_070_they_stay_not_built(self):
        for t, (raw, _, _, model, _, _, name) in self.CASES.items():
            for version in (None, "0.5.2", "0.6.0", "0.6.1", "0.6.99"):
                for perf in (self.insertion(t, raw, box=2), self.bus("Variation", t, raw), self.bus("Master Effect", t, raw)):
                    with self.subTest(name, version=version):
                        rep, doc, _, _ = self.convert(perf, version)
                        self.assertNotIn(name, [n["name"] for n in doc["nodes"]])
                        self.assertNotIn(model, [i["id"] for i in doc["dependencies"].get("items", [])])
                        self.assertFalse([c for c in doc["controls"] if c["targets"]])
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                            for i in rep.items + rep.parts[0]["items"]))

    def test_the_gate(self):
        self.assertEqual(effects.type_models_enabled("0.7.0"), set(effects.TYPE_MODELS))
        self.assertLessEqual(set(self.CASES), effects.type_models_enabled("0.7.0") - effects.type_models_enabled("0.6.99"))

    def test_a_070_package_beside_an_older_plugin_does_not_open_them(self):
        class Mixed(performance.Plugins):
            def package_version(self, plugin_id):
                return "0.6.1" if plugin_id == effects.EQ else "0.7.0"
        for t, (raw, *_) in self.CASES.items():
            _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(t, raw)), "x.pfm", Waves(None, None, []), Mixed())
            self.assertIsNone(self.node(doc))

    def test_law_ends(self):
        for t, (_, pset, *_, values, _) in self.CASES.items():
            for end in (0, 1):  # the printed ends are the plugin's, and none is clamped
                raw = [effects.RAW_RANGES[t].get(n, (0, 0))[end] for n in range(1, 17)]
                if t in self.SWITCH:
                    raw[self.SWITCH[t] - 1] = 1
                got, out = effects.BUILT[t][3](raw)
                self.assertEqual((len(got), out), (len(values), []))
                for i, v in enumerate(got):
                    self.assertAlmostEqual(v, effects.PARAMS[effects.EQ][pset << 8 | i][end], msg=f"{effects.type_name(t)} {i}")

    def test_wah_speeds(self):
        table = effects.VCM_WAH_HZ
        self.assertEqual((len(table), list(table)), (255, sorted(set(table))))
        self.assertEqual([table[v] for v in (0, 86, 132, 138, 254)], [0.1, 0.61, 1.598, 1.808, 20])

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.VCM_MINI_FILTER, 2, 1793, 0.984), (effects.VCM_AUTO_WAH, 1, 2048, effects.VCM_WAH_HZ[239]),
                                (effects.VCM_TOUCH_WAH, 4, 2307, 12), (effects.VCM_PEDAL_WAH, 1, 2560, 127), (effects.DYNAMIC_FILTER, 3, 2818, 81),
                                (effects.TALKING_MODULATOR, 2, 3073, 62), (effects.ISOLATOR, 4, 3330, 0),
                                (effects.STEREOPHONIC_OPTIMIZER, 2, 3585, 6), (effects.PRESENCE, 2, 3841, 80)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want, places=3)
        lacks = {effects.DYNAMIC_FILTER: 12, **self.SWITCH}
        for t, (raw, *_, values, name) in self.CASES.items():
            moved = [effects.plugin_param(t, n, raw)[0] for n in effects.RAW_RANGES[t] if n != lacks.get(t)]
            self.assertEqual(sorted(moved), list(range(len(values))))  # each parameter moves its own
            if t in self.SWITCH:  # its switch, off: flat; the box turns it on: each parameter as stored
                off, on = (raw[:lacks[t] - 1] + [v] + raw[lacks[t]:] for v in (0, 1))
                rep, doc, _, _ = self.convert(self.insertion(t, off, box=lacks[t]))
                targets = {x["param"] & 255: x for c in doc["controls"] for x in c["targets"]}
                flat, want = effects.BUILT[t][3](off)[0], effects.BUILT[t][3](on)[0]
                self.assertEqual(set(targets), {i for i, (a, b) in enumerate(zip(flat, want)) if a != b})
                for i, x in targets.items():
                    lo, hi, _ = effects.PARAMS[effects.EQ][x["param"]]
                    for q, v in ((0, flat[i]), (1, want[i])):  # a mute, 0 or 1 itself, is a relative target that a stepped one rounds
                        at = x["start"] + (x["end"] - x["start"]) * controls.table_at(x["curve"]["points"], q)
                        at = math.floor(x["base"] + at - 0.5 + 0.5) if x["relative"] else at
                        self.assertAlmostEqual(lo + (hi - lo) * at, v)
                self.assertFalse([i for i in rep.parts[0]["items"] if "ctrlbox" in i["block"]])
            elif t in lacks:
                rep, _, _, _ = self.convert(self.insertion(t, raw, box=lacks[t]))
                self.assertIn(f"Insertion Effect A Parameter {lacks[t]}: the {name} plugin has no parameter for it",
                              [i["note"] for i in rep.parts[0]["items"]])

    def test_variation_and_master_effect(self):
        for t, (raw, pset, type_, model, _, values, name) in self.CASES.items():
            with self.subTest(name):
                stored, want = raw, values
                if t in (effects.VCM_MINI_FILTER, effects.DYNAMIC_FILTER):  # a stored Dry/Wet of 0 plays wet only
                    stored, want = raw[:9] + [0] + raw[10:], values[:-1] + [63]
                rep, doc, states, _ = self.convert(self.bus("Variation", t, stored))
                state = states[self.node(doc, "variation")["key"]].state
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], model)
                self.assertValues(oscs(state)[1], pset, type_, want)
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Variation" in i["note"] for i in rep.items))
                rep, doc, states, _ = self.convert(self.bus("Master Effect", t, raw))
                node = self.node(doc, "master-effect")
                if t in self.MASTER:
                    self.assertValues(oscs(states[node["key"]].state)[1], pset, type_, values)
                    self.assertTrue(any(f"{name} is measured as an insertion only, not as the Master Effect" in i["note"] for i in rep.items))
                else:
                    self.assertIsNone(node)
                    self.assertTrue(any(f"{name}: the type has no Master Effect use" in i["note"] for i in rep.items))

    def test_a_switch_that_is_off_plays_flat(self):
        for t, flat, reported in ((effects.ISOLATOR, [0] * 6, ["Insertion-A Parameter 1"]),
                                  (effects.STEREOPHONIC_OPTIMIZER, [0] * 10 + [0.5] * 5, [])):
            raw, pset, type_, *_ = self.CASES[t]
            raw = [0 if n == self.SWITCH[t] else v for n, v in enumerate(raw, 1)]
            _, doc, states, _ = self.convert(self.insertion(t, raw))
            self.assertValues(oscs(states[self.node(doc)["key"]].state)[1], pset, type_, flat)
            self.assertEqual(list(self.said(t, {self.SWITCH[t]: 0})), reported)

    def test_what_the_models_lack_is_reported(self):
        mini, dynamic = effects.VCM_MINI_FILTER, effects.DYNAMIC_FILTER
        for t, change, param in (
                (mini, {1: 1000, 4: 0}, 1), (mini, {1: 1001, 4: 0}, None), (mini, {1: 10000, 4: 0}, None), (mini, {1: 9001}, 1), (mini, {1: 9000}, None),
                (mini, {2: 311}, 2), (mini, {2: 310}, None), (mini, {9: 108}, 9), (mini, {9: 107}, None),
                (dynamic, {1: 2, 3: 0, 8: 0}, 3), (dynamic, {1: 2, 3: 1, 8: 0}, None), (dynamic, {1: 2, 3: 0}, None), (dynamic, {3: 0, 8: 0}, None),
                (dynamic, {1: 3, 4: 104}, 4), (dynamic, {1: 3, 4: 103}, None), (dynamic, {4: 127}, None)):
            with self.subTest(effects.display_name(t), change=change):
                self.assertEqual(list(self.said(t, change)), [f"Insertion-A Parameter {param}"] if param else [])
        (note,) = self.said(dynamic, side_chain=3).values()
        self.assertEqual(note, "side-chain from Part 4: the EQ plugin has no side-chain input yet, so it follows its own input; "
                               "its Side Chain Input Level (parameter 12) has no target")


class AmplifiersAndDistortionsFrom070(unittest.TestCase):
    """Amp Simulator 2, Comp Distortion, U.S. High Gain, Multi FX, British Legend, Noisy, Digital Turntable, Bit Crusher, Wave Folder and
    VCM Mini Booster: effects >= 0.7.0 (oscairn/effects#89), all the amp chain plugin's."""

    insertion, bus = TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    node, said, assertValues = TypesFrom061.node, TypesFrom061.said, TypesFrom061.assertValues
    ITEM = "org.oscairn.effects.amp-model"
    # type: (raw, parameter set, Type, model, model hash, values, node name)
    CASES = {
        effects.AMP_SIMULATOR_2: ([90, 3, 50, 100, 0, 0, 0, 0, 0, 64, 0, 0, 0, 0, 0, 0], 17, 8, "org.oscairn.amp.yamaha-amp-simulator-2",
                                  "783ddd95fa5abbf8a1f334e502d62e0b996a5e462ed60de986ce603ee33b8f20",
                                  [70.86614, 3, 6300, 78, 0], "Amp Simulator 2"),
        effects.COMP_DISTORTION: ([60, 20, 70, 52, 90, 0, 40, 60, 10, 100, 30, 8, 9, 100, 4, 0], 11, 10, "org.oscairn.amp.yamaha-comp-distortion",
                                  "27206e56db8dd362e9e2acb37f4ce17a2482ceaebf0b5735baea357712e0dbe4",
                                  [47.24409, 30, -27, 5.0, 9, 100, 200, 6, 2000, -4, 1, 8000, 70.86614, 36], "Comp Distortion"),
        effects.US_HIGH_GAIN: ([1, 15, 0, 60, 45, 40, 70, 50, 84, 0, 8, 1, 1, 0, 0, 0], 18, 6, "org.oscairn.amp.yamaha-us-high-gain",
                               "35e7816a7cb65fa26fbe3ed85d80f28b970f8604273b2043a9fef33284d5a589",
                               [1, 1.5, 6, 4.5, 4, 7, 5, 8, 1, 1, 84], "U.S. High Gain"),
        effects.AMP_CHAIN: ([20, 1, 64, 4, 18, 3, 15, 50, 109, 0, 5, 64, 2, 10, 40, 48], 19, 0, "org.oscairn.amp.yamaha-multi-fx-full",
                            "f36d7207199f1aa8d0c4130a6cb5b685f3c9a291cf602e6ee0966ad6c5e9d66f",
                            [2, 1, 50.3937, 2, 1.009, 4, 1.8, 3, 1.5, 5, 5, 7, 40, 48, 109], "Multi FX"),
        effects.BRITISH_LEGEND: ([1, 60, 0, 60, 45, 40, 70, 50, 84, 0, 8, 1, 1, 0, 0, 0], 7, 6, "org.oscairn.amp.yamaha-british-legend",
                                 "847f32f45c5d833cfdea8b6534e6f49347f60d9e73467475ff1482a3a7c2f6fc",
                                 [0, 6, 0, 6, 4.5, 4, 7, 5, 8, 1, 1, 84], "British Legend"),
        effects.NOISY: ([5, 20, 80, 60, 100, 64, 30, 52, 15, 100, 40, 60, 10, 0, 0, 0], 14, 13, "org.oscairn.amp.yamaha-noisy",
                        "8742afb1b9dfc69e64c50de646048445010c621514cf1a3887785d2ab4c4319d",
                        [78.74016, 2000, -4, 1, 8000, 1.5, 6.72914, 5, 16, -4, 2.69166, 23.62205, 36], "Noisy"),
        effects.DIGITAL_TURNTABLE: ([2, 0, 3, 20, 64, 10, 46, 12, 50, 0, 120, 58, 0, 0, 0, 0], 15, 14, "org.oscairn.amp.yamaha-digital-turntable",
                                    "b6e394965f086fc8192b9ecfbbd26eac7d3cb6d98f39db8980323c696c92f336",
                                    [2, 0, 3, 0.84114, 50.3937, 7.87402, 4000, 1.2, 39.37008, 94.48819, 16000], "Digital Turntable"),
        effects.BIT_CRUSHER: ([10117, 8, 1, 79, 0, 5500, 12, 75, 25, 40, 99, 0, 0, 0, 0, 0], 12, 11, "org.oscairn.amp.yamaha-bit-crusher",
                              "ab81b613ad4a1cc52ec39a1d89592d885d2ce3342a2d710da0db141462e6beb4",
                              [5393.4, 8, 1, 0, 0, 2129.45, 12, 0.5, -0.5, 5, -24], "Bit Crusher"),
        effects.WAVE_FOLDER: ([355, 1, 64, 341, 80, 0, 0, 0, 80, 64, 70, 0, 5, 3, 20, 0], 13, 12, "org.oscairn.amp.yamaha-wave-folder",
                              "b4dacce72a6a14b41ac135c3525fe1a4279f612e866a0ecfbf1e0aeabb86540e",
                              [35.5, 1, 0.51925, 50.3937, 30, 0, 5, 3, 20, 0, -5, 50], "Wave Folder"),
        effects.VCM_MINI_BOOSTER: ([5000, 125, 40, 1, 2, 0, 0, 0, 60, 0, 90, 0, 0, 0, 0, 0], 16, 15, "org.oscairn.amp.yamaha-vcm-mini-booster",
                                   "a2935897ccccdb7b3b11e78980603d3a92ed3e0a88a0da0de53a2400b530a1d4",
                                   [632.45553, 25, 8, 1, 2, -6, 5], "VCM Mini Booster"),
    }
    MASTER = (effects.BIT_CRUSHER, effects.WAVE_FOLDER, effects.VCM_MINI_BOOSTER)  # those the instrument has there
    WET = (effects.AMP_SIMULATOR_2, effects.COMP_DISTORTION, effects.NOISY, effects.BIT_CRUSHER, effects.WAVE_FOLDER)
    # what the pinned (older) plugins take of Multi FX: its options as in effects.AMP_OPTIONS
    OLD_MULTI_FX = [20, 0, 0, 4, 18, 0, 15, 50, 109, 0, 2, 0, 0, 10, 40, 48]

    def convert(self, perf, version="0.7.0"):
        return TypesWithoutAMode.convert(self, perf, version)

    def test_type_numbers(self):
        self.assertEqual([effects.type_name(t) for t in self.CASES],
                         ["07 10", "07 20", "07 42", "07 44", "07 47", "0B 10", "0B 20", "0B 30", "0D 28", "0D 2A"])
        self.assertLessEqual(set(self.CASES), set(effects.TYPES_070))

    def test_each_insertion_is_its_type_and_model_at_070(self):
        for t, (raw, pset, type_, model, sha, values, name) in self.CASES.items():
            for version in ("0.7.0", "0.7.1", "0.10.0", "1.0.0"):
                with self.subTest(name, version=version):
                    _, doc, states, sounds = self.convert(self.insertion(t, raw), version)
                    node = self.node(doc)
                    self.assertEqual((node["plugin"]["id"], node["name"]), (effects.AMP_CHAIN_PLUGIN, name))
                    state = states[node["key"]].state
                    self.assertValues(oscs(state)[1], pset, type_, values)
                    self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                    item = {"type": self.ITEM, "id": model, "sha256": sha}
                    self.assertEqual(node["itemChoices"], [{"picker": "model", "value": type_, **item}])
                    self.assertEqual(node["assets"], [oscairn.model_asset(self.ITEM, model, sha)])
                    self.assertIn(item, doc["dependencies"]["items"])
                    self.assertEqual(effect_items(sounds[0][0]), [item])
            self.assertEqual(self.said(t), {})

    def test_before_070_they_stay_not_built(self):
        for t, (raw, _, _, model, _, _, name) in self.CASES.items():
            if t == effects.AMP_CHAIN:  # below
                continue
            for version in (None, "0.5.2", "0.6.0", "0.6.1", "0.6.99"):
                for perf in (self.insertion(t, raw, box=2), self.bus("Variation", t, raw), self.bus("Master Effect", t, raw)):
                    with self.subTest(name, version=version):
                        rep, doc, _, _ = self.convert(perf, version)
                        self.assertNotIn(name, [n["name"] for n in doc["nodes"]])
                        self.assertNotIn(model, [i["id"] for i in doc["dependencies"].get("items", [])])
                        self.assertFalse([c for c in doc["controls"] if c["targets"]])
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                            for i in rep.items + rep.parts[0]["items"]))

    def test_multi_fx_before_070_is_the_mode_it_was(self):
        t, full = effects.AMP_CHAIN, self.CASES[effects.AMP_CHAIN][3]
        for version in (None, "0.5.2", "0.6.0", "0.6.1", "0.6.99"):
            with self.subTest(version=version):
                rep, doc, states, _ = self.convert(self.insertion(t, self.OLD_MULTI_FX), version)
                self.assertNotIn(full, [i["id"] for i in doc["dependencies"].get("items", [])])
                state = states[self.node(doc)["key"]].state
                if version is None:
                    self.assertTrue(state.startswith("oscairn-effects-1 org.oscairn.effects.amp-chain\n1=1\n256=2.0\n257=1.0\n"))
                else:
                    self.assertEqual({k >> 8 for k in oscs(state)[1] if k > 2}, {1})
                self.assertFalse([i for i in rep.parts[0]["items"] if i["block"] == "part.ins.0"])
                rep, doc, _, _ = self.convert(self.insertion(t, self.CASES[t][0]), version)
                self.assertIsNone(self.node(doc))
                self.assertTrue(any(i["note"].startswith("amp chain: ") and "not built" in i["note"] for i in rep.parts[0]["items"]))
                rep, doc, _, _ = self.convert(self.insertion(t, self.OLD_MULTI_FX, box=4), version)
                self.assertFalse([c for c in doc["controls"] if c["targets"]])  # an option takes no box
                for kind, role in (("Variation", "variation"), ("Master Effect", "master-effect")):
                    rep, doc, _, _ = self.convert(self.bus(kind, t, self.OLD_MULTI_FX), version)
                    self.assertIsNone(self.node(doc, role))
                    self.assertTrue(any("amp chain" in i["note"] for i in rep.items))

    def test_multi_fx_from_070_takes_every_option(self):
        t = effects.AMP_CHAIN
        for n, index, values in ((4, 5, {v: v for v in range(8)}), (6, 7, {v: v for v in range(9)}), (11, 10, {v: v for v in range(13)}),
                                 (2, 1, {0: 0, 1: 1, 2: 0, 7: 0}), (13, 3, {0: 0, 1: 1, 2: 2, 3: 0, 4: 0}),
                                 (14, 11, {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 0, 7: 0, 8: 0, 9: 6, 10: 7, 11: 8, 12: 9, 13: 10, 14: 0, 15: 0, 16: 0})):
            for v, want in values.items():
                raw = [v if i == n else x for i, x in enumerate(self.OLD_MULTI_FX, 1)]
                got, out = effects.multi_fx(raw)
                self.assertEqual((got[index], out), (want, []), (n, v))
        self.assertEqual(self.said(t, dict(enumerate(self.OLD_MULTI_FX, 1))), {})  # neither the speaker nor the level is a fit any more

    def test_the_gate(self):
        self.assertEqual(effects.type_models_enabled("0.7.0"), set(effects.TYPE_MODELS))
        self.assertLessEqual(set(self.CASES), effects.type_models_enabled("0.7.0") - effects.type_models_enabled("0.6.99"))

    def test_a_070_package_beside_an_older_plugin_does_not_open_them(self):
        class Mixed(performance.Plugins):
            def package_version(self, plugin_id):
                return "0.6.1" if plugin_id == effects.AMP_CHAIN_PLUGIN else "0.7.0"
        for t, (raw, *_) in self.CASES.items():
            _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(t, raw)), "x.pfm", Waves(None, None, []), Mixed())
            self.assertIsNone(self.node(doc))

    def test_law_ends(self):
        # where the stored range ends inside the plugin's, or an enum's end has no counterpart: {(type, parameter): (low, high)}
        inside = {(effects.AMP_CHAIN, 1): (0, 0), (effects.AMP_CHAIN, 3): (0, 0), (effects.AMP_CHAIN, 4): (0.1, 9.925), (effects.AMP_CHAIN, 11): (0, 0),
                  (effects.BRITISH_LEGEND, 0): (2, 0), (effects.BRITISH_LEGEND, 2): (0, 0)}
        for t, (_, pset, *_, values, _) in self.CASES.items():
            for end in (0, 1):
                raw = [effects.RAW_RANGES[t].get(n, (0, 0))[end] for n in range(1, 17)]
                got, out = effects.built(t, effects.TYPE_MODELS)[3](raw)
                self.assertEqual((len(got), out), (len(values), []), effects.type_name(t))
                for i, v in enumerate(got):
                    want = inside.get((t, i), effects.PARAMS[effects.AMP_CHAIN_PLUGIN][pset << 8 | i])[end]
                    self.assertAlmostEqual(v, want, delta=1e-3 * max(1, abs(want)), msg=f"{effects.type_name(t)} {i}")

    def test_values_outside_the_ranges_stay_in_the_plugins(self):
        for t, (_, pset, *_) in self.CASES.items():
            for v in (0, 127, 1000, 16383):
                got, _ = effects.built(t, effects.TYPE_MODELS)[3]([v] * 16)
                for i, x in enumerate(got):
                    low, high = effects.PARAMS[effects.AMP_CHAIN_PLUGIN][pset << 8 | i][:2]
                    self.assertTrue(low <= x <= high, f"{effects.type_name(t)} {i}: {x} from {v}")

    def test_the_measured_and_printed_tables(self):
        self.assertEqual([effects.bit_crusher_hz(v) for v in (0, 10117, 16383)], [758.3, 5393.4, 44100])
        rates = [effects.bit_crusher_hz(v) for v in range(0, 16384, 50)]
        self.assertEqual(rates, sorted(set(rates)))
        table = effects.MULTI_FX_LFO_HZ
        self.assertEqual((len(table), list(table)), (128, sorted(set(table))))
        self.assertEqual([table[v] for v in (0, 64, 127)], [0.1, 1.009, 9.925])
        for v, hz in ((20, 0.84), (64, 2.69), (100, 9.76)):  # Digital Turntable's as measured, Noisy's modulation eight times that
            raw = [v] * 16
            self.assertAlmostEqual(effects.digital_turntable(raw)[0][3], hz, delta=0.01)
            self.assertAlmostEqual(effects.noisy(raw)[0][10], hz, delta=0.01)
            self.assertAlmostEqual(effects.noisy(raw)[0][6], 8 * hz, delta=0.08)
        self.assertEqual([effects.amp_simulator_2([0, 0, 40, v] + [64] * 12)[0][3] for v in (1, 64, 126, 127)], [0, 50, 99, 100])

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.AMP_SIMULATOR_2, 2, 4353, 6), (effects.COMP_DISTORTION, 11, 2817, 94), (effects.US_HIGH_GAIN, 4, 4610, 10),
                                (effects.AMP_CHAIN, 5, 4870, 6.8), (effects.BRITISH_LEGEND, 4, 1795, 10), (effects.NOISY, 1, 3591, 10),
                                (effects.DIGITAL_TURNTABLE, 1, 3840, 5), (effects.BIT_CRUSHER, 2, 3073, 16), (effects.WAVE_FOLDER, 15, 3336, 70),
                                (effects.VCM_MINI_BOOSTER, 3, 4098, 18)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want, delta=0.11)
        for t, (raw, *_, values, name) in self.CASES.items():
            moved = [effects.plugin_param(t, n, raw, type_models=effects.TYPE_MODELS)[0] for n in effects.RAW_RANGES[t]
                     if (t, n) != (effects.WAVE_FOLDER, 16)]
            fixed = {2} if t == effects.BRITISH_LEGEND else set()  # Tone Shift, which the type lacks
            self.assertEqual(sorted(moved), sorted(set(range(len(values))) - fixed), name)  # each parameter moves its own
        rep, _, _, _ = self.convert(self.insertion(effects.WAVE_FOLDER, self.CASES[effects.WAVE_FOLDER][0], box=16))
        self.assertIn("Insertion Effect A Parameter 16: the Wave Folder plugin has no parameter for it", [i["note"] for i in rep.parts[0]["items"]])

    def test_variation_and_master_effect(self):
        for t, (raw, pset, type_, model, _, values, name) in self.CASES.items():
            with self.subTest(name):
                stored, want = raw, values
                if t in self.WET:  # a stored Dry/Wet of 0 plays wet only
                    stored, want = raw[:9] + [0] + raw[10:], [*values]
                    want[-1 if t != effects.WAVE_FOLDER else 11] = 100 if t == effects.WAVE_FOLDER else 63
                rep, doc, states, _ = self.convert(self.bus("Variation", t, stored))
                state = states[self.node(doc, "variation")["key"]].state
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], model)
                self.assertValues(oscs(state)[1], pset, type_, want)
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Variation" in i["note"] for i in rep.items))
                rep, doc, states, _ = self.convert(self.bus("Master Effect", t, raw))
                node = self.node(doc, "master-effect")
                if t in self.MASTER:
                    self.assertValues(oscs(states[node["key"]].state)[1], pset, type_, values)
                    self.assertTrue(any(f"{name} is measured as an insertion only, not as the Master Effect" in i["note"] for i in rep.items))
                else:
                    self.assertIsNone(node)
                    self.assertTrue(any(f"{name}: the type has no Master Effect use" in i["note"] for i in rep.items))

    def test_what_the_models_lack_is_reported(self):
        gain, legend, multi, noisy = effects.US_HIGH_GAIN, effects.BRITISH_LEGEND, effects.AMP_CHAIN, effects.NOISY
        turntable, crusher, folder, booster = effects.DIGITAL_TURNTABLE, effects.BIT_CRUSHER, effects.WAVE_FOLDER, effects.VCM_MINI_BOOSTER
        for t, change, params in (
                (gain, {2: 21}, [2]), (gain, {2: 20}, []), (gain, {1: 2, 8: 49}, [8]), (gain, {1: 5, 8: 50}, []), (gain, {8: 49}, []),
                (legend, {1: 0}, [1]), (multi, {2: 2}, [2]), (multi, {2: 0}, []), (multi, {4: 7}, [4]), (multi, {13: 3}, [13]), (multi, {13: 1}, []),
                (multi, {14: 6}, [14]), (multi, {14: 16}, [14]), (multi, {14: 13}, []), (multi, {14: 0}, []),
                (noisy, {3: 1}, [3]), (noisy, {3: 127}, [3]), (noisy, {3: 126}, []), (noisy, {1: 0, 3: 127}, []),
                (turntable, {2: 1}, [2]), (turntable, {3: 0, 6: 127}, [6]), (turntable, {6: 127}, []), (turntable, {3: 0, 6: 127, 9: 0}, []),
                (crusher, {2: 5}, [2]), (crusher, {2: 6}, []), (crusher, {2: 4, 3: 0}, []), (crusher, {2: 3, 3: 0}, [2]),
                (folder, {12: 1}, [14]), (folder, {12: 1, 16: 1}, [14, 16]), (folder, {16: 1}, []),
                (booster, {2: 325}, [2]), (booster, {2: 324}, []), (booster, {1: 6990}, [1]), (booster, {1: 6989}, []), (booster, {1: 6990, 4: 0}, [])):
            with self.subTest(effects.display_name(t), change=change):
                self.assertEqual(list(self.said(t, change)), [f"Insertion-A Parameter {n}" for n in params])


class RingModulatorsAndSpiralsFrom070(unittest.TestCase):
    """The ring modulators, Auto Synth, the Spiralizers, Control Flanger and Control Phaser: effects >= 0.7.0 (oscairn/effects#90)."""

    insertion, bus = TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    node, said, assertValues = TypesFrom061.node, TypesFrom061.said, TypesFrom061.assertValues
    TREM, CHOR = (effects.TREMOLO_ROTARY, "org.oscairn.effects.tremolo-model", "tremolo"), (effects.CHORUS, "org.oscairn.effects.chorus-model", "model")
    # type: (raw, (plugin, item type, picker), parameter set, Type, model, model hash, values, node name)
    CASES = {
        effects.RING_MODULATOR: ([64, 0, 1, 40, 24, 21, 52, 0, 0, 100, 0, 79, 28, 70, 46, 60], TREM, 4, 3, "org.oscairn.tremolo.yamaha-ring-modulator",
                                 "cb80b92385024430f8dd4fe8b2d821df9bd8bb72c0b55c0e3f754e8f91e49863",
                                 [-18.46905, 1, 40, 1.00937, 225, 8000, 500, 6, 4000, -4, 36], "Ring Modulator"),
        effects.DYNAMIC_RING_MODULATOR: ([0, 21, 52, 13, 60, 24, 1, 34, 10, 100, 0, 0, 28, 70, 46, 60], TREM, 5, 4,
                                         "org.oscairn.tremolo.yamaha-dynamic-ring-modulator",
                                         "6e218af59abc5df80eb25bf90d4c99986d78d760fd600561ea7f3ddaf73e245f",
                                         [0, 10, 225, 8000, 20, 282, 24, 1, 34, 500, 6, 4000, -4, 36], "Dynamic Ring Modulator"),
        effects.CS_RING_MODULATOR: ([43, 60, 200, 512, 80, 75, 20, 0, 100, 0, 1, 0, 1, 0, 0, 0], TREM, 6, 5,
                                    "org.oscairn.tremolo.yamaha-cs-ring-modulator",
                                    "60b902b4b507d7e6c93e23ff697397b4976f303370579527d5006b7363e03c89",
                                    [43, 60, 0, 20, 80, 50, -60, 0, 1, 1, 0, 1], "CS Ring Modulator"),
        effects.AUTO_SYNTH: ([86, 2, 87, 81, 9, 38, 1800, 100, 64, 84, 114, 60, 127, 3, 50, 1], TREM, 7, 6, "org.oscairn.tremolo.yamaha-auto-synth",
                             "dc2a241261c1f9db3362e16de095bef18039e83c7958adb3490a2b6042143c79",
                             [86, 2, 87, 17, 56, 1600, 180, 100, 64, 84, 50, -4, 127, 3, 50, 1], "Auto Synth"),
        effects.SPIRALIZER_P: ([104, 60, 120, 1, 6, 2, 1, 12, 14, 41, 0, 0, 0, 0, 0, 1], TREM, 8, 7, "org.oscairn.tremolo.yamaha-spiralizer-p",
                               "7329f95fb254e13a62fa9300291d7011db422202d6f292823ac1629240584e94",
                               [-1.00937, 60, 120, 1, 7, 2, 1, 12, 14, -23], "Spiralizer P"),
        effects.TEMPO_SPIRALIZER_P: ([17, 67, 110, 2, 0, 1, 0, 48, 3, 100, 0, 0, 0, 0, 1, 1], TREM, 9, 7,
                                     "org.oscairn.tremolo.yamaha-tempo-spiralizer-p",
                                     "0d6dca6b0d053e5cb91008d516172bc2fe7a9192b17573ed7310f0ee16186b6e",
                                     [17, 67, 110, 2, 1, 1, 0, 48, 3, 36, 1], "Tempo Spiralizer P"),
        effects.SPIRALIZER_F: ([152, 84, 52, 0, 11, 0, 0, 1, 8, 64, 0, 0, 0, 0, 0, 1], TREM, 8, 8, "org.oscairn.tremolo.yamaha-spiralizer-f",
                               "2cca1ad76ac4aa354c6f0970323483706230a14195407484842cd00ef2a3948b",
                               [1.00937, 84, 52, 0, 12, 0, 0, 1, 8, 0], "Spiralizer F"),
        effects.TEMPO_SPIRALIZER_F: ([2, 69, 120, 2, 4, 0, 1, 27, 0, 1, 0, 0, 0, 0, 0, 1], TREM, 9, 8,
                                     "org.oscairn.tremolo.yamaha-tempo-spiralizer-f",
                                     "41823a0a3f3c7ab0b7607697bd59e6ee7ab92196cd74cdfc11f811dcf2f36c49",
                                     [2, 69, 120, 2, 5, 0, 1, 27, 0, -63, 0], "Tempo Spiralizer F"),
        effects.CONTROL_FLANGER: ([20, 10, 104, 96, 2, 30, 95, 0, 0, 0, 0, 0, 0, 0, 0, 0], CHOR, 19, 3, "org.oscairn.chorus.yamaha-control-flanger",
                                  "4ddeffc826a10a0b78253adbf96ffc9a1af91f1c83d9ee0a1313708661f4adf0",
                                  [20, 10, 104, 96, 3, 30, 95], "Control Flanger"),
        effects.CONTROL_PHASER: ([64, 35, 78, 84, 1, 1, 18, 97, 0, 0, 0, 0, 0, 0, 0, 0], CHOR, 20, 4, "org.oscairn.chorus.yamaha-control-phaser",
                                 "4e966a018f40750d29d34991cfa16c2ef6dafb7baee7402f752c66650e6b2fb8",
                                 [64, 35, 78, 84, 1, 2, 18, 97], "Control Phaser"),
    }
    NO_MASTER = (effects.DYNAMIC_RING_MODULATOR, effects.AUTO_SYNTH, effects.CONTROL_FLANGER, effects.CONTROL_PHASER)
    AS_STORED = (effects.CS_RING_MODULATOR, effects.AUTO_SYNTH, effects.CONTROL_PHASER)  # on the Variation; the others are wet only there
    # the parameters read without a target: the side-chain levels and the Spiral Switch
    LACKS = {effects.RING_MODULATOR: 12, effects.DYNAMIC_RING_MODULATOR: 12, **{t: 16 for t in effects.SPIRALIZERS}}

    def convert(self, perf, version="0.7.0"):
        return TypesWithoutAMode.convert(self, perf, version)

    def test_type_numbers(self):
        self.assertEqual([effects.type_name(t) for t in self.CASES],
                         ["0C 00", "0C 10", "0C 08", "0C 30", "0C 38", "0C 39", "0C 3A", "0C 3B", "04 08", "05 18"])
        self.assertLessEqual(set(self.CASES), set(effects.TYPES_070))

    def test_each_insertion_is_its_type_and_model_at_070(self):
        for t, (raw, (plugin, item_type, picker), pset, type_, model, sha, values, name) in self.CASES.items():
            for version in ("0.7.0", "0.7.1", "0.10.0", "1.0.0"):
                with self.subTest(name, version=version):
                    _, doc, states, sounds = self.convert(self.insertion(t, raw), version)
                    node = self.node(doc)
                    self.assertEqual((node["plugin"]["id"], node["name"]), (plugin, name))
                    state = states[node["key"]].state
                    self.assertValues(oscs(state)[1], pset, type_, values)
                    self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                    item = {"type": item_type, "id": model, "sha256": sha}
                    self.assertEqual(node["itemChoices"], [{"picker": picker, "value": type_, **item}])
                    self.assertEqual(node["assets"], [oscairn.model_asset(item_type, model, sha)])
                    self.assertIn(item, doc["dependencies"]["items"])
                    self.assertEqual(effect_items(sounds[0][0]), [item])
            self.assertEqual(self.said(t), {})

    def test_before_070_they_stay_not_built(self):
        for t, (raw, _, _, _, model, _, _, name) in self.CASES.items():
            for version in (None, "0.5.2", "0.6.0", "0.6.1", "0.6.99"):
                for perf in (self.insertion(t, raw, box=1), self.bus("Variation", t, raw), self.bus("Master Effect", t, raw)):
                    with self.subTest(name, version=version):
                        rep, doc, _, _ = self.convert(perf, version)
                        self.assertNotIn(name, [n["name"] for n in doc["nodes"]])
                        self.assertNotIn(model, [i["id"] for i in doc["dependencies"].get("items", [])])
                        self.assertFalse([c for c in doc["controls"] if c["targets"]])
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                            for i in rep.items + rep.parts[0]["items"]))

    def test_the_gate(self):
        self.assertLessEqual(set(self.CASES), effects.type_models_enabled("0.7.0") - effects.type_models_enabled("0.6.99"))

    def test_a_070_package_beside_an_older_plugin_does_not_open_them(self):
        for t, (raw, (plugin, *_), *_) in self.CASES.items():
            class Mixed(performance.Plugins):
                def package_version(self, plugin_id, old=plugin):
                    return "0.6.1" if plugin_id == old else "0.7.0"
            _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(t, raw)), "x.pfm", Waves(None, None, []), Mixed())
            self.assertIsNone(self.node(doc))

    def test_law_ends(self):
        # the knobs' own ends lie inside the plugin's: 0.67 Hz and a little over 5 kHz with the fine knob's sixteen steps on top
        inside = {(effects.RING_MODULATOR, 0): (-112.234, 57.458)}
        for t, (_, (plugin, *_), pset, *_, values, name) in self.CASES.items():
            for end in (0, 1):
                raw = [effects.RAW_RANGES[t].get(n, (0, 0))[end] for n in range(1, 17)]
                got, out = effects.BUILT[t][3](raw)
                self.assertEqual((len(got), out), (len(values), []), name)
                for i, v in enumerate(got):
                    want = inside.get((t, i), effects.PARAMS[plugin][pset << 8 | i])[end]
                    self.assertAlmostEqual(v, want, delta=1e-3 if (t, i) in inside else 1e-6 * max(1, abs(want)), msg=f"{name} {i}")

    def test_values_outside_the_ranges_stay_in_the_plugins(self):
        for t, (_, (plugin, *_), pset, *_, name) in self.CASES.items():
            for v in (0, 127, 1000, 16383):
                for i, x in enumerate(effects.BUILT[t][3]([v] * 16)[0]):
                    low, high = effects.PARAMS[plugin][pset << 8 | i][:2]
                    self.assertTrue(low <= x <= high, f"{name} {i}: {x} from {v}")

    def test_the_ring_modulators_frequency(self):
        # the steps of 44100 / 65536 Hz the reference's sine was measured at: {(coarse, fine): step}
        measured = {(0, 0): 1, (1, 0): 2, (2, 0): 3, (8, 0): 9, (16, 0): 17, (32, 0): 38, (48, 0): 93, (64, 0): 225, (80, 0): 547, (96, 0): 1330,
                    (101, 0): 1756, (106, 0): 2317, (112, 0): 3233, (120, 0): 5040, (127, 0): 7434, (0, 127): 17, (43, 71): 126,
                    (64, 16): 265, (64, 32): 306, (64, 64): 387, (64, 96): 468, (64, 127): 547, (94, 58): 1968}
        for (coarse, fine), step in measured.items():
            semitones = effects.ring_modulator([coarse, fine] + [64] * 14)[0][0]
            self.assertAlmostEqual(440 * 2 ** (semitones / 12) * 65536 / 44100, step, places=6, msg=(coarse, fine))
        self.assertAlmostEqual(effects.ring_step(143), 18066, delta=1)
        steps = [effects.ring_step(i) for i in range(144)]
        self.assertEqual(steps, sorted(set(steps)))

    def test_the_spirals_speed_goes_both_ways(self):
        for v, hz in ((1, -39.7), (28, -9.76), (128, 0), (152, 1.01), (240, 17.5), (255, 39.7)):  # Table #60 as printed
            self.assertAlmostEqual(effects.spiralizer(False)([v] + [1] * 15)[0][0], hz, delta=0.05)

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.RING_MODULATOR, 4, 1026, 104), (effects.DYNAMIC_RING_MODULATOR, 1, 1280, 64),
                                (effects.CS_RING_MODULATOR, 3, 1538, 100), (effects.AUTO_SYNTH, 8, 1799, 542),
                                (effects.SPIRALIZER_P, 1, 2048, 11.43951), (effects.TEMPO_SPIRALIZER_P, 9, 2312, 10),
                                (effects.SPIRALIZER_F, 1, 2048, 39.7), (effects.TEMPO_SPIRALIZER_F, 15, 2314, 1),
                                (effects.CONTROL_FLANGER, 1, 4864, 84), (effects.CONTROL_PHASER, 5, 5124, 3)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want, places=3)
        for t, (raw, *_, values, name) in self.CASES.items():
            lacks = self.LACKS.get(t)
            moved = [effects.plugin_param(t, n, raw)[0] for n in effects.RAW_RANGES[t] if n != lacks]
            # each parameter moves its own; the ring modulator's coarse and fine knobs move one
            self.assertEqual(sorted(moved), sorted([*range(len(values)), *([0] if t == effects.RING_MODULATOR else [])]), name)
            if lacks:
                rep, _, _, _ = self.convert(self.insertion(t, raw, box=lacks))
                self.assertIn(f"Insertion Effect A Parameter {lacks}: the {name} plugin has no parameter for it",
                              [i["note"] for i in rep.parts[0]["items"]])

    def test_variation_and_master_effect(self):
        for t, (raw, _, pset, type_, model, _, values, name) in self.CASES.items():
            with self.subTest(name):
                stored, want = list(raw), list(values)
                if t not in self.AS_STORED:  # a stored Dry/Wet of 0 plays wet only
                    flanger = t == effects.CONTROL_FLANGER
                    stored[6 if flanger else 9] = 0
                    want[9 if t in effects.SPIRALIZERS else -1] = 127 if flanger else 63
                rep, doc, states, _ = self.convert(self.bus("Variation", t, stored))
                state = states[self.node(doc, "variation")["key"]].state
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], model)
                self.assertValues(oscs(state)[1], pset, type_, want)
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Variation" in i["note"] for i in rep.items))
                rep, doc, states, _ = self.convert(self.bus("Master Effect", t, raw))
                node = self.node(doc, "master-effect")
                if t in self.NO_MASTER:
                    self.assertIsNone(node)
                    self.assertTrue(any(f"{name}: the type has no Master Effect use" in i["note"] for i in rep.items))
                else:  # it keeps its Dry/Wet
                    self.assertValues(oscs(states[node["key"]].state)[1], pset, type_, values)
                    self.assertTrue(any(f"{name} is measured as an insertion only, not as the Master Effect" in i["note"] for i in rep.items))

    def test_what_the_models_lack_is_reported(self):
        ring, dynamic, cs, synth = effects.RING_MODULATOR, effects.DYNAMIC_RING_MODULATOR, effects.CS_RING_MODULATOR, effects.AUTO_SYNTH
        phaser, flanger = effects.SPIRALIZER_P, effects.CONTROL_FLANGER
        for t, change, params in (
                (ring, {5: 127}, [5]), (ring, {5: 126}, []), (ring, {4: 0, 5: 127}, []), (dynamic, {1: 1}, [1]),
                (cs, {3: 201}, [3]), (cs, {8: 1}, [8]), (synth, {2: 1}, [2]), (synth, {2: 1, 3: 0}, []),
                (phaser, {1: 240}, [1]), (phaser, {1: 16}, [1]), (phaser, {1: 239}, []), (phaser, {1: 240, 3: 109}, []),
                (effects.SPIRALIZER_F, {1: 240, 3: 127}, []), (flanger, {4: 127}, [4]), (flanger, {4: 126}, []),
                *((t, {16: 0}, [16]) for t in effects.SPIRALIZERS)):
            with self.subTest(effects.display_name(t), change=change):
                self.assertEqual(list(self.said(t, change)), [f"Insertion-A Parameter {n}" for n in params])
        for t, does, level in ((ring, "keeps its own oscillator", "Modulator"), (dynamic, "follows its own input", "Side Chain")):
            (note,) = self.said(t, side_chain=3).values()
            self.assertEqual(note, f"side-chain from Part 4: the tremolo & rotary plugin has no side-chain input yet, so it {does}; "
                                   f"its {level} Input Level (parameter 12) has no target")


class BeatRepeatsSliceAndVinylBreakFrom070(unittest.TestCase):
    """The four Beat Repeats, Slice and Vinyl Break: effects >= 0.7.0 (oscairn/effects#92)."""

    insertion, bus = TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    node, said, assertValues = TypesFrom061.node, TypesFrom061.said, TypesFrom061.assertValues
    TREM, DLY = (effects.TREMOLO_ROTARY, "org.oscairn.effects.tremolo-model", "tremolo"), (effects.DELAY, "org.oscairn.effects.delay-model", "model")
    REPEAT = ("org.oscairn.delay.yamaha-beat-repeat", "ba84a9a13b9f6cd8e740bc0f84ea988ab194867b3761787eb757b9f3db620c3b")
    # type: (raw, (plugin, item type, picker), parameter set, Type, model, model hash, values, node name)
    CASES = {
        effects.BEAT_REPEAT_EVEN: ([1, 6, 0, 68, 35, 38, 127, 92, 50, 100, 2, 74, 63, 99, 0, 2, 48, 34, 78, 0, 3], DLY, 9, 6, *REPEAT,
                                   [1, 84, 3, 68, 35, 38, 1, 28, -14, 0, 0, 2, 0, 48, 34, 78, 2, 1000, 6.3, 36, 5], "Beat Repeat (even)"),
        effects.SLICE: ([7, 48, 3, 32, 100, 12, 6, 20, 5, 100, 0, 0, 22, 70, 46, 60], TREM, 10, 9, "org.oscairn.tremolo.yamaha-slice",
                        "d6a3709ba5ced46cb7739c679e572663168826c10c646d0f7661d2a3cc49690d",
                        [7, 48, 12, 3, 32, 5, 6, 36, 20, 250, 6, 4000, -4, 36], "Slice"),
        effects.VINYL_BREAK: ([0, 3, 51, 0, 0, 0, 0, 0, 0, 100, 87, 0, 0, 0, 0, 0], DLY, 10, 7, "org.oscairn.delay.yamaha-vinyl-break",
                              "b89ae94854355e1b306f962b96668cd4bb7c99a5f248986e99f7a26116a137e5", [0, 3, 4.5, 36, 2], "Vinyl Break"),
        effects.BEAT_REPEAT_EVEN_TRIPLET: ([1, 10, 0, 100, 0, 0, 96, 69, 64, 127, 0, 74, 0, 79, 0, 1, 100, 0, 0, 0, 0], DLY, 9, 6, *REPEAT,
                                           [1, 50, 0, 100, 0, 0, 0.50794, 5, 0, 0, 0, 1, 0, 100, 0, 0, 0, 1000, 0, 63, 0],
                                           "Beat Repeat (evn+tri.)"),
        effects.BEAT_REPEAT_FREE: ([1, 74, 0, 40, 0, 80, 127, 64, 64, 100, 2, 32, 16, 99, 1, 0, 100, 28, 0, 1, 4], DLY, 9, 6, *REPEAT,
                                   [1, 74, 4, 40, 0, 80, 1, 0, 0, 1, 0, 0, 1, 100, 28, 0, 2, 89.12509, 1.6, 36, 5], "Beat Repeat (free)"),
        effects.BEAT_REPEAT_TRIPLET: ([0, 5, 1, 92, 0, 0, 1, 64, 64, 64, 1, 57, 40, 98, 0, 0, 70, 24, 42, 0, 4], DLY, 9, 6, *REPEAT,
                                      [0, 64, 4, 92, 0, 0, -1, 0, 0, 0, 1, 0, 0, 70, 24, 42, 1, 375.83740, 4, 0, 4.75], "Beat Repeat (triplet)"),
    }
    # the parameters reported at the raw values above
    SAID = {effects.BEAT_REPEAT_EVEN: [1, 5], effects.SLICE: [1], effects.VINYL_BREAK: [2], effects.BEAT_REPEAT_EVEN_TRIPLET: [1],
            effects.BEAT_REPEAT_FREE: [1, 5, 15, 20], effects.BEAT_REPEAT_TRIPLET: [1]}

    def convert(self, perf, version="0.7.0"):
        return TypesWithoutAMode.convert(self, perf, version)

    def test_type_numbers(self):
        self.assertEqual([effects.type_name(t) for t in self.CASES], ["0C 78", "0C 50", "0C 70", "0C 7A", "0C 7B", "0C 79"])
        self.assertLessEqual(set(self.CASES), set(effects.TYPES_070))

    def test_each_insertion_is_its_type_and_model_at_070(self):
        for t, (raw, (plugin, item_type, picker), pset, type_, model, sha, values, name) in self.CASES.items():
            for version in ("0.7.0", "0.7.1", "0.10.0", "1.0.0"):
                with self.subTest(name, version=version):
                    _, doc, states, sounds = self.convert(self.insertion(t, raw), version)
                    node = self.node(doc)
                    self.assertEqual((node["plugin"]["id"], node["name"]), (plugin, name))
                    state = states[node["key"]].state
                    self.assertValues(oscs(state)[1], pset, type_, values)
                    self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (type_, model, sha))
                    item = {"type": item_type, "id": model, "sha256": sha}
                    self.assertEqual(node["itemChoices"], [{"picker": picker, "value": type_, **item}])
                    self.assertEqual(node["assets"], [oscairn.model_asset(item_type, model, sha)])
                    self.assertIn(item, doc["dependencies"]["items"])
                    self.assertEqual(effect_items(sounds[0][0]), [item])
            self.assertEqual(list(self.said(t)), [f"Insertion-A Parameter {n}" for n in self.SAID[t]])

    def test_before_070_they_stay_not_built(self):
        for t, (raw, _, _, _, model, _, _, name) in self.CASES.items():
            for version in (None, "0.5.2", "0.6.0", "0.6.1", "0.6.99"):
                for perf in (self.insertion(t, raw, box=1), self.bus("Variation", t, raw), self.bus("Master Effect", t, raw)):
                    with self.subTest(name, version=version):
                        rep, doc, _, _ = self.convert(perf, version)
                        self.assertNotIn(name, [n["name"] for n in doc["nodes"]])
                        self.assertNotIn(model, [i["id"] for i in doc["dependencies"].get("items", [])])
                        self.assertFalse([c for c in doc["controls"] if c["targets"]])
                        self.assertTrue(any(i["note"].startswith(f"type {effects.type_name(t)} is not built in the effects plugins yet")
                                            for i in rep.items + rep.parts[0]["items"]))

    def test_the_gate(self):
        self.assertLessEqual(set(self.CASES), effects.type_models_enabled("0.7.0") - effects.type_models_enabled("0.6.99"))

    def test_a_070_package_beside_an_older_plugin_does_not_open_them(self):
        for t, (raw, (plugin, *_), *_) in self.CASES.items():
            class Mixed(performance.Plugins):
                def package_version(self, plugin_id, old=plugin):
                    return "0.6.1" if plugin_id == old else "0.7.0"
            _, (doc, _), _, _ = fx.convert(pfm.write(self.insertion(t, raw)), "x.pfm", Waves(None, None, []), Mixed())
            self.assertIsNone(self.node(doc))

    def test_every_length_is_the_printed_part_of_a_beat(self):
        # Table #48's parts of a beat at the Lengths the three short lists offer
        parts = {0: 256, 2: 192, 7: 128, 11: 96, 19: 64, 21: 48, 24: 32, 28: 24, 34: 16, 40: 12, 50: 8, 64: 6, 84: 4, 94: 3, 107: 2, 117: 1.5, 127: 1}
        for t, want in ((effects.BEAT_REPEAT_EVEN, [256, 128, 64, 32, 16, 8, 4, 2, 1]),
                        (effects.BEAT_REPEAT_TRIPLET, [192, 96, 48, 24, 12, 6, 3, 1.5, 1]),
                        (effects.BEAT_REPEAT_EVEN_TRIPLET, [256, 192, 128, 96, 64, 48, 32, 24, 16, 12, 8, 6, 4, 3, 2, 1.5, 1])):
            self.assertEqual(effects.RAW_RANGES[t][2], (0, len(want) - 1))
            self.assertEqual([parts[effects.beat_repeat_length(t, v)] for v in range(len(want))], want)
        self.assertEqual([effects.beat_repeat_length(effects.BEAT_REPEAT_FREE, v) for v in range(128)], list(range(128)))

    def test_law_ends(self):
        inside = {(effects.VINYL_BREAK, 2): (30, -30),  # a higher Speed Adjust is slower
                  (effects.BEAT_REPEAT_TRIPLET, 1): (2, 127),  # 1/192 of a beat
                  **{(t, 17): (14.12538, 21100) for t in effects.BEAT_REPEATS}}
        for t, (_, (plugin, *_), pset, *_, values, name) in self.CASES.items():
            for end in (0, 1):
                raw = [effects.RAW_RANGES[t].get(n, (0, 0))[end] for n in range(1, 22)]
                got, out = effects.BUILT[t][3](raw)
                self.assertEqual((len(got), out), (len(values), []), name)
                for i, v in enumerate(got):
                    self.assertAlmostEqual(v, inside.get((t, i), effects.PARAMS[plugin][pset << 8 | i])[end], places=4, msg=f"{name} {i}")

    def test_values_outside_the_ranges_stay_in_the_plugins(self):
        for t, (_, (plugin, *_), pset, *_, name) in self.CASES.items():
            for v in (0, 127, 1000, 16383):
                for i, x in enumerate(effects.BUILT[t][3]([v] * 21)[0]):
                    low, high = effects.PARAMS[plugin][pset << 8 | i][:2]
                    self.assertTrue(low <= x <= high, f"{name} {i}: {x} from {v}")

    def test_boxes_move_the_insertions(self):
        # Assignable Knob 1 at the top, +32: half the parameter's values
        for t, n, pid, want in ((effects.BEAT_REPEAT_EVEN, 2, 2305, 127), (effects.BEAT_REPEAT_EVEN, 21, 2306, 4),
                                (effects.BEAT_REPEAT_TRIPLET, 1, 2304, 1), (effects.BEAT_REPEAT_TRIPLET, 7, 2310, 0),
                                (effects.BEAT_REPEAT_EVEN_TRIPLET, 16, 2315, 2), (effects.BEAT_REPEAT_FREE, 12, 2321, 3548.13389),
                                (effects.SLICE, 2, 2561, 98), (effects.VINYL_BREAK, 1, 2560, 1), (effects.VINYL_BREAK, 3, 2562, -25.5)):
            with self.subTest(t=effects.type_name(t), n=n):
                _, doc, states, _ = self.convert(self.insertion(t, self.CASES[t][0], box=n, knob=1023))
                (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
                self.assertEqual(target["param"], pid)
                self.assertAlmostEqual(oscs(states[target["node"]].state)[1][pid], want, places=3)
        for t, (raw, *_, values, name) in self.CASES.items():  # each parameter moves its own, but Slice's Phase Reset
            moved = [effects.plugin_param(t, n, raw)[0] for n in effects.RAW_RANGES[t] if (t, n) != (effects.SLICE, 11)]
            self.assertEqual(sorted(moved), list(range(len(values))), name)
        rep, _, _, _ = self.convert(self.insertion(effects.SLICE, self.CASES[effects.SLICE][0], box=11))
        self.assertIn("Insertion Effect A Parameter 11: the Slice plugin has no parameter for it", [i["note"] for i in rep.parts[0]["items"]])

    def test_variation_and_master_effect(self):
        for t, (raw, _, pset, type_, model, _, values, name) in self.CASES.items():
            with self.subTest(name):
                stored, want = list(raw), list(values)
                stored[9] = 0  # a stored Dry/Wet of 0 plays wet only
                want[{effects.SLICE: 13, effects.VINYL_BREAK: 3}.get(t, 19)] = 63
                rep, doc, states, _ = self.convert(self.bus("Variation", t, stored))
                state = states[self.node(doc, "variation")["key"]].state
                self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state))[1], model)
                self.assertValues(oscs(state)[1], pset, type_, want)
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Variation" in i["note"] for i in rep.items))
                rep, doc, states, _ = self.convert(self.bus("Master Effect", t, raw))  # it keeps its Dry/Wet
                self.assertValues(oscs(states[self.node(doc, "master-effect")["key"]].state)[1], pset, type_, values)
                self.assertTrue(any(f"{name} is measured as an insertion only, not as the Master Effect" in i["note"] for i in rep.items))

    def test_what_the_models_lack_is_reported(self):
        even, triplet, both, free = effects.BEAT_REPEATS
        for t, change, params in (
                (even, {9: 64}, [1]), (even, {5: 0, 6: 0}, [1]), (even, {2: 3}, [1, 2, 5]), (even, {2: 4}, [1, 5]), (even, {2: 0}, [1, 2, 5]),
                (triplet, {5: 1}, [1, 5]), (triplet, {6: 1}, [1, 5]), (triplet, {8: 127}, [1, 8]), (triplet, {8: 126}, [1]),
                (triplet, {9: 1}, [1, 9]), (triplet, {12: 33}, [1, 12]), (triplet, {12: 34}, [1]), (triplet, {11: 2, 12: 33}, [1]),
                (triplet, {12: 102}, [1]), (triplet, {12: 102, 13: 41}, [1, 13]), (triplet, {12: 101, 13: 41}, [1]),
                (triplet, {11: 0, 12: 127, 13: 127}, [1]), (both, {15: 1}, [1, 15]), (both, {20: 1}, [1, 20]),
                *((free, {2: v}, [1, 2, 5, 15, 20]) for v in (0, 24, 61, 103, 125)), (free, {2: 25}, [1, 5, 15, 20]),
                (effects.SLICE, {1: 6}, [1]), (effects.SLICE, {11: 1}, [1, 11]), (effects.SLICE, {11: 2}, [1, 11])):
            with self.subTest(effects.display_name(t), change=change):
                self.assertEqual(list(self.said(t, change)), [f"Insertion-A Parameter {n}" for n in params])
        late = "the reference's triplet steps come 1 to 3 ms late, the model's do not"
        for divide in range(5, 12):
            self.assertEqual(self.said(effects.SLICE, {1: divide})["Insertion-A Parameter 1"] == late, divide in (6, 9))


class UnusedSlots(unittest.TestCase):
    """Boxes on the slots SPX Hall and VCM EQ 501 do not use (oscairn/effects#24): dropped, and nothing is lost."""

    def test_a_box_on_an_unused_slot_is_not_an_audible_loss(self):
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "coverage_report.py")
        spec = importlib.util.spec_from_file_location("coverage_report", path)
        report = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(report)
        hall, eq = effects.REVERB_01_02, effects.VCM_EQ_501
        raw = {hall: [20, 10, 5, 4, 49, 0, 0, 0, 0, 64, 5, 3, 64, 8, 70, 0], eq: [40, 180, 0, 49, 180, 30, 84, 180, 30, 100, 180, 100, 180, 180, 0, 0]}
        unused = {(hall, n) for n in range(6, 10)} | {(eq, 15), (eq, 16)}
        for version in (None, "0.5.1", "0.6.0"):
            # SPX Hall 15, Feedback Level, is a real one the plugin lacks before 0.6.0
            for t, n in sorted(unused | ({(hall, 15)} if version != "0.6.0" else set())):
                with self.subTest(t=effects.type_name(t), n=n, version=version):
                    rep, doc, _, _ = TypesWithoutAMode().convert(TypesWithoutAMode().insertion(t, raw[t], box=n), version)
                    self.assertFalse([c for c in doc["controls"] if c["targets"]])
                    (item,) = [i for i in rep.parts[0]["items"] if i["block"].startswith("part.ctrlbox") and i["status"] == "dropped"]
                    ((kind, label, _),) = report.gaps({"items": [], "parts": [{"engine": "AWM2", "items": [item]}]})
                    self.assertEqual("unused by this type" in item["note"], (t, n) in unused)
                    self.assertEqual((kind, report.audible(kind, label)[0]), ("controller", "no" if (t, n) in unused else "yes"))


class DamperResonanceAndSpxHallFeedback(unittest.TestCase):
    """Damper Resonance with the sustain pedal, and SPX Hall's Feedback Level: effects >= 0.6.0 (oscairn/effects#75)."""

    convert, insertion, bus = TypesWithoutAMode.convert, TypesWithoutAMode.insertion, TypesWithoutAMode.bus
    HALL = [20, 10, 63, 4, 49, 0, 0, 0, 0, 64, 29, 3, 64, 8, 70, 0]
    MODEL, SHA = "org.oscairn.reverb.yamaha-damper-resonance", "19a0dec5f79f4f401adf3c9dfc2fb9825cf98ab07cd59c66a45089fe2cfc973f"
    OLDER = (None, "0.4.5", "0.5.0", "0.5.2", "0.5.9")

    def damper(self, control=0, mix=35, **kw):
        return self.insertion(effects.DAMPER_RESONANCE, [0] * 9 + [mix] + [0] * 5 + [control], **kw)

    def node(self, doc, role="insertion-a"):
        return next((n for n in doc["nodes"] if n.get("role") == role), None)

    def pedal(self, doc):
        """(the control the sustain pedal's assignment plays, the assignment) of a Performance's or Sound's document."""
        (a,) = [a for a in doc["assignments"] if a["control"] == "footswitch:1"]
        (c,) = [c for c in doc["controls"] if c["id"] == a["id"]]
        return c, a

    def damper_at(self, doc, **positions):
        """The Damper (0-127) with the controls at these positions, by the host's summing rule: the base, every target's offset, the
        sum limited to the range."""
        total, bases = 0, set()
        for c in doc["controls"]:
            for t in c["targets"]:
                if t.get("param") == 4352:
                    at = controls.table_at(t["curve"]["points"], positions.get(c["name"].replace(" ", "_"), c["value"]))
                    self.assertTrue(t["relative"])
                    bases.add(t["base"])
                    total += t["start"] + (t["end"] - t["start"]) * at - 0.5
        (base,) = bases
        return 127 * min(1, max(0, base + total))

    def test_an_insertion_is_its_type_and_model_at_060(self):
        _, doc, states, sounds = self.convert(self.damper(68, 36))
        node = self.node(doc)
        self.assertEqual((node["plugin"]["id"], node["name"]), (effects.REVERB, "Damper Resonance"))
        state = states[node["key"]].state
        self.assertEqual(oscs(state), (2, {2: 7.0, 4352: 68.0, 4353: -28.0}))  # the pedal is up when a Performance loads
        self.assertEqual(effects.decode_mode_model_body(effects.decode_oscs_body(state)), (7, self.MODEL, self.SHA))
        item = {"type": "org.oscairn.effects.reverb-model", "id": self.MODEL, "sha256": self.SHA}
        self.assertEqual(node["itemChoices"], [{"picker": "model", "value": 7, **item}])
        self.assertEqual(effect_items(sounds[0][0]), [item])

    def test_the_pedal_adds_to_the_stored_control_up_to_127(self):
        for stored in (0, 40, 68, 127):
            _, doc, _, sounds = self.convert(self.damper(stored))
            for d in (doc, sounds[0][0]):  # the Performance's, and the Sound's own
                with self.subTest(stored=stored, format=d["format"]):
                    control, assignment = self.pedal(d)
                    self.assertEqual((control["name"], control["value"], len(control["targets"])), ("Sustain Pedal", 0.0, 1))
                    self.assertEqual(control["targets"][0]["node"], self.node(d)["key"])
                    self.assertEqual((assignment["kind"], assignment["passes"]), ("control", True))  # it still holds the notes
                    for cc in (0, 20, 64, 127):
                        self.assertAlmostEqual(self.damper_at(d, Sustain_Pedal=cc / 127), min(127, stored + cc))
            self.assertEqual(self.pedal(doc)[1]["part"], doc["parts"][0]["id"])
            self.assertEqual(doc["physicalControls"]["footswitch:1"], {"latch": False})

    def test_a_box_on_the_control_adds_to_the_pedal(self):
        rep, doc, states, _ = self.convert(self.damper(20, box=16, knob=1023))  # Assignable Knob 1 at the top, +32: 64 steps
        self.assertEqual(oscs(states[self.node(doc)["key"]].state)[1][4352], 84)
        for knob, cc, want in ((0, 0, 20), (1, 0, 83.5), (0, 50, 70), (1, 30, 113.5), (1, 127, 127)):
            self.assertAlmostEqual(self.damper_at(doc, Assign_1=knob, Sustain_Pedal=cc / 127), want)
        self.assertTrue(any("a box moves it beside the sustain pedal" in i["note"] for i in rep.parts[0]["items"]))

    def test_a_foot_switch_box_shares_the_pedals_control(self):
        perf = self.damper(10, box=10)
        fx.set_values(perf["parts"][0], ("ctrlbox", 0), "part.ctrlbox", _={"Controller Set Source": 5})
        _, doc, _, _ = self.convert(perf)
        control, assignment = self.pedal(doc)
        self.assertEqual([t["param"] for t in control["targets"]], [4353, 4352])
        self.assertTrue(assignment["passes"])

    def test_each_part_and_insertion_has_its_own_target(self):
        first, second = self.damper(25)["parts"][0], self.damper(26)["parts"][0]
        ins(second, 1, effects.DAMPER_RESONANCE, **{"10": 29, "16": 5})
        _, doc, _, _ = self.convert(fx.performance(first, second))
        pedals = [c for c in doc["controls"] if c["name"] == "Sustain Pedal"]
        self.assertEqual([[round(127 * t["base"]) for t in c["targets"]] for c in pedals], [[25], [26, 5]])
        self.assertEqual([(a["part"], a["id"]) for a in doc["assignments"] if a["control"] == "footswitch:1"], [(c["part"], c["id"]) for c in pedals])

    def test_no_pedal_where_none_reaches_it(self):
        off, deaf = self.damper(), self.damper()
        fx.set_values(off["parts"][0], ("p1",), "part.p1", _={"Insertion FX A Switch": 0})
        fx.set_values(deaf["parts"][0], ("p1",), "part.p1", _={"Receive Sustain / Sostenuto": 0})
        variation = self.bus("Variation", effects.DAMPER_RESONANCE, [0] * 15 + [40])
        for name, perf in (("off", off), ("deaf", deaf), ("variation", variation), ("another type", self.insertion(effects.SPX_ROOM, [1] * 16))):
            with self.subTest(name):
                rep, doc, states, _ = self.convert(perf)
                self.assertNotIn("footswitch:1", [a["control"] for a in doc["assignments"]])
                self.assertNotIn("footswitch:1", doc.get("physicalControls", {}))
                if name == "deaf":
                    self.assertTrue(any("does not move Damper Resonance" in i["note"] for i in rep.parts[0]["items"]))
                if name == "variation":  # wet only, as the other reverbs there
                    self.assertEqual(oscs(states[self.node(doc, "variation")["key"]].state)[1], {2: 7.0, 4352: 40.0, 4353: 63.0})
                    notes = " | ".join(i["note"] for i in rep.items if i["status"] == "approximated")
                    self.assertIn("the sustain pedal does not reach it", notes)
                    self.assertIn("Damper Resonance is measured as an insertion only", notes)

    def test_before_060_damper_resonance_stays_not_built(self):
        for version in self.OLDER:
            with self.subTest(version=version):
                rep, doc, _, _ = self.convert(self.damper(40, box=16), version)
                self.assertIsNone(self.node(doc))
                self.assertFalse([c for c in doc["controls"] if c["targets"]])
                self.assertNotIn("footswitch:1", [a["control"] for a in doc["assignments"]])
                self.assertNotIn("footswitch:1", doc.get("physicalControls", {}))
                self.assertTrue(any(i["note"].startswith("type 0D 30 is not built in the effects plugins yet") for i in rep.parts[0]["items"]))

    def test_spx_hall_feedback_from_060(self):
        for raw, want in ((70, 6), (64, 0), (1, -63), (127, 63)):
            rep, doc, states, _ = self.convert(self.insertion(effects.REVERB_01_02, self.HALL[:14] + [raw, 0]))
            _, params = oscs(states[self.node(doc)["key"]].state)
            self.assertEqual((params[1], params[2], params[1033], params[1034]), (4, 0, 0, want))
            self.assertNotIn("Insertion-A Parameter 15", [i["param"] for i in rep.parts[0]["items"]])
        for kind, note in (("Reverb", "3 % smaller"), ("Variation", "not as the Variation")):
            for raw, reported in ((70, True), (64, False)):
                rep, doc, states, _ = self.convert(self.bus(kind, effects.REVERB_01_02, self.HALL[:14] + [raw, 0]))
                self.assertEqual(oscs(states[self.node(doc, kind.lower())["key"]].state)[1][1034], raw - 64)
                self.assertEqual([note in i["note"] for i in rep.items if i["param"] == f"{kind} Parameter 15"], [True] if reported else [])

    def test_a_box_on_spx_hall_feedback_from_060(self):
        rep, doc, states, _ = self.convert(self.insertion(effects.REVERB_01_02, self.HALL, box=15, knob=1023))
        (target,) = [c for c in doc["controls"] if c["name"] == "Assign 1"][0]["targets"]
        self.assertEqual(target["param"], 1034)
        self.assertEqual(oscs(states[target["node"]].state)[1][1034], 63)  # +6 and 63 steps, limited
        self.assertFalse([i for i in rep.parts[0]["items"] if i["block"].startswith("part.ctrlbox")])

    def test_before_060_spx_hall_has_no_feedback(self):
        for version in self.OLDER:
            with self.subTest(version=version):
                rep, doc, states, _ = self.convert(self.insertion(effects.REVERB_01_02, self.HALL, box=15), version)
                state = states[self.node(doc)["key"]].state
                params = oscs(state)[1] if isinstance(state, bytes) else {int(ln.split("=")[0]) for ln in state.splitlines()[1:]}
                self.assertIn(1033, params)
                self.assertNotIn(1034, params)
                items = {(i["param"], i["status"]) for i in rep.parts[0]["items"]}
                self.assertIn(("Insertion-A Parameter 15", "dropped"), items)
                self.assertIn(("Controller Set Destination", "dropped"), items)

    def test_the_other_tank_reverbs_have_no_feedback_at_060(self):
        for t, mode in ((effects.REVERB_01_30, 5), (effects.REVERB_01_01, 6)):
            rep, doc, states, _ = self.convert(self.insertion(t, self.HALL))
            self.assertNotIn(mode << 8 | 10, oscs(states[self.node(doc)["key"]].state)[1])
            self.assertIn(("Insertion-A Parameter 15", "dropped"), [(i["param"], i["status"]) for i in rep.parts[0]["items"]])
