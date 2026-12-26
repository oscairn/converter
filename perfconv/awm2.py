"""What the sample engine's and the organ's mappings share about an AWM2 element (pcm.py, organ.py): the engine's parameter for
each stored value, the Part offsets, the element level law and the key banks an element plays.

The opcode stems (`oscairn_...`) are the sample engine's parameter ids with a prefix, which pcm.py takes off."""
import math

from . import controls

ELEMENT_LEVEL = 60  # box destination
# Element level per ratio unit at c = 1 (perfconv/controls.py's law): not measured, taken as Part
# Volume's, the other 0-127 level destination.
ELEMENT_LEVEL_SCALE = 1.0
# (block, key, opcode, offset): opcode value = stored value - offset.
ELEMENT_OPCODES = [
    ("amp", "AEG Initial Level", "oscairn_ampeg_initial_level", 0), ("amp", "AEG Attack Time", "oscairn_ampeg_attack", 0),
    ("amp", "AEG Attack Level", "oscairn_ampeg_attack_level", 0), ("amp", "AEG Decay 1 Time", "oscairn_ampeg_decay1", 0),
    ("amp", "AEG Decay 1 Level", "oscairn_ampeg_decay1_level", 0), ("amp", "AEG Decay 2 Time", "oscairn_ampeg_decay2", 0),
    ("amp", "AEG Decay 2 Level", "oscairn_ampeg_decay2_level", 0), ("amp", "AEG Release Time", "oscairn_ampeg_release", 0),
    ("amp", "AEG Time Velocity Segment", "oscairn_ampeg_veltime_segments", 0),
    ("amp", "AEG Time Velocity Sensitivity", "oscairn_ampeg_veltime", 64),
    ("amp", "AEG Time Key Follow Sensitivity", "oscairn_ampeg_keytime", 64),
    ("amp", "AEG Time Key Follow Center Note", "oscairn_ampeg_keytime_center", 0),
    ("amp", "AEG Time Key Follow Sensitivity Release Adjustment", "oscairn_ampeg_keytime_release", 0),
    ("amp", "Level Velocity Sensitivity", "oscairn_amp_velsens", 64), ("amp", "Level Velocity Offset", "oscairn_amp_veloffset", 0),
    ("amp", "Level Sensitivity Key Curve", "oscairn_amp_velcurve", 0),
    ("pitch", "PEG Hold Time", "oscairn_pitcheg_hold", 0), ("pitch", "PEG Attack Time", "oscairn_pitcheg_attack", 0),
    ("pitch", "PEG Decay 1 Time", "oscairn_pitcheg_decay1", 0), ("pitch", "PEG Decay 2 Time", "oscairn_pitcheg_decay2", 0),
    ("pitch", "PEG Release Time", "oscairn_pitcheg_release", 0), ("pitch", "PEG Hold Level", "oscairn_pitcheg_hold_level", 0),
    ("pitch", "PEG Attack Level", "oscairn_pitcheg_attack_level", 0),
    ("pitch", "PEG Decay 1 Level", "oscairn_pitcheg_decay1_level", 0),
    ("pitch", "PEG Decay 2 Level", "oscairn_pitcheg_decay2_level", 0),
    ("pitch", "PEG Release Level", "oscairn_pitcheg_release_level", 0), ("pitch", "PEG Depth", "oscairn_pitcheg_depth", 64),
    ("filter", "Filter Cutoff Frequency", "oscairn_fil_cutoff", 0), ("filter", "Filter Resonance/ Width", "oscairn_fil_resonance", 0),
    ("filter", "HPF Cutoff Frequency", "oscairn_fil_hpf_cutoff", 0),
    ("filter", "Filter Cutoff Key Follow Sensitivity", "oscairn_fil_keyfollow", 0), ("filter", "Filter Gain", "oscairn_fil_gain", 0),
    ("filter", "Filter Cutoff Velocity Sensitivity", "oscairn_fil_velsens", 64),
    ("filter", "FEG Hold Time", "oscairn_fileg_hold", 0), ("filter", "FEG Attack Time", "oscairn_fileg_attack", 0),
    ("filter", "FEG Decay 1 Time", "oscairn_fileg_decay1", 0), ("filter", "FEG Decay 2 Time", "oscairn_fileg_decay2", 0),
    ("filter", "FEG Release Time", "oscairn_fileg_release", 0), ("filter", "FEG Hold Level", "oscairn_fileg_hold_level", 0),
    ("filter", "FEG Attack Level", "oscairn_fileg_attack_level", 0),
    ("filter", "FEG Decay 1 Level", "oscairn_fileg_decay1_level", 0),
    ("filter", "FEG Decay 2 Level", "oscairn_fileg_decay2_level", 0),
    ("filter", "FEG Release Level", "oscairn_fileg_release_level", 0), ("filter", "FEG Depth", "oscairn_fileg_depth", 64),
    ("filter", "FEG Time Velocity Sensitivity Segment", "oscairn_fileg_veltime_segments", 0),
    ("filter", "FEG Time Velocity Sensitivity", "oscairn_fileg_veltime", 64),
    ("filter", "FEG Time Key Follow Sensitivity", "oscairn_fileg_keytime", 64),
    ("filter", "FEG Time Key Follow Sensitivity Center Note", "oscairn_fileg_keytime_center", 0),
    ("filter", "FEG Depth Velocity Sensitivity", "oscairn_fileg_veldepth", 64),
    ("filter", "FEG Depth Velocity Sensitivity Curve", "oscairn_fileg_veldepth_curve", 0),
    ("pitch", "PEG Time Velocity Sensitivity Segment", "oscairn_pitcheg_veltime_segments", 0),
    ("pitch", "PEG Time Velocity Sensitivity", "oscairn_pitcheg_veltime", 64),
    ("pitch", "PEG Time Key Follow Sensitivity", "oscairn_pitcheg_keytime", 64),
    ("pitch", "PEG Time Key Follow Sensitivity Center Note", "oscairn_pitcheg_keytime_center", 0),
    ("pitch", "PEG Depth Velocity Sensitivity", "oscairn_pitcheg_veldepth", 64),
    ("pitch", "PEG Depth Velocity Sensitivity Curve", "oscairn_pitcheg_veldepth_curve", 0),
]
# Level scaling: break points as MIDI notes, offsets as displayed (raw - 128), key follow raw - 64, with
# the element level it scales.
LEVEL_SCALING = ([(f"Level Scaling Break Point {n}", f"oscairn_amp_scaling_key{n}", 0) for n in range(1, 5)] +
                 [(f"Level Scaling Offset {n}", f"oscairn_amp_scaling_offset{n}", 128) for n in range(1, 5)] +
                 [("Level Key Follow Sensitivity", "oscairn_amp_keyfollow", 64), ("Element Level", "oscairn_amp_level", 0)])
