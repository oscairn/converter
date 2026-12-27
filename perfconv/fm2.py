"""FM-X Part -> Oscairn FM (org.oscairn.fm) sound.

The engine's sound is the model's raw values by name (docs/sound-format.md of the engine: `fm-sound/1`, names `name` and
`opN.name`), so a Part's blocks are read by key and only lose their storage offset, which `fmx`'s tables hold.
What the engine plays is the ENGINE's verdict: `Coverage` runs its `fmbench coverage` on the sound
this module writes and everything it reports is listed in the Part's report (nothing is neutralised: the values stay, the
engine ignores them until it plays them).

perfconv/fm2_params.json holds the engine's parameter table (crates/fm-core/src/params.rs) with the commit and the SHA-256
of the file it came from; a value outside a parameter's range is a converter error. The plugin's state is `fm-state 1`
(docs/plugin.md): the sound alone in slot 0 on the main bus, every channel on it (what the plugin's `save_sound` writes).
"""
import json
import os
import re
import shutil
import subprocess
import tempfile

from . import oscairn, pcm
from .sources.yamaha import controls, fmx, pfm
from .report import APPROXIMATED, Block, DROPPED, add

PLUGIN_ID = "org.oscairn.fm"
PLUGIN_FILE = "oscairn-fm.clap"
STATE_HEADER, SOUND_HEADER = "fm-state 1", "fm-sound/1"
MODELS_FROM = (0, 6, 10)  # the first FM release with models (asset-based models)
KEY_BOXES_FROM = (0, 6, 12)  # the first FM release with key controller sets 1-4 (ids 600-627)
MODEL_ITEMS_FROM = (0, 6, 13)  # the first FM release with RFC 0052 library-item models (org.oscairn.fm.yamaha)
MOTION_LANES_FROM = (0, 6, 17)  # the first FM release with Motion Lanes 1-4 (ids 267-270)
MOTION_LANE_PARAM = 267  # CLAP parameter ids 267-270 are Motion Lanes 1-4 (box sources 18-21, 0..1023 as a knob's)
SLFO_LANE_FROM = (0, 7, 0)  # the first FM release exporting Sound LFO on param-target lane 0 (oscairn/fm#53)
SLFO_LANE = 0
MODEL_ITEM_TYPE = "org.oscairn.fm.model"
MODEL_FM_X = "org.oscairn.fm.yamaha-fm-x"  # the Yamaha FM-X model ID (Models/*.ofm-model)
MODEL_FM_X_SHA256 = "4795fe04c63d8ecc7977346340d45935607fc715476528d6c7eb5ed726f5340c"

with open(os.path.join(os.path.dirname(__file__), "fm2_params.json")) as _f:
    TABLE = json.load(_f)
OPS = 8
SWITCHES = [f"ctrl_set{i}" for i in range(1, 33)] + [f"key_ctrl_set{i}" for i in range(1, 5)] + [f"slfo_box{i}" for i in range(1, 4)]
# name -> (id, lo, hi, default), in id order; operator parameters as opN.name
PARAMS = {}
for _base, _group in ((0, "common"), (100, "filter"), (200, "part")):
    for _k, (_n, _lo, _hi, _df) in enumerate(TABLE[_group]):
        PARAMS[_n] = (_base + _k, _lo, _hi, _df)
for _b in range(32):  # controller boxes 1-32: eight raw fields each (docs/sound-format.md of the engine)
    for _k, (_n, _lo, _hi, _df) in enumerate(TABLE["box"]):
        PARAMS[f"box{_b + 1}_{_n}"] = (300 + 8 * _b + _k, _lo, _hi, _df)
for _op in range(OPS):
    for _k, _n in enumerate(SWITCHES):
        PARAMS[f"op{_op + 1}.{_n}"] = (1000 + 100 * _op + _k, 0, 1, 1)
    for _k, (_n, _lo, _hi, _df) in enumerate(TABLE["op"]):
        PARAMS[f"op{_op + 1}.{_n}"] = (1000 + 100 * _op + 40 + _k, _lo, _hi, TABLE["last_op_level_default"] if _n == "level" and _op == OPS - 1 else _df)

