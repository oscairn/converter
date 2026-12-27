"""Pianoteq ``.fxp`` (standard Steinberg FXP/XML preset) -> Oscairn Piano / Oscairn EP.

Pure-Python stdlib parser for standard Steinberg VST2 ``.fxp`` preset containers
(``CcnK`` + ``FPCh`` opaque chunk or ``FxCk`` float array) carrying Pianoteq XML
or key-value parameter presets (including zlib-compressed XML chunks).

Parameter-only conversion (no proprietary binaries or audio samples):
- Acoustic piano presets (Steinway, Blüthner, Bechstein, Bösendorfer, Petrof,
  Steingraeber, Grotrian, U4 Upright, YC5, K2, Felt, etc.) -> ``org.oscairn.piano``
  (``OSCS`` v1 state) + optional ``org.oscairn.effects.reverb``.
- Electric piano presets (Rhodes / Mk I / Mk II / Vintage T -> Tine;
  Wurlitzer / W200 / Vintage R -> Reed; Clavinet D6 / Pianet -> Clavinet) ->
  ``org.oscairn.ep`` (``OSCS`` v1 state) + optional ``org.oscairn.effects.reverb`` /
  ``org.oscairn.effects.chorus``.
"""
from dataclasses import dataclass, field
import math
import os
import re
import struct
import xml.etree.ElementTree as ET
import zlib

from .. import Prepared, Source, register
from ... import oscairn, report
from ..roland import keys as roland_keys

PIANO_PLUGIN_ID = roland_keys.PIANO_PLUGIN_ID
EP_PLUGIN_ID = roland_keys.EP_PLUGIN_ID

# Standard Steinberg VST2 FXP binary header (big-endian)
# 4s chunkMagic("CcnK"), I byteSize, 4s fxMagic("FPCh"|"FxCk"), I version, 4s fxID, I fxVersion, I numParams/numPrograms, 28s prgName
_FXP_HEADER_FMT = ">4sI4sI4sII28s"
_FXP_HEADER_SIZE = struct.calcsize(_FXP_HEADER_FMT)  # 56 bytes


class FxpFormatError(ValueError):
    """Raised when an ``.fxp`` preset is malformed, truncated, or unreadable."""


@dataclass
class PianoteqPreset:
    """Typed IR for a parsed Pianoteq ``.fxp`` preset."""

    name: str
    instrument: str = ""
    fx_id: str = "Ptq8"
    fx_version: int = 1
    format_kind: str = "xml"  # "xml", "kv", "fxck"
    raw_params: dict[str, str] = field(default_factory=dict)
    norm_params: dict[str, str] = field(default_factory=dict)


_NORM_RE = re.compile(r"[^a-z0-9]+")


def _norm_key(key: str) -> str:
    return _NORM_RE.sub("", key.strip().lower())


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(v)))


