"""AN-X Part -> Oscairn Analog (org.oscairn.analog) patch.

Mapping: the Surge fork's plan (oscairn/surge, branch oscairn, doc/oscairn-plan.md), section 5
("Converting an AN-X Part") and the converter notes in section 10's implementation log; cited
below as "plan 10, <session>". Index values (times, levels, cutoffs, speeds) go through the
fitted tables in analog_tables.json. Every converted patch turns on the engine options that
match the reference (plan 10, commit "Take the reference-matching engine options from the
patch in the plugin").

What is mapped beyond the oscillators, filters and envelopes (plan 10, sixth and tenth sessions):
the filter and amplitude saturators (drive, asymmetry and the level correction after each) and
Voltage Drift (segment drift pitch, offset and cutoff).

Measured for the converter (not in the plan's tables): the Oscillator Pitch cents law (PITCH_CENTS) and the
Pitch LFO depth law (PITCH_DEPTH: half the pitch EG depth's cents each way, whatever the wave) and the filter
EG's sustained offset (the depth times the sustain level / 511) and a correction to the LPF24 cutoff table
(LP24_CUTOFF_FIX). The pitch
LFO is built on voice LFO 1 with its routings to the oscillators' pitch (`lfo` sets any voice LFO from an
LFO block's raw values: the filter, amplitude, oscillator and modifier LFOs can use it). Controller boxes on
the filters' cutoff and the pitch LFO's depth are anxcontrols.py's (its docstring has their law).

What is not mapped is reported, never guessed. No law in the plan: every other controller box destination (the
filter EG's depth, attack and decay, resonance, oscillator level, wave, frequency and the rest), every velocity sensitivity except the amplitude level's
(filter cutoff, resonance, saturator drive, oscillator out level, pulse width, EG depths and
times), Key Assign Mode, the wave folder (only three soft amounts fitted), the second FM and ring
levels. No plugin feature (plan 11): self sync and the wave shaper (entry 6), resonance
above index 96 (4), the folder above 96 and Hard (5). Not built in the converter although the
plugin can do it: voice LFO and envelope routings other than the pitch LFO's (pitch EG, oscillator, filter,
amplitude and modifier EGs and LFOs).
"""
import json
import math
import os

from .report import APPROXIMATED, Block, DROPPED, TODO, add
from .surge import MS, Patch

PLUGIN_ID = "org.oscairn.analog"

with open(os.path.join(os.path.dirname(__file__), "analog_tables.json")) as _f:
    TABLES = json.load(_f)["tables"]

OPTIONS = ("analogEnvelopeAttackClamp", "vcaVelocityAmplitudeLaw", "saturatorAlgebraicCurve", "lfoLongRelease",
           "filterCutoffRateMatch")
# Noise Generator Tone -> Noise Tilt Frequency (Surge units), Noise Tilt (dB) and the level change
# relative to tone 64 (dB), fitted at these tones, linear between (plan 10, tenth session).
NOISE_TONE = {0: (-14.34, -42.19, 7.46), 8: (-7.24, -19.51, 5.84), 16: (-2.11, -14.50, 5.29), 32: (3.22, -8.14, 3.51),
              48: (5.37, -3.79, 2.02), 64: (8.55, 0.0, 0.0), 80: (11.73, 2.54, -1.93), 96: (26.13, 4.48, -2.78),
              112: (38.44, 7.74, -5.29), 120: (44.39, 10.49, -7.91), 127: (50.10, 16.28, -14.46)}
# Ageing at -100 and +100 against 0: a fixed cutoff shift (semitones) and pulse duty shift
# (plan 10, tenth session: duty 0.2517 / 0.2538 / 0.2545); linear in between.
AGEING_CUTOFF = (0.16, -0.05)
AGEING_DUTY = (0.2517 - 0.2538, 0.2545 - 0.2538)

# Filter types: the Surge filter (type, subtype, resonance at index 0) and fitted cutoff table
# for each, as the plugin's fitted-table test renders them (plan 10, milestone 1).
FILTERS = {
    1: ("LPF24", 2, 0, 0.06, "cutoffLp24"), 2: ("LPF18", 3, 2, 0.0, "cutoffLp18"),
    3: ("LPF12", 3, 1, 0.0, "cutoffLp12"), 4: ("LPF6", 3, 0, 0.0, "cutoffLp6"),
    5: ("HPF24", 5, 2, 0.05, "cutoffHp24"), 6: ("HPF18", 35, 6, 0.0, "cutoffHp18"),
    7: ("HPF12", 20, 0, 0.0, "cutoffHp12"), 8: ("HPF6", 35, 4, 0.0, "cutoffHp6"),
    9: ("BPF12", 23, 0, 0.0, "cutoffBp12"), 10: ("BPF6", 6, 0, 0.0, "cutoffBp6"),
}
# Saturator drive (reference raw 0-80 = 0-60 dB in 0.75 dB steps) -> engine drive = offset + 0.75 dB x raw
# (plan 10, tenth session; plugin test "saturators against the reference"). Amp: offset -40.4 dB, asymmetry
# 0.115. Filter: offset by type (the engine filter's pass-band level against the reference's at the probed
# cutoff: LPF24 -42.1, the other LPFs -43.6, HPFs and BPFs measured at one cutoff each), asymmetry 0.254 after
# LPF24 and 0.253 after the others.
AMP_DRIVE = (-40.4, 0.115)
FILTER_DRIVE = {1: (-42.1, 0.254), 2: (-43.60, 0.253), 3: (-43.60, 0.253), 4: (-43.60, 0.253), 5: (-44.02, 0.253),
                6: (-38.46, 0.253), 7: (-40.49, 0.253), 8: (-38.96, 0.253), 9: (-41.71, 0.253), 10: (-45.43, 0.253)}