# source key -> engine name, per block. The offset is fmx's for the key; the two below keep their stored value (the engine's
# range is the stored one: 5-21, 5-24).
COMMON = {
    "Random Pan Depth": "random_pan", "Alternate Pan Depth": "alternate_pan", "Scaling Pan Depth": "scaling_pan",
    "Key On Delay Time Length": "key_on_delay", "Key On Delay Tempo Sync Switch": "key_on_delay_sync",
    "Key On Delay Note Length": "key_on_delay_length", "Pitch Velocity Sensitivity": "pitch_velocity",
    "Random Pitch Depth": "random_pitch", "Pitch Key Follow Sensitivity": "pitch_key_follow",
    "Pitch Key Follow Sensitivity Center Note": "pitch_key_centre",
    "PEG Initial Level": "pitch_eg_level_initial", "PEG Attack Level": "pitch_eg_level_attack",
    "PEG Decay 1 Level": "pitch_eg_level_decay1", "PEG Decay 2 Level": "pitch_eg_level_decay2",
    "PEG Release Level": "pitch_eg_level_release", "PEG Attack Time": "pitch_eg_time_attack",
    "PEG Decay 1 Time": "pitch_eg_time_decay1", "PEG Decay 2 Time": "pitch_eg_time_decay2",
    "PEG Release Time": "pitch_eg_time_release", "PEG Depth Velocity Sensitivity": "pitch_eg_depth_velocity",
    "PEG Depth": "pitch_eg_depth", "PEG Time Key Follow Sensitivity": "pitch_eg_time_key_follow",
    "2nd LFO Wave": "lfo_wave", "2nd LFO Speed": "lfo_speed", "2nd LFO Phase": "lfo_phase", "2nd LFO Delay Time": "lfo_delay",
    "2nd LFO Key On Reset": "lfo_key_on_reset", "2nd LFO Pitch Modulation Depth": "lfo_pitch_depth",
    "2nd LFO Amplitude Modulation Depth": "lfo_amp_depth", "2nd LFO Filter Modulation Depth": "lfo_filter_depth",
    "Algorithm Number": "algorithm", "Feedback Level": "feedback", "LFO Speed Range": "lfo_speed_range",
    "LFO Extended Speed": "lfo_extended_speed", "FM Depth": "macro_depth", "FM Harmonics": "macro_ratio",
    "FM Attack": "macro_attack", "FM Decay": "macro_decay", "FM Sustain": "macro_sustain", "FM Release": "macro_release",
    "FM Texture": "macro_texture",
}
FILTER = {
    "Filter Type": "filter_type", "Filter Cutoff Frequency": "cutoff", "Filter Cutoff Velocity Sensitivity": "cutoff_velocity",
    "Filter Resonance/ Width": "resonance", "Filter Resonance Velocity Sensitivity": "resonance_velocity",
    "HPF Cutoff Frequency": "hpf_cutoff", "Distance": "distance", "Filter Gain": "filter_gain",
    "FEG Hold Time": "filter_eg_time_hold", "FEG Attack Time": "filter_eg_time_attack", "FEG Decay 1 Time": "filter_eg_time_decay1",
    "FEG Decay 2 Time": "filter_eg_time_decay2", "FEG Release Time": "filter_eg_time_release",
    "FEG Hold Level": "filter_eg_level_hold", "FEG Attack Level": "filter_eg_level_attack",
    "FEG Decay 1 Level": "filter_eg_level_decay1", "FEG Decay 2 Level": "filter_eg_level_decay2",
    "FEG Release Level": "filter_eg_level_release", "FEG Depth": "filter_eg_depth",
    "FEG Time Velocity Sensitivity Segment": "filter_eg_time_velocity_segment",
    "FEG Time Velocity Sensitivity": "filter_eg_time_velocity", "FEG Depth Velocity Sensitivity": "filter_eg_depth_velocity",
    "FEG Depth Velocity Sensitivity Curve": "filter_eg_depth_velocity_curve",
    "FEG Time Key Follow Sensitivity": "filter_eg_time_key_follow",
    "FEG Time Key Follow Sensitivity Center Note": "filter_eg_time_key_centre",
    "Filter Cutoff Key Follow Sensitivity": "cutoff_key_follow", "Filter Cutoff Scaling Break Point 1": "cutoff_break1",
    "Filter Cutoff Scaling Break Point 2": "cutoff_break2", "Filter Cutoff Scaling Break Point 3": "cutoff_break3",
    "Filter Cutoff Scaling Break Point 4": "cutoff_break4", "Filter Cutoff Scaling Offset 1": "cutoff_offset1",
    "Filter Cutoff Scaling Offset 2": "cutoff_offset2", "Filter Cutoff Scaling Offset 3": "cutoff_offset3",
    "Filter Cutoff Scaling Offset 4": "cutoff_offset4", "HPF Cutoff Key Follow Sensitivity": "hpf_key_follow",
}
OPERATOR = {
    "Oscillator Key On Reset": "key_on_reset", "Oscillator Frequency Mode": "mode", "Tune Coarse": "coarse", "Tune Fine": "fine",
    "Detune": "detune", "Pitch Key Follow Sensitivity": "fixed_key_follow", "Pitch Velocity Sensitivity": "pitch_velocity",
    "Spectral Form": "form", "Spectral Skirt": "spread", "Spectral Resonance": "formant",
    "PEG Initial Level": "pitch_eg_level_initial", "PEG Attack Level": "pitch_eg_level_attack",
    "PEG Attack Time": "pitch_eg_time_attack", "PEG Decay Time": "pitch_eg_time_decay",
    "AEG Attack Level": "eg_level_attack", "AEG Decay 1 Level": "eg_level_decay1", "AEG Decay 2 Level": "eg_level_decay2",
    "AEG Release (Hold) Level": "eg_level_release", "AEG Attack Time": "eg_time_attack", "AEG Decay 1 Time": "eg_time_decay1",
    "AEG Decay 2 Time": "eg_time_decay2", "AEG Release Time": "eg_time_release", "AEG Hold Time": "eg_time_hold",
    "AEG Time Key Follow Sensitivity": "eg_time_key_follow", "Operator Level": "level",
    "Level Scaling Break Point": "scaling_break", "Level Scaling Low Depth": "scaling_low_depth",
    "Level Scaling High Depth": "scaling_high_depth", "Level Scaling Low Curve −Linear, −Exp,": "scaling_low_curve",
    "Level Scaling High Curve": "scaling_high_curve", "Level Velocity Sensitivity": "level_velocity",
    "2nd LFO Pitch Modulation Depth Offset": "lfo_pitch_offset", "2nd LFO Amplitude Modulation Depth Offset": "lfo_amp_offset",
    "Part LFO Destination 1 Depth Ratio": "slfo_ratio1", "Part LFO Destination 2 Depth Ratio": "slfo_ratio2",
    "Part LFO Destination 3 Depth Ratio": "slfo_ratio3",
    "Pitch Controller Sensitivity": "pitch_ctrl_sens", "Level Controller Sensitivity": "level_ctrl_sens",
}
OPERATOR_OFFSETS = {"Pitch Controller Sensitivity": 7, "Level Controller Sensitivity": 7}  # fmx drops them: stored 0-14
PART_P2 = {
    "Velocity Sensitivity Depth": "velocity_depth", "Velocity Sensitivity Offset": "velocity_offset",
    "AEG Attack Time": "amp_eg_attack_offset", "AEG Decay Time": "amp_eg_decay_offset", "AEG Sustain Level": "amp_eg_sustain_offset",
    "AEG Release Time": "amp_eg_release_offset", "FEG Depth": "filter_eg_depth_offset", "Filter Cutoff Frequency": "cutoff_offset",
    "Filter Resonance/ Width": "resonance_offset",
}
# The plugin parameters a scene's Part offsets move, as pcm.SCENE_OFFSETS: each is the offset itself (the Part's and the Performance's).
SCENE_OFFSETS = {kind: {k: (PARAMS[PART_P2[k]][0], None, 1, -64, 63) for k in keys} for kind, keys in pcm.SCENE_OFFSETS.items()}
PART_P3 = {
    "Pitch Bend Range Upper": "bend_up", "Pitch Bend Range Lower": "bend_down", "Detune": "detune", "Note Shift": "note_shift",
    "Portamento Time": "portamento_time", "Portamento Mode": "portamento_mode", "Portamento Time Mode": "portamento_time_mode",
    "Micro Tuning Scale": "tuning_scale", "Micro Tuning Root": "tuning_root",
}
PART_LFO = {
    "LFO Phase": "slfo_phase", "LFO Wave": "slfo_wave", "LFO Speed": "slfo_speed", "LFO Tempo Speed": "slfo_tempo_speed",
    "LFO Delay Time": "slfo_delay", "LFO Fade In Time": "slfo_fade_in", "LFO Hold Time": "slfo_hold",
    "LFO Fade Out Time": "slfo_fade_out", "LFO Key On Reset": "slfo_key_on_reset", "LFO Destination 1": "slfo_dest1",
    "LFO Depth 1": "slfo_depth1", "LFO Destination 2": "slfo_dest2", "LFO Depth 2": "slfo_depth2",
    "LFO Destination 3": "slfo_dest3", "LFO Depth 3": "slfo_depth3", "User LFO Cycle": "slfo_user_cycle",
    "User LFO Slope": "slfo_user_slope", "Part LFO Random Speed Depth": "slfo_random_speed",
    **{f"User LFO Step Value {i}": f"slfo_step{i}" for i in range(1, 17)},
}
STORED = ("key_on_delay_length", "slfo_tempo_speed")  # the engine's value is the stored one
# Part values that add the Performance's (and the note shift): their sum can leave the range, and is clamped, reported
SUMS = ("amp_eg_attack_offset", "amp_eg_decay_offset", "amp_eg_sustain_offset", "amp_eg_release_offset", "filter_eg_depth_offset",
        "cutoff_offset", "resonance_offset", "note_shift")


