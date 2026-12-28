"""Hammond XK-4 / XK-7 / SK firmware container parser and voicing table extractor.

Parses:
- ZIP-wrapped firmware update archives (``.zip``) containing a firmware image.
- Structured section-based firmware containers (``HSFW`` v1, LE or BE, with CRC32 check).
- Descriptor-driven fixed-offset raw binary firmware images (when a descriptor defines
  explicit section offsets).

Extracts:
- 91-wheel tonewheel levels (``WHLV`` -> ``wheel_level``)
- 91-wheel leakage table (``LEAK`` -> ``leakage``)
- 61-key per-note taper table (``TAPR`` -> ``key_taper``)
- Custom single-cycle tonewheel waveforms (``WAVE`` -> ``wave``)
- Key-click model parameters or 16-bit PCM key-click impulse (``CLCK`` -> ``key_click_model`` + ``noise_click``)
- 9-step drawbar law (``DBLW`` -> ``drawbar_law``)
- Transistor combo organ models (``CMBO`` -> ``combo``)
- Tonewheel generator metadata (``META``)
- Tube amp & Leslie rotary parameters (``AMPR`` -> ``amp``, ``rotary``)
- Optional registration presets (``PRST``)
"""
from __future__ import annotations

from dataclasses import dataclass, field
import io
import math
import os
import struct
import zipfile
import zlib

from ..clonewheel import models as cw_models
from . import registry

FIRMWARE_EXTENSIONS = (".bin", ".upd", ".fw", ".rom", ".sys", ".zip")
_INNER_FIRMWARE_EXTENSIONS = (".bin", ".upd", ".fw", ".rom", ".sys")

_HEADER_SIZE = 24  # magic[4], version:u16, endian:u16, model_code[8], section_count:u16, flags:u16, crc32:u32
_DIR_ENTRY_SIZE = 16  # tag[4], offset:u32, size:u32, encoding:u16, reserved:u16

_FILTER_TYPES = {0: "bypass", 1: "lowpass", 2: "highpass", 3: "bandpass"}
_VIBRATO_CODES = {0: "off", 1: "v1", 2: "v2", 3: "v3", 4: "c1", 5: "c2", 6: "c3", 7: "pitch"}
_ROTARY_SPEED_CODES = {0: "slow", 1: "fast", 2: "brake"}


@dataclass
class HammondPreset:
    """One organ registration preset extracted from firmware (or synthesized default)."""

    name: str
    drawbars: tuple[int, ...] = (8, 8, 8, 0, 0, 0, 0, 0, 0)
    perc_on: bool = True
    perc_harmonic: str = "2nd"
    perc_decay: str = "fast"
    perc_level: str = "normal"
    perc_trigger: str = "single"
    perc_source: str = "wheel"
    vibrato_chorus: str = "c3"
    volume: float = 0.75
    key_click: int = 4
    generator: str = "tonewheel"
    combo_voicing: str = "vox"
    overdrive: float | None = None
    rotary_enabled: bool | None = None
    rotary_speed: str = "slow"


@dataclass
class ExtractedHammondFirmware:
    """All voicing tables, metadata, presets, and provenance extracted from one firmware file."""

    name: str
    source_path: str
    inner_path: str
    verification: registry.VerificationResult
    voicing_overrides: dict = field(default_factory=dict)
    presets: list[HammondPreset] = field(default_factory=list)
    extracted_sections: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _clamp(val: float, lo: float, hi: float) -> float:
    if not math.isfinite(val):
        return lo
    return max(lo, min(hi, val))


def _db_to_lin(db: float) -> float:
    return round(10.0 ** (db / 20.0), 6)


