"""Tests for general-purpose SFZ, SoundFont 2 (.sf2), and DecentSampler (.dspreset) -> org.oscairn.sampler 0.15.1."""
import base64
import contextlib
import io
import json
import math
import os
import struct
import tempfile
import unittest

from perfconv import cli, oscairn, pcm, plugins as plugin_catalog
from perfconv.sources.sampler_open import convert as open_convert


def _plugins():
    return plugin_catalog.Plugins(versions={pcm.PLUGIN_ID: "0.15.1"})


def _make_wav(frames: int = 1000, rate: int = 44100, channels: int = 1, *, loop: tuple[int, int] | None = None) -> bytes:
    bits = 16
    block_align = channels * 2
    fmt_body = struct.pack("<HHIIHH", 1, channels, rate, rate * block_align, block_align, bits)
    samples = [int(round(16000.0 * math.sin(2.0 * math.pi * i / 64.0))) for i in range(frames * channels)]
    data_body = struct.pack(f"<{len(samples)}h", *samples)
    payload = (
        b"WAVE"
        + b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body
        + b"data" + struct.pack("<I", len(data_body)) + data_body
    )
    if loop is not None:
        smpl_hdr = struct.pack("<9I", 0, 0, 0, 60, 0, 0, 0, 1, 0)
        smpl_loop = struct.pack("<6I", 0, 0, loop[0], loop[1], 0, 0)
        smpl_body = smpl_hdr + smpl_loop
        payload += b"smpl" + struct.pack("<I", len(smpl_body)) + smpl_body
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


def _decode_sampler_elements(state_bytes: bytes) -> list[dict]:
    """Extract the base64 PCM blob from an oscairn-sampler state and verify it is non-empty."""
    txt = state_bytes.decode("utf-8")
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    # Last space-separated token on the patch line is the base64 blob
    b64 = lines[1].split()[-1]
    blob = base64.b64decode(b64)
    assert len(blob) > 16
    return blob


def _riff_chunk(cid: bytes, data: bytes) -> bytes:
    pad = b"\x00" if len(data) & 1 else b""
    return cid + struct.pack("<I", len(data)) + data + pad


def _riff_list(ltype: bytes, body: bytes) -> bytes:
    return _riff_chunk(b"LIST", ltype + body)


