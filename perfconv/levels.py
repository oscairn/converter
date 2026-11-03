"""Part Volume, Dry Level and Part Pan -> an Oscairn part's level and pan; Performance Volume and
Pan -> the Performance's master level and pan.

Measured on the reference (Octet's plan, decision 69; the Surge fork's plan, tenth session; the
sfizz fork's plan for sample Parts): Part Volume and Performance Volume are close to
40 log10(v / 127) dB and add; Performance Volume departs from it near the top. Between the
measured values the law is used, moved by the measured departure interpolated between its
neighbours. Part Pan is equal-power, theta = (pi / 2)(P - 1) / 126, left cos, right sin: centred,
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
PART_VOLUME = {1: -84.30, 8: -48.03, 16: -36.03, 24: -28.89, 32: -24.01, 40: -20.26, 48: -16.88, 64: -12.01,
               80: -7.88, 96: -4.88, 100: -4.13, 104: -3.38, 112: -2.25, 120: -1.13, 127: 0.0}
PERFORMANCE_VOLUME = {8: -48.80, 16: -36.76, 32: -24.01, 48: -17.25, 64: -12.00, 80: -8.25, 96: -4.87,
                      100: -4.50, 112: -2.62, 120: -1.13, 127: 0.0}
DRY_LEVEL = {64: -6.02, 100: -2.26, 127: 0.0}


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


def part_volume_db(v):
    """None: silent."""
    return None if v <= 0 else _law(v, PART_VOLUME, lambda x: 40 * math.log10(x / 127))


def performance_volume_db(v):
    return None if v <= 1 else _law(v, PERFORMANCE_VOLUME, lambda x: 40 * math.log10(x / 127))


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


def part_level(volume, dry, pan_value):
    """(level, pan) for an Oscairn part."""
    dbs = (part_volume_db(volume), dry_level_db(dry))
    gain, p = pan(pan_value)
    if any(d is None for d in dbs):
        return 0.0, p
    return gain * 10 ** (sum(dbs) / 20), p