def unwrap_zip_if_needed(data: bytes, path: str) -> tuple[bytes, str]:
    """If ``data`` is a ZIP archive, safely extract the inner firmware image."""
    if not data.startswith(b"PK\x03\x04"):
        return data, os.path.basename(path)

    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"invalid ZIP firmware archive {path}: {exc}") from exc

    with zf:
        candidates = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            norm = info.filename.replace("\\", "/")
            if norm.startswith("/") or ".." in norm.split("/") or "__MACOSX/" in norm:
                continue
            ext = os.path.splitext(norm)[1].lower()
            if ext in _INNER_FIRMWARE_EXTENSIONS:
                candidates.append(info)
        if not candidates:
            raise ValueError(
                f"ZIP archive {path} contains no firmware image "
                f"({', '.join(_INNER_FIRMWARE_EXTENSIONS)})"
            )
        # Prefer the largest firmware image if multiple files exist.
        candidates.sort(key=lambda item: (-item.file_size, item.filename))
        chosen = candidates[0]
        return zf.read(chosen), chosen.filename


def peek_model_code(data: bytes) -> str | None:
    """Read the 8-byte ASCII model code from an ``HSFW`` header if present."""
    if len(data) >= _HEADER_SIZE and data[:4] == registry.HSFW_MAGIC:
        raw = data[8:16].split(b"\x00", 1)[0]
        try:
            code = raw.decode("ascii").strip()
            return code or None
        except UnicodeDecodeError:
            return None
    return None


def _parse_wheel_levels(payload: bytes, endian: str, encoding: int) -> list[float]:
    if len(payload) < cw_models.WHEEL_COUNT * 2:
        raise ValueError(f"WHLV section too short ({len(payload)} bytes; expected at least {cw_models.WHEEL_COUNT * 2})")
    if encoding == 1:
        # Signed int16 centi-dB (e.g., -415 -> -4.15 dB)
        raw = struct.unpack_from(f"{endian}{cw_models.WHEEL_COUNT}h", payload, 0)
        return [round(_clamp(_db_to_lin(v / 100.0), 0.0, 4.0), 6) for v in raw]
    # Default encoding 0: uint16 Q12 linear gain (4096 == 1.0)
    raw = struct.unpack_from(f"{endian}{cw_models.WHEEL_COUNT}H", payload, 0)
    return [round(_clamp(v / 4096.0, 0.0, 4.0), 6) for v in raw]


def _parse_leakage(payload: bytes, endian: str, encoding: int) -> list[float]:
    if encoding == 1:
        if len(payload) < cw_models.WHEEL_COUNT * 4:
            raise ValueError(f"LEAK float32 section too short ({len(payload)} bytes)")
        raw = struct.unpack_from(f"{endian}{cw_models.WHEEL_COUNT}f", payload, 0)
        return [round(_clamp(v, 0.0, 1.0), 6) for v in raw]
    if len(payload) < cw_models.WHEEL_COUNT * 2:
        raise ValueError(f"LEAK section too short ({len(payload)} bytes; expected at least {cw_models.WHEEL_COUNT * 2})")
    raw = struct.unpack_from(f"{endian}{cw_models.WHEEL_COUNT}H", payload, 0)
    return [round(_clamp(v / 32768.0, 0.0, 1.0), 6) for v in raw]


def _parse_key_taper(payload: bytes, endian: str, encoding: int) -> list[float]:
    if len(payload) < cw_models.KEY_COUNT * 2:
        raise ValueError(f"TAPR section too short ({len(payload)} bytes; expected at least {cw_models.KEY_COUNT * 2})")
    if encoding == 1:
        raw = struct.unpack_from(f"{endian}{cw_models.KEY_COUNT}H", payload, 0)
        return [round(_clamp(v / 4096.0, 0.0, 4.0), 6) for v in raw]
    # Default encoding 0: signed int16 centi-dB
    raw = struct.unpack_from(f"{endian}{cw_models.KEY_COUNT}h", payload, 0)
    return [round(_clamp(_db_to_lin(v / 100.0), 0.0, 4.0), 6) for v in raw]


