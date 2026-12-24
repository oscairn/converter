"""AWM2 and Drum Parts -> SFZ for Oscairn Sampler (org.oscairn.sfizz, the sfizz fork's plan).

One <group> per element (or drum key) with its waveform's regions clipped to the element's key
and velocity range. Patches start with `<control> oscairn_profile=1`, under which the fork's
`oscairn_*` opcodes take the element's raw values (its plan, section 3 and decision 3: the
engine holds the fitted tables): the amplitude envelope with its velocity and key time scaling,
the level velocity law (with `amp_veltrack=0`), the balance pan, the pitch envelope, the filter
and its envelope, and the element LFO in reference mode, which acts through controller sets
from the mod wheel. Element level is `group_volume` on the reference's 0.375 dB grid, which adds
to a key bank's own `volume` (a region's `volume` replaces its group's). Level scaling, the
pitch envelope's sensitivities and key-off elements are written as the fork builds them (K40,
K13, K42). What the fork does not build yet (EQ, cutoff scaling, the Part LFO) is reported. Filter types are
written as the stored code, which the fork reads (its decision 22).
"""
import math
import os

from . import controls, oscairn, pfm
from .report import APPROXIMATED, Block, DROPPED, TODO, add

PLUGIN_ID = "org.oscairn.sfizz"
# XA Control values the fork's element selection decides (Legato, Cycle, Random, A.SW Off/1 On/2 On)
SELECTED_XA = (1, 3, 4, 5, 6, 7)
# The plugin's Assign Switch 1 and 2 parameters (CLAP IDs), which A.SW elements follow
SWITCH_PARAMS = {1: 2, 2: 3}
PLUGIN_FILE = "oscairn-sampler.clap"
# Filter codes the reference does not load (9, 20), passes untouched (18) or plays flat with the
# filter gain only (21): the sfizz fork's decision 22. Codes 0-21 are written as stored.
PASSING_FILTERS = {9: "does not load on the reference: passes the signal through",
                   20: "does not load on the reference: passes the signal through",
                   18: "passes the signal untouched (the reference's late low-pass, the fork's K27, is not modelled)"}
MOD_WHEEL = 1
ELFO_DESTINATIONS = {64: "pitch", 65: "amp"}  # Element LFO PMD, AMD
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
# Level scaling (the fork's K40): break points as MIDI notes, offsets as displayed (raw - 128),
# key follow raw - 64, with the element level it scales; written only when it changes anything.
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
# Offsets whose step on sample Parts is not known, left out and reported. FM-X Parts' measured
# steps (8 cutoff values, 2 resonance, 2 FEG depth per step) do not carry over: with them a
# sample Part's cutoff offset of -50 left it about 10 dB too dark where it had been 5 dB too
# bright without it (a whole-sound comparison against the reference).
UNKNOWN_STEP = ("FEG Depth", "Filter Cutoff Frequency", "Filter Resonance/ Width")
# Performance offsets (common.c2) a sample Part adds that FM-X Parts have no Part offset for.
COMMON_OFFSETS = {"FEG Attack Time": "FEG Attack Time", "FEG Decay Time": "FEG Decay Time",
                  "FEG Release Time": "FEG Release Time"}


def part_offsets(p2, common, section):
    """{Part offset: steps} for an AWM2 Part: its own (part.p2) plus the Performance's
    (`common`, {Part offset: steps}), each reported where it is not 0."""
    out = {}
    for key in (*PART_OFFSETS, *UNKNOWN_STEP):
        n = p2[key] - 64 + common.get(key, 0)
        if n and key in PART_OFFSETS:
            out[key] = n
            add(section, APPROXIMATED, "part.p2", key, "with the Performance's: added in steps of one, not measured", n)
        elif n:
            add(section, DROPPED, "part.p2", key, "with the Performance's: its step on sample Parts is not known", n)
    return out


# Read and reported elsewhere, or with no effect while what they shape is off.
ELEMENT_NOT_BUILT = ("Filter Cutoff Scaling", "HPF Cutoff Key Follow", "EQ ",
                     "Part LFO", "Distance", "Filter Resonance Velocity",
                     "Pitch Velocity", "Random Pitch", "Pitch Key Follow", "Fine Tune Key Follow")


