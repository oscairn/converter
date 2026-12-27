"""Part Volume, Dry Level and Part Pan -> an Oscairn part's level and pan; Performance Volume and
Pan -> the Performance's master level and pan.

Measured on the reference (Octet's plan, decision 69; the Surge fork's plan, tenth session; the
sfizz fork's plan for sample Parts): Part Volume and Performance Volume make one volume, their product
(part x performance / 128, each 127 read as 128) cut to a whole step, and that volume plays at
40 log10(v / 127) dB rounded to the reference's 0.375 dB grid. So a Part under a lowered Performance
Volume is not the sum of two laws: Part Volume 71 / 50 / 33 at Performance Volume 118 play 10.5 / 16.5 /
24 dB under 127, against 10.125 / 16.125 / 23.25 at 127. Performance Volume is the master (as for a Part at
127); what the product differs by is in the Part's level. Dry Level is measured at a few values; between
them its law is used, moved by the measured departure interpolated between its neighbours. Part Pan is equal-power, theta = (pi / 2)(P - 1) / 126, left cos, right sin: centred,
each side is 3.01 dB below a hard-panned side. Every engine's level was fitted against reference
probes at centre pan (the Surge fork's amp level table, the sfizz fork's K28), so centre is the
engines' own level and the pan law is taken relative to it: unity at centre, +3.01 dB hard left.

Oscairn's part pan is a balance (left times min(1, 1 - pan), right times min(1, 1 + pan)) and
its level a linear gain, so the equal-power pan becomes the louder side's gain against centre in
the level and the quieter side's ratio to it in the pan: exact for each channel. Performance Volume is the
master level (a gain, applied after every part and bus); Performance Pan is not measured and is
taken as a balance, (P - 64) / 63, so centred it changes nothing.
"""
import math

# dB against 127, measured.
DRY_LEVEL = {64: -6.02, 100: -2.26, 127: 0.0}
# Part Reverb/Variation Send and the Reverb/Variation Return, dB against 127: energy of a steady saw's wet signal (data/measurements/
# send-law-2026-11-28), the same on Reverb (HD Plate, HD Hall) and Variation (Delay LR) within 0.05 dB. A send of 0 or 1 is silent, a
# return of 0 is silent; linear in dB between these points (leaving a point out and interpolating it misses by up to 0.6 dB above 8, median 0.2).
SEND = {2: -42.15, 3: -36.14, 4: -32.76, 5: -30.10, 6: -28.23, 7: -26.73, 8: -25.21, 10: -22.94, 11: -22.21, 12: -21.45,
        16: -18.45, 20: -16.58, 24: -15.06, 28: -13.54, 32: -12.42, 40: -10.16, 48: -8.65, 49: -8.65, 56: -7.15, 64: -6.03,
        72: -4.88, 80: -4.15, 96: -2.63, 105: -1.89, 112: -1.13, 120: -0.75, 127: 0.0}
RETURN = {1: -42.15, 2: -36.13, 3: -32.75, 4: -30.10, 5: -28.23, 6: -26.74, 7: -25.21, 8: -24.08, 10: -22.22, 11: -21.46,
          12: -20.70, 16: -18.07, 20: -16.18, 24: -14.68, 28: -13.15, 32: -12.04, 40: -10.17, 48: -8.66, 49: -8.28, 56: -7.14,
          64: -6.02, 72: -4.91, 80: -4.15, 96: -2.29, 105: -1.51, 112: -1.12, 120: -0.39, 127: 0.0}


def _law(v, measured, law):
    """dB at v: the law plus the measured departure, interpolated between measured points."""
    keys = sorted(measured)
    dev = {k: measured[k] - law(k) for k in keys}
    if v <= keys[0]:
        d = dev[keys[0]]
    else:
        hi = next(k for k in keys if k >= v)
        lo = max(k for k in keys if k <= v)
        d = dev[lo] if hi == lo else dev[lo] + (dev[hi] - dev[lo]) * (v - lo) / (hi - lo)
    return law(v) + d


def _knots(v, table):
    """dB at v: straight between the measured points; None below the first (silent)."""
    keys = sorted(table)
    if v < keys[0]:
        return None
    v = min(v, keys[-1])
    lo = max(k for k in keys if k <= v)
    hi = next(k for k in keys if k >= v)
    return table[lo] if hi == lo else table[lo] + (table[hi] - table[lo]) * (v - lo) / (hi - lo)


def send_db(v):
    return _knots(v, SEND)


def return_db(v):
    return _knots(v, RETURN)


def part_volume_db(v, performance=127):
    """Part Volume v under a Performance Volume, both in it; None: silent."""
    a, b = (128 if x >= 127 else x for x in (v, performance))
    v = a * b // 128
    return None if v <= 0 else -0.375 * round(-40 * math.log10(v / 127) / 0.375)


def performance_volume_db(v):
    return part_volume_db(127, v)


def dry_level_db(v):
    # shortcut: only 0, 64, 100 and 127 are measured; 20 log10 between them is a guess
    return None if v <= 0 else _law(v, DRY_LEVEL, lambda x: 20 * math.log10(x / 127))


def measured_dry_level(v):
    return v == 0 or v in DRY_LEVEL


def pan(p):
    """Part Pan (1 left ... 64 centre ... 127 right; 0 taken as 1) -> (gain, Oscairn pan)."""
    theta = math.pi / 2 * (max(1, min(127, p)) - 1) / 126
    left, right = math.cos(theta), math.sin(theta)
    loud = max(left, right)
    # rounded: centre exactly 1 and 0, not cos - sin's rounding
    return round(loud / math.cos(math.pi / 4), 12), round((right - left) / loud, 12)


def master(performance_volume, performance_pan):
    """(level, pan) for the Performance's master."""
    db = performance_volume_db(performance_volume)
    return 0.0 if db is None else 10 ** (db / 20), max(-1.0, min(1.0, (performance_pan - 64) / 63))


def part_level(volume, dry, pan_value, performance_volume=127):
    """(level, pan) for an Oscairn part whose master plays the Performance Volume (`master`)."""
    under = performance_volume_db(performance_volume)
    if under is None:  # the master is silent whatever the part's level
        performance_volume, under = 127, 0.0
    dbs = (part_volume_db(volume, performance_volume), -under, dry_level_db(dry))
    gain, p = pan(pan_value)
    if any(d is None for d in dbs):
        return 0.0, p
    return gain * 10 ** (sum(dbs) / 20), p