def _parse_wave_cycles(payload: bytes, endian: str) -> list[dict]:
    if len(payload) < 2:
        raise ValueError("WAVE section too short")
    count = struct.unpack_from(f"{endian}H", payload, 0)[0]
    pos = 2
    waves: list[dict] = []
    seen: set[int] = set()
    for _ in range(count):
        if pos + 3 > len(payload):
            raise ValueError("truncated WAVE entry header")
        wheel, sample_count = struct.unpack_from(f"{endian}BH", payload, pos)
        pos += 3
        byte_len = sample_count * 2
        if pos + byte_len > len(payload):
            raise ValueError(f"truncated WAVE entry for wheel {wheel}")
        if not (1 <= wheel <= cw_models.WHEEL_COUNT) or wheel in seen:
            raise ValueError(f"invalid or duplicate wheel index {wheel} in WAVE section")
        if not (2 <= sample_count <= 4096):
            raise ValueError(f"invalid cycle length {sample_count} for wheel {wheel}")
        samples = struct.unpack_from(f"{endian}{sample_count}h", payload, pos)
        pos += byte_len
        peak = max((abs(s) for s in samples), default=0)
        scale = float(peak) if peak > 0 else 32767.0
        cycle = [round(_clamp(s / scale, -1.0, 1.0), 5) for s in samples]
        waves.append({"wheel": int(wheel), "cycle": cycle})
        seen.add(wheel)
    return waves


def _analyze_pcm_key_click(samples: tuple[int, ...], sample_rate: int) -> tuple[float, dict]:
    """Derive ``noise_click`` and ``key_click_model`` parameters from a 16-bit PCM click impulse."""
    if not samples or sample_rate <= 0:
        raise ValueError("empty PCM key-click impulse")
    norm = [s / 32768.0 for s in samples]
    peak = max(abs(x) for x in norm) or 1e-6
    rms = math.sqrt(sum(x * x for x in norm) / len(norm))
    crest = peak / max(rms, 1e-6)

    # Estimate effective click spread from samples above 20% of peak.
    thresh = 0.2 * peak
    active_indices = [i for i, x in enumerate(norm) if abs(x) >= thresh]
    if active_indices:
        span_samples = max(1, active_indices[-1] - active_indices[0] + 1)
    else:
        span_samples = len(norm)
    spread_ms = _clamp((span_samples / float(sample_rate)) * 1000.0, 0.2, 5.0)

    # Zero-crossing rate estimates the dominant transformer/click resonance frequency.
    crossings = sum(1 for a, b in zip(norm, norm[1:]) if (a >= 0.0) != (b >= 0.0))
    duration_s = max(len(norm) / float(sample_rate), 1e-4)
    zcr_hz = (crossings / 2.0) / duration_s
    transformer_hz = _clamp(zcr_hz, 800.0, 4000.0)

    noise_click = round(_clamp(peak * 1.4, 0.1, 4.0), 4)
    contact_bounce = round(_clamp(0.4 + 0.25 * math.log1p(crest), 0.0, 2.0), 4)
    transformer_q = round(_clamp(1.0 + 0.15 * (crest - 1.5), 0.5, 4.0), 4)
    transformer_sag = round(_clamp(0.08 + 0.08 * rms / max(peak, 1e-6), 0.0, 0.5), 4)

    return noise_click, {
        "contact_bounce": contact_bounce,
        "bounce_spread_ms": round(spread_ms, 4),
        "transformer_hz": round(transformer_hz, 2),
        "transformer_q": transformer_q,
        "transformer_sag": transformer_sag,
    }


def _parse_key_click(payload: bytes, endian: str, encoding: int) -> tuple[float, dict]:
    if encoding == 1:
        # 16-bit PCM key-click impulse: sample_rate:u32, count:u32, samples:i16[count]
        if len(payload) < 8:
            raise ValueError("PCM CLCK section too short")
        sample_rate, count = struct.unpack_from(f"{endian}II", payload, 0)
        if len(payload) < 8 + count * 2 or count < 4:
            raise ValueError("truncated PCM CLCK impulse")
        samples = struct.unpack_from(f"{endian}{count}h", payload, 8)
        return _analyze_pcm_key_click(samples, sample_rate)

    # Default encoding 0: 6 float32 values
    if len(payload) < 24:
        raise ValueError("parametric CLCK section too short (expected 24 bytes)")
    noise_click, bounce, spread_ms, tx_hz, tx_q, tx_sag = struct.unpack_from(f"{endian}6f", payload, 0)
    return round(_clamp(noise_click, 0.0, 4.0), 4), {
        "contact_bounce": round(_clamp(bounce, 0.0, 2.0), 4),
        "bounce_spread_ms": round(_clamp(spread_ms, 0.2, 5.0), 4),
        "transformer_hz": round(_clamp(tx_hz, 800.0, 4000.0), 2),
        "transformer_q": round(_clamp(tx_q, 0.5, 4.0), 4),
        "transformer_sag": round(_clamp(tx_sag, 0.0, 0.5), 4),
    }