def rest_level(level, e1, boxes):
    """(Element level 0-127 with its element level boxes held at their sources' positions, [(box index, ratio, whether
    the position is known)]). `e1`: the element's decoded el.e1 values (its Controller Set switches); `boxes` as convert_elements'."""
    held = []
    for k, box in enumerate(boxes):
        if box and box[1] == ELEMENT_LEVEL and e1[f"Controller Set {k + 1} Switch"]:
            _, _, ratio, bipolar, x = box
            level += controls.offset(ELEMENT_LEVEL_SCALE, ratio, x or 0.0, bipolar)
            held.append((k, ratio, x is not None))
    return min(127, max(0, round(level))), held


def grid_db(level):
    """Element level 1-127 as dB on the reference's 0.375 dB grid (the fork's plan, K1)."""
    return -0.375 * round(40 * math.log10(127 / level) / 0.375)

COPY = ("pitch_keycenter", "volume", "tune", "pan", "loop_mode", "loop_start", "loop_end", "offset", "end",
        "amplitude", "ampeg_release")


def _region(r, lokey, hikey, lovel, hivel, extra):
    ops = {"sample": r["sample"], "lokey": lokey, "hikey": hikey, "lovel": lovel, "hivel": hivel}
    for k in COPY:
        if k in r:
            ops[k] = r[k]
    ops.update(extra)
    return ops


def _transpose(r, coarse):
    """A key bank's own transpose (semitones) with the coarse tune added, on the region: a
    region's transpose replaces its group's."""
    return {"transpose": int(r["transpose"]) + coarse} if "transpose" in r else {}


def _tune(r, fine):
    """The fine tune (cents) added to a key bank's own tune, on the region: a region's tune
    replaces its group's."""
    return {"tune": round(float(r.get("tune", 0)) + fine, 2)} if fine else {}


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


ELEMENT_TODO = "not converted for the sample engine yet"


def _profile(blocks, section, boxes, offsets=None):
    """The element's `oscairn_*` opcodes (and `amp_veltrack=0`) for the group, with the Part
    offsets ({Part offset: steps}) added."""
    amp, pitch, filt, e1 = blocks["amp"], blocks["pitch"], blocks["filter"], blocks["e1"]
    g = {"amp_veltrack": 0}
    for block, key, opcode, off in ELEMENT_OPCODES:
        g[opcode] = blocks[block][key] - off
    for key, n in (offsets or {}).items():
        for opcode, step, lo, hi in PART_OFFSETS[key]:
            g[opcode] = min(hi, max(lo, g[opcode] + step * n))
    scaling = {opcode: amp[key] - off for key, opcode, off in LEVEL_SCALING}
    if any(v for k, v in scaling.items() if k.startswith(("oscairn_amp_scaling_offset", "oscairn_amp_keyfollow"))):
        g.update(scaling)
    t = filt["Filter Type"]
    if 0 <= t <= 21:
        g["oscairn_fil_type"] = t
        if t in PASSING_FILTERS:
            add(section, APPROXIMATED, filt.label, "Filter Type", PASSING_FILTERS[t], t)
    else:
        g["oscairn_fil_type"] = 18
        add(section, DROPPED, filt.label, "Filter Type", "not a documented filter type: played through", t)
    # The element LFO in reference mode: it acts only through controller sets (the fork's K18-K19).
    g["oscairn_elfo_mode"] = 0
    for k, (src, dst, ratio, *_) in enumerate(boxes):
        if src == MOD_WHEEL and dst in ELFO_DESTINATIONS and e1.peek(f"Controller Set {k + 1} Switch"):
            g[f"oscairn_elfo_{ELFO_DESTINATIONS[dst]}_oncc1"] = ratio
    for k in list(e1.values):
        if k.startswith("Controller Set"):
            e1.skip(k)  # which boxes reach the element: read with the boxes
    for b in (amp, pitch, filt):
        for k in b.values:
            if k.startswith(ELEMENT_NOT_BUILT) or k.startswith("LFO"):
                if k.startswith("LFO"):
                    b.skip(k)  # in reference mode the element LFO's own settings change nothing (K18)
                else:
                    b.drop(k, "not built in the sample engine yet")
    return g


