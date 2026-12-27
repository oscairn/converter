"""AWM2 Part -> the sample engine's sound (org.oscairn.sampler), where the engine covers everything the Part uses.

The sound (the engine's docs/sound-format.md, v1) is the Part's elements in their raw units, each playing the wave
provider's key banks as a waveform (or, where that cannot be, explicit regions), and the samples as references to
one-record Oscairn Sample Packs. Element parameters take the ids of the engine's
core/params.inc (awm2.ELEMENT_OPCODES names most of them), part
parameters those of core/partparams.inc: bend range, mono, key assign, portamento, velocity sensitivity, the controller boxes
raw and the knob values. perfconv/pcm_params.json (tools/import_pcm_params.py) holds the ids, their order, ranges and
defaults with the commit and SHA-256s of the lists; tests/test_pcm.py fails when it is stale.

What the engine covers is its own verdict: `Coverage` runs `pcbench coverage` (built from the plugin's source) on the
sound's text form, against a store folder holding the packs and waveforms the sound names. The converter adds what the format cannot hold (BLOCKED_ELEMENT, BLOCKED_PART, Part offsets whose
step is not known, boxes 17-32, ...). Best effort: what either reports is left out or neutralised (build, fix) and
listed per Part; a Part that cannot play at all (a drum kit, no element left) is
muted. A box on a host destination (HOST: the insertion and system effects, the sends, Part Volume, the
part knobs, the non-tone-generator parameters) stays outside the sound and is converted by controls.Part, or, where
the converter has no host target for it yet, reported by name (`host_missing`) without blocking the Part; every other box is the engine's, and one from a knob, the ribbon or the
switches drives the plugin's parameter of that source (ids 3-13, the same as Oscairn VA's: va.source_param).

Held outside the sound: the Part's level and pan, its key and velocity limits, Note Shift and
the Zone's shift (Oscairn's zones on the wire), the HOST boxes, insertion effects (the chain; elements play on the
main output, `split_outputs` 0).
"""
import base64
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import zlib

from . import oscairn
from .sources.yamaha import awm2, pfm

PLUGIN_ID = "org.oscairn.sampler"
PLUGIN_FILE = "oscairn-sampler.clap"
CONTEXTS = 8  # the plugin's sound contexts: its snapshot has a line for each
HEADER6, SNAPSHOT6 = "oscairn-sampler-state 6", "oscairn-sampler-contexts/6"  # 0.10.0+: 6 extra box destinations after element levels
HEADER, SNAPSHOT = "oscairn-sampler-state 4", "oscairn-sampler-contexts/4"
HEADER3, SNAPSHOT3 = "oscairn-sampler-state 3", "oscairn-sampler-contexts/3"  # 0.9.15 and before: no element levels
MODELS_FROM = (0, 10, 3)  # the first Sampler release with models (asset-based models)
MODEL_ITEMS_FROM = (0, 12, 0)  # the first Sampler release with RFC 0052 library-item models (org.oscairn.sampler.yamaha)
V0_11_FROM = (0, 11, 0)  # the first Sampler release with drum kits, detune, pan_scaling, fine_keyfollow, key_assign, part_aeg_* offsets
V0_11_2_FROM = (0, 11, 2)  # the first Sampler release with controller boxes 17-32 (box17..32_*, box_sw17..32)
V0_11_3_FROM = (0, 11, 3)  # the first Sampler release with tuning_scale/root, el_pan_sw, key_box1..4, key_box_sw1..4, full bend range
V0_15_0_FROM = (0, 15, 0)  # the first Sampler release with ZEN-Core 1C (VA/SuperSAW/Noise oscs, pair structures, PKG/LPF2/LPF3, elfo2, estep, roland-zencore model)
MODEL_ITEM_TYPE = "org.oscairn.sampler.model"
MODEL_AWM2 = "org.oscairn.sampler.yamaha-awm2"  # the Yamaha AWM2 model ID (Models/*.osampler-model)
MODEL_AWM2_SHA256 = "3203fdce8476b80b08a7846ee15c1a17baf341ba44205419c63f74868de417be"
MODEL_ROLAND_ZENCORE = "org.oscairn.sampler.roland-zencore"  # the Roland ZEN-Core model ID (Models-Roland/*.osampler-model)
MODEL_ROLAND_ZENCORE_SHA256 = "cb533a454156a80d930f10f61721af809aba91e1ca9c638fe7a73a5d0f26bc09"
PART_COUNT_0_10 = 185  # part parameters before 0.11.0 (0..184, ending with drum_kit)
ELEMENT_COUNT_0_10 = 144  # element parameters before 0.11.0 (0..143, ending with key_output)
PART_COUNT_0_11 = 186  # part parameters in 0.11.0-0.11.1 (0..185, ending with detune)
ELEMENT_COUNT_0_11 = 147  # element parameters in 0.11.0-0.11.1 (0..146, ending with key_assign)
PART_COUNT_0_11_2 = 314  # part parameters in 0.11.2 (0..313, ending with box32_p2)
ELEMENT_COUNT_0_11_2 = 163  # element parameters in 0.11.2 (0..162, ending with box_sw32)
PART_COUNT_0_11_3 = 345  # part parameters in 0.11.3-0.14.x (0..344, ending with key_box4_p2)
ELEMENT_COUNT_0_11_3 = 167  # element parameters in 0.11.3-0.14.x (0..166, ending with key_box_sw4)
V0_11_ELEMENT = frozenset({"pan_scaling", "fine_keyfollow", "key_assign"})
V0_11_2_ELEMENT = frozenset(f"box_sw{n}" for n in range(17, 33))
V0_11_3_ELEMENT = frozenset(f"key_box_sw{n}" for n in range(1, 5))
OLD_PART_RANGES_0_11_2 = {"bend_up": (0, 24), "bend_down": (-48, 0)}  # widened to -48..+24 in 0.11.3
MOTION_LANES_FROM, MOTION_LANE_PARAM = (0, 13, 5), 71  # the first Sampler release with Motion Lanes 1-4 (box sources 18-21) as ids 71-74
FOLLOWERS_FROM, FOLLOWER_PARAM = (0, 13, 9), 75  # the first Sampler release with Envelope Followers 1-16 (box sources 22-37) as ids 75-90
V0_13_4_FROM = (0, 13, 4)  # sounds of LIMITS' size and element numbers to 128; before: LIMITS_0_13_3 and 32
KEY_BOX_FIELDS = [("dst", "Destination", 0), ("ratio", "Ratio", 128), ("pol", "Polarity", 0),
                  ("bank", "Curve Bank", 0), ("curve", "Curve Type", 0),
                  ("p1", "Curve Parameter 1", 0), ("p2", "Curve Parameter 2", 0)]
V0_11_AEG_OFFSETS = {"AEG Attack Time": "part_aeg_attack", "AEG Decay Time": "part_aeg_decay",
                     "AEG Sustain Level": "part_aeg_sustain", "AEG Release Time": "part_aeg_release"}
