"""Scene 1-8 -> Oscairn scenes (the Performance format's `scenes`, RFC 0011's model).

A scene stores what its memorize switches name. Each becomes an Oscairn scene whose scope holds
the kinds converted:

* Mixing: each Part's level, pan and mute (scope `mix` and `mutes`), its level from the scene's
  Part Volume, Dry Level and Pan by the same laws as the Part's own (perfconv/sources/yamaha/levels.py), with the
  Part's controller boxes at rest; its sends into built buses; the Reverb and Variation Return as their buses' levels; and a
  Part's cutoff, resonance and filter envelope depth offsets (Oscairn Sampler, FM and VA), which the reference recalls with the mix.
* AEG: such a Part's attack, decay, sustain and release offsets.
* Arpeggio: the arpeggiator's Slot (the scene's Arpeggio Select) and Switch (the Part's switch), as
  parameters, and the scene's Arpeggio Master Switch as the value of the Performance's arpeggio switch control.
* Arp/MS FX: the arpeggiator's Swing, Unit Multiply, Gate Rate and Velocity Rate, the Part's and
  the Performance's scene values summed as the Part's own are.
* Motion Sequence: the value of the Performance's switch for every lane, and the scene's sequence as the lanes' parameters (perfconv/sources/yamaha/motion.py).
  The Arp/MS FX memory moves the lanes' amplitude, smoothing and unit multiply too.
* Super Knob: the Super Knob control's value.
* Super Knob links: the links that are off, on the Super Knob's targets (controls.common); here only the scope `mappings`.
* Keyboard Control: each Part's switch as its input note wire on or off (scope `enabled`, the
  wires off in `offWires`); a Part with it off takes no new notes from the keyboard.

* Note Range: each Part's input zones (scope `zones`) from the scene's Zone and Part note limits
  and shifts, built as the Part's own are (performance._part_zones).

The offsets of a scene are the Part's and the Performance's added, in place of the ones outside it, whatever the Scene Mixing / AEG
Value Mode (measured on a sample Part: both modes recall the same). A scene that does not memorize them leaves them as they are.
The offsets of a Part whose engine has no parameters for them are reported. A
Performance with no memorize switch on gets no scenes: selecting one changes nothing.
"""
from . import arp, levels, pfm
from ... import effects, oscairn, pcm
from ...report import APPROXIMATED, DROPPED, Block, add

KINDS = {"mix": "Scene Mixing Memorize Switch", "arp": "Scene Arpeggio Memorize Switch",
         "fx": "Scene Arp/MS FX Memorize Switch", "sk": "Scene Super Knob Memorize Switch",
         "aeg": "Scene AEG Memorize Switch", "links": "Scene Super Knob Link Memorize Switch",
         "ms": "Scene Motion Seq Memorize Switch", "kc": "Scene Keyboard Control Switch Memorize Switch", "nr": "Scene Note Range Memorize Switch"}
COMMON_OFFSET = {"Filter Resonance/ Width": "Filter Resonance/Width"}  # the common block's name where it differs from the Part's
PART_KEYS = {"mix": ("Part Mute", "Volume", "Pan", "Reverb Send", "Variation Send", "Dry Level", *pcm.SCENE_OFFSETS["mix"]),
             "aeg": tuple(pcm.SCENE_OFFSETS["aeg"]),
             "fx": ("Swing", "Arp Unit Multiply", "Arp Gate Time Rate", "Arp Velocity Rate"),
             "kc": ("Keyboard Control Switch",),
             "nr": ("Note Limit Low", "Note Limit High", "Note Shift", "Zone Note Limit Low", "Zone Note Limit High", "Zone Note Shift")}
COMMON_KEYS = {"arp": ("Scene Arpeggio Select",), "sk": ("Scene Super Knob Value",),
               **{kind: tuple(COMMON_OFFSET.get(k, k) for k in keys) for kind, keys in pcm.SCENE_OFFSETS.items()},
               "fx": ("Swing", "Unit Multiply", "Arpeggio Gate Time Rate Offset", "Arpeggio Velocity Rate Offset")}