def _build_synthetic_sf2() -> bytes:
    """Build a minimal valid RIFF sfbk with two presets:
    - 0:0 'Warm Strings' (stereo-linked looped sample with filter + AEG + FEG)
    - 128:0 'Studio Kit' (mono kick + closed/open hi-hat with exclusiveClass=1)
    """
    nframes = 512
    tone_l = [int(round(12000 * math.sin(2 * math.pi * i / 32))) for i in range(nframes)]
    tone_r = [int(round(12000 * math.cos(2 * math.pi * i / 32))) for i in range(nframes)]
    kick = [int(round(20000 * math.exp(-i / 60.0))) for i in range(nframes)]
    hat = [int(round(8000 * (1 if i % 2 == 0 else -1) * math.exp(-i / 40.0))) for i in range(nframes)]
    smpl_all = tone_l + tone_r + kick + hat
    smpl_bytes = struct.pack(f"<{len(smpl_all)}h", *smpl_all)

    def _shdr(name: str, start: int, end: int, ls: int, le: int, rate: int, pitch: int, corr: int, link: int, stype: int):
        return struct.pack("<20sIIIIIBbHH", name.encode("ascii").ljust(20, b"\x00"),
                           start, end, ls, le, rate, pitch, corr, link, stype)

    shdr = b"".join([
        _shdr("Strings L", 0, nframes, 64, 448, 44100, 60, 0, 1, 4),          # SAMPLE_LEFT -> link 1
        _shdr("Strings R", nframes, 2 * nframes, nframes + 64, nframes + 448, 44100, 60, 0, 0, 2),  # SAMPLE_RIGHT -> link 0
        _shdr("Kick", 2 * nframes, 3 * nframes, 2 * nframes, 2 * nframes, 44100, 36, 0, 0, 1),
        _shdr("Hat", 3 * nframes, 4 * nframes, 3 * nframes, 3 * nframes, 44100, 42, 0, 0, 1),
        _shdr("EOS", 0, 0, 0, 0, 0, 0, 0, 0, 0),
    ])

    def _gen(op: int, val: int) -> bytes:
        return struct.pack("<HH", op, val & 0xFFFF)

    def _range(lo: int, hi: int) -> int:
        return (lo & 0xFF) | ((hi & 0xFF) << 8)

    # Instruments:
    # Inst 0 ("Warm Strings"): 2 bags (L and R)
    # Inst 1 ("Studio Kit"): 2 bags (Kick key 36, Hat key 42..46 exclusiveClass=1)
    igen_list = [
        # bag 0: Strings L
        _gen(43, _range(36, 96)),   # keyRange
        _gen(44, _range(1, 127)),   # velRange
        _gen(8, 8400),              # initialFilterFc (~1046 Hz)
        _gen(9, 60),                # initialFilterQ (6 dB)
        _gen(11, 2400),             # modEnvToFilterFc (+2 oct)
        _gen(26, -3600),            # attackModEnv (~0.125s)
        _gen(28, -1200),            # decayModEnv (0.5s)
        _gen(34, -2400),            # attackVolEnv (0.25s)
        _gen(36, 0),                # decayVolEnv (1.0s)
        _gen(37, 60),               # sustainVolEnv (-6 dB)
        _gen(38, -600),             # releaseVolEnv (~0.7s)
        _gen(17, -500),             # pan left
        _gen(54, 1),                # sampleModes = loop
        _gen(53, 0),                # sampleID = 0
        # bag 1: Strings R
        _gen(43, _range(36, 96)),
        _gen(44, _range(1, 127)),
        _gen(8, 8400),
        _gen(9, 60),
        _gen(11, 2400),
        _gen(26, -3600),
        _gen(28, -1200),
        _gen(34, -2400),
        _gen(36, 0),
        _gen(37, 60),
        _gen(38, -600),
        _gen(17, 500),              # pan right
        _gen(54, 1),
        _gen(53, 1),                # sampleID = 1
        # bag 2: Kick
        _gen(43, _range(36, 36)),
        _gen(44, _range(1, 127)),
        _gen(53, 2),
        # bag 3: Hat with exclusiveClass=1
        _gen(43, _range(42, 46)),
        _gen(44, _range(1, 127)),
        _gen(57, 1),                # exclusiveClass = 1
        _gen(53, 3),
        # terminal gen
        _gen(0, 0),
    ]
    ibag = b"".join([
        struct.pack("<HH", 0, 0),
        struct.pack("<HH", 14, 0),
        struct.pack("<HH", 28, 0),
        struct.pack("<HH", 31, 0),
        struct.pack("<HH", 35, 0),  # terminal
    ])
    inst = b"".join([
        struct.pack("<20sH", b"Warm Strings".ljust(20, b"\x00"), 0),
        struct.pack("<20sH", b"Studio Kit".ljust(20, b"\x00"), 2),
        struct.pack("<20sH", b"EOI".ljust(20, b"\x00"), 4),
    ])

    pgen = b"".join([
        _gen(41, 0),  # preset 0 -> inst 0
        _gen(41, 1),  # preset 1 -> inst 1
        _gen(0, 0),
    ])
    pbag = b"".join([
        struct.pack("<HH", 0, 0),
        struct.pack("<HH", 1, 0),
        struct.pack("<HH", 2, 0),
    ])
    phdr = b"".join([
        struct.pack("<20sHHHIII", b"Warm Strings".ljust(20, b"\x00"), 0, 0, 0, 0, 0, 0),
        struct.pack("<20sHHHIII", b"Studio Kit".ljust(20, b"\x00"), 0, 128, 1, 0, 0, 0),
        struct.pack("<20sHHHIII", b"EOP".ljust(20, b"\x00"), 255, 255, 2, 0, 0, 0),
    ])

    info = _riff_list(b"INFO", _riff_chunk(b"INAM", b"Synthetic Bank\x00\x00"))
    sdta = _riff_list(b"sdta", _riff_chunk(b"smpl", smpl_bytes))
    pdta = _riff_list(
        b"pdta",
        _riff_chunk(b"phdr", phdr)
        + _riff_chunk(b"pbag", pbag)
        + _riff_chunk(b"pgen", pgen)
        + _riff_chunk(b"inst", inst)
        + _riff_chunk(b"ibag", ibag)
        + _riff_chunk(b"igen", b"".join(igen_list))
        + _riff_chunk(b"shdr", shdr),
    )
    return _riff_chunk(b"RIFF", b"sfbk" + info + sdta + pdta)