ELEMENT_LEVELS = 32  # format 4 (0.9.16 on): Element 1-32 Level after the Output Bus, 0
EXTRA_DESTINATIONS = 6  # format 6 (0.10.0 on): FEG/AEG time/decay box destinations after Element 1-32 Level, 0
POLYPHONY = 64  # the shell's default
DESTINATIONS = 11  # parameters 14-24, the box destinations: offsets, 0 here
MOD_WHEEL, ELFO = 1, {64: "elfo_pitch_ratio", 65: "elfo_amp_ratio"}  # the mod wheel's element LFO boxes are element ratios
PART_VOLUME = 55  # a box on it is the part's level (controls.py), not the engine's
# Box destinations outside the sound, the host's (controls.Part takes them): the insertion effects'
# parameters (1-48; they become effect targets), the sends (50, 51), Part Volume, the reverb, variation and
# master effects' parameters (151-222), the part knobs (226-353), the non-tone-generator parameters (354-374) and the VCM Rotary's.
VCM_ROTARY = frozenset(range(377, 401))  # VCM Rotary Parameter 1-24
HOST = frozenset(range(1, 49)) | {50, 51, PART_VOLUME} | frozenset(range(151, 223)) | frozenset(range(226, 375)) | VCM_ROTARY
_NON_TG = ("Performance Volume", "Performance Pan", "Part Pan", "Portamento Time", "Variation Return", "Reverb Return", "Tempo",
           "Arp Gate Time", "Arp Velocity", "Arp Quantize Value", "Arp Quantize Strength", "Arp Octave Shift", "Arp Octave Range",
           "Arp / Motion Seq Swing", "Arp Unit Multiply", "Motion Seq Amplitude", "Motion Seq Shape", "Motion Seq Smooth",
           "Motion Seq Random", "Motion Seq Grid", "Motion Seq Length")


def host_name(dst):
    """The name of a HOST destination, or of one of the Part LFO's (the host's for its slots on an insertion: lfo.py)."""
    for first, what in ((1, "Insertion Effect A"), (25, "Insertion Effect B"), (151, "Reverb Effect"), (175, "Variation Effect"),
                        (199, "Master Effect"), (377, "VCM Rotary")):
        if first <= dst < first + 24:
            return f"{what} Parameter {dst - first + 1}"
    if 226 <= dst <= 353:
        return f"Part {(dst - 226) // 8 + 1} Assignable Knob {(dst - 226) % 8 + 1}"
    return {50: "Part Reverb Send", 51: "Part Variation Send", PART_VOLUME: "Part Volume", 56: "Part LFO Speed",
            57: "Part LFO Depth 1", 58: "Part LFO Depth 2", 59: "Part LFO Depth 3"}.get(dst) or _NON_TG[dst - 354]


def host_missing(p, targets):
    """[(box number, destination)] for the Part's active boxes on HOST destinations the converter has no host target for
    (`targets`: the destinations it has one for besides Part Volume, such as insertion parameters)."""
    return [(k, b["Controller Set Destination"]) for k, b in enumerate((pfm.decode(raw, "part.ctrlbox") for raw in p["ctrlbox"]), 1)
            if b["Controller Set Switch"] and b["Controller Set Destination"] in HOST - {PART_VOLUME} - set(targets)]

with open(os.path.join(os.path.dirname(__file__), "pcm_params.json")) as _f:
    TABLE = json.load(_f)
ELEMENT = {r[0]: (i, *r[1:]) for i, r in enumerate(TABLE["element"])}  # id: (index, low, high, default)
ELEMENT["element_number"] = (ELEMENT["element_number"][0], 1, 128, 1)  # since 0.13.4; the table is 0.11.3's, 1-32
PART = {r[0]: (i, *r[1:]) for i, r in enumerate(TABLE["part"])}

# (block, key, id, offset): id value = stored value - offset.
ELEMENT_KEYS = [(b, k, op.removeprefix("oscairn_"), off) for b, k, op, off in awm2.ELEMENT_OPCODES] + \
    [("amp", k, op.removeprefix("oscairn_"), off) for k, op, off in awm2.LEVEL_SCALING] + [
    ("osc", "Element Pan", "amp_pan", 0), ("osc", "Random Pan Depth", "pan_random", 0), ("osc", "Alternate Pan Depth", "pan_alternate", 64),
    ("osc", "Velocity Cross Fade", "vel_xfade", 0), ("osc", "XA Control", "xa_control", 0), ("osc", "Element Group Number", "element_group", -1),
    ("osc", "Element Connection Switch", "element_connection", 0), ("e1", "Half Damper Switch", "half_damper", 0),
    ("amp", "Half Damper Time", "half_damper_time", 0), ("filter", "Filter Type", "fil_type", 0), ("filter", "Distance", "fil_distance", 128),
    ("filter", "EQ Type", "eq_type", 0), ("filter", "EQ Q", "eq_q", 0), ("filter", "EQ 1 Frequency", "eq_freq1", 0),
    ("filter", "EQ 1 Gain", "eq_gain1", 0), ("filter", "EQ 2 Frequency", "eq_freq2", 0), ("filter", "EQ 2 Gain", "eq_gain2", 0),
    ("filter", "HPF Cutoff Key Follow Sensitivity", "fil_hpf_keyfollow", 0),
    ("pitch", "Pitch Key Follow Sensitivity", "pitch_keyfollow", 0), ("pitch", "Pitch Key Follow Sensitivity Center Note", "pitch_keyfollow_center", 0),
    ("filter", "LFO Wave", "elfo_wave", 0), ("filter", "LFO Key On Reset", "elfo_keyon_reset", 0), ("filter", "LFO Delay Time", "elfo_delay", 0),
    ("filter", "LFO Speed", "elfo_speed", 0), ("filter", "LFO Amplitude Modulation Depth", "elfo_amp_depth", 0),
    ("filter", "LFO Pitch Modulation Depth", "elfo_pitch_depth", 0), ("filter", "LFO Filter Modulation Depth", "elfo_filter_depth", 0),
    ("filter", "LFO Fade In Time", "elfo_fade", 0)] + \
    [("filter", f"Filter Cutoff Scaling Break Point {n}", f"fil_scaling_key{n}", 0) for n in range(1, 5)] + \
    [("filter", f"Filter Cutoff Scaling Offset {n}", f"fil_scaling_offset{n}", 128) for n in range(1, 5)] + \
    [("e1", f"Controller Set {n} Switch", f"box_sw{n}", 0) for n in range(1, 33)] + \
    [("e1", f"Key Controller Set {n} Switch", f"key_box_sw{n}", 0) for n in range(1, 5)] + \
    [("filter", "Part LFO Phase Offset +0, +90, +120,", "plfo_phase_offset", 0), ("filter", "Filter Resonance Velocity Sensitivity", "fil_res_velsens", 64),
     ("pitch", "Pitch Velocity Sensitivity", "pitch_velsens", 64), ("pitch", "Random Pitch Depth", "pitch_random", 0)] + \
    [("filter", f"Part LFO Destination {n} Depth Ratio", f"plfo_ratio{n}", 0) for n in (1, 2, 3)] + \
    [("e1", f"LFO Box{n} Switch", f"plfo_box_sw{n}", 0) for n in (1, 2, 3)] + \
    [("osc", "Scaling Pan Depth", "pan_scaling", 64), ("pitch", "Fine Tune Key Follow Scaling Sensitivity", "fine_keyfollow", 64)]
