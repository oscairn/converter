"""One performance -> Oscairn Performance, a Sound per converted Part, and its report."""
import functools
import os
import re
import sys

from . import arp, awm2, controls, effects, fm2, fmx, levels, lfo, motion, organ, oscairn, pcm, pfm, scenes, va
from .report import APPROXIMATED, Block, DROPPED, TODO, Report, add

def ranges(lo, hi):
    """A limit pair as ranges: a low limit above the high one means everything outside them."""
    return [(lo, hi)] if lo <= hi else [(0, hi), (lo, 127)]


class Plugins:
    """Where the engines are installed on this machine (pathHint) and their versions: {plugin ID:
    version} as the builds declare them (cli reads them, perfconv/clapinfo.py). `packed`: the
    archive carries the builds, so a hint names only the bundle, never a folder on this machine.
    `contexts`: {plugin ID: whether its build hosts its own sound contexts}, as the builds declare it.
    `outputs`: {plugin ID: its audio outputs}, as the builds declare them.
    `params`: {plugin ID: set of parameter IDs}, as the builds declare them."""

    def __init__(self, paths=None, versions=None, packed=False, contexts=None, outputs=None, params=None):
        self.paths, self.versions, self.packed, self.contexts = paths or {}, versions or {}, packed, contexts or {}
        self.outputs = outputs or {}
        self.params = {k: set(v) for k, v in (params or {}).items()}

    def version(self, plugin_id):
        return self.versions.get(plugin_id, RELEASED.get(plugin_id, DEFAULT_VERSION))

    def available(self, plugin_id):
        """Whether a node may use the plugin: local builds are named whether installed here or not."""
        return True

    def package_version(self, plugin_id):
        """The bundle/package version holding `plugin_id`, if known (e.g. '0.4.2' for org.oscairn.effects)."""
        return self.versions.get(effects.PACKAGE_ID) if plugin_id in effects.PACKAGE_PLUGINS else None

    def pooled(self, plugin_id):
        """Whether Oscairn wraps this instrument in a pool: unless its build hosts its own sound
        contexts (for a build not read here, oscairn.NATIVE_CONTEXTS says)."""
        return not self.contexts.get(plugin_id, plugin_id in oscairn.NATIVE_CONTEXTS)

    def hint(self, plugin_id):
        """The installed build, or where a CLAP would usually be installed (Oscairn then tries
        its plugin store, and opens a stand-in if the plugin is nowhere)."""
        if self.packed:  # Oscairn requires a hint; with no folder it falls through to its plugin store
            return PLUGIN_FILES[plugin_id]
        if plugin_id in self.paths:
            return self.paths[plugin_id]
        folder = os.path.expanduser("~/Library/Audio/Plug-Ins/CLAP") if sys.platform == "darwin" else os.path.expanduser("~/.clap")
        return os.path.join(folder, PLUGIN_FILES[plugin_id])

    def lock(self, nodes):
        """A document's lock entries for these nodes: none for local builds."""
        return []

    def repositories(self, used):
        """A library manifest's `pluginRepositories`: none for local builds."""
        return []

    def packages(self):
        """The repository packages a converted library needs: none for local builds."""
        return []

    def dependencies(self, used, used_items=()):
        """A library manifest's `dependencies.packages`: no plugin packages for local builds,
        but any model-pack packages their items reference."""
        return oscairn.model_packages(used_items)


DEFAULT_VERSION = "0.1.0"  # for an engine whose build is not here, or not loadable on this machine
RELEASED = {va.PLUGIN_ID: "0.18.2", pcm.PLUGIN_ID: "0.13.4",
            fm2.PLUGIN_ID: "0.6.16", arp.PLUGIN_ID: "0.3.2", organ.PLUGIN_ID: "0.2.6",  # engines whose current release is past DEFAULT_VERSION
            # the effect plugins as org.oscairn.effects 0.7.4 holds them
            effects.REVERB: "0.11.1", effects.EQ: "0.5.1", effects.DELAY: "0.6.1", effects.DYNAMICS: "0.7.1",
            effects.TREMOLO_ROTARY: "0.6.1", effects.CHORUS: "0.6.1", effects.AMP_CHAIN_PLUGIN: "0.6.1",
            effects.ROTARY: "0.5.1"}
# The plugin versions whose formats the converter writes, by series (0.x: a new minor version may
# change them): --published takes the newest published release in its plugin's series.
SUPPORTED = {arp.PLUGIN_ID: "0.3", va.PLUGIN_ID: "0.18.2",
             pcm.PLUGIN_ID: "0.13", fm2.PLUGIN_ID: "0.6", organ.PLUGIN_ID: "0.2",
             effects.EQ: "0.5", effects.DELAY: "0.6", effects.DYNAMICS: effects.DYNAMICS_SERIES, effects.REVERB: "0.11",
             effects.TREMOLO_ROTARY: "0.6", effects.CHORUS: effects.CHORUS_SERIES,
             effects.AMP_CHAIN_PLUGIN: effects.AMP_CHAIN_SERIES, effects.ROTARY: effects.ROTARY_SERIES}
PLUGIN_FILES = {arp.PLUGIN_ID: arp.PLUGIN_FILE, va.PLUGIN_ID: va.PLUGIN_FILE, pcm.PLUGIN_ID: pcm.PLUGIN_FILE, fm2.PLUGIN_ID: fm2.PLUGIN_FILE,
                organ.PLUGIN_ID: organ.PLUGIN_FILE, effects.EQ: effects.PLUGIN_FILE,
                effects.DELAY: effects.PLUGIN_FILE, effects.DYNAMICS: effects.PLUGIN_FILE, effects.REVERB: effects.PLUGIN_FILE,
                effects.TREMOLO_ROTARY: effects.PLUGIN_FILE, effects.CHORUS: effects.PLUGIN_FILE,
                effects.AMP_CHAIN_PLUGIN: effects.PLUGIN_FILE, effects.ROTARY: effects.PLUGIN_FILE}
ENGINE_NAMES = {va.PLUGIN_ID: "Oscairn VA", pcm.PLUGIN_ID: "Oscairn Sampler", fm2.PLUGIN_ID: "Oscairn FM", organ.PLUGIN_ID: "Oscairn Organ"}
# a Part's receive switches -> the classes of the host's `input.receive` they leave out when off (the host filters them
# per part from every device, an external keyboard's too); aftertouch is the host's for channel and key pressure together
RECEIVE = {"Receive Pitch Bend": ("pitchBend",), "Receive Modulation Wheel": ("modulation",), "Receive Breath Controller": ("breath",),
           "Receive Volume / Expression": ("expression",), "Receive Portamento Switch": ("portamento",),
           "Receive Sustain / Sostenuto": ("sustain", "sostenuto")}
# a source engine's name as a Part name's suffix (the source's init Parts carry one): never written into a name
SOURCE_ENGINE_SUFFIX = re.compile(r"\s*\((?:%s)\)\s*$" % "|".join(re.escape(pfm.ENGINES[e]) for e in (0, 2, 3)))


def report_key_assign(sec, p1, key_assign):
    if key_assign == "single" and p1.peek("Key Assign Mode") == 1:
        add(sec, APPROXIMATED, "part.p1", "Key Assign Mode", "the source says Multi; written as Single so a re-struck key "
            "ends the earlier note (--key-assign source keeps the source's value)", 1)


