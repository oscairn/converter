"""Tests for Roland .svz container parsing, ZEN-Core Tone/Scene/MDLa decoding, and --dry-run CLI."""
import contextlib
import io
import os
import struct
import tempfile
import unittest

from perfconv import cli, sources
from perfconv.sources.roland import svz, zencore


def _pcm_tone(name="Grand Piano", wave_id_l=101, wave_id_r=102, wave_bank="ROM", mfx_type=80):
    p1 = zencore.Partial(
        index=1, enabled=True,
        key_low=21, key_high=108, key_fade_low=2, key_fade_high=2,
        vel_low=1, vel_high=127, vel_fade_low=4, vel_fade_high=0,
        osc=zencore.OscillatorBlock(
            osc_type="PCM", wave_bank=wave_bank, wave_id_l=wave_id_l, wave_id_r=wave_id_r, wave_gain=6,
        ),
        pitch=zencore.PitchBlock(coarse=0, fine=-3, random_depth=2, keyfollow=100,
                                 env_depth=4, env_times=(10, 20, 30, 40), env_levels=(0, 2, 0, 0)),
        tvf=zencore.TvfBlock(filter_type="LPF", slope="-24dB", cutoff=820, resonance=120,
                             keyfollow=50, vel_sens=40, env_depth=32,
                             env_times=(5, 45, 60, 35), env_levels=(127, 90, 70, 0)),
        tva=zencore.TvaBlock(level=120, vel_sens=48, pan=-12, pan_random=4, pan_alternate=2,
                             env_times=(2, 50, 70, 40), env_levels=(127, 100, 64, 0)),
        lfo1=zencore.LfoBlock(waveform="SIN", rate=42, pitch_depth=3),
        lfo2=zencore.LfoBlock(waveform="TRI", rate=18, tvf_depth=8),
    )
    p2 = zencore.Partial(
        index=2, enabled=True,
        osc=zencore.OscillatorBlock(osc_type="PCM", wave_bank="Embedded", wave_id_l=5001, wave_id_r=0),
        tvf=zencore.TvfBlock(filter_type="HPF", slope="-12dB", cutoff=240, resonance=20),
        tva=zencore.TvaBlock(level=88, pan=14),
    )
    return zencore.ZenCoreTone(
        common=zencore.ToneCommon(
            name=name, category_id=1, category="Acoustic Piano",
            level=110, pan=0, bend_up=2, bend_down=2,
            structure_12="Booster", structure_34="Normal", booster_12=12,
            partial_switches=(True, True, False, False),
            tone_eq_switch=True,
        ),
        partials=[p1, p2, zencore.Partial(index=3, enabled=False), zencore.Partial(index=4, enabled=False)],
        matrix=zencore.MatrixControl(routes=[
            zencore.MatrixRoute(1, "Modulation (CC1)", 2, "Cutoff", 40, (True, True, False, False)),
            zencore.MatrixRoute(6, "Velocity", 4, "Level", 24, (True, False, False, False)),
        ]),
        mfx=zencore.MfxBlock(
            mfx_type=mfx_type, mfx_name=zencore.MFX_TYPES[mfx_type][0],
            mapped_in_phase1b=zencore.MFX_TYPES[mfx_type][1],
            bypass=False, params=(50, 120, -6),
            control_routes=[zencore.MfxControlRoute(1, "Modulation (CC1)", 0, 32)],
        ),
    )


def _va_supersaw_paired_tone(name="Hybrid XMOD"):
    p1 = zencore.Partial(
        index=1, enabled=True,
        osc=zencore.OscillatorBlock(osc_type="VA", va_wave="Square", pulse_width=40, pw_mod_depth=18),
        tvf=zencore.TvfBlock(filter_type="LPF2", slope="-12dB", cutoff=640, resonance=300),
        lfo1=zencore.LfoBlock(waveform="STEP", rate=64, tempo_sync=True, tvf_depth=25,
                              step_curves=(0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15)),
        step_lfo_enabled=True,
    )
    p2 = zencore.Partial(
        index=2, enabled=True,
        osc=zencore.OscillatorBlock(osc_type="SuperSAW", va_wave="SuperSAW", supersaw_detune=64, supersaw_mix=96),
        tvf=zencore.TvfBlock(filter_type="PKG", slope="-12dB", cutoff=500, resonance=180),
    )
    p3 = zencore.Partial(
        index=3, enabled=True,
        osc=zencore.OscillatorBlock(osc_type="PCM-Sync", wave_bank="ROM", wave_id_l=303),
        tvf=zencore.TvfBlock(filter_type="LPF3", slope="-24dB", cutoff=700, resonance=220),
    )
    p4 = zencore.Partial(
        index=4, enabled=True,
        osc=zencore.OscillatorBlock(osc_type="Noise", va_wave="Noise"),
        tvf=zencore.TvfBlock(filter_type="BPF", slope="-12dB", cutoff=420, resonance=90),
    )
    return zencore.ZenCoreTone(
        common=zencore.ToneCommon(
            name=name, category_id=4, category="Synth Lead",
            mono=True, legato=True, portamento_switch=True, portamento_time=35,
            structure_12="Ring", structure_34="XMOD",
            partial_switches=(True, True, True, True),
        ),
        partials=[p1, p2, p3, p4],
        matrix=zencore.MatrixControl(routes=[
            zencore.MatrixRoute(5, "Aftertouch", 12, "XMOD Depth", 55, (True, True, True, True)),
        ]),
        mfx=zencore.MfxBlock(mfx_type=5, mfx_name="Step Filter", mapped_in_phase1b=False, bypass=False),
    )