# Part offsets (part.p2, -64..+63, the Performance's added) -> [(opcode, values per step, low, high)]
# on every element. They are documented as offsets; the reference's step on sample Parts is not
# measured, so times and levels add one value per step (as the Performance offsets add to the
# Part's). Which element values each reaches is as measured on FM-X (decay: both decay times;
# sustain: the decay 2 level).
PART_OFFSETS = {
    "AEG Attack Time": [("oscairn_ampeg_attack", 1, 0, 127)],
    "AEG Decay Time": [("oscairn_ampeg_decay1", 1, 0, 127), ("oscairn_ampeg_decay2", 1, 0, 127)],
    "AEG Sustain Level": [("oscairn_ampeg_decay2_level", 1, 0, 127)],
    "AEG Release Time": [("oscairn_ampeg_release", 1, 0, 127)],
    "FEG Attack Time": [("oscairn_fileg_attack", 1, 0, 127)],
    "FEG Decay Time": [("oscairn_fileg_decay1", 1, 0, 127), ("oscairn_fileg_decay2", 1, 0, 127)],
    "FEG Sustain Level": [("oscairn_fileg_decay2_level", 1, 0, 255)],
    "FEG Release Time": [("oscairn_fileg_release", 1, 0, 127)],
}
# Performance offsets (common.c2) a sample Part adds that FM-X Parts have no Part offset for.
COMMON_OFFSETS = {"FEG Attack Time": "FEG Attack Time", "FEG Decay Time": "FEG Decay Time",
                  "FEG Release Time": "FEG Release Time"}


def rest_level(level, e1, boxes):
    """(Element level 0-127 with its element level boxes held at their sources' positions, [(box index, ratio, whether
    the position is known)]). `e1`: the element's decoded el.e1 values (its Controller Set switches); `boxes`: the Part's controller
    boxes as (source, destination, ratio, bipolar, source position or None), None for those switched off."""
    held = []
    for k, box in enumerate(boxes):
        if box and box[1] == ELEMENT_LEVEL and e1[f"Controller Set {k + 1} Switch"]:
            _, _, ratio, bipolar, x = box
            level += controls.offset(ELEMENT_LEVEL_SCALE, ratio, x or 0.0, bipolar)
            held.append((k, ratio, x is not None))
    return min(127, max(0, round(level))), held


def grid_db(level):
    """Element level 1-127 as dB on the reference's 0.375 dB grid."""
    return -0.375 * round(40 * math.log10(127 / level) / 0.375)


def _clip(r, lo, hi, lov, hiv, coarse=0, edges=(0, 127)):
    """The region's ranges clipped to the element's. The reference picks the key bank by the key
    plus the coarse tune, so the bank's keys move down by `coarse`; a bank at an end of `edges`
    (the lowest and highest keys any bank holds) reaches the end of the keyboard (inferred)."""
    rlo = int(r.get("lokey", r.get("key", 0)))
    rhi = int(r.get("hikey", r.get("key", 127)))
    rlo = 0 if rlo <= edges[0] else max(0, rlo - coarse)
    rhi = 127 if rhi >= edges[1] else min(127, rhi - coarse)
    vlo, vhi = int(r.get("lovel", 1)), int(r.get("hivel", 127))
    a, b, c, d = max(lo, rlo), min(hi, rhi), max(lov, vlo), min(hiv, vhi)
    return (a, b, c, d) if a <= b and c <= d else None
