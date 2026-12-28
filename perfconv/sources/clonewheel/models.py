"""Multi-maker clonewheel organ voicing profiles and ``org.oscairn.organ`` 0.3.0 ``.ovoicing`` validator.

Defines data-driven voicing, generator, key-click, tube-amp, and Leslie rotary profiles for
well-known tonewheel and transistor clonewheels (Hammond, Nord, Roland, Korg, Crumar, setBfree,
Vox, Farfisa) conforming strictly to ``org.oscairn.organ.voicing`` v1 (Oscairn Organ 0.3.0).
"""
import copy
import math
import re

VOICING_FORMAT = "org.oscairn.organ.voicing"
VOICING_VERSION = 1

WHEEL_COUNT = 91
KEY_COUNT = 61
DRAWBAR_STEPS = 9
SHAPER_POINTS = 9
POLAR_POINTS = 8
MAX_FILE_BYTES = 1 << 20  # 1 MiB

_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_COLOR_RE = re.compile(r"^(#[0-9A-Fa-f]{6})?$")

_TOP_KEYS = frozenset({
    "format", "version", "info",
    "wheel_level", "leakage", "key_taper", "wave", "noise_click",
    "combo", "out_of_range", "compartment_crosstalk",
    "perc_cancel_1ft", "perc_normal_drawbar_drop_db", "robbing_depth_db",
    "drawbar_law", "foldback_db_per_octave", "lowest_wheel",
    "key_click_model", "amp", "rotary",
})
_INFO_KEYS = frozenset({
    "id", "name", "description", "tags", "color", "revision", "parent", "hash", "origin",
})
_KEY_CLICK_KEYS = frozenset({
    "contact_bounce", "bounce_spread_ms", "transformer_hz", "transformer_q", "transformer_sag",
})
_AMP_KEYS = frozenset({
    "drive", "asymmetry", "sag", "pre_emphasis_hz", "tone_lpf_hz", "shaper_curve",
})
_ROTARY_KEYS = frozenset({
    "enabled", "crossover_hz",
    "horn_slow_hz", "horn_fast_hz", "drum_slow_hz", "drum_fast_hz",
    "horn_accel_s", "horn_decel_s", "drum_accel_s", "drum_decel_s",
    "horn_doppler", "drum_doppler", "horn_polar_curve", "horn_bright_hz",
    "horn_level", "drum_level", "mic_distance", "mic_angle_deg",
    "cabinet_resonance_hz", "cabinet_resonance_db", "cabinet_air",
})
_COMBO_KEYS = frozenset({"level", "pulse", "filter", "output"})


def _db_to_lin(db: float) -> float:
    return round(10.0 ** (db / 20.0), 6)


def _vintage_key_taper() -> list[float]:
    """Classic 8' bus key taper across C2..C7 (61 keys): -7, -3.5, 0, +3.5, +7 dB bands."""
    taper = []
    for k in range(KEY_COUNT):
        if k < 17:
            db = -7.0
        elif k < 22:
            db = -3.5
        elif k < 37:
            db = 0.0
        elif k < 49:
            db = 3.5
        else:
            db = 7.0
        taper.append(_db_to_lin(db))
    return taper


def _flat_wheels(gain: float = 1.0) -> list[float]:
    return [round(float(gain), 6)] * WHEEL_COUNT


def _rolled_wheels(low_db: float = 0.0, high_db: float = -3.0, knee_wheel: int = 60) -> list[float]:
    """Smooth wheel-level roll-off above ``knee_wheel`` (1-indexed)."""
    out = []
    for w in range(1, WHEEL_COUNT + 1):
        if w <= knee_wheel:
            db = low_db
        else:
            t = (w - knee_wheel) / float(WHEEL_COUNT - knee_wheel)
            db = low_db + t * (high_db - low_db)
        out.append(_db_to_lin(db))
    return out


def _vk_wheel_levels() -> list[float]:
    """0.00 dB on wheels 1..12, -4.15 dB on wheels 13..91."""
    return [_db_to_lin(0.0)] * 12 + [_db_to_lin(-4.15)] * (WHEEL_COUNT - 12)


def _uniform_leakage(level: float) -> list[float]:
    return [round(float(level), 6)] * WHEEL_COUNT


def _low_wheel_cycle(h2: float = 0.28, h3: float = 0.14, length: int = 32) -> list[float]:
    """Normalized single-cycle waveform for complex-tone bass wheels (1..12)."""
    raw = [
        math.sin(2.0 * math.pi * i / length)
        + h2 * math.sin(4.0 * math.pi * i / length)
        + h3 * math.sin(6.0 * math.pi * i / length)
        for i in range(length)
    ]
    peak = max(abs(x) for x in raw) or 1.0
    return [round(x / peak, 5) for x in raw]


