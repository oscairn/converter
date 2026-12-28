"""Tests for Roland ZEN-Core calibration tables, Drum Kits (DKIT), SuperNATURAL Acoustic (SNAC), and expanded MFX."""
import contextlib
import io
import math
import os
import struct
import tempfile
import unittest

from perfconv import cli, effects, organ, oscairn, pcm, plugins as plugin_catalog, va
from perfconv.sources.roland import (
    calibration,
    convert as roland_convert,
    drums,
    keys,
    mfx as roland_mfx,
    sn_acoustic,
    svd,
    svz,
    zencore,
)
from tests.test_roland_convert import _decode_osmp_from_state


def _pcm16_pulse(frames: int = 256) -> bytes:
    samples = [int(round(22000.0 * math.exp(-i / 60.0) * math.sin(2.0 * math.pi * 120.0 * i / 44100.0))) for i in range(frames)]
    return struct.pack(f"<{frames}h", *samples)


class TestCalibrationTables(unittest.TestCase):
    def test_tvf_cutoff_resonance_env_lfo_monotonic_and_bounded(self):
        prev_cut = -1
        prev_res = -1
        for raw in range(0, 1024, 16):
            c_old = calibration.calibrate_tvf_cutoff(raw, native_1c=False)
            c_new = calibration.calibrate_tvf_cutoff(raw, native_1c=True)
            self.assertGreaterEqual(c_old, prev_cut)
            self.assertEqual(c_new, raw)
            self.assertTrue(0 <= c_old <= 1023)
            prev_cut = c_old

            r_old = calibration.calibrate_tvf_resonance(raw, native_1c=False)
            r_new = calibration.calibrate_tvf_resonance(raw, native_1c=True)
            self.assertGreaterEqual(r_old, prev_res)
            self.assertTrue(0 <= r_old <= 127)
            self.assertTrue(0 <= r_new <= 127)
            prev_res = r_old

        # 48 kHz SVF bounds
        self.assertAlmostEqual(calibration.tvf_cutoff_hz(0), 20.0, places=3)
        self.assertAlmostEqual(calibration.tvf_cutoff_hz(1023), 23760.0, places=1)
        self.assertEqual(calibration.clamp_svf_q(0.01), 0.25)
        self.assertEqual(calibration.clamp_svf_q(500.0), 128.0)
        self.assertEqual(calibration.clamp_svf_cutoff(30000.0), 23760.0)

        # Keyfollow: 0% -> 64, +100% -> 96, +200% -> 127, -200% -> 0
        self.assertEqual(calibration.calibrate_tvf_keyfollow(0), 64)
        self.assertEqual(calibration.calibrate_tvf_keyfollow(100), 96)
        self.assertEqual(calibration.calibrate_tvf_keyfollow(200), 127)
        self.assertEqual(calibration.calibrate_tvf_keyfollow(-200), 0)

        # Envelope times & LFO1 rate monotonic
        prev_env = -1
        prev_lfo = -1
        for raw in range(0, 128):
            e_old = calibration.calibrate_env_time(raw, native_1c=False)
            self.assertGreaterEqual(e_old, prev_env)
            self.assertEqual(calibration.calibrate_env_time(raw, native_1c=True), raw)
            prev_env = e_old

            l_old = calibration.calibrate_lfo1_rate(raw, native_1c=False)
            self.assertGreaterEqual(l_old, prev_lfo)
            self.assertTrue(0 <= l_old <= 63)
            prev_lfo = l_old

    def test_tva_bias_maps_to_amp_scaling_breakpoints(self):
        self.assertEqual(calibration.tva_bias_to_amp_scaling(60, 0, 0), {})
        lower = calibration.tva_bias_to_amp_scaling(60, 0, -50)
        self.assertLess(lower["amp_scaling_offset1"], 0)
        self.assertEqual(lower["amp_scaling_offset4"], 0)
        upper = calibration.tva_bias_to_amp_scaling(60, 1, 50)
        self.assertEqual(upper["amp_scaling_offset1"], 0)
        self.assertGreater(upper["amp_scaling_offset4"], 0)
        both = calibration.tva_bias_to_amp_scaling(60, 2, -40)
        self.assertEqual(both["amp_scaling_offset1"], both["amp_scaling_offset4"])
        tilt = calibration.tva_bias_to_amp_scaling(60, 3, 50)
        self.assertEqual(tilt["amp_scaling_offset1"], -tilt["amp_scaling_offset4"])

    def test_tva_bias_emitted_in_converted_zencore_tone(self):
        tone = zencore.ZenCoreTone(
            common=zencore.ToneCommon(name="Biased Pad"),
            partials=[zencore.Partial(
                index=1, enabled=True,
                osc=zencore.OscillatorBlock(osc_type="VA", va_wave="Saw"),
                tvf=zencore.TvfBlock(filter_type="LPF", slope="-24dB", cutoff=512, resonance=256, keyfollow=100),
                tva=zencore.TvaBlock(level=110, bias_point=60, bias_direction=1, bias_level=-60),
            )],
        )
        raw = svz.pack_svz([("ZCOR", zencore.pack_zcor(tone))])
        bank = zencore.parse_svz(raw, "bias.svz")
        plugins = plugin_catalog.Plugins(versions={pcm.PLUGIN_ID: "0.13.4"})
        _, (_, _), sounds, _ = roland_convert.convert_bank(bank, "bias.svz", plugins)
        _, elements, _ = _decode_osmp_from_state(sounds[0][1]["node-1"].state)
        self.assertEqual(elements[0]["fil_keyfollow"], 96)
        self.assertEqual(elements[0]["fil_cutoff"], calibration.calibrate_tvf_cutoff(512, native_1c=False))
        self.assertEqual(elements[0]["fil_resonance"], calibration.calibrate_tvf_resonance(256, native_1c=False))
        self.assertLess(elements[0]["amp_scaling_offset4"], 0)


