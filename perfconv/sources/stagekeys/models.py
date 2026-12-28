"""Multi-maker acoustic piano & electric piano voicing profiles and RFC 0052 model validators.

Defines data-driven physical-modeling profiles for well-known stage pianos and electric pianos
across makers (Steinway-style, Yamaha, Kawai, Nord, Korg, Casio, Rhodes-style, Wurlitzer-style,
Hohner Clavinet D6, and Electric Grand) conforming strictly to:

- ``org.oscairn.piano.model`` v1 (Oscairn Piano 0.3.2+, ``.opiano-model``)
- ``org.oscairn.ep.model`` v1 (Oscairn EP 0.4.0+, ``.oep-model``)
"""
import copy
import json
import math
import re

PIANO_MODEL_FORMAT = "org.oscairn.piano.model"
PIANO_MODEL_VERSION = 1
PIANO_MAX_BYTES = 1 << 20  # 1 MiB
PIANO_MAX_CURVE_POINTS = 12
PIANO_MAX_BOARD_MODES = 96

EP_MODEL_FORMAT = "org.oscairn.ep.model"
EP_MODEL_VERSION = 1
EP_MAX_BYTES = 64 * 1024  # 64 KiB
EP_MAX_MODES = 24

EP_KINDS = {"tine": 0, "reed": 1, "clavinet": 2}
EP_KIND_NAMES = {0: "tine", 1: "reed", 2: "clavinet"}
EP_CABINET_PRESETS = ("suitcase-4x10", "twin", "wurli-200a", "clavinet-d6", "direct")
EP_TREMOLO_SHAPES = ("optical-suitcase", "optical-reed", "sine", "triangle", "square")
CLAVINET_PICKUPS = ("CB", "CA", "DB", "DA")

_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_PIANO_TOP_KEYS = frozenset({
    "format", "version", "info", "source", "notes",
    "level", "tuning", "hammer", "strings", "damper", "soundboard",
})
_PIANO_INFO_KEYS = frozenset({
    "id", "name", "description", "tags", "color", "revision", "parent", "hash", "origin",
})
_PIANO_HAMMER_KEYS = frozenset({"mass", "stiffness", "exponent", "loss", "strikePoint", "knock"})
_PIANO_STRINGS_KEYS = frozenset({"partials", "mass", "inharmonicity", "decay", "highLoss", "detune"})
_PIANO_DAMPER_KEYS = frozenset({"start", "end", "curve", "highestDamped", "time"})
_PIANO_BOARD_MODE_KEYS = frozenset({"hz", "decay", "left", "right"})

_EP_TOP_KEYS = frozenset({
    "format", "version", "info", "source", "notes",
    "modes", "decay", "contact", "reach", "offset", "corner",
    "damper", "thump", "attack", "cabinet", "tremolo", "clavinet", "voicing", "level",
})
_EP_MODE_KEYS = frozenset({"ratio", "level", "decay"})
_EP_THUMP_KEYS = frozenset({"level", "hz", "decay", "noise"})
_EP_ATTACK_KEYS = frozenset({
    "thudLevel", "thudHz", "thudDecay",
    "clickLevel", "clickLoHz", "clickHiHz", "clickDecay",
})
_EP_CABINET_CURVE_KEYS = frozenset({
    "hpHz", "lpHz", "bodyHz", "bodyGain",
    "midLoHz", "midHiHz", "midGain",
    "presLoHz", "presHiHz", "presGain",
})
_EP_TREMOLO_KEYS = frozenset({"shape", "stereo"})
_EP_CLAVINET_KEYS = frozenset({"pickup", "rocker", "mute"})
_EP_ROCKER_KEYS = frozenset({"brilliant", "treble", "medium", "soft"})
_EP_VOICING_KEYS = frozenset({"key", "tune", "level", "bell", "bark"})


def _board_modes(
    base_hz: float = 95.0,
    decay_scale: float = 1.0,
    stereo_spread: float = 1.0,
    brightness: float = 1.0,
) -> list[dict]:
    """Generate a musically balanced set of 10 soundboard modal resonances."""
    ratios = [
        (1.00, 0.42, 0.95, 0.80),
        (1.48, 0.36, -0.72, 0.88),
        (2.12, 0.30, 0.84, -0.65),
        (2.85, 0.25, -0.60, -0.74),
        (3.72, 0.21, 0.70, 0.58),
        (4.88, 0.17, -0.52, 0.64),
        (6.40, 0.14, 0.56, -0.48),
        (8.60, 0.11, -0.42, 0.50),
        (12.2, 0.08, 0.38, 0.34),
        (18.5, 0.05, -0.28, 0.32),
    ]
    modes = []
    for idx, (ratio, decay, left, right) in enumerate(ratios):
        hz = round(min(15000.0, max(25.0, base_hz * ratio)), 2)
        dec = round(min(9.5, max(0.01, decay * decay_scale)), 4)
        hi_gain = brightness if idx >= 5 else 1.0
        mid = 0.5 * (left + right)
        side = 0.5 * (left - right) * stereo_spread
        l_val = round(max(-3.9, min(3.9, (mid + side) * hi_gain)), 4)
        r_val = round(max(-3.9, min(3.9, (mid - side) * hi_gain)), 4)
        modes.append({"hz": hz, "decay": dec, "left": l_val, "right": r_val})
    return modes


# ---------------------------------------------------------------------------
# Multi-maker Acoustic Piano profiles -> org.oscairn.piano.model v1
# ---------------------------------------------------------------------------

