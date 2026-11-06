"""Effects -> the Oscairn effects plugins (`oscairn/sst-effects`, branch `oscairn`,
`doc/oscairn-plan.md`), placed as RFC 0016 places them: Insertion A and B and the Part EQs in the
part's chain, Reverb and Variation as shared buses, the Master Effect and Master EQ on a bus every
part plays through.

The plugins take physical units (the plan's decision 10); the value laws here are the ones the
plan measured (section 15), written again for this converter:

* VCM EQ 501 (the five-band EQ): frequency index i is 10^((i + 48) / 40) Hz, Q index j is
  0.5 x 2^(j / 12), gains and output level (v - 180) / 10 dB (decision 14).
* Part 2-band EQ: frequency 10^(1.2 + i / 80) Hz, gain and output (v - 64) / 2 dB, Q v / 10.
* Part 3-band EQ: one frequency scale T(i) for all three bands, an octave split linearly into
  25.5 steps from 55.113 Hz at index 50.5 through the tangent warp
  44100 / (pi k) tan(pi k F / 44100), k = 1.2059 (the plan's closed form, within 1.52% of its
  measured table); the mid band at T(i), the low shelf's corner at 2 T(i); the high shelf's
  half-gain frequency from the same linear-octave code at 54.267 Hz compressed by
  44100 / pi atan(pi F / 44100), its corner that of a 12 dB shelf through that point; gains
  (v - 64) x 0.375 dB; mid Q 0.7 x (10.3 / 0.7)^(j / 31).
* Master EQ: frequency 20 x 10^(i / 20) Hz (the nearest formula to the measured scale, up to
  5.16% off it), gains v - 64 dB, Q v / 10, shape 0 shelf, 1 peak.

State is the plugins' text state: `oscairn-effects-1 <plugin id>`, then `id=value` lines, the Mode
parameter (ID 1) first and each mode's parameter i as ID mode << 8 | i.
"""
import math

from . import pfm
from .report import APPROXIMATED, DROPPED, Block, add

PLUGIN_FILE = "oscairn-effects.clap"
EQ = "org.oscairn.effects.eq"
FIVE_BAND, TWO_BAND, THREE_BAND, MASTER_EQ = 1, 2, 3, 4  # the EQ plugin's modes
VCM_EQ_501 = 0x0D * 128 + 0x00  # effect type numbers are MSB x 128 + LSB


# Node roles (RFC 0016) by the names effects get here
ROLES = {"Insertion A": "insertion-a", "Insertion B": "insertion-b", "3-band EQ": "part-eq", "2-band EQ": "part-eq",
         "Reverb": "reverb", "Variation": "variation", "Master Effect": "master-effect", "Master EQ": "master-eq"}


def plugin_of(text):
    """The plugin a state is for (its first line names it)."""
    return text.split("\n", 1)[0].split()[1]


def state(plugin_id, mode, values):
    """The plugin's state: its mode and that mode's parameters in order."""
    lines = [f"oscairn-effects-1 {plugin_id}", f"1={mode}"]
    lines += [f"{mode << 8 | i}={float(v)!r}" for i, v in enumerate(values)]
    return "\n".join(lines) + "\n"


def type_name(t):
    """An effect type as its two bytes, as the instrument's tables number them."""
    return f"{t >> 7:02X} {t & 0x7F:02X}"


class Clamp:
    """Limits values to a parameter's range, remembering those that were outside it."""

    def __init__(self):
        self.out = []

    def __call__(self, name, v, lo, hi):
        if v < lo or v > hi:
            self.out.append((name, v))
        return min(hi, max(lo, v))


# VCM EQ 501 (five-band EQ)
def vcm_hz(i):
    return 10 ** ((i + 48) / 40)


def vcm_q(j):
    return 0.5 * 2 ** (j / 12)


def vcm_db(v):
    return (v - 180) / 10


