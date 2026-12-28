"""Calibrated Roland ZEN-Core / FANTOM-0 parameter conversion tables and curves.

Provides monotonic, bounded numeric mappings for TVF cutoff/resonance/keyfollow,
envelope times, TVA level bias scaling, LFO rates, and MFX filter/drive parameters
calibrated to 48 kHz hardware state-variable filter bounds (Q clamped to 0.25..128,
high-cutoff guard at 0.99 * Nyquist = 23,760 Hz, default Butterworth Q = 0.707).

When targeting ``org.oscairn.sampler >= 0.15.0`` with the ``roland-zencore`` model pack,
native ZEN-Core raw domains are preserved where the model applies its own knot tables;
when targeting older Sampler builds (``< 0.15.0``), piecewise-calibrated curves map
ZEN-Core units onto Sampler's default response.
"""
import math

# Hardware DSP reference bounds (48 kHz internal sample rate)
HARDWARE_SAMPLE_RATE = 48000.0
SVF_HIGH_CUTOFF_HZ = HARDWARE_SAMPLE_RATE * 0.5 * 0.99  # 23760.0 Hz
SVF_LOW_CUTOFF_HZ = 20.0
SVF_Q_MIN = 0.25
SVF_Q_MAX = 128.0
SVF_DEFAULT_Q = 0.707

# Piecewise-linear knot table mapping ZEN-Core 10-bit TVF cutoff (0..1023) onto
# default Sampler cutoff (0..1023) when the roland-zencore model pack is absent.
# Matches 20 Hz..23,760 Hz log-frequency spacing across the playable filter range.
_TVF_CUTOFF_KNOTS: tuple[tuple[int, int], ...] = (
    (0, 0),
    (128, 108),
    (256, 224),
    (384, 348),
    (512, 480),
    (640, 616),
    (768, 756),
    (896, 892),
    (1023, 1023),
)

# Concave resonance calibration knots (ZEN-Core 0..1023 -> Sampler 0..127)
# Keeps mid-range resonance audible while respecting the Q=0.25..128 stability ceiling.
_TVF_RES_KNOTS: tuple[tuple[int, int], ...] = (
    (0, 0),
    (128, 22),
    (256, 42),
    (384, 60),
    (512, 76),
    (640, 91),
    (768, 105),
    (896, 117),
    (1023, 127),
)

# Quasi-exponential envelope time calibration (ZEN-Core T1..T4 0..127 -> Sampler 0..127)
# Preserves snappy percussive attacks (0..16) and smooths mid-to-long decay/release times.
_ENV_TIME_KNOTS: tuple[tuple[int, int], ...] = (
    (0, 0),
    (16, 14),
    (32, 30),
    (48, 47),
    (64, 65),
    (80, 82),
    (96, 98),
    (112, 113),
    (127, 127),
)