# The part LFO (part.lfo; its tempo sync is in part.p1): (block, key, id, offset).
PART_LFO = [("lfo", "LFO Wave", "plfo_wave", 0), ("lfo", "LFO Speed", "plfo_speed", 0), ("lfo", "LFO Phase", "plfo_phase", 0),
            ("p1", "LFO Tempo Sync", "plfo_tempo_sync", 0), ("lfo", "LFO Tempo Speed", "plfo_tempo_speed", 0),
            ("lfo", "LFO Delay Time", "plfo_delay", 0), ("lfo", "LFO Fade In Time", "plfo_fade_in", 0), ("lfo", "LFO Hold Time", "plfo_hold", 0),
            ("lfo", "LFO Fade Out Time", "plfo_fade_out", 0), ("lfo", "LFO Key On Reset", "plfo_keyon_reset", 0),
            ("lfo", "User LFO Cycle", "plfo_user_cycle", 0), ("lfo", "User LFO Slope", "plfo_user_slope", 0),
            ("lfo", "Part LFO Random Speed Depth", "plfo_random_speed", 0)] + \
    [("lfo", f"LFO {k} {n}", f"plfo_{pid}{n}", 0) for n in (1, 2, 3) for k, pid in (("Destination", "dst"), ("Depth", "depth"))] + \
    [("lfo", f"User LFO Step Value {n}", f"plfo_user_step{n}", 64) for n in range(1, 17)]
# The Part offsets the engine applies itself (part.p2 and the Performance's, -64..+63): Part offset key -> id.
PART_OFFSET_IDS = {"Filter Cutoff Frequency": "part_cutoff", "Filter Resonance/ Width": "part_resonance", "FEG Depth": "part_feg_depth"}
# The plugin parameters a scene's Part offsets move, by the memorize switch that recalls them (measured: cutoff, resonance and filter
# envelope depth come with the mix): Part offset key -> (parameter, the sound's value it adds to or None: it is the offset itself, steps a
# unit, the parameter's range).
SCENE_OFFSETS = {"mix": {"Filter Cutoff Frequency": (66, "part_cutoff", 1, -64, 63), "Filter Resonance/ Width": (15, "part_resonance", 2, -128, 128),
                         "FEG Depth": (20, "part_feg_depth", 2, -64, 64)},
                 "aeg": {"AEG Attack Time": (67, None, 1, -64, 63), "AEG Decay Time": (68, None, 1, -64, 63),
                         "AEG Sustain Level": (69, None, 1, -64, 63), "AEG Release Time": (70, None, 1, -64, 63)}}
# Element values the format has no place for, at the value that changes nothing (the engine's docs/coverage.md: "no").
BLOCKED_ELEMENT = {("osc", "Scaling Pan Depth"): 64, ("pitch", "Fine Tune Key Follow Scaling Sensitivity"): 64}
# Part values likewise: block, key, the neutral value.
BLOCKED_PART = [("p3", "Detune", 128), ("p3", "Micro Tuning Scale", 0), ("p1", "Element Pan Switch", 1)]
# Part values the sound holds (read when the Part goes to the engine).
PART_READ = [("p1", "Mono/Poly Mode"), ("p1", "Key Assign Mode"), ("p1", "Portamento Switch"), ("p3", "Pitch Bend Range Upper"), ("p3", "Pitch Bend Range Lower"),
             ("p3", "Portamento Time"), ("p3", "Portamento Mode"), ("p3", "Portamento Time Mode"), ("p2", "Velocity Sensitivity Depth"), ("p2", "Velocity Sensitivity Offset")] + \
    [(b, k) for b, k, _ in BLOCKED_PART] + [(b, k) for b, k, _, _ in PART_LFO] + [("p2", k) for k in PART_OFFSET_IDS]


DROPPED, APPROXIMATED = "dropped", "approximated"  # report.py's statuses
LIMITS = {"elements": 73, "regions": 4096, "samples": 4096}  # the format's (docs/sound-format.md)
LIMITS_0_13_3 = {"elements": 32, "regions": 1024, "samples": 1024}
LOW_PASS = {1, 2, 3, 13, 17}  # LPF24A, LPF18, LPF18s, DualLPF, LPF12+BPF6: played as type 0, the engine's two low-pass sections
DRUM_KEY_FIRST, DRUM_KEY_LIMIT = 24, 73  # C0..C6 (notes 24..96)
DRUM_FILTER_TYPE, DRUM_FILTER_GAIN = 4, 255  # LPF12+HPF12 with +3.25 dB passband gain to match the reference
# (drum.key field, element parameter id, offset): value = stored - offset.
DRUM_KEYS = [
    ("Receive Note Off", "receive_note_off", 0), ("Alternate Group", "alternate_group", 0),
    ("Pan", "amp_pan", 0), ("Random Pan Depth", "pan_random", 0), ("Alternate Pan Depth", "pan_alternate", 64),
    ("Drum Key Connection Switch", "element_connection", 0), ("Drum Key Output Select", "key_output", 0),
    ("Drum Key Level", "amp_level", 0), ("Level Velocity Sensitivity", "amp_velsens", 64),
    ("AEG Attack Time", "ampeg_attack", 0), ("AEG Decay 1 Time", "ampeg_decay1", 0),
    ("AEG Decay 2 Time", "ampeg_decay2", 0), ("AEG Decay 1 Level", "ampeg_decay1_level", 0),
    ("Pitch Velocity Sensitivity", "pitch_velsens", 64),
    ("LPF Cutoff Frequency", "fil_cutoff", 0), ("LPF Cutoff Velocity Sensitivity", "fil_velsens", 64),
    ("LPF Resonance", "fil_resonance", 0), ("HPF Cutoff Frequency", "fil_hpf_cutoff", 0),
    ("EQ Type", "eq_type", 0), ("EQ Q", "eq_q", 0), ("EQ 1 Frequency", "eq_freq1", 0),
    ("EQ 1 Gain", "eq_gain1", 0), ("EQ 2 Frequency", "eq_freq2", 0), ("EQ 2 Gain", "eq_gain2", 0),
]


def _version(version):
    return tuple(int(x) for x in version.split("."))


def _v0_11(version):
    return _version(version) >= V0_11_FROM


def _v0_11_2(version):
    return _version(version) >= V0_11_2_FROM


def _v0_11_3(version):
    return _version(version) >= V0_11_3_FROM


def _v0_13_4(version):
    return _version(version) >= V0_13_4_FROM


def _v0_15_0(version):
    return _version(version) >= V0_15_0_FROM


def _param_counts(version):
    if version is None or _v0_15_0(version):
        return len(PART), len(ELEMENT)
    if _v0_11_3(version):
        return PART_COUNT_0_11_3, ELEMENT_COUNT_0_11_3
    if _v0_11_2(version):
        return PART_COUNT_0_11_2, ELEMENT_COUNT_0_11_2
    if _v0_11(version):
        return PART_COUNT_0_11, ELEMENT_COUNT_0_11
    return PART_COUNT_0_10, ELEMENT_COUNT_0_10


