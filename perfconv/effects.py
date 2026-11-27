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
* Types 01 02, 01 30 and 01 01 (Hall B, Stage A and Hall C, one parameter table): reverb time index
  0-69 by the table of 0.1 s steps to 5.0 s, 0.5 s to 10 s, 1 s to 20 s, then 25 and 30 s; diffusion
  and density as stored; initial delay and reverb delay as Hall's initial delay; HPF and LPF on the
  Master EQ's frequency scale; ER/Rev balance v - 64; high damp v / 10; Dry/Wet v - 64 as the
  delays' (Mix, from Reverb 0.6.1; on the Reverb and Variation buses it is fully wet, +63). Feedback Level
  has no target.
* Types 01 03, 01 13 and 01 21 (HD Hall, HD Room and HD Plate as Hall D, Room A and Plate A, Reverb 0.7.0; Reverb Bus
  only): reverb time as the tank types'; room size (plate type) as stored, to 4 (plate 2); initial delay as Hall's; high
  damp frequency and the EQ frequencies on the Master EQ's scale; high ratio v / 10; EQ gains v - 64 dB. Parameters 5
  and 7-12 are always 0 and have no target; the plugin has no Mix, so a bus needs no Dry/Wet handling.
* The delays (Cross, Tempo Cross, Tempo Mono, Tempo Stereo, L/R and L/C/R Delay): times in ms
  v / 10 (0.1-1,638.3 ms), the tempo types' times as Table #13's note index (0-19, as stored);
  feedback, lag, L/R diffusion and dry/wet v - 64 (-63..+63; dry/wet D63>W..D<W63); input select
  as stored; high damping v / 10; L/C/R's level C as stored; every type's EQ (parameters 13-16):
  low and high shelf frequency Table #3 (the Master EQ's scale) at v, gains v - 64 dB.
* Speeds of the tremolo and rotary types: s(i) = step(i) x 44100 / 2^24 Hz, step(i) = 16 i up to
  63, then 1024 + 32 (i - 64), 1472 + 64 (i - 77), 2304 + 128 (i - 89), 4096 + 256 (i - 102),
  7424 + 512 (i - 114) and 14080 + 1024 (i - 126) from 64, 77, 89, 102, 114 and 126 (Table #1
  prints these to 0.01 Hz).
* ROTARY SPEAKER 1 (Rotary A): Speed Control (parameter 16) 0 slow, 1 fast; the four speeds s(i);
  rotor and horn ramp times 0.1 v s; depths 100 v / 127 %; balance 100 (v - 64) / 63 %; EQ shelves
  Table #3 at v, gains v - 64 dB; mic angle 3 v degrees (the plugin steps the depths, balance and
  angle itself).
* AUTO PAN: speed s(v); L/R depth 100 trunc(32768 v / 127) / 32768 %; F/R depth
  100 floor(v / 4) / 31 %; direction, wave and input mode as stored; low, high and mid frequency
  Table #3 at v, gains v - 64 dB, mid width v / 10.
* TREMOLO: speed s(v); AM depth as Auto Pan's L/R depth, PM depth as its F/R depth; the EQ as Auto
  Pan's; phase difference 3 (v - 64) degrees from 64 up, 180 (v - 62.5) / 58.5 below, snapped to
  the nearest of 90 q + 0, 30, 45 or 60 degrees (-180..180, a tie to the one nearer 0, -180 as 180).

* The chorus family (plan section 15): speed s(v) as the tremolo's but not held to 39.7 Hz; depths as stored; feedback
  v - 64; delay offsets in ms by Table #2 (0.1 ms steps to 10 ms, then 1.1 to 1.6 ms steps to 50 ms); the EQ as the
  tremolo's; Mix clamp(v - 64, -63, 63), always +63 on the Variation bus (the reference plays the family wet only
  there); Ensemble Detune: detune v - 64 cents, the shelves Table #3 at v with gains v - 64 dB.