def convert(data, source, waves, plugins, arps=None, with_effects=True, arp_only_when_on=False, va_coverage=None, pcm_coverage=None,
            pcm_packs=None, fm2_coverage=None, key_assign="source", drawbar_organ=False):
    """Returns (report, performance (doc, node states) or None, [sound (doc, node states)],
    {archive path: bytes, or the file to copy} of the assets its nodes use). `arp_only_when_on`: a part whose
    arpeggio cannot sound as stored (arp.can_sound) gets no arpeggiator node. `arps`: an
    arp.Library, or None to leave arpeggios out (reported). `with_effects` False leaves effects
    out (reported), for comparisons. Every AN-X Part becomes Oscairn VA, best effort: what the engine does not cover is
    neutralised and listed in the Part's `va_blocked`. Every sample Part becomes org.oscairn.sampler, best effort: what it does
    not cover is left out and reported in the Part's `pcm_blocked`; a Part it cannot play is muted, the reason in
    `pcm_unplayable`. Every eight-operator FM Part becomes Oscairn FM: what the engine does not play is listed in the Part's
    report and in its `fm2_blocked`. The engines' coverage, needed for the Parts they play: `va_coverage` (va.Coverage, or any
    callable from a patch text to the engine's report), `pcm_coverage` (pcm.Coverage or a callable alike) with `pcm_packs`, the
    pcm.Packs that make the sample engine's samples, and `fm2_coverage` (fm2.Coverage, or any callable from a sound text).
    `key_assign`: "source" (the CLI's default) carries the source's value; "single" writes every sample, Oscairn VA and
    Oscairn FM Part's Key Assign as Single and reports a source Multi as approximated. `drawbar_organ`: an AWM2 Part built
    from the drawbar waveforms (organ.recognise) becomes Oscairn Organ, org.oscairn.organ; a Part with drawbar waveforms
    it cannot map stays on the sample engine, the reason in the Part's `organ_not_mapped`."""
    perf = pfm.read(data)
    c = perf["common"]
    name = pfm.decode(c["name"], "common.name") or os.path.basename(source)
    rep = Report(source, name)
    origin_path = os.path.abspath(source)  # however the path was typed, one file keeps its IDs
    perf_id = oscairn.stable_id("performance", origin_path)
    common = rep.items_section = {"converted": 0, "items": rep.items}

    c1 = Block(common, "common.c1", c["c1"])
    c2 = Block(common, "common.c2", c["c2"])
    portamento_master = c1["Portamento Switch"]
    tempo = c2["Tempo"]
    master = levels.master(c2["Performance Volume"], c2["Performance Pan"])
    if c2.peek("Performance Pan") != 64:
        add(common, APPROXIMATED, "common.c2", "Performance Pan", "not measured: taken as a balance", c2.peek("Performance Pan"))
    # Performance offsets add to each Part's (unmeasured: taken as a sum).
    offsets = {part: c2.peek(key) - 64 for key, part in {**fmx.COMMON_OFFSETS, **awm2.COMMON_OFFSETS}.items()}
    perf_shift = c2["Performance Note Shift"] - 64  # added to every Part's
    glide = c2["Portamento Time"] - 64  # added to every Part's Portamento Time (measured on a sample Part)
    def others(engines):  # whether a Part that is on has an engine not among these
        return any(q["engine"] not in (*engines, 255) and pfm.decode(q["p1"], "part.p1")["Part Switch"] for q in perf["parts"])
    for key in fmx.COMMON_OFFSETS:
        if key in ("FEG Depth", "Cutoff Frequency"):
            c2.drop(key, "applied to FM-X and analog Parts only") if others((0, 2, 3)) else c2.skip(key)
        else:
            c2.drop(key, "applied to FM-X and AWM2 Parts only") if others((0, 2)) else c2.skip(key)
    for key in awm2.COMMON_OFFSETS:
        c2.drop(key, "applied to AWM2 Parts only") if others((0,)) else c2.skip(key)
    carp = Block(common, "common.arp", c["arp"])
    perf_arp = arp.common_settings(c1, c2, carp) if arps else None
    for n in range(1, 9):
        c1.skip(f"Assignable Knob{n} Link Switch")  # read with the Super Knob (controls.common)
    rotary_ab = False
    mode_models, type_models, exact = False, (), ()
    if with_effects:
        ev = plugins.package_version(effects.ROTARY)
        if ev is not None and effects._version(ev) >= effects.ROTARY_AB_FROM:
            rotary_ab = effects.rotary_ab_enabled(plugins.available(effects.ROTARY), ev)
        mode_models = effects.mode_models_enabled(ev)
        # by their own plugins' packages: published plugins are chosen one by one, so these may be older than the rotary's
        type_models = frozenset.intersection(*(effects.type_models_enabled(plugins.package_version(m[0])) for m in effects.TYPE_MODELS.values()))
        exact = effects.exact_types(plugins.package_version)
    fx = effects.common(common, c, c1, c2, rotary_ab=rotary_ab, mode_models=mode_models, type_models=type_models,
                        exact=exact) if with_effects else None
    on_bus, on_sends = {}, {}  # where each bus' own gain goes: its level, or the sends into it where a control moves that level (it stops at 1)
    if fx:
        boxed = controls.boxed_returns(c)
        for kind in ("reverb", "variation"):
            gain = effects.bus_gain(kind, fx[kind][0], exact) if fx[kind] else 1.0
            on_bus[kind], on_sends[kind] = (1.0, gain) if kind in boxed else (gain, 1.0)
        off = next((kind for kind in ("reverb", "variation") if fx[kind] and not fx[kind][1]), None)
        if not (fx["reverb"] and fx["variation"]):
            c2.skip("Send Variation To Reverb")
        elif off:
            c2.drop("Send Variation To Reverb", f"the {off.capitalize()} type is not built yet")
        elif fx["variation"][2]:
            fx["variation_to_reverb"] = (effects.send_gain(c2["Send Variation To Reverb"]) * effects.VARIATION_TO_REVERB
                                         * on_sends["reverb"] / on_sends["variation"])
        elif effects.send_gain(c2["Send Variation To Reverb"]):
            add(common, DROPPED, "common.c2", "Send Variation To Reverb", "at Variation Return 0 Oscairn's send after the fader is silent",
                c2.peek("Send Variation To Reverb"))
    scene_select = c2["Scene Select"]
    sequencing = bool(c1["Motion Seq Master Switch"])  # the switch for every lane
    msq = pfm.decode(c["msq"], "common.msq")
    selects = [msq["Motion Seq Select"]] + [pfm.decode(s["s2"], "common.scene2")["Scene Motion Seq Select"] for s in c["scenes"]
                                            if pfm.decode(s["s1"], "common.scene1")["Scene Motion Seq Memorize Switch"]]
    lane_fx = functools.partial(motion.fx, [msq[k] for k in motion.COMMON_FX])
    swing, unit = c2["Swing Offset"] - 128, c2["Unit Multiply"]
    ad = Block(common, "common.ad", c["ad"])
    ad_random = motion.common_fx(ad.peek("A/D Part Motion Seq Random"))
    common_lanes = motion.lanes(c["lanes"], "common", "Common Motion Lane", motion.COMMON_SYNCS, tempo,
                                lane_fx(ad_random, swing, unit), selects)
    if not c1["A/D Part Motion Seq Part Switch"]:
        for x in common_lanes.values():
            x.live = False
    followers = {motion.FOLLOWERS[i]: motion.Modulator(f"Envelope Follower {i + 1}", 0.0, i < len(perf["parts"]) and perf["parts"][i]["engine"] != 255
                                                       and bool(pfm.decode(perf["parts"][i]["p1"], "part.p1")["Part Switch"])) for i in range(16)}
    followers[motion.AD_FOLLOWER] = motion.Modulator("A/D Envelope Follower", 0.0, True)
    sk_switches = [c1[f"Super Knob Motion Seq {k}"] for k in ("Switch", "FX Receive", "Trigger Receive", "Loop")]
    c1.skip("Scene Mixing / AEG Value Mode")  # measured: a scene recalls the same values in both modes
    for key in ("Split Points", "Split Point 1", "Split Point 2", "Split Point 3"):
        c2.skip(key)  # measured: the split points change nothing in the sound; the Parts' note limits hold the split
    # Assignable Switch 1-2 Mode (0 Momentary, 1 Latch, the host's default)
    physical = {f"button:{n}": {"latch": False} for n in (1, 2) if c1[f"Assignable Switch {n} Mode"] == 0}
    channel_pressure = c1["Keyboard After Touch Mode"] == 1  # 0 Poly (the host's default), 1 Channel
    for b in (c1, c2):
        b.finish("not converted yet")
    carp.finish(_why("arp"), whole=True)
    for key in ("usb",) if fx else ("reverb", "variation", "rotary", "meq", "mfx", "usb"):
        Block(common, "common." + key, c[key]).finish(_why(key), whole=True)
    for i, b in enumerate(c["ins"]):
        Block(common, f"common.ins.{i}", b).finish("A/D input insertion effects are not converted yet", whole=True)

    nodes, parts, states, sounds, assets, inner_zones, part_sends, scene_parts = [], [], {}, [], {}, {}, {}, []
    perf_controls, perf_assignments, knob_ids = [], [], {}
    playing, followed, follower_keys = [], {}, {}  # the lanes with a node; Part index -> what a follower needs of it, and its follower's node

    def follower(label, name, section, block, prefix, level):
        """Adds the Envelope Follower called `label` with the values `block` holds under `prefix` (`level`: the part's); its node's key."""
        key = follower_keys[label] = f"node-{len(nodes) + 1}"
        nodes.append(motion.follower_node(key, _unique(name, nodes)))
        states[key], db = motion.follower_state(*(block[f"{prefix}Envelope Follower {k}"] for k in ("Gain", "Attack", "Release")), level)
        if abs(db) > 24:
            add(section, APPROXIMATED, block.label, f"{prefix}Envelope Follower Gain", "with the part's level: Oscairn's Gain stops at 24 dB either way",
                round(db, 1) if level else "the part's level is 0")
        return key
    grid = controls.ribbon_grid(pfm.decode(c["ctrl"], "common.ctrl"))
    grid_part = grid[0] if grid else None
    grid_left = "its Part is empty or switched off" if grid and grid_part != controls.GRID_COMMON else None  # until its Part takes it
    for index, p in enumerate(perf["parts"]):
        engine = pfm.ENGINES.get(p["engine"], str(p["engine"]))
        if p["engine"] == 255:
            continue
        pname = pfm.decode(p["name"], "part.name")
        # named by its own name without the source engine's; by Oscairn's engine when nothing else is left
        pname = SOURCE_ENGINE_SUFFIX.sub("", pname) or (
            {2: "FM", 3: "VA"}.get(p["engine"], "Sampler") if pname else f"Part {index + 1}")
        sec = rep.part(index, pname, engine)
        if glide:
            time = pfm.decode(p["p3"], "part.p3")["Portamento Time"]
            p = {**p, "p3": pfm.encode({"Portamento Time": min(127, max(0, time + glide))}, "part.p3", p["p3"])}
        lfo_slots = lfo.slots(p) if with_effects else {}  # the Part LFO's on the insertions: the host's, so the engine does not get them
        engine_id = {2: fm2.PLUGIN_ID, 3: va.PLUGIN_ID}.get(p["engine"], pcm.PLUGIN_ID)
        lane_param = functools.partial({2: fm2.motion_lane_param, 3: va.modulator_param}.get(p["engine"], pcm.motion_lane_param),
                                       version=plugins.version(engine_id))
        sound, inputs = motion.engine_part(lfo.engine_part(p, lfo_slots), lane_param)  # `inputs`: where the engine reads a follower
        pb = {k: Block(sec, "part." + k, sound[k]) for k in ("p1", "p2", "p3", "lfo", "zone", "keyctrl", "arp")}
        p1, p2, p3 = pb["p1"], pb["p2"], pb["p3"]
        keyboard = bool(p1["Keyboard Control Switch"])  # off: the part takes no notes from the keyboard
        if not p1["Part Switch"]:
            sec["target"] = "off"
            add(sec, DROPPED, "part.p1", "Part Switch", "the part is switched off", 0)
            _finish_part(sec, p, pb, boxes_read=False)
            continue
        mute = bool(p1["Mute Switch"])
        if p["engine"] == 0 and not p1["Extended Element Switch"]:  # Off: an AWM2 Part's elements past 8 do not sound (measured)
            p, sound = ({**x, "elements": x["elements"][:8]} for x in (p, sound))
        # for a mono AWM2 Part only (Data List); measured: 0-7 play the same, mono or poly, with portamento and on XA Legato elements
        p3.skip("Legato Slope")
        receive = {c: "none" for k, classes in RECEIVE.items() if not p1[k] for c in classes}
        # measured: channel pressure reaches a part by Receive After Touch alone (Receive PAT changes nothing for it), and
        # in Channel mode the host gives the parts channel pressure only, so there Receive After Touch is the whole switch
        rat, rpat = p1["Receive After Touch"], p1["Receive PAT"]
        if not (rat if channel_pressure else rat or rpat):
            receive["aftertouch"] = "none"
        elif not channel_pressure:
            for k in ("Receive After Touch", "Receive PAT"):
                if not p1[k]:
                    add(sec, DROPPED, "part.p1", k, "the host receives channel and key pressure together: both are received", 0)
        if "expression" in receive:
            add(sec, APPROXIMATED, "part.p1", "Receive Volume / Expression", "the host leaves out expression (CC 11) only: "
                "volume (CC 7) still reaches the part", 0)
        for k in p1.values:
            if k.startswith("Receive ") and k not in p1.seen:
                p1.drop(k, "the host has no per-part receive setting for this yet")
        # The Zone limits the keys played, then its Octave Shift and Transpose move them; the Part's
        # own limits act on the moved note. Oscairn limits a zone before its transpose, so the Part's
        # key limits are moved back by the Zone's transpose and met with the Zone's.
        zb = pb["zone"]
        zone_shift = 12 * (zb["Zone Octave Shift"] - 64) + zb["Zone Transpose"] - 64
        velocities = [v for a in ranges(zb["Zone Velocity Limit Low"], zb["Zone Velocity Limit High"])
                      for b in ranges(p2["Velocity Limit Low"], p2["Velocity Limit High"]) if (v := _meet(a, b))]
        dry, pan_value = p2["Dry Level"], p2["Pan"]
        level_of = lambda v: levels.part_level(v, dry, pan_value, c2.peek("Performance Volume"))[0]  # noqa: E731
        level, pan = levels.part_level(p2["Volume"], dry, pan_value, c2.peek("Performance Volume"))
        sends, send_raw, shares = [], {}, {}
        if fx:  # Oscairn's sends are after the part's fader, which holds its Dry Level and pan
            dry_pan = levels.part_level(127, dry, pan_value)[0]
            for kind, key in (("reverb", "Reverb Send"), ("variation", "Variation Send")):
                insertion = f"Insertion to {kind.capitalize()} Send Level"
                share, mean = effects.key_share(p, kind)
                shares[kind] = share * on_sends[kind]
                send_raw[kind] = (0, dry_pan or 1.0, shares[kind])
                if p["engine"] != 1 or not fx[kind]:
                    p3.skip(insertion)  # a Drum Part's only
                if not fx[kind]:  # switched off: the send reaches nothing on the reference either
                    p2.skip(key)
                    continue
                if not fx[kind][1]:
                    p2.drop(key, f"the {kind.capitalize()} type is not built yet")
                    p3.drop(insertion, f"the {kind.capitalize()} type is not built yet")
                    continue
                p3.skip(insertion)
                gain = effects.send_gain(p2[key]) * shares[kind]
                if p2.peek(key) and not dry_pan:
                    add(sec, DROPPED, "part.p2", key, "at Dry Level 0 Oscairn's send after the fader is silent", p2.peek(key))
                elif dry_pan:
                    send_raw[kind] = (p2.peek(key), dry_pan, shares[kind])  # the boxes on the send move the raw value, then the law applies
                    if gain:
                        sends.append((kind, gain / dry_pan))
                    if gain and mean:
                        add(sec, APPROXIMATED, "drum.key", f"Drum Key {kind.capitalize()} Send Level", "Oscairn has one send a Part: "
                            "the mean of its keys' sends", round(gain, 3))
        if not levels.measured_dry_level(p2.peek("Dry Level")):
            add(sec, APPROXIMATED, "part.p2", "Dry Level", "between its measured values (0, 64, 100, 127)", p2.peek("Dry Level"))
        shift = p3["Note Shift"] - 64 + perf_shift if p["engine"] != 2 else 0  # Oscairn FM holds Note Shift itself
        zones = _part_zones((zb["Zone Note Limit Low"], zb["Zone Note Limit High"]),
                            (p2["Note Limit Low"], p2["Note Limit High"]), velocities, zone_shift, shift)
        part_id = len(parts) + 1
        chain, origin, node_assets = [], None, []
        if with_effects and fx and fx.get("rotary") and index == 0:
            rotary_avail = plugins.available(effects.ROTARY)
            rotary_ev = plugins.package_version(effects.ROTARY) if rotary_avail else None
            rotary_entry, rotary_why = effects.rotary_part(sec, fx, index, p1, rotary_avail, effects_version=rotary_ev)
        else:
            rotary_entry, rotary_why = None, None
        fx_params = effects.box_params(p, p1, vcm=bool(rotary_entry), rotary_ab=rotary_ab, type_models=type_models,
                                       also=(*(grid[1:2] if grid_part == index else ()), *lfo_slots.values())) if with_effects else {}
        if with_effects:
            fx_params.update(effects.rotary_box_params(fx, index, rotary_why))
        # boxes on the sends; None: the effect is switched off
        send_map = {dst: (kind, bool(fx[kind][1]) if fx[kind] else None) for dst, kind in ((50, "reverb"), (51, "variation")) if fx}
        # the Part's offsets with the Performance's, which a scene replaces
        own_offsets = {k: p2.peek(k) - 64 + offsets.get(k, 0) for keys in pcm.SCENE_OFFSETS.values() for k in keys}
        part_sequencing = p1["Motion Seq Part Switch"]
        lanes = motion.lanes(p["lanes"], "part", "Motion Lane", motion.PART_SYNCS, tempo,
                             lane_fx([p2.peek(k) for k in motion.PART_FX], swing + p2.peek("Swing") - 128, unit, pb["arp"].peek("Arp Unit Multiply")),
                             selects, arp=arps is not None and arp.has_arpeggio(pb["arp"])
                             and arp.can_sound(p1.peek("Part Arp Switch"), perf_arp["master"], c["scenes"]))
        modulators = motion.modulators(lanes, sequencing and part_sequencing, followers)
        lfos = lfo.convert(sec, p, p1, tempo, lfo_slots, fx_params, {k for k, m in modulators.items() if m.live}) if lfo_slots else []

        def engine_inputs(boxes, sources):
            """The lanes and followers among the box sources of the engine's sound drive its parameters for them."""
            for src in sorted(sources):
                own = inputs.get(src, src)
                if own not in modulators or not modulators[own].live:
                    continue
                if lane_param(src) is None:
                    add(sec, DROPPED, lanes[own].block, "(block)", f"{ENGINE_NAMES[engine_id]} {plugins.version(engine_id)} has no parameter for a "
                        "motion sequence lane: its boxes on the engine rest", own)
                else:
                    boxes.engine_target(own, lane_param(src))
        pcm_sound = unplayable = pcm_version = organ_found = None
        if p["engine"] == 0 and drawbar_organ:
            organ_found, why = organ.recognise(p, _raw_boxes(p, p2))
            if why:
                sec["organ_not_mapped"] = why
        if organ_found is None and p["engine"] in (0, 1):
            pcm_version = plugins.version(pcm.PLUGIN_ID)
            pcm_sound, blocked, unplayable = pcm.choose(sound, waves, offsets, portamento_master, pcm_coverage, pcm_packs, key_assign,
                                                        version=pcm_version)
            sec["pcm_blocked"] = blocked  # empty: fully covered
            if pcm_sound:  # what it packs, for the summary
                sec["pcm_v1"] = {"waveforms": pcm_sound["waveform_ids"], "findings": pcm_sound["v1_findings"],
                                 "samples": pcm_sound["v1_sizes"]}  # [sample id, .osp bytes, the source file's bytes]
                for b in pcm_sound["v1_findings"]:
                    if b["status"]:
                        add(sec, b["status"], "pcm", b["param"], f"{b['why']}; {b['fix']}", b["value"])
            if unplayable:
                sec["pcm_unplayable"] = unplayable
            if p["engine"] == 0 or (p["engine"] == 1 and pcm_sound):
                # the insertion parameters with a target, or on a switched-off insertion (nothing to move)
                written = [d for d, v in fx_params.items() if not isinstance(v, str) or isinstance(v, effects.Off)]
                sec["pcm_host_missing"] = sorted({pcm.host_name(d) for _, d in pcm.host_missing(p, [*written, *send_map])})
        if p["engine"] == 2:
            taken = fm2.engine_boxes(sound)  # the boxes in the sound; their parameter sources are the plugin's parameters
            values = fm2.convert(p["fmx"], pb, sec, portamento_master, offsets, perf_shift, taken, key_assign,
                                 version=plugins.version(fm2.PLUGIN_ID))
            report_key_assign(sec, p1, key_assign)
            fm2_text = fm2.sound_text(values)
            fm2.report_gaps(sec, fm2_coverage(fm2_text), taken)
            boxes = controls.Part(sec, p["ctrlbox"], p2, level_of, fx_params=fx_params, sends=send_map, lfos=lfos, modulators=modulators,
                                  handled={(inputs.get(b["Controller Set Source"], b["Controller Set Source"]), b["Controller Set Destination"])
                                           for _, b in taken})
            engine_inputs(boxes, {b["Controller Set Source"] for _, b in taken})
            for _, b in taken:
                if fm2.source_param(b["Controller Set Source"]) is not None:
                    boxes.engine_target(b["Controller Set Source"], fm2.source_param(b["Controller Set Source"]))
            ns = oscairn.NodeState(fm2.PLUGIN_ID, fm2.state(fm2_text, pname, plugins.version(fm2.PLUGIN_ID)), pool=plugins.pooled(fm2.PLUGIN_ID), name=pname)
            node_assets += fm2.model_assets(plugins.version(fm2.PLUGIN_ID))
            plugin_id = fm2.PLUGIN_ID
        elif p["engine"] == 3:
            va_text, blocked, vals = va.choose(p["anx"], sound, portamento_master, va_coverage, {k: offsets[k] for k in fmx.COMMON_OFFSETS.values()},
                                               key_assign)
            report_key_assign(sec, p1, key_assign)
            sec["va_blocked"] = blocked  # empty: fully covered
            for b in blocked:  # best effort: what was neutralised, and why
                add(sec, b["status"], "va", b["param"], f"{b['why']}; {b['fix']}", b["value"])
            # every value is the engine's own: the Part's level, pan, zone and note limits stay here (va.HELD)
            for _, block, key in vals.values():
                if block.startswith("part.") and block != "part.ctrlbox":
                    pb[block.removeprefix("part.")].skip(key)
            taken = va.engine_boxes(sound)  # the engine's boxes: their parameter sources are its own parameters
            boxes = controls.Part(sec, p["ctrlbox"], p2, level_of, fx_params=fx_params, sends=send_map, lfos=lfos, modulators=modulators,
                                  handled={(inputs.get(src, src), dst) for _, src, dst in taken})
            engine_inputs(boxes, {src for _, src, _ in taken})
            for _, src, _ in taken:
                if va.source_param(src) is not None:
                    boxes.engine_target(src, va.source_param(src))
            for k, src, dst in taken:  # coverage was judged at the knobs' stored values
                if 8 <= src <= 15:
                    add(sec, APPROXIMATED, f"part.ctrlbox[{k}]", "Controller Set Destination",
                        "the engine's coverage is judged at the knob's stored value; moving the knob can take the destination outside "
                        "what it measured (a decay box under 64 units releases the hold, a depth box leaves 256-288)", dst)
            ribbon = boxes.controls["strip:1"]["value"] if "strip:1" in boxes.controls else 0.0  # the ribbon rests where its control does
            pooled = plugins.pooled(va.PLUGIN_ID)  # else its contexts snapshot, one sound
            ns = oscairn.NodeState(va.PLUGIN_ID, va.state(va_text, ribbon, plugins.version(va.PLUGIN_ID)) if pooled else va.snapshot(va_text, pname, ribbon, plugins.version(va.PLUGIN_ID)), pool=pooled, name=pname)
            node_assets += va.model_assets(plugins.version(va.PLUGIN_ID))
            plugin_id = va.PLUGIN_ID
        elif organ_found is not None:
            raw_boxes = _raw_boxes(p, p2)  # element level boxes are held at their sources' positions (organ.values)
            boxes = controls.Part(sec, p["ctrlbox"], p2, level_of, fx_params=fx_params, sends=send_map, lfos=lfos, modulators=modulators,
                                  handled={(b[0], awm2.ELEMENT_LEVEL) for b in raw_boxes if b})
            if lfos:  # the organ has no Part LFO: what is left of it is the slots that are not the insertions'
                for k in pb["lfo"].values:
                    if not k.startswith(("LFO Destination", "LFO Depth")) or int(k[-1]) in lfo_slots:
                        pb["lfo"].skip(k)
                for k in ("LFO Tempo Sync", "LFO Loop Switch"):
                    p1.skip(k)
            ns = oscairn.NodeState(organ.PLUGIN_ID, organ.state(organ.values(sec, p, organ_found, raw_boxes)),
                                   pool=plugins.pooled(organ.PLUGIN_ID), name=pname)
            plugin_id = organ.PLUGIN_ID
        elif unplayable:  # muted, with the reason: never a stand-in
            boxes = controls.Part(sec, p["ctrlbox"], p2, level_of, fx_params=fx_params, sends=send_map, modulators=modulators)
            add(sec, DROPPED, "part", "(part)", f"muted: {unplayable}", 1)
            sec["target"], mute, plugin_id = f"muted ({unplayable})", True, None
        else:
            for b in blocked:  # the report is the to-do list: what was left out or approximated, and why
                add(sec, b["status"], f"pcm.el[{b['number']}]" if "number" in b else "pcm", b["param"], f"{b['why']}; {b['fix']}", b["value"])
            report_key_assign(sec, p1, key_assign)
            for block, key in pcm.PART_READ:  # the sound holds them (or they are neutral: pcm.BLOCKED_PART)
                pb[block].skip(key)
            if pcm._v0_11_3(pcm_version):
                pb["p3"].skip("Micro Tuning Root")
                for key in pb["keyctrl"].values:
                    pb["keyctrl"].skip(key)
            for k in awm2.PART_OFFSETS:  # added to the elements' values (0.11.0+ holds AEG offsets itself)
                if pcm._v0_11(pcm_version) and k in pcm.V0_11_AEG_OFFSETS:
                    p2.skip(k)
                elif p2[k] - 64 + offsets.get(k, 0):
                    add(sec, APPROXIMATED, "part.p2", k, "with the Performance's: added in steps of one, not measured", p2.peek(k) - 64 + offsets.get(k, 0))
            taken = pcm.engine_boxes(sound, pcm_version)  # the boxes in the sound; their parameter sources are the plugin's parameters
            boxes = controls.Part(sec, p["ctrlbox"], p2, level_of, fx_params=fx_params, sends=send_map, lfos=lfos, modulators=modulators,
                                  handled={(inputs.get(src, src), dst) for _, src, dst in taken})
            engine_inputs(boxes, {src for _, src, _ in taken})
            for _, src, _ in taken:
                if va.source_param(src) is not None:
                    boxes.engine_target(src, va.source_param(src))
            for it in sec["items"]:  # the host destinations controls.Part has no target for: by name
                if it["status"] == DROPPED and it["param"] == "Controller Set Destination" and it.get("value") in pcm.HOST and "no measured law" in it["note"]:
                    it["note"] = it.get("note", "") + f": {pcm.host_name(it['value'])} (a host target the converter does not have yet)"
            ribbon = boxes.controls["strip:1"]["value"] if "strip:1" in boxes.controls else 0.0
            pooled = plugins.pooled(pcm.PLUGIN_ID)  # else its contexts snapshot, one sound
            ns = oscairn.NodeState(pcm.PLUGIN_ID, pcm.state(pcm_sound, ribbon, plugins.version(pcm.PLUGIN_ID)) if pooled
                                   else pcm.snapshot(pcm_sound, pname, ribbon, plugins.version(pcm.PLUGIN_ID)),
                                   pool=pooled, name=pname)
            node_assets += pcm.model_assets(plugins.version(pcm.PLUGIN_ID))
            assets.update(pcm_sound["assets"])  # Samples/ and Waveforms/ files: no node lists them, the plugin reports them
            plugin_id = pcm.PLUGIN_ID
        if grid_part == index:
            grid_left = boxes.ribbon_grid(*grid[1:], fx_params, send_map)

        def unique(base, among=nodes):
            return _unique(base, among)
        snodes, sstates = [], {}
        fx_nodes = {}  # effect, or LFO, name -> its node (in the Performance, in the Sound)
        for s in boxes.lfos:  # first in the chain, where they hear the part's notes
            lkey, lskey = f"node-{len(nodes) + 1}", f"node-{len(snodes) + 1}"
            nodes.append(lfo.node(lkey, unique(f"{pname} LFO")))
            snodes.append(lfo.node(lskey, unique(f"{pname} LFO", snodes)))
            states[lkey] = sstates[lskey] = oscairn.ParameterState(lfo.PLUGIN_ID, boxes.effect_state(
                s.label, "".join(f"{k}={v!r}\n" for k, v in s.state.items())))
            chain.append(lkey)
            fx_nodes[s.label] = (lkey, lskey)
        # a lane or follower whose boxes all came to nothing (ratio 0) drives no control
        boxes.controls = {k: x for k, x in boxes.controls.items() if x["targets"] or "source" not in x}
        moving = [x for x in lanes.values() if x.label in boxes.controls and x.live]
        for x in moving:
            lkey, lskey = f"node-{len(nodes) + 1}", f"node-{len(snodes) + 1}"
            nodes.append(motion.node(lkey, unique(f"{pname} {x.label}")))
            snodes.append(motion.node(lskey, unique(f"{pname} {x.label}", snodes)))
            states[lkey], sstates[lskey] = x.state(sequencing and part_sequencing), x.state(part_sequencing)
            chain.append(lkey)
            fx_nodes[x.label] = (lkey, lskey)
            playing.append(motion.Playing(lkey, sec, x, p["scenes"]))
            _losses(sec, x, sequencing and part_sequencing)
        if moving:
            boxes.controls["Part Motion"] = {"name": "Part Motion", "value": float(part_sequencing), "targets": [
                ("effect-table", x.label, motion.SWITCH, 1.0, [0.0, 1.0]) for x in moving]}
        akey = None
        arp_part = arps is not None and arp.has_arpeggio(pb["arp"])
        if arp_part and arp_only_when_on and not arp.can_sound(pb["p1"].peek("Part Arp Switch"), perf_arp["master"], c["scenes"]):
            arp_part = False
            add(sec, DROPPED, "part.arp", "(block)", "the stored arpeggio is inactive (its switches are off in every scene): left out because "
                "arp_only_when_on (--arp-only-when-on) was given", 1)
            for k in pb["arp"].values:
                pb["arp"].skip(k)
            for k in pb["p1"].values:
                if k.startswith(("Arp ", "Part Arp Switch")):
                    pb["p1"].skip(k)
            arps_left_out = True
        else:
            arps_left_out = False
        if arp_part:
            # First in the chain; a sample part's placeholder keeps it, with nothing after it yet.
            astate, phrases = arp.convert(pb, perf_arp, sec, arps, add, APPROXIMATED, DROPPED, drum=p["engine"] == 1)
            refs = []
            for slot, phrase_name, text in phrases:
                ref, path = arp.phrase_asset(slot, phrase_name, text)
                ref["optional"] = True  # the arpeggiator embeds its phrases
                assets[path] = text.encode()
                if ref not in refs:
                    refs.append(ref)
            ans = oscairn.NodeState(arp.PLUGIN_ID, astate)
            akey = f"node-{len(nodes) + 1}"
            nodes.append(oscairn.node(akey, unique(f"{pname} Arp"), arp.PLUGIN_ID, plugins.version(arp.PLUGIN_ID), plugins.hint(arp.PLUGIN_ID),
                                      note_effect=True, assets=refs, role="arpeggiator"))
            states[akey] = ans
            chain.append(akey)
            snodes.append(oscairn.node(f"node-{len(snodes) + 1}", f"{pname} Arp", arp.PLUGIN_ID, plugins.version(arp.PLUGIN_ID), plugins.hint(arp.PLUGIN_ID),
                                       note_effect=True, assets=refs, role="arpeggiator"))
            sstates[snodes[-1]["key"]] = ans
            if not plugin_id:
                sec["target"] += " with the arpeggiator"
        if plugin_id:
            sec["target"] = ENGINE_NAMES[plugin_id] + (" with the arpeggiator" if arp_part else "")
            key = f"node-{len(nodes) + 1}"
            nodes.append(oscairn.node(key, unique(pname), plugin_id, plugins.version(plugin_id), plugins.hint(plugin_id),
                                      assets=node_assets, outputs=plugins.outputs.get(plugin_id)))
            states[key] = ns
            if arp_part:
                # The Part's note limits and Note Shift act on what its arpeggio plays (measured: every
                # part's arpeggio hears every key), so they go on the wire after it; the part's input
                # keeps the Zone (its keys and transpose) and the velocity limits.
                inner_zones[(part_id, chain[-1], key)] = [oscairn.zone(k, (1, 127), shift)
                                                          for k in ranges(p2["Note Limit Low"], p2["Note Limit High"])]
            chain.append(key)
            skey = f"node-{len(snodes) + 1}"
            snodes.append(oscairn.node(skey, pname, plugin_id, plugins.version(plugin_id), plugins.hint(plugin_id),
                                       assets=node_assets, outputs=plugins.outputs.get(plugin_id)))
            sstates[skey] = ns
            sends = boxes.sends(sends, send_raw)  # before the controls: their send targets are based on these
            if with_effects:
                for label, text, ename in effects.part(sec, p, pb, rotary_entry, rotary_ab=rotary_ab, mode_models=mode_models,
                                                        type_models=type_models, exact=exact):
                    ekey, eskey = f"node-{len(nodes) + 1}", f"node-{len(snodes) + 1}"
                    fid, role = effects.plugin_of(text), effects.ROLES.get(label)
                    fx_state = boxes.effect_state(label, text)
                    fx_assets, fx_choices = effects.node_model_refs(fx_state, plugin_version=plugins.version(fid),
                                                                    effects_version=plugins.package_version(fid))
                    nodes.append(oscairn.effect_node(ekey, unique(ename), fid, plugins.version(fid),
                                                     plugins.hint(fid), role=role, assets=fx_assets,
                                                     item_choices=fx_choices))
                    snodes.append(oscairn.effect_node(eskey, unique(ename, snodes), fid, plugins.version(fid), plugins.hint(fid),
                                                      role=role, assets=fx_assets, item_choices=fx_choices))
                    states[ekey] = sstates[eskey] = oscairn.NodeState(fid, fx_state)
                    chain.append(ekey)
                    fx_nodes[label] = (ekey, eskey)
                    if ename != effects.display_name(effects.DAMPER_RESONANCE):
                        continue
                    if "sustain" in receive:
                        add(sec, APPROXIMATED, "part.p1", "Receive Sustain / Sostenuto", "off, so the sustain pedal does not move Damper "
                            "Resonance either (not measured)", 0)
                        continue
                    i = "AB".index(label[-1])
                    boxes.pedal_target(label, pfm.decode(p["ins"][i], f"part.ins.{i}")[f"Insertion-{label[-1]} Parameter 16"])
                    physical[controls.SUSTAIN_PEDAL] = {"latch": False}  # a pedal, not a switch each press toggles
            own = followers[motion.FOLLOWERS[index]].label
            followed[own] = (part_id, sec, p2, mute, boxes.level, pname)
            for label in (m.label for m in followers.values() if "source" in boxes.controls.get(m.label, {})):
                if label != own:  # it gets its node when every part is made
                    fx_nodes[label] = (label, None)
                    continue
                fskey = f"node-{len(snodes) + 1}"  # the end of the Part's chain
                snodes.append(motion.follower_node(fskey, unique(f"{pname} Follower", snodes)))
                fx_nodes[own] = (follower(own, f"{pname} Follower", sec, p2, "", boxes.level), fskey)
                sstates[fskey] = states[fx_nodes[own][0]]
                chain.append(fx_nodes[own][0])
            sid = oscairn.stable_id("sound", origin_path, str(index))
            sinfo = oscairn.info(sid, pname, f"{name}, part {index + 1}", [engine])
            sdoc = oscairn.sound_doc(sinfo, *snodes)
            pcs, pas, scs, sas, knob_ids[index] = boxes.documents((key, skey), part_id, len(perf_controls) + 1, fx_nodes)
            perf_controls += pcs
            perf_assignments += pas
            sdoc["controls"], sdoc["assignments"] = scs, sas
            sounds.append((sdoc, sstates))
            origin = {"sound": sid, "revision": sinfo["revision"], "name": pname, "modified": False}
        if not plugin_id:
            sends = boxes.sends(sends, send_raw)  # no Sound: only part level targets
            pcs, pas, _, _, knob_ids[index] = boxes.documents((None, None), part_id, len(perf_controls) + 1)
            perf_controls += pcs
            perf_assignments += pas
        knob_ids[index] = (part_id, knob_ids[index])
        if arp_part and plugin_id:
            zones = _part_zones((zb["Zone Note Limit Low"], zb["Zone Note Limit High"]), None, velocities, zone_shift, 0)
        parts.append(oscairn.part(part_id, pname if plugin_id else f"{pname} (muted: not playable on the sample engine)" if unplayable
                                  else f"{pname} (sample part, not converted yet)",
                                  chain, zones[:8], source=origin))
        if receive:
            parts[-1]["input"]["receive"] = receive
        parts[-1].update(mute=mute, level=boxes.level, pan=pan)  # the Part Volume with its controllers at rest
        part_sends[part_id] = sends
        scene_offsets = ((key, pcm.SCENE_OFFSETS, pcm_sound["part"]) if plugin_id == pcm.PLUGIN_ID and pcm._v0_11(pcm_version)
                         else (key, va.SCENE_OFFSETS, {}) if plugin_id == va.PLUGIN_ID and va.has_scene_offsets(plugins.version(va.PLUGIN_ID))
                         else (key, fm2.SCENE_OFFSETS, {}) if plugin_id == fm2.PLUGIN_ID
                         else None)
        scene_parts.append({"id": part_id, "sec": sec, "scenes": p["scenes"], "offset": boxes.volume - p2.peek("Volume"),
                            "arp": akey, "arp_switch": p1.peek("Part Arp Switch"),
                            "shares": shares, "own": own_offsets, "scene_offsets": scene_offsets,
                            "keyboard": keyboard,
                            "zones": functools.partial(_scene_zones, velocities, bool(arp_part and plugin_id),
                                                       p["engine"] != 2, perf_shift)})
        if arps is not None and not arp_part and not arps_left_out:
            pb["arp"].finish("no arpeggio is selected in the part", whole=True)
        _finish_part(sec, p, pb, effects_read=bool(plugin_id) and with_effects)

    if grid_left:
        add(common, DROPPED, "common.ctrl", "Ribbon Grid Control Destination", f"Part {grid_part + 1}: {grid_left}", grid[1])
    pcs, pas, ctrl, sk = controls.common(common, c, c1, c2, knob_ids, len(perf_controls) + 1, scene_select + 1, perf["parts"], fx,
                                         effects.system_box_params(c, c1, fx, rotary_ab, type_models,
                                                                   also=grid[1:2] if grid_part == controls.GRID_COMMON else ()),
                                         motion.modulators(common_lanes, sequencing, followers))
    perf_controls += pcs
    perf_assignments += pas
    arp_control = None
    arp_nodes = [sp["arp"] for sp in scene_parts if sp["arp"]]
    if arp_nodes:  # the Performance's arpeggio switch: one control on every part's arpeggiator
        arp_control = len(perf_controls) + 1
        perf_controls.append({"id": arp_control, "part": 0, "name": "Arpeggio", "value": float(perf_arp["master"]),
                              "targets": [controls.target("parameter", 0.0, 1.0, node=k, param=arp.PARAMS["Performance Arp Switch"])
                                          for k in arp_nodes]})
    ctrl.finish("not converted yet")
    super_knob = next((x for x in perf_controls if x["part"] == 0 and x["name"] == "Super Knob"), None)
    sk_random = motion.common_fx(sk["Super Knob Motion Seq Random"])
    sk_lane = motion.Lane("Super Knob Motion", "common.sklane", sk_switches, motion.lane_values(c["sklane"], "common.sklane"),
                          [motion.lane_values(b, "common.skseq") for b in c["skseq"]], motion.COMMON_SYNCS, tempo,
                          lane_fx(sk_random, swing, unit), selects)
    if super_knob and sk_lane.live:
        super_knob["source"] = {"node": sk_lane.label, "lane": 0}
    sk.skip("Super Knob LED Pattern")
    sk.finish("not converted yet", whole=True)
    loose = {**{x.label: (x, ad_random) for x in common_lanes.values()}, sk_lane.label: (sk_lane, sk_random)}  # the lanes in no part
    in_loose, audio_inputs = [], []
    for pc in perf_controls:  # the sources by name get their nodes, now that every part is made
        label = pc.get("source", {}).get("node", "node-")
        if label.startswith("node-"):
            continue
        if label in loose:
            key, (x, own) = f"node-{len(nodes) + 1}", loose[label]
            nodes.append(motion.node(key, _unique(label, nodes)))
            states[key] = x.state(sequencing)
            in_loose.append(key)
            playing.append(motion.Playing(key, common, x, own=own))
            _losses(common, x, sequencing)
        elif label in follower_keys:
            key = follower_keys[label]
        elif label == followers[motion.AD_FOLLOWER].label:  # the audio input, played through a part of its own as the reference's A/D Part
            level, pan = levels.part_level(ad["A/D Part Volume"], ad["A/D Part Dry Level"], ad["A/D Part Pan"], c2.peek("Performance Volume"))
            key = follower(label, "A/D Follower", common, ad, "A/D Part ", level)
            audio_inputs = [{"id": 0, "channels": 2, "flags": 0}]
            parts.append(oscairn.part(len(parts) + 1, "A/D Input", [key], [], level, pan))
            parts[-1]["input"]["kind"] = "audio"
            add(common, APPROXIMATED, "common.ad", "A/D Part Volume", "its level and pan by a Part's laws, not measured for the audio input",
                ad.peek("A/D Part Volume"))
        elif label in followed:
            part_id, section, p2, mute, level, pname = followed[label]
            key = follower(label, f"{pname} Follower", section, p2, "", level)
            parts[part_id - 1]["chain"].append(key)
            if mute:
                add(section, APPROXIMATED, "part.p1", "Mute Switch", "Oscairn's follower hears the part although it is muted (how the reference's does "
                    "is not measured)", 1)
        else:
            add(common, APPROXIMATED, "common", label, "it follows a part that Oscairn does not play: it rests at 0")
            del pc["source"]
            continue
        pc["source"]["node"] = key
    motion_control = None
    if playing:  # the switch for every lane
        motion_control = len(perf_controls) + 1
        perf_controls.append({"id": motion_control, "part": 0, "name": "Motion", "value": float(sequencing),
                              "targets": motion.common_switch([x.key for x in playing])})
    ad.finish(_why("ad"), whole=True)
    super_knob = super_knob and super_knob["id"]
    # what a device's free knobs take in order starts with the Super Knob, not with a control a node drives
    perf_controls.sort(key=lambda x: x["part"] == 0 and x["id"] != super_knob and "source" in x)
    built, bus_ids, bus_nodes = _buses(common, fx, on_bus, parts, part_sends, nodes, states, plugins) if fx else ({}, {}, {})
    for pc in perf_controls:  # the targets name their bus, and its effect's node, now that the buses exist
        for t in pc["targets"]:
            if t["kind"] == "sendLevel":
                t["bus"] = bus_ids[t["bus"]]
            elif t["kind"] == "partLevel":
                t["part"] = bus_ids.get(t["part"], t["part"])
            elif t["kind"] == "parameter":
                t["node"] = bus_nodes.get(t["node"], t["node"])
    wires = oscairn.part_wires(parts, nodes)
    muted = {p["id"]: p["mute"] for p in parts}
    silent = not any(sp["keyboard"] and not muted[sp["id"]] for sp in scene_parts)
    for sp in scene_parts:
        sp["inputs"] = [w for w in wires if w["part"] == sp["id"] and w["kind"] == "notes" and w["from"] == "input"]
        for w in sp["inputs"]:
            w["enabled"] = sp["keyboard"]
        if silent and not sp["keyboard"]:  # the reference plays its selected part anyway; the host has none, so this is silent
            add(sp["sec"], APPROXIMATED, "part.p1", "Keyboard Control Switch", "kept as the source says (off): the Performance plays "
                "no part from the keyboard because every part has Keyboard Control off, so it is silent from the keyboard", 0)
    perf_scenes = scenes.convert(common, c, master, scene_parts, built, on_bus, super_knob, arp_control, {p["id"]: p for p in parts},
                                 playing, motion_control)
    for w in wires:  # shortcut: Oscairn keeps no zones on a wire inside a chain once the part is edited
        w["zones"] = inner_zones.get((w["part"], w["from"], w["to"]), w["zones"]) if w["kind"] == "notes" else w["zones"]
    wires += [motion.note_wire(key) for key in in_loose]
    doc = oscairn.performance_doc(oscairn.info(perf_id, name, f"Converted from {os.path.basename(source)}"),
                                  tempo, nodes, wires, parts)
    doc["controls"], doc["assignments"] = perf_controls, perf_assignments
    doc["audioInputs"] = audio_inputs
    doc["master"] = {"level": master[0], "pan": master[1]}
    if physical:
        doc["physicalControls"] = physical
    if channel_pressure:
        doc["input"] = {"aftertouch": "channel"}
    doc["scenes"], doc["scene"] = perf_scenes, scene_select + 1 if perf_scenes else 0
    for sdoc, _ in sounds:
        _check_targets(sdoc, plugins)
    _check_targets(doc, plugins)
    return rep, (doc, states), sounds, assets


