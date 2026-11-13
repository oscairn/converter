"""Controller boxes on an AN-X Part's destinations -> targets on the Oscairn Analog's parameters.

The law (measured on the reference, an AN-X Part with one box from the mod wheel; recordings matched by their
spectra to static settings, or by the vibrato's swing): the box adds s x ratio x c(x) to the destination's raw
value, c = 2x unipolar and 2x - 1 bipolar (controls.offset), the sum stopping at the raw range, s per destination:
  142 Filter1-2 Cutoff: s = 8 raw steps of 0-1023 (unipolar 32 at wheel 0, 32, 64, 96 -> equal static cutoffs
      560, 684, 818, 944 for the law's 560, 689, 818, 947; bipolar 64 and negative ratios likewise);
  124 Oscillator1-3 Pitch LFO Depth: s = 1.93 raw steps of 0-494 (the depth law of anx.PITCH_DEPTH; 28 at
      wheel 127 -> +108.0, 14 at 64 -> +27.0, base 309 plus 14 at 127 -> +53.9, bipolar 40 -> +-77).
  143 Filter1-2 Cutoff EG Depth: s = 1.5 raw steps of 0-511 (centred on 256; measured as equal static depths, +-1 step:
      unipolar 32 at knob or wheel 0, 256, 512, 768, 1023 -> +0, +24.3, +48.4, +71.7, +95.6; 16 -> +48.4 at the top;
      127 at 256 -> +95.6; 64 at 768 -> +144.6; bipolar 64 at 0, 256 -> -95.6, -48.4; negative 32 likewise down;
      the mod wheel and a knob agree). Past about +-180 steps the plugin's envmod (+-96 semitones) stops while the
      reference's spectrum could not tell it from its own end (the filter is fully open or closed there).
Which filters and oscillators a box reaches is held by their switch blocks. A raw value is not the plugin's:
the cutoff goes through the filter's fitted table and the vibrato depth through the cents law, both curves, so a
box's target runs from its value at x = 0 to its value at x = 1 along the nearest power curve (reported when
the curve is more than 2 semitones, or 0.05 of full amplitude, from the law at worst).

Plugin side: the EG depth is `a_filter{n}_envmod` (semitones, -96..96, the static law of anx.build); the cutoff is `a_filter{n}_cutoff` (semitones, -60..70). The plugin has no parameter for a
modulation routing's depth, so the vibrato depth is the Amplitude of a voice LFO of the oscillator's own
(`a_lfo{n}_magnitude`, 0..1) routed to its pitch at the largest depth the boxes can reach; a depth the boxes take
through zero (the vibrato inverted) is held at none on the inverted side, reported (no box of the library does it).
"""
import math

from .anx import TABLES, lfo, pitch_depth
from .controls import fit_curve, offset, summed_target
from .report import APPROXIMATED, add
from .surge import MS

FILTER_CUTOFF, PITCH_LFO_DEPTH, FILTER_EG_DEPTH = 142, 124, 143
SCALE = {FILTER_CUTOFF: 8.0, PITCH_LFO_DEPTH: 1.93, FILTER_EG_DEPTH: 1.5}  # EG depth: measured, see the module docstring
RAW_MAX = {FILTER_CUTOFF: 1023, PITCH_LFO_DEPTH: 494, FILTER_EG_DEPTH: 511}
CUTOFF = (-60.0, 70.0)
ENVMOD = (-96.0, 96.0)  # a_filter{n}_envmod, semitones
MAGNITUDE = (0.0, 1.0)


def param_id(name):
    """The plugin's CLAP parameter ID: the FNV-1a hash of the Surge storage name."""
    h = 2166136261
    for ch in name.encode():
        h = ((h ^ ch) * 16777619) & 0xFFFFFFFF
    return h


def _interp(values, r):
    i = min(len(values) - 2, int(r))
    return values[i] + (values[i + 1] - values[i]) * (r - i)


def _sw(block, k):
    """Whether controller set k (0-31) reaches an oscillator or filter (a missing switch counts as on)."""
    names = (f"Filter Controller Box{k + 1} Switch", f"Oscillator Controller Set {k + 1} Switch",
             "Oscillator Controller Set Switch" if k == 9 else f"Oscillator Controller Set Switch @{k + 1}")
    for n in names:
        if n in block:
            return bool(block[n])
    return True


