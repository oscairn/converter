"""Parsers and typed IR for open/standard clonewheel organ formats.

Supported input formats:
- setBfree ``.cfg`` (engine/voicing/overdrive/Leslie config) and ``.pgm`` (program bank)
- Open Clonewheel JSON (``.json``)
- Open Clonewheel TOML (``.toml``, via stdlib ``tomllib``)
- Standard Clonewheel MIDI SysEx dumps (``.syx``, open ``F0 7D`` tonewheel parameter dumps)
"""
from dataclasses import dataclass, field
import ast
import json
import os
import re

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 fallback
    tomllib = None

from . import models


class ClonewheelFormatError(ValueError):
    """Raised when a clonewheel input file cannot be parsed."""


VIBRATO_LABELS: dict[str, int] = {
    "off": 0, "0": 0, "none": 0,
    "v1": 1, "1": 1,
    "v2": 2, "2": 2,
    "v3": 3, "3": 3,
    "c1": 4, "4": 4,
    "c2": 5, "5": 5,
    "c3": 6, "6": 6,
    "pitch": 7, "7": 7,
}
VIBRATO_NAMES: dict[int, str] = {
    0: "off", 1: "v1", 2: "v2", 3: "v3", 4: "c1", 5: "c2", 6: "c3", 7: "pitch",
}

ROTARY_SPEED_LABELS: dict[str, int] = {
    "slow": 0, "chorale": 0, "0": 0,
    "fast": 1, "tremolo": 1, "1": 1,
    "brake": 2, "stop": 2, "off": 2, "2": 2,
}
ROTARY_SPEED_NAMES: dict[int, str] = {0: "slow", 1: "fast", 2: "brake"}

# Open Clonewheel SysEx framing (Non-Commercial / Educational Manufacturer ID 0x7D):
#   F0 7D 'O' 'R' 'G' <ver=1> <maker_idx> <name[16]>
#   <9 drawbars 0..8> <perc_flags> <vibrato 0..7> <key_click 0..10>
#   <volume 0..127> <overdrive 0..127> <rotary_flags> <generator_flags>
#   <checksum> F7
SYX_HEADER = bytes([0xF0, 0x7D, ord("O"), ord("R"), ord("G"), 0x01])
SYX_MAKER_IDS = (
    "hammond-b3", "hammond-c3", "hammond-a100", "hammond-xk",
    "nord-c2d", "nord-organ3", "roland-vtw", "korg-cx3",
    "korg-cx3-mellow", "crumar-mojo", "setbfree",
    "vox-continental", "farfisa-compact",
)


@dataclass
class ClonewheelPatch:
    """One playable clonewheel registration / preset."""

    name: str = "Organ"
    program: int | None = None
    drawbars: tuple[int, ...] = (8, 8, 8, 0, 0, 0, 0, 0, 0)
    perc_on: bool = False
    perc_harmonic: str = "2nd"      # "2nd" or "3rd"
    perc_decay: str = "fast"        # "fast" or "slow"
    perc_level: str = "soft"        # "soft" or "normal"
    perc_trigger: str = "single"    # "single" or "multi"
    perc_source: str = "wheel"      # "wheel" or "oscillator"
    vibrato_chorus: str = "off"     # off, v1..v3, c1..c3, pitch
    volume: float = 0.7             # 0.0..1.0
    key_click: int = 3              # 0..10
    generator: str | None = None    # "tonewheel" or "transistor" (None = profile default)
    combo_voicing: str | None = None  # "vox" or "farfisa" (None = profile default)
    out_of_range: str | None = None   # "extend" or "fold" (None = voicing default)
    robbing_depth_db: float | None = None
    perc_cancel_1ft: bool | None = None
    perc_normal_drawbar_drop_db: float | None = None
    overdrive: float | None = None  # 0.0..1.0 (None = voicing amp.drive)
    rotary_enabled: bool | None = None
    rotary_speed: str = "slow"      # "slow", "fast", "brake"


@dataclass
class ClonewheelBank:
    """A parsed clonewheel instrument definition: base profile, voicing overrides, and presets."""

    name: str = "Clonewheel Organ"
    source_format: str = "json"
    profile: str = "hammond-b3"
    description: str = ""
    tags: list[str] = field(default_factory=list)
    color: str = ""
    voicing_overrides: dict = field(default_factory=dict)
    presets: list[ClonewheelPatch] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _clamp_int(val: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(val)))


