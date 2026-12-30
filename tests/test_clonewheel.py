"""Tests for Multi-Maker Clonewheel Organ -> org.oscairn.organ 0.3.0 source."""
import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest

from perfconv import cli, oscairn, plugins as plugin_catalog
from perfconv.sources.clonewheel import convert as cw_convert, models, parser


def _plugins():
    return plugin_catalog.Plugins(versions={
        cw_convert.ORGAN_PLUGIN_ID: "0.3.1",
    })


class VoicingModelValidationTest(unittest.TestCase):
    def test_every_builtin_profile_produces_valid_v030_voicing_doc(self):
        for key in sorted(models.PROFILES):
            with self.subTest(profile=key):
                bank = parser.ClonewheelBank(
                    name=f"Test {key}",
                    source_format="json",
                    profile=key,
                    presets=[parser.ClonewheelPatch(name=f"Preset {key}")],
                )
                vdoc, canon, meta = cw_convert.build_voicing_doc(bank)
                self.assertEqual(canon, key)
                self.assertEqual(vdoc["format"], "org.oscairn.organ.voicing")
                self.assertEqual(vdoc["version"], 1)
                self.assertTrue(vdoc["info"]["id"].startswith("org.oscairn.converted.organ-"))
                self.assertIsNone(oscairn.model_package_for("org.oscairn.organ.voicing", vdoc["info"]["id"]))
                models.validate_voicing_doc(vdoc)
                self.assertIn(meta["maker"], ("Hammond", "Nord", "Roland", "Korg", "Crumar", "setBfree", "Vox", "Farfisa"))

    def test_validator_rejects_schema_violations(self):
        base = {
            "format": "org.oscairn.organ.voicing",
            "version": 1,
            "info": {
                "id": "org.oscairn.converted.organ-test",
                "name": "Valid",
                "description": "",
                "tags": [],
                "color": "#b7791f",
                "revision": "",
                "parent": "",
                "hash": "",
                "origin": None,
            },
        }
        models.validate_voicing_doc(base)

        bad_cases = [
            ("unknown top key", {**base, "extra_field": 1}),
            ("bad format", {**base, "format": "org.oscairn.other"}),
            ("bad version", {**base, "version": 2}),
            ("bad id chars", {**base, "info": {**base["info"], "id": "bad id!"}}),
            ("bad color", {**base, "info": {**base["info"], "color": "red"}}),
            ("wheel_level length", {**base, "wheel_level": [1.0] * 90}),
            ("leakage out of range", {**base, "leakage": [1.5] + [0.0] * 90}),
            ("key_taper length", {**base, "key_taper": [1.0] * 60}),
            ("duplicate wave wheel", {**base, "wave": [{"wheel": 1, "cycle": [0.0, 1.0]}, {"wheel": 1, "cycle": [0.0, -1.0]}]}),
            ("non-monotonic drawbar_law", {**base, "drawbar_law": [0.0, 0.3, 0.2, 0.4, 0.5, 0.6, 0.7, 0.8, 1.0]}),
            ("drawbar_law ends != 1", {**base, "drawbar_law": [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.9]}),
            ("lowest_wheel out of range", {**base, "lowest_wheel": 14}),
            ("robbing out of range", {**base, "robbing_depth_db": -15.0}),
            ("amp unknown field", {**base, "amp": {"drive": 0.5, "unknown": 1}}),
            ("rotary bad polar len", {**base, "rotary": {"horn_polar_curve": [1.0] * 7}}),
            ("key_click_model out of range", {**base, "key_click_model": {"contact_bounce": 3.0}}),
        ]
        for label, doc in bad_cases:
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    models.validate_voicing_doc(doc)