def _default_shaper_curve() -> list[float]:
    return [0.0, 0.248, 0.484, 0.690, 0.842, 0.930, 0.975, 0.993, 1.0]


def _warm_shaper_curve() -> list[float]:
    return [0.0, 0.220, 0.440, 0.640, 0.800, 0.905, 0.962, 0.988, 1.0]


def _leslie_122_rotary(enabled: bool = True) -> dict:
    return {
        "enabled": enabled,
        "crossover_hz": 800.0,
        "horn_slow_hz": 0.80,
        "horn_fast_hz": 6.70,
        "drum_slow_hz": 0.68,
        "drum_fast_hz": 5.80,
        "horn_accel_s": 0.75,
        "horn_decel_s": 1.05,
        "drum_accel_s": 2.10,
        "drum_decel_s": 2.80,
        "horn_doppler": 1.0,
        "drum_doppler": 0.55,
        "horn_polar_curve": [1.35, 1.12, 0.76, 0.54, 0.46, 0.56, 0.80, 1.16],
        "horn_bright_hz": 3200.0,
        "horn_level": 1.0,
        "drum_level": 1.0,
        "mic_distance": 0.65,
        "mic_angle_deg": 120.0,
        "cabinet_resonance_hz": 145.0,
        "cabinet_resonance_db": 2.5,
        "cabinet_air": 0.30,
    }


def _leslie_147_rotary(enabled: bool = True) -> dict:
    rot = _leslie_122_rotary(enabled=enabled)
    rot.update({
        "horn_fast_hz": 6.95,
        "drum_fast_hz": 6.05,
        "horn_bright_hz": 3800.0,
        "horn_level": 1.12,
        "mic_distance": 0.50,
        "cabinet_resonance_hz": 160.0,
        "cabinet_resonance_db": 3.2,
    })
    return rot


def _standard_combo_voicings() -> list[dict]:
    return [
        {
            "level": [0.42, 1.0, 0.68, 0.45],
            "pulse": [0.50, 0.22, 0.35, 0.20],
            "filter": {"type": "lowpass", "hz": 2900.0, "q": 0.85},
            "output": 0.26,
        },
        {
            "level": [0.75, 1.0, 0.92, 0.82],
            "pulse": [0.45, 0.30, 0.28, 0.25],
            "filter": {"type": "bandpass", "hz": 1650.0, "q": 1.15},
            "output": 0.24,
        },
    ]