class TestExpandedMfx(unittest.TestCase):
    def test_newly_calibrated_mfx_types_map_cleanly(self):
        plugins = plugin_catalog.Plugins(versions={
            effects.EQ: "0.7.0",
            effects.AMP_CHAIN_PLUGIN: "0.7.0",
            effects.ROTARY: "0.6.0",
            effects.TREMOLO_ROTARY: "0.7.0",
            effects.DELAY: "0.7.0",
            effects.REVERB: "0.12.0",
        })
        new_ids = {
            12: effects.EQ,
            13: effects.EQ,
            14: effects.EQ,
            29: effects.AMP_CHAIN_PLUGIN,
            58: effects.ROTARY,
            66: effects.TREMOLO_ROTARY,
            78: effects.DELAY,
            79: effects.DELAY,
            88: effects.REVERB,
            89: effects.REVERB,
            90: effects.REVERB,
        }
        for mid, expected_plugin in new_ids.items():
            with self.subTest(mfx_id=mid):
                mapped = roland_mfx.map_mfx(mid, (64, 64, 64, 64, 64), plugins=plugins)
                self.assertIsNotNone(mapped)
                self.assertEqual(mapped.plugin_id, expected_plugin)
        # Total mapped MFX count is now >= 65
        mapped_total = sum(1 for _, (_, ok) in zencore.MFX_TYPES.items() if ok)
        self.assertGreaterEqual(mapped_total, 65)