# Level correction (dB) after each saturator at drive raw 8, 16, 24, 32, 40, 48, 64, 80 (plan 10, tenth session;
# 0 at raw 0, where the saturator is off); the filter's was measured after LPF24.
SAT_RAW = [0, 8, 16, 24, 32, 40, 48, 64, 80]
AMP_SAT_GAIN = [0.0, 0.63, 0.89, 1.80, 1.24, 2.40, 3.25, 1.54, -0.33]
FILTER_SAT_GAIN = [0.0, 1.19, 1.30, 0.91, 1.54, 2.23, 2.16, -0.56, -2.00]
# Voltage Drift 0-127 (plan 10, sixth session): the reference's start-of-note pitch deviation and mean
# (cents) at the probed depths, and the cutoff deviation (semitones) at 64, 96 and 127; 0 at 0 (drift off is
# exact). The engine's segment drift scales its nodes by 1.22 (the instantaneous deviation is sqrt(2/3) of a
# node's), its offset is the mean, its time 2^2.508 s = 5.69 s.
DRIFT_PITCH = {0: (0.0,), 16: (0.9,), 32: (0.9,), 48: (1.8,), 64: (1.8,), 80: (3.6,), 96: (5.2,), 112: (10.5,), 127: (19.9,)}
DRIFT_MEAN = {0: (0.0,), 16: (0.1,), 32: (0.3,), 48: (1.2,), 64: (2.1,), 80: (3.4,), 96: (3.0,), 112: (4.0,), 127: (11.9,)}
DRIFT_CUTOFF = {0: (0.0,), 64: (0.30,), 96: (1.12,), 127: (5.5,)}
DRIFT_TIME = 2.508
# Oscillator Pitch: cents away from the centre (raw 504) against the raw distance d, linear between the
# knots and symmetric (measured on the reference, 80 values 1-504 from the centre, fit within 0.04 cents).
PITCH_CENTS = {0: (0.0,), 80: (8.0,), 124: (30.0,), 294: (200.0,), 394: (400.0,), 454: (700.0,), 504: (1200.0,)}
# Oscillator Pitch LFO Depth (and Pitch EG Depth): the swing in cents against the raw distance k from the
# centre (raw 247), symmetric, linear between the knots. The pitch EG moves the pitch by this much; the pitch
# LFO swings half of it each way, at every wave (measured on the reference: 24 raw values every 3 steps from
# 210 to 295 and every 8 from 0 to 494, LFO and EG alike; every sample within 0.4 cents of the knots). Below
# 247 the LFO is inverted.
PITCH_DEPTH = {k: (v,) for k, v in {
    0: 0.0, 1: 1.17, 3: 2.34, 4: 3.52, 6: 5.86, 7: 7.03,
    9: 8.5, 10: 9.38, 12: 11.72, 13: 12.89, 15: 15.23, 16: 15.24,
    17: 16.7, 18: 17.58, 19: 18.75, 21: 22.27, 22: 23.44, 23: 25.78,
    24: 28.13, 25: 29.59, 27: 33.98, 28: 35.16, 30: 39.84, 31: 42.19,
    33: 46.0, 34: 48.05, 36: 55.08, 37: 59.77, 39: 69.43, 41: 80.27,
    42: 84.38, 45: 99.61, 47: 110.16, 48: 114.85, 49: 120.12, 55: 150.0,
    57: 159.96, 63: 189.84, 65: 199.8, 71: 230.27, 73: 240.23, 79: 270.12,
    81: 280.08, 85: 300.0, 87: 319.93, 89: 339.84, 93: 379.7, 95: 400.2,
    97: 420.12, 103: 479.88, 105: 499.8, 111: 560.16, 113: 580.08, 119: 639.85,
    121: 659.77, 125: 699.63, 127: 720.12, 129: 740.04, 135: 799.8, 137: 819.73,
    143: 880.08, 145: 900.0, 151: 959.77, 153: 980.27, 159: 1040.04, 161: 1059.96,
    167: 1119.73, 169: 1140.23, 173: 1180.11, 175: 1200.07, 177: 1300.2, 183: 1600.2,
    185: 1699.8, 191: 1999.8, 193: 2100.0, 199: 2400.0, 201: 2500.2, 207: 2800.2,
    209: 2899.8, 215: 3199.81, 217: 3300.0, 223: 3599.99, 225: 3700.2, 231: 4000.19,
    233: 4099.8, 239: 4399.84, 241: 4500.0, 247: 4800.0}.items()}
