import math
import unittest

from perfconv import anx, pfm, surge
from perfconv.report import Block
from tests import fixtures as fx


def convert(part, master=0):
    sec = {"converted": 0, "items": []}
    pb = {k: Block(sec, "part." + k, part[k]) for k in ("p1", "p2", "p3", "lfo")}
    root = surge.parse_state(anx.convert(part["anx"], pb, sec, master, "Test"))
    params = root.find("parameters")
    return (lambda n: float(params.find(n).get("value"))), root, sec


class Analog(unittest.TestCase):
    def test_reference_matching_options_are_on(self):
        _, root, _ = convert(fx.part(3))
        cfg = root.find("nonparamconfig")
        for o in anx.OPTIONS:
            self.assertEqual(cfg.find(o).get("v"), "1")

    def test_state_header(self):
        p = fx.part(3)
        sec = {"converted": 0, "items": []}
        pb = {k: Block(sec, "part." + k, p[k]) for k in ("p1", "p2", "p3", "lfo")}
        state = anx.convert(p["anx"], pb, sec, 0, "X")
        self.assertEqual(state[:4], b"sub3")
        self.assertEqual(int.from_bytes(state[4:8], "little"), len(state) - 32)

    def test_filters_use_the_fitted_tables(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=3, Filter_Cutoff=600)
        fx.set_values(p, ("anx", "filt", 1, "filt"), "anx.filt", Filter_Type=0)
        v, _, _ = convert(p)
        self.assertEqual(v("a_filter1_type"), 3)
        self.assertEqual(v("a_filter1_subtype"), 1)
        self.assertAlmostEqual(v("a_filter1_cutoff"), anx.TABLES["cutoffLp12"]["values"][600], 5)
        self.assertEqual(v("a_filter2_type"), 0)

    def test_lpf24_cutoff_matches_the_reference(self):
        # The reference's LPF24 at these raw cutoffs, as the plugin's cutoff (semitones) whose saw spectrum matches
        # it best at keys 48, 60 and 72 (the plugin's own table was up to 2.7 semitones sharp above raw 780).
        p = fx.part(3)
        fx.set_values(p, ("anx", "filt", 1, "filt"), "anx.filt", Filter_Type=0)
        for raw, want in ((300, -40.21), (500, -13.02), (700, 16.04), (860, 39.21), (948, 55.41), (1020, 63.39)):
            fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=1, Filter_Cutoff=raw)
            v, _, sec = convert(p)
            self.assertAlmostEqual(v("a_filter1_cutoff"), want, delta=0.35)
            self.assertFalse(any(i["param"] == "Filter Cutoff" for i in sec["items"]))

    def test_hpf24_is_hp24_clean(self):
        # HP 24 dB Clean with its own table (the Surge fork's plan, fourteenth session)
        p = fx.part(3)
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=5, Filter_Cutoff=560)
        fx.set_values(p, ("anx", "filt", 1, "filt"), "anx.filt", Filter_Type=0)
        v, _, _ = convert(p)
        self.assertEqual(v("a_filter1_type"), 5)
        self.assertEqual(v("a_filter1_subtype"), 2)
        self.assertAlmostEqual(v("a_filter1_resonance"), 0.05, 6)
        self.assertAlmostEqual(v("a_filter1_cutoff"), -7.0074, 4)
        self.assertEqual(anx.TABLES["cutoffHp24"]["checked"], [352, 992])

    def test_saw2_is_modern_saw_plus_sine(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "osc", 1, "osc"), "anx.osc", Oscillator_Wave=1, _={"Oscillator Out Level": 300})
        v, root, _ = convert(p)
        self.assertEqual(v("a_osc2_type"), anx.MODERN)
        self.assertAlmostEqual(v("a_osc2_param2"), -0.186, 6)
        self.assertEqual(root.find("parameters/a_osc2_param2").get("deform_type"), "2")
        # Surge loads a switchable control without the attribute as switched off: every mix control on
        for k in range(3):
            self.assertEqual(root.find(f"parameters/a_osc2_param{k}").get("deactivated"), "0")
        expect = anx.TABLES["osc1Level"]["values"][300] * 10 ** (1.18 / 20)
        self.assertAlmostEqual(v("a_level_o2"), min(1, expect), 5)
        self.assertEqual(v("a_mute_o2"), 0)

    def test_silent_oscillators_are_muted(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "osc", 1, "osc"), "anx.osc", _={"Oscillator Out Level": 0})
        v, _, _ = convert(p)
        self.assertEqual(v("a_mute_o2"), 1)
        self.assertEqual(v("a_mute_o1"), 0)

    def test_pulse_width_and_octave(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "osc", 0, "osc"), "anx.osc", Oscillator_Wave=2, Oscillator_Pulse_Width=64, Oscillator_Octave=1)
        v, _, _ = convert(p)
        self.assertAlmostEqual(v("a_osc1_param3"), 64 / 256, 6)
        fx.set_values(p, ("anx", "osc", 0, "osc"), "anx.osc", Oscillator_Pulse_Width=128)
        v, _, _ = convert(p)
        self.assertEqual(v("a_osc1_param3"), 0.5)  # raw 128 is the exactly symmetric pulse (no even harmonics)
        self.assertEqual(v("a_osc1_param1"), 1)
        self.assertEqual(v("a_osc1_octave"), -2)

    def test_unison(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "common"), "anx.common", Unison=1, Unison_Detune=8, Unison_Spread=8)
        v, _, _ = convert(p)
        self.assertEqual(v("a_unison_voices"), 2)
        self.assertAlmostEqual(v("a_unison_detune"), 0.0798, 6)
        self.assertAlmostEqual(v("a_unison_spread"), 0.385, 6)

    def test_polyphony_limit_is_16(self):
        v, _, _ = convert(fx.part(3))
        self.assertEqual(v("polylimit"), 16)

    def test_amp_velocity_law(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "common"), "anx.common", _={"Amplitude Level Velocity Sensitivity": 256 + 128})
        v, _, _ = convert(p)
        self.assertAlmostEqual(v("a_vca_velsense"), -12, 6)

    def test_amp_level_is_the_engine_level_alone(self):
        # The Part Volume is the Performance's (perfconv/levels.py); the table must not hold it:
        # index 431 plays -3.866 dB in the engine, -7.996 with the probes' Part Volume 100.
        p = fx.part(3)
        for f in range(2):
            fx.set_values(p, ("anx", "filt", f, "filt"), "anx.filt", _={"Filter Out Level": 64})
        fx.set_values(p, ("anx", "common"), "anx.common", _={"Amplitude Level": 431})
        v, _, _ = convert(p)
        self.assertAlmostEqual(v("a_vca_level"), -3.866, delta=0.005)
        self.assertEqual(v("a_volume"), 1.0)  # the scene at 0 dB, as the table was fitted

    def test_key_on_delay_tempo_sync(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "common"), "anx.common", _={"Key On Delay Tempo Sync Switch": 1, "Key On Delay Note Length": 10})
        v, root, _ = convert(p)
        self.assertAlmostEqual(v("a_keyon_delay"), math.log2(0.375), 6)  # 8th dotted at 120 BPM
        self.assertEqual(root.find("parameters/a_keyon_delay").get("temposync"), "1")

    def test_amp_envelope_in_analog_mode(self):
        # Every amp EG table was fitted with the envelope in analog mode; digital plays a 7 ms attack as 30 ms.
        v, _, _ = convert(fx.part(3))
        self.assertEqual(v("a_env1_mode"), 1)

    def test_short_attacks_under_the_table(self):
        p = fx.part(3)
        for index, want in ((0, -6.601), (20, (-6.601 - 4.590) / 2), (52, (-4.396 - 3.921) / 2), (96, anx.TABLES["ampAttack"]["values"][96])):
            fx.set_values(p, ("anx", "common"), "anx.common", _={"Amplitude EG Attack Time": index, "Filter Cutoff EG Attack Time": index})
            v, _, _ = convert(p)
            self.assertAlmostEqual(v("a_env1_attack"), want, 5)
            self.assertAlmostEqual(v("a_env2_attack"), want, 5)

    def test_filter_eg_sustain_holds_depth_times_level(self):
        # The reference sustains at depth x level / 511; the plugin's analog EG settles at sustain squared.
        p = fx.part(3)
        for level, held in ((0, 0.0), (41, 41 / 511), (256, 256 / 511), (511, 1.0)):
            fx.set_values(p, ("anx", "common"), "anx.common", _={"Filter Cutoff EG Sustain Level": level})
            v, _, sec = convert(p)
            self.assertAlmostEqual(v("a_env2_sustain") ** 2, held, 6)
            self.assertFalse(any(i["param"] == "Filter Cutoff EG Sustain Level" for i in sec["items"]))

    def test_amp_eg_sustain_holds_level_over_511_in_amplitude(self):
        # The reference sustains at level / 511 in amplitude (measured 0 to -54 dB); the analog EG settles at sustain squared.
        p = fx.part(3)
        for level, held in ((0, 0.0), (32, 32 / 511), (256, 256 / 511), (511, 1.0)):
            fx.set_values(p, ("anx", "common"), "anx.common", _={"Amplitude EG Sustain Level": level})
            v, _, sec = convert(p)
            self.assertAlmostEqual(v("a_env1_sustain") ** 2, held, 6)
            self.assertFalse(any(i["param"] == "Amplitude EG Sustain Level" for i in sec["items"]))

    def test_filter_eg_depth_is_half_a_semitone_a_step(self):
        # Measured on the reference as the plugin's cutoff: 0.5025 semitones a step from 256 at full EG level.
        p = fx.part(3)
        fx.set_values(p, ("anx", "filt", 1, "filt"), "anx.filt", Filter_Type=0)
        for depth, want in ((256, 0.0), (384, 64.32), (128, -64.32), (446, 95.475), (511, 96.0)):
            fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=1, Filter_Cutoff_EG_Depth=depth)
            v, _, _ = convert(p)
            self.assertAlmostEqual(v("a_filter1_envmod"), want, 3)

    def test_mono_fingered_portamento(self):
        p = fx.part(3)
        fx.set_values(p, ("p1",), "part.p1", _={"Mono/Poly Mode": 0})
        fx.set_values(p, ("p3",), "part.p3", Portamento_Mode=0, Portamento_Time=40)
        v, _, _ = convert(p, master=1)
        self.assertEqual(v("a_polymode"), 4)  # Mono (Single Trigger & Fingered Portamento)
        self.assertAlmostEqual(v("a_portamento"), anx.TABLES["portamentoTime"]["values"][40], 5)
        v, _, _ = convert(p, master=0)
        self.assertEqual(v("a_polymode"), 2)  # Mono (Single Trigger)

    def test_unmeasured_values_are_reported_not_guessed(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "osc", 0, "osc"), "anx.osc", _={"Oscillator Pitch EG Depth": 300})
        fx.set_values(p, ("anx", "fold",), "anx.fold", Modifier_Wave_Folder=100)
        _, _, sec = convert(p)
        params = {(i["status"], i["param"]) for i in sec["items"]}
        self.assertIn(("todo", "Oscillator Pitch EG Depth"), params)
        self.assertIn(("dropped", "Modifier Wave Folder"), params)

    def test_unused_modulators_are_not_reported(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "common"), "anx.common", Pitch_EG_Decay_Time=10)  # no oscillator uses the pitch EG
        _, _, sec = convert(p)
        self.assertFalse(any(i["param"] == "Pitch EG Decay Time" for i in sec["items"]))