class TestRolandDrumKit(unittest.TestCase):
    def _sample_kit(self) -> drums.DrumKit:
        return drums.DrumKit(
            name="TR-909 Studio",
            level=112,
            comp_eq_switches=(True, True, False, False, False, False),
            keys=[
                drums.DrumKey(
                    key=36, name="909 Kick", enabled=True, receive_note_off=False, assign_single=True,
                    mute_group=0, level=120, pan=0, coarse_tune=-2, fine_tune=5, vel_sens=40,
                    tvf_type="LPF", tvf_cutoff=880, tvf_resonance=120,
                    tva_env_times=(0, 24, 48, 20), tva_env_levels=(127, 90, 0, 0),
                    eq_low_db=4, eq_high_db=-2, comp_eq_group=1,
                    partials=[
                        drums.DrumKeyPartial(wave_bank="Embedded", wave_id_l=7001, vel_low=1, vel_high=90, level=108),
                        drums.DrumKeyPartial(wave_bank="Embedded", wave_id_l=7002, vel_low=91, vel_high=127, level=127),
                    ],
                ),
                drums.DrumKey(
                    key=42, name="Closed Hat", enabled=True, receive_note_off=False,
                    mute_group=1, level=100, pan=-18, pan_random=4,
                    partials=[drums.DrumKeyPartial(wave_bank="ROM", wave_id_l=9042, vel_low=1, vel_high=127)],
                ),
                drums.DrumKey(
                    key=46, name="Open Hat", enabled=True, receive_note_off=True,
                    mute_group=1, level=104, pan=-18,
                    partials=[drums.DrumKeyPartial(wave_bank="ROM", wave_id_l=9046, vel_low=1, vel_high=127)],
                ),
                drums.DrumKey(key=38, name="Disabled Rim", enabled=False),
            ],
            mfx=zencore.MfxBlock(mfx_type=30, mfx_name="Compressor", bypass=False, params=(16, 44, 60, 48, 110)),
        )

    def test_dkit_pack_parse_roundtrip_and_sampler_conversion(self):
        kit = self._sample_kit()
        raw_dkit = drums.pack_dkit(kit)
        parsed = drums.parse_dkit(raw_dkit)
        self.assertEqual(parsed.name, "TR-909 Studio")
        self.assertEqual(parsed.level, 112)
        self.assertEqual(parsed.comp_eq_switches[:2], (True, True))
        self.assertEqual(len(parsed.keys), 4)
        self.assertEqual(len(parsed.keys[0].partials), 2)
        self.assertEqual(parsed.keys[1].mute_group, 1)
        self.assertEqual(parsed.keys[2].receive_note_off, True)
        self.assertEqual(parsed.mfx.mfx_type, 30)

        w1 = svz.WaveHeader(wave_id=7001, name="KickSoft", sample_rate=44100, channels=1, bit_depth=16, frame_count=256, loop_start=0, loop_end=0, loop_mode=0, root_key=36)
        w2 = svz.WaveHeader(wave_id=7002, name="KickHard", sample_rate=44100, channels=1, bit_depth=16, frame_count=256, loop_start=0, loop_end=0, loop_mode=0, root_key=36)
        svz_bytes = svz.pack_svz([
            ("DKIT", raw_dkit),
            ("WAVE", svz.pack_wave_header(w1, _pcm16_pulse(256))),
            ("WAVE", svz.pack_wave_header(w2, _pcm16_pulse(256))),
        ])
        bank = zencore.parse_svz(svz_bytes, "kit.svz")
        self.assertEqual(len(bank.drum_kits), 1)
        cov = zencore.bank_coverage(bank)
        self.assertEqual(cov["drum_kits"], 1)
        self.assertEqual(cov["drum_keys_active"], 3)
        self.assertIn("1 drum kits", zencore.format_coverage(cov))

        plugins = plugin_catalog.Plugins(versions={pcm.PLUGIN_ID: "0.15.0", effects.DYNAMICS: "0.7.0"})
        rep, (doc, states), sounds, assets = roland_convert.convert_bank(bank, "kit.svz", plugins)
        self.assertEqual(len(sounds), 1)
        sdoc, sstates = sounds[0]
        self.assertEqual([n["plugin"]["id"] for n in sdoc["nodes"]], [pcm.PLUGIN_ID, effects.DYNAMICS])

        part, elements, wids = _decode_osmp_from_state(sstates["node-1"].state)
        self.assertEqual(part["drum_kit"], 1)
        self.assertEqual(len(elements), 3)
        self.assertEqual(len(wids), 3)
        # Kick key 36: single assign, EQ enabled, 2 velocity layers packed into .owf
        self.assertEqual((elements[0]["key_lo"], elements[0]["key_hi"]), (36, 36))
        self.assertEqual(elements[0]["eq_type"], 1)
        self.assertEqual(elements[0]["key_assign"], 0)
        # Closed & Open hats share mute_group 1 -> alternate_group=1
        self.assertEqual(elements[1]["alternate_group"], 1)
        self.assertEqual(elements[2]["alternate_group"], 1)
        self.assertEqual(elements[2]["receive_note_off"], 1)
        # Unresolved ROM waves 9042 & 9046 logged cleanly
        self.assertEqual(set(rep.parts[0]["zencore_rom_waves_missing"]), {9042, 9046})
        self.assertTrue(any(k.endswith(".owf") for k in assets))


