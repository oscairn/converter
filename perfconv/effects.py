"""Effects -> the Oscairn effects plugins (`oscairn/sst-effects`, branch `oscairn`,
`doc/oscairn-plan.md`), placed as RFC 0016 places them: Insertion A and B and the Part EQs in the
part's chain, Reverb and Variation as shared buses, the Master Effect and Master EQ on a bus every
part plays through.

The plugins take physical units (the plan's decision 10); the value laws here are the ones the
plan measured (section 15), written again for this converter:

* VCM EQ 501 (the five-band EQ): frequency index i is 10^((i + 48) / 40) Hz, Q index j is
  0.5 x 2^(j / 12), gains and output level (v - 180) / 10 dB (decision 14).
* Part 2-band EQ: frequency 10^(1.2 + i / 80) Hz, gain and output (v - 64) / 2 dB, Q v / 10.
* Part 3-band EQ: one frequency scale T(i) for the mid band and the low shelf, the table the
  effects fork measured from renders for indices 46-241 (its decision 17), above that its closed
  form (an octave split linearly into 25.5 steps from 55.113 Hz at index 50.5 through the tangent
  warp 44100 / (pi k) tan(pi k F / 44100), k = 1.2059); the mid band at T(i), the low shelf's
  corner at 2 T(i); the high shelf's
  half-gain frequency from the same linear-octave code at 54.267 Hz compressed by
  44100 / pi atan(pi F / 44100), its corner that of a 12 dB shelf through that point; gains
  (v - 64) x 0.375 dB; mid Q 0.7 x (10.3 / 0.7)^(j / 31).
* Master EQ: frequency index i is the i-th value of the scale the instrument displays (20 Hz to
  20 kHz, 20 steps a decade, rounded as audio scales print them), which the effects fork's
  measurements confirm (its decision 17); gains v - 64 dB, Q v / 10, shape 0 shelf, 1 peak.
* VCM Compressor 376: input and output level 60 log10(v / 200) dB (0 is off, the plugin's
  -139 dB), ratio index 0-4 (2, 4, 8, 12, 20), attack 0.022 + 50.378 (v / 200)^2.5 ms, release
  10.88 + 533.34 (v / 200)^2 ms (the fork's fx7 laws).
* REV-X Hall: reverb time index i in s as displayed, 0.3 + 0.1 i to index 47 (5.0 s), then 0.5 s
  steps to index 65 (14.0 s), then 1 s steps to 18.0 s; initial delay 0.1 + 199.9 j / 127 ms; HPF
  and LPF on the Master EQ's frequency scale; high and low ratio v / 10; diffusion, room size and
  decay as stored.

State is the plugins' text state: `oscairn-effects-1 <plugin id>`, then `id=value` lines, the Mode
parameter (ID 1) first and each mode's parameter i as ID mode << 8 | i.
"""
import math

from . import pfm
from .report import APPROXIMATED, DROPPED, Block, add

PLUGIN_FILE = "oscairn-effects.clap"
EQ = "org.oscairn.effects.eq"
DELAY = "org.oscairn.effects.delay"
DYNAMICS = "org.oscairn.effects.dynamics"
REVERB = "org.oscairn.effects.reverb"
FIVE_BAND, TWO_BAND, THREE_BAND, MASTER_EQ = 1, 2, 3, 4  # the EQ plugin's modes
TEMPO_CROSS = 1  # the delay plugin's mode
CIRCUIT_COMPRESSOR = 1  # the dynamics plugin's mode
HALL_A = 3  # the reverb plugin's mode
VCM_EQ_501 = 0x0D * 128 + 0x00  # effect type numbers are MSB x 128 + LSB
TEMPO_CROSS_DELAY = 0x02 * 128 + 0x10
VCM_COMPRESSOR_376 = 0x08 * 128 + 0x00
REV_X_HALL = 0x01 * 128 + 0x00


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


# Tempo Cross Delay
def tempo_cross(params):
    """Parameter 1-16 (raw) -> the delay's Tempo Cross Delay values, as displayed: the two times
    (the same note list, 32nd triplet to six quarters), feedback -63..+63, input, high damping
    0.1-1.0, lag -63..+63 ms, dry/wet D63>W..D<W63 as -63..+63. Parameters 13-16 (its EQ) changed
    nothing on the reference (the effects fork's decision 23) and have no parameter."""
    p = params
    return [p[0], p[1], p[2] - 64, p[3], p[4] / 10, p[5] - 64, p[9] - 64], []


# VCM Compressor 376
def comp_db(v):
    return 60 * math.log10(v / 200) if v > 0 else -139.0


def comp_attack_ms(v):
    return 0.022 + 50.378 * (v / 200) ** 2.5


def comp_release_ms(v):
    return 10.88 + 533.34 * (v / 200) ** 2


def compressor(params):
    """Parameter 1-5 (raw) -> the circuit compressor's input level, output level, ratio index,
    attack, release. Parameter 11 (side-chain input level) acts only with a side-chain source,
    which the plugin has no input for yet (reported with the side-chain part)."""
    p = params
    return [comp_db(p[0]), comp_db(p[1]), min(4, max(0, p[2])), comp_attack_ms(p[3]), comp_release_ms(p[4])], []


