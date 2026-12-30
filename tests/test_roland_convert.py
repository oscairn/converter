"""End-to-end tests for Roland ZEN-Core Milestone 1B conversion (.svz -> Oscairn Sounds, Performances & .olib)."""
import base64
import contextlib
import io
import json
import math
import os
import struct
import tempfile
import unittest
import wave
import zlib
from unittest import mock

from perfconv import cli, effects, oscairn, pcm, plugins as plugin_catalog, published
from perfconv.sources.roland import convert as roland_convert, mfx as roland_mfx, svz, zencore
from tests.test_published import ROOT, _keys, _sign, declared, remake


def _sine_pcm16(frames: int = 512, freq: float = 440.0, sr: int = 44100) -> bytes:
    samples = [int(round(20000.0 * math.sin(2.0 * math.pi * freq * i / sr))) for i in range(frames)]
    return struct.pack(f"<{frames}h", *samples)


def _decode_osmp_from_state(state_bytes: bytes) -> tuple[dict, list[dict], list[str]]:
    """Parse an OSMP v1 binary blob embedded in a Sampler snapshot/state text."""
    text = state_bytes.decode("utf-8")
    # Second line holds the patch; last whitespace token is the base64 blob
    patch_line = [ln.strip() for ln in text.splitlines() if ln.strip()][1]
    tokens = patch_line.split()
    while tokens and tokens[-1].startswith(("model=", "part_aeg_")):
        tokens.pop()
    b64 = tokens[-1]
    raw = base64.b64decode(b64)
    assert raw[:4] == b"OSMP", f"bad OSMP magic: {raw[:4]!r}"
    version, flags, total_size, crc = struct.unpack_from("<HHII", raw, 4)
    assert version == 1 and flags == 0 and total_size == len(raw)
    body = raw[16:]
    assert zlib.crc32(body) == crc, "OSMP CRC-32 mismatch"

    n_refs, n_els, n_regs, n_part = struct.unpack_from("<4H", body, 0)
    pos = 8
    part_vals = struct.unpack_from(f"<{n_part}h", body, pos)
    pos += n_part * 2
    part_names = list(pcm.PART.keys())[:n_part]
    part = dict(zip(part_names, part_vals))

    for _ in range(n_refs):
        rlen = body[pos]
        pos += 1 + rlen

    el_names = {row[0]: name for name, row in pcm.ELEMENT.items()}
    elements = []
    for _ in range(n_els):
        count = struct.unpack_from("<H", body, pos)[0]
        pos += 2
        el = {}
        for _ in range(count):
            pid, val = struct.unpack_from("<Hh", body, pos)
            pos += 4
            el[el_names[pid]] = val
        elements.append(el)

    # Skip explicit regions (32 bytes each)
    pos += n_regs * 32
    n_wids = struct.unpack_from("<H", body, pos)[0]
    pos += 2
    wids = [body[pos + 32 * i:pos + 32 * (i + 1)].hex() for i in range(n_wids)]
    return part, elements, wids


