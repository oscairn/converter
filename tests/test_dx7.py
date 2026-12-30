"""DX7 / Dexed `.syx` (VMEM & VCED) -> Oscairn FM (`org.oscairn.fm`) & Format 4 `.olib` tests."""
import contextlib
import io
import json
import math
import os
import tempfile
import unittest

from perfconv import cli, dx7, fm2, oscairn, performance


def make_vced_payload(name="E.PIANO 1 ", algorithm=5, feedback=6, osc_key_sync=1,
                      lfo_speed=34, lfo_delay=0, lfo_pmd=0, lfo_amd=0, lfo_sync=0, lfo_wave=4, lfo_pms=3,
                      transpose=24, peg_rates=(99, 99, 99, 99), peg_levels=(50, 50, 50, 50), ops=None):
    """Build a 155-byte unpacked DX7 VCED payload. `ops`: optional dict {dx_op_1_to_6: dict_of_fields}."""
    buf = bytearray(dx7.VCED_PAYLOAD_SIZE)
    ops = ops or {}
    for i in range(6):
        dx_op = 6 - i  # SysEx order: OP6..OP1
        o = {
            "eg_r1": 96, "eg_r2": 25, "eg_r3": 25, "eg_r4": 67,
            "eg_l1": 99, "eg_l2": 75, "eg_l3": 0, "eg_l4": 0,
            "bp": 39, "ld": 0, "rd": 0, "lc": 0, "rc": 0,
            "rs": 3, "ams": 0, "kvs": 2,
            "level": 99 if dx_op == 1 else 70,
            "mode": 0, "coarse": 1, "fine": 0, "detune": 7,
            **ops.get(dx_op, {}),
        }
        b = i * 21
        buf[b + 0] = o["eg_r1"]
        buf[b + 1] = o["eg_r2"]
        buf[b + 2] = o["eg_r3"]
        buf[b + 3] = o["eg_r4"]
        buf[b + 4] = o["eg_l1"]
        buf[b + 5] = o["eg_l2"]
        buf[b + 6] = o["eg_l3"]
        buf[b + 7] = o["eg_l4"]
        buf[b + 8] = o["bp"]
        buf[b + 9] = o["ld"]
        buf[b + 10] = o["rd"]
        buf[b + 11] = o["lc"]
        buf[b + 12] = o["rc"]
        buf[b + 13] = o["rs"]
        buf[b + 14] = o["ams"]
        buf[b + 15] = o["kvs"]
        buf[b + 16] = o["level"]
        buf[b + 17] = o["mode"]
        buf[b + 18] = o["coarse"]
        buf[b + 19] = o["fine"]
        buf[b + 20] = o["detune"]
    buf[126:130] = bytes(peg_rates)
    buf[130:134] = bytes(peg_levels)
    buf[134] = algorithm - 1
    buf[135] = feedback
    buf[136] = osc_key_sync
    buf[137] = lfo_speed
    buf[138] = lfo_delay
    buf[139] = lfo_pmd
    buf[140] = lfo_amd
    buf[141] = lfo_sync
    buf[142] = lfo_wave
    buf[143] = lfo_pms
    buf[144] = transpose
    raw_name = name.encode("ascii")[:10].ljust(10, b" ")
    buf[145:155] = raw_name
    return bytes(buf)