# REV-X Hall
def hall_seconds(i):
    if i <= 47:
        return round(0.3 + 0.1 * i, 1)
    return 5.0 + 0.5 * (i - 47) if i <= 65 else 14.0 + (i - 65)


def initial_delay_ms(j):
    return 0.1 + 199.9 * j / 127


def rev_x_hall(params):
    """Parameter 1-9 (raw) -> Hall A's reverb time, diffusion, initial delay, HPF, LPF, room size,
    high ratio, low ratio, decay."""
    c, p = Clamp(), params
    return [c("Reverb Time", hall_seconds(p[0]), 0.3, 18), c("Diffusion", p[1], 0, 10),
            c("Initial Delay", initial_delay_ms(p[2]), 0.1, 200), c("HPF Cutoff", master_hz(p[3]), 20, 8000),
            c("LPF Cutoff", master_hz(p[4]), 1000, 20000), c("Room Size", p[5], 0, 31),
            c("High Ratio", p[6] / 10, 0.1, 1), c("Low Ratio", p[7] / 10, 0.1, 1.4), c("Decay", p[8], 0, 63)], c.out


SIDE_CHAIN_OFF = 127


def side_chain(sec, block, key, t):
    """Reports a compressor's side-chain source (Part 1-16, A/D or Master), which the plugin has
    no input for yet: it compresses on its own input."""
    v = block.peek(key)
    if t == VCM_COMPRESSOR_376 and v != SIDE_CHAIN_OFF:
        source = f"Part {v + 1}" if v < 16 else {16: "A/D", 17: "Master"}.get(v, str(v))
        add(sec, APPROXIMATED, block.label, key, f"side-chain from {source}: the dynamics plugin has no side-chain "
            "input yet, so it compresses on its own input", v)


# Types built, by number: (plugin, mode, the parameters they read (1-based), raw parameters -> (values, clamped))
BUILT = {VCM_EQ_501: (EQ, FIVE_BAND, range(1, 15), lambda p: five_band(p[:14])),
         TEMPO_CROSS_DELAY: (DELAY, TEMPO_CROSS, (1, 2, 3, 4, 5, 6, 10, 13, 14, 15, 16), tempo_cross),
         VCM_COMPRESSOR_376: (DYNAMICS, CIRCUIT_COMPRESSOR, (1, 2, 3, 4, 5, 11), compressor),
         REV_X_HALL: (REVERB, HALL_A, range(1, 10), rev_x_hall)}


def build(sec, b, prefix, t):
    """A built type's state from its block's parameters (the block is finished here)."""
    plugin, mode, read, fn = BUILT[t]
    for n in read:
        b[f"{prefix} Parameter {n}"]
    values, out = fn([b.peek(f"{prefix} Parameter {n}") for n in range(1, 17)])
    _clamped(sec, b.label, out)
    b.finish("unused by this type")
    return state(plugin, mode, values)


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
THREE_BAND_MEASURED_HZ = (  # indices 46-241
    50.1, 51.2, 52.3, 53.3, 54.4, 56.1, 58.3, 60.4, 62.5, 64.7,
    66.8, 69.0, 71.1, 73.3, 75.4, 77.49, 79.7, 81.8, 83.99, 86.09,
    88.19, 90.39, 92.49, 94.69, 96.79, 98.99, 101.09, 103.19, 105.39, 107.49,
    109.69, 113.99, 118.19, 122.49, 126.78, 131.08, 135.38, 139.99, 144.1, 148.46,
    152.81, 157.13, 161.43, 165.67, 169.9, 174.26, 178.64, 182.92, 187.23, 191.6,
    195.8, 200.11, 204.44, 208.72, 213.07, 217.4, 223.42, 232.03, 240.63, 249.28,
    257.86, 266.5, 275.18, 283.71, 292.41, 301.06, 309.63, 318.3, 326.96, 335.54,
    344.23, 352.92, 361.48, 370.18, 378.89, 387.47, 396.14, 404.86, 413.52, 422.13,
    430.84, 439.55, 455.15, 472.48, 489.82, 507.28, 524.64, 542.09, 559.48, 576.89,
    594.41, 611.82, 629.23, 646.77, 664.23, 681.68, 699.24, 716.74, 734.21, 751.82,
    769.32, 786.93, 804.47, 822.0, 839.65, 857.2, 874.78, 895.94, 931.22, 966.44,
    1001.79, 1037.19, 1072.52, 1108.0, 1143.52, 1179.07, 1214.56, 1250.19, 1285.87, 1321.49,
    1357.26, 1393.06, 1428.9, 1464.69, 1500.63, 1536.61, 1572.53, 1608.6, 1644.7, 1680.87,
    1716.97, 1753.23, 1789.53, 1847.63, 1920.42, 1993.52, 2066.72, 2140.22, 2213.81, 2287.74,
    2361.76, 2436.01, 2510.58, 2585.27, 2660.29, 2735.43, 2810.93, 2886.55, 2962.4, 3038.62,
    3114.98, 3191.68, 3268.56, 3345.69, 3423.2, 3500.85, 3578.91, 3657.11, 3735.76, 3893.59,
    4052.83, 4213.23, 4374.83, 4537.8, 4702.14, 4867.85, 5035.01, 5203.73, 5373.92, 5545.74,
    5719.35, 5894.61, 6071.51, 6250.4, 6431.1, 6614.05, 6798.84, 6985.91, 7175.27, 7366.94,
    7561.12, 7757.65, 7957.07, 8159.37, 8447.41, 8869.69, 9305.53, 9757.18, 10226.01, 10714.28,
    11224.96, 11761.16, 12327.18, 12929.07, 13574.35, 14273.67,
)