class OscillatorPitch(unittest.TestCase):
    """The fine pitch: cents against the raw value, measured on the reference (sine, note 60, 80 raw values
    from 504 to 1008, fit within 0.04 cents): 0.1 cents a step to 80 away from 504, then 0.5, 1, 2, 5 and
    10, at 124, 294, 394 and 454; symmetric below 504."""

    def pitch(self, raw, octave=3):
        p = fx.part(3)
        fx.set_values(p, ("anx", "osc", 0, "osc"), "anx.osc", Oscillator_Pitch=raw, Oscillator_Octave=octave)
        v, root, sec = convert(p)
        return v("a_osc1_pitch"), root.find("parameters/a_osc1_pitch").get("extend_range"), sec

    def test_cents_against_raw(self):
        for raw, cents in ((504, 0), (505, 0.1), (560, 5.6), (600, 16), (700, 102), (800, 204),
                           (500, -0.4), (448, -5.6), (408, -16), (208, -204)):
            v, ext, _ = self.pitch(raw)
            self.assertAlmostEqual(v * 100, cents, 6, raw)
            self.assertEqual(ext, "0")

    def test_values_the_surge_range_cannot_hold_use_the_extended_range(self):
        for raw, cents in ((1008, 1200), (0, -1200), (964, 760), (1, -1190)):
            v, ext, _ = self.pitch(raw)
            self.assertEqual(ext, "1")
            self.assertAlmostEqual(v * 1200, cents, 6, raw)  # extended: the stored value times 12 semitones

    def test_measured_knots(self):
        for raw, cents in ((584, 8), (628, 30), (798, 200), (898, 400), (958, 700), (1008, 1200)):
            v, ext, _ = self.pitch(raw)
            self.assertAlmostEqual(v * (1200 if ext == "1" else 100), cents, 3, raw)

    def test_octave_and_pitch_are_separate_parameters_and_nothing_is_reported(self):
        v, _, sec = self.pitch(600, octave=5)  # 16 cents, two octaves up
        self.assertAlmostEqual(v * 100, 16.0, 6)
        self.assertFalse([i for i in sec["items"] if i["param"] == "Oscillator Pitch"])