RIBBON_SOURCE = 6
# engine field, the model's key (without "Controller Set "), offset: the ratio is stored plus 128
BOX_FIELDS = [("src", "Source", 0), ("dst", "Destination", 0), ("ratio", "Ratio", 128), ("pol", "Polarity", 0),
              ("bank", "Curve Bank", 0), ("curve", "Curve Type", 0), ("p1", "Curve Parameter 1", 0), ("p2", "Curve Parameter 2", 0)]
KEY_BOX_FIELDS = BOX_FIELDS[1:]  # key controller sets 1-4 have no source field (always per-key polyphonic aftertouch)
_KEY_BOX_SPEC = [("dst", 0, 58, 0), ("ratio", -128, 127, 0), ("pol", 0, 1, 0), ("bank", 0, 25, 0),
                 ("curve", 0, 31, 0), ("p1", 0, 127, 5), ("p2", 0, 127, 0)]
KEY_BOX_PARAMS = {f"key_box{b + 1}_{n}": (600 + 7 * b + k, lo, hi, df)
                  for b in range(4) for k, (n, lo, hi, df) in enumerate(_KEY_BOX_SPEC)}


def engine_boxes(p):
    """[(box number, decoded box)] for the Part's active boxes 1-32 the engine takes (all but the host's destinations)."""
    return [(k, b) for k, b in enumerate((pfm.decode(raw, "part.ctrlbox") for raw in p["ctrlbox"]), 1)
            if b["Controller Set Switch"] and b["Controller Set Destination"] not in pcm.HOST]