def _octave_code(i, base):
    u = (i - 50.5) / 25.5
    e = math.floor(u)
    return base * 2 ** e * (1 + (u - e))


def three_band_hz(i):
    """T(i): the mid band's centre, half the low shelf's corner."""
    i = max(46, i)  # the lowest index the instrument offers
    if i <= 241:
        return THREE_BAND_MEASURED_HZ[i - 46]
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
MASTER_HZ_SCALE = (  # indices 0-60
    20, 22, 25, 28, 32, 36, 40, 45, 50, 56, 63, 70, 80, 90, 100, 110,
    125, 140, 160, 180, 200, 225, 250, 280, 315, 355, 400, 450, 500, 560, 630, 700,
    800, 900, 1000, 1100, 1200, 1400, 1600, 1800, 2000, 2200, 2500, 2800, 3200, 3600, 4000, 4500,
    5000, 5600, 6300, 7000, 8000, 9000, 10000, 11000, 12000, 14000, 16000, 18000, 20000,
)


def master_hz(i):
    return MASTER_HZ_SCALE[min(60, max(0, i))]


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
        elif t in BUILT:
            b.skip(f"Insertion-{letter} Type")
            inserts.append((f"Insertion {letter}", build(sec, b, f"Insertion-{letter}", t)))
            side_chain(sec, p3, f"Insertion-{letter} Side Chain Part", t)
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
    """The Performance's effects: {"master": master EQ state or None, "mfx": Master Effect state or
    None, "reverb"/"variation": (type, state or None, return gain, pan value) or None}. Blocks are
    read and finished here."""
    out = {"master": None, "mfx": None, "reverb": None, "variation": None}
    meq = Block(sec, "common.meq", c["meq"])
    if c1["Master EQ Switch"] and any(meq.peek(k[0]) != 64 for k in MASTER_KEYS):
        values, clamped = master_eq([(meq[g], meq[f], meq[q], meq[s] if s else None) for g, f, q, s in MASTER_KEYS])
        _clamped(sec, "common.meq", clamped)
        out["master"] = state(EQ, MASTER_EQ, values)
    meq.finish("the Master EQ is off or flat" if not out["master"] else "")
    mfx = Block(sec, "common.mfx", c["mfx"])
    t = mfx.peek("Master Effect Type")
    if c1["Master Effect Switch"] and t in BUILT:
        mfx.skip("Master Effect Type")
        mfx.skip("Master Effect Preset Number")
        out["mfx"] = build(sec, mfx, "Master Effect", t)
        side_chain(sec, c2, "Master Effect Side Chain Part", t)
        c2.skip("Master Effect Side Chain Part")
    elif c1["Master Effect Switch"]:
        mfx["Master Effect Type"]
        add(sec, DROPPED, "common.mfx", "Master Effect Type", f"type {type_name(t)} is not built in the effects plugins yet", t)
        mfx.finish("the Master Effect is not built yet", whole=True)
        c2.drop("Master Effect Side Chain Part", "the Master Effect is not built yet")
    else:
        mfx.finish("the Master Effect is off", whole=True)
        c2.drop("Master Effect Side Chain Part", "the Master Effect is off")
    for key in ("Master Effect Envelope Follower Gain", "Master Effect Envelope Follower Attack",
                "Master Effect Envelope Follower Release"):
        c2.drop(key, "the Master Effect's envelope follower is not converted yet")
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
        if t in BUILT:
            b.skip(f"{name} Type")
            b.skip(f"{name} Preset Number")
            built = build(sec, b, name, t)
            add(sec, APPROXIMATED, "common.c2", f"{name} Return", "the send and return laws are not measured yet",
                c2.peek(f"{name} Return"))
            if t == REV_X_HALL:
                add(sec, APPROXIMATED, b.label, "Reverb Type", "REV-X Hall as Hall A, a first version whose decay "
                    "is off for some settings (the effects fork's known difference 23)", t)
            if kind == "variation":
                side_chain(sec, c2, "Variation Side Chain Part", t)
                c2.skip("Variation Side Chain Part")
        else:
            b.skip(f"{name} Type")
            add(sec, DROPPED, b.label, f"{name} Type", f"type {type_name(t)} is not built in the effects plugins yet; "
                "its bus is kept, muted and without sends", t)
            b.finish(f"the {name} is not built yet", whole=True)
        out[kind] = (t, built, gain, pan)
    return out
