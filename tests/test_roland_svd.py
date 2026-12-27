"""Unit and end-to-end tests for Roland FANTOM / FANTOM-0 .SVD Scene & User Backup reader."""
import contextlib
import io
import json
import os
import struct
import tempfile
import unittest
import zipfile

from perfconv import cli, effects, organ, oscairn, pcm, plugins as plugin_catalog
from perfconv.sources import roland
from perfconv.sources.roland import convert as roland_convert, keys, svd, svz, vtw, zencore


def _mixed_fantom_svd(*, backup_wrapper: bool = False, hardware_model: str = "FANTOM-07") -> bytes:
    """Build a synthetic FANTOM .SVD containing a 4-zone mixed-engine Scene + MDLa + unknown chunk."""
    zc_tone = zencore.ZenCoreTone(
        common=zencore.ToneCommon(name="JP Strings", category_id=8, category="Strings", level=108),
        partials=[zencore.Partial(
            index=1, enabled=True,
            osc=zencore.OscillatorBlock(osc_type="VA", va_wave="Saw"),
            tvf=zencore.TvfBlock(filter_type="LPF", slope="-24dB", cutoff=720, resonance=120),
            tva=zencore.TvaBlock(level=112, pan=-8),
        )],
        mfx=zencore.MfxBlock(mfx_type=42, mfx_name="Juno-106 Chorus", bypass=False, params=(32, 76, 80)),
    )
    vtw_tone = vtw.VtwTone(
        name="Jazz B3 VTW",
        wheel_type="Vintage 1",
        leakage_level=36,
        drawbars=(8, 8, 8, 0, 0, 0, 0, 0, 0),
        key_click_on=64,
        key_click_off=32,
        perc_on=True,
        perc_harmonic="3rd",
        perc_decay="Fast",
        perc_level="Normal",
        vibrato_chorus="C3",
        od_on=True,
        od_type="Tube",
        od_drive=54,
        od_tone=72,
        rotary_on=True,
        rotary_fast=True,
    )
    piano_tone = keys.PianoTone(
        name="Concert V-Grand",
        engine="V-Piano",
        piano_model="Concert Grand",
        lid=5,
        string_resonance=84,
        damper_resonance=76,
        hammer_hardness=12,
        hammer_noise=58,
        stretch_tuning=72,
        per_note_voicing=[
            keys.PianoNoteVoicing(key=21, tune_cents=-8.5, level_db=1.2, character=-10),
            keys.PianoNoteVoicing(key=60, tune_cents=0.0, level_db=0.0, character=5),
            keys.PianoNoteVoicing(key=108, tune_cents=14.0, level_db=-0.8, character=15),
        ],
    )
    ep_tone = keys.EpTone(
        name="Suitcase 73",
        ep_type="Tine",
        hardness=70,
        bell=88,
        bark=76,
        drive=38,
        tremolo_on=True,
        tremolo_depth=64,
        tremolo_rate_hz=4.5,
        tremolo_stereo=True,
        tremolo_shape=1,
        cabinet=2,
        per_note_voicing=[
            keys.EpNoteVoicing(key=48, tune_cents=-1.5, level_db=0.5, bell_db=1.0, bark_db=2.0),
            keys.EpNoteVoicing(key=72, tune_cents=1.0, level_db=-0.5, bell_db=2.5, bark_db=-1.0),
        ],
    )
    mdla_tone = zencore.ModelExpansionTone(
        name="JP8 Brass", category="Synth Brass", model_id=1, model_name="JUPITER-8", chunk_size=32,
    )
    scene = zencore.ZenCoreScene(
        name="Stage Live Set",
        tempo=118.5,
        chorus_type=41,
        reverb_type=80,
        zones=[
            zencore.SceneZone(part=1, enabled=True, midi_channel=1, key_low=21, key_high=108,
                              level=105, pan=-10, chorus_send=24, reverb_send=40, tone_name="Concert V-Grand"),
            zencore.SceneZone(part=2, enabled=True, midi_channel=2, key_low=36, key_high=96,
                              level=96, pan=12, reverb_send=28, tone_name="Jazz B3 VTW"),
            zencore.SceneZone(part=3, enabled=True, midi_channel=3, key_low=28, key_high=103,
                              level=100, pan=0, chorus_send=36, reverb_send=32, tone_name="Suitcase 73"),
            zencore.SceneZone(part=4, enabled=True, midi_channel=4, key_low=48, key_high=108,
                              level=88, pan=-6, reverb_send=48, tone_name="JP Strings"),
        ],
    )
    chunks = [
        ("HDRa", zencore.pack_hdr("FANTOM Backup", category_id=0, format_version=2)),
        ("ZCOR", zencore.pack_zcor(zc_tone)),
        ("VTW ", vtw.pack_vtw(vtw_tone)),
        ("VPN ", keys.pack_piano(piano_tone)),
        ("SNEP", keys.pack_snep(ep_tone)),
        ("MDLa", zencore.pack_mdla(mdla_tone)),
        ("SCEN", zencore.pack_scen(scene)),
        ("XTRA", b"\x01\x02\x03\x04"),
    ]
    return svd.pack_svd(chunks, form_type="SVDa", backup_wrapper=backup_wrapper,
                        hardware_model=hardware_model, format_version=2)


