"""Sample Parts on org.oscairn.sampler (perfconv/pcm.py): the sound's tables, its text and binary forms, the states, the choice."""
import base64
import io
import json
import hashlib
import math
import os
import re
import struct
import subprocess
import tempfile
import unittest
import wave
import zlib
from contextlib import redirect_stderr, redirect_stdout

from perfconv import cli, oscairn, pcm, performance, pfm, report
from perfconv.waves import Waves
from tests import fixtures as fx

COVERED = lambda text, store: []  # noqa: E731
SFZ = """<control>
default_path=../samples/
<group>
ampeg_release=0.3
<region> sample=low.wav lokey=0 hikey=59 pitch_keycenter=48 lovel=1 hivel=127 volume=-3.5 pan=-20
<region> sample=high.wav lokey=60 hikey=127 pitch_keycenter=72 lovel=1 hivel=127 tune=9.38 loop_mode=loop_continuous loop_start=10 loop_end=99
"""


def blocks(param="fil_type", value=1, why="filter types other than 0", element=0):
    """A stand-in for the engine's report: the gap while the sound still has the value."""
    return lambda text, store: [{"param": param, "value": value, "why": why, "element": element}] if f"{param}={value}" in text else []


class FakePacks(pcm.Packs):
    """Packs without samplepack's tool: a sample's id is its file's SHA-256 and its pack the file itself."""

    def __init__(self):
        self.ids, self.by_id, self.source, self.checked, self.seconds, self.verify = {}, {}, {}, set(), 0.0, False

    def record(self, path):
        if path not in self.ids:
            sid = oscairn._sha256_file(path)
            self.ids[path] = (sid, path)
            self.by_id[sid] = self.source[sid] = path
        return self.ids[path]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        for d in ("sfz", "samples"):
            os.makedirs(os.path.join(self.tmp.name, d))
        with open(os.path.join(self.tmp.name, "sfz", "0006 Test Wave.sfz"), "w") as f:
            f.write(SFZ)
        for name, hz in (("low.wav", 130.81), ("high.wav", 523.25)):  # a short sine each, written here
            with wave.open(os.path.join(self.tmp.name, "samples", name), "wb") as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(44100)
                w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * hz * i / 44100))) for i in range(4410)))
        self.waves = Waves(preset=os.path.join(self.tmp.name, "sfz"))
        self.packs = FakePacks()

    def tearDown(self):
        self.tmp.cleanup()

    def part(self, boxes=(), **element):
        """An AWM2 Part, its element 1 with these values ({block: {key: value}}), these boxes (1-based number: {values})."""
        p = fx.part(0, "Keys")
        for block, values in element.items():
            fx.set_values(p, ("elements", 0, block), "el." + block, _=values)
        for n, v in dict(boxes).items():
            fx.set_values(p, ("ctrlbox", n - 1), "part.ctrlbox", Controller_Set_Switch=1, **v)
        return p

    def convert(self, part, mode="pcm", coverage=COVERED, contexts=False, library="test", version=None, **kw):
        """(report, the Part's NodeState or None, the Performance doc, assets)"""
        plugins = performance.Plugins(contexts={pcm.PLUGIN_ID: contexts}, versions={pcm.PLUGIN_ID: version} if version else None)
        rep, (doc, states), _, assets = performance.convert(pfm.write(fx.performance(part)), "t.pfm", self.waves, plugins, None, None,
                                                            pack_samples=library, sample_engine=mode, pcm_coverage=coverage, pcm_packs=self.packs, **kw)
        node = next((n for n in doc["nodes"] if n["plugin"]["id"] in (pcm.PLUGIN_ID, "org.oscairn.sfizz")), None)
        return rep, node and states[node["key"]], doc, assets

    def written_key_assign(self, node):
        """The key_assign in the node's sound blob."""
        blob = base64.b64decode(node.state.decode().split("\n")[1].split(" ")[67])
        return struct.unpack_from("<h", blob, 24 + 2 * [r[0] for r in pcm.TABLE["part"]].index("key_assign"))[0]

    def sound(self, part):
        snd, blockers = pcm.build(part, self.waves, {}, 0, "source")  # the Performance's portamento switch off
        refs = ["sample:" + self.packs.record(f)[0] for f in snd["files"]]
        return snd, blockers, pcm.text(snd, refs)


class Table(unittest.TestCase):
    def test_the_table_matches_the_engine_source(self):
        root = os.environ.get("PCM_SOURCE")
        if not root:
            self.skipTest("PCM_SOURCE (a checkout or export of the engine) is not set")
        for key, name in (("element", "params.inc"), ("part", "partparams.inc")):
            data = open(os.path.join(root, "core", name), "rb").read()
            self.assertEqual(hashlib.sha256(data).hexdigest(), pcm.TABLE[key + "_sha256"],
                             "pcm_params.json is stale: run tools/import_pcm_params.py against the engine")

    def test_every_element_id_is_the_engines(self):
        ids = [k[2] for k in pcm.ELEMENT_KEYS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids) - set(pcm.ELEMENT), set())
        # the rest are written by build() itself
        self.assertEqual(set(pcm.ELEMENT) - set(ids), {"element_number", "elfo_mode", "elfo_pitch_ratio", "elfo_amp_ratio",
                                                       "keyon_delay", "keyon_delay_note", "waveform", "key_lo", "key_hi", "vel_lo", "vel_hi",
                                                       "coarse", "fine", "receive_note_off", "alternate_group", "key_output", "key_assign"})


class Portamento(Base):
    def written(self, part, common=None, offset=0):
        """The portamento values in the converted Part's sound blob, and the report's items about them."""
        perf = fx.performance(part)
        fx.set_values(perf, ("common", "c1"), "common.c1", Portamento_Switch=1 if common is None else common)
        fx.set_values(perf, ("common", "c2"), "common.c2", Portamento_Time=64 + offset)
        rep, (doc, states), _, _ = performance.convert(pfm.write(perf), "t.pfm", self.waves, performance.Plugins(contexts={pcm.PLUGIN_ID: False}), None, None,
                                                       pack_samples="test", sample_engine="pcm", pcm_coverage=COVERED, pcm_packs=self.packs)
        node = next(n for n in doc["nodes"] if n["plugin"]["id"] == pcm.PLUGIN_ID)
        blob = base64.b64decode(states[node["key"]].state.decode().split("\n")[1].split(" ")[67])
        ids = [r[0] for r in pcm.TABLE["part"]]
        items = [i for i in [*rep.items, *rep.parts[0]["items"]] if "Portamento" in i["param"]]
        return [struct.unpack_from("<h", blob, 24 + 2 * ids.index(k))[0] for k in
                ("portamento", "portamento_mode", "portamento_time_mode")], items

    def glider(self, **p3):
        p = self.part()
        fx.set_values(p, ("p1",), "part.p1", Portamento_Switch=1)
        return fx.set_values(p, ("p3",), "part.p3", **p3)

    def test_the_modes_are_carried_as_stored(self):
        for mode in (0, 1):
            for time_mode in range(4):
                p = self.glider(Portamento_Time=50, Portamento_Mode=mode, Portamento_Time_Mode=time_mode)
                self.assertEqual(self.written(p), ([50, mode, time_mode], []))

    def test_off_leaves_the_engines_defaults(self):
        p = self.glider(Portamento_Time=50, Portamento_Mode=0, Portamento_Time_Mode=2)
        self.assertEqual(self.written(p, common=0), ([0, 1, 0], []))

    def test_the_performances_time_adds_to_the_parts(self):
        self.assertEqual(self.written(self.glider(Portamento_Time=64), offset=-32)[0][0], 32)  # measured: plays as 32
        self.assertEqual(self.written(self.glider(Portamento_Time=20), offset=-32)[0][0], 0)
        self.assertEqual(self.written(self.glider(Portamento_Time=120), offset=32), ([127, 1, 0], []))