PIANO_PROFILES: dict[str, dict] = {
    "concert-grand": {
        "engine": "piano",
        "maker": "Multi-Maker",
        "label": "Concert Grand",
        "description": "Full 9-foot European concert grand voicing with deep bass sustain, low inharmonicity, and rich soundboard resonances.",
        "tags": ["Acoustic Piano", "Concert Grand", "Stage Keys"],
        "color": "#3A5A8C",
        "model": {
            "level": [[21, 0.5], [60, 0.0], [108, 1.5]],
            "tuning": {"stretch": [[21, -24.0], [36, -8.0], [60, 0.0], [84, 8.0], [108, 30.0]]},
            "hammer": {
                "mass": [[21, 0.0110], [60, 0.0068], [108, 0.0022]],
                "stiffness": [[21, 4.5e8], [60, 6.0e9], [108, 2.4e12]],
                "exponent": [[21, 2.3], [60, 2.7], [108, 3.1]],
                "loss": 0.28,
                "strikePoint": [[21, 0.125], [60, 0.118], [108, 0.078]],
                "knock": 0.0,
            },
            "strings": {
                "partials": 64,
                "mass": [[21, 0.105], [40, 0.022], [60, 0.0042], [108, 0.00024]],
                "inharmonicity": [[21, 0.00055], [40, 0.00028], [60, 0.00045], [108, 0.014]],
                "decay": [[21, 22.0], [48, 14.0], [60, 10.5], [84, 3.8], [108, 0.95]],
                "highLoss": 0.032,
                "detune": [[21, 0.3], [60, 0.85], [108, 2.1]],
            },
            "damper": {
                "start": 0.30,
                "end": 0.72,
                "curve": 2.0,
                "highestDamped": 88,
                "time": [[21, 0.55], [60, 0.24], [88, 0.11]],
            },
            "soundboard": {"modes": _board_modes(92.0, decay_scale=1.05, stereo_spread=1.05, brightness=1.0)},
        },
    },
    "yamaha-cfx": {
        "engine": "piano",
        "maker": "Yamaha",
        "label": "Japanese Concert Grand (CFX)",
        "description": "Crisp, focused Japanese concert grand voicing with firm hammer felt, singing treble projection, and clean unison tuning.",
        "tags": ["Yamaha", "Acoustic Piano", "Concert Grand"],
        "color": "#4C3B8B",
        "model": {
            "level": [[21, 0.0], [60, 0.5], [108, 2.5]],
            "tuning": {"stretch": [[21, -20.0], [36, -6.5], [60, 0.0], [84, 9.0], [108, 32.0]]},
            "hammer": {
                "mass": [[21, 0.0102], [60, 0.0062], [108, 0.0020]],
                "stiffness": [[21, 6.2e8], [60, 9.5e9], [108, 3.6e12]],
                "exponent": [[21, 2.45], [60, 2.85], [108, 3.25]],
                "loss": 0.23,
                "strikePoint": [[21, 0.120], [60, 0.112], [108, 0.072]],
                "knock": 1.2,
            },
            "strings": {
                "partials": 72,
                "mass": [[21, 0.098], [40, 0.020], [60, 0.0038], [108, 0.00022]],
                "inharmonicity": [[21, 0.00050], [40, 0.00025], [60, 0.00040], [108, 0.013]],
                "decay": [[21, 20.5], [48, 13.5], [60, 10.0], [84, 4.1], [108, 1.05]],
                "highLoss": 0.026,
                "detune": [[21, 0.25], [60, 0.65], [108, 1.75]],
            },
            "damper": {
                "start": 0.32,
                "end": 0.74,
                "curve": 1.85,
                "highestDamped": 88,
                "time": [[21, 0.48], [60, 0.21], [88, 0.095]],
            },
            "soundboard": {"modes": _board_modes(98.0, decay_scale=0.95, stereo_spread=1.0, brightness=1.18)},
        },
    },
    "kawai-sk-ex": {
        "engine": "piano",
        "maker": "Kawai",
        "label": "Shigeru Concert Grand (SK-EX)",
        "description": "Warm, lyrical concert grand voicing with supple felt loss, expressive mid-register bloom, and rounded upper harmonics.",
        "tags": ["Kawai", "Acoustic Piano", "Concert Grand"],
        "color": "#7B2D3B",
        "model": {
            "level": [[21, 0.8], [60, 0.2], [108, 1.0]],
            "tuning": {"stretch": [[21, -22.0], [36, -7.5], [60, 0.0], [84, 7.5], [108, 28.0]]},
            "hammer": {
                "mass": [[21, 0.0114], [60, 0.0070], [108, 0.0023]],
                "stiffness": [[21, 3.8e8], [60, 5.0e9], [108, 1.9e12]],
                "exponent": [[21, 2.25], [60, 2.60], [108, 2.95]],
                "loss": 0.34,
                "strikePoint": [[21, 0.128], [60, 0.122], [108, 0.082]],
                "knock": -1.5,
            },
            "strings": {
                "partials": 64,
                "mass": [[21, 0.108], [40, 0.023], [60, 0.0044], [108, 0.00025]],
                "inharmonicity": [[21, 0.00058], [40, 0.00030], [60, 0.00048], [108, 0.015]],
                "decay": [[21, 23.0], [48, 15.0], [60, 11.2], [84, 4.0], [108, 0.92]],
                "highLoss": 0.036,
                "detune": [[21, 0.35], [60, 0.95], [108, 2.2]],
            },
            "damper": {
                "start": 0.28,
                "end": 0.70,
                "curve": 2.1,
                "highestDamped": 88,
                "time": [[21, 0.58], [60, 0.26], [88, 0.12]],
            },
            "soundboard": {"modes": _board_modes(88.0, decay_scale=1.12, stereo_spread=1.08, brightness=0.92)},
        },
    },
    "nord-royal-grand": {
        "engine": "piano",
        "maker": "Nord",
        "label": "Stage Grand (Royal 3D)",
        "description": "Balanced close-miked stage grand voicing with punchy midrange presence, tight bass damping, and wide stereo image.",
        "tags": ["Nord", "Acoustic Piano", "Stage Grand"],
        "color": "#C42828",
        "model": {
            "level": [[21, -0.5], [60, 0.6], [108, 2.0]],
            "tuning": {"stretch": [[21, -18.0], [36, -6.0], [60, 0.0], [84, 7.5], [108, 26.0]]},
            "hammer": {
                "mass": [[21, 0.0105], [60, 0.0064], [108, 0.0021]],
                "stiffness": [[21, 5.2e8], [60, 7.8e9], [108, 2.9e12]],
                "exponent": [[21, 2.35], [60, 2.75], [108, 3.15]],
                "loss": 0.26,
                "strikePoint": [[21, 0.122], [60, 0.115], [108, 0.076]],
                "knock": 1.8,
            },
            "strings": {
                "partials": 64,
                "mass": [[21, 0.095], [40, 0.020], [60, 0.0039], [108, 0.00023]],
                "inharmonicity": [[21, 0.00062], [40, 0.00032], [60, 0.00050], [108, 0.016]],
                "decay": [[21, 18.5], [48, 12.5], [60, 9.2], [84, 3.5], [108, 0.88]],
                "highLoss": 0.030,
                "detune": [[21, 0.40], [60, 1.05], [108, 2.4]],
            },
            "damper": {
                "start": 0.34,
                "end": 0.76,
                "curve": 1.9,
                "highestDamped": 88,
                "time": [[21, 0.44], [60, 0.19], [88, 0.09]],
            },
            "soundboard": {"modes": _board_modes(102.0, decay_scale=0.90, stereo_spread=1.18, brightness=1.08)},
        },
    },
    "korg-berlin-grand": {
        "engine": "piano",
        "maker": "Korg",
        "label": "European Grand (SGX-2 Berlin)",
        "description": "Woody European grand piano voicing with resonant low-mid soundboard modes and expressive soft-to-forte dynamic bloom.",
        "tags": ["Korg", "Acoustic Piano", "European Grand"],
        "color": "#2E6A73",
        "model": {
            "level": [[21, 0.4], [60, 0.0], [108, 1.2]],
            "tuning": {"stretch": [[21, -23.0], [36, -8.0], [60, 0.0], [84, 8.5], [108, 29.0]]},
            "hammer": {
                "mass": [[21, 0.0112], [60, 0.0069], [108, 0.0022]],
                "stiffness": [[21, 4.2e8], [60, 5.8e9], [108, 2.3e12]],
                "exponent": [[21, 2.30], [60, 2.70], [108, 3.05]],
                "loss": 0.30,
                "strikePoint": [[21, 0.126], [60, 0.119], [108, 0.080]],
                "knock": 0.5,
            },
            "strings": {
                "partials": 64,
                "mass": [[21, 0.102], [40, 0.021], [60, 0.0041], [108, 0.00024]],
                "inharmonicity": [[21, 0.00056], [40, 0.00029], [60, 0.00046], [108, 0.015]],
                "decay": [[21, 21.0], [48, 13.8], [60, 10.2], [84, 3.7], [108, 0.90]],
                "highLoss": 0.034,
                "detune": [[21, 0.35], [60, 0.90], [108, 2.15]],
            },
            "damper": {
                "start": 0.30,
                "end": 0.72,
                "curve": 2.0,
                "highestDamped": 88,
                "time": [[21, 0.52], [60, 0.23], [88, 0.105]],
            },
            "soundboard": {"modes": _board_modes(90.0, decay_scale=1.08, stereo_spread=1.02, brightness=0.98)},
        },
    },
    "casio-celviano": {
        "engine": "piano",
        "maker": "Casio",
        "label": "Classic Grand (Celviano)",
        "description": "Even, transparent home and recital grand voicing with smooth register transitions and moderate unison chorus.",
        "tags": ["Casio", "Acoustic Piano", "Grand"],
        "color": "#26558F",
        "model": {
            "level": [[21, 0.0], [60, 0.0], [108, 1.0]],
            "tuning": {"stretch": [[21, -17.0], [36, -5.5], [60, 0.0], [84, 7.0], [108, 24.0]]},
            "hammer": {
                "mass": [[21, 0.0100], [60, 0.0063], [108, 0.0021]],
                "stiffness": [[21, 4.8e8], [60, 6.8e9], [108, 2.5e12]],
                "exponent": [[21, 2.30], [60, 2.68], [108, 3.05]],
                "loss": 0.29,
                "strikePoint": [[21, 0.123], [60, 0.116], [108, 0.078]],
                "knock": -0.8,
            },
            "strings": {
                "partials": 56,
                "mass": [[21, 0.094], [40, 0.020], [60, 0.0038], [108, 0.00022]],
                "inharmonicity": [[21, 0.00060], [40, 0.00031], [60, 0.00049], [108, 0.016]],
                "decay": [[21, 18.0], [48, 12.0], [60, 9.0], [84, 3.4], [108, 0.85]],
                "highLoss": 0.035,
                "detune": [[21, 0.25], [60, 0.70], [108, 1.80]],
            },
            "damper": {
                "start": 0.33,
                "end": 0.75,
                "curve": 2.0,
                "highestDamped": 88,
                "time": [[21, 0.46], [60, 0.21], [88, 0.095]],
            },
            "soundboard": {"modes": _board_modes(96.0, decay_scale=0.95, stereo_spread=0.95, brightness=1.02)},
        },
    },
    "upright-studio": {
        "engine": "piano",
        "maker": "Multi-Maker",
        "label": "Studio Upright",
        "description": "Intimate vertical studio upright voicing with shorter strings, higher bass inharmonicity, and woody cabinet knock.",
        "tags": ["Acoustic Piano", "Upright", "Studio"],
        "color": "#8A5A3B",
        "model": {
            "level": [[21, -0.5], [60, 0.5], [108, 2.5]],
            "tuning": {"stretch": [[21, -28.0], [36, -11.0], [60, 0.0], [84, 11.0], [108, 36.0]]},
            "hammer": {
                "mass": [[21, 0.0086], [60, 0.0054], [108, 0.0017]],
                "stiffness": [[21, 3.4e8], [60, 5.2e9], [108, 2.8e12]],
                "exponent": [[21, 2.20], [60, 2.65], [108, 3.10]],
                "loss": 0.32,
                "strikePoint": [[21, 0.118], [60, 0.110], [108, 0.072]],
                "knock": 2.6,
            },
            "strings": {
                "partials": 52,
                "mass": [[21, 0.082], [40, 0.017], [60, 0.0033], [108, 0.00019]],
                "inharmonicity": [[21, 0.00120], [40, 0.00055], [60, 0.00075], [108, 0.024]],
                "decay": [[21, 13.5], [48, 9.5], [60, 7.2], [84, 2.6], [108, 0.65]],
                "highLoss": 0.044,
                "detune": [[21, 0.55], [60, 1.35], [108, 3.1]],
            },
            "damper": {
                "start": 0.36,
                "end": 0.78,
                "curve": 2.2,
                "highestDamped": 84,
                "time": [[21, 0.42], [60, 0.18], [84, 0.085]],
            },
            "soundboard": {"modes": _board_modes(118.0, decay_scale=0.78, stereo_spread=0.82, brightness=0.94)},
        },
    },
    "felt-piano": {
        "engine": "piano",
        "maker": "Multi-Maker",
        "label": "Felt Piano",
        "description": "Soft felt-strip intimate piano with low hammer stiffness, high felt damping, muted high partials, and close mechanical warmth.",
        "tags": ["Acoustic Piano", "Felt", "Intimate"],
        "color": "#736B62",
        "model": {
            "level": [[21, 1.0], [60, 0.0], [108, -1.5]],
            "tuning": {"stretch": [[21, -22.0], [60, 0.0], [108, 25.0]]},
            "hammer": {
                "mass": [[21, 0.0095], [60, 0.0060], [108, 0.0020]],
                "stiffness": [[21, 9.0e7], [60, 1.2e9], [108, 4.5e11]],
                "exponent": [[21, 1.95], [60, 2.20], [108, 2.50]],
                "loss": 0.58,
                "strikePoint": [[21, 0.132], [60, 0.125], [108, 0.088]],
                "knock": 3.5,
            },
            "strings": {
                "partials": 40,
                "mass": [[21, 0.086], [60, 0.0035], [108, 0.00020]],
                "inharmonicity": [[21, 0.00095], [40, 0.00045], [108, 0.019]],
                "decay": [[21, 14.0], [60, 7.5], [108, 0.60]],
                "highLoss": 0.085,
                "detune": [[21, 0.45], [60, 1.15], [108, 2.6]],
            },
            "damper": {
                "start": 0.32,
                "end": 0.74,
                "curve": 2.0,
                "highestDamped": 86,
                "time": [[21, 0.48], [60, 0.22], [86, 0.10]],
            },
            "soundboard": {"modes": _board_modes(108.0, decay_scale=0.85, stereo_spread=0.85, brightness=0.68)},
        },
    },
}