def _parse_float(raw: str | None, default: float | None = None) -> float | None:
    if raw is None:
        return default
    s = str(raw).strip()
    if not s:
        return default
    # Strip trailing units like "dB", "Hz", "ct", "cents", "%", "s", "ms", "m"
    m = re.match(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", s)
    if not m:
        return default
    try:
        return float(m.group(0))
    except ValueError:
        return default


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    s = str(raw).strip().lower()
    if s in ("1", "true", "on", "yes", "enabled"):
        return True
    if s in ("0", "false", "off", "no", "disabled"):
        return False
    num = _parse_float(s)
    return bool(num and num > 0.0) if num is not None else default


def _get_str(norm: dict[str, str], *keys: str) -> str | None:
    for k in keys:
        nk = _norm_key(k)
        if nk in norm:
            return norm[nk]
    return None


def _get_float(norm: dict[str, str], *keys: str, default: float | None = None) -> float | None:
    raw = _get_str(norm, *keys)
    return _parse_float(raw, default)


def _get_bool(norm: dict[str, str], *keys: str, default: bool = False) -> bool:
    raw = _get_str(norm, *keys)
    return _parse_bool(raw, default)


def _parse_xml_payload(text: str) -> tuple[str, dict[str, str]]:
    """Extract ``(instrument_name, raw_params)`` from Pianoteq XML preset text."""
    # Trim any leading/trailing binary preamble or null bytes around XML
    start = text.find("<")
    end = text.rfind(">")
    if start < 0 or end <= start:
        raise FxpFormatError("XML payload missing root element")
    root = ET.fromstring(text[start:end + 1])

    instrument = ""
    raw_params: dict[str, str] = {}

    for attr_k, attr_v in root.attrib.items():
        lk = _norm_key(attr_k)
        if lk in ("instrument", "model", "pianomodel", "voice", "soundboard"):
            if not instrument:
                instrument = attr_v.strip()
        raw_params[attr_k] = attr_v.strip()

    for elem in root.iter():
        tag = elem.tag.split("}", 1)[-1]
        ltag = _norm_key(tag)
        # <param name="Hammer Hardness" value="1.2"/> or <parameter id="..." val="..."/>
        pname = elem.attrib.get("name") or elem.attrib.get("id") or elem.attrib.get("key")
        pval = elem.attrib.get("value")
        if pval is None:
            pval = elem.attrib.get("val")
        if pval is None and elem.text and elem.text.strip():
            pval = elem.text.strip()
        if pname and pval is not None:
            raw_params[pname.strip()] = pval.strip()
            if _norm_key(pname) in ("instrument", "model", "pianomodel", "voice") and not instrument:
                instrument = pval.strip()
        elif elem is not root and len(elem) == 0 and elem.text and elem.text.strip():
            raw_params[tag] = elem.text.strip()
            if ltag in ("instrument", "model", "pianomodel", "voice") and not instrument:
                instrument = elem.text.strip()
        else:
            for ak, av in elem.attrib.items():
                if ak not in ("name", "id", "key", "value", "val"):
                    raw_params[f"{tag}.{ak}" if tag else ak] = av.strip()
                    if _norm_key(ak) in ("instrument", "model", "pianomodel") and not instrument:
                        instrument = av.strip()

    return instrument, raw_params


def _parse_kv_payload(text: str) -> tuple[str, dict[str, str]]:
    """Extract ``(instrument_name, raw_params)`` from key=value or key: value preset text."""
    instrument = ""
    raw_params: dict[str, str] = {}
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
        raw_params[k] = v
        if section:
            raw_params.setdefault(f"{section}.{k}", v)
        if _norm_key(k) in ("instrument", "model", "pianomodel", "voice") and not instrument:
            instrument = v
    return instrument, raw_params


def _decode_chunk_bytes(chunk: bytes) -> tuple[str, str, dict[str, str]]:
    """Decode an ``FPCh`` chunk payload (plain or zlib-compressed XML or key-value text)."""
    payload = chunk
    if len(payload) >= 2 and payload[0] == 0x78 and payload[1] in (0x01, 0x5E, 0x9C, 0xDA):
        try:
            payload = zlib.decompress(payload)
        except zlib.error:
            pass
    # Also scan for embedded zlib stream or XML start if there's a small binary prefix
    text = payload.decode("utf-8", errors="replace").strip("\x00 \t\r\n")
    if "<" in text and ">" in text:
        try:
            inst, params = _parse_xml_payload(text)
            if params or inst:
                return "xml", inst, params
        except ET.ParseError:
            pass
    inst, params = _parse_kv_payload(text)
    if params or inst:
        return "kv", inst, params
    raise FxpFormatError("FXP chunk contains neither valid XML nor key-value preset parameters")


def parse_fxp(data: bytes, source_name: str = "") -> PianoteqPreset:
    """Parse a standard Steinberg ``.fxp`` binary buffer into a :class:`PianoteqPreset`."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise FxpFormatError("fxp input must be bytes")
    buf = bytes(data)
    if len(buf) < _FXP_HEADER_SIZE:
        raise FxpFormatError(f"FXP data too short ({len(buf)} < {_FXP_HEADER_SIZE} bytes)")

    chunk_magic, byte_size, fx_magic, version, fx_id, fx_version, num_items, raw_name = struct.unpack_from(
        _FXP_HEADER_FMT, buf, 0
    )
    if chunk_magic != b"CcnK":
        raise FxpFormatError(f"not a Steinberg FXP file (expected b'CcnK', got {chunk_magic!r})")
    if fx_magic not in (b"FPCh", b"FxCk"):
        raise FxpFormatError(f"unsupported FXP magic {fx_magic!r} (expected b'FPCh' or b'FxCk')")

    fallback_name = os.path.splitext(os.path.basename(source_name))[0] if source_name else "Pianoteq Preset"
    prg_name = raw_name.split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip() or fallback_name
    fx_id_str = fx_id.decode("ascii", errors="replace").strip("\x00 ") or "Ptq8"

    if fx_magic == b"FPCh":
        if len(buf) < _FXP_HEADER_SIZE + 4:
            raise FxpFormatError("FPCh preset missing 4-byte chunkSize")
        chunk_size = struct.unpack_from(">I", buf, _FXP_HEADER_SIZE)[0]
        chunk_start = _FXP_HEADER_SIZE + 4
        chunk_end = chunk_start + chunk_size
        if chunk_end > len(buf):
            raise FxpFormatError(
                f"FPCh chunkSize {chunk_size} exceeds file length {len(buf) - chunk_start}"
            )
        fmt_kind, instrument, raw_params = _decode_chunk_bytes(buf[chunk_start:chunk_end])
    else:
        # FxCk: num_items big-endian 32-bit floats
        need = _FXP_HEADER_SIZE + num_items * 4
        if len(buf) < need:
            raise FxpFormatError(f"FxCk preset truncated (need {need} bytes, got {len(buf)})")
        floats = struct.unpack_from(f">{num_items}f", buf, _FXP_HEADER_SIZE)
        fmt_kind = "fxck"
        instrument = ""
        raw_params = {f"param_{i}": f"{val:.6g}" for i, val in enumerate(floats)}

    norm_params = {_norm_key(k): v for k, v in raw_params.items()}
    if not instrument:
        instrument = _get_str(norm_params, "instrument", "model", "pianomodel", "voice") or ""

    return PianoteqPreset(
        name=prg_name,
        instrument=instrument,
        fx_id=fx_id_str,
        fx_version=fx_version,
        format_kind=fmt_kind,
        raw_params=raw_params,
        norm_params=norm_params,
    )


def pack_pianoteq_fxp(
    preset_name: str,
    params: dict[str, object],
    instrument: str = "Steinway D",
    fmt: str = "xml",
    fx_id: bytes = b"Ptq8",
    fx_version: int = 800,
    compressed: bool = False,
) -> bytes:
    """Build a valid standard Steinberg ``.fxp`` (``CcnK`` / ``FPCh``) preset buffer."""
    if fmt == "xml":
        root = ET.Element("Pianoteq", {"instrument": instrument, "name": preset_name})
        pnode = ET.SubElement(root, "parameters")
        for k, v in params.items():
            ET.SubElement(pnode, "param", {"name": str(k), "value": str(v)})
        chunk_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    elif fmt == "kv":
        lines = [f"Instrument = {instrument}", f"Name = {preset_name}"]
        for k, v in params.items():
            lines.append(f"{k} = {v}")
        chunk_bytes = ("\n".join(lines) + "\n").encode("utf-8")
    else:
        raise ValueError(f"unsupported pack format {fmt!r} (expected 'xml' or 'kv')")

    if compressed:
        chunk_bytes = zlib.compress(chunk_bytes)

    raw_name = preset_name.encode("utf-8", errors="replace")[:28].ljust(28, b"\x00")
    fx_id_4 = fx_id[:4].ljust(4, b" ")
    # byteSize = total bytes after the initial 8-byte (chunkMagic + byteSize) header
    byte_size = (_FXP_HEADER_SIZE - 8) + 4 + len(chunk_bytes)
    header = struct.pack(
        _FXP_HEADER_FMT,
        b"CcnK", byte_size, b"FPCh", 1, fx_id_4, fx_version, 1, raw_name,
    )
    return header + struct.pack(">I", len(chunk_bytes)) + chunk_bytes


# ---------------------------------------------------------------------------
# Acoustic vs. Electric Piano classification
# ---------------------------------------------------------------------------

_EP_TINE_TOKENS = ("rhodes", "mk i", "mk ii", "mk1", "mk2", "mk-i", "mk-ii", "suitcase", "tine", "vintage t", "dyno")
_EP_REED_TOKENS = ("wurlitzer", "wurli", "w200", "200a", "reed", "vintage r", "w1")
_EP_CLAV_TOKENS = ("clavinet", "clav", "d6", "hohner", "pianet")


def classify_preset(preset: PianoteqPreset, force_target: str = "auto") -> tuple[str, str]:
    """Return ``(target_kind, subtype)`` where *target_kind* is ``"piano"`` or ``"ep"``.

    For ``"ep"``, *subtype* is one of ``"Tine"``, ``"Reed"``, ``"Clavinet"``.
    For ``"piano"``, *subtype* is ``"Acoustic Piano"`` (or the detected instrument label).
    """
    haystack = f"{preset.instrument} {preset.name}".lower()

    if force_target == "piano":
        return "piano", preset.instrument or "Acoustic Piano"

    for tok in _EP_CLAV_TOKENS:
        if tok in haystack:
            return "ep", "Clavinet"
    for tok in _EP_REED_TOKENS:
        if tok in haystack:
            return "ep", "Reed"
    for tok in _EP_TINE_TOKENS:
        if tok in haystack:
            return "ep", "Tine"

    if force_target == "ep":
        return "ep", "Tine"
    return "piano", preset.instrument or "Acoustic Piano"


# ---------------------------------------------------------------------------
# Effect helpers (Reverb / Chorus)
# ---------------------------------------------------------------------------

def _build_reverb_effect(norm: dict[str, str], plugins, part_report: dict) -> tuple[dict, oscairn.NodeState] | None:
    """Build an ``org.oscairn.effects.reverb`` node if Pianoteq Reverb is enabled."""
    from ... import effects
    rev_on = _get_bool(norm, "Reverb Switch", "Reverb On", "Reverb", default=False)
    mix_val = _get_float(norm, "Reverb Mix", "Reverb Level", "Reverb Wet")
    dur_val = _get_float(norm, "Reverb Duration", "Reverb Time", "Reverb Decay")
    if not rev_on and (mix_val is None or mix_val <= 0.0):
        return None

    # Normalize mix: dB (-40..0) or 0..1 or 0..100%
    if mix_val is None:
        wet_pct = 24.0
    elif mix_val < 0.0:
        wet_pct = _clamp(100.0 * (10.0 ** (mix_val / 20.0)), 0.0, 100.0)
    elif mix_val <= 1.0:
        wet_pct = mix_val * 100.0
    else:
        wet_pct = _clamp(mix_val, 0.0, 100.0)
    if wet_pct <= 0.1:
        return None

    rt60 = _clamp(dur_val if dur_val is not None else 1.8, 0.3, 10.0)
    predelay = _clamp(_get_float(norm, "Reverb Pre-Delay", "Reverb Predelay", default=18.0) or 18.0, 0.0, 120.0)
    # Match Oscairn Reverb Hall mode (mode 0): [rt60, predelay, hf_damp, lf_damp, size, wet_mix, ...]
    vals = [rt60, predelay, 0.5, 0.5, 0.65, wet_pct / 100.0]
    state_lines = [f"{effects.REVERB} 1", "0"] + [f"{v:.6g}" for v in vals]
    state_bytes = ("\n".join(state_lines) + "\n").encode("utf-8")
    node = oscairn.effect_node(
        "node-2", "Pianoteq Reverb", effects.REVERB,
        plugins.version(effects.REVERB), plugins.hint(effects.REVERB),
        role="reverb",
    )
    ns = oscairn.NodeState(effects.REVERB, state_bytes)
    report.add(part_report, report.CONVERTED, "Pianoteq", "Reverb")
    return node, ns


# ---------------------------------------------------------------------------
# Acoustic Piano -> org.oscairn.piano
# ---------------------------------------------------------------------------

def _lid_to_norm(norm: dict[str, str]) -> float:
    """Parse Pianoteq Lid Position into ``-1.0`` (closed) .. ``+0.5`` (full open), default ``0.0`` (half/std)."""
    raw = _get_str(norm, "Lid Position", "Lid", "Lid Angle")
    if raw is None:
        return 0.0
    low = raw.strip().lower()
    if "close" in low:
        return -1.0
    if "half" in low or "short" in low:
        return 0.0
    if "open" in low or "full" in low:
        return 0.5
    v = _parse_float(raw)
    if v is None:
        return 0.0
    if v > 1.5:  # degrees (0..60) or percent (0..100)
        frac = _clamp(v / 100.0 if v > 60.0 else v / 60.0, 0.0, 1.0)
    else:
        frac = _clamp(v, 0.0, 1.0)
    return -1.0 + 1.5 * frac


def _db_or_gain(val: float | None, default_db: float = 0.0, min_db: float = -60.0, max_db: float = 12.0) -> float:
    """Interpret a Pianoteq level/resonance value as dB (negative or > 2) or linear multiplier (0..2)."""
    if val is None:
        return default_db
    if val < 0.0:
        return _clamp(val, min_db, max_db)
    if val == 0.0:
        return min_db
    if val <= 2.5:
        return _clamp(20.0 * math.log10(val), min_db, max_db)
    return _clamp(val, min_db, max_db)


def _convert_acoustic_piano(preset: PianoteqPreset, source_path: str, plugins,
                            part_report: dict, with_effects: bool = True) -> tuple[list[dict], dict[str, oscairn.NodeState]]:
    norm = preset.norm_params
    part_report["target"] = PIANO_PLUGIN_ID

    # Fine tune from Diapason (Hz) or Fine Tune (cents)
    diapason = _get_float(norm, "Diapason", "Tuning Frequency", "A4")
    if diapason is not None and 380.0 <= diapason <= 500.0:
        fine_tune = _clamp(1200.0 * math.log2(diapason / 440.0), -100.0, 100.0)
    else:
        fine_tune = _clamp(_get_float(norm, "Fine Tune", "Tune", "Tuning", default=0.0) or 0.0, -100.0, 100.0)

    # Velocity curve / Dynamics (dB, nominal 40 dB)
    dyn = _get_float(norm, "Dynamics", "Dynamic Range")
    if dyn is not None:
        vel_curve = _clamp((dyn - 40.0) * 2.5, -100.0, 100.0)
    else:
        vel_curve = _clamp(_get_float(norm, "Velocity Curve", "Velocity", default=0.0) or 0.0, -100.0, 100.0)

    # Hammer Hardness: Piano/Mezzo/Forte average or single Hammer Hardness (nominal 1.0 or 0.5)
    hh_p = _get_float(norm, "Hammer Hardness Piano", "Hammer Piano")
    hh_m = _get_float(norm, "Hammer Hardness Mezzo", "Hammer Mezzo")
    hh_f = _get_float(norm, "Hammer Hardness Forte", "Hammer Forte")
    hh_vals = [x for x in (hh_p, hh_m, hh_f) if x is not None]
    if hh_vals:
        hh_avg = sum(hh_vals) / len(hh_vals)
        hammer_pct = _clamp((hh_avg - 1.0) * 100.0, -100.0, 100.0)
    else:
        hh = _get_float(norm, "Hammer Hardness", "Hardness")
        if hh is None:
            hammer_pct = 0.0
        elif -100.0 <= hh <= 100.0 and abs(hh) > 2.5:
            hammer_pct = hh
        else:
            hammer_pct = _clamp((hh - 1.0) * 100.0, -100.0, 100.0)

    # Strike point (default 1/8 = 0.125 -> 100%)
    sp = _get_float(norm, "Strike Point")
    if sp is None:
        strike_pct = 100.0
    elif sp <= 1.0:
        strike_pct = _clamp((sp / 0.125) * 100.0, 50.0, 200.0)
    else:
        strike_pct = _clamp(sp, 50.0, 200.0)

    # Unison Width / Detune (Pianoteq default ~1.0 -> 100%)
    uw = _get_float(norm, "Unison Width", "Unison Detune", "Unison")
    if uw is None:
        unison_pct = 100.0
    elif uw <= 5.0:
        unison_pct = _clamp(uw * 100.0, 0.0, 400.0)
    else:
        unison_pct = _clamp(uw, 0.0, 400.0)

    # Impedance / Q Factor / String Decay (nominal 1.0 -> 100%)
    imp = _get_float(norm, "Impedance", "String Decay", "Q Factor", "Decay")
    if imp is None:
        decay_pct = 100.0
    elif imp <= 5.0:
        decay_pct = _clamp(imp * 100.0, 25.0, 400.0)
    else:
        decay_pct = _clamp(imp, 25.0, 400.0)

    # Octave Stretching (nominal 1.0 -> 100%)
    stretch = _get_float(norm, "Octave Stretching", "Stretch Tuning", "Stretching")
    if stretch is None:
        stretch_pct = 100.0
    elif stretch <= 3.0:
        stretch_pct = _clamp(stretch * 100.0, 0.0, 200.0)
    else:
        stretch_pct = _clamp(stretch, 0.0, 200.0)

    # Lid position shapes Tone, High shelf, Soundboard, and Stereo Width
    lid_norm = _lid_to_norm(norm)

    # Stereo Width / Mic Width / Output Mode
    sw = _get_float(norm, "Stereo Width", "Mic Width", "Width")
    out_mode = (_get_str(norm, "Output Mode", "Mic Mode") or "").lower()
    if sw is not None:
        width_base = _clamp(sw * 100.0 if sw <= 2.5 else sw, 0.0, 200.0)
    elif "mono" in out_mode:
        width_base = 0.0
    elif "binaural" in out_mode:
        width_base = 120.0
    else:
        width_base = 100.0
    width_pct = _clamp(width_base * (0.9 + 0.2 * (lid_norm + 1.0) / 1.5), 0.0, 200.0)

    # Resonance & mechanical noises
    symp_db = _db_or_gain(_get_float(norm, "Sympathetic Resonance", "String Resonance", "Resonance"), 0.0)
    duplex_db = _db_or_gain(_get_float(norm, "Duplex Scale", "Pedal Resonance", "Damper Resonance"), 0.0)
    hammer_noise_db = _db_or_gain(_get_float(norm, "Hammer Noise", "Hammer Knock"), 0.0)
    damper_noise_db = _db_or_gain(_get_float(norm, "Damper Noise", "Key Release Noise", "Action Noise"), 0.0)
    pedal_noise_db = _db_or_gain(_get_float(norm, "Pedal Noise", "Sustain Pedal Noise"), 0.0)
    board_db = _clamp(_db_or_gain(_get_float(norm, "Soundboard", "Bloom", "Soundboard Gain"), 0.0) + lid_norm * 2.0, -60.0, 12.0)

    # Character / Tone + 3-band EQ
    char_val = _get_float(norm, "Character", "Brightness", "Tone", default=0.0) or 0.0
    if abs(char_val) <= 2.0 and char_val != 0.0:
        char_pct = char_val * 50.0
    else:
        char_pct = char_val
    tone_pct = _clamp(char_pct + lid_norm * 35.0, -100.0, 100.0)

    eq_low = _clamp(_get_float(norm, "EQ Low", "Bass", "Low Gain", default=0.0) or 0.0, -12.0, 12.0)
    eq_mid = _clamp(_get_float(norm, "EQ Mid", "Mid Gain", default=0.0) or 0.0, -12.0, 12.0)
    eq_mid_hz = _clamp(_get_float(norm, "EQ Mid Freq", "EQ Mid Frequency", "Mid Freq", default=1000.0) or 1000.0, 200.0, 4000.0)
    eq_high = _clamp((_get_float(norm, "EQ High", "Treble", "High Gain", default=0.0) or 0.0) + lid_norm * 2.5, -12.0, 12.0)

    level_db = _clamp(_get_float(norm, "Volume", "Level", "Output Gain", default=0.0) or 0.0, -60.0, 12.0)
    poly = _clamp(_get_float(norm, "Polyphony", default=256.0) or 256.0, 1.0, 256.0)

    params = {
        1: round(level_db, 3),
        2: float(round(poly)),
        3: round(fine_tune, 3),
        4: round(vel_curve, 3),
        5: round(hammer_pct, 3),
        6: round(strike_pct, 3),
        7: round(hammer_noise_db, 3),
        8: round(unison_pct, 3),
        9: round(decay_pct, 3),
        10: round(stretch_pct, 3),
        11: round(symp_db, 3),
        12: round(board_db, 3),
        13: round(decay_pct, 3),
        14: round(width_pct, 3),
        15: round(duplex_db, 3),
        16: 0.0,
        17: 100.0,
        18: round(damper_noise_db, 3),
        19: round(pedal_noise_db, 3),
        20: round(tone_pct, 3),
        21: round(eq_low, 3),
        22: round(eq_mid, 3),
        23: round(eq_mid_hz, 3),
        24: round(eq_high, 3),
    }

    report.add(part_report, report.CONVERTED, "Pianoteq", "Hammer/Unison/Impedance")
    report.add(part_report, report.CONVERTED, "Pianoteq", "Lid/Stereo/Resonance/EQ")

    state_bytes = roland_keys.encode_oscs_state(params)
    pnode = oscairn.node(
        "node-1", preset.name, PIANO_PLUGIN_ID, plugins.version(PIANO_PLUGIN_ID),
        plugins.hint(PIANO_PLUGIN_ID), outputs=plugins.outputs.get(PIANO_PLUGIN_ID),
    )
    states: dict[str, oscairn.NodeState] = {
        "node-1": oscairn.NodeState(PIANO_PLUGIN_ID, state_bytes,
                                    pool=plugins.pooled(PIANO_PLUGIN_ID), name=preset.name),
    }
    nodes = [pnode]

    if with_effects:
        rev = _build_reverb_effect(norm, plugins, part_report)
        if rev is not None:
            rnode, rstate = rev
            nodes.append(rnode)
            states[rnode["key"]] = rstate

    return nodes, states


# ---------------------------------------------------------------------------
# Electric Piano -> org.oscairn.ep
# ---------------------------------------------------------------------------

def _norm_01(val: float | None, default: float = 0.5, scale_max: float = 1.0) -> float:
    if val is None:
        return default
    if val > scale_max and val <= 100.0:
        return _clamp(val / 100.0, 0.0, 1.0)
    if val > scale_max and val <= 127.0:
        return _clamp(val / 127.0, 0.0, 1.0)
    return _clamp(val / scale_max, 0.0, 1.0)


def _convert_electric_piano(preset: PianoteqPreset, ep_type: str, source_path: str, plugins,
                            part_report: dict, with_effects: bool = True) -> tuple[list[dict], dict[str, oscairn.NodeState]]:
    norm = preset.norm_params
    part_report["target"] = EP_PLUGIN_ID
    type_idx = roland_keys.EP_TYPE_IDS.get(ep_type, 0)

    level_db = _clamp(_get_float(norm, "Volume", "Level", "Output Gain", default=0.0) or 0.0, -48.0, 12.0)
    vel_sens = _norm_01(_get_float(norm, "Velocity", "Dynamics"), default=0.5, scale_max=80.0)
    hardness = _norm_01(_get_float(norm, "Hammer Hardness", "Hardness", "Mallet Hardness"), default=0.5, scale_max=2.0)
    bell = _norm_01(_get_float(norm, "Bell", "Tone", "Harmonic", "Tine Bell"), default=0.5, scale_max=1.0)
    decay = _norm_01(_get_float(norm, "Impedance", "Decay", "String Decay", "Q Factor"), default=0.5, scale_max=2.0)
    bark = _norm_01(_get_float(norm, "Pickup Distance", "Bark", "Growl", "Asymmetry"), default=0.5, scale_max=1.0)
    pickup_sym = _norm_01(_get_float(norm, "Pickup Symmetry", "Symmetry"), default=0.5, scale_max=1.0)
    damper = _norm_01(_get_float(norm, "Damper Position", "Damper"), default=0.5, scale_max=1.0)
    key_off = _norm_01(_get_float(norm, "Key Release Noise", "Damper Noise", "Key-Off Noise"), default=0.5, scale_max=1.0)
    bass_db = _clamp(_get_float(norm, "EQ Low", "Bass", "Low Gain", default=0.0) or 0.0, -15.0, 15.0)
    treble_db = _clamp(_get_float(norm, "EQ High", "Treble", "High Gain", default=0.0) or 0.0, -15.0, 15.0)
    drive = _norm_01(_get_float(norm, "Overdrive", "Drive", "Amp Drive", "Preamp Drive"), default=0.15, scale_max=1.0)

    trem_on = _get_bool(norm, "Tremolo Switch", "Tremolo On", "Tremolo", default=False)
    trem_depth_raw = _get_float(norm, "Tremolo Depth", "Tremolo Intensity")
    if trem_depth_raw is not None and trem_depth_raw > 0.0:
        trem_on = True
    trem_depth = _norm_01(trem_depth_raw, default=0.5 if trem_on else 0.0, scale_max=1.0) if trem_on else 0.0
    trem_rate = _clamp(_get_float(norm, "Tremolo Rate", "Tremolo Speed", default=4.5) or 4.5, 0.1, 12.0)
    trem_stereo = 0.0 if (_get_str(norm, "Tremolo Mode") or "").lower() == "mono" else 1.0

    # Default cabinet per EP type
    default_cab = 2 if ep_type == "Tine" else (4 if ep_type == "Reed" else 5)
    cab_str = (_get_str(norm, "Amp", "Cabinet", "Speaker") or "").lower()
    if "direct" in cab_str or "di" == cab_str:
        cabinet = 1
    elif "twin" in cab_str or "fender" in cab_str:
        cabinet = 3
    elif "suitcase" in cab_str:
        cabinet = 2
    elif "wurli" in cab_str or "200" in cab_str:
        cabinet = 4
    elif "clav" in cab_str:
        cabinet = 5
    else:
        cabinet = default_cab

    clav_mute = _norm_01(_get_float(norm, "Mute Bar", "Clavinet Mute"), default=0.0, scale_max=1.0)

    params = {
        1: float(type_idx),
        2: round(level_db, 3),
        3: round(vel_sens, 4),
        4: 256.0,
        5: round(hardness, 4),
        6: round(bell, 4),
        7: round(decay, 4),
        8: round(bark, 4),
        9: round(pickup_sym, 4),
        10: round(damper, 4),
        11: round(key_off, 4),
        12: round(bass_db, 3),
        13: round(treble_db, 3),
        14: round(drive, 4),
        15: round(trem_depth, 4),
        16: round(trem_rate, 3),
        17: trem_stereo,
        18: 2.0,
        19: 0.0,
        20: round(clav_mute, 4),
        21: 0.0,
        22: 0.0,
        23: 0.0,
        24: 0.0,
        25: float(cabinet),
        26: 1.0 if ep_type == "Tine" else (2.0 if ep_type == "Reed" else 0.0),
    }

    report.add(part_report, report.CONVERTED, "Pianoteq EP", f"Type ({ep_type})")
    report.add(part_report, report.CONVERTED, "Pianoteq EP", "Tone/Pickup/Tremolo/Cabinet")

    state_bytes = roland_keys.encode_oscs_state(params)
    enode = oscairn.node(
        "node-1", preset.name, EP_PLUGIN_ID, plugins.version(EP_PLUGIN_ID),
        plugins.hint(EP_PLUGIN_ID), outputs=plugins.outputs.get(EP_PLUGIN_ID),
    )
    states: dict[str, oscairn.NodeState] = {
        "node-1": oscairn.NodeState(EP_PLUGIN_ID, state_bytes,
                                    pool=plugins.pooled(EP_PLUGIN_ID), name=preset.name),
    }
    nodes = [enode]

    if with_effects:
        rev = _build_reverb_effect(norm, plugins, part_report)
        if rev is not None:
            rnode, rstate = rev
            nodes.append(rnode)
            states[rnode["key"]] = rstate

    return nodes, states


# ---------------------------------------------------------------------------
# High-level converter + Source registration
# ---------------------------------------------------------------------------

def convert_fxp(data: bytes, path: str, plugins, with_effects: bool = True,
                force_target: str = "auto"):
    """Convert one Pianoteq ``.fxp`` buffer into ``(report, (doc, states), sounds, assets)``."""
    preset = parse_fxp(data, source_name=path)
    target_kind, subtype = classify_preset(preset, force_target=force_target)

    rep = report.Report(path, preset.name)
    part_rep = rep.part(0, preset.name, f"Pianoteq ({subtype})")

    if target_kind == "ep":
        nodes, states = _convert_electric_piano(preset, subtype, path, plugins, part_rep, with_effects=with_effects)
        tags = ["Pianoteq", "Electric Piano", subtype]
    else:
        nodes, states = _convert_acoustic_piano(preset, path, plugins, part_rep, with_effects=with_effects)
        tags = ["Pianoteq", "Acoustic Piano"]

    desc = f"Converted from Pianoteq .fxp ({preset.instrument or subtype})"
    sid = oscairn.stable_id("pianoteq-fxp-sound", os.path.abspath(path), preset.name)
    sdoc = oscairn.sound_doc(oscairn.info(sid, preset.name, desc, tags), *nodes)

    chain = [n["key"] for n in nodes]
    parts = [oscairn.part(1, preset.name, chain, [oscairn.zone()], level=1.0, pan=0.0)]
    wires = oscairn.part_wires(parts, nodes)
    pid = oscairn.stable_id("pianoteq-fxp-perf", os.path.abspath(path), preset.name)
    doc = oscairn.performance_doc(oscairn.info(pid, preset.name, desc, tags), 120.0, nodes, wires, parts)

    return rep, (doc, states), [(sdoc, states)], {}


def resolve(selectors) -> list[str]:
    """Resolve ``--content`` selectors into deduplicated ``.fxp`` file paths in order."""
    files = []
    for sel in selectors:
        path = os.path.expanduser(sel)
        if os.path.isdir(path):
            found = []
            for root, dirs, names in os.walk(path):
                dirs.sort()
                for name in sorted(names):
                    if os.path.splitext(name)[1].lower() == ".fxp":
                        found.append(os.path.join(root, name))
            files.extend(found)
        elif os.path.isfile(path):
            files.append(path)
        else:
            raise SystemExit(f"no such file or folder: {sel}")
    seen = {}
    for f in files:
        seen.setdefault(os.path.abspath(f), f)
    return list(seen.values())


class PianoteqPrepared(Prepared):
    def __init__(self, files, dry_run: bool = False, with_effects: bool = True, force_target: str = "auto"):
        self.files = files
        self.dry_run = dry_run
        self.with_effects = with_effects
        self.force_target = force_target

    def convert(self, data, path, plugins, options):
        if self.dry_run:
            preset = parse_fxp(data, source_name=path)
            target_kind, subtype = classify_preset(preset, force_target=self.force_target)
            rep = report.Report(path, preset.name)
            part_rep = rep.part(0, preset.name, f"Pianoteq ({subtype})")
            part_rep["target"] = EP_PLUGIN_ID if target_kind == "ep" else PIANO_PLUGIN_ID
            report.add(part_rep, report.CONVERTED, "Pianoteq", subtype)
            doc = {"info": {"id": oscairn.stable_id("pianoteq-fxp", os.path.abspath(path)), "name": preset.name}, "nodes": []}
            return rep, (doc, {}), [], {}
        return convert_fxp(data, path, plugins, with_effects=self.with_effects, force_target=self.force_target)


class PianoteqFxp(Source):
    name = "pianoteq-fxp"
    aliases = ("pianoteq",)
    status = "experimental"
    needs_target_tools = False
    summary = "Pianoteq physical-modeling presets (.fxp) to Oscairn Piano / Oscairn EP"
    content = {"PATH": "a .fxp preset file, or a folder of them (repeatable)"}
    default_content = "."
    converts = (
        "Parses standard Steinberg VST2 .fxp preset containers (CcnK / FPCh XML or key-value chunks, including "
        "zlib-compressed XML) carrying Pianoteq physical-modeling parameters. Maps hammer hardness, strike point, "
        "unison width/detune, impedance/decay, octave stretching, lid position, stereo width, sympathetic/duplex "
        "resonance, damper/pedal noise, 3-band EQ, and reverb to org.oscairn.piano Sounds and Performances for "
        "acoustic piano presets, and routes Rhodes/Tine, Wurlitzer/Reed, and Clavinet presets to org.oscairn.ep "
        "(bell, bark/pickup distance, symmetry, tremolo, drive, cabinet, damper, EQ, and reverb)."
    )
    loses = (
        "Parameter-only conversion: Pianoteq-specific mic placement coordinates, custom per-note Scala/KBM microtuning "
        "tables, and multi-effect chains beyond Reverb are not carried."
    )

    def add_flags(self, parser):
        parser.add_argument(
            "--pianoteq-target",
            choices=("auto", "piano", "ep"),
            default="auto",
            help="override acoustic vs. electric piano routing: auto (default, inferred from instrument/preset name), "
                 "piano (org.oscairn.piano), or ep (org.oscairn.ep)",
        )

    def prepare(self, args, out, staging, targets):
        selectors = list(args.content) or [self.default_content]
        files = resolve(selectors)[:args.limit]
        if not files:
            raise SystemExit("pianoteq-fxp: no .fxp files found (pass --content FILE.fxp or a folder)")
        return PianoteqPrepared(
            files,
            dry_run=args.dry_run,
            with_effects=not args.no_effects,
            force_target=args.pianoteq_target,
        )


register(PianoteqFxp())