State is the plugins' text state: `oscairn-effects-1 <plugin id>`, then `id=value` lines, the Mode
parameter (ID 1) first and each mode's parameter i as ID mode << 8 | i.
"""
import json
import math
import os

from . import pfm
from .report import APPROXIMATED, DROPPED, Block, add

PLUGIN_FILE = "oscairn-effects.clap"
EQ = "org.oscairn.effects.eq"
DELAY = "org.oscairn.effects.delay"
DYNAMICS = "org.oscairn.effects.dynamics"
REVERB = "org.oscairn.effects.reverb"
TREMOLO_ROTARY = "org.oscairn.effects.tremolo-rotary"
CHORUS = "org.oscairn.effects.chorus"
# The chorus plugin's own version series the converter writes (its descriptor says 0.2.0, in bundle package 0.3.1).
# On the next bundle: if the plugin's own version moves out of this series, change this constant (performance.SUPPORTED
# and the test repository's packages in tests/make_repository.sh follow it by hand); nothing else names it.
CHORUS_SERIES = "0.2"
AMP_CHAIN_PLUGIN = "org.oscairn.effects.amp-chain"
# The amp chain plugin's own version series (its descriptor says 0.2.0, in bundle package 0.3.3). On the next bundle: if its
# version moves out of this series, change this constant (performance.SUPPORTED and tests/make_repository.sh follow by hand).
AMP_CHAIN_SERIES = "0.2"
AMP_CHAIN_A_MODE = 1
FIVE_BAND, TWO_BAND, THREE_BAND, MASTER_EQ = 1, 2, 3, 4  # the EQ plugin's modes
TEMPO_CROSS, CROSS, TEMPO_STEREO, LR, LCR, TEMPO_MONO = 1, 2, 3, 4, 5, 6  # the delay plugin's modes
CIRCUIT_COMPRESSOR, COMPRESSOR_A_MODE = 1, 2  # the dynamics plugin's modes
# The dynamics plugin's own version series the converter writes (its descriptor says 0.3.0, in bundle package 0.3.4, which
# adds Compressor A). On the next bundle: if its version moves out of this series, change this constant (performance.SUPPORTED
# and the test repository's packages in tests/make_repository.sh follow it by hand); nothing else names it.
DYNAMICS_SERIES = "0.3"
HALL_A, HALL_B, STAGE_A, HALL_C = 3, 4, 5, 6  # the reverb plugin's modes (4-6 from Reverb 0.6.0, with a Mix from 0.6.1)
HD_HALL, HD_ROOM, HD_PLATE = 7, 8, 9  # Hall D, Room A and Plate A, from Reverb 0.7.0 (no Mix)
ROTARY_A, AUTO_PAN_MODE, TREMOLO_MODE = 1, 2, 3  # the tremolo & rotary plugin's modes
CHORUS_A_MODE, CHORUS_B_MODE, DUAL_MODULATOR_MODE, CHORUS_C_MODE, ENSEMBLE_DETUNE_MODE = 1, 2, 3, 4, 5  # the chorus plugin's
VCM_EQ_501 = 0x0D * 128 + 0x00  # effect type numbers are MSB x 128 + LSB
CROSS_DELAY = 0x02 * 128 + 0x00
TEMPO_CROSS_DELAY = 0x02 * 128 + 0x10
TEMPO_DELAY_MONO = 0x02 * 128 + 0x20
TEMPO_DELAY_STEREO = 0x02 * 128 + 0x28
DELAY_LR = 0x02 * 128 + 0x40
DELAY_LCR = 0x02 * 128 + 0x50
AUTO_PAN = 0x06 * 128 + 0x00
TREMOLO = 0x06 * 128 + 0x10
ROTARY_SPEAKER_1 = 0x06 * 128 + 0x20
CHORUS_A = 0x03 * 128 + 0x00  # G CHORUS
DUAL_MODULATOR = 0x03 * 128 + 0x10  # 2 MODULATOR
CHORUS_B = 0x03 * 128 + 0x20  # SPX CHORUS
CHORUS_C = 0x03 * 128 + 0x30  # SYMPHONIC
ENSEMBLE_DETUNE = 0x03 * 128 + 0x40
CHORUS_FAMILY = (CHORUS_A, DUAL_MODULATOR, CHORUS_B, CHORUS_C, ENSEMBLE_DETUNE)
AMP_CHAIN = 0x07 * 128 + 0x44  # MULTI FX Distortion & Amp
VCM_COMPRESSOR_376 = 0x08 * 128 + 0x00
CLASSIC_COMPRESSOR = 0x08 * 128 + 0x10
REV_X_HALL = 0x01 * 128 + 0x00
REVERB_01_01 = 0x01 * 128 + 0x01  # Hall C
REVERB_01_03 = 0x01 * 128 + 0x03  # HD Hall
REVERB_01_13 = 0x01 * 128 + 0x13  # HD Room
REVERB_01_21 = 0x01 * 128 + 0x21  # HD Plate
REVERB_01_02 = 0x01 * 128 + 0x02  # Hall B
REVERB_01_30 = 0x01 * 128 + 0x30  # Stage A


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


# The effect types as the reference shows them, by type_name: the spellings of the MONTAGE M Data List's Effect Preset
# List (its Effect Type List prints them in capitals). A converted effect's node is named by its type.
TYPE_NAMES = {"01 03": "HD Hall", "01 00": "REV-X Hall", "01 01": "R3 Hall", "01 02": "SPX Hall", "01 13": "HD Room",
              "01 10": "REV-X Room", "01 11": "R3 Room", "01 12": "SPX Room", "01 21": "HD Plate", "01 20": "R3 Plate",
              "01 30": "SPX Stage", "01 40": "Space Simulator", "01 60": "Shimmer Reverb", "01 50": "Gated Reverb",
              "01 58": "Reverse Reverb", "02 00": "Cross Delay", "02 10": "Tempo Cross Delay",
              "02 20": "Tempo Delay Mono", "02 28": "Tempo Delay Stereo", "02 30": "Control Delay", "02 40": "Delay LR",
              "02 50": "Delay LCR", "02 60": "Analog Delay Retro", "02 68": "Analog Delay Modern", "03 00": "G Chorus",
              "03 10": "2 Modulator", "03 20": "SPX Chorus", "03 30": "Symphonic", "03 40": "Ensemble Detune",
              "03 50": "GS1 Ensemble & Tremolo", "04 00": "VCM Flanger", "04 10": "Classic Flanger",
              "04 20": "Tempo Flanger", "04 30": "Dynamic Flanger", "04 08": "Control Flanger",
              "05 00": "VCM Phaser Mono", "05 10": "VCM Phaser Stereo", "05 20": "Tempo Phaser",
              "05 30": "Dynamic Phaser", "05 18": "Control Phaser", "06 00": "Auto Pan", "06 10": "Tremolo",
              "06 20": "Rotary Speaker 1", "06 30": "Rotary Speaker 2", "06 40": "VCM Rotary Speaker Classic",
              "06 41": "VCM Rotary Speaker Overdrive", "06 42": "VCM Rotary Speaker Studio", "07 00": "Amp Simulator 1",
              "07 10": "Amp Simulator 2", "07 20": "Comp Distortion", "07 30": "Comp Distortion Delay",
              "07 40": "U.S. Combo", "07 41": "Jazz Combo", "07 42": "U.S. High Gain", "07 43": "British Lead",
              "07 44": "Multi FX", "07 45": "Small Stereo", "07 46": "British Combo", "07 47": "British Legend",
              "08 00": "VCM Compressor 376", "08 10": "Classic Compressor", "08 20": "Multi-band Comp",
              "08 30": "Uni Comp Down", "08 38": "Uni Comp Up", "08 40": "Parallel Comp", "08 50": "M/S EQ Compressor",
              "0A 00": "VCM Auto Wah", "0A 10": "VCM Touch Wah", "0A 20": "VCM Pedal Wah", "0B 00": "Lo-Fi",
              "0B 10": "Noisy", "0B 20": "Digital Turntable", "0B 30": "Bit Crusher", "0C 00": "Ring Modulator",
              "0C 08": "CS Ring Modulator", "0C 10": "Dynamic Ring Modulator", "0C 20": "Dynamic Filter",
              "0C 30": "Auto Synth", "0C 38": "Spiralizer P", "0C 39": "Tempo Spiralizer P", "0C 3A": "Spiralizer F",
              "0C 3B": "Tempo Spiralizer F", "0C 40": "Isolator", "0C 50": "Slice", "0C 60": "Tech Modulation",
              "0C 28": "Control Filter", "0C 70": "Vinyl Break", "0C 78": "Beat Repeat (even)",
              "0C 79": "Beat Repeat (triplet)", "0C 7A": "Beat Repeat (evn+tri.)", "0C 7B": "Beat Repeat (free)",
              "0D 00": "VCM EQ 501", "0D 08": "Presence", "0D 10": "Harmonic Enhancer",
              "0D 18": "Stereophonic Optimizer", "0D 20": "Talking Modulator", "0D 28": "Wave Folder",
              "0D 29": "VCM Mini Filter", "0D 2A": "VCM Mini Booster", "0D 30": "Damper Resonance",
              "0D 40": "Pitch Change", "0D 50": "Early Reflection", "0D 60": "Vocoder",
              "0D 70": "NoiseGate + Comp + Eq"}


def display_name(t):
    """An effect type's name as the instrument shows it (its two bytes if the list does not have it)."""
    return TYPE_NAMES.get(type_name(t), type_name(t))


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