def source_param(src):
    """The engine's parameter id a box source is, or None for a source that reaches it as MIDI: assignable knobs 1-8 (sources
    8-15), the ribbon (6), assignable switches 1-2 (16, 17); ids 256-266, in this order."""
    if controls.KNOB_FIRST <= src < controls.KNOB_FIRST + 8:
        return PARAMS[f"knob{src - controls.KNOB_FIRST + 1}"][0]
    return {RIBBON_SOURCE: PARAMS["ribbon"][0], 16: PARAMS["switch1"][0], 17: PARAMS["switch2"][0]}.get(src)


def motion_lane_param(src, version):
    """The engine's parameter id for Motion Lane box sources 18-21 (ids 267-270) in an Oscairn FM of `version`, or None."""
    return MOTION_LANE_PARAM + src - 18 if 18 <= src <= 21 and _version(version) >= MOTION_LANES_FROM else None


def has_slfo_lane(version):
    """Whether an Oscairn FM of `version` exports its Sound LFO on param-target lane 0 (0.7.0+, oscairn/fm#53)."""
    return _version(version) >= SLFO_LANE_FROM


_OFFSETS = {"common": fmx.COMMON, "filter": fmx.FILTER, "op": {**fmx.OPERATOR, **OPERATOR_OFFSETS}, "p2": fmx.PART_P2, "p3": fmx.PART_P3,
            "lfo": fmx.PART_LFO}


def _apply(values, block, names, offsets, prefix=""):
    for key, name in names.items():
        values[prefix + name] = block[key] - (0 if name in STORED else offsets.get(key, 0))  # stored as is: what fmx does not map