class StateCodecTest(unittest.TestCase):
    def test_org1_v10_round_trip_signed_and_all_28_params(self):
        vals = list(cw_convert.DEFAULTS)
        vals[0:9] = [8, 8, 8, 0, 0, 0, 0, 0, 4]
        vals[cw_convert.PARAM_PERC_ENABLE] = 1
        vals[cw_convert.PARAM_PERC_HARMONIC] = 1
        vals[cw_convert.PARAM_VIBRATO] = 6  # C3
        vals[cw_convert.PARAM_VOLUME] = 0.85
        vals[cw_convert.PARAM_KEY_CLICK] = 7
        vals[cw_convert.PARAM_ROBBING_DEPTH] = -6.3
        vals[cw_convert.PARAM_PERC_CANCEL] = 0
        vals[cw_convert.PARAM_PERC_DROP] = -4.36317
        vals[cw_convert.PARAM_OVERDRIVE] = 0.42
        vals[cw_convert.PARAM_ROTARY_BYPASS] = 1
        vals[cw_convert.PARAM_ROTARY_SPEED] = 1  # Fast

        model_id = "org.oscairn.converted.organ-b3"
        sha = "a" * 64
        blob = cw_convert.encode_organ_state_v10(vals, model_id, sha)
        self.assertEqual(blob[:4], b"ORG1")
        ver, decoded, dec_id, dec_sha = cw_convert.decode_organ_state_v10(blob)
        self.assertEqual(ver, 10)
        self.assertEqual(len(decoded), 28)
        self.assertEqual(dec_id, model_id)
        self.assertEqual(dec_sha, sha)
        for i in range(28):
            self.assertAlmostEqual(decoded[i], vals[i], places=5, msg=f"param {i}")


class SetBfreeParserAndConvertTest(unittest.TestCase):
    def test_cfg_and_pgm_round_trip_and_conversion(self):
        cfg_text = """\
# setBfree test config
osc.compartment-crosstalk=0.015
osc.percussion.bus=8
osc.percussion.normalgain=0.60512
osc.keycompression=1
osc.attack.click.level=1.2
overdrive.inputgain=1.7
overdrive.character=64
whirl.bypass=0
whirl.speed=tremolo
whirl.horn.slowrpm=48.0
whirl.horn.fastrpm=408.0
whirl.drum.slowrpm=40.0
whirl.drum.fastrpm=348.0
whirl.horn.acceleration=0.6
whirl.horn.deceleration=0.9
whirl.crossover=820
whirl.mic.distance=0.55
whirl.mic.angle=115
unknown.future.key=42
"""
        presets_in = [
            parser.ClonewheelPatch(
                name="Jazz 888",
                program=1,
                drawbars=(8, 8, 8, 0, 0, 0, 0, 0, 0),
                perc_on=True,
                perc_harmonic="3rd",
                perc_level="normal",
                perc_decay="fast",
                vibrato_chorus="c3",
                overdrive=0.25,
                rotary_speed="slow",
            ),
            parser.ClonewheelPatch(
                name="Full Rock",
                program=2,
                drawbars=(8, 8, 8, 8, 8, 8, 8, 8, 8),
                perc_on=False,
                vibrato_chorus="v2",
                overdrive=0.65,
                rotary_speed="fast",
            ),
        ]
        pgm_text = parser.format_setbfree_pgm(presets_in) + '3 { name="Split", drawbarsupper="808000000", drawbarslower="444000000" }\n'

        rep, (pdoc, pstates), sounds, assets = cw_convert.convert_clonewheel(
            pgm_text.encode("utf-8"),
            "/virtual/church.pgm",
            _plugins(),
            cfg_data=cfg_text.encode("utf-8"),
            cfg_path="/virtual/church.cfg",
        )
        self.assertIsNone(rep.error)
        self.assertEqual(len(sounds), 3)
        self.assertEqual([s[0]["info"]["name"] for s in sounds], ["Jazz 888", "Full Rock", "Split"])

        # Voicing model emitted and validated
        v_rel = next(k for k in assets if k.endswith("/voicing.json"))
        vdoc = json.loads(assets[v_rel].decode("utf-8"))
        models.validate_voicing_doc(vdoc)
        self.assertAlmostEqual(vdoc["compartment_crosstalk"], 0.015, places=5)
        self.assertAlmostEqual(vdoc["perc_normal_drawbar_drop_db"], -4.36317, places=4)
        self.assertAlmostEqual(vdoc["rotary"]["horn_fast_hz"], 6.8, places=3)
        self.assertAlmostEqual(vdoc["rotary"]["crossover_hz"], 820.0, places=2)
        self.assertTrue(vdoc["rotary"]["enabled"])

        # Decode primary sound state (Jazz 888)
        ver, vals, mid, msha = cw_convert.decode_organ_state_v10(sounds[0][1]["node-1"].state)
        self.assertEqual(ver, 10)
        self.assertEqual(vals[0:9], [8, 8, 8, 0, 0, 0, 0, 0, 0])
        self.assertEqual(vals[cw_convert.PARAM_PERC_ENABLE], 1)
        self.assertEqual(vals[cw_convert.PARAM_PERC_HARMONIC], 1)
        self.assertEqual(vals[cw_convert.PARAM_PERC_LEVEL], 1)
        self.assertEqual(vals[cw_convert.PARAM_VIBRATO], 6)  # C3
        self.assertAlmostEqual(vals[cw_convert.PARAM_OVERDRIVE], 0.25, places=4)
        self.assertEqual(vals[cw_convert.PARAM_ROTARY_BYPASS], 1)
        self.assertEqual(vals[cw_convert.PARAM_ROTARY_SPEED], 0)  # slow
        self.assertEqual(mid, vdoc["info"]["id"])
        self.assertEqual(msha, hashlib.sha256(assets[v_rel]).hexdigest())

        # Second sound (Full Rock) has Fast rotary and higher drive
        _, vals2, _, _ = cw_convert.decode_organ_state_v10(sounds[1][1]["node-1"].state)
        self.assertEqual(vals2[0:9], [8] * 9)
        self.assertEqual(vals2[cw_convert.PARAM_ROTARY_SPEED], 1)  # fast
        self.assertAlmostEqual(vals2[cw_convert.PARAM_OVERDRIVE], 0.65, places=4)

        # Warnings reported non-silently for unmapped cfg key and lower manual drawbars
        issues = rep.parts[0]["items"]
        self.assertTrue(any("unknown.future.key" in i.get("note", "") for i in issues))
        self.assertTrue(any("drawbarslower" in i.get("note", "") for i in issues))