# The delay family (Cross, Tempo Cross, Tempo Mono, Tempo Stereo, L/R, L/C/R Delay)
def _signed(c, name, v):
    """A value stored around 64 (feedback, lag, diffusion, dry/wet) as -63..+63."""
    return c(name, v - 64, -63, 63)


def _ms(c, name, v):
    """A delay time stored in tenths of a ms (1-16,383)."""
    return c(name, v / 10, 0.1, 1638.3)


def _damping(c, v):
    return c("High Damping", v / 10, 0.1, 1.0)


def delay_eq(c, p):
    """Parameters 13-16: the output EQ's shelves, frequencies by Table #3 (the Master EQ's scale),
    gains v - 64 dB."""
    return [c("Low Shelf Frequency", master_hz(p[12]), 32, 2000), c("Low Shelf Gain", p[13] - 64, -12, 12),
            c("High Shelf Frequency", master_hz(p[14]), 500, 16000), c("High Shelf Gain", p[15] - 64, -12, 12)]


def cross_delay(params):
    """Parameter 1-16 (raw) -> Cross Delay: the two times, feedback, input, high damping, dry/wet,
    the EQ."""
    c, p = Clamp(), params
    return [_ms(c, "Time L>R", p[0]), _ms(c, "Time R>L", p[1]), _signed(c, "Feedback", p[2]), min(4, max(0, p[3])),
            _damping(c, p[4]), _signed(c, "Mix", p[9])] + delay_eq(c, p), c.out


def tempo_cross(params):
    """Parameter 1-16 (raw) -> Tempo Cross Delay: the two times (Table #13's note index, 32nd
    triplet to six quarters), feedback, input, high damping, lag, dry/wet, the EQ."""
    c, p = Clamp(), params
    return [c("Time L>R", p[0], 0, 19), c("Time R>L", p[1], 0, 19), _signed(c, "Feedback", p[2]), min(4, max(0, p[3])),
            _damping(c, p[4]), _signed(c, "Lag", p[5]), _signed(c, "Mix", p[9])] + delay_eq(c, p), c.out


def tempo_delay(params):
    """Parameter 1-16 (raw) -> Tempo Stereo or Tempo Mono Delay (one parameter list): the note
    index, feedback, high damping, L/R diffusion, lag, dry/wet, the EQ."""
    c, p = Clamp(), params
    return [c("Delay Time", p[0], 0, 19), _signed(c, "Feedback", p[1]), _damping(c, p[2]),
            _signed(c, "L/R Diffusion", p[3]), _signed(c, "Lag", p[4]), _signed(c, "Mix", p[9])] + delay_eq(c, p), c.out


def delay_lr(params):
    """Parameter 1-16 (raw) -> L/R Delay: times L and R, feedback times 1 and 2, feedback, high
    damping, dry/wet, the EQ."""
    c, p = Clamp(), params
    return [_ms(c, "Time L", p[0]), _ms(c, "Time R", p[1]), _ms(c, "Feedback Time 1", p[2]),
            _ms(c, "Feedback Time 2", p[3]), _signed(c, "Feedback", p[4]), _damping(c, p[5]),
            _signed(c, "Mix", p[9])] + delay_eq(c, p), c.out