class PitchLfo(unittest.TestCase):
    """The pitch LFO on voice LFO 1 and the oscillators' pitch: its swing is half the pitch EG depth's cents at
    every wave (measured on the reference at 40 raw depths; rate and depth against the plugin's render within
    0.05 % and 0.5 %, see the commit message)."""

    def part(self, depth=(309, 247, 247), wave=3, speed=176, **common):
        p = fx.part(3)
        values = {"Pitch LFO Wave": wave, "Pitch LFO Speed": speed, "Pitch LFO Key On Reset": 1}
        values.update({k.replace("_", " "): v for k, v in common.items()})
        fx.set_values(p, ("anx", "common"), "anx.common", _=values)
        for n, d in enumerate(depth):
            fx.set_values(p, ("anx", "osc", n, "osc"), "anx.osc", _={"Oscillator Pitch LFO Depth": d})
        return p

    def routing(self, root, n=1):
        r = root.find(f"parameters/a_osc{n}_pitch/modrouting")
        return None if r is None else (r.get("source"), float(r.get("depth")))

    def test_depth_in_cents(self):
        for raw, cents in ((309, 92.43), (372, 350.0), (72, -600.0), (160, -160.0), (494, 2400.0), (232, -7.6)):
            _, root, sec = convert(self.part((raw, 247, 247)))
            src, depth = self.routing(root)
            self.assertEqual(src, "17")  # voice LFO 1
            self.assertAlmostEqual(depth * 100, cents, delta=0.5, msg=raw)  # a pitch routing's depth is in semitones
            self.assertFalse([i for i in sec["items"] if "Pitch LFO" in i["param"]])
        self.assertIsNone(self.routing(convert(self.part((309, 247, 247)))[1], 2))

    def test_each_oscillator_has_its_own_depth(self):
        _, root, _ = convert(self.part((309, 372, 72)))
        self.assertAlmostEqual(self.routing(root, 1)[1] * 100, 92.43, delta=0.5)
        self.assertAlmostEqual(self.routing(root, 2)[1] * 100, 350, delta=0.5)
        self.assertAlmostEqual(self.routing(root, 3)[1] * 100, -600, delta=0.5)

    def test_waves_speed_and_phase(self):
        for wave, shape, phase, sign in ((0, 3, 0.5, -1), (1, 2, 0.0, 1), (2, 1, 0.0, 1), (3, 0, 0.0, 1), (4, 5, 0.0, 1)):
            v, root, _ = convert(self.part(wave=wave, speed=176))
            self.assertEqual(v("a_lfo0_shape"), shape)
            self.assertAlmostEqual(v("a_lfo0_phase"), phase, 6)
            self.assertAlmostEqual(v("a_lfo0_rate"), anx.TABLES["lfoSpeed"]["values"][176], 6)
            self.assertEqual(v("a_lfo0_trigmode"), 1)
            self.assertEqual(self.routing(root)[1] < 0, sign < 0)
        v, _, _ = convert(self.part(wave=3, Pitch_LFO_Phase=4))  # 90 degrees
        self.assertAlmostEqual(v("a_lfo0_phase"), 0.25, 6)
        v, _, _ = convert(self.part(wave=0, Pitch_LFO_Phase=8))  # a saw at 180 degrees: half a period, plus the ramp's half
        self.assertAlmostEqual(v("a_lfo0_phase"), 0.0, 6)

    def test_delay_and_fade_in(self):
        v, _, sec = convert(self.part(Pitch_LFO_Delay_Time=24, Pitch_LFO_Fade_In_Time=176))
        self.assertAlmostEqual(v("a_lfo0_delay"), math.log2(0.6656), 6)
        self.assertEqual(v("a_lfo0_envmode"), 1)
        self.assertAlmostEqual(v("a_lfo0_attack"), math.log2(0.957 * 1.981) + 2, 6)
        v, _, _ = convert(self.part())
        self.assertEqual(v("a_lfo0_envmode"), 0)

    def test_free_running_is_reported(self):
        _, _, sec = convert(self.part(Pitch_LFO_Key_On_Reset=0))
        self.assertIn(("approximated", "Pitch LFO Key On Reset"), {(i["status"], i["param"]) for i in sec["items"]})

    def test_a_pitch_lfo_without_depth_changes_nothing(self):
        v, root, sec = convert(self.part((247, 247, 247), wave=1, speed=100))
        self.assertEqual(v("a_lfo0_shape"), 0)
        self.assertIsNone(self.routing(root))
        self.assertFalse([i for i in sec["items"] if "Pitch LFO" in i["param"]])

    def test_extended_pitch_takes_the_depth_in_twelfths(self):
        p = self.part((309, 247, 247))
        fx.set_values(p, ("anx", "osc", 0, "osc"), "anx.osc", Oscillator_Pitch=0)
        _, root, _ = convert(p)
        self.assertEqual(root.find("parameters/a_osc1_pitch").get("extend_range"), "1")
        self.assertAlmostEqual(self.routing(root)[1] * 1200, 92.43, delta=0.5)


