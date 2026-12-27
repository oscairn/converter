"""SoundFont 2 (.sf2) pianos -> Oscairn Piano models, on synthetic minimal RIFF sfbk fixtures."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import math
import os
import struct
import tempfile
import unittest
from unittest import mock

from perfconv import cli, oscairn, pcm, piano_sf2, piano_sfz
from tests.test_piano_sfz import read_banks, read_model, tone


def _chunk(cid, data):
    return cid + struct.pack("<I", len(data)) + data + (b"\0" if len(data) & 1 else b"")


def _list(ltype, *subchunks):
    return _chunk(b"LIST", ltype + b"".join(subchunks))


def _u16(v):
    return v & 0xFFFF


def _range_val(lo, hi):
    return (lo & 0xFF) | ((hi & 0xFF) << 8)


def build_sf2(*, name="Test Piano", samples, instruments, presets):
    """Builds a valid minimal SoundFont 2.01 RIFF `sfbk` binary in pure Python.

    samples: list of dicts {name, pcm (list[int]), rate=48000, orig_pitch=60, pitch_corr=0,
                            loop_start=0, loop_end=0, link=0, type=1}
    instruments: list of dicts {name, zones: list of list[(gen_op, u16_amount)]}
    presets: list of dicts {name, preset=0, bank=0, zones: list of list[(gen_op, u16_amount)]}
    """
    smpl_buf = bytearray()
    shdr_buf = bytearray()
    for s in samples:
        start = len(smpl_buf) // 2
        pcm_vals = s["pcm"]
        smpl_buf.extend(struct.pack(f"<{len(pcm_vals)}h", *pcm_vals))
        end = len(smpl_buf) // 2
        smpl_buf.extend(b"\0" * 92)  # 46 zero sample frames required by SF2 spec between samples
        lstart = start + s.get("loop_start", 0)
        lend = start + s.get("loop_end", 0)
        shdr_buf.extend(struct.pack(
            "<20sIIIIIBbHH",
            s["name"].encode("ascii")[:20].ljust(20, b"\0"),
            start, end, lstart, lend,
            s.get("rate", 48000), s.get("orig_pitch", 60), s.get("pitch_corr", 0),
            s.get("link", 0), s.get("type", piano_sf2.SAMPLE_MONO),
        ))
    shdr_buf.extend(struct.pack("<20sIIIIIBbHH", b"EOS".ljust(20, b"\0"), 0, 0, 0, 0, 0, 0, 0, 0, 0))

    inst_buf, ibag_buf, igen_buf = bytearray(), bytearray(), bytearray()
    bag_idx, gen_idx = 0, 0
    for inst in instruments:
        inst_buf.extend(struct.pack("<20sH", inst["name"].encode("ascii")[:20].ljust(20, b"\0"), bag_idx))
        for zone in inst["zones"]:
            ibag_buf.extend(struct.pack("<HH", gen_idx, 0))
            bag_idx += 1
            for op, val in zone:
                igen_buf.extend(struct.pack("<HH", op, _u16(val)))
                gen_idx += 1
    inst_buf.extend(struct.pack("<20sH", b"EOI".ljust(20, b"\0"), bag_idx))
    ibag_buf.extend(struct.pack("<HH", gen_idx, 0))
    igen_buf.extend(struct.pack("<HH", 0, 0))
    imod_buf = struct.pack("<HHhHH", 0, 0, 0, 0, 0)

    phdr_buf, pbag_buf, pgen_buf = bytearray(), bytearray(), bytearray()
    pbag_idx, pgen_idx = 0, 0
    for p in presets:
        phdr_buf.extend(struct.pack(
            "<20sHHHIII",
            p["name"].encode("ascii")[:20].ljust(20, b"\0"),
            p.get("preset", 0), p.get("bank", 0), pbag_idx, 0, 0, 0,
        ))
        for zone in p["zones"]:
            pbag_buf.extend(struct.pack("<HH", pgen_idx, 0))
            pbag_idx += 1
            for op, val in zone:
                pgen_buf.extend(struct.pack("<HH", op, _u16(val)))
                pgen_idx += 1
    phdr_buf.extend(struct.pack("<20sHHHIII", b"EOP".ljust(20, b"\0"), 255, 255, pbag_idx, 0, 0, 0))
    pbag_buf.extend(struct.pack("<HH", pgen_idx, 0))
    pgen_buf.extend(struct.pack("<HH", 0, 0))
    pmod_buf = struct.pack("<HHhHH", 0, 0, 0, 0, 0)

    info = _list(
        b"INFO",
        _chunk(b"ifil", struct.pack("<HH", 2, 1)),
        _chunk(b"isng", b"EMU8000\0"),
        _chunk(b"INAM", name.encode("ascii") + b"\0"),
    )
    sdta = _list(b"sdta", _chunk(b"smpl", bytes(smpl_buf)))
    pdta = _list(
        b"pdta",
        _chunk(b"phdr", bytes(phdr_buf)),
        _chunk(b"pbag", bytes(pbag_buf)),
        _chunk(b"pmod", pmod_buf),
        _chunk(b"pgen", bytes(pgen_buf)),
        _chunk(b"inst", bytes(inst_buf)),
        _chunk(b"ibag", bytes(ibag_buf)),
        _chunk(b"imod", imod_buf),
        _chunk(b"igen", bytes(igen_buf)),
        _chunk(b"shdr", bytes(shdr_buf)),
    )
    return _chunk(b"RIFF", b"sfbk" + info + sdta + pdta)


class SoundFontPiano(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.tool = os.environ.get("SAMPLEPACK") or self.path("samplepack")
        if not os.environ.get("SAMPLEPACK"):
            with open(self.tool, "w") as f:
                f.write("#!/bin/sh\ncp \"$4\" \"$3\"\nshasum -a 256 \"$4\"\n")
            os.chmod(self.tool, 0o755)

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def make_piano_sf2(self, filename="Studio Grand.sf2"):
        # Samples:
        # 0: Bass Left (stereo linked to 1), 1: Bass Right (linked to 0)
        # 2: Treble Mono (looped)
        # 3: Bright Piano Mono (used by second preset)
        # 4: ROM sample (should be left out)
        sf2_bytes = build_sf2(
            name="Studio Grand Bank",
            samples=[
                {"name": "Bass_L", "pcm": tone(220, 600), "orig_pitch": 48, "pitch_corr": -5,
                 "link": 1, "type": piano_sf2.SAMPLE_LEFT},
                {"name": "Bass_R", "pcm": tone(221, 600), "orig_pitch": 48, "pitch_corr": -5,
                 "link": 0, "type": piano_sf2.SAMPLE_RIGHT},
                {"name": "Treble_M", "pcm": tone(523, 600), "orig_pitch": 72,
                 "loop_start": 100, "loop_end": 400, "type": piano_sf2.SAMPLE_MONO},
                {"name": "Bright_M", "pcm": tone(440, 600), "orig_pitch": 60, "type": piano_sf2.SAMPLE_MONO},
                {"name": "Rom_S", "pcm": tone(300, 100), "orig_pitch": 60, "type": piano_sf2.SAMPLE_MONO | piano_sf2.SAMPLE_ROM},
            ],
            instruments=[
                {
                    "name": "GrandInst",
                    "zones": [
                        # Global instrument zone: releaseVolEnv = 0 timecents (1.0 s to -100 dB -> 0.6 s to -60 dB)
                        [(piano_sf2.GEN_RELEASE_VOL_ENV, 0), (16, 200)],  # gen 16 = reverbEffectsSend (ignored)
                        # Stereo bass soft layer (vel 1..63), attenuation 60 cB (-6 dB)
                        [(piano_sf2.GEN_KEY_RANGE, _range_val(21, 59)),
                         (piano_sf2.GEN_VEL_RANGE, _range_val(1, 63)),
                         (piano_sf2.GEN_PAN, -500),
                         (piano_sf2.GEN_INITIAL_ATTENUATION, 60),
                         (piano_sf2.GEN_FINE_TUNE, -7),
                         (piano_sf2.GEN_SAMPLE_ID, 0)],
                        [(piano_sf2.GEN_KEY_RANGE, _range_val(21, 59)),
                         (piano_sf2.GEN_VEL_RANGE, _range_val(1, 63)),
                         (piano_sf2.GEN_PAN, 500),
                         (piano_sf2.GEN_INITIAL_ATTENUATION, 60),
                         (piano_sf2.GEN_FINE_TUNE, -7),
                         (piano_sf2.GEN_SAMPLE_ID, 1)],
                        # Stereo bass loud layer (vel 64..127)
                        [(piano_sf2.GEN_KEY_RANGE, _range_val(21, 59)),
                         (piano_sf2.GEN_VEL_RANGE, _range_val(64, 127)),
                         (piano_sf2.GEN_PAN, -500),
                         (piano_sf2.GEN_SAMPLE_ID, 0)],
                        [(piano_sf2.GEN_KEY_RANGE, _range_val(21, 59)),
                         (piano_sf2.GEN_VEL_RANGE, _range_val(64, 127)),
                         (piano_sf2.GEN_PAN, 500),
                         (piano_sf2.GEN_SAMPLE_ID, 1)],
                        # Treble looped mono with start/end offset and overridingRootKey
                        [(piano_sf2.GEN_KEY_RANGE, _range_val(60, 108)),
                         (piano_sf2.GEN_VEL_RANGE, _range_val(1, 127)),
                         (piano_sf2.GEN_START_ADDRS_OFFSET, 20),
                         (piano_sf2.GEN_END_ADDRS_OFFSET, -50),
                         (piano_sf2.GEN_SAMPLE_MODES, 1),
                         (piano_sf2.GEN_OVERRIDING_ROOT_KEY, 74),
                         (piano_sf2.GEN_COARSE_TUNE, 1),
                         (piano_sf2.GEN_PAN, 100),  # +20% right
                         (piano_sf2.GEN_SAMPLE_ID, 2)],
                        # ROM sample zone (filtered out)
                        [(piano_sf2.GEN_KEY_RANGE, _range_val(0, 20)), (piano_sf2.GEN_SAMPLE_ID, 4)],
                    ],
                },
                {
                    "name": "BrightInst",
                    "zones": [
                        [(piano_sf2.GEN_KEY_RANGE, _range_val(21, 108)), (piano_sf2.GEN_SAMPLE_ID, 3)],
                    ],
                },
            ],
            presets=[
                {
                    "name": "Acoustic Grand",
                    "bank": 0,
                    "preset": 0,
                    "zones": [
                        # Global preset zone: intersect keyRange to 21..108
                        [(piano_sf2.GEN_KEY_RANGE, _range_val(21, 108))],
                        [(piano_sf2.GEN_INSTRUMENT, 0)],
                    ],
                },
                {
                    "name": "Bright Grand",
                    "bank": 0,
                    "preset": 1,
                    "zones": [
                        [(piano_sf2.GEN_COARSE_TUNE, -1), (piano_sf2.GEN_INSTRUMENT, 1)],
                    ],
                },
            ],
        )
        p = self.path(filename)
        with open(p, "wb") as f:
            f.write(sf2_bytes)
        return p

    def convert(self, sf2_path=None, out="out.olib", **options):
        sf2_path = sf2_path or self.make_piano_sf2()
        packs = pcm.Packs(self.tool, self.path("cache"), verify=bool(os.environ.get("SAMPLEPACK")))
        res = piano_sf2.convert_sf2(sf2_path, self.path(out), packs, **options)
        manifest, files = oscairn.read_archive(res["archive"])
        owf = next(b for n, b in files.items() if n.startswith(oscairn.WAVEFORMS))
        return res, manifest, files, read_banks(owf)

    def test_stereo_linked_samples_zones_tuning_and_loops(self):
        res, manifest, files, banks = self.convert()
        got = {(b["lo"], b["hi"], b["vlo"], b["vhi"]): b for b in banks}
        self.assertEqual(set(got), {(21, 59, 1, 63), (21, 59, 64, 127), (60, 108, 1, 127)})

        # Bass soft & loud share the same interleaved stereo sample!
        soft = got[21, 59, 1, 63]
        loud = got[21, 59, 64, 127]
        self.assertEqual(soft["sample"], loud["sample"])
        # Left (-500 -> -100%) + Right (+500 -> +100%) averaged -> 0 pan
        self.assertEqual((soft["pan"], loud["pan"]), (0, 0))
        # Fine tune -7 + pitch_corr -5 = -12 cents = -1200
        self.assertEqual((soft["root"], soft["transpose"], soft["tune"]), (48, 0, -1200))
        # Soft level: -6 dB + 40*log10(63/127) = -18.18 dB
        self.assertEqual((soft["level"], loud["level"]), (-1818, 0))

        # Verify stereo sample WAV actually has 2 channels and 600 frames (2400 bytes)
        bass_osp = files[f"{oscairn.SAMPLES}{soft['sample']}.osp"]
        if not os.environ.get("SAMPLEPACK"):  # stand-in samplepack copies raw WAV
            ch, rate = struct.unpack_from("<HI", bass_osp, 22)
            data_len = struct.unpack_from("<I", bass_osp, 40)[0]
            self.assertEqual((ch, rate, data_len), (2, 48000, 600 * 2 * 2))

        # Treble mono: start offset 20, end offset -50 -> 530 frames; loop 100..400 shifted by -20 -> 80..380
        treb = got[60, 108, 1, 127]
        self.assertEqual((treb["root"], treb["transpose"], treb["pan"]), (74, 1, 2000))
        self.assertEqual((treb["loop"], treb["start"], treb["end"], treb["ls"], treb["le"]), (1, 0, 0, 80, 380))

        # Decoded bytes: stereo bass (600*2*2=2400) + mono treble (530*1*2=1060) = 3460
        self.assertEqual((res["regions"], res["samples"], res["sample_bytes"]), (3, 2, 2400 + 1060))
        self.assertEqual(res["left_out"], {"ROM sample": 1})
        self.assertEqual(res["ignored"], {"reverbEffectsSend": 3})

    def test_archive_schema_and_damper_time(self):
        res, manifest, files, banks = self.convert()
        item = manifest["parts"][0]["items"][0]
        text = files[item["path"] + "/model.json"]
        read_model(text)
        doc = json.loads(text)
        self.assertEqual((item["kind"], item["id"], item["name"]),
                         ("org.oscairn.piano.model", doc["info"]["id"], "Studio Grand"))
        self.assertEqual(doc["info"]["tags"], ["Piano", "SF2"])
        self.assertEqual((doc["source"], doc["notes"]["pedal"]), ("hybrid", "up"))
        # releaseVolEnv=0 timecents -> 1.0 s to -100 dB -> 0.6 s to -60 dB
        self.assertEqual(doc["damper"]["time"], [[40.0, 0.6], [84.0, 0.6]])
        owf = files[f"{oscairn.WAVEFORMS}{doc['notes']['waveform']}.owf"]
        self.assertEqual(hashlib.sha256(b"oscairn-waveform-1\0" + owf[16:]).hexdigest(), doc["notes"]["waveform"])
        self.assertEqual([p["id"] for p in manifest["dependencies"]["packages"]],
                         ["org.oscairn.piano", "org.oscairn.sample-types"])

    def test_preset_selection_and_pedal_down(self):
        sf2_path = self.make_piano_sf2()
        for spec in ("0:1", "1", "Bright Grand", "bright"):
            with self.subTest(spec=spec):
                res, _, _, banks = self.convert(sf2_path, out=f"p_{spec.replace(':', '_')}.olib", preset=spec)
                self.assertEqual(len(banks), 1)
                self.assertEqual((banks[0]["lo"], banks[0]["hi"], banks[0]["root"], banks[0]["transpose"]),
                                 (21, 108, 60, -1))
                self.assertNotIn("damper", res["model"])
        res_down, _, _, _ = self.convert(sf2_path, out="down.olib", pedal="down")
        self.assertEqual((res_down["model"]["source"], res_down["model"]["notes"]["pedal"]), ("sampled", "down"))
        with self.assertRaisesRegex(ValueError, "not found"):
            self.convert(sf2_path, preset="Nonexistent")

    def test_determinism_and_error_cases(self):
        sf2_path = self.make_piano_sf2()
        a, b = self.convert(sf2_path, out="a.olib")[0], self.convert(sf2_path, out="b.olib")[0]
        with open(a["archive"], "rb") as f, open(b["archive"], "rb") as g:
            self.assertEqual(f.read(), g.read())

        with mock.patch.object(piano_sfz, "MAX_SAMPLE_BYTES", 2000), self.assertRaisesRegex(ValueError, "MiB decoded"):
            self.convert(sf2_path)

        bad = self.path("bad.sf2")
        with open(bad, "wb") as f:
            f.write(b"NOT_A_RIFF_FILE")
        with self.assertRaisesRegex(ValueError, "not a SoundFont 2"):
            self.convert(bad)

    def test_cli_autodetection(self):
        sf2_path = self.make_piano_sf2("Concert Grand.sf2")
        args = ["-o", self.path("cli.olib"), "--samplepack", self.tool, "--package-cache", self.path("cache")]
        with redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(cli.main(["piano", sf2_path, *args]), 0)
        self.assertIn("hybrid piano, 3 regions, 2 samples", printed.getvalue())
        self.assertEqual(oscairn.read_archive(self.path("cli.olib"))[0]["name"], "Concert Grand")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["piano", sf2_path, "--preset", "0:1", "-o", self.path("cli_bright.olib"), *args[2:]]), 0)
        with self.assertRaisesRegex(SystemExit, "cannot convert"):
            cli.main(["piano", self.path("unknown.xyz"), *args])


if __name__ == "__main__":
    unittest.main()