def _sample_scene(name="Stage Split"):
    return zencore.ZenCoreScene(
        name=name, tempo=124.5, chorus_type=41, reverb_type=80, ifx_types=(15, 70),
        zones=[
            zencore.SceneZone(part=1, enabled=True, key_low=0, key_high=59, transpose=-12,
                              level=105, pan=-8, chorus_send=20, reverb_send=40, tone_name="Synth Bass"),
            zencore.SceneZone(part=2, enabled=True, key_low=60, key_high=127, transpose=0,
                              level=115, pan=8, chorus_send=15, reverb_send=55, tone_name="Grand Piano"),
        ],
    )


class SvzContainerTests(unittest.TestCase):
    def test_riff_and_direct_svza_containers_parse_cleanly(self):
        payload = zencore.pack_hdr("Test Bank", category_id=4, format_version=2)
        riff_bytes = svz.pack_svz([("HDRa", payload), ("XTRA", b"\x01\x02\x03")])
        c = svz.parse_svz_container(riff_bytes)
        self.assertEqual(c.form_type, "SVZa")
        self.assertEqual([ch.fourcc for ch in c.chunks], ["HDRa", "XTRA"])
        self.assertEqual(c.chunks[1].data, b"\x01\x02\x03")

        # Direct SVZa container with 4-byte version header
        body = svz.pack_chunk("HDRa", payload)
        direct = b"SVZa" + struct.pack("<IHH", 4 + len(body), 3, 0) + body
        c2 = svz.parse_svz_container(direct)
        self.assertEqual(c2.form_type, "SVZa")
        self.assertEqual(c2.format_version, 3)
        self.assertEqual([ch.fourcc for ch in c2.chunks], ["HDRa"])

    def test_malformed_and_truncated_containers_raise_svz_format_error(self):
        bad_inputs = [
            b"",
            b"RIFF",
            b"NOTSVZ0000000000",
            b"RIFF" + struct.pack("<I", 4) + b"WAVE",
            b"RIFF" + struct.pack("<I", 100) + b"SVZa",  # size past EOF
            b"RIFF" + struct.pack("<I", 12) + b"SVZa" + b"ZCOR" + struct.pack("<I", 99),  # chunk past EOF
            b"RIFF" + struct.pack("<I", 8) + b"SVZa" + b"BAD",  # truncated chunk header
        ]
        for raw in bad_inputs:
            with self.subTest(raw=raw[:16]):
                with self.assertRaises(svz.SvzFormatError):
                    svz.parse_svz_container(raw)