# ---------------------------------------------------------------------------
# Multi-maker Electric Piano profiles -> org.oscairn.ep.model v1 (0.4.0)
# ---------------------------------------------------------------------------

EP_PROFILES: dict[str, dict] = {
    "rhodes-mk1-suitcase": {
        "engine": "ep",
        "kind": "tine",
        "maker": "Multi-Maker",
        "label": "70s Tine Suitcase (Mk I)",
        "description": "Classic mid-70s tine electric piano with warm fundamental, bell overtone, Suitcase 4x10 cabinet, and stereo optical autopan.",
        "tags": ["Electric Piano", "Tine", "Suitcase"],
        "color": "#B87333",
        "model": {
            "modes": [
                {"ratio": 1.0, "level": 1.0, "decay": 1.0},
                {"ratio": 6.27, "level": 0.22, "decay": 0.36},
                {"ratio": 17.55, "level": 0.075, "decay": 0.16},
                {"ratio": 34.39, "level": 0.025, "decay": 0.08},
            ],
            "decay": [18.5, 3.2],
            "contact": 0.48,
            "reach": 0.85,
            "offset": 0.48,
            "corner": 0.0,
            "damper": 0.16,
            "thump": {"level": 0.045, "hz": 88.0, "decay": 0.085, "noise": 760.0},
            "attack": {
                "thudLevel": 0.018, "thudHz": 185.0, "thudDecay": 0.022,
                "clickLevel": 0.024, "clickLoHz": 880.0, "clickHiHz": 2150.0, "clickDecay": 0.008,
            },
            "cabinet": "suitcase-4x10",
            "tremolo": {"shape": "optical-suitcase", "stereo": True},
            "level": 0.26,
        },
    },
    "rhodes-mk1-stage": {
        "engine": "ep",
        "kind": "tine",
        "maker": "Multi-Maker",
        "label": "70s Tine Stage (Mk I)",
        "description": "Stage tine electric piano through a Twin combo amp voicing with closer pickup bark and articulate midrange.",
        "tags": ["Electric Piano", "Tine", "Stage"],
        "color": "#9E5B28",
        "model": {
            "modes": [
                {"ratio": 1.0, "level": 1.0, "decay": 1.0},
                {"ratio": 6.32, "level": 0.25, "decay": 0.38},
                {"ratio": 17.70, "level": 0.088, "decay": 0.17},
                {"ratio": 34.60, "level": 0.030, "decay": 0.09},
            ],
            "decay": [17.0, 3.0],
            "contact": 0.42,
            "reach": 0.96,
            "offset": 0.44,
            "corner": 0.0,
            "damper": 0.15,
            "thump": {"level": 0.048, "hz": 92.0, "decay": 0.078, "noise": 820.0},
            "attack": {
                "thudLevel": 0.020, "thudHz": 195.0, "thudDecay": 0.020,
                "clickLevel": 0.028, "clickLoHz": 950.0, "clickHiHz": 2400.0, "clickDecay": 0.007,
            },
            "cabinet": "twin",
            "tremolo": {"shape": "optical-suitcase", "stereo": False},
            "level": 0.26,
        },
    },
    "rhodes-mk2-bright": {
        "engine": "ep",
        "kind": "tine",
        "maker": "Multi-Maker",
        "label": "80s Bright Tine (Mk II)",
        "description": "Bright early-80s tine electric piano with firmer hammer tips, shimmering bell modes, and direct studio clarity.",
        "tags": ["Electric Piano", "Tine", "Bright"],
        "color": "#4A7FA8",
        "model": {
            "modes": [
                {"ratio": 1.0, "level": 1.0, "decay": 1.0},
                {"ratio": 6.40, "level": 0.34, "decay": 0.45},
                {"ratio": 18.05, "level": 0.13, "decay": 0.22},
                {"ratio": 35.10, "level": 0.045, "decay": 0.11},
            ],
            "decay": [16.5, 3.4],
            "contact": 0.32,
            "reach": 0.90,
            "offset": 0.54,
            "corner": 0.0,
            "damper": 0.14,
            "thump": {"level": 0.036, "hz": 96.0, "decay": 0.070, "noise": 920.0},
            "attack": {
                "thudLevel": 0.014, "thudHz": 210.0, "thudDecay": 0.016,
                "clickLevel": 0.034, "clickLoHz": 1150.0, "clickHiHz": 3100.0, "clickDecay": 0.006,
            },
            "cabinet": "direct",
            "tremolo": {"shape": "sine", "stereo": True},
            "level": 0.25,
        },
    },
    "rhodes-sparkletop": {
        "engine": "ep",
        "kind": "tine",
        "maker": "Nord",
        "label": "Vintage Felt-Tip Tine (Sparkletop)",
        "description": "Late-60s felt-hammer tine electric piano with woody percussive onset, quick bell decay, and custom warm speaker curve.",
        "tags": ["Nord", "Electric Piano", "Tine", "Vintage"],
        "color": "#C43A3A",
        "model": {
            "modes": [
                {"ratio": 1.0, "level": 1.0, "decay": 1.0},
                {"ratio": 6.18, "level": 0.19, "decay": 0.26},
                {"ratio": 17.20, "level": 0.06, "decay": 0.11},
            ],
            "decay": [15.5, 2.7],
            "contact": 0.56,
            "reach": 0.92,
            "offset": 0.42,
            "corner": 0.0,
            "damper": 0.17,
            "thump": {"level": 0.055, "hz": 84.0, "decay": 0.095, "noise": 680.0},
            "attack": {
                "thudLevel": 0.026, "thudHz": 175.0, "thudDecay": 0.026,
                "clickLevel": 0.020, "clickLoHz": 720.0, "clickHiHz": 1800.0, "clickDecay": 0.009,
            },
            "cabinet": {
                "hpHz": 58.0, "lpHz": 4600.0,
                "bodyHz": 165.0, "bodyGain": 0.42,
                "midLoHz": 520.0, "midHiHz": 1450.0, "midGain": 0.28,
                "presLoHz": 2100.0, "presHiHz": 4200.0, "presGain": -0.18,
            },
            "tremolo": {"shape": "optical-suitcase", "stereo": True},
            "level": 0.27,
        },
    },
    "wurli-200a": {
        "engine": "ep",
        "kind": "reed",
        "maker": "Multi-Maker",
        "label": "Reed 200A (Wurlitzer)",
        "description": "Classic 70s electrostatic reed electric piano with gritty bark, built-in 200A speaker cabinet, and mono LDR optical tremolo.",
        "tags": ["Electric Piano", "Reed", "200A"],
        "color": "#3C6E47",
        "model": {
            "modes": [
                {"ratio": 1.0, "level": 1.0, "decay": 1.0},
                {"ratio": 6.22, "level": 0.16, "decay": 0.30},
                {"ratio": 17.40, "level": 0.055, "decay": 0.14},
            ],
            "decay": [11.5, 2.1],
            "contact": 0.36,
            "reach": 1.18,
            "offset": 0.36,
            "corner": 85.0,
            "damper": 0.12,
            "thump": {"level": 0.052, "hz": 115.0, "decay": 0.065, "noise": 1100.0},
            "attack": {
                "thudLevel": 0.022, "thudHz": 220.0, "thudDecay": 0.018,
                "clickLevel": 0.032, "clickLoHz": 1050.0, "clickHiHz": 2900.0, "clickDecay": 0.006,
            },
            "cabinet": "wurli-200a",
            "tremolo": {"shape": "optical-reed", "stereo": False},
            "level": 0.28,
        },
    },
    "wurli-140b": {
        "engine": "ep",
        "kind": "reed",
        "maker": "Multi-Maker",
        "label": "Early Reed 140B",
        "description": "Early-60s transistor reed electric piano with darker electrostatic voicing, softer transient, and woody cabinet resonance.",
        "tags": ["Electric Piano", "Reed", "Vintage"],
        "color": "#5C6E3C",
        "model": {
            "modes": [
                {"ratio": 1.0, "level": 1.0, "decay": 1.0},
                {"ratio": 6.10, "level": 0.13, "decay": 0.25},
                {"ratio": 17.00, "level": 0.04, "decay": 0.11},
            ],
            "decay": [10.5, 1.9],
            "contact": 0.44,
            "reach": 1.05,
            "offset": 0.40,
            "corner": 110.0,
            "damper": 0.14,
            "thump": {"level": 0.058, "hz": 105.0, "decay": 0.072, "noise": 900.0},
            "attack": {
                "thudLevel": 0.026, "thudHz": 200.0, "thudDecay": 0.022,
                "clickLevel": 0.022, "clickLoHz": 850.0, "clickHiHz": 2200.0, "clickDecay": 0.008,
            },
            "cabinet": {
                "hpHz": 75.0, "lpHz": 3900.0,
                "bodyHz": 190.0, "bodyGain": 0.48,
                "midLoHz": 600.0, "midHiHz": 1700.0, "midGain": 0.35,
                "presLoHz": 2000.0, "presHiHz": 3800.0, "presGain": -0.25,
            },
            "tremolo": {"shape": "optical-reed", "stereo": False},
            "level": 0.28,
        },
    },
    "clavinet-d6": {
        "engine": "ep",
        "kind": "clavinet",
        "maker": "Multi-Maker",
        "label": "Clavinet D6",
        "description": "Classic 70s electro-mechanical clavinet with crisp plucked harmonic series, CB pickup pair, and D6 preamp curve.",
        "tags": ["Electric Piano", "Clavinet", "Funk"],
        "color": "#A8562A",
        "model": {
            "modes": [
                {"ratio": 1.0, "level": 1.0, "decay": 1.0},
                {"ratio": 2.002, "level": 0.72, "decay": 0.85},
                {"ratio": 3.008, "level": 0.48, "decay": 0.70},
                {"ratio": 4.018, "level": 0.32, "decay": 0.58},
                {"ratio": 5.032, "level": 0.22, "decay": 0.46},
                {"ratio": 6.050, "level": 0.15, "decay": 0.36},
                {"ratio": 7.075, "level": 0.10, "decay": 0.28},
            ],
            "decay": [5.2, 1.1],
            "contact": 0.16,
            "reach": 0.78,
            "offset": 0.55,
            "corner": 0.0,
            "damper": 0.06,
            "thump": {"level": 0.068, "hz": 145.0, "decay": 0.045, "noise": 2400.0},
            "attack": {
                "thudLevel": 0.020, "thudHz": 260.0, "thudDecay": 0.012,
                "clickLevel": 0.055, "clickLoHz": 1600.0, "clickHiHz": 5400.0, "clickDecay": 0.005,
            },
            "cabinet": "clavinet-d6",
            "tremolo": {"shape": "triangle", "stereo": False},
            "clavinet": {
                "pickup": "CB",
                "rocker": {"brilliant": True, "treble": True, "medium": False, "soft": False},
                "mute": 0.0,
            },
            "level": 0.30,
        },
    },
    "clavinet-d6-muted": {
        "engine": "ep",
        "kind": "clavinet",
        "maker": "Multi-Maker",
        "label": "Clavinet D6 (Muted)",
        "description": "Tight funky Clavinet D6 with yarn mute bar engaged, CA pickup pair, and nasal treble rocker filter.",
        "tags": ["Electric Piano", "Clavinet", "Muted", "Funk"],
        "color": "#8E4420",
        "model": {
            "modes": [
                {"ratio": 1.0, "level": 1.0, "decay": 1.0},
                {"ratio": 2.002, "level": 0.68, "decay": 0.72},
                {"ratio": 3.008, "level": 0.44, "decay": 0.55},
                {"ratio": 4.018, "level": 0.28, "decay": 0.42},
                {"ratio": 5.032, "level": 0.18, "decay": 0.30},
            ],
            "decay": [3.2, 0.75],
            "contact": 0.15,
            "reach": 0.82,
            "offset": 0.52,
            "corner": 0.0,
            "damper": 0.05,
            "thump": {"level": 0.072, "hz": 150.0, "decay": 0.040, "noise": 2600.0},
            "attack": {
                "thudLevel": 0.022, "thudHz": 270.0, "thudDecay": 0.011,
                "clickLevel": 0.060, "clickLoHz": 1800.0, "clickHiHz": 5800.0, "clickDecay": 0.004,
            },
            "cabinet": "clavinet-d6",
            "tremolo": {"shape": "triangle", "stereo": False},
            "clavinet": {
                "pickup": "CA",
                "rocker": {"brilliant": True, "treble": True, "medium": True, "soft": False},
                "mute": 0.65,
            },
            "level": 0.30,
        },
    },
    "cp80-electric-grand": {
        "engine": "ep",
        "kind": "tine",
        "maker": "Yamaha",
        "label": "Electric Grand (CP-80)",
        "description": "Stage electric grand voicing with piezo-like string overtone series, fast percussive bass decay, and direct studio preamp curve.",
        "tags": ["Yamaha", "Electric Piano", "Electric Grand", "CP-80"],
        "color": "#394E78",
        "model": {
            "modes": [
                {"ratio": 1.0, "level": 1.0, "decay": 1.0},
                {"ratio": 2.004, "level": 0.62, "decay": 0.78},
                {"ratio": 3.012, "level": 0.36, "decay": 0.62},
                {"ratio": 4.028, "level": 0.22, "decay": 0.48},
                {"ratio": 5.050, "level": 0.12, "decay": 0.35},
            ],
            "decay": [9.5, 2.4],
            "contact": 0.28,
            "reach": 0.62,
            "offset": 0.68,
            "corner": 0.0,
            "damper": 0.14,
            "thump": {"level": 0.042, "hz": 100.0, "decay": 0.065, "noise": 1200.0},
            "attack": {
                "thudLevel": 0.024, "thudHz": 230.0, "thudDecay": 0.016,
                "clickLevel": 0.036, "clickLoHz": 1400.0, "clickHiHz": 4200.0, "clickDecay": 0.006,
            },
            "cabinet": {
                "hpHz": 45.0, "lpHz": 9500.0,
                "bodyHz": 140.0, "bodyGain": 0.22,
                "midLoHz": 700.0, "midHiHz": 2200.0, "midGain": 0.30,
                "presLoHz": 3000.0, "presHiHz": 7200.0, "presGain": 0.24,
            },
            "tremolo": {"shape": "sine", "stereo": True},
            "level": 0.28,
        },
    },
}