# Multi-maker clonewheel model profiles.
# Each entry provides:
#   maker, label, color, tags, description, generator (0=tonewheel, 1=transistor),
#   combo_voicing (0=Vox, 1=Farfisa), and voicing_fields (org.oscairn.organ.voicing v1 fields).
PROFILES: dict[str, dict] = {
    "hammond-b3": {
        "maker": "Hammond",
        "label": "Hammond B-3",
        "color": "#b7791f",
        "tags": ["Hammond", "B-3", "Tonewheel", "Clonewheel"],
        "description": "Classic Hammond B-3 tonewheel voicing with 8' bus key taper, 0.01 compartment crosstalk, "
                       "1' percussion cancel, -3 dB percussion drop, -9 dB loudness robbing, AO-28 tube overdrive, "
                       "and Leslie 122 rotary cabinet.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "key_taper": _vintage_key_taper(),
            "leakage": _uniform_leakage(0.008),
            "compartment_crosstalk": 0.01,
            "perc_cancel_1ft": True,
            "perc_normal_drawbar_drop_db": -3.0,
            "robbing_depth_db": -9.0,
            "out_of_range": "extend",
            "lowest_wheel": 1,
            "foldback_db_per_octave": 0.0,
            "noise_click": 1.0,
            "key_click_model": {
                "contact_bounce": 0.85,
                "bounce_spread_ms": 0.9,
                "transformer_hz": 2100.0,
                "transformer_q": 1.4,
                "transformer_sag": 0.14,
            },
            "amp": {
                "drive": 0.28,
                "asymmetry": 0.42,
                "sag": 0.24,
                "pre_emphasis_hz": 320.0,
                "tone_lpf_hz": 5800.0,
                "shaper_curve": _default_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=True),
        },
    },
    "hammond-c3": {
        "maker": "Hammond",
        "label": "Hammond C-3",
        "color": "#975a16",
        "tags": ["Hammond", "C-3", "Tonewheel", "Clonewheel"],
        "description": "Hammond C-3 tonewheel voicing paired with higher-gain 6550 overdrive and brighter Leslie 147 rotary.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "key_taper": _vintage_key_taper(),
            "leakage": _uniform_leakage(0.010),
            "compartment_crosstalk": 0.01,
            "perc_cancel_1ft": True,
            "perc_normal_drawbar_drop_db": -3.0,
            "robbing_depth_db": -9.0,
            "out_of_range": "extend",
            "lowest_wheel": 1,
            "foldback_db_per_octave": 0.0,
            "noise_click": 1.1,
            "key_click_model": {
                "contact_bounce": 0.95,
                "bounce_spread_ms": 1.0,
                "transformer_hz": 2350.0,
                "transformer_q": 1.5,
                "transformer_sag": 0.16,
            },
            "amp": {
                "drive": 0.48,
                "asymmetry": 0.50,
                "sag": 0.30,
                "pre_emphasis_hz": 360.0,
                "tone_lpf_hz": 5400.0,
                "shaper_curve": _default_shaper_curve(),
            },
            "rotary": _leslie_147_rotary(enabled=True),
        },
    },
    "hammond-a100": {
        "maker": "Hammond",
        "label": "Hammond A-100",
        "color": "#c05621",
        "tags": ["Hammond", "A-100", "Tonewheel", "Studio"],
        "description": "Clean studio Hammond A-100 tonewheel voicing with gentle leakage, low amp drive, and balanced rotary.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "key_taper": _vintage_key_taper(),
            "leakage": _uniform_leakage(0.004),
            "compartment_crosstalk": 0.008,
            "perc_cancel_1ft": True,
            "perc_normal_drawbar_drop_db": -3.0,
            "robbing_depth_db": -7.5,
            "out_of_range": "extend",
            "lowest_wheel": 1,
            "noise_click": 0.8,
            "key_click_model": {
                "contact_bounce": 0.65,
                "bounce_spread_ms": 0.75,
                "transformer_hz": 1950.0,
                "transformer_q": 1.2,
                "transformer_sag": 0.10,
            },
            "amp": {
                "drive": 0.12,
                "asymmetry": 0.30,
                "sag": 0.12,
                "pre_emphasis_hz": 280.0,
                "tone_lpf_hz": 6800.0,
                "shaper_curve": _warm_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=True),
        },
    },
    "hammond-xk": {
        "maker": "Hammond",
        "label": "Hammond XK/SK",
        "color": "#dd6b20",
        "tags": ["Hammond", "XK", "SK", "Clonewheel"],
        "description": "Hammond XK/SK digital clonewheel voicing: 1' cancel enabled, -3 dB percussion drop, no loudness robbing.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "perc_cancel_1ft": True,
            "perc_normal_drawbar_drop_db": -3.0,
            "robbing_depth_db": 0.0,
            "compartment_crosstalk": 0.0,
            "out_of_range": "extend",
            "lowest_wheel": 1,
            "amp": {
                "drive": 0.20,
                "asymmetry": 0.35,
                "sag": 0.15,
                "pre_emphasis_hz": 300.0,
                "tone_lpf_hz": 6400.0,
                "shaper_curve": _default_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=True),
        },
    },
    "nord-c2d": {
        "maker": "Nord",
        "label": "Nord C2D",
        "color": "#c53030",
        "tags": ["Nord", "C2D", "Tonewheel", "Clonewheel"],
        "description": "Nord C2D B3 tonewheel voicing: lowest_wheel 13 (16' folds below C2), 1' cancel off, "
                       "-3.10 dB percussion drop, exponential drawbar law, and Leslie 122 rotary.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "drawbar_law": [0.0, 3 / 127, 6 / 127, 13 / 127, 22 / 127, 39 / 127, 62 / 127, 87 / 127, 1.0],
            "perc_cancel_1ft": False,
            "perc_normal_drawbar_drop_db": -3.10,
            "robbing_depth_db": -6.0,
            "lowest_wheel": 13,
            "compartment_crosstalk": 0.006,
            "wave": [{"wheel": w, "cycle": _low_wheel_cycle(0.24, 0.10)} for w in range(1, 13)],
            "amp": {
                "drive": 0.25,
                "asymmetry": 0.38,
                "sag": 0.18,
                "pre_emphasis_hz": 340.0,
                "tone_lpf_hz": 6200.0,
                "shaper_curve": _default_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=True),
        },
    },
    "nord-organ3": {
        "maker": "Nord",
        "label": "Nord Organ 3",
        "color": "#e53e3e",
        "tags": ["Nord", "Organ 3", "Stage 4", "Tonewheel", "Clonewheel"],
        "description": "Nord Organ 3 / Stage 4 B3 tonewheel voicing: lowest_wheel 13, 1' cancel off, "
                       "-3.10 dB percussion drop, refined low-wheel harmonics, and Leslie 122 rotary.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "drawbar_law": [0.0, 3 / 127, 6 / 127, 13 / 127, 22 / 127, 39 / 127, 62 / 127, 87 / 127, 1.0],
            "perc_cancel_1ft": False,
            "perc_normal_drawbar_drop_db": -3.10,
            "robbing_depth_db": -6.0,
            "lowest_wheel": 13,
            "compartment_crosstalk": 0.005,
            "wave": [{"wheel": w, "cycle": _low_wheel_cycle(0.18, 0.08)} for w in range(1, 13)],
            "amp": {
                "drive": 0.24,
                "asymmetry": 0.36,
                "sag": 0.18,
                "pre_emphasis_hz": 330.0,
                "tone_lpf_hz": 6500.0,
                "shaper_curve": _default_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=True),
        },
    },
    "roland-vtw": {
        "maker": "Roland",
        "label": "Roland VTW",
        "color": "#2b6cb0",
        "tags": ["Roland", "VTW", "VK", "Tonewheel", "Clonewheel"],
        "description": "Roland Virtual Tone Wheel voicing: VK wheel levels, drawbar law D, -3.01 dB/oct foldback, "
                       "1' cancel off, -5.36 dB percussion drop, and VK rotary speaker.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "wheel_level": _vk_wheel_levels(),
            "drawbar_law": [0.0, 3 / 127, 6 / 127, 12 / 127, 21 / 127, 38 / 127, 63 / 127, 89 / 127, 1.0],
            "perc_cancel_1ft": False,
            "perc_normal_drawbar_drop_db": -5.36,
            "foldback_db_per_octave": -3.0103,
            "robbing_depth_db": -6.0,
            "lowest_wheel": 1,
            "amp": {
                "drive": 0.26,
                "asymmetry": 0.40,
                "sag": 0.20,
                "pre_emphasis_hz": 350.0,
                "tone_lpf_hz": 6000.0,
                "shaper_curve": _default_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=True),
        },
    },
    "korg-cx3": {
        "maker": "Korg",
        "label": "Korg CX-3",
        "color": "#2f855a",
        "tags": ["Korg", "CX-3", "Tonewheel", "Clonewheel"],
        "description": "Korg CX-3 Bright tonewheel voicing: CX-3 drawbar law, 0.0048 compartment crosstalk, "
                       "1' cancel on, and -6.3 dB loudness robbing.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "wheel_level": _rolled_wheels(0.0, -1.5, knee_wheel=68),
            "drawbar_law": [0.0, 3 / 128, 6 / 128, 13 / 128, 21 / 128, 39 / 128, 66 / 128, 91 / 128, 1.0],
            "compartment_crosstalk": 0.0048,
            "perc_cancel_1ft": True,
            "perc_normal_drawbar_drop_db": -3.0,
            "robbing_depth_db": -6.3,
            "foldback_db_per_octave": 0.0,
            "amp": {
                "drive": 0.30,
                "asymmetry": 0.44,
                "sag": 0.18,
                "pre_emphasis_hz": 380.0,
                "tone_lpf_hz": 6400.0,
                "shaper_curve": _default_shaper_curve(),
            },
            "rotary": _leslie_147_rotary(enabled=True),
        },
    },
    "korg-cx3-mellow": {
        "maker": "Korg",
        "label": "Korg CX-3 Mellow",
        "color": "#276749",
        "tags": ["Korg", "CX-3", "Mellow", "Tonewheel", "Clonewheel"],
        "description": "Korg CX-3 Mellow tonewheel voicing: warmer top-wheel roll-off, CX-3 drawbar law, "
                       "0.0048 compartment crosstalk, and -6.3 dB loudness robbing.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "wheel_level": _rolled_wheels(0.0, -5.5, knee_wheel=52),
            "drawbar_law": [0.0, 3 / 128, 6 / 128, 13 / 128, 21 / 128, 39 / 128, 66 / 128, 91 / 128, 1.0],
            "compartment_crosstalk": 0.0048,
            "perc_cancel_1ft": True,
            "perc_normal_drawbar_drop_db": -3.0,
            "robbing_depth_db": -6.3,
            "foldback_db_per_octave": 0.0,
            "amp": {
                "drive": 0.22,
                "asymmetry": 0.35,
                "sag": 0.16,
                "pre_emphasis_hz": 280.0,
                "tone_lpf_hz": 5200.0,
                "shaper_curve": _warm_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=True),
        },
    },
    "crumar-mojo": {
        "maker": "Crumar",
        "label": "Crumar Mojo",
        "color": "#744210",
        "tags": ["Crumar", "Mojo", "Tonewheel", "Clonewheel"],
        "description": "Crumar Mojo warm vintage tonewheel voicing with moderate leakage, silver-contact click bounce, "
                       "warm tube overdrive, and Leslie 122 rotary.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "key_taper": _vintage_key_taper(),
            "leakage": _uniform_leakage(0.012),
            "compartment_crosstalk": 0.012,
            "perc_cancel_1ft": True,
            "perc_normal_drawbar_drop_db": -3.0,
            "robbing_depth_db": -8.5,
            "noise_click": 1.05,
            "key_click_model": {
                "contact_bounce": 0.90,
                "bounce_spread_ms": 0.95,
                "transformer_hz": 2050.0,
                "transformer_q": 1.35,
                "transformer_sag": 0.15,
            },
            "amp": {
                "drive": 0.32,
                "asymmetry": 0.45,
                "sag": 0.26,
                "pre_emphasis_hz": 310.0,
                "tone_lpf_hz": 5600.0,
                "shaper_curve": _warm_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=True),
        },
    },
    "setbfree": {
        "maker": "setBfree",
        "label": "setBfree",
        "color": "#4a5568",
        "tags": ["setBfree", "Tonewheel", "Clonewheel"],
        "description": "setBfree DSP tonewheel organ defaults: 0.01 compartment crosstalk, 1' percussion cancel, "
                       "-4.3631697 dB normal percussion drawbar drop, and -9 dB key compression.",
        "generator": 0,
        "combo_voicing": 0,
        "voicing": {
            "compartment_crosstalk": 0.01,
            "perc_cancel_1ft": True,
            "perc_normal_drawbar_drop_db": -4.3631697,
            "robbing_depth_db": -9.0,
            "out_of_range": "extend",
            "lowest_wheel": 1,
            "amp": {
                "drive": 0.20,
                "asymmetry": 0.38,
                "sag": 0.18,
                "pre_emphasis_hz": 320.0,
                "tone_lpf_hz": 6000.0,
                "shaper_curve": _default_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=True),
        },
    },
    "vox-continental": {
        "maker": "Vox",
        "label": "Vox Continental",
        "color": "#d69e2e",
        "tags": ["Vox", "Continental", "Combo", "Transistor"],
        "description": "1960s Vox Continental transistor combo organ voicing with bright pulse dividers and combo amp grit.",
        "generator": 1,
        "combo_voicing": 0,
        "voicing": {
            "combo": _standard_combo_voicings(),
            "amp": {
                "drive": 0.22,
                "asymmetry": 0.40,
                "sag": 0.20,
                "pre_emphasis_hz": 360.0,
                "tone_lpf_hz": 6800.0,
                "shaper_curve": _default_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=False),
        },
    },
    "farfisa-compact": {
        "maker": "Farfisa",
        "label": "Farfisa Compact",
        "color": "#805ad5",
        "tags": ["Farfisa", "Compact", "Combo", "Transistor"],
        "description": "1960s Farfisa Compact transistor combo organ voicing with reedy bandpass divider tone.",
        "generator": 1,
        "combo_voicing": 1,
        "voicing": {
            "combo": _standard_combo_voicings(),
            "amp": {
                "drive": 0.25,
                "asymmetry": 0.42,
                "sag": 0.18,
                "pre_emphasis_hz": 400.0,
                "tone_lpf_hz": 6600.0,
                "shaper_curve": _default_shaper_curve(),
            },
            "rotary": _leslie_122_rotary(enabled=False),
        },
    },
}