def pack_vced_to_vmem_voice(vced):
    """Pack a 155-byte VCED payload into a 128-byte VMEM voice."""
    assert len(vced) == dx7.VCED_PAYLOAD_SIZE
    out = bytearray(dx7.VMEM_VOICE_SIZE)
    for i in range(6):
        sb = i * 21
        db = i * 17
        out[db:db + 11] = vced[sb:sb + 11]
        out[db + 11] = (vced[sb + 11] & 0x03) | ((vced[sb + 12] & 0x03) << 2)
        out[db + 12] = (vced[sb + 13] & 0x07) | ((vced[sb + 20] & 0x0F) << 3)
        out[db + 13] = (vced[sb + 14] & 0x03) | ((vced[sb + 15] & 0x07) << 2)
        out[db + 14] = vced[sb + 16] & 0x7F
        out[db + 15] = (vced[sb + 17] & 0x01) | ((vced[sb + 18] & 0x1F) << 1)
        out[db + 16] = vced[sb + 19] & 0x7F
    out[102:110] = vced[126:134]
    out[110] = vced[134] & 0x1F
    out[111] = (vced[135] & 0x07) | ((vced[136] & 0x01) << 3)
    out[112:116] = vced[137:141]
    out[116] = (vced[141] & 0x01) | ((vced[142] & 0x07) << 1) | ((vced[143] & 0x07) << 4)
    out[117] = vced[144] & 0x7F
    out[118:128] = vced[145:155]
    return bytes(out)


def wrap_vced_syx(payload, channel=0, bad_checksum=False):
    ck = dx7.checksum(payload)
    if bad_checksum:
        ck = (ck + 1) & 0x7F
    return bytes([0xF0, 0x43, channel & 0x0F, 0x00, 0x01, 0x1B]) + payload + bytes([ck, 0xF7])


def wrap_vmem_syx(vced_list, channel=0, bad_checksum=False):
    assert len(vced_list) == 32
    payload = b"".join(pack_vced_to_vmem_voice(v) for v in vced_list)
    ck = dx7.checksum(payload)
    if bad_checksum:
        ck = (ck + 1) & 0x7F
    return bytes([0xF0, 0x43, channel & 0x0F, 0x09, 0x20, 0x00]) + payload + bytes([ck, 0xF7])