def delay_lcr(params):
    """Parameter 1-16 (raw) -> L/C/R Delay: times L, R and C, feedback time, feedback, level C (as
    stored), high damping, dry/wet, the EQ."""
    c, p = Clamp(), params
    return [_ms(c, "Time L", p[0]), _ms(c, "Time R", p[1]), _ms(c, "Time C", p[2]), _ms(c, "Feedback Time", p[3]),
            _signed(c, "Feedback", p[4]), c("Level C", p[5], 0, 127), _damping(c, p[6]),
            _signed(c, "Mix", p[9])] + delay_eq(c, p), c.out


# Tremolo & Rotary: Rotary A (ROTARY SPEAKER 1), Auto Pan, Tremolo
def speed_step(i):
    """The modulation types' speed index i (0-127) as the phase step per 44.1 kHz sample in 2^-24
    turns: 16 i up to 63, then runs whose step doubles."""
    i = min(127, max(0, i))
    if i <= 63:
        return 16 * i
    for start, base, step in ((126, 14080, 1024), (114, 7424, 512), (102, 4096, 256), (89, 2304, 128),
                              (77, 1472, 64), (64, 1024, 32)):
        if i >= start:
            return base + step * (i - start)


def speed_hz(i):
    """s(i): the speed index in Hz (Table #1, which prints it to 0.01 Hz), held to the plugins'
    39.7 Hz ceiling (s(127) is 39.7018; the rotary plays the nearest speed, still index 127)."""
    return min(39.7, speed_step(i) * 44100 / 2 ** 24)


def insert_eq(c, low_f, low_g, high_f, high_g, mid_f, mid_g, width):
    """The tremolo modes' three-band EQ: Table #3 frequencies, gains v - 64 dB, width v / 10."""
    return [c("Low Shelf Frequency", master_hz(low_f), 32, 2000), c("Low Shelf Gain", low_g - 64, -12, 12),
            c("High Shelf Frequency", master_hz(high_f), 500, 16000), c("High Shelf Gain", high_g - 64, -12, 12),
            c("Mid Frequency", master_hz(mid_f), 100, 10000), c("Mid Gain", mid_g - 64, -12, 12),
            c("Mid Width", width / 10, 0.1, 12)]


def chorus_hz(i):
    """The chorus family's speed: the step law in Hz up to its own 39.7018 (the plugin's range ends at 39.71)."""
    return speed_step(i) * 44100 / 2 ** 24


TABLE2_MS = (  # the Data List's Table #2, modulation delay offset, indices 0-127
    0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 2.0, 2.1, 2.2, 2.3,
    2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 3.0, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 4.0, 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7,
    4.8, 4.9, 5.0, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 6.0, 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9, 7.0, 7.1,
    7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9, 8.0, 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 9.0, 9.1, 9.2, 9.3, 9.4, 9.5,
    9.6, 9.7, 9.8, 9.9, 10.0, 11.1, 12.2, 13.3, 14.4, 15.5, 17.1, 18.6, 20.2, 21.8, 23.3, 24.9, 26.5, 28.0, 29.6, 31.2, 32.8,
    34.3, 35.9, 37.5, 39.0, 40.6, 42.2, 43.7, 45.3, 46.9, 48.4, 50.0)


def _offset_ms(v):
    return TABLE2_MS[min(127, max(0, v))]


def _mix(v):
    """Dry/wet 0-127 as the family's Mix, -63..63 (a stored 0 plays as -63)."""
    return min(63, max(-63, v - 64))


def _chorus(speed, depths, feedback, offset, mix, c, p, input_mode=True):
    """The shared order: speed, depths, feedback, offset, the EQ (p6-9, p11-13), Mix, Input Mode."""
    return [chorus_hz(speed), *depths, *([feedback - 64] if feedback is not None else []), _offset_ms(offset),
            *insert_eq(c, p[5], p[6], p[7], p[8], p[10], p[11], p[12]), _mix(mix), *([min(1, max(0, p[14]))] if input_mode else [])]


def chorus_a(params):
    """03 00: speed p1, PM depth p3, feedback p4, offset p5."""
    c, p = Clamp(), params
    return _chorus(p[0], [min(127, max(0, p[2]))], p[3], p[4], p[9], c, p), c.out


def chorus_b(params):
    """03 20: speed p1, LFO depth p2, feedback p3, offset p4."""
    c, p = Clamp(), params
    return _chorus(p[0], [min(127, max(0, p[1]))], p[2], p[3], p[9], c, p), c.out


def dual_modulator(params):
    """03 10: speed p1, AM depth p2, PM depth p3, feedback p4, offset p5."""
    c, p = Clamp(), params
    return _chorus(p[0], [min(127, max(0, p[1])), min(127, max(0, p[2]))], p[3], p[4], p[9], c, p), c.out


def chorus_c(params):
    """03 30: speed p1, LFO depth p2, offset p3, no feedback, no input mode."""
    c, p = Clamp(), params
    return _chorus(p[0], [min(127, max(0, p[1]))], None, p[2], p[9], c, p, False), c.out


