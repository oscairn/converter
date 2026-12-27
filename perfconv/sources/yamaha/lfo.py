"""The Part LFO on the insertion effects' parameters -> Oscairn LFO (org.oscairn.lfo) nodes first in the part's chain, each the `source`
of a part control (Oscairn's docs/performance-format.md, "Part and Sound LFOs").

A Part has one LFO and three destination slots. The slots on an engine's destinations stay the engine's; those on Insertion A and B
Parameter 1-24 (LFO destinations 0-23 and 32-55) are the host's, and `engine_part` takes them out of what the engine gets. Measured on
the reference: a slot at depth d adds trunc(N x d / 128 x the wave) to the parameter's stored value, N the number of its values, whatever
the engine; two slots on one parameter add, and so does a controller box. That is the boxes' law (effects.boxes_offsets), so a slot is
a box of its control whose curve is the wave (`Source.points`).

The wave shapes, speeds and tempo speeds are the sample engine's laws (oscairn/sampler docs/acceptance.md (p)). What Oscairn LFO does
not have (delay, fades, a finite hold, one cycle only, random speed, restarting at the first key only) is reported, not imitated.
"""
import math

from . import controls, pfm
from ... import oscairn, pcm
from ...effects import Off
from ...report import APPROXIMATED, DROPPED, add

# Bundled with the host, found there by its ID: it is in no package repository, so its version is not looked up in one.
PLUGIN_ID, PLUGIN_FILE, VERSION = "org.oscairn.lfo", "oscairn-lfo.clap", "0.1.1"
RATE, SYNC, DIVISION, SHAPE, DEPTH, PHASE, RETRIGGER, POLARITY = range(1, 9)  # its parameters
LOWEST_HZ, HIGHEST_HZ = 0.01, 1357.0  # the ends of Rate
DIVISIONS = (16, 8, 4, 2, 1, 0.5, 0.25, 0.125)  # Synced rate's beats a cycle
TRIANGLE, SAW, SQUARE, SAMPLE_HOLD = 1, 2, 3, 4  # Shape

SPEED_BOX = DEPTH_BOX = 56  # controller box destinations: the speed's, and 56 + the slot (1-3) for its depth
BEATS = (0.25, 1 / 3, 0.375, 0.5, 2 / 3, 0.75, 1, 4 / 3, 1.5, 2, 8 / 3, 3, 4, 5, 6, 7, 8, 16, 32, 64)  # of tempo speeds 5-24
DUTY = {4: 1 / 4, 5: 1 / 3, 7: 2 / 3, 8: 3 / 4}  # the square waves but the even one (6)
USER_STEPS = (2, 3, 4, 6, 8, 12, 16)  # of User LFO Cycle


def hertz(speed):
    return {0: 0.0, 1: 0.00177}.get(speed) if speed < 2 else 2 ** (-4.26258 + 0.124591 * speed)


def rate(hz):
    """Rate's position for a frequency, held to its ends."""
    return math.log(min(HIGHEST_HZ, max(LOWEST_HZ, hz)) / LOWEST_HZ) / math.log(HIGHEST_HZ / LOWEST_HZ)


def _user(lfo):
    """The user wave as a function of the phase: its steps, held or ramping to the next by the slope (0 none, 1 rising, 2 falling, 3 all)."""
    n, slope = USER_STEPS[min(6, lfo["User LFO Cycle"])], lfo["User LFO Slope"]
    steps = [1.0 if v >= 127 else (v - 64) / 64 for v in (lfo[f"User LFO Step Value {k}"] for k in range(1, n + 1))]

    def at(p):
        k = min(n - 1, int(p * n))
        a, b = steps[k], steps[(k + 1) % n]
        return a + (b - a) * (p * n - k) if slope == 3 or (slope == 1 and b > a) or (slope == 2 and b < a) else a
    return at


