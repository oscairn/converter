"""Tests for Apple Logic / GarageBand EXS24 (.exs) -> Oscairn Sampler / Piano / EP."""
import contextlib
import hashlib
import io
import json
import os
import struct
import tempfile
import unittest

from perfconv import cli, oscairn, pcm, plugins as plugin_catalog
from perfconv.sources.exs24 import convert as exs_convert, parser as exs_parser
from perfconv.sources.grandorgue import convert as go_convert


def _plugins():
    return plugin_catalog.Plugins(versions={
        pcm.PLUGIN_ID: "0.15.1",
        plugin_catalog.PIANO_PLUGIN_ID: "0.4.0",
        plugin_catalog.EP_PLUGIN_ID: "0.4.0",
    })


def _make_wav(frames: int = 1000, rate: int = 44100, channels: int = 1) -> bytes:
    bits = 16
    block_align = channels * 2
    fmt_body = struct.pack("<HHIIHH", 1, channels, rate, rate * block_align, block_align, bits)
    data_body = struct.pack(f"<{frames * channels}h", *([0] * (frames * channels)))
    payload = (
        b"WAVE"
        + b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body
        + b"data" + struct.pack("<I", len(data_body)) + data_body
    )
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


def _chunk(endian: str, chunk_type: int, index: int, name: str, body: bytes, *, flags: int = 0) -> bytes:
    magic = b"TBOS" if endian == "<" else b"SOBT"
    chunk_id = ((chunk_type & 0x0F) << 24) | 0x000101
    name_bytes = name.encode("utf-8")[:63].ljust(64, b"\x00")
    hdr = struct.pack(f"{endian}IIII", chunk_id, len(body), index, flags) + magic + name_bytes
    return hdr + body


def _build_synthetic_exs(
    endian: str = "<",
    *,
    name: str = "Studio Grand",
    sample_dir: str = "Samples",
    include_release_group: bool = False,
    one_shot: bool = False,
    wrap_header: bool = False,
) -> bytes:
    # 1. Header body (40 bytes)
    hdr_body = struct.pack(f"{endian}IIIII", 0, 2, 2 if include_release_group else 1, 2, 1) + b"\x00" * 20

    # 2. Group 0 (main attack group)
    g0 = bytearray(100)
    struct.pack_into("b", g0, 0, -2)   # volume_db = -2
    struct.pack_into("b", g0, 1, 0)    # pan = 0
    g0[2] = 32                         # polyphony
    g0[4] = 1                          # exclusive_class = 1
    g0[5] = 1                          # vel_low
    g0[6] = 127                        # vel_high
    g0[16] = 0                         # attack group
    struct.pack_into("b", g0, 80, 4)   # cutoff_offset = +4

    chunks = []

    # 3. Zones (2 attack zones + optional 1 release zone)
    def _make_zone(klo, khi, vlo, vhi, root, fine, coarse, pan, vol, lstart, lend, lon, gidx, sidx, *, shot=False):
        b = bytearray(104)
        opts = 0x01 | 0x08 | (0x02 if shot else 0)
        b[0] = opts
        b[1] = root
        struct.pack_into("b", b, 2, fine)
        struct.pack_into("b", b, 3, pan)
        struct.pack_into("b", b, 4, vol)
        b[6] = klo
        b[7] = khi
        b[9] = vlo
        b[10] = vhi
        struct.pack_into(f"{endian}I", b, 12, 0)      # sample_start
        struct.pack_into(f"{endian}I", b, 16, 1000)   # sample_end
        struct.pack_into(f"{endian}I", b, 20, lstart)
        struct.pack_into(f"{endian}I", b, 24, lend)
        b[33] = 0x01 if lon else 0x00
        struct.pack_into("b", b, 80, coarse)
        struct.pack_into(f"{endian}i", b, 88, gidx)
        struct.pack_into(f"{endian}i", b, 92, sidx)
        return bytes(b)

    chunks.append(_chunk(endian, 0x01, 0, "Zone Low", _make_zone(
        21, 59, 1, 127, 48, -5, 0, -10, 0, 100, 800, True, 0, 0, shot=one_shot,
    )))
    chunks.append(_chunk(endian, 0x01, 1, "Zone High", _make_zone(
        60, 108, 1, 127, 72, 4, 0, 10, -1, 120, 850, True, 0, 1, shot=one_shot,
    )))
    if include_release_group:
        chunks.append(_chunk(endian, 0x01, 2, "Zone Rel", _make_zone(
            21, 108, 1, 127, 60, 0, 0, 0, -6, 0, 0, False, 1, 0,
        )))

    chunks.append(_chunk(endian, 0x02, 0, "Main Group", bytes(g0)))
    if include_release_group:
        g1 = bytearray(100)
        g1[16] = 1  # release_trigger = True
        chunks.append(_chunk(endian, 0x02, 1, "Release Group", bytes(g1)))

    # 4. Samples
    def _make_sample(fname: str, fpath: str) -> bytes:
        b = bytearray(592)
        struct.pack_into(f"{endian}I", b, 4, 1000)
        struct.pack_into(f"{endian}I", b, 8, 44100)
        b[12] = 16
        struct.pack_into(f"{endian}I", b, 28, 1)
        fp = fpath.encode("utf-8")[:255]
        fn = fname.encode("utf-8")[:255]
        b[80:80 + len(fp)] = fp
        b[336:336 + len(fn)] = fn
        return bytes(b)

    chunks.append(_chunk(endian, 0x03, 0, "piano_c3.wav", _make_sample("piano_c3.wav", sample_dir)))
    chunks.append(_chunk(endian, 0x03, 1, "piano_c5.wav", _make_sample("piano_c5.wav", sample_dir)))

    # 5. Global params (0x04)
    p_entries = [
        (7, -1),     # volume_db = -1
        (14, 2),     # bend_up = 2
        (15, 2),     # bend_down = 2
        (5, 10),     # glide = 10
        (44, 1),     # filter_on = True
        (45, 2),     # filter_type = LP12
        (46, 750),   # cutoff = 750
        (47, 120),   # resonance = 120
        (72, 5),     # env1_attack
        (73, 40),    # env1_decay
        (74, 90),    # env1_sustain
        (75, 35),    # env1_release
        (76, 2),     # env2_attack
        (77, 50),    # env2_decay
        (78, 110),   # env2_sustain
        (79, 48),    # env2_release
    ]
    p_body = struct.pack(f"{endian}I", len(p_entries)) + b"".join(
        struct.pack(f"{endian}Hh", pid, val) for pid, val in p_entries
    )
    chunks.append(_chunk(endian, 0x04, 0, "Params", p_body))

    tail = b"".join(chunks)
    if wrap_header:
        magic = b"TBOS" if endian == "<" else b"SOBT"
        name_bytes = name.encode("utf-8")[:63].ljust(64, b"\x00")
        total_body = len(hdr_body) + len(tail)
        hdr = struct.pack(f"{endian}IIII", 0x00000101, total_body, 0, 0) + magic + name_bytes
        return hdr + hdr_body + tail
    return _chunk(endian, 0x00, 0, name, hdr_body) + tail


