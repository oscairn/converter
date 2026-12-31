"""Controller boxes, Assignable Knobs and the Super Knob -> Oscairn controls (RFC 0011's control
tree, docs/performance-format.md: `controls` and `assignments`, format 14).

The law, measured on the reference (a Part box from Assignable Knob 1, the knob stored at 0-1023,
ratios -128..+127): a box moves Part Volume by ratio x c(x), x being the source's position from 0 to 1
and c = 2x for a unipolar box and 2x - 1 for a bipolar one; the boxes on one destination add, and the
result stops at the destination's range. Destinations without a measured law are reported, not guessed. A preset curve other than the linear one (bank 0, type 0,
parameter 1 at 5) puts its value at x in place of x: the curves measured on the reference are the
sample engine's (perfconv/box_curves.json, tools/import_box_curves.py). Part Volume boxes take them
(measured: Standard at parameter 7, +48 from a knob stored at 406, plays as Part Volume 33 + 17, not
33 + 38). A curve not measured is taken as linear and reported (on the whole-sound comparison that was
much closer than leaving the box out). The boxes the engine holds itself (`handled`) are the engine's.

Oscairn sums controls the same way (RFC 0011's summing rule): each destination has a base, every
target on it adds an offset, and the sum is clamped. What a converted Performance holds:
- each box as a target of its source's control, on the destination: Part Volume as the part's level,
  through a table of the level at each source value (the Part Volume law on the volume the box gives);
- a box reaching further than a relative target can (half the range) as an absolute target,
  which offsets by its point less the base and so sums alike over the whole range;
- every box's effect at its source's stored or resting position already in the converted state
  and the part's level (the base plus every offset there), since controls are not applied when a
  Performance loads;
- each Part's Assignable Knobs used by its boxes as part controls at their stored positions, the
  Sound's own `knob:N` assignments; the mod wheel, aftertouch, breath, ribbon, foot controllers,
  foot switch and Assign Switches 1 and 2 as part controls at rest (switches off) with their
  physical assignments;
- the Performance's Assignable Knobs and the Super Knob as Performance controls driving the
  Parts' knobs (`common`). Measured on the reference: the Super Knob (CC 95) sets a linked common knob to
  Left + (Right - Left) x position, or through the Mid value (two lines, joined at the Mid Position when it is
  not Off: a table curve). A common box from an Assignable Knob into a Part knob sets the Part knob to the common knob's
  position whatever its ratio (0 and negative ones too), polarity and curve, replacing the stored one, and one from the mod wheel
  moves nothing (data/measurements/common-boxes-2026-12-23); nothing moves at load: the stored Super Knob, common knob
  and Part knob values all stay as stored. The Super Knob is the Performance's first control (devices lay those out in order);
  a common box into a Part knob whose boxes are not converted is reported;
- the Performance's boxes on a Reverb, Variation or Master Effect parameter (effects.system_box_params) and on the Reverb and Variation
  Return (the bus part's level): the insertion parameters' law below, and unlike the knob links they act at load (measured, the same folder);
- each box on an insertion effect's parameter (effects.box_params: the plugin parameters the type's mapping moves) and on a send
  as an absolute target whose 128-point table is the parameter's value or the send's level at each source value: the reference adds
  whole raw steps, the number of the parameter's values x ratio / 64 at the top (effects.boxes_offsets), and the type's own law then
  gives the plugin's value. Several boxes from one source are one table; from several sources they are relative targets
  that add, the same sum where the type's law is straight and reported where it is not. The Part LFO's slots on those parameters are
  boxes of a control that an LFO node moves (lfo.py), always relative targets. A box on a switch is a relative target too
  (docs/performance-format.md, "Controller boxes": start 0.5 and end 0.5 + ratio / 64 unipolar, 0.5 -+ ratio / 128 bipolar, the
  stored value as the base);
- the Ribbon Grid (Ribbon Grid Mode 5 step or 3 step): the ribbon in equal zones, each setting the grid's destination to its Step Value,
  as one absolute table target on it (grid_points). In Continuous mode the ribbon is the source of the boxes above and the grid's Part,
  destination and values do nothing (Yamaha's Operation Manual, "Ribbon Settings").
"""
import json
import math
import os
import re

from . import pfm
from .levels import pan
from ...effects import DAMPER_PARAM, Off, boxes_offsets, return_gain, send_gain as effects_send_gain
from ...report import APPROXIMATED, CONVERTED, DROPPED, Block, add

PART_VOLUME = 55  # box destination
RIBBON = 6  # box source
GRID_COMMON = 16  # Ribbon Grid Control Part: the Performance
GRID_ADDS = "a box moves it too: Oscairn adds the two (how the reference does is not measured)"
# Sources a part control stands for: physical control, name, resting position (None: unknown).
PHYSICAL = {1: ("wheel:2", "Mod Wheel", 0.0), 3: ("pedal:1", "Foot Controller 1", None),
            4: ("pedal:2", "Foot Controller 2", None), 5: ("footswitch:1", "Foot Switch", 0.0),
            6: ("strip:1", "Ribbon", 0.5),  # centred: resting at 0 broke the bipolar ribbon boxes of factory sounds
            2: ("aftertouch:1", "Aftertouch", 0.0), 7: ("breath:1", "Breath", 0.0),
            16: ("button:1", "Assign Switch 1", 0.0), 17: ("button:2", "Assign Switch 2", 0.0)}
KNOB_FIRST = 8  # sources 8-15: Assignable Knobs 1-8
MOD_WHEEL = 1
FOOT_SWITCH = 5
SUSTAIN_PEDAL = "footswitch:1"  # the control whose own function is the sustain pedal (CC 64) in the host's device profiles


def rest_position(src, p2):
    """Where a source is when a Performance loads (0-1): an Assignable Knob at its stored value,
    a physical control at rest; None when that is not known."""
    if KNOB_FIRST <= src < KNOB_FIRST + 8:
        return p2.peek(f"Assignable Knob {src - KNOB_FIRST + 1} Value") / 1023
    return PHYSICAL[src][2] if src in PHYSICAL else None


def offset(scale, ratio, x, bipolar):
    return scale * ratio * ((2 * x - 1) if bipolar else 2 * x)


def target(kind, start, end, relative=False, base=0.0, curve="linear", **where):
    t = {"kind": kind, **where, "start": start, "end": end, "curve": curve, "relative": relative, "base": base, "offIn": []}
    return t


def _clamp01(v):
    return min(1.0, max(0.0, v))