def _check_targets(doc, plugins):
    """Refuse a control targeting a plugin parameter that the chosen build does not declare."""
    nodes = {n["key"]: n["plugin"] for n in doc["nodes"]}
    for c in doc.get("controls", ()):
        for t in c.get("targets", ()):
            if t.get("kind") != "parameter":
                continue
            plugin = nodes.get(t["node"])
            if not plugin:
                continue
            known = plugins.params.get(plugin["id"])
            if known is not None and t["param"] not in known:
                raise ValueError(f"control {c['name']!r} targets {plugin['id']} {plugin['version']} parameter {t['param']}, "
                                 f"which that build does not declare")


def _unique(base, among):
    """base, or base 2, 3 ... : node names are unique in a Performance (and in a Sound)."""
    n, k = base, 2
    while any(x["name"] == n for x in among):
        n, k = f"{base} {k}", k + 1
    return n


def _buses(sec, fx, on_bus, parts, part_sends, nodes, states, plugins):
    """Reverb and Variation as shared buses fed by the parts' sends, and the Master EQ on a bus every
    part and both of them play through (RFC 0016). A Reverb or Variation whose type is not built yet gets
    no bus: nothing sends to it (the parts' sends and the boxes on them are dropped and reported). Returns ({kind: its bus}, the same,
    {effect: its node})."""
    keys = {}
    def bus(name, effect_nodes, level=1.0, pan=0.0, mute=False):
        """effect_nodes: [(label, display name, state)] in signal order."""
        part_id = len(parts) + 1
        chain = []
        for label, ename, state in effect_nodes:
            key = f"node-{len(nodes) + 1}"
            fid = effects.plugin_of(state)
            fx_assets, fx_choices = effects.node_model_refs(state, plugin_version=plugins.version(fid),
                                                            effects_version=plugins.package_version(fid))
            nodes.append(oscairn.effect_node(key, _unique(ename, nodes), fid, plugins.version(fid), plugins.hint(fid),
                                             role=effects.ROLES[label], assets=fx_assets, item_choices=fx_choices))
            states[key] = oscairn.NodeState(fid, state)
            chain.append(key)
            keys[label] = key
        p = oscairn.part(part_id, name, chain, [], level, pan)
        p["input"] = {"kind": "bus", "port": 0, "zones": [], "devices": [], "maxNotes": 0, "reserve": 0, "priority": 0}
        p["mute"] = mute
        parts.append(p)
        return part_id

    players = list(parts)
    ids = {}
    for kind, name in (("reverb", "Reverb"), ("variation", "Variation")):
        if fx[kind] and fx[kind][1]:
            _, state, gain, pan_value = fx[kind]
            loud, pan = levels.pan(pan_value)
            ids[kind] = bus(name, [(name, effects.display_name(fx[kind][0]), state)], gain * on_bus[kind] * loud, pan)
    for p in players:
        p["sends"] = [{"bus": ids[k], "level": g} for k, g in part_sends.get(p["id"], []) if k in ids]
    if fx.get("variation_to_reverb") and not fx["variation"][2]:
        add(sec, DROPPED, "common.c2", "Send Variation To Reverb", "its boxes rest the Variation Return at 0, where Oscairn's send after the fader is silent")
    elif fx.get("variation_to_reverb"):  # the reference takes it after the Variation Pan and before its Return (measured), Oscairn after both
        p = next(p for p in parts if p["id"] == ids["variation"])
        p["sends"] = [{"bus": ids["reverb"], "level": fx["variation_to_reverb"] / (fx["variation"][2] * on_bus["variation"])}]
    built = {k: v for k, v in ids.items() if fx[k][1]}
    on_master = [(label, ename, fx[k]) for label, ename, k in (("Master Effect", fx.get("mfx_name"), "mfx"),
                                                              ("Master EQ", "Master EQ", "master")) if fx[k]]
    if on_master:  # the Master Effect, then the Master EQ
        master = bus("Master", on_master)
        for p in parts:
            if p["id"] != master:
                p["bus"] = master
    return built, ids, keys