def five_band(params):
    """Insertion Parameter 1-14 (raw) -> the five-band EQ's values, and those clamped."""
    c, p = Clamp(), params
    v = [c("Low Shelf Frequency", vcm_hz(p[0]), 20, 2000), c("Low Shelf Gain", vcm_db(p[1]), -12, 12)]
    for b in range(3):
        q, f, g = p[2 + 3 * b: 5 + 3 * b]
        v += [c(f"Band {b + 2} Q", vcm_q(q), 0.5, 16), c(f"Band {b + 2} Frequency", vcm_hz(f), 20, 20000),
              c(f"Band {b + 2} Gain", vcm_db(g), -18, 18)]
    v += [c("High Shelf Frequency", vcm_hz(p[11]), 500, 20000), c("High Shelf Gain", vcm_db(p[12]), -12, 12),
          c("Output Level", vcm_db(p[13]), -12, 12)]
    return v, c.out


# Part 2-band EQ
def two_band_hz(i):
    return 10 ** (1.2 + i / 80)


def two_band(types, freqs, gains, qs, output):
    c = Clamp()
    v = []
    for b in range(2):
        v += [min(5, max(0, types[b])), c(f"Band {b + 1} Frequency", two_band_hz(freqs[b]), 20, 20000),
              c(f"Band {b + 1} Gain", (gains[b] - 64) / 2, -12, 12), c(f"Band {b + 1} Q", qs[b] / 10, 0.1, 12)]
    v.append(c("Output Level", (output - 64) / 2, -12, 12))
    return v, c.out


# Part 3-band EQ
def _octave_code(i, base):
    u = (i - 50.5) / 25.5
    e = math.floor(u)
    return base * 2 ** e * (1 + (u - e))


def three_band_hz(i):
    """T(i): the mid band's centre, half the low shelf's corner."""
    k = 1.2059
    return 44100 / (math.pi * k) * math.tan(math.pi * k * _octave_code(i, 55.113) / 44100)


def three_band_high_half_gain_hz(i):
    return 44100 / math.pi * math.atan(math.pi * _octave_code(i, 54.267) / 44100)


def three_band_high_corner_hz(i):
    """The corner on the flat side of the 12 dB high shelf whose half-gain point that is: the
    shelf law's prewarped corner is the half-gain frequency's times 10^(12/40)."""
    w = math.tan(math.pi * three_band_high_half_gain_hz(i) / 44100) * 10 ** (12 / 40)
    return 44100 / math.pi * math.atan(w)


def three_band_q(j):
    return 0.7 * (10.3 / 0.7) ** (j / 31)


def three_band(low_f, low_g, mid_f, mid_g, mid_q, high_f, high_g):
    c = Clamp()
    db = lambda v: (v - 64) * 0.375  # noqa: E731
    v = [c("Low Frequency", 2 * three_band_hz(low_f), 20, 5000), c("Low Gain", db(low_g), -12, 12),
         c("Mid Frequency", three_band_hz(mid_f), 20, 20000), c("Mid Gain", db(mid_g), -12, 12),
         c("Mid Q", three_band_q(mid_q), 0.5, 12),
         c("High Frequency", three_band_high_corner_hz(high_f), 500, 20000), c("High Gain", db(high_g), -12, 12)]
    return v, c.out


# Master EQ
def master_hz(i):
    return 20 * 10 ** (i / 20)


MASTER_HZ = ((20, 2000), (20, 20000), (20, 20000), (20, 20000), (500, 20000))


def master_eq(bands):
    """bands: five (gain, frequency, Q, shape) raw tuples, shape None for the middle three."""
    c = Clamp()
    v = []
    for b, (g, f, q, shape) in enumerate(bands):
        lo, hi = MASTER_HZ[b]
        v += [c(f"Band {b + 1} Gain", g - 64, -12, 12), c(f"Band {b + 1} Frequency", master_hz(f), lo, hi),
              c(f"Band {b + 1} Q", q / 10, 0.1, 12)]
        if shape is not None:
            v.append(min(1, max(0, shape)))
    return v, c.out


