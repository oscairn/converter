"""Motion sequence lanes and envelope followers -> what drives a control in Oscairn (its docs/performance-format.md, "Motion sequences"
and "Envelope followers"): a node that sends a parameter-target lane, the `source` of a control whose targets are the controller boxes.

A lane is an Oscairn Motion Sequencer. The Part's, the Common and the Super Knob's blocks hold the same values in the same places, so a Lane
reads them by place. Its laws were measured on the reference (oscairn/oscairn#564): free speed is 8 x speed / 127 steps a second; amplitude
scales the steps towards the rest; SMOOTHING_S; a lane whose own switch is off is 0, which a bipolar box plays as its lowest value; a lane
synced to an arpeggio that does not run stays at its rest, and so does one that the Motion Seq Master Switch stops (losses). A step's curve is a controller box's (perfconv/box_curves.json); one that falls
there from 0 runs from the top to 0 here (measured on one, type 3 at parameter 5). That the Part's and the Performance's offsets add to the
sequence's amplitude and smoothness, on a lane with FX Receive on, is taken from the manual, not measured.

An Envelope Follower stands last in the chain of the part it follows, so before the fader: the part's level is in its Gain. Gain, and the
release times at 3 of the 16 settings, are measured (oscairn/oscairn#16); the rest of the times are the reference's usual tables.
"""
import math
import struct
from collections import namedtuple

from . import controls, pfm
from ... import oscairn, pcm
from ...effects import COMP_A_RELEASE_MS, oscs_state

# Bundled with the host, as Oscairn LFO is (lfo.py): in no package repository.
PLUGIN_ID, PLUGIN_FILE, VERSION = "org.oscairn.motion-sequencer", "oscairn-motion-sequencer.clap", "0.1.1"
FOLLOWER_ID, FOLLOWER_FILE, FOLLOWER_VERSION = "org.oscairn.envelope-follower", "oscairn-envelope-follower.clap", "0.1.0"
(SWITCH, LOOP, SYNC, SPEED, GRID, MULTIPLY, KEY_RESET, POLARITY, AMPLITUDE, SMOOTHING, LENGTH, LOOP_START, DELAY, FADE_IN, VELOCITY_LOW,
 VELOCITY_HIGH, CURVE_A, CURVE_B, VALUES) = range(1, 20)  # the sequencer's parameters; the 16 steps' values from VALUES
TYPES = VALUES + 16  # and their curves
RAMP, HOLD, CUSTOM = range(3)  # Curve A and B
FX_PARAMS = (SYNC, SPEED, GRID, MULTIPLY, AMPLITUDE, SMOOTHING)  # what the Arp/MS FX values of a scene reach

LANES, FOLLOWERS, AD_FOLLOWER, MASTER_FOLLOWER = range(18, 22), range(22, 38), 38, 39  # controller box sources

GRIDS = (1 / 8, 1 / 6, 1 / 4, 1 / 3, 1 / 2, 2 / 3, 1)  # a step in beats, by Grid (stored from 1)
UNITS = (0.5, 2 / 3, 0.75, 1, 4 / 3, 1.5, 2, 8 / 3, 3, 4, 6, 8, 12, 16, 24, 32, 64)  # by the stored Unit Multiply
COMMON_UNIT, ARP_UNIT = 17, 18
MULTIPLIERS = tuple(u for u in UNITS if u not in (12, 24))  # by the plugin's
SMOOTHING_S = {0: 0.0, 1: .0024, 16: .010, 24: .0196, 32: .0296, 40: .0397, 48: .0577, 56: .0836, 63: .1072, 72: .1346, 80: .1585, 88: .1695,
               96: .1752, 104: .178, 127: .178}
ATTACK_MS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 18, 20, 23, 26, 30, 35, 40)
PART_SYNCS, COMMON_SYNCS = ("off", "tempo", "beat", "arp", "lane 1"), ("off", "tempo", "beat", "lane 1")  # the Super Knob's: the first three

