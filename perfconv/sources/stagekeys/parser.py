"""Pure-Python stdlib parsers for multi-maker Stage Piano & Electric Piano sources.

Supported input formats:
- Open Stage Keys ``.json`` (including direct RFC 0052 ``.opiano-model`` / ``.oep-model`` JSON)
- Open Stage Keys ``.toml`` (via stdlib ``tomllib``)
- Physical-modeling EP/Piano preset text files (``.llp`` / ``.ini`` / ``.xml``, e.g. Lounge Lizard EP
  and key-value stage piano/EP parameter files)
- Open Stage Keys MIDI SysEx (``.syx``, Universal Non-Commercial ``F0 7D``) with full round-trip
  encoder/decoder for both acoustic piano (sub-ID ``0x50``) and electric piano (sub-ID ``0x45``)
"""
import ast
from dataclasses import dataclass, field
import json
import os
import re
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None
import xml.etree.ElementTree as ET

from . import models


class StageKeysFormatError(ValueError):
    """Raised when a stage-keys input file cannot be parsed."""


@dataclass
class StageKeysPatch:
    """One acoustic piano or electric piano preset in a bank."""

    name: str
    engine: str = "piano"  # "piano" or "ep"
    piano_params: dict[int, float] = field(default_factory=dict)
    ep_params: dict[int, float] = field(default_factory=dict)
    reverb_mix: float | None = None
    reverb_decay: float | None = None
    chorus_mix: float | None = None
    chorus_rate: float | None = None


@dataclass
class StageKeysBank:
    """Parsed multi-maker stage piano or electric piano model + preset bank."""

    name: str
    engine: str = "piano"  # "piano" or "ep"
    profile: str = "concert-grand"
    source_format: str = "json"
    description: str = ""
    tags: list[str] = field(default_factory=list)
    color: str = ""
    model_overrides: dict = field(default_factory=dict)
    presets: list[StageKeysPatch] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


_NORM_RE = re.compile(r"[^a-z0-9]+")


def _norm(key: str) -> str:
    return _NORM_RE.sub("", str(key).strip().lower())


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(v)))


