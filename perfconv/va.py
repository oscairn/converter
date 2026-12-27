"""AN-X Part -> Oscairn VA (org.oscairn.va) patch, best effort.

Oscairn VA's sound is the reference model's own parameters in their raw units (the engine's core/params.inc:
671 values), so nothing is converted: a Part's blocks are copied by name. What the engine covers is the
ENGINE's verdict, not a rule copied here: `Coverage` runs the engine's own report (`vcbench coverage PATCH`,
built from the same source as the plugin) on the patch this module writes. Anything it reports is neutralised and
listed in the Part's report (`choose`). A controller box from an Assignable Knob is the engine's: the knob is a CLAP parameter of the plugin
(`KNOB_PARAM`), so the knob's Oscairn control (and the Super Knob chain into it) targets that parameter; coverage is
judged at the knob's stored value, which `engine_boxes` lets the converter warn about.

perfconv/va_params.json (tools/import_va_params.py) holds the engine's parameter ids, ranges and defaults, with
the commit and the SHA-256 of the params.inc it came from; tests/test_va.py fails when it is stale.

Held at the engine's defaults because the converter carries them elsewhere, so the engine must not apply them
too: Part Volume and Pan (the Part's level and pan), the Zone's and the Part's key and velocity limits and the
Zone's octave shift and transpose, and Note Shift (Oscairn's zones on the wire).
"""
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile

from . import oscairn, pcm
from .sources.yamaha import pfm

PLUGIN_ID = "org.oscairn.va"
PLUGIN_FILE = "oscairn-va.clap"
CONTEXTS = 8  # the plugin's sound contexts: its snapshot has a line for each
HEADER, SNAPSHOT = "oscairn-va-state 5", "oscairn-va-contexts/5"
MODELS_FROM = (0, 13, 0)  # the first VA release with models (0.13.0/0.14.0 numeric model index)
MODEL_IDS_FROM = (0, 14, 1)  # the first VA release with string model IDs (asset-based models)
MODEL_ITEMS_FROM = (0, 16, 0)  # the first VA release with RFC 0052 library-item models (org.oscairn.va.yamaha)
SCENE_OFFSETS_FROM = (0, 18, 2)  # the first VA release with Part Scene offsets (ids 79-85) and Motion Lanes (86-89)
MODEL_ITEM_TYPE = "org.oscairn.va.model"
MODEL_AN_X = "org.oscairn.va.yamaha-an-x"  # the Yamaha AN-X model ID (Models/*.ova-model)
MODEL_AN_X_SHA256 = "d39971641323b680449bab70e69ee920705d44f699a494f17a1da7cbf7b44694"
MODEL_AN_X_LEGACY = 1  # 0.13.0/0.14.0 numeric Yamaha AN-X model index
MODEL_ROLAND_JUNO_106 = "org.oscairn.va.roland-juno-106"
MODEL_ROLAND_JUNO_106_SHA256 = "36b3cefc0bf9023bc9f990d1f54bed4233d7b106ec3d260480e0acc0b50755c2"
MODEL_ROLAND_JUPITER_8 = "org.oscairn.va.roland-jupiter-8"
MODEL_ROLAND_JUPITER_8_SHA256 = "ec403e48574f1b24ee17ebfa068c0a7be9b2489e8248e1aa71b16aa989dd6cfb"
MODEL_ROLAND_JX_8P = "org.oscairn.va.roland-jx-8p"
MODEL_ROLAND_JX_8P_SHA256 = "55d1da4fa2ceb41aa8b46c6bdff866025face42cdb546b2416b0014269b8229f"
MODEL_ROLAND_SH_101 = "org.oscairn.va.roland-sh-101"
MODEL_ROLAND_SH_101_SHA256 = "e98711a77b7ea46c848c2ceea7613c6dc65f5811f6b620eda403659f03cbdb28"
KNOB_PARAM = 3  # CLAP parameter ids 3-10 are Assignable Knobs 1-8, 0..1 = raw 0..1023 (the engine's docs/parameters.md)
RIBBON_PARAM, SWITCH_PARAM = 11, 12  # the ribbon (0..1) and Assign Switches 1-2 (ids 12, 13: 0 or 1) as box sources
OSC3_PW_LFO_DEPTH_PARAM = 78  # box destination 127 on oscillator 3 (0.18.2+)
FOLLOWERS_FROM, FOLLOWER_PARAM = (0, 18, 4), 110  # the first VA release with Envelope Followers 1-16 (box sources 22-37) as ids 110-125
MOTION_LANE_PARAM = 86  # CLAP parameter ids 86-89 are Motion Lanes 1-4 (box sources 18-21, 0..1 = lane / 1023, 0.18.2+)
# Part Scene offsets (0.18.2+, ids 79-85): Part offset key -> (param id, sound base key or None, steps, min, max).
# Each replaces the part's offset directly (-64..63, raw = value + 64).
SCENE_OFFSETS = {
    "mix": {"Filter Cutoff Frequency": (79, None, 1, -64, 63),
            "Filter Resonance/ Width": (80, None, 1, -64, 63),
            "FEG Depth": (81, None, 1, -64, 63)},
    "aeg": {"AEG Attack Time": (82, None, 1, -64, 63),
            "AEG Decay Time": (83, None, 1, -64, 63),
            "AEG Sustain Level": (84, None, 1, -64, 63),
            "AEG Release Time": (85, None, 1, -64, 63)},
}
POLYPHONY = 16  # the shell's own limit, 1-64