# What drives a control: its name, its value when nothing plays, whether it ever moves (a lane or a followed Part that is off does not),
# and its saved control value (0.5 for a bipolar lane so disabling/bypassing the node settles at center rather than 0.0).
Modulator = namedtuple("Modulator", "label rest live value", defaults=(0.0,))
# The Arp/Motion Seq FX values that reach a lane: the Part's and the Performance's offsets, summed, and their unit multiplies.
Fx = namedtuple("Fx", "amplitude smooth shape random swing unit arp_unit")


def fx(common, part=None, swing=0, unit=3, arp_unit=10):
    """`common`, `part`: the offsets (amplitude, pulse shape, smoothness, random) as stored; a Part's random has no middle."""
    a, s, m, r = (v - middle for v, middle in zip(common, (128, 64, 128, 128)))
    if part:
        a, s, m, r = a + part[0] - 128, s + part[1] - 64, m + part[2] - 128, r + part[3]
    return Fx(a, m, s, max(0, r), swing, unit, unit if arp_unit == 10 else arp_unit)


def smoothing(setting):
    hi = next(k for k in SMOOTHING_S if k >= setting)
    lo = max(k for k in SMOOTHING_S if k <= setting)
    return SMOOTHING_S[lo] + (SMOOTHING_S[hi] - SMOOTHING_S[lo]) * (setting - lo) / ((hi - lo) or 1)


def _curve(stored):
    """(Curve A or B, its points for CUSTOM, whether it is measured) for a stored curve (bank, type, parameters 1 and 2)."""
    if stored[:2] == (0, 17):
        return HOLD, None, True
    if stored[:3] == (0, 0, 5):
        return RAMP, None, True
    points = controls.curve_points(stored)
    if points is None:
        return RAMP, None, False
    low = min(0.0, *points)
    return CUSTOM, [min(1.0, p - low) for p in points], True