def _as_float(v, default: float | None = None) -> float | None:
    if v is None or isinstance(v, bool):
        return default
    if isinstance(v, (int, float)):
        return float(v)
    m = re.match(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", str(v).strip())
    if not m:
        return default
    try:
        return float(m.group(0))
    except ValueError:
        return default


def _as_bool(v, default: bool = False) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return default
    s = str(v).strip().lower()
    if s in ("1", "true", "on", "yes", "enabled"):
        return True
    if s in ("0", "false", "off", "no", "disabled"):
        return False
    num = _as_float(s)
    return bool(num and num > 0.0) if num is not None else default


# Named parameter maps -> Oscairn Piano CLAP IDs (1..24) & Oscairn EP CLAP IDs (1..26)
PIANO_PARAM_MAP: dict[str, tuple[int, float, float]] = {
    "level": (1, -60.0, 12.0),
    "polyphony": (2, 1.0, 256.0),
    "polyphonylimit": (2, 1.0, 256.0),
    "finetune": (3, -100.0, 100.0),
    "velocitycurve": (4, -100.0, 100.0),
    "hammerhardness": (5, -100.0, 100.0),
    "strikepoint": (6, 50.0, 200.0),
    "hammerknock": (7, -60.0, 12.0),
    "unisondetune": (8, 0.0, 400.0),
    "stringdecay": (9, 25.0, 400.0),
    "tuningstretch": (10, 0.0, 200.0),
    "stringresonance": (11, -60.0, 12.0),
    "soundboard": (12, -60.0, 12.0),
    "boarddecay": (13, 25.0, 400.0),
    "stereowidth": (14, 0.0, 200.0),
    "pedalresonance": (15, -60.0, 12.0),
    "halfpedalpoint": (16, -30.0, 30.0),
    "softpedaldepth": (17, 0.0, 100.0),
    "dampernoise": (18, -60.0, 12.0),
    "pedalnoise": (19, -60.0, 12.0),
    "tone": (20, -100.0, 100.0),
    "low": (21, -12.0, 12.0),
    "eqlow": (21, -12.0, 12.0),
    "mid": (22, -12.0, 12.0),
    "eqmid": (22, -12.0, 12.0),
    "midfrequency": (23, 200.0, 4000.0),
    "eqmidhz": (23, 200.0, 4000.0),
    "high": (24, -12.0, 12.0),
    "eqhigh": (24, -12.0, 12.0),
}

EP_PARAM_MAP: dict[str, tuple[int, float, float]] = {
    "type": (1, 0.0, 2.0),
    "level": (2, -48.0, 12.0),
    "velocity": (3, 0.0, 1.0),
    "polyphony": (4, 1.0, 256.0),
    "hardness": (5, 0.0, 1.0),
    "bell": (6, 0.0, 1.0),
    "decay": (7, 0.0, 1.0),
    "pickupdistance": (8, 0.0, 1.0),
    "bark": (8, 0.0, 1.0),
    "pickupsymmetry": (9, 0.0, 1.0),
    "damper": (10, 0.0, 1.0),
    "keyoffnoise": (11, 0.0, 1.0),
    "noise": (11, 0.0, 1.0),
    "bass": (12, -15.0, 15.0),
    "treble": (13, -15.0, 15.0),
    "drive": (14, 0.0, 1.0),
    "tremolodepth": (15, 0.0, 1.0),
    "tremolorate": (16, 0.1, 12.0),
    "tremolostereo": (17, 0.0, 1.0),
    "pitchbendrange": (18, 0.0, 24.0),
    "clavinetpickup": (19, 0.0, 3.0),
    "mutebar": (20, 0.0, 1.0),
    "clavinetmute": (20, 0.0, 1.0),
    "rockerbrilliant": (21, 0.0, 1.0),
    "rockertreble": (22, 0.0, 1.0),
    "rockermedium": (23, 0.0, 1.0),
    "rockersoft": (24, 0.0, 1.0),
    "cabinet": (25, 0.0, 5.0),
    "tremoloshape": (26, 0.0, 5.0),
}

_EP_CABINET_INDEX = {
    "model": 0, "direct": 1, "suitcase-4x10": 2, "suitcase": 2,
    "twin": 3, "wurli-200a": 4, "200a": 4, "clavinet-d6": 5, "d6": 5,
}
_EP_TREMOLO_INDEX = {
    "model": 0, "optical-suitcase": 1, "suitcase": 1,
    "optical-reed": 2, "reed": 2, "sine": 3, "triangle": 4, "square": 5,
}
_CLAV_PICKUP_INDEX = {"cb": 0, "ca": 1, "db": 2, "da": 3}


def _extract_patch_from_dict(entry: dict, engine: str, default_name: str, warnings: list[str]) -> StageKeysPatch:
    name = str(entry.get("name") or default_name).strip() or default_name
    patch = StageKeysPatch(name=name, engine=engine)
    params_obj = entry.get("params") if isinstance(entry.get("params"), dict) else entry
    pmap = PIANO_PARAM_MAP if engine == "piano" else EP_PARAM_MAP
    target = patch.piano_params if engine == "piano" else patch.ep_params

    skip = {"name", "params", "reverb_mix", "reverb_decay", "chorus_mix", "chorus_rate", "effects", "description", "tags"}
    for raw_k, raw_v in params_obj.items():
        if raw_k in skip:
            continue
        nk = _norm(raw_k)
        if engine == "ep" and nk == "type" and isinstance(raw_v, str):
            kidx = models.EP_KINDS.get(raw_v.strip().lower())
            if kidx is not None:
                target[1] = float(kidx)
                continue
        if engine == "ep" and nk == "cabinet" and isinstance(raw_v, str):
            cidx = _EP_CABINET_INDEX.get(raw_v.strip().lower())
            if cidx is not None:
                target[25] = float(cidx)
                continue
        if engine == "ep" and nk == "tremoloshape" and isinstance(raw_v, str):
            tidx = _EP_TREMOLO_INDEX.get(raw_v.strip().lower())
            if tidx is not None:
                target[26] = float(tidx)
                continue
        if engine == "ep" and nk == "clavinetpickup" and isinstance(raw_v, str):
            pidx = _CLAV_PICKUP_INDEX.get(raw_v.strip().lower())
            if pidx is not None:
                target[19] = float(pidx)
                continue
        if nk in pmap:
            pid, lo, hi = pmap[nk]
            if isinstance(raw_v, bool):
                target[pid] = 1.0 if raw_v else 0.0
            else:
                val = _as_float(raw_v)
                if val is not None:
                    target[pid] = round(_clamp(val, lo, hi), 6)
        elif raw_k.isdigit():
            pid = int(raw_k)
            val = _as_float(raw_v)
            if val is not None:
                target[pid] = round(val, 6)
        elif params_obj is entry.get("params"):
            warnings.append(f"unrecognized parameter {raw_k!r} in preset {name!r}")

    fx = entry.get("effects") if isinstance(entry.get("effects"), dict) else {}
    rmix = _as_float(entry.get("reverb_mix", fx.get("reverb_mix")))
    rdec = _as_float(entry.get("reverb_decay", fx.get("reverb_decay")))
    cmix = _as_float(entry.get("chorus_mix", fx.get("chorus_mix")))
    crate = _as_float(entry.get("chorus_rate", fx.get("chorus_rate")))
    if rmix is not None:
        patch.reverb_mix = round(_clamp(rmix, 0.0, 1.0), 4)
    if rdec is not None:
        patch.reverb_decay = round(_clamp(rdec, 0.2, 12.0), 4)
    if cmix is not None:
        patch.chorus_mix = round(_clamp(cmix, 0.0, 1.0), 4)
    if crate is not None:
        patch.chorus_rate = round(_clamp(crate, 0.05, 8.0), 4)
    return patch


# ---------------------------------------------------------------------------
# Open Stage Keys JSON & TOML (including raw RFC 0052 model pass-through)
# ---------------------------------------------------------------------------

def _bank_from_structured(obj: dict, path: str, source_format: str) -> StageKeysBank:
    if not isinstance(obj, dict):
        raise StageKeysFormatError(f"{source_format} root must be an object")

    fallback = os.path.splitext(os.path.basename(path))[0] or "Stage Keys"
    warnings: list[str] = []

    # Direct RFC 0052 .opiano-model / .oep-model pass-through
    fmt = obj.get("format")
    if fmt == models.PIANO_MODEL_FORMAT:
        info = obj.get("info") if isinstance(obj.get("info"), dict) else {}
        name = str(info.get("name") or fallback).strip() or fallback
        overrides = {k: v for k, v in obj.items() if k in ("level", "tuning", "hammer", "strings", "damper", "soundboard")}
        return StageKeysBank(
            name=name,
            engine="piano",
            profile="concert-grand",
            source_format=source_format,
            description=str(info.get("description") or ""),
            tags=list(info.get("tags") or []),
            color=str(info.get("color") or ""),
            model_overrides=overrides,
            presets=[StageKeysPatch(name=name, engine="piano")],
            warnings=warnings,
        )
    if fmt == models.EP_MODEL_FORMAT:
        info = obj.get("info") if isinstance(obj.get("info"), dict) else {}
        name = str(info.get("name") or fallback).strip() or fallback
        kind_num = info.get("fits", {}).get("type", 0) if isinstance(info.get("fits"), dict) else 0
        default_prof = {0: "rhodes-mk1-suitcase", 1: "wurli-200a", 2: "clavinet-d6"}.get(kind_num, "rhodes-mk1-suitcase")
        overrides = {
            k: v for k, v in obj.items()
            if k in ("modes", "decay", "contact", "reach", "offset", "corner", "damper",
                     "thump", "attack", "cabinet", "tremolo", "clavinet", "voicing", "level")
        }
        return StageKeysBank(
            name=name,
            engine="ep",
            profile=default_prof,
            source_format=source_format,
            description=str(info.get("description") or ""),
            tags=list(info.get("tags") or []),
            color=str(info.get("color") or ""),
            model_overrides=overrides,
            presets=[StageKeysPatch(name=name, engine="ep")],
            warnings=warnings,
        )

    # Structured Stage Keys bank
    raw_profile = obj.get("profile") or obj.get("model_profile") or obj.get("instrument")
    raw_engine = str(obj.get("engine") or "").strip().lower()
    if raw_profile:
        profile_key, prof = models.get_profile(str(raw_profile))
        engine = raw_engine if raw_engine in ("piano", "ep") else prof["engine"]
    elif raw_engine == "ep":
        profile_key = "rhodes-mk1-suitcase"
        engine = "ep"
    else:
        profile_key = "concert-grand"
        engine = "piano"

    name = str(obj.get("name") or fallback).strip() or fallback
    model_overrides = obj.get("model") if isinstance(obj.get("model"), dict) else {}
    # Also accept top-level model keys if `model` sub-object wasn't used
    if not model_overrides:
        allowed = (
            ("level", "tuning", "hammer", "strings", "damper", "soundboard")
            if engine == "piano"
            else ("modes", "decay", "contact", "reach", "offset", "corner", "damper",
                  "thump", "attack", "cabinet", "tremolo", "clavinet", "voicing", "level")
        )
        model_overrides = {k: obj[k] for k in allowed if k in obj and (k != "level" or isinstance(obj[k], (list, float, int)))}

    presets: list[StageKeysPatch] = []
    raw_presets = obj.get("presets")
    if isinstance(raw_presets, list) and raw_presets:
        for idx, item in enumerate(raw_presets):
            if isinstance(item, dict):
                presets.append(_extract_patch_from_dict(item, engine, f"{name} {idx + 1}", warnings))
    else:
        presets.append(_extract_patch_from_dict(obj, engine, name, warnings))

    return StageKeysBank(
        name=name,
        engine=engine,
        profile=profile_key,
        source_format=source_format,
        description=str(obj.get("description") or ""),
        tags=[str(t) for t in obj.get("tags", []) if isinstance(t, str)],
        color=str(obj.get("color") or ""),
        model_overrides=model_overrides,
        presets=presets,
        warnings=warnings,
    )


def parse_json(data: bytes, path: str = "") -> StageKeysBank:
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise StageKeysFormatError(f"invalid JSON: {e}") from None
    return _bank_from_structured(obj, path, "json")


def _parse_toml_value(raw: str):
    s = raw.strip()
    if s == "true":
        return True
    if s == "false":
        return False
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_toml_value(part) for part in inner.split(",")]
    try:
        return ast.literal_eval(s)
    except (ValueError, SyntaxError) as e:
        raise StageKeysFormatError(f"invalid TOML value {s!r}: {e}") from None