def _parse_drawbar_law(payload: bytes, endian: str) -> list[float]:
    if len(payload) < cw_models.DRAWBAR_STEPS * 2:
        raise ValueError("DBLW section too short (expected 18 bytes)")
    raw = struct.unpack_from(f"{endian}{cw_models.DRAWBAR_STEPS}H", payload, 0)
    peak = max(raw) or 1
    law = [round(_clamp(v / float(peak), 0.0, 1.0), 6) for v in raw]
    law[0] = 0.0
    law[-1] = 1.0
    for i in range(1, len(law)):
        if law[i] < law[i - 1]:
            law[i] = law[i - 1]
    return law


def _parse_combo_models(payload: bytes, endian: str) -> list[dict]:
    # 2 transistor organ models (Vox, Farfisa), each 44 bytes:
    # 4f level, 4f pulse, B filter_type, 3x pad, f filter_hz, f filter_q, f output -> 48 bytes each
    entry_size = 48
    if len(payload) < entry_size * 2:
        raise ValueError(f"CMBO section too short ({len(payload)} bytes; expected {entry_size * 2})")
    combos = []
    for i in range(2):
        off = i * entry_size
        levels = [round(_clamp(v, 0.0, 1.0), 5) for v in struct.unpack_from(f"{endian}4f", payload, off)]
        pulses = [round(_clamp(v, 0.01, 0.99), 5) for v in struct.unpack_from(f"{endian}4f", payload, off + 16)]
        ftype_code = struct.unpack_from(f"{endian}B", payload, off + 32)[0]
        fhz, fq, out_gain = struct.unpack_from(f"{endian}3f", payload, off + 36)
        ftype = _FILTER_TYPES.get(ftype_code, "lowpass")
        if ftype == "bypass":
            flt: dict = {"type": "bypass"}
        else:
            flt = {
                "type": ftype,
                "hz": round(_clamp(fhz, 20.0, 20000.0), 2),
                "q": round(_clamp(fq, 0.1, 20.0), 4),
            }
        combos.append({
            "level": levels,
            "pulse": pulses,
            "filter": flt,
            "output": round(_clamp(out_gain, 0.0, 4.0), 5),
        })
    return combos


def _parse_meta(payload: bytes, endian: str) -> dict:
    # 20 bytes: crosstalk:f, perc_drop_db:f, robbing_db:f, foldback_db_oct:f,
    #           perc_cancel_1ft:B, lowest_wheel:B, out_of_range:B, reserved:B
    if len(payload) < 20:
        raise ValueError("META section too short (expected 20 bytes)")
    crosstalk, perc_drop, robbing, foldback, cancel_1ft, lowest_wheel, oor = struct.unpack_from(
        f"{endian}ffffBBB", payload, 0
    )
    return {
        "compartment_crosstalk": round(_clamp(crosstalk, 0.0, 0.5), 6),
        "perc_normal_drawbar_drop_db": round(_clamp(perc_drop, -6.0, 0.0), 4),
        "robbing_depth_db": round(_clamp(robbing, -12.0, 0.0), 4),
        "foldback_db_per_octave": round(_clamp(foldback, -12.0, 0.0), 4),
        "perc_cancel_1ft": bool(cancel_1ft),
        "lowest_wheel": int(_clamp(lowest_wheel, 1, 13)),
        "out_of_range": "fold" if oor else "extend",
    }