class JsonTomlSyxConversionTest(unittest.TestCase):
    def test_json_custom_voicing_tables_and_nord_profile(self):
        payload = {
            "name": "Nord Stage Organ",
            "model": "nord-organ3",
            "voicing": {
                "wheel_level": [1.0] * 60 + [0.85] * 31,
                "leakage": [0.005] * 91,
                "key_taper": [1.0] * 61,
                "lowest_wheel": 13,
                "key_click_model": {
                    "contact_bounce": 0.75,
                    "bounce_spread_ms": 0.8,
                    "transformer_hz": 2200.0,
                    "transformer_q": 1.3,
                    "transformer_sag": 0.12,
                },
            },
            "presets": [
                {
                    "name": "Gospel Swell",
                    "drawbars": "888800008",
                    "percussion": {"enabled": True, "harmonic": "2nd", "decay": "slow", "level": "normal"},
                    "vibrato_chorus": "c2",
                    "overdrive": 0.38,
                    "rotary_enabled": True,
                    "rotary_speed": "fast",
                },
            ],
        }
        rep, (pdoc, pstates), sounds, assets = cw_convert.convert_clonewheel(
            json.dumps(payload).encode("utf-8"),
            "/virtual/nord.json",
            _plugins(),
        )
        self.assertIsNone(rep.error)
        self.assertEqual(pdoc["nodes"][0]["plugin"]["version"], "0.3.1")
        v_rel = next(k for k in assets if k.endswith("/voicing.json"))
        vdoc = json.loads(assets[v_rel].decode("utf-8"))
        models.validate_voicing_doc(vdoc)
        self.assertEqual(vdoc["lowest_wheel"], 13)
        self.assertFalse(vdoc["perc_cancel_1ft"])
        self.assertEqual(len(vdoc["wheel_level"]), 91)
        self.assertEqual(vdoc["key_click_model"]["contact_bounce"], 0.75)

        _, vals, _, _ = cw_convert.decode_organ_state_v10(pstates["node-1"].state)
        self.assertEqual(vals[0:9], [8, 8, 8, 8, 0, 0, 0, 0, 8])
        self.assertEqual(vals[cw_convert.PARAM_PERC_CANCEL], 0)
        self.assertAlmostEqual(vals[cw_convert.PARAM_PERC_DROP], -3.10, places=3)
        self.assertEqual(vals[cw_convert.PARAM_ROTARY_SPEED], 1)

    def test_toml_combo_organ_conversion(self):
        toml_text = """\
name = "60s Garage Vox"
model = "vox-continental"

[patch]
name = "Bright Combo"
drawbars = [8, 0, 8, 6, 0, 4, 0, 0, 0]
vibrato_chorus = "pitch"
overdrive = 0.30
rotary_enabled = false
"""
        rep, (pdoc, pstates), sounds, assets = cw_convert.convert_clonewheel(
            toml_text.encode("utf-8"),
            "/virtual/vox.toml",
            _plugins(),
        )
        self.assertIsNone(rep.error)
        v_rel = next(k for k in assets if k.endswith("/voicing.json"))
        vdoc = json.loads(assets[v_rel].decode("utf-8"))
        models.validate_voicing_doc(vdoc)
        self.assertIn("combo", vdoc)
        _, vals, _, _ = cw_convert.decode_organ_state_v10(pstates["node-1"].state)
        self.assertEqual(vals[cw_convert.PARAM_GENERATOR], 1)
        self.assertEqual(vals[cw_convert.PARAM_COMBO_VOICING], 0)
        self.assertEqual(vals[cw_convert.PARAM_VIBRATO], 7)  # Pitch
        self.assertEqual(vals[cw_convert.PARAM_ROTARY_BYPASS], 0)
        # Also exercise the Python 3.10 zero-dependency TOML fallback directly
        fallback_doc = parser._parse_toml_fallback(toml_text)
        self.assertEqual(fallback_doc["model"], "vox-continental")
        self.assertEqual(fallback_doc["patch"]["drawbars"], [8, 0, 8, 6, 0, 4, 0, 0, 0])
        self.assertFalse(fallback_doc["patch"]["rotary_enabled"])

    def test_syx_round_trip_and_bad_message_warning(self):
        p1 = parser.ClonewheelPatch(
            name="Mojo Blues",
            drawbars=(8, 6, 8, 0, 0, 0, 0, 0, 0),
            perc_on=True,
            perc_harmonic="3rd",
            perc_decay="fast",
            perc_level="normal",
            perc_trigger="multi",
            perc_source="oscillator",
            vibrato_chorus="c3",
            volume=0.8,
            key_click=5,
            overdrive=0.45,
            rotary_enabled=True,
            rotary_speed="fast",
            out_of_range="fold",
        )
        p2 = parser.ClonewheelPatch(
            name="Mellow Pad",
            drawbars=(8, 0, 6, 4, 0, 0, 0, 0, 0),
            vibrato_chorus="v1",
            rotary_enabled=True,
            rotary_speed="brake",
        )
        # Include an unrecognized SysEx message to verify non-silent skip
        unknown_syx = bytes([0xF0, 0x41, 0x10, 0x00, 0xF7])
        dump = parser.pack_syx(p1, "crumar-mojo") + unknown_syx + parser.pack_syx(p2, "crumar-mojo")

        bank = parser.parse_syx(dump, source_name="mojo.syx")
        self.assertEqual(bank.profile, "crumar-mojo")
        self.assertEqual(len(bank.presets), 2)
        self.assertEqual(bank.presets[0].name, "Mojo Blues")
        self.assertEqual(bank.presets[0].drawbars, (8, 6, 8, 0, 0, 0, 0, 0, 0))
        self.assertEqual(bank.presets[0].perc_harmonic, "3rd")
        self.assertEqual(bank.presets[0].perc_trigger, "multi")
        self.assertEqual(bank.presets[0].perc_source, "oscillator")
        self.assertEqual(bank.presets[0].out_of_range, "fold")
        self.assertEqual(bank.presets[1].rotary_speed, "brake")
        self.assertTrue(any("unrecognized" in w for w in bank.warnings))