def _four_partial_pcm_tone(name="Studio Grand"):
    p1 = zencore.Partial(
        index=1, enabled=True,
        key_low=21, key_high=108, vel_low=1, vel_high=127, vel_fade_low=8, vel_fade_high=4,
        osc=zencore.OscillatorBlock(osc_type="PCM", wave_bank="Embedded", wave_id_l=5001, wave_gain=3),
        pitch=zencore.PitchBlock(coarse=0, fine=-4, random_depth=3, keyfollow=100,
                                 env_depth=6, env_times=(5, 15, 25, 35), env_levels=(0, 4, 0, 0)),
        tvf=zencore.TvfBlock(filter_type="LPF", slope="-24dB", cutoff=780, resonance=160,
                             keyfollow=40, vel_sens=32, env_depth=28,
                             env_times=(4, 40, 60, 30), env_levels=(127, 90, 60, 0)),
        tva=zencore.TvaBlock(level=120, vel_sens=44, pan=-10, pan_random=6, pan_alternate=4, pan_keyfollow=12,
                             env_times=(2, 48, 72, 36), env_levels=(127, 100, 64, 0)),
        lfo1=zencore.LfoBlock(waveform="SIN", rate=40, delay_time=10, fade_time=20, pitch_depth=5, tvf_depth=12),
    )
    p2 = zencore.Partial(
        index=2, enabled=True,
        key_low=21, key_high=108, vel_low=64, vel_high=127,
        osc=zencore.OscillatorBlock(osc_type="PCM", wave_bank="ROM", wave_id_l=101),
        tvf=zencore.TvfBlock(filter_type="HPF", slope="-12dB", cutoff=220, resonance=40),
        tva=zencore.TvaBlock(level=92, pan=10),
    )
    p3 = zencore.Partial(
        index=3, enabled=True,
        key_low=48, key_high=127, vel_low=1, vel_high=127,
        osc=zencore.OscillatorBlock(osc_type="VA", va_wave="Saw"),
        tvf=zencore.TvfBlock(filter_type="BPF", slope="-24dB", cutoff=512, resonance=100),
        tva=zencore.TvaBlock(level=80, pan=-20),
        lfo1=zencore.LfoBlock(waveform="STEP", rate=64, tempo_sync=True, tvf_depth=30,
                              step_curves=(0, 4, 8, 12, 16, 20, 24, 28, 32, 28, 24, 20, 16, 12, 8, 4)),
        step_lfo_enabled=True,
    )
    p4 = zencore.Partial(
        index=4, enabled=True,
        key_low=0, key_high=127, vel_low=1, vel_high=127,
        osc=zencore.OscillatorBlock(osc_type="Noise", va_wave="Noise"),
        tvf=zencore.TvfBlock(filter_type="OFF"),
        tva=zencore.TvaBlock(level=36, pan=20),
    )
    return zencore.ZenCoreTone(
        common=zencore.ToneCommon(
            name=name, category_id=1, category="Acoustic Piano",
            level=112, pan=0, coarse_tune=0, fine_tune=2,
            bend_up=2, bend_down=2,
            structure_12="Booster", structure_34="Normal", booster_12=12,
            partial_switches=(True, True, True, True),
        ),
        partials=[p1, p2, p3, p4],
        matrix=zencore.MatrixControl(routes=[
            zencore.MatrixRoute(1, "Modulation (CC1)", 2, "Cutoff", 36, (True, True, False, False)),
            zencore.MatrixRoute(5, "Aftertouch", 6, "LFO1 Pitch Depth", 28, (True, False, True, False)),
            zencore.MatrixRoute(13, "Expression (CC11)", 4, "Level", 40, (True, True, True, True)),
            zencore.MatrixRoute(6, "Velocity", 2, "Cutoff", 18, (True, False, False, False)),
        ]),
        mfx=zencore.MfxBlock(
            mfx_type=41, mfx_name="CE-1 Chorus", mapped_in_phase1b=True,
            bypass=False, params=(36, 80, 0, 20, 72),
            control_routes=[zencore.MfxControlRoute(1, "Modulation (CC1)", 0, 40)],
        ),
    )


def _bridged_va_and_1c_tone(name="Hybrid Lead"):
    p1 = zencore.Partial(
        index=1, enabled=True,
        osc=zencore.OscillatorBlock(osc_type="VA", va_wave="Square", pulse_width=32, pw_mod_depth=24),
        tvf=zencore.TvfBlock(filter_type="LPF2", slope="-12dB", cutoff=620, resonance=280),
        lfo2=zencore.LfoBlock(waveform="TRI", rate=20, pitch_depth=8),
    )
    p2 = zencore.Partial(
        index=2, enabled=True,
        osc=zencore.OscillatorBlock(osc_type="SuperSAW", va_wave="SuperSAW", supersaw_detune=64, supersaw_mix=96),
        tvf=zencore.TvfBlock(filter_type="PKG", slope="-12dB", cutoff=480, resonance=120),
    )
    p3 = zencore.Partial(
        index=3, enabled=True,
        osc=zencore.OscillatorBlock(osc_type="PCM-Sync", wave_bank="ROM", wave_id_l=303),
        tvf=zencore.TvfBlock(filter_type="LPF3", slope="-24dB", cutoff=700, resonance=200),
    )
    p4 = zencore.Partial(
        index=4, enabled=True,
        osc=zencore.OscillatorBlock(osc_type="VA", va_wave="Triangle"),
        tvf=zencore.TvfBlock(filter_type="LPF", slope="-24dB", cutoff=900, resonance=40),
    )
    return zencore.ZenCoreTone(
        common=zencore.ToneCommon(
            name=name, category_id=4, category="Synth Lead",
            mono=True, legato=True, portamento_switch=True, portamento_time=40,
            structure_12="Ring", structure_34="XMOD",
            partial_switches=(True, True, True, True),
        ),
        partials=[p1, p2, p3, p4],
        matrix=zencore.MatrixControl(routes=[
            zencore.MatrixRoute(5, "Aftertouch", 12, "XMOD Depth", 50, (True, True, True, True)),
        ]),
        mfx=zencore.MfxBlock(mfx_type=5, mfx_name="Step Filter", mapped_in_phase1b=False, bypass=False),
    )