# ZEN-Core LFO1 rate (0..127, ~0.05..40 Hz) -> Sampler elfo_speed (0..63)
_LFO1_RATE_KNOTS: tuple[tuple[int, int], ...] = (
    (0, 0),
    (16, 6),
    (32, 14),
    (48, 22),
    (64, 31),
    (80, 40),
    (96, 49),
    (112, 56),
    (127, 63),
)


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _clamp_i(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def _interp_knots(x: int, knots: tuple[tuple[int, int], ...]) -> int:
    if x <= knots[0][0]:
        return knots[0][1]
    if x >= knots[-1][0]:
        return knots[-1][1]
    for i in range(len(knots) - 1):
        x0, y0 = knots[i]
        x1, y1 = knots[i + 1]
        if x0 <= x <= x1:
            t = (x - x0) / float(x1 - x0)
            return round(y0 + t * (y1 - y0))
    return knots[-1][1]


def tvf_cutoff_hz(raw_cutoff: int) -> float:
    """Convert a ZEN-Core 10-bit TVF cutoff (0..1023) to frequency in Hz (20..23,760 Hz)."""
    t = _clamp(raw_cutoff / 1023.0, 0.0, 1.0)
    return SVF_LOW_CUTOFF_HZ * ((SVF_HIGH_CUTOFF_HZ / SVF_LOW_CUTOFF_HZ) ** t)


def calibrate_tvf_cutoff(raw_cutoff: int, *, native_1c: bool = False) -> int:
    """Map ZEN-Core TVF cutoff (0..1023) to Sampler ``fil_cutoff`` (0..1023)."""
    val = _clamp_i(raw_cutoff, 0, 1023)
    if native_1c:
        return val
    return _clamp_i(_interp_knots(val, _TVF_CUTOFF_KNOTS), 0, 1023)


def calibrate_tvf_resonance(raw_res: int, *, native_1c: bool = False) -> int:
    """Map ZEN-Core TVF resonance (0..1023) to Sampler ``fil_resonance`` (0..127)."""
    val = _clamp_i(raw_res, 0, 1023)
    if native_1c:
        return _clamp_i(round(val * 127.0 / 1023.0), 0, 127)
    return _clamp_i(_interp_knots(val, _TVF_RES_KNOTS), 0, 127)


def calibrate_tvf_keyfollow(raw_kf: int) -> int:
    """Map ZEN-Core TVF Keyfollow (-200..+200%, 100 = 1:1 tracking) to Sampler ``fil_keyfollow`` (0..127).

    In Sampler, 64 = 0% tracking, 96 = +100% (1:1 octave tracking), 127 = +200%.
    """
    kf = _clamp(raw_kf, -200, 200)
    return _clamp_i(round(64.0 + kf * 32.0 / 100.0), 0, 127)


def calibrate_env_time(raw_time: int, *, native_1c: bool = False) -> int:
    """Map ZEN-Core Pitch/TVF/TVA envelope time (0..127) to Sampler envelope time (0..127)."""
    val = _clamp_i(raw_time, 0, 127)
    if native_1c:
        return val
    return _clamp_i(_interp_knots(val, _ENV_TIME_KNOTS), 0, 127)


def calibrate_lfo1_rate(raw_rate: int, *, native_1c: bool = False) -> int:
    """Map ZEN-Core LFO1 rate (0..127) to Sampler ``elfo_speed`` (0..63)."""
    val = _clamp_i(raw_rate, 0, 127)
    if native_1c:
        return _clamp_i(val // 2, 0, 63)
    return _clamp_i(_interp_knots(val, _LFO1_RATE_KNOTS), 0, 63)


def lfo_rate_hz(raw_rate: int) -> float:
    """Convert a ZEN-Core LFO rate (0..127) to frequency in Hz (~0.05..40 Hz)."""
    t = _clamp(raw_rate / 127.0, 0.0, 1.0)
    return 0.05 * (800.0 ** t)


def tva_bias_to_amp_scaling(bias_point: int, bias_direction: int, bias_level: int) -> dict[str, int]:
    """Convert Roland TVA Level Bias into Sampler 4-breakpoint ``amp_scaling_key/offset`` params.

    ``bias_direction``:
      - 0: Lower (slope below ``bias_point``)
      - 1: Upper (slope above ``bias_point``)
      - 2: Lower & Upper (symmetric slope both sides of ``bias_point``)
      - 3: All (continuous tilt across the keyboard pivoted at ``bias_point``)
    ``bias_level``: -100..+100 (0 = flat, no scaling emitted).
    """
    if not bias_level:
        return {}
    bp = _clamp_i(bias_point, 12, 115)
    lvl = _clamp_i(round(bias_level * 0.64), -64, 63)  # scale into Sampler -128..+127 safe offset
    lo_key = max(0, bp - 36)
    hi_key = min(127, bp + 36)
    mid_lo = max(lo_key, bp - 1)
    mid_hi = min(hi_key, bp + 1)

    if bias_direction == 0:  # Lower
        o1, o2, o3, o4 = lvl, 0, 0, 0
    elif bias_direction == 1:  # Upper
        o1, o2, o3, o4 = 0, 0, 0, lvl
    elif bias_direction == 2:  # Lower & Upper
        o1, o2, o3, o4 = lvl, 0, 0, lvl
    else:  # All (tilt)
        o1, o2, o3, o4 = -lvl, 0, 0, lvl

    return {
        "amp_scaling_key1": lo_key,
        "amp_scaling_key2": mid_lo,
        "amp_scaling_key3": mid_hi,
        "amp_scaling_key4": hi_key,
        "amp_scaling_offset1": _clamp_i(o1, -128, 127),
        "amp_scaling_offset2": _clamp_i(o2, -128, 127),
        "amp_scaling_offset3": _clamp_i(o3, -128, 127),
        "amp_scaling_offset4": _clamp_i(o4, -128, 127),
    }


def clamp_svf_q(q: float) -> float:
    """Clamp state-variable filter Q to hardware-verified stability bounds (0.25..128.0)."""
    return _clamp(float(q), SVF_Q_MIN, SVF_Q_MAX)


def clamp_svf_cutoff(hz: float) -> float:
    """Clamp state-variable filter cutoff to 48 kHz stability bounds (20..23,760 Hz)."""
    return _clamp(float(hz), SVF_LOW_CUTOFF_HZ, SVF_HIGH_CUTOFF_HZ)


def calibrate_mfx_drive(raw_drive: int) -> float:
    """Map Roland 0..127 drive control onto Oscairn 0..10.0 drive with cubic-saturation shaping."""
    t = _clamp(raw_drive / 127.0, 0.0, 1.0)
    # Soft S-curve matching hardware cubic waveshaping onset
    shaped = 0.75 * t + 0.25 * (t * t)
    return round(_clamp(shaped * 10.0, 0.0, 10.0), 4)


def calibrate_reverb_time(raw_time: int, lo_s: float = 0.3, hi_s: float = 12.0) -> float:
    """Map Roland 0..127 reverb time onto seconds with perceptual exponential spacing."""
    t = _clamp(raw_time / 127.0, 0.0, 1.0)
    return round(lo_s * ((hi_s / lo_s) ** t), 4)
