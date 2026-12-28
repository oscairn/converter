"""Tests for GrandOrgue (.organ ODF) -> org.oscairn.classical-organ 0.6.0."""
import contextlib
import hashlib
import io
import json
import os
import struct
import tempfile
import unittest

from perfconv import cli, oscairn, plugins as plugin_catalog
from perfconv.sources.grandorgue import convert as go_convert, odf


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


def _synthetic_organ_odf() -> str:
    return """\
; Synthetic two-manual + pedal GrandOrgue ODF
[Organ]
ChurchName=St. Cecilia Test Organ
OrganBuilder=Oscairn Test Builder
RecordingDetails=Synthetic 48 kHz
HasPedals=Y
NumberOfManuals=2
NumberOfEnclosures=1
NumberOfWindchestGroups=2
NumberOfRanks=1
NumberOfTremulants=1
NumberOfGenerals=2
PitchTuning=7.85
Gain=-1.5

[Enclosure001]
Name=Swell Box
AmpMinimumLevel=20

[WindchestGroup001]
Name=Great Chest
NumberOfEnclosures=0
NumberOfTremulants=0

[WindchestGroup002]
Name=Swell Chest
NumberOfEnclosures=1
Enclosure001=1
NumberOfTremulants=1
Tremulant001=1

[Manual000]
Name=Pedal
FirstAccessibleKeyMIDINoteNumber=36
NumberOfLogicalKeys=32
NumberOfStops=1
Stop001=1
NumberOfCouplers=1
Coupler001=1

[Manual001]
Name=Great
FirstAccessibleKeyMIDINoteNumber=36
NumberOfLogicalKeys=61
NumberOfStops=2
Stop001=2
Stop002=3
NumberOfCouplers=2
Coupler001=2
Coupler002=3

[Manual002]
Name=Swell
FirstAccessibleKeyMIDINoteNumber=36
NumberOfLogicalKeys=61
NumberOfStops=1
Stop001=4
NumberOfCouplers=1
Coupler001=4

[Rank001]
Name=Octave 4'
FirstMidiNoteNumber=60
NumberOfLogicalPipes=2
HarmonicNumber=16
WindchestGroup=1
Gain=-1.0
Pipe001=pipes\\oct_60.wav
Pipe002=pipes\\oct_61.wav

[Stop001]
Name=Subbass 16'
DefaultToEngaged=Y
NumberOfLogicalPipes=2
FirstMidiNoteNumber=36
HarmonicNumber=4
WindchestGroup=1
Pipe001=REF:001:002:001
Pipe002=DUMMY

[Stop002]
Name=Principal 8'
DefaultToEngaged=Y
NumberOfLogicalPipes=2
FirstMidiNoteNumber=60
HarmonicNumber=8
WindchestGroup=1
Gain=0.5
PitchTuning=2.0
Pipe001=pipes/prin_60.wav
Pipe001PitchTuning=-1.5
Pipe001Gain=-0.5
Pipe001ReleaseCount=2
Pipe001Release001=pipes/prin_60_rel_short.wav
Pipe001Release001MaxKeyPressTime=150
Pipe001Release002=pipes/prin_60_rel_long.wav
Pipe001Release002MaxKeyPressTime=-1
Pipe002=pipes/prin_61.wav
Pipe002LoopCount=1
Pipe002Loop001Start=120
Pipe002Loop001End=600
Pipe002LoadRelease=N

[Stop003]
Name=Octave 4'
DefaultToEngaged=N
NumberOfRanks=1
Rank001=1

[Stop004]
Name=Oboe 8'
DefaultToEngaged=N
NumberOfLogicalPipes=2
FirstMidiNoteNumber=60
HarmonicNumber=8
WindchestGroup=2
Pipe001=pipes/oboe_60.wav
Pipe002=pipes/oboe_61.wav

[Coupler001]
Name=Great to Pedal
DestinationManual=1
DestinationKeyshift=0
DefaultToEngaged=Y

[Coupler002]
Name=Swell to Great
DestinationManual=2
DestinationKeyshift=0
DefaultToEngaged=N

[Coupler003]
Name=Great Octave 4'
DestinationManual=1
DestinationKeyshift=12
DefaultToEngaged=N

[Coupler004]
Name=Swell Unison Off
UnisonOff=Y
DefaultToEngaged=N

[Tremulant001]
Name=Swell Tremulant
TremulantType=Synth
Period=160
AmpModDepth=12
DefaultToEngaged=N

[General001]
Name=Pleno
NumberOfStops=2
StopManual001=1
StopNumber001=1
StopManual002=1
StopNumber002=2
NumberOfCouplers=1
CouplerManual001=1
CouplerNumber001=1

[General002]
Name=Solo Oboe
NumberOfStops=1
StopManual001=2
StopNumber001=1
NumberOfTremulants=1
TremulantNumber001=1

[Divisional001]
Name=Great Div 1

[Panel001]
Name=Main Console

[Switch001]
Name=Aux Switch
"""