class RolandMfxTests(unittest.TestCase):
    def test_at_least_50_mfx_types_map_cleanly_to_oscairn_effects(self):
        plugins = plugin_catalog.Plugins()
        mapped_ids = [mid for mid, (_, ok) in roland_mfx.MFX_CATALOG.items() if mid != 0 and ok]
        self.assertGreaterEqual(len(mapped_ids), 50)
        for mid in mapped_ids:
            with self.subTest(mfx_id=mid, name=roland_mfx.MFX_CATALOG[mid][0]):
                res = roland_mfx.map_mfx(mid, (48, 64, 32, 40, 72), plugins=plugins)
                self.assertIsNotNone(res)
                self.assertTrue(res.plugin_id.startswith("org.oscairn."))
                self.assertTrue(res.state)

    def test_roland_models_emit_rfc0052_model_refs(self):
        plugins = plugin_catalog.Plugins()
        for mid, expected_model, expected_plugin in (
            (41, "org.oscairn.chorus.roland-ce-1", effects.CHORUS),
            (42, "org.oscairn.chorus.roland-juno-106-chorus", effects.CHORUS),
            (43, "org.oscairn.chorus.roland-sdd-320", effects.CHORUS),
            (46, "org.oscairn.chorus.roland-sbf-325", effects.CHORUS),
            (52, "org.oscairn.chorus.roland-ph-1", effects.CHORUS),
            (56, "org.oscairn.rotary.roland-vk-rotary", effects.ROTARY),
            (72, "org.oscairn.delay.roland-re-201-space-echo", effects.DELAY),
            (21, "org.oscairn.amp.roland-jc-120-clean", effects.AMP_CHAIN_PLUGIN),
            (17, "org.oscairn.amp.boss-od-1", effects.AMP_CHAIN_PLUGIN),
            (18, "org.oscairn.amp.boss-ds-1", effects.AMP_CHAIN_PLUGIN),
        ):
            with self.subTest(mfx_id=mid, model=expected_model):
                res = roland_mfx.map_mfx(mid, (40, 70, 20, 60, 80), plugins=plugins)
                self.assertIsNotNone(res)
                self.assertEqual(res.plugin_id, expected_plugin)
                self.assertEqual(len(res.assets), 1)
                self.assertIn(expected_model, res.assets[0]["path"])
                self.assertEqual(res.item_choices[0]["id"], expected_model)
                pkg = oscairn.model_package_for(res.item_choices[0]["type"], expected_model)
                self.assertEqual(pkg, "org.oscairn.effects.roland")
                if isinstance(res.state, bytes) and expected_plugin != effects.ROTARY:
                    body = effects.decode_oscs_body(res.state)
                    decoded = effects.decode_mode_model_body(body)
                    self.assertIsNotNone(decoded)
                    self.assertEqual(decoded[1], expected_model)

    def test_unmapped_exotic_mfx_bypasses_and_logs_to_report(self):
        plugins = plugin_catalog.Plugins()
        for mid in (5, 51, 76, 85):  # Step Filter, Step Phaser, Lo-Fi Radio, RSS 3D
            part_rep = {"converted": 0, "items": []}
            blk = zencore.MfxBlock(mfx_type=mid, mfx_name=zencore.MFX_TYPES[mid][0], mapped_in_phase1b=False)
            self.assertIsNone(roland_mfx.convert_mfx(blk, plugins, part_rep))
            self.assertIn(blk.mfx_name, part_rep["fx_unmapped"])
            self.assertTrue(any(it["status"] == "todo" and it["block"] == "MFX" for it in part_rep["items"]))


class RolandConvertUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _write_waves_dir(self):
        wdir = os.path.join(self.tmp.name, "waves")
        os.makedirs(os.path.join(wdir, "samples"), exist_ok=True)
        wav_path = os.path.join(wdir, "samples", "101.wav")
        with wave.open(wav_path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(_sine_pcm16(512, 261.63))
        with open(os.path.join(wdir, "0101 Piano.sfz"), "w", encoding="utf-8") as f:
            f.write("<region> sample=samples/101.wav lokey=0 hikey=127 pitch_keycenter=60 loop_mode=loop_continuous loop_start=0 loop_end=511\n")
        return wdir

    def test_four_partial_pcm_tone_matrix_mfx_and_step_lfo(self):
        tone = _four_partial_pcm_tone()
        wave_hdr = svz.WaveHeader(
            wave_id=5001, name="Hammer", sample_rate=44100, channels=1, bit_depth=16,
            frame_count=512, loop_start=16, loop_end=480, loop_mode=1, root_key=60,
        )
        raw = svz.pack_svz([
            ("HDRa", zencore.pack_hdr("Studio Grand", category_id=1)),
            ("ZCOR", zencore.pack_zcor(tone)),
            ("WAVE", svz.pack_wave_header(wave_hdr, _sine_pcm16(512, 440.0))),
        ])
        bank = zencore.parse_svz(raw, "grand.svz")
        plugins = plugin_catalog.Plugins(versions={pcm.PLUGIN_ID: "0.13.4"})
        waves_dir = self._write_waves_dir()

        rep, (doc, states), sounds, assets = roland_convert.convert_bank(
            bank, os.path.join(self.tmp.name, "grand.svz"), plugins, waves_dir=waves_dir,
        )

        # 1 Sound + 1 Performance, 2 nodes (Sampler + CE-1 Chorus)
        self.assertEqual(len(sounds), 1)
        sdoc, sstates = sounds[0]
        self.assertEqual(sdoc["format"], "oscairn.sound")
        self.assertEqual(doc["format"], "oscairn.performance")
        self.assertEqual([n["plugin"]["id"] for n in sdoc["nodes"]], [pcm.PLUGIN_ID, effects.CHORUS])

        # Strictly no Yamaha AWM2 model attached, but Roland CE-1 model IS in dependencies.items
        dep_ids = [d["id"] for d in doc["dependencies"]["items"]]
        self.assertIn("org.oscairn.chorus.roland-ce-1", dep_ids)
        self.assertNotIn(pcm.MODEL_AWM2, dep_ids)

        # Verify OSMP v1 blob inside Sampler state
        part, elements, wids = _decode_osmp_from_state(sstates["node-1"].state)
        self.assertEqual(len(elements), 4)
        self.assertEqual(len(wids), 4)
        # Partial 1: LPF -24dB -> fil_type=0 (default, omitted in sparse dict), Booster 12dB -> eq_type=3
        self.assertEqual(elements[0]["key_lo"], 21)
        self.assertEqual(elements[0]["key_hi"], 108)
        self.assertEqual(elements[0]["eq_type"], 3)
        self.assertEqual(elements[0]["pan_random"], 6)
        self.assertEqual(elements[0]["pan_alternate"], 4)
        # Partial 1 velocity->cutoff matrix route added to fil_velsens (32 + 18 = 50)
        self.assertEqual(elements[0]["fil_velsens"], 50)
        # Partial 2: HPF -12dB -> fil_type=7
        self.assertEqual(elements[1]["fil_type"], 7)
        # Partial 3: BPF -24dB -> fil_type=8, 16-Step LFO mapped to plfo_wave=12
        self.assertEqual(elements[2]["fil_type"], 8)
        self.assertEqual(part["plfo_wave"], 12)
        self.assertEqual(part["plfo_tempo_sync"], 1)
        self.assertEqual(part["plfo_dst1"], 66)  # Cutoff
        # Matrix Control boxes 1..3 (CC1->Cutoff, AT->ElfoPitch, CC11->Level)
        self.assertEqual((part["box1_src"], part["box1_dst"]), (1, 85))
        self.assertEqual((part["box2_src"], part["box2_dst"]), (2, 64))
        self.assertEqual((part["box3_src"], part["box3_dst"]), (3, 60))
        # Per-partial switches on box1: Partials 1 & 2 enabled (default 1), Partials 3 & 4 disabled (0)
        self.assertEqual(elements[2]["box_sw1"], 0)
        self.assertEqual(elements[3]["box_sw1"], 0)

        # MFX Control route mapped to Performance controls + assignments
        self.assertEqual(len(doc["controls"]), 1)
        self.assertEqual(doc["assignments"][0]["source"], "wheel:2")

        # Embedded wave + --waves SFZ resolved with zero missing ROM waves
        self.assertNotIn("zencore_rom_waves_missing", rep.parts[0])
        # Canonical .osp and .owf assets emitted
        self.assertTrue(any(k.startswith(oscairn.SAMPLES) and k.endswith(".osp") for k in assets))
        self.assertTrue(any(k.startswith(oscairn.WAVEFORMS) and k.endswith(".owf") for k in assets))

    def test_va_bridge_and_milestone_1c_feature_reporting(self):
        tone = _bridged_va_and_1c_tone()
        raw = svz.pack_svz([("ZCOR", zencore.pack_zcor(tone))])
        bank = zencore.parse_svz(raw, "hybrid.svz")
        plugins = plugin_catalog.Plugins(versions={pcm.PLUGIN_ID: "0.13.4"})

        rep, (doc, _), sounds, assets = roland_convert.convert_bank(
            bank, os.path.join(self.tmp.name, "hybrid.svz"), plugins,
        )
        self.assertEqual(len(sounds), 1)
        # Unmapped Step Filter bypassed -> only Sampler node in chain
        self.assertEqual([n["plugin"]["id"] for n in doc["nodes"]], [pcm.PLUGIN_ID])
        part_rep = rep.parts[0]
        blocked = set(part_rep["zencore_blocked"])
        for feat in ("Structure:Ring", "Structure:XMOD", "Osc:SuperSAW", "Osc:PCM-Sync", "Osc:PWM",
                     "TVF:LPF2", "TVF:PKG", "TVF:LPF3", "LFO2"):
            self.assertIn(feat, blocked)
        self.assertIn("Step Filter", part_rep["fx_unmapped"])
        self.assertIn(303, part_rep["zencore_rom_waves_missing"])
        self.assertTrue(any(k.endswith(".owf") for k in assets))

    def test_native_milestone_1c_wiring_on_sampler_0_15_0(self):
        tone = _bridged_va_and_1c_tone("Native 1C Lead")
        # Enable per-partial Step LFO on TWO partials to prove independent estep_* wiring
        tone.partials[0].step_lfo_enabled = True
        tone.partials[0].lfo1 = zencore.LfoBlock(
            waveform="STEP", rate=72, tempo_sync=True, tvf_depth=24,
            step_curves=(0, 8, 16, 24, 32, 24, 16, 8, 0, 8, 16, 24, 32, 24, 16, 8),
        )
        tone.partials[3].step_lfo_enabled = True
        tone.partials[3].lfo1 = zencore.LfoBlock(
            waveform="STEP", rate=48, tempo_sync=False, pitch_depth=-12,
            step_curves=(32, 28, 24, 20, 16, 12, 8, 4, 0, 4, 8, 12, 16, 20, 24, 28),
        )
        # Also test Booster + Noise + Sine + Saw in a second tone
        booster_tone = _four_partial_pcm_tone("Native Booster")
        booster_tone.mfx = zencore.MfxBlock(mfx_type=72, mfx_name="Tape Echo (RE-201)", mapped_in_phase1b=True, params=(48, 90, 56, 52, 4))
        wave_hdr = svz.WaveHeader(
            wave_id=5001, name="Hammer", sample_rate=44100, channels=1, bit_depth=16,
            frame_count=256, loop_start=0, loop_end=255, loop_mode=1, root_key=60,
        )
        raw = svz.pack_svz([
            ("ZCOR", zencore.pack_zcor(tone)),
            ("ZCOR", zencore.pack_zcor(booster_tone)),
            ("WAVE", svz.pack_wave_header(wave_hdr, _sine_pcm16(256, 440.0))),
        ])
        bank = zencore.parse_svz(raw, "native1c.svz")
        plugins = plugin_catalog.Plugins(versions={pcm.PLUGIN_ID: "0.15.0"})

        rep, (doc, states), sounds, assets = roland_convert.convert_bank(
            bank, os.path.join(self.tmp.name, "native1c.svz"), plugins,
        )
        self.assertEqual(len(sounds), 2)
        sdoc0, sstates0 = sounds[0]
        sdoc1, sstates1 = sounds[1]

        # Sampler state carries model=org.oscairn.sampler.roland-zencore and RFC 0052 asset ref
        state_text0 = sstates0["node-1"].state.decode("utf-8")
        self.assertIn(f" model={pcm.MODEL_ROLAND_ZENCORE}", state_text0)
        dep_ids0 = {d["id"] for d in sdoc0["dependencies"]["items"]}
        self.assertIn(pcm.MODEL_ROLAND_ZENCORE, dep_ids0)
        self.assertNotIn(pcm.MODEL_AWM2, dep_ids0)
        self.assertEqual(
            oscairn.model_package_for(pcm.MODEL_ITEM_TYPE, pcm.MODEL_ROLAND_ZENCORE),
            "org.oscairn.sampler.roland",
        )

        # Decode OSMP v1 blob for Tone 0 (VA Square/PWM, SuperSAW, PCM-Sync, VA Triangle)
        part0, els0, wids0 = _decode_osmp_from_state(sstates0["node-1"].state)
        self.assertEqual(part0["pair01_structure"], 2)  # Ring
        self.assertEqual(part0["pair23_structure"], 3)  # XMOD
        # Partial 1: Square/PWM + LPF2 (23) + LFO2 + StepLFO
        self.assertEqual(els0[0]["osc_type"], 2)
        self.assertEqual(els0[0]["osc_pw"], 32)
        self.assertEqual(els0[0]["fil_type"], 23)
        self.assertEqual(els0[0]["elfo2_wave"], 1)  # TRI
        self.assertEqual(els0[0]["elfo2_speed"], 20)
        self.assertEqual(els0[0]["elfo2_pitch_depth"], 8)
        self.assertEqual(els0[0]["estep_mode"], 1)
        self.assertEqual(els0[0]["estep_speed"], 72)
        self.assertEqual(els0[0]["estep_tempo_sync"], 1)
        self.assertEqual(els0[0]["estep_filter_depth"], 24)
        # Partial 2: SuperSAW + PKG (22)
        self.assertEqual(els0[1]["osc_type"], 5)
        self.assertEqual(els0[1]["osc_detune"], 64)
        self.assertEqual(els0[1]["osc_mix"], 96)
        self.assertEqual(els0[1]["fil_type"], 22)
        # Partial 3: PCM-Sync (osc_type=0 default, omitted) + LPF3 (24)
        self.assertNotIn("osc_type", els0[2])
        self.assertEqual(els0[2]["fil_type"], 24)
        # Partial 4: VA Triangle (3) + independent StepLFO
        self.assertEqual(els0[3]["osc_type"], 3)
        self.assertEqual(els0[3]["estep_mode"], 1)
        self.assertEqual(els0[3]["estep_speed"], 48)
        self.assertEqual(els0[3]["estep_pitch_depth"], -12)
        # All 3 native VA/SuperSAW partials share a single silent trigger waveform (+ 1 PCM placeholder = 2 total)
        self.assertEqual(len(wids0), 2)

        # Milestone 1C features cleared from zencore_blocked!
        blocked0 = set(rep.parts[0]["zencore_blocked"])
        for cleared in ("Structure:Sync", "Structure:Ring", "Structure:XMOD", "Osc:SuperSAW",
                        "Osc:PCM-Sync", "Osc:PWM", "TVF:PKG", "TVF:LPF2", "TVF:LPF3", "LFO2", "StepLFO"):
            self.assertNotIn(cleared, blocked0)

        # Decode Tone 1: native Booster (pair01_structure=4, pair01_depth=64 for 12 dB), VA Saw (1), Noise White (6), RE-201 model
        part1, els1, _ = _decode_osmp_from_state(sstates1["node-1"].state)
        self.assertEqual(part1["pair01_structure"], 4)  # Booster
        self.assertEqual(part1["pair01_depth"], 64)     # 12 dB -> round(12*127/24) = 64
        self.assertNotIn("eq_type", els1[0])            # no legacy EQ double-boost
        self.assertEqual(els1[2]["osc_type"], 1)        # VA Saw
        self.assertEqual(els1[3]["osc_type"], 6)        # White Noise
        dep_ids1 = {d["id"] for d in sdoc1["dependencies"]["items"]}
        self.assertIn("org.oscairn.delay.roland-re-201-space-echo", dep_ids1)
        self.assertIn(pcm.MODEL_ROLAND_ZENCORE, dep_ids1)

    def test_multi_zone_scene_emits_parts_buses_and_wires(self):
        bass = _four_partial_pcm_tone("Synth Bass")
        bass.mfx = zencore.MfxBlock(mfx_type=15, mfx_name="Overdrive", mapped_in_phase1b=True, params=(60, 64, 100))
        pad = _four_partial_pcm_tone("Warm Pad")
        pad.mfx = zencore.MfxBlock(mfx_type=42, mfx_name="Juno-106 Chorus", mapped_in_phase1b=True, params=(30, 80, 64))
        scene = zencore.ZenCoreScene(
            name="Live Split", tempo=128.0, chorus_type=43, reverb_type=80, ifx_types=(0, 0),
            zones=[
                zencore.SceneZone(part=1, enabled=True, mute=False, midi_channel=1,
                                  key_low=0, key_high=59, vel_low=1, vel_high=127, transpose=-12,
                                  level=100, pan=-16, chorus_send=24, reverb_send=32, tone_name="Synth Bass"),
                zencore.SceneZone(part=2, enabled=True, mute=True, midi_channel=2,
                                  key_low=60, key_high=127, vel_low=20, vel_high=127, transpose=0,
                                  level=115, pan=16, chorus_send=40, reverb_send=64, tone_name="Warm Pad"),
                zencore.SceneZone(part=3, enabled=False, tone_name="Disabled Zone"),
            ],
        )
        raw = svz.pack_svz([
            ("ZCOR", zencore.pack_zcor(bass)),
            ("ZCOR", zencore.pack_zcor(pad)),
            ("SCEN", zencore.pack_scen(scene)),
        ])
        bank = zencore.parse_svz(raw, "scene.svz")
        plugins = plugin_catalog.Plugins()

        rep, (doc, states), sounds, assets = roland_convert.convert_bank(
            bank, os.path.join(self.tmp.name, "scene.svz"), plugins,
        )
        self.assertEqual(doc["info"]["name"], "Live Split")
        self.assertAlmostEqual(doc["transport"]["tempo"], 128.0)
        # 2 Sounds (Bass + Pad)
        self.assertEqual(len(sounds), 2)
        # 2 active player Parts + 2 Scene Bus Parts (Chorus + Reverb) = 4 Parts
        self.assertEqual(len(doc["parts"]), 4)
        p1, p2, b_chorus, b_reverb = doc["parts"]
        self.assertEqual(p1["input"]["zones"][0]["keys"], [0, 59])
        self.assertEqual(p1["input"]["zones"][0]["transpose"], -12)
        self.assertEqual(p1["input"]["zones"][0]["channels"], 1)
        self.assertFalse(p1["mute"])
        self.assertEqual(p2["input"]["zones"][0]["keys"], [60, 127])
        self.assertEqual(p2["input"]["zones"][0]["channels"], 2)
        self.assertTrue(p2["mute"])
        self.assertEqual(b_chorus["input"]["kind"], "bus")
        self.assertEqual(b_reverb["input"]["kind"], "bus")
        # Both player parts send to Chorus & Reverb buses
        self.assertEqual(len(p1["sends"]), 2)
        self.assertEqual(len(p2["sends"]), 2)
        # Wires compiled cleanly
        self.assertTrue(any(w["send"] == b_chorus["id"] for w in doc["wires"]))
        self.assertTrue(any(w["send"] == b_reverb["id"] for w in doc["wires"]))
        # Roland models (Juno-106 + SDD-320) declared in Performance dependencies.items
        dep_ids = {d["id"] for d in doc["dependencies"]["items"]}
        self.assertIn("org.oscairn.chorus.roland-juno-106-chorus", dep_ids)
        self.assertIn("org.oscairn.chorus.roland-sdd-320", dep_ids)


class RolandCliArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch("perfconv.clapinfo.descriptors", declared),
                  mock.patch("perfconv.oscairn._platform", lambda: "macos-arm64")):
            p.start()
            self.addCleanup(p.stop)

    def _write_svz(self, name, chunks):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(svz.pack_svz(chunks))
        return path

    def test_cli_unlocked_and_locked_format4_olib_archive(self):
        tone = _four_partial_pcm_tone("Archive Piano")
        wave_hdr = svz.WaveHeader(
            wave_id=5001, name="PianoWave", sample_rate=44100, channels=1, bit_depth=16,
            frame_count=256, loop_start=0, loop_end=255, loop_mode=1, root_key=60,
        )
        svz_path = self._write_svz("piano.svz", [
            ("ZCOR", zencore.pack_zcor(tone)),
            ("WAVE", svz.pack_wave_header(wave_hdr, _sine_pcm16(256, 440.0))),
        ])

        # --unlocked with --plugin-dir and --release 2
        out_unlocked = os.path.join(self.tmp.name, "out_unlocked")
        def sampler_declared(build, timeout=20):
            return {pcm.PLUGIN_ID: {"version": "0.13.4", "contexts": True, "outputs": None}}

        with mock.patch("perfconv.clapinfo.descriptors", sampler_declared), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = cli.main([
                "convert", "--from", "roland-zenology",
                "--content", svz_path,
                "--plugin-dir", self.tmp.name,
                "--unlocked", "--release", "2",
                "--name", "Roland Test Pack",
                "--out", out_unlocked,
            ])
        self.assertEqual(rc, 0)
        olib_path = os.path.join(out_unlocked, "Roland Test Pack.olib")
        self.assertTrue(os.path.isfile(olib_path))

        with open(os.path.join(out_unlocked, "report.json"), encoding="utf-8") as f:
            rep = json.load(f)
        self.assertEqual(rep["source"], "roland-zenology")
        self.assertFalse(rep["install"]["asLibrary"])
        self.assertIn(pcm.PLUGIN_ID, rep["plugins"])
        self.assertIn(effects.CHORUS, rep["plugins"])

        manifest, _ = oscairn.read_archive(olib_path)
        self.assertEqual(manifest["version"], 4)
        self.assertEqual(manifest["parts"][0]["version"], "2")
        pkg_ids = {p["id"] for p in manifest["dependencies"]["packages"]}
        self.assertIn("org.oscairn.sample-types", pkg_ids)
        self.assertIn("org.oscairn.effects.roland", pkg_ids)
        self.assertNotIn("org.oscairn.sampler.yamaha", pkg_ids)

    def test_cli_published_fantom07_pin_newest_and_used_only_deps(self):
        # Build a signed test repository that publishes org.oscairn.sampler 0.13.4 for linux-arm64
        pub = _keys(b"s" * 32)

        def add_sampler(index, put, blobs):
            fm_pkg = next(p for p in index["packages"] if p["id"] == "org.oscairn.fm")
            sampler_pkg = json.loads(json.dumps(fm_pkg))
            sampler_pkg["id"] = pcm.PLUGIN_ID
            sampler_pkg["name"] = "Oscairn Sampler"
            sampler_pkg["publisher"] = {"name": "Test", "key": published.key_id(pub[3])}
            sampler_ver = sampler_pkg["versions"][0]
            sampler_ver["version"] = "0.13.4"
            sampler_pkg["versions"] = [sampler_ver]
            for b in sampler_ver.get("builds", []):
                b["id"] = pcm.PLUGIN_ID
                b["version"] = "0.13.4"
            for p in sampler_ver.get("plugins", []):
                p["id"] = pcm.PLUGIN_ID
                p["version"] = "0.13.4"
            if "pieces" in sampler_ver:
                sha = sampler_ver["pieces"]["sha256"]
                with open(os.path.join(blobs, sha[:2], sha), encoding="utf-8") as f:
                    pdoc = json.load(f)
                m_entry = next(x for x in pdoc["pieces"] if x["path"] == "library.json")
                with open(os.path.join(blobs, m_entry["sha256"][:2], m_entry["sha256"]), encoding="utf-8") as f:
                    mdoc = json.load(f)
                mdoc["id"] = pcm.PLUGIN_ID
                mdoc["version"] = "0.13.4"
                for p in mdoc.get("plugins", []):
                    p["id"] = pcm.PLUGIN_ID
                    p["version"] = "0.13.4"
                    for b in p.get("builds", []):
                        msg = b"oscairn-build-1\0" + b"".join(
                            x.encode() + b"\0" for x in ("clap", pcm.PLUGIN_ID, "0.13.4", b["platform"], b["sha256"])
                        )
                        b["signatures"] = [{"key": pub[3], "signature": _sign(pub, msg)}]
                mdoc["dependencies"] = {}
                m_bytes = json.dumps(mdoc).encode()
                m_ref = put(m_bytes)
                sig_bytes = json.dumps({
                    "key": pub[3],
                    "signature": _sign(pub, b"oscairn-archive-1\0" + m_bytes),
                }).encode()
                sig_ref = put(sig_bytes)
                for piece in pdoc["pieces"]:
                    if piece["path"] == "library.json":
                        piece.update(m_ref)
                    elif piece["path"] == "library.sig":
                        piece.update(sig_ref)
                sampler_ver["manifest"] = m_ref
                sampler_ver["pieces"] = put(json.dumps(pdoc).encode())
            index["packages"].append(sampler_pkg)

        repo_dir = remake(os.path.join(self.tmp.name, "repo"), edit=add_sampler)

        # Tone with NO Roland effect models -> dependencies.packages must NOT include org.oscairn.effects.roland
        tone = _bridged_va_and_1c_tone("Pure Sampler")
        svz_path = self._write_svz("va.svz", [("ZCOR", zencore.pack_zcor(tone))])
        out_pub = os.path.join(self.tmp.name, "out_pub")

        def sampler_declared(build, timeout=20):
            return {pcm.PLUGIN_ID: {"version": "0.13.4", "contexts": True, "outputs": None}}

        with mock.patch("perfconv.clapinfo.descriptors", sampler_declared), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = cli.main([
                "convert", "--from", "roland-fantom",
                "--content", svz_path,
                "--published", "--device", "fantom-07", "--pin-newest",
                "--repository", repo_dir, "--repository-key", ROOT[3],
                "--package-cache", os.path.join(self.tmp.name, "cache"),
                "--out", out_pub,
            ])
        self.assertEqual(rc, 0)
        olib_path = os.path.join(out_pub, "Converted Performances.olib")
        self.assertTrue(os.path.isfile(olib_path))

        with open(os.path.join(out_pub, "report.json"), encoding="utf-8") as f:
            rep = json.load(f)
        self.assertTrue(rep["install"]["asLibrary"])
        self.assertEqual(rep["devices"], ["fantom-07"])
        self.assertEqual(list(rep["plugins"].keys()), [pcm.PLUGIN_ID])

        manifest, _ = oscairn.read_archive(olib_path)
        pkg_ids = {p["id"] for p in manifest["dependencies"]["packages"]}
        self.assertIn(pcm.PLUGIN_ID, pkg_ids)
        self.assertIn("org.oscairn.sample-types", pkg_ids)
        self.assertNotIn("org.oscairn.effects.roland", pkg_ids)
        self.assertNotIn("org.oscairn.sampler.yamaha", pkg_ids)


if __name__ == "__main__":
    unittest.main()
