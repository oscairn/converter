"""Tests for Pianoteq .fxp (Steinberg FXP/XML & key-value) -> Oscairn Piano / Oscairn EP."""
import contextlib
import io
import os
import struct
import tempfile
import unittest

from perfconv import cli, effects, oscairn, plugins as plugin_catalog
from perfconv.sources.piano import pianoteq
from perfconv.sources.roland import keys as roland_keys


def _plugins():
    return plugin_catalog.Plugins(versions={
        plugin_catalog.PIANO_PLUGIN_ID: "0.4.0",
        plugin_catalog.EP_PLUGIN_ID: "0.4.0",
        effects.REVERB: "0.12.0",
    })


class TestPianoteqFxpParser(unittest.TestCase):
    def test_xml_fxp_round_trip_plain_and_compressed(self):
        params = {
            "Hammer Hardness Piano": "0.85",
            "Hammer Hardness Mezzo": "1.05",
            "Hammer Hardness Forte": "1.25",
            "Unison Width": "1.35",
            "Impedance": "1.15",
            "Lid Position": "Open",
            "Stereo Width": "1.25",
            "Sympathetic Resonance": "-3.5 dB",
            "Damper Noise": "-8.0 dB",
            "Pedal Noise": "-12.0 dB",
            "Diapason": "442.0 Hz",
            "EQ Low": "2.0 dB",
            "EQ Mid": "-1.5 dB",
            "EQ Mid Freq": "850 Hz",
            "EQ High": "1.5 dB",
            "Reverb Switch": "1",
            "Reverb Mix": "30",
            "Reverb Duration": "2.4 s",
        }
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                raw = pianoteq.pack_pianoteq_fxp(
                    "Steinway D Concert", params, instrument="Steinway D",
                    fmt="xml", compressed=compressed,
                )
                preset = pianoteq.parse_fxp(raw, source_name="steinway.fxp")
                self.assertEqual(preset.name, "Steinway D Concert")
                self.assertEqual(preset.instrument, "Steinway D")
                self.assertEqual(preset.format_kind, "xml")
                self.assertEqual(preset.raw_params["Lid Position"], "Open")
                self.assertEqual(preset.raw_params["Unison Width"], "1.35")

    def test_kv_fxp_parsing(self):
        raw = pianoteq.pack_pianoteq_fxp(
            "Vintage Mk I",
            {"Bell": "0.75", "Pickup Distance": "0.65", "Tremolo Switch": "on", "Tremolo Rate": "5.2"},
            instrument="Vintage Tines Mk I",
            fmt="kv",
        )
        preset = pianoteq.parse_fxp(raw)
        self.assertEqual(preset.format_kind, "kv")
        self.assertEqual(preset.instrument, "Vintage Tines Mk I")
        self.assertEqual(preset.raw_params["Bell"], "0.75")

    def test_malformed_fxp_raises(self):
        with self.assertRaises(pianoteq.FxpFormatError):
            pianoteq.parse_fxp(b"short")
        with self.assertRaises(pianoteq.FxpFormatError):
            pianoteq.parse_fxp(b"BAD!" + b"\x00" * 60)
        bad_magic = struct.pack(">4sI4sI4sII28s", b"CcnK", 52, b"XXXX", 1, b"Ptq8", 1, 0, b"Bad")
        with self.assertRaises(pianoteq.FxpFormatError):
            pianoteq.parse_fxp(bad_magic)
        trunc_fpch = struct.pack(">4sI4sI4sII28sI", b"CcnK", 56, b"FPCh", 1, b"Ptq8", 1, 1, b"Trunc", 999)
        with self.assertRaises(pianoteq.FxpFormatError):
            pianoteq.parse_fxp(trunc_fpch)