def ensemble_detune(params):
    """03 40: detune p1 - 64 cents, the two initial delays p2, p3, spread p4, Mix p10, the shelves p11-p14."""
    c, p = Clamp(), params
    return [c("Detune", p[0] - 64, -50, 50), _offset_ms(p[1]), _offset_ms(p[2]), c("Spread", p[3], 0, 63),
            c("Low Shelf Frequency", master_hz(p[10]), 32, 2000), c("Low Shelf Gain", p[11] - 64, -12, 12),
            c("High Shelf Frequency", master_hz(p[12]), 500, 16000), c("High Shelf Gain", p[13] - 64, -12, 12),
            _mix(p[9])], c.out


def am_depth(v):
    """L/R or AM depth 0-127 in %, in the platform's 1/32768 steps."""
    return 100 * math.trunc(32768 * min(127, max(0, v)) / 127) / 32768


def stepped_depth(v):
    """F/R or PM depth 0-127 in %, in 31 steps (floor(v / 4))."""
    return 100 * (min(127, max(0, v)) // 4) / 31


PHASES = sorted({90 * q + o for q in range(-2, 3) for o in (0, 30, 45, 60)} & set(range(-180, 181)))


def phase_degrees(v):
    """LFO Phase Difference 4-124: the angle 3 (v - 64) above 64, 180 (v - 62.5) / 58.5 below,
    snapped to the nearest of the sixteen phases (a tie goes to the one nearer 0; -180 is 180)."""
    v = min(124, max(4, v))
    a = 3 * (v - 64) if v >= 64 else 180 * (v - 62.5) / 58.5
    best = min(PHASES, key=lambda p: (abs(p - a), abs(p)))
    return 180 if best == -180 else best


def rotary(params):
    """Parameter 1-16 (raw) -> Rotary A: Speed (parameter 16), the slow and fast speeds s(i),
    the ramp times 0.1 s a step, depths 100 v / 127 %, balance 100 (v - 64) / 63 %, the shelves,
    the mic angle 3 v degrees."""
    c, p = Clamp(), params
    return [min(1, max(0, p[15])), c("Rotor Slow Speed", speed_hz(p[0]), 0, 2.65), c("Horn Slow Speed", speed_hz(p[1]), 0, 2.65),
            speed_hz(p[2]), speed_hz(p[3]), c("Rotor Ramp Time", p[4] / 10, 0, 12.7), c("Horn Ramp Time", p[5] / 10, 0, 12.7),
            c("Rotor Depth", 100 * p[6] / 127, 0, 100), c("Horn Depth", 100 * p[7] / 127, 0, 100),
            c("Balance", 100 * (p[8] - 64) / 63, -100, 100), c("Low Shelf Frequency", master_hz(p[10]), 32, 2000),
            c("Low Shelf Gain", p[11] - 64, -12, 12), c("High Shelf Frequency", master_hz(p[12]), 500, 16000),
            c("High Shelf Gain", p[13] - 64, -12, 12), c("Mic Angle", 3 * p[14], 0, 180)], c.out


def auto_pan(params):
    """Parameter 1-16 (raw) -> Auto Pan: speed s(v), L/R depth, F/R depth, direction, wave, the
    EQ, input mode."""
    c, p = Clamp(), params
    return [speed_hz(p[0]), am_depth(p[1]), stepped_depth(p[2]), min(5, max(0, p[3])), min(28, max(0, p[4]))] + \
        insert_eq(c, p[5], p[6], p[7], p[8], p[10], p[11], p[12]) + [min(1, max(0, p[14]))], c.out


def tremolo(params):
    """Parameter 1-16 (raw) -> Tremolo: speed s(v), AM depth, PM depth, the EQ, phase difference,
    input mode."""
    c, p = Clamp(), params
    return [speed_hz(p[0]), am_depth(p[1]), stepped_depth(p[2])] + \
        insert_eq(c, p[5], p[6], p[7], p[8], p[10], p[11], p[12]) + [phase_degrees(p[13]), min(1, max(0, p[14]))], c.out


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


# CLASSIC COMPRESSOR (Compressor A): the Data List's tables 8 (attack), 9 (release) and 10 (ratio)
COMP_A_ATTACK_MS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 18, 20, 23, 26, 30, 35, 40)
COMP_A_RELEASE_MS = (10, 15, 25, 35, 45, 55, 65, 75, 85, 100, 115, 140, 170, 230, 340, 680)
COMP_A_RATIOS = (1.0, 1.5, 2.0, 3.0, 5.0, 7.0, 10.0, 20.0)


def compressor_a(params):
    """Parameter 1-5 (raw) -> Compressor A's attack, release, threshold, ratio and output level (plan section 15). Parameter 11
    (side-chain input level) changes nothing without a side-chain source, which the plugin has no input for."""
    c, p = Clamp(), params
    return [COMP_A_ATTACK_MS[min(19, max(0, p[0]))], COMP_A_RELEASE_MS[min(15, max(0, p[1]))],
            c("Threshold", p[2] - 127, -48, -6), COMP_A_RATIOS[min(7, max(0, p[3]))],
            c("Output Level", 40 * math.log10(p[4] / 127) if p[4] else -90, -90, 0)], c.out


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


# Hall B, Stage A and Hall C
TANK_SECONDS = tuple(hall_seconds(i) for i in range(48)) + (5.5, 6, 6.5, 7, 7.5, 8, 8.5, 9, 9.5, 10, 11, 12, 13, 14, 15, 16,
                                                           17, 18, 19, 20, 25, 30)


