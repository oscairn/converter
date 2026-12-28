"""Tests for Hauptwerk (.Organ_Hauptwerk_xml) -> org.oscairn.classical-organ 0.6.0."""
import contextlib
import hashlib
import io
import json
import os
import struct
import tempfile
import unittest

from perfconv import cli, oscairn, plugins as plugin_catalog
from perfconv.sources.grandorgue import convert as go_convert
from perfconv.sources.hauptwerk import convert as hw_convert, xml_parser


def _plugins():
    return plugin_catalog.Plugins(versions={
        plugin_catalog.CLASSICAL_ORGAN_PLUGIN_ID: "0.6.0",
    })


def _make_wav(frames: int = 1000, rate: int = 48000, channels: int = 1,
              loops: tuple[tuple[int, int], ...] = (), cues: tuple[int, ...] = ()) -> bytes:
    """Build a valid 16-bit PCM RIFF/WAVE with optional ``smpl`` loops and ``cue `` markers."""
    bits = 16
    block_align = channels * (bits // 8)
    byte_rate = rate * block_align
    fmt_body = struct.pack("<HHIIHH", 1, channels, rate, byte_rate, block_align, bits)
    data_body = struct.pack(f"<{frames * channels}h", *([0] * (frames * channels)))

    chunks = [b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body]
    chunks.append(b"data" + struct.pack("<I", len(data_body)) + data_body)

    if loops:
        smpl_hdr = struct.pack("<9I", 0, 0, 0, 60, 0, 0, 0, len(loops), 0)
        smpl_loops = b"".join(struct.pack("<6I", idx, 0, s, e, 0, 0) for idx, (s, e) in enumerate(loops))
        smpl_body = smpl_hdr + smpl_loops
        chunks.append(b"smpl" + struct.pack("<I", len(smpl_body)) + smpl_body)

    if cues:
        cue_hdr = struct.pack("<I", len(cues))
        cue_pts = b"".join(
            struct.pack("<II4sIII", idx + 1, pos, b"data", 0, 0, pos)
            for idx, pos in enumerate(cues)
        )
        cue_body = cue_hdr + cue_pts
        chunks.append(b"cue " + struct.pack("<I", len(cue_body)) + cue_body)

    payload = b"WAVE" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


def _synthetic_hauptwerk_xml() -> str:
    return """\
<?xml version="1.0" encoding="utf-8"?>
<Hauptwerk>
  <ObjectList ObjectType="Organ">
    <Organ>
      <Name>St. Martin Baroque Organ</Name>
      <ChurchName>St. Martin Test Church</ChurchName>
      <OrganBuilder>Synthetic Organ Builder</OrganBuilder>
      <RecordingDetails>48 kHz Synthetic</RecordingDetails>
      <PitchTuning>5.5</PitchTuning>
      <Gain>-1.0</Gain>
    </Organ>
  </ObjectList>
  <ObjectList ObjectType="Enclosure">
    <Enclosure>
      <EnclosureID>1</EnclosureID>
      <Name>Swell Box</Name>
      <MinimumAmplitudeLevel>25</MinimumAmplitudeLevel>
    </Enclosure>
  </ObjectList>
  <ObjectList ObjectType="Tremulant">
    <Tremulant>
      <TremulantID>1</TremulantID>
      <Name>Swell Tremulant</Name>
      <PeriodMS>200</PeriodMS>
      <AmpModDepth>12</AmpModDepth>
      <TremulantType>Synth</TremulantType>
      <DefaultEngaged>N</DefaultEngaged>
    </Tremulant>
  </ObjectList>
  <ObjectList ObjectType="WindchestGroup">
    <WindchestGroup>
      <WindchestGroupID>1</WindchestGroupID>
      <Name>Great Chest</Name>
    </WindchestGroup>
    <WindchestGroup>
      <WindchestGroupID>2</WindchestGroupID>
      <Name>Swell Chest</Name>
      <EnclosureID>1</EnclosureID>
      <TremulantID>1</TremulantID>
    </WindchestGroup>
  </ObjectList>
  <ObjectList ObjectType="Division">
    <Division>
      <DivisionID>1</DivisionID>
      <Name>Pedal</Name>
      <IsPedal>Y</IsPedal>
      <FirstMidiNoteNumber>36</FirstMidiNoteNumber>
      <NumberOfKeys>32</NumberOfKeys>
    </Division>
    <Division>
      <DivisionID>2</DivisionID>
      <Name>Great</Name>
      <FirstMidiNoteNumber>36</FirstMidiNoteNumber>
      <NumberOfKeys>61</NumberOfKeys>
    </Division>
    <Division>
      <DivisionID>3</DivisionID>
      <Name>Swell</Name>
      <FirstMidiNoteNumber>36</FirstMidiNoteNumber>
      <NumberOfKeys>61</NumberOfKeys>
    </Division>
  </ObjectList>
  <ObjectList ObjectType="Rank">
    <Rank>
      <RankID>1</RankID>
      <Name>Subbass 16'</Name>
      <WindchestGroupID>1</WindchestGroupID>
      <Footage>16'</Footage>
      <Gain>-0.5</Gain>
    </Rank>
    <Rank>
      <RankID>2</RankID>
      <Name>Principal 8'</Name>
      <WindchestGroupID>1</WindchestGroupID>
      <HarmonicNumber>8</HarmonicNumber>
      <PitchTuning>2.0</PitchTuning>
    </Rank>
    <Rank>
      <RankID>3</RankID>
      <Name>Trompette 8'</Name>
      <WindchestGroupID>2</WindchestGroupID>
      <Footage>8</Footage>
    </Rank>
  </ObjectList>
  <ObjectList ObjectType="Pipe">
    <Pipe>
      <PipeID>101</PipeID>
      <RankID>1</RankID>
      <NormalMIDINoteNumber>36</NormalMIDINoteNumber>
      <Gain>-1.0</Gain>
    </Pipe>
    <Pipe>
      <PipeID>201</PipeID>
      <RankID>2</RankID>
      <NormalMIDINoteNumber>60</NormalMIDINoteNumber>
      <PitchTuning>-3.0</PitchTuning>
    </Pipe>
    <Pipe>
      <PipeID>202</PipeID>
      <RankID>2</RankID>
      <NormalMIDINoteNumber>61</NormalMIDINoteNumber>
    </Pipe>
    <Pipe>
      <PipeID>301</PipeID>
      <RankID>3</RankID>
      <NormalMIDINoteNumber>60</NormalMIDINoteNumber>
    </Pipe>
  </ObjectList>
  <ObjectList ObjectType="Sample">
    <Sample>
      <SampleID>1</SampleID>
      <PipeID>101</PipeID>
      <Path>pipes/subbass_36.wav</Path>
      <SampleType>Attack</SampleType>
    </Sample>
    <Sample>
      <SampleID>2</SampleID>
      <PipeID>201</PipeID>
      <Path>pipes/prin_60.wav</Path>
      <SampleType>Attack</SampleType>
      <LoopStart>100</LoopStart>
      <LoopEnd>700</LoopEnd>
    </Sample>
    <Sample>
      <SampleID>3</SampleID>
      <PipeID>201</PipeID>
      <Path>pipes/prin_60_fast.wav</Path>
      <SampleType>Attack</SampleType>
      <MaxTimeSinceLastReleaseMS>250</MaxTimeSinceLastReleaseMS>
    </Sample>
    <Sample>
      <SampleID>4</SampleID>
      <PipeID>201</PipeID>
      <Path>pipes/prin_60_rel_short.wav</Path>
      <SampleType>Release</SampleType>
      <MaxKeyPressTimeMS>350</MaxKeyPressTimeMS>
    </Sample>
    <Sample>
      <SampleID>5</SampleID>
      <PipeID>201</PipeID>
      <Path>pipes/prin_60_rel_long.wav</Path>
      <SampleType>Release</SampleType>
    </Sample>
    <Sample>
      <SampleID>6</SampleID>
      <PipeID>202</PipeID>
      <Path>pipes/prin_61.wav</Path>
      <SampleType>Attack</SampleType>
    </Sample>
    <Sample>
      <SampleID>7</SampleID>
      <PipeID>301</PipeID>
      <Path>pipes/tromp_60.wav</Path>
      <SampleType>Attack</SampleType>
    </Sample>
  </ObjectList>
  <ObjectList ObjectType="Stop">
    <Stop>
      <StopID>1</StopID>
      <DivisionID>1</DivisionID>
      <Name>Subbass 16'</Name>
      <DefaultEngaged>Y</DefaultEngaged>
    </Stop>
    <Stop>
      <StopID>2</StopID>
      <DivisionID>2</DivisionID>
      <Name>Principal 8'</Name>
      <DefaultEngaged>Y</DefaultEngaged>
    </Stop>
    <Stop>
      <StopID>3</StopID>
      <DivisionID>2</DivisionID>
      <Name>Octave 4' (Borrowed)</Name>
      <DefaultEngaged>N</DefaultEngaged>
    </Stop>
    <Stop>
      <StopID>4</StopID>
      <DivisionID>3</DivisionID>
      <Name>Trompette 8'</Name>
      <DefaultEngaged>N</DefaultEngaged>
    </Stop>
  </ObjectList>
  <ObjectList ObjectType="StopRank">
    <StopRank><StopID>1</StopID><RankID>1</RankID><PitchShiftSemitones>0</PitchShiftSemitones></StopRank>
    <StopRank><StopID>2</StopID><RankID>2</RankID><PitchShiftSemitones>0</PitchShiftSemitones></StopRank>
    <StopRank><StopID>3</StopID><RankID>2</RankID><PitchShiftSemitones>12</PitchShiftSemitones></StopRank>
    <StopRank><StopID>4</StopID><RankID>3</RankID><PitchShiftSemitones>0</PitchShiftSemitones></StopRank>
  </ObjectList>
  <ObjectList ObjectType="Coupler">
    <Coupler>
      <CouplerID>1</CouplerID>
      <Name>Great to Pedal</Name>
      <SourceDivisionID>1</SourceDivisionID>
      <DestinationDivisionID>2</DestinationDivisionID>
      <KeyShiftSemitones>0</KeyShiftSemitones>
      <DefaultEngaged>Y</DefaultEngaged>
    </Coupler>
    <Coupler>
      <CouplerID>2</CouplerID>
      <Name>Swell to Great 4'</Name>
      <SourceDivisionID>2</SourceDivisionID>
      <DestinationDivisionID>3</DestinationDivisionID>
      <KeyShiftSemitones>12</KeyShiftSemitones>
    </Coupler>
    <Coupler>
      <CouplerID>3</CouplerID>
      <Name>Swell Unison Off</Name>
      <SourceDivisionID>3</SourceDivisionID>
      <UnisonOff>Y</UnisonOff>
    </Coupler>
  </ObjectList>
  <ObjectList ObjectType="Combination">
    <Combination>
      <CombinationID>1</CombinationID>
      <Name>Plenum</Name>
      <Scope>General</Scope>
      <StopIDs>1, 2, 3</StopIDs>
      <CouplerIDs>1</CouplerIDs>
    </Combination>
    <Combination>
      <CombinationID>2</CombinationID>
      <Name>Swell Solo</Name>
      <Scope>General</Scope>
      <StopIDs>4</StopIDs>
      <TremulantIDs>1</TremulantIDs>
    </Combination>
    <Combination>
      <CombinationID>3</CombinationID>
      <Name>Great Div 1</Name>
      <Scope>Divisional</Scope>
      <DivisionID>2</DivisionID>
      <StopIDs>2</StopIDs>
    </Combination>
  </ObjectList>
</Hauptwerk>
"""


class HauptwerkParserTests(unittest.TestCase):
    def test_parses_full_hauptwerk_xml(self):
        organ = xml_parser.parse_hauptwerk_xml(_synthetic_hauptwerk_xml().encode("utf-8"), "st-martin.Organ_Hauptwerk_xml")
        self.assertEqual(organ.name, "St. Martin Baroque Organ")
        self.assertTrue(organ.has_pedals)
        self.assertEqual(len(organ.manuals), 3)
        self.assertEqual(organ.manuals[0].index, 0)  # Pedal mapped to manual 0
        self.assertEqual(len(organ.enclosures), 1)
        self.assertEqual(len(organ.windchests), 2)
        self.assertEqual(len(organ.tremulants), 1)
        self.assertEqual(len(organ.ranks), 3)
        self.assertAlmostEqual(organ.ranks[1].harmonic_number, 4.0)  # 16' -> 64/16 = 4
        self.assertEqual(len(organ.stops), 4)
        self.assertEqual(organ.stops[2].rank_refs[0].shift, 12)
        self.assertEqual(len(organ.couplers), 3)
        self.assertTrue(organ.couplers[2].unison_off)
        self.assertEqual(len(organ.generals), 2)
        self.assertEqual(organ.divisionals_count, 1)

        # Verify multi-attack and multi-release layers on Pipe 201 (MIDI 60)
        p60 = organ.ranks[2].pipes[0]
        self.assertEqual(p60.key, 60)
        self.assertEqual(p60.path, "pipes/prin_60.wav")
        self.assertEqual(p60.loops, [(100, 700)])
        self.assertEqual(len(p60.extra_attacks), 1)
        self.assertEqual(p60.extra_attacks[0].max_silence_ms, 250.0)
        self.assertEqual(len(p60.releases), 2)

    def test_rejects_doctype_and_bad_root(self):
        with self.assertRaises(xml_parser.HauptwerkFormatError):
            xml_parser.parse_hauptwerk_xml(b'<!DOCTYPE foo [<!ENTITY x "y">]><Hauptwerk/>')
        with self.assertRaises(xml_parser.HauptwerkFormatError):
            xml_parser.parse_hauptwerk_xml(b"<NotAnOrgan/>")


class HauptwerkConvertTests(unittest.TestCase):
    def _write_organ_fixture(self, root: str, *, with_wavs: bool = True) -> str:
        xml_path = os.path.join(root, "StMartin.Organ_Hauptwerk_xml")
        with open(xml_path, "w", encoding="utf-8") as f:
            f.write(_synthetic_hauptwerk_xml())
        if with_wavs:
            pdir = os.path.join(root, "pipes")
            os.makedirs(pdir, exist_ok=True)
            wav_map = {
                "subbass_36.wav": _make_wav(1200, loops=((100, 900),), cues=(950,)),
                "prin_60.wav": _make_wav(1000, channels=2, loops=((120, 800),), cues=(850,)),
                "prin_60_fast.wav": _make_wav(900, loops=((80, 600),)),
                "prin_60_rel_short.wav": _make_wav(400),
                "prin_60_rel_long.wav": _make_wav(800),
                "prin_61.wav": _make_wav(1000, loops=((100, 750),), cues=(820,)),
                "tromp_60.wav": _make_wav(1000, loops=((100, 750),)),
            }
            for name, blob in wav_map.items():
                with open(os.path.join(pdir, name), "wb") as wf:
                    wf.write(blob)
        return xml_path

    def test_sampled_conversion_and_oscs_v2_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = self._write_organ_fixture(tmp, with_wavs=True)
            with open(xml_path, "rb") as f:
                data = f.read()
            rep, (pdoc, pstates), sounds, assets = hw_convert.convert_organ(
                data, xml_path, _plugins(), mono=True, max_releases=2,
                bass_coupler_top=60, bass_coupler_mode="noRetrigger",
            )
            self.assertIsNone(rep.error)
            self.assertEqual(len(sounds), 1)
            model_keys = [k for k in assets if k.endswith("/model.json")]
            self.assertEqual(len(model_keys), 1)
            model_bytes = assets[model_keys[0]]
            mdoc = json.loads(model_bytes.decode("utf-8"))

            self.assertEqual(mdoc["format"], "org.oscairn.classical-organ.model")
            self.assertEqual(mdoc["version"], 1)
            self.assertEqual(mdoc["bassCouplerTop"], 60)
            self.assertEqual(mdoc["bassCouplerMode"], "noRetrigger")
            self.assertEqual([d["id"] for d in mdoc["divisions"]], ["pedal", "great", "swell"])
            self.assertEqual(len(mdoc["ranks"]), 3)
            self.assertTrue(all(r["source"] == "sampled" for r in mdoc["ranks"]))
            self.assertEqual(len(mdoc["stops"]), 4)
            self.assertEqual(len(mdoc["couplers"]), 3)
            self.assertEqual(len(mdoc["tremulants"]), 1)
            self.assertEqual(len(mdoc["enclosures"]), 1)
            self.assertEqual(len(mdoc["generals"]), 2)
            self.assertEqual(len(mdoc["generals"][0]), 4)  # 3 stops + 1 coupler

            # Verify OSCS v2 state matches model SHA-256
            ver, params, body = go_convert.decode_oscs_state(pstates["node-1"].state)
            self.assertEqual(ver, 2)
            self.assertEqual(body["model"]["sha256"], hashlib.sha256(model_bytes).hexdigest())
            self.assertEqual(params[go_convert.PARAM_BASS_SPLIT], 60.0)

    def test_modeled_fallback_and_cli_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = self._write_organ_fixture(tmp, with_wavs=False)
            out_dir = os.path.join(tmp, "out")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = cli.main([
                    "convert", "--from", "hauptwerk-xml", "--content", xml_path,
                    "--modeled", "--bass-coupler-top", "57", "--bass-coupler-mode", "lowest",
                    "--plugin-dir", tmp, "--out", out_dir,
                ])
            self.assertEqual(rc, 0, buf.getvalue())
            olib = os.path.join(out_dir, "Converted Performances.olib")
            self.assertTrue(os.path.isfile(olib))
            manifest, files = oscairn.read_archive(olib)
            model_files = [n for n in files if n.endswith("/model.json")]
            self.assertEqual(len(model_files), 1)
            mdoc = json.loads(files[model_files[0]].decode("utf-8"))
            self.assertTrue(all(r["source"] == "modeled" for r in mdoc["ranks"]))
            self.assertEqual(mdoc["bassCouplerTop"], 57)

            # Dry run works without writing files
            dry_out = os.path.join(tmp, "dry")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_dry = cli.main([
                    "convert", "--from", "hauptwerk", "--content", xml_path,
                    "--plugin-dir", tmp, "--dry-run", "--out", dry_out,
                ])
            self.assertEqual(rc_dry, 0)
            self.assertFalse(os.path.exists(dry_out))

    def test_path_traversal_refused_safely(self):
        evil_xml = """\
<Hauptwerk>
  <Organ><Name>Evil</Name></Organ>
  <Division><DivisionID>1</DivisionID><Name>Great</Name></Division>
  <Rank><RankID>1</RankID><Name>Principal 8'</Name>
    <Pipe><PipeID>1</PipeID><NormalMIDINoteNumber>60</NormalMIDINoteNumber>
      <Sample><Path>../../etc/passwd</Path></Sample>
    </Pipe>
  </Rank>
  <Stop><StopID>1</StopID><DivisionID>1</DivisionID><Name>Principal 8'</Name><RankID>1</RankID></Stop>
</Hauptwerk>
"""
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "evil.Organ_Hauptwerk_xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(evil_xml)
            rep, _, _, assets = hw_convert.convert_organ(evil_xml.encode("utf-8"), p, _plugins())
            # Refused traversal falls back to modeled rank and logs warning
            mdoc = json.loads(next(v for k, v in assets.items() if k.endswith("/model.json")).decode("utf-8"))
            self.assertEqual(mdoc["ranks"][0]["source"], "modeled")
            self.assertTrue(any("escapes organ folder" in item["note"] for item in rep.parts[0]["items"]))


if __name__ == "__main__":
    unittest.main()
