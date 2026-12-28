"""Unit and synthetic round-trip tests for the Multi-Maker Stage Piano & EP source (stage-keys)."""
import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest

from perfconv import cli, oscairn
from perfconv.sources.roland import keys as roland_keys
from perfconv.sources.stagekeys import convert as sk_convert, models, parser


class ProfileAndValidationTest(unittest.TestCase):
    def test_all_piano_profiles_validate_strictly(self):
        self.assertGreaterEqual(len(models.PIANO_PROFILES), 8)
        for key in models.PIANO_PROFILES:
            bank = parser.StageKeysBank(name=f"Test {key}", engine="piano", profile=key)
            doc, canon, meta = sk_convert.build_model_doc(bank)
            self.assertEqual(canon, key)
            self.assertEqual(meta["engine"], "piano")
            self.assertEqual(doc["format"], models.PIANO_MODEL_FORMAT)
            self.assertEqual(doc["source"], "modeled")
            self.assertLessEqual(len(doc["info"]["id"]), 64)
            models.validate_piano_model_doc(doc)

    def test_all_ep_profiles_validate_strictly(self):
        self.assertGreaterEqual(len(models.EP_PROFILES), 9)
        for key in models.EP_PROFILES:
            bank = parser.StageKeysBank(name=f"Test {key}", engine="ep", profile=key)
            doc, canon, meta = sk_convert.build_model_doc(bank)
            self.assertEqual(canon, key)
            self.assertEqual(meta["engine"], "ep")
            self.assertEqual(doc["format"], models.EP_MODEL_FORMAT)
            self.assertEqual(doc["source"], "modeled")
            self.assertIn(doc["info"]["fits"]["type"], (0, 1, 2))
            models.validate_ep_model_doc(doc)

    def test_profile_aliases_resolve(self):
        self.assertEqual(models.resolve_profile_key("cfx"), "yamaha-cfx")
        self.assertEqual(models.resolve_profile_key("SK-EX"), "kawai-sk-ex")
        self.assertEqual(models.resolve_profile_key("Royal Grand"), "nord-royal-grand")
        self.assertEqual(models.resolve_profile_key("SGX-2"), "korg-berlin-grand")
        self.assertEqual(models.resolve_profile_key("Celviano"), "casio-celviano")
        self.assertEqual(models.resolve_profile_key("Nefertiti"), "rhodes-mk1-suitcase")
        self.assertEqual(models.resolve_profile_key("Wurlitzer 200A"), "wurli-200a")
        self.assertEqual(models.resolve_profile_key("Clavinet D6"), "clavinet-d6")
        self.assertEqual(models.resolve_profile_key("CP-80"), "cp80-electric-grand")
        with self.assertRaises(ValueError):
            models.resolve_profile_key("nonexistent-keyboard-xyz")

    def test_piano_validator_rejects_invalid_documents(self):
        bank = parser.StageKeysBank(name="Valid Grand", engine="piano", profile="concert-grand")
        valid, _, _ = sk_convert.build_model_doc(bank)

        # Unknown top-level key
        bad = json.loads(json.dumps(valid))
        bad["mystery"] = 1
        with self.assertRaises(ValueError):
            models.validate_piano_model_doc(bad)

        # Non-rising curve keys
        bad = json.loads(json.dumps(valid))
        bad["level"] = [[60, 0.0], [60, 1.0]]
        with self.assertRaises(ValueError):
            models.validate_piano_model_doc(bad)

        # damper.end <= damper.start
        bad = json.loads(json.dumps(valid))
        bad["damper"]["start"] = 0.7
        bad["damper"]["end"] = 0.7
        with self.assertRaises(ValueError):
            models.validate_piano_model_doc(bad)

        # Oversized info.id (> 64)
        bad = json.loads(json.dumps(valid))
        bad["info"]["id"] = "a" * 65
        with self.assertRaises(ValueError):
            models.validate_piano_model_doc(bad)

    def test_ep_validator_rejects_invalid_documents(self):
        bank = parser.StageKeysBank(name="Valid EP", engine="ep", profile="rhodes-sparkletop")
        valid, _, _ = sk_convert.build_model_doc(bank)

        # Mode 0 must have ratio=1.0, level=1.0
        bad = json.loads(json.dumps(valid))
        bad["modes"][0]["ratio"] = 2.0
        with self.assertRaises(ValueError):
            models.validate_ep_model_doc(bad)

        # attack.clickHiHz <= attack.clickLoHz
        bad = json.loads(json.dumps(valid))
        bad["attack"]["clickLoHz"] = 2000.0
        bad["attack"]["clickHiHz"] = 1500.0
        with self.assertRaises(ValueError):
            models.validate_ep_model_doc(bad)

        # cabinet curve lpHz <= hpHz
        bad = json.loads(json.dumps(valid))
        bad["cabinet"]["hpHz"] = 800.0
        bad["cabinet"]["lpHz"] = 600.0
        with self.assertRaises(ValueError):
            models.validate_ep_model_doc(bad)

        # Duplicate voicing keys
        bad = json.loads(json.dumps(valid))
        bad["voicing"] = [{"key": 60, "tune": 1.0}, {"key": 60, "tune": -1.0}]
        with self.assertRaises(ValueError):
            models.validate_ep_model_doc(bad)