def tank_reverb(p):
    """Parameters 1-5, 10 and 11-14 of the 16 (raw) -> reverb time, diffusion, initial delay, HPF, LPF, reverb delay,
    density, ER/Rev balance, high damp, mix."""
    c = Clamp()
    return [TANK_SECONDS[min(69, max(0, p[0]))], c("Diffusion", p[1], 0, 10),
            c("Initial Delay", initial_delay_ms(p[2]), 0.1, 200), c("HPF Cutoff", master_hz(p[3]), 20, 8000),
            c("LPF Cutoff", master_hz(p[4]), 1000, 20000), c("Reverb Delay", initial_delay_ms(p[10]), 0.1, 200),
            c("Density", p[11], 0, 4), c("ER/Rev Balance", p[12] - 64, -63, 63),
            c("High Damp", p[13] / 10, 0.1, 1), c("Mix", p[9] - 64, -63, 63)], c.out


def hd_reverb(size_max):
    """Parameters 1-4, 6 and 13-16 (raw) -> reverb time, room size (plate type), initial delay, high damp frequency,
    high ratio, EQ low frequency and gain, EQ high frequency and gain."""
    def law(p):
        c = Clamp()
        return [TANK_SECONDS[min(69, max(0, p[0]))], c("Room Size", p[1], 0, size_max),
                c("Initial Delay", initial_delay_ms(p[2]), 0.1, 200), c("High Damp Freq", master_hz(p[3]), 1000, 20000),
                c("High Ratio", p[5] / 10, 0, 1), c("EQ Low Freq", master_hz(p[12]), 22, 1000),
                c("EQ Low Gain", p[13] - 64, -12, 12), c("EQ High Freq", master_hz(p[14]), 500, 18000),
                c("EQ High Gain", p[15] - 64, -12, 12)], c.out
    return law


# Amp Chain A (plan section 15): the option values the plugin builds, by raw parameter number: stored value -> plugin option
AMP_OPTIONS = {2: ("wah mode", {0: 0}), 4: ("distortion type", {0: 0, 4: 1, 5: 2}), 6: ("pre-EQ type", {0: 0, 5: 1}),
               11: ("speaker type", {0: 0, 2: 1, 1: 2}), 13: ("phaser mode", {0: 0}), 14: ("delay mode", {0: 0, 10: 1, 1: 2})}


def amp_chain(p):
    """07 44: the plugin's parameters in order: sustain, distortion, drive, pre-EQ, tone, presence, speaker, delay, delay
    control, delay time, output level (the option values are built; see amp_chain_unbuilt)."""
    c, option = Clamp(), lambda n: AMP_OPTIONS[n][1][p[n - 1]]  # noqa: E731
    tenth = lambda name, v: c(name, v / 10, 0, 10)  # noqa: E731
    return [tenth("Compressor Sustain", p[0]), option(4), tenth("Drive", p[4]), option(6), tenth("Tone", p[6]),
            tenth("Presence", p[7]), option(11), option(14), c("Delay Control", p[14], 0, 127),
            c("Delay Time", p[15], 0, 127), c("Output Level", p[8], 0, 127)], c.out


def amp_chain_unbuilt(prefix, peek):
    """Why a type 07 44 block cannot convert, or None: an option value the plugin does not build, or a use outside an
    insertion (the plan's register 72: the bus use is not verified)."""
    if not prefix.startswith("Insertion"):
        return f"amp chain: on the {prefix} is not verified"
    for n, (name, built) in AMP_OPTIONS.items():
        if (v := peek(f"{prefix} Parameter {n}")) not in built:
            return f"amp chain: {name} {v} not built"


def unbuilt(t, b, prefix):
    """The reason a built type's block still cannot convert (an option value the plugin lacks), or None."""
    if t == CLASSIC_COMPRESSOR and prefix == "Master Effect":
        return "classic compressor: the type has no Master Effect use"
    return amp_chain_unbuilt(prefix, b.peek) if t == AMP_CHAIN else None


SIDE_CHAIN_OFF = 127


def side_chain(sec, block, key, t):
    """Reports a compressor's side-chain source (Part 1-16, A/D or Master), which the plugin has
    no input for yet: it compresses on its own input."""
    v = block.peek(key)
    if t in (VCM_COMPRESSOR_376, CLASSIC_COMPRESSOR) and v != SIDE_CHAIN_OFF:
        source = f"Part {v + 1}" if v < 16 else {16: "A/D", 17: "Master"}.get(v, str(v))
        add(sec, APPROXIMATED, block.label, key, f"side-chain from {source}: the dynamics plugin has no side-chain "
            "input yet, so it compresses on its own input" +
            ("; its Side Chain Input Level (parameter 11) has no target" if t == CLASSIC_COMPRESSOR else ""), v)