PROFILE_ALIASES: dict[str, str] = {
    "b3": "hammond-b3",
    "b-3": "hammond-b3",
    "hammond": "hammond-b3",
    "c3": "hammond-c3",
    "c-3": "hammond-c3",
    "a100": "hammond-a100",
    "a-100": "hammond-a100",
    "xk": "hammond-xk",
    "sk": "hammond-xk",
    "hammond-sk": "hammond-xk",
    "c2d": "nord-c2d",
    "nord": "nord-c2d",
    "electro": "nord-c2d",
    "organ3": "nord-organ3",
    "stage4": "nord-organ3",
    "nord-stage4": "nord-organ3",
    "vtw": "roland-vtw",
    "vk": "roland-vtw",
    "roland": "roland-vtw",
    "roland-vk": "roland-vtw",
    "cx3": "korg-cx3",
    "cx-3": "korg-cx3",
    "korg": "korg-cx3",
    "cx3-mellow": "korg-cx3-mellow",
    "mojo": "crumar-mojo",
    "crumar": "crumar-mojo",
    "vox": "vox-continental",
    "farfisa": "farfisa-compact",
    "combo": "vox-continental",
}


def resolve_profile_name(name: str | None) -> str:
    """Resolve a profile name or alias to a canonical key in :data:`PROFILES`."""
    if not name:
        return "hammond-b3"
    key = name.strip().lower().replace("_", "-").replace(" ", "-")
    key = PROFILE_ALIASES.get(key, key)
    if key not in PROFILES:
        valid = ", ".join(sorted(PROFILES))
        raise ValueError(f"unknown clonewheel model profile {name!r} (expected one of: {valid})")
    return key


