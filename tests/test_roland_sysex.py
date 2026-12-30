"""Tests for Classic Roland Analog SysEx (JUNO-106 & JX-8P .syx) -> org.oscairn.va 0.20.0 + org.oscairn.va.roland 0.1.0."""
import contextlib
import io
import json
import os
import tempfile
import unittest

from perfconv import cli, effects, oscairn, plugins as plugin_catalog, va
from perfconv.sources.roland import mfx as roland_mfx
from perfconv.sources.roland_sysex import convert as syx_convert, parser


def _plugins(va_ver: str | None = None):
    versions = {effects.CHORUS: "0.7.0"}
    if va_ver is not None:
        versions[va.PLUGIN_ID] = va_ver
    return plugin_catalog.Plugins(versions=versions)


class Juno106ParserTests(unittest.TestCase):
    def test_juno106_24_byte_and_23_byte_round_trip(self):
        patch = parser.Juno106Patch(
            name="JUNO-106 B35",
            channel=3,
            patch_num=64 + 2 * 8 + 4,  # B35 = 84
            lfo_rate=72,
            lfo_delay=18,
            dco_lfo_depth=24,
            dco_pwm_depth=90,
            dco_noise_level=12,
            vcf_cutoff=84,
            vcf_resonance=56,
            vcf_env_depth=64,
            vcf_lfo_depth=16,
            vcf_key_follow=96,
            vca_level=112,
            env_attack=10,
            env_decay=62,
            env_sustain=78,
            env_release=44,
            dco_sub_level=88,
            dco_range=16,
            pulse_on=True,
            saw_on=True,
            pwm_manual=True,
            hpf_step=2,
            vcf_env_inverted=True,
            vca_gate_mode=True,
            chorus_mode=2,
        )
        # 24-byte (with patch_num) across msg types 0x30, 0x31, 0x32
        for msg_type in (0x30, 0x31, 0x32):
            raw = parser.encode_juno106_syx(patch, msg_type=msg_type, include_patch_num=True)
            self.assertEqual(len(raw), 24)
            bank = parser.parse_syx(raw)
            self.assertEqual(len(bank.patches), 1)
            got = bank.patches[0]
            self.assertEqual(got, patch)

        # 23-byte (without patch_num)
        raw23 = parser.encode_juno106_syx(patch, msg_type=0x30, include_patch_num=False)
        self.assertEqual(len(raw23), 23)
        got23 = parser.parse_syx(raw23).patches[0]
        self.assertEqual(got23.name, "JUNO-106 Patch 01")
        self.assertIsNone(got23.patch_num)
        self.assertEqual(got23.dco_range, 16)
        self.assertTrue(got23.pulse_on)
        self.assertTrue(got23.saw_on)
        self.assertEqual(got23.chorus_mode, 2)
        self.assertEqual(got23.hpf_step, 2)
        self.assertTrue(got23.pwm_manual)
        self.assertTrue(got23.vcf_env_inverted)
        self.assertTrue(got23.vca_gate_mode)

    def test_juno106_switches_ranges_chorus_and_hpf(self):
        for dco_range in (16, 8, 4):
            for chorus_mode in (0, 1, 2):
                for hpf_step in (0, 1, 2, 3):
                    p = parser.Juno106Patch(
                        name="JUNO-106 A11",
                        patch_num=0,
                        dco_range=dco_range,
                        pulse_on=(chorus_mode == 1),
                        saw_on=(chorus_mode != 1),
                        chorus_mode=chorus_mode,
                        hpf_step=hpf_step,
                    )
                    got = parser.parse_syx(parser.encode_juno106_syx(p)).patches[0]
                    self.assertEqual(got.dco_range, dco_range)
                    self.assertEqual(got.chorus_mode, chorus_mode)
                    self.assertEqual(got.hpf_step, hpf_step)
                    self.assertEqual(got.pulse_on, chorus_mode == 1)
                    self.assertEqual(got.saw_on, chorus_mode != 1)