def summed_target(kind, base, lo_point, hi_point, curve="linear", **where):
    """A target adding, at its control's x, lo_point + (hi_point - lo_point) x curve(x) to the
    destination's base (fractions of its range): relative (around 0.5) when it reaches no more
    than half the range either way, else absolute (around the base), its points limited to the
    range."""
    if max(abs(lo_point), abs(hi_point)) <= 0.5:
        return target(kind, 0.5 + lo_point, 0.5 + hi_point, relative=True, base=base, curve=curve, **where)
    return target(kind, _clamp01(base + lo_point), _clamp01(base + hi_point), base=base, curve=curve, **where)


# The box curves measured on the reference: (type, parameter 1, parameter 2) -> the value (of 1024) at the wheel's 128 values.
_BOX_CURVES = {(t, p1, p2): y for t, p1, p2, y in
               json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "box_curves.json")))["curves"]}


def _wheel(v):
    """The sample engine's box source at wheel value v (core/measured.cpp boxSource): 8 a step to 64, then 512 / 63."""
    return 8.0 * v if v <= 64 else float(512 + (v - 64) * 512 // 63)


LINEAR_POINTS = [_wheel(v) / 1024 for v in range(128)]  # the box law's linear curve, which the host's "linear" is not


def _measured(curve):
    """A measured curve's 128 values (of 1024) at the wheel's values, or None."""
    bank, kind, p1, p2 = curve
    return _BOX_CURVES.get((kind, p1, p2 if kind == 2 else 0)) if bank == 0 else None


def curve_points(curve):
    """A box's curve as the points of a host table curve (2026-11-25: points[v] at controller value v), or None when it is
    not measured."""
    if tuple(curve[:3]) == (0, 0, 5):
        return LINEAR_POINTS
    y = _measured(curve)
    return None if y is None else [v / 1024 for v in y]


def table_at(points, x):
    """A table curve at x (0-1): its points spread evenly over 0..1, straight between."""
    u = min(1.0, max(0.0, x)) * (len(points) - 1)
    i = min(int(u), len(points) - 2)
    return points[i] + (points[i + 1] - points[i]) * (u - i)


def box_ends(ratio, bipolar):
    """A box's (start, end) on a relative target: the swing is ratio / 64 of the range (+127 read as +128, as the engines
    do), unipolar from the base, bipolar around it."""
    swing = (128 if ratio == 127 else ratio) / 64
    return (0.5 - swing / 2, 0.5 + swing / 2) if bipolar else (0.5, 0.5 + swing)


def source_reason(src):
    """Why no control stands for a box's source."""
    if 18 <= src <= 21:
        return "a motion sequence lane: this Part or this version of its engine takes none"
    if src == 39:
        return "the Master's envelope follower: Oscairn has none"
    if 22 <= src <= 38:
        return "an envelope follower: this Part or its engine has no input free for it"
    return "no Oscairn control stands for this source"


def rests_at_nothing(modulator, bipolar, curve):
    """Whether a box's source is a lane or follower that never moves (motion.Modulator) and the box adds nothing at its 0."""
    return bool(modulator) and not (modulator.live or modulator.rest or bipolar) and not (box_curve(curve) or float)(0.0)


def box_curve(curve):
    """A box's curve (bank, type, parameter 1, parameter 2) as a function of the source's position x (0-1) to the value
    that takes x's place in the box law (1 at the top; negative for the falling types), or None when it is not measured.
    As the sample engine reads it (core/measured.cpp boxCurveAt): the source at round(1023 x) (1024 at the top), straight
    between the wheel's values."""
    if tuple(curve[:3]) == (0, 0, 5):
        return lambda x: x
    y = _measured(curve)
    if y is None:
        return None

    def at(x):
        c = 1024.0 if x >= 1 else float(round(1023 * max(0.0, x)))
        v = max(0, min(126, int(c * 0.125 if c <= 512 else 64 + (c - 512) * 63 / 512)))
        if v < 126 and c >= _wheel(v + 1):
            v += 1
        u = max(0.0, min(1.0, (c - _wheel(v)) / (_wheel(v + 1) - _wheel(v))))
        return (y[v] + (y[v + 1] - y[v]) * u) / 1024
    return at


def by_control(boxes):
    """[(control or source, its boxes)] of boxes (control, position at rest, ratio, bipolar, curve, points, label)."""
    out = {}
    for box in boxes:
        out.setdefault(box[0] if isinstance(box[0], int) else id(box[0]), (box[0], []))[1].append(box)
    return list(out.values())


def moved_by(span, boxes):
    """The raw steps the boxes of one control add at each of their curves' points."""
    return boxes_offsets(span, [(ratio, bipolar, points) for _, _, ratio, bipolar, _, points, _ in boxes])


def moved_at_rest(span, boxes):
    """The raw steps the boxes add with their sources at rest (512 of 1023 is the middle: measured)."""
    return boxes_offsets(span, [(ratio, bipolar, [cv(x)]) for _, x, ratio, bipolar, cv, _, _ in boxes])[0]


def table_target(kind, base, values, **where):
    """An absolute target setting its destination to values[v] (fractions of its range) at controller value v."""
    lo, hi = min(values), max(values)
    return target(kind, lo, hi, base=base, curve={"kind": "table", "points": [(v - lo) / (hi - lo) if hi > lo else 0.0 for v in values]}, **where)


def _added(effect, param, base, moved):
    """The relative target adding moved[v] (a fraction of the parameter's range) at the control's point v; None when it adds nothing."""
    most = min(2.5, max(map(abs, moved)))  # what a relative target can add
    return ("effect", effect, param, base, 0.5, 0.5 + most, [max(-1.0, min(1.0, d / most)) for d in moved]) if most else None


def effect_targets(spec, boxes):
    """([(control, its target on the parameter: ("effect-table" or "effect", ...))], whether the sum of them is the reference's) for the
    boxes on one effect parameter. `spec`: effects.box_params' (one of its list)."""
    effect, param, lo, hi, _, law, stored, span = spec
    groups = by_control(boxes)

    def norm(v):
        return _clamp01((law(v) - lo) / (hi - lo))
    switch = span[1] - span[0] == 1 and (norm(span[0]), norm(span[1])) == (0.0, 1.0)
    an_lfo = len(groups) == 1 and isinstance(groups[0][0], dict) and "source" in groups[0][0]
    if an_lfo or len(groups) == 1 and param != DAMPER_PARAM and (len(boxes) > 1 or not switch):
        moved = moved_by(span, boxes)
        at = {d: norm(min(span[1], max(span[0], stored + d))) for d in set(moved)}
        if an_lfo:
            t = _added(effect, param, norm(stored), [at[d] - norm(stored) for d in moved])
            return [(groups[0][0], t)] if t else [], True
        return [(groups[0][0], ("effect-table", effect, param, norm(stored), [at[d] for d in moved]))], True
    if len(boxes) == 1:  # relative: a switch turns at the same point, and a box and the sustain pedal (on Damper Resonance) add
        control, _, ratio, bipolar, _, points, _ = boxes[0]
        return [(control, ("effect", effect, param, norm(stored), *box_ends(ratio, bipolar), points))], True
    first, reach, size = norm(span[0]), norm(span[1]) - norm(span[0]), span[1] - span[0]
    straight = all(abs(norm(v) - first - reach * (v - span[0]) / size) < 0.002 for v in range(span[0], span[1] + 1, max(1, size // 64)))
    out = []
    for control, own in groups:
        if t := _added(effect, param, norm(stored), [d * reach / size for d in moved_by(span, own)]):
            out.append((control, t))
    return out, straight


def ribbon_grid(ctrl):
    """(Control Part: 0-15, or GRID_COMMON, destination, its step values from the left) of the Ribbon Grid, or None when it moves nothing.
    `ctrl`: the common.ctrl block's values."""
    dst, count = ctrl["Ribbon Grid Control Destination"], {1: 5, 2: 3}.get(ctrl["Ribbon Grid Mode"])
    return (ctrl["Ribbon Grid Control Part"], dst, [ctrl[f"Ribbon Grid Step Value {n}"] for n in range(1, count + 1)]) if count and dst else None


def grid_points(steps, value):
    """A table curve's 128 points over the ribbon: value(the step value) in each of its equal zones."""
    return [value(steps[v * len(steps) // 128]) for v in range(128)]


def grid_rest(steps, stored):
    """The ribbon position whose step is the stored value (the middle one of them), or the middle: a Performance loads with the stored value."""
    at = [(i + 0.5) / len(steps) for i, v in enumerate(steps) if v == stored]
    return min(at, key=lambda x: abs(x - 0.5), default=0.5)


def grid_effect(spec, steps):
    """The ribbon grid's target on an effect parameter, as effect_targets gives them. `spec`: as there."""
    effect, param, lo, hi, _, law, stored, span = spec

    def norm(v):
        return _clamp01((law(min(span[1], max(span[0], v))) - lo) / (hi - lo))
    return "effect-table", effect, param, norm(stored), grid_points(steps, norm)


def effect_target(t, node):
    """effect_targets' target as the document's, on `node`."""
    if t[0] == "effect-table":  # an absolute target whose table is the parameter's value (0-1) at each point
        _, _, param, base, points = t
        return target("parameter", 0.0, 1.0, base=base, curve={"kind": "table", "points": points}, node=node, param=param)
    _, _, param, base, start, end, points = t
    return target("parameter", start, end, relative=True, base=base, curve={"kind": "table", "points": points}, node=node, param=param)


def rest_values(rests, spec, boxes):
    """Notes in `rests` {(effect, parameter ID): ...} the parameter's value with its boxes' sources at rest."""
    effect, param, lo, hi, stepped, law, stored, span = spec
    if off := moved_at_rest(span, boxes):
        rests.setdefault((effect, param), (lo, hi, stepped, law(stored), []))[-1].append(law(min(span[1], max(span[0], stored + off))))


def rest_state(rests, effect, text, patch=None):
    """An effect's state (effects.state, or an SDK state) with its boxes' offsets at their sources' rest positions (controls are not
    applied when a Performance loads): a stepped parameter rounded as the host rounds it. `patch`: more values of an SDK state."""
    out = dict(patch or {})
    for (name, param), (lo, hi, stepped, stored, values) in rests.items():
        if name == effect:  # one Parameter's boxes give its value; two Parameters on one plugin parameter add their changes
            v = min(hi, max(lo, values[0] if len(values) == 1 else stored + sum(v - stored for v in values)))
            out[param] = float(math.floor(v + 0.5) if stepped else v)
    if isinstance(text, bytes):
        from ...effects import oscs_patch
        return oscs_patch(text, out)
    for param, v in out.items():
        text = re.sub(rf"^{param}=.*$", f"{param}={v!r}", text, flags=re.M)
    return text


class Part:
    """One Part's boxes. `level_of(volume)`: the part's level at a Part Volume."""

    def __init__(self, section, boxes, p2, level_of, handled=(), fx_params=None, sends=None, lfos=(), modulators=None):
        """`handled`: the (source, destination) pairs whose boxes the engine takes itself. `fx_params`: effects.box_params, the
        insertion parameters' destinations, whose boxes become targets on that effect's node (or are dropped with its reason).
        `lfos`: lfo.convert's Sources, a control each; `self.lfos` keeps those that move something.
        `modulators`: motion.modulators, the lanes and envelope followers by box source, a control each that some box moves something with.
        `sends`: {50 or 51: (bus kind, whether its effect is built, None when it is switched off)} for the Part Reverb and
        Variation Send, whose boxes become send targets on the part's own control (the bus is named by its kind until the
        buses exist)."""
        self.section, self.p2, self.level_of, self.modulators = section, p2, level_of, modulators or {}
        fx_params = fx_params or {}
        self.fx_rest = {}  # rest_values: the insertion parameters its boxes move
        self.fx_rest_values = {}  # binary-state effect -> {parameter ID: its value with its boxes at rest}
        self.volume = p2.peek("Volume")
        self.controls = {}  # source -> control
        self.send_kinds = set()  # the buses its boxes reach
        self.send_rest = {}  # bus kind -> the boxes' summed offset at rest on the send's stored value
        fx_boxes, send_boxes = {}, {}  # destination -> its boxes, as by_control takes them
        sends = sends or {}
        self.assignments = []  # (physical, source)
        # the source's mod wheel also reaches something the engine plays itself (a box it takes, or one dropped for an engine
        # destination): its wheel assignment then passes CC 1 on to the engine
        self.wheel_engine = False
        self.pedal = False  # the sustain pedal also moves an effect (pedal_target)
        from . import lfo
        from ... import pcm  # here: pcm imports awm2, which imports this module
        self.level = level_of(self.volume)  # with the boxes at rest
        volume_boxes = []
        for s in lfos:  # a slot is a box whose curve is the wave, resting at nothing; its ratio / 64 of the values at the top is depth / 128
            c = self.controls[s.label] = {"name": s.name, "value": s.value, "targets": [], "source": s.label}
            for dst, depth in s.slots:
                fx_boxes.setdefault(dst, []).append((c, 0.0, depth / 2, False, lambda x: 0.0, s.points, "part.lfo"))
        for k, raw in enumerate(boxes):
            b = Block(section, "part.ctrlbox", raw, f"part.ctrlbox[{k + 1}]")
            if not b["Controller Set Switch"]:
                for key in b.values:
                    b.skip(key)
                continue
            src, dst, bipolar, ratio = (b["Controller Set Source"], b["Controller Set Destination"],
                                        bool(b["Controller Set Polarity"]), b["Controller Set Ratio"] - 128)
            curve = (b["Controller Set Curve Bank"], b["Controller Set Curve Type"], b.peek("Controller Set Curve Parameter 1"),
                     b.peek("Controller Set Curve Parameter 2"))
            b.skip("Controller Set Curve Parameter 1")
            b.skip("Controller Set Curve Parameter 2")
            if (src, dst) in handled:  # the engine takes this box itself
                self.wheel_engine |= src == MOD_WHEEL
                add(section, CONVERTED, b.label, "box")
                if dst != lfo.SPEED_BOX or dst not in fx_params:  # the LFO nodes' speed is the box's too
                    continue
            if ratio == 0 or rests_at_nothing(self.modulators.get(src), bipolar, curve):  # moves nothing (each law above is times the ratio)
                add(section, CONVERTED, b.label, "box")
                continue
            if dst in fx_params:
                if isinstance(fx_params[dst], Off):
                    add(section, CONVERTED, b.label, "box")
                    continue
                if isinstance(fx_params[dst], str):
                    add(section, DROPPED, b.label, "Controller Set Destination", f"{pcm.host_name(dst)}: {fx_params[dst]}", dst)
                    continue
                control, x = self._source(src, b)
                if control is None:
                    add(section, DROPPED, b.label, "Controller Set Source", source_reason(src), src)
                    continue
                if fx_params[dst][0] == "vcm-speed":  # the VCM Rotary's Speed Control: Speed and Stop as tables
                    _, effect, stored = fx_params[dst]
                    from ...effects import vcm_speed_states
                    points = self._points(curve, b)
                    states = vcm_speed_states(stored, ratio, bipolar, points)
                    add(section, CONVERTED, b.label, "box")
                    for pid, on in ((24, 2), (25, 1)):
                        at = [1.0 if v == on else 0.0 for v in states]
                        control["targets"].append(("effect-table", effect, pid, at[0], at))
                    if x is not None:
                        at = vcm_speed_states(stored, ratio, bipolar, [table_at(points, x)])[0]
                        self._rest_state(effect, {24: 1.0 if at == 2 else 0.0, 25: 1.0 if at == 1 else 0.0, 2: (1.0, 0.0, 2.0)[at]})
                    continue
                if fx_params[dst][0] == "vcm-param":  # another VCM Rotary parameter: its value as a table
                    _, effect, n, raw = fx_params[dst]
                    from ...effects import VCM_BOX_PARAMS, vcm_boxed
                    pid, lo, hi, law = VCM_BOX_PARAMS[n]
                    points = self._points(curve, b)
                    norm = lambda v: min(1.0, max(0.0, (law(v) - lo) / (hi - lo)))  # noqa: E731
                    add(section, CONVERTED, b.label, "box")
                    if any(t[0] == "effect-table" and t[1] == effect and t[2] == pid for c in self.controls.values() for t in c["targets"]):
                        add(section, APPROXIMATED, b.label, "Controller Set Destination", f"{pcm.host_name(dst)}: another box moves it "
                            "too; each control sets it on its own (how the reference adds two is not measured)", dst)
                    at = [norm(v) for v in vcm_boxed(n, raw[n - 1], ratio, bipolar, points)]
                    control["targets"].append(("effect-table", effect, pid, at[0], at))
                    if x is not None:
                        self._rest_state(effect, {pid: min(hi, max(lo, law(vcm_boxed(n, raw[n - 1], ratio, bipolar, [table_at(points, x)])[0])))})
                    continue
                fx_boxes.setdefault(dst, []).append((control, x, ratio, bipolar, box_curve(curve) or float, self._points(curve, b), b.label))
                add(section, CONVERTED, b.label, "box")
                continue
            if 151 <= dst <= 222:
                add(section, DROPPED, b.label, "Controller Set Destination", f"{pcm.host_name(dst)}: a system effect's parameter "
                    "(the host's controller boxes are written for insertion parameters and sends only)", dst)
                continue
            if dst in sends and sends[dst][1] is None:  # the effect is switched off: the send moves nothing on the reference either
                add(section, CONVERTED, b.label, "box")
                continue
            if dst in (50, 51) and dst not in sends:
                add(section, DROPPED, b.label, "Controller Set Destination", "the system effects are not converted", dst)
                continue
            if dst in sends and not sends[dst][1]:  # no bus is written for it: no send and no target
                add(section, DROPPED, b.label, "Controller Set Destination",
                    f"the {sends[dst][0].capitalize()} type is not built yet, so it works once the effect exists", dst)
                continue
            if dst != PART_VOLUME and dst not in sends:
                self.wheel_engine |= src == MOD_WHEEL and dst not in pcm.HOST
                if src >= 18 and dst not in pcm.HOST:  # a box the engine would play: motion.engine_part found no input for its source
                    add(section, DROPPED, b.label, "Controller Set Source", source_reason(src), src)
                    continue
                add(section, DROPPED, b.label, "Controller Set Destination", "no measured law for this destination yet", dst)
                continue
            control, x = self._source(src, b)
            if control is None:
                add(section, DROPPED, b.label, "Controller Set Source", source_reason(src), src)
                continue
            if dst == PART_VOLUME and box_curve(curve) is None:
                add(section, APPROXIMATED, b.label, "Controller Set Curve Type", "the curve is not measured: taken as linear", ":".join(map(str, curve)))
            add(section, CONVERTED, b.label, "box")
            if dst in sends:
                send_boxes.setdefault(dst, []).append((control, x, ratio, bipolar, box_curve(curve) or float, self._points(curve, b), b.label))
                continue
            volume_boxes.append((control, x, ratio, bipolar, box_curve(curve) or (lambda t: t)))
        for dst, on in fx_boxes.items():
            straight = True
            for spec in fx_params[dst]:
                targets, same = effect_targets(spec, on)
                straight &= same
                for control, t in targets:
                    control["targets"].append(t)
                rest_values(self.fx_rest, spec, on)
            if not straight:
                add(section, APPROXIMATED, on[-1][-1], "Controller Set Destination", f"{pcm.host_name(dst)}: several controllers move it: "
                    "Oscairn adds them on the plugin parameter's scale, the reference on its own", dst)
        for dst, on in send_boxes.items():
            kind, groups = sends[dst][0], by_control(on)
            self.send_kinds.add(kind)
            for control, own in groups:
                control["targets"].append(("send", kind, moved_by((0, 127), own)))
            self.send_rest[kind] = moved_at_rest((0, 127), on)
            if len(groups) > 1:
                add(section, APPROXIMATED, on[-1][-1], "Controller Set Destination", "several controllers move the send: Oscairn adds their "
                    "levels, the reference their values", dst)
        waved = {t[1:3] for s in lfos for t in self.controls[s.label]["targets"]}
        for c in self.controls.values():  # another Parameter's box on a plugin parameter an LFO moves adds to it: relative, as the LFO's
            c["targets"] = [t for t in (_added(*t[1:4], [v - t[3] for v in t[4]]) if t[0] == "effect-table" and t[1:3] in waved else t
                                        for t in c["targets"]) if t]
        self.lfos = [s for s in lfos if self.controls[s.label]["targets"]]
        for s in lfos:
            if s not in self.lfos:  # too shallow for one step
                del self.controls[s.label]
        self._volume(volume_boxes)

    def sends(self, sends, raw):
        """The part's [(bus kind, level)] with a level 0 send for every bus its boxes reach (a target needs one of the part's
        sends) and the boxes' offsets at rest added; the levels without them are kept as the targets' bases. `raw`: {bus kind:
        (the send's stored value, the part's dry level and pan gain, its keys' share (effects.key_share))}: the
        boxes move the stored value and the send law then gives the level, so the offsets at rest go through it."""
        self.send_base = dict(sends)
        self.send_raw = raw
        if not self.send_kinds:
            return sends
        for kind in sorted(self.send_kinds):  # a set of strings: its own order changes with Python's hash seed
            self.send_base.setdefault(kind, 0.0)
        return [(k, self._send_level(k, self.send_rest.get(k, 0)) if k in self.send_kinds else g) for k, g in self.send_base.items()]

    def _send_level(self, kind, offset):
        """The send's level (gain after the fader) with a box offset on its stored value."""
        v, dry_pan, share = self.send_raw.get(kind, (0, 1.0, 1.0))
        return _clamp01(effects_send_gain(min(127, max(0, v + offset))) * share / dry_pan)

    def _points(self, curve, b):
        """The table points of a box's curve; the linear curve's, reported, when it is not measured."""
        points = curve_points(curve)
        if points is None:
            add(self.section, APPROXIMATED, b.label, "Controller Set Curve Type", "the curve is not measured: taken as linear",
                ":".join(map(str, curve)))
        return points or LINEAR_POINTS

    def _rest_state(self, effect, values):
        """Parameters of a binary-state effect (the VCM Rotary) to write at their boxes' rest positions."""
        self.fx_rest_values.setdefault(effect, {}).update(values)

    def effect_state(self, effect, text):
        """An insertion's state with its boxes at rest (rest_state)."""
        return rest_state(self.fx_rest, effect, text, self.fx_rest_values.get(effect))

    def _source(self, src, b):
        """(control, resting position) for a source, or (None, None)."""
        if KNOB_FIRST <= src < KNOB_FIRST + 8:
            n = src - KNOB_FIRST + 1
            stored = self.p2.peek(f"Assignable Knob {n} Value")
            key = f"knob:{n}"
            if key not in self.controls:
                self.controls[key] = {"name": f"Assign {n}", "value": stored / 1023, "targets": []}
                self.assignments.append((key, key))
            return self.controls[key], stored / 1023
        if src in PHYSICAL:
            physical, name, rest = PHYSICAL[src]
            if physical not in self.controls:
                self.controls[physical] = {"name": name, "value": rest if rest is not None else 0.0, "targets": []}
                self.assignments.append((physical, physical))
            if rest is None:
                add(self.section, APPROXIMATED, b.label, "Controller Set Source", "its resting position is not known: taken as 0", src)
                return self.controls[physical], 0.0
            return self.controls[physical], rest
        if src in self.modulators:
            m = self.modulators[src]
            return self.controls.setdefault(m.label, {"name": m.label, "value": m.value if m.live else m.rest, "targets": [], **({"source": m.label} if m.live else {})}), m.rest
        return None, None

    def engine_target(self, src, param):
        """The source (an Assignable Knob, the ribbon, an Assign Switch, a lane or a follower) driving the engine's own parameter `param`, 0..1
        its whole travel."""
        control, _ = self._source(src, None)
        if ("switch", param) not in control["targets"]:
            control["targets"].append(("switch", param))

    def pedal_target(self, effect, stored):
        """The sustain pedal moving a Damper Resonance insertion's Damper, which plays `stored` with the pedal up. Measured: the
        reference adds CC 64 to the stored Damper Control, up to 127. So a relative target over the whole range, which the host
        adds to the base and limits; the assignment passes, so the pedal still holds the notes."""
        fresh = SUSTAIN_PEDAL not in self.controls
        control, _ = self._source(FOOT_SWITCH, None)
        if fresh:
            control["name"] = "Sustain Pedal"
        self.pedal = True
        if (effect, DAMPER_PARAM) in self.fx_rest:
            add(self.section, APPROXIMATED, "part.ctrlbox", "Damper Control", "a box moves it beside the sustain pedal: Oscairn adds the two "
                "(how the reference does is not measured)")
        control["targets"].append(("effect", effect, DAMPER_PARAM, min(127, max(0, stored)) / 127, 0.5, 1.5, [0.0, 1.0]))

    def ribbon_grid(self, dst, steps, fx_params, sends):
        """The Ribbon Grid on this Part: its targets on the ribbon's control, or the reason `dst` has none. `fx_params` and `sends` as for
        the boxes."""
        spec, stored = fx_params.get(dst), None
        if isinstance(spec, Off) or (dst in sends and sends[dst][1] is None):
            return None  # the effect is switched off: nothing to move on the reference either
        if isinstance(spec, str):
            return spec
        if dst in sends:
            kind, built = sends[dst]
            if not built:
                return f"the {kind.capitalize()} type is not built yet, so it works once the effect exists"
            stored = self.p2.peek(f"{kind.capitalize()} Send")
            self.send_kinds.add(kind)
            targets = [("send", kind, grid_points(steps, lambda v: v - stored))]
        elif dst == PART_VOLUME:
            stored = self.p2.peek("Volume")
            base = self.level_of(stored)
            added = grid_points(steps, lambda v: self.level_of(min(127, max(0, v))) - base)
            lo, hi = min(added), max(added)
            points = [(a - lo) / (hi - lo) if hi > lo else 0.0 for a in added]
            targets = [("level", base, lo, hi, {"kind": "table", "points": points})]
        elif not spec:
            return "no Oscairn parameter takes this destination's step values yet"
        elif spec[0] == "vcm-speed":  # Speed and Stop, as a box's
            _, effect, stored = spec
            targets = [("effect-table", effect, pid, float(stored == on), grid_points(steps, lambda v, on=on: float(v == on))) for pid, on in ((24, 2), (25, 1))]
        elif spec[0] == "vcm-param":
            from ...effects import VCM_BOX_PARAMS, VCM_PARAM_SPAN
            _, effect, n, raw = spec
            pid, lo, hi, law = VCM_BOX_PARAMS[n]
            stored = raw[n - 1]
            targets = [grid_effect((effect, pid, lo, hi, False, law, stored, VCM_PARAM_SPAN[n]), steps)]
        else:
            stored = spec[0][6]
            targets = [grid_effect(s, steps) for s in spec]

        def moves(t):  # what a target is on
            return t[:3] if t[0] == "effect-table" else ("effect-table", *t[1:3]) if t[0] == "effect" else t[:2] if t[0] == "send" else t[:1]
        on = {moves(t) for t in targets}
        if any(moves(t) in on for c in self.controls.values() for t in c["targets"]):
            add(self.section, APPROXIMATED, "common.ctrl", "Ribbon Grid Control Destination", GRID_ADDS, dst)
        if PHYSICAL[RIBBON][0] in self.controls:
            add(self.section, APPROXIMATED, "common.ctrl", "Ribbon Grid Mode", "in a step mode the reference's ribbon leaves its controller boxes "
                "alone; Oscairn's moves them too", len(steps))
        control, _ = self._source(RIBBON, None)
        if not control["targets"]:
            control["value"] = grid_rest(steps, stored)
        control["targets"] += targets
        return None

    def _volume(self, boxes):
        """Part Volume boxes: a part level target each, adding the level the box adds on the
        reference at the stored Part Volume (the base); the level at rest is the base plus each
        box's offset at its source's position."""
        if not boxes:
            return
        v0 = self.volume
        base = self.level_of(v0)
        self.volume = min(127, max(0, round(v0 + sum(offset(1.0, r, cv(x), bi) for _, x, r, bi, cv in boxes))))
        groups = {}
        for control, x, *box in boxes:
            groups.setdefault(id(control), (control, x, []))[2].append(box)
        if len(groups) > 1:
            add(self.section, APPROXIMATED, "part.ctrlbox", "Part Volume",
                "several controllers move it: Oscairn adds their levels, the reference their volumes", len(groups))
        level = base
        for control, x, own in groups.values():
            added = [self.level_of(min(127, max(0, round(v0 + sum(offset(1.0, r, cv(v / 127), bi) for r, bi, cv in own))))) - base
                     for v in range(128)]  # the level these boxes add at each controller value
            lo, hi = min(added), max(added)
            points = [(a - lo) / (hi - lo) if hi > lo else 0.0 for a in added]
            control["targets"].append(("level", base, lo, hi, {"kind": "table", "points": points}))
            level += table_at(added, x)  # as Oscairn adds it, so moving a control continues from here
        self.level = _clamp01(level)

    def documents(self, node, part_id, first_id, effects=None):
        """(Performance controls, Performance assignments, Sound controls, Sound assignments,
        {source: Performance control ID}). `node`: (Performance node key, Sound node key);
        `effects`: {effect name, or an LFO's, a lane's or a follower's: (Performance node key, Sound node key)}. One with no Sound node is
        outside the Part (another Part's follower), so its control is the Performance's, and the Sound goes without."""
        pcs, pas, scs, sas, ids = [], [], [], [], {}
        for i, (src, c) in enumerate(self.controls.items()):
            pid, sid = first_id + i, i + 1
            ids[src] = pid
            pt, st = [], []
            for t in c["targets"]:
                if t[0] == "switch":
                    pt.append(target("parameter", 0.0, 1.0, node=node[0], param=t[1]))
                    st.append({**pt[-1], "node": node[1]})
                elif t[0] in ("effect-table", "effect"):
                    if not effects or t[1] not in effects:
                        continue  # the effect was left out (off, or not converted)
                    pt.append(effect_target(t, effects[t[1]][0]))
                    st.append({**pt[-1], "node": effects[t[1]][1]})
                elif t[0] == "send":
                    _, kind, offsets = t
                    v, dry_pan, share = self.send_raw.get(kind, (0, 1.0, 1.0))
                    if share > 1 and effects_send_gain(min(127, max(0, v + max(offsets)))) * share / dry_pan > 1.001:
                        add(self.section, APPROXIMATED, "part.ctrlbox", "Controller Set Destination", f"the {kind.capitalize()} bus' own gain "
                            "is on this send, as a box moves its return: Oscairn's controls stop at 0 dB", round(share, 3))
                    # an absolute target: its curve is the send law over the box's travel (a table of the level at each controller value)
                    pt.append(table_target("sendLevel", self.send_base[kind], [self._send_level(kind, d) for d in offsets], part=part_id, bus=kind))
                else:
                    _, base, lo, hi, curve = t
                    pt.append(summed_target("partLevel", base, lo, hi, curve=curve, part=part_id))
            keys = (effects or {}).get(c.get("source"), (None, None))
            pc, sc = ({"source": {"node": k, "lane": 0}} if "source" in c else {} for k in keys)
            outside = "source" in c and keys[1] is None
            pcs.append({"id": pid, "part": 0 if outside else part_id, "name": c["name"], "value": c["value"], **pc, "targets": pt})
            if outside:
                add(self.section, APPROXIMATED, "part.ctrlbox", "Controller Set Source", f"{c['name']} follows another part: the Performance has its "
                    "boxes, the Part's own Sound does not")
                continue
            scs.append({"id": sid, "part": 0, "name": c["name"], "value": c["value"], **sc, "targets": st})
        for physical, src in self.assignments:
            passes = {"passes": True} if (physical == "wheel:2" and self.wheel_engine) or (physical == SUSTAIN_PEDAL and self.pedal) else {}
            pas.append({"control": physical, "kind": "control", "id": ids[src], "part": part_id, **passes})
            sas.append({"control": physical, "kind": "control", "id": list(self.controls).index(src) + 1, **passes})
        return pcs, pas, scs, sas, ids


PART_KNOB_FIRST = 226  # common box destinations 226-353: Part 1-16 Assignable Knob 1-8


RETURNS = {358: ("variation", "Variation"), 359: ("reverb", "Reverb")}  # common box destinations: the returns


def boxed_returns(c):
    """The buses ("variation"/"reverb") whose return a switched-on box of the Performance or its Ribbon Grid moves."""
    grid = ribbon_grid(pfm.decode(c["ctrl"], "common.ctrl"))
    boxes = [pfm.decode(raw, "common.ctrlbox") for raw in c["ctrlbox"]]
    return {RETURNS[b["Controller Set Destination"]][0] for b in boxes
            if b["Controller Set Switch"] and b["Controller Set Ratio"] != 128 and b["Controller Set Destination"] in RETURNS} | \
        ({RETURNS[grid[1]][0]} if grid and grid[0] == GRID_COMMON and grid[1] in RETURNS else set())


def _used_knobs(p):
    """The Assignable Knobs (1-8) that move something in a Part of the file: those its switched-on boxes have, while it is on."""
    if p["engine"] == 255 or not pfm.decode(p["p1"], "part.p1")["Part Switch"]:
        return set()
    return {b["Controller Set Source"] - KNOB_FIRST + 1 for b in (pfm.decode(raw, "part.ctrlbox") for raw in p["ctrlbox"])
            if b["Controller Set Switch"] and b["Controller Set Ratio"] != 128}


def _system_targets(section, c2, boxes, fx, fx_params, own):
    """The Performance's boxes {destination: [as by_control takes them]} on system effects and returns: their targets into `own` {source:
    [target]}, naming the effect (its node's) or the bus until those exist, and their offsets at rest into `fx` (they act at load: measured)."""
    from ... import pcm  # as in Part
    rests = {}
    for dst, on in boxes.items():
        if dst in RETURNS:
            kind, name = RETURNS[dst]
            stored, (t, state, gain, pan_value) = c2.peek(f"{name} Return"), fx[kind]
            loud = pan(pan_value)[0]

            def level(d, stored=stored, loud=loud):
                return _clamp01(return_gain(min(127, max(0, stored + d))) * loud)
            groups = by_control(on)
            for src, group in groups:
                own.setdefault(src, []).append(table_target("partLevel", level(0), [level(d) for d in moved_by((0, 127), group)], part=kind))
            fx[kind] = (t, state, return_gain(min(127, max(0, stored + moved_at_rest((0, 127), on)))), pan_value)
            if len(groups) > 1:
                add(section, APPROXIMATED, on[-1][-1], "Controller Set Destination", f"several controllers move the {name} Return: Oscairn "
                    "adds their levels, the reference their values", dst)
            if kind == "variation" and fx.get("variation_to_reverb"):
                add(section, APPROXIMATED, on[-1][-1], "Controller Set Destination", "Oscairn's send of the Variation to the Reverb follows its "
                    "return too", dst)
            continue
        straight = True
        for spec in fx_params[dst]:
            targets, same = effect_targets(spec, on)
            straight &= same
            for src, t in targets:
                own.setdefault(src, []).append(effect_target(t, spec[0]))
            rest_values(rests, spec, on)
        if not straight:
            add(section, APPROXIMATED, on[-1][-1], "Controller Set Destination", f"{pcm.host_name(dst)}: several controllers move it: "
                "Oscairn adds them on the plugin parameter's scale, the reference on its own", dst)
    for kind, name in (("reverb", "Reverb"), ("variation", "Variation")):
        if fx and fx[kind] and fx[kind][1]:
            t, state, *rest = fx[kind]
            fx[kind] = (t, rest_state(rests, name, state), *rest)
    if fx and fx["mfx"]:
        fx["mfx"] = rest_state(rests, "Master Effect", fx["mfx"])


def _system_grid(section, c2, dst, steps, fx, fx_params, own):
    """The Ribbon Grid on a system effect's parameter or a return: its targets into `own` as _system_targets', and the ribbon's position."""
    if dst in RETURNS:
        kind, name = RETURNS[dst]
        stored, loud = c2.peek(f"{name} Return"), pan(fx[kind][3])[0]

        def level(v):
            return _clamp01(return_gain(min(127, max(0, v))) * loud)
        targets = [table_target("partLevel", level(stored), grid_points(steps, level), part=kind)]
        if kind == "variation" and fx.get("variation_to_reverb"):
            add(section, APPROXIMATED, "common.ctrl", "Ribbon Grid Control Destination", "Oscairn's send of the Variation to the Reverb "
                "follows its return too", dst)
    else:
        specs = fx_params[dst]
        stored = specs[0][6]
        targets = [effect_target(grid_effect(s, steps), s[0]) for s in specs]
    where = [{k: t.get(k) for k in ("kind", "node", "param", "part")} for t in targets]
    if any({k: t.get(k) for k in ("kind", "node", "param", "part")} in where for ts in own.values() for t in ts):
        add(section, APPROXIMATED, "common.ctrl", "Ribbon Grid Control Destination", GRID_ADDS, dst)
    rest = grid_rest(steps, stored)
    own.setdefault(RIBBON, []).extend(targets)
    return rest


def common(section, c, c1, c2, parts, first_id, selected=0, file_parts=(), fx=None, fx_params=None, modulators=None):
    """The Performance's controllers and the Super Knob. `parts`: {Part index in the file:
    (Oscairn part ID, {"knob:n": control ID})}. `selected`: the scene (1-8) the Performance is stored on. A scene that
    memorizes the Super Knob links has the ones off in it in their targets' `offIn`. `file_parts`: the file's Parts. `fx`: the system effects
    (effects.common), whose states and return levels take the boxes at rest here; `fx_params`: effects.system_box_params. Their targets name
    the effect ("Reverb", "Variation", "Master Effect") as their node, a return's its bus' kind as its part. `modulators`: motion.modulators of the
    Common lanes and the followers; the control of one names it as its source's node. Returns (controls, assignments)."""
    ctrl = Block(section, "common.ctrl", c["ctrl"])
    sk = Block(section, "common.superknob", c["superknob"])
    fx_params, modulators = fx_params or {}, modulators or {}
    grid = ribbon_grid(ctrl.values)
    for key in ctrl.values:
        if key.startswith("Ribbon Grid "):  # a Part's grid is read with the Part (performance.convert)
            ctrl.skip(key)
    driven = {}  # source -> [targets]
    system = {}  # system effect destination or return -> its boxes

    def unmoved(dst):
        """Why a system destination has no target, or None."""
        if dst not in RETURNS:
            why = fx_params.get(dst, "no Oscairn control target stands for this destination")
            return why if isinstance(why, str) else None
        kind, name = RETURNS[dst]
        return ("system effects were not converted" if not fx else Off(f"the {name} is off") if not fx[kind] else
                None if fx[kind][1] else f"the {name} is not built yet")
    for k, raw in enumerate(c["ctrlbox"]):
        b = Block(section, "common.ctrlbox", raw, f"common.ctrlbox[{k + 1}]")
        if not b["Controller Set Switch"]:
            for key in b.values:
                b.skip(key)
            continue
        src, dst, ratio, bipolar = (b["Controller Set Source"], b["Controller Set Destination"], b["Controller Set Ratio"] - 128,
                                    bool(b["Controller Set Polarity"]))
        curve = (b["Controller Set Curve Bank"], b["Controller Set Curve Type"], b.peek("Controller Set Curve Parameter 1"),
                 b.peek("Controller Set Curve Parameter 2"))
        b.skip("Controller Set Curve Parameter 1")
        b.skip("Controller Set Curve Parameter 2")
        a_knob = KNOB_FIRST <= src < KNOB_FIRST + 8
        if PART_KNOB_FIRST <= dst < PART_KNOB_FIRST + 128:  # the box's ratio, polarity and curve do nothing here (measured)
            part, knob = divmod(dst - PART_KNOB_FIRST, 8)
            if src == MOD_WHEEL or part >= len(file_parts) or knob + 1 not in _used_knobs(file_parts[part]):
                add(section, CONVERTED, b.label, "box")  # moves nothing on the reference either
            elif not a_knob:
                add(section, DROPPED, b.label, "Controller Set Source", "not measured from this source into a Part's knob", src)
            elif part not in parts or f"knob:{knob + 1}" not in parts[part][1]:
                add(section, DROPPED, b.label, "Controller Set Destination",
                    f"Part {part + 1} Assignable Knob {knob + 1} moves nothing converted (its boxes are unmapped or the Part is not converted): "
                    "the link does nothing", dst)
            else:
                add(section, CONVERTED, b.label, "box")
                t = target("control", 0.0, 1.0, control=parts[part][1][f"knob:{knob + 1}"])
                if t not in driven.setdefault(src, []):
                    driven[src].append(t)
            continue
        why = unmoved(dst)
        if isinstance(why, Off) or rests_at_nothing(modulators.get(src), bipolar, curve):
            add(section, CONVERTED, b.label, "box")
        elif isinstance(why, str):
            add(section, DROPPED, b.label, "Controller Set Destination", why, dst)
        elif not a_knob and src not in PHYSICAL and src not in modulators:
            add(section, DROPPED, b.label, "Controller Set Source", source_reason(src), src)
        else:
            points = curve_points(curve)
            if points is None:
                add(section, APPROXIMATED, b.label, "Controller Set Curve Type", "the curve is not measured: taken as linear", ":".join(map(str, curve)))
            rest = ctrl.peek(f"Assignable Knob {src - KNOB_FIRST + 1} Value") / 1023 if a_knob else \
                modulators[src].rest if src in modulators else PHYSICAL[src][2]
            if rest is None:
                add(section, APPROXIMATED, b.label, "Controller Set Source", "its resting position is not known: taken as 0", src)
            add(section, CONVERTED, b.label, "box")
            if ratio:
                system.setdefault(dst, []).append((src, rest or 0.0, ratio, bipolar, box_curve(curve) or float, points or LINEAR_POINTS, b.label))
    _system_targets(section, c2, system, fx, fx_params, driven)
    ribbon = PHYSICAL[RIBBON][2]
    if grid and grid[0] == GRID_COMMON:
        why = unmoved(grid[1])
        if why is None:
            alone = RIBBON not in driven
            rest = _system_grid(section, c2, *grid[1:], fx, fx_params, driven)
            ribbon = rest if alone else ribbon
        elif not isinstance(why, Off):
            add(section, DROPPED, "common.ctrl", "Ribbon Grid Control Destination", why, grid[1])
    knobs = {src - KNOB_FIRST + 1 for src in driven if KNOB_FIRST <= src < KNOB_FIRST + 8}
    in_scenes = {}  # the scenes that memorize the links -> the knobs linked in each
    for i, s in enumerate(c["scenes"], 1):
        s1 = pfm.decode(s["s1"], "common.scene1")
        if s1["Scene Super Knob Link Memorize Switch"]:
            in_scenes[i] = {n for n in range(1, 9) if s1[f"Scene Super Knob Link Switch{n}"]}
    linked = []
    for n in range(1, 9):
        own = bool(c1[f"Assignable Knob{n} Link Switch"])
        if n not in knobs or not (own or any(n in on for on in in_scenes.values())):
            continue
        if own != (n in in_scenes[selected] if selected in in_scenes else True):
            if selected not in in_scenes:  # it would be linked before any scene is selected
                add(section, DROPPED, "common.scene1", f"Scene Super Knob Link Switch{n}", "linked in a scene only: Oscairn has a link off "
                    "in scenes, not outside them", ", ".join(str(i) for i, on in in_scenes.items() if n in on))
                continue
            add(section, APPROXIMATED, "common.scene1", f"Scene Super Knob Link Switch{n}", "Oscairn starts with the links of the scene the "
                "Performance is stored on; the reference with the Performance's own until a scene is selected", int(n in in_scenes[selected]))
        linked.append(n)
    ends = {n: (sk[f"Assignable Knob {n} Destination Left Value"] / 1023, sk[f"Assignable Knob {n} Destination Right Value"] / 1023)
            for n in range(1, 9)}
    mid_pos = sk.peek("Super Knob Mid Position")
    sk.skip("Super Knob Mid Position")
    # measured: with a Mid Position the knob runs left -> mid value over 0..Mid Position, then mid -> right (two lines)
    middle = {n: sk.peek(f"Assignable Knob {n} Destination Mid Value") / 1023 for n in range(1, 9)}
    for n in range(1, 9):
        sk.skip(f"Assignable Knob {n} Destination Mid Value")

    def link(n):
        (left, right), at = ends[n], mid_pos / 1023
        if not mid_pos or abs(middle[n] - (left + (right - left) * at)) * 1023 <= 4:
            return target("control", left, right, control=ids[f"knob:{n}"])
        return target("control", 0.0, 1.0, control=ids[f"knob:{n}"], curve={"kind": "table", "points": [
            left + (middle[n] - left) * x / at if x < at else middle[n] + (right - middle[n]) * (x - at) / (1 - at)
            for x in (v / 127 for v in range(128))]})
    # The Super Knob is the first of the Performance's own controls: a device lays those on its free knobs in order
    # (no role or order field exists in the format), so a device with one free knob gets the Super Knob.
    out, assignments, ids = [], [], {}
    for src in sorted(driven, key=lambda src: (src < KNOB_FIRST or src >= KNOB_FIRST + 8, src)):  # the knobs first
        n, first = src - KNOB_FIRST + 1, first_id + len(out) + (1 if linked else 0)
        if src in modulators:
            m = modulators[src]
            out.append({"id": first, "part": 0, "name": m.label, **({"value": m.value, "source": {"node": m.label, "lane": 0}} if m.live else {"value": m.rest}),
                        "targets": driven[src]})
            continue
        physical, name, value = (f"knob:{n}", f"Assign {n}", ctrl.peek(f"Assignable Knob {n} Value") / 1023) if n in knobs else (
            *PHYSICAL[src][:2], ribbon if src == RIBBON else PHYSICAL[src][2])
        ids[physical] = first
        out.append({"id": ids[physical], "part": 0, "name": name, "value": value or 0.0, "targets": driven[src]})
        # a wheel, pedal or switch keeps its own function for every Part
        assignments.append({"control": physical, "kind": "control", "id": ids[physical], "part": 0, **({} if n in knobs else {"passes": True})})
    if linked:
        links = [{**link(n), "offIn": [i for i, on in in_scenes.items() if n not in on]} for n in linked]
        out.insert(0, {"id": first_id, "part": 0, "name": "Super Knob", "value": sk["Super Knob Value"] / 1023, "targets": links})
    for n in range(1, 9):
        ctrl.skip(f"Assignable Knob {n} Value")
    return out, assignments, ctrl, sk