def convert(f, pb, section, portamento_master, offsets=None, note_shift=0, boxes=(), key_assign="source", version="0.6.8"):
    """{engine name: value} for the Part (`f`: its FM-X engine data, `pb`: its part blocks, report.Block by name; `boxes`:
    engine_boxes(p)). Reads every field, the controller sets, sensitivities and micro tuning too; the boxes by the engine's raw
    fields, and the box sources' own parameters: the assignable knobs at their stored values, the ribbon at its resting
    position when a box uses it (the switches rest off, as for the sibling engines). A value outside the engine's
    range is a ValueError, except the Part offsets that add the Performance's (and the note shift): those are clamped and
    reported."""
    values = {}
    common = Block(section, "fmx.common", f["common"])
    _apply(values, common, COMMON, _OFFSETS["common"])
    common.finish()
    filt = Block(section, "fmx.filter", f["filter"])
    _apply(values, filt, FILTER, _OFFSETS["filter"])
    filt.finish()
    for n, o in enumerate(f["op"], 1):
        op = Block(section, "fmx.op", o["op"], f"fmx.op[{n}]")
        _apply(values, op, OPERATOR, _OFFSETS["op"], f"op{n}.")
        op.finish()
        sw = Block(section, "fmx.opsw", o["sw"], f"fmx.opsw[{n}]")
        for key in sw.values:
            m = re.fullmatch(r"(Operator Key )?Controller Set (\d+) Switch", key)
            if m:
                values[f"op{n}.{'key_' if m[1] else ''}ctrl_set{m[2]}"] = sw[key]
            elif key.startswith("LFO Box "):
                values[f"op{n}.slfo_box{key[8]}"] = sw[key]
        sw.finish()
    p1 = pb["p1"]
    values["mono_poly"], source_assign = p1["Mono/Poly Mode"], p1["Key Assign Mode"]
    values["key_assign"] = source_assign if key_assign == "source" else 0  # both 0 single, 1 multi
    values["portamento"] = 1 if (p1["Portamento Switch"] and portamento_master) else 0  # on only when both switches are
    values["slfo_tempo_sync"] = p1["LFO Tempo Sync"]
    _apply(values, pb["p2"], PART_P2, _OFFSETS["p2"])
    for key, name in PART_P2.items():
        values[name] += (offsets or {}).get(key, 0)
    _apply(values, pb["p3"], PART_P3, _OFFSETS["p3"])
    values["note_shift"] += note_shift
    _apply(values, pb["lfo"], PART_LFO, _OFFSETS["lfo"])
    for n, b in boxes:
        values.update({f"box{n}_{field}": b[f"Controller Set {key}"] - off for field, key, off in BOX_FIELDS})
    if _key_boxes(version) and "keyctrl" in pb:
        kc = pb["keyctrl"]
        for n in range(1, 5):
            if kc[f"Key Controller Set {n} Switch"]:
                values.update({f"key_box{n}_{field}": kc[f"Key Controller Set {n} {key}"] - off for field, key, off in KEY_BOX_FIELDS})
            else:
                for _, key, _ in KEY_BOX_FIELDS:
                    kc.skip(f"Key Controller Set {n} {key}")
    for n in range(1, 9):
        values[f"knob{n}"] = pb["p2"][f"Assignable Knob {n} Value"]
    if any(b["Controller Set Source"] == RIBBON_SOURCE for _, b in boxes):
        values["ribbon"] = round(controls.PHYSICAL[RIBBON_SOURCE][2] * 127)
    for name, v in values.items():
        lo, hi = (KEY_BOX_PARAMS if name in KEY_BOX_PARAMS else PARAMS)[name][1:3]
        if lo <= v <= hi:
            continue
        if name not in SUMS:
            raise ValueError(f"Oscairn FM: {name}={v} is outside its range {lo}..{hi}")
        add(section, APPROXIMATED, "fm2", name, f"with the Performance's: clamped to {lo}..{hi}", v)
        values[name] = min(hi, max(lo, v))
    return values


