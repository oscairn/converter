"""AWM2 Part -> the sample engine's sound (org.oscairn.pcm), where the engine covers everything the Part uses.

The sound (the engine's docs/sound-format.md, v0) is the Part's elements in their raw units, a region table built from
the wave provider's key banks, and the samples as references. Element parameters take the ids of the engine's
core/params.inc (the sfizz fork's `oscairn_*` opcode stems, so awm2.ELEMENT_OPCODES names most of them), part
parameters those of core/partparams.inc: bend range, mono, portamento, velocity sensitivity, the controller boxes
raw and the knob values. perfconv/pcm_params.json (tools/import_pcm_params.py) holds the ids, their order, ranges and
defaults with the commit and SHA-256s of the lists; tests/test_pcm.py fails when it is stale.

What the engine covers is its own verdict: `Coverage` runs `pcbench coverage` (built from the plugin's source) on the
sound's text form. The converter adds what the format cannot hold (BLOCKED_ELEMENT, BLOCKED_PART, Part offsets whose
step is not known, boxes 17-32, ...). Best effort: what either reports is left out or neutralised (build, fix) and
listed per Part; a Part that cannot play at all (a drum kit, no element left, samples too large to decode whole) is
muted. Nothing goes to Oscairn Sampler (sfizz) unless `--sample-engine sfizz` asks for it. A box on a host destination (HOST: the insertion and system effects, the sends, Part Volume, the
part knobs, the non-tone-generator parameters) stays outside the sound and is converted as on the sfizz path, or, where
the converter has no host target for it yet, reported by name (`host_missing`) without blocking the Part; every other box is the engine's, and one from a knob, the ribbon or the
switches drives the plugin's parameter of that source (ids 3-13, the same as Oscairn VA's: va.source_param).

Held outside the sound, as on the sfizz path: the Part's level and pan, its key and velocity limits, Note Shift and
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

from . import awm2, oscairn, pfm

PLUGIN_ID = "org.oscairn.pcm"
PLUGIN_FILE = "oscairn-pcm.clap"
CONTEXTS = 8  # the plugin's sound contexts: its snapshot has a line for each
HEADER, SNAPSHOT = "oscairn-pcm-state 2", "oscairn-pcm-contexts/2"
POLYPHONY = 64  # the shell's default
DESTINATIONS = 11  # parameters 14-24, the box destinations: offsets, 0 here
MOD_WHEEL, ELFO = 1, {64: "elfo_pitch_ratio", 65: "elfo_amp_ratio"}  # the mod wheel's element LFO boxes are element ratios
PART_VOLUME = 55  # a box on it is the part's level (controls.py), not the engine's
# Box destinations outside the sound, the host's (controls.Part takes them as on the sfizz path): the insertion effects'
# parameters (1-48; their switches become effect targets), the sends (50, 51), Part Volume, the reverb, variation and
# master effects' parameters (151-222), the part knobs (226-353) and the non-tone-generator parameters (354-374).
HOST = frozenset(range(1, 49)) | {50, 51, PART_VOLUME} | frozenset(range(151, 223)) | frozenset(range(226, 375))
_NON_TG = ("Performance Volume", "Performance Pan", "Part Pan", "Portamento Time", "Variation Return", "Reverb Return", "Tempo",
           "Arp Gate Time", "Arp Velocity", "Arp Quantize Value", "Arp Quantize Strength", "Arp Octave Shift", "Arp Octave Range",
           "Arp / Motion Seq Swing", "Arp Unit Multiply", "Motion Seq Amplitude", "Motion Seq Shape", "Motion Seq Smooth",
           "Motion Seq Random", "Motion Seq Grid", "Motion Seq Length")


def host_name(dst):
    """A HOST destination's name."""
    for first, what in ((1, "Insertion Effect A"), (25, "Insertion Effect B"), (151, "Reverb Effect"), (175, "Variation Effect"),
                        (199, "Master Effect")):
        if first <= dst < first + 24:
            return f"{what} Parameter {dst - first + 1}"
    if 226 <= dst <= 353:
        return f"Part {(dst - 226) // 8 + 1} Assignable Knob {(dst - 226) % 8 + 1}"
    return {50: "Part Reverb Send", 51: "Part Variation Send", PART_VOLUME: "Part Volume"}.get(dst) or _NON_TG[dst - 354]