# LFO waves (Saw, Square, Triangle, Sine, Random) -> Surge's voice LFO: shape (ramp, square, triangle,
# sine, sample and hold), the phase added to the LFO's own, and the sign of its depth. The saw rises from 0
# where Surge's ramp falls from its top, so it is the ramp, inverted, half a period on (plan 10, eighth session).
LFO_WAVES = {0: (3, 0.5, -1), 1: (2, 0.0, 1), 2: (1, 0.0, 1), 3: (0, 0.0, 1), 4: (5, 0.0, 1)}
LFO_PHASE = [0, 30, 45, 60, 90, 120, 135, 150, 180, 210, 225, 240, 270, 300, 315, 330]  # degrees
# Fade-in time constant (s) at its measured raw values, linear between; under 144 it halves every 16 steps
# (128 measured as about 0.25 s; the others are too fast to measure).
FADE_TAU = {144: 0.494, 160: 0.991, 176: 1.981, 192: 3.961, 200: 5.940, 208: 7.919, 214: 10.505}
# Filter EG depth: semitones of cutoff a step from 256 at full EG level, as the plugin's cutoff (measured on the
# reference: depths 256-446 at cutoff 384, 96-256 at 1008, and +-48 to +-128 at 400, 640, 800 and 1008 with ten
# sustain levels; 0.5024-0.5026 in each set, 0.11 semitone RMS, wherever the cutoff stays under about 4 kHz; above
# that the reference's sweep against the plugin's cutoff is not linear: up to 2 semitones off).
FEG_DEPTH = 0.5025
KEY_FOLLOW = [0.0, 1 / 3, 0.5, 2 / 3, 1.0, 2.0]  # Off, 1/3, 1/2, 2/3, 1, 2 octaves per octave
# Unison spread: the far-side position x for spread 1-15 (plan 10, sixth session).
SPREAD = [0, 0, 0.132, 0.132, 0.186, 0.261, 0.291, 0.342, 0.385, 0.439, 0.486, 0.527, 0.584, 0.624, 0.675, 0.717]
# Key-on delay note lengths 5-21 in beats (16th ... 4th x 8).
NOTE_BEATS = [0.25, 1 / 3, 0.375, 0.5, 2 / 3, 0.75, 1, 4 / 3, 1.5, 2, 8 / 3, 3, 4, 5, 6, 7, 8]
MODERN = 8  # Surge oscillator type
# Envelope attack under index 96, where the amp attack table stops at its first knot (about 50 ms):
# Surge's analog-mode attack whose onset-to-90 % time at note 96 matches the reference's mean of five
# or more renders per knot (1 ms RMS). Below 40 the reference jitters by 1-2 ms between repeats
# (8-32 average 5 ms); index 0 is 2.0 ms. Index 96 is the table's first value.
SHORT_ATTACK = {0: -6.601, 40: -4.590, 48: -4.396, 56: -3.921, 64: -3.518, 72: -3.352, 80: -2.942, 88: -2.396,
                96: -2.053}
# LPF24 cutoff: the converter's correction (semitones) to the plugin's cutoffLp24, linear between these raw values
# and held past the ends. Measured: a saw at keys 48, 60 and 72 through the reference's LPF24 (resonance 0, EG depth
# 256, key follow off), its harmonics up to 19 kHz matched to the plugin's LPF24 swept in cutoff with the level held
# at the pass band's; the mean of the three keys (the same within 0.05 semitone up to raw 740). Above 740 the two
# filters' shapes differ: the best match is 1-3 dB RMS at raw 820-900 and the keys spread up to 1.7 semitones at 860.
LP24_CUTOFF_FIX = {300: -1.62, 320: 0.35, 340: 0.45, 380: 0.14, 420: 0.25, 460: 0.22, 500: 0.18, 540: 0.18, 580: 0.15,
                   620: 0.07, 660: 0.02, 700: -0.08, 740: -0.11, 764: -0.22, 788: -0.49, 812: -1.03, 836: -1.76,
                   860: -2.66, 884: -1.66, 908: -1.26, 932: -1.09, 956: -1.14, 980: -1.63, 1004: -2.26, 1020: -2.36}


def table(name, index, section, label, key):
    """The fitted value at an index; approximated (and reported) outside the checked range."""
    t = TABLES[name]
    lo, hi = t["checked"]
    if not lo <= index <= hi:
        add(section, APPROXIMATED, label, key, f"index outside the fitted table's checked range {lo}-{hi}", index)
    return t["values"][max(0, min(len(t["values"]) - 1, index))]


def attack(index, section, label, key):
    """An envelope attack time: the amp attack table, or the short-attack knots under it."""
    if index >= 96:
        return table("ampAttack", index, section, label, key)
    add(section, APPROXIMATED, label, key, "under the amp attack table: from averaged renders", index)
    return _knots({k: (v,) for k, v in SHORT_ATTACK.items()}, index)[0]


def _knots(table_, x):
    """Linear between the knots of {x: tuple}."""
    keys = sorted(table_)
    x = max(keys[0], min(keys[-1], x))
    hi = next(k for k in keys if k >= x)
    lo = max(k for k in keys if k <= x)
    t = 0 if hi == lo else (x - lo) / (hi - lo)
    return tuple(a + (b - a) * t for a, b in zip(table_[lo], table_[hi]))


_fix = {k: (v,) for k, v in LP24_CUTOFF_FIX.items()}
TABLES["cutoffLp24"]["values"] = [v + _knots(_fix, i)[0] for i, v in enumerate(TABLES["cutoffLp24"]["values"])]
TABLES["cutoffLp24"]["checked"] = [300, 1020]


def _gain(gains, raw):
    """The saturator level correction (dB) at a drive, linear between the measured ones."""
    return _knots({r: (g,) for r, g in zip(SAT_RAW, gains)}, raw)[0]