def _parse_amp_rotary(payload: bytes, endian: str) -> tuple[dict, dict]:
    # 52 bytes:
    # amp: drive, asymmetry, sag, pre_emphasis_hz, tone_lpf_hz (5f = 20B)
    # rotary: enabled(B), pad(3x), crossover_hz, horn_slow_hz, horn_fast_hz,
    #         drum_slow_hz, drum_fast_hz, horn_level, drum_level (7f = 28B) -> total 52B
    if len(payload) < 52:
        raise ValueError("AMPR section too short (expected 52 bytes)")
    drive, asym, sag, pre_hz, lpf_hz = struct.unpack_from(f"{endian}5f", payload, 0)
    rot_enabled = bool(struct.unpack_from(f"{endian}B", payload, 20)[0])
    xover, h_slow, h_fast, d_slow, d_fast, h_lvl, d_lvl = struct.unpack_from(f"{endian}7f", payload, 24)
    amp = {
        "drive": round(_clamp(drive, 0.0, 1.0), 4),
        "asymmetry": round(_clamp(asym, 0.0, 1.0), 4),
        "sag": round(_clamp(sag, 0.0, 1.0), 4),
        "pre_emphasis_hz": round(_clamp(pre_hz, 80.0, 1500.0), 2),
        "tone_lpf_hz": round(_clamp(lpf_hz, 2000.0, 16000.0), 2),
        "shaper_curve": cw_models._default_shaper_curve(),
    }
    rotary = cw_models._leslie_122_rotary(enabled=rot_enabled)
    rotary.update({
        "crossover_hz": round(_clamp(xover, 200.0, 2000.0), 2),
        "horn_slow_hz": round(_clamp(h_slow, 0.2, 3.0), 3),
        "horn_fast_hz": round(_clamp(h_fast, 3.0, 12.0), 3),
        "drum_slow_hz": round(_clamp(d_slow, 0.2, 3.0), 3),
        "drum_fast_hz": round(_clamp(d_fast, 2.5, 10.0), 3),
        "horn_level": round(_clamp(h_lvl, 0.0, 2.0), 4),
        "drum_level": round(_clamp(d_lvl, 0.0, 2.0), 4),
    })
    return amp, rotary


def _parse_presets(payload: bytes, endian: str) -> list[HammondPreset]:
    # count:u16 followed by count * 48-byte records:
    #   name[24], drawbars[9B], perc_flags(B), vibrato(B), key_click(B),
    #   generator(B), combo_voicing(B), rotary_flags(B), overdrive_u8(B), volume_u8(B), pad[7]
    record_size = 48
    if len(payload) < 2:
        raise ValueError("PRST section too short")
    count = struct.unpack_from(f"{endian}H", payload, 0)[0]
    if len(payload) < 2 + count * record_size:
        raise ValueError("truncated PRST preset table")
    presets: list[HammondPreset] = []
    for i in range(count):
        off = 2 + i * record_size
        raw_name = payload[off:off + 24].split(b"\x00", 1)[0]
        name = raw_name.decode("utf-8", errors="ignore").strip() or f"Preset {i + 1}"
        drawbars = tuple(max(0, min(8, b)) for b in payload[off + 24:off + 33])
        perc_flags, vib_code, click, gen_code, combo_code, rot_flags, od_u8, vol_u8 = struct.unpack_from(
            f"{endian}8B", payload, off + 33
        )
        presets.append(HammondPreset(
            name=name,
            drawbars=drawbars,
            perc_on=bool(perc_flags & 0x01),
            perc_harmonic="3rd" if (perc_flags & 0x02) else "2nd",
            perc_decay="slow" if (perc_flags & 0x04) else "fast",
            perc_level="normal" if (perc_flags & 0x08) else "soft",
            perc_trigger="multi" if (perc_flags & 0x10) else "single",
            perc_source="oscillator" if (perc_flags & 0x20) else "wheel",
            vibrato_chorus=_VIBRATO_CODES.get(vib_code, "off"),
            volume=round(_clamp(vol_u8 / 255.0, 0.0, 1.0), 4),
            key_click=max(0, min(10, click)),
            generator="transistor" if gen_code else "tonewheel",
            combo_voicing="farfisa" if combo_code else "vox",
            overdrive=round(_clamp(od_u8 / 255.0, 0.0, 1.0), 4),
            rotary_enabled=bool(rot_flags & 0x01),
            rotary_speed=_ROTARY_SPEED_CODES.get((rot_flags >> 1) & 0x03, "slow"),
        ))
    return presets