# Types built, by number: (plugin, mode, the parameters they read (1-based), raw parameters -> (values, clamped))
EQ_READ = (13, 14, 15, 16)
BUILT = {VCM_EQ_501: (EQ, FIVE_BAND, range(1, 15), lambda p: five_band(p[:14])),
         CROSS_DELAY: (DELAY, CROSS, (1, 2, 3, 4, 5, 10) + EQ_READ, cross_delay),
         TEMPO_CROSS_DELAY: (DELAY, TEMPO_CROSS, (1, 2, 3, 4, 5, 6, 10) + EQ_READ, tempo_cross),
         TEMPO_DELAY_STEREO: (DELAY, TEMPO_STEREO, (1, 2, 3, 4, 5, 10) + EQ_READ, tempo_delay),
         TEMPO_DELAY_MONO: (DELAY, TEMPO_MONO, (1, 2, 3, 4, 5, 10) + EQ_READ, tempo_delay),
         DELAY_LR: (DELAY, LR, (1, 2, 3, 4, 5, 6, 10) + EQ_READ, delay_lr),
         DELAY_LCR: (DELAY, LCR, (1, 2, 3, 4, 5, 6, 7, 10) + EQ_READ, delay_lcr),
         ROTARY_SPEAKER_1: (TREMOLO_ROTARY, ROTARY_A, (*range(1, 10), *range(11, 17)), rotary),
         AUTO_PAN: (TREMOLO_ROTARY, AUTO_PAN_MODE, (1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 15), auto_pan),
         TREMOLO: (TREMOLO_ROTARY, TREMOLO_MODE, (1, 2, 3, 6, 7, 8, 9, 11, 12, 13, 14, 15), tremolo),
         CHORUS_A: (CHORUS, CHORUS_A_MODE, (1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15), chorus_a),
         CHORUS_B: (CHORUS, CHORUS_B_MODE, (1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12, 13, 15), chorus_b),
         DUAL_MODULATOR: (CHORUS, DUAL_MODULATOR_MODE, (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15), dual_modulator),
         CHORUS_C: (CHORUS, CHORUS_C_MODE, (1, 2, 3, 6, 7, 8, 9, 10, 11, 12, 13), chorus_c),
         ENSEMBLE_DETUNE: (CHORUS, ENSEMBLE_DETUNE_MODE, (1, 2, 3, 4, 10, 11, 12, 13, 14), ensemble_detune),
         AMP_CHAIN: (AMP_CHAIN_PLUGIN, AMP_CHAIN_A_MODE, (1, 2, 4, 5, 6, 7, 8, 9, 11, 13, 14, 15, 16), amp_chain),
         VCM_COMPRESSOR_376: (DYNAMICS, CIRCUIT_COMPRESSOR, (1, 2, 3, 4, 5, 11), compressor),
         CLASSIC_COMPRESSOR: (DYNAMICS, COMPRESSOR_A_MODE, (1, 2, 3, 4, 5, 11), compressor_a),
         REV_X_HALL: (REVERB, HALL_A, range(1, 10), rev_x_hall),
         REVERB_01_02: (REVERB, HALL_B, (1, 2, 3, 4, 5, 10, 11, 12, 13, 14), tank_reverb),
         REVERB_01_30: (REVERB, STAGE_A, (1, 2, 3, 4, 5, 10, 11, 12, 13, 14), tank_reverb),
         REVERB_01_01: (REVERB, HALL_C, (1, 2, 3, 4, 5, 10, 11, 12, 13, 14), tank_reverb),
         REVERB_01_03: (REVERB, HD_HALL, (1, 2, 3, 4, 6, 13, 14, 15, 16), hd_reverb(4)),
         REVERB_01_13: (REVERB, HD_ROOM, (1, 2, 3, 4, 6, 13, 14, 15, 16), hd_reverb(4)),
         REVERB_01_21: (REVERB, HD_PLATE, (1, 2, 3, 4, 6, 13, 14, 15, 16), hd_reverb(2))}

TANK_REVERBS = (REVERB_01_02, REVERB_01_30, REVERB_01_01)
DELAYS = (CROSS_DELAY, TEMPO_CROSS_DELAY, TEMPO_DELAY_STEREO, TEMPO_DELAY_MONO, DELAY_LR, DELAY_LCR)


def build(sec, b, prefix, t):
    """A built type's state from its block's parameters (the block is finished here)."""
    plugin, mode, read, fn = BUILT[t]
    for n in read:
        b[f"{prefix} Parameter {n}"]
    raw = [b.peek(f"{prefix} Parameter {n}") for n in range(1, 17)]
    if prefix == "Variation" and t in DELAYS and raw[9] == 0:
        raw[9] = 127  # measured: a stored Dry/Wet of 0 plays as wet only, like 127 (the printed range starts at 1)
    if prefix == "Variation" and t in CHORUS_FAMILY:
        raw[9] = 127  # measured: the family plays wet only on the Variation bus, whatever is stored
    if prefix in ("Reverb", "Variation") and t in TANK_REVERBS:
        raw[9] = 127  # a bus is fully wet; on the system Reverb block parameter 10 is not a dry/wet
    values, out = fn(raw)
    _clamped(sec, b.label, out)
    if t == CHORUS_A and raw[2]:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 3", "the PM depth law is a fit within one sample of the "
            "reference's swing (the effects fork's known difference 56)", raw[2])
    if t == CLASSIC_COMPRESSOR and prefix == "Variation":
        add(sec, APPROXIMATED, b.label, "Variation Type", "Compressor A on the Variation bus is not measured (the effects "
            "fork's known difference 77)", t)
    if t == AMP_CHAIN:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 9", "the insertion level is a fit: the chain runs 7.915 dB "
            "below the rendered level and raises its output again (the effects fork's known difference 66)", raw[8])
        if raw[10]:
            add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 11", "the speaker's second biquad is fitted to the "
                "reference's words at 44.1 kHz (the effects fork's known difference 67)", raw[10])
    if t in TANK_REVERBS and prefix.startswith("Insertion"):
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 10", "the Dry/Wet is carried with the delays' law, not measured "
            "on these reverb types (the effects fork's Mix)", raw[9])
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


INS_PARAM_FIRST = (1, 25)  # controller box destinations of Insertion A and B Parameter 1


with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "effect_params.json")) as _f:
    # {plugin ID: {parameter ID: (min, max, stepped)}}, read from the published build (tools/import_effect_params.py)
    PARAMS = {k: {r[0]: (r[3], r[4], r[5]) for r in v} for k, v in json.load(_f)["plugins"].items()}