with open(os.path.join(os.path.dirname(__file__), "va_params.json")) as _f:
    TABLE = json.load(_f)
PARAMS = {name: (id_, lo, hi, df) for id_, name, lo, hi, df in TABLE["params"]}

HELD = ("Part Volume", "Part Pan", "Part Velocity Limit Low", "Part Velocity Limit High", "Part Note Limit Low",
        "Part Note Limit High", "Part Note Shift", "Zone Octave Shift", "Zone Transpose", "Zone Velocity Limit Low",
        "Zone Velocity Limit High", "Zone Note Limit Low", "Zone Note Limit High")
_AT = re.compile(r" Switch @(\d+)")  # the converter's name for an oscillator's controller sets 10-31


def values(a, p, portamento_master, offsets=None, key_assign="source"):
    """{engine parameter name: (value, block, key)} for every parameter of the engine the Part's blocks hold
    (`a`: its AN-X engine data, `p`: the part record); the boxes on the host's destinations (pcm.HOST) are switched off, as
    controls.Part takes them. `offsets`: {Part offset key: the Performance's offset, value - 64}, folded into the Part's own offset
    unit for unit and clamped to the parameter's range, as the engine expects (it has them as Part parameters)."""
    out = {"Portamento Master Switch": (portamento_master, "common.c1", "Portamento Switch")}

    def take(prefix, raw, block):
        for k, v in pfm.decode(raw, block).items():
            out[prefix + _AT.sub(r" Switch \1", k)] = (v, block, k)

    take("", a["common"], "anx.common")
    take("", a["fold"], "anx.fold")
    for n, o in enumerate(a["osc"], 1):
        take(f"Osc{n} ", o["osc"], "anx.osc")
        take(f"Osc{n} ", o["sw"], "anx.oscsw")
    for n, f in enumerate(a["filt"], 1):
        take(f"Filter{n} ", f["filt"], "anx.filt")
        take(f"Filter{n} ", f["sw"], "anx.filtsw")
    for block in ("p1", "p2", "p3", "lfo", "keyctrl"):
        take("Part ", p[block], "part." + block)
    take("", p["zone"], "part.zone")
    for n, raw in enumerate(p["ctrlbox"][:16], 1):
        take(f"Box{n} ", raw, "part.ctrlbox")
        if out[f"Box{n} Controller Set Destination"][0] in pcm.HOST:
            out[f"Box{n} Controller Set Switch"] = (0, "part.ctrlbox", "Controller Set Switch")
    if key_assign == "single":  # 0 single, 1 multi, as in the source
        out["Part Key Assign Mode"] = (0, "part.p1", "Key Assign Mode")
    for key, n in (offsets or {}).items():
        name = "Part " + key
        if n and name in out and name in PARAMS:
            v, block, k = out[name]
            out[name] = (min(PARAMS[name][2], max(PARAMS[name][1], v + n)), block, k)
    return {k: v for k, v in out.items() if k in PARAMS}


def patch_text(vals):
    """The engine's patch text (`vcore-patch/1`): the values away from the engine's defaults, in its order, as it writes
    one. Returns (text, [parameter names whose value is outside the engine's range])."""
    parts, outside = ["vcore-patch/1"], []
    for id_, name, lo, hi, df in TABLE["params"]:
        v = df if name in HELD else vals[name][0] if name in vals else df
        if not lo <= v <= hi:
            outside.append(name)
        elif v != df:
            parts.append(f"{id_}={v}")
    return " ".join(parts), outside