class ParserAndSysExTest(unittest.TestCase):
    def test_json_multi_preset_piano_and_ep_banks(self):
        piano_json = json.dumps({
            "name": "Stage CFX Bank",
            "profile": "yamaha-cfx",
            "model": {"hammer": {"loss": 0.25}},
            "presets": [
                {"name": "CFX Concert", "params": {"hammer_hardness": 12.0, "string_resonance": 1.5}, "reverb_mix": 0.28},
                {"name": "CFX Mellow", "params": {"hammer_hardness": -25.0, "tone": -18.0}},
            ],
        }).encode("utf-8")
        bank = parser.parse_json(piano_json, "cfx.json")
        self.assertEqual(bank.engine, "piano")
        self.assertEqual(bank.profile, "yamaha-cfx")
        self.assertEqual(len(bank.presets), 2)
        self.assertEqual(bank.presets[0].piano_params[5], 12.0)
        self.assertAlmostEqual(bank.presets[0].reverb_mix, 0.28)

        ep_json = json.dumps({
            "name": "Custom Tine",
            "profile": "rhodes-mk1-suitcase",
            "model": {
                "voicing": [
                    {"key": 48, "tune": -0.5, "level": 0.8, "bark": 1.2},
                    {"key": 72, "bell": 1.5},
                ],
            },
            "presets": [
                {"name": "Warm Suitcase", "params": {"bell": 0.62, "drive": 0.25, "tremolo_depth": 0.55, "tremolo_rate": 4.8}, "chorus_mix": 0.22},
            ],
        }).encode("utf-8")
        ebank = parser.parse_json(ep_json, "tine.json")
        self.assertEqual(ebank.engine, "ep")
        self.assertEqual(len(ebank.model_overrides["voicing"]), 2)
        self.assertAlmostEqual(ebank.presets[0].ep_params[6], 0.62)
        self.assertAlmostEqual(ebank.presets[0].chorus_mix, 0.22)

    def test_direct_rfc0052_model_passthrough(self):
        raw_piano = {
            "format": models.PIANO_MODEL_FORMAT,
            "version": 1,
            "info": {"id": "com.example.piano.test", "name": "Direct Grand"},
            "source": "modeled",
            "hammer": {"loss": 0.35},
        }
        bank = parser.parse_json(json.dumps(raw_piano).encode("utf-8"), "direct.json")
        self.assertEqual(bank.engine, "piano")
        self.assertEqual(bank.name, "Direct Grand")
        doc, _, _ = sk_convert.build_model_doc(bank)
        self.assertAlmostEqual(doc["hammer"]["loss"], 0.35)
        models.validate_piano_model_doc(doc)

        raw_ep = {
            "format": models.EP_MODEL_FORMAT,
            "version": 1,
            "info": {"id": "com.example.ep.test", "name": "Direct Clav", "fits": {"type": 2}},
            "source": "modeled",
            "clavinet": {"pickup": "DA", "mute": 0.4},
        }
        ebank = parser.parse_json(json.dumps(raw_ep).encode("utf-8"), "direct_ep.json")
        self.assertEqual(ebank.engine, "ep")
        self.assertEqual(ebank.profile, "clavinet-d6")
        edoc, _, _ = sk_convert.build_model_doc(ebank)
        self.assertEqual(edoc["clavinet"]["pickup"], "DA")
        models.validate_ep_model_doc(edoc)

    def test_toml_bank_parsing(self):
        toml_data = b'''
name = "Nord Royal Stage"
profile = "nord-royal-grand"

[model.hammer]
loss = 0.29

[[presets]]
name = "Royal Bright"
reverb_mix = 0.20
[presets.params]
hammer_hardness = 18.0
stereo_width = 125.0
'''
        bank = parser.parse_toml(toml_data, "royal.toml")
        self.assertEqual(bank.engine, "piano")
        self.assertEqual(bank.profile, "nord-royal-grand")
        self.assertAlmostEqual(bank.presets[0].piano_params[5], 18.0)
        self.assertAlmostEqual(bank.presets[0].piano_params[14], 125.0)
        # Also verify the Python 3.10 zero-dependency TOML fallback directly
        fb = parser._parse_toml_fallback(toml_data.decode("utf-8"))
        self.assertEqual(fb["profile"], "nord-royal-grand")
        self.assertAlmostEqual(fb["presets"][0]["params"]["hammer_hardness"], 18.0)

    def test_llp_and_xml_presets(self):
        llp = b"""
[Preset]
Name = Suitcase Bark
Type = Tine
MalletStiffness = 72
TineLevel = 65
ToneBarDecay = 58
PickupDistance = 80
PickupSymmetry = 45
Damper = 50
MalletNoise = 35
Bass = 3.5
Treble = 2.0
Drive = 40
TremoloDepth = 60
TremoloRate = 5.2
AutoPan = true
ReverbMix = 25
"""
        bank = parser.parse_llp_or_ini(llp, "suitcase.llp")
        self.assertEqual(bank.engine, "ep")
        self.assertEqual(bank.name, "Suitcase Bark")
        ep = bank.presets[0].ep_params
        self.assertAlmostEqual(ep[5], 0.72)
        self.assertAlmostEqual(ep[8], 0.80)
        self.assertAlmostEqual(ep[12], 3.5)
        self.assertAlmostEqual(ep[16], 5.2)
        self.assertEqual(ep[17], 1.0)
        self.assertAlmostEqual(bank.presets[0].reverb_mix, 0.25)

        xml = b'<preset name="Wurli 200A Grit"><param name="PickupDistance" value="0.88"/><param name="Drive" value="0.55"/></preset>'
        xbank = parser.parse_llp_or_ini(xml, "wurli.xml")
        self.assertEqual(xbank.engine, "ep")
        self.assertEqual(xbank.profile, "wurli-200a")
        self.assertAlmostEqual(xbank.presets[0].ep_params[8], 0.88)
        self.assertAlmostEqual(xbank.presets[0].ep_params[14], 0.55)

    def test_sysex_roundtrip_piano_and_ep(self):
        pbank = parser.StageKeysBank(
            name="SysEx Grand",
            engine="piano",
            profile="kawai-sk-ex",
            presets=[
                parser.StageKeysPatch(
                    name="SK-EX Warm",
                    engine="piano",
                    piano_params={5: -20.0, 6: 110.0, 8: 120.0, 9: 150.0, 10: 100.0, 14: 130.0, 21: 2.0, 24: -1.5},
                ),
            ],
        )
        raw_p = parser.encode_syx(pbank)
        decoded_p = parser.parse_syx(raw_p, "skex.syx")
        self.assertEqual(decoded_p.engine, "piano")
        self.assertEqual(decoded_p.profile, "kawai-sk-ex")
        self.assertEqual(decoded_p.presets[0].name, "SK-EX Warm")
        self.assertAlmostEqual(decoded_p.presets[0].piano_params[5], -20.0, delta=2.0)

        ebank = parser.StageKeysBank(
            name="SysEx Clav",
            engine="ep",
            profile="clavinet-d6",
            presets=[
                parser.StageKeysPatch(
                    name="Funky Clav",
                    engine="ep",
                    ep_params={5: 0.75, 6: 0.60, 14: 0.35, 16: 6.0, 17: 0.0, 19: 1.0, 21: 1.0, 22: 1.0, 25: 5.0, 26: 4.0},
                ),
            ],
        )
        raw_e = parser.encode_syx(ebank)
        decoded_e = parser.parse_syx(raw_e, "clav.syx")
        self.assertEqual(decoded_e.engine, "ep")
        self.assertEqual(decoded_e.profile, "clavinet-d6")
        self.assertEqual(decoded_e.presets[0].name, "Funky Clav")
        self.assertEqual(decoded_e.presets[0].ep_params[19], 1.0)
        self.assertEqual(decoded_e.presets[0].ep_params[21], 1.0)
        self.assertEqual(decoded_e.presets[0].ep_params[25], 5.0)


class EndToEndArchiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _run_cli(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_cli_converts_piano_and_ep_into_format4_olib_archives(self):
        src_dir = os.path.join(self.tmp.name, "inputs")
        os.makedirs(src_dir)
        piano_path = os.path.join(src_dir, "kawai_concert.json")
        with open(piano_path, "w", encoding="utf-8") as fh:
            json.dump({
                "name": "Kawai SK-EX Hall",
                "profile": "kawai-sk-ex",
                "presets": [
                    {"name": "Hall Grand", "params": {"hammer_hardness": 8.0, "string_resonance": 1.0}, "reverb_mix": 0.25},
                    {"name": "Intimate Grand", "params": {"hammer_hardness": -15.0}},
                ],
            }, fh)

        ep_path = os.path.join(src_dir, "sparkletop.toml")
        with open(ep_path, "wb") as fh:
            fh.write(b'''
name = "Sparkletop Suite"
profile = "rhodes-sparkletop"

[[presets]]
name = "Sparkle Trem"
chorus_mix = 0.18
reverb_mix = 0.20
[presets.params]
bell = 0.68
bark = 0.72
tremolo_depth = 0.55
tremolo_rate = 4.6
''')

        out_dir = os.path.join(self.tmp.name, "out")
        code, _, err = self._run_cli(
            "convert", "--from", "stage-keys",
            "--content", src_dir,
            "--plugin-dir", self.tmp.name,
            "--out", out_dir,
        )
        self.assertEqual(code, 0, err)

        olib = os.path.join(out_dir, "Converted Performances.olib")
        self.assertTrue(os.path.isfile(olib))

        manifest, files = oscairn.read_archive(olib)
        self.assertEqual(manifest["format"], "oscairn.package")
        self.assertEqual(manifest["version"], 4)
        lib_parts = [p for p in manifest["parts"] if p["kind"] == "library"]
        self.assertEqual(len(lib_parts), 1)
        items = lib_parts[0]["items"]
        kinds = [i["kind"] for i in items]
        self.assertIn("org.oscairn.piano.model", kinds)
        self.assertIn("org.oscairn.ep.model", kinds)
        self.assertEqual(kinds.count("sound"), 3)
        self.assertEqual(kinds.count("performance"), 2)

        piano_models = [n for n in files if n.endswith(".opiano-model/model.json")]
        ep_models = [n for n in files if n.endswith(".oep-model/model.json")]
        self.assertEqual(len(piano_models), 1)
        self.assertEqual(len(ep_models), 1)

        p_blob = files[piano_models[0]]
        p_doc = json.loads(p_blob.decode("utf-8"))
        models.validate_piano_model_doc(p_doc)
        p_sha = hashlib.sha256(p_blob).hexdigest()

        e_blob = files[ep_models[0]]
        e_doc = json.loads(e_blob.decode("utf-8"))
        models.validate_ep_model_doc(e_doc)
        e_sha = hashlib.sha256(e_blob).hexdigest()

        # Verify OSCS v1 states reference the exact emitted model ID & SHA-256
        state_files = [n for n in files if "/nodes/node-1/" in n and n.endswith(".clap")]
        self.assertGreaterEqual(len(state_files), 2)
        seen_shas = set()
        for sf in state_files:
            params, choice = roland_keys.decode_oscs_state(files[sf])
            self.assertTrue(params)
            self.assertIsInstance(choice, dict)
            seen_shas.add(choice["sha256"])
        self.assertIn(p_sha, seen_shas)
        self.assertIn(e_sha, seen_shas)

    def test_cli_overrides_and_dry_run_and_aliases(self):
        llp_path = os.path.join(self.tmp.name, "ep.llp")
        with open(llp_path, "wb") as fh:
            fh.write(b"Name = Stage Tine\nMalletStiffness = 60\nPickupDistance = 70\n")

        out_dry = os.path.join(self.tmp.name, "dry")
        code, _, err = self._run_cli(
            "convert", "--from", "piano-ep",
            "--content", llp_path,
            "--dry-run",
            "--out", out_dry,
        )
        self.assertEqual(code, 0, err)

        out_ovr = os.path.join(self.tmp.name, "ovr")
        code, _, err = self._run_cli(
            "convert", "--from", "stage-piano",
            "--content", llp_path,
            "--model", "wurli-200a",
            "--cabinet", "twin",
            "--tremolo-shape", "sine",
            "--plugin-dir", self.tmp.name,
            "--out", out_ovr,
        )
        self.assertEqual(code, 0, err)
        olib = os.path.join(out_ovr, "Converted Performances.olib")
        _, files = oscairn.read_archive(olib)
        ep_models = [n for n in files if n.endswith(".oep-model/model.json")]
        self.assertEqual(len(ep_models), 1)
        edoc = json.loads(files[ep_models[0]].decode("utf-8"))
        self.assertEqual(edoc["cabinet"], "twin")
        self.assertEqual(edoc["tremolo"]["shape"], "sine")
        models.validate_ep_model_doc(edoc)


if __name__ == "__main__":
    unittest.main()