class Jx8pParserTests(unittest.TestCase):
    def test_jx8p_67_byte_and_68_byte_round_trip(self):
        patch = parser.Jx8pPatch(
            name="WARM BRASS",
            channel=2,
            patch_num=None,
            dco1_range=1,
            dco1_wave="Saw",
            dco1_tune=64,
            dco1_lfo_depth=12,
            dco1_env_depth=8,
            dco2_range=2,
            dco2_wave="Pulse",
            dco2_crossmod=3,
            dco2_tune=71,
            dco2_fine_tune=74,
            dco2_lfo_depth=14,
            dco2_env_depth=10,
            dco_dynamics=2,
            dco_env_mode=3,
            mix_dco1=115,
            mix_dco2=102,
            mix_env_depth=24,
            mix_dynamics=1,
            mix_env_mode=1,
            hpf_step=2,
            vcf_cutoff=76,
            vcf_resonance=42,
            vcf_lfo_depth=18,
            vcf_env_depth=68,
            vcf_key_follow=80,
            vcf_dynamics=2,
            vcf_env_mode=3,
            vca_level=110,
            vca_dynamics=2,
            vca_gate_mode=False,
            chorus_mode=1,
            lfo_wave="Sine",
            lfo_delay=22,
            lfo_rate=64,
            env1_attack=14,
            env1_decay=58,
            env1_sustain=62,
            env1_release=46,
            env1_key_follow=2,
            env2_attack=8,
            env2_decay=44,
            env2_sustain=108,
            env2_release=52,
            env2_key_follow=1,
        )
        for msg_type in (0x35, 0x36):
            raw = parser.encode_jx8p_syx(patch, msg_type=msg_type, include_patch_num=False)
            self.assertEqual(len(raw), 67)
            got = parser.parse_syx(raw).patches[0]
            self.assertEqual(got, patch)

        patch_with_num = parser.Jx8pPatch(name="STAB SYNC", patch_num=5, vca_gate_mode=True, lfo_wave="Random")
        raw68 = parser.encode_jx8p_syx(patch_with_num, msg_type=0x35, include_patch_num=True)
        self.assertEqual(len(raw68), 68)
        got68 = parser.parse_syx(raw68).patches[0]
        self.assertEqual(got68.name, "STAB SYNC")
        self.assertEqual(got68.patch_num, 5)
        self.assertTrue(got68.vca_gate_mode)
        self.assertEqual(got68.lfo_wave, "Random")

    def test_mixed_stream_skips_unknown_and_ipr_messages(self):
        juno_raw = parser.encode_juno106_syx(parser.Juno106Patch(name="JUNO-106 A11", patch_num=0))
        jx_raw = parser.encode_jx8p_syx(parser.Jx8pPatch(name="SOUNDTRACK"))
        other_mfr = bytes([0xF0, 0x43, 0x00, 0x01, 0x02, 0xF7])  # Yamaha
        juno_ipr = bytes([0xF0, 0x41, 0x32, 0x00, 0x05, 0x40, 0xF7])  # 7-byte IPR
        jx_ipr = bytes([0xF0, 0x41, 0x36, 0x00, 0x21, 0x20, 0x01, 0x22, 0x40, 0xF7])  # 10-byte IPR

        combined = other_mfr + juno_raw + juno_ipr + jx_raw + jx_ipr
        bank = parser.parse_syx(combined)
        self.assertEqual(len(bank.patches), 2)
        self.assertIsInstance(bank.patches[0], parser.Juno106Patch)
        self.assertIsInstance(bank.patches[1], parser.Jx8pPatch)
        self.assertEqual(bank.skipped_messages, 3)
        self.assertEqual(len(bank.warnings), 3)

        # Model filtering
        juno_only = parser.parse_syx(combined, model_filter="juno106")
        self.assertEqual(len(juno_only.patches), 1)
        self.assertIsInstance(juno_only.patches[0], parser.Juno106Patch)

        jx_only = parser.parse_syx(combined, model_filter="jx8p")
        self.assertEqual(len(jx_only.patches), 1)
        self.assertIsInstance(jx_only.patches[0], parser.Jx8pPatch)

    def test_empty_and_invalid_syx_raise_value_error(self):
        with self.assertRaises(ValueError):
            parser.parse_syx(b"")
        with self.assertRaises(ValueError):
            parser.parse_syx(b"not sysex at all")
        with self.assertRaises(ValueError):
            parser.parse_syx(bytes([0xF0, 0x41, 0x30, 0x00]))  # unterminated
        with self.assertRaises(ValueError):
            parser.parse_syx(bytes([0xF0, 0x43, 0x00, 0x01, 0xF7]))  # non-Roland only