def build(p, waves, offsets, portamento_master, key_assign="source", version="0.10.2"):
    """The sound's tables from an AWM2 or Drum Part, with what the format cannot hold left out, clamped or neutralised:
    ({"part": {id: value}, "elements": [{id: value}], "numbers": [the element's number in the Part, or drum key MIDI note], "regions": [...],
    "files": [sample file], "part_offsets": {id: value}}, blockers: [{"param", "value", "why", "fix", "status"}]). `offsets`: the Performance's,
    {Part offset key: value - 64}. `key_assign`: "source" carries the source's Key Assign Mode; "single" writes every Part as Single, a difference
    from the source (its Multi stacks a voice on every strike of a sounding key)."""
    blockers = []
    limits = LIMITS if _v0_13_4(version) else LIMITS_0_13_3
    new, v0112, v0113, drum = _v0_11(version), _v0_11_2(version), _v0_11_3(version), p["engine"] == 1

    def block(param, value, why, fix="left out", status=DROPPED):
        b = {"param": param, "value": value, "why": why, "fix": fix, "status": status}
        if b not in blockers:
            blockers.append(b)

    p1, p2, p3, lfo = (pfm.decode(p[k], "part." + k) for k in ("p1", "p2", "p3", "lfo"))
    by = {"p1": p1, "p2": p2, "p3": p3, "lfo": lfo}
    for b, key, neutral in BLOCKED_PART:
        if new and key == "Detune":
            continue
        if v0113 and key in ("Micro Tuning Scale", "Element Pan Switch"):
            continue
        if by[b][key] != neutral:
            if key == "Element Pan Switch":
                block(key, by[b][key], "not in the engine's sound format", "the element pans centred, as the switch does", APPROXIMATED)
            else:
                block(key, by[b][key], "not in the engine's sound format")
    steps = {k: p2[k] - 64 + offsets.get(k, 0) for k in (*awm2.PART_OFFSETS, *PART_OFFSET_IDS)}
    boxes = [pfm.decode(b, "part.ctrlbox") for b in p["ctrlbox"]]
    part = {"bend_up": p3["Pitch Bend Range Upper"] - 64, "bend_down": p3["Pitch Bend Range Lower"] - 64,
            "mono": int(p1["Mono/Poly Mode"] == 0), "key_assign": p1["Key Assign Mode"] if key_assign == "source" else 0,  # both 0 single, 1 multi
            **({"portamento": p3["Portamento Time"], "portamento_mode": p3["Portamento Mode"],
                "portamento_time_mode": p3["Portamento Time Mode"]} if p1["Portamento Switch"] and portamento_master else {}),
            "vel_depth": p2["Velocity Sensitivity Depth"], "vel_offset": p2["Velocity Sensitivity Offset"],
            **{pid: by[b][key] - off for b, key, pid, off in PART_LFO}, **{pid: steps[k] for k, pid in PART_OFFSET_IDS.items()}}
    if new:
        part["detune"] = p3["Detune"] - 128
    if v0113:
        part["el_pan_sw"] = p1["Element Pan Switch"]
        part["tuning_scale"] = p3["Micro Tuning Scale"]
        part["tuning_root"] = p3["Micro Tuning Root"]
    if drum:
        part["drum_kit"] = 1
    part_offsets = {}
    if new:
        for k, pid in V0_11_AEG_OFFSETS.items():
            if steps[k]:
                clamped = min(63, max(-64, steps[k]))
                if clamped != steps[k]:
                    block(pid, steps[k], "outside the engine's range -64-63", f"clamped to {clamped}", APPROXIMATED)
                if clamped:
                    part_offsets[pid] = clamped
    box_limit = 32 if v0112 else 16
    if not v0112:
        for n, b in enumerate(boxes[16:], 17):
            if b["Controller Set Switch"] and b["Controller Set Destination"] not in HOST:
                block("Controller Set 17-32", n, "the engine's sound holds controller boxes 1-16")
    for n, b in enumerate(boxes[:box_limit], 1):
        on = b["Controller Set Switch"] and b["Controller Set Destination"] not in HOST and not \
            (b["Controller Set Source"] == MOD_WHEEL and b["Controller Set Destination"] in ELFO)
        if not on:
            continue  # the engine's defaults: no destination
        part.update({f"box{n}_src": b["Controller Set Source"], f"box{n}_dst": b["Controller Set Destination"],
                     f"box{n}_ratio": b["Controller Set Ratio"] - 128, f"box{n}_pol": b["Controller Set Polarity"],
                     f"box{n}_bank": b["Controller Set Curve Bank"], f"box{n}_curve": b["Controller Set Curve Type"],
                     f"box{n}_p1": b["Controller Set Curve Parameter 1"], f"box{n}_p2": b["Controller Set Curve Parameter 2"]})
    for n in range(1, 9):
        part[f"knob{n}"] = p2[f"Assignable Knob {n} Value"]
    keyctrl = pfm.decode(p["keyctrl"], "part.keyctrl")
    if v0113:
        for n in range(1, 5):
            if keyctrl[f"Key Controller Set {n} Switch"]:
                part.update({f"key_box{n}_{field}": keyctrl[f"Key Controller Set {n} {key}"] - off
                             for field, key, off in KEY_BOX_FIELDS})

    snd = {"part": part, "part_offsets": part_offsets, "elements": [], "numbers": [], "sources": [], "regions": [], "files": []}
    elements, regions, files = snd["elements"], snd["regions"], snd["files"]
    if drum:
        for k, raw in enumerate(p["keys"][:DRUM_KEY_LIMIT]):
            note = DRUM_KEY_FIRST + k
            dk = pfm.decode(raw, "drum.key")
            if not dk["Drum Key Switch"]:
                continue
            bank, why = waves.regions(dk["Wave Select"], dk["Wave Number"])
            if bank is None:
                block("Wave Number", dk["Wave Number"], why, f"drum key {note} left out")
                continue
            v = {pid: dk[key] - off for key, pid, off in DRUM_KEYS}
            v.update(key_lo=note, key_hi=note, key_assign=dk["Key Assign Mode"] if key_assign == "source" else 0,
                     ampeg_decay2_level=0 if dk["AEG Decay 2 Time"] < 127 else dk["AEG Decay 1 Level"],
                     fil_type=DRUM_FILTER_TYPE, fil_gain=DRUM_FILTER_GAIN, fil_keyfollow=64, fileg_depth=0, pitcheg_depth=0)
            coarse = dk["Coarse Tune"] - 64
            c_lo, c_hi = ELEMENT["coarse"][1:3]
            if not c_lo <= coarse <= c_hi:
                block("coarse", coarse, f"outside the engine's range {c_lo}-{c_hi}", f"clamped to {min(c_hi, max(c_lo, coarse))}", APPROXIMATED)
                coarse = min(c_hi, max(c_lo, coarse))
            fine_raw = dk["Fine Tune"] - 64
            f_lo, f_hi = ELEMENT["fine"][1:3]
            if not f_lo <= fine_raw <= f_hi:
                block("fine", fine_raw, f"outside the engine's range {f_lo}-{f_hi}", f"clamped to {min(f_hi, max(f_lo, fine_raw))}", APPROXIMATED)
                fine_raw = min(f_hi, max(f_lo, fine_raw))
            fine = int(fine_raw * 100 / 64)
            index = len(elements)
            elements.append(v)
            snd["numbers"].append(note)
            snd["sources"].append({"wave": (dk["Wave Select"], dk["Wave Number"]), "keys": (note, note), "vels": (1, 127),
                                   "coarse": coarse, "fine": fine_raw})
            edges = (min(int(r.get("lokey", r.get("key", 0))) for r in bank), max(int(r.get("hikey", r.get("key", 127))) for r in bank))
            for r in bank:
                clip = awm2._clip(r, 60, 60, 1, 127, coarse, edges)
                if not clip:
                    continue
                if r["sample"] not in files:
                    files.append(r["sample"])
                loop = r.get("loop_mode") == "loop_continuous"
                tr = max(-128, min(127, int(r.get("transpose", 0)) + (60 - int(r.get("pitch_keycenter", 60))) + coarse))
                regions.append({"key": (note, note), "vel": clip[2:], "root": note, "transpose": tr,
                                "tune": round((float(r.get("tune", 0)) + fine) * 100), "level": round(float(r.get("volume", 0)) * 100),
                                "pan": round(float(r.get("pan", 0)) * 100), "element": index, "sample": files.index(r["sample"]),
                                "loop": (int(r["loop_start"]), int(r["loop_end"]) + 1) if loop else None})
    for number, e in enumerate(() if drum else p["elements"], 1):
        el = {k: pfm.decode(e[k], "el." + k) for k in ("e1", "osc", "amp", "pitch", "filter")}
        if not el["e1"]["Element Switch"]:
            continue
        osc, pitch = el["osc"], el["pitch"]
        bank, why = waves.regions(osc["Wave Select"], osc["Wave Number"])
        if bank is None:
            block("Wave Number", osc["Wave Number"], why, f"element {number} left out")
            continue
        if len(elements) == limits["elements"]:
            block(f"Elements past {limits['elements']}", number, f"the format holds {limits['elements']} elements", f"element {number} left out")
            continue
        if not new:
            for (b, key), neutral in BLOCKED_ELEMENT.items():
                if el[b][key] != neutral:
                    block(key, el[b][key], "not in the engine's sound format")
        if not v0113:
            for n in range(1, 5):
                if keyctrl[f"Key Controller Set {n} Switch"] and el["e1"][f"Key Controller Set {n} Switch"]:
                    block(f"Key Controller Set {n}", 1, "not in the engine's sound format")
        v = {pid: el[b][key] - off for b, key, pid, off in ELEMENT_KEYS
             if (new or pid not in V0_11_ELEMENT) and (v0112 or pid not in V0_11_2_ELEMENT) and (v0113 or pid not in V0_11_3_ELEMENT)}
        if not v0113 and not p1["Element Pan Switch"]:
            v["amp_pan"] = 64
        for key, n in steps.items():
            if new and key in V0_11_AEG_OFFSETS:
                continue
            for op, step, lo, hi in awm2.PART_OFFSETS.get(key, ()) if n else ():
                pid = op.removeprefix("oscairn_")
                v[pid] = min(hi, max(lo, v[pid] + step * n))
        if el["e1"]["Key On Delay Tempo Sync Switch"]:
            v["keyon_delay_note"] = el["osc"]["Key On Delay Note Length"]
        else:
            v["keyon_delay"] = el["osc"]["Key On Delay Time Length"]
        v["element_number"] = number
        for k, b in enumerate(boxes[:box_limit], 1):
            if b["Controller Set Switch"] and b["Controller Set Source"] == MOD_WHEEL and b["Controller Set Destination"] in ELFO \
                    and el["e1"][f"Controller Set {k} Switch"]:
                v[ELFO[b["Controller Set Destination"]]] = b["Controller Set Ratio"] - 128
        index = len(elements)
        elements.append(v)
        snd["numbers"].append(number)
        coarse = pitch["Coarse Tune"] - 64
        fine = int((pitch["Fine Tune"] - 64) * 100 / 64)  # cents, truncated toward zero (the engine's docs, measured)
        lo, hi, lov, hiv = osc["Note Limit Low"], osc["Note Limit High"], osc["Velocity Limit Low"], osc["Velocity Limit High"]
        snd["sources"].append({"wave": (osc["Wave Select"], osc["Wave Number"]), "keys": (lo, hi), "vels": (lov, hiv),
                               "coarse": coarse, "fine": pitch["Fine Tune"] - 64})  # for sound format 1 (waveforms)
        keys = [(lo, hi)] if lo <= hi else [(0, hi), (lo, 127)]
        vels = [(lov, hiv)] if lov <= hiv else [(1, hiv), (lov, 127)]
        edges = (min(int(r.get("lokey", r.get("key", 0))) for r in bank), max(int(r.get("hikey", r.get("key", 127))) for r in bank))
        for r in bank:
            for klo, khi in keys:
                for vlo, vhi in vels:
                    clip = awm2._clip(r, klo, khi, vlo, vhi, coarse, edges)
                    if not clip:
                        continue
                    if r["sample"] not in files:
                        files.append(r["sample"])
                    loop = r.get("loop_mode") == "loop_continuous"
                    regions.append({"key": clip[:2], "vel": clip[2:], "root": int(r.get("pitch_keycenter", 60)),
                                    "transpose": int(r.get("transpose", 0)) + coarse,  # the key map moved down by the coarse tune
                                    "tune": round((float(r.get("tune", 0)) + fine) * 100), "level": round(float(r.get("volume", 0)) * 100),
                                    "pan": round(float(r.get("pan", 0)) * 100), "element": index, "sample": files.index(r["sample"]),
                                    "loop": (int(r["loop_start"]), int(r["loop_end"]) + 1) if loop else None})
    while not drum and (len(regions) > limits["regions"] or len(files) > limits["samples"]):
        block(f"Regions or samples past {limits['regions']}", snd["numbers"][-1],
              f"the format holds {limits['regions']} regions and {limits['samples']} samples",
              f"element {snd['numbers'][-1]} left out")
        drop(snd, {len(elements) - 1})
    old = {**({} if v0113 else OLD_PART_RANGES_0_11_2), **({} if _v0_13_4(version) else {"element_number": (1, 32)})}
    for values, table in (([part], PART), (elements, ELEMENT)):
        for vals in values:
            for pid, x in vals.items():
                lo, hi = old.get(pid) or table[pid][1:3]
                if not lo <= x <= hi:
                    vals[pid] = min(hi, max(lo, x))
                    block(pid, x, f"outside the engine's range {lo}-{hi}", f"clamped to {vals[pid]}", APPROXIMATED)
    return snd, blockers


