"""Roland D-50 `.syx` -> Oscairn LA (`org.oscairn.la`) & Format 4 `.olib` tests."""
import contextlib
import io
import json
import os
import tempfile
import unittest

from perfconv import cli, d50, oscairn


def encode_patch(name="Fantasia", upper_name="UpperTone", lower_name="LowerTone",
                 patch_overrides=None, upper_overrides=None, lower_overrides=None,
                 upper_p1_overrides=None, upper_p2_overrides=None,
                 lower_p1_overrides=None, lower_p2_overrides=None):
    """Build a 448-byte Roland D-50 patch block from defaults + optional `{param_name: value}` dicts."""
    buf = bytearray(d50.PATCH_BYTES)
    overrides = {
        "patch": patch_overrides or {},
        "upper": upper_overrides or {},
        "lower": lower_overrides or {},
        "upper_p1": upper_p1_overrides or {},
        "upper_p2": upper_p2_overrides or {},
        "lower_p1": lower_p1_overrides or {},
        "lower_p2": lower_p2_overrides or {},
    }
    for key, block_offset, _, specs in d50.SECTIONS:
        ov = overrides[key]
        for spec in specs:
            if spec.at is None:
                continue
            val = ov.get(spec.name, spec.default)
            buf[block_offset + spec.at] = int(round(val - spec.lo)) & 0x7F
    for i, ch in enumerate(upper_name[:10]):
        buf[128 + i] = d50.encode_char(ch)
    for i, ch in enumerate(lower_name[:10]):
        buf[320 + i] = d50.encode_char(ch)
    for i, ch in enumerate(name[:18]):
        buf[384 + i] = d50.encode_char(ch)
    return bytes(buf)


def wrap_dt1(address, payload, *, chunk_size=256, device=0, bad_checksum=False):
    """Wrap `payload` at 7-bit `address` into Roland D-50 DT1 SysEx messages."""
    out = bytearray()
    for offset in range(0, len(payload), chunk_size):
        chunk = payload[offset:offset + chunk_size]
        at = address + offset
        body = bytes([(at >> 14) & 0x7F, (at >> 7) & 0x7F, at & 0x7F]) + chunk
        ck = d50.checksum(body)
        if bad_checksum and offset == 0:
            ck = (ck ^ 1) & 0x7F
        out.extend([0xF0, 0x41, device & 0x7F, 0x14, 0x12])
        out.extend(body)
        out.extend([ck, 0xF7])
    return bytes(out)