class VaMappingAndArchiveTests(unittest.TestCase):
    def test_juno106_va_mapping_variants_and_chorus(self):
        cases = (
            # Both Saw + Pulse + Sub + Noise + Chorus I + HPF 3
            parser.Juno106Patch(
                name="JUNO-106 A11", patch_num=0, dco_range=8, saw_on=True, pulse_on=True,
                dco_sub_level=90, dco_noise_level=20, dco_pwm_depth=64, pwm_manual=False,
                hpf_step=3, vcf_cutoff=70, vcf_resonance=40, vcf_env_depth=50, vcf_env_inverted=False,
                vcf_lfo_depth=16, vcf_key_follow=64, vca_level=110, vca_gate_mode=False,
                env_attack=6, env_decay=48, env_sustain=80, env_release=40, chorus_mode=1,
            ),
            # Pulse only + Manual PWM + Gate VCA + Inverted VCF ENV + HPF 0 Boost + Chorus Off
            parser.Juno106Patch(
                name="JUNO-106 A12", patch_num=1, dco_range=4, saw_on=False, pulse_on=True,
                dco_pwm_depth=100, pwm_manual=True, hpf_step=0, vcf_env_depth=80,
                vcf_env_inverted=True, vca_gate_mode=True, chorus_mode=0,
            ),
            # Sub + Noise only (neither Saw nor Pulse) + Chorus II
            parser.Juno106Patch(
                name="JUNO-106 A13", patch_num=2, dco_range=16, saw_on=False, pulse_on=False,
                dco_sub_level=127, dco_noise_level=64, chorus_mode=2,
            ),
        )
        plugins = _plugins()
        for idx, patch in enumerate(cases):
            raw = parser.encode_juno106_syx(patch)
            rep, (pdoc, pstates), sounds, extra_perfs = syx_convert.convert_syx_bank(raw, f"juno_{idx}.syx", plugins)
            self.assertIsNone(rep.error)
            self.assertEqual(len(sounds), 1)
            self.assertEqual(len(extra_perfs), 0)
            va_node = pdoc["nodes"][0]
            self.assertEqual(va_node["plugin"]["id"], va.PLUGIN_ID)
            self.assertEqual(va_node["plugin"]["version"], "0.20.4")
            self.assertEqual(va_node["assets"][0]["path"], f"org.oscairn.va.model:{va.MODEL_ROLAND_JUNO_106}")
            self.assertEqual(va_node["assets"][0]["sha256"], va.MODEL_ROLAND_JUNO_106_SHA256)
            state_txt = pstates["node-1"].state.decode("utf-8")
            self.assertIn(va.MODEL_ROLAND_JUNO_106, state_txt)

            if patch.chorus_mode > 0:
                self.assertEqual(len(pdoc["nodes"]), 2)
                fx_node = pdoc["nodes"][1]
                self.assertEqual(fx_node["plugin"]["id"], effects.CHORUS)
                self.assertEqual(fx_node["assets"][0]["path"],
                                 f"org.oscairn.effects.chorus-model:{roland_mfx.ROLAND_MODELS['juno106'][2]}")
            else:
                self.assertEqual(len(pdoc["nodes"]), 1)

            if patch.hpf_step == 0:
                self.assertTrue(any(it["param"] == "HPF Boost (0)" for it in rep.parts[0]["items"]))

    def test_jx8p_va_mapping_crossmod_noise_and_envelopes(self):
        cases = (
            parser.Jx8pPatch(
                name="POLY SYNC", dco1_wave="Saw", dco2_wave="Square", dco2_crossmod=2,
                dco2_tune=76, dco2_fine_tune=70, vcf_env_mode=2, dco_env_mode=3,
                dco2_env_depth=40, mix_env_depth=30, env1_key_follow=2, chorus_mode=2,
            ),
            parser.Jx8pPatch(
                name="XMOD NOISE", dco1_wave="Pulse", dco2_wave="Noise", dco2_crossmod=3,
                mix_dco1=100, mix_dco2=80, hpf_step=3, vca_gate_mode=True, lfo_wave="Square",
                chorus_mode=0,
            ),
        )
        plugins = _plugins()
        for idx, patch in enumerate(cases):
            raw = parser.encode_jx8p_syx(patch)
            rep, (pdoc, pstates), sounds, _ = syx_convert.convert_syx_bank(raw, f"jx_{idx}.syx", plugins)
            self.assertIsNone(rep.error)
            self.assertEqual(len(sounds), 1)
            va_node = pdoc["nodes"][0]
            self.assertEqual(va_node["plugin"]["id"], va.PLUGIN_ID)
            self.assertEqual(va_node["plugin"]["version"], "0.20.4")
            self.assertEqual(va_node["assets"][0]["path"], f"org.oscairn.va.model:{va.MODEL_ROLAND_JX_8P}")
            self.assertEqual(va_node["assets"][0]["sha256"], va.MODEL_ROLAND_JX_8P_SHA256)
            state_txt = pstates["node-1"].state.decode("utf-8")
            self.assertIn(va.MODEL_ROLAND_JX_8P, state_txt)

            if patch.mix_env_depth > 0:
                self.assertTrue(any(it["param"] == "Mixer ENV Depth" for it in rep.parts[0]["items"]))
            if patch.env1_key_follow > 0:
                self.assertTrue(any(it["param"] == "ENV Key Follow" for it in rep.parts[0]["items"]))