def drop(snd, indices):
    """Leaves the elements at these indices out of the sound's tables, with their regions and the samples only they use."""
    keep = [i for i in range(len(snd["elements"])) if i not in indices]
    new = {old: k for k, old in enumerate(keep)}
    snd["elements"][:] = [snd["elements"][i] for i in keep]
    snd["numbers"][:] = [snd["numbers"][i] for i in keep]
    snd["sources"][:] = [snd["sources"][i] for i in keep]
    regions = [{**r, "element": new[r["element"]]} for r in snd["regions"] if r["element"] in new]
    files = list(dict.fromkeys(snd["files"][r["sample"]] for r in regions))
    snd["regions"][:] = [{**r, "sample": files.index(snd["files"][r["sample"]])} for r in regions]
    snd["files"][:] = files


def fix(snd, gaps):
    """Neutralises what the engine reports as not covered, nearest sound first, and notes on each gap what was done
    ("fix", "status"): a filter type it does not build plays as type 0 when it is a low-pass type (LOW_PASS), else thru; the element EQ with filter type 21 is left out (flat gains);
    a box is left out; Legato elements play as Normal, of Cycle and Random elements the first of each element group
    plays, A.SW Off elements play as Normal and A.SW 1/2 On elements are left out (the switches rest off); a part LFO destination slot it does not move gets depth 0 and loses the boxes on its depth; a region gap (a note
    starting more regions than the engine allows) leaves out the last element; any other value goes to the engine's default."""
    gone, chosen = set(), set()
    for g in gaps:
        e, pid, value = g.get("element"), g["param"], g["value"]
        if e is not None:
            g["number"] = snd["numbers"][e]  # the element's number in the Part, for the report
        box = re.match(r"(key_)?box(\d+)_", pid)
        if pid == "fil_type":
            snd["elements"][e]["fil_type"] = 0 if value in LOW_PASS else 18
            g["fix"], g["status"] = ("played as type 0 (low-pass)", APPROXIMATED) if value in LOW_PASS else ("played through (type 18)", DROPPED)
        elif pid == "eq_type":  # a newer engine builds filter type 21 but not with the element EQ: flat gains leave the EQ out
            snd["elements"][e].update(eq_gain1=ELEMENT["eq_gain1"][3], eq_gain2=ELEMENT["eq_gain2"][3])
            g["fix"], g["status"] = "the element EQ left out (flat gains); the filter plays as set", DROPPED
        elif box:
            for k in [k for k in snd["part"] if k.startswith(box[0])]:
                del snd["part"][k]
            g["fix"], g["status"] = f"{'key ' if box[1] else ''}box {box[2]} left out", DROPPED
        elif pid == "xa_control":
            el = snd["elements"][e]
            if value in (3, 4) and (value, el["element_group"]) in chosen or value in (6, 7):
                gone.add(e)
                g["fix"], g["status"] = f"element {snd['numbers'][e]} left out", DROPPED
            else:
                chosen.add((value, el["element_group"]))
                el["xa_control"] = 0
                g["fix"], g["status"] = f"element {snd['numbers'][e]} plays as Normal", APPROXIMATED
        elif re.match(r"plfo_dst\d$", pid):  # a destination slot it does not move: the slot's depth to 0
            snd["part"]["plfo_depth" + pid[-1]] = 0  # and the boxes on that slot's depth (destinations 57-59), which raise it
            for n in [k[3:-4] for k, v in snd["part"].items() if re.fullmatch(r"box\d+_dst", k) and v == 56 + int(pid[-1])]:
                for k in [k for k in snd["part"] if k.startswith(f"box{n}_")]:
                    del snd["part"][k]
            g["fix"], g["status"] = f"part LFO slot {pid[-1]} left out (depth 0, its depth boxes too)", DROPPED
        elif pid == "region":  # the gap names the sound's expanded region table, not an element: the last element goes
            gone.add(len(snd["elements"]) - 1)
            g["fix"], g["status"] = f"element {snd['numbers'][-1]} left out", DROPPED
        else:
            table, vals = (ELEMENT, snd["elements"][e]) if e is not None else (PART, snd["part"])
            vals[pid] = table[pid][3]
            g["fix"], g["status"] = f"set to the engine's default {table[pid][3]}", DROPPED
    drop(snd, gone)