class Lane:
    """One lane. `switches`: its Switch, FX Receive, Trigger Receive and Loop; `timing` and `sequences`: its other blocks' values; `lane1`:
    Lane 1's `timing`, for a lane synced to it; `arp`: whether the Part's arpeggio can run; `selects`: the sequences the Performance and its
    scenes play, the stored one first."""

    def __init__(self, label, block, switches, timing, sequences, syncs, tempo, fx, selects, lane1=None, arp=False):
        self.label, self.block, self.tempo, self.fx, self.select = label, block, tempo, fx, selects[0]
        self.on, self.receives, self.trigger, self.loop = switches
        self.timing, self.sequences = timing, sequences
        self.synced_to_1 = syncs[timing[0]] == "lane 1"
        if self.synced_to_1:  # its clock and what starts it; the step's length stays its own
            self.timing = [*lane1[:2], timing[2], *lane1[3:6], *timing[6:]]
        self.sync = syncs[self.timing[0]]
        # started by an arpeggio that does not run (or Lane 1 by itself): a bipolar one still needs its node, which says its middle
        self.still = self.sync == "lane 1" or (self.sync == "arp" and not arp)
        self.live = bool(self.on) and (not self.still or any(sequences[q][3] for q in selects))
        self.points = [None, None]  # Curve A's and B's, in the state: no scene holds them, so the first sequence with one has it
        for q in dict.fromkeys(selects):
            for ab in self._used(q):
                self.points[ab] = self.points[ab] or _curve(self._stored(q, ab))[1]

    def _stored(self, select, ab):
        return tuple(self.sequences[select][39 + 6 * ab:43 + 6 * ab])

    def _used(self, select):
        """The curves (0 A, 1 B) the sequence's steps take."""
        q = self.sequences[select]
        return sorted({t & 1 for t in q[23:24 + q[2]]})

    def rest(self):
        return 0.5 if self.on and self.sequences[self.select][3] else 0.0

    def _beats(self, select, fx):
        unit = {COMMON_UNIT: fx.unit, ARP_UNIT: fx.arp_unit}.get(self.timing[2], self.timing[2])
        return GRIDS[self.sequences[select][4] - 1], UNITS[unit]

    def _pair(self, select, fx):
        """The plugin's (Grid, Unit Multiply) for a step's length, the sequence's own grid first; None when it has none."""
        grid, unit = self._beats(select, fx)
        return next(((GRIDS.index(g), MULTIPLIERS.index(m)) for g in (grid, *GRIDS) for m in MULTIPLIERS if abs(g * m - grid * unit) < 1e-9), None)

    def settings(self, select=None, fx=None):
        """{parameter: value} for one of the sequences, all but the Switch."""
        select, fx = self.select if select is None else select, fx or self.fx
        t, q = self.timing, self.sequences[select]
        amplitude, smooth, length, polarity, _, loop_start = q[:6]
        if self.receives:
            amplitude, smooth = (min(127, max(0, v + d)) for v, d in ((amplitude, fx.amplitude), (smooth, fx.smooth)))
        if self.still:
            amplitude = 0
        pair, speed = self._pair(select, fx), 8 * t[1] / 127
        sync = {"off": 0, "beat": 2}.get(self.sync, 1)
        if sync and not pair:
            grid, unit = self._beats(select, fx)
            sync, speed = 0, self.tempo / 60 / (grid * unit)
        out = {LOOP: self.loop, SYNC: sync, SPEED: speed, GRID: (pair or (2, 3))[0], MULTIPLY: (pair or (2, 3))[1],
               KEY_RESET: (0, 2, 1)[t[3]],  # stored Off, Each-On, 1st-On; the plugin's Off, First, Each
               POLARITY: polarity, AMPLITUDE: amplitude / 127, SMOOTHING: smoothing(smooth), LENGTH: length + 1,
               LOOP_START: min(loop_start, length) + 1, DELAY: min(32, t[7]) if sync else 0, FADE_IN: min(32, t[9]) if sync else 0,
               VELOCITY_LOW: t[4], VELOCITY_HIGH: t[5]}
        for ab in (0, 1):
            kind, points, _ = _curve(self._stored(select, ab))
            out[CURVE_A + ab] = RAMP if kind == CUSTOM and points != self.points[ab] else kind
        out.update({VALUES + i: v / 127 for i, v in enumerate(q[7:23])})
        out.update({TYPES + i: v for i, v in enumerate(q[23:39])})
        return out

    def losses(self, select=None, fx=None, on=True):
        """[(parameter, why, value)] of what the node does not play as the reference does."""
        select, fx = self.select if select is None else select, fx or self.fx
        t, out = self.timing, []
        if not on and self.sequences[select][3]:
            out.append(("Lane Motion Seq Polarity", "a bipolar lane that the Master or Part switch stops: Oscairn's says 0, the reference's rests at "
                        "its middle (measured on a Part's lane with the Master)", 1))
        if self.still:
            return out
        if self.synced_to_1:
            out.append(("Lane Sync", "Lane 1: taken as Lane 1's own clock and start (not measured)", "lane 1"))
        if self.sync == "arp":
            out.append(("Lane Sync", "Arp: it follows the tempo from the note, not the arpeggio's measure", "arp"))
        if self.sync == "off":
            out += [(f"Lane {k} Time Length", "with Sync off Oscairn's Motion Sequencer has it in steps only: left out", t[i])
                    for k, i in (("Key On Delay", 6), ("Fade In", 8)) if t[i]]
        elif not self._pair(select, fx):
            out.append(("Lane Unit Multiply", "Oscairn's Motion Sequencer has no step this long: its speed at the stored tempo, which does not follow "
                        "the tempo", t[2]))
        if self.trigger:
            out.append(("Lane Trigger Receive", "the trigger button is not converted: the notes start the lane", 1))
        if t[4] > t[5]:
            out.append(("Lane Velocity Limit Low", "above the high limit: no note starts the lane", t[4]))
        for ab in self._used(select):
            stored = self._stored(select, ab)
            kind, points, measured = _curve(stored)
            if not measured:
                out.append((f"Step Curve {'AB'[ab]}", "the curve is not measured: taken as linear", ":".join(map(str, stored))))
            elif kind == CUSTOM and points != self.points[ab]:
                out.append((f"Step Curve {'AB'[ab]}", "a scene keeps no curve of its own, and another sequence has the node's: taken as linear",
                            ":".join(map(str, stored))))
        if self.receives:
            if fx.shape and any(any(self.sequences[select][43 + 6 * ab:45 + 6 * ab]) for ab in self._used(select)):
                out.append(("Motion Seq Pulse Shape", "it does not change the step curves", fx.shape))
            if fx.random:
                out.append(("Motion Seq Random", "Oscairn's Motion Sequencer has no Random", fx.random))
            if fx.swing and self.sync != "off":
                out.append(("Swing", "Oscairn's Motion Sequencer has no Swing", fx.swing))
        return out

    def state(self, on):
        """The node's state; `on`: whether the switches above the lane's own are."""
        body = b"".join(struct.pack(f"<B{len(p)}d", len(p), *p) for p in (points or () for points in self.points))
        return oscairn.NodeState(PLUGIN_ID, oscs_state(1, {SWITCH: int(on), **self.settings()}, body))