class SceneOffsets(Base):
    """A sample Part's offsets in scenes, as the Sampler's parameters."""
    def values(self, scenes, own=None, common=None):
        """[{parameter: value}] of the 8 scenes, their scopes, the Part's report on its scenes. `scenes`: {scene: (kinds, Part values, common values)}."""
        p = self.part()
        fx.set_values(p, ("p2",), "part.p2", _=own or {})
        for i, (_, part, _) in scenes.items():
            fx.set_values(p, ("scenes", i), "part.scene", _=part)
        perf = fx.performance(p)
        fx.set_values(perf, ("common", "c2"), "common.c2", _=common or {})
        for i, (kinds, _, common_values) in scenes.items():
            fx.set_values(perf, ("common", "scenes", i, "s1"), "common.scene1", _={f"Scene {k} Memorize Switch": 1 for k in kinds})
            fx.set_values(perf, ("common", "scenes", i, "s2"), "common.scene2", _=common_values)
        rep, (doc, _), _, _ = performance.convert(pfm.write(perf), "t.pfm", self.waves, performance.Plugins(contexts={pcm.PLUGIN_ID: False}), None, None,
                                                  pack_samples="test", sample_engine="pcm", pcm_coverage=COVERED, pcm_packs=self.packs)
        node = next(n["key"] for n in doc["nodes"] if n["plugin"]["id"] == pcm.PLUGIN_ID)
        self.assertTrue(all(v["node"] == node for s in doc["scenes"] for v in s["values"]))
        return [{v["param"]: v["value"] for v in s["values"]} for s in doc["scenes"]], [s["scope"] for s in doc["scenes"]], \
            [i for i in rep.parts[0]["items"] if i["block"].startswith("part.scene")]

    def test_the_envelope_replaces_the_parts_own_under_aeg(self):
        times = {"AEG Attack Time": 72, "AEG Decay Time": 60, "AEG Sustain Level": 32, "AEG Release Time": 76}
        values, scopes, items = self.values({0: (["AEG"], times, {}), 1: (["AEG"], {}, {}), 2: (["Mixing"], times, {})},
                                            own={"AEG Attack Time": 68})
        self.assertEqual(values[0], {67: 8, 68: -4, 69: -32, 70: 12})
        self.assertEqual(values[1], {67: 0, 68: 0, 69: 0, 70: 0})  # memorized neutral: no longer the Part's own
        self.assertEqual(values[2:], [{}] * 6)  # not memorized: they stay as they are
        self.assertEqual(scopes[:3], [["parameters"], ["parameters"], ["mix", "mutes"]])
        self.assertEqual(items, [])

    def test_the_filter_moves_from_the_sounds_own_under_mixing(self):
        filt = {"Filter Cutoff Frequency": 40, "Filter Resonance/ Width": 80, "FEG Depth": 72}
        values, _, items = self.values({0: (["Mixing"], filt, {}), 1: (["AEG"], filt, {})}, own={"Filter Cutoff Frequency": 48, "FEG Depth": 60})
        # the sound holds its own -16 and -4, and the parameters add to them: resonance and depth in two steps a unit
        self.assertEqual(values[0], {66: -24 + 16, 15: 32, 20: 2 * (8 + 4)})
        self.assertEqual((values[1], items), ({}, []))

    def test_the_performances_offsets_add(self):
        values, _, _ = self.values({0: (["Mixing", "AEG"], {"AEG Attack Time": 72, "Filter Cutoff Frequency": 60},
                                        {"AEG Attack Time": 66, "Filter Cutoff Frequency": 54})}, common={"Cutoff Frequency": 62})
        self.assertEqual(values[0], {67: 10, 66: -4 - 10 + 2})

    def test_scenes_with_the_parts_own_values_write_nothing(self):
        own = {"AEG Attack Time": 72, "Filter Cutoff Frequency": 40}
        self.assertEqual(self.values({0: (["Mixing", "AEG"], own, {})}, own=own)[0], [{}] * 8)

    def test_past_the_parameters_range_is_limited_and_reported(self):
        values, _, items = self.values({0: (["Mixing"], {"FEG Depth": 127}, {})}, own={"FEG Depth": 34})
        self.assertEqual(values[0], {20: 64})
        self.assertEqual([(i["status"], i["param"], i["value"]) for i in items], [("approximated", "FEG Depth", 186)])


class Mapping(Base):
    def test_elements_and_regions(self):
        p = self.part(pitch={"Coarse Tune": 64 - 12, "Fine Tune": 63},  # fine -1: -1.5625 cents, truncated toward zero to -1
                      osc={"Note Limit Low": 30, "Element Pan": 70},
                      amp={"AEG Attack Time": 30, "Element Level": 100},
                      filter={"Filter Type": 0, "Filter Cutoff Frequency": 244, "FEG Depth": 64 + 52, "Filter Cutoff Scaling Offset 2": 120})
        fx.set_values(p, ("p3",), "part.p3", Pitch_Bend_Range_Upper=64 + 12)
        fx.set_values(p, ("p2",), "part.p2", Velocity_Sensitivity_Depth=80, Assignable_Knob_2_Value=1000)
        snd, blockers, text = self.sound(p)
        self.assertEqual(blockers, [])
        lines = text.splitlines()
        self.assertEqual(lines[0], "oscairn-sampler-sound/1")
        self.assertEqual(lines[1], "part bend_up=12 vel_depth=80 knob2=1000")  # the source's default, multi, is the engine's default: not written
        self.assertRegex(lines[2], r"^sample sample:[0-9a-f]{64}$")
        self.assertRegex(lines[3], r"^sample sample:[0-9a-f]{64}$")
        e = dict(t.split("=") for t in lines[4].split()[1:])
        self.assertEqual({k: e.get(k) for k in ("ampeg_attack", "amp_level", "amp_pan", "fil_type", "fil_cutoff", "fileg_depth",
                                                "fil_scaling_offset2", "element_number", "pitch_keyfollow")},
                         {"ampeg_attack": "30", "amp_level": "100", "amp_pan": "70", "fil_type": "0", "fil_cutoff": "244",
                          "fileg_depth": "52", "fil_scaling_offset2": "-8", "element_number": None, "pitch_keyfollow": None})
        self.assertEqual(lines[5:], [  # the key map moves up by 12 (coarse -12): the low bank still reaches key 0, so the limit 30 clips it
            "region key=30-71 vel=1-127 root=48 transpose=-12 tune=-1 level=-3.5 pan=-20 element=0 sample=0",
            "region key=72-127 vel=1-127 root=72 transpose=-12 tune=8.38 element=0 sample=1 loop=10-100"])

    def test_the_blob_is_the_text_in_binary(self):
        p = self.part(amp={"AEG Attack Time": 30})
        snd, _, _ = self.sound(p)
        refs = ["sample:" + self.packs.record(f)[0] for f in snd["files"]]
        b = pcm.blob(snd, refs)
        self.assertEqual(b[:4], b"OSMP")
        version, flags, size, crc = struct.unpack_from("<HHII", b, 4)
        self.assertEqual((version, flags, size, crc), (1, 0, len(b), zlib.crc32(b[16:])))
        samples, elements, regions, nparts = struct.unpack_from("<4H", b, 16)
        self.assertEqual((samples, elements, regions, nparts), (2, 1, 2, len(pcm.PART)))
        part = struct.unpack_from(f"<{nparts}h", b, 24)
        self.assertEqual(part[pcm.PART["knob1"][0]], 512)
        at = 24 + 2 * nparts
        for r in refs:
            self.assertEqual(b[at], len(r))
            self.assertEqual(b[at + 1:at + 1 + len(r)].decode(), r)
            at += 1 + len(r)
        n, = struct.unpack_from("<H", b, at)
        values = dict(struct.unpack_from("<Hh", b, at + 2 + 4 * i) for i in range(n))
        self.assertEqual(values[pcm.ELEMENT["ampeg_attack"][0]], 30)
        self.assertNotIn(pcm.ELEMENT["ampeg_decay1"][0], values)  # only what differs from the engine's default
        at += 2 + 4 * n
        self.assertEqual(len(b) - at, 32 * regions + 2)  # then the waveform count, 0
        r = struct.unpack_from("<5BbBBHHiihHII", b, at + 32)
        self.assertEqual(r, (60, 127, 1, 127, 72, 0, 1, 0, 0, 1, 938, 0, 0, 0, 10, 100))

    def test_controller_boxes(self):
        p = self.part({1: {"Controller_Set_Source": 1, "Controller_Set_Destination": 64, "Controller_Set_Ratio": 128 + 20},  # wheel -> element LFO pitch
                       2: {"Controller_Set_Source": 8, "Controller_Set_Destination": 60, "Controller_Set_Ratio": 128 - 30, "Controller_Set_Polarity": 1},
                       3: {"Controller_Set_Source": 1, "Controller_Set_Destination": 55},  # Part Volume: the part's level
                       4: {"Controller_Set_Source": 1, "Controller_Set_Destination": 50}},  # the reverb send: the host's
                      e1={"Controller Set 2 Switch": 0})
        snd, blockers, text = self.sound(p)
        part = dict(t.split("=") for t in text.splitlines()[1].split()[1:])
        self.assertEqual({k: v for k, v in part.items() if k.startswith("box")},
                         {"box2_src": "8", "box2_dst": "60", "box2_ratio": "-30", "box2_pol": "1"})  # boxes 1, 3 and 4 are not the engine's
        e = dict(t.split("=") for t in text.splitlines()[4].split()[1:])
        self.assertEqual((e["elfo_pitch_ratio"], e["box_sw2"]), ("20", "0"))

    def test_what_the_format_cannot_hold_blocks(self):
        p = self.part(osc={"Scaling Pan Depth": 70})
        fx.set_values(p, ("p3",), "part.p3", Detune=130)
        fx.set_values(p, ("p2",), "part.p2", Filter_Cutoff_Frequency=70)  # a Part offset whose step is not known
        p["ctrlbox"] += [fx.D("part.ctrlbox") for _ in range(16)]  # the reference stores 32
        fx.set_values(p, ("ctrlbox", 20), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Destination=64)
        fx.set_values(p, ("ctrlbox", 21), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Destination=50)  # the host's: no block
        _, blockers, _ = self.sound(p)
        self.assertEqual([(b["param"], b["value"], b["status"]) for b in blockers],
                         [("Detune", 130, "dropped"), ("Controller Set 17-32", 21, "dropped"), ("Scaling Pan Depth", 70, "dropped")])

    def test_the_pan_depths_and_the_velocity_cross_fade_are_written(self):
        p = self.part(osc={"Random Pan Depth": 40, "Alternate Pan Depth": 64 - 10, "Velocity Cross Fade": 25})
        snd, blockers = pcm.build(p, self.waves, {}, 0)
        self.assertEqual(blockers, [])
        e = snd["elements"][0]
        self.assertEqual((e["pan_random"], e["pan_alternate"], e["vel_xfade"]), (40, -10, 25))

    def test_the_part_lfo_and_the_offsets_the_engine_applies_are_written(self):
        p = self.part(pitch={"Random Pitch Depth": 9, "Pitch Velocity Sensitivity": 70}, filter={"Part LFO Destination 2 Depth Ratio": 50})
        fx.set_values(p, ("lfo",), "part.lfo", LFO_Depth_1=20, LFO_Wave=3, User_LFO_Step_Value_4=70)
        fx.set_values(p, ("p2",), "part.p2", Filter_Cutoff_Frequency=70, FEG_Depth=60)
        snd, blockers = pcm.build(p, self.waves, {"FEG Depth": 1}, 0)
        self.assertEqual(blockers, [])
        part, e = snd["part"], snd["elements"][0]
        self.assertEqual((part["plfo_depth1"], part["plfo_wave"], part["plfo_user_step4"], part["part_cutoff"], part["part_feg_depth"]),
                         (20, 3, 6, 6, -3))  # the Performance's FEG Depth offset added: -4 + 1
        self.assertEqual((e["pitch_random"], e["pitch_velsens"], e["plfo_ratio2"]), (9, 6, 50))
        self.assertEqual(e["fil_cutoff"], pfm.decode(p["elements"][0]["filter"], "el.filter")["Filter Cutoff Frequency"])  # not folded

    def test_what_the_engine_does_not_cover_is_neutralised(self):
        p = fx.part(0, "Keys", elements=6)
        for i, (xa, group) in enumerate([(0, 0), (3, 0), (3, 0), (6, 0), (5, 0), (1, 0)]):
            fx.set_values(p, ("elements", i, "osc"), "el.osc", XA_Control=xa, Element_Group_Number=group, Wave_Select=0, Wave_Number=6)
            fx.set_values(p, ("elements", i, "e1"), "el.e1", Element_Switch=1)
        snd, _ = pcm.build(p, self.waves, {}, 0)
        snd["part"].update(box3_src=1, box3_dst=99, mono=1)
        gaps = [{"param": "fil_type", "value": 2, "why": "w", "element": 0}, {"param": "fil_type", "value": 6, "why": "w", "element": 5},
                {"param": "box3_dst", "value": 99, "why": "w"}, {"param": "mono", "value": 1, "why": "w"}] + \
            [{"param": "xa_control", "value": v, "why": "w", "element": e} for e, v in ((1, 3), (2, 3), (3, 6), (4, 5), (5, 1))]
        pcm.fix(snd, gaps)
        self.assertEqual([g["fix"] for g in gaps], ["played as type 0 (low-pass)", "played through (type 18)", "box 3 left out",
                                                    "set to the engine's default 0", "element 2 plays as Normal", "element 3 left out",
                                                    "element 4 left out", "element 5 plays as Normal", "element 6 plays as Normal"])
        self.assertEqual(snd["numbers"], [1, 2, 5, 6])  # the second Cycle element and the A.SW1 On element are left out
        self.assertEqual([e["fil_type"] for e in snd["elements"]], [0, 4, 4, 18])
        self.assertEqual({e["xa_control"] for e in snd["elements"]}, {0})
        self.assertEqual(sorted({r["element"] for r in snd["regions"]}), [0, 1, 2, 3])
        self.assertNotIn("box3_dst", snd["part"])
        self.assertEqual(snd["part"]["mono"], 0)

    def test_key_assign_mode_is_carried(self):
        for mode in (0, 1):  # Single, Multi: the engine's key_assign values too (multi its default, not written)
            p = self.part()
            fx.set_values(p, ("p1",), "part.p1", Key_Assign_Mode=mode)
            snd, blockers, text = self.sound(p)
            self.assertEqual(blockers, [])
            self.assertEqual(snd["part"]["key_assign"], mode)
            self.assertEqual("key_assign=0" in text.splitlines()[1], not mode)

    def test_key_assign_single_option_writes_single_whatever_the_source_says_and_reports_multi(self):
        for mode in (0, 1):
            p = self.part()
            fx.set_values(p, ("p1",), "part.p1", Key_Assign_Mode=mode)
            rep, node, _, _ = self.convert(p, key_assign="single")
            self.assertEqual(self.written_key_assign(node), 0)
            items = [i for i in rep.parts[0]["items"] if i["param"] == "Key Assign Mode"]
            self.assertEqual([i["status"] for i in items], ["approximated"] if mode else [])
            if mode:
                self.assertIn("--key-assign source", items[0]["note"])

    def test_key_assign_default_carries_the_source_value_and_reports_nothing(self):
        for mode in (0, 1):
            p = self.part()
            fx.set_values(p, ("p1",), "part.p1", Key_Assign_Mode=mode)
            rep, node, _, _ = self.convert(p)
            self.assertEqual(self.written_key_assign(node), mode)
            self.assertEqual([i for i in rep.parts[0]["items"] if i["param"] == "Key Assign Mode"], [])

    def test_elements_keep_their_numbers_up_to_32(self):
        p = fx.part(0, "Keys", elements=12)
        for i in range(12):
            fx.set_values(p, ("elements", i, "osc"), "el.osc", Wave_Select=0, Wave_Number=6)
            fx.set_values(p, ("elements", i, "e1"), "el.e1", Element_Switch=1)
        snd, blockers = pcm.build(p, self.waves, {}, 0)
        self.assertEqual(blockers, [])
        self.assertEqual([e["element_number"] for e in snd["elements"]], list(range(1, 13)))

    def many(self, count):
        p = fx.part(0, "Keys", elements=count)
        for i in range(count):
            fx.set_values(p, ("elements", i, "osc"), "el.osc", Wave_Select=0, Wave_Number=6)
            fx.set_values(p, ("elements", i, "e1"), "el.e1", Element_Switch=1)
        return p

    def test_0_13_4_holds_73_elements_numbered_to_128(self):
        p = self.many(80)
        snd, blockers = pcm.build(p, self.waves, {}, 0, version="0.13.4")
        self.assertEqual(snd["numbers"], list(range(1, 74)))
        self.assertEqual([b["param"] for b in blockers], ["Elements past 73"] * 7)
        snd, blockers = pcm.build(p, self.waves, {}, 0, version="0.13.3")
        self.assertEqual(snd["numbers"], list(range(1, 33)))
        self.assertEqual({b["param"] for b in blockers}, {"Elements past 32"})
        p = self.many(128)
        for i in range(127):
            fx.set_values(p, ("elements", i, "e1"), "el.e1", Element_Switch=0)
        snd, blockers = pcm.build(p, self.waves, {}, 0, version="0.13.4")
        self.assertEqual((snd["elements"][0]["element_number"], blockers), (128, []))
        snd, blockers = pcm.build(p, self.waves, {}, 0, version="0.13.3")
        self.assertEqual((snd["elements"][0]["element_number"], [b["param"] for b in blockers]), (32, ["element_number"]))

    def test_0_13_4_holds_4096_regions_and_samples(self):
        class Bank:
            def __init__(self, count):
                self.bank = [{"sample": f"{k}.wav"} for k in range(count)]

            def regions(self, select, number):
                return self.bank, ""
        for version, limit in (("0.13.3", 1024), ("0.13.4", 4096)):
            snd, blockers = pcm.build(self.part(), Bank(limit), {}, 0, version=version)
            self.assertEqual((len(snd["regions"]), len(snd["files"]), blockers), (limit, limit, []))
            snd, blockers = pcm.build(self.part(), Bank(limit + 1), {}, 0, version=version)
            self.assertEqual((snd["regions"], [b["param"] for b in blockers]), ([], [f"Regions or samples past {limit}"]))

    def test_the_known_part_offsets_are_added(self):
        p = self.part(amp={"AEG Release Time": 50})
        fx.set_values(p, ("p2",), "part.p2", AEG_Release_Time=64 + 10)
        snd, _ = pcm.build(p, self.waves, {"AEG Release Time": 2}, 1)
        self.assertEqual(snd["elements"][0]["ampeg_release"], 62)