class SafePathAndMappingTests(unittest.TestCase):
    def test_refuses_traversal_absolute_drive_nul_and_symlink_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "lib")
            outside = os.path.join(tmp, "secret.wav")
            os.makedirs(root)
            with open(outside, "wb") as f:
                f.write(_make_wav(100))
            link = os.path.join(root, "escape.wav")
            os.symlink(outside, link)

            for bad in ("../secret.wav", "/etc/passwd", "C:\\Windows\\a.wav", "a\x00b.wav", "escape.wav"):
                with self.subTest(path=bad), self.assertRaises(ValueError):
                    open_convert.resolve_safe_sample_path(root, bad)

            good = os.path.join(root, "ok.wav")
            with open(good, "wb") as f:
                f.write(_make_wav(100))
            self.assertEqual(os.path.realpath(open_convert.resolve_safe_sample_path(root, "ok.wav")), os.path.realpath(good))

    def test_cutoff_and_env_time_conversions(self):
        self.assertEqual(open_convert.hz_to_fil_cutoff(20.0), 0)
        self.assertEqual(open_convert.hz_to_fil_cutoff(20000.0), 1023)
        self.assertTrue(400 < open_convert.hz_to_fil_cutoff(632.0) < 600)
        self.assertEqual(open_convert.seconds_to_env_time(0.0), 0)
        self.assertEqual(open_convert.seconds_to_env_time(20.0), 127)
        self.assertLess(open_convert.seconds_to_env_time(0.05), open_convert.seconds_to_env_time(1.5))