def _c2(x):
    """A value in hundredths as the text form writes it (at most two decimals)."""
    return f"{x / 100:.2f}".rstrip("0").rstrip(".")


def text(sound, refs):
    """The sound's text form (`oscairn-sampler-sound/1`): the values away from the engine's defaults, the samples by `refs`,
    then the waveform ids (`sound["waveform_ids"]`)."""
    def named(vals, table):
        return " ".join(f"{pid}={vals[pid]}" for pid in table if pid in vals and vals[pid] != table[pid][3])
    out = ["oscairn-sampler-sound/1"]
    if named(sound["part"], PART):
        out.append("part " + named(sound["part"], PART))
    out += ["sample " + r for r in refs]
    out += ["waveform " + w for w in sound.get("waveform_ids", ())]
    out += [("element " + named(e, ELEMENT)).rstrip() for e in sound["elements"]]
    for r in sound["regions"]:
        t = [f"key={r['key'][0]}-{r['key'][1]}", f"vel={r['vel'][0]}-{r['vel'][1]}", f"root={r['root']}"]
        t += [f"{k}={_c2(r[k]) if k != 'transpose' else r[k]}" for k in ("transpose", "tune", "level", "pan") if r[k]]
        t += [f"element={r['element']}", f"sample={r['sample']}"] + ([f"loop={r['loop'][0]}-{r['loop'][1]}"] if r["loop"] else [])
        out.append("region " + " ".join(t))
    return "\n".join(out) + "\n"


def blob(sound, refs, version=None):
    """The sound's binary form (the engine's docs/sound-format.md: "OSMP", version 1, size, CRC-32, the tables)."""
    part_limit, el_limit = _param_counts(version)
    part_items = list(PART.items())[:part_limit]
    part = [sound["part"].get(pid, row[3]) for pid, row in part_items]
    body = struct.pack("<4H", len(refs), len(sound["elements"]), len(sound["regions"]), len(part)) + struct.pack(f"<{len(part)}h", *part)
    for r in refs:
        body += bytes([len(r.encode())]) + r.encode()
    for e in sound["elements"]:
        values = sorted((ELEMENT[pid][0], x) for pid, x in e.items() if x != ELEMENT[pid][3] and ELEMENT[pid][0] < el_limit)
        body += struct.pack("<H", len(values)) + b"".join(struct.pack("<Hh", i, x) for i, x in values)
    for r in sound["regions"]:
        start, end = r["loop"] or (0, 0)
        body += struct.pack("<5BbBBHHiihHII", *r["key"], *r["vel"], r["root"], r["transpose"], int(bool(r["loop"])), 0,
                            r["element"], r["sample"], r["tune"], r["level"], r["pan"], 0, start, end)
    wids = sound.get("waveform_ids", ())
    body += struct.pack("<H", len(wids)) + b"".join(bytes.fromhex(w) for w in wids)
    return b"OSMP" + struct.pack("<HHII", 1, 0, 16 + len(body), zlib.crc32(body)) + body


_CRC32C = [0] * 256
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = (_c >> 1) ^ 0x82F63B78 if _c & 1 else _c >> 1
    _CRC32C[_i] = _c


def crc32c(data):
    c = 0xFFFFFFFF
    for b in data:
        c = _CRC32C[(c ^ b) & 0xFF] ^ (c >> 8)
    return c ^ 0xFFFFFFFF


class Refused(ValueError):
    """A sample the packer, or a key-bank set the waveform rules, refuse (samplepack's docs): a spec finding, reported."""


def _bank_bytes(b, index):
    return struct.pack("<5BbBBHHiihHIIII", *b[:7], 0, index, 0, *b[8:11], 0, *b[11:])


def waveform_file(banks):
    """(waveform id, canonical .owf bytes) for key banks given as (lo, hi, vlo, vhi, root, transpose, loop, sample id (32
    bytes), tune, level, pan, start, end, loop start, loop end), in any order (samplepack's docs/waveform.md, sections 1-2;
    its tools/waveform-example.py). Raises Refused, named as the format's refusal code, for what the rules refuse."""
    def check(ok, code):
        if not ok:
            raise Refused(code)
    check(1 <= len(banks) <= 1024, "WF_BANK_COUNT")
    for lo, hi, vlo, vhi, root, tr, loop, _, tune, level, pan, start, end, ls, le in banks:
        check(0 <= lo <= 127 and 0 <= hi <= 127 and 1 <= vlo <= 127 and 1 <= vhi <= 127 and 0 <= root <= 127 and -127 <= tr <= 127
              and loop in (0, 1) and -1200000 <= tune <= 1200000 and -14400 <= level <= 4800 and -10000 <= pan <= 10000, "WF_RANGE")
        check(lo <= hi and vlo <= vhi, "WF_LOW_ABOVE_HIGH")
        check(end == 0 or end > start, "WF_END")
        check(start <= ls < le and (end == 0 or le <= end) if loop else ls == le == 0, "WF_LOOP")
    key = lambda b: _bank_bytes(b, 0)[:8] + b[7] + _bank_bytes(b, 0)[10:]  # noqa: E731
    ordered = sorted(banks, key=key)
    check(len({key(b) for b in banks}) == len(banks), "WF_DUPLICATE_BANK")
    ids = list(dict.fromkeys(b[7] for b in ordered))
    check(len(ids) <= 1024, "WF_SAMPLE_COUNT")
    body = struct.pack("<HH", len(ids), len(ordered)) + b"".join(ids) + b"".join(_bank_bytes(b, ids.index(b[7])) for b in ordered)
    return hashlib.sha256(b"oscairn-waveform-1\0" + body).hexdigest(), \
        b"OPWF" + struct.pack("<HHII", 1, 0, 16 + len(body), crc32c(body)) + body