class TenthSession(unittest.TestCase):
    def test_five_reference_options(self):
        self.assertEqual(set(anx.OPTIONS), {"analogEnvelopeAttackClamp", "vcaVelocityAmplitudeLaw", "saturatorAlgebraicCurve",
                                            "lfoLongRelease", "filterCutoffRateMatch"})

    def test_amp_velocity_sensitivity_to_255(self):
        for s, gain in ((192, -24.0), (224, -48.0), (254, -768.0), (255, -1536.0)):
            p = fx.part(3)
            fx.set_values(p, ("anx", "common"), "anx.common", _={"Amplitude Level Velocity Sensitivity": 256 + s})
            v, _, sec = convert(p)
            self.assertAlmostEqual(v("a_vca_velsense"), gain, 6)
            self.assertFalse([i for i in sec["items"] if i["param"] == "Amplitude Level Velocity Sensitivity"])

    def portamento(self, mode):
        p = fx.part(3)
        fx.set_values(p, ("p1",), "part.p1", _={"Mono/Poly Mode": 0, "Portamento Switch": 1})
        fx.set_values(p, ("p3",), "part.p3", _={"Portamento Time Mode": mode, "Portamento Time": 64})
        _, root, sec = convert(p, master=1)
        params = root.find("parameters")
        limit = params.find("a_portamento_octave_limit")
        return params.find("a_portamento").get("porta_const_rate"), limit is not None and limit.get("value") == "1", sec

    def test_portamento_time_modes(self):
        self.assertEqual(self.portamento(0)[:2], ("1", False))  # Rate 1: constant rate
        self.assertEqual(self.portamento(1)[:2], ("0", False))  # Time 1: constant time
        self.assertEqual(self.portamento(2)[:2], ("1", True))   # Rate 2: and an octave at most
        self.assertEqual(self.portamento(3)[:2], ("0", True))
        self.assertFalse([i for i in self.portamento(3)[2]["items"] if i["param"] == "Portamento Time Mode"])

    def test_noise_tone_tilt(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "common"), "anx.common", _={"Noise Generator Out Level": 100, "Noise Generator Tone": 104})
        v, _, sec = convert(p)
        self.assertAlmostEqual(v("a_noise_tilt"), (4.48 + 7.74) / 2, 6)
        self.assertAlmostEqual(v("a_noise_tilt_freq"), (26.13 + 38.44) / 2, 6)
        self.assertFalse([i for i in sec["items"] if i["param"] == "Noise Generator Tone"])
        p = fx.part(3)
        fx.set_values(p, ("anx", "common"), "anx.common", _={"Noise Generator Out Level": 100})
        _, root, _ = convert(p)
        self.assertIsNone(root.find("parameters").find("a_noise_tilt"))  # tone 64: no tilt

    def test_ageing_moves_cutoff_and_pulse_width(self):
        def at(age):
            p = fx.part(3)
            fx.set_values(p, ("anx", "common"), "anx.common", _={"Ageing": 100 + age})
            fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=1, Filter_Cutoff=600)
            fx.set_values(p, ("anx", "osc", 0, "osc"), "anx.osc", _={"Oscillator Pulse Width": 64})
            v, _, _ = convert(p)
            return v("a_filter1_cutoff"), v("a_osc1_param3")
        (c0, w0), (c1, w1), (c2, w2) = at(0), at(-100), at(100)
        self.assertAlmostEqual(c1 - c0, 0.16, 6)
        self.assertAlmostEqual(c2 - c0, -0.05, 6)
        self.assertAlmostEqual(w1 - w0, 0.2517 - 0.2538, 6)
        self.assertAlmostEqual(w2 - w0, 0.2545 - 0.2538, 6)


