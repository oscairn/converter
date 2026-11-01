"""AWM2 and Drum Parts -> SFZ for sfizz.

Oscairn's sample engine for these Parts will be a fork of sfizz (oscairn/sfizz); until its
Oscairn extensions are specified, the converter writes plain multi-region SFZ with opcodes
sfizz plays: one <group> per element (or drum key) and its waveform's regions clipped to the
element's key and velocity range. Element levels, envelopes, filters, LFOs, EQ and pitch EGs
are reported, not guessed: their scales are not measured yet (see RFC 0013).
"""
from .report import APPROXIMATED, Block, DROPPED, TODO, add

COPY = ("pitch_keycenter", "volume", "tune", "pan", "loop_mode", "loop_start", "loop_end", "offset", "end",
        "amplitude", "ampeg_release")


def _region(r, lokey, hikey, lovel, hivel, extra):
    ops = {"sample": r["sample"], "lokey": lokey, "hikey": hikey, "lovel": lovel, "hivel": hivel}
    for k in COPY:
        if k in r:
            ops[k] = r[k]
    ops.update(extra)
    return ops


def _clip(r, lo, hi, lov, hiv):
    rlo = int(r.get("lokey", r.get("key", 0)))
    rhi = int(r.get("hikey", r.get("key", 127)))
    vlo, vhi = int(r.get("lovel", 1)), int(r.get("hivel", 127))
    a, b, c, d = max(lo, rlo), min(hi, rhi), max(lov, vlo), min(hiv, vhi)
    return (a, b, c, d) if a <= b and c <= d else None


ELEMENT_TODO = "the element's level, envelope, filter and modulation scales are not measured yet (RFC 0013)"


def convert_elements(elements, section, waves):
    """AWM2 elements -> list of SFZ groups [(group opcodes, [region opcodes])]."""
    groups = []
    xa_groups = {}
    for i, e in enumerate(elements, 1):
        e1 = Block(section, "el.e1", e["e1"], f"el[{i}].e1")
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
            g["tune"] = fine
            add(section, APPROXIMATED, pitch.label, "Fine Tune", "taken as cents; the step is not measured", fine)
        pan = osc["Element Pan"] - 64
        if pan:
            g["pan"] = round(pan / 63 * 100, 2)
            add(section, APPROXIMATED, osc.label, "Element Pan", "linear position; the pan law is not measured", pan)
        xa, group_no = osc["XA Control"], osc["Element Group Number"]
        if xa == 1:
            g["trigger"] = "legato"
        elif xa == 2:
            g["trigger"] = "release"
        elif xa in (3, 4):
            xa_groups.setdefault((xa, group_no), []).append(g)
        elif xa >= 5:
            add(section, DROPPED, osc.label, "XA Control", "assignable-switch layers need controller mapping", xa)
        level = amp.peek("Element Level")
        if level != 127:
            add(section, TODO, amp.label, "Element Level", "the level curve is not measured yet", level)
        amp.skip("Element Level")
        osc.drop("Velocity Cross Fade", "crossfade width not measured")
        for b in (e1, osc, amp, pitch, filt):
            b.finish(ELEMENT_TODO)
        rs = []
        for r in regions or []:
            clip = _clip(r, lo, hi, lov, hiv)
            if clip:
                rs.append(_region(r, *clip, {}))
        groups.append((g, rs))
    # XA Cycle: round robin in element order; Random: equal random ranges.
    for (xa, _), members in xa_groups.items():
        n = len(members)
        for k, g in enumerate(members):
            if xa == 3:
                g["seq_length"], g["seq_position"] = n, k + 1
            else:
                g["lorand"], g["hirand"] = round(k / n, 4), round((k + 1) / n, 4)
    return groups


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
            g["tune"] = fine
            add(section, APPROXIMATED, b.label, "Fine Tune", "taken as cents; the step is not measured", fine)
        pan = b["Pan"] - 64
        if pan:
            g["pan"] = round(pan / 63 * 100, 2)
            add(section, APPROXIMATED, b.label, "Pan", "linear position; the pan law is not measured", pan)
        alt = b["Alternate Group"]
        if alt:
            g["group"], g["off_by"] = alt, alt  # one key of a group cuts the others off
        if not b["Receive Note Off"]:
            g["loop_mode"] = "one_shot"
        level = b.peek("Drum Key Level")
        if level != 127:
            add(section, TODO, b.label, "Drum Key Level", "the level curve is not measured yet", level)
        b.skip("Drum Key Level")
        b.drop("Drum Key Reverb Send Level", "per-key sends are not converted yet")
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
            rr = _region(r, note, note, vlo, vhi, {})
            rr["pitch_keycenter"] = note
            if "tune" in r:
                rr["tune"] = r["tune"]
            rs.append(rr)
        if regions and len({(r.get("lokey"), r.get("hikey")) for r in regions}) > 1:
            add(section, APPROXIMATED, b.label, "Wave Number", "a multi-keybank waveform: the keybank holding C3 plays", number)
        groups.append((g, rs))
    return groups


def sfz_text(title, groups, header=None):
    out = [f"// {title}", "// Written by performance-converter for sfizz."]
    if header:
        out += ["<global>"] + [f"{k}={v}" for k, v in header.items()]
    for g, regions in groups:
        if not regions:
            continue
        out.append("<group> " + " ".join(f"{k}={v}" for k, v in g.items()))
        for r in regions:
            sample = r["sample"]
            rest = " ".join(f"{k}={v}" for k, v in r.items() if k != "sample")
            out.append(f"<region> {rest} sample={sample}")
    return "\n".join(out) + "\n"