THREE_BAND_KEYS = ("3-band EQ Low Frequency", "3-band EQ Low Gain", "3-band EQ Mid Frequency", "3-band EQ Mid Gain",
                   "3-band EQ Mid Q", "3-band EQ High Frequency", "3-band EQ High Gain")
TWO_BAND_KEYS = ("2-band EQ 1 Type", "2-band EQ 2 Type", "2-band EQ 1 Frequency", "2-band EQ 2 Frequency",
                 "2-band EQ 1 Gain", "2-band EQ 2 Gain", "2-band EQ 1 Q", "2-band EQ 2 Q", "2-band EQ Output Level")


def _clamped(sec, block, out):
    for name, v in out:
        add(sec, APPROXIMATED, block, name, f"{v:.6g} is outside the plugin's range; limited to it")


def part(sec, p, pb):
    """The Part's Insertion A and B and its Part EQs, in signal order (the insertions in the
    Part's connection order, then the 3-band and 2-band EQs): [(name, state text)]. Insertion
    types the plugins do not build yet are left out and reported."""
    p1, p3 = pb["p1"], pb["p3"]
    inserts = []
    for i, letter in enumerate("AB"):
        b = Block(sec, f"part.ins.{i}", p["ins"][i])
        t, on = b.peek(f"Insertion-{letter} Type"), p1[f"Insertion FX {letter} Switch"]
        b.skip(f"Insertion-{letter} Preset Number")  # the parameters are stored as well
        if t == 0:  # Thru
            for key in b.values:
                b.skip(key)
        elif not on:
            b.finish(f"Insertion {letter} is switched off", whole=True)
        elif t == VCM_EQ_501:
            b.skip(f"Insertion-{letter} Type")
            values, out = five_band([b[f"Insertion-{letter} Parameter {n}"] for n in range(1, 15)])
            _clamped(sec, b.label, out)
            inserts.append((f"Insertion {letter}", state(EQ, FIVE_BAND, values)))
            b.finish("unused by this type")
        else:
            b.finish(f"type {type_name(t)} is not built in the effects plugins yet", whole=True)
    order = p3["Insertion Connection Type"]  # 0 parallel, 1 A to B, 2 B to A
    if order == 2:
        inserts.reverse()
    elif order == 0 and len(inserts) == 2:
        add(sec, APPROXIMATED, "part.p3", "Insertion Connection Type",
            "parallel: played A then B (parallel routes elements to A or B, which needs the sample engine's outputs per "
            "insertion)", order)
    if inserts and p["engine"] in (0, 1):
        routed = [pfm.decode(e["osc"], "el.osc")["Element Connection Switch"] for e in p.get("elements", [])] + \
                 [pfm.decode(k, "drum.key")["Drum Key Connection Switch"] for k in p.get("keys", [])]
        if any(r != 1 for r in routed) and len(set(routed)) > 1:
            add(sec, APPROXIMATED, "el", "Element Connection Switch",
                "elements routed to Thru or the other insertion all go through the insertions (needs the sample "
                "engine's outputs per insertion)")
    chain = inserts
    if any(p3.peek(k) != 64 for k in THREE_BAND_KEYS if "Gain" in k):
        values, out = three_band(*(p3[k] for k in THREE_BAND_KEYS))
        _clamped(sec, "part.p3", out)
        chain.append(("3-band EQ", state(EQ, THREE_BAND, values)))
    else:
        for k in THREE_BAND_KEYS:
            p3.skip(k)  # flat: transparent
    v = {k: p3.peek(k) for k in TWO_BAND_KEYS}
    if v["2-band EQ 1 Type"] or v["2-band EQ 2 Type"] or v["2-band EQ Output Level"] != 64:
        values, out = two_band(*([p3[f"2-band EQ {b} {what}"] for b in (1, 2)] for what in ("Type", "Frequency", "Gain", "Q")),
                               p3["2-band EQ Output Level"])
        _clamped(sec, "part.p3", out)
        chain.append(("2-band EQ", state(EQ, TWO_BAND, values)))
    else:
        for k in TWO_BAND_KEYS:
            p3.skip(k)
    return chain