class Packs:
    """Samples as one-record Oscairn Sample Packs made by samplepack's own packer (`samplepack pack`), cached by the
    source file's SHA-256 under `cache` so reruns are fast; with `verify`, every waveform written is checked by
    `samplepack waveform check` and its id compared with `samplepack waveform show`."""

    def __init__(self, tool, cache, verify=False):
        self.tool, self.cache, self.verify = tool, os.path.join(os.path.expanduser(cache), "samples"), verify
        self.ids, self.by_id, self.source, self.checked, self.seconds = {}, {}, {}, set(), 0.0
        os.makedirs(self.cache, exist_ok=True)

    def record(self, path):
        """(sample id, the .osp file); Refused with the packer's reason."""
        if path not in self.ids:
            src = oscairn._sha256_file(path)
            done = os.path.join(self.cache, src + ".id")
            if not os.path.exists(done):
                tmp = os.path.join(self.cache, f"{src}.{os.getpid()}.tmp")
                start = time.monotonic()
                r = subprocess.run([self.tool, "pack", "-o", tmp, path], capture_output=True, text=True, timeout=600)
                self.seconds += time.monotonic() - start
                if r.returncode:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                    self.ids[path] = Refused(r.stderr.strip().removeprefix("samplepack: "))
                    return self.record(path)
                sid = r.stdout.split()[0]
                os.replace(tmp, os.path.join(self.cache, src + ".osp"))
                with open(tmp, "w") as f:  # written whole, then renamed: other processes may share the cache
                    f.write(sid)
                os.replace(tmp, done)
            with open(done) as f:
                self.ids[path] = (f.read().strip(), os.path.join(self.cache, src + ".osp"))
            self.by_id[self.ids[path][0]] = self.ids[path][1]
            self.source[self.ids[path][0]] = path
        if isinstance(self.ids[path], Refused):
            raise self.ids[path]
        return self.ids[path]

    def check(self, wid, data):
        if not self.verify or wid in self.checked:
            return
        with tempfile.NamedTemporaryFile(suffix=".owf") as f:
            f.write(data)
            f.flush()
            ok = subprocess.run([self.tool, "waveform", "check", f.name], capture_output=True, text=True)
            show = subprocess.run([self.tool, "waveform", "show", f.name], capture_output=True, text=True)
        if ok.returncode or f"id {wid}\n" not in show.stdout:
            raise RuntimeError(f"samplepack does not take the converter's waveform {wid}: {ok.stderr.strip()} {show.stdout[:200]}")
        self.checked.add(wid)


def _bank(r, sid):
    """A wave provider's region as a key bank of its own values (the element's are element parameters in format 1)."""
    loop = r.get("loop_mode") == "loop_continuous"
    return (int(r.get("lokey", r.get("key", 0))), int(r.get("hikey", r.get("key", 127))), int(r.get("lovel", 1)), int(r.get("hivel", 127)),
            int(r.get("pitch_keycenter", 60)), int(r.get("transpose", 0)), int(loop), bytes.fromhex(sid),
            round(float(r.get("tune", 0)) * 100), round(float(r.get("volume", 0)) * 100), round(float(r.get("pan", 0)) * 100), 0, 0,
            int(r["loop_start"]) if loop else 0, int(r["loop_end"]) + 1 if loop else 0)


def to_v1(snd, waves, packs, version="0.10.2"):
    """Writes a sound (built and fixed) as sound format 1: each element plays its waveform (the provider's key banks, one
    canonical .owf per distinct set) with its limits, coarse and fine tune as element parameters; an element keeps
    explicit regions when its key or velocity limits are inverted (format 1 has one range) or its waveform is refused.
    Samples become one-record packs. Sets the sound's text, blob, `waveform_ids`, `v1_sizes` ([sample id, .osp bytes,
    the source file's bytes]) and `assets`: [(archive path, file or bytes)], the samples in the order the sound's
    elements first use them (a waveform's in its file's order), then the waveforms. Returns findings: [{"param", "value",
    "why", "fix", "status"}]; a sample the packer refuses leaves out the regions that use it."""
    findings, wids, owf, samples, refs, regions = [], [], {}, {}, [], []  # samples: {sample id: .osp file}, in first use
    for i, src in enumerate(snd["sources"]):
        e, number = snd["elements"][i], snd["numbers"][i]
        explicit = "inverted key or velocity limits (format 1 has one range)" if src["keys"][0] > src["keys"][1] or src["vels"][0] > src["vels"][1] else None
        if explicit:
            findings.append({"param": "Explicit regions", "value": number, "why": explicit,
                             "fix": f"element {number} keeps explicit regions", "status": None})
        else:
            try:
                banks = []
                for r in waves.regions(*src["wave"])[0]:
                    banks.append(_bank(r, packs.record(r["sample"])[0]))
                wid, data = waveform_file(banks)
                packs.check(wid, data)
            except Refused as x:
                findings.append({"param": "Waveform" if str(x).startswith("WF_") else "Sample pack", "value": number,
                                 "why": f"refused: {x}", "fix": f"element {number} keeps explicit regions", "status": APPROXIMATED})
                explicit = str(x)
        if not explicit:
            owf[wid] = data
            if wid not in wids:
                wids.append(wid)
            e.update(waveform=wids.index(wid) + 1, key_lo=src["keys"][0], key_hi=src["keys"][1], vel_lo=src["vels"][0],
                     vel_hi=src["vels"][1], coarse=src["coarse"], fine=src["fine"])
            for k in range(struct.unpack_from("<H", data, 16)[0]):
                sid = data[20 + 32 * k:52 + 32 * k].hex()
                samples.setdefault(sid, packs.by_id[sid])
            continue
        for r in [r for r in snd["regions"] if r["element"] == i]:  # explicit regions name their samples as sample:<id>
            try:
                sid, osp = packs.record(snd["files"][r["sample"]])
            except Refused as x:
                findings.append({"param": "Sample pack", "value": number, "why": f"refused: {x}",
                                 "fix": "the regions that use it left out", "status": DROPPED})
                continue
            if "sample:" + sid not in refs:
                refs.append("sample:" + sid)
            samples.setdefault(sid, osp)
            regions.append({**r, "sample": refs.index("sample:" + sid)})
    v1 = {**snd, "regions": regions, "waveform_ids": wids}
    snd.update(text=text(v1, refs), blob=blob(v1, refs, version=version), waveform_ids=wids, has_regions=bool(regions or wids),
               assets=[(f"{oscairn.SAMPLES}{sid}.osp", osp) for sid, osp in samples.items()] + [(f"{oscairn.WAVEFORMS}{w}.owf", owf[w]) for w in wids],
               v1_sizes=[[sid, os.path.getsize(osp), os.path.getsize(packs.source[sid])] for sid, osp in samples.items()])
    return findings


def _v4(version):
    """Whether a Sampler of this version reads and writes format 4 (0.9.16 or later)."""
    return _version(version) >= (0, 9, 16)


def _shell(knobs, precision, ribbon=0.0, levels=ELEMENT_LEVELS):
    """The shell's values as it writes them (C++ stream of a float, `precision` digits): Level, Pan, Polyphony Limit, the 8
    knobs at the sound's own values (raw / 1023), the ribbon (`ribbon`, 0..1), the two switches (off), the box destinations, the Output Bus (0, Main: the host sets it)."""
    vals = (1, 0, POLYPHONY, *(k / 1023 for k in knobs), ribbon, 0, 0, *[0] * DESTINATIONS, 0, *[0] * levels)
    return " ".join(f"{struct.unpack('f', struct.pack('f', x))[0]:.{precision}g}" for x in vals)