class TestSuperNaturalAcoustic(unittest.TestCase):
    def test_snac_roundtrip_and_multi_engine_routing(self):
        tones = [
            sn_acoustic.SuperNaturalAcousticTone(
                name="Solo Violin", family="Strings", sub_model="Solo Violin",
                tone_color=12, attack=8, vibrato_rate=60, vibrato_depth=44,
                legato=True, portamento_time=18, articulation_noise=36,
                body_resonance=64, stereo_width=96,
                mfx=zencore.MfxBlock(mfx_type=80, mfx_name="Hall Reverb", bypass=False, params=(48, 16, 80)),
            ),
            sn_acoustic.SuperNaturalAcousticTone(
                name="SN Concert AP", family="Acoustic Piano", sub_model="Grand",
                tone_color=10, body_resonance=76, articulation_noise=48,
            ),
            sn_acoustic.SuperNaturalAcousticTone(
                name="SN Rhodes", family="Electric Piano", sub_model="73 Tine",
                tone_color=8, body_resonance=72, dynamics_sens=80,
            ),
            sn_acoustic.SuperNaturalAcousticTone(
                name="SN Tonewheel", family="Organ", sub_model="Jazz B3",
                articulation_noise=40, body_resonance=92,
            ),
            sn_acoustic.SuperNaturalAcousticTone(
                name="SN Analog Lead", family="Synth", sub_model="Poly Lead",
                tone_color=20, legato=True, portamento_time=24,
            ),
        ]
        # Pack into a FANTOM-0 .SVD with a 5-zone Scene referencing all 5 SN-Acoustic tones
        scene = zencore.ZenCoreScene(
            name="SN Orchestra",
            tempo=110.0,
            zones=[
                zencore.SceneZone(part=i + 1, enabled=True, midi_channel=i + 1, tone_name=t.name)
                for i, t in enumerate(tones)
            ],
        )
        chunks = [("SNAC", sn_acoustic.pack_snac(t)) for t in tones] + [("SCEN", zencore.pack_scen(scene))]
        raw_svd = svd.pack_svd(chunks, form_type="FT0 ", backup_wrapper=True, hardware_model="FANTOM-07")

        bank = svd.parse_svd(raw_svd, source_name="SN_ORCH.SVD")
        self.assertEqual(len(bank.sn_acoustic_tones), 5)
        self.assertEqual(bank.sn_acoustic_tones[0].family, "Strings")
        self.assertEqual(bank.sn_acoustic_tones[0].sub_model, "Solo Violin")
        self.assertEqual(bank.sn_acoustic_tones[0].articulation_noise, 36)

        cov = zencore.bank_coverage(bank)
        self.assertEqual(cov["sn_acoustic_tones"], 5)
        self.assertIn("5 SN-Acoustic", zencore.format_coverage(cov))

        plugins = plugin_catalog.Plugins(versions={
            pcm.PLUGIN_ID: "0.15.0",
            keys.PIANO_PLUGIN_ID: "0.4.0",
            keys.EP_PLUGIN_ID: "0.4.0",
            organ.PLUGIN_ID: "0.3.0",
            va.PLUGIN_ID: "0.12.0",
            effects.REVERB: "0.12.0",
            effects.ROTARY: "0.6.0",
        })
        rep, (doc, states), sounds, assets = roland_convert.convert_bank(bank, "SN_ORCH.SVD", plugins)
        self.assertEqual(len(sounds), 5)
        # Verify each family routed to its dedicated Oscairn plugin
        sound_plugins = [sdoc["nodes"][0]["plugin"]["id"] for sdoc, _ in sounds]
        self.assertEqual(sound_plugins, [
            pcm.PLUGIN_ID,
            keys.PIANO_PLUGIN_ID,
            keys.EP_PLUGIN_ID,
            organ.PLUGIN_ID,
            va.PLUGIN_ID,
        ])
        # Solo Violin (Strings, stereo_width=96, articulation_noise=36) has 3 partials: L body, R body, bow noise
        v_part, v_els, _ = _decode_osmp_from_state(sounds[0][1]["node-1"].state)
        self.assertEqual(len(v_els), 3)
        self.assertEqual(v_part["mono"], 1)
        self.assertEqual(v_els[2]["osc_type"], 7)  # PinkNoise bow rosin articulation on Sampler >= 0.15.0

        # Dry-run CLI check on the .SVD
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "SN_ORCH.SVD")
            with open(path, "wb") as f:
                f.write(raw_svd)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["convert", "--from", "roland-fantom", "--content", path, "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertIn("5 SN-Acoustic", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