PROFILES: dict[str, dict] = {**PIANO_PROFILES, **EP_PROFILES}

PROFILE_ALIASES: dict[str, str] = {
    # Acoustic piano aliases
    "grand": "concert-grand",
    "steinway": "concert-grand",
    "white-grand": "concert-grand",
    "nord-white-grand": "concert-grand",
    "v-piano": "concert-grand",
    "cfx": "yamaha-cfx",
    "yamaha-grand": "yamaha-cfx",
    "cp88-cfx": "yamaha-cfx",
    "sk-ex": "kawai-sk-ex",
    "skex": "kawai-sk-ex",
    "kawai": "kawai-sk-ex",
    "royal-grand": "nord-royal-grand",
    "silver-grand": "nord-royal-grand",
    "nord-grand": "nord-royal-grand",
    "berlin-grand": "korg-berlin-grand",
    "sgx-2": "korg-berlin-grand",
    "korg-grand": "korg-berlin-grand",
    "celviano": "casio-celviano",
    "privia": "casio-celviano",
    "casio": "casio-celviano",
    "upright": "upright-studio",
    "felt": "felt-piano",
    # Electric piano aliases
    "tine": "rhodes-mk1-suitcase",
    "rhodes": "rhodes-mk1-suitcase",
    "mk1": "rhodes-mk1-suitcase",
    "suitcase": "rhodes-mk1-suitcase",
    "nefertiti": "rhodes-mk1-suitcase",
    "stage": "rhodes-mk1-stage",
    "mk1-stage": "rhodes-mk1-stage",
    "mk2": "rhodes-mk2-bright",
    "bright-tines": "rhodes-mk2-bright",
    "sparkletop": "rhodes-sparkletop",
    "reed": "wurli-200a",
    "wurlitzer": "wurli-200a",
    "wurli": "wurli-200a",
    "200a": "wurli-200a",
    "140b": "wurli-140b",
    "clavinet": "clavinet-d6",
    "d6": "clavinet-d6",
    "clavinet-muted": "clavinet-d6-muted",
    "cp80": "cp80-electric-grand",
    "cp-80": "cp80-electric-grand",
    "electric-grand": "cp80-electric-grand",
}


