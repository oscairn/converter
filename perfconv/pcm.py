"""AWM2 Part -> the sample engine's sound (org.oscairn.pcm), where the engine covers everything the Part uses.

The sound (the engine's docs/sound-format.md, v0) is the Part's elements in their raw units, a region table built from
the wave provider's key banks, and the samples as references. Element parameters take the ids of the engine's
core/params.inc (the sfizz fork's `oscairn_*` opcode stems, so awm2.ELEMENT_OPCODES names most of them), part
parameters those of core/partparams.inc: bend range, mono, portamento, velocity sensitivity, the controller boxes
raw and the knob values. perfconv/pcm_params.json (tools/import_pcm_params.py) holds the ids, their order, ranges and
defaults with the commit and SHA-256s of the lists; tests/test_pcm.py fails when it is stale.

What the engine covers is its own verdict: `Coverage` runs `pcbench coverage` (built from the plugin's source) on the
sound's text form. The converter adds what the format cannot hold at all (BLOCKED_ELEMENT, BLOCKED_PART, drum kits,
Part offsets whose step is not known, a waveform the provider lacks); anything either reports keeps the Part on
Oscairn Sampler (sfizz). A box on a host destination (HOST: the insertion and system effects, the sends, Part Volume, the
part knobs, the non-tone-generator parameters) stays outside the sound and is converted as on the sfizz path, or, where
the converter has no host target for it yet, reported by name (`host_missing`) without blocking the Part; every other box is the engine's, and one from a knob, the ribbon or the
switches drives the plugin's parameter of that source (ids 3-13, the same as Oscairn VA's: va.source_param).

Held outside the sound, as on the sfizz path: the Part's level and pan, its key and velocity limits, Note Shift and
the Zone's shift (Oscairn's zones on the wire), the HOST boxes, insertion effects (the chain; elements play on the
main output, `split_outputs` 0).
"""
import base64
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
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
    [("e1", f"Controller Set {n} Switch", f"box_sw{n}", 0) for n in range(1, 17)]
# Element values the format has no place for, at the value that changes nothing (the engine's docs/coverage.md: "no").
BLOCKED_ELEMENT = {("osc", "Random Pan Depth"): 0, ("osc", "Alternate Pan Depth"): 64, ("osc", "Scaling Pan Depth"): 64,
                   ("osc", "Velocity Cross Fade"): 0, ("pitch", "Pitch Velocity Sensitivity"): 64, ("pitch", "Random Pitch Depth"): 0,
                   ("pitch", "Fine Tune Key Follow Scaling Sensitivity"): 64, ("filter", "Filter Resonance Velocity Sensitivity"): 64}
# Part values likewise: block, key, the neutral value.
BLOCKED_PART = [("p3", "Detune", 128), ("p3", "Micro Tuning Scale", 0), ("p1", "Element Pan Switch", 1)] + \
    [("lfo", f"LFO Depth {n}", 0) for n in (1, 2, 3)]
# Part values the sound holds (read when the Part goes to the engine).
PART_READ = [("p1", "Mono/Poly Mode"), ("p1", "Portamento Switch"), ("p3", "Pitch Bend Range Upper"), ("p3", "Pitch Bend Range Lower"),
             ("p3", "Portamento Time"), ("p2", "Velocity Sensitivity Depth"), ("p2", "Velocity Sensitivity Offset")] + \
    [(b, k) for b, k, _ in BLOCKED_PART]


def references(files, library):
    """How the sound names its samples, the one place that decides it: (base library, base path, [reference per file],
    [(asset reference, archive path, file)]). Today each sample is a loose file, an asset of `library`
    (oscairn.file_asset: `<hash>/<name>`), and the base is that library's root; the shell resolves `base/reference`
    through the host's oscairn.assets.
    shortcut: loose files only; when samples move into packs (.osp) this returns the pack's base and in-pack names."""
    used = [(*oscairn.file_asset(f, library), f) for f in files]
    return library, "", [ref["path"] for ref, _, _ in used], used


