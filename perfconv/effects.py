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
  delays' (Mix, from Reverb 0.6.1; on the Reverb and Variation buses it is fully wet, +63). SPX Hall's
  Feedback Level v - 64, from org.oscairn.effects 0.6.0; the others' has no target.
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
* ROTARY SPEAKER 1 (06 20): before org.oscairn.effects 0.4.2, maps to Tremolo & Rotary's Rotary A mode:
  Speed Control (parameter 16) 0 slow, 1 fast; the four speeds s(i); rotor and horn ramp times 0.1 v s;
  depths 100 v / 127 %; balance 100 (v - 64) / 63 %; EQ shelves Table #3 at v, gains v - 64 dB; mic angle
  3 v degrees. From org.oscairn.effects 0.4.2 on, maps to Oscairn Rotary (`org.oscairn.rotary`, state v4
  `MDL1` model `org.oscairn.rotary.yamaha-rotary-speaker-1`): speeds s(i), time constants scaled from the
  measured defaults (rotor 0.03768 / 0.03577 s/step, horn 0.0374 / 0.0364 s/step), balance 0.8 linear
  crossfade around R=H (64), Doppler/AM scaled around default depths (49, 56 -> 0.7), mic angle 3 v deg,
  Speed Control 0 Slow / 1 Fast.
* ROTARY SPEAKER 2 (06 30, from org.oscairn.effects 0.4.2): Oscairn Rotary (`org.oscairn.rotary`, state v4
  `MDL1` model `org.oscairn.rotary.yamaha-rotary-speaker-2`): Speed Control (p1) 0 Slow / 1 Fast; Drive (p2)
  and Tone (p3) v / 100; Rotor/Horn Balance (p4) 0.8 linear crossfade around 64; Output Level (p5, 20 log10
  (v / 127) dB) plus Input Level (p7, (v - 64) * 0.5 dB) as Output; Mic L-R Angle (p6) 0/90/120/180 deg;
  Modulation Depth (p8) 0.7 + 0.3 v / 63; speeds (p13-16) Tables #56-59 / 60 Hz; Horn/Rotor Accel/Decel
  (p11, p12, p17, p18) model default time constant / Table #49 multiplier.
* AUTO PAN: speed s(v); L/R depth 100 trunc(32768 v / 127) / 32768 %; F/R depth
  100 floor(v / 4) / 31 %; direction, wave and input mode as stored; low, high and mid frequency
  Table #3 at v, gains v - 64 dB, mid width v / 10.
* TREMOLO: speed s(v); AM depth as Auto Pan's L/R depth, PM depth as its F/R depth; the EQ as Auto
  Pan's; phase difference 3 (v - 64) degrees from 64 up, 180 (v - 62.5) / 58.5 below, snapped to
  the nearest of 90 q + 0, 30, 45 or 60 degrees (-180..180, a tie to the one nearer 0, -180 as 180).

* VCM ROTARY SPEAKER (the Performance's Rotary Speaker block, types 06 40-42) -> Oscairn Rotary (`org.oscairn.rotary`,
  oscairn/effects) with the Yamaha VCM model of its type (Studio 2, Classic 3, Overdrive 4), measured from the reference
  (oscairn/effects data/measurements/vcm-rotary and vcm-rotary-gaps): speeds the Data List's rpm tables #65-68 / 60 Hz;
  time constants 1 / (c m) s, m table #49 at the Acceleration or Deceleration value, c 0.12 (rotor up), 0.228 (rotor
  down), 0.56 (horn up), 0.919 (horn down); Rotor Level as the drum's level 0.7071 (v / 127)^2 and Horn Level as the
  horn's (v / 127)^2 (the reference's 0.7071 (v / 64)^2 and (v / 64)^2 over its largest gain, which the model's band
  gains carry); Tone and Drive v / 127 (the model holds their laws); Mic L-R Angle 3 v degrees; Speed Control 0 Slow,
  1 Stop, 2 Fast as Speed and Stop; Background Noise Level as the rotary's Noise in dB, 20 log10(t(v) / t(127)) with
  the reference's level table t(v) = max(1, round(128 x 2^((v - 64) / 8))), -120 (off) with its switch off. Measured: it
  takes Part 1's Insertion B slot (Insertion B's own type is not heard while it is on) and plays only while that slot's
  switch is on.
  A controller box on a VCM Rotary parameter (Part 1 only) moves it as the reference does, measured on Speed Control,
  Horn Level, Drive and Background Noise Level: the stored value plus N x ratio / 64 x the box's source (its source
  minus a half when bipolar), truncated toward zero and limited to the parameter's range, N the number of its values
  (3 for Speed Control, 128 for a 0-127 parameter). Each becomes an absolute table target over the source's travel
  (Speed Control two, on Speed and on Stop: with a +63 box on Slow the wheel is Slow, Stop from 44, Fast from 87).
* The chorus family (plan section 15): speed s(v) as the tremolo's but not held to 39.7 Hz; depths as stored; feedback
  v - 64; delay offsets in ms by Table #2 (0.1 ms steps to 10 ms, then 1.1 to 1.6 ms steps to 50 ms); the EQ as the
  tremolo's; Mix clamp(v - 64, -63, 63), always +63 on the Variation bus (the reference plays the family wet only
  there); Ensemble Detune: detune v - 64 cents, the shelves Table #3 at v with gains v - 64 dB.