class CliEndToEndTests(unittest.TestCase):
    def _run(self, argv):
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = cli.main(argv)
        return rc, out_buf.getvalue(), err_buf.getvalue()

    def test_juno106_multi_patch_bank_to_olib_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            syx_path = os.path.join(tmp, "juno_bank.syx")
            patches = [
                parser.Juno106Patch(name=f"JUNO-106 A1{i + 1}", patch_num=i, chorus_mode=1 if i % 2 == 0 else 0,
                                    vcf_cutoff=60 + i * 10)
                for i in range(4)
            ]
            with open(syx_path, "wb") as f:
                f.write(b"".join(parser.encode_juno106_syx(p) for p in patches))

            out_dir = os.path.join(tmp, "out")
            rc, stdout, _ = self._run([
                "convert", "--from", "juno106", "--content", syx_path,
                "--name", "JUNO Bank", "--out", out_dir,
            ])
            self.assertEqual(rc, 0)
            self.assertIn("archive:", stdout)

            olib = os.path.join(out_dir, "JUNO Bank.olib")
            self.assertTrue(os.path.isfile(olib))
            manifest, files = oscairn.read_archive(olib)
            self.assertEqual(manifest["version"], 4)

            lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
            sound_items = [i for i in lib_part["items"] if i["kind"] == "sound"]
            perf_items = [i for i in lib_part["items"] if i["kind"] == "performance"]
            self.assertEqual(len(sound_items), 4)
            self.assertEqual(len(perf_items), 4)

            dep_pkgs = {d["id"]: d["version"] for d in manifest.get("dependencies", {}).get("packages", [])}
            self.assertEqual(dep_pkgs.get("org.oscairn.va.roland"), "0.1.0")
            self.assertEqual(dep_pkgs.get("org.oscairn.effects.roland"), "0.1.0")

            # Verify every Performance links to its Sound and targets org.oscairn.va 0.20.x
            perf_jsons = [json.loads(v) for k, v in files.items() if k.endswith("/performance.json")]
            self.assertEqual(len(perf_jsons), 4)
            for pdoc in perf_jsons:
                self.assertEqual(pdoc["nodes"][0]["plugin"]["id"], va.PLUGIN_ID)
                self.assertRegex(pdoc["nodes"][0]["plugin"]["version"], r"^0\.20\.\d+$")
                self.assertIsNotNone(pdoc["parts"][0]["from"]["sound"])

    def test_jx8p_bank_no_chorus_limit_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            syx_path = os.path.join(tmp, "jx8p_bank.syx")
            patches = [
                parser.Jx8pPatch(name=f"PAD {i + 1}", chorus_mode=1, vcf_cutoff=50 + i * 15)
                for i in range(4)
            ]
            with open(syx_path, "wb") as f:
                f.write(b"".join(parser.encode_jx8p_syx(p) for p in patches))

            # Dry-run without --out
            rc_dry, out_dry, _ = self._run([
                "convert", "--from", "roland-analog-syx", "--content", syx_path, "--dry-run",
            ])
            self.assertEqual(rc_dry, 0)
            self.assertIn("Performances: 1", out_dry)
            self.assertIn("org.oscairn.va", out_dry)

            # Real run with --from jx8p --no-chorus --limit 2
            out_dir = os.path.join(tmp, "out_jx")
            rc, _, _ = self._run([
                "convert", "--from", "jx8p", "--content", syx_path,
                "--no-chorus", "--limit", "2", "--name", "JX8P Bank", "--out", out_dir,
            ])
            self.assertEqual(rc, 0)
            olib = os.path.join(out_dir, "JX8P Bank.olib")
            manifest, files = oscairn.read_archive(olib)
            lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
            self.assertEqual(len([i for i in lib_part["items"] if i["kind"] == "sound"]), 2)
            self.assertEqual(len([i for i in lib_part["items"] if i["kind"] == "performance"]), 2)

            dep_pkgs = {d["id"]: d["version"] for d in manifest.get("dependencies", {}).get("packages", [])}
            self.assertEqual(dep_pkgs.get("org.oscairn.va.roland"), "0.1.0")
            self.assertNotIn("org.oscairn.effects.roland", dep_pkgs)

            sound_jsons = [json.loads(v) for k, v in files.items() if k.endswith("/sound.json")]
            self.assertEqual(len(sound_jsons), 2)
            for sdoc in sound_jsons:
                self.assertEqual(len(sdoc["nodes"]), 1)
                self.assertEqual(sdoc["nodes"][0]["assets"][0]["path"],
                                 f"org.oscairn.va.model:{va.MODEL_ROLAND_JX_8P}")


if __name__ == "__main__":
    unittest.main()