def convert_elements(elements, section, waves, boxes=(), offsets=None, mono=False):
    """AWM2 elements -> list of SFZ groups [(group opcodes, [region opcodes])]. `boxes`: the
    Part's controller boxes as (source, destination, ratio, bipolar, source position or None),
    None for those switched off;
    `offsets`: the Part offsets, part_offsets(); `mono`: the Part's Mono/Poly Mode is Mono.

    XA Control: Key Off elements are release regions (the fork's K42). Legato, Cycle, Random and
    A.SW elements, and every element of a mono Part, go to the fork's element selection: each
    group carries its element's number, XA Control, element group and note and velocity limits
    (oscairn_element...), and oscairn_mono=1 in a mono Part."""
    groups = []
    selection = mono or any(pfm.decode(e["e1"], "el.e1")["Element Switch"] and pfm.decode(e["osc"], "el.osc")["XA Control"] in SELECTED_XA
                            for e in elements)
    for i, e in enumerate(elements, 1):
        e1 = Block(section, "el.e1", e["e1"], f"el[{i}].e1", instance=i - 1)
        osc = Block(section, "el.osc", e["osc"], f"el[{i}].osc")
        amp = Block(section, "el.amp", e["amp"], f"el[{i}].amp")
        pitch = Block(section, "el.pitch", e["pitch"], f"el[{i}].pitch")
        filt = Block(section, "el.filter", e["filter"], f"el[{i}].filter")
        on = e1.peek("Element Switch")
        e1.skip("Element Switch")
        if not on:
            for b in (e1, osc, amp, pitch, filt):
                for k in b.values:
                    b.skip(k)
            continue
        select, number = osc["Wave Select"], osc["Wave Number"]
        regions, why = waves.regions(select, number)
        if regions is None:
            add(section, TODO, osc.label, "Wave Number", why, f"{select}:{number}")
        lo, hi = osc["Note Limit Low"], osc["Note Limit High"]
        lov, hiv = osc["Velocity Limit Low"], osc["Velocity Limit High"]
        g = {"transpose": pitch["Coarse Tune"] - 64}
        fine = pitch["Fine Tune"] - 64
        if fine:
            add(section, APPROXIMATED, pitch.label, "Fine Tune", "taken as cents; the step is not measured", fine)
        if osc["Element Pan"] != 64:
            g["oscairn_pan"] = osc.peek("Element Pan")  # the reference's balance law (the fork's K1)
        xa, group_no = osc["XA Control"], osc["Element Group Number"]
        if xa == 2:  # key off: without another voice of the key, released 2.0 s after it starts (the fork's K42)
            g["trigger"], g["rt_dead"], g["oscairn_keyoff"] = "release", 1, 1
        elif selection:
            g["oscairn_element"] = i
            if xa:
                g["oscairn_xa"] = xa
            if group_no:
                g["oscairn_element_group"] = group_no + 1
            for opcode, value, default in (("lokey", lo, 0), ("hikey", hi, 127), ("lovel", lov, 1), ("hivel", hiv, 127)):
                if value != default:
                    g[f"oscairn_element_{opcode}"] = value
            if mono:
                g["oscairn_mono"] = 1
        if e1["Key On Delay Tempo Sync Switch"]:
            g["oscairn_delay_note"] = osc["Key On Delay Note Length"]
            osc.skip("Key On Delay Time Length")
        else:
            osc.skip("Key On Delay Note Length")
            if osc["Key On Delay Time Length"]:
                g["oscairn_delay"] = osc.peek("Key On Delay Time Length")
        level, held = rest_level(amp["Element Level"], e1.values, boxes)
        for k, ratio, known in held:
            add(section, APPROXIMATED, e1.label, f"Controller Set {k + 1} Switch",
                "an element level box, held at its source's position (Oscairn Sampler has no parameter a control "
                "could move) by Part Volume's scale (not measured)" + ("" if known else
                                                                      "; the source's resting position is not known: taken as 0"), ratio)
        if level == 0:
            for b in (e1, osc, amp, pitch, filt):
                for k in b.values:
                    b.skip(k)
            continue  # silent
        if level != 127:
            g["group_volume"] = grid_db(level)  # adds to a key bank's own volume
        g.update(_profile({"e1": e1, "amp": amp, "pitch": pitch, "filter": filt}, section,
                          [b or (None, None, 0) for b in boxes], offsets))
        if "oscairn_amp_level" in g:
            g["oscairn_amp_level"] = level  # level scaling scales the level the boxes leave
        osc.drop("Velocity Cross Fade", "crossfade width not measured")
        for b in (e1, osc, amp, pitch, filt):
            b.finish(ELEMENT_TODO)
        rs = []
        # a low limit above the high one plays what lies outside them (both ends)
        keys = [(lo, hi)] if lo <= hi else [(0, hi), (lo, 127)]
        vels = [(lov, hiv)] if lov <= hiv else [(1, hiv), (lov, 127)]
        edges = (min((int(r.get("lokey", r.get("key", 0))) for r in regions or []), default=0),
                 max((int(r.get("hikey", r.get("key", 127))) for r in regions or []), default=127))
        for r in regions or []:
            for (klo, khi) in keys:
                for (vlo, vhi) in vels:
                    clip = _clip(r, klo, khi, vlo, vhi, g["transpose"], edges)
                    if clip:
                        rs.append(_region(r, *clip, {**_tune(r, fine), **_transpose(r, g["transpose"])}))
        groups.append((g, rs))
    return groups