def _parse_section(
    tag: bytes,
    payload: bytes,
    endian: str,
    encoding: int,
    overrides: dict,
    presets: list[HammondPreset],
    extracted: list[str],
    warnings: list[str],
) -> None:
    if tag == b"WHLV":
        overrides["wheel_level"] = _parse_wheel_levels(payload, endian, encoding)
        extracted.append("wheel_level (91 wheels)")
    elif tag == b"LEAK":
        overrides["leakage"] = _parse_leakage(payload, endian, encoding)
        extracted.append("leakage (91 wheels)")
    elif tag == b"TAPR":
        overrides["key_taper"] = _parse_key_taper(payload, endian, encoding)
        extracted.append("key_taper (61 keys)")
    elif tag == b"WAVE":
        waves = _parse_wave_cycles(payload, endian)
        if waves:
            overrides["wave"] = waves
            extracted.append(f"wave ({len(waves)} single-cycle waveform(s))")
    elif tag == b"CLCK":
        noise_click, click_model = _parse_key_click(payload, endian, encoding)
        overrides["noise_click"] = noise_click
        overrides["key_click_model"] = click_model
        extracted.append("key_click_model" + (" (from PCM impulse)" if encoding == 1 else ""))
    elif tag == b"DBLW":
        overrides["drawbar_law"] = _parse_drawbar_law(payload, endian)
        extracted.append("drawbar_law (9 steps)")
    elif tag == b"CMBO":
        overrides["combo"] = _parse_combo_models(payload, endian)
        extracted.append("combo (2 transistor-organ models)")
    elif tag == b"META":
        overrides.update(_parse_meta(payload, endian))
        extracted.append("tonewheel metadata")
    elif tag == b"AMPR":
        amp, rotary = _parse_amp_rotary(payload, endian)
        overrides["amp"] = amp
        overrides["rotary"] = rotary
        extracted.append("amp & rotary")
    elif tag == b"PRST":
        presets.extend(_parse_presets(payload, endian))
        extracted.append(f"presets ({len(presets)})")
    else:
        tag_text = tag.decode("ascii", errors="replace")
        warnings.append(f"skipped unrecognized firmware section tag {tag_text!r} ({len(payload)} bytes)")


def _parse_hsfw_container(
    image: bytes,
    overrides: dict,
    presets: list[HammondPreset],
    extracted: list[str],
    warnings: list[str],
) -> None:
    if len(image) < _HEADER_SIZE:
        raise ValueError("HSFW firmware container truncated before header")
    version_le, endian_flag = struct.unpack_from("<HH", image, 4)
    if version_le != registry.HSFW_VERSION:
        raise ValueError(f"unsupported HSFW container version {version_le} (expected {registry.HSFW_VERSION})")
    endian = ">" if endian_flag == 1 else "<"
    section_count, _flags, expected_crc = struct.unpack_from(f"{endian}HHI", image, 16)
    dir_end = _HEADER_SIZE + section_count * _DIR_ENTRY_SIZE
    if len(image) < dir_end:
        raise ValueError("HSFW firmware container truncated in section directory")

    actual_crc = zlib.crc32(image[dir_end:]) & 0xFFFFFFFF
    if expected_crc != 0 and actual_crc != expected_crc:
        raise ValueError(
            f"HSFW firmware payload CRC32 mismatch: expected 0x{expected_crc:08x}, got 0x{actual_crc:08x}"
        )

    for i in range(section_count):
        off = _HEADER_SIZE + i * _DIR_ENTRY_SIZE
        tag = image[off:off + 4]
        sec_offset, sec_size, encoding, _reserved = struct.unpack_from(f"{endian}IIHH", image, off + 4)
        if sec_offset < dir_end or sec_offset + sec_size > len(image):
            raise ValueError(
                f"HSFW section {tag!r} out of bounds (offset={sec_offset}, size={sec_size}, image={len(image)})"
            )
        payload = image[sec_offset:sec_offset + sec_size]
        _parse_section(tag, payload, endian, encoding, overrides, presets, extracted, warnings)