_PROBES = (*range(128), 1000, 16383)  # every 7-bit value (the option values too) and the delay times


def plugin_param(t, n, raw):
    """(plugin parameter index, its values) Parameter n (1-based) of built type t moves, by the type's own mapping:
    the one value that changes as Parameter n does; None when none or several do."""
    _, _, read, fn = BUILT[t]
    if n not in read:
        return None
    values = fn(raw)[0]
    moved = set()
    for v in _PROBES + (raw[n - 1] - 1, raw[n - 1] + 1):
        r = list(raw)
        r[n - 1] = v
        try:
            moved |= {i for i, (a, b) in enumerate(zip(values, fn(r)[0])) if a != b}
        except (KeyError, IndexError, ValueError, ArithmeticError):  # a value the type cannot take
            pass
    return (moved.pop(), values) if len(moved) == 1 else None


def box_params(p, p1):
    """{controller box destination 1-48 (Insertion A and B Parameter 1-24): (effect name, parameter ID, min, max, stepped,
    stored value) or the reason a box on it is not converted}: the plugin parameter each insertion parameter maps to,
    the stored value as the insertion's state holds it; only the destinations the Part's active boxes have."""
    boxed = {b["Controller Set Destination"] for b in (pfm.decode(raw, "part.ctrlbox") for raw in p["ctrlbox"])
             if b["Controller Set Switch"]}
    out = {}
    for i, letter in enumerate("AB"):
        v = pfm.decode(p["ins"][i], f"part.ins.{i}")
        t, prefix = v[f"Insertion-{letter} Type"], f"Insertion-{letter}"
        why = (f"Insertion {letter} is off" if not t or not p1.peek(f"Insertion FX {letter} Switch") else
               f"type {type_name(t)} is not built in the effects plugins yet" if t not in BUILT else
               amp_chain_unbuilt(prefix, v.__getitem__) if t == AMP_CHAIN else None)
        raw = None if why else [v[f"{prefix} Parameter {n}"] for n in range(1, 17)]
        for n in range(1, 25):
            if INS_PARAM_FIRST[i] + n - 1 not in boxed:
                continue
            if not why and t == AMP_CHAIN and n in AMP_OPTIONS:
                out[INS_PARAM_FIRST[i] + n - 1] = f"amp chain: the plugin builds only some {AMP_OPTIONS[n][0]} values"
                continue
            found = None if why or n > 16 else plugin_param(t, n, raw)
            if found is None:
                out[INS_PARAM_FIRST[i] + n - 1] = why or f"the {display_name(t)} plugin has no parameter for it"
                continue
            index, values = found
            plugin, mode = BUILT[t][:2]
            pid = mode << 8 | index
            out[INS_PARAM_FIRST[i] + n - 1] = (f"Insertion {letter}", pid, *PARAMS[plugin][pid], values[index])
    return out


def part(sec, p, pb):
    """The Part's Insertion A and B and its Part EQs, in signal order (the insertions in the
    Part's connection order, then the 3-band and 2-band EQs): [(label, state text, display name)]. Insertion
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
        elif t in BUILT and not (why := unbuilt(t, b, f"Insertion-{letter}")):
            b.skip(f"Insertion-{letter} Type")
            inserts.append((f"Insertion {letter}", build(sec, b, f"Insertion-{letter}", t), display_name(t)))
            side_chain(sec, p3, f"Insertion-{letter} Side Chain Part", t)
        else:
            b.finish(why if t in BUILT else f"type {type_name(t)} is not built in the effects plugins yet", whole=True)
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
        chain.append(("3-band EQ", state(EQ, THREE_BAND, values), "3-band EQ"))
    else:
        for k in THREE_BAND_KEYS:
            p3.skip(k)  # flat: transparent
    v = {k: p3.peek(k) for k in TWO_BAND_KEYS}
    if v["2-band EQ 1 Type"] or v["2-band EQ 2 Type"] or v["2-band EQ Output Level"] != 64:
        values, out = two_band(*([p3[f"2-band EQ {b} {what}"] for b in (1, 2)] for what in ("Type", "Frequency", "Gain", "Q")),
                               p3["2-band EQ Output Level"])
        _clamped(sec, "part.p3", out)
        chain.append(("2-band EQ", state(EQ, TWO_BAND, values), "2-band EQ"))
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
    None, "mfx_name": its display name, "reverb"/"variation": (type, state or None, return gain, pan value) or None}. Blocks are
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
    why = unbuilt(t, mfx, "Master Effect") if t in BUILT else f"type {type_name(t)} is not built in the effects plugins yet"
    if c1["Master Effect Switch"] and not why:
        mfx.skip("Master Effect Type")
        mfx.skip("Master Effect Preset Number")
        out["mfx"], out["mfx_name"] = build(sec, mfx, "Master Effect", t), display_name(t)
        side_chain(sec, c2, "Master Effect Side Chain Part", t)
        c2.skip("Master Effect Side Chain Part")
    elif c1["Master Effect Switch"]:
        mfx["Master Effect Type"]
        add(sec, DROPPED, "common.mfx", "Master Effect Type", why, t)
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
        why = unbuilt(t, b, name) if t in BUILT else f"type {type_name(t)} is not built in the effects plugins yet"
        if not why:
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
            add(sec, DROPPED, b.label, f"{name} Type", f"{why}; its bus is kept, muted and without sends", t)
            b.finish(f"the {name} is not built yet", whole=True)
        out[kind] = (t, built, gain, pan)
    return out