def get_profile(name: str | None) -> tuple[str, dict]:
    """Return ``(canonical_key, deep_copy_of_profile)``."""
    key = resolve_profile_name(name)
    return key, copy.deepcopy(PROFILES[key])


def _check_num(val, lo: float, hi: float, field: str) -> None:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise ValueError(f"{field} must be a finite number, got {val!r}")
    if val < lo or val > hi:
        raise ValueError(f"{field} is {val}: allowed range {lo} to {hi}")


def _check_int(val, lo: int, hi: int, field: str) -> None:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{field} must be an integer, got {val!r}")
    if val < lo or val > hi:
        raise ValueError(f"{field} is {val}: allowed range {lo} to {hi}")


def validate_voicing_doc(doc: dict) -> None:
    """Strictly validate a voicing document against ``org.oscairn.organ.voicing`` v1 (0.3.0 schema)."""
    if not isinstance(doc, dict):
        raise ValueError("voicing document must be a JSON object")
    unknown = set(doc) - _TOP_KEYS
    if unknown:
        raise ValueError(f"unknown voicing field(s): {', '.join(sorted(unknown))}")
    if doc.get("format") != VOICING_FORMAT:
        raise ValueError(f"format must be {VOICING_FORMAT!r}, got {doc.get('format')!r}")
    if doc.get("version") != VOICING_VERSION:
        raise ValueError(f"version must be {VOICING_VERSION}, got {doc.get('version')!r}")

    info = doc.get("info")
    if not isinstance(info, dict):
        raise ValueError("info must be an object")
    missing_info = _INFO_KEYS - set(info)
    if missing_info:
        raise ValueError(f"info missing required field(s): {', '.join(sorted(missing_info))}")
    extra_info = set(info) - _INFO_KEYS
    if extra_info:
        raise ValueError(f"info has unknown field(s): {', '.join(sorted(extra_info))}")
    if not isinstance(info["id"], str) or not (1 <= len(info["id"]) <= 64) or not _ID_RE.match(info["id"]):
        raise ValueError(f"info.id invalid: {info['id']!r}")
    if not isinstance(info["name"], str) or not (1 <= len(info["name"].encode("utf-8")) <= 256):
        raise ValueError(f"info.name invalid: {info['name']!r}")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in info["name"]):
        raise ValueError("info.name must not contain control characters")
    if not isinstance(info["description"], str) or len(info["description"].encode("utf-8")) > 4096:
        raise ValueError("info.description must be a string up to 4096 bytes")
    if not isinstance(info["tags"], list) or len(info["tags"]) > 32:
        raise ValueError("info.tags must be an array of at most 32 strings")
    for idx, tag in enumerate(info["tags"]):
        if not isinstance(tag, str) or not (1 <= len(tag.encode("utf-8")) <= 64):
            raise ValueError(f"info.tags[{idx}] invalid: {tag!r}")
    if not isinstance(info["color"], str) or not _COLOR_RE.match(info["color"]):
        raise ValueError(f"info.color invalid: {info['color']!r}")
    for key in ("revision", "parent", "hash"):
        if not isinstance(info[key], str) or len(info[key]) > 128:
            raise ValueError(f"info.{key} must be a string up to 128 chars")
    if info["origin"] is not None and not isinstance(info["origin"], dict):
        raise ValueError("info.origin must be null or an object")

    if "wheel_level" in doc:
        arr = doc["wheel_level"]
        if not isinstance(arr, list) or len(arr) != WHEEL_COUNT:
            raise ValueError(f"wheel_level must have {WHEEL_COUNT} items")
        for i, v in enumerate(arr):
            _check_num(v, 0.0, 4.0, f"wheel_level[{i}]")

    if "leakage" in doc:
        arr = doc["leakage"]
        if not isinstance(arr, list) or len(arr) != WHEEL_COUNT:
            raise ValueError(f"leakage must have {WHEEL_COUNT} items")
        for i, v in enumerate(arr):
            _check_num(v, 0.0, 1.0, f"leakage[{i}]")

    if "key_taper" in doc:
        arr = doc["key_taper"]
        if not isinstance(arr, list) or len(arr) != KEY_COUNT:
            raise ValueError(f"key_taper must have {KEY_COUNT} items")
        for i, v in enumerate(arr):
            _check_num(v, 0.0, 4.0, f"key_taper[{i}]")

    if "wave" in doc:
        waves = doc["wave"]
        if not isinstance(waves, list) or len(waves) > WHEEL_COUNT:
            raise ValueError(f"wave must be an array of at most {WHEEL_COUNT} entries")
        seen_wheels: set[int] = set()
        for i, entry in enumerate(waves):
            if not isinstance(entry, dict) or set(entry) != {"wheel", "cycle"}:
                raise ValueError(f"wave[{i}] must have only 'wheel' and 'cycle'")
            _check_int(entry["wheel"], 1, WHEEL_COUNT, f"wave[{i}].wheel")
            if entry["wheel"] in seen_wheels:
                raise ValueError(f"wave[{i}].wheel {entry['wheel']} listed more than once")
            seen_wheels.add(entry["wheel"])
            cyc = entry["cycle"]
            if not isinstance(cyc, list) or not (2 <= len(cyc) <= 4096):
                raise ValueError(f"wave[{i}].cycle must have 2 to 4096 samples")
            for j, s in enumerate(cyc):
                _check_num(s, -1.0, 1.0, f"wave[{i}].cycle[{j}]")

    if "noise_click" in doc:
        _check_num(doc["noise_click"], 0.0, 4.0, "noise_click")

    if "combo" in doc:
        combos = doc["combo"]
        if not isinstance(combos, list) or len(combos) != 2:
            raise ValueError("combo must have exactly 2 entries")
        for i, c in enumerate(combos):
            if not isinstance(c, dict) or set(c) != _COMBO_KEYS:
                raise ValueError(f"combo[{i}] must have keys {sorted(_COMBO_KEYS)}")
            if not isinstance(c["level"], list) or len(c["level"]) != 4:
                raise ValueError(f"combo[{i}].level must have 4 numbers")
            for j, v in enumerate(c["level"]):
                _check_num(v, 0.0, 1.0, f"combo[{i}].level[{j}]")
            if not isinstance(c["pulse"], list) or len(c["pulse"]) != 4:
                raise ValueError(f"combo[{i}].pulse must have 4 numbers")
            for j, v in enumerate(c["pulse"]):
                _check_num(v, 0.01, 0.99, f"combo[{i}].pulse[{j}]")
            flt = c["filter"]
            if not isinstance(flt, dict) or "type" not in flt:
                raise ValueError(f"combo[{i}].filter must be an object with 'type'")
            if flt["type"] == "bypass":
                if set(flt) != {"type"}:
                    raise ValueError(f"combo[{i}].filter bypass must not have extra keys")
            elif flt["type"] in ("lowpass", "highpass", "bandpass"):
                if set(flt) != {"type", "hz", "q"}:
                    raise ValueError(f"combo[{i}].filter must have type, hz, q")
                _check_num(flt["hz"], 20.0, 20000.0, f"combo[{i}].filter.hz")
                _check_num(flt["q"], 0.1, 20.0, f"combo[{i}].filter.q")
            else:
                raise ValueError(f"combo[{i}].filter.type invalid: {flt['type']!r}")
            _check_num(c["output"], 0.0, 4.0, f"combo[{i}].output")

    if "out_of_range" in doc:
        if doc["out_of_range"] not in ("extend", "fold"):
            raise ValueError(f"out_of_range must be 'extend' or 'fold', got {doc['out_of_range']!r}")

    if "compartment_crosstalk" in doc:
        _check_num(doc["compartment_crosstalk"], 0.0, 0.5, "compartment_crosstalk")

    if "perc_cancel_1ft" in doc and not isinstance(doc["perc_cancel_1ft"], bool):
        raise ValueError("perc_cancel_1ft must be a boolean")

    if "perc_normal_drawbar_drop_db" in doc:
        _check_num(doc["perc_normal_drawbar_drop_db"], -6.0, 0.0, "perc_normal_drawbar_drop_db")

    if "robbing_depth_db" in doc:
        _check_num(doc["robbing_depth_db"], -12.0, 0.0, "robbing_depth_db")

    if "drawbar_law" in doc:
        law = doc["drawbar_law"]
        if not isinstance(law, list) or len(law) != DRAWBAR_STEPS:
            raise ValueError(f"drawbar_law must have {DRAWBAR_STEPS} numbers")
        prev = -1.0
        for i, v in enumerate(law):
            _check_num(v, 0.0, 1.0, f"drawbar_law[{i}]")
            if v < prev:
                raise ValueError(f"drawbar_law must be non-decreasing at index {i}")
            prev = v
        if law[0] != 0.0 or law[-1] != 1.0:
            raise ValueError("drawbar_law must start at 0.0 and end at 1.0")

    if "foldback_db_per_octave" in doc:
        _check_num(doc["foldback_db_per_octave"], -12.0, 0.0, "foldback_db_per_octave")

    if "lowest_wheel" in doc:
        _check_int(doc["lowest_wheel"], 1, 13, "lowest_wheel")

    if "key_click_model" in doc:
        kc = doc["key_click_model"]
        if not isinstance(kc, dict):
            raise ValueError("key_click_model must be an object")
        extra = set(kc) - _KEY_CLICK_KEYS
        if extra:
            raise ValueError(f"key_click_model has unknown field(s): {', '.join(sorted(extra))}")
        bounds = {
            "contact_bounce": (0.0, 2.0),
            "bounce_spread_ms": (0.1, 3.0),
            "transformer_hz": (400.0, 6000.0),
            "transformer_q": (0.3, 6.0),
            "transformer_sag": (0.0, 0.5),
        }
        for k, (lo, hi) in bounds.items():
            if k in kc:
                _check_num(kc[k], lo, hi, f"key_click_model.{k}")

    if "amp" in doc:
        amp = doc["amp"]
        if not isinstance(amp, dict):
            raise ValueError("amp must be an object")
        extra = set(amp) - _AMP_KEYS
        if extra:
            raise ValueError(f"amp has unknown field(s): {', '.join(sorted(extra))}")
        bounds = {
            "drive": (0.0, 1.0),
            "asymmetry": (0.0, 1.0),
            "sag": (0.0, 1.0),
            "pre_emphasis_hz": (100.0, 2000.0),
            "tone_lpf_hz": (1500.0, 12000.0),
        }
        for k, (lo, hi) in bounds.items():
            if k in amp:
                _check_num(amp[k], lo, hi, f"amp.{k}")
        if "shaper_curve" in amp:
            sc = amp["shaper_curve"]
            if not isinstance(sc, list) or len(sc) != SHAPER_POINTS:
                raise ValueError(f"amp.shaper_curve must have {SHAPER_POINTS} numbers")
            prev = -1.0
            for i, v in enumerate(sc):
                _check_num(v, 0.0, 1.0, f"amp.shaper_curve[{i}]")
                if v < prev:
                    raise ValueError(f"amp.shaper_curve must be non-decreasing at index {i}")
                prev = v

    if "rotary" in doc:
        rot = doc["rotary"]
        if not isinstance(rot, dict):
            raise ValueError("rotary must be an object")
        extra = set(rot) - _ROTARY_KEYS
        if extra:
            raise ValueError(f"rotary has unknown field(s): {', '.join(sorted(extra))}")
        if "enabled" in rot and not isinstance(rot["enabled"], bool):
            raise ValueError("rotary.enabled must be a boolean")
        bounds = {
            "crossover_hz": (200.0, 2000.0),
            "horn_slow_hz": (0.2, 2.0),
            "horn_fast_hz": (3.0, 10.0),
            "drum_slow_hz": (0.2, 2.0),
            "drum_fast_hz": (3.0, 10.0),
            "horn_accel_s": (0.1, 5.0),
            "horn_decel_s": (0.1, 5.0),
            "drum_accel_s": (0.2, 8.0),
            "drum_decel_s": (0.2, 8.0),
            "horn_doppler": (0.0, 2.0),
            "drum_doppler": (0.0, 2.0),
            "horn_bright_hz": (1000.0, 8000.0),
            "horn_level": (0.0, 2.0),
            "drum_level": (0.0, 2.0),
            "mic_distance": (0.1, 2.0),
            "mic_angle_deg": (0.0, 180.0),
            "cabinet_resonance_hz": (80.0, 400.0),
            "cabinet_resonance_db": (0.0, 9.0),
            "cabinet_air": (0.0, 1.0),
        }
        for k, (lo, hi) in bounds.items():
            if k in rot:
                _check_num(rot[k], lo, hi, f"rotary.{k}")
        if "horn_polar_curve" in rot:
            pc = rot["horn_polar_curve"]
            if not isinstance(pc, list) or len(pc) != POLAR_POINTS:
                raise ValueError(f"rotary.horn_polar_curve must have {POLAR_POINTS} numbers")
            for i, v in enumerate(pc):
                _check_num(v, 0.0, 2.0, f"rotary.horn_polar_curve[{i}]")