class TestGrandOrgueOdfParser(unittest.TestCase):
    def test_parse_synthetic_odf_and_latin1_and_bom(self):
        raw = "\ufeff" + _synthetic_organ_odf()
        organ = odf.parse_odf(raw.encode("utf-8"), source_name="cecilia.organ")
        self.assertEqual(organ.name, "St. Cecilia Test Organ")
        self.assertEqual(organ.organ_builder, "Oscairn Test Builder")
        self.assertTrue(organ.has_pedals)
        self.assertEqual(len(organ.enclosures), 1)
        self.assertEqual(len(organ.windchests), 2)
        self.assertEqual([m.index for m in organ.manuals], [0, 1, 2])
        self.assertEqual(len(organ.ranks), 1)
        self.assertEqual(len(organ.stops), 4)
        self.assertEqual(len(organ.couplers), 4)
        self.assertEqual(len(organ.tremulants), 1)
        self.assertEqual(len(organ.generals), 2)
        self.assertEqual(organ.divisionals_count, 1)
        self.assertEqual(organ.panels_count, 1)
        self.assertEqual(organ.switches_count, 1)

        # ISO-8859-1 fallback (e.g. accented French manual name)
        latin_odf = "[Organ]\nChurchName=Église Saint-Sulpice\nNumberOfManuals=1\n[Manual001]\nName=Récit\nNumberOfStops=0\n"
        organ_l1 = odf.parse_odf(latin_odf.encode("latin-1"))
        self.assertEqual(organ_l1.name, "Église Saint-Sulpice")
        self.assertEqual(organ_l1.manuals[0].name, "Récit")

    def test_malformed_and_oversized_odf_refused(self):
        with self.assertRaises(odf.OdfFormatError):
            odf.parse_odf(b"[Manual001]\nName=Great\n")
        with self.assertRaises(odf.OdfFormatError):
            odf.parse_odf(b"x" * (odf.MAX_ODF_BYTES + 1))

    def test_safe_path_resolution_refuses_traversal_and_resolves_case_insensitively(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipes_dir = os.path.join(tmp, "Pipes")
            os.makedirs(pipes_dir)
            wav_path = os.path.join(pipes_dir, "Prin_60.WAV")
            with open(wav_path, "wb") as f:
                f.write(_make_wav())

            # Case-insensitive & backslash Windows path works
            resolved = odf.resolve_safe_path(tmp, r"pipes\prin_60.wav")
            self.assertTrue(os.path.samefile(resolved, wav_path))

            # Unsafe paths are refused
            for bad in ("../secret.wav", "/etc/passwd", "C:\\Windows\\a.wav", "pipes/\x00a.wav", ""):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    odf.resolve_safe_path(tmp, bad)

            # Symlink escape outside organ folder is refused
            outside = os.path.join(os.path.dirname(tmp), "outside_test_escape.wav")
            with open(outside, "wb") as f:
                f.write(_make_wav())
            self.addCleanup(lambda: os.path.exists(outside) and os.remove(outside))
            link = os.path.join(pipes_dir, "escape.wav")
            os.symlink(outside, link)
            with self.assertRaises(ValueError):
                odf.resolve_safe_path(tmp, "Pipes/escape.wav")

    def test_wav_info_parses_smpl_loops_and_cue_markers(self):
        wav = _make_wav(frames=2000, rate=48000, channels=2, loops=((200, 999),), cues=(1500,))
        info = odf.parse_wav_info(wav)
        self.assertEqual(info.rate, 48000)
        self.assertEqual(info.channels, 2)
        self.assertEqual(info.frames, 2000)
        self.assertEqual(info.loops, [(200, 1000)])  # half-open [start, end+1)
        self.assertEqual(info.cues, [1500])
        self.assertEqual(info.pcm16_bytes, 2000 * 2 * 2)

        info_mono = odf.parse_wav_info(wav, mono=True)
        self.assertEqual(info_mono.channels, 1)
        self.assertEqual(info_mono.pcm16_bytes, 2000 * 1 * 2)


class TestGrandOrgueConversion(unittest.TestCase):
    def _write_organ_fixture(self, root: str) -> str:
        pipes_dir = os.path.join(root, "pipes")
        os.makedirs(pipes_dir)
        wav_files = {
            "oct_60.wav": _make_wav(frames=1200, loops=((100, 800),), cues=(950,)),
            "oct_61.wav": _make_wav(frames=1200, loops=((100, 800),), cues=(950,)),
            "prin_60.wav": _make_wav(frames=1500, loops=((150, 900),), cues=(1200,)),
            "prin_60_rel_short.wav": _make_wav(frames=400),
            "prin_60_rel_long.wav": _make_wav(frames=800),
            "prin_61.wav": _make_wav(frames=1500, loops=((150, 900),), cues=(1200,)),
            "oboe_60.wav": _make_wav(frames=1000, loops=((80, 600),), cues=(800,)),
            "oboe_61.wav": _make_wav(frames=1000, loops=((80, 600),), cues=(800,)),
        }
        for name, blob in wav_files.items():
            with open(os.path.join(pipes_dir, name), "wb") as f:
                f.write(blob)
        odf_path = os.path.join(root, "cecilia.organ")
        with open(odf_path, "w", encoding="utf-8") as f:
            f.write(_synthetic_organ_odf())
        return odf_path

    def test_sampled_conversion_schema_0_6_0_and_oscs_v2_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            odf_path = self._write_organ_fixture(tmp)
            with open(odf_path, "rb") as f:
                data = f.read()

            # Fake samplepack packer returning deterministic ID + .osp file
            osp_dir = os.path.join(tmp, "osp")
            os.makedirs(osp_dir)

            class FakePacks:
                def record(self, wav_path):
                    with open(wav_path, "rb") as rf:
                        sid = hashlib.sha256(rf.read()).hexdigest()
                    out_osp = os.path.join(osp_dir, sid + ".osp")
                    with open(out_osp, "wb") as fh:
                        fh.write(b"OSP1" + sid.encode())
                    return sid, out_osp

            rep, (pdoc, states), sounds, assets = go_convert.convert_organ(
                data, odf_path, _plugins(),
                packs=FakePacks(),
                bass_coupler_top=60,
                bass_coupler_mode="noRetrigger",
            )
            self.assertEqual(rep.parts[0]["target"], plugin_catalog.CLASSICAL_ORGAN_PLUGIN_ID)
            self.assertEqual(len(sounds), 1)
            self.assertEqual(pdoc["nodes"][0]["plugin"]["id"], plugin_catalog.CLASSICAL_ORGAN_PLUGIN_ID)
            self.assertEqual(pdoc["nodes"][0]["plugin"]["version"], "0.6.0")

            # Model asset emitted under Items/org.oscairn.classical-organ.model/*.oorgan-model/model.json
            model_keys = [k for k in assets if k.startswith("Items/org.oscairn.classical-organ.model/") and k.endswith("/model.json")]
            self.assertEqual(len(model_keys), 1)
            osp_keys = [k for k in assets if k.startswith(oscairn.SAMPLES) and k.endswith(".osp")]
            self.assertGreaterEqual(len(osp_keys), 4)

            model_doc = json.loads(assets[model_keys[0]].decode("utf-8"))
            self.assertEqual(model_doc["format"], "org.oscairn.classical-organ.model")
            self.assertEqual(model_doc["version"], 1)
            self.assertEqual(model_doc["bassCouplerTop"], 60)
            self.assertEqual(model_doc["bassCouplerMode"], "noRetrigger")

            # Canonical division IDs pedal, great, swell
            self.assertEqual([d["id"] for d in model_doc["divisions"]], ["pedal", "great", "swell"])
            self.assertEqual([d["channel"] for d in model_doc["divisions"]], [1, 2, 3])

            # Enclosure AmpMinimumLevel=20 -> 20*log10(0.2) ~= -13.979 dB
            self.assertEqual(len(model_doc["enclosures"]), 1)
            self.assertAlmostEqual(model_doc["enclosures"][0]["closed"]["level"], -13.979, places=2)
            self.assertEqual(model_doc["chests"][1]["enclosure"], model_doc["enclosures"][0]["id"])

            # Ranks: all sampled, with REF:001:002:001 borrowed into Pedal Subbass 16' (key 36)
            ranks_by_id = {r["id"]: r for r in model_doc["ranks"]}
            self.assertTrue(all(r["source"] == "sampled" for r in model_doc["ranks"]))
            subbass_rank = ranks_by_id["subbass-16"]
            self.assertEqual(subbass_rank["footage"], 16.0)
            self.assertEqual(len(subbass_rank["pipes"]), 1)  # Pipe002 is DUMMY
            self.assertEqual(subbass_rank["pipes"][0]["key"], 36)

            # Principal 8': Pipe001 has 2 explicit releases (150ms, None); Pipe002 has explicit loop [120, 601) and LoadRelease=N
            prin_rank = ranks_by_id["principal-8"]
            p60, p61 = prin_rank["pipes"]
            self.assertAlmostEqual(p60["tune"], 0.5, places=2)  # rank +2.0 + pipe -1.5
            self.assertAlmostEqual(p60["level"], -0.5, places=2)
            self.assertEqual(len(p60["releases"]), 2)
            self.assertEqual(p60["releases"][0]["max_hold_ms"], 150.0)
            self.assertNotIn("max_hold_ms", p60["releases"][1])
            self.assertEqual(p61["attacks"][0]["loops"], [[120, 601]])
            self.assertNotIn("releases", p61)

            # Couplers: Great to Pedal, Swell to Great, Great Octave (+12), Swell Unison Off
            self.assertEqual(len(model_doc["couplers"]), 4)
            self.assertEqual(model_doc["couplers"][2]["shift"], 12)
            self.assertTrue(model_doc["couplers"][3]["unison_off"])
            self.assertNotIn("to", model_doc["couplers"][3])

            # Tremulant: Period=160ms -> 6.25 Hz, AmpModDepth=12% -> 0.12
            self.assertEqual(len(model_doc["tremulants"]), 1)
            self.assertAlmostEqual(model_doc["tremulants"][0]["rate"], 6.25, places=2)
            self.assertAlmostEqual(model_doc["tremulants"][0]["depth"], 0.12, places=3)
            self.assertEqual(model_doc["tremulants"][0]["chests"], ["swell-chest"])

            # Generals (2 converted)
            self.assertEqual(len(model_doc["generals"]), 2)
            self.assertIn("principal-8", model_doc["generals"][0])
            self.assertIn("octave-4", model_doc["generals"][0])
            self.assertIn("swell-to-great", model_doc["generals"][0])
            self.assertIn("oboe-8", model_doc["generals"][1])
            self.assertIn("swell-tremulant", model_doc["generals"][1])

            # OSCS v2 CLAP state round-trip
            state_ver, params, body = go_convert.decode_oscs_state(states["node-1"].state)
            self.assertEqual(state_ver, 2)
            self.assertEqual(body["model"]["type"], "org.oscairn.classical-organ.model")
            self.assertEqual(body["model"]["id"], model_doc["info"]["id"])
            self.assertEqual(body["bassSplit"], 60.0)
            self.assertIn("principal-8", body["drawn"])
            self.assertIn("great-to-pedal", body["drawn"])
            # Tuning: +7.85 cents ~= 442.0 Hz
            self.assertAlmostEqual(params[go_convert.PARAM_TUNING], 442.0, places=0)
            self.assertEqual(params[go_convert.PARAM_BASS_SPLIT], 60.0)
            self.assertEqual(params[go_convert.PARAM_BASS_MODE], 0.0)
            # Per-division stop blocks: Pedal (div 0 -> 1000), Great (div 1 -> 1032, 1033), Swell (div 2 -> 1064)
            self.assertEqual(params[1000], 1.0)  # Subbass 16' engaged
            self.assertEqual(params[1032], 1.0)  # Principal 8' engaged
            self.assertEqual(params[1033], 0.0)  # Octave 4' off
            self.assertEqual(params[1064], 0.0)  # Oboe 8' off
            self.assertEqual(params[2000], 1.0)  # Great to Pedal engaged
            self.assertEqual(params[2200], 100.0)  # Swell expression shoe open

    def test_modeled_fallback_when_wavs_missing_or_forced(self):
        raw = _synthetic_organ_odf().encode("utf-8")
        # Convert without WAV files on disk -> synthesized modeled ranks
        rep, (pdoc, _states), _sounds, assets = go_convert.convert_organ(
            raw, "/nonexistent/cecilia.organ", _plugins(),
        )
        model_key = next(k for k in assets if k.endswith("/model.json"))
        model_doc = json.loads(assets[model_key].decode("utf-8"))
        ranks_by_id = {r["id"]: r for r in model_doc["ranks"]}
        self.assertTrue(all(r["source"] == "modeled" for r in model_doc["ranks"]))
        self.assertEqual(ranks_by_id["oboe-8"]["pipe"]["kind"], "reed")
        self.assertEqual(ranks_by_id["principal-8"]["pipe"]["kind"], "flue")
        self.assertEqual(ranks_by_id["subbass-16"]["pipe"]["kind"], "flue")
        self.assertEqual(model_doc["bassCouplerMode"], "lowest")

    def test_cli_end_to_end_grandorgue_to_olib(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "organ_set")
            out_dir = os.path.join(tmp, "out")
            plugin_dir = os.path.join(tmp, "plugins")
            os.makedirs(src_dir)
            os.makedirs(plugin_dir)
            self._write_organ_fixture(src_dir)

            # Dry-run via --from grandorgue
            dry_buf = io.StringIO()
            with contextlib.redirect_stdout(dry_buf):
                rc_dry = cli.main(["convert", "--from", "grandorgue", "--content", src_dir, "--dry-run"])
            self.assertEqual(rc_dry, 0)
            self.assertIn("Performances: 1", dry_buf.getvalue())

            # Full .olib build via alias --from grandorgue-odf with --modeled and --bass-coupler-mode
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = cli.main([
                    "convert", "--from", "grandorgue-odf",
                    "--content", src_dir,
                    "--modeled",
                    "--bass-coupler-top", "57",
                    "--bass-coupler-mode", "noRetrigger",
                    "--out", out_dir,
                    "--plugin-dir", plugin_dir,
                ])
            self.assertEqual(rc, 0)
            olibs = [f for f in os.listdir(out_dir) if f.endswith(".olib")]
            self.assertEqual(len(olibs), 1)
            manifest, files = oscairn.read_archive(os.path.join(out_dir, olibs[0]))
            self.assertEqual(manifest["format"], "oscairn.package")
            self.assertEqual(manifest["version"], 4)

            perfs = [k for k in files if k.endswith("performance.json")]
            sounds = [k for k in files if k.endswith("sound.json")]
            models = [k for k in files if k.endswith(".oorgan-model/model.json")]
            self.assertEqual(len(perfs), 1)
            self.assertEqual(len(sounds), 1)
            self.assertEqual(len(models), 1)

            mdoc = json.loads(files[models[0]].decode("utf-8"))
            self.assertEqual(mdoc["bassCouplerTop"], 57)
            self.assertEqual(mdoc["bassCouplerMode"], "noRetrigger")

            pdoc = json.loads(files[perfs[0]].decode("utf-8"))
            self.assertEqual(pdoc["nodes"][0]["itemChoices"][0]["type"], "org.oscairn.classical-organ.model")
            self.assertEqual(pdoc["dependencies"]["items"][0]["type"], "org.oscairn.classical-organ.model")


if __name__ == "__main__":
    unittest.main()