def _clamp_float(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def parse_drawbars(raw) -> tuple[int, ...]:
    """Parse drawbars from a 9-digit string (``'888000000'``), spaced text, or 9-element sequence."""
    if isinstance(raw, str):
        s = raw.strip().strip('"').strip("'")
        digits = [int(ch) for ch in s if ch.isdigit()]
        if len(digits) == 9:
            return tuple(_clamp_int(d, 0, 8) for d in digits)
        parts = re.split(r"[\s,;]+", s)
        if len(parts) == 9 and all(p.isdigit() for p in parts):
            return tuple(_clamp_int(int(p), 0, 8) for p in parts)
        raise ClonewheelFormatError(f"drawbars must have 9 steps (0..8), got {raw!r}")
    if isinstance(raw, (list, tuple)) and len(raw) == 9:
        return tuple(_clamp_int(int(x), 0, 8) for x in raw)
    raise ClonewheelFormatError(f"drawbars must have 9 steps (0..8), got {raw!r}")


def _parse_bool(raw) -> bool:
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in ("1", "true", "on", "yes", "y", "enable", "enabled"):
        return True
    if s in ("0", "false", "off", "no", "n", "disable", "disabled"):
        return False
    raise ClonewheelFormatError(f"cannot parse boolean value {raw!r}")


def _decode_text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


# ---------------------------------------------------------------------------
# setBfree .cfg parser & formatter
# ---------------------------------------------------------------------------

def parse_setbfree_cfg(data: bytes, source_name: str = "") -> ClonewheelBank:
    """Parse a setBfree ``.cfg`` configuration file into a :class:`ClonewheelBank`."""
    text = _decode_text(data)
    stem = os.path.splitext(os.path.basename(source_name))[0] if source_name else "setBfree Organ"
    voicing: dict = {}
    amp: dict = {}
    rotary: dict = {}
    patch = ClonewheelPatch(name=stem)
    warnings: list[str] = []
    parsed_keys = 0

    for lineno, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if "=" not in line:
            warnings.append(f"line {lineno}: ignored non key=value entry {line!r}")
            continue
        key, val = (p.strip() for p in line.split("=", 1))
        k = key.lower()
        parsed_keys += 1
        try:
            if k == "osc.compartment-crosstalk":
                voicing["compartment_crosstalk"] = _clamp_float(float(val), 0.0, 0.5)
            elif k in ("osc.transformer-crosstalk", "osc.terminalstrip-crosstalk", "osc.wiring-crosstalk"):
                # Combine secondary crosstalk sources conservatively into compartment_crosstalk if unset
                cur = voicing.get("compartment_crosstalk", 0.0)
                voicing["compartment_crosstalk"] = _clamp_float(max(cur, float(val)), 0.0, 0.5)
                warnings.append(f"{key}={val} mapped onto compartment_crosstalk")
            elif k == "osc.percussion.bus":
                voicing["perc_cancel_1ft"] = int(val) == 8
            elif k == "osc.percussion.normalgain":
                g = max(0.5, min(1.0, float(val)))
                import math
                voicing["perc_normal_drawbar_drop_db"] = round(_clamp_float(20.0 * math.log10(g), -6.0, 0.0), 6)
            elif k == "osc.keycompression":
                voicing["robbing_depth_db"] = -9.0 if _parse_bool(val) else 0.0
            elif k == "osc.attack.click.level":
                lvl = _clamp_float(float(val), 0.0, 4.0)
                voicing["noise_click"] = lvl
                patch.key_click = _clamp_int(round(lvl * 3.0), 0, 10)
            elif k == "osc.release.click.level":
                warnings.append(f"{key}={val}: release click shares key_click_model / noise_click")
            elif k == "overdrive.inputgain":
                # setBfree default inputgain ~0.3..3.5 -> drive 0..1
                amp["drive"] = round(_clamp_float((float(val) - 0.2) / 3.0, 0.0, 1.0), 4)
                patch.overdrive = amp["drive"]
            elif k == "overdrive.character":
                amp["asymmetry"] = round(_clamp_float(float(val) / 127.0, 0.0, 1.0), 4)
            elif k == "whirl.bypass":
                rotary["enabled"] = not _parse_bool(val)
                patch.rotary_enabled = rotary["enabled"]
            elif k == "whirl.speed":
                sp = val.lower()
                patch.rotary_speed = ROTARY_SPEED_NAMES.get(ROTARY_SPEED_LABELS.get(sp, 0), "slow")
            elif k == "whirl.horn.slowrpm":
                rotary["horn_slow_hz"] = round(_clamp_float(float(val) / 60.0, 0.2, 2.0), 4)
            elif k == "whirl.horn.fastrpm":
                rotary["horn_fast_hz"] = round(_clamp_float(float(val) / 60.0, 3.0, 10.0), 4)
            elif k == "whirl.drum.slowrpm":
                rotary["drum_slow_hz"] = round(_clamp_float(float(val) / 60.0, 0.2, 2.0), 4)
            elif k == "whirl.drum.fastrpm":
                rotary["drum_fast_hz"] = round(_clamp_float(float(val) / 60.0, 3.0, 10.0), 4)
            elif k == "whirl.horn.acceleration":
                rotary["horn_accel_s"] = round(_clamp_float(float(val), 0.1, 5.0), 4)
            elif k == "whirl.horn.deceleration":
                rotary["horn_decel_s"] = round(_clamp_float(float(val), 0.1, 5.0), 4)
            elif k == "whirl.drum.acceleration":
                rotary["drum_accel_s"] = round(_clamp_float(float(val), 0.2, 8.0), 4)
            elif k == "whirl.drum.deceleration":
                rotary["drum_decel_s"] = round(_clamp_float(float(val), 0.2, 8.0), 4)
            elif k == "whirl.crossover":
                rotary["crossover_hz"] = round(_clamp_float(float(val), 200.0, 2000.0), 2)
            elif k == "whirl.horn.level":
                rotary["horn_level"] = round(_clamp_float(float(val), 0.0, 2.0), 4)
            elif k == "whirl.drum.level":
                rotary["drum_level"] = round(_clamp_float(float(val), 0.0, 2.0), 4)
            elif k == "whirl.mic.distance":
                rotary["mic_distance"] = round(_clamp_float(float(val), 0.1, 2.0), 4)
            elif k == "whirl.mic.angle":
                rotary["mic_angle_deg"] = round(_clamp_float(float(val), 0.0, 180.0), 2)
            elif k == "pgm.drawbarsupper":
                patch.drawbars = parse_drawbars(val)
            else:
                warnings.append(f"unmapped setBfree cfg key {key!r}")
        except (ValueError, ClonewheelFormatError) as exc:
            warnings.append(f"line {lineno} ({key}): {exc}")

    if parsed_keys == 0:
        raise ClonewheelFormatError("setBfree .cfg contains no configuration entries")
    if amp:
        voicing["amp"] = amp
    if rotary:
        voicing["rotary"] = rotary

    return ClonewheelBank(
        name=stem,
        source_format="setbfree-cfg",
        profile="setbfree",
        description=f"Converted from setBfree .cfg ({os.path.basename(source_name) or 'config'})",
        tags=["setBfree", "Clonewheel"],
        voicing_overrides=voicing,
        presets=[patch],
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# setBfree .pgm parser & formatter
# ---------------------------------------------------------------------------

_PGM_ENTRY_RE = re.compile(r"(\d+)\s*\{([^}]*)\}", re.DOTALL)
_PGM_KV_RE = re.compile(r'([A-Za-z0-9_.-]+)\s*=\s*(?:"([^"]*)"|([^\s,}]+))')


def parse_setbfree_pgm(data: bytes, source_name: str = "", cfg_bank: ClonewheelBank | None = None) -> ClonewheelBank:
    """Parse a setBfree ``.pgm`` program bank into a :class:`ClonewheelBank`."""
    text = _decode_text(data)
    # Strip # comments
    cleaned = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    stem = os.path.splitext(os.path.basename(source_name))[0] if source_name else "setBfree Bank"
    presets: list[ClonewheelPatch] = []
    warnings: list[str] = list(cfg_bank.warnings) if cfg_bank else []

    for match in _PGM_ENTRY_RE.finditer(cleaned):
        prog_num = int(match.group(1))
        body = match.group(2)
        patch = ClonewheelPatch(name=f"Program {prog_num}", program=prog_num)
        vib_upper_enabled = True
        for kv in _PGM_KV_RE.finditer(body):
            key = kv.group(1).lower()
            val = kv.group(2) if kv.group(2) is not None else kv.group(3)
            try:
                if key == "name":
                    patch.name = val.strip() or patch.name
                elif key in ("drawbarsupper", "drawbars"):
                    patch.drawbars = parse_drawbars(val)
                elif key in ("drawbarslower", "drawbarspedals"):
                    warnings.append(f"program {prog_num} ({patch.name}): {key} not carried (single-manual performance)")
                elif key == "perc":
                    patch.perc_on = _parse_bool(val)
                elif key == "percharm":
                    patch.perc_harmonic = "3rd" if val.lower() in ("3rd", "3", "third", "high") else "2nd"
                elif key == "percvol":
                    patch.perc_level = "normal" if val.lower() in ("normal", "norm", "high", "1") else "soft"
                elif key == "percspeed":
                    patch.perc_decay = "slow" if val.lower() in ("slow", "1") else "fast"
                elif key == "vibrato":
                    vl = val.lower()
                    if vl in VIBRATO_LABELS:
                        patch.vibrato_chorus = VIBRATO_NAMES[VIBRATO_LABELS[vl]]
                elif key == "vibratoupper":
                    vib_upper_enabled = _parse_bool(val)
                elif key == "overdrive":
                    if _parse_bool(val):
                        if patch.overdrive is None or patch.overdrive == 0.0:
                            patch.overdrive = 0.35
                    else:
                        patch.overdrive = 0.0
                elif key in ("overdrivedrive", "overdrive.inputgain"):
                    f = float(val)
                    patch.overdrive = round(_clamp_float(f / 127.0 if f > 1.0 else f, 0.0, 1.0), 4)
                elif key in ("rotaryspeed", "whirl.speed"):
                    sp = val.lower()
                    if sp in ROTARY_SPEED_LABELS:
                        patch.rotary_speed = ROTARY_SPEED_NAMES[ROTARY_SPEED_LABELS[sp]]
                        patch.rotary_enabled = True
                elif key == "keyclick":
                    patch.key_click = _clamp_int(int(float(val)), 0, 10)
                elif key == "volume":
                    f = float(val)
                    patch.volume = round(_clamp_float(f / 127.0 if f > 1.0 else f, 0.0, 1.0), 4)
                else:
                    warnings.append(f"program {prog_num}: unmapped key {key!r}")
            except (ValueError, ClonewheelFormatError) as exc:
                warnings.append(f"program {prog_num} ({key}): {exc}")
        if not vib_upper_enabled:
            patch.vibrato_chorus = "off"
        presets.append(patch)

    if not presets:
        raise ClonewheelFormatError("setBfree .pgm contains no valid program blocks")

    return ClonewheelBank(
        name=stem,
        source_format="setbfree-pgm",
        profile=cfg_bank.profile if cfg_bank else "setbfree",
        description=f"Converted from setBfree .pgm ({len(presets)} program(s))",
        tags=["setBfree", "Clonewheel"],
        voicing_overrides=dict(cfg_bank.voicing_overrides) if cfg_bank else {},
        presets=presets,
        warnings=warnings,
    )


def format_setbfree_pgm(presets: list[ClonewheelPatch]) -> str:
    """Serialize presets to setBfree ``.pgm`` text (used for round-trip tests)."""
    lines = []
    for idx, p in enumerate(presets, 1):
        num = p.program if p.program is not None else idx
        db = "".join(str(d) for d in p.drawbars)
        parts = [
            f'name="{p.name}"',
            f'drawbarsupper="{db}"',
            f"perc={'on' if p.perc_on else 'off'}",
            f"percharm={p.perc_harmonic}",
            f"percvol={p.perc_level}",
            f"percspeed={p.perc_decay}",
            f"vibrato={p.vibrato_chorus}",
            f"vibratoupper={'on' if p.vibrato_chorus != 'off' else 'off'}",
        ]
        if p.overdrive is not None:
            parts.append(f"overdrive={'on' if p.overdrive > 0 else 'off'}")
            parts.append(f"overdrivedrive={p.overdrive:.3f}")
        parts.append(f"rotaryspeed={p.rotary_speed}")
        lines.append(f"{num} {{ {', '.join(parts)} }}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Open Clonewheel JSON / TOML structured parser
# ---------------------------------------------------------------------------

def _parse_patch_dict(d: dict, fallback_name: str, warnings: list[str]) -> ClonewheelPatch:
    name = str(d.get("name") or fallback_name).strip() or fallback_name
    patch = ClonewheelPatch(name=name)
    if "program" in d and d["program"] is not None:
        patch.program = int(d["program"])
    if "drawbars" in d:
        patch.drawbars = parse_drawbars(d["drawbars"])

    perc = d.get("percussion")
    if isinstance(perc, dict):
        if "enabled" in perc:
            patch.perc_on = _parse_bool(perc["enabled"])
        if "harmonic" in perc:
            h = str(perc["harmonic"]).lower()
            patch.perc_harmonic = "3rd" if h in ("3rd", "3", "third") else "2nd"
        if "decay" in perc:
            dec = str(perc["decay"]).lower()
            patch.perc_decay = "slow" if dec in ("slow", "1") else "fast"
        if "level" in perc:
            lvl = str(perc["level"]).lower()
            patch.perc_level = "normal" if lvl in ("normal", "norm", "1") else "soft"
        if "trigger" in perc:
            tr = str(perc["trigger"]).lower()
            patch.perc_trigger = "multi" if tr in ("multi", "1") else "single"
        if "source" in perc:
            src = str(perc["source"]).lower()
            patch.perc_source = "oscillator" if src in ("oscillator", "osc", "1") else "wheel"
        if "cancel_1ft" in perc:
            patch.perc_cancel_1ft = _parse_bool(perc["cancel_1ft"])
        if "drawbar_drop_db" in perc:
            patch.perc_normal_drawbar_drop_db = _clamp_float(float(perc["drawbar_drop_db"]), -6.0, 0.0)
    elif isinstance(perc, bool):
        patch.perc_on = perc

    if "vibrato_chorus" in d:
        vl = str(d["vibrato_chorus"]).strip().lower()
        if vl in VIBRATO_LABELS:
            patch.vibrato_chorus = VIBRATO_NAMES[VIBRATO_LABELS[vl]]
        else:
            warnings.append(f"{name}: unknown vibrato_chorus {d['vibrato_chorus']!r}; defaulted to off")
    if "volume" in d:
        patch.volume = _clamp_float(float(d["volume"]), 0.0, 1.0)
    if "key_click" in d:
        patch.key_click = _clamp_int(int(round(float(d["key_click"]))), 0, 10)
    if "generator" in d and d["generator"] is not None:
        g = str(d["generator"]).strip().lower()
        patch.generator = "transistor" if g in ("transistor", "combo", "1") else "tonewheel"
    if "combo_voicing" in d and d["combo_voicing"] is not None:
        cv = str(d["combo_voicing"]).strip().lower()
        patch.combo_voicing = "farfisa" if "farfisa" in cv or cv == "1" else "vox"
    if "out_of_range" in d and d["out_of_range"] is not None:
        oor = str(d["out_of_range"]).strip().lower()
        if oor in ("extend", "fold"):
            patch.out_of_range = oor
    if "robbing_depth_db" in d and d["robbing_depth_db"] is not None:
        patch.robbing_depth_db = _clamp_float(float(d["robbing_depth_db"]), -12.0, 0.0)
    if "overdrive" in d and d["overdrive"] is not None:
        patch.overdrive = _clamp_float(float(d["overdrive"]), 0.0, 1.0)
    if "rotary_enabled" in d and d["rotary_enabled"] is not None:
        patch.rotary_enabled = _parse_bool(d["rotary_enabled"])
    if "rotary_speed" in d and d["rotary_speed"] is not None:
        rs = str(d["rotary_speed"]).strip().lower()
        patch.rotary_speed = ROTARY_SPEED_NAMES.get(ROTARY_SPEED_LABELS.get(rs, 0), "slow")
    return patch


def _parse_structured_doc(doc: dict, source_format: str, source_name: str = "") -> ClonewheelBank:
    if not isinstance(doc, dict):
        raise ClonewheelFormatError(f"{source_format} root must be an object/table")
    stem = os.path.splitext(os.path.basename(source_name))[0] if source_name else "Clonewheel Organ"
    warnings: list[str] = []

    info = doc.get("info") if isinstance(doc.get("info"), dict) else {}
    name = str(info.get("name") or doc.get("name") or stem).strip() or stem
    desc = str(info.get("description") or doc.get("description") or "")
    tags = [str(t) for t in (info.get("tags") or doc.get("tags") or []) if str(t).strip()]
    color = str(info.get("color") or doc.get("color") or "")

    raw_model = doc.get("model") or doc.get("profile") or doc.get("maker")
    profile = models.resolve_profile_name(str(raw_model)) if raw_model else "hammond-b3"

    # Voicing overrides: accept either nested `voicing: {...}` or direct top-level `.ovoicing` fields
    voicing_overrides: dict = {}
    if isinstance(doc.get("voicing"), dict):
        voicing_overrides.update(doc["voicing"])
    for key in (
        "wheel_level", "leakage", "key_taper", "wave", "noise_click", "combo",
        "out_of_range", "compartment_crosstalk", "perc_cancel_1ft",
        "perc_normal_drawbar_drop_db", "robbing_depth_db", "drawbar_law",
        "foldback_db_per_octave", "lowest_wheel", "key_click_model", "amp", "rotary",
    ):
        if key in doc and key not in voicing_overrides:
            voicing_overrides[key] = doc[key]

    presets: list[ClonewheelPatch] = []
    if isinstance(doc.get("presets"), list) and doc["presets"]:
        for idx, p in enumerate(doc["presets"], 1):
            if isinstance(p, dict):
                presets.append(_parse_patch_dict(p, f"{name} {idx}", warnings))
    elif isinstance(doc.get("patch"), dict):
        presets.append(_parse_patch_dict(doc["patch"], name, warnings))
    else:
        presets.append(_parse_patch_dict(doc, name, warnings))

    return ClonewheelBank(
        name=name,
        source_format=source_format,
        profile=profile,
        description=desc,
        tags=tags,
        color=color,
        voicing_overrides=voicing_overrides,
        presets=presets,
        warnings=warnings,
    )


def parse_json(data: bytes, source_name: str = "") -> ClonewheelBank:
    """Parse an Open Clonewheel JSON (or existing ``.ovoicing``) file."""
    try:
        doc = json.loads(_decode_text(data))
    except json.JSONDecodeError as exc:
        raise ClonewheelFormatError(f"invalid JSON: {exc}") from exc
    return _parse_structured_doc(doc, "json", source_name=source_name)


def _parse_toml_value(raw: str):
    """Minimal TOML scalar/array/inline-table value parser for Python 3.10 fallback."""
    s = raw.strip()
    if s in ("true", "false"):
        return s == "true"
    if s.startswith("{") and s.endswith("}"):
        inner = s[1:-1].strip()
        out = {}
        if not inner:
            return out
        for part in inner.split(","):
            if "=" not in part:
                raise ClonewheelFormatError(f"invalid inline table entry {part!r}")
            k, v = part.split("=", 1)
            out[k.strip().strip('"').strip("'")] = _parse_toml_value(v)
        return out
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_toml_value(item) for item in inner.split(",") if item.strip()]
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return ast.literal_eval(s)
    try:
        return int(s.replace("_", ""))
    except ValueError:
        pass
    try:
        return float(s.replace("_", ""))
    except ValueError as exc:
        raise ClonewheelFormatError(f"invalid TOML value {raw!r}") from exc


def _parse_toml_fallback(text: str) -> dict:
    """Zero-dependency TOML subset parser used when stdlib ``tomllib`` is unavailable (Python 3.10)."""
    root: dict = {}
    current = root
    for lineno, raw_line in enumerate(text.splitlines(), 1):
        # Strip # comments outside quotes
        in_str = None
        buf = []
        for ch in raw_line:
            if ch in ('"', "'") and (not buf or buf[-1] != "\\"):
                if in_str is None:
                    in_str = ch
                elif in_str == ch:
                    in_str = None
            elif ch == "#" and in_str is None:
                break
            buf.append(ch)
        line = "".join(buf).strip()
        if not line:
            continue
        if line.startswith("[[") and line.endswith("]]"):
            path = [p.strip() for p in line[2:-2].split(".")]
            target = root
            for key in path[:-1]:
                target = target.setdefault(key, {})
            arr = target.setdefault(path[-1], [])
            if not isinstance(arr, list):
                raise ClonewheelFormatError(f"TOML line {lineno}: {path[-1]!r} is not an array of tables")
            entry: dict = {}
            arr.append(entry)
            current = entry
        elif line.startswith("[") and line.endswith("]"):
            path = [p.strip() for p in line[1:-1].split(".")]
            target = root
            for key in path:
                target = target.setdefault(key, {})
            current = target
        elif "=" in line:
            key, val = line.split("=", 1)
            current[key.strip().strip('"').strip("'")] = _parse_toml_value(val)
        else:
            raise ClonewheelFormatError(f"TOML line {lineno}: unexpected syntax {line!r}")
    return root


def parse_toml(data: bytes, source_name: str = "") -> ClonewheelBank:
    """Parse an Open Clonewheel TOML file using stdlib ``tomllib`` (or Python 3.10 fallback)."""
    text = _decode_text(data)
    if tomllib is not None:
        try:
            doc = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ClonewheelFormatError(f"invalid TOML: {exc}") from exc
    else:
        doc = _parse_toml_fallback(text)
    return _parse_structured_doc(doc, "toml", source_name=source_name)


# ---------------------------------------------------------------------------
# Open Clonewheel MIDI SysEx (.syx) parser & packer
# ---------------------------------------------------------------------------

def _syx_checksum(payload: bytes) -> int:
    return (-sum(payload)) & 0x7F


def pack_syx(patch: ClonewheelPatch, profile: str = "hammond-b3") -> bytes:
    """Pack one :class:`ClonewheelPatch` into an open clonewheel MIDI SysEx message (``F0 7D ... F7``)."""
    canon = models.resolve_profile_name(profile)
    maker_idx = SYX_MAKER_IDS.index(canon) if canon in SYX_MAKER_IDS else 0
    raw_name = patch.name.encode("ascii", errors="replace")[:16].ljust(16, b" ")
    name_7bit = bytes(b & 0x7F for b in raw_name)
    bars = bytes(_clamp_int(d, 0, 8) for d in patch.drawbars[:9])
    perc_flags = (
        (1 if patch.perc_on else 0)
        | ((1 if patch.perc_harmonic == "3rd" else 0) << 1)
        | ((1 if patch.perc_decay == "slow" else 0) << 2)
        | ((1 if patch.perc_level == "normal" else 0) << 3)
        | ((1 if patch.perc_trigger == "multi" else 0) << 4)
        | ((1 if patch.perc_source == "oscillator" else 0) << 5)
    )
    vib = VIBRATO_LABELS.get(patch.vibrato_chorus.lower(), 0) & 0x07
    click = _clamp_int(patch.key_click, 0, 10)
    vol = _clamp_int(round(patch.volume * 127.0), 0, 127)
    od = _clamp_int(round((patch.overdrive if patch.overdrive is not None else 0.0) * 127.0), 0, 127)
    rot_flags = (
        (1 if (patch.rotary_enabled if patch.rotary_enabled is not None else True) else 0)
        | ((ROTARY_SPEED_LABELS.get(patch.rotary_speed.lower(), 0) & 0x03) << 1)
    )
    gen_flags = (
        (1 if patch.generator == "transistor" else 0)
        | ((1 if patch.combo_voicing == "farfisa" else 0) << 1)
        | ((1 if patch.out_of_range == "fold" else 0) << 2)
    )
    body = bytes([maker_idx]) + name_7bit + bars + bytes([perc_flags, vib, click, vol, od, rot_flags, gen_flags])
    return SYX_HEADER + body + bytes([_syx_checksum(body), 0xF7])


def parse_syx(data: bytes, source_name: str = "") -> ClonewheelBank:
    """Parse one or more open clonewheel MIDI SysEx messages from a ``.syx`` dump."""
    stem = os.path.splitext(os.path.basename(source_name))[0] if source_name else "SysEx Organ"
    presets: list[ClonewheelPatch] = []
    warnings: list[str] = []
    profile = "hammond-b3"

    pos = 0
    msg_index = 0
    while pos < len(data):
        start = data.find(b"\xF0", pos)
        if start < 0:
            break
        end = data.find(b"\xF7", start + 1)
        if end < 0:
            warnings.append(f"SysEx message {msg_index + 1}: unterminated message (missing F7)")
            break
        msg = data[start:end + 1]
        pos = end + 1
        msg_index += 1

        if not msg.startswith(SYX_HEADER):
            warnings.append(f"SysEx message {msg_index}: unrecognized manufacturer/header ({msg[:6].hex()}); skipped")
            continue
        body = msg[len(SYX_HEADER):-2]
        cksum = msg[-2]
        if len(body) < 33:
            warnings.append(f"SysEx message {msg_index}: truncated payload ({len(body)} < 33 bytes); skipped")
            continue
        if cksum != _syx_checksum(body):
            warnings.append(f"SysEx message {msg_index}: checksum mismatch (got {cksum:#x}, expected {_syx_checksum(body):#x})")

        maker_idx = body[0]
        if maker_idx < len(SYX_MAKER_IDS):
            profile = SYX_MAKER_IDS[maker_idx]
        pname = body[1:17].decode("ascii", errors="replace").strip() or f"{stem} {msg_index}"
        bars = tuple(_clamp_int(b, 0, 8) for b in body[17:26])
        perc_flags = body[26]
        vib = body[27] & 0x07
        click = _clamp_int(body[28], 0, 10)
        vol = round(body[29] / 127.0, 4)
        od = round(body[30] / 127.0, 4)
        rot_flags = body[31]
        gen_flags = body[32]

        presets.append(ClonewheelPatch(
            name=pname,
            program=msg_index,
            drawbars=bars,
            perc_on=bool(perc_flags & 0x01),
            perc_harmonic="3rd" if (perc_flags & 0x02) else "2nd",
            perc_decay="slow" if (perc_flags & 0x04) else "fast",
            perc_level="normal" if (perc_flags & 0x08) else "soft",
            perc_trigger="multi" if (perc_flags & 0x10) else "single",
            perc_source="oscillator" if (perc_flags & 0x20) else "wheel",
            vibrato_chorus=VIBRATO_NAMES.get(vib, "off"),
            volume=vol,
            key_click=click,
            overdrive=od,
            rotary_enabled=bool(rot_flags & 0x01),
            rotary_speed=ROTARY_SPEED_NAMES.get((rot_flags >> 1) & 0x03, "slow"),
            generator="transistor" if (gen_flags & 0x01) else "tonewheel",
            combo_voicing="farfisa" if (gen_flags & 0x02) else "vox",
            out_of_range="fold" if (gen_flags & 0x04) else "extend",
        ))

    if not presets:
        raise ClonewheelFormatError("SysEx file contains no valid clonewheel organ messages")

    return ClonewheelBank(
        name=stem,
        source_format="syx",
        profile=profile,
        description=f"Converted from MIDI SysEx ({len(presets)} preset(s))",
        tags=["SysEx", "Clonewheel"],
        presets=presets,
        warnings=warnings,
    )


def parse_file(data: bytes, path: str, cfg_data: bytes | None = None, cfg_path: str = "") -> ClonewheelBank:
    """Dispatch parser by file extension (``.cfg``, ``.pgm``, ``.json``, ``.toml``, ``.syx``)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".cfg":
        return parse_setbfree_cfg(data, source_name=path)
    if ext == ".pgm":
        cfg_bank = parse_setbfree_cfg(cfg_data, source_name=cfg_path) if cfg_data is not None else None
        return parse_setbfree_pgm(data, source_name=path, cfg_bank=cfg_bank)
    if ext == ".json":
        return parse_json(data, source_name=path)
    if ext == ".toml":
        return parse_toml(data, source_name=path)
    if ext == ".syx":
        return parse_syx(data, source_name=path)
    raise ClonewheelFormatError(f"unsupported clonewheel file extension {ext!r} (expected .cfg, .pgm, .json, .toml, or .syx)")