def _why(key):
    return {"arp": "arpeggios are not converted yet",
            "superknob": "the Super Knob is not converted yet", "reverb": "effects are not converted yet",
            "variation": "effects are not converted yet", "mfx": "effects are not converted yet",
            "meq": "effects are not converted yet", "rotary": "effects are not converted yet"}.get(key, "not converted yet")


def _losses(sec, lane, on):
    for param, why, value in lane.losses(on=on):
        add(sec, APPROXIMATED, lane.block, param, why, value)


# Part values with no effect on the sound of a standalone Performance (hardware MIDI routing,
# panel grouping and categories), or that only matter through a feature reported as a whole
# (side chains through insertion effects, knob values through controller assignments, the Part's motion sequence
# settings through its lanes, its envelope follower through the boxes that take it as their source).
NO_EFFECT = {
    "p1": ("Part Mode", "Receive ", "Transmit ", "Slider Direction", "Motion Seq "),
    "p2": ("Part Main Category", "Part Sub Category", "Assignable Knob", "MotionSeq View Lane", "Motion Seq ", "Envelope Follower ",
           "Pitch Control Group", "Arpeggio Group", "Note Range Group", "Element Count"),
    "p3": ("Insertion-A Side Chain Part", "Insertion-B Side Chain Part"),
    "zone": ("MIDI ",),
}
# shortcut: a zone can't be empty (none passes everything), so this one moves its only key past 127.
NO_NOTES = oscairn.zone((127, 127), (1, 127), 1)