def resolve_profile_key(name: str | None) -> str:
    """Resolve a profile name or alias to a canonical key in :data:`PROFILES`."""
    if not name:
        return "concert-grand"
    norm = re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-")
    if norm in PROFILES:
        return norm
    if norm in PROFILE_ALIASES:
        return PROFILE_ALIASES[norm]
    for alias, target in PROFILE_ALIASES.items():
        if alias in norm:
            return target
    raise ValueError(f"unknown stage-keys profile {name!r} (known: {', '.join(sorted(PROFILES))})")


def get_profile(name: str | None) -> tuple[str, dict]:
    """Return ``(canonical_key, deep_copied_profile_dict)``."""
    key = resolve_profile_key(name)
    return key, copy.deepcopy(PROFILES[key])


# ---------------------------------------------------------------------------
# Strict schema validators matching the Rust plugins' exact rules
# ---------------------------------------------------------------------------

def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _check_range(field: str, v, lo: float, hi: float) -> float:
    if not _is_num(v) or not (lo <= float(v) <= hi):
        raise ValueError(f"{field}: {v!r} must be a number in {lo}..{hi}")
    return float(v)


def _check_int_range(field: str, v, lo: int, hi: int) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not (lo <= v <= hi):
        raise ValueError(f"{field}: {v!r} must be an integer in {lo}..{hi}")
    return v