MASTER_KEYS = [("Master EQ Low Gain", "Master EQ Low Frequency", "Master EQ Low Q", "Master EQ Low Shape")] + \
    [(f"Master EQ {b} Gain", f"Master EQ {b} Frequency", f"Master EQ {b} Q", None) for b in ("Low Mid", "Mid", "High Mid")] + \
    [("Master EQ High Gain", "Master EQ High Frequency", "Master EQ High Q", "Master EQ High Shape")]


def send_gain(v):
    """A send or return level as a gain. shortcut: not measured; taken as the Part Volume's law,
    40 log10(v / 127) dB, until the send and return laws are measured."""
    return (v / 127) ** 2


def common(sec, c, c1, c2):
    """The Performance's effects: {"master": master EQ state or None, "reverb"/"variation": (type,
    state or None, return gain, pan value) or None}. Blocks are read and finished here."""
    out = {"master": None, "reverb": None, "variation": None}
    meq = Block(sec, "common.meq", c["meq"])
    if c1["Master EQ Switch"] and any(meq.peek(k[0]) != 64 for k in MASTER_KEYS):
        values, clamped = master_eq([(meq[g], meq[f], meq[q], meq[s] if s else None) for g, f, q, s in MASTER_KEYS])
        _clamped(sec, "common.meq", clamped)
        out["master"] = state(EQ, MASTER_EQ, values)
    meq.finish("the Master EQ is off or flat" if not out["master"] else "")
    mfx = Block(sec, "common.mfx", c["mfx"])
    if c1["Master Effect Switch"]:
        t = mfx["Master Effect Type"]
        add(sec, DROPPED, "common.mfx", "Master Effect Type", f"type {type_name(t)} is not built in the effects plugins yet", t)
        mfx.finish("the Master Effect is not built yet", whole=True)
    else:
        mfx.finish("the Master Effect is off", whole=True)
    for key in ("Master Effect Side Chain Part", "Master Effect Envelope Follower Gain",
                "Master Effect Envelope Follower Attack", "Master Effect Envelope Follower Release"):
        c2.drop(key, "the Master Effect is not built yet")
    rot = Block(sec, "common.rotary", c["rotary"])
    if c2["VCM Rotary Speaker Switch"]:
        rot.finish(f"type {type_name(rot.peek('VCM Rotary Speaker Type'))} is not built in the effects plugins yet",
                   whole=True)
    else:
        for key in rot.values:
            rot.skip(key)
    for kind, name in (("reverb", "Reverb"), ("variation", "Variation")):
        b = Block(sec, "common." + kind, c[kind])
        t = b.peek(f"{name} Type")
        gain, pan = send_gain(c2[f"{name} Return"]), c2[f"{name} Pan"]
        if not c1[f"{name} Switch"] or not t:
            for key in b.values:
                b.skip(key)
            continue
        built = None
        if kind == "variation" and t == VCM_EQ_501:
            b.skip("Variation Type")
            b.skip("Variation Preset Number")
            values, clamped = five_band([b[f"Variation Parameter {n}"] for n in range(1, 15)])
            _clamped(sec, b.label, clamped)
            built = state(EQ, FIVE_BAND, values)
            add(sec, APPROXIMATED, "common.c2", "Variation Return", "the send and return laws are not measured yet",
                c2.peek("Variation Return"))
            b.finish("unused by this type")
        else:
            b.skip(f"{name} Type")
            add(sec, DROPPED, b.label, f"{name} Type", f"type {type_name(t)} is not built in the effects plugins yet; "
                "its bus is kept, muted and without sends", t)
            b.finish(f"the {name} is not built yet", whole=True)
        out[kind] = (t, built, gain, pan)
    return out