def _meet(a, b):
    """Where two (low, high) ranges overlap, or None."""
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return (lo, hi) if lo <= hi else None


def _part_zones(zone_limits, note_limits, velocities, zone_shift, shift):
    """A Part's input zones: the Zone's keys met with the Part's (moved back by the Zone's transpose), each
    with the velocity ranges, transposed by the Zone's shift and the Part's `shift`; one that sounds nothing if they never meet."""
    keys = [k for a in ranges(*zone_limits) for b in (ranges(*note_limits) if note_limits else [None])
            if (k := _meet(a, (b[0] - zone_shift, b[1] - zone_shift)) if b else a)]
    return [oscairn.zone(k, v, zone_shift + shift) for k in keys for v in velocities] or [NO_NOTES]


def _scene_zones(velocities, arp, own_shift, perf_shift, v):
    """The zones a scene's note range memory (its Part scene block `v`) sets: its Zone and Part limits and shifts in place
    of the Part's own. A Part with an arpeggio takes the Zone alone on its input (its limits and shift act after the arpeggio)."""
    zone_shift = v["Zone Note Shift"] - 64
    shift = v["Note Shift"] - 64 + perf_shift if own_shift else 0
    limits = (v["Note Limit Low"], v["Note Limit High"])
    zones = _part_zones((v["Zone Note Limit Low"], v["Zone Note Limit High"]), None if arp else limits,
                        velocities, zone_shift, 0 if arp else shift)
    return zones[:8]