class SfzSamplerTests(unittest.TestCase):
    def test_melodic_sfz_with_filter_envelopes_loops_and_layers(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = os.path.join(tmp, "samples")
            os.makedirs(sdir)
            for fname in ("brass_c3.wav", "brass_c5.wav", "pad_c3.wav"):
                with open(os.path.join(sdir, fname), "wb") as f:
                    f.write(_make_wav(1000))

            sfz_path = os.path.join(tmp, "Synth Brass.sfz")
            with open(sfz_path, "w", encoding="utf-8") as f:
                f.write(
                    "<control>\ndefault_path=samples/\n"
                    "<global>\nfil_type=lpf_4p cutoff=2400 resonance=6.0\n"
                    "ampeg_attack=0.05 ampeg_decay=0.4 ampeg_sustain=75 ampeg_release=0.8\n"
                    "fileg_attack=0.02 fileg_decay=0.5 fileg_sustain=30 fileg_release=0.6 fileg_depth=2400\n"
                    "<region> sample=brass_c3.wav lokey=36 hikey=59 pitch_keycenter=48 lovel=1 hivel=127 "
                    "tune=-4 pan=-15 volume=-2 loop_mode=loop_continuous loop_start=100 loop_end=800\n"
                    "<region> sample=brass_c5.wav lokey=60 hikey=96 pitch_keycenter=72 lovel=1 hivel=127 "
                    "tune=3 pan=15 volume=-1 loop_mode=loop_continuous loop_start=120 loop_end=850\n"
                    "<region> sample=pad_c3.wav lokey=36 hikey=59 pitch_keycenter=48 lovel=1 hivel=127 volume=-6\n"
                    "<region> sample=brass_c3.wav trigger=release lokey=36 hikey=59\n"
                )

            with open(sfz_path, "rb") as f:
                data = f.read()
            rep, (pdoc, pstates), sounds, assets = open_convert.convert_sample_lib(data, sfz_path, _plugins())
            self.assertIsNone(rep.error)
            self.assertEqual(len(sounds), 1)
            self.assertEqual(pdoc["nodes"][0]["plugin"]["id"], pcm.PLUGIN_ID)
            self.assertEqual(pdoc["nodes"][0]["plugin"]["version"], "0.15.1")
            # Duplicate key/vel layer splits into 2 waveforms/elements
            owf_keys = [k for k in assets if k.endswith(".owf")]
            self.assertEqual(len(owf_keys), 2)
            self.assertTrue(any("release-triggered" in item["note"] for item in rep.parts[0]["items"]))
            _decode_sampler_elements(pstates["node-1"].state)

    def test_drum_sfz_one_shot_and_mute_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            for fname in ("kick.wav", "chh.wav", "ohh.wav"):
                with open(os.path.join(tmp, fname), "wb") as f:
                    f.write(_make_wav(600))
            sfz_path = os.path.join(tmp, "Electro Kit.sfz")
            with open(sfz_path, "w", encoding="utf-8") as f:
                f.write(
                    "<group> loop_mode=one_shot\n"
                    "<region> sample=kick.wav key=36\n"
                    "<group> loop_mode=one_shot group=1 off_by=1\n"
                    "<region> sample=chh.wav key=42\n"
                    "<region> sample=ohh.wav key=46\n"
                )
            with open(sfz_path, "rb") as f:
                data = f.read()
            rep, (pdoc, pstates), _, assets = open_convert.convert_sample_lib(data, sfz_path, _plugins())
            self.assertIsNone(rep.error)
            # Kick (alt_group=0) and Hi-Hats (alt_group=1) are split into 2 elements -> 2 .owf files
            self.assertEqual(len([k for k in assets if k.endswith(".owf")]), 2)
            self.assertIn("2 element(s)", pdoc["info"]["description"])

    def test_sfz_traversal_in_include_and_sample_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            inc_sfz = os.path.join(tmp, "bad_inc.sfz")
            with open(inc_sfz, "w", encoding="utf-8") as f:
                f.write('#include "../../etc/passwd"\n')
            with self.assertRaises(ValueError):
                open_convert.convert_sample_lib(b"", inc_sfz, _plugins())

            samp_sfz = os.path.join(tmp, "bad_samp.sfz")
            with open(samp_sfz, "w", encoding="utf-8") as f:
                f.write("<region> sample=../../secret.wav key=60\n")
            with self.assertRaises(ValueError):
                open_convert.convert_sample_lib(b"", samp_sfz, _plugins())


class Sf2SamplerTests(unittest.TestCase):
    def test_sf2_melodic_stereo_and_drum_bank_presets(self):
        with tempfile.TemporaryDirectory() as tmp:
            sf2_path = os.path.join(tmp, "Synthetic.sf2")
            sf2_bytes = _build_synthetic_sf2()
            with open(sf2_path, "wb") as f:
                f.write(sf2_bytes)

            # Default preset: 0:0 Warm Strings (stereo-linked, looped, filtered)
            rep, (pdoc, pstates), sounds, assets = open_convert.convert_sample_lib(sf2_bytes, sf2_path, _plugins())
            self.assertIsNone(rep.error)
            self.assertEqual(pdoc["info"]["name"], "Warm Strings")
            self.assertEqual(len(sounds), 1)
            self.assertEqual(len([k for k in assets if k.endswith(".owf")]), 1)
            _decode_sampler_elements(pstates["node-1"].state)

            # Drum bank preset: 128:0 Studio Kit (kick + hi-hat exclusiveClass=1 -> 2 elements)
            rep_d, (pdoc_d, pstates_d), _, assets_d = open_convert.convert_sample_lib(
                sf2_bytes, sf2_path, _plugins(), preset="128:0",
            )
            self.assertIsNone(rep_d.error)
            self.assertEqual(pdoc_d["info"]["name"], "Studio Kit")
            self.assertEqual(len([k for k in assets_d if k.endswith(".owf")]), 2)
            _decode_sampler_elements(pstates_d["node-1"].state)


class DspresetSamplerTests(unittest.TestCase):
    def test_dspreset_melodic_and_choke_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = os.path.join(tmp, "Samples")
            os.makedirs(sdir)
            for fname in ("pad.wav", "chh.wav", "ohh.wav"):
                with open(os.path.join(sdir, fname), "wb") as f:
                    f.write(_make_wav(1000, loop=(100, 800)))

            ds_path = os.path.join(tmp, "Hybrid Pad.dspreset")
            with open(ds_path, "w", encoding="utf-8") as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<DecentSampler>\n'
                    '  <effects><effect type="lowpass_4pl" frequency="1800" resonance="2.5"/></effects>\n'
                    '  <groups attack="0.1" decay="0.5" sustain="0.8" release="1.2">\n'
                    '    <group name="Pad" volume="-3dB" tuning="0.05">\n'
                    '      <sample path="Samples/pad.wav" loNote="36" hiNote="84" rootNote="60" '
                    'loopEnabled="true" loopStart="100" loopEnd="800" pan="-10"/>\n'
                    '    </group>\n'
                    '    <group name="Hats" oneShot="true" tags="hihat" silencedByTags="hihat">\n'
                    '      <sample path="Samples/chh.wav" loNote="42" hiNote="42" rootNote="42" loopEnabled="false"/>\n'
                    '      <sample path="Samples/ohh.wav" loNote="46" hiNote="46" rootNote="46" loopEnabled="false"/>\n'
                    '    </group>\n'
                    '  </groups>\n'
                    '</DecentSampler>\n'
                )
            with open(ds_path, "rb") as f:
                data = f.read()
            rep, (pdoc, pstates), sounds, assets = open_convert.convert_sample_lib(data, ds_path, _plugins())
            self.assertIsNone(rep.error)
            self.assertEqual(len(sounds), 1)
            # Pad group and Hats choke group split into 2 elements
            self.assertEqual(len([k for k in assets if k.endswith(".owf")]), 2)
            _decode_sampler_elements(pstates["node-1"].state)