* The types from org.oscairn.effects 0.6.0, each a Type of its plugin that never was a Mode (before it they are not built):
  MULTI-BAND COMP: per band attack and ratio by the Data List's Tables #8 and #10, threshold v - 127 dB, gain Table #14
  (0 off, 3 dB steps from -60 to -24 dB, then 1 dB steps to +18); the divide frequencies Table #28; release Table #9.
  JAZZ COMBO: the knobs v / 10; speaker, air, mic position, chorus and output level as stored.
  US COMBO, BRITISH COMBO, BRITISH LEAD and SMALL STEREO: the same, their switches and types as stored. AMP SIMULATOR 1:
  overdrive and output level in % and device and speaker as stored, presence v - 10, dry/wet v - 64.
  COMP DISTORTION DELAY: its first five as AMP SIMULATOR 1's; compress v - 127 dB, times v / 10 ms, feedback and dry/wet
  v - 64, high damp v / 10, delay mix as stored.
  CONTROL FILTER: type, cutoff and resonance as stored, output level v - 64 dB, dry/wet v - 64.
  TECH MODULATION: speed, depth and delay offset as stored, gain v - 64 dB, balances and feedbacks v - 64, filters by Table #3,
  resonance v / 10, delay v / 10 ms, high damp v / 10 and its offset (v - 10) / 10.
  ANALOG DELAY RETRO and MODERN: time 25 x 32^(v / 127) and 50 x 20^(v / 127) ms, to 0.1 ms (Tables #41 and #42);
  feedback, input level and voicing as stored; dry/wet v - 64.
  REV-X ROOM: as REV-X Hall, its reverb time by Table #24 (0.1 s steps to 7.0 s, then 8 and 10 s). R3 ROOM, SPX ROOM and
  R3 PLATE: as the tank types, with Feedback Level v - 64. SPACE SIMULATOR: the same, with width, height and depth by
  Table #11, wall vary and space type as stored. Their delays are Table #5 as printed, to 0.1 ms.
  GATED and REVERSE REVERB: room size 0.1 + 19.9 v / 127 to 0.1 m (Table #6); feedback and dry/wet v - 64; high damp v / 10;
  type, diffusion, liveness and density as stored.
  SHIMMER REVERB: gain, reverb time and pre-delay by Tables #70 to #72 (off and endless as the plugin's -60.5 dB and
  101 s), its filters by Table #39, AM frequency by Table #73; pitches v - 24, fine tunes v - 100; delay offset v / 2 ms;
  the shares v / 1000.
  VCM FLANGER, VCM PHASER STEREO and MONO: speeds by Tables #20 and #21; type and mode v + 1; the rest as stored.
  CLASSIC FLANGER: speed s(v) as the chorus family's, delay offset Table #18, feedback v - 100 %, modulation phase 22.5 (v - 8)
  degrees, high damp v / 10; wave, depth and analog feel as stored; the EQ as the tremolo's, dry/wet v - 64.
  TEMPO FLANGER: speed as Table #13's note index, delay offset Table #2, feedback v - 64, phase difference 3 (v - 64) degrees;
  depth, EQ and dry/wet as Classic Flanger's. As the Variation the three flangers are taken as wet only, as the chorus family is.
  TEMPO PHASER (this and the next four from 0.6.1): speed as Table #13's note index; depth, phase shift offset, stage and
  diffusion as stored; feedback and dry/wet v - 64; low and high shelf as the delays'.
  DYNAMIC PHASER and DYNAMIC FLANGER: attack 10 v / 11 ms to 4, then 20 (v - 2) / 11 (Table #15 prints it cut short; 0 is
  0.3 ms), release Table #16, the flanger's delay offset Table #2, feedback, dry/wet and shelves as Tempo Phaser's, the rest as
  stored. As the Variation all three are taken as wet only.
  CONTROL DELAY: time v / 10 ms, transition rate as stored, high damp v / 10, the rest as the delays'.
  GS1 ENSEMBLE & TREMOLO: speeds v / 10 Hz, the rest as stored.
  EARLY REFLECTION (this and the next five from 0.7.0): as Gated Reverb, with six patterns; an insertion's Initial Delay stops at
  index 63 (99.3 ms, measured).
  UNI COMP DOWN and UP: threshold v / 2 - 60 dB, attack, release, ratio, side-chain EQ Q and frequency and the high-pass by
  Tables #50-55, side-chain EQ gain v / 2 - 30 dB, output and makeup gain v / 2 - 20 dB, gain limit v / 10 dB, dry/wet v - 64, the
  rest as stored. On the Variation the Clipper Source is always Wet (as printed) and the dry/wet is taken as wet only.
  PARALLEL COMP: levels 0.3 v - 18 dB, the rest as stored.
  M/S EQ COMPRESSOR: balance v - 100, mid and side gain Table #45, thresholds v / 2 - 60 dB, makeup gains v / 2 - 20 dB, EQ
  frequencies Table #39, gains v / 10 - 20 dB, Q 0 for a shelf, then 0.1 to 16 in equal ratios, the rest as stored.
  NOISE GATE+COMP+EQ: gate and compressor by CLASSIC COMPRESSOR's tables, thresholds v - 127 dB, the EQ as the tremolo's.
  VCM AUTO, TOUCH and PEDAL WAH (this and the rest of the EQ plugin's from 0.7.0): the auto wah's speed by Table #22;
  resonance offset and output level (v - 64) / 2, overdrive v / 2 dB, the touch wah's attack offset v - 64, the rest as stored.
  VCM MINI FILTER: cutoff v / 100, resonance v / 500, input level v / 2 - 36 dB, output level v / 2 - 40 dB, dry/wet v - 64.
  DYNAMIC FILTER: attack, release, shelves and dry/wet as DYNAMIC PHASER's, the rest as stored. As the Variation it and the
  mini filter are taken as wet only.
  TALKING MODULATOR: as stored. PRESENCE: output level v / 10 - 6 dB, the rest as stored.
  ISOLATOR: levels v - 64. STEREOPHONIC OPTIMIZER: gains (v - 7201) / 100 dB, widths v / 100. The switch of each is 1 for on;
  off, the reference passes the sound as it is (measured on an insertion), so the model is set flat.
  AMP SIMULATOR 2 (this and the rest of the amp chain plugin's from 0.7.0): overdrive in % and output level in whole % (cut short, as
  measured), type as stored, low-pass by Table #3, dry/wet v - 64.
  COMP DISTORTION: overdrive and output level in %, edge as stored, its compressor by CLASSIC COMPRESSOR's tables, threshold
  v - 127 dB, frequencies by Table #3, gains v - 64 dB, mid width v / 10, dry/wet v - 64.
  BIT CRUSHER: sample rates by the measured knob (its display is only 0 to 100), levels (v - 79) / 4 dB (Table #47), links
  v / 50 - 1, bits and switches as stored, dry/wet v - 64.
  WAVE FOLDER: fold v / 10 %, LFO speed 0.01 x 140000^(v / 1023) Hz (Table #62), depths in %, shape v - 50, levels v / 2 - 40 dB,
  mix (v - 1) / 1.26 %, the rest as stored.
  NOISY: AM speed s(v) as the chorus family's and the modulation's 8 s(v) (measured), depths and drive in %, frequencies by Table
  #3, widths v / 10, gain v - 64 dB, feedback and both balances v - 64.
  DIGITAL TURNTABLE: noise modulation speed s(v), levels, depth and send in %, low-passes by Table #3, resonance v / 10.
  VCM MINI BOOSTER: frequency 20 x 1000^(v / 10000) Hz, resonance v / 5 %, gain v / 5 dB, input level v / 2 - 36 dB, output level
  v / 2 - 40 dB.
  US HIGH GAIN and BRITISH LEGEND: as US COMBO; British Legend's Low sensitivity is the model's Character 0.
  MULTI FX: from 0.7.0 the whole chain, before it only the settings of AMP_OPTIONS (amp_chain): wah pedal in %, LFO speed by Table
  #36, the knobs v / 10, the rest as stored. The model has no auto wah, Vibe, Tremolo or flangers: that stage is off, reported.
  As the Variation the five with a dry/wet are taken as wet only.
  RING MODULATOR (this and the rest from 0.7.0): the frequency in semitones from 440 Hz, by the measured steps of the coarse knob,
  the fine one going evenly in Hz to the coarse one's sixteenth step on; LFO speed s(v), cuts and shelves by Table #3.
  DYNAMIC RING MODULATOR: as DYNAMIC FILTER, with cuts by Table #3.
  CS RING MODULATOR: depth (v - 200) / 2, speed 0.2 x 10^(v / 256) Hz, stereoize and luster 2 (v - 50), output level v / 4 - 24 dB,
  the rest as stored.
  AUTO SYNTH: delay time v / 10 ms, cuts by Table #3, feedback and the offsets of it and the depth v - 64, the rest as stored.
  SPIRALIZER P and F: speed s(|v - 128|), down below 128 (Table #60), step semitones v + 1, dry/wet v - 64, the rest as stored; the
  TEMPO ones' speed as Table #13's note index.
  CONTROL FLANGER and CONTROL PHASER: as the VCM ones, with a control and its two ends for the LFO.
  As the Variation those with a dry/wet and the Control Flanger are taken as wet only.
  BEAT REPEAT (EVEN, TRIPLET, EVEN+TRIPLET and FREE; this and the next two from 0.7.0): one model, whose Lengths are FREE's (Table #48)
  and hold the others'; play speed (v - 64) / 63, sweeps and dry/wet v - 64, cutoff 10^((v + 46) / 40) Hz (Table #46), resonance
  v / 10, output level (v - 79) / 4 dB (Table #47), the rest as stored.
  SLICE: divide as Table #13's note index, pan depth and dry/wet v - 64, the shelves as the delays', the rest as stored.
  VINYL BREAK: speed adjust 30 - v / 2 %, output level as BEAT REPEAT's, dry/wet v - 64, the rest as stored.
  As the Variation all three are taken as wet only.
  DAMPER RESONANCE: Damper Control as stored, dry/wet v - 64. Measured: the reference adds the sustain pedal (CC 64) to the
  stored Damper Control, up to 127; the plugin takes no MIDI, so the Part's own pedal assignment adds it (controls.pedal_target).
  On the Reverb and Variation buses the reverbs are fully wet.

State is the plugins' text state: `oscairn-effects-1 <plugin id>`, then `id=value` lines, the Mode
parameter (ID 1) first and each mode's parameter i as ID mode << 8 | i; from org.oscairn.effects 0.5.0 a binary
one with the Type and the model (state()).
"""
import json
import math
import os
import struct

from . import levels, oscairn, pfm
from .report import APPROXIMATED, DROPPED, Block, add

PLUGIN_FILE = "oscairn-effects.clap"
EQ = "org.oscairn.effects.eq"
DELAY = "org.oscairn.effects.delay"
DYNAMICS = "org.oscairn.effects.dynamics"
REVERB = "org.oscairn.effects.reverb"
TREMOLO_ROTARY = "org.oscairn.effects.tremolo-rotary"
CHORUS = "org.oscairn.effects.chorus"
# The chorus plugin's own version series the converter writes (its descriptor says 0.6.1, in bundle package 0.7.4).
# On the next bundle: if the plugin's own version moves out of this series, change this constant (performance.SUPPORTED
# and the test repository's packages in tests/make_repository.sh follow it by hand); nothing else names it.
CHORUS_SERIES = "0.6"
AMP_CHAIN_PLUGIN = "org.oscairn.effects.amp-chain"
# The amp chain plugin's own version series (its descriptor says 0.6.1, in bundle package 0.7.4). On the next bundle: if its
# version moves out of this series, change this constant (performance.SUPPORTED and tests/make_repository.sh follow by hand).
AMP_CHAIN_SERIES = "0.6"
AMP_CHAIN_A_MODE = 1
FIVE_BAND, TWO_BAND, THREE_BAND, MASTER_EQ = 1, 2, 3, 4  # the EQ plugin's modes
TEMPO_CROSS, CROSS, TEMPO_STEREO, LR, LCR, TEMPO_MONO = 1, 2, 3, 4, 5, 6  # the delay plugin's modes
CIRCUIT_COMPRESSOR, COMPRESSOR_A_MODE = 1, 2  # the dynamics plugin's modes
# The dynamics plugin's own version series the converter writes (its descriptor says 0.7.1, in bundle package 0.7.4).
# On the next bundle: if its version moves out of this series, change this constant (performance.SUPPORTED
# and the test repository's packages in tests/make_repository.sh follow it by hand); nothing else names it.
DYNAMICS_SERIES = "0.7"
HALL_A, HALL_B, STAGE_A, HALL_C = 3, 4, 5, 6  # the reverb plugin's modes (4-6 from Reverb 0.6.0, with a Mix from 0.6.1)
HD_HALL, HD_ROOM, HD_PLATE = 7, 8, 9  # Hall D, Room A and Plate A, from Reverb 0.7.0 (no Mix)
ROTARY_A, AUTO_PAN_MODE, TREMOLO_MODE = 1, 2, 3  # the tremolo & rotary plugin's modes
MULTIBAND_SET, CLEAN_COMBO_SET, ANALOG_DELAY_SET = 3, 2, 7  # parameter sets (the ID's high byte) of Types without a Mode
VCM_FLANGER_SET, CLASSIC_FLANGER_SET, TEMPO_FLANGER_SET, PHASER_STEREO_SET, PHASER_MONO_SET = 6, 7, 8, 9, 10  # the chorus plugin's
LO_FI_SET, ENHANCER_SET, PITCH_SHIFTER_SET = 3, 4, 11  # the amp chain plugin's two, the chorus plugin's
SCOOPED_COMBO_SET, TWO_CHANNEL_COMBO_SET, LEAD_STACK_SET, STEREO_PREAMP_SET, AMP_SIMULATOR_SET = 5, 6, 7, 8, 9  # the amp chain plugin's
CONTROL_FILTER_SET, TECH_MODULATION_SET, DISTORTION_DELAY_SET = 6, 12, 10  # the EQ, chorus and amp chain plugins'
TEMPO_PHASER_SET, DYNAMIC_SET, ENSEMBLE_TREMOLO_SET, CONTROL_DELAY_SET = 16, 17, 18, 8  # the chorus plugin's three, the delay plugin's
MINI_FILTER_SET, AUTO_WAH_SET, TOUCH_WAH_SET, PEDAL_WAH_SET, DYNAMIC_FILTER_SET = 7, 8, 9, 10, 11  # the EQ plugin's
TALKING_SET, ISOLATOR_SET, OPTIMIZER_SET, PRESENCE_SET = 12, 13, 14, 15  # the EQ plugin's
COMP_DISTORTION_SET, BIT_CRUSHER_SET, WAVE_FOLDER_SET, NOISY_SET, TURNTABLE_SET, BOOSTER_SET = 11, 12, 13, 14, 15, 16  # the amp chain plugin's
AMP_SIMULATOR_2_SET, HIGH_GAIN_SET, MULTI_FX_SET = 17, 18, 19  # the amp chain plugin's
RING_SET, DYNAMIC_RING_SET, CS_RING_SET, AUTO_SYNTH_SET, SPIRAL_SET, TEMPO_SPIRAL_SET = 4, 5, 6, 7, 8, 9  # the tremolo & rotary plugin's
CONTROL_FLANGER_SET, CONTROL_PHASER_SET = 19, 20  # the chorus plugin's
BEAT_REPEAT_SET, VINYL_BREAK_SET, SLICE_SET = 9, 10, 10  # the delay plugin's two, the tremolo & rotary plugin's
REV_X_ROOM_SET, ROOM_SET, R3_PLATE_SET, SPACE_SET, GATED_SET, REVERSE_SET, SHIMMER_SET, DAMPER_SET = 10, 11, 12, 13, 14, 15, 16, 17  # the reverb plugin's
EARLY_SET = 18  # the reverb plugin's
UNI_DOWN_SET, UNI_UP_SET, PARALLEL_SET, MID_SIDE_SET, CHANNEL_STRIP_SET = 4, 5, 6, 7, 8  # the dynamics plugin's
DAMPER_PARAM = DAMPER_SET << 8  # Damper Resonance's Damper, 0-127
CHORUS_A_MODE, CHORUS_B_MODE, DUAL_MODULATOR_MODE, CHORUS_C_MODE, ENSEMBLE_DETUNE_MODE = 1, 2, 3, 4, 5  # the chorus plugin's
VCM_EQ_501 = 0x0D * 128 + 0x00  # effect type numbers are MSB x 128 + LSB
CROSS_DELAY = 0x02 * 128 + 0x00
TEMPO_CROSS_DELAY = 0x02 * 128 + 0x10
TEMPO_DELAY_MONO = 0x02 * 128 + 0x20
TEMPO_DELAY_STEREO = 0x02 * 128 + 0x28
DELAY_LR = 0x02 * 128 + 0x40
DELAY_LCR = 0x02 * 128 + 0x50
CONTROL_DELAY = 0x02 * 128 + 0x30
ANALOG_DELAY_RETRO = 0x02 * 128 + 0x60
ANALOG_DELAY_MODERN = 0x02 * 128 + 0x68
AUTO_PAN = 0x06 * 128 + 0x00
TREMOLO = 0x06 * 128 + 0x10
ROTARY_SPEAKER_1 = 0x06 * 128 + 0x20
ROTARY_SPEAKER_2 = 0x06 * 128 + 0x30
CHORUS_A = 0x03 * 128 + 0x00  # G CHORUS
DUAL_MODULATOR = 0x03 * 128 + 0x10  # 2 MODULATOR
CHORUS_B = 0x03 * 128 + 0x20  # SPX CHORUS
CHORUS_C = 0x03 * 128 + 0x30  # SYMPHONIC
ENSEMBLE_DETUNE = 0x03 * 128 + 0x40
GS1_ENSEMBLE = 0x03 * 128 + 0x50
CHORUS_FAMILY = (CHORUS_A, DUAL_MODULATOR, CHORUS_B, CHORUS_C, ENSEMBLE_DETUNE)
VCM_FLANGER = 0x04 * 128 + 0x00
CLASSIC_FLANGER = 0x04 * 128 + 0x10
TEMPO_FLANGER = 0x04 * 128 + 0x20
DYNAMIC_FLANGER = 0x04 * 128 + 0x30
CONTROL_FLANGER = 0x04 * 128 + 0x08
VCM_PHASER_MONO = 0x05 * 128 + 0x00
VCM_PHASER_STEREO = 0x05 * 128 + 0x10
TEMPO_PHASER = 0x05 * 128 + 0x20
DYNAMIC_PHASER = 0x05 * 128 + 0x30
CONTROL_PHASER = 0x05 * 128 + 0x18
FLANGERS_PHASERS = (VCM_FLANGER, CLASSIC_FLANGER, TEMPO_FLANGER, DYNAMIC_FLANGER, VCM_PHASER_MONO, VCM_PHASER_STEREO, TEMPO_PHASER,
                    DYNAMIC_PHASER, CONTROL_FLANGER, CONTROL_PHASER)
AMP_SIMULATOR_1 = 0x07 * 128 + 0x00
AMP_SIMULATOR_2 = 0x07 * 128 + 0x10
COMP_DISTORTION = 0x07 * 128 + 0x20
US_COMBO = 0x07 * 128 + 0x40
JAZZ_COMBO = 0x07 * 128 + 0x41
US_HIGH_GAIN = 0x07 * 128 + 0x42
BRITISH_LEAD = 0x07 * 128 + 0x43
SMALL_STEREO = 0x07 * 128 + 0x45
BRITISH_COMBO = 0x07 * 128 + 0x46
BRITISH_LEGEND = 0x07 * 128 + 0x47
AMPS = (AMP_SIMULATOR_1, US_COMBO, JAZZ_COMBO, BRITISH_LEAD, SMALL_STEREO, BRITISH_COMBO, AMP_SIMULATOR_2, US_HIGH_GAIN,
        BRITISH_LEGEND)  # those without a Mode
AMP_CHAIN = 0x07 * 128 + 0x44  # MULTI FX Distortion & Amp: a Mode with some of its settings, from 0.7.0 a model with (nearly) all
VCM_COMPRESSOR_376 = 0x08 * 128 + 0x00
CLASSIC_COMPRESSOR = 0x08 * 128 + 0x10
MULTI_BAND_COMP = 0x08 * 128 + 0x20
UNI_COMP_DOWN = 0x08 * 128 + 0x30
UNI_COMP_UP = 0x08 * 128 + 0x38
PARALLEL_COMP = 0x08 * 128 + 0x40
MS_EQ_COMPRESSOR = 0x08 * 128 + 0x50
REV_X_HALL = 0x01 * 128 + 0x00
REVERB_01_01 = 0x01 * 128 + 0x01  # Hall C
REVERB_01_03 = 0x01 * 128 + 0x03  # HD Hall
REVERB_01_13 = 0x01 * 128 + 0x13  # HD Room
REVERB_01_21 = 0x01 * 128 + 0x21  # HD Plate
REVERB_01_02 = 0x01 * 128 + 0x02  # Hall B
REVERB_01_30 = 0x01 * 128 + 0x30  # Stage A
REV_X_ROOM = 0x01 * 128 + 0x10
R3_ROOM = 0x01 * 128 + 0x11
SPX_ROOM = 0x01 * 128 + 0x12
R3_PLATE = 0x01 * 128 + 0x20
SPACE_SIMULATOR = 0x01 * 128 + 0x40
GATED_REVERB = 0x01 * 128 + 0x50
REVERSE_REVERB = 0x01 * 128 + 0x58
SHIMMER_REVERB = 0x01 * 128 + 0x60
DAMPER_RESONANCE = 0x0D * 128 + 0x30
LO_FI = 0x0B * 128 + 0x00
NOISY = 0x0B * 128 + 0x10
DIGITAL_TURNTABLE = 0x0B * 128 + 0x20
BIT_CRUSHER = 0x0B * 128 + 0x30
HARMONIC_ENHANCER = 0x0D * 128 + 0x10
PITCH_CHANGE = 0x0D * 128 + 0x40
CONTROL_FILTER = 0x0C * 128 + 0x28
TECH_MODULATION = 0x0C * 128 + 0x60
COMP_DISTORTION_DELAY = 0x07 * 128 + 0x30
EARLY_REFLECTION = 0x0D * 128 + 0x50
NOISE_GATE_COMP_EQ = 0x0D * 128 + 0x70
VCM_AUTO_WAH = 0x0A * 128 + 0x00
VCM_TOUCH_WAH = 0x0A * 128 + 0x10
VCM_PEDAL_WAH = 0x0A * 128 + 0x20
DYNAMIC_FILTER = 0x0C * 128 + 0x20
ISOLATOR = 0x0C * 128 + 0x40
RING_MODULATOR = 0x0C * 128 + 0x00
CS_RING_MODULATOR = 0x0C * 128 + 0x08
DYNAMIC_RING_MODULATOR = 0x0C * 128 + 0x10
AUTO_SYNTH = 0x0C * 128 + 0x30
SPIRALIZER_P = 0x0C * 128 + 0x38
TEMPO_SPIRALIZER_P = 0x0C * 128 + 0x39
SPIRALIZER_F = 0x0C * 128 + 0x3A
TEMPO_SPIRALIZER_F = 0x0C * 128 + 0x3B
SPIRALIZERS = (SPIRALIZER_P, TEMPO_SPIRALIZER_P, SPIRALIZER_F, TEMPO_SPIRALIZER_F)
SLICE = 0x0C * 128 + 0x50
VINYL_BREAK = 0x0C * 128 + 0x70
BEAT_REPEAT_EVEN = 0x0C * 128 + 0x78
BEAT_REPEAT_TRIPLET = 0x0C * 128 + 0x79
BEAT_REPEAT_EVEN_TRIPLET = 0x0C * 128 + 0x7A
BEAT_REPEAT_FREE = 0x0C * 128 + 0x7B
BEAT_REPEATS = (BEAT_REPEAT_EVEN, BEAT_REPEAT_TRIPLET, BEAT_REPEAT_EVEN_TRIPLET, BEAT_REPEAT_FREE)
PRESENCE = 0x0D * 128 + 0x08
STEREOPHONIC_OPTIMIZER = 0x0D * 128 + 0x18
TALKING_MODULATOR = 0x0D * 128 + 0x20
WAVE_FOLDER = 0x0D * 128 + 0x28
VCM_MINI_FILTER = 0x0D * 128 + 0x29
VCM_MINI_BOOSTER = 0x0D * 128 + 0x2A
ROTARY = "org.oscairn.rotary"  # Oscairn Rotary (oscairn/effects): its own plugin, the SDK's binary state
ROTARY_SERIES = "0.5"
ROTARY_STATE_VERSION = 4
MODE_PARAM_ID = 1  # legacy Mode parameter id (hidden from effects 0.5.0)
TYPE_PARAM_ID = 2  # Effect Type parameter id (0-based stepped selector, effects >= 0.5.0)
MODE_STATE_VERSION = 2  # ModeFx state version 2 with MDL2 model body (effects >= 0.5.0)
PACKAGE_ID = "org.oscairn.effects"
PACKAGE_PLUGINS = frozenset({EQ, DELAY, DYNAMICS, REVERB, TREMOLO_ROTARY, CHORUS, AMP_CHAIN_PLUGIN, ROTARY})
ROTARY_VCM_FROM = (0, 4, 1)  # org.oscairn.effects 0.4.1 bundles org.oscairn.rotary with the Yamaha VCM models
ROTARY_AB_FROM = (0, 4, 2)  # org.oscairn.effects 0.4.2 adds Yamaha Rotary Speaker 1 and 2 models (06 20, 06 30)
ROTARY_MODEL_ITEMS_FROM = (0, 4, 5)  # org.oscairn.effects 0.4.5 ships RFC 0052 rotary-model items (org.oscairn.rotary 0.2.1)
MODE_MODELS_FROM = (0, 5, 0)  # org.oscairn.effects 0.5.0 splits Mode -> Type + Model (MDL2, RFC 0052 item types)
TYPE_MODELS_FROM = (0, 6, 0)  # org.oscairn.effects 0.6.0 adds the models that never were Modes (TYPE_MODELS)
TYPE_MODELS_061_FROM = (0, 6, 1)  # org.oscairn.effects 0.6.1 adds those of TYPES_061
TYPES_061 = (TEMPO_PHASER, DYNAMIC_PHASER, DYNAMIC_FLANGER, GS1_ENSEMBLE, CONTROL_DELAY)
TYPE_MODELS_070_FROM = (0, 7, 0)  # org.oscairn.effects 0.7.0 adds those of TYPES_070
EXACT_075_FROM = (0, 7, 5)  # org.oscairn.effects 0.7.5 plays EXACT_075's types by the reference's own laws
# Hall A rebuilt on the reference's coefficients and delays, the G Chorus' measured PM swing, the two of VARIATION_MODELS: type -> its plugin
EXACT_075 = {REV_X_HALL: REVERB, CHORUS_A: CHORUS, CLASSIC_COMPRESSOR: DYNAMICS, AMP_CHAIN: AMP_CHAIN_PLUGIN}
TYPES_070 = (EARLY_REFLECTION, UNI_COMP_DOWN, UNI_COMP_UP, PARALLEL_COMP, MS_EQ_COMPRESSOR, NOISE_GATE_COMP_EQ, VCM_MINI_FILTER,
             VCM_AUTO_WAH, VCM_TOUCH_WAH, VCM_PEDAL_WAH, DYNAMIC_FILTER, TALKING_MODULATOR, ISOLATOR, STEREOPHONIC_OPTIMIZER, PRESENCE,
             AMP_SIMULATOR_2, COMP_DISTORTION, US_HIGH_GAIN, AMP_CHAIN, BRITISH_LEGEND, NOISY, DIGITAL_TURNTABLE, BIT_CRUSHER, WAVE_FOLDER,
             VCM_MINI_BOOSTER, RING_MODULATOR, DYNAMIC_RING_MODULATOR, CS_RING_MODULATOR, AUTO_SYNTH, *SPIRALIZERS, CONTROL_FLANGER,
             CONTROL_PHASER, SLICE, VINYL_BREAK, *BEAT_REPEATS)
ROTARY_MODEL_ITEM_TYPE = "org.oscairn.effects.rotary-model"
REVERB_MODEL_ITEM_TYPE = "org.oscairn.effects.reverb-model"
DELAY_MODEL_ITEM_TYPE = "org.oscairn.effects.delay-model"
EQ_MODEL_ITEM_TYPE = "org.oscairn.effects.eq-model"
DYNAMICS_MODEL_ITEM_TYPE = "org.oscairn.effects.dynamics-model"
TREMOLO_MODEL_ITEM_TYPE = "org.oscairn.effects.tremolo-model"
CHORUS_MODEL_ITEM_TYPE = "org.oscairn.effects.chorus-model"
AMP_MODEL_ITEM_TYPE = "org.oscairn.effects.amp-model"
VCM_ROTARY_TYPES = {0x06 * 128 + 0x40: "Classic", 0x06 * 128 + 0x41: "Overdrive", 0x06 * 128 + 0x42: "Studio"}
VCM_MODELS = {0x06 * 128 + 0x40: 3, 0x06 * 128 + 0x41: 4, 0x06 * 128 + 0x42: 2}  # the rotary's Yamaha VCM model per type
ROTARY_MODEL_IDS = {
    0x06 * 128 + 0x42: (2, "org.oscairn.rotary.yamaha-vcm-studio"),
    0x06 * 128 + 0x40: (3, "org.oscairn.rotary.yamaha-vcm-classic"),
    0x06 * 128 + 0x41: (4, "org.oscairn.rotary.yamaha-vcm-overdrive"),
    ROTARY_SPEAKER_1: (5, "org.oscairn.rotary.yamaha-rotary-speaker-1"),
    ROTARY_SPEAKER_2: (6, "org.oscairn.rotary.yamaha-rotary-speaker-2"),
}
ROTARY_MODEL_SHAS = {
    "org.oscairn.rotary.yamaha-vcm-studio": "ee722605b8fb58897912b8efbdf970356f47f7a5e50e5288792adf7beeb92ab8",
    "org.oscairn.rotary.yamaha-vcm-classic": "7aa600acc4a939e5cf07dc864563be6fe9da1e88b136609a5b33ff793087248c",
    "org.oscairn.rotary.yamaha-vcm-overdrive": "affb6693960564a25c66a70586f3475be5864c32f996871f8fbe8e653bcef160",
    "org.oscairn.rotary.yamaha-rotary-speaker-1": "4ce9470fa2f174a9cde8a0b04117c9f58ec7d53c312f42a43e40c93ffdb28acd",
    "org.oscairn.rotary.yamaha-rotary-speaker-2": "86d23178763046cc8cfa03f3e924e40c1c5d37db0443f50f815b7db53fa6832c",
}
# Legacy (plugin_id, mode) -> (effect_type, model_id, item_type, picker_id, sha256) matching oscairn/effects plugin/src/modes.rs.
MODE_MODELS = {
    # Reverb: Types 0 Hall, 1 Room, 2 Plate
    (REVERB, HALL_A): (0, "org.oscairn.reverb.yamaha-rev-x-hall", REVERB_MODEL_ITEM_TYPE, "model",
                       "038a9f15073c0905e8ea364ddd8f1f970760be4fa03f17447c660b45d352c231"),
    (REVERB, HALL_B): (0, "org.oscairn.reverb.yamaha-spx-hall", REVERB_MODEL_ITEM_TYPE, "model",
                       "591e30fdafd6a18171f11be2c630174e742524b35d169f0da8b54d3cacff19e8"),
    (REVERB, STAGE_A): (0, "org.oscairn.reverb.yamaha-spx-stage", REVERB_MODEL_ITEM_TYPE, "model",
                        "ed58a9cc21a98c94fc4ae6b33b2c1cbe0b4433ee500a524578dfd17894f215fa"),
    (REVERB, HALL_C): (0, "org.oscairn.reverb.yamaha-r3-hall", REVERB_MODEL_ITEM_TYPE, "model",
                       "76d424141cdf74510eca6f6a4908b8ea42cc7e9354a2c675d2df7c78cfb0bdf6"),
    (REVERB, HD_HALL): (0, "org.oscairn.reverb.yamaha-hd-hall", REVERB_MODEL_ITEM_TYPE, "model",
                        "b8688a8c5ef0b4e32f229821d64bbec6a022deaecf233e391b87d61bbedb45e8"),
    (REVERB, HD_ROOM): (1, "org.oscairn.reverb.yamaha-hd-room", REVERB_MODEL_ITEM_TYPE, "model",
                        "a02af46d1e692f7b2e97668acab5aaaa51614b1f91573f3a3acbde6357c979ed"),
    (REVERB, HD_PLATE): (2, "org.oscairn.reverb.yamaha-hd-plate", REVERB_MODEL_ITEM_TYPE, "model",
                         "84cdb538b6ab9a0b58a12b85941d0372904d5fec1f3c7dd170468fbad15bafbf"),
    # Delay: Types 0 Cross Delay, 1 Stereo Delay, 2 LCR Delay, 3 Mono Delay
    (DELAY, TEMPO_CROSS): (0, "org.oscairn.delay.yamaha-tempo-cross-delay", DELAY_MODEL_ITEM_TYPE, "model",
                           "032a0b24ffd7f7ecfa573d4b1d93872b1f73f1c44536afd129c104c7782b2a8d"),
    (DELAY, CROSS): (0, "org.oscairn.delay.yamaha-cross-delay", DELAY_MODEL_ITEM_TYPE, "model",
                     "3a10ff9ce2d2d6aa5937855dde182e8af2387f74a4d7fce37028c8b0526ca6dc"),
    (DELAY, TEMPO_STEREO): (1, "org.oscairn.delay.yamaha-tempo-delay-stereo", DELAY_MODEL_ITEM_TYPE, "model",
                            "1d71c19bf0e2f51c3c466c0de1d559043f48644cb8745ae33b6cc83596c5cedb"),
    (DELAY, LR): (1, "org.oscairn.delay.yamaha-delay-lr", DELAY_MODEL_ITEM_TYPE, "model",
                  "2f7ef2fdc95d78e353dc1602041f0c38e27ecd07c1f9579d58d85d328d235fb3"),
    (DELAY, LCR): (2, "org.oscairn.delay.yamaha-delay-lcr", DELAY_MODEL_ITEM_TYPE, "model",
                   "7db3f5460032913926affacee5c237e2218fa221c1cf35e8590f4d19e09dcda3"),
    (DELAY, TEMPO_MONO): (3, "org.oscairn.delay.yamaha-tempo-delay-mono", DELAY_MODEL_ITEM_TYPE, "model",
                          "2105fdc90c3055bb670da5fec6e04d8441a9ebe38570f176a9c1e8cd21d7f0c5"),
    # EQ: Type 0 Parametric EQ
    (EQ, FIVE_BAND): (0, "org.oscairn.eq.yamaha-vcm-eq-501", EQ_MODEL_ITEM_TYPE, "model",
                      "fb48aa5cd8c0af715bac1d26aa8f6e580392fddfc9f37710494acfe9a8b8087d"),
    (EQ, TWO_BAND): (0, "org.oscairn.eq.yamaha-2-band-eq", EQ_MODEL_ITEM_TYPE, "model",
                     "0e829bed1d297defd6acd6a8b5d007295dc222375b328c6d346f66dd48cbdd4d"),
    (EQ, THREE_BAND): (0, "org.oscairn.eq.yamaha-3-band-eq", EQ_MODEL_ITEM_TYPE, "model",
                       "f576de49cf1622a89090783b13e876c0661661c2002f09917934df88da1eb7bb"),
    (EQ, MASTER_EQ): (0, "org.oscairn.eq.yamaha-5-band-eq", EQ_MODEL_ITEM_TYPE, "model",
                      "6918e2c8e207e8a9924e838de9a67bccb1abe0cd6b5ab31392338509ee52e5ce"),
    # Dynamics: Type 0 Compressor
    (DYNAMICS, CIRCUIT_COMPRESSOR): (0, "org.oscairn.dynamics.yamaha-vcm-compressor-376", DYNAMICS_MODEL_ITEM_TYPE, "model",
                                     "f3e2369292e0fd2beb481f68869622e7171448e3deb5ee5ca26d8a2986876572"),
    (DYNAMICS, COMPRESSOR_A_MODE): (0, "org.oscairn.dynamics.yamaha-classic-compressor", DYNAMICS_MODEL_ITEM_TYPE, "model",
                                    "21e685c9451446456ddb8fa2fcdc0b873884940d60b2fbf60b506553e1b30b19"),
    # Tremolo & Rotary: Types 0 Rotary (picker "rotary"), 1 Auto Pan, 2 Tremolo (picker "tremolo")
    (TREMOLO_ROTARY, ROTARY_A): (0, "org.oscairn.rotary.yamaha-rotary-speaker-1", ROTARY_MODEL_ITEM_TYPE, "rotary",
                                 "4ce9470fa2f174a9cde8a0b04117c9f58ec7d53c312f42a43e40c93ffdb28acd"),
    (TREMOLO_ROTARY, AUTO_PAN_MODE): (1, "org.oscairn.tremolo.yamaha-auto-pan", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
                                      "0e9e972e87e417cd573e858a0de4129ad7de849b7b0062395ef3a93fbe05d2c8"),
    (TREMOLO_ROTARY, TREMOLO_MODE): (2, "org.oscairn.tremolo.yamaha-tremolo", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
                                     "5101b7f43f04013ff49095a9e8411b31fee7cdffa166fbaad320b4d0cf3c5961"),
    # Chorus: Types 0 Chorus, 1 Dual Modulator, 2 Detune
    (CHORUS, CHORUS_A_MODE): (0, "org.oscairn.chorus.yamaha-g-chorus", CHORUS_MODEL_ITEM_TYPE, "model",
                              "82fdeb28f6822e3e62aae6d6bb180e6dee0d9764d2d2cf2b80a49c770cd45d81"),
    (CHORUS, CHORUS_B_MODE): (0, "org.oscairn.chorus.yamaha-spx-chorus", CHORUS_MODEL_ITEM_TYPE, "model",
                              "42801c6353d336550cded897fc54af954511b20ad5ce8e9eebe730f987982b3c"),
    (CHORUS, DUAL_MODULATOR_MODE): (1, "org.oscairn.chorus.yamaha-2-modulator", CHORUS_MODEL_ITEM_TYPE, "model",
                                    "23a5dc21af09f8b17da52dd687ed5073ad016dc16f543958ae74558e3d6c0655"),
    (CHORUS, CHORUS_C_MODE): (0, "org.oscairn.chorus.yamaha-symphonic", CHORUS_MODEL_ITEM_TYPE, "model",
                              "fccfcd63db3214a3e663dc27181632a41e91c4fe1b500b668c213df70a1cdd31"),
    (CHORUS, ENSEMBLE_DETUNE_MODE): (2, "org.oscairn.chorus.yamaha-ensemble-detune", CHORUS_MODEL_ITEM_TYPE, "model",
                                     "ba2f018d711ff292133f1cad8e0145065e5b65935df6ed484edc08f6d038c362"),
    # Amp Chain: Type 0 Amp
    (AMP_CHAIN_PLUGIN, AMP_CHAIN_A_MODE): (0, "org.oscairn.amp.yamaha-multi-fx", AMP_MODEL_ITEM_TYPE, "model",
                                           "81bb696fd16ef47850e73a40683d998f0f331b53cab87cc0d6a5dc15ae7835c7"),
}
# The models that never were Modes (effects >= 0.6.0), by effect type number: (plugin_id, then as MODE_MODELS). The two delays
# share one Type and one parameter set, as do R3 Room and SPX Room.
TYPE_MODELS = {
    MULTI_BAND_COMP: (DYNAMICS, 1, "org.oscairn.dynamics.yamaha-multi-band-comp", DYNAMICS_MODEL_ITEM_TYPE, "model",
                      "f672a94d68b5e1e92c24260e6b93ac6869680d7b96d3626d52b22360f956e1d8"),
    JAZZ_COMBO: (AMP_CHAIN_PLUGIN, 1, "org.oscairn.amp.yamaha-jazz-combo", AMP_MODEL_ITEM_TYPE, "model",
                 "ef972086ac870e7f5d68d546c94bcabab07bcfcfa6007608d45d180777829dd0"),
    ANALOG_DELAY_RETRO: (DELAY, 4, "org.oscairn.delay.yamaha-analog-delay-retro", DELAY_MODEL_ITEM_TYPE, "model",
                         "0c87dba4eb3a56220c20fff64b470c1ecbb90b01c0401bc4405367b24dbb29dc"),
    ANALOG_DELAY_MODERN: (DELAY, 4, "org.oscairn.delay.yamaha-analog-delay-modern", DELAY_MODEL_ITEM_TYPE, "model",
                          "6e638306a1d2b759f600ec92b9b0c1f3cfa9359d26b596bc7edfad6a21aa75ae"),
    REV_X_ROOM: (REVERB, 1, "org.oscairn.reverb.yamaha-rev-x-room", REVERB_MODEL_ITEM_TYPE, "model",
                 "8f385a4720f7a8c643f7c7688b4c97c8f43ece4fa06d749a9a0ec0b7bf050bd9"),
    R3_ROOM: (REVERB, 1, "org.oscairn.reverb.yamaha-r3-room", REVERB_MODEL_ITEM_TYPE, "model",
              "d731e6dc7e3794bd1a194eab27811551a8b2468d06ba8cceba8d92b1ca8aca93"),
    SPX_ROOM: (REVERB, 1, "org.oscairn.reverb.yamaha-spx-room", REVERB_MODEL_ITEM_TYPE, "model",
               "c871ea568516f11d67ac7d5d9a1ab3a2baea9d3278f3e79672b8d538ec718537"),
    R3_PLATE: (REVERB, 2, "org.oscairn.reverb.yamaha-r3-plate", REVERB_MODEL_ITEM_TYPE, "model",
               "510ab8204bad4365f15919aaf50eda4839a395a55d1edccf3af26304587e0278"),
    GATED_REVERB: (REVERB, 3, "org.oscairn.reverb.yamaha-gated-reverb", REVERB_MODEL_ITEM_TYPE, "model",
                   "65d2ec522754af278bc8b66b2de808e67c576697c42b3819e3fe830588cd3fab"),
    REVERSE_REVERB: (REVERB, 4, "org.oscairn.reverb.yamaha-reverse-reverb", REVERB_MODEL_ITEM_TYPE, "model",
                     "c39fb86d12e039437ad3a458e1c00744fd173e50366e8dc8f978607965b9298d"),
    SHIMMER_REVERB: (REVERB, 5, "org.oscairn.reverb.yamaha-shimmer-reverb", REVERB_MODEL_ITEM_TYPE, "model",
                     "728a2a81fad2a9350607cbdba513c8b2b2e3ba4101e7d61ba47f3d939ddb4407"),
    SPACE_SIMULATOR: (REVERB, 6, "org.oscairn.reverb.yamaha-space-simulator", REVERB_MODEL_ITEM_TYPE, "model",
                      "39eb3173bcccc04e31950b0ec747076fe4a04e81cc2515a66fa01df65c90893d"),
    DAMPER_RESONANCE: (REVERB, 7, "org.oscairn.reverb.yamaha-damper-resonance", REVERB_MODEL_ITEM_TYPE, "model",
                       "19a0dec5f79f4f401adf3c9dfc2fb9825cf98ab07cd59c66a45089fe2cfc973f"),
    VCM_FLANGER: (CHORUS, 3, "org.oscairn.chorus.yamaha-vcm-flanger", CHORUS_MODEL_ITEM_TYPE, "model",
                  "ad473abf091f981ef35f24b96eb21d574b536851232f69e597328e1a47cf07cf"),
    CLASSIC_FLANGER: (CHORUS, 3, "org.oscairn.chorus.yamaha-classic-flanger", CHORUS_MODEL_ITEM_TYPE, "model",
                      "40d92b5da9f006a30300ac969ac2a551accef7f4a02d4c379f0710aa29d5dab1"),
    TEMPO_FLANGER: (CHORUS, 3, "org.oscairn.chorus.yamaha-tempo-flanger", CHORUS_MODEL_ITEM_TYPE, "model",
                    "098af061c38a73b8905f81f7a5347f639d49cb8ba4ff79a1ac3908fbf9f11fec"),
    VCM_PHASER_MONO: (CHORUS, 4, "org.oscairn.chorus.yamaha-vcm-phaser-mono", CHORUS_MODEL_ITEM_TYPE, "model",
                      "e8e96cc2abc5a0f9a0b0f22f885aeb606b8453d0aad972167a1f1af0dbca072f"),
    VCM_PHASER_STEREO: (CHORUS, 4, "org.oscairn.chorus.yamaha-vcm-phaser-stereo", CHORUS_MODEL_ITEM_TYPE, "model",
                        "12273b8cd2a283fcb73974a17b9c03aebab1066c85b5a6a3eb03f3afbdbcab03"),
    PITCH_CHANGE: (CHORUS, 5, "org.oscairn.chorus.yamaha-pitch-change", CHORUS_MODEL_ITEM_TYPE, "model",
                   "c5884ab493557acb5ce7d0a6b283b181279d9744a5566ce32cf1f813bd549dcb"),
    LO_FI: (AMP_CHAIN_PLUGIN, 2, "org.oscairn.amp.yamaha-lo-fi", AMP_MODEL_ITEM_TYPE, "model",
            "58363d53c007470982ea88a9cfd781fe09f95cc2e34308f5b8b8e5a59f03a652"),
    HARMONIC_ENHANCER: (AMP_CHAIN_PLUGIN, 3, "org.oscairn.amp.yamaha-harmonic-enhancer", AMP_MODEL_ITEM_TYPE, "model",
                        "2a6d06e93ec98382d4ca2365d37b2938c282af661d58fbfc084acfb736057068"),
    US_COMBO: (AMP_CHAIN_PLUGIN, 4, "org.oscairn.amp.yamaha-us-combo", AMP_MODEL_ITEM_TYPE, "model",
               "c215c49f1758929e0bd40cf1fa004fd5269fd3ee2f937c4c6dd845caa97d1bf3"),
    BRITISH_COMBO: (AMP_CHAIN_PLUGIN, 5, "org.oscairn.amp.yamaha-british-combo", AMP_MODEL_ITEM_TYPE, "model",
                    "010d4b0864775f07e5e0a640586a8a0a076e427de25b58f1f265bf06f688493e"),
    BRITISH_LEAD: (AMP_CHAIN_PLUGIN, 6, "org.oscairn.amp.yamaha-british-lead", AMP_MODEL_ITEM_TYPE, "model",
                   "1c600ec59132e590cd189740813808696613b5ce65596e074fc686a857fdc023"),
    SMALL_STEREO: (AMP_CHAIN_PLUGIN, 7, "org.oscairn.amp.yamaha-small-stereo", AMP_MODEL_ITEM_TYPE, "model",
                   "7a794f58cced53e1392779092b641e1b67feb5b6d1d5bea7dcd648624717c408"),
    AMP_SIMULATOR_1: (AMP_CHAIN_PLUGIN, 8, "org.oscairn.amp.yamaha-amp-simulator-1", AMP_MODEL_ITEM_TYPE, "model",
                      "ef1043f8de4f26a9c6fc79c2ed70a738424131e23a275678af96c7a9758608ad"),
    COMP_DISTORTION_DELAY: (AMP_CHAIN_PLUGIN, 9, "org.oscairn.amp.yamaha-comp-distortion-delay", AMP_MODEL_ITEM_TYPE, "model",
                            "bbce9bbe58e741654e2bb82f389f059d2fc7fb2de5a9c5db1c97aafd3128252a"),
    CONTROL_FILTER: (EQ, 1, "org.oscairn.eq.yamaha-control-filter", EQ_MODEL_ITEM_TYPE, "model",
                     "543bf524531840df28f8beaeee21ed2ca68b6dcb30b88f177660a6bf1cd13f64"),
    TECH_MODULATION: (CHORUS, 6, "org.oscairn.chorus.yamaha-tech-modulation", CHORUS_MODEL_ITEM_TYPE, "model",
                      "ac15d1c019ffdbf18a2babe465fb8c3a9c2d0015e9934a56258b1b8f477efb8d"),
    TEMPO_PHASER: (CHORUS, 4, "org.oscairn.chorus.yamaha-tempo-phaser", CHORUS_MODEL_ITEM_TYPE, "model",
                   "90a8d0294592ebd61b60c8b498cdb6d44d8ff07863a7e1b62f640099c1adfc0f"),
    DYNAMIC_PHASER: (CHORUS, 4, "org.oscairn.chorus.yamaha-dynamic-phaser", CHORUS_MODEL_ITEM_TYPE, "model",
                     "2b4cdefe59c0594de78f4e281db35d1b788e12d74231e03ba1e4551335a27de0"),
    DYNAMIC_FLANGER: (CHORUS, 3, "org.oscairn.chorus.yamaha-dynamic-flanger", CHORUS_MODEL_ITEM_TYPE, "model",
                      "44d0fde4c7eb96fbb087e74a9fbe989fff0c5c0ba1cfcd79bfe38137e0e9e782"),
    GS1_ENSEMBLE: (CHORUS, 10, "org.oscairn.chorus.yamaha-gs1-ensemble-tremolo", CHORUS_MODEL_ITEM_TYPE, "model",
                   "ce94952d95a7fce7ab34ae3698eca614477f3aba9525f3f137ca76245aa5012f"),
    CONTROL_DELAY: (DELAY, 5, "org.oscairn.delay.yamaha-control-delay", DELAY_MODEL_ITEM_TYPE, "model",
                    "e1a752d21fdec353020ecbeb05f5b4b1f00ffa887155be2b0b18b3dacb866492"),
    EARLY_REFLECTION: (REVERB, 8, "org.oscairn.reverb.yamaha-early-reflection", REVERB_MODEL_ITEM_TYPE, "model",
                       "db62e3909c5b56141edb8e1050fdcd07fe13d108c56c0cc7359d38b384b24370"),
    UNI_COMP_DOWN: (DYNAMICS, 2, "org.oscairn.dynamics.yamaha-uni-comp-down", DYNAMICS_MODEL_ITEM_TYPE, "model",
                    "746f4ebae3cfc91e0051964918a17c6be63464d0d6a2f9c9f11da049d6eb4791"),
    UNI_COMP_UP: (DYNAMICS, 3, "org.oscairn.dynamics.yamaha-uni-comp-up", DYNAMICS_MODEL_ITEM_TYPE, "model",
                  "4f4556ac6519d62bacf1ed03bb8a8e95d7253d28b65dbac667e8c4488f868082"),
    PARALLEL_COMP: (DYNAMICS, 4, "org.oscairn.dynamics.yamaha-parallel-comp", DYNAMICS_MODEL_ITEM_TYPE, "model",
                    "a14784d33988aa95ae214e106b4b3e47eab7b7aba9c3caf9df742def6014a0fa"),
    MS_EQ_COMPRESSOR: (DYNAMICS, 5, "org.oscairn.dynamics.yamaha-ms-eq-compressor", DYNAMICS_MODEL_ITEM_TYPE, "model",
                       "762bd08f12f6db5b989172eacc372a789aa415b1e281d592c512b955bd0725b6"),
    NOISE_GATE_COMP_EQ: (DYNAMICS, 6, "org.oscairn.dynamics.yamaha-noise-gate-comp-eq", DYNAMICS_MODEL_ITEM_TYPE, "model",
                         "518967cedc0ff3331a36a3d498a5e95afe83cb26c64ca0d146ad604e934d0f84"),
    VCM_MINI_FILTER: (EQ, 2, "org.oscairn.eq.yamaha-vcm-mini-filter", EQ_MODEL_ITEM_TYPE, "model",
                      "3cfc742f08e33d6b74bb5f151184787df88addce4685f37a34fcfb08c3fb4e03"),
    VCM_AUTO_WAH: (EQ, 3, "org.oscairn.eq.yamaha-vcm-auto-wah", EQ_MODEL_ITEM_TYPE, "model",
                   "7e58996c711fc582083bf193fc7245497e3ae8aad1cb26145cfeacd243ffc9c4"),
    VCM_TOUCH_WAH: (EQ, 4, "org.oscairn.eq.yamaha-vcm-touch-wah", EQ_MODEL_ITEM_TYPE, "model",
                    "6e1a55725d07fa8c4ac1879f7b6f1e33a13ff28f59285e7bcca03cc877a61f11"),
    VCM_PEDAL_WAH: (EQ, 5, "org.oscairn.eq.yamaha-vcm-pedal-wah", EQ_MODEL_ITEM_TYPE, "model",
                    "897177045535b68776dbccf87055dd4646d74f08bea8d9bb57ff2d3c68f13dcc"),
    DYNAMIC_FILTER: (EQ, 6, "org.oscairn.eq.yamaha-dynamic-filter", EQ_MODEL_ITEM_TYPE, "model",
                     "5ac881c7d2887127c9654832f16fb448da08a41b0aec820b9bebb1dce6bed00c"),
    TALKING_MODULATOR: (EQ, 7, "org.oscairn.eq.yamaha-talking-modulator", EQ_MODEL_ITEM_TYPE, "model",
                        "428b97dc1fbd40c45b95fbeab7132f7d60078e464c078434d9a49bb47d0b2d7c"),
    ISOLATOR: (EQ, 8, "org.oscairn.eq.yamaha-isolator", EQ_MODEL_ITEM_TYPE, "model",
               "9c5203b8e713ba70af06d57470f41b85f21d7bfd125daf55203aff1e8efa1144"),
    STEREOPHONIC_OPTIMIZER: (EQ, 9, "org.oscairn.eq.yamaha-stereophonic-optimizer", EQ_MODEL_ITEM_TYPE, "model",
                             "6a3239eeb95c01f0b4fc94d0997547cf8c090bebbd1cd9554204d1f3a3e14737"),
    PRESENCE: (EQ, 10, "org.oscairn.eq.yamaha-presence", EQ_MODEL_ITEM_TYPE, "model",
               "22ca70cf420ff962d0ba2c4027e5296b2931fd3131b52c82167cb8943981ff5f"),
    AMP_SIMULATOR_2: (AMP_CHAIN_PLUGIN, 8, "org.oscairn.amp.yamaha-amp-simulator-2", AMP_MODEL_ITEM_TYPE, "model",
                      "783ddd95fa5abbf8a1f334e502d62e0b996a5e462ed60de986ce603ee33b8f20"),
    COMP_DISTORTION: (AMP_CHAIN_PLUGIN, 10, "org.oscairn.amp.yamaha-comp-distortion", AMP_MODEL_ITEM_TYPE, "model",
                      "27206e56db8dd362e9e2acb37f4ce17a2482ceaebf0b5735baea357712e0dbe4"),
    US_HIGH_GAIN: (AMP_CHAIN_PLUGIN, 6, "org.oscairn.amp.yamaha-us-high-gain", AMP_MODEL_ITEM_TYPE, "model",
                   "35e7816a7cb65fa26fbe3ed85d80f28b970f8604273b2043a9fef33284d5a589"),
    AMP_CHAIN: (AMP_CHAIN_PLUGIN, 0, "org.oscairn.amp.yamaha-multi-fx-full", AMP_MODEL_ITEM_TYPE, "model",
                "f36d7207199f1aa8d0c4130a6cb5b685f3c9a291cf602e6ee0966ad6c5e9d66f"),
    BRITISH_LEGEND: (AMP_CHAIN_PLUGIN, 6, "org.oscairn.amp.yamaha-british-legend", AMP_MODEL_ITEM_TYPE, "model",
                     "847f32f45c5d833cfdea8b6534e6f49347f60d9e73467475ff1482a3a7c2f6fc"),
    NOISY: (AMP_CHAIN_PLUGIN, 13, "org.oscairn.amp.yamaha-noisy", AMP_MODEL_ITEM_TYPE, "model",
            "8742afb1b9dfc69e64c50de646048445010c621514cf1a3887785d2ab4c4319d"),
    DIGITAL_TURNTABLE: (AMP_CHAIN_PLUGIN, 14, "org.oscairn.amp.yamaha-digital-turntable", AMP_MODEL_ITEM_TYPE, "model",
                        "b6e394965f086fc8192b9ecfbbd26eac7d3cb6d98f39db8980323c696c92f336"),
    BIT_CRUSHER: (AMP_CHAIN_PLUGIN, 11, "org.oscairn.amp.yamaha-bit-crusher", AMP_MODEL_ITEM_TYPE, "model",
                  "ab81b613ad4a1cc52ec39a1d89592d885d2ce3342a2d710da0db141462e6beb4"),
    WAVE_FOLDER: (AMP_CHAIN_PLUGIN, 12, "org.oscairn.amp.yamaha-wave-folder", AMP_MODEL_ITEM_TYPE, "model",
                  "b4dacce72a6a14b41ac135c3525fe1a4279f612e866a0ecfbf1e0aeabb86540e"),
    VCM_MINI_BOOSTER: (AMP_CHAIN_PLUGIN, 15, "org.oscairn.amp.yamaha-vcm-mini-booster", AMP_MODEL_ITEM_TYPE, "model",
                       "a2935897ccccdb7b3b11e78980603d3a92ed3e0a88a0da0de53a2400b530a1d4"),
    RING_MODULATOR: (TREMOLO_ROTARY, 3, "org.oscairn.tremolo.yamaha-ring-modulator", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
                     "cb80b92385024430f8dd4fe8b2d821df9bd8bb72c0b55c0e3f754e8f91e49863"),
    DYNAMIC_RING_MODULATOR: (TREMOLO_ROTARY, 4, "org.oscairn.tremolo.yamaha-dynamic-ring-modulator", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
                             "6e218af59abc5df80eb25bf90d4c99986d78d760fd600561ea7f3ddaf73e245f"),
    CS_RING_MODULATOR: (TREMOLO_ROTARY, 5, "org.oscairn.tremolo.yamaha-cs-ring-modulator", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
                        "60b902b4b507d7e6c93e23ff697397b4976f303370579527d5006b7363e03c89"),
    AUTO_SYNTH: (TREMOLO_ROTARY, 6, "org.oscairn.tremolo.yamaha-auto-synth", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
                 "dc2a241261c1f9db3362e16de095bef18039e83c7958adb3490a2b6042143c79"),
    SPIRALIZER_P: (TREMOLO_ROTARY, 7, "org.oscairn.tremolo.yamaha-spiralizer-p", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
                   "7329f95fb254e13a62fa9300291d7011db422202d6f292823ac1629240584e94"),
    TEMPO_SPIRALIZER_P: (TREMOLO_ROTARY, 7, "org.oscairn.tremolo.yamaha-tempo-spiralizer-p", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
                         "0d6dca6b0d053e5cb91008d516172bc2fe7a9192b17573ed7310f0ee16186b6e"),
    SPIRALIZER_F: (TREMOLO_ROTARY, 8, "org.oscairn.tremolo.yamaha-spiralizer-f", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
                   "2cca1ad76ac4aa354c6f0970323483706230a14195407484842cd00ef2a3948b"),
    TEMPO_SPIRALIZER_F: (TREMOLO_ROTARY, 8, "org.oscairn.tremolo.yamaha-tempo-spiralizer-f", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
                         "41823a0a3f3c7ab0b7607697bd59e6ee7ab92196cd74cdfc11f811dcf2f36c49"),
    CONTROL_FLANGER: (CHORUS, 3, "org.oscairn.chorus.yamaha-control-flanger", CHORUS_MODEL_ITEM_TYPE, "model",
                      "4ddeffc826a10a0b78253adbf96ffc9a1af91f1c83d9ee0a1313708661f4adf0"),
    CONTROL_PHASER: (CHORUS, 4, "org.oscairn.chorus.yamaha-control-phaser", CHORUS_MODEL_ITEM_TYPE, "model",
                     "4e966a018f40750d29d34991cfa16c2ef6dafb7baee7402f752c66650e6b2fb8"),
    SLICE: (TREMOLO_ROTARY, 9, "org.oscairn.tremolo.yamaha-slice", TREMOLO_MODEL_ITEM_TYPE, "tremolo",
            "d6a3709ba5ced46cb7739c679e572663168826c10c646d0f7661d2a3cc49690d"),
    VINYL_BREAK: (DELAY, 7, "org.oscairn.delay.yamaha-vinyl-break", DELAY_MODEL_ITEM_TYPE, "model",
                  "b89ae94854355e1b306f962b96668cd4bb7c99a5f248986e99f7a26116a137e5"),
    **{t: (DELAY, 6, "org.oscairn.delay.yamaha-beat-repeat", DELAY_MODEL_ITEM_TYPE, "model",
           "ba84a9a13b9f6cd8e740bc0f84ea988ab194867b3761787eb757b9f3db620c3b") for t in BEAT_REPEATS},
}
# The types that work at another level on the Variation bus than as an insertion have a model of their own there (effects >= 0.7.5), as TYPE_MODELS
VARIATION_MODELS = {
    CLASSIC_COMPRESSOR: (DYNAMICS, 0, "org.oscairn.dynamics.yamaha-classic-compressor-variation", DYNAMICS_MODEL_ITEM_TYPE, "model",
                         "a468109e29e40e4730239d22314f687a1ec03cc7966f7a8a28ec3d500a2fc61d"),
    AMP_CHAIN: (AMP_CHAIN_PLUGIN, 0, "org.oscairn.amp.yamaha-multi-fx-full-variation", AMP_MODEL_ITEM_TYPE, "model",
                "2d695918decc28930c40f461a82179c373312c9da09246c8e10b1e88eeea4a88"),
}
_MODE_MODEL_INFO = {model_id: (plugin_id, effect_type, item_type, picker_id, sha256)
                    for plugin_id, effect_type, model_id, item_type, picker_id, sha256 in
                    [(plugin_id, *model) for (plugin_id, _), model in MODE_MODELS.items()] + list(TYPE_MODELS.values()) + list(VARIATION_MODELS.values())}
VCM_SPEED_CONTROL_DEST = 379  # controller box destination VCM Rotary Parameter 3 (377-400: parameters 1-24, Part 1 only)
VCM_NOISE_OFF = -120.0  # the rotary's Noise at which it is off (dB)


def _version(version):
    parts = []
    for p in (version or "").split("."):
        try:
            parts.append(int(p))
        except ValueError:
            break
    return tuple(parts)


def rotary_vcm_enabled(available, effects_version=None):
    """Whether VCM Rotary Speaker (06 40-42) routes to org.oscairn.rotary (>= 0.4.1, or local build when version is None)."""
    return bool(available) and (effects_version is None or _version(effects_version) >= ROTARY_VCM_FROM)


def rotary_ab_enabled(available, effects_version=None):
    """Whether Rotary Speaker 1 & 2 (06 20, 06 30) route to org.oscairn.rotary (>= 0.4.2)."""
    return bool(available) and effects_version is not None and _version(effects_version) >= ROTARY_AB_FROM


def rotary_model_items_enabled(rotary_version=None, effects_version=None):
    """Whether org.oscairn.rotary uses RFC 0052 model items (>= 0.2.0, or org.oscairn.effects >= 0.4.5)."""
    return ((effects_version is not None and _version(effects_version) >= ROTARY_MODEL_ITEMS_FROM)
            or (rotary_version is not None and _version(rotary_version) >= (0, 2, 0)))


def mode_models_enabled(effects_version=None):
    """Whether mode-based effects plugins use Type + Model (OSCS v2 MDL2, org.oscairn.effects >= 0.5.0)."""
    return effects_version is not None and _version(effects_version) >= MODE_MODELS_FROM


def type_models_enabled(effects_version=None):
    """The types of TYPE_MODELS, the models that never were Modes, that the effects plugins have at this org.oscairn.effects version."""
    version = _version(effects_version)
    return frozenset(t for t in TYPE_MODELS if version >= (
        TYPE_MODELS_070_FROM if t in TYPES_070 else TYPE_MODELS_061_FROM if t in TYPES_061 else TYPE_MODELS_FROM))


def exact_types(package_version):
    """The types of EXACT_075 whose plugin is from org.oscairn.effects 0.7.5 on. `package_version`: a plugin ID -> its package's version."""
    return frozenset(t for t, plugin in EXACT_075.items() if _version(package_version(plugin)) >= EXACT_075_FROM)


def is_built(t, rotary_ab=False, type_models=()):
    """Whether effect type `t` can be built given `rotary_ab` (>= 0.4.2) and `type_models` (type_models_enabled)."""
    if t in TYPE_MODELS and t != AMP_CHAIN:  # that was a Mode before
        return t in type_models
    return t in BUILT or (rotary_ab and t == ROTARY_SPEAKER_2)


# Node roles (RFC 0016) by the names effects get here
ROLES = {"Insertion A": "insertion-a", "Insertion B": "insertion-b", "3-band EQ": "part-eq", "2-band EQ": "part-eq",
         "Reverb": "reverb", "Variation": "variation", "Master Effect": "master-effect", "Master EQ": "master-eq",
         "VCM Rotary": "insertion-b"}  # the VCM Rotary takes Part 1's Insertion B slot (measured)


def decode_oscs_body(state_bytes):
    """Trailing body bytes of an OSCS binary state, or b'' if not an OSCS state."""
    if not isinstance(state_bytes, bytes) or len(state_bytes) < 17 or state_bytes[:4] != b"OSCS":
        return b""
    _, n = struct.unpack_from("<II", state_bytes, 5)
    off = 13 + 12 * n
    if off + 4 > len(state_bytes):
        return b""
    body_len = struct.unpack_from("<I", state_bytes, off)[0]
    return state_bytes[off + 4: off + 4 + body_len]


def decode_rotary_model_body(body):
    """Decode a rotary MDL1 body -> model_id, or None."""
    if len(body) < 6 or body[:4] != b"MDL1":
        return None
    n = struct.unpack_from("<H", body, 4)[0]
    if len(body) < 6 + n:
        return None
    return body[6: 6 + n].decode("utf-8")


def decode_mode_model_body(body):
    """Decode a ModeFx MDL2 body -> (effect_type, model_id, sha256), or None."""
    if len(body) < 12 or body[:4] != b"MDL2":
        return None
    effect_type, id_len = struct.unpack_from("<IH", body, 4)
    id_end = 10 + id_len
    if id_end + 2 > len(body):
        return None
    model_id = body[10:id_end].decode("utf-8")
    sha_len = struct.unpack_from("<H", body, id_end)[0]
    sha_end = id_end + 2 + sha_len
    if sha_end != len(body):
        return None
    sha256 = body[id_end + 2:sha_end].decode("utf-8")
    return effect_type, model_id, sha256


def plugin_of(text):
    """The plugin a state is for (its first line names it; OSCS MDL2 names its mode plugin; OSCS MDL1 is the rotary's)."""
    if isinstance(text, bytes):
        body = decode_oscs_body(text)
        decoded = decode_mode_model_body(body)
        if decoded is not None:
            _, model_id, _ = decoded
            return _MODE_MODEL_INFO[model_id][0]
        return ROTARY
    return text.split("\n", 1)[0].split()[1]


def node_model_refs(state_data, plugin_version=None, effects_version=None):
    """RFC 0052 `(assets, item_choices)` for an effect node whose state is `state_data`."""
    if not isinstance(state_data, bytes):
        return [], []
    body = decode_oscs_body(state_data)
    rotary_id = decode_rotary_model_body(body)
    if rotary_id is not None:
        if rotary_model_items_enabled(plugin_version, effects_version) and rotary_id in ROTARY_MODEL_SHAS:
            return [oscairn.model_asset(ROTARY_MODEL_ITEM_TYPE, rotary_id, ROTARY_MODEL_SHAS[rotary_id])], []
        return [], []
    mode_choice = decode_mode_model_body(body)
    if mode_choice is not None:
        effect_type, model_id, sha256 = mode_choice
        _, _, item_type, picker_id, default_sha = _MODE_MODEL_INFO[model_id]
        sha = sha256 or default_sha
        return ([oscairn.model_asset(item_type, model_id, sha)],
                [{"picker": picker_id, "value": effect_type, "type": item_type, "id": model_id, "sha256": sha}])
    return [], []


def rotary_part(sec, fx, index, p1, available, effects_version=None):
    """Part `index`'s VCM Rotary as a chain entry (label, state, display name) for Insertion B's slot (Part 1 only, with
    that slot's switch on and the rotary available) or None, and the reason it is left out (None when it is in or there
    is none)."""
    if not fx or not fx.get("rotary") or index != 0:
        return None, None
    r = fx["rotary"]
    if not p1.peek("Insertion FX B Switch"):
        why = "the VCM Rotary plays only while Part 1's Insertion B switch is on (measured), and it is off"
    elif not available:
        why = f"{ROTARY} is not published yet (a local build with --plugin-dir includes it)"
    elif not rotary_vcm_enabled(available, effects_version):
        why = f"{ROTARY} requires {PACKAGE_ID} >= 0.4.1 (got {effects_version})"
    else:
        return ("VCM Rotary", r["state"], display_name(r["type"])), None
    add(sec, DROPPED, "common.rotary", "VCM Rotary Speaker Type", why, r["type"])
    return None, why


def rotary_box_params(fx, index, why):
    """{controller box destination 377-400: the VCM Rotary's box spec or the reason a box on it is not converted}: Speed
    Control's spec is ("vcm-speed", effect name, stored Speed Control), another parameter's ("vcm-param", effect name,
    parameter number, the block's raw parameters)."""
    if not fx or not fx.get("rotary"):
        reason = "the VCM Rotary is off or not built"
    elif index != 0:
        reason = "the VCM Rotary takes Part 1 only"
    else:
        reason = why
    out = {}
    for dst in range(377, 401):
        n = dst - 376
        if reason:
            out[dst] = reason
        elif dst == VCM_SPEED_CONTROL_DEST:
            out[dst] = ("vcm-speed", "VCM Rotary", fx["rotary"]["speed"])
        elif n in VCM_BOX_PARAMS and not (n == 16 and not fx["rotary"]["raw"][16]):
            out[dst] = ("vcm-param", "VCM Rotary", n, fx["rotary"]["raw"])
        elif n == 16:
            out[dst] = "VCM Rotary Parameter 16 (Background Noise Level): the background noise is switched off"
        elif n == 17:
            out[dst] = "VCM Rotary Parameter 17 (Background Noise Switch): a box on the switch is not measured"
        else:
            out[dst] = f"VCM Rotary Parameter {n}: not a parameter of this type"
    return out


def mode_model_body(effect_type, model_id, sha256=""):
    """State v2 body for mode-based effects plugins: MDL2 + u32 effect_type + u16 id_len + id + u16 sha_len + sha."""
    raw_id = model_id.encode("utf-8")
    raw_sha = sha256.encode("utf-8")
    return b"MDL2" + struct.pack("<IH", effect_type, len(raw_id)) + raw_id + struct.pack("<H", len(raw_sha)) + raw_sha


def state(plugin_id, mode, values, mode_models=False, model=None):
    """The plugin's state: legacy text state (< 0.5.0) or OSCS v2 with Type (id 2) + MDL2 model body (>= 0.5.0).
    `model`: a TYPE_MODELS entry; `mode` is then its parameter set, and no Mode is written, as it has none."""
    if mode_models or model:
        effect_type, model_id, _, _, sha256 = model[1:] if model else MODE_MODELS[(plugin_id, mode)]
        params = {TYPE_PARAM_ID: effect_type} if model else {MODE_PARAM_ID: mode, TYPE_PARAM_ID: effect_type}
        for i, v in enumerate(values):
            params[mode << 8 | i] = v
        return oscs_state(MODE_STATE_VERSION, params, mode_model_body(effect_type, model_id, sha256))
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


def analog_delay(first, last):
    """Parameters 1-4 and 10 (raw) -> an Analog Delay's time (geometric from `first` to `last` ms, to 0.1 ms: the Data
    List's Tables #41 and #42), feedback, input level, voicing, dry/wet."""
    def law(p):
        c = Clamp()
        return [round(first * (last / first) ** (min(127, max(0, p[0])) / 127), 1), c("Feedback", p[1], 0, 127),
                c("Input Level", p[2], 0, 127), min(4, max(0, p[3])), _signed(c, "Mix", p[9])], c.out
    return law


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


# The flangers and phasers without a Mode (from effects 0.6.0)
CLASSIC_FLANGER_MS = (  # the Data List's Table #18, indices 0-139
    0.09, 0.11, 0.13, 0.15, 0.18, 0.2, 0.22, 0.24, 0.27, 0.29, 0.31, 0.34, 0.36, 0.38, 0.4, 0.42, 0.43, 0.46, 0.48,
    0.51, 0.53, 0.56, 0.59, 0.62, 0.65, 0.68, 0.72, 0.76, 0.79, 0.83, 0.88, 0.92, 0.97, 1.02, 1.07, 1.12, 1.18, 1.24,
    1.3, 1.37, 1.44, 1.51, 1.59, 1.67, 1.76, 1.84, 1.94, 2.04, 2.14, 2.25, 2.36, 2.48, 2.61, 2.74, 2.88, 3.03, 3.18,
    3.34, 3.51, 3.69, 3.87, 4.07, 4.28, 4.49, 4.72, 4.96, 5.21, 5.47, 5.75, 6.04, 6.35, 6.67, 7.01, 7.37, 7.74, 8.13,
    8.54, 8.97, 9.41, 9.85, 10.29, 10.73, 11.17, 11.61, 12.05, 12.49, 12.93, 13.37, 13.81, 14.24, 14.68, 15.12, 15.56,
    16.0, 16.44, 16.88, 17.32, 17.76, 18.2, 18.64, 19.08, 19.52, 19.96, 20.4, 20.83, 21.27, 21.71, 22.15, 22.59, 23.03,
    23.47, 23.91, 24.35, 24.79, 25.23, 25.66, 26.1, 26.54, 26.98, 27.42, 27.86, 28.3, 28.74, 29.18, 29.62, 30.06, 30.5,
    30.94, 31.38, 31.82, 32.25, 32.69, 33.13, 33.57, 34.01, 34.45, 34.89, 35.33, 35.77, 36.21)
VCM_FLANGER_HZ = (  # Table #20, indices 0-235
    0.04, 0.042, 0.045, 0.047, 0.05, 0.053, 0.055, 0.058, 0.06, 0.063, 0.066, 0.068, 0.071, 0.074, 0.076, 0.079, 0.081,
    0.084, 0.087, 0.089, 0.092, 0.095, 0.097, 0.1, 0.102, 0.105, 0.108, 0.11, 0.113, 0.116, 0.118, 0.121, 0.124, 0.126,
    0.129, 0.131, 0.134, 0.137, 0.139, 0.145, 0.147, 0.15, 0.152, 0.158, 0.16, 0.163, 0.168, 0.171, 0.173, 0.179, 0.181,
    0.187, 0.189, 0.195, 0.197, 0.202, 0.208, 0.21, 0.216, 0.221, 0.226, 0.231, 0.237, 0.242, 0.247, 0.252, 0.258,
    0.263, 0.268, 0.273, 0.281, 0.287, 0.292, 0.3, 0.308, 0.313, 0.321, 0.326, 0.334, 0.342, 0.347, 0.357, 0.363, 0.373,
    0.379, 0.389, 0.4, 0.405, 0.415, 0.426, 0.431, 0.442, 0.452, 0.463, 0.473, 0.484, 0.494, 0.505, 0.515, 0.526, 0.536,
    0.547, 0.563, 0.573, 0.589, 0.599, 0.615, 0.626, 0.636, 0.652, 0.668, 0.683, 0.704, 0.715, 0.725, 0.747, 0.757,
    0.778, 0.789, 0.81, 0.831, 0.852, 0.862, 0.883, 0.904, 0.925, 0.946, 0.967, 0.988, 1.009, 1.03, 1.051, 1.072, 1.093,
    1.125, 1.146, 1.167, 1.199, 1.22, 1.251, 1.272, 1.304, 1.335, 1.367, 1.409, 1.43, 1.451, 1.493, 1.514, 1.556, 1.577,
    1.619, 1.661, 1.682, 1.724, 1.766, 1.808, 1.851, 1.893, 1.935, 1.977, 2.019, 2.061, 2.103, 2.145, 2.187, 2.25,
    2.292, 2.334, 2.397, 2.46, 2.502, 2.565, 2.608, 2.671, 2.733, 2.776, 2.86, 2.902, 2.986, 3.028, 3.112, 3.154, 3.238,
    3.323, 3.365, 3.449, 3.533, 3.617, 3.701, 3.785, 3.869, 3.953, 4.037, 4.122, 4.206, 4.29, 4.374, 4.5, 4.584, 4.668,
    4.752, 4.879, 5.005, 5.131, 5.215, 5.341, 5.467, 5.552, 5.72, 5.804, 5.972, 6.056, 6.224, 6.309, 6.477, 6.645,
    6.813, 6.897, 7.066, 7.234, 7.402, 7.57, 7.738, 7.907, 8.075, 8.243, 8.411, 8.58, 8.748, 9.0, 9.168, 9.337, 9.589,
    9.757, 10.0)
VCM_PHASER_HZ = (  # Table #21, indices 0-252
    0.1, 0.103, 0.105, 0.108, 0.11, 0.113, 0.116, 0.118, 0.121, 0.124, 0.126, 0.129, 0.131, 0.134, 0.137, 0.139, 0.142,
    0.145, 0.147, 0.15, 0.152, 0.155, 0.158, 0.16, 0.163, 0.166, 0.168, 0.171, 0.173, 0.179, 0.181, 0.184, 0.187, 0.192,
    0.195, 0.2, 0.202, 0.205, 0.21, 0.213, 0.218, 0.221, 0.226, 0.229, 0.234, 0.237, 0.242, 0.247, 0.25, 0.255, 0.26,
    0.265, 0.271, 0.276, 0.281, 0.287, 0.289, 0.294, 0.3, 0.308, 0.31, 0.318, 0.323, 0.329, 0.334, 0.342, 0.347, 0.357,
    0.363, 0.368, 0.373, 0.379, 0.389, 0.394, 0.4, 0.41, 0.415, 0.426, 0.431, 0.442, 0.447, 0.457, 0.463, 0.473, 0.478,
    0.489, 0.499, 0.51, 0.515, 0.526, 0.536, 0.547, 0.557, 0.568, 0.578, 0.589, 0.599, 0.61, 0.62, 0.631, 0.641, 0.652,
    0.668, 0.683, 0.694, 0.704, 0.715, 0.725, 0.747, 0.758, 0.768, 0.789, 0.799, 0.81, 0.831, 0.841, 0.862, 0.873,
    0.894, 0.904, 0.925, 0.936, 0.957, 0.967, 0.988, 1.0, 1.03, 1.051, 1.062, 1.083, 1.104, 1.125, 1.146, 1.167, 1.188,
    1.209, 1.23, 1.251, 1.272, 1.304, 1.325, 1.346, 1.367, 1.41, 1.43, 1.451, 1.472, 1.493, 1.535, 1.556, 1.577, 1.619,
    1.64, 1.682, 1.703, 1.724, 1.767, 1.808, 1.829, 1.872, 1.893, 1.935, 1.977, 2.0, 2.04, 2.082, 2.124, 2.145, 2.187,
    2.229, 2.271, 2.313, 2.355, 2.397, 2.439, 2.503, 2.544, 2.587, 2.629, 2.671, 2.734, 2.776, 2.86, 2.902, 2.944,
    2.986, 3.028, 3.07, 3.154, 3.196, 3.28, 3.323, 3.365, 3.449, 3.491, 3.575, 3.659, 3.701, 3.785, 3.827, 3.911, 3.995,
    4.08, 4.122, 4.206, 4.29, 4.374, 4.458, 4.5, 4.584, 4.668, 4.752, 4.837, 4.921, 5.047, 5.131, 5.215, 5.299, 5.383,
    5.551, 5.636, 5.72, 5.804, 5.888, 6.056, 6.14, 6.224, 6.393, 6.477, 6.561, 6.729, 6.813, 6.981, 7.066, 7.234, 7.318,
    7.486, 7.654, 7.774, 7.907, 8.075, 8.159, 8.327, 8.496, 8.664, 8.832, 9.0, 9.168, 9.337, 9.505, 9.673, 9.841, 10.0)


def _entry(table, i):
    return table[min(len(table) - 1, max(0, i))]


def vcm_flanger(p):
    """Parameters 1-7 (raw) -> speed, manual, depth, feedback, type, spread, mix."""
    c = Clamp()
    return [_entry(VCM_FLANGER_HZ, p[0]), c("Manual", p[1], 0, 127), c("Depth", p[2], 0, 127), c("Feedback", p[3], 0, 127),
            min(2, max(0, p[4])) + 1, c("Spread", p[5], 0, 127), c("Mix", p[6], 0, 127)], c.out


def classic_flanger(p):
    """Parameters 1-16 (raw) -> speed, depth, wave, modulation phase, delay offset, feedback, high damp, analog feel, the EQ, mix."""
    c = Clamp()
    return [chorus_hz(p[0]), c("LFO Depth", p[1], 0, 127), min(2, max(0, p[2])), c("Modulation Phase", 22.5 * (p[13] - 8), -180, 180),
            _entry(CLASSIC_FLANGER_MS, p[3]), c("Feedback", p[4] - 100, -100, 100), c("Feedback High Damp", p[14] / 10, 0.1, 1),
            c("Analog Feel", p[15], 0, 10), *insert_eq(c, *p[5:9], *p[10:13]), _signed(c, "Mix", p[9])], c.out


def tempo_flanger(p):
    """Parameters 1-4 and 6-14 (raw) -> speed (note index), depth, phase difference, delay offset, feedback, the EQ, mix."""
    c = Clamp()
    return [c("LFO Speed", p[0], 5, 29), c("LFO Depth", p[1], 0, 127), c("LFO Phase Difference", 3 * (p[13] - 64), -180, 180),
            _offset_ms(p[3]), _signed(c, "Feedback", p[2]), *insert_eq(c, *p[5:9], *p[10:13]), _signed(c, "Mix", p[9])], c.out


def vcm_phaser(stages, modes, spread):
    """Parameters 1-7, and 8 with a `spread` (raw) -> speed, manual, depth, feedback, stage (index), mode, color, spread."""
    def law(p):
        c = Clamp()
        return [_entry(VCM_PHASER_HZ, p[0]), c("Manual", p[1], 0, 127), c("Depth", p[2], 0, 127), c("Feedback", p[3], 0, 127),
                min(stages - 1, max(0, p[4])), min(modes - 1, max(0, p[5])) + 1, c("Color", p[6], 0, 127),
                *([c("Spread", p[7], 0, 127)] if spread else [])], c.out
    return law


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


VCM_ROTOR_SLOW_RPM = (  # Data List table #65, raw 0-127
    0.0, 22.7, 23.0, 23.3, 23.7, 24.0, 24.3, 24.6, 24.9, 25.2, 25.5, 25.9, 26.2, 26.5, 26.8, 27.1,
    27.4, 27.8, 28.1, 28.4, 28.7, 29.0, 29.3, 29.7, 30.0, 30.3, 30.6, 30.9, 31.2, 31.5, 31.9, 32.2,
    32.5, 32.8, 33.1, 33.4, 33.8, 34.1, 34.4, 34.7, 35.0, 35.3, 35.6, 36.0, 36.3, 36.6, 36.9, 37.2,
    37.5, 37.9, 38.2, 38.5, 38.8, 39.1, 39.4, 39.7, 40.1, 40.4, 41.0, 41.6, 42.3, 42.9, 43.5, 44.2,
    44.8, 45.4, 46.1, 46.7, 47.3, 47.9, 48.6, 49.2, 49.8, 50.5, 51.1, 51.7, 52.4, 53.0, 53.6, 54.3,
    54.9, 55.5, 56.1, 56.8, 57.4, 58.0, 58.7, 59.3, 59.9, 60.6, 61.2, 61.8, 62.5, 63.1, 63.7, 64.3,
    65.0, 65.6, 66.2, 66.9, 67.5, 68.1, 68.8, 69.4, 70.0, 70.7, 71.3, 71.9, 72.5, 73.2, 73.8, 74.4,
    75.1, 75.7, 76.3, 77.0, 77.6, 78.2, 78.9, 79.5, 80.1, 80.7, 82.0, 83.3, 84.5, 85.8, 87.1, 88.3,
)
VCM_HORN_SLOW_RPM = (  # table #66, raw 0-127
    0.0, 23.0, 23.3, 23.7, 24.0, 24.3, 24.6, 24.9, 25.2, 25.5, 25.9, 26.2, 26.5, 26.8, 27.1, 27.4,
    27.8, 28.1, 28.4, 28.7, 29.0, 29.3, 29.7, 30.0, 30.3, 30.6, 30.9, 31.2, 31.5, 31.9, 32.2, 32.5,
    32.8, 33.1, 33.4, 33.8, 34.1, 34.4, 34.7, 35.0, 35.3, 35.6, 36.0, 36.3, 36.6, 36.9, 37.2, 37.5,
    37.9, 38.2, 38.5, 38.8, 39.1, 39.4, 39.7, 40.1, 40.4, 41.0, 41.6, 42.3, 42.9, 43.5, 44.2, 44.8,
    45.4, 46.1, 46.7, 47.3, 47.9, 48.6, 49.2, 49.8, 50.5, 51.1, 51.7, 52.4, 53.0, 53.6, 54.3, 54.9,
    55.5, 56.1, 56.8, 57.4, 58.0, 58.7, 59.3, 59.9, 60.6, 61.2, 61.8, 62.5, 63.1, 63.7, 64.3, 65.0,
    65.6, 66.2, 66.9, 67.5, 68.1, 68.8, 69.4, 70.0, 70.7, 71.3, 71.9, 72.5, 73.2, 73.8, 74.4, 75.1,
    75.7, 76.3, 77.0, 77.6, 78.2, 78.9, 79.5, 80.1, 80.7, 82.0, 83.3, 84.5, 85.8, 87.1, 88.3, 89.6,
)
VCM_ROTOR_FAST_RPM = (  # table #67, raw 1-127
    189.3, 191.8, 194.3, 196.8, 199.4, 201.9, 204.4, 206.9, 209.4, 212.0, 214.5, 217.0, 219.5, 222.1, 224.6, 227.1,
    229.6, 232.2, 234.7, 237.2, 239.7, 242.2, 244.8, 247.3, 249.8, 252.3, 254.9, 257.4, 259.9, 262.4, 265.0, 267.5,
    270.0, 272.5, 275.1, 277.6, 280.1, 282.6, 285.1, 287.7, 290.2, 292.7, 295.2, 297.8, 300.3, 302.8, 305.3, 307.9,
    310.4, 312.9, 315.4, 318.0, 320.5, 323.0, 328.0, 333.1, 338.1, 343.2, 348.2, 353.3, 358.3, 363.4, 368.4, 373.5,
    378.5, 383.6, 388.6, 393.7, 398.7, 403.7, 408.8, 413.8, 418.9, 423.9, 429.0, 434.0, 439.1, 444.1, 449.2, 454.2,
    459.3, 464.3, 469.4, 474.4, 479.5, 484.5, 489.5, 494.6, 499.6, 504.7, 509.7, 514.8, 519.8, 524.9, 529.9, 535.0,
    540.0, 545.1, 550.1, 555.2, 560.2, 565.2, 570.3, 575.3, 580.4, 585.4, 590.5, 595.5, 600.6, 605.6, 610.7, 615.7,
    620.8, 625.8, 630.9, 635.9, 640.9, 646.0, 656.1, 666.2, 676.3, 686.4, 696.5, 706.6, 716.7, 726.7, 736.8,
)
VCM_HORN_FAST_RPM = (  # table #68, raw 1-127
    209.4, 212.0, 214.5, 217.0, 219.5, 222.1, 224.6, 227.1, 229.6, 232.2, 234.7, 237.2, 239.7, 242.2, 244.8, 247.3,
    249.8, 252.3, 254.9, 257.4, 259.9, 262.4, 265.0, 267.5, 270.0, 272.5, 275.1, 277.6, 280.1, 282.6, 285.1, 287.7,
    290.2, 292.7, 295.2, 297.8, 300.3, 302.8, 305.3, 307.9, 310.4, 312.9, 315.4, 318.0, 320.5, 323.0, 328.0, 333.1,
    338.1, 343.2, 348.2, 353.3, 358.3, 363.4, 368.4, 373.5, 378.5, 383.6, 388.6, 393.7, 398.7, 403.7, 408.8, 413.8,
    418.9, 423.9, 429.0, 434.0, 439.1, 444.1, 449.2, 454.2, 459.3, 464.3, 469.4, 474.4, 479.5, 484.5, 489.5, 494.6,
    499.6, 504.7, 509.7, 514.8, 519.8, 524.9, 529.9, 535.0, 540.0, 545.1, 550.1, 555.2, 560.2, 565.2, 570.3, 575.3,
    580.4, 585.4, 590.5, 595.5, 600.6, 605.6, 610.7, 615.7, 620.8, 625.8, 630.9, 635.9, 640.9, 646.0, 656.1, 666.2,
    676.3, 686.4, 696.5, 706.6, 716.7, 726.7, 736.8, 746.9, 757.0, 767.1, 777.2, 787.3, 797.4, 807.5, 817.6,
)
VCM_MULTIPLIER = (  # table #49, raw 14-127
    0.21, 0.22, 0.24, 0.25, 0.27, 0.29, 0.30, 0.32, 0.33, 0.35, 0.37, 0.38, 0.40, 0.41, 0.43, 0.44,
    0.46, 0.48, 0.49, 0.51, 0.52, 0.54, 0.56, 0.57, 0.59, 0.60, 0.62, 0.63, 0.65, 0.67, 0.68, 0.70,
    0.71, 0.73, 0.75, 0.76, 0.78, 0.79, 0.81, 0.83, 0.84, 0.86, 0.87, 0.89, 0.90, 0.92, 0.94, 0.95,
    0.97, 0.98, 1.00, 1.02, 1.03, 1.05, 1.06, 1.08, 1.10, 1.11, 1.13, 1.14, 1.16, 1.17, 1.19, 1.21,
    1.22, 1.24, 1.25, 1.27, 1.29, 1.30, 1.32, 1.33, 1.35, 1.37, 1.38, 1.40, 1.41, 1.43, 1.44, 1.46,
    1.48, 1.49, 1.51, 1.52, 1.54, 1.56, 1.57, 1.59, 1.60, 1.62, 1.63, 1.65, 1.67, 1.68, 1.70, 1.71,
    1.73, 1.75, 1.76, 1.78, 1.79, 1.81, 1.83, 1.84, 1.86, 1.87, 1.89, 1.90, 1.92, 1.94, 1.95, 1.97,
    1.98, 2.00,
)


def vcm_multiplier(v):
    """Table #49: the acceleration and deceleration multiplier at raw v (14-127)."""
    return VCM_MULTIPLIER[min(127, max(14, v)) - 14]


def oscs_state(version, values, body=b""):
    """The SDK's plugin state (oscairn-plugin): OSCS, format 1, the plugin's state version, the (ID, value) pairs, and body."""
    out = b"OSCS" + bytes([1]) + struct.pack("<II", version, len(values))
    for pid in sorted(values):
        out += struct.pack("<Id", pid, float(values[pid]))
    return out + struct.pack("<I", len(body)) + body


def rotary_model_body(model_id):
    """State v4 body for org.oscairn.rotary: MDL1 + u16 length + UTF-8 model id."""
    raw = model_id.encode("utf-8")
    return b"MDL1" + struct.pack("<H", len(raw)) + raw


def rotary_state(values, model_id):
    """State v4 for org.oscairn.rotary with MDL1 model id body."""
    return oscs_state(ROTARY_STATE_VERSION, values, rotary_model_body(model_id))


def vcm_noise_db(level, switch):
    """The rotary's Noise (dB) for Background Noise Level `level` with its switch: the reference's level table t(v) = max(1,
    round(128 x 2^((v - 64) / 8))) against t(127), or off."""
    t = lambda v: max(1, math.floor(128 * 2 ** ((min(127, max(0, v)) - 64) / 8) + 0.5))  # noqa: E731
    return 20 * math.log10(t(level) / t(127)) if switch else VCM_NOISE_OFF


def _hz(table, first=0):
    return lambda v: table[min(127, max(first, v)) - first] / 60


# Each VCM Rotary parameter a box can move (1-based) -> (the rotary's parameter ID, its range, raw value -> its value)
VCM_BOX_PARAMS = {
    1: (21, 0.0, 1.0, lambda v: min(127, max(0, v)) / 127),
    2: (18, 0.0, 1.0, lambda v: min(127, max(0, v)) / 127),
    4: (9, 0.1, 2.0, _hz(VCM_ROTOR_SLOW_RPM)),
    5: (5, 0.2, 4.0, _hz(VCM_HORN_SLOW_RPM)),
    6: (10, 0.5, 13.0, _hz(VCM_ROTOR_FAST_RPM, 1)),
    7: (6, 2.0, 14.0, _hz(VCM_HORN_FAST_RPM, 1)),
    8: (4, 0.0, 1.0, lambda v: 0.7071067811865476 * (min(127, max(0, v)) / 127) ** 2),
    9: (3, 0.0, 1.0, lambda v: (min(127, max(0, v)) / 127) ** 2),
    11: (11, 0.05, 40.0, lambda v: 1 / (0.12 * vcm_multiplier(v))),
    12: (7, 0.05, 40.0, lambda v: 1 / (0.56 * vcm_multiplier(v))),
    13: (12, 0.05, 40.0, lambda v: 1 / (0.228 * vcm_multiplier(v))),
    14: (8, 0.05, 40.0, lambda v: 1 / (0.919 * vcm_multiplier(v))),
    15: (17, 0.0, 180.0, lambda v: 3 * v),
    16: (26, VCM_NOISE_OFF, 0.0, lambda v: vcm_noise_db(v, 1)),
}
VCM_PARAM_NAMES = {1: "Drive", 2: "Tone", 4: "Rotor Speed Slow", 5: "Horn Speed Slow", 6: "Rotor Speed Fast",
                   7: "Horn Speed Fast", 8: "Rotor Level", 9: "Horn Level", 11: "Rotor Acceleration", 12: "Horn Acceleration",
                   13: "Rotor Deceleration", 14: "Horn Deceleration", 15: "Mic L-R Angle"}
# Each parameter's raw range (the number of its values is the box law's N)
VCM_PARAM_SPAN = {1: (0, 127), 2: (0, 127), 3: (0, 2), 4: (0, 127), 5: (0, 127), 6: (1, 127), 7: (1, 127), 8: (0, 127),
                  9: (0, 127), 11: (14, 127), 12: (14, 127), 13: (14, 127), 14: (14, 127), 15: (0, 60), 16: (0, 127)}


def box_offsets(span, ratio, bipolar, points):
    """boxes_offsets of one box."""
    return boxes_offsets(span, [(ratio, bipolar, points)])


def boxes_offsets(span, boxes):
    """What the boxes of one source (ratio, bipolar, points) add to an effect parameter's or a send's raw value at each of its source points (fractions of the source): N x ratio / 64
    of the source (less a half when bipolar), truncated toward zero, N the number of values in `span` (least, greatest). Measured on the
    VCM Rotary at ratios +127, +64, +63, +60, +32, -48 and -64, and bipolar +64 (oscairn/effects data/measurements/vcm-rotary-gaps), and on
    a Part's Reverb Send at +8, +16, +32, +64, -16 and bipolar +16; common boxes on Reverb, Variation and Master Effect parameters and the
    returns follow it too (data/measurements/common-boxes-2026-12-23)."""
    n = span[1] - span[0] + 1
    offsets = [sum(n * (128 if ratio == 127 else ratio) / 64 * ((q - 0.5) if bipolar else q) for (ratio, bipolar, _), q in zip(boxes, at))
               for at in zip(*(points for _, _, points in boxes))]
    return [math.trunc(y + math.copysign(1e-9, y)) for y in offsets]


def vcm_boxed(n, stored, ratio, bipolar, points):
    """The reference's raw value of VCM Rotary parameter n under a box at each of its source points (box_offsets)."""
    lo, hi = VCM_PARAM_SPAN[n]
    return [min(hi, max(lo, stored + d)) for d in box_offsets((lo, hi), ratio, bipolar, points)]


def vcm_speed_states(stored, ratio, bipolar, points):
    """The reference's Speed Control (0 Slow, 1 Stop, 2 Fast) at each of a box's source points (vcm_boxed's law)."""
    return vcm_boxed(3, stored, ratio, bipolar, points)


def oscs_patch(state, values):
    """An SDK state (oscs_state's) with the given parameters' values replaced, preserving any trailing body."""
    if not values:
        return state
    version, n = struct.unpack_from("<II", state, 5)
    pairs = {struct.unpack_from("<I", state, 13 + 12 * i)[0]: struct.unpack_from("<d", state, 17 + 12 * i)[0] for i in range(n)}
    body_len = struct.unpack_from("<I", state, 13 + 12 * n)[0]
    body = state[17 + 12 * n: 17 + 12 * n + body_len]
    pairs.update(values)
    return oscs_state(version, pairs, body)


def vcm_rotary(params, kind=0x06 * 128 + 0x42):
    """Parameter 1-17 (raw) of VCM Rotary type `kind` -> Oscairn Rotary's parameters {ID: value} with its Yamaha VCM model."""
    c, p = Clamp(), params
    speed = min(2, max(0, p[2]))
    values = {1: VCM_MODELS.get(kind, 2), 2: (1, 0, 2)[speed], 24: 1 if speed == 2 else 0, 25: 1 if speed == 1 else 0,
              13: 400.0, 14: 0.7, 15: 0.7, 16: 0.42, 19: 1.0, 20: 0.0, 22: 1.0, 23: 1.0, 26: vcm_noise_db(p[15], p[16])}
    for n, name in VCM_PARAM_NAMES.items():
        pid, lo, hi, law = VCM_BOX_PARAMS[n]
        values[pid] = law(p[n - 1]) if n in (1, 2, 8, 9) else c(name, law(p[n - 1]), lo, hi)
    return values, c.out


def _rotary_balance(bal):
    """Rotor/Horn Balance (1-127, 64 = R=H) -> (horn_level, drum_level), both 0.8 at center."""
    b = (min(127, max(1, bal)) - 64) / 63.0
    return 0.8 * (1.0 - max(0.0, -b)), 0.8 * (1.0 - max(0.0, b))


def rotary_speaker_1(params):
    """Parameter 1-16 (raw) of Rotary Speaker 1 (06 20) -> Oscairn Rotary's parameters {ID: value} with
    org.oscairn.rotary.yamaha-rotary-speaker-1."""
    c, p = Clamp(), params
    fast = 1 if p[15] else 0
    horn_level, drum_level = _rotary_balance(p[8])
    depth = min(1.0, max(0.0, 0.7 * (min(127, max(0, p[6])) + min(127, max(0, p[7]))) / 105.0))
    values = {
        1: ROTARY_MODEL_IDS[ROTARY_SPEAKER_1][0],
        2: 2 if fast else 1,
        3: horn_level,
        4: drum_level,
        5: c("Horn Speed Slow", speed_hz(p[1]), 0.2, 4.0),
        6: c("Horn Speed Fast", speed_hz(p[3]), 2.0, 14.0),
        7: c("Horn Acceleration", 0.0374 * p[5], 0.05, 40.0),
        8: c("Horn Deceleration", 0.0364 * p[5], 0.05, 40.0),
        9: c("Rotor Speed Slow", speed_hz(p[0]), 0.1, 2.0),
        10: c("Rotor Speed Fast", speed_hz(p[2]), 0.5, 13.0),
        11: c("Rotor Acceleration", 0.03768 * p[4], 0.05, 40.0),
        12: c("Rotor Deceleration", 0.03577 * p[4], 0.05, 40.0),
        13: 800.0,
        14: depth,
        15: depth,
        16: 0.42,
        17: c("Mic L-R Angle", 3 * p[14], 0.0, 180.0),
        18: 0.5,
        19: 1.0,
        20: 0.0,
        21: 0.0,
        22: 1.0,
        23: 1.0,
        24: fast,
        25: 0,
        26: VCM_NOISE_OFF,
    }
    return values, c.out


RS2_MIC_ANGLES = (0.0, 90.0, 120.0, 180.0)


def rotary_speaker_2(params):
    """Parameter 1-18 (raw) of Rotary Speaker 2 (06 30) -> Oscairn Rotary's parameters {ID: value} with
    org.oscairn.rotary.yamaha-rotary-speaker-2."""
    c, p = Clamp(), params
    fast = 1 if p[0] else 0
    horn_level, drum_level = _rotary_balance(p[3])
    out_db = 20 * math.log10(p[4] / 127.0) if p[4] > 0 else -60.0
    in_db = (p[6] - 64) * 0.5
    mod_depth = 0.7 + 0.3 * min(63, max(0, p[7])) / 63.0
    values = {
        1: ROTARY_MODEL_IDS[ROTARY_SPEAKER_2][0],
        2: 2 if fast else 1,
        3: horn_level,
        4: drum_level,
        5: c("Horn Speed Slow", _hz(VCM_HORN_SLOW_RPM)(p[13]), 0.2, 4.0),
        6: c("Horn Speed Fast", _hz(VCM_HORN_FAST_RPM, 1)(p[15]), 2.0, 14.0),
        7: c("Horn Acceleration", 0.55 / vcm_multiplier(p[10]), 0.05, 40.0),
        8: c("Horn Deceleration", 0.65 / vcm_multiplier(p[11]), 0.05, 40.0),
        9: c("Rotor Speed Slow", _hz(VCM_ROTOR_SLOW_RPM)(p[12]), 0.1, 2.0),
        10: c("Rotor Speed Fast", _hz(VCM_ROTOR_FAST_RPM, 1)(p[14]), 0.5, 13.0),
        11: c("Rotor Acceleration", 6.0 / vcm_multiplier(p[16]), 0.05, 40.0),
        12: c("Rotor Deceleration", 3.8 / vcm_multiplier(p[17]), 0.05, 40.0),
        13: 600.0,
        14: mod_depth,
        15: mod_depth,
        16: 0.42,
        17: RS2_MIC_ANGLES[min(3, max(0, p[5]))],
        18: min(100, max(0, p[2])) / 100.0,
        19: 1.0,
        20: c("Output Level", out_db + in_db, -60.0, 12.0),
        21: min(100, max(0, p[1])) / 100.0,
        22: 1.0,
        23: 1.0,
        24: fast,
        25: 0,
        26: VCM_NOISE_OFF,
    }
    return values, c.out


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


# CLASSIC COMPRESSOR (Compressor A) and MULTI-BAND COMP: the Data List's tables 8 (attack), 9 (release) and 10 (ratio);
# Compressor A's attack ends at index 19, its release at 15
COMP_A_ATTACK_MS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 18, 20, 23, 26, 30, 35, 40, 50, 60, 70, 80, 100, 120, 140, 160, 180, 200)
COMP_A_RELEASE_MS = (10, 15, 25, 35, 45, 55, 65, 75, 85, 100, 115, 140, 170, 230, 340, 680, 850, 1000, 1200, 1500, 1700, 2000, 2400, 3000)
COMP_A_RATIOS = (1.0, 1.5, 2.0, 3.0, 5.0, 7.0, 10.0, 20.0)


def compressor_a(params):
    """Parameter 1-5 (raw) -> Compressor A's attack, release, threshold, ratio and output level (plan section 15). Parameter 11
    (side-chain input level) changes nothing without a side-chain source, which the plugin has no input for."""
    c, p = Clamp(), params
    return [COMP_A_ATTACK_MS[min(19, max(0, p[0]))], COMP_A_RELEASE_MS[min(15, max(0, p[1]))],
            c("Threshold", p[2] - 127, -48, -6), COMP_A_RATIOS[min(7, max(0, p[3]))],
            c("Output Level", 40 * math.log10(p[4] / 127) if p[4] else -90, -90, 0)], c.out


def multiband_gain_db(i):
    """Table #14: 0 is off (the plugin's -90 dB), then -60 to -24 dB in 3 dB steps and on to +18 dB in 1 dB steps."""
    i = min(55, max(0, i))
    return -90 if i == 0 else 3 * i - 63 if i <= 13 else i - 37


# Table #28, 40 steps a decade: its values from 10 to 95 Hz (it starts at 16 Hz)
DIVIDE_HZ_DECADE = (10, 10.6, 11.2, 11.8, 12.5, 13.2, 14, 15, 16, 17, 18, 19, 20, 21.2, 22.4, 23.6, 25, 26.5, 28, 30, 31.5, 33.5, 35.5, 37.5,
                    40, 42.5, 45, 47.5, 50, 53, 56, 60, 63, 67, 71, 75, 80, 85, 90, 95)


def divide_hz(i):
    decade, step = divmod(min(124, max(0, i)) + 8, 40)
    return round(DIVIDE_HZ_DECADE[step] * 10 ** decade, 1)


def multiband(p):
    """Parameter 1-15 (raw) -> each band's attack, threshold, ratio and gain, the two divide frequencies, the common release.
    Parameter 16 (side-chain input level) changes nothing without a side-chain source, which the plugin has no input for."""
    c, v = Clamp(), []
    for b, name in enumerate(("Low", "Mid", "High")):
        attack, threshold, ratio, gain = p[4 * b: 4 * b + 4]
        v += [COMP_A_ATTACK_MS[min(29, max(0, attack))], c(f"{name} Threshold", threshold - 127, -54, -6),
              COMP_A_RATIOS[min(7, max(0, ratio))], multiband_gain_db(gain)]
    return v + [divide_hz(p[12]), divide_hz(p[13]), COMP_A_RELEASE_MS[min(23, max(0, p[14]))]], c.out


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


def spx_hall(p):
    """As tank_reverb, then parameter 15 (raw) -> feedback (from effects 0.6.0)."""
    values, out = tank_reverb(p)
    c = Clamp()
    return values + [_signed(c, "Feedback", p[14])], out + c.out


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


# The reverbs without a Mode (from effects 0.6.0)
def table_ms(j):
    """Table #5 as printed, to 0.1 ms: these models were fitted to its values."""
    return round(initial_delay_ms(j), 1)


def rev_x_room(p):
    """Parameters 1-9 (raw) -> as rev_x_hall, with the reverb time of Table #24."""
    c, i = Clamp(), min(69, max(0, p[0]))
    return [round(0.3 + 0.1 * i, 1) if i <= 67 else (8, 10)[i - 68], c("Diffusion", p[1], 0, 10),
            c("Initial Delay", table_ms(p[2]), 0.1, 200), c("HPF Cutoff", master_hz(p[3]), 20, 8000),
            c("LPF Cutoff", master_hz(p[4]), 1000, 20000), c("Room Size", p[5], 0, 31),
            c("High Ratio", p[6] / 10, 0.1, 1), c("Low Ratio", p[7] / 10, 0.1, 1.4), c("Decay", p[8], 0, 63)], c.out


def comb_room(p):
    """Parameters 1-5, 10 and 11-15 (raw) of R3 Room, SPX Room and R3 Plate -> reverb time, diffusion, initial delay, HPF,
    LPF, reverb delay, density, ER/Rev balance, high damp, feedback, mix."""
    c = Clamp()
    return [TANK_SECONDS[min(69, max(0, p[0]))], c("Diffusion", p[1], 0, 10),
            c("Initial Delay", table_ms(p[2]), 0.1, 200), c("HPF Cutoff", master_hz(p[3]), 20, 8000),
            c("LPF Cutoff", master_hz(p[4]), 1000, 20000), c("Reverb Delay", table_ms(p[10]), 0.1, 200),
            c("Density", p[11], 0, 4), c("ER/Rev Balance", p[12] - 64, -63, 63), c("High Damp", p[13] / 10, 0.1, 1),
            c("Feedback", p[14] - 64, -63, 63), c("Mix", p[9] - 64, -63, 63)], c.out


SPACE_METRES = (  # Table #11, indices 0-104
    0.5, 0.8, 1.0, 1.3, 1.5, 1.8, 2.0, 2.3, 2.6, 2.8, 3.1, 3.3, 3.6, 3.9, 4.1, 4.4, 4.6, 4.9, 5.2, 5.4, 5.7, 5.9, 6.2, 6.5, 6.7, 7.0,
    7.2, 7.5, 7.8, 8.0, 8.3, 8.6, 8.8, 9.1, 9.4, 9.6, 9.9, 10.2, 10.4, 10.7, 11.0, 11.2, 11.5, 11.8, 12.1, 12.3, 12.6, 12.9, 13.1, 13.4,
    13.7, 14.0, 14.2, 14.5, 14.8, 15.1, 15.4, 15.6, 15.9, 16.2, 16.5, 16.8, 17.1, 17.3, 17.6, 17.9, 18.2, 18.5, 18.8, 19.1, 19.4, 19.7,
    20.0, 20.2, 20.5, 20.8, 21.1, 21.4, 21.7, 22.0, 22.4, 22.7, 23.0, 23.3, 23.6, 23.9, 24.2, 24.5, 24.9, 25.2, 25.5, 25.8, 26.1, 26.5,
    26.8, 27.1, 27.5, 27.8, 28.1, 28.5, 28.8, 29.2, 29.5, 29.9, 30.2)


def space_simulator(p):
    """As comb_room, then parameters 6-9 and 16 (raw) -> width, height, depth, wall vary, space type."""
    values, out = comb_room(p)
    c = Clamp()
    return values + [SPACE_METRES[min(104, max(0, v))] for v in p[5:8]] + [c("Wall Vary", p[8], 0, 30), min(1, max(0, p[15]))], out + c.out


def burst_reverb(p):
    """Parameters 1-7 and 10-13 (raw) of Gated and Reverse Reverb -> pattern, room size, diffusion, initial delay, feedback,
    HPF, LPF, liveness, density, high damp, mix."""
    c = Clamp()
    return [min(1, max(0, p[0])), c("Room Size", round(0.1 + 19.9 * p[1] / 127, 1), 0.1, 20), c("Diffusion", p[2], 0, 10),
            c("Initial Delay", table_ms(p[3]), 0.1, 200), c("Feedback", p[4] - 64, -63, 63),
            c("HPF Cutoff", master_hz(p[5]), 20, 8000), c("LPF Cutoff", master_hz(p[6]), 1000, 20000),
            c("Liveness", p[10], 0, 10), c("Density", p[11], 0, 3), c("High Damp", p[12] / 10, 0.1, 1),
            c("Mix", p[9] - 64, -63, 63)], c.out


def damper_resonance(p):
    """Parameters 16 and 10 (raw) -> damper, mix."""
    c = Clamp()
    return [c("Damper Control", p[15], 0, 127), _signed(c, "Mix", p[9])], c.out


def shimmer_gain_db(i):
    """Table #70: 0 is off (the plugin's -60.5 dB), then from -60 dB in steps of 0.5 to -55, 0.2 to -50 and 0.1 to 0 dB."""
    i = min(536, max(0, i))
    return -60.5 if i == 0 else round(-60 + 0.5 * (i - 1) if i <= 11 else -55 + 0.2 * (i - 11) if i <= 36 else 0.1 * (i - 536), 1)


def shimmer_seconds(i):
    """Table #71: 0.1 s steps to 20 s, 1 s steps to 100 s, then endless (the plugin's 101 s)."""
    i = min(280, max(0, i))
    return round(0.1 * (i + 1), 1) if i <= 199 else i - 179


def shimmer_pre_delay_ms(i):
    """Table #72: steps of 0.1 ms to 31.6, 0.2 to 100, 1 to 316 and 2 to 500 ms."""
    i = min(965, max(0, i))
    return round(0.1 * (i + 1) if i <= 315 else 31.6 + 0.2 * (i - 315), 1) if i <= 657 else i - 557 if i <= 873 else 2 * i - 1430


def shimmer_hz(i):
    """Table #39, 80 steps a decade: every other value is Table #28's, those between are 10^(1 / 80) steps to 3 digits."""
    return float(f"{100 * 10 ** ((i - 64) / 80):.3g}") if i % 2 else divide_hz(i // 2)


def shimmer_am_hz(i):
    """Table #73: a phase step per sample that doubles its size every 64 values from 128 on, as the 44.1 kHz oscillator takes it."""
    i = min(1023, max(4, i))
    return (i if i < 128 else (64 + i % 64) << (i // 64 - 1)) * 44100 / 2 ** 24


def shimmer(p):
    """Parameters 1-24 (raw) -> the plugin's in the same order."""
    c = Clamp()
    share = lambda n, name, hi=1: c(name, p[n - 1] / 1000, 0, hi)  # noqa: E731
    return [shimmer_gain_db(p[0]), share(2, "Shimmer Feedback", 0.99), c("Pitch 1", p[2] - 24, -24, 24), c("Fine 1", p[3] - 100, -100, 100),
            c("Pitch 2", p[4] - 24, -24, 24), c("Fine 2", p[5] - 100, -100, 100), share(7, "Pitch Balance"), share(8, "Pitch Panning"),
            share(9, "Cross-Feedback"), c("Mix", p[9] - 64, -63, 63), c("Shimmer LPF", shimmer_hz(p[10]), 500, 20000),
            c("Shimmer HPF", shimmer_hz(p[11]), 20, 2000), c("Delay Offset", p[12] / 2, 0, 500), shimmer_seconds(p[13]),
            shimmer_pre_delay_ms(p[14]), share(16, "Diffusion"), c("Size", p[16], 0, 10), share(18, "Color"), share(19, "Mod Depth"),
            share(20, "Mod Speed"), share(21, "AM Depth"), shimmer_am_hz(p[21]), min(6, max(0, p[22])), min(1, max(0, p[23]))], c.out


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


def jazz_combo(p):
    """07 41: panning, volume, distortion, bass, middle, treble, high treble, speaker, speaker air, mic position, chorus,
    vibrato speed, depth, output level."""
    c = Clamp()
    knob = lambda name, v: c(name, v / 10, 0, 10)  # noqa: E731
    names = ("Panning", "Volume", "Distortion", "Bass", "Middle", "Treble", "High Treble")
    return [knob(name, v) for name, v in zip(names, p)] + [
        min(10, max(0, p[10])), min(2, max(0, p[11])), min(1, max(0, p[12])), min(2, max(0, p[13])),
        knob("Vib Speed", p[14]), knob("Depth", p[15]), c("Output Level", p[8], 0, 127)], c.out


# The amplifiers of oscairn/effects#78 (from effects 0.6.0)
def amp(*slots):
    """An amplifier's law, from its plugin parameters in order as (name, raw parameter number, greatest raw value): one that
    goes to 100 is a knob of tenths, the rest are as stored."""
    def law(p):
        c = Clamp()
        return [c(name, p[n - 1] / 10, 0, 10) if top == 100 else c(name, p[n - 1], 0, top) for name, n, top in slots], c.out
    return law


_CABINET = (("Speaker", 11, 10), ("Speaker Air", 12, 2), ("Mic Position", 13, 1), ("Output Level", 9, 127))
us_combo = amp(("Gain Boost", 1, 1), ("Volume", 2, 100), ("Low Cut", 3, 100), ("Mid Cut", 4, 100), ("Mid Width", 5, 100),
               ("Mid Sweep", 6, 100), ("High Cut", 7, 100), ("Balance", 8, 100), ("Presence", 14, 100), *_CABINET)
british_combo = amp(("Mode", 1, 1), ("Normal", 2, 100), ("Brilliant", 3, 100), ("Bass", 4, 100), ("Treble", 6, 100), ("Cut", 7, 100), *_CABINET)
british_lead = amp(("Character", 1, 2), ("Preamp", 2, 100), ("Tone Shift", 3, 2), ("Bass", 4, 100), ("Middle", 5, 100), ("Treble", 6, 100),
                   ("Presence", 7, 100), ("Master", 8, 100), *_CABINET)


def small_stereo(p):
    """07 45: compressor, sustain, its level, distortion (1-7), drive, pre-EQ, tone, presence, speaker, output level."""
    values, out = amp(("Compressor", 1, 1), ("Sustain", 2, 100), ("Comp Level", 3, 100), ("Distortion", 4, 7), ("Drive", 5, 100),
                      ("Pre-EQ", 6, 8), ("Tone", 7, 100), ("Presence", 8, 100), ("Speaker", 11, 12), ("Output Level", 9, 127))(p)
    if not values[3]:  # its types are numbered from 1
        values[3] = 1
        out.append(("Distortion", 0))
    return values, out


def amp_simulator_1(p):
    """07 00: overdrive (%), device, speaker, presence, output level (%), mix."""
    c = Clamp()
    return [c("Overdrive", p[0], 0, 100), c("Device", p[1], 0, 4), c("Speaker", p[2], 0, 5), c("Presence", p[3] - 10, -10, 10),
            c("Output Level", p[4], 0, 100), _signed(c, "Mix", p[9])], c.out


# Control Filter, Tech Modulation and Comp Distortion Delay (oscairn/effects#80, from effects 0.6.0)
def control_filter(p):
    """0C 28: filter type, cutoff, resonance, output level, mix."""
    c = Clamp()
    return [c("Filter Type", p[0], 0, 4), c("Cutoff", p[1], 0, 127), c("Resonance", p[2], 0, 127), c("Output Level", p[3] - 64, -12, 12),
            _signed(c, "Mix", p[9])], c.out


def tech_modulation(p):
    """0C 60: mod speed, depth, gain, balance, low cut, mod high cut, mod resonance, delay time and its offset, feedback and
    its offset, high damp and its offset, mix."""
    c = Clamp()
    return [c("Mod Speed", p[0], 0, 127), c("Mod Depth", p[1], 0, 127), c("Mod Gain", p[2] - 64, -12, 12), _signed(c, "Mod Balance", p[3]),
            c("Low Cut", master_hz(p[4]), 20, 8000), c("Mod High Cut", master_hz(p[5]), 1000, 20000), c("Mod Resonance", p[6] / 10, 1, 12),
            c("Delay Time", p[7] / 10, 0.1, 740), c("Delay Offset R", p[8], 0, 884), _signed(c, "Feedback", p[10]),
            _signed(c, "Feedback Offset R", p[11]), _damping(c, p[12]), c("High Damp Offset R", (p[13] - 10) / 10, -0.9, 0.9),
            _signed(c, "Mix", p[9])], c.out


def comp_distortion_delay(p):
    """07 30: overdrive (%), device, speaker, presence, output level (%), compress, delays L and R, feedback time, feedback,
    high damp, delay mix, mix."""
    c = Clamp()
    return [c("Overdrive", p[0], 0, 100), c("Device", p[1], 0, 4), c("Speaker", p[2], 0, 5), c("Presence", p[3] - 10, -10, 10),
            c("Output Level", p[4], 0, 100), c("Compress", p[12] - 127, -48, -6), _ms(c, "Delay L", p[5]), _ms(c, "Delay R", p[6]),
            _ms(c, "Feedback Time", p[7]), _signed(c, "Feedback", p[8]), _damping(c, p[11]), c("Delay Mix", p[10], 0, 127),
            _signed(c, "Mix", p[9])], c.out


# Tempo Phaser, Dynamic Phaser and Flanger, GS1 Ensemble & Tremolo and Control Delay (oscairn/effects#85, from effects 0.6.1)
DYNA_RELEASE_MS = (  # the Data List's Table #16, indices 0-127
    2.6, 3.0, 3.4, 3.9, 4.3, 4.7, 5.2, 5.6, 6.0, 6.5, 6.9, 7.3, 7.8, 8.2, 8.6, 13, 17, 22, 26, 30, 35, 39, 43, 48, 52, 56, 61, 65,
    69, 74, 78, 83, 87, 91, 96, 100, 104, 109, 113, 117, 122, 126, 130, 135, 139, 143, 148, 152, 156, 161, 165, 169, 174, 178, 182,
    187, 195, 217, 239, 261, 282, 304, 326, 347, 369, 391, 413, 434, 456, 478, 499, 521, 543, 565, 586, 608, 630, 651, 673, 695,
    717, 738, 760, 782, 803, 825, 847, 869, 890, 912, 934, 955, 977, 999, 1021, 1042, 1064, 1086, 1107, 1129, 1151, 1173, 1194,
    1216, 1238, 1259, 1281, 1303, 1346, 1390, 1433, 1477, 1520, 1563, 1607, 1650, 1694, 1737, 1781, 1824, 1867, 1911, 1954, 1998,
    2041, 2085, 2128, 2171)


def dyna_attack_ms(v):
    """Table #15, which prints these cut short (10.9 as 10)."""
    v = min(127, max(0, v))
    return min(227, (10 * v if v < 5 else 20 * (v - 2)) / 11) if v else 0.3


def tempo_phaser(p):
    """05 20: speed (note index), depth, phase shift offset, feedback, stage, diffusion, the shelves, mix."""
    c = Clamp()
    return [c("LFO Speed", p[0], 5, 29), c("LFO Depth", p[1], 0, 127), c("Phase Shift Offset", p[2], 0, 127), _signed(c, "Feedback", p[3]),
            c("Stage", p[10], 4, 22), min(1, max(0, p[11])), *delay_eq(c, [0] * 12 + p[5:9]), _signed(c, "Mix", p[9])], c.out


def dynamic_sweep(flanger):
    """05 30 and 04 30: sensitivity, level offset, feedback, attack, release, release curve, direction, threshold, stage, delay
    offset, the shelves, mix. The two have one parameter set; the one the type does not have is at the plugin's default."""
    def law(p):
        c = Clamp()
        return [c("Sensitivity", p[0], 0, 127), c("Dyna Level Offset", p[8 if flanger else 1], 0, 127), _signed(c, "Feedback", p[2]),
                dyna_attack_ms(p[3]), _entry(DYNA_RELEASE_MS, p[4]), c("Release Curve", p[5], 0, 127), min(1, max(0, p[6])),
                c("Threshold", p[7], 0, 127), 6 if flanger else c("Stage", p[10], 4, 6), _offset_ms(p[1]) if flanger else 0.2,
                *delay_eq(c, p), _signed(c, "Mix", p[9])], c.out
    return law


def gs1_ensemble(p):
    """03 50: ensemble depth, speed, pan, drive, mix; tremolo switch, phase, depth, speed."""
    c = Clamp()
    return [c("Ensemble Depth", p[0], 0, 200), c("Ensemble Speed", p[1] / 10, 0.1, 20), c("Ensemble Pan", p[2], 0, 100),
            c("Drive", p[3], 0, 100), c("Ensemble Mix", p[4], 0, 100), min(1, max(0, p[5])), min(1, max(0, p[6])),
            c("Tremolo Depth", p[7], 0, 100), c("Tremolo Speed", p[8] / 10, 0.1, 20)], c.out


def control_delay(p):
    """02 30: time, transition rate, feedback, high damp, mix, the shelves."""
    c = Clamp()
    return [c("Delay Time", p[0] / 10, 0.1, 1486), c("Transition Rate", p[1], 1, 48), _signed(c, "Feedback", p[2]), _damping(c, p[3]),
            _signed(c, "Mix", p[9]), *delay_eq(c, [0] * 12 + p[5:9])], c.out


# Early Reflection, Uni Comp Down and Up, Parallel Comp, M/S EQ Compressor and Noise Gate+Comp+EQ (oscairn/effects#88, from
# effects 0.7.0)
def early_reflection(p):
    """0D 50: as burst_reverb, with six patterns and the Initial Delay an insertion stops at (measured)."""
    # shortcut: the Variation is held to it too, though its range is printed to 200 ms; split them once it is measured there
    values, out = burst_reverb([*p[:3], min(63, p[3]), *p[4:]])
    return [min(5, max(0, p[0])), *values[1:]], out


UNI_COMP_RATIOS = (  # Table #52; its last, infinite, is the plugin's 500
    *(1 + i / 20 for i in range(63)), *(4.2 + i / 10 for i in range(9)), *(5.2 + i / 5 for i in range(10)), *(7.5 + i / 2 for i in range(8)),
    *range(12, 23), *range(24, 41, 2), *range(45, 101, 5), 120, 150, 200, 300, 500, 500)


def _index(v, last=127):
    return min(last, max(0, v))


def uni_comp(up):
    """08 30 and 08 38: threshold, knee, attack, release, ratio, the side-chain EQ's switch, Q, frequency and gain, mix, output level,
    makeup gain, high-pass, clipper, its source, and Up's gain limit. Parameter 17 (side-chain input level) changes nothing without
    a side-chain source, which the plugin has no input for."""
    def law(p):
        c = Clamp()
        return [c("Threshold", p[0] / 2 - 60, -60, 0), c("Knee", p[1], 0, 8), 0.01 * 8000 ** (_index(p[2]) / 127),
                6.25 * (999 / 6.25) ** (_index(p[3]) / 127), UNI_COMP_RATIOS[_index(p[4])], min(1, max(0, p[5])),
                0.1 * 100 ** (_index(p[6], 126) / 126), float(f"{10 ** ((_index(p[7]) + 43) / 40):.4g}"),
                c("Side Chain EQ Gain", p[8] / 2 - 30, -30, 30), _signed(c, "Mix", max(1, p[9])),
                c("Output Level", p[10] / 2 - 20, -20, 40), c("Makeup Gain", p[11] / 2 - 20, -20, 20 if up else 40),
                round(10 ** (0.015 * _index(p[12])), 2) if p[12] > 0 else 0, c("Clipper", p[13], 0, 100), min(1, max(0, p[14])),
                *([c("Gain Limit", p[15] / 10, 0, 12)] if up else [])], c.out
    return law


def parallel_comp(p):
    """08 40: character, compression, texture, output level, input level."""
    c = Clamp()
    return [min(4, max(0, p[0])), c("Compression", p[1], 0, 100), c("Texture", p[2], 0, 100),
            c("Output Level", (p[3] - 60) * 3 / 10, -18, 18), c("Input Level", (p[4] - 60) * 3 / 10, -18, 18)], c.out


# Table #39, 80 steps a decade from 16 Hz
MS_EQ_HZ_DECADE = (
    16.0, 16.3, 17.0, 17.3, 18.0, 18.3, 19.0, 19.4, 20.0, 20.5, 21.2, 21.8, 22.4, 23.0, 23.6, 24.4, 25.0, 25.9, 26.5, 27.4, 28.0, 29.0, 30.0,
    30.7, 31.5, 32.5, 33.5, 34.5, 35.5, 36.5, 37.5, 38.7, 40.0, 41.0, 42.5, 43.4, 45.0, 46.0, 47.5, 48.7, 50.0, 51.6, 53.0, 54.6, 56.0, 57.9,
    60.0, 61.3, 63.0, 64.9, 67.0, 68.8, 71.0, 72.9, 75.0, 77.2, 80.0, 81.8, 85.0, 86.6, 90.0, 91.7, 95.0, 97.2, 100, 103, 106, 109, 112, 115,
    118, 122, 125, 130, 132, 137, 140, 145, 150, 154)


def ms_eq_hz(i, first, last):
    decade, step = divmod(min(last, max(first, i)), 80)
    return round(MS_EQ_HZ_DECADE[step] * 10 ** decade, 1)


def ms_gain_db(i):
    """Table #45: 0 is off (the plugin's -62.5 dB), then in steps of 3, 2, 1 and, from -24 dB, 0.5 dB."""
    i = _index(i)
    return -62.5 if i == 0 else 3 * i - 65 if i < 4 else 2 * i - 62 if i < 8 else i - 55 if i < 32 else (i - 79) / 2


def ms_eq_compressor(p):
    """08 50: balance, mid and side gain, expander, compressor type, the mid's and the side's threshold, curve and makeup gain, EQ
    position, then frequency, gain and Q of the mid's low and high and the side's low and high band."""
    c = Clamp()
    values = [c("M/S Balance", p[0] - 100, -100, 100), ms_gain_db(p[1]), ms_gain_db(p[2]), c("Stereo Expander", p[3], 0, 10),
              min(12, max(0, p[4]))]
    for name, i in (("Mid", 5), ("Side", 8)):
        values += [c(f"{name} Threshold", p[i] / 2 - 60, -60, 0), c(f"{name} Curve", p[i + 1], 0, 100),
                   c(f"{name} Makeup Gain", p[i + 2] / 2 - 20, -20, 20)]
    values.append(min(7, max(0, p[11])))
    for name, i, first, last in (("Mid Low", 12, 0, 224), ("Mid High", 15, 112, 240), ("Side Low", 18, 0, 224), ("Side High", 21, 112, 240)):
        values += [ms_eq_hz(p[i], first, last), c(f"{name} Gain", (p[i + 1] - 200) / 10, -18, 18),
                   0.1 * 160 ** ((_index(p[i + 2], 140) - 1) / 139) if p[i + 2] > 0 else 0]
    return values, c.out


def noise_gate_comp_eq(p):
    """0D 70: the gate's attack, release and threshold (parameters 11-13), the compressor's (1-5) as compressor_a, the EQ's low, mid
    (14-16) and high band."""
    c = Clamp()
    comp, out = compressor_a(p)
    low_f, low_g, high_f, high_g, *mid = insert_eq(c, *p[5:9], *p[13:16])
    return [COMP_A_ATTACK_MS[_index(p[10], 19)], COMP_A_RELEASE_MS[_index(p[11], 15)], c("Gate Threshold", p[12] - 127, -73, -30), *comp,
            low_f, low_g, *mid, high_f, high_g], out + c.out


def _side_eq(p):
    return p[5] and abs(p[8] - 60) >= 30


# The wahs, Mini Filter, Dynamic Filter, Talking Modulator, Isolator, Stereophonic Optimizer and Presence (oscairn/effects#87,
# from effects 0.7.0)
VCM_WAH_HZ = (  # the Data List's Table #22, indices 0-254
    0.1, 0.103, 0.105, 0.108, 0.11, 0.113, 0.116, 0.118, 0.121, 0.124, 0.126, 0.129, 0.131, 0.134, 0.137, 0.139, 0.142,
    0.145, 0.147, 0.152, 0.155, 0.157, 0.163, 0.166, 0.168, 0.173, 0.176, 0.179, 0.184, 0.187, 0.189, 0.195, 0.2, 0.202,
    0.208, 0.21, 0.216, 0.221, 0.226, 0.231, 0.234, 0.239, 0.244, 0.25, 0.255, 0.26, 0.265, 0.271, 0.276, 0.284, 0.289,
    0.294, 0.302, 0.308, 0.315, 0.321, 0.326, 0.334, 0.342, 0.347, 0.357, 0.363, 0.368, 0.379, 0.384, 0.394, 0.405,
    0.41, 0.421, 0.426, 0.436, 0.447, 0.457, 0.463, 0.473, 0.484, 0.494, 0.505, 0.515, 0.526, 0.536, 0.547, 0.563,
    0.573, 0.584, 0.599, 0.61, 0.62, 0.636, 0.652, 0.662, 0.673, 0.694, 0.704, 0.725, 0.736, 0.747, 0.768, 0.778, 0.799,
    0.82, 0.831, 0.852, 0.873, 0.883, 0.904, 0.935, 0.946, 0.967, 0.988, 0.999, 1.02, 1.051, 1.072, 1.093, 1.115, 1.136,
    1.157, 1.188, 1.209, 1.241, 1.262, 1.293, 1.314, 1.346, 1.367, 1.409, 1.43, 1.451, 1.493, 1.514, 1.556, 1.598,
    1.619, 1.661, 1.703, 1.724, 1.766, 1.808, 1.851, 1.872, 1.914, 1.956, 1.999, 2.04, 2.082, 2.124, 2.166, 2.229, 2.25,
    2.313, 2.355, 2.397, 2.46, 2.502, 2.566, 2.608, 2.671, 2.734, 2.776, 2.818, 2.902, 2.944, 3.028, 3.07, 3.154, 3.196,
    3.28, 3.336, 3.407, 3.491, 3.575, 3.659, 3.701, 3.785, 3.869, 3.953, 4.037, 4.122, 4.206, 4.29, 4.374, 4.5, 4.584,
    4.668, 4.795, 4.879, 4.963, 5.09, 5.173, 5.299, 5.383, 5.552, 5.636, 5.72, 5.888, 5.972, 6.14, 6.224, 6.393, 6.477,
    6.665, 6.813, 6.897, 7.066, 7.234, 7.402, 7.57, 7.654, 7.823, 7.991, 8.159, 8.327, 8.496, 8.748, 8.916, 9.084,
    9.253, 9.505, 9.673, 9.841, 10.09, 10.26, 10.51, 10.77, 10.93, 11.1, 11.44, 11.61, 11.94, 12.11, 12.45, 12.62,
    12.95, 13.29, 13.46, 13.79, 13.96, 14.3, 14.64, 14.97, 15.31, 15.65, 15.98, 16.32, 16.65, 16.99, 17.33, 17.66, 18.0,
    18.34, 18.84, 19.18, 19.51, 20.0)


def vcm_wah(kind):
    """0A 00, 0A 10 and 0A 20: speed, sensitivity or pedal, lower and upper range, resonance offset, wave or direction, voicing,
    overdrive, output level, and the touch wah's attack offset."""
    def law(p):
        c = Clamp()
        return [_entry(VCM_WAH_HZ, p[0]) if kind == VCM_AUTO_WAH else c("Sensitivity" if kind == VCM_TOUCH_WAH else "Pedal", p[0], 0, 127),
                c("Lower Range", p[1], 0, 127), c("Upper Range", p[2], 0, 127), c("Resonance Offset", (p[3] - 64) / 2, -12, 12),
                min(1, max(0, p[4])), min(3, max(0, p[5])), c("Overdrive", p[6] / 2, 0, 40), c("Output Level", (p[7] - 64) / 2, -20, 10),
                *([c("Attack Offset", p[10] - 64, -5, 5)] if kind == VCM_TOUCH_WAH else [])], c.out
    return law


def mini_filter(p):
    """0D 29: cutoff, resonance, filter type, texture, input level, output level, mix."""
    c = Clamp()
    return [c("Cutoff", p[0] / 100, 0, 100), c("Resonance", p[1] / 500, 0, 1), min(1, max(0, p[3])), min(2, max(0, p[4])),
            c("Input Level", p[8] / 2 - 36, -36, 24), c("Output Level", p[10] / 2 - 40, -40, 20), _signed(c, "Mix", p[9])], c.out


def dynamic_filter(p):
    """0C 20: filter type, sensitivity, level offset, resonance, attack, release, release curve, direction, threshold, the
    shelves, mix."""
    c = Clamp()
    return [min(5, max(0, p[0])), c("Sensitivity", p[1], 0, 127), c("Dyna Level Offset", p[2], 0, 127), c("Resonance", p[3], 0, 127),
            dyna_attack_ms(p[4]), _entry(DYNA_RELEASE_MS, p[5]), c("Release Curve", p[6], 0, 127), min(1, max(0, p[7])),
            c("Threshold", p[8], 0, 127), *delay_eq(c, p), _signed(c, "Mix", p[9])], c.out


def talking_modulator(p):
    """0D 20: vowel, move speed, drive, output level."""
    c = Clamp()
    return [min(4, max(0, p[0])), c("Move Speed", p[1], 1, 62), c("Drive", p[2], 0, 127), c("Output Level", p[3], 0, 127)], c.out


def isolator(p):
    """0C 40: the low, mid and high levels, then their mutes; flat with the switch (parameter 1) off."""
    if not p[0]:
        return [0] * 6, []
    c = Clamp()
    return [c(f"{band} Level", v - 64, -64, 63) for band, v in zip(("Low", "Mid", "High"), p[1:4])] + [min(1, max(0, v)) for v in p[4:7]], c.out


def stereophonic_optimizer(p):
    """0D 18: five bands' left and right gains, then their widths; flat with the switch (parameter 16) off."""
    if not p[15]:
        return [0] * 10 + [0.5] * 5, []
    c = Clamp()
    return [c(f"Gain {n}", (v - 7201) / 100, -14, 6) for n, v in enumerate(p[:10], 1)] + [
        c(f"Width {n}", v / 100, 0, 1) for n, v in enumerate(p[10:15], 1)], c.out


def presence(p):
    """0D 08: presence, texture, output level."""
    c = Clamp()
    return [c("Presence", p[0], 0, 100), c("Texture", p[1], 0, 100), c("Output Level", p[2] / 10 - 6, -6, 6)], c.out


# The amplifiers, distortions and lo-fi types of oscairn/effects#89 (from effects 0.7.0)
def _percent(c, name, v):
    return c(name, 100 * v / 127, 0, 100)


def amp_simulator_2(p):
    """07 10: overdrive (%), type, low-pass, output level (whole %, cut short: measured), mix."""
    c = Clamp()
    return [_percent(c, "Overdrive", p[0]), c("AMP Type", p[1], 0, 6), c("Low-pass Cutoff", master_hz(p[2]), 1000, 20000),
            c("Output Level", 100 * p[3] // 127, 0, 100), _signed(c, "Mix", p[9])], c.out


def comp_distortion(p):
    """07 20: overdrive (%), edge, the compressor's threshold, ratio, attack and release, the low shelf, the mid band, low-pass,
    output level (%), mix."""
    c = Clamp()
    return [_percent(c, "Overdrive", p[0]), c("Edge", p[10], 0, 127), c("Threshold", p[13] - 127, -48, -6), COMP_A_RATIOS[_index(p[14], 7)],
            COMP_A_ATTACK_MS[_index(p[11], 19)], COMP_A_RELEASE_MS[_index(p[12], 15)], c("EQ Low Frequency", master_hz(p[1]), 32, 2000),
            c("EQ Low Gain", p[2] - 64, -12, 12), c("EQ Mid Frequency", master_hz(p[6]), 100, 10000), c("EQ Mid Gain", p[7] - 64, -12, 12),
            c("EQ Mid Width", p[8] / 10, 0.1, 12), c("Low-pass Cutoff", master_hz(p[3]), 1000, 20000), _percent(c, "Output Level", p[4]),
            _signed(c, "Mix", p[9])], c.out


BIT_CRUSHER_HZ = (  # the Sample Rate knob, measured (oscairn/effects dsp/src/bit_crusher.rs): (stored value, Hz), straight between them
    (0, 758.3), (500, 835.0), (1000, 917.6), (2382, 1191.8), (3200, 1387.0), (4096, 1638.1), (5000, 1933.9), (6000, 2325.0), (7080, 2844.2),
    (8192, 3535.2), (9000, 4182.9), (9700, 4886.1), (10117, 5393.4), (10700, 6243.7), (11200, 7146.4), (11800, 8524.9), (12288, 9966.3),
    (12800, 11915.3), (13300, 14405.9), (13762, 17408.7), (14300, 21868.1), (14700, 26289.5), (15000, 29989.8), (15300, 33982.1),
    (15677, 38905.9), (16000, 42230.9), (16100, 42948.7), (16200, 43412.2), (16250, 43551.7), (16300, 43701.3), (16383, 44100.0))


def bit_crusher_hz(v):
    v = _index(v, 16383)
    (a, x), (b, y) = next(pair for pair in zip(BIT_CRUSHER_HZ, BIT_CRUSHER_HZ[1:]) if v <= pair[1][0])
    return x + (y - x) * (v - a) / (b - a)


def bit_crusher(p):
    """0B 30: sample rate, bits, crush type, input level, mid/side, the side's sample rate and bits, the two links, output level, mix."""
    c = Clamp()
    return [bit_crusher_hz(p[0]), c("Bit", p[1], 1, 16), min(1, max(0, p[2])), c("Input Level", (p[3] - 79) / 4, -19.5, 12), min(1, max(0, p[4])),
            bit_crusher_hz(p[5]), c("Side Bit", p[6], 1, 16), c("Sample Rate Link", p[7] / 50 - 1, -1, 1), c("Bit Link", p[8] / 50 - 1, -1, 1),
            c("Output Level", (p[10] - 79) / 4, -19.5, 12), _signed(c, "Mix", p[9])], c.out


def wave_folder(p):
    """0D 28: fold (%), type, LFO speed, depth (%) and shape, sequencer depth (%), clock, pattern and variation, input and output
    level, mix (%)."""
    c = Clamp()
    return [c("Fold", p[0] / 10, 0, 100), min(1, max(0, p[1])), 0.01 * 140000 ** (_index(p[3], 1023) / 1023), _percent(c, "LFO Depth", p[2]),
            c("LFO Shape", p[4] - 50, -50, 50), _percent(c, "SEQ Depth", p[11]), c("SEQ Clock", p[12], 0, 15), c("SEQ Pattern", p[13], 0, 9),
            c("SEQ Variation", p[14], 0, 100), c("Input Level", p[8] / 2 - 40, -40, 20), c("Output Level", p[10] / 2 - 40, -40, 20),
            c("Mix", 100 * (p[9] - 1) / 126, 0, 100)], c.out


def noisy(p):
    """0B 10: drive (%), the peak, low-pass and its resonance, modulation speed, depth, feedback and mix, AM speed and depth (%), mix."""
    c = Clamp()
    return [_percent(c, "Drive", p[4]), c("EQ Frequency", master_hz(p[10]), 100, 10000), c("EQ Gain", p[11] - 64, -12, 12),
            c("EQ Width", p[12] / 10, 1, 12), c("Low-pass Cutoff", master_hz(p[7]), 1000, 20000), c("Low-pass Resonance", p[8] / 10, 1, 12),
            8 * chorus_hz(p[1]), c("Mod Depth", p[0], 0, 10), _signed(c, "Mod Feedback", p[2]), _signed(c, "Mod Mix Balance", p[3]),
            chorus_hz(p[5]), _percent(c, "AM Depth", p[6]), _signed(c, "Mix", p[9])], c.out


def digital_turntable(p):
    """0B 20: click density and level (%), noise tone, its modulation's speed and depth (%), dry send to noise (%), the noise's
    low-pass, its resonance and level (%), dry level (%) and low-pass."""
    c = Clamp()
    return [c("Click Density", p[0], 0, 5), _percent(c, "Click Level", p[1]), c("Noise Tone", p[2], 0, 6), chorus_hz(p[3]),
            _percent(c, "Noise Mod Depth", p[4]), _percent(c, "Dry Send to Noise", p[5]), c("Noise Low-pass", master_hz(p[6]), 1000, 20000),
            c("Noise Low-pass Q", p[7] / 10, 1, 12), _percent(c, "Noise Level", p[8]), _percent(c, "Dry Level", p[10]),
            c("Dry Low-pass", master_hz(p[11]), 1000, 20000)], c.out


def mini_booster(p):
    """0D 2A: frequency, resonance (%), gain, type, texture, input level, output level."""
    c = Clamp()
    return [20 * 1000 ** (_index(p[0], 10000) / 10000), c("Resonance", p[1] / 5, 0, 100), c("Gain", p[2] / 5, 0, 20), min(1, max(0, p[3])),
            min(2, max(0, p[4])), c("Input Level", p[8] / 2 - 36, -36, 24), c("Output Level", p[10] / 2 - 40, -40, 20)], c.out


us_high_gain = amp(("Type", 1, 5), ("Gain", 2, 100), ("Bass", 4, 100), ("Middle", 5, 100), ("Treble", 6, 100), ("Presence", 7, 100),
                   ("Master", 8, 100), *_CABINET)


def british_legend(p):
    """07 47: british_lead's parameters, with the sensitivity (0 High, 1 Low) as its Character (0 is the low one) and no Tone Shift."""
    return british_lead([0 if p[0] else 2, p[1], 0, *p[3:]])


MULTI_FX_LFO_HZ = (  # the Data List's Table #36, indices 0-127
    0.1, 0.103, 0.105, 0.11, 0.113, 0.118, 0.124, 0.129, 0.131, 0.137, 0.142, 0.147, 0.152, 0.158, 0.166, 0.171, 0.176,
    0.184, 0.192, 0.197, 0.205, 0.213, 0.221, 0.229, 0.237, 0.247, 0.255, 0.265, 0.276, 0.284, 0.294, 0.308, 0.318, 0.329,
    0.342, 0.352, 0.368, 0.379, 0.394, 0.41, 0.426, 0.442, 0.457, 0.473, 0.489, 0.51, 0.526, 0.547, 0.568, 0.589, 0.61,
    0.631, 0.657, 0.673, 0.704, 0.725, 0.757, 0.789, 0.81, 0.841, 0.873, 0.904, 0.946, 0.978, 1.009, 1.051, 1.093, 1.125,
    1.167, 1.22, 1.262, 1.304, 1.346, 1.409, 1.451, 1.514, 1.556, 1.619, 1.682, 1.745, 1.808, 1.872, 1.956, 2.019, 2.103,
    2.166, 2.25, 2.334, 2.418, 2.502, 2.608, 2.692, 2.776, 2.902, 2.986, 3.112, 3.238, 3.365, 3.491, 3.617, 3.743, 3.869,
    4.037, 4.164, 4.332, 4.5, 4.668, 4.837, 5.005, 5.173, 5.383, 5.552, 5.804, 5.972, 6.224, 6.393, 6.645, 6.897, 7.15,
    7.402, 7.738, 7.991, 8.327, 8.58, 8.916, 9.253, 9.589, 9.925)


def multi_fx(p):
    """07 44 from effects 0.7.0: compressor sustain, wah and its pedal (%), phaser and its speed, distortion, drive, pre-EQ, tone, presence,
    speaker, delay, its control and time, output level. The stages the model lacks are off (LIKENESSES says so)."""
    c = Clamp()
    knob = lambda name, v: c(name, v / 10, 0, 10)  # noqa: E731
    return [knob("Compressor Sustain", p[0]), int(p[1] == 1), _percent(c, "Wah Pedal", p[2]), p[12] if p[12] in (1, 2) else 0,
            _entry(MULTI_FX_LFO_HZ, p[11]), c("Distortion", p[3], 0, 7), knob("Drive", p[4]), c("Pre-EQ", p[5], 0, 8), knob("Tone", p[6]),
            knob("Presence", p[7]), c("Speaker", p[10], 0, 12),
            {**{v: v for v in range(1, 6)}, **{v: v - 3 for v in range(9, 14)}}.get(p[13], 0),  # mono, then stereo without the flangers
            c("Delay Control", p[14], 0, 127), c("Delay Time", p[15], 0, 127), c("Output Level", p[8], 0, 127)], c.out


# The ring modulators, Auto Synth, the Spiralizers, Control Flanger and Control Phaser (oscairn/effects#90, from effects 0.7.0)
def ring_step(i):
    """The ring modulator's coarse frequency (0-127, and on to 143 for the fine one's end) in steps of 44100 / 65536 Hz: one step
    each to 25, then even ratios, fitted to measured settings (Table #17 prints the frequencies cut short)."""
    return i + 1 if i < 26 else round(225.2 * 1.057074 ** (i - 64))


def ring_modulator(p):
    """0C 00: frequency (semitones from 440 Hz) of the coarse and the fine knob, LFO wave, depth and speed, the cuts, the shelves, mix."""
    c = Clamp()
    low, high = ring_step(_index(p[0])), ring_step(_index(p[0]) + 16)
    return [12 * math.log2((low + (high - low) * _index(p[1]) // 127) * 44100 / 65536 / 440), min(1, max(0, p[2])),
            c("LFO Depth", p[3], 0, 127), speed_hz(p[4]), c("HPF Cutoff", master_hz(p[5]), 20, 8000),
            c("LPF Cutoff", master_hz(p[6]), 1000, 20000), *delay_eq(c, p), _signed(c, "Mix", p[9])], c.out


def dynamic_ring_modulator(p):
    """0C 10: sensitivity, level offset, the cuts, attack, release, release curve, direction, threshold, the shelves, mix."""
    c = Clamp()
    return [c("Sensitivity", p[0], 0, 127), c("Dyna Level Offset", p[8], 0, 127), c("HPF Cutoff", master_hz(p[1]), 20, 8000),
            c("LPF Cutoff", master_hz(p[2]), 1000, 20000), dyna_attack_ms(p[3]), _entry(DYNA_RELEASE_MS, p[4]),
            c("Release Curve", p[5], 0, 127), min(1, max(0, p[6])), c("Threshold", p[7], 0, 127), *delay_eq(c, p),
            _signed(c, "Mix", p[9])], c.out


def cs_ring_modulator(p):
    """0C 08: attack, decay, depth, speed, modulation, stereoize, luster, drive, output level, EG mode, depth mode, key on reset."""
    c = Clamp()
    return [c("Attack", p[0], 0, 100), c("Decay", p[1], 0, 100), c("Depth", (p[2] - 200) / 2, -100, 100),
            0.2 * 10 ** (_index(p[3], 1024) / 256), c("Modulation", p[4], 0, 100), c("Stereoize", 2 * (p[5] - 50), -100, 100),
            c("Luster", 2 * (p[6] - 50), -100, 100), c("Drive", p[7], 0, 100), c("Output Level", p[8] / 4 - 24, -24, 6),
            *(min(1, max(0, v)) for v in p[10:13])], c.out


def auto_synth(p):
    """0C 30: speed, wave, depth and its offset, the cuts, delay time, its offset and level, dry level, feedback and its offset, AM speed,
    wave, depth and phase."""
    c = Clamp()
    return [c("Mod Speed", p[0], 0, 127), min(3, max(0, p[1])), c("Mod Depth", p[2], 0, 127), _signed(c, "Mod Depth Offset R", p[3]),
            c("HPF Cutoff", master_hz(p[4]), 20, 8000), c("LPF Cutoff", master_hz(p[5]), 1000, 20000), c("Delay Time", p[6] / 10, 0.1, 370),
            c("Delay Time Offset R", p[7], 0, 884), c("Delay Level", p[8], 0, 127), c("Dry Mix Level", p[9], 0, 127),
            _signed(c, "Feedback Level", p[10]), _signed(c, "FB Level Offset R", p[11]), c("AM Speed", p[12], 0, 127), min(3, max(0, p[13])),
            c("AM Depth", p[14], 0, 127), min(1, max(0, p[15]))], c.out


def spiralizer(tempo):
    """0C 38 and 0C 3A, with `tempo` 0C 39 and 0C 3B: speed (Hz, down below 0, or the note index), offset, feedback, step mode, semitones
    and scale, sync, offset and step transition rate, mix, with `tempo` the direction."""
    def law(p):
        c = Clamp()
        speed = c("Spiral Speed", p[0], 0, 19) if tempo else math.copysign(speed_hz(abs(p[0] - 128)), p[0] - 128)
        return [speed, c("Filter Offset", p[1], 0, 127), c("Feedback", p[2], 0, 127), min(2, max(0, p[3])),
                c("Spiral Step Semitones", p[4] + 1, 1, 12), min(2, max(0, p[5])), min(1, max(0, p[6])),
                c("Offset Transition Rate", p[7], 1, 62), c("Spiral Step Transition Rate", p[8], 0, 14), _signed(c, "Mix", p[9]),
                *([min(1, max(0, p[14]))] if tempo else [])], c.out
    return law


def control_flanger(p):
    """04 08: control, lower and upper range, feedback, type, spread, mix."""
    c = Clamp()
    return [c("Flanger Control", p[0], 0, 127), c("Lower Range", p[1], 0, 127), c("Upper Range", p[2], 0, 127), c("Feedback", p[3], 0, 127),
            min(2, max(0, p[4])) + 1, c("Spread", p[5], 0, 127), c("Mix", p[6], 0, 127)], c.out


def control_phaser(p):
    """05 18: control, lower and upper range, feedback, stage (index), mode, color, spread."""
    c = Clamp()
    return [c("Phase Control", p[0], 0, 127), c("Lower Range", p[1], 0, 127), c("Upper Range", p[2], 0, 127), c("Feedback", p[3], 0, 127),
            min(3, max(0, p[4])), min(1, max(0, p[5])) + 1, c("Color", p[6], 0, 127), c("Spread", p[7], 0, 127)], c.out


# The Beat Repeats, Slice and Vinyl Break (oscairn/effects#92, from effects 0.7.0)
_EVEN_LENGTHS, _TRIPLET_LENGTHS = (0, 7, 19, 24, 34, 50, 84, 107, 127), (2, 11, 21, 28, 40, 64, 94, 117, 127)
# Each type's Lengths as the model's, which are Table #48's: 1/256 of a beat to a beat
BEAT_REPEAT_LENGTHS = {BEAT_REPEAT_EVEN: _EVEN_LENGTHS, BEAT_REPEAT_TRIPLET: _TRIPLET_LENGTHS,
                       BEAT_REPEAT_EVEN_TRIPLET: sorted({*_EVEN_LENGTHS, *_TRIPLET_LENGTHS}), BEAT_REPEAT_FREE: range(128)}


def beat_repeat_length(t, v):
    lengths = BEAT_REPEAT_LENGTHS[t]
    return lengths[_index(v, len(lengths) - 1)]


def beat_repeat(t):
    """0C 78 to 0C 7B: repeat, length and its change quantize, gate, attack, release, play speed, pitch and time sweep, random, freeze,
    the retrigger's cycle, quantize, gate, attack and release, filter type, cutoff, resonance, mix, output level."""
    def law(p):
        c = Clamp()
        return [min(1, max(0, p[0])), beat_repeat_length(t, p[1]), min(4, max(0, p[20])), c("Gate Time", p[3], 0, 100),
                c("Attack Time", p[4], 0, 100), c("Release Time", p[5], 0, 100), c("Play Speed", (p[6] - 64) / 63, -1, 1),
                _signed(c, "Pitch Sweep", p[7]), _signed(c, "Time Sweep", p[8]), min(1, max(0, p[14])), min(1, max(0, p[2])),
                min(2, max(0, p[15])), min(1, max(0, p[19])), c("Retrigger Gate Time", p[16], 0, 100),
                c("Retrigger Attack Time", p[17], 0, 100), c("Retrigger Release Time", p[18], 0, 100), min(2, max(0, p[10])),
                min(21100, 10 ** ((_index(p[11]) + 46) / 40)), c("Resonance", p[12] / 10, 0, 12.7), _signed(c, "Mix", p[9]),
                c("Output Level", (p[13] - 79) / 4, -19.5, 12)], c.out
    return law


def slice_(p):
    """0C 50: divide, gate time, divide's least level, fade type, its least level and phase, pan type and depth, drive, the shelves, mix."""
    c = Clamp()
    return [c("Divide", p[0], 5, 11), c("Gate Time", p[1], 0, 100), c("Divide Min Level", p[5], 0, 127), min(4, max(0, p[2])),
            c("Fade Min Level", p[3], 0, 127), c("Fade Phase", p[8], 0, 15), min(9, max(0, p[6])), _signed(c, "Pan Depth", p[4]),
            c("Drive", p[7], 0, 127), *delay_eq(c, p), _signed(c, "Mix", p[9])], c.out


def vinyl_break(p):
    """0C 70: break, speed, speed adjust, mix, output level."""
    c = Clamp()
    return [min(1, max(0, p[0])), min(4, max(0, p[1])), c("Speed Adjust", 30 - p[2] / 2, -30, 30), _signed(c, "Mix", p[9]),
            c("Output Level", (p[10] - 79) / 4, -19.5, 12)], c.out


_FROM_THE_START = (1, lambda p: True, "the beats are counted from the plugin's start: it hears the tempo, not the song position")


def _beat_repeat_likenesses(t):
    def length(p):
        return beat_repeat_length(t, p[1])
    return (
        _FROM_THE_START,
        (2, lambda p: length(p) == 0, "at 1/256 of a beat the reference is silent, and the model repeats"),
        (2, lambda p: 0 < length(p) <= 24, "at 1/32 of a beat and less the repeats are a likeness"),
        # those of the measured Lengths that did so, only FREE has them
        (2, lambda p: length(p) in (103, 105, 108, 110, 115, 120, 125), "at this Length the reference never repeats, and the model does"),
        (2, lambda p: length(p) in (61, 70, 100), "at this Length the repeats are a likeness"),
        # EVEN's Lengths are whole parts of the cycle until a Time Sweep changes them
        (5, lambda p: (p[4] or p[5]) and (t != BEAT_REPEAT_EVEN or p[8] != 64), "a repeat that the end of its cycle cuts short fades up to "
         "1.5 dB apart"),
        (8, lambda p: abs(p[7] - 64) >= 63, "at the ends of the Pitch Sweep the repeats are a likeness"),
        (9, lambda p: abs(p[8] - 64) >= 63, "at the ends of the Time Sweep the repeats are a likeness"),
        (12, lambda p: p[10] == 1 and p[11] < 34, "below 100 Hz the low-pass is a likeness"),
        (13, lambda p: p[10] and p[12] > 40 and p[11] >= 102, "above 4.0 with a cutoff over 5 kHz the filter is a likeness"),
        (15, lambda p: p[14], "the random places are the model's own"),
        (20, lambda p: p[19], "the reference can start beats after a Performance loads, the model starts on the next beat"))


# Where a model is only a likeness of the reference (oscairn/effects data/measurements/amp-types, filter-mod-distortion,
# tempo-dynamic-control, early-reflection-dynamics, filters-wahs, amps-distortion, ring-spiral
# and beat-repeat-slice-vinyl):
# type -> ((raw parameter number, raw parameters -> whether it is so at them, what is said), ...)
_SPIRAL_SWITCH = (16, lambda p: not p[15], "the Spiral Switch has no target: the model plays as with it on (measured only standing still, "
                  "where the switch changes nothing)")
LIKENESSES = {
    US_COMBO: ((1, lambda p: p[0], "with Gain Boost the power stage is a likeness"),
               (2, lambda p: p[1] > 60, "above 6.0 the power stage is a likeness")),
    BRITISH_COMBO: ((3, lambda p: p[0] and p[2] > 36, "in Top Boost mode the brilliant channel is a likeness above 3.6 on loud signals"),),
    BRITISH_LEAD: ((1, lambda p: p[0], "the Hi-Gain and Lead types are likenesses: the reference's tubes do more than the model's two stages"),),
    SMALL_STEREO: ((2, lambda p: p[0] and p[1] > 70, "above 7.0 the compressor's first 10 ms after silence are quieter than the reference's"),
                   (4, lambda p: p[3] == 7, "the Modern distortion is a likeness where it is driven hard")),
    AMP_SIMULATOR_1: ((1, lambda p: p[0] > {2: 40, 3: 30, 4: 30}.get(p[1], 100), "this device is a likeness at this much overdrive"),),
    CONTROL_FILTER: ((3, lambda p: p[2] > 112 and (p[0] == 3 or p[1] < 72),
                      "at the highest resonances the peak is a little off at low cutoffs and on the high-pass"),),
    TECH_MODULATION: ((2, lambda p: p[1] and p[3] > 1, "the modulator is a likeness: it runs free, so no two takes are the same, and a loud "
                       "input drives it differently from the reference's"),),
    COMP_DISTORTION_DELAY: ((1, lambda p: p[1] == 4 and p[0] > 70, "the Fuzz device is a likeness at this much overdrive"),
                            (13, lambda p: p[12] < 90, "below -37 dB the compressor is a likeness on loud steady sounds")),
    DYNAMIC_PHASER: ((3, lambda p: p[2] <= 1 and p[1] == 0, "with this feedback and no Dyna Level Offset the sweep is a likeness"),),
    EARLY_REFLECTION: ((4, lambda p: p[3] == 19, "at 30.0 ms the echoes are one sample off"),),
    **{t: ((9, _side_eq, "with 15 dB or more of side-chain EQ the first tenth of a second is up to 0.8 dB off"),)
       for t in (UNI_COMP_DOWN, UNI_COMP_UP)},
    PARALLEL_COMP: ((3, lambda p: p[0] == 1 and p[2] == 100, "Rich at the highest Texture is up to 0.5 dB off"),),
    MS_EQ_COMPRESSOR: tuple((n, lambda p, n=n: p[4] and p[n - 1] <= 30, "at -45 dB and below a sound near full scale is compressed up to "
                             "1.7 dB less than on the reference") for n in (6, 9)),
    NOISE_GATE_COMP_EQ: ((7, lambda p: p[5] in (4, 5) and p[6] > 64, "a low shelf boosted at 32 or 36 Hz leaves a constant offset in the "
                          "reference, which fades here"),),
    VCM_MINI_FILTER: ((1, lambda p: p[0] > 9000 if p[3] else p[0] <= 1000, "with the filter all but closed the reference is mostly its own noise, "
                       "which the model does not have"),
                      (2, lambda p: p[1] > 310, "at high resonances the model is a likeness: it needs a sound to start singing, and sings a little "
                       "lower than the reference"),
                      (9, lambda p: p[8] >= 108, "from +18 dB a loud sound is a likeness")),
    DYNAMIC_FILTER: ((3, lambda p: p[0] < 3 and p[2] == 0 and p[7] == 0, "with no Dyna Level Offset the smallest levels move the model's low-pass, "
                      "not the reference's"),
                     (4, lambda p: p[0] == 3 and p[3] >= 104, "at the highest resonances the high-pass is a little off")),
    ISOLATOR: ((1, lambda p: not p[0], "the switch is off: the model plays flat, but its crossovers still turn the phase"),),
    BIT_CRUSHER: ((2, lambda p: p[1] <= (5 if p[2] else 3), "at so few bits the model is a likeness on quiet sounds"),),
    WAVE_FOLDER: ((14, lambda p: p[11], "the sequencer is a likeness: its patterns are 16 steps with plain levels, without the reference's finer "
                   "envelopes, other lengths and blends"),
                  (16, lambda p: p[11] and p[15], "the SEQ Phase Reset has no target")),
    NOISY: ((3, lambda p: p[0] and p[1] and p[2] in (1, 127), "with the most feedback the moving delay is a likeness"),),
    DIGITAL_TURNTABLE: ((2, lambda p: p[1], "the clicks are up to 3 dB quieter than the reference's"),
                        (6, lambda p: p[5] == 127 and p[2] == 0 and p[8], "at full send the noise's highest bands are up to 3.5 dB off")),
    VCM_MINI_BOOSTER: ((1, lambda p: p[2] and p[3] and p[0] >= 6990, "from 2.5 kHz up the high band is a likeness"),
                       (2, lambda p: p[1] >= 325, "at high resonances the model is a likeness: from 71 % the reference sounds by itself, "
                        "and the model only rings")),
    US_HIGH_GAIN: ((2, lambda p: p[1] > 20, "above 2.0 the amplifier is a likeness: its tubes are fitted to renders"),
                   (8, lambda p: p[0] in (2, 5) and p[7] != 50, "on the Modern types the model is furthest off with the Master away from 5.0")),
    BRITISH_LEGEND: ((1, lambda p: not p[0], "at High sensitivity the amplifier is a likeness once it distorts"),),
    RING_MODULATOR: ((5, lambda p: p[3] and p[4] == 127, "the fastest LFO is a likeness"),),
    DYNAMIC_RING_MODULATOR: ((1, lambda p: p[0], "the moving frequency strays from the reference's, more so downward"),),
    CS_RING_MODULATOR: ((3, lambda p: p[2] != 200, "the envelope starts with a sound out of silence, not with each key as on the reference"),
                        (8, lambda p: p[7], "the drive is measured on quiet sounds only: on loud ones it is a guess")),
    AUTO_SYNTH: ((2, lambda p: p[1] == 1 and p[2], "with this wave (a sine) the moving line is a likeness"),),
    **{t: (_SPIRAL_SWITCH,) for t in SPIRALIZERS},
    SPIRALIZER_P: (_SPIRAL_SWITCH, (1, lambda p: abs(p[0] - 128) >= 112 and p[2] >= 110, "from 17.5 Hz with this much feedback the spiral is "
                                    "a likeness")),
    CONTROL_FLANGER: ((4, lambda p: p[3] == 127, "at the highest feedback the flanger is a likeness"),),
    SLICE: (_FROM_THE_START, (1, lambda p: p[0] in (6, 9), "the reference's triplet steps come 1 to 3 ms late, the model's do not"),
            (11, lambda p: p[10], "the Phase Reset has no target: the plugin's steps run free")),
    VINYL_BREAK: ((2, lambda p: True, "a stop is a likeness: its level is within 2 dB until its last fifth of a second, where it is lower, and its "
                   "slowed sound is read more coarsely"),),
    **{t: _beat_repeat_likenesses(t) for t in BEAT_REPEATS}}
MULTI_FX_LIKENESSES = (
    (2, lambda p: p[1] > 1, "the auto wahs have no target: the wah is off"),
    (4, lambda p: p[3] == 7, "the Modern distortion is a likeness where it is driven hard"),
    (13, lambda p: p[12] > 2, "Vibe and Tremolo have no target: the phaser is off"),
    (14, lambda p: p[13] in (6, 7, 8, 14, 15, 16), "the flangers have no target: the delay is off"))


# Lo-Fi, Harmonic Enhancer and Pitch Change (from effects 0.6.0)
def lo_fi(p):
    """Parameters 1-8, 10 and 15 (raw) -> sample rate (Table #12: 44.1 kHz over a whole number), word length, output level,
    low-pass cutoff, filter type, resonance, bit assign, emphasis, mix, input mode."""
    c = Clamp()
    return [44100 / (min(127, max(0, p[0])) + 1), c("Word Length", p[1], 1, 127), c("Output Level", p[2] - 6, -6, 36),
            c("Low-pass Cutoff", master_hz(p[3]), 63, 20000), min(5, max(0, p[4])), c("Resonance", p[5] / 10, 1, 12),
            c("Bit Assign", p[6], 0, 6), min(1, max(0, p[7])), _signed(c, "Mix", p[9]), min(1, max(0, p[14]))], c.out


def harmonic_enhancer(p):
    """Parameters 1-3 (raw) -> high-pass frequency, drive, mix level."""
    c = Clamp()
    return [c("High-pass Frequency", master_hz(p[0]), 500, 16000), c("Drive", p[1], 0, 127), c("Mix Level", p[2], 0, 127)], c.out


def pitch_change(p):
    """Parameters 1-8 and 10-14 (raw) -> each voice's pitch, fine, delay (Table #7, to 0.1 ms) and feedback, each voice's pan
    and level, mix."""
    c, v = Clamp(), []
    for n in (1, 2):
        pitch, fine, delay, feedback = p[4 * n - 4: 4 * n]
        v += [c(f"Pitch {n}", pitch - 64, -24, 24), c(f"Fine {n}", fine - 64, -50, 50),
              round(0.1 + 399.9 * min(127, max(0, delay)) / 127, 1), _signed(c, f"Feedback {n}", feedback)]
    for n in (1, 2):
        v += [_signed(c, f"Pan {n}", p[8 + 2 * n]), c(f"Level {n}", p[9 + 2 * n], 0, 127)]
    return v + [_signed(c, "Mix", p[9])], c.out


def amp_chain_unbuilt(prefix, peek):
    """Why a type 07 44 block cannot convert, or None: an option value the plugin does not build, or a use outside an
    insertion (the plan's register 72: the bus use is not verified)."""
    if not prefix.startswith("Insertion"):
        return f"amp chain: on the {prefix} is not verified"
    for n, (name, built) in AMP_OPTIONS.items():
        if (v := peek(f"{prefix} Parameter {n}")) not in built:
            return f"amp chain: {name} {v} not built"


def unbuilt(t, b, prefix, type_models=()):
    """The reason a built type's block still cannot convert (an option value the plugin lacks), or None."""
    if t == CLASSIC_COMPRESSOR and prefix == "Master Effect":
        return "classic compressor: the type has no Master Effect use"
    if t in (*AMPS, *ANALOG_DELAYS, *FLANGERS_PHASERS, HARMONIC_ENHANCER, PITCH_CHANGE, CONTROL_FILTER, TECH_MODULATION, GS1_ENSEMBLE,
             CONTROL_DELAY, NOISE_GATE_COMP_EQ, VCM_AUTO_WAH, VCM_TOUCH_WAH, VCM_PEDAL_WAH, TALKING_MODULATOR,
             STEREOPHONIC_OPTIMIZER, COMP_DISTORTION, NOISY, DIGITAL_TURNTABLE, DYNAMIC_RING_MODULATOR, AUTO_SYNTH,
             *({AMP_CHAIN} & set(type_models))) and prefix == "Master Effect":
        return f"{display_name(t)}: the type has no Master Effect use"
    if t in REVERB_USES and not prefix.startswith(REVERB_USES[t]):
        return f"{display_name(t)}: the type has no {prefix} use"
    return amp_chain_unbuilt(prefix, b.peek) if t == AMP_CHAIN and t not in type_models else None


SIDE_CHAIN_OFF = 127


def side_chain(sec, block, key, t):
    """Reports a side-chain source (Part 1-16, A/D or Master) of a compressor, a dynamic flanger, phaser or filter or a ring modulator,
    which the plugins have no input for yet: they follow their own input, and the plain ring modulator keeps its oscillator."""
    v = block.peek(key)
    level = {CLASSIC_COMPRESSOR: 11, MULTI_BAND_COMP: 16, DYNAMIC_FLANGER: 12, DYNAMIC_PHASER: 12, UNI_COMP_DOWN: 17,
             UNI_COMP_UP: 17, DYNAMIC_FILTER: 12, RING_MODULATOR: 12, DYNAMIC_RING_MODULATOR: 12}.get(t)
    sweep = {DYNAMIC_FLANGER: "chorus", DYNAMIC_PHASER: "chorus", DYNAMIC_FILTER: "EQ", RING_MODULATOR: "tremolo & rotary",
             DYNAMIC_RING_MODULATOR: "tremolo & rotary"}.get(t)
    does = "keeps its own oscillator" if t == RING_MODULATOR else "follows its own input" if sweep else "compresses on its own input"
    if (sweep or t in (VCM_COMPRESSOR_376, CLASSIC_COMPRESSOR, MULTI_BAND_COMP, UNI_COMP_DOWN, UNI_COMP_UP)) and v != SIDE_CHAIN_OFF:
        source = f"Part {v + 1}" if v < 16 else {16: "A/D", 17: "Master"}.get(v, str(v))
        add(sec, APPROXIMATED, block.label, key, f"side-chain from {source}: the {sweep or 'dynamics'} plugin has no side-chain "
            f"input yet, so it {does}" +
            (f"; its {'Modulator' if t == RING_MODULATOR else 'Side Chain'} Input Level (parameter {level}) has no target" if level else ""), v)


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
         # from effects 0.6.0 (is_built), with a parameter set for the mode
         MULTI_BAND_COMP: (DYNAMICS, MULTIBAND_SET, range(1, 17), multiband),
         JAZZ_COMBO: (AMP_CHAIN_PLUGIN, CLEAN_COMBO_SET, (*range(1, 8), 9, *range(11, 17)), jazz_combo),
         ANALOG_DELAY_RETRO: (DELAY, ANALOG_DELAY_SET, (1, 2, 3, 4, 10), analog_delay(25, 800)),
         ANALOG_DELAY_MODERN: (DELAY, ANALOG_DELAY_SET, (1, 2, 3, 4, 10), analog_delay(50, 1000)),
         VCM_FLANGER: (CHORUS, VCM_FLANGER_SET, range(1, 8), vcm_flanger),
         CLASSIC_FLANGER: (CHORUS, CLASSIC_FLANGER_SET, range(1, 17), classic_flanger),
         TEMPO_FLANGER: (CHORUS, TEMPO_FLANGER_SET, range(1, 15), tempo_flanger),
         VCM_PHASER_MONO: (CHORUS, PHASER_MONO_SET, range(1, 8), vcm_phaser(6, 3, False)),
         VCM_PHASER_STEREO: (CHORUS, PHASER_STEREO_SET, range(1, 9), vcm_phaser(4, 2, True)),
         PITCH_CHANGE: (CHORUS, PITCH_SHIFTER_SET, (*range(1, 9), *range(10, 15)), pitch_change),
         LO_FI: (AMP_CHAIN_PLUGIN, LO_FI_SET, (*range(1, 9), 10, 15), lo_fi),
         HARMONIC_ENHANCER: (AMP_CHAIN_PLUGIN, ENHANCER_SET, (1, 2, 3), harmonic_enhancer),
         US_COMBO: (AMP_CHAIN_PLUGIN, SCOOPED_COMBO_SET, (*range(1, 10), *range(11, 15)), us_combo),
         BRITISH_COMBO: (AMP_CHAIN_PLUGIN, TWO_CHANNEL_COMBO_SET, (1, 2, 3, 4, 6, 7, 9, 11, 12, 13), british_combo),
         BRITISH_LEAD: (AMP_CHAIN_PLUGIN, LEAD_STACK_SET, (*range(1, 10), 11, 12, 13), british_lead),
         SMALL_STEREO: (AMP_CHAIN_PLUGIN, STEREO_PREAMP_SET, (*range(1, 10), 11), small_stereo),
         AMP_SIMULATOR_1: (AMP_CHAIN_PLUGIN, AMP_SIMULATOR_SET, (*range(1, 6), 10), amp_simulator_1),
         COMP_DISTORTION_DELAY: (AMP_CHAIN_PLUGIN, DISTORTION_DELAY_SET, range(1, 14), comp_distortion_delay),
         CONTROL_FILTER: (EQ, CONTROL_FILTER_SET, (1, 2, 3, 4, 10), control_filter),
         TECH_MODULATION: (CHORUS, TECH_MODULATION_SET, range(1, 15), tech_modulation),
         # from effects 0.6.1 (TYPES_061)
         TEMPO_PHASER: (CHORUS, TEMPO_PHASER_SET, range(1, 13), tempo_phaser),
         DYNAMIC_PHASER: (CHORUS, DYNAMIC_SET, (*range(1, 9), *range(10, 17)), dynamic_sweep(False)),
         DYNAMIC_FLANGER: (CHORUS, DYNAMIC_SET, (*range(1, 11), *range(12, 17)), dynamic_sweep(True)),
         GS1_ENSEMBLE: (CHORUS, ENSEMBLE_TREMOLO_SET, range(1, 10), gs1_ensemble),
         CONTROL_DELAY: (DELAY, CONTROL_DELAY_SET, (1, 2, 3, 4, *range(6, 12)), control_delay),
         # from effects 0.7.0 (TYPES_070)
         EARLY_REFLECTION: (REVERB, EARLY_SET, (*range(1, 8), *range(10, 14)), early_reflection),
         UNI_COMP_DOWN: (DYNAMICS, UNI_DOWN_SET, (*range(1, 16), 17), uni_comp(False)),
         UNI_COMP_UP: (DYNAMICS, UNI_UP_SET, range(1, 18), uni_comp(True)),
         PARALLEL_COMP: (DYNAMICS, PARALLEL_SET, range(1, 6), parallel_comp),
         MS_EQ_COMPRESSOR: (DYNAMICS, MID_SIDE_SET, range(1, 25), ms_eq_compressor),
         NOISE_GATE_COMP_EQ: (DYNAMICS, CHANNEL_STRIP_SET, (*range(1, 10), *range(11, 17)), noise_gate_comp_eq),
         VCM_MINI_FILTER: (EQ, MINI_FILTER_SET, (1, 2, 4, 5, 9, 10, 11), mini_filter),
         VCM_AUTO_WAH: (EQ, AUTO_WAH_SET, range(1, 9), vcm_wah(VCM_AUTO_WAH)),
         VCM_TOUCH_WAH: (EQ, TOUCH_WAH_SET, (*range(1, 9), 11), vcm_wah(VCM_TOUCH_WAH)),
         VCM_PEDAL_WAH: (EQ, PEDAL_WAH_SET, range(1, 9), vcm_wah(VCM_PEDAL_WAH)),
         DYNAMIC_FILTER: (EQ, DYNAMIC_FILTER_SET, (*range(1, 11), *range(12, 17)), dynamic_filter),
         TALKING_MODULATOR: (EQ, TALKING_SET, range(1, 5), talking_modulator),
         ISOLATOR: (EQ, ISOLATOR_SET, range(1, 8), isolator),
         STEREOPHONIC_OPTIMIZER: (EQ, OPTIMIZER_SET, range(1, 17), stereophonic_optimizer),
         PRESENCE: (EQ, PRESENCE_SET, range(1, 4), presence),
         AMP_SIMULATOR_2: (AMP_CHAIN_PLUGIN, AMP_SIMULATOR_2_SET, (1, 2, 3, 4, 10), amp_simulator_2),
         COMP_DISTORTION: (AMP_CHAIN_PLUGIN, COMP_DISTORTION_SET, (*range(1, 6), *range(7, 16)), comp_distortion),
         US_HIGH_GAIN: (AMP_CHAIN_PLUGIN, HIGH_GAIN_SET, (1, 2, *range(4, 10), 11, 12, 13), us_high_gain),
         BRITISH_LEGEND: (AMP_CHAIN_PLUGIN, LEAD_STACK_SET, (1, 2, *range(4, 10), 11, 12, 13), british_legend),
         NOISY: (AMP_CHAIN_PLUGIN, NOISY_SET, range(1, 14), noisy),
         DIGITAL_TURNTABLE: (AMP_CHAIN_PLUGIN, TURNTABLE_SET, (*range(1, 10), 11, 12), digital_turntable),
         BIT_CRUSHER: (AMP_CHAIN_PLUGIN, BIT_CRUSHER_SET, range(1, 12), bit_crusher),
         WAVE_FOLDER: (AMP_CHAIN_PLUGIN, WAVE_FOLDER_SET, (*range(1, 6), *range(9, 17)), wave_folder),
         VCM_MINI_BOOSTER: (AMP_CHAIN_PLUGIN, BOOSTER_SET, (*range(1, 6), 9, 11), mini_booster),
         RING_MODULATOR: (TREMOLO_ROTARY, RING_SET, (*range(1, 8), 10, *range(12, 17)), ring_modulator),
         DYNAMIC_RING_MODULATOR: (TREMOLO_ROTARY, DYNAMIC_RING_SET, (*range(1, 11), *range(12, 17)), dynamic_ring_modulator),
         CS_RING_MODULATOR: (TREMOLO_ROTARY, CS_RING_SET, (*range(1, 10), 11, 12, 13), cs_ring_modulator),
         AUTO_SYNTH: (TREMOLO_ROTARY, AUTO_SYNTH_SET, range(1, 17), auto_synth),
         SPIRALIZER_P: (TREMOLO_ROTARY, SPIRAL_SET, (*range(1, 11), 16), spiralizer(False)),
         TEMPO_SPIRALIZER_P: (TREMOLO_ROTARY, TEMPO_SPIRAL_SET, (*range(1, 11), 15, 16), spiralizer(True)),
         SPIRALIZER_F: (TREMOLO_ROTARY, SPIRAL_SET, (*range(1, 11), 16), spiralizer(False)),
         TEMPO_SPIRALIZER_F: (TREMOLO_ROTARY, TEMPO_SPIRAL_SET, (*range(1, 11), 15, 16), spiralizer(True)),
         CONTROL_FLANGER: (CHORUS, CONTROL_FLANGER_SET, range(1, 8), control_flanger),
         CONTROL_PHASER: (CHORUS, CONTROL_PHASER_SET, range(1, 9), control_phaser),
         SLICE: (TREMOLO_ROTARY, SLICE_SET, (*range(1, 12), *range(13, 17)), slice_),
         VINYL_BREAK: (DELAY, VINYL_BREAK_SET, (1, 2, 3, 10, 11), vinyl_break),
         **{t: (DELAY, BEAT_REPEAT_SET, range(1, 22), beat_repeat(t)) for t in BEAT_REPEATS},
         REV_X_HALL: (REVERB, HALL_A, range(1, 10), rev_x_hall),
         REVERB_01_02: (REVERB, HALL_B, (1, 2, 3, 4, 5, 10, 11, 12, 13, 14), tank_reverb),
         REVERB_01_30: (REVERB, STAGE_A, (1, 2, 3, 4, 5, 10, 11, 12, 13, 14), tank_reverb),
         REVERB_01_01: (REVERB, HALL_C, (1, 2, 3, 4, 5, 10, 11, 12, 13, 14), tank_reverb),
         REVERB_01_03: (REVERB, HD_HALL, (1, 2, 3, 4, 6, 13, 14, 15, 16), hd_reverb(4)),
         REVERB_01_13: (REVERB, HD_ROOM, (1, 2, 3, 4, 6, 13, 14, 15, 16), hd_reverb(4)),
         REVERB_01_21: (REVERB, HD_PLATE, (1, 2, 3, 4, 6, 13, 14, 15, 16), hd_reverb(2)),
         # from effects 0.6.0 as well; parameter 10 is read where the block has a Dry/Wet
         REV_X_ROOM: (REVERB, REV_X_ROOM_SET, range(1, 10), rev_x_room),
         R3_ROOM: (REVERB, ROOM_SET, (*range(1, 6), *range(11, 16)), comb_room),
         SPX_ROOM: (REVERB, ROOM_SET, (*range(1, 6), *range(10, 16)), comb_room),
         R3_PLATE: (REVERB, R3_PLATE_SET, (*range(1, 6), *range(11, 16)), comb_room),
         SPACE_SIMULATOR: (REVERB, SPACE_SET, (*range(1, 10), *range(11, 17)), space_simulator),
         GATED_REVERB: (REVERB, GATED_SET, (*range(1, 8), *range(10, 14)), burst_reverb),
         REVERSE_REVERB: (REVERB, REVERSE_SET, (*range(1, 8), *range(10, 14)), burst_reverb),
         SHIMMER_REVERB: (REVERB, SHIMMER_SET, (*range(1, 10), *range(11, 25)), shimmer),
         DAMPER_RESONANCE: (REVERB, DAMPER_SET, (10, 16), damper_resonance)}
# Types built before effects 0.6.0 that read more from it on
BUILT_060 = {REVERB_01_02: (REVERB, HALL_B, (*BUILT[REVERB_01_02][2], 15), spx_hall)}


MULTI_FX_FULL = (AMP_CHAIN_PLUGIN, MULTI_FX_SET, (*range(1, 10), *range(11, 17)), multi_fx)  # AMP_CHAIN's from effects 0.7.0


def built(t, type_models=()):
    """BUILT's entry of type `t`, as the effects plugins have it given `type_models` (>= 0.6.0)."""
    if t == AMP_CHAIN and t in type_models:
        return MULTI_FX_FULL
    return BUILT_060[t] if type_models and t in BUILT_060 else BUILT[t]


TANK_REVERBS = (REVERB_01_02, REVERB_01_30, REVERB_01_01)
DELAYS = (CROSS_DELAY, TEMPO_CROSS_DELAY, TEMPO_DELAY_STEREO, TEMPO_DELAY_MONO, DELAY_LR, DELAY_LCR)
ANALOG_DELAYS = (ANALOG_DELAY_RETRO, ANALOG_DELAY_MODERN)
# The blocks each reverb without a Mode can be in on the instrument, the one it was measured in first
REVERB_USES = {REV_X_ROOM: ("Reverb",), R3_ROOM: ("Reverb",), SPX_ROOM: ("Reverb", "Variation", "Insertion"), R3_PLATE: ("Reverb",),
               SPACE_SIMULATOR: ("Reverb",), GATED_REVERB: ("Insertion", "Variation"), REVERSE_REVERB: ("Insertion", "Variation"),
               SHIMMER_REVERB: ("Reverb",), DAMPER_RESONANCE: ("Insertion", "Variation"), EARLY_REFLECTION: ("Insertion", "Variation")}


def build(sec, b, prefix, t, rotary_ab=False, mode_models=False, type_models=(), exact=()):
    """A built type's state from its block's parameters (the block is finished here). `exact`: exact_types."""
    if rotary_ab and t == ROTARY_SPEAKER_1:
        for n in (*range(1, 10), *range(11, 17)):
            b[f"{prefix} Parameter {n}"]
        raw = [b.peek(f"{prefix} Parameter {n}") for n in range(1, 17)]
        values, out = rotary_speaker_1(raw)
        _clamped(sec, b.label, out)
        for idx, name in ((11, "Low Gain"), (13, "High Gain")):
            if raw[idx] != 64:
                add(sec, APPROXIMATED, b.label, f"{prefix} Parameter {idx + 1}",
                    f"EQ {name}: {ROTARY} has no built-in 2-band shelf EQ", raw[idx])
        b.finish("unused by this type")
        return rotary_state(values, ROTARY_MODEL_IDS[ROTARY_SPEAKER_1][1])
    if rotary_ab and t == ROTARY_SPEAKER_2:
        for n in (*range(1, 9), *range(11, 19)):
            b[f"{prefix} Parameter {n}"]
        raw = [b.peek(f"{prefix} Parameter {n}") for n in range(1, 19)]
        values, out = rotary_speaker_2(raw)
        _clamped(sec, b.label, out)
        b.finish("unused by this type")
        return rotary_state(values, ROTARY_MODEL_IDS[ROTARY_SPEAKER_2][1])
    plugin, mode, read, fn = built(t, type_models)
    for n in read:
        b[f"{prefix} Parameter {n}"]
    raw = [b.peek(f"{prefix} Parameter {n}") for n in range(1, max(16, *read) + 1)]
    if prefix == "Variation" and t in (*DELAYS, *ANALOG_DELAYS, CONTROL_DELAY) and raw[9] == 0:
        # measured on DELAYS: a stored Dry/Wet of 0 plays as wet only, like 127 (the printed range starts at 1)
        raw[9] = 127
    if prefix == "Variation" and t in CHORUS_FAMILY:
        raw[9] = 127  # measured: the family plays wet only on the Variation bus, whatever is stored
    if prefix == "Variation" and t in (VCM_FLANGER, CLASSIC_FLANGER, TEMPO_FLANGER, LO_FI, PITCH_CHANGE, AMP_SIMULATOR_1,
                                      CONTROL_FILTER, TECH_MODULATION, COMP_DISTORTION_DELAY, TEMPO_PHASER, DYNAMIC_PHASER, DYNAMIC_FLANGER,
                                      UNI_COMP_DOWN, UNI_COMP_UP, DYNAMIC_FILTER, VCM_MINI_FILTER, AMP_SIMULATOR_2, COMP_DISTORTION, NOISY,
                                      BIT_CRUSHER, WAVE_FOLDER, RING_MODULATOR, DYNAMIC_RING_MODULATOR, *SPIRALIZERS, CONTROL_FLANGER,
                                      SLICE, VINYL_BREAK, *BEAT_REPEATS):
        # taken as the chorus family's, not measured: nearly every factory one stores 0 (the Amp Simulators, Comp Distortion, Noisy,
        # Control Flanger and Tempo Spiralizer P have none there)
        raw[6 if t in (VCM_FLANGER, CONTROL_FLANGER) else 9] = 127
    if prefix == "Variation" and t in (UNI_COMP_DOWN, UNI_COMP_UP):
        raw[14] = 1  # the Data List: the Clipper Source is fixed to Wet there
    if prefix in ("Reverb", "Variation") and t in (*TANK_REVERBS, *REVERB_USES):
        raw[9] = 127  # a bus is fully wet; on the system Reverb block parameter 10 is not a dry/wet
    values, out = fn(raw)
    _clamped(sec, b.label, out)
    if t == CHORUS_A and raw[2] and t not in exact:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 3", "the PM depth law is a fit within one sample of the "
            "reference's swing (the effects fork's known difference 56)", raw[2])
    model = VARIATION_MODELS.get(t) if prefix == "Variation" and t in exact and (t in type_models or t not in TYPE_MODELS) else None
    if t == CLASSIC_COMPRESSOR and prefix == "Variation" and not model:
        add(sec, APPROXIMATED, b.label, "Variation Type", "Compressor A on the Variation bus is not measured (the effects "
            "fork's known difference 77)", t)
    if t == SPX_ROOM and prefix != "Reverb":
        add(sec, APPROXIMATED, b.label, f"{prefix} Type", "SPX Room as it sounds on the Reverb bus: " + (
            "as an insertion the reference's is another version, with one summed input and the same signal on both outputs"
            if prefix != "Variation" else "it is not measured as the Variation"), t)
    elif t in TYPE_MODELS and not model and not prefix.startswith(REVERB_USES.get(t, ("Insertion",))[0]):
        add(sec, APPROXIMATED, b.label, f"{prefix} Type", f"{display_name(t)} is measured as an insertion only, not as the {prefix}", t)
    if t == JAZZ_COMBO and raw[2] > 25:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 3", "above 2.5 the distortion is a likeness: the third harmonic is "
            "strong and the even ones are missing", raw[2])
    full = t == AMP_CHAIN and t in type_models
    for n, there, said in MULTI_FX_LIKENESSES if full else LIKENESSES.get(t, ()):
        if there(raw):
            add(sec, APPROXIMATED, b.label, f"{prefix} Parameter {n}", said, raw[n - 1])
    if t in ANALOG_DELAYS:
        add(sec, APPROXIMATED, b.label, f"{prefix} Type", "the repeats are a fit: their level depends on the signal's in the "
            "reference, which the model does not have", t)
    if t == VCM_FLANGER and raw[3] > 113 and raw[1] + 0.8 * raw[2] * (1 - raw[1] / 127) > 64:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 4", "the feedback is held just below ringing where the sweep goes above "
            "64: the reference's was not measured there", raw[3])
    if t == CLASSIC_FLANGER and raw[2] == 2:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 3", "the random wave has the reference's rate and reach, not its "
            "distribution", raw[2])
    if t in (TEMPO_FLANGER, TEMPO_PHASER) and raw[4]:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 5", "the LFO Phase Reset has no target: the plugin's LFO runs free", raw[4])
    if t == CONTROL_DELAY and raw[10]:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 11", "the Scratch type has no target: the delay plays as Normal", raw[10])
    if t == LO_FI and raw[3] <= 22:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 4", "the reference's low-pass strays from its printed frequency at 250 Hz "
            "and below; the model keeps it", raw[3])
    if t == LO_FI and raw[2] >= 24:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 3", "from +18 dB a loud signal clips a little differently from the "
            "reference", raw[2])
    if t == REV_X_ROOM and (raw[0] >= 47 or raw[5] in (4, 13)):
        add(sec, APPROXIMATED, b.label, f"{prefix} Type", "REV-X Room is further from the reference at reverb times from 5 s and at "
            "room sizes 4 and 13", t)
    if t == REVERSE_REVERB and raw[0]:
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 1", "in Type B some echoes are a sample off at some room sizes", raw[0])
    if t == DAMPER_RESONANCE and prefix == "Variation":
        add(sec, APPROXIMATED, b.label, "Variation Parameter 16", "the sustain pedal does not reach it: whose pedal moves it as the "
            "Variation is not measured", raw[15])
    if type_models and t == REVERB_01_02 and raw[14] != 64 and not prefix.startswith("Insertion"):
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 15", "the feedback is measured as an insertion's: " + (
            "on the Reverb bus the reference's is 3 % smaller" if prefix == "Reverb" else f"not as the {prefix}"), raw[14])
    if t == SHIMMER_REVERB:
        add(sec, APPROXIMATED, b.label, f"{prefix} Type", "Shimmer Reverb is matched by levels, decay and pitch only: its late tail is "
            "a network of the plugin's own", t)
    if t in TANK_REVERBS and prefix.startswith("Insertion"):
        add(sec, APPROXIMATED, b.label, f"{prefix} Parameter 10", "the Dry/Wet is carried with the delays' law, not measured "
            "on these reverb types (the effects fork's Mix)", raw[9])
    b.finish("unused by this type")
    return state(plugin, mode, values, mode_models=mode_models, model=model or (TYPE_MODELS[t] if t in type_models else None))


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
# {plugin ID: {parameter ID: (min, max, stepped)}} of the Types without a Mode, as oscairn/effects plugin/src/tables.rs has them:
# effect_params.json is from an older build (drop this once it is imported from 0.6.0)
_BAND = ((1.0, 200.0, False), (-54.0, -6.0, False), (1.0, 20.0, False), (-90.0, 18.0, False))
_KNOB = (0.0, 10.0, False)
_MS, _BAL, _TEN, _HPF, _LPF = (0.1, 200.0, False), (-63.0, 63.0, True), (0.0, 10.0, True), (20.0, 8000.0, False), (1000.0, 20000.0, False)
_CAB = ((0.0, 10.0, True), (0.0, 2.0, True), (0.0, 1.0, True), (0.0, 127.0, True))
_DAMP = (0.1, 1.0, False)
_RAW = (0.0, 127.0, True)
_EQ3 = ((32.0, 2000.0, False), (-12.0, 12.0, False), (500.0, 16000.0, False), (-12.0, 12.0, False), (100.0, 10000.0, False),
        (-12.0, 12.0, False), (0.1, 12.0, False))
_ROOM = ((0.3, 30.0, False), _TEN, _MS, _HPF, _LPF, _MS, (0.0, 4.0, True), _BAL, _DAMP, _BAL, _BAL)
_UNIT = (0.0, 1.0, False)
_PHASER = ((0.1, 10.0, False), _RAW, _RAW, _RAW)
_WAH = (_RAW, _RAW, (-12.0, 12.0, False), (0.0, 1.0, True), (0.0, 3.0, True), (0.0, 40.0, False), (-20.0, 10.0, False))
_BURST = ((0.0, 1.0, True), (0.1, 20.0, False), _TEN, _MS, _BAL, _HPF, _LPF, _TEN, (0.0, 3.0, True), _DAMP, _BAL)
_UNI = ((-60.0, 0.0, False), (0.0, 8.0, True), (0.01, 80.0, False), (6.25, 999.0, False), (1.0, 500.0, False), (0.0, 1.0, True),
        (0.1, 10.0, False), (11.89, 17780.0, False), (-30.0, 30.0, False), _BAL, (-20.0, 40.0, False))
_UNI_END = ((0.0, 80.35, False), (0.0, 100.0, True), (0.0, 1.0, True))
_MS_COMP = ((-60.0, 0.0, False), (0.0, 100.0, True), (-20.0, 20.0, False))
_MS_EQ = tuple(r for hz in ((16.0, 10000.0, False), (400.0, 16000.0, False)) for r in (hz, (-18.0, 18.0, False), (0.0, 16.0, False)))
_GATE = ((1.0, 200.0, False), (10.0, 3000.0, False))
_PERCENT, _CRUSH_HZ = (0.0, 100.0, False), (758.3, 44100.0, False)
_WHOLE, _SWITCH, _WAVES, _BOTH = (0.0, 100.0, True), (0.0, 1.0, True), (0.0, 3.0, True), (-100.0, 100.0, False)
_SPIRAL = (_RAW, _RAW, (0.0, 2.0, True), (1.0, 12.0, True), (0.0, 2.0, True), _SWITCH, (1.0, 62.0, True), (0.0, 14.0, True), _BAL)
for _plugin, _set, _ranges in (
        (DYNAMICS, MULTIBAND_SET, _BAND * 3 + ((16.0, 20000.0, False),) * 2 + ((10.0, 3000.0, False),)),
        (AMP_CHAIN_PLUGIN, CLEAN_COMBO_SET, (_KNOB,) * 7 + ((0.0, 10.0, True), (0.0, 2.0, True), (0.0, 1.0, True), (0.0, 2.0, True),
                                                            _KNOB, _KNOB, (0.0, 127.0, True))),
        (DELAY, ANALOG_DELAY_SET, ((25.0, 1000.0, False), (0.0, 127.0, True), (0.0, 127.0, True), (0.0, 4.0, True), (-63.0, 63.0, True))),
        (CHORUS, VCM_FLANGER_SET, ((0.04, 10.0, False), _RAW, _RAW, _RAW, (1.0, 3.0, True), _RAW, _RAW)),
        (CHORUS, CLASSIC_FLANGER_SET, ((0.0, 39.71, False), _RAW, (0.0, 2.0, True), (-180.0, 180.0, False), (0.09, 36.21, False),
                                       (-100.0, 100.0, True), _DAMP, _TEN, *_EQ3, _BAL)),
        (CHORUS, TEMPO_FLANGER_SET, ((5.0, 29.0, True), _RAW, (-180.0, 180.0, True), (0.0, 50.0, False), _BAL, *_EQ3, _BAL)),
        (CHORUS, PHASER_STEREO_SET, _PHASER + ((0.0, 3.0, True), (1.0, 2.0, True), _RAW, _RAW)),
        (CHORUS, PHASER_MONO_SET, _PHASER + ((0.0, 5.0, True), (1.0, 3.0, True), _RAW)),
        (CHORUS, PITCH_SHIFTER_SET, ((-24.0, 24.0, True), (-50.0, 50.0, True), (0.1, 400.0, False), _BAL) * 2 + (_BAL, _RAW) * 2 + (_BAL,)),
        (AMP_CHAIN_PLUGIN, LO_FI_SET, ((344.53125, 44100.0, False), (1.0, 127.0, True), (-6.0, 36.0, False), (63.0, 20000.0, False),
                                       (0.0, 5.0, True), (1.0, 12.0, False), (0.0, 6.0, True), (0.0, 1.0, True), _BAL, (0.0, 1.0, True))),
        (AMP_CHAIN_PLUGIN, ENHANCER_SET, ((500.0, 16000.0, False), _RAW, _RAW)),
        (AMP_CHAIN_PLUGIN, SCOOPED_COMBO_SET, ((0.0, 1.0, True),) + (_KNOB,) * 8 + _CAB),
        (AMP_CHAIN_PLUGIN, TWO_CHANNEL_COMBO_SET, ((0.0, 1.0, True),) + (_KNOB,) * 5 + _CAB),
        (AMP_CHAIN_PLUGIN, LEAD_STACK_SET, ((0.0, 2.0, True), _KNOB, (0.0, 2.0, True)) + (_KNOB,) * 5 + _CAB),
        (AMP_CHAIN_PLUGIN, STEREO_PREAMP_SET, ((0.0, 1.0, True), _KNOB, _KNOB, (1.0, 7.0, True), _KNOB, (0.0, 8.0, True), _KNOB, _KNOB,
                                               (0.0, 12.0, True), _RAW)),
        (AMP_CHAIN_PLUGIN, AMP_SIMULATOR_SET, ((0.0, 100.0, False), (0.0, 4.0, True), (0.0, 5.0, True), (-10.0, 10.0, True),
                                               (0.0, 100.0, False), _BAL)),
        (AMP_CHAIN_PLUGIN, DISTORTION_DELAY_SET, ((0.0, 100.0, False), (0.0, 4.0, True), (0.0, 5.0, True), (-10.0, 10.0, True),
                                                  (0.0, 100.0, False), (-48.0, -6.0, False)) + ((0.1, 1638.3, False),) * 3 + (
                                                      _BAL, _DAMP, _RAW, _BAL)),
        (EQ, CONTROL_FILTER_SET, ((0.0, 4.0, True), _RAW, _RAW, (-12.0, 12.0, False), _BAL)),
        (CHORUS, TECH_MODULATION_SET, (_RAW, _RAW, (-12.0, 12.0, False), _BAL, _HPF, _LPF, (1.0, 12.0, False), (0.1, 740.0, False),
                                       (0.0, 884.0, True), _BAL, _BAL, _DAMP, (-0.9, 0.9, False), _BAL)),
        (CHORUS, TEMPO_PHASER_SET, ((5.0, 29.0, True), _RAW, _RAW, _BAL, (4.0, 22.0, True), (0.0, 1.0, True), *_EQ3[:4], _BAL)),
        (CHORUS, DYNAMIC_SET, (_RAW, _RAW, _BAL, (0.3, 227.0, False), (2.6, 2171.0, False), _RAW, (0.0, 1.0, True), _RAW, (4.0, 6.0, True),
                               (0.0, 50.0, False), *_EQ3[:4], _BAL)),
        (CHORUS, ENSEMBLE_TREMOLO_SET, ((0.0, 200.0, True), (0.1, 20.0, False)) + ((0.0, 100.0, True),) * 3 + ((0.0, 1.0, True),) * 2 + (
            (0.0, 100.0, True), (0.1, 20.0, False))),
        (DELAY, CONTROL_DELAY_SET, ((0.1, 1486.0, False), (1.0, 48.0, True), _BAL, _DAMP, _BAL, *_EQ3[:4])),
        (DYNAMICS, UNI_DOWN_SET, (*_UNI, (-20.0, 40.0, False), *_UNI_END)),
        (DYNAMICS, UNI_UP_SET, (*_UNI, (-20.0, 20.0, False), *_UNI_END, (0.0, 12.0, False))),
        (DYNAMICS, PARALLEL_SET, ((0.0, 4.0, True),) + ((0.0, 100.0, True),) * 2 + ((-18.0, 18.0, False),) * 2),
        (DYNAMICS, MID_SIDE_SET, ((-100.0, 100.0, True), (-62.5, 24.0, False), (-62.5, 24.0, False), _TEN, (0.0, 12.0, True), *_MS_COMP * 2,
                                  (0.0, 7.0, True), *_MS_EQ * 2)),
        (DYNAMICS, CHANNEL_STRIP_SET, (*_GATE, (-73.0, -30.0, False), *_GATE, (-48.0, -6.0, False), (1.0, 20.0, False), (-90.0, 0.0, False),
                                       *_EQ3[:2], *_EQ3[4:], *_EQ3[2:4])),
        (EQ, MINI_FILTER_SET, ((0.0, 100.0, False), (0.0, 1.0, False), (0.0, 1.0, True), (0.0, 2.0, True), (-36.0, 24.0, False),
                               (-40.0, 20.0, False), _BAL)),
        (EQ, AUTO_WAH_SET, ((0.1, 20.0, False), *_WAH)), (EQ, TOUCH_WAH_SET, (_RAW, *_WAH, (-5.0, 5.0, True))),
        (EQ, PEDAL_WAH_SET, (_RAW, *_WAH)),
        (EQ, DYNAMIC_FILTER_SET, ((0.0, 5.0, True), _RAW, _RAW, _RAW, (0.3, 227.0, False), (2.6, 2171.0, False), _RAW, (0.0, 1.0, True), _RAW,
                                  *_EQ3[:4], _BAL)),
        (EQ, TALKING_SET, ((0.0, 4.0, True), (1.0, 62.0, True), _RAW, _RAW)),
        (EQ, ISOLATOR_SET, ((-64.0, 63.0, True),) * 3 + ((0.0, 1.0, True),) * 3),
        (EQ, OPTIMIZER_SET, ((-14.0, 6.0, False),) * 10 + ((0.0, 1.0, False),) * 5),
        (EQ, PRESENCE_SET, ((0.0, 100.0, True),) * 2 + ((-6.0, 6.0, False),)),
        (AMP_CHAIN_PLUGIN, AMP_SIMULATOR_2_SET, (_PERCENT, (0.0, 6.0, True), _LPF, _PERCENT, _BAL)),
        (AMP_CHAIN_PLUGIN, COMP_DISTORTION_SET, (_PERCENT, _RAW, (-48.0, -6.0, False), (1.0, 20.0, False), (1.0, 40.0, False), (10.0, 680.0, False),
                                                 *_EQ3[:2], *_EQ3[4:], _LPF, _PERCENT, _BAL)),
        (AMP_CHAIN_PLUGIN, BIT_CRUSHER_SET, (_CRUSH_HZ, (1.0, 16.0, True), (0.0, 1.0, True), (-19.5, 12.0, False), (0.0, 1.0, True), _CRUSH_HZ,
                                             (1.0, 16.0, True), (-1.0, 1.0, False), (-1.0, 1.0, False), (-19.5, 12.0, False), _BAL)),
        (AMP_CHAIN_PLUGIN, WAVE_FOLDER_SET, (_PERCENT, (0.0, 1.0, True), (0.01, 1400.0, False), _PERCENT, (-50.0, 50.0, True), _PERCENT,
                                             (0.0, 15.0, True), (0.0, 9.0, True), _PERCENT, (-40.0, 20.0, False), (-40.0, 20.0, False), _PERCENT)),
        (AMP_CHAIN_PLUGIN, NOISY_SET, (_PERCENT, *_EQ3[4:6], (1.0, 12.0, False), _LPF, (1.0, 12.0, False), (0.0, 317.62, False),
                                       (0.0, 10.0, False), _BAL, _BAL, (0.0, 39.7025, False), _PERCENT, _BAL)),
        (AMP_CHAIN_PLUGIN, TURNTABLE_SET, ((0.0, 5.0, True), _PERCENT, (0.0, 6.0, True), (0.0, 39.7025, False), _PERCENT, _PERCENT, _LPF,
                                           (1.0, 12.0, False), _PERCENT, _PERCENT, _LPF)),
        (AMP_CHAIN_PLUGIN, BOOSTER_SET, ((20.0, 20000.0, False), _PERCENT, (0.0, 20.0, False), (0.0, 1.0, True), (0.0, 2.0, True),
                                         (-36.0, 24.0, False), (-40.0, 20.0, False))),
        (AMP_CHAIN_PLUGIN, HIGH_GAIN_SET, ((0.0, 5.0, True),) + (_KNOB,) * 6 + _CAB),
        (AMP_CHAIN_PLUGIN, MULTI_FX_SET, (_KNOB, (0.0, 1.0, True), _PERCENT, (0.0, 2.0, True), (0.05, 20.0, False), (0.0, 7.0, True), _KNOB,
                                          (0.0, 8.0, True), _KNOB, _KNOB, (0.0, 12.0, True), (0.0, 10.0, True), _RAW, _RAW, _RAW)),
        (TREMOLO_ROTARY, RING_SET, ((-118.0, 58.0, False), _SWITCH, _RAW, (0.0, 39.7, False), _HPF, _LPF, *_EQ3[:4], _BAL)),
        (TREMOLO_ROTARY, DYNAMIC_RING_SET, (_RAW, _RAW, _HPF, _LPF, (0.3, 227.0, False), (2.6, 2171.0, False), _RAW, _SWITCH, _RAW, *_EQ3[:4],
                                            _BAL)),
        (TREMOLO_ROTARY, CS_RING_SET, (_WHOLE, _WHOLE, _BOTH, (0.2, 2000.0, False), _WHOLE, _BOTH, _BOTH, _WHOLE, (-24.0, 6.0, False),
                                       _SWITCH, _SWITCH, _SWITCH)),
        (TREMOLO_ROTARY, AUTO_SYNTH_SET, (_RAW, _WAVES, _RAW, _BAL, _HPF, _LPF, (0.1, 370.0, False), (0.0, 884.0, True), _RAW, _RAW, _BAL, _BAL,
                                          _RAW, _WAVES, _RAW, _SWITCH)),
        (TREMOLO_ROTARY, SPIRAL_SET, ((-39.7, 39.7, False), *_SPIRAL)),
        (TREMOLO_ROTARY, TEMPO_SPIRAL_SET, ((0.0, 19.0, True), *_SPIRAL, _SWITCH)),
        (CHORUS, CONTROL_FLANGER_SET, (_RAW,) * 4 + ((1.0, 3.0, True), _RAW, _RAW)),
        (CHORUS, CONTROL_PHASER_SET, (_RAW,) * 4 + (_WAVES, (1.0, 2.0, True), _RAW, _RAW)),
        (TREMOLO_ROTARY, SLICE_SET, ((5.0, 11.0, True), _WHOLE, _RAW, (0.0, 4.0, True), _RAW, (0.0, 15.0, True), (0.0, 9.0, True), _BAL, _RAW,
                                     *_EQ3[:4], _BAL)),
        (DELAY, BEAT_REPEAT_SET, (_SWITCH, _RAW, (0.0, 4.0, True), _WHOLE, _WHOLE, _WHOLE, (-1.0, 1.0, False), _BAL, _BAL, _SWITCH, _SWITCH,
                                  (0.0, 2.0, True), _SWITCH, _WHOLE, _WHOLE, _WHOLE, (0.0, 2.0, True), (14.1, 21100.0, False),
                                  (0.0, 12.7, False), _BAL, (-19.5, 12.0, False))),
        (DELAY, VINYL_BREAK_SET, (_SWITCH, (0.0, 4.0, True), (-30.0, 30.0, False), _BAL, (-19.5, 12.0, False))),
        (REVERB, ROOM_SET, _ROOM),
        (REVERB, GATED_SET, _BURST), (REVERB, REVERSE_SET, _BURST), (REVERB, EARLY_SET, ((0.0, 5.0, True), *_BURST[1:])),
        (REVERB, DAMPER_SET, ((0.0, 127.0, False), _BAL)),
        # and those of the Reverb block, which common boxes reach
        *((REVERB, _hd, ((0.3, 30.0, False), (0.0, 2.0 if _hd == HD_PLATE else 4.0, True), _MS, (1000.0, 20000.0, False), _UNIT, (22.0, 1000.0, False),
                         (-12.0, 12.0, False), (500.0, 18000.0, False), (-12.0, 12.0, False))) for _hd in (HD_HALL, HD_ROOM, HD_PLATE)),
        (REVERB, REV_X_ROOM_SET, ((0.3, 10.0, False), _TEN, _MS, _HPF, _LPF, (0.0, 31.0, True), _DAMP, (0.1, 1.4, False), (0.0, 63.0, True))),
        (REVERB, R3_PLATE_SET, _ROOM), (REVERB, SPACE_SET, (*_ROOM, *((0.5, 30.2, False),) * 3, (0.0, 30.0, True), _SWITCH)),
        (REVERB, SHIMMER_SET, ((-60.5, 0.0, False), (0.0, 0.99, False), (-24.0, 24.0, True), (-100.0, 100.0, True), (-24.0, 24.0, True),
                               (-100.0, 100.0, True), _UNIT, _UNIT, _UNIT, _BAL, (500.0, 20000.0, False), (20.0, 2000.0, False),
                               (0.0, 500.0, False), (0.1, 101.0, False), (0.1, 500.0, False), _UNIT, _TEN, _UNIT, _UNIT, _UNIT, _UNIT,
                               (0.01, 5470.0, False), (0.0, 6.0, True), _SWITCH))):
    PARAMS[_plugin].update({_set << 8 | _i: _r for _i, _r in enumerate(_ranges)})
PARAMS[REVERB][HALL_B << 8 | 10] = _BAL  # SPX Hall's Feedback, from 0.6.0 as well
_PROBES = (*range(128), 1000, 16383)  # every 7-bit value (the option values too) and the delay times


def plugin_param(t, n, raw, type_models=()):
    """(plugin parameter index, its values) Parameter n (1-based) of built type t moves, by the type's own mapping:
    the one value that changes as Parameter n does; None when none or several do (plugin_params has them all)."""
    moved, values = plugin_params(t, n, raw, type_models)
    return (moved[0], values) if len(moved) == 1 else None


def plugin_params(t, n, raw, type_models=()):
    """(the plugin parameter indices Parameter n (1-based) of built type t moves, the type's values)."""
    _, _, read, fn = built(t, type_models)
    values = fn(raw)[0]
    if n not in read:
        return [], values
    moved = set()
    for v in _PROBES + (raw[n - 1] - 1, raw[n - 1] + 1):
        r = list(raw)
        r[n - 1] = v
        try:
            moved |= {i for i, (a, b) in enumerate(zip(values, fn(r)[0])) if a != b}
        except (KeyError, IndexError, ValueError, ArithmeticError):  # a value the type cannot take
            pass
    return sorted(moved), values


# org.oscairn.rotary parameter ranges (min, max, stepped) matching plugin/src/rotary.rs
ROTARY_PARAM_RANGES = {
    3: (0.0, 1.0, False), 4: (0.0, 1.0, False), 5: (0.2, 4.0, False), 6: (2.0, 14.0, False),
    7: (0.05, 40.0, False), 8: (0.05, 40.0, False), 9: (0.1, 2.0, False), 10: (0.5, 13.0, False),
    11: (0.05, 40.0, False), 12: (0.05, 40.0, False), 13: (200.0, 2000.0, False), 14: (0.0, 1.0, False),
    15: (0.0, 1.0, False), 16: (0.1, 3.0, False), 17: (0.0, 180.0, False), 18: (0.0, 1.0, False),
    19: (0.0, 1.0, False), 20: (-60.0, 12.0, False), 21: (0.0, 1.0, False), 24: (0.0, 1.0, True),
    25: (0.0, 1.0, True), 26: (-120.0, 0.0, False),
}
# Parameter number -> the plugin parameters it moves (the ramps and depths of both rotors, and the balance as the two levels)
RS1_ROTARY_BOX = {1: (9,), 2: (5,), 3: (10,), 4: (6,), 5: (11, 12), 6: (7, 8), 7: (14, 15), 8: (14, 15), 9: (3, 4), 15: (17,), 16: (24,)}
RS2_ROTARY_BOX = {1: (24,), 2: (21,), 3: (18,), 4: (3, 4), 5: (20,), 6: (17,), 7: (20,), 8: (14, 15), 11: (7,), 12: (8,), 13: (9,), 14: (5,),
                  15: (10,), 16: (6,), 17: (11,), 18: (12,)}


# The insertion types' parameters: number -> (least, greatest) raw value, as documented (the Effect Parameter List). A box's reach is their count.
_EQ_OUT = {13: (4, 40), 14: (52, 76), 15: (28, 58), 16: (52, 76)}
_EQ_LOW_HIGH = {6: (4, 40), 7: (52, 76), 8: (28, 58), 9: (52, 76)}
_EQ_MID = {11: (14, 54), 12: (52, 76), 13: (1, 120)}
_TIME, _FULL, _WET = (1, 16383), (0, 127), (1, 127)
_TANK = {1: (0, 69), 2: (0, 10), 3: (0, 63), 4: (0, 52), 5: (34, 60), 10: _WET, 11: (0, 63), 12: (0, 4), 13: _WET, 14: (1, 10)}
_TEMPO_DELAY = {1: (0, 19), 2: _WET, 3: (1, 10), 4: _WET, 5: _WET, 10: _WET, **_EQ_OUT}
_DYNAMIC = {**{n: _FULL for n in (1, 2, 4, 5, 6, 8, 12)}, 3: _WET, 7: (0, 1), 10: _WET, **_EQ_OUT}
_BANDS = {4 * b + n: span for b in range(3) for n, span in ((1, (0, 29)), (2, (73, 121)), (3, (0, 7)), (4, (0, 55)))}
_ANALOG_DELAY = {1: _FULL, 2: _FULL, 3: _FULL, 4: (0, 4), 10: _WET}
_BURST_RAW = {1: (0, 1), 2: _FULL, 3: (0, 10), 4: _FULL, 5: _WET, 6: (0, 52), 7: (34, 60), 10: _WET, 11: (0, 10), 12: (0, 3), 13: (1, 10)}
_UNI_RAW = {1: (0, 120), 2: (0, 8), 3: _FULL, 4: _FULL, 5: _FULL, 6: (0, 1), 7: (0, 126), 8: _FULL, 9: (0, 120), 10: _WET, 11: (0, 120),
            12: (0, 120), 13: _FULL, 14: (0, 100), 15: (0, 1), 17: _FULL}
_WAH_RAW = {1: _FULL, 2: _FULL, 3: _FULL, 4: (40, 88), 5: (0, 1), 6: (0, 3), 7: (0, 80), 8: (24, 84)}
_CABINET_RAW = {9: _FULL, 11: (0, 10), 12: (0, 2), 13: (0, 1)}
_SPIRAL_RAW = {1: (1, 255), 2: _FULL, 3: _FULL, 4: (0, 2), 5: (0, 11), 6: (0, 2), 7: (0, 1), 8: (1, 62), 9: (0, 14), 10: _WET, 16: (0, 1)}
_TEMPO_SPIRAL_RAW = {**_SPIRAL_RAW, 1: (0, 19), 15: (0, 1)}
_BEAT_REPEAT_RAW = {**{n: (0, 1) for n in (1, 3, 15, 20)}, **{n: (0, 100) for n in (4, 5, 6, 17, 18, 19)}, **{n: _WET for n in (7, 8, 9, 10, 14)},
                    11: (0, 2), 12: _FULL, 13: _FULL, 16: (0, 2), 21: (0, 4)}
RAW_RANGES = {
    VCM_EQ_501: {1: (12, 84), 2: (60, 300), 3: (0, 60), 4: (20, 124), 5: (0, 360), 6: (0, 60), 7: (20, 124), 8: (0, 360), 9: (0, 60),
                 10: (20, 124), 11: (0, 360), 12: (60, 124), 13: (60, 300), 14: (60, 300)},
    CROSS_DELAY: {1: _TIME, 2: _TIME, 3: _WET, 4: (0, 4), 5: (1, 10), 10: _WET, **_EQ_OUT},
    TEMPO_CROSS_DELAY: {1: (0, 19), 2: (0, 19), 3: _WET, 4: (0, 4), 5: (1, 10), 6: _WET, 10: _WET, **_EQ_OUT},
    TEMPO_DELAY_STEREO: _TEMPO_DELAY, TEMPO_DELAY_MONO: _TEMPO_DELAY,
    DELAY_LR: {1: _TIME, 2: _TIME, 3: _TIME, 4: _TIME, 5: _WET, 6: (1, 10), 10: _WET, **_EQ_OUT},
    DELAY_LCR: {1: _TIME, 2: _TIME, 3: _TIME, 4: _TIME, 5: _WET, 6: _FULL, 7: (1, 10), 10: _WET, **_EQ_OUT},
    ROTARY_SPEAKER_1: {1: (0, 63), 2: (0, 63), 3: (64, 127), 4: (64, 127), 5: _FULL, 6: _FULL, 7: _FULL, 8: _FULL, 9: _WET, 11: (4, 40),
                       12: (52, 76), 13: (28, 58), 14: (52, 76), 15: (0, 60), 16: (0, 1)},
    ROTARY_SPEAKER_2: {1: (0, 1), 2: (0, 100), 3: (0, 100), 4: _WET, 5: _FULL, 6: (0, 3), 7: (52, 76), 8: (0, 63), 11: (14, 127), 12: (14, 127),
                       13: _FULL, 14: _FULL, 15: _WET, 16: _WET, 17: (14, 127), 18: (14, 127)},
    AUTO_PAN: {1: _FULL, 2: _FULL, 3: _FULL, 4: (0, 5), 5: (0, 28), 15: (0, 1), **_EQ_LOW_HIGH, **_EQ_MID},
    TREMOLO: {1: _FULL, 2: _FULL, 3: _FULL, 14: (4, 124), 15: (0, 1), **_EQ_LOW_HIGH, **_EQ_MID},
    CHORUS_A: {1: _FULL, 3: _FULL, 4: _WET, 5: _FULL, 10: _WET, 15: (0, 1), **_EQ_LOW_HIGH, **_EQ_MID},
    CHORUS_B: {1: _FULL, 2: _FULL, 3: _WET, 4: _FULL, 10: _WET, 15: (0, 1), **_EQ_LOW_HIGH, **_EQ_MID},
    DUAL_MODULATOR: {1: _FULL, 2: _FULL, 3: _FULL, 4: _WET, 5: _FULL, 10: _WET, 15: (0, 1), **_EQ_LOW_HIGH, **_EQ_MID},
    CHORUS_C: {1: _FULL, 2: _FULL, 3: _FULL, 10: _WET, **_EQ_LOW_HIGH, **_EQ_MID},
    ENSEMBLE_DETUNE: {1: (14, 114), 2: _FULL, 3: _FULL, 4: (0, 63), 10: _WET, 11: (4, 40), 12: (52, 76), 13: (28, 58), 14: (52, 76)},
    AMP_CHAIN: {1: (0, 100), 2: (0, 7), 3: _FULL, 4: (0, 7), 5: (0, 100), 6: (0, 8), 7: (0, 100), 8: (0, 100), 9: _FULL, 11: (0, 12), 12: _FULL,
                13: (0, 4), 14: (0, 16), 15: _FULL, 16: _FULL},  # before effects 0.7.0 its options take no box (AMP_OPTIONS)
    VCM_COMPRESSOR_376: {1: (0, 200), 2: (0, 200), 3: (0, 4), 4: (0, 200), 5: (0, 200), 11: _FULL},
    CLASSIC_COMPRESSOR: {1: (0, 19), 2: (0, 15), 3: (79, 121), 4: (0, 7), 5: _FULL, 11: _FULL},
    MULTI_BAND_COMP: {**_BANDS, 13: (0, 124), 14: (0, 124), 15: (0, 23), 16: _FULL},
    JAZZ_COMBO: {**{n: (0, 100) for n in (*range(1, 8), 15, 16)}, 9: _FULL, 11: (0, 10), 12: (0, 2), 13: (0, 1), 14: (0, 2)},
    ANALOG_DELAY_RETRO: _ANALOG_DELAY, ANALOG_DELAY_MODERN: _ANALOG_DELAY,
    VCM_FLANGER: {1: (0, 235), 2: _FULL, 3: _FULL, 4: _FULL, 5: (0, 2), 6: _FULL, 7: _FULL},
    CLASSIC_FLANGER: {1: _FULL, 2: _FULL, 3: (0, 2), 4: (0, 139), 5: (0, 200), 10: _WET, 14: (0, 16), 15: (1, 10), 16: (0, 10),
                      **_EQ_LOW_HIGH, **_EQ_MID},
    TEMPO_FLANGER: {1: (5, 29), 2: _FULL, 3: _WET, 4: _FULL, 5: (0, 2), 10: _WET, 14: (4, 124), **_EQ_LOW_HIGH, **_EQ_MID},
    VCM_PHASER_MONO: {1: (0, 252), 2: _FULL, 3: _FULL, 4: _FULL, 5: (0, 5), 6: (0, 2), 7: _FULL},
    VCM_PHASER_STEREO: {1: (0, 252), 2: _FULL, 3: _FULL, 4: _FULL, 5: (0, 3), 6: (0, 1), 7: _FULL, 8: _FULL},
    PITCH_CHANGE: {**{n + v: span for v in (0, 4) for n, span in ((1, (40, 88)), (2, (14, 114)), (3, _FULL), (4, _WET))},
                   10: _WET, 11: _WET, 12: _FULL, 13: _WET, 14: _FULL},
    LO_FI: {1: _FULL, 2: _WET, 3: (0, 42), 4: (10, 60), 5: (0, 5), 6: (10, 120), 7: (0, 6), 8: (0, 1), 10: _WET, 15: (0, 1)},
    HARMONIC_ENHANCER: {1: (28, 58), 2: _FULL, 3: _FULL},
    US_COMBO: {1: (0, 1), **{n: (0, 100) for n in (*range(2, 9), 14)}, **_CABINET_RAW},
    BRITISH_COMBO: {1: (0, 1), **{n: (0, 100) for n in (2, 3, 4, 6, 7)}, **_CABINET_RAW},
    BRITISH_LEAD: {1: (0, 2), 3: (0, 2), **{n: (0, 100) for n in (2, *range(4, 9))}, **_CABINET_RAW},
    SMALL_STEREO: {1: (0, 1), 4: (1, 7), 6: (0, 8), **{n: (0, 100) for n in (2, 3, 5, 7, 8)}, 9: _FULL, 11: (0, 12)},
    AMP_SIMULATOR_1: {1: (0, 100), 2: (0, 4), 3: (0, 5), 4: (0, 20), 5: (0, 100), 10: _WET},
    COMP_DISTORTION_DELAY: {1: (0, 100), 2: (0, 4), 3: (0, 5), 4: (0, 20), 5: (0, 100), 6: _TIME, 7: _TIME, 8: _TIME, 9: _WET, 10: _WET,
                            11: _FULL, 12: (1, 10), 13: (79, 121)},
    CONTROL_FILTER: {1: (0, 4), 2: _FULL, 3: _FULL, 4: (52, 76), 10: _WET},
    TECH_MODULATION: {1: _FULL, 2: _FULL, 3: (52, 76), 4: _WET, 5: (0, 52), 6: (34, 60), 7: (10, 120), 8: (1, 7400), 9: (0, 884),
                      10: _WET, 11: _WET, 12: _WET, 13: (1, 10), 14: (1, 19)},
    TEMPO_PHASER: {1: (5, 29), 2: _FULL, 3: _FULL, 4: _WET, 5: (0, 2), 10: _WET, 11: (4, 22), 12: (0, 1), **_EQ_LOW_HIGH},
    DYNAMIC_PHASER: {**_DYNAMIC, 11: (4, 6)}, DYNAMIC_FLANGER: {**_DYNAMIC, 9: _FULL},
    GS1_ENSEMBLE: {1: (0, 200), 2: (1, 200), 3: (0, 100), 4: (0, 100), 5: (0, 100), 6: (0, 1), 7: (0, 1), 8: (0, 100), 9: (1, 200)},
    CONTROL_DELAY: {1: (1, 14860), 2: (1, 48), 3: _WET, 4: (1, 10), 10: _WET, 11: (0, 1), **_EQ_LOW_HIGH},
    EARLY_REFLECTION: {**_BURST_RAW, 1: (0, 5)},
    UNI_COMP_DOWN: _UNI_RAW, UNI_COMP_UP: {**_UNI_RAW, 12: (0, 80), 16: (0, 120)},
    PARALLEL_COMP: {1: (0, 4), 2: (0, 100), 3: (0, 100), 4: (0, 120), 5: (0, 120)},
    MS_EQ_COMPRESSOR: {1: (0, 200), 2: _FULL, 3: _FULL, 4: (0, 10), 5: (0, 12), 6: (0, 120), 7: (0, 100), 8: (0, 80), 9: (0, 120), 10: (0, 100),
                       11: (0, 80), 12: (0, 7), 13: (0, 224), 16: (112, 240), 19: (0, 224), 22: (112, 240),
                       **{n: (20, 380) for n in (14, 17, 20, 23)}, **{n: (0, 140) for n in (15, 18, 21, 24)}},
    NOISE_GATE_COMP_EQ: {1: (0, 19), 2: (0, 15), 3: (79, 121), 4: (0, 7), 5: _FULL, 11: (0, 19), 12: (0, 15), 13: (54, 97), 14: (14, 54),
                         15: (52, 76), 16: (1, 120), **_EQ_LOW_HIGH},
    VCM_MINI_FILTER: {1: (0, 10000), 2: (0, 500), 4: (0, 1), 5: (0, 2), 9: (0, 120), 10: _WET, 11: (0, 120)},
    VCM_AUTO_WAH: {**_WAH_RAW, 1: (0, 254)}, VCM_TOUCH_WAH: {**_WAH_RAW, 11: (59, 69)}, VCM_PEDAL_WAH: _WAH_RAW,
    DYNAMIC_FILTER: {1: (0, 5), **{n: _FULL for n in (2, 3, 4, 5, 6, 7, 9, 12)}, 8: (0, 1), 10: _WET, **_EQ_OUT},
    TALKING_MODULATOR: {1: (0, 4), 2: (1, 62), 3: _FULL, 4: _FULL},
    ISOLATOR: {1: (0, 1), 2: _FULL, 3: _FULL, 4: _FULL, 5: (0, 1), 6: (0, 1), 7: (0, 1)},
    STEREOPHONIC_OPTIMIZER: {**{n: (5801, 7801) for n in range(1, 11)}, **{n: (0, 100) for n in range(11, 16)}, 16: (0, 1)},
    PRESENCE: {1: (0, 100), 2: (0, 100), 3: (0, 120)},
    AMP_SIMULATOR_2: {1: _FULL, 2: (0, 6), 3: (34, 60), 4: _FULL, 10: _WET},
    COMP_DISTORTION: {1: _FULL, 2: (4, 40), 3: (52, 76), 4: (34, 60), 5: _FULL, 7: (14, 54), 8: (52, 76), 9: (1, 120), 10: _WET, 11: _FULL,
                      12: (0, 19), 13: (0, 15), 14: (79, 121), 15: (0, 7)},
    US_HIGH_GAIN: {1: (0, 5), **{n: (0, 100) for n in (2, *range(4, 9))}, **_CABINET_RAW},
    BRITISH_LEGEND: {1: (0, 1), **{n: (0, 100) for n in (2, *range(4, 9))}, **_CABINET_RAW},
    NOISY: {1: (0, 10), 2: _FULL, 3: _WET, 4: _WET, 5: _FULL, 6: _FULL, 7: _FULL, 8: (34, 60), 9: (10, 120), 10: _WET, 11: (14, 54), 12: (52, 76),
            13: (10, 120)},
    DIGITAL_TURNTABLE: {1: (0, 5), 2: _FULL, 3: (0, 6), 4: _FULL, 5: _FULL, 6: _FULL, 7: (34, 60), 8: (10, 120), 9: _FULL, 11: _FULL, 12: (34, 60)},
    BIT_CRUSHER: {1: (0, 16383), 2: (1, 16), 3: (0, 1), 4: _WET, 5: (0, 1), 6: (0, 16383), 7: (1, 16), 8: (0, 100), 9: (0, 100), 10: _WET, 11: _WET},
    WAVE_FOLDER: {1: (0, 1000), 2: (0, 1), 3: _FULL, 4: (0, 1023), 5: (0, 100), 9: (0, 120), 10: _WET, 11: (0, 120), 12: _FULL, 13: (0, 15),
                  14: (0, 9), 15: (0, 100), 16: (0, 3)},
    VCM_MINI_BOOSTER: {1: (0, 10000), 2: (0, 500), 3: (0, 100), 4: (0, 1), 5: (0, 2), 9: (0, 120), 11: (0, 120)},
    RING_MODULATOR: {1: _FULL, 2: _FULL, 3: (0, 1), 4: _FULL, 5: _FULL, 6: (0, 52), 7: (34, 60), 10: _WET, 12: _FULL, **_EQ_OUT},
    DYNAMIC_RING_MODULATOR: {**{n: _FULL for n in (1, 4, 5, 6, 8, 9, 12)}, 2: (0, 52), 3: (34, 60), 7: (0, 1), 10: _WET, **_EQ_OUT},
    CS_RING_MODULATOR: {**{n: (0, 100) for n in (1, 2, 5, 6, 7, 8)}, 3: (0, 400), 4: (0, 1024), 9: (0, 120), 11: (0, 1), 12: (0, 1), 13: (0, 1)},
    AUTO_SYNTH: {**{n: _FULL for n in (1, 3, 9, 10, 13, 15)}, 2: (0, 3), 4: _WET, 5: (0, 52), 6: (34, 60), 7: (1, 3700), 8: (0, 884),
                 11: _WET, 12: _WET, 14: (0, 3), 16: (0, 1)},
    SPIRALIZER_P: _SPIRAL_RAW, SPIRALIZER_F: _SPIRAL_RAW, TEMPO_SPIRALIZER_P: _TEMPO_SPIRAL_RAW, TEMPO_SPIRALIZER_F: _TEMPO_SPIRAL_RAW,
    CONTROL_FLANGER: {**{n: _FULL for n in (1, 2, 3, 4, 6, 7)}, 5: (0, 2)},
    CONTROL_PHASER: {**{n: _FULL for n in (1, 2, 3, 4, 7, 8)}, 5: (0, 3), 6: (0, 1)},
    SLICE: {1: (5, 11), 2: (0, 100), 3: (0, 4), 4: _FULL, 5: _WET, 6: _FULL, 7: (0, 9), 8: _FULL, 9: (0, 15), 10: _WET, 11: (0, 2), **_EQ_OUT},
    VINYL_BREAK: {1: (0, 1), 2: (0, 4), 3: (0, 120), 10: _WET, 11: _WET},
    **{t: {**_BEAT_REPEAT_RAW, 2: (0, len(lengths) - 1)} for t, lengths in BEAT_REPEAT_LENGTHS.items()},
    REVERB_01_02: {**_TANK, 15: _WET}, REVERB_01_30: _TANK, SPX_ROOM: {**_TANK, 15: _WET}, GATED_REVERB: _BURST_RAW,
    REVERSE_REVERB: _BURST_RAW, DAMPER_RESONANCE: {10: _WET, 16: _FULL}}
# The Reverb block's own types, which common boxes reach
_HD_RAW = {1: (0, 69), 2: (0, 4), 3: _FULL, 4: (34, 60), 6: (0, 10), 13: (1, 34), 14: (52, 76), 15: (28, 59), 16: (52, 76)}
_REV_X_RAW = {1: (0, 69), 2: (0, 10), 3: _FULL, 4: (0, 52), 5: (34, 60), 6: (0, 31), 7: (1, 10), 8: (1, 14), 9: (0, 63)}
_ROOM_RAW = {1: (0, 69), 2: (0, 10), 3: _FULL, 4: (0, 52), 5: (34, 60), 11: _FULL, 12: (0, 4), 13: _WET, 14: (1, 10), 15: _WET}
REVERB_RAW_RANGES = {
    REV_X_HALL: _REV_X_RAW, REV_X_ROOM: _REV_X_RAW, REVERB_01_03: _HD_RAW, REVERB_01_13: _HD_RAW, REVERB_01_21: {**_HD_RAW, 2: (0, 2)},
    REVERB_01_01: _ROOM_RAW, R3_ROOM: _ROOM_RAW, R3_PLATE: _ROOM_RAW,
    SPACE_SIMULATOR: {**_ROOM_RAW, 6: (0, 104), 7: (0, 104), 8: (0, 104), 9: (0, 30), 16: (0, 1)},
    SHIMMER_REVERB: {1: (0, 536), 2: (0, 990), 3: (0, 48), 4: (0, 200), 5: (0, 48), 6: (0, 200), 7: (0, 1000), 8: (0, 1000), 9: (0, 1000),
                     11: (120, 248), 12: (8, 168), 13: (0, 1000), 14: (0, 280), 15: (0, 965), 16: (100, 1000), 17: (0, 10), 18: (0, 1000),
                     19: (0, 1000), 20: (100, 1000), 21: (0, 1000), 22: (4, 1023), 23: (0, 6), 24: (0, 1)}}
# Slots the Data List prints as "-": a box on one moves nothing on the reference either (measured on SPX Hall 7 and 8 and VCM EQ 501 16,
# oscairn/effects#24)
UNUSED_SLOTS = {REVERB_01_02: range(6, 10), VCM_EQ_501: (15, 16)}


def _type_boxes(t, raw, numbers, label, rotary_ab=False, type_models=()):
    """{n: [(effect name `label`, parameter ID, min, max, stepped, raw value -> the parameter's, stored raw value, its raw range)] or the
    reason a box on it is not converted} for Parameters `numbers` of a built type with the stored values `raw`: the plugin parameters each
    moves (several: the balance of a rotary, a switch that flattens the whole effect)."""
    rotary_fn, rotary_box = {ROTARY_SPEAKER_1: (rotary_speaker_1, RS1_ROTARY_BOX), ROTARY_SPEAKER_2: (rotary_speaker_2, RS2_ROTARY_BOX)}.get(
        t, (None, None)) if rotary_ab else (None, None)
    ranges = RAW_RANGES.get(t) or REVERB_RAW_RANGES.get(t, {})

    def law(fn, n, index):  # Parameter n's raw value -> the plugin parameter's
        return lambda x: fn(raw[:n - 1] + [x] + raw[n:])[0][index]
    out = {}
    for n in numbers:
        if t == AMP_CHAIN and t not in type_models and n in AMP_OPTIONS:
            out[n] = f"amp chain: the plugin builds only some {AMP_OPTIONS[n][0]} values"
            continue
        if rotary_fn:
            moved = [(pid, ROTARY_PARAM_RANGES[pid], law(rotary_fn, n, pid)) for pid in rotary_box.get(n, ())]
        elif n in ranges:
            plugin, mode, _, fn = built(t, type_models)
            moved = [(mode << 8 | i, PARAMS[plugin][mode << 8 | i], law(fn, n, i)) for i in plugin_params(t, n, raw, type_models)[0]]
        else:
            moved = []
        out[n] = [(label, pid, *limits, fn, raw[n - 1], ranges[n]) for pid, limits, fn in moved] or (
            "unused by this type, so the box moves nothing" if n in UNUSED_SLOTS.get(t, ()) else
            f"the {display_name(t)} plugin has no parameter for it")
    return out


class Off(str):
    """A box's reason for an effect that is switched off: the box moves nothing on the reference either."""


def box_params(p, p1, vcm=False, rotary_ab=False, type_models=()):
    """{controller box destination 1-48 (Insertion A and B Parameter 1-24): _type_boxes' value}; only the destinations the Part's
    active boxes have."""
    boxed = {b["Controller Set Destination"] for b in (pfm.decode(raw, "part.ctrlbox") for raw in p["ctrlbox"])
             if b["Controller Set Switch"]}
    out = {}
    for i, letter in enumerate("AB"):
        first, prefix = INS_PARAM_FIRST[i], f"Insertion-{letter}"
        numbers = [n for n in range(1, 25) if first + n - 1 in boxed]
        v = pfm.decode(p["ins"][i], f"part.ins.{i}")
        t = v[f"{prefix} Type"]
        why = (Off(f"Insertion {letter} is off") if not t or not p1.peek(f"Insertion FX {letter} Switch") else
               "Part 1's Insertion B plays the VCM Rotary, not its own type" if vcm and letter == "B" else
               _box_blocker(t, prefix, v, rotary_ab, type_models))
        found = {n: why for n in numbers} if why else _type_boxes(t, _raws(v, prefix), numbers, f"Insertion {letter}", rotary_ab, type_models)
        out.update({first + n - 1: x for n, x in found.items()})
    return out


def _raws(v, prefix):
    return [v[f"{prefix} Parameter {n}"] for n in range(1, 25)]


def _box_blocker(t, prefix, v, rotary_ab, type_models):
    """Why no box on a type's parameters is converted, or None."""
    return (f"type {type_name(t)} is not built in the effects plugins yet" if not is_built(t, rotary_ab, type_models) else
            amp_chain_unbuilt(prefix, v.__getitem__) if t == AMP_CHAIN and t not in type_models else None)


# The first common box destination of each system effect's Parameter 1-24, its block, its name there and its node's
SYSTEM_BOXES = ((151, "reverb", "Reverb", "Reverb"), (175, "variation", "Variation", "Variation"), (199, "mfx", "Master Effect", "Master Effect"))


def system_box_params(c, c1, fx, rotary_ab=False, type_models=()):
    """{common box destination 151-222: _type_boxes' value}, only the destinations the Performance's active boxes have. `fx`: `common`'s
    effects, or None without them."""
    numbers = {b["Controller Set Destination"] for b in (pfm.decode(raw, "common.ctrlbox") for raw in c["ctrlbox"]) if b["Controller Set Switch"]}
    out = {}
    for first, key, prefix, label in SYSTEM_BOXES:
        ns = [d - first + 1 for d in numbers if first <= d < first + 24]
        if not ns:
            continue
        v = pfm.decode(c[key], "common." + key)
        t = v[f"{prefix} Type"]
        why = ("system effects were not converted" if not fx else Off(f"the {prefix} is off") if not t or not c1[f"{prefix} Switch"] else
               _box_blocker(t, prefix, v, rotary_ab, type_models) or
               (None if (fx[key] if key == "mfx" else fx[key][1]) else f"the {prefix} was not converted"))
        found = {n: why for n in ns} if why else _type_boxes(t, _raws(v, prefix), ns, label, rotary_ab, type_models)
        out.update({first + n - 1: x for n, x in found.items()})
    return out


def part(sec, p, pb, rotary=None, rotary_ab=False, mode_models=False, type_models=(), exact=()):
    """The Part's Insertion A and B and its Part EQs, in signal order (the insertions in the
    Part's connection order, then the 3-band and 2-band EQs): [(label, state, display name)]. Insertion
    types the plugins do not build yet are left out and reported."""
    p1, p3 = pb["p1"], pb["p3"]
    inserts = []
    for i, letter in enumerate("AB"):
        b = Block(sec, f"part.ins.{i}", p["ins"][i])
        if letter == "B" and rotary:  # the VCM Rotary takes this slot (measured)
            p1["Insertion FX B Switch"]
            b.finish("Part 1's Insertion B plays the VCM Rotary, not its own type", whole=True)
            inserts.append(rotary)
            continue
        t, on = b.peek(f"Insertion-{letter} Type"), p1[f"Insertion FX {letter} Switch"]
        b.skip(f"Insertion-{letter} Preset Number")  # the parameters are stored as well
        if t == 0:  # Thru
            for key in b.values:
                b.skip(key)
        elif not on:
            b.finish(f"Insertion {letter} is switched off", whole=True)
        elif is_built(t, rotary_ab, type_models) and not (why := unbuilt(t, b, f"Insertion-{letter}", type_models)):
            b.skip(f"Insertion-{letter} Type")
            inserts.append((f"Insertion {letter}", build(sec, b, f"Insertion-{letter}", t, rotary_ab=rotary_ab, mode_models=mode_models,
                                                           type_models=type_models, exact=exact), display_name(t)))
            side_chain(sec, p3, f"Insertion-{letter} Side Chain Part", t)
        else:
            b.finish(why if is_built(t, rotary_ab, type_models) else f"type {type_name(t)} is not built in the effects plugins yet", whole=True)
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
        chain.append(("3-band EQ", state(EQ, THREE_BAND, values, mode_models=mode_models), "3-band EQ"))
    else:
        for k in THREE_BAND_KEYS:
            p3.skip(k)  # flat: transparent
    v = {k: p3.peek(k) for k in TWO_BAND_KEYS}
    if v["2-band EQ 1 Type"] or v["2-band EQ 2 Type"] or v["2-band EQ Output Level"] != 64:
        values, out = two_band(*([p3[f"2-band EQ {b} {what}"] for b in (1, 2)] for what in ("Type", "Frequency", "Gain", "Q")),
                               p3["2-band EQ Output Level"])
        _clamped(sec, "part.p3", out)
        chain.append(("2-band EQ", state(EQ, TWO_BAND, values, mode_models=mode_models), "2-band EQ"))
    else:
        for k in TWO_BAND_KEYS:
            p3.skip(k)
    return chain


MASTER_KEYS = [("Master EQ Low Gain", "Master EQ Low Frequency", "Master EQ Low Q", "Master EQ Low Shape")] + \
    [(f"Master EQ {b} Gain", f"Master EQ {b} Frequency", f"Master EQ {b} Q", None) for b in ("Low Mid", "Mid", "High Mid")] + \
    [("Master EQ High Gain", "Master EQ High Frequency", "Master EQ High Q", "Master EQ High Shape")]


def send_gain(v):
    """A Part's Reverb or Variation Send as a gain (levels.SEND, measured)."""
    db = levels.send_db(v)
    return 0.0 if db is None else 10 ** (db / 20)


def key_share(p, kind):
    """(share, mean): what a Part's keys leave of its send to the Reverb or Variation (`kind`), and whether that is a mean. (1, False) but for a
    Drum Part: a key's own send level multiplies the Part's, or, for a key connected to an insertion (its switch on or off), the Part's
    Insertion to Reverb or Variation Send Level does, by the same law (measured). Oscairn has one send a Part: the mean of its keys'."""
    if p["engine"] != 1:
        return 1.0, False
    name = kind.capitalize()
    inserted = pfm.decode(p["p3"], "part.p3")[f"Insertion to {name} Send Level"]
    keys = [k for k in (pfm.decode(raw, "drum.key") for raw in p["keys"]) if k["Drum Key Switch"] and k["Drum Key Level"]]
    gains = [send_gain(inserted if k["Drum Key Connection Switch"] else k[f"Drum Key {name} Send Level"]) for k in keys]
    return sum(gains) / (len(gains) or 1), len(set(gains)) > 1


def return_gain(v):
    """A Reverb or Variation Return as a gain (levels.RETURN, measured)."""
    db = levels.return_db(v)
    return 0.0 if db is None else 10 ** (db / 20)


# The reference's Variation bus plays an effect 6.02 dB over the same effect as an insertion at Send and Return 127
# (71 types, each at its most used stock setting: with this gain 47 are within 0.2 dB of it, a held sample).
# Its Reverb bus does too, but the reverb models were fitted on it and hold it already, all but Hall A as rebuilt for 0.7.5.
BUS_GAIN = 2.0
# Send Variation To Reverb 127 against a Part's Reverb Send 127, the effect's own output against the Part: +3.01 dB
VARIATION_TO_REVERB = math.sqrt(2)
# Types whose drive on the Variation bus is not measured: dB against the reference there, with BUS_GAIN, at each type's most used stock setting
VARIATION_DRIVE = {AMP_SIMULATOR_1: -6.4, COMP_DISTORTION_DELAY: -3.1, JAZZ_COMBO: -4.2, BRITISH_LEGEND: -7.0, VCM_COMPRESSOR_376: 2.9,
                   UNI_COMP_DOWN: -3.1, MS_EQ_COMPRESSOR: 1.3, WAVE_FOLDER: 3.5}


def bus_gain(kind, t, exact=()):
    """The gain the bus `kind` ("reverb"/"variation") needs over type `t`'s model at Send and Return 127."""
    return BUS_GAIN if kind == "variation" or (t == REV_X_HALL and t in exact) else 1.0


def common(sec, c, c1, c2, rotary_ab=False, mode_models=False, type_models=(), exact=()):
    """The Performance's effects: {"master": master EQ state or None, "mfx": Master Effect state or
    None, "mfx_name": its display name, "reverb"/"variation": (type, state or None, return gain, pan value) or None}. Blocks are
    read and finished here."""
    out = {"master": None, "mfx": None, "reverb": None, "variation": None}
    meq = Block(sec, "common.meq", c["meq"])
    if c1["Master EQ Switch"] and any(meq.peek(k[0]) != 64 for k in MASTER_KEYS):
        values, clamped = master_eq([(meq[g], meq[f], meq[q], meq[s] if s else None) for g, f, q, s in MASTER_KEYS])
        _clamped(sec, "common.meq", clamped)
        out["master"] = state(EQ, MASTER_EQ, values, mode_models=mode_models)
    meq.finish("the Master EQ is off or flat" if not out["master"] else "")
    mfx = Block(sec, "common.mfx", c["mfx"])
    t = mfx.peek("Master Effect Type")
    why = unbuilt(t, mfx, "Master Effect", type_models) if is_built(t, rotary_ab, type_models) else f"type {type_name(t)} is not built in the effects plugins yet"
    if c1["Master Effect Switch"] and not why:
        mfx.skip("Master Effect Type")
        mfx.skip("Master Effect Preset Number")
        out["mfx"], out["mfx_name"] = build(sec, mfx, "Master Effect", t, rotary_ab=rotary_ab, mode_models=mode_models,
                                            type_models=type_models, exact=exact), display_name(t)
        side_chain(sec, c2, "Master Effect Side Chain Part", t)
        c2.skip("Master Effect Side Chain Part")
    elif c1["Master Effect Switch"]:
        mfx["Master Effect Type"]
        add(sec, DROPPED, "common.mfx", "Master Effect Type", why, t)
        mfx.finish("the Master Effect is not built yet", whole=True)
        c2.drop("Master Effect Side Chain Part", "the Master Effect is not built yet")
    else:
        mfx.finish("the Master Effect is off", whole=True)
        c2.skip("Master Effect Side Chain Part")  # moves nothing while the Master Effect is off
    for key in ("Master Effect Envelope Follower Gain", "Master Effect Envelope Follower Attack",
                "Master Effect Envelope Follower Release"):
        c2.drop(key, "the Master Effect's envelope follower is not converted yet")
    rot = Block(sec, "common.rotary", c["rotary"])
    out["rotary"] = None
    t = rot.peek("VCM Rotary Speaker Type")
    if c2["VCM Rotary Speaker Switch"] and t in VCM_ROTARY_TYPES:
        rot.skip("VCM Rotary Speaker Type")
        rot.skip("VCM Rotary Speaker Preset Number")  # the parameters are stored as well
        for n in (*range(1, 10), *range(11, 18)):
            rot[f"VCM Rotary Speaker Parameter {n}"]
        raw = [rot.peek(f"VCM Rotary Speaker Parameter {n}") for n in range(1, 18)]
        values, clamped = vcm_rotary(raw, t)
        _clamped(sec, rot.label, clamped)
        rot.finish("unused by this type")
        out["rotary"] = {"state": rotary_state(values, ROTARY_MODEL_IDS[t][1]), "speed": raw[2], "type": t, "raw": raw}
    elif c2["VCM Rotary Speaker Switch"]:
        rot.finish(f"type {type_name(t)} is not a VCM Rotary Speaker type", whole=True)
    else:
        for key in rot.values:
            rot.skip(key)
    for kind, name in (("reverb", "Reverb"), ("variation", "Variation")):
        b = Block(sec, "common." + kind, c[kind])
        t = b.peek(f"{name} Type")
        gain, pan = return_gain(c2[f"{name} Return"]), c2[f"{name} Pan"]
        if not c1[f"{name} Switch"] or not t:
            for key in b.values:
                b.skip(key)
            continue
        built = None
        why = unbuilt(t, b, name, type_models) if is_built(t, rotary_ab, type_models) else f"type {type_name(t)} is not built in the effects plugins yet"
        if not why:
            b.skip(f"{name} Type")
            b.skip(f"{name} Preset Number")
            built = build(sec, b, name, t, rotary_ab=rotary_ab, mode_models=mode_models, type_models=type_models, exact=exact)
            if t == REV_X_HALL and t not in exact:
                add(sec, APPROXIMATED, b.label, "Reverb Type", "REV-X Hall as Hall A, a first version whose decay "
                    "is off for some settings (the effects fork's known difference 23)", t)
            if kind == "variation":
                if t in VARIATION_DRIVE:
                    add(sec, APPROXIMATED, b.label, "Variation Type", "its drive on the Variation bus is not measured: its level was "
                        f"{VARIATION_DRIVE[t]:+.1f} dB off at a stock setting", t)
                side_chain(sec, c2, "Variation Side Chain Part", t)
                c2.skip("Variation Side Chain Part")
        else:
            b.skip(f"{name} Type")
            add(sec, DROPPED, b.label, f"{name} Type", f"{why}; its bus is kept, muted and without sends", t)
            b.finish(f"the {name} is not built yet", whole=True)
        out[kind] = (t, built, gain, pan)
    return out