def _parse_toml_fallback(text: str) -> dict:
    """Zero-dependency TOML subset parser used on Python 3.10 where stdlib ``tomllib`` is absent."""
    root: dict = {}
    current = root
    for lineno, raw_line in enumerate(text.splitlines(), 1):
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
                if isinstance(target, list):
                    target = target[-1]
            arr = target.setdefault(path[-1], [])
            if not isinstance(arr, list):
                raise StageKeysFormatError(f"TOML line {lineno}: {path[-1]!r} is not an array of tables")
            entry: dict = {}
            arr.append(entry)
            current = entry
        elif line.startswith("[") and line.endswith("]"):
            path = [p.strip() for p in line[1:-1].split(".")]
            target = root
            for key in path:
                if isinstance(target, list):
                    target = target[-1]
                target = target.setdefault(key, {})
            current = target
        elif "=" in line:
            key, val = line.split("=", 1)
            current[key.strip().strip('"').strip("'")] = _parse_toml_value(val)
        else:
            raise StageKeysFormatError(f"TOML line {lineno}: unexpected syntax {line!r}")
    return root


def parse_toml(data: bytes, path: str = "") -> StageKeysBank:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise StageKeysFormatError(f"invalid TOML encoding: {e}") from None
    if tomllib is not None:
        try:
            obj = tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise StageKeysFormatError(f"invalid TOML: {e}") from None
    else:
        obj = _parse_toml_fallback(text)
    return _bank_from_structured(obj, path, "toml")


