"""Unit tests for Roland VTW Organ, V-Piano / SN-AP, and SuperNATURAL EP mappers."""
import json
import struct
import unittest

from perfconv import effects, organ, plugins as plugin_catalog, report
from perfconv.sources.roland import keys, vtw, zencore


def _decode_org1(state: bytes) -> tuple[int, list[int], str, str]:
    assert state[:4] == organ.STATE_MAGIC
    version = struct.unpack_from("<I", state, 4)[0]
    words = list(struct.unpack_from("<25I", state, 8))
    pos = 8 + 25 * 4
    id_len = struct.unpack_from("<I", state, pos)[0]
    pos += 4
    model_id = state[pos:pos + id_len].decode("utf-8")
    pos += id_len
    sha_len = struct.unpack_from("<I", state, pos)[0]
    pos += 4
    model_sha = state[pos:pos + sha_len].decode("utf-8")
    assert pos + sha_len == len(state)
    return version, words, model_id, model_sha


def _plugins(rotary: bool = True):
    versions = {
        organ.PLUGIN_ID: "0.3.0",
        plugin_catalog.PIANO_PLUGIN_ID: "0.4.0",
        plugin_catalog.EP_PLUGIN_ID: "0.4.0",
        effects.ROTARY: "0.6.0",
        effects.AMP_CHAIN_PLUGIN: "0.7.0",
        effects.CHORUS: "0.7.0",
    }
    p = plugin_catalog.Plugins(versions=versions)
    if not rotary:
        p.available = lambda pid: pid != effects.ROTARY
    return p


class TestVtwOrganMapper(unittest.TestCase):
    def test_roundtrip_pack_and_parse(self):
        src = vtw.VtwTone(
            name="Gospel Full",
            wheel_type="Vintage 2",
            leakage_level=48,
            drawbars=(8, 8, 8, 6, 4, 2, 0, 0, 8),
            key_click_on=90,
            key_click_off=40,
            perc_on=True,
            perc_harmonic="3rd",
            perc_decay="Slow",
            perc_level="Normal",
            perc_trigger="Multi",
            vibrato_chorus="C3",
            od_on=True,
            od_type="Aggressive",
            od_drive=88,
            od_tone=56,
            rotary_on=True,
            rotary_fast=True,
            rotary_brake=False,
            rotary_balance=80,
            rotary_mic_dist=96,
            level=110,
            pan=-12,
        )
        parsed = vtw.parse_vtw(vtw.pack_vtw(src))
        self.assertEqual(parsed.name, "Gospel Full")
        self.assertEqual(parsed.wheel_type, "Vintage 2")
        self.assertEqual(parsed.leakage_level, 48)
        self.assertEqual(parsed.drawbars, (8, 8, 8, 6, 4, 2, 0, 0, 8))
        self.assertTrue(parsed.perc_on)
        self.assertEqual(parsed.perc_harmonic, "3rd")
        self.assertEqual(parsed.perc_decay, "Slow")
        self.assertEqual(parsed.perc_level, "Normal")
        self.assertEqual(parsed.perc_trigger, "Multi")
        self.assertEqual(parsed.vibrato_chorus, "C3")
        self.assertTrue(parsed.od_on)
        self.assertEqual(parsed.od_type, "Aggressive")
        self.assertTrue(parsed.rotary_on)
        self.assertTrue(parsed.rotary_fast)
        self.assertEqual(parsed.pan, -12)

    def test_convert_vtw_maps_drawbars_perc_cv_click_and_vk_rotary(self):
        tone = vtw.VtwTone(
            name="Rock B3",
            wheel_type="Vintage 1",
            leakage_level=40,
            drawbars=(8, 8, 8, 8, 0, 0, 0, 0, 4),
            key_click_on=100,
            key_click_off=60,
            perc_on=True,
            perc_harmonic="2nd",
            perc_decay="Fast",
            perc_level="Normal",
            perc_trigger="Single",
            vibrato_chorus="V2",
            od_on=True,
            od_type="Tube",
            od_drive=72,
            od_tone=64,
            rotary_on=True,
            rotary_fast=True,
            level=115,
        )
        rep = report.Report("test.svd", "Rock B3")
        part_rep = rep.part(0, tone.name, "VTW Organ")
        res = vtw.convert_vtw_tone(tone, _plugins(), part_rep, with_effects=True)

        self.assertEqual(res["plugin_id"], organ.PLUGIN_ID)
        self.assertEqual(res["plugin_version"], "0.3.0")
        ver, words, model_id, model_sha = _decode_org1(res["state"])
        self.assertEqual(ver, 9)
        self.assertEqual(words[:9], [8, 8, 8, 8, 0, 0, 0, 0, 4])
        self.assertEqual(words[9], 1)     # perc_on
        self.assertEqual(words[10], 0)    # 2nd harmonic
        self.assertEqual(words[11], 0)    # fast decay
        self.assertEqual(words[12], 1)    # normal level
        self.assertEqual(words[13], 0)    # single trigger
        self.assertEqual(words[14], 2)    # V2
        self.assertEqual(words[17], 7)    # key click (0.75*100+0.25*60 = 90 -> 7/10)
        self.assertEqual(words[22], 0)    # Roland VTW does not cancel 1' bar
        self.assertEqual(model_id, vtw.ROLAND_VTW_MODEL_ID)
        self.assertEqual(model_sha, vtw.ROLAND_VTW_MODEL_SHA256)

        # VK Rotary with org.oscairn.rotary.roland-vk-rotary model
        self.assertEqual(len(res["fx_chain"]), 1)
        rot = res["fx_chain"][0]
        self.assertEqual(rot.plugin_id, effects.ROTARY)
        self.assertEqual(rot.assets[0]["path"], "org.oscairn.effects.rotary-model:org.oscairn.rotary.roland-vk-rotary")

    def test_direct_overdrive_without_rotary(self):
        tone = vtw.VtwTone(name="Direct OD Organ", od_on=True, od_type="Tube", od_drive=80, rotary_on=False)
        rep = report.Report("test.svd", tone.name)
        res = vtw.convert_vtw_tone(tone, _plugins(), rep.part(0, tone.name, "VTW Organ"), with_effects=True)
        self.assertEqual(len(res["fx_chain"]), 1)
        self.assertEqual(res["fx_chain"][0].plugin_id, effects.AMP_CHAIN_PLUGIN)