class Saturators(unittest.TestCase):
    """Plan 10, sixth and tenth sessions: drive = offset + 0.75 dB x raw, the level correction after it."""

    def filter(self, raw, ftype=1):
        p = fx.part(3)
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=ftype, Filter_Cutoff=600, _={"Filter Saturator Drive": raw})
        v, root, sec = convert(p)
        return v, root, sec

    def test_filter_saturator_drive_and_gain(self):
        for raw, gain in ((8, 1.19), (48, 2.16), (80, -2.00), (4, 1.19 / 2)):
            v, root, _ = self.filter(raw)
            self.assertAlmostEqual(v("a_filter1_drive"), -42.1 + 0.75 * raw, 6)
            self.assertAlmostEqual(v("a_filter1_drive_asym"), 0.254, 6)
            self.assertAlmostEqual(v("a_filter1_output_gain"), gain, 6)
            self.assertEqual(root.find("parameters/a_filter1_drive").get("deactivated"), "0")

    def test_filter_saturator_off_and_other_types(self):
        v, root, _ = self.filter(0)
        self.assertEqual(root.find("parameters/a_filter1_drive").get("deactivated"), "1")
        v, root, _ = self.filter(48, ftype=3)  # LPF12
        self.assertAlmostEqual(v("a_filter1_drive"), -43.60 + 0.75 * 48, 6)
        v, root, sec = self.filter(48, ftype=8)  # HPF6: its offset is from one cutoff
        self.assertAlmostEqual(v("a_filter1_drive"), -38.96 + 0.75 * 48, 6)
        self.assertTrue([i for i in sec["items"] if i["param"] == "Filter Saturator Drive" and i["status"] == "approximated"])
        v, root, sec = self.filter(48, ftype=0)  # Thru: the reference bypasses it
        self.assertEqual(root.find("parameters/a_filter1_drive").get("deactivated"), "1")
        self.assertFalse([i for i in sec["items"] if i["param"] == "Filter Saturator Drive"])

    def test_filter_two_has_its_own_saturator(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "filt", 1, "filt"), "anx.filt", Filter_Type=5, Filter_Cutoff=600, _={"Filter Saturator Drive": 80})
        v, _, _ = convert(p)
        self.assertAlmostEqual(v("a_filter2_drive"), -44.02 + 60, 6)
        self.assertAlmostEqual(v("a_filter2_output_gain"), -2.00, 6)

    def test_amp_saturator(self):
        base, _, _ = convert(fx.part(3))
        for raw, gain in ((8, 0.63), (64, 1.54), (80, -0.33)):
            p = fx.part(3)
            fx.set_values(p, ("anx", "common"), "anx.common", _={"Amplitude Saturator Drive": raw})
            v, root, sec = convert(p)
            self.assertAlmostEqual(v("a_amp_drive"), -40.4 + 0.75 * raw, 6)
            self.assertAlmostEqual(v("a_amp_drive_asym"), 0.115, 6)
            self.assertAlmostEqual(v("a_vca_level") - base("a_vca_level"), gain, 6)
            self.assertEqual(root.find("parameters/a_amp_drive").get("deactivated"), "0")
            self.assertFalse([i for i in sec["items"] if i["param"] == "Amplitude Saturator Drive"])