def _wave(lfo):
    """(Shape, unipolar, phase it starts at, the wave's value at the control's position 0-1, whether Depth scales it) for the LFO Wave. A wave
    Oscairn LFO does not have is a curve over a saw (its phase) or a triangle, whose Depth would then move along the curve."""
    w = lfo["LFO Wave"]
    both, up = (lambda x: 2 * x - 1), (lambda x: x)
    if w in DUTY:
        return SAW, True, 0, lambda p: 1.0 if p < DUTY[w] else -1.0, False
    if w >= 12:
        return SAW, True, 0, _user(lfo), False
    return {0: (TRIANGLE, False, 0.25, both, True), 1: (TRIANGLE, True, 0, up, True), 2: (SAW, True, 0, up, True),
            3: (SAW, True, 0, lambda x: -x, True), 6: (SQUARE, False, 0, both, True),
            9: (TRIANGLE, False, 0.25, lambda x: min(1.0, max(-1.0, 2 * both(x))), False),  # trapezoid: a triangle cut at half its swing
            10: (SAMPLE_HOLD, False, 0, both, True), 11: (SAMPLE_HOLD, False, 0, both, True)}[w]


def _boxes(p):
    """[(destination, source)] of the Part's switched-on boxes that move something."""
    boxes = [pfm.decode(raw, "part.ctrlbox") for raw in p["ctrlbox"]]
    return [(b["Controller Set Destination"], b["Controller Set Source"]) for b in boxes
            if b["Controller Set Switch"] and b["Controller Set Ratio"] != 128]


def slots(p):
    """{slot 1-3: its controller box destination (1-48, effects.box_params')} of the Part's slots on an insertion's parameter that move it: at
    a depth, or with a box on the depth. A Drum Part's LFO has no destinations."""
    if p["engine"] == 1:
        return {}
    lfo, boxed = pfm.decode(p["lfo"], "part.lfo"), {dst for dst, _ in _boxes(p)}
    found = {n: lfo[f"LFO Destination {n}"] for n in (1, 2, 3) if lfo[f"LFO Depth {n}"] or DEPTH_BOX + n in boxed}
    return {n: d + 1 if d <= 23 else d - 32 + 25 for n, d in found.items() if d <= 23 or 32 <= d <= 55}


def engine_part(p, taken):
    """The Part as its engine gets it: the slots in `taken` at depth 0 and the boxes on their depths switched off."""
    if not taken:
        return p
    return {**p, "lfo": pfm.encode({f"LFO Depth {n}": 0 for n in taken}, "part.lfo", p["lfo"]),
            "ctrlbox": [pfm.encode({"Controller Set Switch": 0}, "part.ctrlbox", raw)
                        if pfm.decode(raw, "part.ctrlbox")["Controller Set Destination"] - DEPTH_BOX in taken else raw for raw in p["ctrlbox"]]}


class Source:
    """One LFO node and the control it moves. `slots`: [(effects.box_params destination, depth)]."""

    def __init__(self, label, name, state, value, points):
        self.label, self.name, self.state, self.value, self.points, self.slots = label, name, state, value, points, []


def _engine_curve(wave):
    """(control rest value, 128 curve points) for an engine's own Sound LFO param-target lane (OSCAIRN_PARAM_TARGET_MODULATE):
    Triangle+ (1) and Saw Up (2) emit 0..1 around 0; Saw Down (3) emits -1..0 around 1; bipolar waves emit -1..1 around 0.5."""
    if wave in (1, 2):
        return 0.0, [v / 127 for v in range(128)]
    if wave == 3:
        return 1.0, [v / 127 - 1.0 for v in range(128)]
    return 0.5, [2 * v / 127 - 1.0 for v in range(128)]


