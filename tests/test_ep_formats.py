"""Open-format electric piano libraries (.sfz, .dspreset, .sf2) -> Oscairn EP (.oep-model) tests."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
import re
import struct
import tempfile
import unittest
from unittest import mock

from perfconv import cli, oscairn, pcm
from perfconv.sources import ep as ep_source
from tests.test_piano_sf2 import build_sf2
from tests.test_piano_sfz import read_banks, tone, wav

SFZ_EP = """
<control> default_path=samples/
<global> ampeg_release=0.25 amp_veltrack=100
<group> hivel=63 volume=-4
<region> sample=tine_low_soft.wav lokey=28 hikey=59 pitch_keycenter=48 tune=-5
<region> sample=tine_high.wav lokey=60 hikey=100 pitch_keycenter=72
<group> lovel=64
<region> sample=tine_low_hard.wav lokey=28 hikey=59 pitch_keycenter=48 pan=-15
<region> sample=tine_high.wav lokey=60 hikey=100 pitch_keycenter=72 ampeg_release=0.15
<group> trigger=release
<region> sample=release.wav lokey=28 hikey=100 pitch_keycenter=60
"""

DSPRESET_EP = """<?xml version="1.0" encoding="UTF-8"?>
<DecentSampler>
  <ui width="812" height="375"/>
  <groups attack="0.001" release="0.18">
    <group loVel="1" hiVel="63" volume="-3dB">
      <sample path="samples/tine_low_soft.wav" loNote="28" hiNote="59" rootNote="48"/>
      <sample path="samples/tine_high.wav" loNote="60" hiNote="100" rootNote="72" tuning="0.1"/>
    </group>
    <group loVel="64" hiVel="127">
      <sample path="samples/tine_low_hard.wav" loNote="28" hiNote="59" rootNote="48"/>
      <sample path="samples/tine_high.wav" loNote="60" hiNote="100" rootNote="72"/>
    </group>
    <group trigger="release">
      <sample path="samples/release.wav" loNote="28" hiNote="100" rootNote="60"/>
    </group>
  </groups>
</DecentSampler>
"""


def read_ep_model(text):
    """Validates an `org.oscairn.ep.model` document against `oscairn-ep`'s `crates/ep-clap/src/item.rs` schema."""
    doc = json.loads(text)
    assert doc.pop("format") == "org.oscairn.ep.model"
    assert doc.pop("version") == 1
    info = doc.pop("info")
    assert re.fullmatch(r"[A-Za-z0-9._-]{1,64}", info["id"])
    assert 1 <= len(info["name"].encode()) <= 256
    fits = info.pop("fits")
    assert set(fits) == {"type"} and fits["type"] in (0, 1, 2)
    assert set(info) <= {"id", "name", "description", "tags", "color", "revision", "parent", "hash", "origin"}
    source = doc.pop("source")
    assert source in ("sampled", "hybrid")
    notes = doc.pop("notes")
    assert set(notes) <= {"waveform", "level"} and "waveform" in notes
    assert re.fullmatch(r"[0-9a-f]{64}", notes["waveform"])
    if "level" in notes:
        assert 0.0 <= notes["level"] <= 4.0
    if "damper" in doc:
        damper = doc.pop("damper")
        assert isinstance(damper, (int, float)) and 0.01 <= damper <= 5.0
    assert not doc, f"unexpected fields in EP model: {doc}"