class Exs24ParserTests(unittest.TestCase):
    def test_parses_little_endian_and_big_endian_identically(self):
        for endian in ("<", ">"):
            with self.subTest(endian=endian):
                raw = _build_synthetic_exs(endian, include_release_group=True, wrap_header=(endian == ">"))
                inst = exs_parser.parse_exs(raw, "Studio Grand.exs")
                self.assertEqual(inst.name, "Studio Grand")
                self.assertEqual(inst.endian, endian)
                self.assertEqual(len(inst.zones), 3)
                self.assertEqual(len(inst.groups), 2)
                self.assertTrue(inst.groups[1].release_trigger)
                self.assertEqual(len(inst.samples), 2)
                self.assertEqual(inst.zones[0].key_low, 21)
                self.assertEqual(inst.zones[0].key_high, 59)
                self.assertEqual(inst.zones[0].root_key, 48)
                self.assertEqual(inst.zones[0].fine_tune, -5)
                self.assertTrue(inst.zones[0].loop_on)
                self.assertEqual((inst.zones[0].loop_start, inst.zones[0].loop_end), (100, 800))
                self.assertTrue(inst.params.filter_on)
                self.assertEqual(inst.params.filter_type, 2)
                self.assertEqual(inst.params.env2_release, 48)

    def test_rejects_invalid_magic_and_traversal(self):
        with self.assertRaises(exs_parser.ExsFormatError):
            exs_parser.parse_exs(b"NOT_AN_EXS_FILE" * 10)
        bad_samp = exs_parser.ExsSample(index=0, name="x.wav", file_path="../../etc", file_name="passwd")
        with self.assertRaises(ValueError):
            exs_parser.resolve_sample_path("/tmp", bad_samp)