def switches_used(groups):
    """The Assign Switches (1, 2) the groups' A.SW elements follow: A.SW Off both, A.SW1 On and
    A.SW2 On their own."""
    xa = {g.get("oscairn_xa") for g, _ in groups}
    return [n for n in (1, 2) if 5 in xa or n + 5 in xa]


def convert_drum(keys, section, waves):
    """73 drum keys (C0..C6, notes 24-96) -> SFZ groups."""
    groups = []
    for k, data in enumerate(keys):
        note = 24 + k
        b = Block(section, "drum.key", data, f"drum.key[{note}]")
        if not b.peek("Drum Key Switch"):
            for key in b.values:
                b.skip(key)
            continue
        b.skip("Drum Key Switch")
        select, number = b["Wave Select"], b["Wave Number"]
        regions, why = waves.regions(select, number)
        if regions is None:
            add(section, TODO, b.label, "Wave Number", why, f"{select}:{number}")
        g = {"transpose": b["Coarse Tune"] - 64}
        fine = b["Fine Tune"] - 64
        if fine:
            add(section, APPROXIMATED, b.label, "Fine Tune", "taken as cents; the step is not measured", fine)
        if b["Pan"] != 64:
            g["oscairn_pan"] = b.peek("Pan")
        alt = b["Alternate Group"]
        if alt:
            g["group"], g["off_by"] = alt, alt  # one key of a group cuts the others off
        ignore_off = not b["Receive Note Off"]
        level = b["Drum Key Level"]
        if level == 0:
            for key in b.values:
                b.skip(key)
            continue
        if level != 127:
            g["group_volume"] = grid_db(level)  # adds to a key bank's own volume
        # the element velocity law, measured on elements (the fork's plan: drum keys "as for elements")
        g["amp_veltrack"], g["oscairn_amp_velsens"] = 0, b["Level Velocity Sensitivity"] - 64
        for key in ("Drum Key Reverb Send Level", "Drum Key Variation Send Level"):
            b.skip(key)  # in the Part's send (effects.key_share)
        b.drop("Key Assign Mode", "per-key single/multi assign is not converted yet")
        b.finish(ELEMENT_TODO)
        rs = []
        # The key plays its waveform untransposed, from the keybank that holds C3 (or the first
        # keybank's root): all its velocity layers, at the drum key's own note.
        def covering(key):
            return [r for r in regions or [] if int(r.get("lokey", 0)) <= key <= int(r.get("hikey", 127))]
        chosen = covering(60) or (covering(int(regions[0].get("pitch_keycenter", 60))) if regions else [])
        for r in chosen:
            vlo, vhi = int(r.get("lovel", 1)), int(r.get("hivel", 127))
            rr = _region(r, note, note, vlo, vhi, {**_tune(r, fine), **_transpose(r, g["transpose"])})
            rr["pitch_keycenter"] = note
            if ignore_off and rr.get("loop_mode", "no_loop") == "no_loop":
                rr["loop_mode"] = "one_shot"  # on the region: its own loop_mode replaces the group's
            elif ignore_off:
                add(section, APPROXIMATED, b.label, "Receive Note Off", "a looped sample: a note-off still releases it", 0)
            rs.append(rr)
        if regions and len({(r.get("lokey"), r.get("hikey")) for r in regions}) > 1:
            add(section, APPROXIMATED, b.label, "Wave Number", "a multi-keybank waveform: the keybank holding C3 plays", number)
        groups.append((g, rs))
    return groups