def _raw_boxes(p, p2):
    """A Part's controller boxes as (source, destination, ratio, bipolar, source position or None), None for those switched off."""
    return [(b["Controller Set Source"], b["Controller Set Destination"], b["Controller Set Ratio"] - 128,
             bool(b["Controller Set Polarity"]), controls.rest_position(b["Controller Set Source"], p2))
            if b["Controller Set Switch"] else None for b in (pfm.decode(r, "part.ctrlbox") for r in p["ctrlbox"])]


def _finish_part(sec, p, pb, boxes_read=True, effects_read=False):
    for k, prefixes in NO_EFFECT.items():
        for key in pb[k].values:
            if key.startswith(prefixes):
                pb[k].skip(key)
    for k, b in pb.items():
        b.finish(_why(k), whole=True) if k in ("arp", "keyctrl") else b.finish("not converted yet")
    for i, b in enumerate(p["ins"] if not effects_read else []):
        Block(sec, f"part.ins.{i}", b).finish("insertion effects are not converted yet", whole=True)
    for i, b in enumerate(p["scenes"] if not boxes_read else []):  # a converted part's are read with the scenes
        Block(sec, "part.scene", b, f"part.scene[{i + 1}]").finish("the part is switched off", whole=True)
    for i, b in enumerate(p["ctrlbox"] if not boxes_read else []):
        Block(sec, "part.ctrlbox", b, f"part.ctrlbox[{i + 1}]").finish("the part is switched off", whole=True)