class Parsing(unittest.TestCase):
    def test_vced_sysex_and_raw_round_trip(self):
        payload = make_vced_payload(
            name="BRASS 1   ", algorithm=22, feedback=7, osc_key_sync=0,
            lfo_speed=45, lfo_delay=12, lfo_pmd=18, lfo_amd=7, lfo_sync=1, lfo_wave=3, lfo_pms=5,
            transpose=36, peg_rates=(90, 80, 70, 60), peg_levels=(60, 55, 50, 40),
            ops={
                1: {"eg_r1": 99, "eg_r4": 50, "eg_l1": 99, "eg_l3": 85, "bp": 48, "ld": 10, "rd": 20,
                    "lc": 1, "rc": 2, "rs": 4, "ams": 3, "kvs": 6, "level": 95, "mode": 0, "coarse": 2, "fine": 15, "detune": 12},
                6: {"mode": 1, "coarse": 2, "fine": 50, "detune": 2, "level": 80, "ams": 1, "kvs": 0},
            },
        )
        syx = wrap_vced_syx(payload, channel=3)
        self.assertEqual(len(syx), 163)
        for data in (syx, payload):
            voices = dx7.parse_syx(data)
            self.assertEqual(len(voices), 1)
            v = voices[0]
            self.assertEqual(v.name, "BRASS 1")
            self.assertEqual((v.algorithm, v.feedback, v.osc_key_sync), (22, 7, 0))
            self.assertEqual((v.lfo_speed, v.lfo_delay, v.lfo_pmd, v.lfo_amd, v.lfo_sync, v.lfo_wave, v.lfo_pms),
                             (45, 12, 18, 7, 1, 3, 5))
            self.assertEqual(v.transpose, 36)
            self.assertEqual((v.peg_r1, v.peg_r2, v.peg_r3, v.peg_r4), (90, 80, 70, 60))
            self.assertEqual((v.peg_l1, v.peg_l2, v.peg_l3, v.peg_l4), (60, 55, 50, 40))
            op1, op6 = v.operators[0], v.operators[5]
            self.assertEqual((op1.eg_r1, op1.eg_r4, op1.eg_l1, op1.eg_l3), (99, 50, 99, 85))
            self.assertEqual((op1.kls_break_point, op1.kls_left_depth, op1.kls_right_depth, op1.kls_left_curve, op1.kls_right_curve),
                             (48, 10, 20, 1, 2))
            self.assertEqual((op1.rate_scaling, op1.amp_mod_sens, op1.key_vel_sens, op1.output_level), (4, 3, 6, 95))
            self.assertEqual((op1.osc_mode, op1.freq_coarse, op1.freq_fine, op1.detune), (0, 2, 15, 12))
            self.assertEqual((op6.osc_mode, op6.freq_coarse, op6.freq_fine, op6.detune, op6.output_level, op6.amp_mod_sens),
                             (1, 2, 50, 2, 80, 1))

    def test_vmem_32_voice_sysex_and_raw_round_trip(self):
        vceds = [make_vced_payload(name=f"VOICE {i + 1:02d}  ", algorithm=(i % 32) + 1, feedback=i % 8) for i in range(32)]
        syx = wrap_vmem_syx(vceds)
        self.assertEqual(len(syx), 4104)
        raw = syx[6:-2]
        self.assertEqual(len(raw), 4096)
        for data in (syx, raw):
            voices = dx7.parse_syx(data)
            self.assertEqual(len(voices), 32)
            self.assertEqual([v.name for v in voices], [f"VOICE {i + 1:02d}" for i in range(32)])
            self.assertEqual([v.algorithm for v in voices], list(range(1, 33)))
            self.assertEqual([v.feedback for v in voices], [i % 8 for i in range(32)])

    def test_concatenated_sysex_messages(self):
        a = wrap_vced_syx(make_vced_payload(name="FIRST     ", algorithm=1))
        b = wrap_vced_syx(make_vced_payload(name="SECOND    ", algorithm=32))
        voices = dx7.parse_syx(a + b)
        self.assertEqual([v.name for v in voices], ["FIRST", "SECOND"])
        self.assertEqual([v.algorithm for v in voices], [1, 32])

    def test_checksum_and_framing_errors(self):
        vced = make_vced_payload()
        bad_vced = wrap_vced_syx(vced, bad_checksum=True)
        with self.assertRaisesRegex(ValueError, "checksum"):
            dx7.parse_syx(bad_vced)
        # verify_checksum=False allows reading despite bad checksum
        self.assertEqual(len(dx7.parse_syx(bad_vced, verify_checksum=False)), 1)

        bad_vmem = wrap_vmem_syx([vced] * 32, bad_checksum=True)
        with self.assertRaisesRegex(ValueError, "checksum"):
            dx7.parse_syx(bad_vmem)

        with self.assertRaisesRegex(ValueError, "empty"):
            dx7.parse_syx(b"")
        with self.assertRaisesRegex(ValueError, "Yamaha"):
            dx7.parse_syx(bytes([0xF0, 0x41, 0x00, 0x00, 0x01, 0x1B]) + vced + bytes([0x00, 0xF7]))
        with self.assertRaisesRegex(ValueError, "format"):
            dx7.parse_syx(bytes([0xF0, 0x43, 0x00, 0x05, 0x01, 0x1B]) + vced + bytes([0x00, 0xF7]))
        with self.assertRaisesRegex(ValueError, "unterminated"):
            dx7.parse_syx(wrap_vced_syx(vced)[:-1])
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            dx7.parse_syx(b"not a sysex file")

    def test_hostile_malformed_and_truncated_sysex_rejected(self):
        vced = make_vced_payload()
        vced_syx = wrap_vced_syx(vced)
        vmem_syx = wrap_vmem_syx([vced] * 32)

        # Truncated VCED and VMEM dumps (with or without F7 terminator)
        for bad in (
            b"\xF0",
            b"\xF0\xF7",
            b"\xF0\x43\x00\x00\x01\x1B\x00\xF7",
            vced_syx[:100] + b"\xF7",
            vced_syx[:-2] + b"\xF7",
            vmem_syx[:2000] + b"\xF7",
            vmem_syx[:-2] + b"\xF7",
        ):
            with self.subTest(truncated_len=len(bad)), self.assertRaises(ValueError):
                dx7.parse_syx(bad)

        # Header byte-count mismatch against actual payload length
        bad_count = bytearray(vced_syx)
        bad_count[5] = 0x1A  # 154 instead of 155
        with self.assertRaisesRegex(ValueError, "size"):
            dx7.parse_syx(bytes(bad_count))

        # Non-7-bit byte-count or checksum bytes
        hi_count = bytearray(vced_syx)
        hi_count[4] |= 0x80
        with self.assertRaisesRegex(ValueError, "7-bit"):
            dx7.parse_syx(bytes(hi_count))

        hi_cksum = bytearray(vced_syx)
        hi_cksum[-2] |= 0x80
        with self.assertRaisesRegex(ValueError, "7-bit"):
            dx7.parse_syx(bytes(hi_cksum))

        # Nested 0xF0 inside a SysEx frame
        nested = bytearray(vced_syx)
        nested[10] = 0xF0
        with self.assertRaisesRegex(ValueError, "nested"):
            dx7.parse_syx(bytes(nested))

        # Unsupported Yamaha sub-status (>= 0x10)
        bad_sub = bytearray(vced_syx)
        bad_sub[2] = 0x10
        with self.assertRaisesRegex(ValueError, "sub-status"):
            dx7.parse_syx(bytes(bad_sub))

        # Trailing garbage after a valid SysEx frame
        with self.assertRaisesRegex(ValueError, "unexpected byte"):
            dx7.parse_syx(vced_syx + b"\x00")

        # Oversized buffer rejected before parsing
        with self.assertRaisesRegex(ValueError, "too large"):
            dx7.parse_syx(b"\xF0" + b"\x00" * dx7.MAX_SYX_SIZE)

    def test_hostile_out_of_range_bytes_and_names_are_clamped_and_sanitized(self):
        # Every byte 0xFF (bit 7 set, values above DX7 maxima) must clamp cleanly with no crash
        wild = bytes([0xFF] * dx7.VCED_PAYLOAD_SIZE)
        v = dx7.parse_vced(wild)
        self.assertEqual(v.name, "Init Voice")
        self.assertTrue(1 <= v.algorithm <= 32)
        self.assertTrue(0 <= v.lfo_wave <= 5)
        self.assertTrue(0 <= v.transpose <= 48)
        for op in v.operators:
            self.assertTrue(0 <= op.output_level <= 99)
            self.assertTrue(0 <= op.detune <= 14)
        params = dx7.to_fm_params(v)
        self.assertTrue(fm2.sound_text(params).startswith("fm-sound/1\n"))

        # Path-traversal / control characters in voice name
        evil = make_vced_payload(name="../evil\x00\x01 ")
        v_evil = dx7.parse_vced(evil)
        self.assertNotIn("\x00", v_evil.name)
        self.assertNotIn("\x01", v_evil.name)