class TestSvdContainer(unittest.TestCase):
    def test_riff_and_backup_wrapper_parse_all_chunks(self):
        for wrapper, hw in ((False, "FANTOM"), (True, "FANTOM-07")):
            with self.subTest(backup_wrapper=wrapper):
                raw = _mixed_fantom_svd(backup_wrapper=wrapper, hardware_model=hw)
                self.assertTrue(svd.is_svd(raw))
                bank = svd.parse_svd(raw, source_name="FANTOM.SVD")
                self.assertEqual(bank.container_kind, "SVD")
                self.assertEqual(bank.hardware_model, hw)
                self.assertEqual(len(bank.tones), 1)
                self.assertEqual(len(bank.vtw_tones), 1)
                self.assertEqual(len(bank.piano_tones), 1)
                self.assertEqual(len(bank.ep_tones), 1)
                self.assertEqual(len(bank.model_expansions), 1)
                self.assertEqual(len(bank.scenes), 1)
                self.assertEqual(bank.unknown_chunks, ["XTRA"])
                self.assertEqual(bank.scenes[0].name, "Stage Live Set")
                self.assertEqual(len(bank.scenes[0].zones), 4)

    def test_direct_fantom0_stream_and_snap_chunk(self):
        snap_tone = keys.PianoTone(name="SN Stage Grand", engine="SN-AP", lid=6, string_resonance=90)
        body = svz.pack_chunk("SNAP", keys.pack_piano(snap_tone))
        # Direct FT0 stream with 4-byte version header
        ver_hdr = struct.pack("<HH", 3, 0)
        raw = b"FT0 " + struct.pack("<I", len(ver_hdr) + len(body)) + ver_hdr + body
        self.assertTrue(svd.is_svd(raw))
        bank = svd.parse_svd(raw, source_name="STAGE.SVD")
        self.assertEqual(bank.hardware_model, "FANTOM-0")
        self.assertEqual(bank.format_version, 3)
        self.assertEqual(len(bank.piano_tones), 1)
        self.assertEqual(bank.piano_tones[0].engine, "SN-AP")
        self.assertEqual(bank.piano_tones[0].name, "SN Stage Grand")

    def test_malformed_svd_raises(self):
        with self.assertRaises(svd.SvdFormatError):
            svd.parse_svd_container(b"short")
        with self.assertRaises(svd.SvdFormatError):
            svd.parse_svd_container(b"NOPE\x00\x00\x00\x00\x00\x00\x00\x00")
        with self.assertRaises(svd.SvdFormatError):
            svd.parse_svd_container(b"RIFF\x04\x00\x00\x00XXXX")
        with self.assertRaises(svd.SvdFormatError):
            svd.parse_svd_container(b"RIFF\x99\x00\x00\x00SVDa")

    def test_resolve_discovers_both_svz_and_svd(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "a.svz")
            p2 = os.path.join(tmp, "B.SVD")
            p3 = os.path.join(tmp, "sub", "c.svd")
            os.makedirs(os.path.dirname(p3))
            for p in (p1, p2, p3):
                with open(p, "wb") as f:
                    f.write(b"")
            found = roland.resolve([tmp])
            self.assertEqual([os.path.basename(p) for p in found], ["B.SVD", "a.svz", "c.svd"])