class Drift(unittest.TestCase):
    def drift(self, raw):
        p = fx.part(3)
        fx.set_values(p, ("anx", "common"), "anx.common", _={"Voltage Drift": raw})
        return convert(p)

    def test_voltage_drift_depths(self):
        for raw, pitch, mean, cutoff in ((127, 19.9, 11.9, 5.5), (96, 5.2, 3.0, 1.12), (64, 1.8, 2.1, 0.30)):
            v, _, sec = self.drift(raw)
            self.assertAlmostEqual(v("a_segdrift_pitch"), 1.22 * pitch / 100, 6)
            self.assertAlmostEqual(v("a_segdrift_offset"), mean / 100, 6)
            self.assertAlmostEqual(v("a_segdrift_cutoff"), 1.22 * cutoff, 6)
            self.assertAlmostEqual(v("a_segdrift_time"), 2.508, 6)
            self.assertFalse([i for i in sec["items"] if i["param"] == "Voltage Drift"])

    def test_no_drift_and_between_probed_depths(self):
        v, _, _ = self.drift(0)
        self.assertEqual((v("a_segdrift_pitch"), v("a_segdrift_offset"), v("a_segdrift_cutoff")), (0, 0, 0))
        v, _, sec = self.drift(104)  # between 96 and 112
        self.assertAlmostEqual(v("a_segdrift_pitch"), 1.22 * (5.2 + 10.5) / 2 / 100, 6)
        self.assertTrue([i for i in sec["items"] if i["param"] == "Voltage Drift" and i["status"] == "approximated"])
        self.assertEqual(v("a_drift"), 0)  # Surge's own drift stays off