class Choice(Base):
    def test_a_covered_part_goes_to_the_engine_with_its_samples_as_packs_and_its_multisample_as_a_waveform(self):
        rep, ns, doc, assets = self.convert(self.part())
        sec = rep.parts[0]
        self.assertEqual((sec["target"], sec["pcm_blocked"]), ("Oscairn Sampler", []))
        self.assertEqual(ns.plugin_id, pcm.PLUGIN_ID)
        lines = ns.state.decode().split("\n")
        self.assertEqual(lines[0], "oscairn-sampler-state 6")
        shell = lines[1].split(" ")
        self.assertEqual(shell[1:15], ["1", "0", "64"] + ["0.500488758"] * 8 + ["0", "0", "0"])
        self.assertEqual(shell[15:26], ["0"] * 11)
        self.assertEqual(shell[26:65], ["0"] * 39)  # the Output Bus (Main), 32 element levels, 6 extra box destinations at 0
        self.assertEqual(shell[65:67], ['""', '""'])  # every reference is an id: no base asset
        blob = base64.b64decode(shell[67])
        self.assertEqual((blob[:4], struct.unpack_from("<H", blob, 4)[0]), (b"OSMP", 1))  # sound format 1 is the only one
        node = doc["nodes"][0]
        # sample:<id> and waveform:<id> are reported by the plugin; >= 0.12.0 emits the RFC 0052 model item ref
        self.assertEqual(node["assets"], [oscairn.model_asset(pcm.MODEL_ITEM_TYPE, pcm.MODEL_AWM2, pcm.MODEL_AWM2_SHA256)])
        self.assertEqual(doc["dependencies"], {"items": [{"type": pcm.MODEL_ITEM_TYPE, "id": pcm.MODEL_AWM2, "sha256": pcm.MODEL_AWM2_SHA256}]})
        self.assertEqual([re.fullmatch(r"(Items/org\.oscairn\.sample-types\.sample/[0-9a-f]{64}\.osp|Items/org\.oscairn\.sample-types\.waveform/[0-9a-f]{64}\.owf)", a) is not None for a in assets], [True] * 3)
        self.assertEqual([a.rsplit("/", 1)[0] for a in assets], ["Items/org.oscairn.sample-types.sample", "Items/org.oscairn.sample-types.sample", "Items/org.oscairn.sample-types.waveform"])
        self.assertEqual(node["plugin"]["version"], "0.13.4")

    def test_too_many_layers_on_a_note_drop_elements_until_the_engine_takes_the_sound(self):
        p = fx.part(0, "Keys", elements=12)
        for i in range(12):
            fx.set_values(p, ("elements", i, "osc"), "el.osc", Wave_Select=0, Wave_Number=6)
            fx.set_values(p, ("elements", i, "e1"), "el.e1", Element_Switch=1)
        layers = lambda text, store: [{"param": "region", "value": 0, "why": "a note starts more regions than a note may"}] \
            if text.count("\nelement ") > 4 else []  # noqa: E731
        snd, blockers, why = pcm.choose("pcm", p, self.waves, {}, 0, layers, self.packs)
        self.assertEqual((snd["text"].count("\nelement "), why), (4, None))
        self.assertEqual([b["fix"] for b in blockers], [f"element {n} left out" for n in range(12, 4, -1)])

    def test_elements_past_8_sound_only_with_the_extended_element_switch_on(self):
        for switch, count in ((0, 8), (1, 12)):
            p = fx.part(0, "Keys", elements=12)
            fx.set_values(p, ("p1",), "part.p1", _={"Extended Element Switch": switch})
            for i in range(12):
                fx.set_values(p, ("elements", i, "osc"), "el.osc", Wave_Select=0, Wave_Number=6)
                fx.set_values(p, ("elements", i, "e1"), "el.e1", Element_Switch=1)
            texts = []
            rep, _, _, _ = self.convert(p, coverage=lambda text, store: texts.append(text) or [])
            self.assertEqual(texts[-1].count("\nelement "), count)
            self.assertNotIn("Extended Element Switch", {i["param"] for i in rep.parts[0]["items"]})

    def test_a_build_with_its_own_contexts_gets_the_contexts_snapshot(self):
        _, ns, _, _ = self.convert(self.part(), contexts=True)
        lines = ns.state.decode().split("\n")
        self.assertEqual(lines[0], "oscairn-sampler-contexts/6")
        self.assertTrue(lines[1].startswith('1 "Keys" 1 0 64 0.5004887580871582 '))
        self.assertEqual(len(lines[1].split(" ")), 2 + 64 + 4)  # used flag, name, the 64 shell values, two references, the blob, model
        self.assertEqual(lines[2:], ["0"] * 7 + ["0 " * 16, ""])

    def test_a_sampler_pinned_before_0_9_16_gets_format_3_without_the_element_levels(self):
        _, ns, _, _ = self.convert(self.part(), version="0.9.15")
        lines = ns.state.decode().split("\n")
        self.assertEqual(lines[0], "oscairn-sampler-state 3")
        self.assertEqual(lines[1].split(" ")[26:29], ["0", '""', '""'])
        _, ns, _, _ = self.convert(self.part(), contexts=True, version="0.9.15")
        lines = ns.state.decode().split("\n")
        self.assertEqual(lines[0], "oscairn-sampler-contexts/3")
        self.assertEqual(len(lines[1].split(" ")), 2 + 26 + 3)

    def test_a_sampler_with_models_gets_the_yamaha_awm2_model_and_an_older_one_is_unchanged(self):
        for contexts in (False, True):
            _, old_ns, _, _ = self.convert(self.part(), contexts=contexts, version="0.10.2")
            old_line = old_ns.state.decode().split("\n")[1]
            self.assertNotIn(" model=", old_line)
            _, new_ns, _, _ = self.convert(self.part(), contexts=contexts, version="0.10.3")
            new_line = new_ns.state.decode().split("\n")[1]
            self.assertEqual(new_line, old_line + " model=org.oscairn.sampler.yamaha-awm2")

    def test_a_part_with_an_unsupported_feature_still_converts_and_the_report_lists_it(self):
        p = self.part(filter={"Filter Type": 1}, osc={"Scaling Pan Depth": 70})
        seen = []
        rep, ns, _, _ = self.convert(p, coverage=lambda t, st: seen.append(t) or blocks()(t, st), version="0.10.4")
        sec = rep.parts[0]
        self.assertEqual(ns.plugin_id, pcm.PLUGIN_ID)
        self.assertEqual(sec["target"], "Oscairn Sampler")
        self.assertIn("fil_type=1", seen[0])
        self.assertIn("fil_type=0", seen[1])  # played as the engine's low-pass type, and checked again
        self.assertEqual(len(seen), 2)
        items = {(i["status"], i["block"], i["param"]): i["note"] for i in sec["items"] if i["block"].startswith("pcm")}
        self.assertEqual(items, {("dropped", "pcm", "Scaling Pan Depth"): "not in the engine's sound format; left out",
                                 ("approximated", "pcm.el[1]", "fil_type"): "filter types other than 0; played as type 0 (low-pass)"})

    def test_an_engine_that_does_not_build_the_element_eq_with_filter_type_21_plays_the_filter_without_it(self):
        eq = {"EQ Type": 0, "EQ 1 Gain": 70, "EQ 2 Gain": 58}
        seen = []
        rep, ns, _, _ = self.convert(self.part(filter={"Filter Type": 21, **eq}), coverage=lambda t, st: seen.append(t) or (
            [{"param": "eq_type", "value": 0, "why": "the element EQ with filter type 21 is not built", "element": 0}] if "eq_gain1=70" in t else []))
        self.assertIn("fil_type=21", seen[1])
        self.assertNotIn("eq_gain", seen[1])
        self.assertEqual([(b["param"], b["status"], b["fix"]) for b in rep.parts[0]["pcm_blocked"]],
                         [("eq_type", "dropped", "the element EQ left out (flat gains); the filter plays as set")])
        self.assertEqual(rep.parts[0]["target"], "Oscairn Sampler")

    def test_a_sound_the_engine_refuses_is_a_converter_bug(self):
        with self.assertRaisesRegex(RuntimeError, "does not take the converter's sound"):
            self.convert(self.part(), coverage=lambda t, st: [{"param": "sound", "value": None, "why": "line 2: bad value"}])

    def test_sfizz_stays_selectable_and_never_asks(self):
        def never(text, store):
            raise AssertionError("asked")
        rep, ns, _, _ = self.convert(self.part(), mode="sfizz", coverage=never)
        self.assertEqual(ns.plugin_id, "org.oscairn.sfizz")
        self.assertNotIn("pcm_blocked", rep.parts[0])

    def test_a_drum_part_is_muted_with_the_reason(self):
        rep, ns, doc, _ = self.convert(fx.part(1, "Kit"), version="0.10.4")
        sec = rep.parts[0]
        self.assertIsNone(ns)  # no node: never the old sampler
        self.assertTrue(sec["pcm_unplayable"].startswith("a drum kit"))
        self.assertTrue(doc["parts"][0]["mute"])
        self.assertIn("muted: a drum kit", [i.get("note", "") for i in sec["items"] if i["param"] == "(part)"][0])

    def test_a_drum_part_converts_on_0_11_0_with_deduplicated_waveforms_and_key_fields(self):
        p = fx.part(1, "Kit")
        for i in range(73):
            fx.set_values(p, ("keys", i), "drum.key", Drum_Key_Switch=0)
        # key 0 (MIDI 24): active with custom fields
        fx.set_values(p, ("keys", 0), "drum.key", Drum_Key_Switch=1, Wave_Select=0, Wave_Number=6,
                      Receive_Note_Off=1, Alternate_Group=3, Key_Assign_Mode=0, Drum_Key_Level=100, Pan=50,
                      Coarse_Tune=64 + 5, Fine_Tune=64 - 16, LPF_Cutoff_Frequency=400, LPF_Resonance=20,
                      HPF_Cutoff_Frequency=80, AEG_Attack_Time=4, AEG_Decay_1_Time=30, AEG_Decay_2_Time=60,
                      AEG_Decay_1_Level=90)
        # key 12 (MIDI 36): active sharing the same waveform, default key_assign=1 (multi), hold decay2=127
        fx.set_values(p, ("keys", 12), "drum.key", Drum_Key_Switch=1, Wave_Select=0, Wave_Number=6,
                      Receive_Note_Off=0, Alternate_Group=3, Key_Assign_Mode=1, AEG_Decay_2_Time=127, AEG_Decay_1_Level=110)
        # key 72 (MIDI 96): active with a second distinct waveform
        sfz2 = "<region> sample=../samples/low.wav lokey=0 hikey=127 pitch_keycenter=60 lovel=1 hivel=127\n"
        with open(os.path.join(self.tmp.name, "sfz", "0007 Second Wave.sfz"), "w") as f:
            f.write(sfz2)
        waves = Waves(preset=os.path.join(self.tmp.name, "sfz"))
        fx.set_values(p, ("keys", 72), "drum.key", Drum_Key_Switch=1, Wave_Select=0, Wave_Number=7)

        # Before 0.11.0: still muted
        _, old_ns, _, _ = self.convert(p, version="0.10.4")
        self.assertIsNone(old_ns)

        # 0.11.0: emitted as a waveform-backed drum kit
        seen = []
        plugins = performance.Plugins(contexts={pcm.PLUGIN_ID: False}, versions={pcm.PLUGIN_ID: "0.11.0"})
        rep, (doc, states), _, _ = performance.convert(pfm.write(fx.performance(p)), "t.pfm", waves, plugins, None, None,
                                                       pack_samples="test", sample_engine="pcm",
                                                       pcm_coverage=lambda t, st: seen.append(t) or [], pcm_packs=self.packs)
        sec = rep.parts[0]
        self.assertEqual((sec["target"], sec["pcm_blocked"]), ("Oscairn Sampler", []))
        self.assertFalse(doc["parts"][0]["mute"])
        lines = seen[0].splitlines()
        self.assertEqual(lines[0], "oscairn-sampler-sound/1")
        part_kv = dict(t.split("=") for t in lines[1].split()[1:])
        self.assertEqual(part_kv["drum_kit"], "1")
        wf_lines = [l for l in lines if l.startswith("waveform ")]
        self.assertEqual(len(wf_lines), 2)  # deduplicated across keys 24 and 36
        self.assertTrue(all(re.fullmatch(r"waveform [0-9a-f]{64}", l) for l in wf_lines))
        el_lines = [dict(t.split("=") for t in l.split()[1:]) for l in lines if l.startswith("element ")]
        self.assertEqual(len(el_lines), 3)
        k24, k36, k96 = el_lines
        self.assertEqual({k: k24.get(k) for k in ("key_lo", "key_hi", "waveform", "receive_note_off", "alternate_group",
                                                  "key_assign", "amp_level", "amp_pan", "coarse", "fine",
                                                  "fil_type", "fil_cutoff", "fil_resonance", "fil_hpf_cutoff", "fil_gain",
                                                  "ampeg_attack", "ampeg_decay1", "ampeg_decay2", "ampeg_decay1_level", "ampeg_decay2_level")},
                         {"key_lo": "24", "key_hi": "24", "waveform": "1", "receive_note_off": "1", "alternate_group": "3",
                          "key_assign": "0", "amp_level": "100", "amp_pan": "50", "coarse": "5", "fine": "-16",
                          "fil_type": "4", "fil_cutoff": "400", "fil_resonance": "20", "fil_hpf_cutoff": "80", "fil_gain": "255",
                          "ampeg_attack": "4", "ampeg_decay1": "30", "ampeg_decay2": "60", "ampeg_decay1_level": "90", "ampeg_decay2_level": "0"})
        self.assertEqual((k36["key_lo"], k36["key_hi"], k36["waveform"], k36.get("key_assign"), k36.get("receive_note_off"), k36["ampeg_decay2_level"]),
                         ("36", "36", "1", None, None, "110"))
        self.assertEqual((k96["key_lo"], k96["key_hi"], k96["waveform"]), ("96", "96", "2"))

    def test_a_drum_part_supports_73_distinct_waveforms(self):
        p = fx.part(1, "Full Kit")
        for i in range(73):
            with open(os.path.join(self.tmp.name, "sfz", f"{100 + i:04d} W{i}.sfz"), "w") as f:
                f.write(f"<region> sample=../samples/low.wav lokey=0 hikey=127 pitch_keycenter=60 lovel=1 hivel=127 tune={i}\n")
            fx.set_values(p, ("keys", i), "drum.key", Drum_Key_Switch=1, Wave_Select=0, Wave_Number=100 + i)
        waves = Waves(preset=os.path.join(self.tmp.name, "sfz"))
        snd, blockers, why = pcm.choose("pcm", p, waves, {}, 0, COVERED, self.packs, version="0.11.0")
        self.assertEqual((blockers, why), ([], None))
        self.assertEqual(len(snd["waveform_ids"]), 73)
        self.assertEqual(len(snd["elements"]), 73)
        self.assertIn("waveform=73", snd["text"])
        self.assertEqual(struct.unpack_from("<H", snd["blob"], 18)[0], 73)

    def test_0_11_0_emits_new_sampler_fields_and_older_versions_stay_gated(self):
        p = self.part(osc={"Scaling Pan Depth": 64 + 12}, pitch={"Fine Tune Key Follow Scaling Sensitivity": 64 - 8},
                      amp={"AEG Attack Time": 20, "AEG Release Time": 40})
        fx.set_values(p, ("p3",), "part.p3", Detune=128 + 15)
        fx.set_values(p, ("p2",), "part.p2", AEG_Attack_Time=64 + 5, AEG_Release_Time=64 - 3)
        # Before 0.11.0: detune/pan_scaling/fine_keyfollow are blocked, blob has 185 part params, AEG offsets fold into elements
        seen_old = []
        rep_old, ns_old, _, _ = self.convert(p, version="0.10.4", coverage=lambda t, st: seen_old.append(t) or [])
        old_line = ns_old.state.decode().split("\n")[1]
        old_blob = base64.b64decode(old_line.split(" ")[61])
        self.assertEqual(struct.unpack_from("<H", old_blob, 22)[0], 185)
        self.assertNotIn("part_aeg_", old_line)
        self.assertIn("ampeg_attack=25", seen_old[0])
        self.assertNotIn("pan_scaling=", seen_old[0])
        self.assertNotIn("fine_keyfollow=", seen_old[0])
        self.assertNotIn("detune=", seen_old[0])
        self.assertEqual({b["param"] for b in rep_old.parts[0]["pcm_blocked"]},
                         {"Detune", "Scaling Pan Depth", "Fine Tune Key Follow Scaling Sensitivity"})
        # 0.11.0: emitted in sound/blob/state without blocking, AEG offsets move to trailing shell tokens
        seen_new = []
        rep_new, ns_new, _, _ = self.convert(p, version="0.11.0", coverage=lambda t, st: seen_new.append(t) or [])
        new_line = ns_new.state.decode().split("\n")[1]
        new_blob = base64.b64decode(new_line.split(" ")[67])
        self.assertEqual(struct.unpack_from("<H", new_blob, 22)[0], 186)
        self.assertIn(" model=org.oscairn.sampler.yamaha-awm2 part_aeg_attack=5 part_aeg_release=-3", new_line)
        self.assertIn("ampeg_attack=20", seen_new[0])  # not double-folded into element
        self.assertIn("pan_scaling=12", seen_new[0])
        self.assertIn("fine_keyfollow=-8", seen_new[0])
        self.assertIn("detune=15", seen_new[0])
        self.assertEqual(rep_new.parts[0]["pcm_blocked"], [])

    def test_0_11_2_emits_boxes_17_to_32_and_older_versions_stay_gated(self):
        p = self.part(e1={"Controller Set 21 Switch": 0})
        p["ctrlbox"] += [fx.D("part.ctrlbox") for _ in range(16)]
        fx.set_values(p, ("ctrlbox", 20), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=8,
                      Controller_Set_Destination=60, Controller_Set_Ratio=128 - 25, Controller_Set_Polarity=1)
        fx.set_values(p, ("ctrlbox", 21), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=9,
                      Controller_Set_Destination=61, Controller_Set_Ratio=128 + 40)
        # Before 0.11.2: boxes 17-32 are blocked, blob has 186 part params, box_sw21 omitted
        seen_old = []
        rep_old, ns_old, doc_old, _ = self.convert(p, version="0.11.1", coverage=lambda t, st: seen_old.append(t) or [])
        old_blob = base64.b64decode(ns_old.state.decode().split("\n")[1].split(" ")[67])
        self.assertEqual(struct.unpack_from("<H", old_blob, 22)[0], 186)
        self.assertNotIn("box21_", seen_old[0])
        self.assertNotIn("box_sw21=", seen_old[0])
        self.assertEqual([(b["param"], b["value"]) for b in rep_old.parts[0]["pcm_blocked"]],
                         [("Controller Set 17-32", 21), ("Controller Set 17-32", 22)])
        # 0.11.2: boxes 17-32 and box_sw17..32 emitted, knob source in box 22 drives plugin param, blob has 314 part params
        seen_new = []
        rep_new, ns_new, doc_new, _ = self.convert(p, version="0.11.2", coverage=lambda t, st: seen_new.append(t) or [])
        new_blob = base64.b64decode(ns_new.state.decode().split("\n")[1].split(" ")[67])
        self.assertEqual(struct.unpack_from("<H", new_blob, 22)[0], 314)
        self.assertIn("box21_src=8", seen_new[0])
        self.assertIn("box21_dst=60", seen_new[0])
        self.assertIn("box21_ratio=-25", seen_new[0])
        self.assertIn("box21_pol=1", seen_new[0])
        self.assertIn("box_sw21=0", seen_new[0])
        self.assertEqual(rep_new.parts[0]["pcm_blocked"], [])
        targets = {(t["kind"], t["param"]) for c in doc_new["controls"] for t in c["targets"]}
        self.assertIn(("parameter", 3), targets)  # knob 1 (src 8) from box 21
        self.assertIn(("parameter", 4), targets)  # knob 2 (src 9) from box 22

    def test_0_11_3_emits_tuning_pan_bend_delay_and_key_boxes_and_older_versions_stay_gated(self):
        p = self.part(osc={"Element Pan": 80, "Key On Delay Note Length": 14},
                      e1={"Key On Delay Tempo Sync Switch": 1, "Key Controller Set 1 Switch": 1, "Key Controller Set 2 Switch": 0})
        fx.set_values(p, ("p1",), "part.p1", Element_Pan_Switch=0)
        fx.set_values(p, ("p3",), "part.p3", Micro_Tuning_Scale=4, Micro_Tuning_Root=7,
                      Pitch_Bend_Range_Upper=64 - 12, Pitch_Bend_Range_Lower=64 + 2)
        fx.set_values(p, ("keyctrl",), "part.keyctrl", Key_Controller_Set_1_Switch=1, Key_Controller_Set_1_Destination=9,
                      Key_Controller_Set_1_Ratio=128 + 30, Key_Controller_Set_1_Polarity=1, Key_Controller_Set_1_Curve_Bank=2,
                      Key_Controller_Set_1_Curve_Type=3, Key_Controller_Set_1_Curve_Parameter_1=10, Key_Controller_Set_1_Curve_Parameter_2=20)
        # Before 0.11.3: el_pan_sw, tuning_scale, key_box1 blocked; bend_up/down clamped; blob has 314 part params
        seen_old = []
        rep_old, ns_old, _, _ = self.convert(p, version="0.11.2", coverage=lambda t, st: seen_old.append(t) or [])
        old_blob = base64.b64decode(ns_old.state.decode().split("\n")[1].split(" ")[67])
        self.assertEqual(struct.unpack_from("<H", old_blob, 22)[0], 314)
        self.assertNotIn("el_pan_sw=", seen_old[0])
        self.assertNotIn("tuning_scale=", seen_old[0])
        self.assertNotIn("tuning_root=", seen_old[0])
        self.assertNotIn("key_box1_", seen_old[0])
        self.assertNotIn("key_box_sw2=", seen_old[0])
        self.assertIn("bend_up=0", seen_old[0])
        self.assertIn("bend_down=0", seen_old[0])
        self.assertNotIn("amp_pan=80", seen_old[0])  # centred to 64 (default) before 0.11.3
        self.assertEqual({b["param"] for b in rep_old.parts[0]["pcm_blocked"]},
                         {"Micro Tuning Scale", "Element Pan Switch", "Key Controller Set 1", "bend_up", "bend_down"})
        # 0.11.3: all emitted without clamping or blocking; blob has 345 part params
        seen_new = []
        rep_new, ns_new, _, _ = self.convert(p, version="0.11.3", coverage=lambda t, st: seen_new.append(t) or [])
        new_blob = base64.b64decode(ns_new.state.decode().split("\n")[1].split(" ")[67])
        self.assertEqual(struct.unpack_from("<H", new_blob, 22)[0], 345)
        self.assertIn("el_pan_sw=0", seen_new[0])
        self.assertIn("amp_pan=80", seen_new[0])  # preserved when engine handles el_pan_sw
        self.assertIn("tuning_scale=4", seen_new[0])
        self.assertIn("tuning_root=7", seen_new[0])
        self.assertIn("bend_up=-12", seen_new[0])
        self.assertIn("bend_down=2", seen_new[0])
        self.assertIn("keyon_delay_note=14", seen_new[0])
        for tok in ("key_box1_dst=9", "key_box1_ratio=30", "key_box1_pol=1", "key_box1_bank=2",
                    "key_box1_curve=3", "key_box1_p1=10", "key_box1_p2=20", "key_box_sw2=0"):
            self.assertIn(tok, seen_new[0])
        self.assertEqual(rep_new.parts[0]["pcm_blocked"], [])
        dropped_blocks = {(i["block"], i["param"]) for i in rep_new.parts[0]["items"] if i["status"] == "dropped"}
        self.assertNotIn(("part.p3", "Micro Tuning Root"), dropped_blocks)
        self.assertFalse(any(blk == "part.keyctrl" for blk, _ in dropped_blocks))

        # Drum kit with Element Pan Switch=0 also emits el_pan_sw=0 on 0.11.3 without blocking
        drum = fx.part(1, "Kit")
        for i in range(73):
            fx.set_values(drum, ("keys", i), "drum.key", Drum_Key_Switch=0)
        fx.set_values(drum, ("keys", 0), "drum.key", Drum_Key_Switch=1, Wave_Select=0, Wave_Number=6, Pan=50)
        fx.set_values(drum, ("p1",), "part.p1", Element_Pan_Switch=0)
        seen_drum = []
        rep_drum, _, _, _ = self.convert(drum, version="0.11.3", coverage=lambda t, st: seen_drum.append(t) or [])
        self.assertEqual(rep_drum.parts[0]["pcm_blocked"], [])
        self.assertIn("drum_kit=1", seen_drum[0])
        self.assertIn("el_pan_sw=0", seen_drum[0])

        # fix() drops an unsupported key_box cleanly
        snd, _ = pcm.build(p, self.waves, {}, 0, version="0.11.3")
        gaps = [{"param": "key_box1_curve", "value": 3, "why": "w"}]
        pcm.fix(snd, gaps)
        self.assertEqual(gaps[0]["fix"], "key box 1 left out")
        self.assertFalse(any(k.startswith("key_box1_") for k in snd["part"]))

    def test_a_box_on_a_host_destination_without_a_host_target_is_named_and_does_not_block(self):
        p = self.part({1: {"Controller_Set_Source": 1, "Controller_Set_Destination": 356},  # Part Pan
                       2: {"Controller_Set_Source": 1, "Controller_Set_Destination": 160}})  # Reverb Effect Parameter 10
        seen = []
        rep, ns, _, _ = self.convert(p, coverage=lambda t, st: seen.append(t) or [])
        sec = rep.parts[0]
        self.assertEqual((ns.plugin_id, sec["pcm_blocked"]), (pcm.PLUGIN_ID, []))
        self.assertNotIn("box1_dst", seen[0])  # not in the sound
        self.assertNotIn("box2_dst", seen[0])
        self.assertEqual(sec["pcm_host_missing"], ["Part Pan", "Reverb Effect Parameter 10"])
        notes = [i["note"] for i in sec["items"] if i["param"] == "Controller Set Destination"]
        self.assertEqual(len(notes), 2)
        self.assertTrue(notes[0].endswith("Part Pan (a host target the converter does not have yet)"), notes[0])
        self.assertEqual([pcm.host_name(d) for d in (5, 30, 51, 199, 234, 374)],
                         ["Insertion Effect A Parameter 5", "Insertion Effect B Parameter 6", "Part Variation Send",
                          "Master Effect Parameter 1", "Part 2 Assignable Knob 1", "Motion Seq Length"])

    def test_a_box_on_a_switched_off_insertion_moves_nothing_and_needs_no_host_target(self):
        p = self.part({1: {"Controller_Set_Source": 1, "Controller_Set_Destination": 5},  # Insertion Effect A Parameter 5
                       2: {"Controller_Set_Source": 1, "Controller_Set_Destination": 30}})  # Insertion Effect B Parameter 6
        fx.set_values(p, ("p1",), "part.p1", _={"Insertion FX A Switch": 0, "Insertion FX B Switch": 0})
        rep, _, doc, _ = self.convert(p)
        sec = rep.parts[0]
        self.assertEqual(sec["pcm_host_missing"], [])
        self.assertFalse([i for i in sec["items"] if i["block"].startswith("part.ctrlbox")])
        self.assertFalse([c for c in doc["controls"] if c["targets"]])

    def test_a_knob_box_drives_the_plugins_knob_parameter(self):
        p = self.part({1: {"Controller_Set_Source": 9, "Controller_Set_Destination": 60, "Controller_Set_Ratio": 128 + 64}})
        _, _, doc, _ = self.convert(p)
        t = [(t["kind"], t["param"]) for c in doc["controls"] for t in c["targets"]]
        self.assertEqual(t, [("parameter", 4)])  # knob 2 is id 4 (the engine's docs/parameters.md)

    def test_pcm_needs_the_engines_coverage_tool_and_auto_is_gone(self):
        src = os.path.join(self.tmp.name, "400001-Performance.pfm")
        with open(src, "wb") as f:
            f.write(pfm.write(fx.performance(self.part())))
        old = {k: os.environ.get(k) for k in ("PERFCONV_PCBENCH", "PATH")}
        os.environ.update(PERFCONV_PCBENCH="", PATH=self.tmp.name)
        try:
            with self.assertRaises(SystemExit) as e:  # pcm is the default
                cli.main(["convert", src, "--out", os.path.join(self.tmp.name, "out"), "--plugin-dir", self.tmp.name, "--analog-engine", "surge", "--fm-engine", "fm"])
            self.assertIn("pcbench", str(e.exception))
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                cli.main(["convert", src, "--out", os.path.join(self.tmp.name, "out"), "--sample-engine", "auto"])
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