class EpFormats(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        for i, name in enumerate(("tine_low_soft", "tine_low_hard", "tine_high", "release")):
            wav(self.path("samples", name + ".wav"), tone(220 + 110 * i))
        self.tool = os.environ.get("SAMPLEPACK") or self.path("samplepack")
        if not os.environ.get("SAMPLEPACK"):
            with open(self.tool, "w") as f:
                f.write("#!/bin/sh\ncp \"$4\" \"$3\"\nshasum -a 256 \"$4\"\n")
            os.chmod(self.tool, 0o755)

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def packs(self):
        return pcm.Packs(self.tool, self.path("cache"), verify=bool(os.environ.get("SAMPLEPACK")))

    def _write_sf2(self, filename="VintageEP.sf2"):
        p = self.path(filename)
        samples = [
            {"name": "LoTine", "pcm": tone(220, 400), "orig_pitch": 48},
            {"name": "HiTine", "pcm": tone(440, 400), "orig_pitch": 72},
            {"name": "ReedL", "pcm": tone(330, 400), "orig_pitch": 60, "link": 3, "type": 4},
            {"name": "ReedR", "pcm": tone(331, 400), "orig_pitch": 60, "link": 2, "type": 2},
        ]
        instruments = [
            {"name": "TineInst", "zones": [
                [(43, 28 | (59 << 8)), (44, 1 | (127 << 8)), (38, -1800), (53, 0)],
                [(43, 60 | (100 << 8)), (44, 1 | (127 << 8)), (38, -1800), (53, 1)],
            ]},
            {"name": "ReedInst", "zones": [
                [(43, 36 | (96 << 8)), (44, 1 | (127 << 8)), (38, -2400), (53, 2)],
                [(43, 36 | (96 << 8)), (44, 1 | (127 << 8)), (38, -2400), (53, 3)],
            ]},
        ]
        presets = [
            {"name": "Suitcase 73", "bank": 0, "preset": 4, "zones": [[(41, 0)]]},
            {"name": "Wurli 200A", "bank": 0, "preset": 5, "zones": [[(41, 1)]]},
        ]
        with open(p, "wb") as f:
            f.write(build_sf2(name="Vintage EP Bank", samples=samples, instruments=instruments, presets=presets))
        return p

    def test_sfz_to_oep_model_kinds_and_modes(self):
        sfz_path = self.path("Suitcase 73.sfz")
        with open(sfz_path, "w") as f:
            f.write(SFZ_EP)
        for kind, expected_type in (("tine", 0), ("reed", 1), ("clavinet", 2)):
            for mode in ("sampled", "hybrid"):
                with self.subTest(kind=kind, mode=mode):
                    out = self.path(f"{kind}_{mode}.olib")
                    res = ep_source.convert_ep(sfz_path, out, self.packs(), kind=kind, mode=mode)
                    manifest, files = oscairn.read_archive(res["archive"])
                    item = manifest["parts"][0]["items"][0]
                    self.assertEqual(item["kind"], "org.oscairn.ep.model")
                    self.assertRegex(item["path"], r"^Items/org\.oscairn\.ep\.model/[^/]+\.oep-model$")
                    text = files[item["path"] + "/model.json"]
                    read_ep_model(text)
                    doc = json.loads(text)
                    self.assertEqual(doc["info"]["fits"]["type"], expected_type)
                    self.assertEqual(doc["source"], mode)
                    self.assertEqual(doc["info"]["hash"], oscairn.content_hash(doc, "/nowhere"))
                    owf = files[f"{oscairn.WAVEFORMS}{doc['notes']['waveform']}.owf"]
                    self.assertEqual(hashlib.sha256(b"oscairn-waveform-1\0" + owf[16:]).hexdigest(), doc["notes"]["waveform"])
                    banks = read_banks(owf)
                    self.assertEqual(len(banks), 4)
                    self.assertEqual(res["regions"], 4)
                    self.assertEqual(res["samples"], 3)
                    self.assertEqual(res["left_out"], {"release sample": 1})
                    self.assertEqual([p["id"] for p in manifest["dependencies"]["packages"]],
                                     ["org.oscairn.ep", "org.oscairn.sample-types"])

    def test_dspreset_to_oep_model(self):
        ds_path = self.path("Clav D6.dspreset")
        with open(ds_path, "w") as f:
            f.write(DSPRESET_EP)
        res = ep_source.convert_ep(ds_path, self.path("clav.olib"), self.packs(), kind="clavinet", mode="hybrid")
        manifest, files = oscairn.read_archive(res["archive"])
        item = manifest["parts"][0]["items"][0]
        text = files[item["path"] + "/model.json"]
        read_ep_model(text)
        doc = json.loads(text)
        self.assertEqual(doc["info"]["fits"]["type"], 2)
        self.assertEqual(doc["source"], "hybrid")
        self.assertAlmostEqual(doc["damper"], 0.18, places=4)
        self.assertEqual(res["regions"], 4)
        self.assertEqual(res["samples"], 3)
        self.assertEqual(res["left_out"], {"release sample": 1})

    def test_sf2_to_oep_model_with_preset_selection_and_stereo_link(self):
        sf2_path = self._write_sf2()
        res1 = ep_source.convert_ep(sf2_path, self.path("tine.olib"), self.packs(), kind="tine", preset="0:4")
        manifest1, files1 = oscairn.read_archive(res1["archive"])
        doc1 = json.loads(files1[manifest1["parts"][0]["items"][0]["path"] + "/model.json"])
        read_ep_model(json.dumps(doc1))
        self.assertEqual(doc1["info"]["fits"]["type"], 0)
        self.assertEqual(res1["regions"], 2)
        self.assertEqual(res1["samples"], 2)

        # Second preset uses stereo-linked samples -> merged into 1 stereo region
        res2 = ep_source.convert_ep(sf2_path, self.path("reed.olib"), self.packs(), kind="reed", mode="hybrid", preset="Wurli 200A")
        manifest2, files2 = oscairn.read_archive(res2["archive"])
        doc2 = json.loads(files2[manifest2["parts"][0]["items"][0]["path"] + "/model.json"])
        read_ep_model(json.dumps(doc2))
        self.assertEqual(doc2["info"]["fits"]["type"], 1)
        self.assertEqual(doc2["source"], "hybrid")
        self.assertEqual(res2["regions"], 1)
        self.assertEqual(res2["samples"], 1)

    def test_preset_flag_refused_for_non_sf2_and_unsupported_ext_refused(self):
        sfz_path = self.path("ep.sfz")
        with open(sfz_path, "w") as f:
            f.write(SFZ_EP)
        with self.assertRaisesRegex(ValueError, "--preset is only used with .sf2"):
            ep_source.convert_ep(sfz_path, self.path("bad.olib"), self.packs(), preset="0")
        with self.assertRaisesRegex(ValueError, "unsupported EP format"):
            ep_source.convert_ep(self.path("ep.wav"), self.path("bad.olib"), self.packs())

    def test_cli_ep_command_end_to_end(self):
        sfz_path = self.path("Stage73.sfz")
        with open(sfz_path, "w") as f:
            f.write(SFZ_EP)
        out_path = self.path("cli_ep.olib")
        buf = io.StringIO()
        with mock.patch("perfconv.cli._packs", lambda args: self.packs()), redirect_stdout(buf):
            rc = cli.main(["ep", sfz_path, "-o", out_path, "--kind", "reed", "--mode", "hybrid", "--name", "My Reed EP"])
        self.assertEqual(rc, 0)
        self.assertIn("hybrid reed EP", buf.getvalue())
        manifest, files = oscairn.read_archive(out_path)
        item = manifest["parts"][0]["items"][0]
        text = files[item["path"] + "/model.json"]
        read_ep_model(text)
        doc = json.loads(text)
        self.assertEqual((doc["info"]["name"], doc["info"]["fits"]["type"], doc["source"]), ("My Reed EP", 1, "hybrid"))


if __name__ == "__main__":
    unittest.main()