def sfz_text(title, groups, header=None, root=None):
    """The patch; with `root`, sample paths relative to it."""
    # The Part Volume is the Oscairn part's level, so sfizz's volume (CC 7, default 100: -4.15 dB) is at 127.
    out = [f"// {title}", "// Written by performance-converter for Oscairn Sampler.", "<control> oscairn_profile=1 set_cc7=127"]
    if header:
        out += ["<global>"] + [f"{k}={v}" for k, v in header.items()]
    for g, regions in groups:
        if not regions:
            continue
        out.append("<group> " + " ".join(f"{k}={v}" for k, v in g.items()))
        for r in regions:
            sample = os.path.relpath(r["sample"], root) if root else r["sample"]
            rest = " ".join(f"{k}={v}" for k, v in r.items() if k != "sample")
            out.append(f"<region> {rest} sample={sample}")
    return "\n".join(out) + "\n"


def state(title, groups, pack=False, context=None):
    """The plugin's state ("oscairn-sampler-4"), or with a `context` name its sound-contexts
    snapshot ("oscairn-sampler-contexts-3": that one sound in slot 0, every channel on it), and the
    assets it uses, [(reference, archive path,
    sample file)]. Without `pack`: the folder samples resolve from (the deepest one holding them
    all) and the patch with sample paths relative to it. With `pack`: each sample is an asset of
    the user library (`<hash>/<name>`, RFC 0009), or of the asset library `pack` names when it is a
    string, the state's base is that library's root and the patch names the samples by those
    paths, which sfizz resolves through Oscairn's assets."""
    samples = [r["sample"] for _, rs in groups for r in rs]
    used, library, root = [], "", ""
    if pack and samples:
        refs, library = {}, pack if isinstance(pack, str) else "user"
        for x in dict.fromkeys(samples):
            ref, at = oscairn.file_asset(x, library)
            refs[x] = ref["path"]
            used.append((ref, at, x))
        groups = [(g, [{**r, "sample": refs[r["sample"]]} for r in rs]) for g, rs in groups]
    elif samples:
        root = os.path.commonpath([os.path.dirname(x) for x in samples])
    # sfizz refuses a patch without regions, which would fail the whole Performance; an empty
    # patch loads and plays nothing
    text = sfz_text(title, groups, root=root or None) if samples else ""
    # directory, base library, base path (its root), patch, output bus (Main)
    patch = (root, library, "", text, "0")
    if context is None:
        head, fields = "oscairn-sampler-4", patch
    else:  # slots: used flag, name (under 64 bytes), the patch and its bus; seven free slots; each channel's slot
        name = context.encode()[:63].decode(errors="ignore")
        head, fields = "oscairn-sampler-contexts-3", ("1", name, *patch, *(["", "", "", "", "", "", "0"] * 7), "0" * 16)
    out = head.encode() + b"\n"
    for field in fields:
        b = field.encode()
        out += f"{len(b)}\n".encode() + b + b"\n"
    return out, used