class Summary(unittest.TestCase):
    def test_reasons_are_ranked_by_the_parts_they_alone_block(self):
        parts = [{"fil_type=1"}, {"fil_type=1", "boxN_dst=50"}, {"boxN_dst=50"}, {"boxN_dst=50"}, {"keyon_delay"}, set()]
        s = report.pcm_summary([frozenset(x) for x in parts])
        self.assertEqual((s["parts"], s["covered"]), (6, 1))
        self.assertEqual(s["reasons"], [["boxN_dst=50", 3, 2], ["fil_type=1", 2, 1], ["keyon_delay", 1, 1]])
        self.assertEqual(s["combinations"], [[["boxN_dst=50", "fil_type=1"], 1]])
        s = report.pcm_summary([frozenset()] * 3, [["Part Pan"], ["Part Pan", "Tempo"], []])
        self.assertEqual((s["covered"], s["host_missing"]), (3, [("Part Pan", 2), ("Tempo", 1)]))
        self.assertIn("Host targets missing", report.pcm_summary_text(s))
        self.assertEqual(report.pcm_reason({"param": "box12_dst", "value": 50}), "boxN_dst=50")
        self.assertEqual(report.pcm_reason({"param": "box12_ratio", "value": 5}), "boxN_ratio")


class Command(Base):
    def test_pcm_coverage_counts_the_inputs_sample_parts(self):
        tool, packer, src, out = (os.path.join(self.tmp.name, n) for n in ("pcbench", "samplepack", "400001-Performance.pfm", "cov.json"))
        with open(tool, "w") as f:  # a stand-in: one gap in every sound
            f.write("#!/bin/sh\ngrep -q 'fil_type=1' \"$2\" || exit 0\necho 'not covered: element 0 fil_type=1: filter types'\nexit 1\n")
        with open(packer, "w") as f:  # a stand-in: `pack -o OUT FILE` copies the file and prints its SHA-256 as the id
            f.write("#!/bin/sh\ncp \"$4\" \"$3\"\nshasum -a 256 \"$4\"\n")
        os.chmod(tool, 0o755)
        os.chmod(packer, 0o755)
        with open(src, "wb") as f:
            f.write(pfm.write(fx.performance(self.part(filter={"Filter Type": 1}), fx.part(1, "Kit"))))
        with open(src + ".list", "w") as f:
            f.write(src + "\n")
        with redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(cli.main(["pcm-coverage", "@" + src + ".list", "--pcm-coverage", tool, "--samplepack", packer,
                                       "--package-cache", os.path.join(self.tmp.name, "cache"), "--waves", os.path.join(self.tmp.name, "sfz"),
                                       "--json", out]), 0)
        with open(out) as f:
            s = json.load(f)["summary"]
        self.assertEqual((s["parts"], s["covered"]), (2, 0))
        self.assertEqual(s["reasons"], [["Wave Number", 1, 1], ["fil_type=1", 1, 1]])
        self.assertEqual(s["unplayable"], [["no element can play", 1]])
        self.assertIn("0 / 2 fully covered, 1 best effort, 1 muted", printed.getvalue())