def _models(version):
    """Whether a Sampler of this version has models, so the sound names its model (the Yamaha AWM2 one: these are AWM2
    Parts); an older Sampler reads no model token, and the sound is what it played before."""
    return _version(version) >= MODELS_FROM


def model_assets(version):
    """RFC 0052 model item asset reference(s) for a Sampler node of `version` (>= 0.12.0)."""
    return [oscairn.model_asset(MODEL_ITEM_TYPE, MODEL_AWM2, MODEL_AWM2_SHA256)] if _version(version) >= MODEL_ITEMS_FROM else []


def _patch(snd, precision, ribbon, version):
    knobs = [snd["part"][f"knob{n}"] for n in range(1, 9)]
    tail = f" model={MODEL_AWM2}" if _models(version) else ""
    if _v0_11(version):
        offsets = snd.get("part_offsets", {})
        for pid in V0_11_AEG_OFFSETS.values():
            if offsets.get(pid):
                tail += f" {pid}={offsets[pid]}"
    return f'{_shell(knobs, precision, ribbon, ELEMENT_LEVELS + (EXTRA_DESTINATIONS if _v0_11(version) else 0) if _v4(version) else 0)} {oscairn._quoted(snd["library"])} {oscairn._quoted(snd["path"])} ' + \
        base64.b64encode(snd["blob"]).decode() + tail


def state(snd, ribbon=0.0, version="0.10.2"):
    """The plugin's CLAP state with one sound: its shell values, the base asset reference, the blob in base64."""
    hdr = HEADER6 if _v0_11(version) else HEADER if _v4(version) else HEADER3
    return f"{hdr}\n {_patch(snd, 9, ribbon, version)}\n".encode()


def snapshot(snd, name, ribbon=0.0, version="0.10.2"):
    """The plugin's sound-contexts snapshot as it saves one: the sound in slot 0, every channel on it, the other slots free."""
    hdr = SNAPSHOT6 if _v0_11(version) else SNAPSHOT if _v4(version) else SNAPSHOT3
    return (f"{hdr}\n1 {oscairn._quoted(name)} {_patch(snd, 17, ribbon, version)}\n" + "0\n" * (CONTEXTS - 1) + "0 " * 16 + "\n").encode()


class Coverage:
    """The engine's own coverage report: `pcbench coverage` run on a sound's text form against a store folder (the packs
    and waveforms it names). Calling it returns [{"param", "value", "why"}], one per distinct gap (a sound it refuses to
    read is one, its reason the tool's)."""

    def __init__(self, tool):
        self.tool = tool

    def __call__(self, sound_text, store):
        with tempfile.NamedTemporaryFile("w", suffix=".pcm") as f:
            f.write(sound_text)
            f.flush()
            r = subprocess.run([self.tool, "coverage", f.name, store], capture_output=True, text=True, timeout=60)
        if r.returncode == 2 and r.stderr.startswith("sound: "):
            return [{"param": "sound", "value": None, "why": "the engine refuses the sound: " + r.stderr[7:].strip()}]
        if r.returncode not in (0, 1):
            raise RuntimeError(f"{self.tool} coverage failed ({r.returncode}): {r.stderr.strip()[:200]}")
        out = []
        for m in re.finditer(r"^not covered: (?:(?:element (\d+)|part) (\w+)=(-?\d+)|region (\d+)): (.*)$", r.stdout, re.M):
            gap = {"param": m[2], "value": int(m[3]), "why": m[5]} if m[2] else {"param": "region", "value": int(m[4]), "why": m[5]}
            if m[1]:
                gap["element"] = int(m[1])
            if gap not in out:
                out.append(gap)
        return out


def engine_boxes(p, version="0.10.2"):
    """[(box number, source, destination)] for the Part's active boxes the engine takes (all but HOST's): 1-16 before 0.11.2, 1-32 from 0.11.2."""
    box_limit = 32 if _v0_11_2(version) else 16
    return [(k, b["Controller Set Source"], b["Controller Set Destination"]) for k, b in
            enumerate((pfm.decode(raw, "part.ctrlbox") for raw in p["ctrlbox"][:box_limit]), 1)
            if b["Controller Set Switch"] and b["Controller Set Destination"] not in HOST]


def motion_lane_param(src, version):
    """The engine's parameter id for Motion Lane box sources 18-21 (ids 71-74) in an Oscairn Sampler of `version`, or None."""
    return MOTION_LANE_PARAM + src - 18 if 18 <= src <= 21 and _version(version) >= MOTION_LANES_FROM else None


def modulator_param(src, version):
    """The plugin parameter of an Oscairn Sampler of `version` for a motion sequence lane or an envelope follower as a box source, or None."""
    if 22 <= src <= 37 and _version(version) >= FOLLOWERS_FROM:
        return FOLLOWER_PARAM + src - 22
    return motion_lane_param(src, version)


def find_tool(explicit=None):
    """The engine's pcbench: the named path, $PERFCONV_PCBENCH, or `pcbench` on the PATH; None if there is none."""
    return explicit or os.environ.get("PERFCONV_PCBENCH") or shutil.which("pcbench")


def choose(p, waves, offsets, portamento_master, coverage, packs, key_assign="source", version="0.10.2"):
    """(sound or None, blockers, why the Part cannot play or None) for a sample Part.
    Best effort: the sound holds everything the engine supports; what it does not is left out or neutralised (build, fix)
    and listed in the blockers with what was done (an empty list: fully covered). Unplayable, and muted by the caller: a
    drum kit on Sampler before 0.11.0, or a Part none of whose elements can play. `packs`: the Packs that make the sample engine's samples (to_v1). The sound:
    {"blob", "text", "library", "path", "assets": [(archive path, file or bytes)], "part", ...}. `coverage`: as Coverage,
    called with the sound's text and a store folder holding its packs and waveforms. A sound the engine refuses is a
    converter bug: it raises."""
    if p["engine"] != 0 and not (p["engine"] == 1 and _v0_11(version)):
        return None, [{"param": "Drum Part", "value": p["engine"], "why": "the converter writes no drum kit for the engine",
                       "fix": "the part is muted", "status": DROPPED}], "a drum kit (no drum-kit form in the engine's sound format)"
    snd, blockers = build(p, waves, offsets, portamento_master, key_assign, version=version)
    with tempfile.TemporaryDirectory() as store:
        attempt = 0
        while True:  # a round whose only gap is the region one drops an element and is not counted, so it ends with the elements
            if not (snd["elements"] if p["engine"] == 1 else snd["regions"]):
                return None, blockers, "no element can play"
            snd["v1_findings"] = to_v1(snd, waves, packs, version=version)
            snd.update(library="", path="")  # every reference is an id: no base asset
            if not snd["has_regions"]:
                return None, blockers, "no element can play"
            for at, f in snd["assets"]:
                dest = os.path.join(store, os.path.basename(at))
                if os.path.exists(dest):
                    continue
                if isinstance(f, bytes):
                    with open(dest, "wb") as fh:
                        fh.write(f)
                else:
                    os.symlink(os.path.abspath(f), dest)
            gaps = coverage(snd["text"], store)
            if not gaps:
                break
            if any(g["param"] == "sound" for g in gaps) or attempt == 2:
                raise RuntimeError("the engine does not take the converter's sound: " + "; ".join(f"{g['param']}={g['value']} ({g['why']})" for g in gaps))
            fix(snd, gaps)
            blockers += gaps
            attempt += any(g["param"] != "region" for g in gaps)
    return snd, blockers, None