class TestPianoMapper(unittest.TestCase):
    def test_vpiano_roundtrip_and_oscs_conversion_with_voicing(self):
        tone = keys.PianoTone(
            name="Studio V-Piano",
            engine="V-Piano",
            piano_model="Bright Grand",
            lid=6,
            string_resonance=96,
            damper_resonance=88,
            key_off_resonance=72,
            hammer_hardness=24,
            hammer_noise=80,
            damper_noise=64,
            pedal_noise=52,
            duplex_scale=90,
            stretch_tuning=80,
            unison_detune=40,
            string_decay=72,
            tone_character=16,
            vel_curve=-12,
            soundboard=80,
            stereo_width=80,
            fine_tune=5,
            level=108,
            eq_low_db=2,
            eq_mid_db=-1,
            eq_mid_hz=1200,
            eq_high_db=3,
            per_note_voicing=[
                keys.PianoNoteVoicing(key=24, tune_cents=-6.0, level_db=1.5, character=-15),
                keys.PianoNoteVoicing(key=60, tune_cents=0.0, level_db=0.0, character=0),
                keys.PianoNoteVoicing(key=96, tune_cents=12.5, level_db=-1.0, character=20),
            ],
        )
        parsed = keys.parse_vpiano(keys.pack_piano(tone))
        self.assertEqual(parsed.name, "Studio V-Piano")
        self.assertEqual(parsed.lid, 6)
        self.assertEqual(len(parsed.per_note_voicing), 3)
        self.assertAlmostEqual(parsed.per_note_voicing[0].tune_cents, -6.0)

        rep = report.Report("test.svd", parsed.name)
        res = keys.convert_piano_tone(parsed, "/tmp/test.svd", _plugins(), rep.part(0, parsed.name, "V-Piano"))
        self.assertEqual(res["plugin_id"], plugin_catalog.PIANO_PLUGIN_ID)
        self.assertEqual(res["plugin_version"], "0.4.0")

        params, choice = keys.decode_oscs_state(res["state"])
        self.assertEqual(len(params), 24)
        self.assertEqual(params[3], 5.0)         # Fine Tune
        self.assertGreater(params[5], 30.0)      # Positive Hammer Hardness
        self.assertGreater(params[10], 115.0)    # Stretch Tuning > 100%
        self.assertGreater(params[11], 0.0)      # String Resonance boost
        self.assertGreater(params[15], 0.0)      # Damper / Pedal Resonance boost
        self.assertGreater(params[20], 20.0)     # Lid open + bright tone
        self.assertEqual(params[23], 1200.0)     # EQ Mid Hz

        # Per-note voicing model emitted and referenced in OSCS body
        self.assertIsNotNone(choice)
        self.assertEqual(choice["picker"], "model")
        self.assertEqual(choice["type"], keys.PIANO_MODEL_TYPE)
        self.assertEqual(len(res["archive_assets"]), 1)
        model_doc = json.loads(next(iter(res["archive_assets"].values())).decode("utf-8"))
        self.assertEqual(model_doc["format"], keys.PIANO_MODEL_TYPE)
        self.assertEqual(model_doc["source"], "modeled")
        self.assertIn("level", model_doc)
        self.assertIn("tuning", model_doc)
        self.assertIn("hammer", model_doc)

    def test_snap_without_voicing_uses_builtin_model(self):
        tone = keys.PianoTone(name="Mellow Upright", engine="SN-AP", lid=1, hammer_hardness=-20)
        parsed = keys.parse_snap(keys.pack_piano(tone))
        self.assertEqual(parsed.engine, "SN-AP")
        rep = report.Report("test.svd", parsed.name)
        res = keys.convert_piano_tone(parsed, "/tmp/test.svd", _plugins(), rep.part(0, parsed.name, "SN-AP"))
        params, choice = keys.decode_oscs_state(res["state"])
        self.assertIsNone(choice)
        self.assertEqual(res["archive_assets"], {})
        self.assertLess(params[5], 0.0)   # Soft hammer
        self.assertLess(params[20], 0.0)  # Closed lid darkens Tone