class TestPianoteqConversion(unittest.TestCase):
    def test_acoustic_piano_maps_to_oscairn_piano_with_reverb(self):
        raw = pianoteq.pack_pianoteq_fxp(
            "Concert Grand D",
            {
                "Hammer Hardness": "1.2",
                "Unison Width": "1.4",
                "Impedance": "1.25",
                "Octave Stretching": "1.1",
                "Lid Position": "Open",
                "Stereo Width": "1.3",
                "Sympathetic Resonance": "-2.0 dB",
                "Damper Noise": "-6.0 dB",
                "Pedal Noise": "-9.0 dB",
                "Diapason": "442.0 Hz",
                "EQ Low": "1.5 dB",
                "EQ Mid": "-1.0 dB",
                "EQ Mid Freq": "900 Hz",
                "EQ High": "2.0 dB",
                "Reverb Switch": "true",
                "Reverb Mix": "28",
                "Reverb Duration": "2.2",
            },
            instrument="Steinway Model D",
        )
        rep, (doc, states), sounds, assets = pianoteq.convert_fxp(raw, "concert.fxp", _plugins())
        self.assertEqual(rep.parts[0]["target"], plugin_catalog.PIANO_PLUGIN_ID)
        self.assertEqual(len(sounds), 1)
        self.assertEqual(len(doc["nodes"]), 2)
        self.assertEqual(doc["nodes"][0]["plugin"]["id"], plugin_catalog.PIANO_PLUGIN_ID)
        self.assertEqual(doc["nodes"][1]["plugin"]["id"], effects.REVERB)

        params, choice = roland_keys.decode_oscs_state(states["node-1"].state)
        self.assertIsNone(choice)
        # Diapason 442 Hz -> ~+7.85 cents
        self.assertGreater(params[3], 7.0)
        # Hammer hardness 1.2 -> +20%
        self.assertAlmostEqual(params[5], 20.0, places=1)
        # Unison width 1.4 -> 140%
        self.assertAlmostEqual(params[8], 140.0, places=1)
        # Impedance 1.25 -> 125%
        self.assertAlmostEqual(params[9], 125.0, places=1)
        # Octave stretching 1.1 -> 110%
        self.assertAlmostEqual(params[10], 110.0, places=1)
        # Sympathetic resonance -2 dB
        self.assertAlmostEqual(params[11], -2.0, places=1)
        # Damper & pedal noise
        self.assertAlmostEqual(params[18], -6.0, places=1)
        self.assertAlmostEqual(params[19], -9.0, places=1)
        # Lid open shifts Tone positive and High shelf up
        self.assertGreater(params[20], 10.0)
        self.assertAlmostEqual(params[21], 1.5, places=1)
        self.assertAlmostEqual(params[22], -1.0, places=1)
        self.assertAlmostEqual(params[23], 900.0, places=1)
        self.assertGreater(params[24], 2.0)

    def test_ep_routing_rhodes_wurlitzer_clavinet(self):
        cases = (
            ("Rhodes Mk I Suitcase", "Rhodes Mk I", 0.0, 2.0),
            ("Wurlitzer 200A Funk", "Wurlitzer 200A", 1.0, 4.0),
            ("Clavinet D6 Bright", "Hohner Clavinet D6", 2.0, 5.0),
        )
        for name, inst, expected_type, expected_cab in cases:
            with self.subTest(instrument=inst):
                raw = pianoteq.pack_pianoteq_fxp(
                    name,
                    {
                        "Hammer Hardness": "1.3",
                        "Bell": "0.72",
                        "Pickup Distance": "0.68",
                        "Overdrive": "0.35",
                        "Tremolo Switch": "1",
                        "Tremolo Depth": "0.6",
                        "Tremolo Rate": "5.5",
                        "EQ Low": "3.0",
                        "EQ High": "2.0",
                    },
                    instrument=inst,
                )
                rep, (doc, states), sounds, _ = pianoteq.convert_fxp(raw, f"{name}.fxp", _plugins())
                self.assertEqual(rep.parts[0]["target"], plugin_catalog.EP_PLUGIN_ID)
                self.assertEqual(doc["nodes"][0]["plugin"]["id"], plugin_catalog.EP_PLUGIN_ID)
                params, _ = roland_keys.decode_oscs_state(states["node-1"].state)
                self.assertEqual(params[1], expected_type)
                self.assertEqual(params[25], expected_cab)
                self.assertAlmostEqual(params[6], 0.72, places=2)
                self.assertAlmostEqual(params[8], 0.68, places=2)
                self.assertAlmostEqual(params[14], 0.35, places=2)
                self.assertAlmostEqual(params[15], 0.6, places=2)
                self.assertAlmostEqual(params[16], 5.5, places=2)

    def test_cli_end_to_end_mixed_acoustic_and_ep_folder_to_olib(self):
        acoustic_fxp = pianoteq.pack_pianoteq_fxp(
            "Bluthner Model 1",
            {"Lid Position": "Half", "Sympathetic Resonance": "-1.5 dB", "Reverb Switch": "1", "Reverb Mix": "20"},
            instrument="Bluthner Model 1",
        )
        rhodes_fxp = pianoteq.pack_pianoteq_fxp(
            "Mk II Warm",
            {"Bell": "0.65", "Pickup Distance": "0.55", "Tremolo Switch": "1", "Tremolo Depth": "0.45"},
            instrument="Vintage Rhodes Mk II",
            fmt="kv",
        )
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "presets")
            out_dir = os.path.join(tmp, "out")
            plugin_dir = os.path.join(tmp, "plugins")
            os.makedirs(src_dir)
            os.makedirs(plugin_dir)
            with open(os.path.join(src_dir, "01_bluthner.fxp"), "wb") as f:
                f.write(acoustic_fxp)
            with open(os.path.join(src_dir, "02_rhodes.fxp"), "wb") as f:
                f.write(rhodes_fxp)

            # Dry-run via --from pianoteq-fxp
            dry_buf = io.StringIO()
            with contextlib.redirect_stdout(dry_buf):
                rc_dry = cli.main(["convert", "--from", "pianoteq-fxp", "--content", src_dir, "--dry-run"])
            self.assertEqual(rc_dry, 0)
            self.assertIn("Performances: 2", dry_buf.getvalue())

            # Full archive conversion via alias --from pianoteq
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = cli.main([
                    "convert", "--from", "pianoteq",
                    "--content", src_dir, "--out", out_dir, "--plugin-dir", plugin_dir,
                ])
            self.assertEqual(rc, 0)
            olibs = [f for f in os.listdir(out_dir) if f.endswith(".olib")]
            self.assertEqual(len(olibs), 1)
            manifest, files = oscairn.read_archive(os.path.join(out_dir, olibs[0]))
            self.assertEqual(manifest["format"], "oscairn.package")
            self.assertEqual(manifest["version"], 4)
            perfs = [k for k in files if k.endswith("performance.json")]
            sounds = [k for k in files if k.endswith("sound.json")]
            self.assertEqual(len(perfs), 2)
            self.assertEqual(len(sounds), 2)


if __name__ == "__main__":
    unittest.main()
