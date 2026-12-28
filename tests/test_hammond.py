"""Tests for Hammond XK-4 / XK-7 / SK personal voicing importer (--from hammond-firmware).

All test inputs are 100% synthetic firmware-shaped binary images generated in memory.
Zero vendor firmware, samples, or proprietary data exist in this repository.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import struct
import tempfile
import unittest
from unittest import mock
import zipfile
import zlib

from perfconv import cli, oscairn, plugins as plugin_catalog
from perfconv.sources.clonewheel import convert as cw_convert, models as cw_models
from perfconv.sources.hammond import convert as hm_convert, parser as hm_parser, registry


def _plugins():
    return plugin_catalog.Plugins(versions={hm_convert.ORGAN_PLUGIN_ID: "0.3.0"})


# ---------------------------------------------------------------------------
# Synthetic firmware-shaped container generator (100% synthetic, zero vendor data)
# ---------------------------------------------------------------------------

def _pack_hsfw(
    sections: list[tuple[bytes, int, bytes]],
    *,
    model_code: str = "XK4",
    endian: str = "<",
    corrupt_crc: bool = False,
) -> bytes:
    """Build a synthetic ``HSFW`` v1 binary firmware image from ``(tag, encoding, payload)`` tuples."""
    endian_flag = 1 if endian == ">" else 0
    header_size = 24
    dir_size = len(sections) * 16
    cursor = header_size + dir_size

    dir_bytes = bytearray()
    payload_bytes = bytearray()
    for tag, encoding, payload in sections:
        dir_bytes += tag[:4].ljust(4, b"\x00")
        dir_bytes += struct.pack(f"{endian}IIHH", cursor, len(payload), encoding, 0)
        payload_bytes += payload
        cursor += len(payload)

    crc = zlib.crc32(payload_bytes) & 0xFFFFFFFF
    if corrupt_crc:
        crc ^= 0x12345678

    code_bytes = model_code.encode("ascii")[:8].ljust(8, b"\x00")
    header = (
        registry.HSFW_MAGIC
        + struct.pack("<HH", registry.HSFW_VERSION, endian_flag)
        + code_bytes
        + struct.pack(f"{endian}HHI", len(sections), 0, crc)
    )
    return header + bytes(dir_bytes) + bytes(payload_bytes)


def _synthetic_sections(
    *,
    endian: str = "<",
    pcm_click: bool = False,
    cdb_wheels: bool = False,
    include_presets: bool = True,
    include_unknown_tag: bool = False,
) -> list[tuple[bytes, int, bytes]]:
    sections: list[tuple[bytes, int, bytes]] = []

    # 91-wheel levels
    if cdb_wheels:
        # 0.00 dB on wheels 1..12, -2.50 dB on wheels 13..91
        vals = [0] * 12 + [-250] * (91 - 12)
        sections.append((b"WHLV", 1, struct.pack(f"{endian}91h", *vals)))
    else:
        vals = [4096 if i < 60 else int(4096 * (1.0 - 0.25 * (i - 59) / 31.0)) for i in range(91)]
        sections.append((b"WHLV", 0, struct.pack(f"{endian}91H", *vals)))

    # 91-wheel leakage (Q15)
    leak = [int(0.009 * 32768) if i % 2 == 0 else int(0.014 * 32768) for i in range(91)]
    sections.append((b"LEAK", 0, struct.pack(f"{endian}91H", *leak)))

    # 61-key taper (centi-dB: -6 dB low .. +5 dB high)
    taper_cdb = [int(round(-600 + (1100.0 * k / 60.0))) for k in range(61)]
    sections.append((b"TAPR", 0, struct.pack(f"{endian}61h", *taper_cdb)))

    # Custom single-cycle waveforms for wheels 1 and 2 (32 samples each)
    wave_buf = bytearray(struct.pack(f"{endian}H", 2))
    for w, h2 in ((1, 0.25), (2, 0.15)):
        cyc = [
            int(round(28000 * (math.sin(2.0 * math.pi * i / 32) + h2 * math.sin(4.0 * math.pi * i / 32)) / (1.0 + h2)))
            for i in range(32)
        ]
        wave_buf += struct.pack(f"{endian}BH32h", w, 32, *cyc)
    sections.append((b"WAVE", 0, bytes(wave_buf)))

    # Key click: either parametric or synthetic 16-bit PCM impulse
    if pcm_click:
        sr = 48000
        n = 96  # 2 ms synthetic damped-sine burst
        pcm = [
            int(round(24000 * math.exp(-i / 22.0) * math.sin(2.0 * math.pi * 2100.0 * i / sr)))
            for i in range(n)
        ]
        sections.append((b"CLCK", 1, struct.pack(f"{endian}II{n}h", sr, n, *pcm)))
    else:
        sections.append((b"CLCK", 0, struct.pack(f"{endian}6f", 1.15, 0.92, 0.95, 2250.0, 1.45, 0.16)))

    # 9-step drawbar law (Q15)
    law = [0, 2900, 4600, 6900, 10200, 14800, 20500, 26800, 32767]
    sections.append((b"DBLW", 0, struct.pack(f"{endian}9H", *law)))

    # 2 transistor-organ combo models (Vox & Farfisa)
    combo_buf = bytearray()
    combo_buf += struct.pack(f"{endian}4f4fB3x3f", 0.45, 1.0, 0.65, 0.40, 0.50, 0.24, 0.34, 0.20, 1, 2850.0, 0.90, 0.28)
    combo_buf += struct.pack(f"{endian}4f4fB3x3f", 0.78, 1.0, 0.90, 0.80, 0.44, 0.31, 0.27, 0.24, 3, 1700.0, 1.20, 0.25)
    sections.append((b"CMBO", 0, bytes(combo_buf)))

    # Generator metadata
    sections.append((b"META", 0, struct.pack(f"{endian}ffffBBBB", 0.012, -3.2, -8.5, -1.5, 1, 1, 1, 0)))

    # Amp & Rotary
    sections.append((
        b"AMPR",
        0,
        struct.pack(
            f"{endian}5fB3x7f",
            0.34, 0.44, 0.26, 340.0, 5600.0,
            1, 810.0, 0.82, 6.85, 0.70, 5.90, 1.05, 0.98,
        ),
    ))

    # Optional presets
    if include_presets:
        pbuf = bytearray(struct.pack(f"{endian}H", 2))
        # Preset 1: Tonewheel Jazz 888 (perc on, 3rd, fast, normal, C3, rotary slow)
        pbuf += b"Synth XK4 Jazz".ljust(24, b"\x00")
        pbuf += bytes([8, 8, 8, 0, 0, 0, 0, 0, 0])
        pbuf += struct.pack(f"{endian}8B", 0x01 | 0x02 | 0x08, 6, 5, 0, 0, 0x01, 76, 204)
        pbuf += b"\x00" * 7
        # Preset 2: Transistor Farfisa (generator=1, combo=1, rotary off)
        pbuf += b"Synth Combo Farfisa".ljust(24, b"\x00")
        pbuf += bytes([8, 6, 8, 4, 2, 0, 0, 0, 0])
        pbuf += struct.pack(f"{endian}8B", 0x00, 1, 2, 1, 1, 0x00, 32, 192)
        pbuf += b"\x00" * 7
        sections.append((b"PRST", 0, bytes(pbuf)))

    if include_unknown_tag:
        sections.append((b"XTRA", 0, b"synthetic-non-organ-data"))

    return sections


class VerificationRegistryTest(unittest.TestCase):
    def test_unrecognized_firmware_is_refused_by_default_with_helpful_message(self):
        fw = _pack_hsfw(_synthetic_sections(), model_code="XK4")
        digest = hashlib.sha256(fw).hexdigest()
        with self.assertRaises(registry.UnverifiedFirmwareError) as ctx:
            hm_parser.parse_firmware(fw, "/virtual/xk4_update.bin")
        msg = str(ctx.exception)
        self.assertIn(digest, msg)
        self.assertIn("refused by default", msg)
        self.assertIn("--allow-unverified", msg)
        self.assertIn("Hammond XK-4", msg)

    def test_verified_sha256_passes_without_allow_unverified(self):
        fw = _pack_hsfw(_synthetic_sections(), model_code="XK7")
        digest = hashlib.sha256(fw).hexdigest()
        extracted = hm_parser.parse_firmware(
            fw,
            "/virtual/xk7_update.bin",
            allow_unverified=False,
            extra_hashes={digest: ("xk7", "1.02-test")},
        )
        self.assertTrue(extracted.verification.verified)
        self.assertEqual(extracted.verification.status, "verified")
        self.assertEqual(extracted.verification.descriptor.id, "xk7")
        self.assertEqual(extracted.verification.matched_version, "1.02-test")
        self.assertEqual(extracted.verification.sha256, digest)

    def test_corrupt_crc_and_truncated_container_are_rejected(self):
        bad_crc = _pack_hsfw(_synthetic_sections(), corrupt_crc=True)
        with self.assertRaises(ValueError) as ctx:
            hm_parser.parse_firmware(bad_crc, "/virtual/bad.bin", allow_unverified=True)
        self.assertIn("CRC32 mismatch", str(ctx.exception))

        with self.assertRaises(ValueError):
            hm_parser.parse_firmware(b"HSFW\x01\x00\x00\x00", "/virtual/short.bin", allow_unverified=True)


class ParserAndConversionTest(unittest.TestCase):
    def test_full_synthetic_firmware_extraction_and_voicing_validation(self):
        fw = _pack_hsfw(_synthetic_sections(include_unknown_tag=True), model_code="XK4")
        rep, (pdoc, pstates), sounds, assets = hm_convert.convert_hammond_firmware(
            fw,
            "/virtual/xk4_synth.bin",
            _plugins(),
            allow_unverified=True,
        )
        self.assertIsNone(rep.error)
        self.assertEqual(len(sounds), 2)
        self.assertEqual([s[0]["info"]["name"] for s in sounds], ["Synth XK4 Jazz", "Synth Combo Farfisa"])

        v_rel = next(k for k in assets if k.endswith("/voicing.json"))
        vdoc = json.loads(assets[v_rel].decode("utf-8"))
        cw_models.validate_voicing_doc(vdoc)

        # Personal-use-only provenance & markings
        self.assertIn("Personal use only", vdoc["info"]["description"])
        self.assertIn("Personal-Use", vdoc["info"]["tags"])
        self.assertTrue(vdoc["info"]["origin"]["personalUseOnly"])
        self.assertFalse(vdoc["info"]["origin"]["redistributable"])
        self.assertEqual(vdoc["info"]["origin"]["firmwareSha256"], hashlib.sha256(fw).hexdigest())

        # Extracted tables
        self.assertEqual(len(vdoc["wheel_level"]), 91)
        self.assertEqual(len(vdoc["leakage"]), 91)
        self.assertEqual(len(vdoc["key_taper"]), 61)
        self.assertEqual(len(vdoc["wave"]), 2)
        self.assertEqual(len(vdoc["drawbar_law"]), 9)
        self.assertEqual(len(vdoc["combo"]), 2)
        self.assertEqual(vdoc["out_of_range"], "fold")
        self.assertAlmostEqual(vdoc["compartment_crosstalk"], 0.012, places=5)
        self.assertAlmostEqual(vdoc["key_click_model"]["transformer_hz"], 2250.0, places=1)
        self.assertAlmostEqual(vdoc["amp"]["drive"], 0.34, places=3)
        self.assertAlmostEqual(vdoc["rotary"]["crossover_hz"], 810.0, places=1)

        # ORG1 v10 state round-trip for both presets
        ver, vals0, mid0, msha0 = cw_convert.decode_organ_state_v10(sounds[0][1]["node-1"].state)
        self.assertEqual(ver, 10)
        self.assertEqual(vals0[0:9], [8, 8, 8, 0, 0, 0, 0, 0, 0])
        self.assertEqual(vals0[cw_convert.PARAM_PERC_ENABLE], 1)
        self.assertEqual(vals0[cw_convert.PARAM_PERC_HARMONIC], 1)  # 3rd
        self.assertEqual(vals0[cw_convert.PARAM_VIBRATO], 6)  # C3
        self.assertEqual(vals0[cw_convert.PARAM_GENERATOR], 0)  # tonewheel
        self.assertEqual(mid0, vdoc["info"]["id"])
        self.assertEqual(msha0, hashlib.sha256(assets[v_rel]).hexdigest())

        _, vals1, _, _ = cw_convert.decode_organ_state_v10(sounds[1][1]["node-1"].state)
        self.assertEqual(vals1[cw_convert.PARAM_GENERATOR], 1)  # transistor
        self.assertEqual(vals1[cw_convert.PARAM_COMBO_VOICING], 1)  # Farfisa
        self.assertEqual(vals1[cw_convert.PARAM_ROTARY_BYPASS], 0)

        # Unknown section warning reported non-silently
        approx_notes = [e.get("note", "") for e in rep.parts[0]["items"] if e.get("status") == "approximated"]
        self.assertTrue(any("XTRA" in note for note in approx_notes))

    def test_big_endian_pcm_key_click_and_zip_wrapped_firmware(self):
        fw = _pack_hsfw(
            _synthetic_sections(endian=">", pcm_click=True, cdb_wheels=True, include_presets=False),
            model_code="SKPRO",
            endian=">",
        )
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("__MACOSX/._skpro.bin", b"junk")
            zf.writestr("SK_PRO_UPDATE/skpro_v1.bin", fw)
        zip_bytes = zbuf.getvalue()

        rep, (pdoc, _), sounds, assets = hm_convert.convert_hammond_firmware(
            zip_bytes,
            "/virtual/sk_pro_update.zip",
            _plugins(),
            allow_unverified=True,
        )
        self.assertIsNone(rep.error)
        # Default presets synthesized when firmware has no PRST section (2 tonewheel + 1 transistor combo)
        self.assertEqual(len(sounds), 3)
        v_rel = next(k for k in assets if k.endswith("/voicing.json"))
        vdoc = json.loads(assets[v_rel].decode("utf-8"))
        cw_models.validate_voicing_doc(vdoc)
        self.assertIn("Hammond SK PRO", vdoc["info"]["name"])
        self.assertAlmostEqual(vdoc["wheel_level"][0], 1.0, places=4)
        self.assertAlmostEqual(vdoc["wheel_level"][20], 10.0 ** (-2.5 / 20.0), places=4)
        # PCM click analyzer produced valid resonance frequency in range
        self.assertGreaterEqual(vdoc["key_click_model"]["transformer_hz"], 800.0)
        self.assertLessEqual(vdoc["key_click_model"]["transformer_hz"], 4000.0)

    def test_fixed_offset_descriptor_layout(self):
        # Verify extensible raw fixed-offset descriptor support without HSFW header.
        wheel_bytes = struct.pack("<91H", *([4096] * 91))
        leak_bytes = struct.pack("<91H", *([328] * 91))
        raw_image = b"\x00" * 64 + wheel_bytes + leak_bytes
        raw_desc = registry.FirmwareDescriptor(
            id="raw-test",
            model="Hammond XK-4",
            family="XK-4",
            version="1.0-raw",
            model_code="XK4",
            color="#b7791f",
            tags=("Hammond", "XK-4", "Personal-Use"),
            description="Synthetic raw-offset test descriptor.",
            sections=(
                registry.SectionLayout("wheel_levels", b"WHLV", "u16_lin_q12", offset=64, size=len(wheel_bytes), required=True),
                registry.SectionLayout("leakage", b"LEAK", "u16_lin_q15", offset=64 + len(wheel_bytes), size=len(leak_bytes)),
            ),
            base_voicing=registry.DESCRIPTORS["xk4"].base_voicing,
        )
        with mock.patch.dict(registry.DESCRIPTORS, {"raw-test": raw_desc}):
            extracted = hm_parser.parse_firmware(raw_image, "/virtual/raw.rom", allow_unverified=True, profile="raw-test")
        self.assertEqual(len(extracted.voicing_overrides["wheel_level"]), 91)
        self.assertEqual(len(extracted.voicing_overrides["leakage"]), 91)


class CliEndToEndTest(unittest.TestCase):
    def test_cli_refuses_unverified_firmware_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            fw_path = os.path.join(tmp, "xk4_synth.bin")
            with open(fw_path, "wb") as fh:
                fh.write(_pack_hsfw(_synthetic_sections(), model_code="XK4"))
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as exc:
                cli.main([
                    "convert", "--from", "hammond-firmware", "--content", fw_path,
                    "--plugin-dir", tmp, "--out", os.path.join(tmp, "out"),
                ])
            self.assertNotEqual(exc.exception.code, 0)
            combined = err.getvalue() + str(exc.exception.code)
            self.assertIn("unrecognized Hammond firmware", combined)
            self.assertIn("--allow-unverified", combined)

    def test_cli_builds_personal_format4_olib_with_ovoicing_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            fw_path = os.path.join(tmp, "xk7_synth.bin")
            out_dir = os.path.join(tmp, "out")
            fw_bytes = _pack_hsfw(_synthetic_sections(), model_code="XK7")
            with open(fw_path, "wb") as fh:
                fh.write(fw_bytes)

            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = cli.main([
                    "convert",
                    "--from", "hammond-firmware",
                    "--content", fw_path,
                    "--allow-unverified",
                    "--profile", "xk7",
                    "--voicing-name", "My Personal XK-7",
                    "--drive", "0.40",
                    "--rotary", "on",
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
            cw_models.validate_voicing_doc(vdoc)
            self.assertEqual(vdoc["info"]["name"], "My Personal XK-7")
            self.assertAlmostEqual(vdoc["amp"]["drive"], 0.40, places=4)
            self.assertTrue(vdoc["info"]["origin"]["personalUseOnly"])
            vsha = hashlib.sha256(files[voicing_entry]).hexdigest()

            state_entry = next(name for name in files if name.endswith("/state/state.clap") and "Performances/" in name)
            ver, vals, mid, msha = cw_convert.decode_organ_state_v10(files[state_entry])
            self.assertEqual(ver, 10)
            self.assertEqual(mid, vdoc["info"]["id"])
            self.assertEqual(msha, vsha)
            self.assertAlmostEqual(vals[cw_convert.PARAM_OVERDRIVE], 0.40, places=4)

            with open(os.path.join(out_dir, "report.json"), encoding="utf-8") as fh:
                rep = json.load(fh)
            self.assertEqual(rep["source"], "hammond-firmware")
            self.assertEqual(rep["reference"][0]["sha256"], hashlib.sha256(fw_bytes).hexdigest())
            self.assertTrue(rep["reference"][0]["personalUseOnly"])
            self.assertFalse(rep["reference"][0]["verified"])
            self.assertTrue(any("--allow-unverified" in w for w in rep["warnings"]))

    def test_cli_alias_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            fw_path = os.path.join(tmp, "skx_synth.upd")
            with open(fw_path, "wb") as fh:
                fh.write(_pack_hsfw(_synthetic_sections(), model_code="SKXPRO"))
            out_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(io.StringIO()):
                rc = cli.main([
                    "convert",
                    "--from", "hammond",
                    "--content", fw_path,
                    "--allow-unverified",
                    "--plugin-dir", tmp,
                    "--dry-run",
                ])
            self.assertEqual(rc, 0)
            self.assertIn("Performances: 1", out_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