class Mapping(unittest.TestCase):
    def test_all_32_algorithms_map_cleanly_and_silence_unused_ops(self):
        for alg in range(1, 33):
            fmx_alg, op_map = dx7.ALGORITHM_MAP[alg]
            self.assertTrue(1 <= fmx_alg <= 88, alg)
            self.assertEqual(len(op_map), 6, alg)
            self.assertEqual(len(set(op_map)), 6, alg)
            self.assertTrue(all(1 <= op <= 8 for op in op_map), alg)

            v = dx7.parse_vced(make_vced_payload(algorithm=alg, ops={k: {"level": 50 + k} for k in range(1, 7)}))
            params = dx7.to_fm_params(v)
            self.assertEqual(params["algorithm"], fmx_alg)
            for dx_op in range(1, 7):
                self.assertEqual(params[f"op{op_map[dx_op - 1]}.level"], 50 + dx_op)
            unused = set(range(1, 9)) - set(op_map)
            self.assertEqual(len(unused), 2)
            for u in unused:
                self.assertEqual(params[f"op{u}.level"], 0)
            text = fm2.sound_text(params)
            self.assertTrue(text.startswith("fm-sound/1\n"))
            if 8 in unused:
                self.assertIn("op8.level=0", text)  # engine default for op8.level is 85

    def test_ratio_and_fixed_frequency_mapping(self):
        # Ratio mode preserves coarse & fine
        v = dx7.parse_vced(make_vced_payload(algorithm=1, ops={
            1: {"mode": 0, "coarse": 0, "fine": 50, "detune": 0},
            2: {"mode": 0, "coarse": 14, "fine": 99, "detune": 14},
        }))
        params = dx7.to_fm_params(v)
        _, op_map = dx7.ALGORITHM_MAP[1]
        p1, p2 = f"op{op_map[0]}.", f"op{op_map[1]}."
        self.assertEqual((params[p1 + "mode"], params[p1 + "coarse"], params[p1 + "fine"], params[p1 + "detune"]), (0, 0, 50, -7))
        self.assertEqual((params[p2 + "mode"], params[p2 + "coarse"], params[p2 + "fine"], params[p2 + "detune"]), (0, 14, 99, 7))

        # Fixed mode maps 10^((coarse & 3) + fine/100) Hz -> 440.169 * 2^((c - 16) + f/128) Hz within 0.5%
        for coarse, fine in ((0, 0), (1, 0), (2, 0), (2, 64), (3, 0), (3, 99), (7, 50)):
            target_hz = 10.0 ** ((coarse & 3) + fine / 100.0)
            c, f = dx7.fixed_freq_to_fmx(coarse, fine)
            self.assertTrue(0 <= c <= 31 and 0 <= f <= 127)
            got_hz = 440.169 * (2.0 ** ((c - 16) + f / 128.0))
            rel_err = abs(got_hz - target_hz) / target_hz
            self.assertLess(rel_err, 0.005, f"coarse={coarse} fine={fine}: target={target_hz:.2f} got={got_hz:.2f}")

    def test_eg_peg_kls_lfo_and_transpose_mapping(self):
        v = dx7.parse_vced(make_vced_payload(
            algorithm=32, feedback=5, osc_key_sync=0,
            lfo_speed=62, lfo_delay=25, lfo_pmd=33, lfo_amd=44, lfo_sync=1, lfo_wave=2, lfo_pms=6,
            transpose=12, peg_rates=(99, 70, 40, 10), peg_levels=(75, 50, 25, 45),
            ops={
                1: {"eg_r1": 99, "eg_r2": 80, "eg_r3": 30, "eg_r4": 10,
                    "eg_l1": 99, "eg_l2": 85, "eg_l3": 60, "eg_l4": 5,
                    "bp": 39, "ld": 20, "rd": 35, "lc": 1, "rc": 3,
                    "rs": 5, "ams": 2, "kvs": 7, "level": 90},
                2: {"ams": 0},
                3: {"ams": 1},
                4: {"ams": 3},
            },
        ))
        params = dx7.to_fm_params(v)
        _, op_map = dx7.ALGORITHM_MAP[32]
        p1 = f"op{op_map[0]}."

        # Operator EG: rates inverted (99 - r), levels preserved
        self.assertEqual((params[p1 + "eg_time_attack"], params[p1 + "eg_time_decay1"],
                          params[p1 + "eg_time_decay2"], params[p1 + "eg_time_release"]), (0, 19, 69, 89))
        self.assertEqual((params[p1 + "eg_level_attack"], params[p1 + "eg_level_decay1"],
                          params[p1 + "eg_level_decay2"], params[p1 + "eg_level_release"]), (99, 85, 60, 5))
        self.assertEqual((params[p1 + "eg_time_hold"], params[p1 + "eg_time_key_follow"]), (0, 5))

        # KLS
        self.assertEqual((params[p1 + "scaling_break"], params[p1 + "scaling_low_depth"],
                          params[p1 + "scaling_high_depth"], params[p1 + "scaling_low_curve"],
                          params[p1 + "scaling_high_curve"]), (39, 20, 35, 1, 3))

        # Velocity, AMS, PMS, osc key sync
        self.assertEqual(params[p1 + "level_velocity"], 7)
        self.assertEqual(params[p1 + "key_on_reset"], 0)
        self.assertEqual(params[p1 + "lfo_pitch_offset"], 6)
        self.assertEqual([params[f"op{op_map[i]}.lfo_amp_offset"] for i in (1, 2, 0, 3)], [0, 2, 3, 7])

        # Pitch EG
        self.assertEqual(params["pitch_eg_depth"], 0)
        self.assertEqual((params["pitch_eg_level_initial"], params["pitch_eg_level_attack"],
                          params["pitch_eg_level_decay1"], params["pitch_eg_level_decay2"],
                          params["pitch_eg_level_release"]), (-5, 25, 0, -25, -5))
        self.assertEqual((params["pitch_eg_time_attack"], params["pitch_eg_time_decay1"],
                          params["pitch_eg_time_decay2"], params["pitch_eg_time_release"]), (0, 29, 59, 89))

        # Voice LFO & Part (PMD=33 -> lfo_pitch_depth=17, half of FM-X's 2x six-op depth)
        self.assertEqual((params["lfo_speed_range"], params["lfo_wave"], params["lfo_speed"],
                          params["lfo_delay"], params["lfo_key_on_reset"],
                          params["lfo_pitch_depth"], params["lfo_amp_depth"]), (0, 2, 62, 25, 1, 17, 44))
        self.assertEqual((params["note_shift"], params["portamento"], params["mono_poly"], params["feedback"]), (-12, 0, 1, 5))

    def test_lfo_pmd_halves_fmx_double_depth(self):
        # org.oscairn.fm voice LFO pitch swing is 2x DX7 (±2400c vs ±1200c at depth 99, PMS 7)
        self.assertEqual(dx7.lfo_pmd_to_fmx(0), 0)
        self.assertEqual(dx7.lfo_pmd_to_fmx(1), 1)   # nonzero stays nonzero
        self.assertEqual(dx7.lfo_pmd_to_fmx(50), 25)  # exact half (600c)
        self.assertEqual(dx7.lfo_pmd_to_fmx(99), 50)  # exact half (1200c: 50*165//64 == 128 == 256/2)
        prev = 0
        for pmd in range(100):
            mapped = dx7.lfo_pmd_to_fmx(pmd)
            self.assertGreaterEqual(mapped, prev)
            self.assertLessEqual(mapped, 50)
            prev = mapped
            dx7_units = 256 if pmd >= 99 else (pmd * 165) // 64
            fmx_units = 256 if mapped >= 99 else (mapped * 165) // 64
            # Within 15 cents at max PMS=7 across all 0..99
            dx7_cents = dx7_units * 256 * 1200.0 / 65536.0
            fmx_cents = fmx_units * 256 * 1200.0 / 32768.0
            self.assertLess(abs(fmx_cents - dx7_cents), 15.0, f"pmd={pmd}")

    def test_mono_mode_parameter_and_cli(self):
        v = dx7.parse_vced(make_vced_payload(algorithm=1))
        self.assertEqual(dx7.to_fm_params(v)["mono_poly"], 1)
        self.assertEqual(dx7.to_fm_params(v, mono=True)["mono_poly"], 0)
        self.assertIn("mono_poly=0", fm2.sound_text(dx7.to_fm_params(v, mono=True)))


class ArchiveAndCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_vmem_format4_olib_round_trip(self):
        vceds = [make_vced_payload(name=f"ROM1A {i + 1:02d}  ", algorithm=(i % 32) + 1) for i in range(32)]
        syx_path = os.path.join(self.tmp.name, "rom1a.syx")
        out_path = os.path.join(self.tmp.name, "rom1a.olib")
        with open(syx_path, "wb") as f:
            f.write(wrap_vmem_syx(vceds))

        res = dx7.convert_syx(syx_path, out_path, name="DX7 ROM1A")
        self.assertEqual((res["voices"], res["sounds"], res["performances"]), (32, 32, 32))
        self.assertTrue(os.path.isfile(out_path))

        manifest, files = oscairn.read_archive(out_path)
        self.assertEqual((manifest["format"], manifest["version"]), ("oscairn.package", 4))
        self.assertEqual(manifest["name"], "DX7 ROM1A")
        lib_part = manifest["parts"][0]
        self.assertEqual(lib_part["kind"], "library")
        sounds = [it for it in lib_part["items"] if it["kind"] == "sound"]
        perfs = [it for it in lib_part["items"] if it["kind"] == "performance"]
        self.assertEqual((len(sounds), len(perfs)), (32, 32))

        # Inspect first sound and performance documents + CLAP state
        s_path = sounds[0]["path"]
        p_path = perfs[0]["path"]
        s_doc = json.loads(files[s_path + "/sound.json"].decode("utf-8"))
        p_doc = json.loads(files[p_path + "/performance.json"].decode("utf-8"))
        self.assertEqual((s_doc["format"], s_doc["version"]), ("oscairn.sound", 9))
        self.assertEqual((p_doc["format"], p_doc["version"]), ("oscairn.performance", 14))
        self.assertEqual(s_doc["nodes"][0]["plugin"]["id"], fm2.PLUGIN_ID)
        self.assertEqual(s_doc["nodes"][0]["plugin"]["version"], performance.RELEASED[fm2.PLUGIN_ID])
        self.assertEqual(p_doc["parts"][0]["from"]["sound"], s_doc["info"]["id"])
        self.assertEqual(s_doc["dependencies"], {"items": [
            {"type": fm2.MODEL_ITEM_TYPE, "id": fm2.MODEL_FM_X, "sha256": fm2.MODEL_FM_X_SHA256},
        ]})

        state = files[s_path + "/nodes/node-1/state/state.clap"].decode("utf-8")
        self.assertTrue(state.startswith("fm-state 1\n"))
        self.assertIn(f"model {fm2.MODEL_FM_X}\n", state)
        self.assertIn("fm-sound/1\n", state)
        self.assertIn("algorithm=9", state)  # DX7 alg 1 -> FM-X routing 9
        self.assertEqual(files[s_path + "/nodes/node-1/state/plugin.id"].decode("utf-8"), fm2.PLUGIN_ID)

    def test_cli_dx7_subcommand_with_vced_and_limit(self):
        vceds = [make_vced_payload(name=f"PATCH {i + 1:02d}  ", algorithm=(i % 32) + 1) for i in range(32)]
        syx_path = os.path.join(self.tmp.name, "bank.syx")
        out_path = os.path.join(self.tmp.name, "subset.olib")
        with open(syx_path, "wb") as f:
            f.write(wrap_vmem_syx(vceds))

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            rc = cli.main(["dx7", syx_path, "-o", out_path, "--name", "Top 4", "--limit", "4"])
        self.assertEqual(rc, 0)
        self.assertIn("4 voices -> 4 sounds, 4 performances", stdout.getvalue())
        manifest, _ = oscairn.read_archive(out_path)
        self.assertEqual(manifest["version"], 4)
        self.assertEqual(len(manifest["parts"][0]["items"]), 8)  # 4 sounds + 4 performances

        # Single VCED file through CLI with --mono
        vced_path = os.path.join(self.tmp.name, "solo.syx")
        vced_out = os.path.join(self.tmp.name, "solo.olib")
        with open(vced_path, "wb") as f:
            f.write(wrap_vced_syx(make_vced_payload(name="SOLO LEAD ", algorithm=18)))
        with contextlib.redirect_stdout(io.StringIO()):
            rc = cli.main(["dx7", vced_path, "-o", vced_out, "--mono"])
        self.assertEqual(rc, 0)
        manifest, files = oscairn.read_archive(vced_out)
        self.assertEqual(len(manifest["parts"][0]["items"]), 2)
        s_path = manifest["parts"][0]["items"][0]["path"]
        state = files[s_path + "/nodes/node-1/state/state.clap"].decode("utf-8")
        self.assertIn("algorithm=26", state)  # DX7 alg 18 -> FM-X routing 26
        self.assertIn("mono_poly=0", state)

        # Non-positive --limit is rejected cleanly
        for bad_limit in ("0", "-2"):
            with self.assertRaises(SystemExit) as e:
                cli.main(["dx7", vced_path, "-o", vced_out, "--limit", bad_limit])
            self.assertIn("limit must be positive", str(e.exception.code))

    def test_cli_dx7_input_errors_are_one_line(self):
        bad = os.path.join(self.tmp.name, "bad.syx")
        with open(bad, "wb") as f:
            f.write(b"not a dump")
        for path in (bad, os.path.join(self.tmp.name, "missing.syx"), self.tmp.name):
            with self.subTest(path=path), self.assertRaises(SystemExit) as e:
                cli.main(["dx7", path, "-o", bad + ".olib"])
            self.assertTrue(str(e.exception.code).startswith(f"performance-converter: cannot convert {path}: "))  # text: stderr, exit code 1
            self.assertFalse(os.path.exists(bad + ".olib"))

    def test_ids_follow_the_content_not_the_file_name(self):
        def converted(folder, syx):
            os.makedirs(os.path.join(self.tmp.name, folder))
            path = os.path.join(self.tmp.name, folder, "bank.syx")
            with open(path, "wb") as f:
                f.write(syx)
            dx7.convert_syx(path, path + ".olib")
            manifest, _ = oscairn.read_archive(path + ".olib")
            return {manifest["id"], *(i["id"] for i in manifest["parts"][0]["items"])}
        one, two = wrap_vced_syx(make_vced_payload(name="ONE       ")), wrap_vced_syx(make_vced_payload(name="TWO       "))
        first = converted("a", one)
        self.assertEqual(len(first), 3)
        self.assertFalse(first & converted("b", two))
        self.assertEqual(first, converted("c", one))

    def test_the_archive_names_the_plugin_package_it_needs(self):
        path = os.path.join(self.tmp.name, "one.syx")
        with open(path, "wb") as f:
            f.write(wrap_vced_syx(make_vced_payload(name="ONE       ")))
        for version in (None, "9.9.9"):
            dx7.convert_syx(path, path + ".olib", plugin_version=version)
            manifest, _ = oscairn.read_archive(path + ".olib")
            self.assertEqual(manifest["dependencies"], {"packages": [
                {"id": "org.oscairn.fm", "version": version or performance.RELEASED[fm2.PLUGIN_ID]},
                {"id": "org.oscairn.fm.yamaha", "version": oscairn.MODEL_PACKAGES["org.oscairn.fm.yamaha"]},
            ]})
        # Before FM 0.6.13, no model item is referenced, so org.oscairn.fm.yamaha is omitted.
        dx7.convert_syx(path, path + ".olib", plugin_version="0.6.12")
        manifest, _ = oscairn.read_archive(path + ".olib")
        self.assertEqual(manifest["dependencies"], {"packages": [{"id": "org.oscairn.fm", "version": "0.6.12"}]})


if __name__ == "__main__":
    unittest.main()