def sound_text(values):
    """The engine's text form of the values away from its defaults: the part-wide ones on one line, each operator's on its own."""
    lines = [SOUND_HEADER]
    groups = [[]] + [[] for _ in range(OPS)]
    all_params = PARAMS if not any(k in KEY_BOX_PARAMS for k in values) else {**PARAMS, **KEY_BOX_PARAMS}
    for name, (_, _, _, df) in sorted(all_params.items(), key=lambda kv: kv[1][0]):
        v = values.get(name, df)
        if v != df:
            groups[int(name[2]) if name.startswith("op") and name[2].isdigit() else 0].append(f"{name}={v}")
    return "\n".join(lines + [" ".join(g) for g in groups if g]) + "\n"


def _version(version):
    return tuple(int(x) for x in version.split("."))


def _models(version):
    """Whether an Oscairn FM of this version has models, so the state names its model (the Yamaha FM-X one: these are FM-X
    Parts); an older FM reads no model line, and the sound is what it played before."""
    return _version(version) >= MODELS_FROM


def _key_boxes(version):
    """Whether an Oscairn FM of this version has key controller sets 1-4 (ids 600-627)."""
    return _version(version) >= KEY_BOXES_FROM


def model_assets(version):
    """RFC 0052 model item asset reference(s) for an Oscairn FM node of `version` (>= 0.6.13)."""
    return [oscairn.model_asset(MODEL_ITEM_TYPE, MODEL_FM_X, MODEL_FM_X_SHA256)] if _version(version) >= MODEL_ITEMS_FROM else []


def state(text, name, version="0.6.8"):
    """The plugin's CLAP state (`fm-state 1`): the sound in slot 0 on the main bus, every channel on it, and (an FM with
    models) its model."""
    model = f"model {MODEL_FM_X}\n" if _models(version) else ""
    return f"{STATE_HEADER}\nselected {' '.join(['0'] * 16)}\n{model}sound 0 bus 0 {name.encode()[:63].decode(errors='ignore')}\n{text}end\n".encode()


class Coverage:
    """The engine's own coverage report: `fmbench coverage` run on a sound text. Calling it returns
    [{"param", "value", "why"}] (param as the text form names it, `opN.name` for an operator's)."""

    def __init__(self, tool):
        self.tool = tool

    def __call__(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".fm-sound") as f:
            f.write(text)
            f.flush()
            r = subprocess.run([self.tool, "coverage", f.name], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise RuntimeError(f"{self.tool} coverage failed ({r.returncode}): {r.stderr.strip()[:200]}")
        return [{"param": m[2], "value": int(m[1]), "why": m[3]}
                for m in re.finditer(r"^not covered: \d+=(-?\d+): ((?:op\d\.)?\w+), (.*)$", r.stdout, re.M)]


def find_tool(explicit=None):
    """The engine's fmbench: the named path, $PERFCONV_FMBENCH, or `fmbench` on the PATH; None if there is none."""
    return explicit or os.environ.get("PERFCONV_FMBENCH") or shutil.which("fmbench")


def report_gaps(section, gaps, boxes=()):
    """Lists what the engine does not play in the Part's report, one dropped entry each (operators as fm2.op[N]). A box
    whose destination or source it does not play is "not played" (dropped, at the box); one whose curve it plays as
    linear is approximated. `boxes`: engine_boxes(p); section["fm2_boxes"] counts the destinations played and not."""
    unplayed = set()
    for g in gaps:
        box = re.fullmatch(r"box(\d+)_dst", g["param"])
        m = re.fullmatch(r"op(\d)\.(\w+)", g["param"])
        if box and "a curve" in g["why"]:
            add(section, APPROXIMATED, f"part.ctrlbox[{box[1]}]", "Controller Set Curve Type", g["why"], g["value"])
        elif box:
            unplayed.add(int(box[1]))
            src = "source" in g["why"]
            b = dict(boxes).get(int(box[1]))
            add(section, DROPPED, f"part.ctrlbox[{box[1]}]", f"Controller Set {'Source' if src else 'Destination'}",
                f"not played by the engine: {g['why']}", b["Controller Set Source"] if src and b else g["value"])
        else:
            add(section, DROPPED, f"fm2.op[{m[1]}]" if m else "fm2", m[2] if m else g["param"], g["why"], g["value"])
    section["fm2_blocked"] = [g["param"] for g in gaps]
    section["fm2_boxes"] = {"played": [b["Controller Set Destination"] for n, b in boxes if n not in unplayed],
                            "not_played": [b["Controller Set Destination"] for n, b in boxes if n in unplayed]}