def common_switch(node_keys):
    """The targets of the switch for all lanes: with a Part's own, both on play (their offsets add on the one base)."""
    return [controls.target("parameter", 0.0, 1.0, base=1.0, node=k, param=SWITCH) for k in node_keys]


def lane_values(raw, name):
    """A block's values by their place."""
    return list(pfm.decode(raw, name).values())


def lanes(raw, prefix, names, syncs, tempo, fx, selects, arp=False):
    """The Lanes 1-4 of a Part or of the Performance (`prefix`: its blocks'), by their box source."""
    timing = [lane_values(x["l2"], prefix + ".lane2") for x in raw]
    return {LANES[i]: Lane(f"{names} {i + 1}", f"{prefix}.lane[{i + 1}]", lane_values(x["l1"], prefix + ".lane1"), timing[i],
                           [lane_values(s, prefix + ".laneseq") for s in x["seq"]], syncs, tempo, fx, selects, timing[0], arp)
            for i, x in enumerate(raw)}


def modulators(lanes, on, followers):
    """{box source: Modulator} of the lanes (`on`: whether the switches above their own are; a node says 0 with them off) with the `followers`'."""
    return {**{src: Modulator(x.label, x.rest() if on or not x.live else 0.0, x.live, x.rest()) for src, x in lanes.items()}, **followers}


def engine_part(p, param):
    """(the Part as its engine gets it, {box source there: the Part's}). An engine has an input for each motion sequence lane; the envelope
    followers it has none for go to those no box uses, which read a value alike (a knob's scale). A follower that finds none has its boxes
    switched off, or a bipolar one would rest at its lowest. `param`: the engine's parameter for a box source, or None."""
    boxes = [pfm.decode(raw, "part.ctrlbox") for raw in p["ctrlbox"]]
    mine = [b["Controller Set Source"] if b["Controller Set Switch"] and b["Controller Set Destination"] not in pcm.HOST else None for b in boxes]
    spare = [src for src in LANES if param(src) is not None and src not in mine]
    given = {}
    for src in mine:
        if src is not None and src >= FOLLOWERS[0] and src not in given:
            given[src] = src if param(src) is not None else spare.pop(0) if spare and src != MASTER_FOLLOWER else None
    raw = [raw if given.get(src, src) == src else pfm.encode({"Controller Set Switch": 0} if given[src] is None else
                                                             {"Controller Set Source": given[src]}, "part.ctrlbox", raw)
           for raw, src in zip(p["ctrlbox"], mine)]
    return {**p, "ctrlbox": raw} if given else p, {to: src for src, to in given.items() if to is not None}