class ZenCoreParserTests(unittest.TestCase):
    def test_pcm_tone_with_embedded_wave_matrix_and_mfx(self):
        tone = _pcm_tone()
        wave = svz.WaveHeader(
            wave_id=5001, name="UserHammer", sample_rate=44100, channels=1, bit_depth=16,
            frame_count=44100, loop_start=1000, loop_end=40000, loop_mode=1, root_key=60,
        )
        raw = svz.pack_svz([
            ("HDRa", zencore.pack_hdr("Grand Piano", category_id=1, format_version=2)),
            ("ZCOR", zencore.pack_zcor(tone)),
            ("WAVE", svz.pack_wave_header(wave, b"\x00\x00" * 16)),
        ])
        bank = zencore.parse_svz(raw, "grand.svz")
        self.assertEqual(len(bank.tones), 1)
        self.assertEqual(len(bank.embedded_waves), 1)
        self.assertEqual(bank.embedded_waves[0].name, "UserHammer")
        self.assertEqual(bank.embedded_waves[0].wave_id, 5001)

        parsed = bank.tones[0]
        self.assertEqual(parsed.common.name, "Grand Piano")
        self.assertEqual(parsed.common.structure_12, "Booster")
        self.assertEqual(parsed.common.booster_12, 12)
        self.assertTrue(parsed.common.tone_eq_switch)
        self.assertEqual(parsed.partials[0].osc.osc_type, "PCM")
        self.assertEqual(parsed.partials[0].osc.wave_id_l, 101)
        self.assertEqual(parsed.partials[0].osc.wave_id_r, 102)
        self.assertEqual(parsed.partials[0].tvf.filter_type, "LPF")
        self.assertEqual(parsed.partials[0].tvf.cutoff, 820)
        self.assertTrue(parsed.partials[0].lfo2.active)
        self.assertEqual(parsed.partials[1].osc.wave_bank, "Embedded")
        self.assertFalse(parsed.partials[2].enabled)
        self.assertEqual(len(parsed.matrix.routes), 2)
        self.assertEqual(parsed.mfx.mfx_name, "Hall Reverb")
        self.assertEqual(parsed.mfx.params, (50, 120, -6))
        self.assertEqual(len(parsed.mfx.control_routes), 1)

    def test_va_supersaw_paired_ring_xmod_and_step_lfo(self):
        tone = _va_supersaw_paired_tone()
        raw = svz.pack_svz([("ZCOR", zencore.pack_zcor(tone))])
        bank = zencore.parse_svz(raw, "hybrid.svz")
        parsed = bank.tones[0]
        self.assertEqual(parsed.common.structure_12, "Ring")
        self.assertEqual(parsed.common.structure_34, "XMOD")
        self.assertTrue(parsed.common.mono)
        self.assertTrue(parsed.common.portamento_switch)
        self.assertEqual([p.osc.osc_type for p in parsed.partials], ["VA", "SuperSAW", "PCM-Sync", "Noise"])
        self.assertEqual([p.tvf.filter_type for p in parsed.partials], ["LPF2", "PKG", "LPF3", "BPF"])
        self.assertTrue(parsed.partials[0].step_lfo_enabled)
        self.assertEqual(parsed.partials[0].lfo1.step_curves, tuple(range(16)))
        self.assertEqual(parsed.partials[1].osc.supersaw_detune, 64)

        cov = zencore.bank_coverage(bank)
        self.assertEqual(cov["tones"], 1)
        self.assertEqual(cov["partials_enabled"], 4)
        self.assertEqual(cov["osc_types"], {"Noise": 1, "PCM-Sync": 1, "SuperSAW": 1, "VA": 1})
        self.assertEqual(cov["structures"], {"Ring": 1, "XMOD": 1})
        self.assertEqual(cov["mfx_unmapped"], {"Step Filter": 1})
        self.assertIn("Structure:Ring", cov["phase1c_needed"])
        self.assertIn("Structure:XMOD", cov["phase1c_needed"])
        self.assertIn("Osc:SuperSAW", cov["phase1c_needed"])
        self.assertIn("Osc:PCM-Sync", cov["phase1c_needed"])
        self.assertIn("TVF:PKG", cov["phase1c_needed"])
        self.assertIn("StepLFO", cov["phase1c_needed"])

    def test_mdla_model_expansion_detection_and_scene_parsing(self):
        jp8 = zencore.ModelExpansionTone("JP8 Brass", "Synth Brass", 1, "JUPITER-8", 0)
        juno = zencore.ModelExpansionTone("Juno Pad", "Synth Pad", 2, "JUNO-106", 0)
        scene = _sample_scene()
        raw = svz.pack_svz([
            ("ZCOR", zencore.pack_zcor(_pcm_tone("Stage Piano"))),
            ("MDLa", zencore.pack_mdla(jp8, b"\x00" * 32)),
            ("MDLa", zencore.pack_mdla(juno, b"\x00" * 16)),
            ("SCEN", zencore.pack_scen(scene)),
            ("VEND", b"future-extension"),
        ])
        bank = zencore.parse_svz(raw, "bank.svz")
        self.assertEqual(len(bank.tones), 1)
        self.assertEqual(len(bank.model_expansions), 2)
        self.assertEqual([m.model_name for m in bank.model_expansions], ["JUPITER-8", "JUNO-106"])
        self.assertEqual(len(bank.scenes), 1)
        self.assertEqual(bank.scenes[0].name, "Stage Split")
        self.assertAlmostEqual(bank.scenes[0].tempo, 124.5)
        self.assertEqual(len(bank.scenes[0].zones), 2)
        self.assertEqual(bank.scenes[0].zones[0].transpose, -12)
        self.assertEqual(bank.unknown_chunks, ["VEND"])

        cov = zencore.bank_coverage(bank)
        self.assertEqual(cov["model_expansions"], {"JUNO-106": 1, "JUPITER-8": 1})
        self.assertEqual(cov["model_expansions_total"], 2)
        self.assertEqual(cov["scenes"], 1)
        self.assertEqual(cov["unknown_chunks"], {"VEND": 1})


class RolandCliDryRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _write_svz(self, name, chunks):
        path = os.path.join(self.tmp.name, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(svz.pack_svz(chunks))
        return path

    def test_dry_run_single_file_and_alias_folder_scan(self):
        f1 = self._write_svz("tones/pcm.svz", [
            ("ZCOR", zencore.pack_zcor(_pcm_tone("Concert Grand"))),
        ])
        self._write_svz("tones/hybrid.svz", [
            ("ZCOR", zencore.pack_zcor(_va_supersaw_paired_tone("Lead XMOD"))),
            ("MDLa", zencore.pack_mdla(zencore.ModelExpansionTone("SH Bass", "Synth Bass", 4, "SH-101", 0))),
        ])

        # Single file with --from roland-zenology --dry-run (no external engine binaries needed)
        out1, err1 = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out1), contextlib.redirect_stderr(err1):
            rc = cli.main(["convert", "--from", "roland-zenology", "--dry-run", "--content", f1])
        self.assertEqual(rc, 0)
        text1 = out1.getvalue()
        self.assertIn("ZEN-Core coverage (1 .svz files): 1 tones", text1)
        self.assertIn("PCM: 2", text1)
        self.assertIn("Booster: 1", text1)
        self.assertIn("Hall Reverb: 1", text1)

        # Folder scan via --from roland-fantom alias + deduplication
        folder = os.path.join(self.tmp.name, "tones")
        out2, err2 = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
            rc2 = cli.main(["convert", "--from", "roland-fantom", "--dry-run",
                            "--content", folder, "--content", f1])
        self.assertEqual(rc2, 0)
        text2 = out2.getvalue()
        self.assertIn("ZEN-Core coverage (2 .svz files): 2 tones", text2)
        self.assertIn("6/8 active partials", text2)
        self.assertIn("1 Model Expansions (deferred to Phase 2)", text2)
        self.assertIn("SuperSAW: 1", text2)
        self.assertIn("Ring: 1", text2)
        self.assertIn("XMOD: 1", text2)
        self.assertIn("SH-101: 1", text2)

    def test_reference_flags_fingerprint_and_refuse_missing(self):
        svz_path = self._write_svz("one.svz", [("ZCOR", zencore.pack_zcor(_pcm_tone()))])
        app_dir = os.path.join(self.tmp.name, "ZENOLOGY.vst3")
        os.makedirs(app_dir)
        with open(os.path.join(app_dir, "data.bin"), "wb") as f:
            f.write(b"zenology-ref")
        fw_file = os.path.join(self.tmp.name, "fantom-fw.bin")
        with open(fw_file, "wb") as f:
            f.write(b"firmware-ref")

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["convert", "--from", "roland-zenology", "--dry-run",
                           "--content", svz_path, "--zenology-app", app_dir, "--firmware", fw_file])
        self.assertEqual(rc, 0)
        self.assertIn("ZEN-Core coverage", out.getvalue())

        # Missing reference path refused cleanly
        with self.assertRaises(SystemExit) as ctx:
            cli.main(["convert", "--from", "roland-zenology", "--dry-run",
                      "--content", svz_path, "--zenology-app", os.path.join(self.tmp.name, "missing")])
        self.assertIn("--zenology-app: no such file or folder", str(ctx.exception))

    def test_non_dry_run_converts_cleanly_in_milestone_1b(self):
        svz_path = self._write_svz("one.svz", [("ZCOR", zencore.pack_zcor(_pcm_tone()))])
        out_dir = os.path.join(self.tmp.name, "out")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["convert", "--from", "roland-zenology", "--plugin-dir", self.tmp.name,
                           "--content", svz_path, "--out", out_dir])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "Converted Performances.olib")))

    def test_source_registration_and_listing(self):
        src = sources.get("roland-zenology")
        self.assertIs(src, sources.get("roland-fantom"))
        listing = sources.listing()
        self.assertIn("roland-zenology", listing)
        self.assertIn("roland-fantom", listing)


if __name__ == "__main__":
    unittest.main()