class Boxes:
    """The boxes of one Part on the destinations above. `filters`: [(n, table name, cutoff raw, cutoff shift, switch
    block)] for the filters that sound; `oscillators`: [(n, depth raw, audible, switch block)]; `pitch_lfo`: the pitch
    LFO's raw (wave, speed, key on reset, phase, delay, fade in) or None; `patch`, `section`: as in anx.build."""

    destinations = (FILTER_CUTOFF, PITCH_LFO_DEPTH, FILTER_EG_DEPTH)

    def __init__(self, patch, section, filters, oscillators, pitch_lfo):
        self.patch, self.section, self.filters, self.oscillators, self.pitch_lfo = patch, section, filters, oscillators, pitch_lfo
        self.maps = {}  # parameter name -> map

    def reaches(self, k, dst):
        """Whether a sounding filter (or audible oscillator) takes controller set k on this destination."""
        if dst in (FILTER_CUTOFF, FILTER_EG_DEPTH):
            return any(_sw(sw, k) for *_, sw in self.filters)
        return any(audible and _sw(sw, k) for _, _, audible, sw in self.oscillators)

    def add(self, k, dst, control, x, ratio, bipolar, label):
        """Records one box; False when no sounding filter or oscillator takes it."""
        found = False
        if dst in (FILTER_CUTOFF, FILTER_EG_DEPTH):
            for n, table, raw, shift, depth, sw in self.filters:
                if _sw(sw, k):
                    found = True
                    if dst == FILTER_CUTOFF:
                        name = f"a_filter{n}_cutoff"
                        m = self.maps.setdefault(name, {"dst": dst, "raw0": raw, "range": CUTOFF, "boxes": [],
                                                         "f": lambda r, t=table, s=shift: _interp(TABLES[t]["values"], r) + s})
                    else:  # anx.build's static law: +4800 cents of depth moved the reference by 51.2 semitones
                        name = f"a_filter{n}_envmod"
                        m = self.maps.setdefault(name, {"dst": dst, "raw0": depth, "range": ENVMOD, "boxes": [],
                                                         "f": lambda r: max(-96.0, min(96.0, (r - 256) * 0.5 * 51.2 / 48))})
                    m["boxes"].append((control, x, ratio, bipolar, label))
        else:
            for n, raw, audible, sw in self.oscillators:
                if audible and _sw(sw, k):
                    found = True
                    m = self.maps.setdefault(f"a_lfo{n}_magnitude", {"dst": dst, "raw0": raw, "range": MAGNITUDE, "boxes": [], "osc": n})
                    m["boxes"].append((control, x, ratio, bipolar, label))
        return found

    def finish(self):
        for name, m in self.maps.items():
            s, top = SCALE[m["dst"]], RAW_MAX[m["dst"]]
            boxes = m["boxes"]
            clamp = lambda r: min(top, max(0.0, r))  # noqa: E731
            if m["dst"] == PITCH_LFO_DEPTH:
                self._vibrato(name, m, clamp, s)
            f = m["f"]
            raw0 = m["raw0"]
            if len(boxes) > 1:
                add(self.section, APPROXIMATED, boxes[0][4], "Controller Set Destination",
                    "several boxes move it: Oscairn adds their offsets in the plugin's units, the reference adds raw steps before the curve", m["dst"])
            rest = clamp(raw0 + sum(offset(s, ratio, x, bi) for _, x, ratio, bi, _ in boxes))
            lo, hi = m["range"]
            self.patch.set(name, f(rest))
            for control, x, ratio, bipolar, label in boxes:
                end = [f(clamp(raw0 + offset(s, ratio, t, bipolar))) for t in (0.0, 1.0)]
                v0 = f(raw0)
                span = hi - lo
                start, stop = (end[0] - v0), (end[1] - v0)
                curve = "linear"
                if stop != start:
                    g = lambda t, ratio=ratio, bipolar=bipolar: (f(clamp(raw0 + offset(s, ratio, t, bipolar))) - v0 - start) / (stop - start)  # noqa: E731
                    curve, worst = fit_curve(g)
                    if curve == {"kind": "power", "exponent": 1.0}:
                        curve = "linear"
                    err = worst * abs(stop - start)  # in the parameter's units: semitones, or a fraction of full amplitude
                    if err > (0.05 if m["dst"] == PITCH_LFO_DEPTH else 2.0):
                        add(self.section, APPROXIMATED, label, "Controller Set Destination",
                            f"the raw value goes through a curve (a table; a clamp at its end) that no target curve follows: "
                            f"the nearest is {err:.2f} {'semitones' if m['dst'] == FILTER_CUTOFF else 'of full amplitude'} away at worst", m["dst"])
                control["targets"].append(("fit", param_id(name), (v0 - lo) / span, start / span, stop / span, curve, label))

    def _vibrato(self, name, m, clamp, s):
        """The oscillator's own voice LFO, routed at the largest depth the boxes reach; its Amplitude the fraction."""
        n, raw0, boxes = m["osc"], m["raw0"], m["boxes"]
        reach = []
        for combo in range(1 << len(boxes)):
            raw = clamp(raw0 + sum(offset(s, ratio, float(combo >> i & 1), bi) for i, (_, _, ratio, bi, _) in enumerate(boxes)))
            reach.append(pitch_depth(raw) / 2)
        deepest = max(reach + [pitch_depth(raw0) / 2], key=abs)
        if deepest == 0:
            m["f"] = lambda r: 0.0
            return
        sign = lfo(self.patch, n, self.section, "anx.common", "Pitch LFO", *self.pitch_lfo)
        # the oscillator's static routing to the shared pitch LFO moves to this LFO
        el = self.patch.root.find(f"parameters/a_osc{n}_pitch")
        for r in el.findall("modrouting"):
            el.remove(r)
        extended = el.get("extend_range") == "1"
        self.patch.modulate(MS["lfo1"] + n, f"a_osc{n}_pitch", sign * deepest / (1200 if extended else 100))
        if any(d * deepest < 0 for d in reach):
            add(self.section, APPROXIMATED, boxes[0][4], "Controller Set Destination",
                "the boxes take the vibrato through zero: the LFO's amplitude cannot invert it, so the side of the travel that "
                "inverts it plays none (a depth going through zero is a V, which no target follows)", PITCH_LFO_DEPTH)
        m["f"] = lambda r: max(0.0, min(1.0, pitch_depth(r) / 2 / deepest))