def _shell(text, precision, ribbon=0.0):
    """The shell's values as it writes them (C++ stream of a float, `precision` digits): Level, Pan, Polyphony Limit, then the 8
    knob parameters at the patch's own values (raw / 1023); the patch text is read for the knobs' raw values. Then the ribbon
    (`ribbon`, 0..1) and the two switches (off)."""
    raw = {m[1]: int(m[2]) for m in re.finditer(r"(PartAssignableKnob\dValue)=(\d+)", text)}
    knobs = [raw.get(f"PartAssignableKnob{n}Value", PARAMS[f"Part Assignable Knob {n} Value"][3]) / 1023 for n in range(1, 9)]
    return " ".join(f"{struct.unpack('f', struct.pack('f', x))[0]:.{precision}g}" for x in (1, 0, POLYPHONY, *knobs, ribbon, 0, 0))


def _version(version):
    return tuple(int(x) for x in version.split("."))


def _models(version):
    """Whether a VA of this version has models, so the sound names its model (the Yamaha AN-X one: these are AN-X Parts); an
    older VA reads no model token, and the sound is what it played before."""
    return _version(version) >= MODELS_FROM


def has_scene_offsets(version):
    """Whether a VA build of `version` has Part Scene offset parameters (ids 79-85, 0.18.2+)."""
    return _version(version) >= SCENE_OFFSETS_FROM


def model_assets(version, model_id=MODEL_AN_X, sha256=MODEL_AN_X_SHA256):
    """RFC 0052 model item asset reference(s) for a VA node of `version` (>= 0.16.0)."""
    return [oscairn.model_asset(MODEL_ITEM_TYPE, model_id, sha256)] if _version(version) >= MODEL_ITEMS_FROM else []


def _tail(version, model_id=MODEL_AN_X):
    v = _version(version)
    if v >= MODEL_IDS_FROM:
        return f" {model_id}"
    if v >= MODELS_FROM:
        return f" {MODEL_AN_X_LEGACY}"
    return ""


def state(text, ribbon=0.0, version="0.11.6", model_id=MODEL_AN_X):
    """The plugin's CLAP state with one sound: its shell values, then the patch text, then the Output Bus (0, Main: the host sets
    it), then (a VA with models) its model."""
    return f'{HEADER}\n {_shell(text, 9, ribbon)} "{text}" 0{_tail(version, model_id)}\n'.encode()


def snapshot(text, name, ribbon=0.0, version="0.11.6", model_id=MODEL_AN_X):
    """The plugin's sound-contexts snapshot as it saves one: the patch as its one sound, every channel on it, the other
    slots free."""
    from .oscairn import _quoted
    return (f'{SNAPSHOT}\n1 {_quoted(name)} {_shell(text, 17, ribbon)} "{text}" 0{_tail(version, model_id)}\n' + "0\n" * (CONTEXTS - 1) + "0 " * 16 + "\n").encode()


def engine_boxes(p):
    """[(box number, source, destination)] for the Part's active boxes: every one but those on the host's destinations (pcm.HOST) is
    the engine's, whatever its source (the knobs, the ribbon and the switches are plugin parameters; the mod wheel, breath, foot
    controller 1, pitch bend and aftertouch reach it as MIDI). Whether it covers them is its own report."""
    out = []
    for k, raw in enumerate(p["ctrlbox"]):
        b = pfm.decode(raw, "part.ctrlbox")
        if b["Controller Set Switch"] and b["Controller Set Destination"] not in pcm.HOST:
            out.append((k + 1, b["Controller Set Source"], b["Controller Set Destination"]))
    return out


def source_param(src):
    """The plugin parameter a box source is, or None for a source that reaches it as MIDI: knobs 1-8 (sources 8-15) are ids 3-10,
    the ribbon (6) id 11, Assign Switches 1-2 (16, 17) ids 12-13."""
    if 8 <= src <= 15:
        return KNOB_PARAM + src - 8
    return {6: RIBBON_PARAM, 16: SWITCH_PARAM, 17: SWITCH_PARAM + 1}.get(src)


def motion_lane_param(src):
    """The plugin parameter for Motion Lane box sources 18-21 (ids 86-89, 0.18.2+), or None."""
    return MOTION_LANE_PARAM + src - 18 if 18 <= src <= 21 else None


def modulator_param(src, version):
    """The plugin parameter of a VA of `version` for a motion sequence lane or an envelope follower as a box source, or None."""
    if 22 <= src <= 37 and _version(version) >= FOLLOWERS_FROM:
        return FOLLOWER_PARAM + src - 22
    return motion_lane_param(src) if _version(version) >= SCENE_OFFSETS_FROM else None