class ParsingAndChecksum(unittest.TestCase):
    def test_param_tables_match_d50_spec(self):
        self.assertEqual(d50.PARAM_COUNT, 315)
        self.assertEqual(len(d50.PATCH_SPECS), 23)
        self.assertEqual(len(d50.TONE_SPECS), 38)
        self.assertEqual(len(d50.PARTIAL_SPECS), 54)
        ids = []
        for _, _, id_base, specs in d50.SECTIONS:
            for i, spec in enumerate(specs):
                self.assertLessEqual(spec.lo, spec.default)
                self.assertLessEqual(spec.default, spec.hi)
                ids.append(id_base + 1 + i)
        self.assertEqual(len(ids), len(set(ids)))

    def test_single_edit_buffer_patch_round_trip(self):
        raw = encode_patch(
            name="Glass Voices 2-8",
            upper_name="BellSynth",
            lower_name="WarmPad",
            patch_overrides={"Key Mode": 1, "Upper Key Shift": -12, "Reverb Type": 31, "Total Volume": 92},
            upper_overrides={"Structure": 3, "Partial Balance": 65},
            lower_overrides={"Structure": 6, "P-ENV L0": -50, "Partial Balance": 100},
            upper_p1_overrides={"WG PCM Wave": 100, "TVF Cutoff": 82},
            lower_p2_overrides={"TVA Velocity": -50, "TVA Aftertouch": 7},
        )
        syx = wrap_dt1(d50.TEMPORARY_ADDR, raw)
        patches = d50.parse_syx(syx)
        self.assertEqual(len(patches), 1)
        p = patches[0]
        self.assertEqual(p.number, 0)
        self.assertEqual(p.name, "Glass Voices 2-8")
        self.assertEqual(p.tones, ("BellSynth", "WarmPad"))
        self.assertEqual(len(p.params), d50.PARAM_COUNT)
        # Patch params (base 0): Key Mode=1, Upper Key Shift=5, Reverb Type=12, Total Volume=14
        self.assertEqual(p.params[1], 1.0)
        self.assertEqual(p.params[5], -12.0)
        self.assertEqual(p.params[12], 31.0)
        self.assertEqual(p.params[14], 92.0)
        # Plugin-own defaults: Level=21 (0.0), Polyphony=22 (32.0), 32 kHz Character=23 (0.0)
        self.assertEqual((p.params[21], p.params[22], p.params[23]), (0.0, 32.0, 0.0))
        # Upper tone (base 100): Structure=101, Partial Balance=138
        self.assertEqual((p.params[101], p.params[138]), (3.0, 65.0))
        # Lower tone (base 200): Structure=201, P-ENV L0=208, Partial Balance=238
        self.assertEqual((p.params[201], p.params[208], p.params[238]), (6.0, -50.0, 100.0))
        # Upper P1 (base 300): WG PCM Wave=308, TVF Cutoff=314
        self.assertEqual((p.params[308], p.params[314]), (100.0, 82.0))
        # Lower P2 (base 600): TVA Velocity=637, TVA Aftertouch=654
        self.assertEqual((p.params[637], p.params[654]), (-50.0, 7.0))

    def test_bulk_64_patch_bank_and_out_of_order_chunks(self):
        bank = bytearray()
        for i in range(64):
            bank.extend(encode_patch(
                name=f"Patch {i + 1:02d}",
                patch_overrides={"Total Volume": i},
                upper_overrides={"Structure": i % 7},
                lower_overrides={"Structure": (6 - i) % 7},
            ))
        # Append trailing user-reverb bytes (must be ignored) and prepend a non-D-50 identity reply.
        bank.extend(b"\x05" * (16 * 376))
        identity = bytes([0xF0, 0x7E, 0x00, 0x06, 0x01, 0xF7])
        syx = identity + wrap_dt1(d50.MEMORY_ADDR, bytes(bank), chunk_size=256)
        patches = d50.parse_syx(syx)
        self.assertEqual(len(patches), 64)
        for i, p in enumerate(patches):
            self.assertEqual(p.number, i + 1)
            self.assertEqual(p.name, f"Patch {i + 1:02d}")
            self.assertEqual(p.params[14], float(i))  # Total Volume
            self.assertEqual(p.params[101], float(i % 7))  # Upper Structure
            self.assertEqual(p.params[201], float((6 - i) % 7))  # Lower Structure

    def test_all_seven_la_structures_upper_and_lower(self):
        for s in range(7):
            raw = encode_patch(
                name=f"Struct {s + 1}",
                upper_overrides={"Structure": s},
                lower_overrides={"Structure": 6 - s},
            )
            p = d50.parse_syx(wrap_dt1(d50.TEMPORARY_ADDR, raw, chunk_size=64))[0]
            self.assertEqual(p.params[101], float(s))
            self.assertEqual(p.params[201], float(6 - s))
            state = d50.encode_state(p.params)
            ver, decoded, body = d50.decode_state(state)
            self.assertEqual(ver, d50.STATE_VERSION)
            self.assertEqual(body, b"")
            self.assertEqual(decoded[101], float(s))
            self.assertEqual(decoded[201], float(6 - s))

    def test_roland_7bit_checksum_validation_and_errors(self):
        raw = encode_patch(name="CheckTest")
        bad = wrap_dt1(d50.TEMPORARY_ADDR, raw, bad_checksum=True)
        with self.assertRaises(ValueError):
            d50.parse_syx(bad)
        # --no-checksum allows reading past a corrupted checksum
        patches = d50.parse_syx(bad, verify_checksum=False)
        self.assertEqual(len(patches), 1)
        self.assertEqual(patches[0].name, "CheckTest")

        # Partial dump (< 448 bytes), unterminated SysEx, empty, and junk are refused
        with self.assertRaises(ValueError):
            d50.parse_syx(wrap_dt1(d50.TEMPORARY_ADDR, bytes(64)))
        with self.assertRaises(ValueError):
            d50.parse_syx(bytes([0xF0, 0x41, 0x00, 0x14, 0x12]))
        with self.assertRaises(ValueError):
            d50.parse_syx(b"")
        with self.assertRaises(ValueError):
            d50.parse_syx(b"not sysex")

    def test_out_of_range_bytes_clamp_and_raw_dumps_parse(self):
        raw = bytearray(encode_patch(name="ClampTest"))
        raw[0x0E] = 127  # Upper P1 TVF Resonance (max 30.0)
        p = d50.parse_syx(bytes(raw))[0]
        self.assertEqual(p.params[315], 30.0)


class ArchiveAndCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_format4_olib_round_trip_and_pooled_oscs_state(self):
        bank = b"".join(
            encode_patch(
                name=f"PN-D50-00 {i + 1:02d}",
                upper_overrides={"Structure": i % 7},
                lower_overrides={"Structure": (i + 3) % 7},
                patch_overrides={"Key Mode": i % 9},
            )
            for i in range(64)
        )
        syx_path = os.path.join(self.tmp.name, "pn_d50_00.syx")
        out_path = os.path.join(self.tmp.name, "pn_d50_00.olib")
        with open(syx_path, "wb") as f:
            f.write(wrap_dt1(d50.MEMORY_ADDR, bank))

        res = d50.convert_syx(syx_path, out_path, name="D-50 PN-D50-00")
        self.assertEqual((res["patches"], res["sounds"], res["performances"]), (64, 64, 64))
        self.assertTrue(os.path.isfile(out_path))

        manifest, files = oscairn.read_archive(out_path)
        self.assertEqual((manifest["format"], manifest["version"]), ("oscairn.package", 4))
        self.assertEqual(manifest["name"], "D-50 PN-D50-00")
        lib_part = manifest["parts"][0]
        self.assertEqual(lib_part["kind"], "library")
        sounds = [it for it in lib_part["items"] if it["kind"] == "sound"]
        perfs = [it for it in lib_part["items"] if it["kind"] == "performance"]
        self.assertEqual((len(sounds), len(perfs)), (64, 64))

        # Inspect first sound and performance documents + pooled OSCS CLAP state
        s_path = sounds[0]["path"]
        p_path = perfs[0]["path"]
        s_doc = json.loads(files[s_path + "/sound.json"].decode("utf-8"))
        p_doc = json.loads(files[p_path + "/performance.json"].decode("utf-8"))
        self.assertEqual((s_doc["format"], s_doc["version"]), ("oscairn.sound", 9))
        self.assertEqual((p_doc["format"], p_doc["version"]), ("oscairn.performance", 14))
        self.assertEqual(s_doc["nodes"][0]["plugin"]["id"], d50.PLUGIN_ID)
        self.assertEqual(s_doc["nodes"][0]["plugin"]["version"], d50.PLUGIN_VERSION)
        self.assertEqual(p_doc["parts"][0]["from"]["sound"], s_doc["info"]["id"])

        # Pooled snapshot layout (org.oscairn.la does not implement sound-contexts)
        self.assertTrue(files[s_path + "/nodes/node-1/snapshot"].startswith(b"pool 1\n"))
        self.assertEqual(files[s_path + "/nodes/node-1/0/snapshot"], b"state 1\n")
        self.assertEqual(files[s_path + "/nodes/node-1/0/state/plugin.id"], d50.PLUGIN_ID.encode())
        state_bytes = files[s_path + "/nodes/node-1/0/state/state.clap"]
        ver, decoded, body = d50.decode_state(state_bytes)
        self.assertEqual((ver, len(decoded), body), (1, d50.PARAM_COUNT, b""))
        self.assertEqual(decoded[101], 0.0)  # Upper Structure 0
        self.assertEqual(decoded[201], 3.0)  # Lower Structure 3

    def test_cli_d50_subcommand_single_and_limit(self):
        bank = b"".join(encode_patch(name=f"LA Patch {i + 1:02d}", upper_overrides={"Structure": i % 7}) for i in range(64))
        syx_path = os.path.join(self.tmp.name, "bank.syx")
        out_path = os.path.join(self.tmp.name, "subset.olib")
        with open(syx_path, "wb") as f:
            f.write(wrap_dt1(d50.MEMORY_ADDR, bank))

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            rc = cli.main(["d50", syx_path, "-o", out_path, "--name", "Top 5", "--limit", "5"])
        self.assertEqual(rc, 0)
        self.assertIn("5 patches -> 5 sounds, 5 performances", stdout.getvalue())
        manifest, _ = oscairn.read_archive(out_path)
        self.assertEqual(manifest["version"], 4)
        self.assertEqual(len(manifest["parts"][0]["items"]), 10)  # 5 sounds + 5 performances

        # Single edit-buffer patch through CLI
        single_path = os.path.join(self.tmp.name, "fantasia.syx")
        single_out = os.path.join(self.tmp.name, "fantasia.olib")
        with open(single_path, "wb") as f:
            f.write(wrap_dt1(d50.TEMPORARY_ADDR, encode_patch(name="Fantasia", upper_overrides={"Structure": 4})))
        with contextlib.redirect_stdout(io.StringIO()):
            rc = cli.main(["d50", single_path, "-o", single_out])
        self.assertEqual(rc, 0)
        manifest, files = oscairn.read_archive(single_out)
        self.assertEqual(len(manifest["parts"][0]["items"]), 2)
        s_path = manifest["parts"][0]["items"][0]["path"]
        _, decoded, _ = d50.decode_state(files[s_path + "/nodes/node-1/0/state/state.clap"])
        self.assertEqual(decoded[101], 4.0)

    def test_cli_d50_input_errors_are_one_line(self):
        bad = os.path.join(self.tmp.name, "bad.syx")
        with open(bad, "wb") as f:
            f.write(b"not a dump")
        for path in (bad, os.path.join(self.tmp.name, "missing.syx"), self.tmp.name):
            with self.subTest(path=path), self.assertRaises(SystemExit) as e:
                cli.main(["d50", path, "-o", bad + ".olib"])
            self.assertTrue(str(e.exception.code).startswith(f"performance-converter: cannot convert {path}: "))  # text: stderr, exit code 1
            self.assertFalse(os.path.exists(bad + ".olib"))

    def test_ids_follow_the_content_not_the_file_name(self):
        def converted(folder, syx):
            os.makedirs(os.path.join(self.tmp.name, folder))
            path = os.path.join(self.tmp.name, folder, "bank.syx")
            with open(path, "wb") as f:
                f.write(syx)
            d50.convert_syx(path, path + ".olib")
            manifest, _ = oscairn.read_archive(path + ".olib")
            return {manifest["id"], *(i["id"] for i in manifest["parts"][0]["items"])}
        one, two = wrap_dt1(d50.TEMPORARY_ADDR, encode_patch(name="One")), wrap_dt1(d50.TEMPORARY_ADDR, encode_patch(name="Two"))
        first = converted("a", one)
        self.assertEqual(len(first), 3)
        self.assertFalse(first & converted("b", two))
        self.assertEqual(first, converted("c", one))

    def test_the_archive_names_the_plugin_package_it_needs(self):
        path = os.path.join(self.tmp.name, "one.syx")
        with open(path, "wb") as f:
            f.write(wrap_dt1(d50.TEMPORARY_ADDR, encode_patch(name="One")))
        for version in (None, "9.9.9"):
            d50.convert_syx(path, path + ".olib", plugin_version=version)
            manifest, _ = oscairn.read_archive(path + ".olib")
            self.assertEqual(manifest["dependencies"], {"packages": [{"id": "org.oscairn.la", "version": version or "0.1.8"}]})

    def test_an_incomplete_patch_is_skipped_with_a_warning(self):
        bank = encode_patch(name="Whole") + encode_patch(name="Cut")
        path = os.path.join(self.tmp.name, "cut.syx")
        with open(path, "wb") as f:
            f.write(wrap_dt1(d50.MEMORY_ADDR, bank[:-48], chunk_size=64))
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["d50", path, "-o", path + ".olib"]), 0)
        self.assertEqual(err.getvalue(), "warning: D-50 patch 1-2 is incomplete (400 of 448 bytes); skipped\n")
        self.assertEqual(len(oscairn.read_archive(path + ".olib")[0]["parts"][0]["items"]), 2)


if __name__ == "__main__":
    unittest.main()
