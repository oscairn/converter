"""Tests for Roland MDLa ABM/ACB Model Expansion -> org.oscairn.va conversion."""
import contextlib
import io
import os
import tempfile
import unittest

from perfconv import cli, effects, oscairn, plugins as plugin_catalog, report, va
from perfconv.sources.roland import abm, convert as roland_convert, mfx as roland_mfx, svd, svz, zencore


def _plugins(va_ver: str = "0.19.0", chorus_ver: str = "0.7.0"):
    return plugin_catalog.Plugins(versions={
        va.PLUGIN_ID: va_ver,
        effects.CHORUS: chorus_ver,
        effects.DELAY: "0.7.0",
        effects.REVERB: "0.12.0",
    })


class TestAbmPackParse(unittest.TestCase):
    def test_abm_payload_round_trip(self):
        params = abm.AbmParams(
            mono=True,
            unison=2,
            unison_detune=6,
            portamento_on=True,
            portamento_time=42,
            bend_up=7,
            bend_down=12,
            level=112,
            pan=-18,
            age_drift=84,
            osc1_wave="Pulse",
            osc1_octave=-1,
            osc1_tune=10,
            osc1_pw=36,
            osc1_pwm_lfo=44,
            osc1_pwm_env=-20,
            osc1_level=120,
            osc2_wave="Saw",
            osc2_octave=1,
            osc2_coarse=7,
            osc2_detune=-8,
            osc2_pw=80,
            osc2_level=96,
            sync=True,
            xmod=48,
            ring=24,
            sub_level=88,
            sub_octave=-2,
            noise_level=30,
            noise_tone=90,
            hpf_cutoff=40,
            filter_slope="-12dB",
            cutoff=72,
            resonance=64,
            filter_env_depth=45,
            filter_lfo_depth=22,
            filter_keyfollow=96,
            filter_drive=50,
            feg_attack=12,
            feg_decay=66,
            feg_sustain=40,
            feg_release=55,
            aeg_attack=6,
            aeg_decay=50,
            aeg_sustain=104,
            aeg_release=48,
            amp_vel_sens=70,
            lfo_wave="Square",
            lfo_rate=82,
            lfo_delay=18,
            lfo_pitch_depth=14,
            chorus_mode=2,
            mfx=zencore.MfxBlock(mfx_type=72, mfx_name="Tape Echo (RE-201)", bypass=False, params=(64, 48, 52)),
        )
        me = zencore.ModelExpansionTone("Juno Lead", "Synth Lead", 2, "JUNO-106", 0, abm_params=params)
        raw = abm.pack_mdla_abm(me)
        parsed = zencore.parse_mdla(raw)
        self.assertEqual(parsed.name, "Juno Lead")
        self.assertEqual(parsed.model_id, 2)
        self.assertEqual(parsed.model_name, "JUNO-106")
        self.assertIsInstance(parsed.abm_params, abm.AbmParams)
        p = parsed.abm_params
        self.assertTrue(p.mono)
        self.assertEqual(p.unison, 2)
        self.assertEqual(p.osc1_wave, "Pulse")
        self.assertEqual(p.osc2_wave, "Saw")
        self.assertEqual(p.osc2_coarse, 7)
        self.assertTrue(p.sync)
        self.assertEqual(p.xmod, 48)
        self.assertEqual(p.ring, 24)
        self.assertEqual(p.sub_octave, -2)
        self.assertEqual(p.filter_slope, "-12dB")
        self.assertEqual(p.hpf_cutoff, 40)
        self.assertEqual(p.chorus_mode, 2)
        self.assertEqual(p.mfx.mfx_type, 72)

    def test_header_only_mdla_gets_model_defaults(self):
        me = zencore.ModelExpansionTone("SH Bass", "Synth Bass", 4, "SH-101", 0)
        raw = zencore.pack_mdla(me)
        parsed = zencore.parse_mdla(raw)
        self.assertIsNone(parsed.abm_params)
        rep = report.Report("test.svz", "SH Bass")
        p_rep = rep.part(0, "SH Bass", "MDLa (SH-101)")
        res = abm.convert_abm_tone(parsed, _plugins(), p_rep)
        self.assertEqual(res["plugin_id"], va.PLUGIN_ID)
        self.assertEqual(res["model_id"], va.MODEL_ROLAND_SH_101)
        state_text = res["state"].decode("utf-8")
        self.assertIn("PartMonoPolyMode=0", state_text)
        self.assertIn(va.MODEL_ROLAND_SH_101, state_text)