class Coverage:
    """The engine's own coverage report: `vcbench coverage` run on a patch text. Calling it returns [{"param", "value", "why"}]."""

    def __init__(self, tool):
        self.tool = tool

    def __call__(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".patch") as f:
            f.write(text)
            f.flush()
            r = subprocess.run([self.tool, "coverage", f.name], capture_output=True, text=True, timeout=60)
        if r.returncode not in (0, 1):
            raise RuntimeError(f"{self.tool} coverage failed ({r.returncode}): {r.stderr.strip()[:200]}")
        return [{"param": m[1], "value": int(m[2]), "why": m[3]}
                for m in re.finditer(r"^not covered: (\w+)=(-?\d+): (.*)$", r.stdout, re.M)]


def find_tool(explicit=None):
    """The engine's vcbench: the named path, $PERFCONV_VCBENCH, or `vcbench` on the PATH; None if there is none."""
    return explicit or os.environ.get("PERFCONV_VCBENCH") or shutil.which("vcbench")


def choose(a, p, portamento_master, coverage, offsets=None, key_assign="source"):
    """(patch text, blockers, values): the Part on Oscairn VA. Best effort: what the
    engine does not cover is neutralised (fix) and listed in the blockers with what was done (none: fully covered).
    `coverage`: a callable as Coverage; a patch the engine refuses to read raises there (a converter bug)."""
    vals = values(a, p, portamento_master, offsets, key_assign)
    blockers = []
    for n in patch_text(vals)[1]:
        v, block, key = vals[n]
        lo, hi = PARAMS[n][1:3]
        vals[n] = (min(hi, max(lo, v)), block, key)
        blockers.append({"param": PARAMS[n][0], "value": v, "why": f"outside the engine's range {lo}-{hi}",
                         "fix": f"clamped to {vals[n][0]}", "status": "approximated"})
    stages, kept = {}, set()
    for attempt in range(5):
        text = patch_text(vals)[0]
        gaps = [g for g in coverage(text) if g["param"] not in kept]
        if not gaps:
            return text, blockers, vals
        if attempt == 4:
            raise RuntimeError("Oscairn VA still reports gaps after the converter's fixes: " + "; ".join(f"{g['param']}={g['value']}" for g in gaps))
        fix(vals, gaps, stages, kept)
        blockers += gaps


_MEASURED = re.compile(r"measured (\d+)-(\d+)")


def fix(vals, gaps, stages=None, kept=None):
    """Neutralises what the engine reports, nearest sound first, noting on each gap what was done ("fix", "status"): a
    controller box is switched off; a value outside the range its law was measured over (the engine says "measured A-B")
    is clamped into it; anything else, or a clamped value still reported, goes to the engine's default; a value the engine
    still reports at its default (the gap lies elsewhere, such as resonance at a high cutoff) is put back and kept, noted.
    `stages`: {name: [times fixed, the Part's value]} and `kept`: the ids kept, across calls."""
    stages = {} if stages is None else stages
    kept = set() if kept is None else kept
    names = {row[0]: row[1] for row in TABLE["params"]}
    for g in gaps:
        name = names[g["param"]]
        box = re.match(r"(Box\d+) ", name)
        m = _MEASURED.search(g["why"])
        if box:
            n = box[1] + " Controller Set Switch"
            vals[n] = (0, *vals[n][1:]) if n in vals else (0, "part.ctrlbox", "Controller Set Switch")
            g["fix"], g["status"] = f"{box[1].replace('Box', 'box ')} switched off", "dropped"
            continue
        rest = vals.get(name, (PARAMS[name][3], "", ""))[1:]
        st = stages.setdefault(name, [0, vals.get(name, (PARAMS[name][3],))[0]])
        st[0] += 1
        if st[0] == 1 and m:
            v = min(int(m[2]), max(int(m[1]), g["value"]))
            vals[name] = (v, *rest)
            g["fix"], g["status"] = f"clamped to {v}, the range its law was measured over", "approximated"
        elif st[0] <= (2 if m else 1):
            vals[name] = (PARAMS[name][3], *rest)
            g["fix"], g["status"] = f"set to the engine's default {PARAMS[name][3]}", "dropped"
        else:
            vals[name] = (st[1], *rest)
            kept.add(g["param"])
            g["fix"], g["status"] = f"kept at the Part's {st[1]}: the engine still reports it at its default", "approximated"