class TestEpMapper(unittest.TestCase):
    def test_tine_reed_and_clavinet_mapping(self):
        # 1) Tine with per-note voicing + suitcase optical tremolo
        tine = keys.EpTone(
            name="73 Suitcase",
            ep_type="Tine",
            hardness=72,
            bell=96,
            bark=84,
            drive=44,
            tremolo_on=True,
            tremolo_depth=76,
            tremolo_rate_hz=4.8,
            tremolo_stereo=True,
            tremolo_shape=1,
            cabinet=2,
            per_note_voicing=[
                keys.EpNoteVoicing(key=52, tune_cents=-2.0, level_db=1.0, bell_db=2.0, bark_db=1.5),
                keys.EpNoteVoicing(key=64, tune_cents=1.5, level_db=-0.5, bell_db=0.0, bark_db=3.0),
            ],
        )
        parsed_tine = keys.parse_snep(keys.pack_snep(tine))
        rep = report.Report("test.svd", parsed_tine.name)
        res = keys.convert_ep_tone(parsed_tine, "/tmp/test.svd", _plugins(), rep.part(0, parsed_tine.name, "SN-EP"))
        self.assertEqual(res["plugin_id"], plugin_catalog.EP_PLUGIN_ID)
        self.assertEqual(res["plugin_version"], "0.4.0")
        params, choice = keys.decode_oscs_state(res["state"])
        self.assertEqual(len(params), 26)
        self.assertEqual(params[1], 0.0)         # Type = Tine
        self.assertGreater(params[6], 0.7)       # Bell
        self.assertGreater(params[8], 0.6)       # Bark / Pickup Distance
        self.assertGreater(params[14], 0.3)      # Drive
        self.assertGreater(params[15], 0.5)      # Tremolo Depth
        self.assertAlmostEqual(params[16], 4.8)  # Tremolo Rate
        self.assertEqual(params[17], 1.0)        # Stereo autopan
        self.assertEqual(params[25], 2.0)        # Suitcase 4x10 cabinet
        self.assertEqual(params[26], 1.0)        # Suitcase Optical tremolo
        self.assertIsNotNone(choice)
        self.assertEqual(choice["type"], keys.EP_MODEL_TYPE)
        model_doc = json.loads(next(iter(res["archive_assets"].values())).decode("utf-8"))
        self.assertEqual(model_doc["info"]["fits"]["type"], 0)
        self.assertEqual(model_doc["cabinet"], "suitcase-4x10")
        self.assertEqual(len(model_doc["voicing"]), 2)

        # 2) Reed (Wurlitzer 200A)
        reed = keys.EpTone(name="200A Reed", ep_type="Reed", bark=90, drive=50,
                           tremolo_on=True, tremolo_depth=60, tremolo_stereo=False, tremolo_shape=2, cabinet=4)
        res_reed = keys.convert_ep_tone(keys.parse_snep(keys.pack_snep(reed)), "/tmp/test.svd",
                                        _plugins(), rep.part(1, reed.name, "SN-EP"))
        p_reed, c_reed = keys.decode_oscs_state(res_reed["state"])
        self.assertEqual(p_reed[1], 1.0)   # Reed
        self.assertEqual(p_reed[17], 0.0)  # Mono tremolo
        self.assertEqual(p_reed[25], 4.0)  # Wurli 200A cabinet
        self.assertEqual(p_reed[26], 2.0)  # Reed Optical tremolo
        self.assertIsNone(c_reed)

        # 3) Clavinet D6 with pickup switch, rocker EQ, and mute bar
        clav = keys.EpTone(
            name="Funky Clav D6",
            ep_type="Clavinet",
            cabinet=5,
            clavinet_pickup=1,  # CA
            clavinet_mute=48,
            clavinet_rocker=(True, True, False, False),
            mfx=zencore.MfxBlock(mfx_type=7, mfx_name="Auto Wah", bypass=False, params=(64, 80, 48, 96)),
        )
        res_clav = keys.convert_ep_tone(keys.parse_snep(keys.pack_snep(clav)), "/tmp/test.svd",
                                        _plugins(), rep.part(2, clav.name, "SN-EP"))
        p_clav, _ = keys.decode_oscs_state(res_clav["state"])
        self.assertEqual(p_clav[1], 2.0)    # Clavinet
        self.assertEqual(p_clav[19], 1.0)   # CA pickup
        self.assertGreater(p_clav[20], 0.3) # Mute bar
        self.assertEqual((p_clav[21], p_clav[22], p_clav[23], p_clav[24]), (1.0, 1.0, 0.0, 0.0))
        self.assertEqual(p_clav[25], 5.0)   # Clavinet D6 cabinet
        self.assertEqual(len(res_clav["fx_chain"]), 1)


if __name__ == "__main__":
    unittest.main()