class Waveforms(unittest.TestCase):
    A = bytes.fromhex("1e272d15841dbddadd5503dec6a3ac43020b40c9c0a730cc5cd2f66101301338")
    B = bytes.fromhex("d9fca2910054e1d97a59a316ed2202be78ac726618907e72c581266ed13d4891")

    def banks(self):  # samplepack's docs/waveform.md, section 6
        return [(60, 127, 1, 127, 72, 0, 1, self.B, -1250, -600, 0, 0, 0, 100, 2000),
                (0, 59, 1, 127, 48, 0, 0, self.A, 0, 0, -10000, 0, 0, 0, 0),
                (0, 59, 1, 127, 48, 0, 0, self.B, 0, 0, 10000, 0, 0, 0, 0)]

    def test_the_worked_example_in_any_order(self):
        for order in ((0, 1, 2), (2, 1, 0), (1, 2, 0)):
            wid, data = pcm.waveform_file([self.banks()[i] for i in order])
            self.assertEqual(wid, "0ab2c142fc10f5f50f76c044e10942059087d87d02ff9acb6fa2edb298529e3f")
            self.assertEqual((len(data), data[:16].hex()), (204, "4f50574601000000cc000000af010c8b"))

    def test_what_the_rules_refuse(self):
        b = self.banks()
        for banks, code in (([], "WF_BANK_COUNT"), ([b[0], b[0]], "WF_DUPLICATE_BANK"),
                            ([b[1][:13] + (5, 0)], "WF_LOOP"), ([b[1][:5] + (128,) + b[1][6:]], "WF_RANGE")):
            with self.assertRaisesRegex(pcm.Refused, code):
                pcm.waveform_file(banks)