def pitch_depth(raw):
    """Oscillator Pitch EG or LFO Depth in cents (the EG's whole move; the LFO swings half of it): signed."""
    return math.copysign(_knots(PITCH_DEPTH, abs(raw - 247))[0], raw - 247)


def lfo(patch, n, section, label, name, wave, speed, reset, phase, delay, fade):
    """Surge's voice LFO n (0-5, `a_lfo{n}_*`, source `lfo{n + 1}`) set from an LFO block's raw values
    (name: the block's label in the report). Returns the sign its depth must have."""
    shape, offset, sign = LFO_WAVES[wave]
    p = f"a_lfo{n}_"
    patch.set(p + "shape", shape)
    patch.set(p + "rate", table("lfoSpeed", speed, section, label, name + " Speed"))
    patch.set(p + "trigmode", 1 if reset else 0)
    if not reset:
        add(section, APPROXIMATED, label, name + " Key On Reset", "free-running: the reference's phase at a note's start is not measured", 0)
    patch.set(p + "phase", (LFO_PHASE[phase] / 360 + offset) % 1)
    if delay:  # switch-on time 0.6656 (raw / 24)^1.5 s, measured at 4-80 (plan 10, eighth session)
        patch.set(p + "delay", math.log2(0.6656 * (delay / 24) ** 1.5), deactivated=0)
        if not 4 <= delay <= 80:
            add(section, APPROXIMATED, label, name + " Delay Time", "outside the measured 4-80", delay)
    if fade:  # an analog-mode envelope's attack: tau = 2^(a - 2) s, 0.957 tau fits the 1.543 target (plan 10, seventh session)
        tau = (0.494 * 2 ** ((fade - 144) / 16) if fade < 144 else _knots({k: (v,) for k, v in FADE_TAU.items()}, fade)[0])
        patch.set(p + "envmode", 1)
        patch.set(p + "attack", math.log2(0.957 * tau) + 2)
        if fade < 144:
            add(section, APPROXIMATED, label, name + " Fade In Time", "under the measured 144: halving every 16 steps", fade)
        if delay:
            add(section, APPROXIMATED, label, name + " Fade In Time", "with a delay: whether the fade starts after it is not measured", fade)
    return sign


def _ageing(age, pair):
    return pair[0] * -age / 100 if age < 0 else pair[1] * age / 100


def _centred(block, key, centre):
    return block.peek(key) == centre


def _unused(block, keys):
    """Parameters that have no effect while what they modulate has no depth."""
    for k in keys:
        block.skip(k)


EG = ["Attack Time", "Decay Time", "Sustain Level", "Release Time"]
LFO = ["Wave", "Speed", "Key On Reset", "Phase", "Delay Time", "Fade In Time"]


CONTEXTS = 16  # the plugin's sound contexts (0.4): its snapshot has a line for each


def snapshot(state, name):
    """The plugin's sound-contexts snapshot as it saves one ("oscairn-analog-sounds-2"): the
    patch state as its one sound, its Output Bus Main (0), then the patch in hex, every channel on
    it, the other slots free."""
    from .oscairn import _quoted
    return (f"oscairn-analog-sounds-2\n1 {_quoted(name)} 0 {state.hex()}\n" + "0\n" * (CONTEXTS - 1) + "0 " * 16 + "\n").encode()


def convert(a, pb, section, portamento_master, name, offsets=None):
    """The patch state bytes of build() (the controller boxes not applied)."""
    return build(a, pb, section, portamento_master, name, offsets)[0].state()


# Part and Performance offsets (each Part offset's sum with the Performance's, units from 64):
# raw cutoff steps and semitones of filter EG depth per unit, measured on the reference.
CUTOFF_OFFSET_STEPS, FEG_DEPTH_OFFSET_ST = 16, 1.60