class TestSvdEndToEnd(unittest.TestCase):
    def test_mixed_engine_svd_scene_converts_to_olib_and_dry_run(self):
        raw = _mixed_fantom_svd(backup_wrapper=True, hardware_model="FANTOM-08")
        with tempfile.TemporaryDirectory() as tmp:
            svd_path = os.path.join(tmp, "FANTOM_BACKUP.SVD")
            with open(svd_path, "wb") as f:
                f.write(raw)

            # 1) --dry-run via --from roland-fantom
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main([
                    "convert", "--from", "roland-fantom",
                    "--content", svd_path, "--dry-run",
                ])
            self.assertEqual(rc, 0)
            dry_text = buf.getvalue()
            self.assertIn("1 tones, 1 VTW organs, 1 V-Piano/SN-AP, 1 SN-EP, 1 scenes", dry_text)
            self.assertIn("1 Model Expansions", dry_text)

            # 2) Full conversion to Sounds, Performance, and Format 4 .olib
            plugins = plugin_catalog.Plugins(versions={
                pcm.PLUGIN_ID: "0.15.0",
                organ.PLUGIN_ID: "0.3.0",
                plugin_catalog.PIANO_PLUGIN_ID: "0.4.0",
                plugin_catalog.EP_PLUGIN_ID: "0.4.0",
                effects.ROTARY: "0.6.0",
                effects.CHORUS: "0.7.0",
                effects.REVERB: "0.12.0",
            })
            bank = svd.parse_svd(raw, source_name=svd_path)
            conv_rep, (doc, states), sounds, assets = roland_convert.convert_bank(bank, svd_path, plugins)

            # 5 Sounds emitted: ZEN-Core + VTW + V-Piano + SN-EP + ABM/VA (JUPITER-8)
            self.assertEqual(len(sounds), 5)
            sound_plugins = [sdoc["nodes"][0]["plugin"]["id"] for sdoc, _ in sounds]
            self.assertEqual(sound_plugins, [
                pcm.PLUGIN_ID,
                organ.PLUGIN_ID,
                plugin_catalog.PIANO_PLUGIN_ID,
                plugin_catalog.EP_PLUGIN_ID,
                "org.oscairn.va",
            ])

            # Mixed-engine Performance has 4 player parts + 2 shared Scene buses (Chorus + Reverb)
            self.assertEqual(doc["info"]["name"], "Stage Live Set")
            self.assertAlmostEqual(doc["transport"]["tempo"], 118.5)
            player_parts = [p for p in doc["parts"] if p["input"]["kind"] != "bus"]
            self.assertEqual(len(player_parts), 4)
            nodes_by_key = {n["key"]: n for n in doc["nodes"]}
            part_engines = [nodes_by_key[p["chain"][0]]["plugin"]["id"] for p in player_parts]
            self.assertEqual(part_engines, [
                plugin_catalog.PIANO_PLUGIN_ID,
                organ.PLUGIN_ID,
                plugin_catalog.EP_PLUGIN_ID,
                pcm.PLUGIN_ID,
            ])

            # VTW Organ part carries VK Rotary in its chain
            vtw_part = player_parts[1]
            self.assertEqual(len(vtw_part["chain"]), 2)
            self.assertEqual(nodes_by_key[vtw_part["chain"][1]]["plugin"]["id"], effects.ROTARY)

            # Per-note voicing model assets were emitted for both Piano and EP
            asset_paths = list(assets.keys())
            self.assertTrue(any(p.endswith(".opiano-model/model.json") for p in asset_paths))
            self.assertTrue(any(p.endswith(".oep-model/model.json") for p in asset_paths))

            # Package into a real Format 4 .olib archive via CLI and verify structure
            out_dir = os.path.join(tmp, "out")
            plugin_dir = os.path.join(tmp, "plugins")
            os.makedirs(plugin_dir, exist_ok=True)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc2 = cli.main([
                    "convert", "--from", "roland-fantom",
                    "--content", svd_path, "--out", out_dir, "--plugin-dir", plugin_dir,
                ])
            self.assertEqual(rc2, 0)
            olibs = [f for f in os.listdir(out_dir) if f.endswith(".olib")]
            self.assertEqual(len(olibs), 1)
            manifest, files = oscairn.read_archive(os.path.join(out_dir, olibs[0]))
            self.assertEqual(manifest["format"], "oscairn.package")
            self.assertEqual(manifest["version"], 4)
            names = set(files.keys())
            self.assertTrue(any(n.endswith("performance.json") for n in names))
            self.assertTrue(any(n.endswith("sound.json") for n in names))
            self.assertTrue(any(n.endswith(".opiano-model/model.json") for n in names))
            self.assertTrue(any(n.endswith(".oep-model/model.json") for n in names))


if __name__ == "__main__":
    unittest.main()
