"""Tests for Korg Multisample (.kmp + .ksf) -> Oscairn Sampler / Piano / EP."""
import contextlib
import hashlib
import io
import json
import math
import os
import struct
import tempfile
import unittest
import wave

from perfconv import cli, oscairn, pcm, plugins as plugin_catalog
from perfconv.sources.grandorgue import convert as go_convert
from perfconv.sources.korg import convert as korg_convert, kmp as korg_kmp


def _plugins():
    return plugin_catalog.Plugins(versions={
        pcm.PLUGIN_ID: "0.15.1",
        plugin_catalog.PIANO_PLUGIN_ID: "0.4.0",
        plugin_catalog.EP_PLUGIN_ID: "0.4.0",
    })


def _chunk(fourcc: bytes, body: bytes) -> bytes:
    return fourcc + struct.pack(">I", len(body)) + body


def _build_synthetic_ksf(
    *,
    name: str = "PIANO_C3",
    extended_name: str = "",
    sample_rate: int = 48000,
    channels: int = 1,
    bit_depth: int = 16,
    num_samples: int = 512,
    start: int = 0,
    second_start: int = 32,
    loop_start: int = 64,
    loop_end: int = 447,
    loop_tune: int = 0,
    attributes: int = 0,
    default_bank: int = 0,
) -> bytes:
    name16 = name.encode("ascii")[:16].ljust(16, b" ")
    start_b = bytes([(start >> 16) & 0xFF, (start >> 8) & 0xFF, start & 0xFF])
    smp1 = name16 + bytes([default_bank]) + start_b + struct.pack(">III", second_start, loop_start, loop_end)

    if bit_depth == 16:
        vals = [
            int(round(20000.0 * math.sin(2.0 * math.pi * (i // channels) / 32.0)))
            for i in range(num_samples * channels)
        ]
        raw_pcm = struct.pack(f">{len(vals)}h", *vals)
    elif bit_depth == 8:
        vals = [
            int(round(100.0 * math.sin(2.0 * math.pi * (i // channels) / 32.0)))
            for i in range(num_samples * channels)
        ]
        raw_pcm = struct.pack(f"{len(vals)}b", *vals)
    else:
        raw_pcm = b""

    smd1 = (
        struct.pack(">IBbBBI", sample_rate, attributes, loop_tune, channels, bit_depth, num_samples)
        + raw_pcm
    )
    out = _chunk(b"SMP1", smp1) + _chunk(b"SMD1", smd1)
    if extended_name:
        out += _chunk(b"SMN1", extended_name.encode("ascii")[:24].ljust(24, b"\x00"))
    return out


def _build_synthetic_kmp(
    *,
    header_fourcc: bytes = b"MLT1",
    table_fourcc: bytes = b"KMP1",
    name: str = "KRONOS GRAND",
    extended_name: str = "",
    extended_fourcc: bytes = b"MNM1",
    attributes: int = 0,
    entries: list[dict] | None = None,
    extended_record: bool = False,
) -> bytes:
    if entries is None:
        entries = [
            {"orig_key": 48, "top_key": 59, "tune": -4, "level": 0, "filter": 0, "attack": 0, "decay": 0, "transpose": 0, "file": "MS000000.KSF"},
            {"orig_key": 72, "top_key": 127, "tune": 3, "level": -4, "filter": 0, "attack": 0, "decay": 0, "transpose": 0, "file": "MS000001.KSF"},
        ]

    name16 = name.encode("ascii")[:16].ljust(16, b" ")
    hdr = name16 + bytes([len(entries), attributes])

    recs = bytearray()
    for e in entries:
        orig_byte = (e["orig_key"] & 0x7F) | (0x80 if e.get("flag") else 0)
        fname12 = e["file"].encode("ascii")[:12].ljust(12, b"\x00")
        if extended_record:
            recs += struct.pack(
                "BBbbbbbb",
                orig_byte,
                e["top_key"] & 0x7F,
                e.get("transpose", 0),
                e.get("tune", 0),
                e.get("level", 0),
                e.get("filter", 0),
                e.get("attack", 0),
                e.get("decay", 0),
            ) + fname12
        else:
            recs += struct.pack(
                "BBbbbb",
                orig_byte,
                e["top_key"] & 0x7F,
                e.get("tune", 0),
                e.get("level", 0),
                e.get("filter", 0),
                e.get("decay", 0),
            ) + fname12

    out = _chunk(header_fourcc, hdr) + _chunk(table_fourcc, bytes(recs))
    if extended_name:
        out += _chunk(extended_fourcc, extended_name.encode("ascii")[:24].ljust(24, b"\x00"))
    return out


class KorgKmpParserTests(unittest.TestCase):
    def test_parses_mlt1_kmp1_and_msp1_rlp1_with_extended_names(self):
        for hdr_cc, tbl_cc, ext_cc in ((b"MLT1", b"KMP1", b"MNM1"), (b"MSP1", b"RLP1", b"MNO1")):
            with self.subTest(hdr=hdr_cc, tbl=tbl_cc):
                raw = _build_synthetic_kmp(
                    header_fourcc=hdr_cc,
                    table_fourcc=tbl_cc,
                    name="SHORT NAME",
                    extended_name="Concert Grand Extended",
                    extended_fourcc=ext_cc,
                    entries=[
                        {"orig_key": 48, "top_key": 59, "tune": -5, "level": 4, "filter": -10, "decay": 12, "file": "MS000000.KSF"},
                        {"orig_key": 60, "top_key": 65, "tune": 0, "level": 0, "filter": 0, "decay": 0, "file": "SKIPPEDSAMPL"},
                        {"orig_key": 72, "top_key": 127, "tune": 6, "level": -2, "filter": 0, "decay": 0, "file": "MS000001.KSF"},
                    ],
                )
                ms = korg_kmp.parse_kmp(raw, "grand.kmp")
                self.assertEqual(ms.name, "Concert Grand Extended")
                self.assertEqual(ms.short_name, "SHORT NAME")
                self.assertEqual(len(ms.samples), 3)
                self.assertEqual((ms.samples[0].key_low, ms.samples[0].top_key), (0, 59))
                self.assertEqual(ms.samples[0].orig_key, 48)
                self.assertEqual(ms.samples[0].tune, -5)
                self.assertEqual(ms.samples[0].filter_cutoff, -10)
                self.assertEqual(ms.samples[0].decay_offset, 12)
                self.assertTrue(ms.samples[1].skipped)
                self.assertEqual((ms.samples[2].key_low, ms.samples[2].top_key), (66, 127))

    def test_parses_20_byte_extended_rlp_with_transpose_and_attack(self):
        raw = _build_synthetic_kmp(
            extended_record=True,
            entries=[
                {"orig_key": 60, "top_key": 127, "transpose": -12, "tune": 15, "level": -8, "filter": -20, "attack": 18, "decay": -10, "file": "PAD_C4.KSF"},
            ],
        )
        ms = korg_kmp.parse_kmp(raw, "pad.kmp")
        e = ms.samples[0]
        self.assertEqual(e.transpose, -12)
        self.assertEqual(e.tune, 15)
        self.assertEqual(e.level, -8)
        self.assertEqual(e.filter_cutoff, -20)
        self.assertEqual(e.attack_offset, 18)
        self.assertEqual(e.decay_offset, -10)

    def test_parses_ksf_16bit_mono_stereo_and_8bit_pcm(self):
        # 16-bit mono
        ksf16 = korg_kmp.parse_ksf(_build_synthetic_ksf(
            name="PIANO_C3", extended_name="Studio Grand C3 Mono",
            sample_rate=48000, channels=1, bit_depth=16, num_samples=256,
            start=4, second_start=20, loop_start=64, loop_end=220, loop_tune=2,
        ))
        self.assertEqual(ksf16.name, "Studio Grand C3 Mono")
        self.assertEqual(ksf16.sample_rate, 48000)
        self.assertEqual(ksf16.channels, 1)
        self.assertEqual(ksf16.bit_depth, 16)
        self.assertEqual(ksf16.num_samples, 256)
        self.assertEqual((ksf16.start, ksf16.second_start), (4, 20))
        self.assertEqual((ksf16.loop_start, ksf16.loop_end), (64, 220))
        self.assertFalse(ksf16.loop_off)
        self.assertEqual(len(ksf16.pcm16_le), 256 * 2)

        wav_bytes = korg_kmp.ksf_to_wav_bytes(ksf16)
        with wave.open(io.BytesIO(wav_bytes), "rb") as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()), (1, 2, 48000, 256))

        # 16-bit stereo
        ksf_st = korg_kmp.parse_ksf(_build_synthetic_ksf(channels=2, bit_depth=16, num_samples=128))
        self.assertEqual(ksf_st.channels, 2)
        self.assertEqual(len(ksf_st.pcm16_le), 128 * 2 * 2)

        # 8-bit mono -> decoded to 16-bit LE
        ksf8 = korg_kmp.parse_ksf(_build_synthetic_ksf(channels=1, bit_depth=8, num_samples=128, loop_start=0, loop_end=0))
        self.assertEqual(ksf8.bit_depth, 8)
        self.assertTrue(ksf8.loop_off)
        self.assertEqual(len(ksf8.pcm16_le), 128 * 2)

    def test_rejects_invalid_files_compressed_ksf_and_unsafe_paths(self):
        with self.assertRaises(korg_kmp.KorgFormatError):
            korg_kmp.parse_kmp(b"BAD!" + struct.pack(">I", 4) + b"1234")
        with self.assertRaises(korg_kmp.KorgFormatError):
            korg_kmp.parse_ksf(_build_synthetic_ksf(attributes=0x81))  # compressed flag

        with tempfile.TemporaryDirectory() as tmp:
            for bad in ("../escape.ksf", "/etc/passwd", "C:\\evil.ksf", "bad\x00.ksf"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    korg_kmp.resolve_ksf_path(tmp, bad)

            # Symlink escape outside root is refused
            outside = tempfile.NamedTemporaryFile(suffix=".ksf", delete=False)
            outside.close()
            self.addCleanup(lambda: os.path.exists(outside.name) and os.unlink(outside.name))
            link_path = os.path.join(tmp, "escape.ksf")
            os.symlink(outside.name, link_path)
            with self.assertRaises(ValueError):
                korg_kmp.resolve_ksf_path(tmp, "escape.ksf")


class KorgKmpConvertTests(unittest.TestCase):
    def _write_fixture(
        self,
        root: str,
        *,
        with_ksfs: bool = True,
        subdir_samples: bool = False,
        voice_offsets: bool = False,
    ) -> str:
        kmp_path = os.path.join(root, "GRAND.KMP")
        entries = [
            {
                "orig_key": 48, "top_key": 59, "tune": -4, "level": 0,
                "filter": -12 if voice_offsets else 0, "decay": 8 if voice_offsets else 0,
                "file": "MS000000.KSF",
            },
            {
                "orig_key": 72, "top_key": 127, "tune": 3, "level": -2,
                "filter": 0, "decay": 0,
                "file": "MS000001.KSF",
            },
        ]
        with open(kmp_path, "wb") as f:
            f.write(_build_synthetic_kmp(
                name="KRONOS GRAND",
                extended_name="Kronos Studio Grand",
                entries=entries,
            ))
        if with_ksfs:
            sdir = os.path.join(root, "GRAND") if subdir_samples else root
            os.makedirs(sdir, exist_ok=True)
            # Use lowercase filename for one sample to exercise case-insensitive resolution
            with open(os.path.join(sdir, "ms000000.ksf"), "wb") as f:
                f.write(_build_synthetic_ksf(name="GRAND_C3", num_samples=512, loop_start=64, loop_end=447))
            with open(os.path.join(sdir, "MS000001.KSF"), "wb") as f:
                f.write(_build_synthetic_ksf(name="GRAND_C5", channels=2, num_samples=512, loop_start=80, loop_end=460))
        return kmp_path

    def test_target_sampler_with_ksf_samples_and_voice_grouping(self):
        with tempfile.TemporaryDirectory() as tmp:
            kmp_path = self._write_fixture(tmp, with_ksfs=True, subdir_samples=True, voice_offsets=True)
            with open(kmp_path, "rb") as f:
                kmp_bytes = f.read()
            rep, (pdoc, pstates), sounds, assets = korg_convert.convert_kmp(
                kmp_bytes, kmp_path, _plugins(), target="sampler",
            )
            self.assertIsNone(rep.error)
            self.assertEqual(len(sounds), 1)
            self.assertEqual(pdoc["info"]["name"], "Kronos Studio Grand")
            self.assertEqual(pdoc["nodes"][0]["plugin"]["id"], pcm.PLUGIN_ID)
            self.assertEqual(pdoc["nodes"][0]["plugin"]["version"], "0.15.1")
            # Two distinct filter/decay offset signatures -> 2 elements & 2 .owf waveforms
            owf_keys = [k for k in assets if k.endswith(".owf")]
            self.assertEqual(len(owf_keys), 2)
            state_txt = pstates["node-1"].state.decode("utf-8")
            self.assertTrue(state_txt.startswith("oscairn-sampler-"))

    def test_target_piano_hybrid_sampled_and_modeled_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            kmp_path = self._write_fixture(tmp, with_ksfs=True)
            with open(kmp_path, "rb") as f:
                kmp_bytes = f.read()
            rep, (pdoc, pstates), sounds, assets = korg_convert.convert_kmp(
                kmp_bytes, kmp_path, _plugins(), target="piano", pedal="up",
            )
            self.assertIsNone(rep.error)
            model_key = next(k for k in assets if k.endswith(".opiano-model/model.json"))
            mdoc = json.loads(assets[model_key].decode("utf-8"))
            self.assertEqual(mdoc["format"], "org.oscairn.piano.model")
            self.assertEqual(mdoc["source"], "hybrid")
            self.assertEqual(mdoc["notes"]["pedal"], "up")
            self.assertTrue(any(k.endswith(".owf") for k in assets))

            ver, _, body = go_convert.decode_oscs_state(pstates["node-1"].state)
            self.assertEqual(ver, 1)
            self.assertEqual(body["model"]["sha256"], hashlib.sha256(assets[model_key]).hexdigest())

        with tempfile.TemporaryDirectory() as tmp:
            kmp_path = self._write_fixture(tmp, with_ksfs=False)
            with open(kmp_path, "rb") as f:
                kmp_bytes = f.read()
            _, _, _, assets = korg_convert.convert_kmp(kmp_bytes, kmp_path, _plugins(), target="piano")
            mdoc = json.loads(next(v for k, v in assets.items() if k.endswith("/model.json")).decode("utf-8"))
            self.assertEqual(mdoc["source"], "modeled")

    def test_target_ep_and_cli_olib_roundtrip_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            kmp_path = self._write_fixture(tmp, with_ksfs=True)
            out_dir = os.path.join(tmp, "out")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = cli.main([
                    "convert", "--from", "kmp", "--content", kmp_path,
                    "--target", "ep", "--ep-kind", "tine", "--ep-mode", "hybrid",
                    "--plugin-dir", tmp, "--out", out_dir,
                ])
            self.assertEqual(rc, 0, buf.getvalue())
            olib = os.path.join(out_dir, "Converted Performances.olib")
            self.assertTrue(os.path.isfile(olib))
            _, files = oscairn.read_archive(olib)
            model_files = [n for n in files if n.endswith(".oep-model/model.json")]
            self.assertEqual(len(model_files), 1)
            mdoc = json.loads(files[model_files[0]].decode("utf-8"))
            self.assertEqual(mdoc["format"], "org.oscairn.ep.model")
            self.assertEqual(mdoc["info"]["fits"]["type"], 0)  # tine
            self.assertEqual(mdoc["source"], "hybrid")
            self.assertTrue(any(n.endswith(".owf") for n in files))

            # Dry run via --from korg alias reports coverage without writing output
            dry_out = os.path.join(tmp, "dry")
            dry_buf = io.StringIO()
            with contextlib.redirect_stdout(dry_buf), contextlib.redirect_stderr(dry_buf):
                rc_dry = cli.main([
                    "convert", "--from", "korg", "--content", kmp_path,
                    "--plugin-dir", tmp, "--dry-run", "--out", dry_out,
                ])
            self.assertEqual(rc_dry, 0, dry_buf.getvalue())
            self.assertFalse(os.path.exists(dry_out))
            self.assertIn("Performances: 1", dry_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