def host_missing(p, targets):
    """[(box number, destination)] for the Part's active boxes on HOST destinations the converter has no host target for
    (`targets`: the destinations it has one for besides Part Volume, such as effect switches)."""
    return [(k, b["Controller Set Destination"]) for k, b in enumerate((pfm.decode(raw, "part.ctrlbox") for raw in p["ctrlbox"]), 1)
            if b["Controller Set Switch"] and b["Controller Set Destination"] in HOST - {PART_VOLUME} - set(targets)]

with open(os.path.join(os.path.dirname(__file__), "pcm_params.json")) as _f:
    TABLE = json.load(_f)
ELEMENT = {r[0]: (i, *r[1:]) for i, r in enumerate(TABLE["element"])}  # id: (index, low, high, default)
PART = {r[0]: (i, *r[1:]) for i, r in enumerate(TABLE["part"])}

# (block, key, id, offset): id value = stored value - offset.
ELEMENT_KEYS = [(b, k, op.removeprefix("oscairn_"), off) for b, k, op, off in awm2.ELEMENT_OPCODES] + \
    [("amp", k, op.removeprefix("oscairn_"), off) for k, op, off in awm2.LEVEL_SCALING] + [
    ("osc", "Element Pan", "amp_pan", 0), ("osc", "XA Control", "xa_control", 0), ("osc", "Element Group Number", "element_group", -1),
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
    [("e1", f"Controller Set {n} Switch", f"box_sw{n}", 0) for n in range(1, 17)] + \
    [("filter", "Part LFO Phase Offset +0, +90, +120,", "plfo_phase_offset", 0), ("filter", "Filter Resonance Velocity Sensitivity", "fil_res_velsens", 64),
     ("pitch", "Pitch Velocity Sensitivity", "pitch_velsens", 64), ("pitch", "Random Pitch Depth", "pitch_random", 0)] + \
    [("filter", f"Part LFO Destination {n} Depth Ratio", f"plfo_ratio{n}", 0) for n in (1, 2, 3)] + \
    [("e1", f"LFO Box{n} Switch", f"plfo_box_sw{n}", 0) for n in (1, 2, 3)]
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
# Element values the format has no place for, at the value that changes nothing (the engine's docs/coverage.md: "no").
BLOCKED_ELEMENT = {("osc", "Random Pan Depth"): 0, ("osc", "Alternate Pan Depth"): 64, ("osc", "Scaling Pan Depth"): 64,
                   ("osc", "Velocity Cross Fade"): 0, ("pitch", "Fine Tune Key Follow Scaling Sensitivity"): 64}
# Part values likewise: block, key, the neutral value.
BLOCKED_PART = [("p3", "Detune", 128), ("p3", "Micro Tuning Scale", 0), ("p1", "Element Pan Switch", 1)]
# Part values the sound holds (read when the Part goes to the engine).
PART_READ = [("p1", "Mono/Poly Mode"), ("p1", "Portamento Switch"), ("p3", "Pitch Bend Range Upper"), ("p3", "Pitch Bend Range Lower"),
             ("p3", "Portamento Time"), ("p2", "Velocity Sensitivity Depth"), ("p2", "Velocity Sensitivity Offset")] + \
    [(b, k) for b, k, _ in BLOCKED_PART] + [(b, k) for b, k, _, _ in PART_LFO] + [("p2", k) for k in PART_OFFSET_IDS]


def references(files, library):
    """How the sound names its samples, the one place that decides it: (base library, base path, [reference per file],
    [(asset reference, archive path, file)]). Today each sample is a loose file, an asset of `library`
    (oscairn.file_asset: `<hash>/<name>`), and the base is that library's root; the shell resolves `base/reference`
    through the host's oscairn.assets.
    shortcut: loose files only; when samples move into packs (.osp) this returns the pack's base and in-pack names."""
    used = [(*oscairn.file_asset(f, library), f) for f in files]
    return library, "", [ref["path"] for ref, _, _ in used], used


DROPPED, APPROXIMATED = "dropped", "approximated"  # report.py's statuses
LIMITS = {"elements": 32, "regions": 1024, "samples": 1024}  # the format's (docs/sound-format.md)
LOW_PASS = {1, 2, 3, 13, 17}  # LPF24A, LPF18, LPF18s, DualLPF, LPF12+BPF6: played as type 0, the engine's two low-pass sections


def build(p, waves, offsets, portamento_master):
    """The sound's tables from an AWM2 Part, with what the format cannot hold left out, clamped or neutralised:
    ({"part": {id: value}, "elements": [{id: value}], "numbers": [the element's number in the Part], "regions": [...],
    "files": [sample file]}, blockers: [{"param", "value", "why", "fix", "status"}]). `offsets`: the Performance's,
    {Part offset key: value - 64}."""
    blockers = []

    def block(param, value, why, fix="left out", status=DROPPED):
        b = {"param": param, "value": value, "why": why, "fix": fix, "status": status}
        if b not in blockers:
            blockers.append(b)

    p1, p2, p3, lfo = (pfm.decode(p[k], "part." + k) for k in ("p1", "p2", "p3", "lfo"))
    by = {"p1": p1, "p2": p2, "p3": p3, "lfo": lfo}
    for b, key, neutral in BLOCKED_PART:
        if by[b][key] != neutral:
            if key == "Element Pan Switch":
                block(key, by[b][key], "not in the engine's sound format", "the element pans centred, as the switch does", APPROXIMATED)
            else:
                block(key, by[b][key], "not in the engine's sound format")
    steps = {k: p2[k] - 64 + offsets.get(k, 0) for k in (*awm2.PART_OFFSETS, *PART_OFFSET_IDS)}
    boxes = [pfm.decode(b, "part.ctrlbox") for b in p["ctrlbox"]]
    part = {"bend_up": p3["Pitch Bend Range Upper"] - 64, "bend_down": p3["Pitch Bend Range Lower"] - 64,
            "mono": int(p1["Mono/Poly Mode"] == 0),
            "portamento": p3["Portamento Time"] if p1["Portamento Switch"] and portamento_master else 0,
            "vel_depth": p2["Velocity Sensitivity Depth"], "vel_offset": p2["Velocity Sensitivity Offset"],
            **{pid: by[b][key] - off for b, key, pid, off in PART_LFO}, **{pid: steps[k] for k, pid in PART_OFFSET_IDS.items()}}
    for n, b in enumerate(boxes[16:], 17):
        if b["Controller Set Switch"] and b["Controller Set Destination"] not in HOST:
            block("Controller Set 17-32", n, "the engine's sound holds controller boxes 1-16")
    for n, b in enumerate(boxes[:16], 1):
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

    snd = {"part": part, "elements": [], "numbers": [], "sources": [], "regions": [], "files": []}
    elements, regions, files = snd["elements"], snd["regions"], snd["files"]
    for number, e in enumerate(p["elements"], 1):
        el = {k: pfm.decode(e[k], "el." + k) for k in ("e1", "osc", "amp", "pitch", "filter")}
        if not el["e1"]["Element Switch"]:
            continue
        osc, pitch = el["osc"], el["pitch"]
        bank, why = waves.regions(osc["Wave Select"], osc["Wave Number"])
        if bank is None:
            block("Wave Number", osc["Wave Number"], why, f"element {number} left out")
            continue
        if len(elements) == LIMITS["elements"]:
            block("Elements past 32", number, "the format holds 32 elements", f"element {number} left out")
            continue
        for (b, key), neutral in BLOCKED_ELEMENT.items():
            if el[b][key] != neutral:
                block(key, el[b][key], "not in the engine's sound format")
        for n in range(1, 5):
            if keyctrl[f"Key Controller Set {n} Switch"] and el["e1"][f"Key Controller Set {n} Switch"]:
                block(f"Key Controller Set {n}", 1, "not in the engine's sound format")
        v = {pid: el[b][key] - off for b, key, pid, off in ELEMENT_KEYS}
        if not p1["Element Pan Switch"]:
            v["amp_pan"] = 64
        for key, n in steps.items():
            for op, step, lo, hi in awm2.PART_OFFSETS.get(key, ()) if n else ():
                pid = op.removeprefix("oscairn_")
                v[pid] = min(hi, max(lo, v[pid] + step * n))
        if el["e1"]["Key On Delay Tempo Sync Switch"]:
            v["keyon_delay_note"] = el["osc"]["Key On Delay Note Length"]
        else:
            v["keyon_delay"] = el["osc"]["Key On Delay Time Length"]
        v["element_number"] = min(number, 8)
        if number > 8:
            block("Elements 9-128", 1, "the engine numbers a part's elements 1-8",
                  "numbered 8 (the level offset elements 2-8 take with the filter thru)", APPROXIMATED)
        for k, b in enumerate(boxes[:16], 1):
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
    while len(regions) > LIMITS["regions"] or len(files) > LIMITS["samples"]:
        block("Regions or samples past 1024", snd["numbers"][-1], "the format holds 1024 regions and 1024 samples",
              f"element {snd['numbers'][-1]} left out")
        drop(snd, {len(elements) - 1})
    for values, table in (([part], PART), (elements, ELEMENT)):
        for vals in values:
            for pid, x in vals.items():
                lo, hi = table[pid][1:3]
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
    ("fix", "status"): a filter type it does not build plays as type 0 when it is a low-pass type (LOW_PASS), else thru;
    a box is left out; Legato elements play as Normal, of Cycle and Random elements the first of each element group
    plays, A.SW Off elements play as Normal and A.SW 1/2 On elements are left out (the switches rest off); a region is left
    out; a part LFO destination slot it does not move gets depth 0 and loses the boxes on its depth; any other value goes to the engine's default."""
    gone, chosen = set(), set()
    for g in gaps:
        e, pid, value = g.get("element"), g["param"], g["value"]
        if e is not None:
            g["number"] = snd["numbers"][e]  # the element's number in the Part, for the report
        box = re.match(r"box(\d+)_", pid)
        if pid == "fil_type":
            snd["elements"][e]["fil_type"] = 0 if value in LOW_PASS else 18
            g["fix"], g["status"] = ("played as type 0 (low-pass)", APPROXIMATED) if value in LOW_PASS else ("played through (type 18)", DROPPED)
        elif box:
            for k in [k for k in snd["part"] if k.startswith(box[0])]:
                del snd["part"][k]
            g["fix"], g["status"] = f"box {box[1]} left out", DROPPED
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
        elif pid == "region":
            snd["regions"][value] = None
            g["fix"], g["status"] = "region left out", DROPPED
        else:
            table, vals = (ELEMENT, snd["elements"][e]) if e is not None else (PART, snd["part"])
            vals[pid] = table[pid][3]
            g["fix"], g["status"] = f"set to the engine's default {table[pid][3]}", DROPPED
    if None in snd["regions"]:
        snd["regions"][:] = [r for r in snd["regions"] if r]
    drop(snd, gone)


def decoded_mb(files):
    """What the engine decodes the samples to (16-bit, whole): frames x channels x 2 bytes, in MB (2^20), read from the
    WAV or FLAC headers."""
    total = 0
    for path in files:
        with open(path, "rb") as f:
            head = f.read(4096)
        if head[:4] == b"fLaC":  # STREAMINFO: channels - 1 in 3 bits, total samples in 36 bits
            x = int.from_bytes(head[18:26], "big")
            total += (x & ((1 << 36) - 1)) * (((x >> 41) & 7) + 1) * 2
        else:  # RIFF: the fmt chunk's channels, the data chunk's size over the block alignment
            at, channels, align, size = 12, 1, 2, 0
            with open(path, "rb") as f:
                while True:
                    f.seek(at)
                    h = f.read(8)
                    if len(h) < 8:
                        break
                    cid, n = h[:4], struct.unpack("<I", h[4:])[0]
                    if cid == b"fmt ":
                        _, channels, _, _, align = struct.unpack("<HHIIH", f.read(14))
                    elif cid == b"data":
                        size = n
                    at += 8 + n + (n & 1)
            total += size // max(align, 1) * channels * 2
    return total / 2 ** 20


def _c2(x):
    """A value in hundredths as the text form writes it (at most two decimals)."""
    return f"{x / 100:.2f}".rstrip("0").rstrip(".")


def text(sound, refs):
    """The sound's text form (`oscairn-pcm-sound/0`, or /1 with waveforms): the values away from the engine's defaults,
    the samples by `refs`, then the waveform ids (format 1)."""
    def named(vals, table):
        return " ".join(f"{pid}={vals[pid]}" for pid in table if pid in vals and vals[pid] != table[pid][3])
    wids, elements = sound.get("waveform_ids"), ELEMENT_V1 if "waveform_ids" in sound else ELEMENT
    out = [f"oscairn-pcm-sound/{1 if wids is not None else 0}"]
    if named(sound["part"], PART):
        out.append("part " + named(sound["part"], PART))
    out += ["sample " + r for r in refs]
    out += ["waveform " + w for w in wids or ()]
    out += [("element " + named(e, elements)).rstrip() for e in sound["elements"]]
    for r in sound["regions"]:
        t = [f"key={r['key'][0]}-{r['key'][1]}", f"vel={r['vel'][0]}-{r['vel'][1]}", f"root={r['root']}"]
        t += [f"{k}={_c2(r[k]) if k != 'transpose' else r[k]}" for k in ("transpose", "tune", "level", "pan") if r[k]]
        t += [f"element={r['element']}", f"sample={r['sample']}"] + ([f"loop={r['loop'][0]}-{r['loop'][1]}"] if r["loop"] else [])
        out.append("region " + " ".join(t))
    return "\n".join(out) + "\n"


def blob(sound, refs):
    """The sound's binary form (the engine's docs/sound-format.md: "OPCM", version 0, size, CRC-32, the tables)."""
    wids, elements = sound.get("waveform_ids"), ELEMENT_V1 if "waveform_ids" in sound else ELEMENT
    part = [sound["part"].get(pid, row[3]) for pid, row in PART.items()]
    body = struct.pack("<4H", len(refs), len(sound["elements"]), len(sound["regions"]), len(part)) + struct.pack(f"<{len(part)}h", *part)
    for r in refs:
        body += bytes([len(r.encode())]) + r.encode()
    for e in sound["elements"]:
        values = sorted((elements[pid][0], x) for pid, x in e.items() if x != elements[pid][3])
        body += struct.pack("<H", len(values)) + b"".join(struct.pack("<Hh", i, x) for i, x in values)
    for r in sound["regions"]:
        start, end = r["loop"] or (0, 0)
        body += struct.pack("<5BbBBHHiihHII", *r["key"], *r["vel"], r["root"], r["transpose"], int(bool(r["loop"])), 0,
                            r["element"], r["sample"], r["tune"], r["level"], r["pan"], 0, start, end)
    if wids is not None:  # format 1: the waveform ids after the regions
        body += struct.pack("<H", len(wids)) + b"".join(bytes.fromhex(w) for w in wids)
    return b"OPCM" + struct.pack("<HHII", 0 if wids is None else 1, 0, 16 + len(body), zlib.crc32(body)) + body


# Sound format 1 (the engine's coming loader; the waveform spec's section 3): element parameters appended to
# core/params.inc in this order, and samples and waveforms as content-addressed assets.
V1_ELEMENT = [("waveform", 0, 32, 0), ("key_lo", 0, 127, 0), ("key_hi", 0, 127, 127), ("vel_lo", 1, 127, 1), ("vel_hi", 1, 127, 127),
              ("coarse", -48, 48, 0), ("fine", -64, 63, 0)]
ELEMENT_V1 = {**ELEMENT, **{n: (len(ELEMENT) + i, lo, hi, d) for i, (n, lo, hi, d) in enumerate(V1_ELEMENT)}}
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


def to_v1(snd, waves, packs, library):
    """Rewrites a sound (built and fixed as format 0) as format 1: each element plays its waveform (the provider's key
    banks, one canonical .owf per distinct set) with its limits, coarse and fine tune as element parameters; an element
    keeps explicit regions when its key or velocity limits are inverted (format 1 has one range) or its waveform is
    refused. Samples become one-record packs. Returns findings: [{"param", "value", "why", "fix", "status"}]; a sample
    the packer refuses leaves out the regions that use it."""
    findings, wids, owf, explicit = [], [], {}, []
    for i, src in enumerate(snd["sources"]):
        e = snd["elements"][i]
        if src["keys"][0] > src["keys"][1] or src["vels"][0] > src["vels"][1]:
            findings.append({"param": "Explicit regions", "value": snd["numbers"][i], "why": "inverted key or velocity limits "
                             "(format 1 has one range)", "fix": f"element {snd['numbers'][i]} keeps explicit regions", "status": None})
            explicit.append(i)
            continue
        banks = []
        try:
            for r in waves.regions(*src["wave"])[0]:
                banks.append(_bank(r, packs.record(r["sample"])[0]))
            wid, data = waveform_file(banks)
        except Refused as x:
            findings.append({"param": "Waveform" if str(x).startswith("WF_") else "Sample pack", "value": snd["numbers"][i],
                             "why": f"refused: {x}", "fix": f"element {snd['numbers'][i]} keeps explicit regions", "status": APPROXIMATED})
            explicit.append(i)
            continue
        packs.check(wid, data)
        owf[wid] = data
        if wid not in wids:
            wids.append(wid)
        e.update(waveform=wids.index(wid) + 1, key_lo=src["keys"][0], key_hi=src["keys"][1], vel_lo=src["vels"][0],
                 vel_hi=src["vels"][1], coarse=src["coarse"], fine=src["fine"])
    refs, assets, regions = [], [], []

    def asset(sid, osp):
        ref = {"library": library, "path": f"{oscairn.SAMPLE_ASSETS}{sid}.osp", "sha256": oscairn._sha256_file(osp)}
        if ref not in [a for a, _, _ in assets]:
            assets.append((ref, oscairn.archive_path(ref["path"]), osp))

    for w in wids:  # each waveform before the samples it names, in the order its key banks use them
        ref = {"library": library, "path": f"{oscairn.WAVEFORM_ASSETS}{w}.owf", "sha256": hashlib.sha256(owf[w]).hexdigest()}
        assets.append((ref, oscairn.archive_path(ref["path"]), owf[w]))
        n = struct.unpack_from("<H", owf[w], 16)[0]
        for k in range(n):
            sid = owf[w][20 + 32 * k:52 + 32 * k].hex()
            asset(sid, packs.by_id[sid])
    for r in snd["regions"]:  # explicit regions name their samples directly, as sample:<id>
        if r["element"] not in explicit:
            continue
        try:
            sid, osp = packs.record(snd["files"][r["sample"]])
        except Refused as x:
            findings.append({"param": "Sample pack", "value": snd["numbers"][r["element"]], "why": f"refused: {x}",
                             "fix": "the regions that use it left out", "status": DROPPED})
            continue
        if "sample:" + sid not in refs:
            refs.append("sample:" + sid)
        asset(sid, osp)
        regions.append({**r, "sample": refs.index("sample:" + sid)})
    v1 = {**snd, "regions": regions, "waveform_ids": wids}
    sizes = [[a[0]["path"], os.path.getsize(a[2]), os.path.getsize(packs.source[a[0]["path"][len(oscairn.SAMPLE_ASSETS):-4]])]
             for a in assets if a[1].endswith(".osp")]
    snd.update(text=text(v1, refs), blob=blob(v1, refs), assets=assets, waveform_ids=wids, v1_sizes=sizes)
    return findings


def _shell(knobs, precision, ribbon=0.0):
    """The shell's values as it writes them (C++ stream of a float, `precision` digits): Level, Pan, Polyphony Limit, the 8
    knobs at the sound's own values (raw / 1023), the ribbon (`ribbon`, 0..1), the two switches (off), the box destinations."""
    vals = (1, 0, POLYPHONY, *(k / 1023 for k in knobs), ribbon, 0, 0, *[0] * DESTINATIONS)
    return " ".join(f"{struct.unpack('f', struct.pack('f', x))[0]:.{precision}g}" for x in vals)


def _patch(snd, precision, ribbon):
    knobs = [snd["part"][f"knob{n}"] for n in range(1, 9)]
    return f'{_shell(knobs, precision, ribbon)} {oscairn._quoted(snd["library"])} {oscairn._quoted(snd["path"])} ' + \
        base64.b64encode(snd["blob"]).decode()


def state(snd, ribbon=0.0):
    """The plugin's CLAP state with one sound: its shell values, the base asset reference, the blob in base64."""
    return f"{HEADER}\n {_patch(snd, 9, ribbon)}\n".encode()


def snapshot(snd, name, ribbon=0.0):
    """The plugin's sound-contexts snapshot as it saves one: the sound in slot 0, every channel on it, the other slots free."""
    return (f"{SNAPSHOT}\n1 {oscairn._quoted(name)} {_patch(snd, 17, ribbon)}\n" + "0\n" * (CONTEXTS - 1) + "0 " * 16 + "\n").encode()


class Coverage:
    """The engine's own coverage report: `pcbench coverage` run on a sound's text form. Calling it returns
    [{"param", "value", "why"}], one per distinct gap (a sound it refuses to read is one, its reason the tool's)."""

    def __init__(self, tool):
        self.tool = tool

    def __call__(self, sound_text):
        with tempfile.NamedTemporaryFile("w", suffix=".pcm") as f:
            f.write(sound_text)
            f.flush()
            r = subprocess.run([self.tool, "coverage", f.name], capture_output=True, text=True, timeout=60)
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


def engine_boxes(p):
    """[(box number, source, destination)] for the Part's active boxes 1-16 the engine takes (all but HOST's)."""
    return [(k, b["Controller Set Source"], b["Controller Set Destination"]) for k, b in
            enumerate((pfm.decode(raw, "part.ctrlbox") for raw in p["ctrlbox"][:16]), 1)
            if b["Controller Set Switch"] and b["Controller Set Destination"] not in HOST]


def find_tool(explicit=None):
    """The engine's pcbench: the named path, $PERFCONV_PCBENCH, or `pcbench` on the PATH; None if there is none."""
    return explicit or os.environ.get("PERFCONV_PCBENCH") or shutil.which("pcbench")


def choose(mode, p, waves, offsets, portamento_master, coverage, library="user", max_mb=256, packs=None):
    """(sound or None, blockers, why the Part cannot play or None) for a sample Part, `mode` "pcm" (else None, [], None).
    Best effort: the sound holds everything the engine supports; what it does not is left out or neutralised (build, fix)
    and listed in the blockers with what was done (an empty list: fully covered). Unplayable, and muted by the caller: a
    drum kit, a Part none of whose elements can play, samples that decode past `max_mb` (the sound is still returned, for
    its size). `packs`: a Packs to write sound format 1 (to_v1; coverage is still decided on the equivalent format 0
    sound, which pcbench reads), else format 0. The sound: {"blob", "text",
    "library", "path", "assets": [(asset reference, archive path, file)], "part", "decoded_mb"}. `coverage`: as Coverage.
    A sound the engine refuses is a converter bug: it raises."""
    if mode != "pcm":
        return None, [], None
    if p["engine"] != 0:
        return None, [{"param": "Drum Part", "value": p["engine"], "why": "the converter writes no drum kit for the engine",
                       "fix": "the part is muted", "status": DROPPED}], "a drum kit (no drum-kit form in the engine's sound format)"
    snd, blockers = build(p, waves, offsets, portamento_master)
    for attempt in range(3):
        if not snd["regions"]:
            return None, blockers, "no element can play"
        base, path, refs, used = references(snd["files"], library)
        snd.update(text=text(snd, refs), blob=blob(snd, refs), library=base, path=path, assets=used)
        gaps = coverage(snd["text"])
        if not gaps:
            break
        if any(g["param"] == "sound" for g in gaps) or attempt == 2:
            raise RuntimeError("the engine does not take the converter's sound: " + "; ".join(f"{g['param']}={g['value']} ({g['why']})" for g in gaps))
        fix(snd, gaps)
        blockers += gaps
    mb = decoded_mb(snd["files"])
    snd["decoded_mb"] = round(mb, 1)
    if mb > max_mb:  # shortcut: until the engine streams (the pack milestone), a whole decode must fit in memory
        return snd, blockers, f"samples need {snd['decoded_mb']:.0f} MB decoded; the engine does not stream yet"
    if packs:
        snd["v1_findings"] = to_v1(snd, waves, packs, library)
    return snd, blockers, None