def build(p, waves, offsets, portamento_master):
    """The sound's tables from an AWM2 Part: ({"part": {id: value}, "elements": [{id: value}], "regions": [...],
    "files": [sample file]}, blockers the converter finds itself). `offsets`: the Performance's, {Part offset key:
    value - 64}."""
    blockers = []

    def block(param, value, why):
        if {"param": param, "value": value, "why": why} not in blockers:
            blockers.append({"param": param, "value": value, "why": why})

    p1, p2, p3, lfo = (pfm.decode(p[k], "part." + k) for k in ("p1", "p2", "p3", "lfo"))
    by = {"p1": p1, "p2": p2, "p3": p3, "lfo": lfo}
    for b, key, neutral in BLOCKED_PART:
        if by[b][key] != neutral:
            block(key, by[b][key], "not in the engine's sound format")
    steps = {k: p2[k] - 64 + offsets.get(k, 0) for k in (*awm2.PART_OFFSETS, *awm2.UNKNOWN_STEP)}
    for k in awm2.UNKNOWN_STEP:
        if steps[k]:
            block("Part " + k, steps[k], "a Part offset whose step on sample Parts is not known")
    boxes = [pfm.decode(b, "part.ctrlbox") for b in p["ctrlbox"]]
    part = {"bend_up": p3["Pitch Bend Range Upper"] - 64, "bend_down": p3["Pitch Bend Range Lower"] - 64,
            "mono": int(p1["Mono/Poly Mode"] == 0),
            "portamento": p3["Portamento Time"] if p1["Portamento Switch"] and portamento_master else 0,
            "vel_depth": p2["Velocity Sensitivity Depth"], "vel_offset": p2["Velocity Sensitivity Offset"]}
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

    elements, regions, files = [], [], []
    for number, e in enumerate(p["elements"], 1):
        el = {k: pfm.decode(e[k], "el." + k) for k in ("e1", "osc", "amp", "pitch", "filter")}
        if not el["e1"]["Element Switch"]:
            continue
        if number > 8:  # left out, so that the engine still judges the rest
            block("Elements 9-128", 1, "the engine plays a part's elements 1-8")
            continue
        for (b, key), neutral in BLOCKED_ELEMENT.items():
            if el[b][key] != neutral:
                block(key, el[b][key], "not in the engine's sound format")
        for n in range(1, 5):
            if keyctrl[f"Key Controller Set {n} Switch"] and el["e1"][f"Key Controller Set {n} Switch"]:
                block(f"Key Controller Set {n}", 1, "not in the engine's sound format")
        v = {pid: el[b][key] - off for b, key, pid, off in ELEMENT_KEYS}
        for key, n in steps.items():
            for op, step, lo, hi in awm2.PART_OFFSETS.get(key, ()) if n else ():
                pid = op.removeprefix("oscairn_")
                v[pid] = min(hi, max(lo, v[pid] + step * n))
        if el["e1"]["Key On Delay Tempo Sync Switch"]:
            v["keyon_delay_note"] = el["osc"]["Key On Delay Note Length"]
        else:
            v["keyon_delay"] = el["osc"]["Key On Delay Time Length"]
        v["element_number"] = number
        for k, b in enumerate(boxes[:16], 1):
            if b["Controller Set Switch"] and b["Controller Set Source"] == MOD_WHEEL and b["Controller Set Destination"] in ELFO \
                    and el["e1"][f"Controller Set {k} Switch"]:
                v[ELFO[b["Controller Set Destination"]]] = b["Controller Set Ratio"] - 128
        index = len(elements)
        elements.append(v)
        osc, pitch = el["osc"], el["pitch"]
        bank, why = waves.regions(osc["Wave Select"], osc["Wave Number"])
        if bank is None:
            block("Wave Number", osc["Wave Number"], why)
            continue
        coarse = pitch["Coarse Tune"] - 64
        fine = int((pitch["Fine Tune"] - 64) * 100 / 64)  # cents, truncated toward zero (the engine's docs, measured)
        lo, hi, lov, hiv = osc["Note Limit Low"], osc["Note Limit High"], osc["Velocity Limit Low"], osc["Velocity Limit High"]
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
    if not regions and not blockers:
        block("Element Switch", 0, "no element plays a region (the engine's sound needs one)")
    for values, table in (([part], PART), (elements, ELEMENT)):
        for vals in values:
            for pid, x in vals.items():
                if not table[pid][1] <= x <= table[pid][2]:
                    block(pid, x, f"outside the engine's range {table[pid][1]}-{table[pid][2]}")
    return {"part": part, "elements": elements, "regions": regions, "files": files}, blockers


