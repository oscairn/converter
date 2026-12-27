"""DecentSampler (.dspreset) pianos -> Oscairn Piano models, on synthetic recordings."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from perfconv import cli, oscairn, pcm, piano_dspreset, piano_sfz
from tests.test_piano_sfz import read_banks, read_model, tone, wav

DSPRESET = """<?xml version="1.0" encoding="UTF-8"?>
<DecentSampler minVersion="1.0.0">
  <ui width="812" height="375">
    <tab name="main">
      <labeled-knob x="40" y="75" label="Reverb" parameterName="REVERB"/>
    </tab>
  </ui>
  <effects>
    <effect type="reverb" wetLevel="0.2"/>
  </effects>
  <midi>
    <cc number="1"><binding level="ui" position="0" parameter="VALUE"/></cc>
  </midi>
  <groups release="0.8" ampVelTrack="1.0">
    <group name="Soft" hiVel="63" volume="-6dB" loCC64="0" hiCC64="63">
      <effects><effect type="lowpass" frequency="8000"/></effects>
      <sample path="samples/low soft.wav" loNote="A0" hiNote="59" rootNote="48" tuning="-0.12"/>
      <sample path="samples/high.wav" loNote="60" hiNote="108" rootNote="C5"/>
    </group>
    <group name="Loud" loVel="64" loCC64="0" hiCC64="63" attack="0.005">
      <sample path="samples/low.wav" loNote="21" hiNote="59" rootNote="48" pan="-20" volume="0.5"/>
      <sample path="samples/high.wav" loNote="60" hiNote="108" rootNote="72" release="0.35"/>
    </group>
    <group name="Pedal Down" loCC64="64" hiCC64="127">
      <sample path="samples/down.wav" loNote="21" hiNote="108" rootNote="60"/>
    </group>
    <group name="Release" trigger="release">
      <sample path="samples/release.wav" loNote="21" hiNote="108" rootNote="60"/>
    </group>
    <group name="Disabled" enabled="false">
      <sample path="samples/low.wav" loNote="21" hiNote="108" rootNote="60"/>
    </group>
  </groups>