class SampleLibCliTests(unittest.TestCase):
    def test_cli_round_trip_all_three_formats_and_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "libs")
            os.makedirs(src_dir)
            with open(os.path.join(src_dir, "lead.wav"), "wb") as f:
                f.write(_make_wav(800))

            sfz_path = os.path.join(src_dir, "01 Lead.sfz")
            with open(sfz_path, "w", encoding="utf-8") as f:
                f.write("<region> sample=lead.wav lokey=48 hikey=84 pitch_keycenter=60\n")

            sf2_path = os.path.join(src_dir, "02 Strings.sf2")
            with open(sf2_path, "wb") as f:
                f.write(_build_synthetic_sf2())

            ds_path = os.path.join(src_dir, "03 Pad.dspreset")
            with open(ds_path, "w", encoding="utf-8") as f:
                f.write(
                    '<DecentSampler><groups><group>'
                    '<sample path="lead.wav" loNote="36" hiNote="96" rootNote="60"/>'
                    '</group></groups></DecentSampler>\n'
                )

            out_dir = os.path.join(tmp, "out")
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli.main([
                    "convert", "--from", "sample-lib", "--content", src_dir, "--out", out_dir,
                ])
            self.assertEqual(rc, 0, err_buf.getvalue())
            olib = os.path.join(out_dir, "Converted Performances.olib")
            self.assertTrue(os.path.isfile(olib))
            manifest, files = oscairn.read_archive(olib)
            self.assertEqual(manifest["format"], "oscairn.package")
            self.assertEqual(manifest["version"], 4)
            perfs = [k for k in files if k.endswith("performance.json")]
            snds = [k for k in files if k.endswith("sound.json")]
            owfs = [k for k in files if k.endswith(".owf")]
            self.assertEqual(len(perfs), 3)
            self.assertEqual(len(snds), 3)
            self.assertGreaterEqual(len(owfs), 3)

            # Verify aliases and dry-run
            for alias, path in (("sfz-sampler", sfz_path), ("sf2-sampler", sf2_path), ("dspreset-sampler", ds_path)):
                with self.subTest(alias=alias):
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                        rc2 = cli.main(["convert", "--from", alias, "--content", path, "--dry-run"])
                    self.assertEqual(rc2, 0)
                    self.assertIn("Performances: 1", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