def convert(sec, c, master, parts, buses, on_bus, super_knob, arp_control=None, docs=None, lanes=(), motion_control=None):
    """`parts`: per Part {"id", "sec", "scenes" (its 8 raw scene blocks), "offset" (its controller boxes' Part Volume offset at rest), "arp" (the arpeggiator's node key
    or None), "arp_switch", "inputs" (its note wires from the input), "own" (its offsets outside scenes: Part offset key -> value), "scene_offsets"
    (its (node key, offset_map, sound dict) when the engine exposes scene offset parameters, else None), "shares" ({bus kind: what multiplies its send})}. `buses`: {"reverb"/"variation": bus part ID}
    for built buses. `on_bus`: {the same: the bus' own gain in its level (effects.bus_gain)}.
    `super_knob`: the Super Knob control's ID or None. `arp_control`: the ID of the Performance's arpeggio switch control or None. `master`: the Performance's (level, pan).
    `docs`: the Performance's parts by ID, for the buses' own pan, mute and sends. `lanes`: the motion sequence
    lanes (motion.Playing) and `motion_control`: the ID of the switch for all of them. Returns the scenes."""
    s1 = [Block(sec, "common.scene1", s["s1"], f"common.scene[{i + 1}]") for i, s in enumerate(c["scenes"])]
    s2 = [Block(sec, "common.scene2", s["s2"], f"common.scene[{i + 1}]") for i, s in enumerate(c["scenes"])]
    pblocks = [[Block(p["sec"], "part.scene", b, f"part.scene[{i + 1}]") for i, b in enumerate(p["scenes"])] for p in parts]
    any_on = any(b.peek(k) for b in s1 for k in b.values if "Memorize" in k)
    c2 = pfm.decode(c["c2"], "common.c2")
    offset = lambda i, p, pb, k: pb[i].peek(k) + s2[i].peek(COMMON_OFFSET.get(k, k)) - 128  # noqa: E731
    memorized = {kind: [i for i in range(8) if s1[i].peek(KINDS[kind])] for kind in pcm.SCENE_OFFSETS}
    # (Part, key) a scene moves from the Part's own value; the rest is left out of every scene
    moved = {(p["id"], k) for kind, keys in pcm.SCENE_OFFSETS.items() for k in keys for p, pb in zip(parts, pblocks)
             if any(offset(i, p, pb, k) != p["own"][k] for i in memorized[kind])}
    playing = {i: (s2[i].values, bool(a["Scene Motion Seq Memorize Switch"]), bool(a["Scene Arp/MS FX Memorize Switch"]),
                   bool(a["Scene Motion Seq Master Switch"]))
               for i, a in enumerate(s1) if a["Scene Motion Seq Memorize Switch"] or a["Scene Arp/MS FX Memorize Switch"]}
    sequences = [(x, x.scene_values(playing)) for x in lanes]
    out = []
    for i in range(8):
        a, b = s1[i], s2[i]
        on = {kind: bool(a[key]) and any_on for kind, key in KINDS.items()}
        scene = {"id": i + 1, "name": f"Scene {i + 1}", "scope": [], "off": [], "offWires": [], "parts": [], "wires": [],
                 "values": [], "controls": [], "glide": 0, "curve": "linear", "launch": "now",
                 "master": {"level": master[0], "pan": master[1]}}
        if on["mix"]:
            scene["scope"] += ["mix", "mutes"]
            for p, pb in zip(parts, pblocks):
                v = pb[i]
                level = levels.part_level(min(127, max(0, v["Volume"] + p["offset"])), v["Dry Level"], v["Pan"], c2["Performance Volume"])[0]
                pan = levels.part_level(127, 127, v["Pan"])[1]
                dry_pan = levels.part_level(127, v["Dry Level"], v["Pan"])[0]
                sends = []
                for kind, key in (("reverb", "Reverb Send"), ("variation", "Variation Send")):
                    if kind in buses and dry_pan:
                        if gain := effects.send_gain(v[key]) * p["shares"][kind]:
                            sends.append({"bus": buses[kind], "level": gain / dry_pan})
                    elif kind in buses:
                        v.drop(key, "at Dry Level 0 Oscairn's send after the fader is silent")
                    elif v.changed(key) and kind not in buses:
                        v.skip(key)  # the bus is not built: nothing to send to
                scene["parts"].append({"part": p["id"], "level": level, "pan": pan, "mute": bool(v["Part Mute"]),
                                       "solo": False, "sends": sends, "lanes": []})
            scene["master"]["pan"] = levels.master(127, b["Pan"])[1]
            if b.peek("Pan") != 64:
                add(sec, APPROXIMATED, b.label, "Pan", "the Performance pan is not measured: taken as a balance", b.peek("Pan"))
            for kind, name in (("reverb", "Reverb"), ("variation", "Variation")):
                level = effects.return_gain(b[f"{name} Return"]) * levels.pan(c2[f"{name} Pan"])[0]
                if kind in buses:
                    level *= on_bus[kind]
                    bus = docs[buses[kind]]
                    if bus["sends"] and not level:
                        add(sec, DROPPED, b.label, f"{name} Return", "at 0 Oscairn's send of the Variation to the Reverb is silent too", 0)
                    # the Variation's send to the Reverb does not follow its return: the fader's change is taken out of it
                    scene["parts"].append({"part": bus["id"], "level": level, "pan": bus["pan"], "mute": bus["mute"], "solo": False, "lanes": [],
                                           "sends": [{**s, "level": s["level"] * bus["level"] / level} for s in bus["sends"]] if level else []})
        for kind, keys in pcm.SCENE_OFFSETS.items():
            if not on[kind]:
                continue
            for p, pb in zip(parts, pblocks):
                for k in keys:
                    pb[i][k], b[COMMON_OFFSET.get(k, k)]
                    if (p["id"], k) not in moved:
                        continue
                    value = offset(i, p, pb, k)
                    target = p.get("scene_offsets") or (
                        (p["sampler"][0], pcm.SCENE_OFFSETS, p["sampler"][1]) if p.get("sampler") else None
                    )
                    if not target:
                        if value != p["own"][k]:
                            add(p["sec"], DROPPED, pb[i].label, k, "a scene's AEG and filter offsets are converted for Parts on Oscairn Sampler, Oscairn FM and Oscairn VA (0.18.2+) only", value)
                        continue
                    node, offset_map, sound = target
                    param, own, steps, lo, hi = offset_map[kind][k]
                    x = steps * (value - (sound[own] if own else 0))
                    if not lo <= x <= hi:
                        add(p["sec"], APPROXIMATED, pb[i].label, k, f"the engine's parameter takes {lo}..{hi}; limited", x)
                    if "parameters" not in scene["scope"]:
                        scene["scope"].append("parameters")
                    scene["values"].append({"node": node, "param": param, "value": max(lo, min(hi, x))})
        if on["links"] and super_knob:
            scene["scope"].append("mappings")
        if on["arp"]:
            if "parameters" not in scene["scope"]:
                scene["scope"].append("parameters")
            for p in parts:
                if p["arp"]:
                    scene["values"] += [{"node": p["arp"], "param": arp.PARAMS["Slot"], "value": max(0, min(7, b["Scene Arpeggio Select"]))},
                                        {"node": p["arp"], "param": arp.PARAMS["Switch"], "value": int(bool(p["arp_switch"]))}]
            if arp_control:
                scene["controls"].append({"control": arp_control, "value": float(a["Scene Arpeggio Master Switch"])})
        if on["fx"]:
            if "parameters" not in scene["scope"]:
                scene["scope"].append("parameters")
            for p, pb in zip(parts, pblocks):
                if not p["arp"]:
                    continue
                v = pb[i]
                unit = v["Arp Unit Multiply"]
                # Measured on the reference (oscairn/arpeggiator#4, PR #16): Gate Rate and Velocity Rate sums are
                # limited to 0..200; clamping them is exact.
                vals = {"Swing": (v["Swing"] - 128 + b["Swing"] - 128, -240, 240, True),
                        "Unit Multiply": (b["Unit Multiply"] if unit == 10 else unit, 0, 10, True),
                        "Gate Rate": (v["Arp Gate Time Rate"] + b["Arpeggio Gate Time Rate Offset"] - 128, 0, 200, False),
                        "Velocity Rate": (v["Arp Velocity Rate"] + b["Arpeggio Velocity Rate Offset"] - 128, 0, 200, False)}
                for name, (x, lo, hi, report) in vals.items():
                    if report and not lo <= x <= hi:
                        add(p["sec"], APPROXIMATED, v.label, name, f"sums to {x}, beyond {lo}..{hi}; limited", x)
                    scene["values"].append({"node": p["arp"], "param": arp.PARAMS[name], "value": max(lo, min(hi, x))})
        if i in playing and lanes:
            if "parameters" not in scene["scope"]:
                scene["scope"].append("parameters")
            if on["ms"]:
                scene["controls"].append({"control": motion_control, "value": float(a["Scene Motion Seq Master Switch"])})
            for x, values in sequences:
                scene["values"] += [{"node": x.key, "param": k, "value": v} for k, v in values[i][0].items()]
                for param, why, value in values[i][1]:
                    add(x.section, APPROXIMATED, x.lane.block, param, f"in scene {i + 1}: {why}", value)
        if on["kc"]:
            scene["scope"].append("enabled")
            for p, pb in zip(parts, pblocks):
                if not pb[i]["Keyboard Control Switch"]:
                    scene["offWires"] += [oscairn.wire_ref(w) for w in p["inputs"]]
        if on["nr"]:
            scene["scope"].append("zones")
            for p, pb in zip(parts, pblocks):
                entry = next(e for e in scene["parts"] if e["part"] == p["id"]) if on["mix"] else None
                if entry is None:
                    entry = {"part": p["id"], "level": 1.0, "pan": 0.0, "mute": False, "solo": False, "sends": [], "lanes": []}
                    scene["parts"].append(entry)
                entry["zones"] = p["zones"](pb[i])
        if on["sk"] and not super_knob:
            b.drop("Scene Super Knob Value", "the Super Knob drives nothing converted")
        elif on["sk"]:
            if "parameters" not in scene["scope"]:
                scene["scope"].append("parameters")
            scene["controls"].append({"control": super_knob, "value": b["Scene Super Knob Value"] / 1023})
        # values of kinds this scene does not memorize, or not converted (reported above), do nothing
        # the arpeggio kinds act on arpeggiators only: with none in the Performance (or the Part), they do nothing either
        moot = {"arp": not any(p["arp"] for p in parts), "fx": not any(p["arp"] for p in parts)}
        for blk, keys, owner in [(b, COMMON_KEYS, None)] + [(pb[i], PART_KEYS, p) for pb, p in zip(pblocks, parts)]:
            for kind, names in keys.items():
                if not on.get(kind) or (kind in moot and (moot[kind] if owner is None else not owner["arp"])):
                    for k in names:
                        blk.skip(k)
            for k in list(blk.values):
                if k not in blk.seen and not any(k in names for kind, names in keys.items() if on.get(kind)):
                    blk.skip(k)
            blk.finish("not converted yet")
        for k in a.values:  # master and link switches act only through the memorize switches read above
            if "Memorize" not in k:
                a.skip(k)
        a.finish("not converted yet")
        out.append(scene)
    return out if any_on else []
