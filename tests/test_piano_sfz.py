"""SFZ pianos -> Oscairn Piano models, on synthetic recordings. CI has no samplepack: a stand-in packs there; set SAMPLEPACK to
run the same tests with the real tool."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import math
import os
import re
import struct
import tempfile
import unittest
from unittest import mock

from perfconv import cli, oscairn, pcm, piano_sfz, waves

PIANO = """
<control> default_path=samples/
<global> ampeg_release=0.9 amp_veltrack=100
<group> hivel=63 volume=-6 locc64=0 hicc64=63
<region> sample=low soft.wav lokey=a0 hikey=59 pitch_keycenter=48 tune=-12
<region> sample=high.wav lokey=60 hikey=108 pitch_keycenter=c5
<group> lovel=64 locc64=0 hicc64=63 group=1 off_by=2
<region> sample=low.wav lokey=21 hikey=59 pitch_keycenter=48 pan=-20
<region> sample=high.wav lokey=60 hikey=108 pitch_keycenter=72 ampeg_release=0.3
<group> locc64=64 hicc64=127
<region> sample=down.wav lokey=21 hikey=108 pitch_keycenter=60
<group> trigger=release
<region> sample=release.wav lokey=21 hikey=108 pitch_keycenter=60
"""


def tone(hz, n=600, peak=9000):
    return [round(peak * math.sin(2 * math.pi * hz * i / 48000)) for i in range(n)]


def wav(path, samples, bits=16, channels=1, loop=None):
    size = bits // 8
    data = b"".join((s << bits - 16).to_bytes(size, "little", signed=True) if isinstance(s, int) else s for s in samples)
    chunks = b"fmt " + struct.pack("<IHHIIHH", 16, 1, channels, 48000, 48000 * channels * size, channels * size, bits)
    chunks += b"data" + struct.pack("<I", len(data)) + data + b"\0" * (len(data) & 1)
    if loop:
        chunks += b"smpl" + struct.pack("<I9I6I", 60, 0, 0, 0, 65, 0, 0, 0, 1, 0, 0, 0, *loop, 0, 0)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks)


def read_banks(owf):
    """The key banks of an .owf as dicts, after checking the header (samplepack's docs/waveform.md, section 1)."""
    magic, version, flags, size, crc, s, k = struct.unpack_from("<4sHHIIHH", owf)
    assert (magic, version, flags, size, crc) == (b"OPWF", 1, 0, len(owf), pcm.crc32c(owf[16:]))
    assert len(owf) == 20 + 32 * s + 40 * k
    ids = [owf[20 + 32 * i:52 + 32 * i].hex() for i in range(s)]
    names = ("lo", "hi", "vlo", "vhi", "root", "transpose", "loop", "_", "sample", "_", "tune", "level", "pan", "_", "start", "end", "ls", "le")
    out = [dict(zip(names, struct.unpack_from("<5BbBBHHiihHIIII", owf, 20 + 32 * s + 40 * i))) for i in range(k)]
    return [{**b, "sample": ids[b["sample"]]} for b in out]


def read_model(text):
    """The rules Oscairn Piano reads a model by (its docs/models.md) for the fields a recorded piano may have: unknown fields and
    values out of range are refused."""
    doc = json.loads(text)
    assert doc.pop("format") == "org.oscairn.piano.model" and doc.pop("version") == 1
    info, source, notes = doc.pop("info"), doc.pop("source"), doc.pop("notes")
    assert re.fullmatch(r"[A-Za-z0-9._-]{1,64}", info["id"]) and 1 <= len(info["name"].encode()) <= 256
    assert set(info) <= {"id", "name", "description", "tags", "color", "revision", "parent", "hash", "origin"}
    assert source in ("hybrid", "sampled")
    assert re.fullmatch(r"[0-9a-f]{64}", notes["waveform"]) and notes["pedal"] in ("up", "down") and set(notes) == {"waveform", "pedal"}
    curves = [(doc.pop("level"), -24, 24), (doc["tuning"].pop("stretch"), -100, 100)]
    damper = doc.pop("damper", {})
    if damper:
        curves.append((damper.pop("time"), 0.01, 10))
    assert not doc.pop("tuning") and not damper and not doc, doc
    for points, lo, hi in curves:
        assert 1 <= len(points) <= 12 and all(lo <= v <= hi and 0 <= k <= 127 for k, v in points)
        assert all(a[0] < b[0] for a, b in zip(points, points[1:]))


class Piano(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        for i, name in enumerate(("low soft", "low", "high", "down", "release")):
            wav(self.path("samples", name + ".wav"), tone(200 + 100 * i))
        self.tool = os.environ.get("SAMPLEPACK") or self.path("samplepack")
        if not os.environ.get("SAMPLEPACK"):  # `pack -o OUT FILE` copies the file and prints its SHA-256 as the id
            with open(self.tool, "w") as f:
                f.write("#!/bin/sh\ncp \"$4\" \"$3\"\nshasum -a 256 \"$4\"\n")
            os.chmod(self.tool, 0o755)

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def convert(self, sfz=PIANO, out="out.olib", **options):
        with open(self.path("Test Grand.sfz"), "w") as f:
            f.write(sfz)
        packs = pcm.Packs(self.tool, self.path("cache"), verify=bool(os.environ.get("SAMPLEPACK")))
        res = piano_sfz.convert_sfz(self.path("Test Grand.sfz"), self.path(out), packs, **options)
        manifest, files = oscairn.read_archive(res["archive"])
        self.packs = {src: sid for sid, src in packs.source.items()}
        owf = next(b for n, b in files.items() if n.startswith(oscairn.WAVEFORMS))
        return res, manifest, files, read_banks(owf)

    def sid(self, name):
        return self.packs[self.path("samples", name)]

    def test_velocity_layers_and_key_zones(self):
        _, _, _, banks = self.convert()
        got = {(b["lo"], b["hi"], b["vlo"], b["vhi"]): b for b in banks}
        self.assertEqual({k: (b["root"], b["sample"]) for k, b in got.items()},
                         {(21, 59, 1, 63): (48, self.sid("low soft.wav")), (60, 108, 1, 63): (72, self.sid("high.wav")),
                          (21, 59, 64, 127): (48, self.sid("low.wav")), (60, 108, 64, 127): (72, self.sid("high.wav"))})
        self.assertEqual((got[21, 59, 1, 63]["tune"], got[21, 59, 64, 127]["pan"]), (-1200, -2000))
        # the default velocity curve at the layer's top velocity: 40 log10(63 / 127) = -12.18 dB, and the group's -6
        self.assertEqual([got[21, 59, v, w]["level"] for v, w in ((1, 63), (64, 127))], [-1818, 0])

    def test_the_library_holds_the_model_its_key_map_and_each_sample_once(self):
        res, manifest, files, banks = self.convert()
        item = manifest["parts"][0]["items"][0]
        text = files[item["path"] + "/model.json"]
        read_model(text)
        doc = json.loads(text)
        self.assertEqual((item["kind"], item["id"], item["name"]), ("org.oscairn.piano.model", doc["info"]["id"], "Test Grand"))
        self.assertRegex(item["path"], r"^Items/org\.oscairn\.piano\.model/[^/]+\.opiano-model$")
        self.assertEqual(doc["info"]["hash"], oscairn.content_hash(doc, "/nowhere"))
        self.assertEqual((doc["source"], doc["notes"]["pedal"]), ("hybrid", "up"))
        self.assertEqual(doc["level"], [[60, 0.0]])  # not the built-in piano's levels and stretch on top of the recordings' own
        self.assertEqual(doc["tuning"], {"stretch": [[60, 0.0]]})
        owf = files[f"{oscairn.WAVEFORMS}{doc['notes']['waveform']}.owf"]
        self.assertEqual(hashlib.sha256(b"oscairn-waveform-1\0" + owf[16:]).hexdigest(), doc["notes"]["waveform"])
        self.assertEqual({n for n in files if n.startswith(oscairn.SAMPLES)}, {f"{oscairn.SAMPLES}{b['sample']}.osp" for b in banks})
        self.assertEqual((res["regions"], res["samples"], res["sample_bytes"]), (4, 3, 3 * 1200))
        self.assertEqual([p["id"] for p in manifest["dependencies"]["packages"]], ["org.oscairn.piano", "org.oscairn.sample-types"])

    def test_what_a_model_cannot_hold_is_left_out_and_counted(self):
        res = self.convert()[0]
        self.assertEqual(res["left_out"], {"release sample": 1, "pedal-down layer": 1})
        self.assertEqual(res["ignored"], {"group": 2, "off_by": 2})
        self.assertEqual(set(self.packs), {self.path("samples", n) for n in ("low soft.wav", "low.wav", "high.wav")})

    def test_the_pedal_down_layer(self):
        res, manifest, files, banks = self.convert(pedal="down")
        self.assertEqual([(b["lo"], b["hi"], b["sample"]) for b in banks], [(21, 108, self.sid("down.wav"))])
        read_model(files[manifest["parts"][0]["items"][0]["path"] + "/model.json"])
        self.assertEqual((res["model"]["source"], res["model"]["notes"]["pedal"]), ("sampled", "down"))
        self.assertEqual(res["left_out"], {"release sample": 1, "pedal-up layer": 4})
        with self.assertRaisesRegex(ValueError, "no pedal-down layer"):
            self.convert("<region> sample=samples/low.wav", pedal="down")

    def test_the_same_piano_gives_the_same_bytes(self):
        a, b = self.convert()[0], self.convert(out="again.olib")[0]
        with open(a["archive"], "rb") as f, open(b["archive"], "rb") as g:
            self.assertEqual(f.read(), g.read())

    def test_release_times_become_the_dampers(self):
        res = self.convert()[0]  # t seconds to e^-9 are t * ln(1000) / 9 to -60 dB; the first region of a key says
        self.assertEqual(res["model"]["damper"]["time"], [[40.0, 0.6908], [84.0, 0.6908]])
        self.assertNotIn("damper", self.convert("<region> sample=samples/low.wav")[0]["model"])
        many = [{"keys": (k, k), "ampeg_release": str(1 / k)} for k in range(21, 109)]
        points = piano_sfz.damper_time(many)
        self.assertEqual((len(points), points[0][0], points[-1][0]), (12, 21, 108))

    def test_one_recording_a_note(self):
        res, _, _, banks = self.convert("""<control> set_cc20=100
<region> sample=samples/low.wav seq_length=2 seq_position=1
<region> sample=samples/high.wav seq_length=2 seq_position=2
<region> sample=samples/high.wav pan=100
<region> sample=samples/high.wav locc67=64
<region> sample=samples/down.wav on_locc64=64 on_hicc64=127
<region> sample=samples/down.wav hikey=-1
<region> sample=*silence
<region> sample=samples/down.wav locc20=101""")
        self.assertEqual([b["sample"] for b in banks], [self.sid("low.wav")])
        self.assertEqual(res["left_out"], {"round robin": 1, "same keys and velocities as an earlier region": 1, "needs another controller": 2,
                                           "not played by a key": 2, "no recording": 1})

    def test_loops_and_limits(self):
        wav(self.path("samples", "loop.wav"), tone(300), loop=(100, 299))
        sfz = "<region> sample=samples/loop.wav pitch_keycenter=sample"
        fields = ("root", "loop", "start", "end", "ls", "le")
        for more, want in (("", (65, 1, 0, 0, 100, 300)), (" loop_mode=no_loop", (65, 0, 0, 0, 0, 0)),
                           (" loop_mode=loop_sustain loop_start=50 loop_end=199 offset=10 end=399", (65, 1, 10, 400, 50, 200)),
                           (" loop_end=5000 end=5000", (65, 1, 0, 0, 100, 600))):
            with self.subTest(more):
                self.assertEqual(tuple(self.convert(sfz + more)[3][0][f] for f in fields), want)

    def test_deep_recordings_are_narrowed_to_16_bits(self):
        src, want = self.path("samples", "deep.wav"), [256 + i % 256 for i in range(600)]

        def narrowed(samples):
            wav(src, samples, bits=24)
            out = piano_sfz.to_16_bit(src, piano_sfz._header(src), self.dir)
            info = piano_sfz._header(out)
            self.assertEqual((info["bits"], info["frames"]), (16, 600))
            with open(out, "rb") as f:
                return list(struct.unpack("<600h", f.read()[44:]))
        self.assertEqual(narrowed(want), want)  # exact at 16 bits: nothing to dither
        got = narrowed([bytes([i % 251, i % 256, 1]) for i in range(600)])
        self.assertNotEqual(got, want)
        self.assertLessEqual(max(abs(g - w) for g, w in zip(got, want)), 2)
        self.assertEqual(got, narrowed([bytes([i % 251, i % 256, 1]) for i in range(600)]))
        self.convert("<region> sample=samples/deep.wav")

    def test_includes_defines_and_inherited_levels(self):
        with open(self.path("zone.inc"), "w") as f:
            f.write("<region> sample=samples/$FILE.wav key=$KEY // a comment\n")
        _, _, _, banks = self.convert("""<global> volume=-3 tune=5 <master> tune=7 <group> pan=10
#define $FILE low
#define $KEY 60
#include "zone.inc"
#define $KEY 61
// #include "missing.inc"
#include "zone.inc"
<master> <region> sample=samples/high.wav key=62""")
        self.assertEqual([(b["lo"], b["hi"], b["root"], b["level"], b["tune"], b["pan"]) for b in banks],
                         [(60, 60, 60, -300, 700, 1000), (61, 61, 61, -300, 700, 1000), (62, 62, 62, -300, 500, 0)])

    def test_a_piano_oscairn_piano_would_refuse_is_not_written(self):
        with mock.patch.object(piano_sfz, "MAX_SAMPLE_BYTES", 3 * 1200 - 1), self.assertRaisesRegex(ValueError, "MiB decoded"):
            self.convert()
        for sfz in ("", "<region> sample=samples/release.wav trigger=release"):
            with self.assertRaisesRegex(ValueError, "no region is played"):
                self.convert(sfz)
        with self.assertRaises(FileNotFoundError):
            self.convert("<region> sample=samples/missing.wav")
        self.assertFalse(os.path.exists(self.path("out.olib")))

    def test_command_line(self):
        with open(self.path("Upright.sfz"), "w") as f:
            f.write(PIANO)
        args = ["-o", self.path("cli.olib"), "--samplepack", self.tool, "--package-cache", self.path("cache")]
        with redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(cli.main(["piano-sfz", self.path("Upright.sfz"), *args]), 0)
        self.assertIn("hybrid piano, 4 regions, 3 samples", printed.getvalue())
        self.assertIn("left out: release sample (1 regions)", printed.getvalue())
        self.assertEqual(oscairn.read_archive(self.path("cli.olib"))[0]["name"], "Upright")
        with self.assertRaisesRegex(SystemExit, "cannot convert"):
            cli.main(["piano-sfz", self.path("missing.sfz"), *args])


class Keys(unittest.TestCase):
    def test_names_and_numbers(self):
        self.assertEqual([piano_sfz.key_number(k) for k in ("c4", "A0", "f#3", "eb5", "c-1", "108", "-1")], [60, 21, 54, 75, 0, 108, -1])
        self.assertEqual(waves.parse_sfz("<global> a=1 <group> b=2 <region> c=3 <global> <region> d=4")[1], [{"a": "1", "b": "2", "c": "3"}, {"d": "4"}])


if __name__ == "__main__":
    unittest.main()