def follower_state(gain, attack, release, level):
    """(the follower's state, its Gain in dB before the plugin's limits) from the stored values and the level of the part it follows."""
    db = (gain - 64) / 2 + (20 * math.log10(level) if level > 0 else -math.inf)
    held = min(24.0, max(-24.0, db))
    return oscairn.ParameterState(FOLLOWER_ID, f"1={held!r}\n2={float(ATTACK_MS[attack])!r}\n3={float(COMP_A_RELEASE_MS[release])!r}\n"), db


def node(key, name):
    """A lane's node: it hears notes, and sends a parameter-target lane alone."""
    return {**oscairn.node(key, name, PLUGIN_ID, VERSION, PLUGIN_FILE), "outputs": []}


def follower_node(key, name):
    """A follower's node: an effect that passes its sound unchanged."""
    return oscairn.effect_node(key, name, FOLLOWER_ID, FOLLOWER_VERSION, FOLLOWER_FILE)


def note_wire(key):
    """The wire that brings a lane in no part the notes."""
    wire = {**oscairn.wire("notes", 0, "input", key, False), "owner": "user"}
    del wire["part"]
    return wire


# The offsets fx() takes, as the Performance's blocks (common.msq and a scene), a Part's and its scenes name them.
COMMON_FX = tuple(f"Motion Seq {k} Performance Offset" for k in ("Amplitude", "Pulse Shape", "Smoothness", "Random"))
PART_FX = ("Motion Seq Amplitude", "Motion Seq Pulse Shape", "Motion Seq Smooth", "Motion Seq Random")
SCENE_FX = (*(f"Motion Seq {k} Part Offset" for k in ("Amplitude", "Pulse Shape", "Smoothness")), "Motion Seq Random")


def common_fx(random=0):
    """fx()'s `part` for the Common and Super Knob lanes, which have a random of their own and no other offset."""
    return 128, 64, 128, random


class Playing:
    """A lane's node in the Performance: what a scene moves on it. `scenes`: the Part's scene blocks, None for a Common or the Super Knob's lane,
    whose own offsets are `own` (common_fx)."""

    def __init__(self, key, section, lane, scenes=None, own=None):
        self.key, self.section, self.lane, self.scenes, self.own = key, section, lane, scenes, own

    def _fx(self, i, common):
        v = pfm.decode(self.scenes[i], "part.scene") if self.scenes else {"Swing": 128, "Arp Unit Multiply": 10}
        return fx([common[k] for k in COMMON_FX], self.own or [v[k] for k in SCENE_FX], v["Swing"] + common["Swing"] - 256, common["Unit Multiply"],
                  v["Arp Unit Multiply"])

    def scene_values(self, scenes):
        """{scene index: ({parameter: value}, its losses the Performance does not have)} for `scenes`: {index: (its common.scene2 values, whether it
        memorizes the motion sequences, whether it memorizes the Arp/MS FX values, its master switch)}. Only parameters some scene moves are written.
        shortcut: a scene that memorizes one of the two takes the Performance's own for the other, not what an earlier scene left."""
        out, own, losses = {}, self.lane.settings(), self.lane.losses()
        for i, (common, sequence, effects, on) in scenes.items():
            at = common["Scene Motion Seq Select"] if sequence else None, self._fx(i, common) if effects else None
            values = self.lane.settings(*at)
            out[i] = values if sequence else {k: values[k] for k in FX_PARAMS}, [x for x in self.lane.losses(*at, on or not sequence) if x not in losses]
        moved = {k for values, _ in out.values() for k, v in values.items() if v != own[k]}
        return {i: ({k: v for k, v in values.items() if k in moved}, lost) for i, (values, lost) in out.items()}