def convert(sec, p, p1, tempo, taken, fx_params, modulators=(), engine_lfo=False):
    """The Part's Sources for the slots in `taken` (`slots`); what they lose is reported. `fx_params` (effects.box_params with the slots'
    destinations) gets the boxes on the LFO's speed and on those slots' depths: a slot with such a box has a node of its own, whose Depth the
    box moves; the others share one. When `engine_lfo` is True (Oscairn FM 0.7.0+, oscairn/fm#53), shared slots are driven directly by the
    engine node's own Sound LFO param-target lane 0 (`state is None`), with no external Oscairn LFO node.
    `modulators`: the box sources that are lanes and envelope followers."""
    lfo, boxes = pfm.decode(p["lfo"], "part.lfo"), _boxes(p)
    shape, unipolar, phase, wave, scales = _wave(lfo)
    top = 1.0 if unipolar else 0.5  # Depth at which the control runs over 0-1
    beats = BEATS[max(5, lfo["LFO Tempo Speed"]) - 5] if p1.peek("LFO Tempo Sync") else None
    hz = tempo / 60 / beats if beats else hertz(lfo["LFO Speed"])
    state = {RATE: rate(hz), SYNC: int(beats in DIVISIONS), DIVISION: DIVISIONS.index(beats) if beats in DIVISIONS else 4, SHAPE: shape,
             DEPTH: top, PHASE: (phase + (0, 90, 120, 180, 240, 270)[lfo["LFO Phase"]] / 360) % 1,
             RETRIGGER: int(lfo["LFO Key On Reset"] != 0), POLARITY: int(unipolar)}
    points = [wave(v / 127) for v in range(128)]
    engine_value, engine_points = _engine_curve(lfo["LFO Wave"])
    out = {}
    for n, dst in taken.items():
        spec, depth, box = fx_params[dst], lfo[f"LFO Depth {n}"], DEPTH_BOX + n
        if isinstance(spec, str):  # no effect to move
            fx_params[box] = spec
            if not isinstance(spec, Off):
                add(sec, DROPPED, "part.lfo", f"LFO Destination {n}", f"{pcm.host_name(dst)}: {spec}", lfo[f"LFO Destination {n}"])
            continue
        moved = any(d == box and (src in controls.PHYSICAL or 0 <= src - controls.KNOB_FIRST < 8 or src in modulators) for d, src in boxes)
        fx_params[box] = ("Oscairn FM's Sound LFO lane does not scale per-slot depth" if engine_lfo
                          else "the wave is a curve over one of Oscairn LFO's, which its Depth does not scale")
        own = n if moved and scales else 0
        if scales:
            fx_params[box] = [(f"LFO {n}", DEPTH, 0.0, 1.0, False, lambda v: top * v / 127, depth, (0, 127))]
        if not (depth or own):
            continue
        if own not in out:
            if own == 0 and engine_lfo:
                out[0] = Source("Sound LFO", "Sound LFO", None, engine_value, engine_points)
            else:
                out[own] = Source(f"LFO {n}" if own else "LFO", f"Part LFO {n}" if own else "Part LFO",
                                  {**state, DEPTH: top * depth / 127} if own else state, 0.0 if unipolar else 0.5, points)
        out[own].slots.append((dst, 127 if own else depth))
    external = [s for s in out.values() if s.state is not None]
    if external:
        fx_params[SPEED_BOX] = Off("the LFO follows the tempo") if beats else [
            (s.label, RATE, 0.0, 1.0, False, lambda v: rate(hertz(v)), lfo["LFO Speed"], (0, 63)) for s in external]
        _report(sec, lfo, p1, beats, hz)
    return list(out.values())


def _report(sec, lfo, p1, beats, hz):
    def note(key, why):
        add(sec, APPROXIMATED, "part.lfo", key, f"{why} (on the insertion effects' parameters)", lfo[key] if key in lfo else p1.peek(key))
    if beats and beats not in DIVISIONS:
        note("LFO Tempo Speed", "Oscairn LFO has no such note length: its rate at the stored tempo, which does not follow the tempo")
    elif not beats and hz < LOWEST_HZ:
        note("LFO Speed", f"Oscairn LFO's slowest is {LOWEST_HZ} Hz")
    if not beats and lfo["Part LFO Random Speed Depth"]:
        note("Part LFO Random Speed Depth", "Oscairn LFO's speed does not vary")
    if lfo["LFO Wave"] == 11:
        note("LFO Wave", "S/H 2 rests at 0 on about half its cycles; Oscairn LFO's sample and hold does not")
    if lfo["LFO Key On Reset"] == 2:
        note("LFO Key On Reset", "1st-On: Oscairn LFO restarts at every note")
    if beats in DIVISIONS and lfo["LFO Key On Reset"]:
        note("LFO Tempo Speed", "while the transport plays, Oscairn LFO follows its beat, not the key")
    if lfo["LFO Delay Time"]:
        note("LFO Delay Time", "Oscairn LFO has no delay")
    if lfo["LFO Fade In Time"]:
        note("LFO Fade In Time", "Oscairn LFO has no fade-in")
    if lfo["LFO Hold Time"] < 127:
        note("LFO Hold Time", "Oscairn LFO runs for ever, with no fade-out")
    if p1.peek("LFO Loop Switch"):  # stored 1: off
        note("LFO Loop Switch", "one cycle only on the reference; Oscairn LFO repeats")


def node(key, name):
    """An LFO's node: it hears notes, and sends a parameter-target lane alone."""
    return {**oscairn.node(key, name, PLUGIN_ID, VERSION, PLUGIN_FILE), "outputs": []}