class CliEndToEndTest(unittest.TestCase):
    def test_cli_builds_format4_olib_with_ovoicing_and_sounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "src")
            out_dir = os.path.join(tmp, "out")
            os.makedirs(src_dir)
            cfg_path = os.path.join(src_dir, "b3.cfg")
            pgm_path = os.path.join(src_dir, "b3.pgm")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write("osc.compartment-crosstalk=0.01\nwhirl.bypass=0\n")
            with open(pgm_path, "w", encoding="utf-8") as fh:
                fh.write('1 { name="Jimmy", drawbarsupper="888000000", perc=on, percharm=3rd, vibrato=c3 }\n')
                fh.write('2 { name="Gospel", drawbarsupper="888888888", perc=off, rotaryspeed=fast }\n')

            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = cli.main([
                    "convert",
                    "--from", "clonewheel",
                    "--content", pgm_path,
                    "--model", "hammond-b3",
                    "--drive", "0.35",
                    "--rotary", "on",
                    "--out-of-range", "fold",
                    "--plugin-dir", tmp,
                    "--out", out_dir,
                ])
            self.assertEqual(rc, 0)

            archive_path = os.path.join(out_dir, "Converted Performances.olib")
            self.assertTrue(os.path.isfile(archive_path))
            manifest, files = oscairn.read_archive(archive_path)
            self.assertEqual(manifest["format"], "oscairn.package")
            self.assertEqual(manifest["version"], 4)

            lib_items = [item for part in manifest["parts"] if part["kind"] == "library" for item in part["items"]]
            kinds = {item["kind"] for item in lib_items}
            self.assertIn("org.oscairn.organ.voicing", kinds)
            self.assertIn("sound", kinds)
            self.assertIn("performance", kinds)

            voicing_entry = next(name for name in files if name.endswith("/voicing.json"))
            vdoc = json.loads(files[voicing_entry].decode("utf-8"))
            models.validate_voicing_doc(vdoc)
            self.assertEqual(vdoc["out_of_range"], "fold")
            self.assertAlmostEqual(vdoc["amp"]["drive"], 0.35, places=4)
            vsha = hashlib.sha256(files[voicing_entry]).hexdigest()

            perf_entry = next(name for name in files if name.endswith("/performance.json"))
            pdoc = json.loads(files[perf_entry].decode("utf-8"))
            self.assertEqual(pdoc["nodes"][0]["plugin"]["id"], "org.oscairn.organ")
            self.assertEqual(pdoc["nodes"][0]["plugin"]["version"], "0.3.1")
            self.assertEqual(pdoc["nodes"][0]["itemChoices"][0]["sha256"], vsha)

            state_entry = next(name for name in files if name.endswith("/state/state.clap") and "Performances/" in name)
            ver, vals, mid, msha = cw_convert.decode_organ_state_v10(files[state_entry])
            self.assertEqual(ver, 10)
            self.assertEqual(mid, vdoc["info"]["id"])
            self.assertEqual(msha, vsha)
            self.assertEqual(vals[cw_convert.PARAM_OUT_OF_RANGE], 1)
            self.assertAlmostEqual(vals[cw_convert.PARAM_OVERDRIVE], 0.35, places=4)

    def test_cli_dry_run_and_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_path = os.path.join(tmp, "cx3.json")
            with open(json_path, "w", encoding="utf-8") as fh:
                json.dump({"name": "CX3 Lead", "model": "korg-cx3", "drawbars": "808000008"}, fh)
            for alias in ("clonewheel", "clonewheel-organ", "setbfree"):
                with self.subTest(alias=alias):
                    out_buf = io.StringIO()
                    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(io.StringIO()):
                        rc = cli.main([
                            "convert", "--from", alias, "--content", json_path, "--plugin-dir", tmp, "--dry-run",
                        ])
                    self.assertEqual(rc, 0)
                    self.assertIn("Performances: 1", out_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