def _c2(x):
    """A value in hundredths as the text form writes it (at most two decimals)."""
    return f"{x / 100:.2f}".rstrip("0").rstrip(".")


def text(sound, refs):
    """The sound's text form (`oscairn-pcm-sound/0`): the values away from the engine's defaults, the samples by `refs`."""
    def named(vals, table):
        return " ".join(f"{pid}={vals[pid]}" for pid in table if pid in vals and vals[pid] != table[pid][3])
    out = ["oscairn-pcm-sound/0"]
    if named(sound["part"], PART):
        out.append("part " + named(sound["part"], PART))
    out += ["sample " + r for r in refs]
    out += [("element " + named(e, ELEMENT)).rstrip() for e in sound["elements"]]
    for r in sound["regions"]:
        t = [f"key={r['key'][0]}-{r['key'][1]}", f"vel={r['vel'][0]}-{r['vel'][1]}", f"root={r['root']}"]
        t += [f"{k}={_c2(r[k]) if k != 'transpose' else r[k]}" for k in ("transpose", "tune", "level", "pan") if r[k]]
        t += [f"element={r['element']}", f"sample={r['sample']}"] + ([f"loop={r['loop'][0]}-{r['loop'][1]}"] if r["loop"] else [])
        out.append("region " + " ".join(t))
    return "\n".join(out) + "\n"


def blob(sound, refs):
    """The sound's binary form (the engine's docs/sound-format.md: "OPCM", version 0, size, CRC-32, the tables)."""
    part = [sound["part"].get(pid, row[3]) for pid, row in PART.items()]
    body = struct.pack("<4H", len(refs), len(sound["elements"]), len(sound["regions"]), len(part)) + struct.pack(f"<{len(part)}h", *part)
    for r in refs:
        body += bytes([len(r.encode())]) + r.encode()
    for e in sound["elements"]:
        values = sorted((ELEMENT[pid][0], x) for pid, x in e.items() if x != ELEMENT[pid][3])
        body += struct.pack("<H", len(values)) + b"".join(struct.pack("<Hh", i, x) for i, x in values)
    for r in sound["regions"]:
        start, end = r["loop"] or (0, 0)
        body += struct.pack("<5BbBBHHiihHII", *r["key"], *r["vel"], r["root"], r["transpose"], int(bool(r["loop"])), 0,
                            r["element"], r["sample"], r["tune"], r["level"], r["pan"], 0, start, end)
    return b"OPCM" + struct.pack("<HHII", 0, 0, 16 + len(body), zlib.crc32(body)) + body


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
        for m in re.finditer(r"^not covered: (?:(?:element \d+|part) (\w+)=(-?\d+)|(region) \d+): (.*)$", r.stdout, re.M):
            gap = {"param": m[1] or m[3], "value": int(m[2]) if m[2] else None, "why": m[4]}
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


def choose(mode, p, waves, offsets, portamento_master, coverage, library="user"):
    """(sound or None, blockers): the sample Part on the engine when `mode` ("auto", "pcm", "sfizz") allows it and nothing
    blocks it. The sound: {"blob", "text", "library", "path", "assets": [(asset reference, archive path, file)], "part"}.
    `coverage`: a callable as Coverage. "pcm" raises when something blocks."""
    if mode == "sfizz":
        return None, []
    if p["engine"] != 0:
        blockers = [{"param": "Drum Part", "value": p["engine"], "why": "the converter writes no drum kit for the engine"}]
        snd = None
    else:
        snd, blockers = build(p, waves, offsets, portamento_master)
        if snd["regions"]:
            base, path, refs, used = references(snd["files"], library)
            snd.update(text=text(snd, refs), blob=blob(snd, refs), library=base, path=path, assets=used)
            blockers += coverage(snd["text"])
    if blockers and mode == "pcm":
        raise ValueError("--sample-engine pcm: the engine does not cover this Part: "
                         + "; ".join(f"{b['param']}={b['value']} ({b['why']})" for b in blockers))
    return (None if blockers else snd), blockers