# ---------------------------------------------------------------------------
# Physical-modeling EP / Piano text presets (.llp / .ini / .xml)
# ---------------------------------------------------------------------------

def _parse_text_kv(text: str) -> tuple[str, dict[str, str]]:
    """Parse INI/key-value or XML preset text into ``(preset_name, {norm_key: value})``."""
    stripped = text.strip()
    raw: dict[str, str] = {}
    name = ""
    if stripped.startswith("<"):
        try:
            root = ET.fromstring(stripped)
        except ET.ParseError as e:
            raise StageKeysFormatError(f"invalid XML preset: {e}") from None
        name = root.attrib.get("name", "").strip()
        for elem in root.iter():
            pname = elem.attrib.get("name") or elem.attrib.get("id") or elem.attrib.get("key")
            pval = elem.attrib.get("value")
            if pval is None:
                pval = elem.attrib.get("val")
            if pval is None and elem.text and elem.text.strip():
                pval = elem.text.strip()
            if pname and pval is not None:
                raw[_norm(pname)] = pval.strip()
            elif elem is not root and len(elem) == 0 and elem.text and elem.text.strip():
                raw[_norm(elem.tag.split("}", 1)[-1])] = elem.text.strip()
        return name, raw

    section = ""
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", ";", "//")):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip()
            continue
        if "=" in s:
            k, v = s.split("=", 1)
        elif ":" in s:
            k, v = s.split(":", 1)
        else:
            continue
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if not k:
            continue
        nk = _norm(k)
        raw[nk] = v
        if section:
            raw.setdefault(_norm(f"{section}_{k}"), v)
        if nk in ("name", "preset", "presetname", "patchname") and not name:
            name = v
    return name, raw