def _check_piano_curve(field: str, pts, lo: float, hi: float) -> None:
    if not isinstance(pts, list) or not (1 <= len(pts) <= PIANO_MAX_CURVE_POINTS):
        raise ValueError(f"{field}: curve must have 1 to {PIANO_MAX_CURVE_POINTS} points")
    prev_key = -1.0
    for idx, p in enumerate(pts):
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise ValueError(f"{field}[{idx}]: must be [key, value]")
        k = _check_range(f"{field}[{idx}].key", p[0], 0.0, 127.0)
        if k <= prev_key:
            raise ValueError(f"{field}[{idx}]: keys must be strictly rising ({k} <= {prev_key})")
        prev_key = k
        _check_range(f"{field}[{idx}].value", p[1], lo, hi)


def validate_piano_model_doc(doc: dict) -> None:
    """Strictly validate an ``org.oscairn.piano.model`` v1 document."""
    if not isinstance(doc, dict):
        raise ValueError("piano model document must be a JSON object")
    unknown = set(doc) - _PIANO_TOP_KEYS
    if unknown:
        raise ValueError(f"piano model has unknown top-level field(s): {', '.join(sorted(unknown))}")
    if doc.get("format") != PIANO_MODEL_FORMAT:
        raise ValueError(f"format must be {PIANO_MODEL_FORMAT!r}")
    if doc.get("version") != PIANO_MODEL_VERSION:
        raise ValueError(f"version must be {PIANO_MODEL_VERSION}")

    info = doc.get("info")
    if not isinstance(info, dict):
        raise ValueError("info must be an object")
    unknown_info = set(info) - _PIANO_INFO_KEYS
    if unknown_info:
        raise ValueError(f"info has unknown field(s): {', '.join(sorted(unknown_info))}")
    mid = info.get("id")
    if not isinstance(mid, str) or not (1 <= len(mid) <= 64) or not _ID_RE.match(mid):
        raise ValueError("info.id must be 1..64 ASCII letters, digits, '.', '_' or '-'")
    name = info.get("name")
    if not isinstance(name, str) or not (1 <= len(name.encode("utf-8")) <= 256) or any(ord(c) < 0x20 or ord(c) == 0x7F for c in name):
        raise ValueError("info.name must be 1..256 bytes without control characters")

    source = doc.get("source")
    if source not in ("modeled", "hybrid", "sampled"):
        raise ValueError("source must be 'modeled', 'hybrid', or 'sampled'")
    if source == "modeled" and "notes" in doc:
        raise ValueError("a modeled piano may not have 'notes'")
    if source in ("hybrid", "sampled") and "notes" not in doc:
        raise ValueError("a hybrid or sampled piano must have 'notes'")

    if "level" in doc:
        _check_piano_curve("level", doc["level"], -24.0, 24.0)

    if "tuning" in doc:
        tuning = doc["tuning"]
        if not isinstance(tuning, dict) or (set(tuning) - {"stretch"}):
            raise ValueError("tuning may only contain 'stretch'")
        if "stretch" in tuning:
            _check_piano_curve("tuning.stretch", tuning["stretch"], -100.0, 100.0)

    if "hammer" in doc:
        h = doc["hammer"]
        if not isinstance(h, dict):
            raise ValueError("hammer must be an object")
        unk = set(h) - _PIANO_HAMMER_KEYS
        if unk:
            raise ValueError(f"hammer has unknown field(s): {', '.join(sorted(unk))}")
        if "mass" in h:
            _check_piano_curve("hammer.mass", h["mass"], 0.0001, 0.1)
        if "stiffness" in h:
            _check_piano_curve("hammer.stiffness", h["stiffness"], 1e6, 1e14)
        if "exponent" in h:
            _check_piano_curve("hammer.exponent", h["exponent"], 1.5, 5.0)
        if "loss" in h:
            _check_range("hammer.loss", h["loss"], 0.0, 0.9)
        if "strikePoint" in h:
            _check_piano_curve("hammer.strikePoint", h["strikePoint"], 0.01, 0.5)
        if "knock" in h:
            _check_range("hammer.knock", h["knock"], -60.0, 24.0)

    if "strings" in doc:
        s = doc["strings"]
        if not isinstance(s, dict):
            raise ValueError("strings must be an object")
        unk = set(s) - _PIANO_STRINGS_KEYS
        if unk:
            raise ValueError(f"strings has unknown field(s): {', '.join(sorted(unk))}")
        if "partials" in s:
            _check_int_range("strings.partials", s["partials"], 1, 80)
        if "mass" in s:
            _check_piano_curve("strings.mass", s["mass"], 0.00001, 1.0)
        if "inharmonicity" in s:
            _check_piano_curve("strings.inharmonicity", s["inharmonicity"], 0.0, 0.1)
        if "decay" in s:
            _check_piano_curve("strings.decay", s["decay"], 0.05, 120.0)
        if "highLoss" in s:
            _check_range("strings.highLoss", s["highLoss"], 0.0, 10.0)
        if "detune" in s:
            _check_piano_curve("strings.detune", s["detune"], 0.0, 50.0)

    if "damper" in doc:
        d = doc["damper"]
        if not isinstance(d, dict):
            raise ValueError("damper must be an object")
        unk = set(d) - _PIANO_DAMPER_KEYS
        if unk:
            raise ValueError(f"damper has unknown field(s): {', '.join(sorted(unk))}")
        d_start = _check_range("damper.start", d["start"], 0.0, 1.0) if "start" in d else None
        d_end = _check_range("damper.end", d["end"], 0.0, 1.0) if "end" in d else None
        if d_start is not None and d_end is not None and d_end <= d_start:
            raise ValueError(f"damper.end ({d_end}) must be greater than damper.start ({d_start})")
        if "curve" in d:
            _check_range("damper.curve", d["curve"], 0.5, 8.0)
        if "highestDamped" in d:
            _check_int_range("damper.highestDamped", d["highestDamped"], 21, 108)
        if "time" in d:
            _check_piano_curve("damper.time", d["time"], 0.01, 10.0)

    if "soundboard" in doc:
        sb = doc["soundboard"]
        if not isinstance(sb, dict) or (set(sb) - {"modes"}):
            raise ValueError("soundboard may only contain 'modes'")
        if "modes" in sb:
            modes = sb["modes"]
            if not isinstance(modes, list) or len(modes) > PIANO_MAX_BOARD_MODES:
                raise ValueError(f"soundboard.modes must be a list of at most {PIANO_MAX_BOARD_MODES} modes")
            for idx, m in enumerate(modes):
                if not isinstance(m, dict) or set(m) != _PIANO_BOARD_MODE_KEYS:
                    raise ValueError(f"soundboard.modes[{idx}] must have exactly hz, decay, left, right")
                _check_range(f"soundboard.modes[{idx}].hz", m["hz"], 20.0, 16000.0)
                _check_range(f"soundboard.modes[{idx}].decay", m["decay"], 0.005, 10.0)
                _check_range(f"soundboard.modes[{idx}].left", m["left"], -4.0, 4.0)
                _check_range(f"soundboard.modes[{idx}].right", m["right"], -4.0, 4.0)

    raw = json.dumps(doc).encode("utf-8")
    if len(raw) > PIANO_MAX_BYTES:
        raise ValueError(f"piano model JSON exceeds {PIANO_MAX_BYTES} bytes ({len(raw)})")