</DecentSampler>
"""


class DecentSamplerPiano(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        for i, name in enumerate(("low soft", "low", "high", "down", "release")):
            wav(self.path("samples", name + ".wav"), tone(200 + 100 * i))
        self.tool = os.environ.get("SAMPLEPACK") or self.path("samplepack")
        if not os.environ.get("SAMPLEPACK"):
            with open(self.tool, "w") as f:
                f.write("#!/bin/sh\ncp \"$4\" \"$3\"\nshasum -a 256 \"$4\"\n")
            os.chmod(self.tool, 0o755)

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def convert(self, xml=DSPRESET, out="out.olib", **options):
        src = self.path("Felt Piano.dspreset")
        with open(src, "w", encoding="utf-8") as f:
            f.write(xml)
        packs = pcm.Packs(self.tool, self.path("cache"), verify=bool(os.environ.get("SAMPLEPACK")))
        res = piano_dspreset.convert_dspreset(src, self.path(out), packs, **options)
        manifest, files = oscairn.read_archive(res["archive"])
        self.packs = {p: sid for sid, p in packs.source.items()}
        owf = next(b for n, b in files.items() if n.startswith(oscairn.WAVEFORMS))
        return res, manifest, files, read_banks(owf)

    def sid(self, name):
        return self.packs[self.path("samples", name)]

    def test_velocity_layers_tuning_volume_and_pan(self):
        _, _, _, banks = self.convert()
        got = {(b["lo"], b["hi"], b["vlo"], b["vhi"]): b for b in banks}
        self.assertEqual({k: (b["root"], b["sample"]) for k, b in got.items()},
                         {(21, 59, 1, 63): (48, self.sid("low soft.wav")),
                          (60, 108, 1, 63): (72, self.sid("high.wav")),
                          (21, 59, 64, 127): (48, self.sid("low.wav")),
                          (60, 108, 64, 127): (72, self.sid("high.wav"))})
        self.assertEqual((got[21, 59, 1, 63]["transpose"], got[21, 59, 1, 63]["tune"]), (0, -1200))
        self.assertEqual(got[21, 59, 64, 127]["pan"], -2000)
        # Soft layer: -6 dB + 40*log10(63/127) = -18.18 dB; Loud low: linear 0.5 = -6.02 dB
        self.assertEqual(got[21, 59, 1, 63]["level"], -1818)
        self.assertEqual(got[21, 59, 64, 127]["level"], -602)
        self.assertEqual(got[60, 108, 64, 127]["level"], 0)

    def test_archive_schema_and_deduplication(self):
        res, manifest, files, banks = self.convert()
        item = manifest["parts"][0]["items"][0]
        text = files[item["path"] + "/model.json"]
        read_model(text)
        doc = json.loads(text)
        self.assertEqual((item["kind"], item["id"], item["name"]),
                         ("org.oscairn.piano.model", doc["info"]["id"], "Felt Piano"))
        self.assertEqual(doc["info"]["tags"], ["Piano", "DecentSampler"])
        self.assertEqual((doc["source"], doc["notes"]["pedal"]), ("hybrid", "up"))
        self.assertEqual(doc["damper"]["time"], [[40.0, 0.8], [84.0, 0.8]])
        owf = files[f"{oscairn.WAVEFORMS}{doc['notes']['waveform']}.owf"]
        self.assertEqual(hashlib.sha256(b"oscairn-waveform-1\0" + owf[16:]).hexdigest(), doc["notes"]["waveform"])
        self.assertEqual({n for n in files if n.startswith(oscairn.SAMPLES)},
                         {f"{oscairn.SAMPLES}{b['sample']}.osp" for b in banks})
        self.assertEqual((res["regions"], res["samples"], res["sample_bytes"]), (4, 3, 3 * 1200))
        self.assertEqual(res["left_out"], {"pedal-down layer": 1, "release sample": 1, "disabled group": 1})
        self.assertEqual(res["ignored"], {"attack": 2})

    def test_pedal_down_layer(self):
        res, manifest, files, banks = self.convert(pedal="down")
        self.assertEqual([(b["lo"], b["hi"], b["sample"]) for b in banks], [(21, 108, self.sid("down.wav"))])
        read_model(files[manifest["parts"][0]["items"][0]["path"] + "/model.json"])
        self.assertEqual((res["model"]["source"], res["model"]["notes"]["pedal"]), ("sampled", "down"))
        self.assertEqual(res["left_out"], {"pedal-up layer": 4, "release sample": 1, "disabled group": 1})
        with self.assertRaisesRegex(ValueError, "no pedal-down layer"):
            self.convert('<DecentSampler><groups><group><sample path="samples/low.wav"/></group></groups></DecentSampler>',
                         pedal="down")

    def test_semitone_tuning_and_additive_inheritance(self):
        xml = """<DecentSampler>
          <groups volume="-3dB" tuning="1.0">
            <group volume="-3dB" tuning="0.25">
              <sample path="samples/low.wav" loNote="60" hiNote="60" tuning="0.10"/>
            </group>
          </groups>
        </DecentSampler>"""
        _, _, _, banks = self.convert(xml)
        self.assertEqual((banks[0]["root"], banks[0]["transpose"], banks[0]["tune"], banks[0]["level"]),
                         (60, 1, 3500, -600))

    def test_loops_round_robin_and_limits(self):
        wav(self.path("samples", "loop.wav"), tone(300), loop=(100, 299))
        xml = """<DecentSampler><groups><group>
          <sample path="samples/loop.wav" loNote="48" hiNote="72" rootNote="60" start="10" end="400" loopEnabled="true" loopStart="50" loopEnd="200" seqPosition="1"/>
          <sample path="samples/high.wav" loNote="48" hiNote="72" rootNote="60" seqPosition="2"/>
          <sample path="samples/high.wav" loNote="48" hiNote="72" rootNote="60"/>
          <sample path="" loNote="48" hiNote="72"/>
        </group></groups></DecentSampler>"""
        res, _, _, banks = self.convert(xml)
        self.assertEqual(len(banks), 1)
        b = banks[0]
        self.assertEqual((b["loop"], b["start"], b["end"], b["ls"], b["le"]), (1, 10, 400, 50, 200))
        self.assertEqual(res["left_out"], {"round robin": 1, "same keys and velocities as an earlier region": 1, "no recording": 1})

    def test_determinism_and_error_cases(self):
        a, b = self.convert()[0], self.convert(out="again.olib")[0]
        with open(a["archive"], "rb") as f, open(b["archive"], "rb") as g:
            self.assertEqual(f.read(), g.read())

        with mock.patch.object(piano_sfz, "MAX_SAMPLE_BYTES", 3 * 1200 - 1), self.assertRaisesRegex(ValueError, "MiB decoded"):
            self.convert()
        with self.assertRaisesRegex(ValueError, "invalid DecentSampler XML"):
            self.convert("<DecentSampler><broken>")
        with self.assertRaisesRegex(ValueError, "expected <DecentSampler>"):
            self.convert("<Other/>")

    def test_cli_autodetection(self):
        src = self.path("Upright.dspreset")
        with open(src, "w", encoding="utf-8") as f:
            f.write(DSPRESET)
        args = ["-o", self.path("cli.olib"), "--samplepack", self.tool, "--package-cache", self.path("cache")]
        with redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(cli.main(["piano", src, *args]), 0)
        self.assertIn("hybrid piano, 4 regions, 3 samples", printed.getvalue())
        self.assertEqual(oscairn.read_archive(self.path("cli.olib"))[0]["name"], "Upright")
        # piano-sfz also auto-detects .dspreset seamlessly
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["piano-sfz", src, "-o", self.path("cli2.olib"), *args[2:]]), 0)
        with open(self.path("cli.olib"), "rb") as f, open(self.path("cli2.olib"), "rb") as g:
            self.assertEqual(f.read(), g.read())


if __name__ == "__main__":
    unittest.main()