def build(a, pb, section, portamento_master, name, offsets=None):
    """a: the part's AN-X engine data (raw blocks); pb: its part blocks (report.Block by name);
    offsets: {"Filter Cutoff Frequency": units, "FEG Depth": units}, the Part's and the Performance's added.
    Returns the Patch and the anxcontrols.Boxes that take the part's controller boxes (their finish() writes
    the sources' resting positions into the patch)."""
    from .anxcontrols import Boxes
    patch = Patch(name)
    for o in OPTIONS:
        patch.option(o)
    patch.set("a_lowcut", -72, deactivated=1)  # plan 10, fourth session: no scene highpass
    patch.set("a_drift", 0)  # plan 10, sixth session: Surge's own drift stays off
    patch.set("a_fb_config", 0)  # Serial 1 (plan 5)

    c = Block(section, "anx.common", a["common"])
    osc = [Block(section, "anx.osc", o["osc"], f"anx.osc[{i + 1}]", instance=i) for i, o in enumerate(a["osc"])]
    osw = [Block(section, "anx.oscsw", o["sw"], f"anx.oscsw[{i + 1}]") for i, o in enumerate(a["osc"])]
    flt = [Block(section, "anx.filt", f["filt"], f"anx.filt[{i + 1}]", instance=i) for i, f in enumerate(a["filt"])]
    fsw = [Block(section, "anx.filtsw", f["sw"], f"anx.filtsw[{i + 1}]") for i, f in enumerate(a["filt"])]
    fold = Block(section, "anx.fold", a["fold"])
    vca_gain_db = 0.0

    # Voice: unison (plan 10, sixth session), OSC reset, key-on delay (ninth session).
    voices = {0: 1, 1: 2, 2: 4}.get(c["Unison"], 1)
    patch.set("a_unison_voices", voices)
    detune, spread = c["Unison Detune"], c["Unison Spread"]
    patch.set("a_unison_detune", 0.9975 * detune / 100)
    patch.set("a_unison_spread", SPREAD[spread])
    if voices > 1 and spread not in (0, 4, 8, 15):
        add(section, APPROXIMATED, "anx.common", "Unison Spread", "between the plugin-checked spreads 4, 8 and 15", spread)
    c.skip("reserved")
    reset = c["OSC Reset"]
    for n in range(3):
        patch.set(f"a_osc{n + 1}_retrigger", 1 if reset in (1, 3) else 0)
    if reset == 2:
        add(section, APPROXIMATED, "anx.common", "OSC Reset", "Tune maps to nothing (plan 10, sixth session)", reset)
    kod, sync, length = c["Key On Delay Time Length"], c["Key On Delay Tempo Sync Switch"], c["Key On Delay Note Length"]
    if sync:
        beats = NOTE_BEATS[max(0, min(16, length - 5))]
        patch.set("a_keyon_delay", math.log2(beats * 0.5), deactivated=0, temposync=1)
    elif kod:
        patch.set("a_keyon_delay", table("keyOnDelay", kod, section, "anx.common", "Key On Delay Time Length"), deactivated=0)
    drift = c["Voltage Drift"]
    if drift:
        patch.set("a_segdrift_pitch", 1.22 * _knots(DRIFT_PITCH, drift)[0] / 100)
        patch.set("a_segdrift_offset", _knots(DRIFT_MEAN, drift)[0] / 100)
        patch.set("a_segdrift_cutoff", 1.22 * _knots(DRIFT_CUTOFF, drift)[0])
        patch.set("a_segdrift_time", DRIFT_TIME)
        if drift not in DRIFT_PITCH or drift < 64:
            add(section, APPROXIMATED, "anx.common", "Voltage Drift", "between the probed depths (16 apart; the cutoff only from 64)", drift)
    age = c["Ageing"] - 100
    if age:
        add(section, APPROXIMATED, "anx.common", "Ageing", "folded into cutoff and pulse width: measured at -100 and +100 only", age)
    for k in ("Random Pan Depth", "Alternate Pan Depth", "Scaling Pan Depth"):
        c.drop(k, "pan routings are not converted yet")

    # Oscillators -> Modern (plan 10, sixth session: Saw2 is saw 100 % plus sine -18.6 % and
    # +1.18 dB; pulse width = raw / 256 (raw 128 is exactly symmetric on the reference); square, triangle and sine are Modern's).
    for n, o in enumerate(osc, 1):
        p = f"a_osc{n}_"
        wave = o["Oscillator Wave"]
        patch.set(p + "type", MODERN)
        saw, pulse, tri, deform = {0: (1, 0, 0, 0), 1: (1, 0, -0.186, 2), 2: (0, 1, 0, 0),
                                   3: (0, 0, 1, 0), 4: (0, 0, 1, 2)}.get(wave, (1, 0, 0, 0))
        patch.set(p + "param0", saw, deactivated=0)
        patch.set(p + "param1", pulse, deactivated=0)
        patch.set(p + "param2", tri, deform_type=deform, deactivated=0)  # no attribute loads as switched off
        patch.set(p + "param3", max(0.0, min(1.0, o["Oscillator Pulse Width"] / 256 + _ageing(age, AGEING_DUTY))))
        patch.set(p + "param4", 0)
        patch.set(p + "param5", 0.2)
        patch.set_type(p + "param6", 0, 1)
        patch.set(p + "octave", o["Oscillator Octave"] - 3)
        d = o["Oscillator Pitch"] - 504
        cents = math.copysign(_knots(PITCH_CENTS, abs(d))[0], d)
        if abs(cents) > 700:  # Surge's pitch holds +-7 semitones; extended it holds 12 times the stored value
            patch.set(p + "pitch", cents / 1200, extend_range=1)
        else:
            patch.set(p + "pitch", cents / 100)
        level = o["Oscillator Out Level"]
        amp = table("osc1Level", level, section, o.label, "Oscillator Out Level") if level >= 80 else \
            TABLES["osc1Level"]["values"][80] * level / 80
        if 0 < level < 80:
            add(section, APPROXIMATED, o.label, "Oscillator Out Level", "below the table's range: linear to silence", level)
        if wave == 1:
            amp *= 10 ** (1.18 / 20)
        patch.set(f"a_level_o{n}", min(amp, 1.0))
        patch.set(f"a_mute_o{n}", 1 if level == 0 else 0)
        patch.set(f"a_postfilter_o{n}", o["Oscillator Out Select"])  # Amp: after the filters
        patch.set(f"a_invert_o{n}", o["Oscillator Out Invert Enable"])
        for k in ("Oscillator Self Sync Pitch", "Oscillator Wave Shaper", "Oscillator FM Level", "Oscillator Ring Level"):
            o.drop(k, "no model yet (plan 10, sixth session)" if "Sync" in k or "Shaper" in k else "per-link FM and ring are not built yet")
        for k in list(o.values):
            if "Velocity Sensitivity" in k:
                o.drop(k, "velocity routings are not converted yet")
        eg_used = not all(_centred(o, k, v) for k, v in (("Oscillator Self Sync EG Depth", 256), ("Oscillator Pulse Width EG Depth", 128), ("Oscillator Wave Shaper EG Depth", 128)))
        lfo_used = not all(_centred(o, k, v) for k, v in (("Oscillator Self Sync LFO Depth", 256), ("Oscillator Pulse Width LFO Depth", 128), ("Oscillator Wave Shaper LFO Depth", 128)))
        for k in ("Oscillator Self Sync EG Depth", "Oscillator Pulse Width EG Depth", "Oscillator Wave Shaper EG Depth",
                  "Oscillator Self Sync LFO Depth", "Oscillator Pulse Width LFO Depth", "Oscillator Wave Shaper LFO Depth"):
            o.drop(k, "oscillator EG and LFO routings are not converted yet")
        for k in EG:
            (o.drop if eg_used else o.skip)("Oscillator EG " + k)
        for k in LFO:
            (o.drop if lfo_used else o.skip)("Oscillator LFO " + k)
        for d in range(3):
            o.drop(f"Part LFO Destination {d + 1} Depth Ratio", "the Part LFO is not converted yet")
    pitch_eg_used = not all(_centred(o, "Oscillator Pitch EG Depth", 247) for o in osc)
    pitch_lfo_used = not all(_centred(o, "Oscillator Pitch LFO Depth", 247) for o in osc)
    for o in osc:
        if o.changed("Oscillator Pitch EG Depth"):
            add(section, TODO, o.label, "Oscillator Pitch EG Depth", "the pitch EG is not built here yet (its depth law is in PITCH_DEPTH)", o.peek("Oscillator Pitch EG Depth"))
        o.skip("Oscillator Pitch EG Depth")
    for k in EG + ["Time Velocity Sensitivity"]:
        (c.drop if pitch_eg_used else c.skip)("Pitch EG " + k)
    if pitch_lfo_used:  # voice LFO 1 -> each oscillator's pitch, at half the depth law's cents each way
        sign = lfo(patch, 0, section, "anx.common", "Pitch LFO", c["Pitch LFO Wave"], c["Pitch LFO Speed"], c["Pitch LFO Key On Reset"],
                   c["Pitch LFO Phase"], c["Pitch LFO Delay Time"], c["Pitch LFO Fade In Time"])
        for n, o in enumerate(osc, 1):
            raw = o["Oscillator Pitch LFO Depth"]
            if raw != 247:
                extended = patch.root.find(f"parameters/a_osc{n}_pitch").get("extend_range") == "1"
                # Surge stores a pitch routing's depth in the parameter's units: semitones, or twelfths of them when extended
                patch.modulate(MS["lfo1"], f"a_osc{n}_pitch", sign * pitch_depth(raw) / 2 / (1200 if extended else 100))
    else:
        for o in osc:
            o.skip("Oscillator Pitch LFO Depth")
        for k in LFO:
            c.skip("Pitch LFO " + k)

    # Noise: the oscillator level curve plus 0.45 dB (plan 10, fourth session, approximate).
    nl = c["Noise Generator Out Level"]
    if nl:
        amp = TABLES["osc1Level"]["values"][max(80, nl)] * 10 ** (0.45 / 20)
        if nl < 80:
            amp *= nl / 80
        freq, tilt, gain_db = _knots(NOISE_TONE, c["Noise Generator Tone"])
        if tilt:
            patch.set("a_noise_tilt", tilt)
            patch.set("a_noise_tilt_freq", freq)
        amp *= 10 ** (gain_db / 20)
        if amp > 1:
            add(section, APPROXIMATED, "anx.common", "Noise Generator Tone", "its level correction held at the noise's full level", c.peek("Noise Generator Tone"))
        patch.set("a_level_noise", min(amp, 1.0))
        patch.set("a_mute_noise", 0)
        patch.set("a_postfilter_noise", c["Noise Generator Out Select"])
        add(section, APPROXIMATED, "anx.common", "Noise Generator Out Level", "noise level table not committed (plan 10, fourth session)", nl)
    else:
        for k in ("Noise Generator Out Select", "Noise Generator Tone"):
            c.skip(k)
    c.drop("Noise Generator Out Level Velocity Sensitivity", "velocity routings are not converted yet")

    # Filters 1 and 2 in series.
    cut_n, dep_n = (offsets or {}).get("Filter Cutoff Frequency", 0), (offsets or {}).get("FEG Depth", 0)
    for key, n in (("Filter Cutoff Frequency", cut_n), ("FEG Depth", dep_n)):
        if n:
            add(section, APPROXIMATED, "part.p2", key, "with the Performance's, on both filters: which filters the reference offsets is not known", n)
    for n, f in enumerate(flt, 1):
        p = f"a_filter{n}_"
        t = f["Filter Type"]
        if t == 0 or t not in FILTERS:
            patch.set(p + "type", 0)
            for k in ("Filter Cutoff", "Filter Resonance", "Filter Cutoff EG Depth", "Filter Cutoff Key Follow"):
                f.skip(k)
        else:
            label, ftype, sub, res0, tname = FILTERS[t]
            patch.set(p + "type", ftype)
            patch.set(p + "subtype", sub)
            raw = max(0, min(len(TABLES[tname]["values"]) - 1, f["Filter Cutoff"] + CUTOFF_OFFSET_STEPS * cut_n))
            patch.set(p + "cutoff", table(tname, raw, section, f.label, "Filter Cutoff") + _ageing(age, AGEING_CUTOFF))
            res = f["Filter Resonance"]
            patch.set(p + "resonance", res0 + (1 - res0) * res / 255)
            if res and t not in (4, 8):
                add(section, APPROXIMATED, f.label, "Filter Resonance", "resonance curve recorded but not fitted (plan 10, fourth session)", res)
            depth = f["Filter Cutoff EG Depth"] - 256
            patch.set(p + "envmod", max(-96, min(96, depth * FEG_DEPTH + FEG_DEPTH_OFFSET_ST * dep_n)))
            if depth:
                add(section, APPROXIMATED, f.label, "Filter Cutoff EG Depth", "depth law measured where the cutoff stays under about 4 kHz", depth)
            kf = f["Filter Cutoff Key Follow"]
            patch.set(p + "keytrack", min(1.0, KEY_FOLLOW[min(kf, 5)]))
            if kf == 5:
                add(section, APPROXIMATED, f.label, "Filter Cutoff Key Follow", "2 octaves per octave clamped to Surge's 100 %", kf)
        if n == 2:
            patch.set("a_f2_cf_is_offset", 0)
        vca_gain_db += (f["Filter Out Level"] - 64) * 0.375  # folded into the VCA (plan 10, fourth session)
        f.drop("Filter Cutoff LFO Depth", "LFO routings are not converted yet")
        drive = f["Filter Saturator Drive"]
        if drive and t in FILTER_DRIVE:  # the reference bypasses a saturator whose filter is Thru
            offset, asym = FILTER_DRIVE[t]
            patch.set(p + "drive", offset + 0.75 * min(drive, 80), deactivated=0)
            patch.set(p + "drive_asym", asym)
            patch.set(p + "output_gain", _gain(FILTER_SAT_GAIN, drive))
            if t > 4:
                add(section, APPROXIMATED, f.label, "Filter Saturator Drive", "offset measured at one cutoff for this type; gain after LPF24", drive)
        for k in list(f.values):
            if "Velocity Sensitivity" in k:
                f.drop(k, "velocity routings are not converted yet")
        for d in range(3):
            f.drop(f"Part LFO Destination {d + 1} Depth Ratio", "the Part LFO is not converted yet")
    filter_lfo_used = any(f.changed("Filter Cutoff LFO Depth") for f in flt)

    # Filter EG -> Surge's filter EG in analog mode: attack on the amp table, decay and release on
    # the pitch EG tables, which it shares (plan 10, fifth session).
    patch.set("a_env2_mode", 1)
    patch.set("a_env2_attack", attack(c["Filter Cutoff EG Attack Time"], section, "anx.common", "Filter Cutoff EG Attack Time"))
    patch.set("a_env2_decay", table("pitchEgDecay", c["Filter Cutoff EG Decay Time"], section, "anx.common", "Filter Cutoff EG Decay Time"))
    patch.set("a_env2_release", table("pitchEgRelease", c["Filter Cutoff EG Release Time"], section, "anx.common", "Filter Cutoff EG Release Time"))
    # The reference holds depth x level / 511 (8 depths at 4 cutoffs, within 1.2 semitones RMS); Surge's
    # analog-mode EG settles at the square of its sustain parameter, hence the square root.
    patch.set("a_env2_sustain", math.sqrt(c["Filter Cutoff EG Sustain Level"] / 511))
    c.drop("Filter Cutoff EG Time Velocity Sensitivity", "velocity routings are not converted yet")
    for k in LFO:
        (c.drop if filter_lfo_used else c.skip)("Filter Cutoff LFO " + k)

    # Amplitude. The scene volume at 0 dB, not Surge's -3 dB default: the amp level table was fitted
    # with it there (a converted level probe matches its reference within 0.1 dB).
    patch.set("a_volume", 1.0)
    lvl = c["Amplitude Level"]
    patch.set("a_vca_level", table("ampLevel", lvl, section, "anx.common", "Amplitude Level") + vca_gain_db)
    s = c["Amplitude Level Velocity Sensitivity"] - 256
    if s > 0:  # Velocity > VCA Gain = -12 k dB: k = 2^((S - 128)/64), 128 / (256 - S) above +192 (plan 10, ninth and tenth sessions)
        patch.set("a_vca_velsense", -12 * (2 ** ((s - 128) / 64) if s <= 192 else 128 / (256 - s)))
    elif s < 0:
        add(section, DROPPED, "anx.common", "Amplitude Level Velocity Sensitivity", "negative sensitivity not covered (plan 10, ninth session)", s)
    patch.set("a_env1_mode", 1)  # analog, as every amp EG table was fitted (plan 10)
    patch.set("a_env1_attack", attack(c["Amplitude EG Attack Time"], section, "anx.common", "Amplitude EG Attack Time"))
    patch.set("a_env1_decay", table("ampDecay", c["Amplitude EG Decay Time"], section, "anx.common", "Amplitude EG Decay Time"))
    patch.set("a_env1_release", table("ampRelease", c["Amplitude EG Release Time"], section, "anx.common", "Amplitude EG Release Time"))
    # The reference holds level / 511 in amplitude (12 levels, within 0.05 dB); Surge's analog-mode EG
    # settles at the square of its sustain parameter, hence the square root.
    patch.set("a_env1_sustain", math.sqrt(c["Amplitude EG Sustain Level"] / 511))
    c.drop("Amplitude EG Time Velocity Sensitivity", "velocity routings are not converted yet")
    drive = c["Amplitude Saturator Drive"]
    if drive:
        patch.set("a_amp_drive", AMP_DRIVE[0] + 0.75 * min(drive, 80), deactivated=0)
        patch.set("a_amp_drive_asym", AMP_DRIVE[1])
        patch.set("a_vca_level", patch.get("a_vca_level") + _gain(AMP_SAT_GAIN, drive))
    c.drop("Amplitude Level Key Follow", "keytrack routing is not converted yet")
    amp_lfo_used = c.changed("Amplitude Level LFO Depth")
    c.drop("Amplitude Level LFO Depth", "LFO routings are not converted yet")
    for k in LFO:
        (c.drop if amp_lfo_used else c.skip)("Amplitude LFO " + k)

    # Wave folder and its modulators.
    folder_used = fold.changed("Modifier Wave Folder") or fold.peek("Modifier Wave Folder") != 0
    for k in ("Modifier Wave Folder", "Modifier Wave Folder Velocity Sensitivity", "Modifier Wave Folder EG Depth",
              "Modifier Wave Folder LFO Depth"):
        fold.drop(k, "the wave folder is not converted yet")
    mod_eg = folder_used and fold.changed("Modifier Wave Folder EG Depth")
    mod_lfo = folder_used and fold.changed("Modifier Wave Folder LFO Depth")
    for k in ("Modifier Wave Folder Texture", "Modifier Wave Folder Type"):
        (fold.drop if folder_used else fold.skip)(k)
    for k in EG + ["Time Velocity Sensitivity"]:
        (fold.drop if mod_eg else fold.skip)("Modifier EG " + k)
    for k in LFO:
        (fold.drop if mod_lfo else fold.skip)("Modifier LFO " + k)

    # Switch blocks: which controller sets and LFO boxes reach each oscillator and filter.
    for b in osw + fsw:
        for k in b.values:
            b.skip(k)  # they matter only with controller and Part LFO routings, reported there

    # Part-level values the engine holds: mono/poly, portamento, pitch bend.
    p1, p3 = pb["p1"], pb["p3"]
    mono, porta = p1["Mono/Poly Mode"] == 0, p1["Portamento Switch"] and portamento_master
    fingered = p3["Portamento Mode"] == 0
    # Mono plays legato: a key down while another is held glides without restarting the envelopes
    # (measured: no dip or re-brightening at the second note), so Surge's single-trigger modes.
    patch.set("a_polymode", (4 if fingered and porta else 2) if mono else 0)
    # 16 (Jacob's choice: the reference's analog engine plays 12 voices, its larger model 16).
    # Surge's limit counts voices, each unison copy one (a note with Unison 2 takes two), as the
    # reference's own count may (not measured). Mono plays one note whatever the limit, and the
    # host's voice budget can shed voices below it.
    patch.set("polylimit", 16)
    if porta:
        # Rate 1, Time 1, Rate 2, Time 2: constant rate or time, the "2" modes with the octave limit (plan 10, tenth session)
        mode = p3["Portamento Time Mode"]
        patch.set("a_portamento", table("portamentoTime", p3["Portamento Time"], section, "part.p3", "Portamento Time"),
                  porta_const_rate=int(mode in (0, 2)))
        if mode >= 2:
            patch.set("a_portamento_octave_limit", 1)
    else:
        p3.skip("Portamento Time")
        p3.skip("Portamento Time Mode")
    p1.drop("Key Assign Mode", "no law measured (the plugin has a repeated-key mode; how the reference differs is not probed)")
    up, down = p3["Pitch Bend Range Upper"] - 64, p3["Pitch Bend Range Lower"] - 64
    patch.set("a_pbrange_up", max(0, min(24, up)))
    patch.set("a_pbrange_dn", max(0, min(24, -down)))
    if not (0 <= up <= 24 and -24 <= down <= 0):
        add(section, APPROXIMATED, "part.p3", "Pitch Bend Range", "Surge bends up and down only, at most 24", f"{up}/{down}")
    for b in (c, fold, *osc, *flt):
        b.finish()
    filters = [(n, FILTERS[f.peek("Filter Type")][4],
                max(0, min(len(TABLES[FILTERS[f.peek("Filter Type")][4]]["values"]) - 1, f.peek("Filter Cutoff") + CUTOFF_OFFSET_STEPS * cut_n)),
                _ageing(age, AGEING_CUTOFF), f.peek("Filter Cutoff EG Depth") + FEG_DEPTH_OFFSET_ST * dep_n / FEG_DEPTH, fsw[n - 1].values)
               for n, f in enumerate(flt, 1) if f.peek("Filter Type") in FILTERS]
    oscillators = [(n, o.peek("Oscillator Pitch LFO Depth"), o.peek("Oscillator Out Level") > 0, osw[n - 1].values)
                   for n, o in enumerate(osc, 1)]
    lfo_raw = tuple(c.peek(f"Pitch LFO {k}") for k in ("Wave", "Speed", "Key On Reset", "Phase", "Delay Time", "Fade In Time"))
    return patch, Boxes(patch, section, filters, oscillators, lfo_raw)