def validate_ep_model_doc(doc: dict) -> None:
    """Strictly validate an ``org.oscairn.ep.model`` v1 document (Oscairn EP 0.4.0)."""
    if not isinstance(doc, dict):
        raise ValueError("EP model document must be a JSON object")
    unknown = set(doc) - _EP_TOP_KEYS
    if unknown:
        raise ValueError(f"EP model has unknown top-level field(s): {', '.join(sorted(unknown))}")
    if doc.get("format") != EP_MODEL_FORMAT:
        raise ValueError(f"format must be {EP_MODEL_FORMAT!r}")
    if doc.get("version") != EP_MODEL_VERSION:
        raise ValueError(f"version must be {EP_MODEL_VERSION}")

    info = doc.get("info")
    if not isinstance(info, dict):
        raise ValueError("info must be an object")
    mid = info.get("id")
    if not isinstance(mid, str) or not (1 <= len(mid) <= 128) or not _ID_RE.match(mid):
        raise ValueError("info.id must be 1..128 ASCII letters, digits, '.', '_' or '-'")
    fits = info.get("fits")
    if not isinstance(fits, dict) or fits.get("type") not in (0, 1, 2) or isinstance(fits.get("type"), bool):
        raise ValueError("info.fits.type must be 0 (Tine), 1 (Reed), or 2 (Clavinet)")

    source = doc.get("source")
    if source not in ("modeled", "hybrid", "sampled"):
        raise ValueError("source must be 'modeled', 'hybrid', or 'sampled'")
    if source == "modeled" and "notes" in doc:
        raise ValueError("a modeled EP may not have 'notes'")
    if source in ("hybrid", "sampled") and "notes" not in doc:
        raise ValueError("a hybrid or sampled EP must have 'notes'")

    if "modes" in doc:
        modes = doc["modes"]
        if not isinstance(modes, list) or not (1 <= len(modes) <= EP_MAX_MODES):
            raise ValueError(f"modes must have 1 to {EP_MAX_MODES} entries")
        for idx, m in enumerate(modes):
            if not isinstance(m, dict) or set(m) != _EP_MODE_KEYS:
                raise ValueError(f"modes[{idx}] must have exactly ratio, level, decay")
            ratio = _check_range(f"modes[{idx}].ratio", m["ratio"], 0.1, 200.0)
            lvl = _check_range(f"modes[{idx}].level", m["level"], -4.0, 4.0)
            _check_range(f"modes[{idx}].decay", m["decay"], 0.001, 4.0)
            if idx == 0 and (abs(ratio - 1.0) > 1e-6 or abs(lvl - 1.0) > 1e-6):
                raise ValueError("modes[0] must have ratio=1.0 and level=1.0")

    if "decay" in doc:
        dec = doc["decay"]
        if not isinstance(dec, list) or len(dec) != 2:
            raise ValueError("decay must be [low_s, high_s]")
        _check_range("decay[0]", dec[0], 0.05, 60.0)
        _check_range("decay[1]", dec[1], 0.05, 60.0)

    if "contact" in doc:
        _check_range("contact", doc["contact"], 0.05, 10.0)
    if "reach" in doc:
        _check_range("reach", doc["reach"], 0.01, 4.0)
    if "offset" in doc:
        _check_range("offset", doc["offset"], 0.0, 4.0)
    if "corner" in doc:
        _check_range("corner", doc["corner"], 0.0, 5000.0)
    if "damper" in doc:
        _check_range("damper", doc["damper"], 0.01, 5.0)
    if "level" in doc:
        _check_range("level", doc["level"], 0.0, 4.0)

    if "thump" in doc:
        t = doc["thump"]
        if not isinstance(t, dict) or set(t) != _EP_THUMP_KEYS:
            raise ValueError("thump must have exactly level, hz, decay, noise")
        _check_range("thump.level", t["level"], 0.0, 1.0)
        _check_range("thump.hz", t["hz"], 20.0, 2000.0)
        _check_range("thump.decay", t["decay"], 0.005, 1.0)
        _check_range("thump.noise", t["noise"], 20.0, 10000.0)

    if "attack" in doc:
        a = doc["attack"]
        if not isinstance(a, dict):
            raise ValueError("attack must be an object")
        unk = set(a) - _EP_ATTACK_KEYS
        if unk:
            raise ValueError(f"attack has unknown field(s): {', '.join(sorted(unk))}")
        if "thudLevel" in a:
            _check_range("attack.thudLevel", a["thudLevel"], 0.0, 1.0)
        if "thudHz" in a:
            _check_range("attack.thudHz", a["thudHz"], 20.0, 2000.0)
        if "thudDecay" in a:
            _check_range("attack.thudDecay", a["thudDecay"], 0.002, 0.5)
        if "clickLevel" in a:
            _check_range("attack.clickLevel", a["clickLevel"], 0.0, 1.0)
        lo_hz = _check_range("attack.clickLoHz", a["clickLoHz"], 50.0, 12000.0) if "clickLoHz" in a else None
        hi_hz = _check_range("attack.clickHiHz", a["clickHiHz"], 100.0, 18000.0) if "clickHiHz" in a else None
        if lo_hz is not None and hi_hz is not None and hi_hz <= lo_hz:
            raise ValueError(f"attack.clickHiHz ({hi_hz}) must exceed attack.clickLoHz ({lo_hz})")
        if "clickDecay" in a:
            _check_range("attack.clickDecay", a["clickDecay"], 0.001, 0.2)

    if "cabinet" in doc:
        cab = doc["cabinet"]
        if isinstance(cab, str):
            if cab not in EP_CABINET_PRESETS:
                raise ValueError(f"cabinet preset {cab!r} must be one of {', '.join(EP_CABINET_PRESETS)}")
        elif isinstance(cab, dict):
            unk = set(cab) - _EP_CABINET_CURVE_KEYS
            if unk:
                raise ValueError(f"cabinet curve has unknown field(s): {', '.join(sorted(unk))}")
            hp = _check_range("cabinet.hpHz", cab["hpHz"], 10.0, 1000.0) if "hpHz" in cab else None
            lp = _check_range("cabinet.lpHz", cab["lpHz"], 500.0, 20000.0) if "lpHz" in cab else None
            if hp is not None and lp is not None and lp <= hp:
                raise ValueError(f"cabinet.lpHz ({lp}) must exceed cabinet.hpHz ({hp})")
            if "bodyHz" in cab:
                _check_range("cabinet.bodyHz", cab["bodyHz"], 20.0, 1000.0)
            if "bodyGain" in cab:
                _check_range("cabinet.bodyGain", cab["bodyGain"], -2.0, 2.0)
            mlo = _check_range("cabinet.midLoHz", cab["midLoHz"], 50.0, 8000.0) if "midLoHz" in cab else None
            mhi = _check_range("cabinet.midHiHz", cab["midHiHz"], 100.0, 12000.0) if "midHiHz" in cab else None
            if mlo is not None and mhi is not None and mhi <= mlo:
                raise ValueError(f"cabinet.midHiHz ({mhi}) must exceed cabinet.midLoHz ({mlo})")
            if "midGain" in cab:
                _check_range("cabinet.midGain", cab["midGain"], -2.0, 2.0)
            plo = _check_range("cabinet.presLoHz", cab["presLoHz"], 200.0, 12000.0) if "presLoHz" in cab else None
            phi = _check_range("cabinet.presHiHz", cab["presHiHz"], 400.0, 18000.0) if "presHiHz" in cab else None
            if plo is not None and phi is not None and phi <= plo:
                raise ValueError(f"cabinet.presHiHz ({phi}) must exceed cabinet.presLoHz ({plo})")
            if "presGain" in cab:
                _check_range("cabinet.presGain", cab["presGain"], -2.0, 2.0)
        else:
            raise ValueError("cabinet must be a preset name or curve object")

    if "tremolo" in doc:
        tr = doc["tremolo"]
        if not isinstance(tr, dict):
            raise ValueError("tremolo must be an object")
        unk = set(tr) - _EP_TREMOLO_KEYS
        if unk:
            raise ValueError(f"tremolo has unknown field(s): {', '.join(sorted(unk))}")
        if "shape" in tr and tr["shape"] not in EP_TREMOLO_SHAPES:
            raise ValueError(f"tremolo.shape must be one of {', '.join(EP_TREMOLO_SHAPES)}")
        if "stereo" in tr and not isinstance(tr["stereo"], bool):
            raise ValueError("tremolo.stereo must be a boolean")

    if "clavinet" in doc:
        cl = doc["clavinet"]
        if not isinstance(cl, dict):
            raise ValueError("clavinet must be an object")
        unk = set(cl) - _EP_CLAVINET_KEYS
        if unk:
            raise ValueError(f"clavinet has unknown field(s): {', '.join(sorted(unk))}")
        if "pickup" in cl and cl["pickup"] not in CLAVINET_PICKUPS:
            raise ValueError(f"clavinet.pickup must be one of {', '.join(CLAVINET_PICKUPS)}")
        if "mute" in cl:
            _check_range("clavinet.mute", cl["mute"], 0.0, 1.0)
        if "rocker" in cl:
            rk = cl["rocker"]
            if not isinstance(rk, dict):
                raise ValueError("clavinet.rocker must be an object")
            runk = set(rk) - _EP_ROCKER_KEYS
            if runk:
                raise ValueError(f"clavinet.rocker has unknown field(s): {', '.join(sorted(runk))}")
            for k, v in rk.items():
                if not isinstance(v, bool):
                    raise ValueError(f"clavinet.rocker.{k} must be a boolean")

    if "voicing" in doc:
        vs = doc["voicing"]
        if not isinstance(vs, list):
            raise ValueError("voicing must be a list")
        seen: set[int] = set()
        for idx, entry in enumerate(vs):
            if not isinstance(entry, dict):
                raise ValueError(f"voicing[{idx}] must be an object")
            unk = set(entry) - _EP_VOICING_KEYS
            if unk:
                raise ValueError(f"voicing[{idx}] has unknown field(s): {', '.join(sorted(unk))}")
            if "key" not in entry:
                raise ValueError(f"voicing[{idx}] missing 'key'")
            key = _check_int_range(f"voicing[{idx}].key", entry["key"], 0, 127)
            if key in seen:
                raise ValueError(f"voicing[{idx}]: duplicate MIDI key {key}")
            seen.add(key)
            if "tune" in entry:
                _check_range(f"voicing[{idx}].tune", entry["tune"], -100.0, 100.0)
            if "level" in entry:
                _check_range(f"voicing[{idx}].level", entry["level"], -24.0, 24.0)
            if "bell" in entry:
                _check_range(f"voicing[{idx}].bell", entry["bell"], -24.0, 24.0)
            if "bark" in entry:
                _check_range(f"voicing[{idx}].bark", entry["bark"], -24.0, 24.0)

    raw = json.dumps(doc).encode("utf-8")
    if len(raw) > EP_MAX_BYTES:
        raise ValueError(f"EP model JSON exceeds {EP_MAX_BYTES} bytes ({len(raw)})")