@unittest.skipUnless(os.environ.get("SAMPLEPACK"), "SAMPLEPACK (samplepack's tool) is not set")
class Packed(Base):
    """The sound through samplepack's own packer and checker."""

    def setUp(self):
        super().setUp()
        self.packs = pcm.Packs(os.environ["SAMPLEPACK"], os.path.join(self.tmp.name, "cache"), True)

    def convert1(self, *parts):
        rep, (doc, states), _, assets = performance.convert(pfm.write(fx.performance(*parts)), "t.pfm", self.waves,
                                                            performance.Plugins(contexts={pcm.PLUGIN_ID: False}), None, None,
                                                            pack_samples="test", sample_engine="pcm", pcm_coverage=COVERED, pcm_packs=self.packs)
        return rep, doc, states, assets

    def test_samples_become_packs_and_the_multisample_a_waveform_the_tool_accepts(self):
        rep, doc, states, assets = self.convert1(self.part(pitch={"Coarse Tune": 64 - 12, "Fine Tune": 63}, osc={"Note Limit Low": 30}))
        node = doc["nodes"][0]
        self.assertEqual(node["assets"], [])
        self.assertEqual([a.rsplit("/", 1)[0] for a in assets], ["Items/org.oscairn.sample-types.sample", "Items/org.oscairn.sample-types.sample", "Items/org.oscairn.sample-types.waveform"])  # the host's archive layout
        path = next(a for a in assets if a.startswith(oscairn.WAVEFORMS))
        wf, wid = assets[path], path[len(oscairn.WAVEFORMS):-4]
        self.assertEqual(hashlib.sha256(b"oscairn-waveform-1\0" + wf[16:]).hexdigest(), wid)
        with tempfile.NamedTemporaryFile(suffix=".owf") as f:
            f.write(wf)
            f.flush()
            self.assertEqual(subprocess.run([os.environ["SAMPLEPACK"], "waveform", "check", f.name]).returncode, 0)
            shown = subprocess.run([os.environ["SAMPLEPACK"], "waveform", "show", f.name], capture_output=True, text=True).stdout
        self.assertIn(f"id {wid}\n", shown)
        for p in [a for a in assets if a.startswith(oscairn.SAMPLES)]:  # each a one-record pack named by its sample id
            listed = subprocess.run([os.environ["SAMPLEPACK"], "list", assets[p]], capture_output=True, text=True).stdout
            self.assertIn(p[len(oscairn.SAMPLES):-4], listed)
            self.assertIn("# 1 records", listed)
            self.assertIn(p[len(oscairn.SAMPLES):-4], shown)
        blob = base64.b64decode(states[node["key"]].state.decode().split("\n")[1].split(" ")[67])
        self.assertEqual(struct.unpack_from("<H", blob, 4)[0], 1)  # version 1
        self.assertEqual(struct.unpack_from("<3H", blob, 16), (0, 1, 0))  # no samples, one element, no regions
        self.assertEqual(blob[-34:], struct.pack("<H", 1) + bytes.fromhex(wid))
        v1 = rep.parts[0]["pcm_v1"]
        self.assertEqual((v1["waveforms"], v1["findings"], len(v1["samples"])), ([wid], [], 2))

    def test_the_element_takes_its_limits_and_tuning_the_waveform_its_banks_own_values(self):
        snd, _ = pcm.build(self.part(pitch={"Coarse Tune": 64 - 12, "Fine Tune": 63}, osc={"Note Limit Low": 30}), self.waves, {}, 0)
        pcm.to_v1(snd, self.waves, self.packs)
        lines = snd["text"].splitlines()
        self.assertEqual(lines[0], "oscairn-sampler-sound/1")
        self.assertRegex(lines[1], r"^waveform [0-9a-f]{64}$")
        e = dict(t.split("=") for t in lines[2].split()[1:])
        self.assertEqual({k: e.get(k) for k in ("waveform", "key_lo", "key_hi", "coarse", "fine")},
                         {"waveform": "1", "key_lo": "30", "key_hi": None, "coarse": "-12", "fine": "-1"})
        self.assertFalse(any(x.startswith(("region", "sample")) for x in lines))
        wf = next(f for at, f in snd["assets"] if at.startswith(oscairn.WAVEFORMS))
        banks = [struct.unpack_from("<5BbBB", wf, 20 + 32 * 2 + 40 * k) for k in range(2)]
        self.assertEqual([b[:6] for b in banks], [(0, 59, 1, 127, 48, 0), (60, 127, 1, 127, 72, 0)])  # the provider's own banks
        self.assertEqual(struct.unpack_from("<i", wf, 20 + 64 + 40 + 12)[0], 938)  # its tune, without the element's fine tune

    def test_two_sounds_sharing_a_multisample_emit_one_waveform(self):
        rep, doc, _, assets = self.convert1(self.part(amp={"AEG Attack Time": 10}), self.part(amp={"AEG Attack Time": 90}))
        self.assertEqual(len([a for a in assets if a.startswith(oscairn.WAVEFORMS)]), 1)
        self.assertEqual(len([a for a in assets if a.startswith(oscairn.SAMPLES)]), 2)
        self.assertEqual(report.summary([rep])["pcm_v1"]["shared"][0][1], 2)

    def test_inverted_limits_keep_explicit_regions_naming_their_samples(self):
        snd, _ = pcm.build(self.part(osc={"Note Limit Low": 90, "Note Limit High": 40}), self.waves, {}, 0)
        findings = pcm.to_v1(snd, self.waves, self.packs)
        self.assertEqual(findings[0]["param"], "Explicit regions")
        lines = snd["text"].splitlines()
        self.assertTrue(all(re.match(r"sample sample:[0-9a-f]{64}$", x) for x in lines if x.startswith("sample")))
        self.assertTrue(any(x.startswith("region") for x in lines))
        self.assertNotIn("waveform", snd["text"].split("element", 1)[0].replace("oscairn-sampler-sound/1", ""))
        self.assertEqual([a.rsplit("/", 1)[0] for a, _ in snd["assets"]], ["Items/org.oscairn.sample-types.sample", "Items/org.oscairn.sample-types.sample"])