class Exs24ConvertTests(unittest.TestCase):
    def _write_fixture(self, root: str, *, endian: str = "<", with_wavs: bool = True,
                       include_release_group: bool = False, one_shot: bool = False) -> str:
        exs_path = os.path.join(root, "Studio Grand.exs")
        with open(exs_path, "wb") as f:
            f.write(_build_synthetic_exs(
                endian, include_release_group=include_release_group, one_shot=one_shot,
            ))
        if with_wavs:
            sdir = os.path.join(root, "Samples")
            os.makedirs(sdir, exist_ok=True)
            for fname in ("piano_c3.wav", "piano_c5.wav"):
                with open(os.path.join(sdir, fname), "wb") as wf:
                    wf.write(_make_wav(1000))
        return exs_path

    def test_target_sampler_with_samples_and_one_shot(self):
        with tempfile.TemporaryDirectory() as tmp:
            exs_path = self._write_fixture(tmp, endian=">", with_wavs=True, include_release_group=True, one_shot=True)
            with open(exs_path, "rb") as f:
                exs_bytes = f.read()
            rep, (pdoc, pstates), sounds, assets = exs_convert.convert_exs(
                exs_bytes, exs_path, _plugins(), target="sampler",
            )
            self.assertIsNone(rep.error)
            self.assertEqual(len(sounds), 1)
            self.assertEqual(pdoc["nodes"][0]["plugin"]["id"], pcm.PLUGIN_ID)
            self.assertEqual(pdoc["nodes"][0]["plugin"]["version"], "0.15.1")
            owf_keys = [k for k in assets if k.endswith(".owf")]
            self.assertEqual(len(owf_keys), 1)
            # Release group was skipped and reported
            self.assertTrue(any("release-triggered" in item["note"] for item in rep.parts[0]["items"]))
            # State starts with oscairn-sampler-state 6 or contexts/6
            state_txt = pstates["node-1"].state.decode("utf-8")
            self.assertTrue(state_txt.startswith("oscairn-sampler-"))

    def test_target_piano_hybrid_and_modeled_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            exs_path = self._write_fixture(tmp, with_wavs=True)
            with open(exs_path, "rb") as f:
                exs_bytes = f.read()
            rep, (pdoc, pstates), sounds, assets = exs_convert.convert_exs(
                exs_bytes, exs_path, _plugins(), target="piano", pedal="up",
            )
            self.assertIsNone(rep.error)
            model_key = next(k for k in assets if k.endswith(".opiano-model/model.json"))
            mdoc = json.loads(assets[model_key].decode("utf-8"))
            self.assertEqual(mdoc["format"], "org.oscairn.piano.model")
            self.assertEqual(mdoc["source"], "hybrid")
            self.assertEqual(mdoc["notes"]["pedal"], "up")
            self.assertTrue(any(k.endswith(".owf") for k in assets))

            ver, params, body = go_convert.decode_oscs_state(pstates["node-1"].state)
            self.assertEqual(ver, 1)
            self.assertEqual(body["model"]["sha256"], hashlib.sha256(assets[model_key]).hexdigest())

        with tempfile.TemporaryDirectory() as tmp:
            exs_path = self._write_fixture(tmp, with_wavs=False)
            with open(exs_path, "rb") as f:
                exs_bytes = f.read()
            rep, _, _, assets = exs_convert.convert_exs(
                exs_bytes, exs_path, _plugins(), target="piano",
            )
            mdoc = json.loads(next(v for k, v in assets.items() if k.endswith("/model.json")).decode("utf-8"))
            self.assertEqual(mdoc["source"], "modeled")

    def test_target_ep_and_cli_olib_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            exs_path = self._write_fixture(tmp, with_wavs=True)
            out_dir = os.path.join(tmp, "out")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = cli.main([
                    "convert", "--from", "logic-exs", "--content", exs_path,
                    "--target", "ep", "--ep-kind", "reed", "--ep-mode", "hybrid",
                    "--plugin-dir", tmp, "--out", out_dir,
                ])
            self.assertEqual(rc, 0, buf.getvalue())
            olib = os.path.join(out_dir, "Converted Performances.olib")
            self.assertTrue(os.path.isfile(olib))
            manifest, files = oscairn.read_archive(olib)
            model_files = [n for n in files if n.endswith(".oep-model/model.json")]
            self.assertEqual(len(model_files), 1)
            mdoc = json.loads(files[model_files[0]].decode("utf-8"))
            self.assertEqual(mdoc["format"], "org.oscairn.ep.model")
            self.assertEqual(mdoc["info"]["fits"]["type"], 1)  # reed
            self.assertEqual(mdoc["source"], "hybrid")
            self.assertTrue(any(n.endswith(".owf") for n in files))

            # Dry run works without writing files
            dry_out = os.path.join(tmp, "dry")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_dry = cli.main([
                    "convert", "--from", "exs24", "--content", exs_path,
                    "--plugin-dir", tmp, "--dry-run", "--out", dry_out,
                ])
            self.assertEqual(rc_dry, 0)
            self.assertFalse(os.path.exists(dry_out))


if __name__ == "__main__":
    unittest.main()