class TestAbmConversion(unittest.TestCase):
    def test_all_four_roland_va_models_emit_model_assets_and_state(self):
        cases = (
            (1, "JUPITER-8", va.MODEL_ROLAND_JUPITER_8, va.MODEL_ROLAND_JUPITER_8_SHA256),
            (2, "JUNO-106", va.MODEL_ROLAND_JUNO_106, va.MODEL_ROLAND_JUNO_106_SHA256),
            (3, "JX-8P", va.MODEL_ROLAND_JX_8P, va.MODEL_ROLAND_JX_8P_SHA256),
            (4, "SH-101", va.MODEL_ROLAND_SH_101, va.MODEL_ROLAND_SH_101_SHA256),
        )
        plugins = _plugins()
        for mid, label, expected_model_id, expected_sha in cases:
            with self.subTest(model=label):
                me = zencore.ModelExpansionTone(f"{label} Patch", "Synth Pad", mid, label, 0)
                rep = report.Report("bank.svz", me.name)
                p_rep = rep.part(0, me.name, f"MDLa ({label})")
                res = abm.convert_abm_tone(me, plugins, p_rep)
                self.assertEqual(res["plugin_id"], va.PLUGIN_ID)
                self.assertEqual(res["model_id"], expected_model_id)
                self.assertEqual(p_rep["target"], va.PLUGIN_ID)
                state_text = res["state"].decode("utf-8")
                self.assertIn(va.SNAPSHOT, state_text)
                self.assertIn(expected_model_id, state_text)
                self.assertEqual(len(res["assets_refs"]), 1)
                self.assertEqual(res["assets_refs"][0]["path"], f"org.oscairn.va.model:{expected_model_id}")
                self.assertEqual(res["assets_refs"][0]["sha256"], expected_sha)
                # Model pack resolves to org.oscairn.va.roland
                self.assertEqual(
                    oscairn.model_package_for("org.oscairn.va.model", expected_model_id),
                    "org.oscairn.va.roland",
                )

    def test_juno_and_ce1_bbd_chorus_chaining(self):
        plugins = _plugins()
        for chorus_mode, expected_chorus_model in (
            (1, roland_mfx.ROLAND_MODELS["juno106"][2]),
            (2, roland_mfx.ROLAND_MODELS["juno106"][2]),
            (3, roland_mfx.ROLAND_MODELS["juno106"][2]),
            (4, roland_mfx.ROLAND_MODELS["ce1"][2]),
            (5, roland_mfx.ROLAND_MODELS["ce1"][2]),
        ):
            with self.subTest(chorus_mode=chorus_mode):
                p = abm.AbmParams(osc1_wave="Saw", cutoff=80, chorus_mode=chorus_mode)
                me = zencore.ModelExpansionTone("Juno Pad", "Synth Pad", 2, "JUNO-106", 0, abm_params=p)
                rep = report.Report("juno.svz", me.name)
                p_rep = rep.part(0, me.name, "MDLa (JUNO-106)")
                res = abm.convert_abm_tone(me, plugins, p_rep, with_effects=True)
                self.assertEqual(len(res["fx_chain"]), 1)
                fx = res["fx_chain"][0]
                self.assertEqual(fx.plugin_id, effects.CHORUS)
                self.assertTrue(any(expected_chorus_model in a["path"] for a in fx.assets))

        # chorus_mode=0 emits no chorus node
        p_off = abm.AbmParams(osc1_wave="Saw", chorus_mode=0)
        me_off = zencore.ModelExpansionTone("Dry JP8", "Synth Brass", 1, "JUPITER-8", 0, abm_params=p_off)
        rep = report.Report("jp8.svz", me_off.name)
        res_off = abm.convert_abm_tone(me_off, plugins, rep.part(0, me_off.name, "MDLa (JUPITER-8)"))
        self.assertEqual(res_off["fx_chain"], [])

    def test_unsupported_mdla_remains_deferred(self):
        jd = zencore.ModelExpansionTone("JD Crystal", "Synth Pad", 5, "JD-800", 0)
        raw = svz.pack_svz([("MDLa", zencore.pack_mdla(jd))])
        bank = zencore.parse_svz(raw, source_name="jd800.svz")
        conv_rep, (doc, _), sounds, _ = roland_convert.convert_bank(bank, "jd800.svz", _plugins())
        self.assertEqual(len(sounds), 0)
        self.assertEqual(conv_rep.parts[0]["target"], "deferred")

    def test_end_to_end_svz_and_svd_cli_archive_with_roland_va_model_dependency(self):
        juno_params = abm.AbmParams(
            osc1_wave="Pulse", osc1_pw=48, osc1_pwm_lfo=30, sub_level=64,
            hpf_cutoff=24, cutoff=86, resonance=28, chorus_mode=3,
        )
        jp8_params = abm.AbmParams(
            osc1_wave="Saw", osc2_wave="Saw", osc2_detune=10, osc2_level=115,
            cutoff=90, resonance=20, filter_slope="-12dB", chorus_mode=0,
        )
        juno = zencore.ModelExpansionTone("Juno Strings", "Strings", 2, "JUNO-106", 0, abm_params=juno_params)
        jp8 = zencore.ModelExpansionTone("JP8 Brass", "Synth Brass", 1, "JUPITER-8", 0, abm_params=jp8_params)
        scene = zencore.ZenCoreScene(
            name="Analog Layer",
            tempo=124.0,
            zones=[
                zencore.SceneZone(part=1, enabled=True, key_low=0, key_high=127, tone_name="Juno Strings"),
                zencore.SceneZone(part=2, enabled=True, key_low=36, key_high=96, tone_name="JP8 Brass"),
            ],
        )
        raw = svd.pack_svd([
            ("MDLa", abm.pack_mdla_abm(juno)),
            ("MDLa", abm.pack_mdla_abm(jp8)),
            ("SCEN", zencore.pack_scen(scene)),
        ])

        with tempfile.TemporaryDirectory() as tmp:
            svd_path = os.path.join(tmp, "ANALOG.SVD")
            out_dir = os.path.join(tmp, "out")
            plugin_dir = os.path.join(tmp, "plugins")
            os.makedirs(plugin_dir, exist_ok=True)
            with open(svd_path, "wb") as f:
                f.write(raw)

            # Dry-run
            dry_buf = io.StringIO()
            with contextlib.redirect_stdout(dry_buf):
                rc_dry = cli.main(["convert", "--from", "roland-zenology", "--content", svd_path, "--dry-run"])
            self.assertEqual(rc_dry, 0)
            self.assertIn("2 Model Expansions (MDLa)", dry_buf.getvalue())

            # Full archive conversion
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = cli.main([
                    "convert", "--from", "roland-zenology",
                    "--content", svd_path, "--out", out_dir, "--plugin-dir", plugin_dir,
                ])
            self.assertEqual(rc, 0)
            olibs = [f for f in os.listdir(out_dir) if f.endswith(".olib")]
            self.assertEqual(len(olibs), 1)
            manifest, files = oscairn.read_archive(os.path.join(out_dir, olibs[0]))
            dep_pkgs = {p["id"] for p in manifest.get("dependencies", {}).get("packages", ())}
            self.assertIn("org.oscairn.va.roland", dep_pkgs)
            self.assertIn("org.oscairn.effects.roland", dep_pkgs)
            self.assertTrue(any(k.endswith("performance.json") for k in files))
            sound_jsons = [k for k in files if k.endswith("sound.json")]
            self.assertEqual(len(sound_jsons), 2)


if __name__ == "__main__":
    unittest.main()