def _detect_profile_from_kv(name: str, kv: dict[str, str]) -> tuple[str, str]:
    """Infer ``(engine, profile_key)`` from preset name and parameter keys."""
    hint = " ".join([
        name,
        kv.get("profile", ""),
        kv.get("instrument", ""),
        kv.get("model", ""),
        kv.get("type", ""),
        kv.get("engine", ""),
    ]).lower()

    for token, prof in (
        ("clavinet", "clavinet-d6"),
        ("d6", "clavinet-d6"),
        ("wurlitzer", "wurli-200a"),
        ("wurli", "wurli-200a"),
        ("140b", "wurli-140b"),
        ("200a", "wurli-200a"),
        ("reed", "wurli-200a"),
        ("cp80", "cp80-electric-grand"),
        ("cp-80", "cp80-electric-grand"),
        ("sparkletop", "rhodes-sparkletop"),
        ("mk2", "rhodes-mk2-bright"),
        ("mk ii", "rhodes-mk2-bright"),
        ("stage", "rhodes-mk1-stage"),
        ("suitcase", "rhodes-mk1-suitcase"),
        ("rhodes", "rhodes-mk1-suitcase"),
        ("tine", "rhodes-mk1-suitcase"),
        ("lounge", "rhodes-mk1-suitcase"),
        ("cfx", "yamaha-cfx"),
        ("sk-ex", "kawai-sk-ex"),
        ("kawai", "kawai-sk-ex"),
        ("royal", "nord-royal-grand"),
        ("berlin", "korg-berlin-grand"),
        ("celviano", "casio-celviano"),
        ("upright", "upright-studio"),
        ("felt", "felt-piano"),
    ):
        if token in hint:
            return models.PROFILES[prof]["engine"], prof

    # Heuristic from Lounge Lizard / EP-specific keys
    ep_keys = {"malletstiffness", "tinedecay", "tonebardecay", "pickupsymmetry", "pickupdistance", "forkdecay", "tremolodepth"}
    if any(k in kv for k in ep_keys):
        return "ep", "rhodes-mk1-suitcase"
    return "piano", "concert-grand"