class Archive(Base):
    def test_the_host_layout_and_entry_order(self):
        # two sounds: the first uses samples a, b (waveform W1), the second a, c (W2); then an ordinary file
        root = os.path.join(self.tmp.name, "lib")
        item = os.path.join(root, "Performances", "P.oscairn")
        os.makedirs(item)
        with open(os.path.join(item, "performance.json"), "w") as f:
            json.dump({"nodes": []}, f)
        ids = {n: hashlib.sha256(n.encode()).hexdigest() for n in "abcdw"}
        packs = [f"{oscairn.SAMPLES}{ids[n]}.osp" for n in "abc"] + [f"{oscairn.WAVEFORMS}{ids[n]}.owf" for n in "wd"]
        packs.insert(1, f"{oscairn.WAVEFORMS}{ids['w']}.owf")  # a waveform listed among the samples still goes after them
        for r in packs:
            os.makedirs(os.path.join(root, os.path.dirname(r)), exist_ok=True)
            with open(os.path.join(root, r), "wb") as f:
                f.write(bytes(40000) + r.encode())  # mostly zero, as a pack's pages are
        path = os.path.join(self.tmp.name, "x.olib")
        manifest = oscairn.write_archive(path, "lib-id", "Lib", root, [("performance", "0123456789abcdef", "Lead", "Performances/P.oscairn")],
                                         packs={"Performances/P.oscairn": packs})
        import zipfile
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            self.assertEqual(infos[0].filename, "library.json")
            lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
            listing = json.loads(z.read(f"blobs/{lib_part['listing']['sha256'][:2]}/{lib_part['listing']['sha256']}"))
            names = [f["path"] for f in listing["files"]]
            self.assertEqual(names, [f"{oscairn.SAMPLES}{ids[n]}.osp" for n in "abc"] + [f"{oscairn.WAVEFORMS}{ids[n]}.owf" for n in "wd"] +
                             ["Performances/P.oscairn/performance.json",
                              "Types/org.oscairn.sample-types/sample.json", "Types/org.oscairn.sample-types/waveform.json"])
            files = oscairn.read_part(z, lib_part)
            # the host's types, declared and named, so a device without the types package installs it
            self.assertEqual(json.loads(files["Types/org.oscairn.sample-types/waveform.json"])["folder"], "Items/org.oscairn.sample-types.waveform")
            self.assertEqual(json.loads(files["Types/org.oscairn.sample-types/sample.json"])["folder"], "Items/org.oscairn.sample-types.sample")
            self.assertEqual(manifest["dependencies"], {"packages": [{"id": "org.oscairn.sample-types", "version": "1.0.2"}]})
            # sparse .osp files in their pack compress well
            sample_pack = listing["packs"][listing["files"][0]["pack"]]
            self.assertLess(sample_pack["size"], 5000)
        self.assertNotIn("assets", manifest)
        self.assertFalse(any(n.startswith("Assets/") for n in names))
        self.assertTrue(all(re.fullmatch(r"Items/org\.oscairn\.sample-types\.(sample/[0-9a-f]{64}\.osp|waveform/[0-9a-f]{64}\.owf)", n) for n in names if n.startswith((oscairn.SAMPLES, oscairn.WAVEFORMS))))
        plain = oscairn.write_archive(path, "lib-id", "Lib", root, [("performance", "0123456789abcdef", "Lead", "Performances/P.oscairn")])
        self.assertNotIn("dependencies", plain)  # no samples, no types
        _, plain_files = oscairn.read_archive(path)
        self.assertEqual(list(plain_files), ["Performances/P.oscairn/performance.json"])

    def test_the_command_writes_the_packs_first_without_node_assets(self):
        tool, packer, src = (os.path.join(self.tmp.name, n) for n in ("pcbench", "samplepack", "400001-Performance.pfm"))
        with open(tool, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        with open(packer, "w") as f:
            f.write("#!/bin/sh\ncp \"$4\" \"$3\"\nshasum -a 256 \"$4\"\n")
        os.chmod(tool, 0o755)
        os.chmod(packer, 0o755)
        with open(src, "wb") as f:
            f.write(pfm.write(fx.performance(self.part())))
        out = os.path.join(self.tmp.name, "out")
        with redirect_stdout(io.StringIO()):
            cli.main(["convert", src, "--out", out, "--name", "T", "--pcm-coverage", tool, "--samplepack", packer, "--package-cache", os.path.join(self.tmp.name, "cache"),
                      "--waves", os.path.join(self.tmp.name, "sfz"), "--plugin-dir", self.tmp.name, "--analog-engine", "surge",
                      "--fm-engine", "fm", "--sample-library", "test"])  # a sample library does not take the packs: they stay in the archive
        _, files = oscairn.read_archive(os.path.join(out, "T.olib"))
        names = list(files)
        self.assertEqual([n.rsplit("/", 1)[0] for n in names[:3]], ["Items/org.oscairn.sample-types.sample", "Items/org.oscairn.sample-types.sample", "Items/org.oscairn.sample-types.waveform"])
        doc = json.loads(next(v for n, v in files.items() if n.endswith("performance.json")))
        self.assertEqual([n["assets"] for n in doc["nodes"] if n["plugin"]["id"] == pcm.PLUGIN_ID],
                         [[oscairn.model_asset(pcm.MODEL_ITEM_TYPE, pcm.MODEL_AWM2, pcm.MODEL_AWM2_SHA256)]])


@unittest.skipUnless(os.environ.get("PCBENCH") and os.environ.get("SAMPLEPACK"), "PCBENCH (the engine's pcbench) and SAMPLEPACK are not set")
class TheEngine(Base):
    """The engine's own report, from the pcbench built with the plugin, on real packs and waveforms."""

    def setUp(self):
        super().setUp()
        self.packs = pcm.Packs(os.environ["SAMPLEPACK"], os.path.join(self.tmp.name, "cache"), True)

    def test_its_verdict_decides(self):
        cov = pcm.Coverage(os.environ["PCBENCH"])
        p = self.part(filter={"Filter Type": 0})
        rep, ns, _, _ = self.convert(p, coverage=cov)
        self.assertEqual(rep.parts[0]["pcm_blocked"], [])
        self.assertEqual(ns.plugin_id, pcm.PLUGIN_ID)
        p = self.part(filter={"Filter Type": 0}, pitch={"Random Pitch Depth": 9})  # 0.5.0: the part LFO, offsets, random pitch
        fx.set_values(p, ("p2",), "part.p2", Filter_Cutoff_Frequency=70)
        self.assertEqual(self.convert(p, coverage=cov)[0].parts[0]["pcm_blocked"], [])
        fx.set_values(p, ("lfo",), "part.lfo", LFO_Destination_1=67)  # a destination 0.5.0 does not move yet, its depth from a box
        fx.set_values(p, ("ctrlbox", 0), "part.ctrlbox", Controller_Set_Switch=1, Controller_Set_Source=1, Controller_Set_Destination=57)
        self.assertEqual(self.convert(p, coverage=cov)[0].parts[0]["pcm_blocked"], [])  # 0.11.0 covers plfo_dst1=67
        rep, ns, _, _ = self.convert(self.part(filter={"Filter Type": 13}), coverage=cov)  # DualLPF: still not built by 0.9.4
        self.assertEqual(rep.parts[0]["pcm_blocked"], [])  # 0.11.0 covers DualLPF (type 13)
        self.assertEqual(ns.plugin_id, pcm.PLUGIN_ID)

    def test_filter_type_21_with_the_element_eq_is_taken_with_the_eq_left_out(self):
        cov = pcm.Coverage(os.environ["PCBENCH"])
        for eq in ({"EQ Type": 0, "EQ 1 Gain": 70, "EQ 2 Gain": 58}, {"EQ Type": 1, "EQ 1 Gain": 70, "EQ Q": 8}):  # 2-band, parametric
            with self.subTest(eq=eq):
                rep, ns, _, _ = self.convert(self.part(filter={"Filter Type": 21, **eq}), coverage=cov)
                self.assertEqual(ns.plugin_id, pcm.PLUGIN_ID)
                self.assertEqual(rep.parts[0]["pcm_blocked"], [])  # 0.11.0 covers element EQ with filter type 21

    def test_0_7_0_covers_filter_type_3_at_a_low_resonance(self):
        rep, ns, _, _ = self.convert(self.part(filter={"Filter Type": 3, "Filter Resonance/ Width": 40}), coverage=pcm.Coverage(os.environ["PCBENCH"]))
        self.assertEqual(rep.parts[0]["pcm_blocked"], [])
        self.assertEqual(ns.plugin_id, pcm.PLUGIN_ID)

    def twelve(self):
        p = fx.part(0, "Keys", elements=12)
        for i in range(12):
            fx.set_values(p, ("elements", i, "osc"), "el.osc", Wave_Select=0, Wave_Number=6)
            fx.set_values(p, ("elements", i, "e1"), "el.e1", Element_Switch=1)
        return p

    def test_element_number_12_is_covered(self):
        snd, blockers, why = pcm.choose("pcm", self.twelve(), self.waves, {}, 0, pcm.Coverage(os.environ["PCBENCH"]), self.packs)
        self.assertEqual((blockers, why), ([], None))
        self.assertIn("element_number=12", snd["text"])
        self.assertEqual(len([a for a, _ in snd["assets"] if a.startswith(oscairn.WAVEFORMS)]), 1)  # the twelve share one waveform

    def test_the_plugin_loads_the_state_and_the_snapshot(self):
        src, plugin = os.environ.get("PCM_SOURCE"), os.environ.get("PCM_PLUGIN")
        if not (src and plugin):
            self.skipTest("PCM_SOURCE and PCM_PLUGIN (the built plugin) are not set")
        cov = pcm.Coverage(os.environ["PCBENCH"])
        p = self.twelve()  # element 12 among them; best effort: thru, the random pan left out
        fx.set_values(p, ("elements", 0, "filter"), "el.filter", Filter_Type=6)
        fx.set_values(p, ("elements", 0, "osc"), "el.osc", Random_Pan_Depth=20)
        _, ns, _, assets = self.convert(p, coverage=cov)
        _, snap, _, _ = self.convert(p, coverage=cov, contexts=True)
        tmp = self.tmp.name
        lib = os.path.join(tmp, "library")  # the host's store: waveforms as <id>.owf, the packs listed by `samplepack list`
        os.makedirs(lib)
        index = []
        for at, f in assets.items():
            if at.startswith(oscairn.WAVEFORMS):
                with open(os.path.join(lib, os.path.basename(at)), "wb") as fh:
                    fh.write(f)
            else:
                listed = subprocess.run([os.environ["SAMPLEPACK"], "list", f], capture_output=True, text=True).stdout
                index += [f"{ln.split()[0]} {f} {' '.join(ln.split()[1:4])}" for ln in listed.splitlines() if not ln.startswith("#")]
        exe, state, snapshot, text, store = (os.path.join(tmp, n) for n in ("check", "state", "snapshot", "text", "store"))
        lines = ns.state.decode().split("\n")
        tokens = lines[1].split(" ")
        blob = base64.b64decode(tokens[67])
        blob_text = pcm.choose("pcm", p, self.waves, {}, 0, cov, self.packs)[0]["text"]  # the same sound as text
        with_text = lines[0] + "\n" + " ".join(tokens[:67] + [base64.b64encode(blob_text.encode()).decode()] + tokens[68:]) + "\n"
        self.assertEqual(blob[:4], b"OSMP")
        for path, data in ((state, ns.state), (snapshot, snap.state), (text, with_text.encode()), (store, "\n".join(index).encode())):
            with open(path, "wb") as f:
                f.write(data)
        here = os.path.dirname(os.path.abspath(__file__))
        subprocess.run(["c++", "-std=c++17", "-O1", "-I", os.path.join(src, "tests"), "-I", os.path.join(src, "third_party/clap/include"),
                        "-I", os.path.join(src, "third_party/oscairn-clap/include"), os.path.join(here, "pcm_state_check.cpp"), "-o", exe],
                       check=True)
        r = subprocess.run([exe, plugin, lib, state, snapshot, "72", text, store], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
