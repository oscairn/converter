import math
import os
import tempfile
import unittest

from perfconv import effects, oscairn, performance, pfm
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

    def test_state(self):
        text = effects.state(effects.EQ, effects.TWO_BAND, [5, 1000.0])
        self.assertEqual(text, "oscairn-effects-1 org.oscairn.effects.eq\n1=2\n512=5.0\n513=1000.0\n")


def ins(part, i, t, on=1, **params):
    letter = "AB"[i]
    fx.set_values(part, ("ins", i), f"part.ins.{i}", _={f"Insertion-{letter} Type": t,
                                                        **{f"Insertion-{letter} Parameter {n}": v for n, v in params.items()}})
    fx.set_values(part, ("p1",), "part.p1", _={f"Insertion FX {letter} Switch": on})


class InThePart(unittest.TestCase):
    def convert(self, perf, **kw):
        rep, (doc, states), sounds, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []),
                                                            performance.Plugins(), None, None, **kw)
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
        # lag and dry/wet centred on 64, damping in tenths; the EQ (13-16) has no parameter
        p = fx.part(2, "Lead")
        ins(p, 1, effects.TEMPO_CROSS_DELAY, **{"1": 8, "2": 10, "3": 90, "4": 2, "5": 3, "6": 40, "10": 80, "14": 70})
        rep, doc, states, _ = self.convert(fx.performance(p))
        key = doc["parts"][0]["chain"][1]
        node = next(n for n in doc["nodes"] if n["key"] == key)
        self.assertEqual((node["plugin"]["id"], node["role"]), (effects.DELAY, "insertion-b"))
        self.assertEqual(states[key].state, "oscairn-effects-1 org.oscairn.effects.delay\n1=1\n256=8.0\n257=10.0\n"
                                            "258=26.0\n259=2.0\n260=0.3\n261=-24.0\n262=16.0\n")
        self.assertFalse([i for i in rep.parts[0]["items"] if i["block"] == "part.ins.1"])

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
        self.assertEqual(roles, {"Lead": None, "Lead Insertion A": "insertion-a", "Lead Insertion B": "insertion-b",
                                 "Lead 3-band EQ": "part-eq", "Lead 2-band EQ": "part-eq", "Reverb": "reverb",
                                 "Variation": "variation", "Master EQ": "master-eq"})
        self.assertEqual([n.get("role") for n in sounds[0][0]["nodes"]],
                         [None, "insertion-a", "insertion-b", "part-eq", "part-eq"])


class InThePerformance(unittest.TestCase):
    convert = InThePart.convert

    def buses(self, doc):
        return {p["name"]: p for p in doc["parts"] if p["input"]["kind"] == "bus"}

    def test_unbuilt_reverb_and_variation_are_muted_buses_without_sends(self):
        p = fx.part(2, "Lead")
        fx.set_values(p, ("p2",), "part.p2", _={"Reverb Send": 40})
        perf = fx.performance(p)
        fx.set_values(perf["common"], ("reverb",), "common.reverb", _={"Reverb Type": 0x01 * 128 + 0x10})  # REV-X Room
        rep, doc, _, _ = self.convert(perf)
        buses = self.buses(doc)
        self.assertEqual(sorted(buses), ["Reverb (type 01 10, not built yet)", "Variation (type 03 00, not built yet)"])
        self.assertTrue(all(b["mute"] and not b["chain"] for b in buses.values()))
        self.assertEqual(doc["parts"][0]["sends"], [])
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
        self.assertTrue(states[master["chain"][0]].state.startswith("oscairn-effects-1 org.oscairn.effects.dynamics\n1=1\n"))
        self.assertNotIn("common.mfx", [i["block"] for i in rep.items])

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
        # after the fader (Dry Level 64, centred: unity pan): the send makes up for the Dry Level
        self.assertAlmostEqual(send["level"], 1 / 10 ** (-6.02 / 20))
        sw = [w for w in doc["wires"] if w["send"] == var["id"]]
        self.assertEqual(len(sw), 1)
        self.assertAlmostEqual(sw[0]["level"], send["level"] * doc["parts"][0]["level"])


if __name__ == "__main__":
    unittest.main()