def parse_llp_or_ini(data: bytes, path: str = "") -> StageKeysBank:
    """Parse a physical-modeling EP/Piano text preset (``.llp``, ``.ini``, ``.xml``)."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")

    parsed_name, kv = _parse_text_kv(text)
    if not kv and not parsed_name:
        raise StageKeysFormatError("preset file contains no recognizable parameters")

    fallback = os.path.splitext(os.path.basename(path))[0] or "Stage Keys Preset"
    name = parsed_name or fallback
    engine, profile_key = _detect_profile_from_kv(name, kv)
    ext = os.path.splitext(path)[1].lower().lstrip(".") or "ini"

    patch = StageKeysPatch(name=name, engine=engine)
    warnings: list[str] = []

    if engine == "ep":
        ep_p = patch.ep_params
        # Map Lounge Lizard EP & generic EP keys cleanly onto org.oscairn.ep (1..26)
        stiff = _as_float(kv.get("malletstiffness") or kv.get("hardness") or kv.get("hammerhardness"))
        if stiff is not None:
            ep_p[5] = round(_clamp(stiff / 100.0 if stiff > 1.0 else stiff, 0.0, 1.0), 4)
        bell = _as_float(kv.get("bell") or kv.get("tinelevel") or kv.get("tinecolor"))
        if bell is not None:
            ep_p[6] = round(_clamp(bell / 100.0 if bell > 1.0 else bell, 0.0, 1.0), 4)
        dec = _as_float(kv.get("decay") or kv.get("tinedecay") or kv.get("forkdecay") or kv.get("tonebardecay"))
        if dec is not None:
            ep_p[7] = round(_clamp(dec / 100.0 if dec > 1.0 else dec, 0.0, 1.0), 4)
        dist = _as_float(kv.get("pickupdistance") or kv.get("bark") or kv.get("pickupinput"))
        if dist is not None:
            ep_p[8] = round(_clamp(dist / 100.0 if dist > 1.0 else dist, 0.0, 1.0), 4)
        sym = _as_float(kv.get("pickupsymmetry") or kv.get("symmetry"))
        if sym is not None:
            ep_p[9] = round(_clamp(sym / 100.0 if sym > 1.0 else sym, 0.0, 1.0), 4)
        damp = _as_float(kv.get("damper") or kv.get("damperrelease") or kv.get("forkrelease"))
        if damp is not None:
            ep_p[10] = round(_clamp(damp / 100.0 if damp > 1.0 else damp, 0.0, 1.0), 4)
        noise = _as_float(kv.get("malletnoise") or kv.get("keyoffnoise") or kv.get("noise"))
        if noise is not None:
            ep_p[11] = round(_clamp(noise / 100.0 if noise > 1.0 else noise, 0.0, 1.0), 4)
        bass = _as_float(kv.get("bass") or kv.get("eqlow"))
        if bass is not None:
            ep_p[12] = round(_clamp(bass, -15.0, 15.0), 3)
        treble = _as_float(kv.get("treble") or kv.get("eqhigh"))
        if treble is not None:
            ep_p[13] = round(_clamp(treble, -15.0, 15.0), 3)
        drive = _as_float(kv.get("drive") or kv.get("preampdrive") or kv.get("overdrive"))
        if drive is not None:
            ep_p[14] = round(_clamp(drive / 100.0 if drive > 1.0 else drive, 0.0, 1.0), 4)
        tdepth = _as_float(kv.get("tremolodepth") or kv.get("tremdepth"))
        if tdepth is not None:
            ep_p[15] = round(_clamp(tdepth / 100.0 if tdepth > 1.0 else tdepth, 0.0, 1.0), 4)
        trate = _as_float(kv.get("tremolorate") or kv.get("tremrate") or kv.get("tremolofreq"))
        if trate is not None:
            ep_p[16] = round(_clamp(trate, 0.1, 12.0), 3)
        if "tremolostereo" in kv or "autopan" in kv:
            ep_p[17] = 1.0 if _as_bool(kv.get("tremolostereo", kv.get("autopan"))) else 0.0
        if "clavinetpickup" in kv:
            pidx = _CLAV_PICKUP_INDEX.get(kv["clavinetpickup"].strip().lower())
            if pidx is not None:
                ep_p[19] = float(pidx)
        mute = _as_float(kv.get("mutebar") or kv.get("clavinetmute"))
        if mute is not None:
            ep_p[20] = round(_clamp(mute / 100.0 if mute > 1.0 else mute, 0.0, 1.0), 4)
        if "cabinet" in kv:
            cidx = _EP_CABINET_INDEX.get(kv["cabinet"].strip().lower())
            if cidx is not None:
                ep_p[25] = float(cidx)
        if "tremoloshape" in kv:
            tidx = _EP_TREMOLO_INDEX.get(kv["tremoloshape"].strip().lower())
            if tidx is not None:
                ep_p[26] = float(tidx)
    else:
        pp = patch.piano_params
        for nk, raw_v in kv.items():
            if nk in PIANO_PARAM_MAP:
                pid, lo, hi = PIANO_PARAM_MAP[nk]
                val = _as_float(raw_v)
                if val is not None:
                    pp[pid] = round(_clamp(val, lo, hi), 4)

    rmix = _as_float(kv.get("reverbmix") or kv.get("reverb"))
    if rmix is not None:
        patch.reverb_mix = round(_clamp(rmix / 100.0 if rmix > 1.0 else rmix, 0.0, 1.0), 4)
    rdec = _as_float(kv.get("reverbdecay") or kv.get("reverbtime"))
    if rdec is not None:
        patch.reverb_decay = round(_clamp(rdec, 0.2, 12.0), 4)
    cmix = _as_float(kv.get("chorusmix") or kv.get("chorus"))
    if cmix is not None:
        patch.chorus_mix = round(_clamp(cmix / 100.0 if cmix > 1.0 else cmix, 0.0, 1.0), 4)
    crate = _as_float(kv.get("chorusrate"))
    if crate is not None:
        patch.chorus_rate = round(_clamp(crate, 0.05, 8.0), 4)

    return StageKeysBank(
        name=name,
        engine=engine,
        profile=profile_key,
        source_format=ext,
        presets=[patch],
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Open Stage Keys MIDI SysEx (.syx, F0 7D 50/45 ... F7)
# ---------------------------------------------------------------------------
# Format:
#   F0 7D <sub_id> <ver=0x01> <profile_idx> <name[16]> <param_bytes...> <checksum> F7
#   sub_id 0x50 ('P'): Acoustic Piano (12 x 7-bit params)
#   sub_id 0x45 ('E'): Electric Piano (16 x 7-bit params)

SYX_MFR_OPEN = 0x7D
SYX_SUB_PIANO = 0x50
SYX_SUB_EP = 0x45
SYX_VERSION = 0x01

_PIANO_PROFILE_LIST = list(models.PIANO_PROFILES.keys())
_EP_PROFILE_LIST = list(models.EP_PROFILES.keys())


def _syx_checksum(payload: bytes) -> int:
    return (128 - (sum(payload) & 0x7F)) & 0x7F


def encode_syx(bank: StageKeysBank) -> bytes:
    """Encode a :class:`StageKeysBank` into one or more open Stage Keys ``.syx`` messages."""
    chunks = []
    for patch in bank.presets:
        raw_name = patch.name.encode("ascii", errors="replace")[:16].ljust(16, b" ")
        name_7bit = bytes(b & 0x7F for b in raw_name)
        if patch.engine == "piano":
            pidx = _PIANO_PROFILE_LIST.index(bank.profile) if bank.profile in _PIANO_PROFILE_LIST else 0
            p = patch.piano_params
            # 12 7-bit parameters: hardness, strike, unison, decay, stretch, str_res, sb, width, ped_res, tone, low, high
            body = bytes([
                SYX_SUB_PIANO, SYX_VERSION, pidx & 0x7F,
                *name_7bit,
                int(round(_clamp((p.get(5, 0.0) + 100.0) * 127.0 / 200.0, 0, 127))),
                int(round(_clamp((p.get(6, 100.0) - 50.0) * 127.0 / 150.0, 0, 127))),
                int(round(_clamp(p.get(8, 100.0) * 127.0 / 400.0, 0, 127))),
                int(round(_clamp((p.get(9, 100.0) - 25.0) * 127.0 / 375.0, 0, 127))),
                int(round(_clamp(p.get(10, 100.0) * 127.0 / 200.0, 0, 127))),
                int(round(_clamp((p.get(11, 0.0) + 60.0) * 127.0 / 72.0, 0, 127))),
                int(round(_clamp((p.get(12, 0.0) + 60.0) * 127.0 / 72.0, 0, 127))),
                int(round(_clamp(p.get(14, 100.0) * 127.0 / 200.0, 0, 127))),
                int(round(_clamp((p.get(15, 0.0) + 60.0) * 127.0 / 72.0, 0, 127))),
                int(round(_clamp((p.get(20, 0.0) + 100.0) * 127.0 / 200.0, 0, 127))),
                int(round(_clamp((p.get(21, 0.0) + 12.0) * 127.0 / 24.0, 0, 127))),
                int(round(_clamp((p.get(24, 0.0) + 12.0) * 127.0 / 24.0, 0, 127))),
            ])
        else:
            pidx = _EP_PROFILE_LIST.index(bank.profile) if bank.profile in _EP_PROFILE_LIST else 0
            p = patch.ep_params
            rocker_bits = (
                (1 if p.get(21, 0.0) >= 0.5 else 0)
                | (2 if p.get(22, 0.0) >= 0.5 else 0)
                | (4 if p.get(23, 0.0) >= 0.5 else 0)
                | (8 if p.get(24, 0.0) >= 0.5 else 0)
            )
            body = bytes([
                SYX_SUB_EP, SYX_VERSION, pidx & 0x7F,
                *name_7bit,
                int(round(_clamp(p.get(5, 0.5) * 127.0, 0, 127))),
                int(round(_clamp(p.get(6, 0.5) * 127.0, 0, 127))),
                int(round(_clamp(p.get(7, 0.5) * 127.0, 0, 127))),
                int(round(_clamp(p.get(8, 0.5) * 127.0, 0, 127))),
                int(round(_clamp(p.get(9, 0.5) * 127.0, 0, 127))),
                int(round(_clamp(p.get(10, 0.5) * 127.0, 0, 127))),
                int(round(_clamp(p.get(11, 0.5) * 127.0, 0, 127))),
                int(round(_clamp((p.get(12, 0.0) + 15.0) * 127.0 / 30.0, 0, 127))),
                int(round(_clamp((p.get(13, 0.0) + 15.0) * 127.0 / 30.0, 0, 127))),
                int(round(_clamp(p.get(14, 0.0) * 127.0, 0, 127))),
                int(round(_clamp(p.get(15, 0.0) * 127.0, 0, 127))),
                int(round(_clamp((p.get(16, 5.0) - 0.1) * 127.0 / 11.9, 0, 127))),
                1 if p.get(17, 1.0) >= 0.5 else 0,
                int(round(_clamp(p.get(25, 0.0), 0, 5))),
                int(round(_clamp(p.get(26, 0.0), 0, 5))),
                (int(round(_clamp(p.get(19, 0.0), 0, 3))) << 4) | rocker_bits,
            ])
        chunks.append(bytes([0xF0, SYX_MFR_OPEN]) + body + bytes([_syx_checksum(body), 0xF7]))
    return b"".join(chunks)


def parse_syx(data: bytes, path: str = "") -> StageKeysBank:
    """Parse one or more open Stage Keys MIDI SysEx messages from ``data``."""
    messages = []
    pos = 0
    while pos < len(data):
        start = data.find(b"\xF0", pos)
        if start < 0:
            break
        end = data.find(b"\xF7", start + 1)
        if end < 0:
            raise StageKeysFormatError("unterminated SysEx message (missing 0xF7)")
        messages.append(data[start + 1:end])
        pos = end + 1

    if not messages:
        raise StageKeysFormatError("no MIDI SysEx messages found")

    presets: list[StageKeysPatch] = []
    warnings: list[str] = []
    bank_engine = None
    bank_profile = None

    for idx, msg in enumerate(messages):
        if len(msg) < 22 or msg[0] != SYX_MFR_OPEN or msg[1] not in (SYX_SUB_PIANO, SYX_SUB_EP):
            warnings.append(f"skipped non-stage-keys SysEx message #{idx + 1}")
            continue
        sub_id = msg[1]
        body = msg[1:-1]
        chk = msg[-1]
        if chk != _syx_checksum(body):
            warnings.append(f"SysEx message #{idx + 1} checksum mismatch (continuing)")
        pidx = msg[3]
        pname = msg[4:20].decode("ascii", errors="replace").strip() or f"SysEx Preset {idx + 1}"
        pbytes = msg[20:-1]

        if sub_id == SYX_SUB_PIANO:
            if len(pbytes) < 12:
                raise StageKeysFormatError(f"truncated piano SysEx message #{idx + 1}")
            prof = _PIANO_PROFILE_LIST[pidx] if pidx < len(_PIANO_PROFILE_LIST) else "concert-grand"
            bank_engine = bank_engine or "piano"
            bank_profile = bank_profile or prof
            pp = {
                5: round(pbytes[0] * 200.0 / 127.0 - 100.0, 2),
                6: round(50.0 + pbytes[1] * 150.0 / 127.0, 2),
                8: round(pbytes[2] * 400.0 / 127.0, 2),
                9: round(25.0 + pbytes[3] * 375.0 / 127.0, 2),
                10: round(pbytes[4] * 200.0 / 127.0, 2),
                11: round(pbytes[5] * 72.0 / 127.0 - 60.0, 2),
                12: round(pbytes[6] * 72.0 / 127.0 - 60.0, 2),
                14: round(pbytes[7] * 200.0 / 127.0, 2),
                15: round(pbytes[8] * 72.0 / 127.0 - 60.0, 2),
                20: round(pbytes[9] * 200.0 / 127.0 - 100.0, 2),
                21: round(pbytes[10] * 24.0 / 127.0 - 12.0, 2),
                24: round(pbytes[11] * 24.0 / 127.0 - 12.0, 2),
            }
            presets.append(StageKeysPatch(name=pname, engine="piano", piano_params=pp))
        else:
            if len(pbytes) < 16:
                raise StageKeysFormatError(f"truncated EP SysEx message #{idx + 1}")
            prof = _EP_PROFILE_LIST[pidx] if pidx < len(_EP_PROFILE_LIST) else "rhodes-mk1-suitcase"
            bank_engine = bank_engine or "ep"
            bank_profile = bank_profile or prof
            clav_byte = pbytes[15]
            ep = {
                5: round(pbytes[0] / 127.0, 4),
                6: round(pbytes[1] / 127.0, 4),
                7: round(pbytes[2] / 127.0, 4),
                8: round(pbytes[3] / 127.0, 4),
                9: round(pbytes[4] / 127.0, 4),
                10: round(pbytes[5] / 127.0, 4),
                11: round(pbytes[6] / 127.0, 4),
                12: round(pbytes[7] * 30.0 / 127.0 - 15.0, 2),
                13: round(pbytes[8] * 30.0 / 127.0 - 15.0, 2),
                14: round(pbytes[9] / 127.0, 4),
                15: round(pbytes[10] / 127.0, 4),
                16: round(0.1 + pbytes[11] * 11.9 / 127.0, 3),
                17: 1.0 if pbytes[12] else 0.0,
                25: float(min(5, pbytes[13])),
                26: float(min(5, pbytes[14])),
                19: float((clav_byte >> 4) & 0x03),
                21: 1.0 if (clav_byte & 1) else 0.0,
                22: 1.0 if (clav_byte & 2) else 0.0,
                23: 1.0 if (clav_byte & 4) else 0.0,
                24: 1.0 if (clav_byte & 8) else 0.0,
            }
            presets.append(StageKeysPatch(name=pname, engine="ep", ep_params=ep))

    if not presets:
        raise StageKeysFormatError("no open stage-keys SysEx messages (F0 7D 50/45) found")

    fallback = os.path.splitext(os.path.basename(path))[0] or presets[0].name
    return StageKeysBank(
        name=fallback,
        engine=bank_engine or "piano",
        profile=bank_profile or "concert-grand",
        source_format="syx",
        presets=presets,
        warnings=warnings,
    )


def parse_file(data: bytes, path: str) -> StageKeysBank:
    """Dispatch a stage-keys file to the appropriate parser by extension and content."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        return parse_json(data, path)
    if ext == ".toml":
        return parse_toml(data, path)
    if ext == ".syx":
        return parse_syx(data, path)
    if ext in (".llp", ".ini", ".cfg", ".xml"):
        return parse_llp_or_ini(data, path)
    # Content sniffing fallback
    if data.lstrip().startswith(b"\xF0"):
        return parse_syx(data, path)
    if data.lstrip().startswith(b"{"):
        return parse_json(data, path)
    return parse_llp_or_ini(data, path)