def _parse_fixed_offset_image(
    image: bytes,
    desc: registry.FirmwareDescriptor,
    overrides: dict,
    presets: list[HammondPreset],
    extracted: list[str],
    warnings: list[str],
) -> None:
    fixed = [sec for sec in desc.sections if sec.offset is not None and sec.size is not None]
    if not fixed:
        raise ValueError(
            f"unrecognized Hammond firmware binary layout (missing HSFW container header and "
            f"descriptor {desc.id!r} defines no fixed raw offsets)"
        )
    for sec in fixed:
        end = sec.offset + sec.size
        if end > len(image):
            if sec.required:
                raise ValueError(f"firmware image too short for required section {sec.name}")
            warnings.append(f"firmware image ended before optional section {sec.name}")
            continue
        encoding = 1 if sec.encoding in ("i16_cdb", "f32", "pcm") else 0
        _parse_section(sec.tag, image[sec.offset:end], desc.endian, encoding, overrides, presets, extracted, warnings)


def _default_presets(model_name: str, has_combo: bool) -> list[HammondPreset]:
    presets = [
        HammondPreset(
            name=f"{model_name} 888 Jazz",
            drawbars=(8, 8, 8, 0, 0, 0, 0, 0, 0),
            perc_on=True,
            perc_harmonic="3rd",
            perc_decay="fast",
            perc_level="normal",
            vibrato_chorus="c3",
            rotary_speed="slow",
        ),
        HammondPreset(
            name=f"{model_name} Full Organ",
            drawbars=(8, 8, 8, 8, 8, 8, 8, 8, 8),
            perc_on=False,
            vibrato_chorus="v2",
            rotary_speed="fast",
        ),
    ]
    if has_combo:
        presets.append(
            HammondPreset(
                name=f"{model_name} Transistor Combo",
                drawbars=(8, 6, 8, 4, 0, 0, 0, 0, 0),
                perc_on=False,
                vibrato_chorus="v1",
                generator="transistor",
                combo_voicing="vox",
                rotary_enabled=False,
            )
        )
    return presets


def parse_firmware(
    data: bytes,
    path: str,
    *,
    allow_unverified: bool = False,
    profile: str | None = None,
    extra_hashes: dict[str, tuple[str, str]] | None = None,
) -> ExtractedHammondFirmware:
    """Verify and parse a Hammond XK-4 / XK-7 / SK firmware update file."""
    image, inner_name = unwrap_zip_if_needed(data, path)
    detected_code = peek_model_code(image)

    # Hash verification runs on the outer file the user downloaded.
    verification = registry.verify_firmware(
        data,
        path,
        allow_unverified=allow_unverified,
        profile=profile,
        detected_model_code=detected_code,
        extra_hashes=extra_hashes,
    )

    overrides: dict = {}
    presets: list[HammondPreset] = []
    extracted: list[str] = []
    warnings: list[str] = []

    if image.startswith(registry.HSFW_MAGIC):
        _parse_hsfw_container(image, overrides, presets, extracted, warnings)
    else:
        _parse_fixed_offset_image(image, verification.descriptor, overrides, presets, extracted, warnings)

    if not extracted:
        raise ValueError(f"no organ voicing tables found in firmware image {path}")

    if not presets:
        presets = _default_presets(verification.descriptor.model, has_combo="combo" in overrides)

    if not verification.verified:
        warnings.append(
            f"unverified firmware accepted via --allow-unverified (SHA-256 {verification.sha256[:16]}...)"
        )

    return ExtractedHammondFirmware(
        name=f"{verification.descriptor.model} Personal Voicing",
        source_path=path,
        inner_path=inner_name,
        verification=verification,
        voicing_overrides=overrides,
        presets=presets,
        extracted_sections=extracted,
        warnings=warnings,
    )