class Patch(unittest.TestCase):
    def test_modulation_sources_as_stored(self):
        self.assertEqual(surge.streamed_source(1), 1)
        self.assertEqual(surge.streamed_source(17), 17)  # voice LFO 1
        self.assertEqual(surge.streamed_source(23), 41)  # voice LFO 7, stored after the last source
        self.assertEqual(surge.streamed_source(29), 23)  # scene LFO 1

    def test_modulate_and_newer_parameters(self):
        patch = surge.Patch("T")
        patch.modulate(surge.MS["velocity"], "a_filter1_cutoff", 12)
        patch.set("a_keyon_delay", -2, deactivated=0)
        root = surge.parse_state(patch.state())
        r = root.find("parameters/a_filter1_cutoff/modrouting")
        self.assertEqual((r.get("source"), float(r.get("depth"))), ("1", 12.0))
        self.assertEqual(root.find("parameters/a_keyon_delay").get("type"), "2")
        with self.assertRaises(KeyError):
            patch.set("a_no_such_parameter", 1)


class PerformanceOffsets(unittest.TestCase):
    def render(self, common, part):
        from perfconv import performance
        from perfconv.waves import Waves
        from tests.test_controls import analog_patch
        p = fx.part(3)
        fx.set_values(p, ("anx", "filt", 0, "filt"), "anx.filt", Filter_Type=3, Filter_Cutoff=600, Filter_Cutoff_EG_Depth=256 + 40)
        fx.set_values(p, ("anx", "filt", 1, "filt"), "anx.filt", Filter_Type=3, Filter_Cutoff=500)
        fx.set_values(p, ("p2",), "part.p2", _={"FEG Depth": part[0], "Filter Cutoff Frequency": part[1]})
        perf = fx.performance(p)
        fx.set_values(perf, ("common", "c2"), "common.c2", _={"FEG Depth": common[0], "Cutoff Frequency": common[1]})
        rep, (doc, states), _, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), performance.Plugins(), None, None)
        v, _ = analog_patch(states)
        return v, rep

    def test_common_and_part_offsets_add_unit_for_unit(self):
        base, _ = self.render((64, 64), (64, 64))
        v, rep = self.render((65, 63), (64, 64))
        self.assertAlmostEqual(v("a_filter1_envmod") - base("a_filter1_envmod"), 1.60, 5)
        values = anx.TABLES["cutoffLp12"]["values"]
        self.assertAlmostEqual(v("a_filter1_cutoff"), values[600 - 16], 5)
        self.assertAlmostEqual(v("a_filter2_cutoff"), values[500 - 16], 5)  # both filters
        self.assertAlmostEqual(v("a_filter2_envmod"), base("a_filter2_envmod") + 1.60, 5)
        both, _ = self.render((65, 63), (65, 63))  # the Part's own value adds to the Performance's
        self.assertAlmostEqual(both("a_filter1_envmod") - base("a_filter1_envmod"), 3.20, 5)
        self.assertAlmostEqual(both("a_filter1_cutoff"), values[600 - 32], 5)
        self.assertFalse(any(i["param"] in ("FEG Depth", "Filter Cutoff Frequency") and i["status"] == "dropped"
                             for p in rep.parts for i in p["items"]))
        self.assertFalse(any(i["param"] in ("FEG Depth", "Cutoff Frequency") and i["status"] == "dropped" for i in rep.items))


if __name__ == "__main__":
    unittest.main()
