"""Roland V-Piano, SuperNATURAL Acoustic Piano, and SuperNATURAL EP parsers and converters.

Decodes:
- ``VPN `` / ``VPNa`` (V-Piano) and ``SNAP`` (SuperNATURAL Acoustic Piano) -> ``org.oscairn.piano``
  (``OSCS`` v1 binary state + optional ``org.oscairn.piano.model`` ``.opiano-model`` for per-note voicing).
- ``SNEP`` (SuperNATURAL Electric Piano) -> ``org.oscairn.ep``
  (``OSCS`` v1 binary state + optional ``org.oscairn.ep.model`` ``.oep-model`` for per-note voicing).
"""
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
import re
import struct

from ... import oscairn, report
from . import svz, zencore

PIANO_PLUGIN_ID = "org.oscairn.piano"
EP_PLUGIN_ID = "org.oscairn.ep"
PIANO_MODEL_TYPE = "org.oscairn.piano.model"
EP_MODEL_TYPE = "org.oscairn.ep.model"

# OSCS state format (oscairn-plugin Rust SDK):
# b"OSCS" + uint8(1) + uint32_le(1) + uint32_le(param_count) + [uint32_le(id), float64_le(val)]*N + uint32_le(body_len) + body
_OSCS_MAGIC = b"OSCS"

PIANO_MODELS = {
    0: "Concert Grand",
    1: "Ballad Grand",
    2: "Stage Grand",
    3: "Mellow Grand",
    4: "Bright Grand",
    5: "Upright",
}
PIANO_MODEL_IDS = {v: k for k, v in PIANO_MODELS.items()}

EP_TYPES = {
    0: "Tine",
    1: "Reed",
    2: "Clavinet",
}
EP_TYPE_IDS = {v: k for k, v in EP_TYPES.items()}

EP_CABINETS = {
    0: "model",
    1: "direct",
    2: "suitcase-4x10",
    3: "twin",
    4: "wurli-200a",
    5: "clavinet-d6",
}
EP_CABINET_IDS = {v: k for k, v in EP_CABINETS.items()}

EP_TREMOLO_SHAPES = {
    0: "model",
    1: "optical-suitcase",
    2: "optical-reed",
    3: "sine",
    4: "triangle",
    5: "square",
}
EP_TREMOLO_SHAPE_IDS = {v: k for k, v in EP_TREMOLO_SHAPES.items()}

CLAVINET_PICKUPS = {0: "CB", 1: "CA", 2: "DB", 3: "DA"}
CLAVINET_PICKUP_IDS = {v: k for k, v in CLAVINET_PICKUPS.items()}

# Binary chunk layouts (little-endian)
# Piano (VPN / SNAP):
# 16s name, B model_id, B lid (0..6), B string_res (0..127), B damper_res (0..127), B key_off_res (0..127),
# b hammer_hardness (-63..63), B hammer_noise (0..127), B damper_noise (0..127), B pedal_noise (0..127),
# B duplex_scale (0..127), B stretch_tuning (0..127), B unison_detune (0..127), B string_decay (0..127),
# b tone_character (-63..63), b vel_curve (-63..63), B soundboard (0..127), B stereo_width (0..127),
# h fine_tune (-100..100 cents), B level (0..127), b pan (-63..63),
# b eq_low (-12..12), b eq_mid (-12..12), H eq_mid_hz (200..4000), b eq_high (-12..12), B voicing_count
_PIANO_FMT = "<16sBBBBBbBBBBBBBbbBBhBbbbHbB"
_PIANO_SIZE = struct.calcsize(_PIANO_FMT)
# Per-note piano voicing record: B key (21..108), h tune_tenths (-500..500), h level_tenths (-120..120), b character (-50..50)
_PIANO_NOTE_FMT = "<Bhhb"
_PIANO_NOTE_SIZE = struct.calcsize(_PIANO_NOTE_FMT)

# SuperNATURAL EP (SNEP):
# 16s name, B ep_type (0=Tine,1=Reed,2=Clavinet), B hardness (0..127), B bell (0..127), B bark (0..127),
# B pickup_sym (0..127), B decay (0..127), B damper (0..127), B key_off_noise (0..127), B vel_sens (0..127),
# b bass_db (-15..15), b treble_db (-15..15), B drive (0..127),
# B trem_on, B trem_depth (0..127), H trem_rate_x100 (10..1200), B trem_stereo, B trem_shape (0..5),
# B cabinet (0..5), B clav_pickup (0..3), B clav_mute (0..127), B clav_rocker_bits (bit0..3),
# B bend_range (0..24), B level (0..127), b pan (-63..63), B voicing_count
_EP_FMT = "<16sBBBBBBBBBbbBBBHBBBBBBBBbB"
_EP_SIZE = struct.calcsize(_EP_FMT)
# Per-note EP voicing record: B key (0..127), h tune_tenths (-1000..1000), h level_tenths (-240..240), h bell_tenths (-240..240), h bark_tenths (-240..240)
_EP_NOTE_FMT = "<Bhhhh"
_EP_NOTE_SIZE = struct.calcsize(_EP_NOTE_FMT)


@dataclass(frozen=True)
class PianoNoteVoicing:
    """Per-key voicing offset for V-Piano / SuperNATURAL Acoustic Piano."""

    key: int
    tune_cents: float = 0.0
    level_db: float = 0.0
    character: int = 0  # -50..50 (softer..harder felt)


@dataclass
class PianoTone:
    """Typed IR for a Roland V-Piano (``VPN ``) or SuperNATURAL Acoustic Piano (``SNAP``) tone."""

    name: str = "Concert Grand"
    engine: str = "V-Piano"         # "V-Piano" or "SN-AP"
    piano_model: str = "Concert Grand"
    lid: int = 4                    # 0=Closed .. 6=Full Open
    string_resonance: int = 64      # 0..127
    damper_resonance: int = 64      # 0..127
    key_off_resonance: int = 64     # 0..127
    hammer_hardness: int = 0        # -63..63
    hammer_noise: int = 64          # 0..127
    damper_noise: int = 64          # 0..127
    pedal_noise: int = 64           # 0..127
    duplex_scale: int = 64          # 0..127
    stretch_tuning: int = 64        # 0..127 (0=equal, 64=100%, 127=200%)
    unison_detune: int = 32         # 0..127 (32 -> ~100%)
    string_decay: int = 64          # 0..127 (64 -> 100%)
    tone_character: int = 0         # -63..63
    vel_curve: int = 0              # -63..63
    soundboard: int = 64            # 0..127
    stereo_width: int = 64          # 0..127 (64 -> 100%)
    fine_tune: int = 0              # -100..100 cents
    level: int = 100                # 0..127
    pan: int = 0                    # -63..63
    eq_low_db: int = 0              # -12..12
    eq_mid_db: int = 0              # -12..12
    eq_mid_hz: int = 1000           # 200..4000
    eq_high_db: int = 0             # -12..12
    per_note_voicing: list[PianoNoteVoicing] = field(default_factory=list)
    mfx: zencore.MfxBlock = field(default_factory=zencore.MfxBlock)


@dataclass(frozen=True)
class EpNoteVoicing:
    """Per-key voicing offset for SuperNATURAL Electric Piano."""

    key: int
    tune_cents: float = 0.0
    level_db: float = 0.0
    bell_db: float = 0.0
    bark_db: float = 0.0


@dataclass
class EpTone:
    """Typed IR for a Roland SuperNATURAL Electric Piano (``SNEP``) tone."""

    name: str = "SuperNATURAL EP"
    ep_type: str = "Tine"           # "Tine", "Reed", "Clavinet"
    hardness: int = 64              # 0..127
    bell: int = 64                  # 0..127
    bark: int = 64                  # 0..127 (pickup proximity / bark)
    pickup_symmetry: int = 64       # 0..127
    decay: int = 64                 # 0..127
    damper: int = 64                # 0..127
    key_off_noise: int = 64         # 0..127
    vel_sens: int = 64              # 0..127
    bass_db: int = 0                # -15..15
    treble_db: int = 0              # -15..15
    drive: int = 0                  # 0..127
    tremolo_on: bool = False
    tremolo_depth: int = 0          # 0..127
    tremolo_rate_hz: float = 5.0    # 0.1..12.0 Hz
    tremolo_stereo: bool = True
    tremolo_shape: int = 0          # 0=model, 1=optical-suitcase, 2=optical-reed, 3=sine, 4=triangle, 5=square
    cabinet: int = 0                # 0=model, 1=direct, 2=suitcase-4x10, 3=twin, 4=wurli-200a, 5=clavinet-d6
    clavinet_pickup: int = 0        # 0=CB, 1=CA, 2=DB, 3=DA
    clavinet_mute: int = 0          # 0..127
    clavinet_rocker: tuple[bool, bool, bool, bool] = (False, False, False, False)
    bend_range: int = 2             # 0..24 st
    level: int = 100                # 0..127
    pan: int = 0                    # -63..63
    per_note_voicing: list[EpNoteVoicing] = field(default_factory=list)
    mfx: zencore.MfxBlock = field(default_factory=zencore.MfxBlock)


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _clamp_i(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def _lin(v: float, lo: float, hi: float, out_lo: float, out_hi: float) -> float:
    t = max(0.0, min(1.0, (v - lo) / (hi - lo))) if hi != lo else 0.0
    return out_lo + t * (out_hi - out_lo)


def _ascii(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()


def _pad_ascii(text: str, size: int) -> bytes:
    return text.encode("ascii", errors="replace")[:size].ljust(size, b"\x00")


def _level_127_to_db(val: int, min_db: float = -60.0, max_db: float = 12.0, nominal: int = 64) -> float:
    """Map a 0..127 level/resonance control onto a dB offset where 0 is off and *nominal* is 0 dB."""
    if val <= 0:
        return min_db
    if val <= nominal:
        # 1..nominal -> ~-24..0 dB smoothly, 0 -> min_db
        ratio = val / float(nominal)
        return _clamp(20.0 * math.log10(ratio), min_db, 0.0)
    return _lin(val, nominal, 127, 0.0, max_db)


def encode_oscs_state(params: dict[int, float], choice: dict | None = None) -> bytes:
    """Encode an ``OSCS`` v1 binary plugin state for ``org.oscairn.piano`` or ``org.oscairn.ep``."""
    ordered = sorted(params.items())
    body = json.dumps(choice, separators=(",", ":")).encode("utf-8") if choice else b""
    out = bytearray()
    out.extend(_OSCS_MAGIC)
    out.append(1)  # OSCS format version
    out.extend(struct.pack("<II", 1, len(ordered)))
    for pid, val in ordered:
        out.extend(struct.pack("<Id", int(pid), float(val)))
    out.extend(struct.pack("<I", len(body)))
    out.extend(body)
    return bytes(out)


def decode_oscs_state(data: bytes) -> tuple[dict[int, float], dict | None]:
    """Decode an ``OSCS`` v1 binary plugin state into ``(params_by_id, choice_or_none)``."""
    if len(data) < 17 or data[:4] != _OSCS_MAGIC or data[4] != 1:
        raise ValueError("not an OSCS v1 state")
    _plugin_ver, count = struct.unpack_from("<II", data, 5)
    pos = 13
    params = {}
    for _ in range(count):
        pid, val = struct.unpack_from("<Id", data, pos)
        params[pid] = val
        pos += 12
    body_len = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    body = data[pos:pos + body_len]
    choice = json.loads(body.decode("utf-8")) if body else None
    return params, choice


# ---------------------------------------------------------------------------
# V-Piano (VPN ) and SuperNATURAL Acoustic Piano (SNAP)
# ---------------------------------------------------------------------------

def parse_piano(data: bytes, engine: str = "V-Piano", default_name: str = "") -> PianoTone:
    """Parse a ``VPN `` / ``VPNa`` or ``SNAP`` chunk payload into a :class:`PianoTone`."""
    if len(data) < _PIANO_SIZE:
        raise svz.SvzFormatError(f"{engine} chunk too short ({len(data)} < {_PIANO_SIZE})")
    (raw_name, model_id, lid, str_res, damp_res, key_off_res,
     hardness, hammer_noise, damp_noise, ped_noise,
     duplex, stretch, unison, decay,
     tone_char, vel_curve, board, width,
     fine_tune, level, pan,
     eq_low, eq_mid, eq_mid_hz, eq_high, vcount) = struct.unpack_from(_PIANO_FMT, data, 0)

    pos = _PIANO_SIZE
    voicing: list[PianoNoteVoicing] = []
    for _ in range(min(vcount, 88)):
        if pos + _PIANO_NOTE_SIZE > len(data):
            raise svz.SvzFormatError(f"{engine} chunk truncated while reading per-note voicing")
        key, tune_10, lvl_10, ch = struct.unpack_from(_PIANO_NOTE_FMT, data, pos)
        pos += _PIANO_NOTE_SIZE
        if 21 <= key <= 108:
            voicing.append(PianoNoteVoicing(
                key=key,
                tune_cents=_clamp(tune_10 / 10.0, -50.0, 50.0),
                level_db=_clamp(lvl_10 / 10.0, -12.0, 12.0),
                character=_clamp_i(ch, -50, 50),
            ))

    mfx = zencore.MfxBlock()
    if pos + 8 <= len(data) and data[pos:pos + 4] == b"MFXa":
        mfx_size = struct.unpack_from("<I", data, pos + 4)[0]
        if pos + 8 + mfx_size <= len(data):
            mfx = zencore._decode_mfx(data[pos + 8:pos + 8 + mfx_size])

    return PianoTone(
        name=_ascii(raw_name) or default_name or engine,
        engine=engine,
        piano_model=PIANO_MODELS.get(model_id, "Concert Grand"),
        lid=_clamp_i(lid, 0, 6),
        string_resonance=_clamp_i(str_res, 0, 127),
        damper_resonance=_clamp_i(damp_res, 0, 127),
        key_off_resonance=_clamp_i(key_off_res, 0, 127),
        hammer_hardness=_clamp_i(hardness, -63, 63),
        hammer_noise=_clamp_i(hammer_noise, 0, 127),
        damper_noise=_clamp_i(damp_noise, 0, 127),
        pedal_noise=_clamp_i(ped_noise, 0, 127),
        duplex_scale=_clamp_i(duplex, 0, 127),
        stretch_tuning=_clamp_i(stretch, 0, 127),
        unison_detune=_clamp_i(unison, 0, 127),
        string_decay=_clamp_i(decay, 0, 127),
        tone_character=_clamp_i(tone_char, -63, 63),
        vel_curve=_clamp_i(vel_curve, -63, 63),
        soundboard=_clamp_i(board, 0, 127),
        stereo_width=_clamp_i(width, 0, 127),
        fine_tune=_clamp_i(fine_tune, -100, 100),
        level=_clamp_i(level, 0, 127),
        pan=_clamp_i(pan, -63, 63),
        eq_low_db=_clamp_i(eq_low, -12, 12),
        eq_mid_db=_clamp_i(eq_mid, -12, 12),
        eq_mid_hz=_clamp_i(eq_mid_hz, 200, 4000),
        eq_high_db=_clamp_i(eq_high, -12, 12),
        per_note_voicing=voicing,
        mfx=mfx,
    )


def parse_vpiano(data: bytes, default_name: str = "") -> PianoTone:
    return parse_piano(data, engine="V-Piano", default_name=default_name)


def parse_snap(data: bytes, default_name: str = "") -> PianoTone:
    return parse_piano(data, engine="SN-AP", default_name=default_name)


def pack_piano(tone: PianoTone) -> bytes:
    """Serialize a :class:`PianoTone` into a ``VPN `` or ``SNAP`` chunk payload."""
    voicing = sorted(tone.per_note_voicing, key=lambda v: v.key)[:88]
    head = struct.pack(
        _PIANO_FMT,
        _pad_ascii(tone.name, 16),
        PIANO_MODEL_IDS.get(tone.piano_model, 0),
        _clamp_i(tone.lid, 0, 6),
        _clamp_i(tone.string_resonance, 0, 127),
        _clamp_i(tone.damper_resonance, 0, 127),
        _clamp_i(tone.key_off_resonance, 0, 127),
        _clamp_i(tone.hammer_hardness, -63, 63),
        _clamp_i(tone.hammer_noise, 0, 127),
        _clamp_i(tone.damper_noise, 0, 127),
        _clamp_i(tone.pedal_noise, 0, 127),
        _clamp_i(tone.duplex_scale, 0, 127),
        _clamp_i(tone.stretch_tuning, 0, 127),
        _clamp_i(tone.unison_detune, 0, 127),
        _clamp_i(tone.string_decay, 0, 127),
        _clamp_i(tone.tone_character, -63, 63),
        _clamp_i(tone.vel_curve, -63, 63),
        _clamp_i(tone.soundboard, 0, 127),
        _clamp_i(tone.stereo_width, 0, 127),
        _clamp_i(tone.fine_tune, -100, 100),
        _clamp_i(tone.level, 0, 127),
        _clamp_i(tone.pan, -63, 63),
        _clamp_i(tone.eq_low_db, -12, 12),
        _clamp_i(tone.eq_mid_db, -12, 12),
        _clamp_i(tone.eq_mid_hz, 200, 4000),
        _clamp_i(tone.eq_high_db, -12, 12),
        len(voicing),
    )
    vbytes = b"".join(
        struct.pack(
            _PIANO_NOTE_FMT,
            _clamp_i(v.key, 21, 108),
            _clamp_i(round(v.tune_cents * 10), -500, 500),
            _clamp_i(round(v.level_db * 10), -120, 120),
            _clamp_i(v.character, -50, 50),
        )
        for v in voicing
    )
    tail = svz.pack_chunk("MFXa", zencore._encode_mfx(tone.mfx)) if (
        tone.mfx and not tone.mfx.bypass and tone.mfx.mfx_type != 0
    ) else b""
    return head + vbytes + tail


def _downsample_curve(points: list[tuple[int, float]], max_points: int = 12) -> list[list]:
    """Deduplicate and downsample a rising-key curve to at most *max_points* points (piano model limit)."""
    dedup = sorted({k: v for k, v in points}.items())
    if len(dedup) <= max_points:
        return [[int(k), round(float(v), 4)] for k, v in dedup]
    step = (len(dedup) - 1) / float(max_points - 1)
    chosen = [dedup[round(i * step)] for i in range(max_points)]
    return [[int(k), round(float(v), 4)] for k, v in chosen]


def _safe_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip() or "Model"


def _build_piano_voicing_model(tone: PianoTone, source_path: str) -> tuple[dict, bytes, str, str]:
    """Build a valid ``org.oscairn.piano.model`` JSON document for per-note voicing."""
    model_id = oscairn.stable_id("roland-piano-model", os.path.abspath(source_path), tone.name)
    doc: dict = {
        "format": PIANO_MODEL_TYPE,
        "version": 1,
        "info": {"id": model_id, "name": f"{tone.name} Voicing"},
        "source": "modeled",
    }
    level_pts = [(v.key, _clamp(v.level_db, -24.0, 24.0)) for v in tone.per_note_voicing if abs(v.level_db) > 1e-6]
    if level_pts:
        doc["level"] = _downsample_curve(level_pts)
    tune_pts = [(v.key, _clamp(v.tune_cents, -100.0, 100.0)) for v in tone.per_note_voicing if abs(v.tune_cents) > 1e-6]
    if tune_pts:
        doc["tuning"] = {"stretch": _downsample_curve(tune_pts)}
    char_pts = [
        (v.key, _clamp(5e9 * (10.0 ** (v.character / 50.0)), 1e6, 1e14))
        for v in tone.per_note_voicing if v.character != 0
    ]
    if char_pts:
        doc["hammer"] = {"stiffness": _downsample_curve(char_pts)}

    blob = (json.dumps(doc, indent=2) + "\n").encode("utf-8")
    sha = hashlib.sha256(blob).hexdigest()
    safe_name = _safe_filename(f"{tone.name} Voicing")
    rel_path = f"Items/{PIANO_MODEL_TYPE}/{safe_name}.opiano-model/model.json"
    return doc, blob, sha, rel_path


def convert_piano_tone(tone: PianoTone, source_path: str, plugins, part_report: dict,
                       with_effects: bool = True) -> dict:
    """Convert a V-Piano / SN-AP :class:`PianoTone` into an ``org.oscairn.piano`` node descriptor."""
    part_report["target"] = PIANO_PLUGIN_ID

    # Lid position (0=Closed .. 6=Full Open, 4=Half/Default) shapes Tone, High shelf, Board, and Width
    lid_norm = (tone.lid - 4) / 4.0  # -1.0 (closed) .. +0.5 (full open)
    tone_pct = _clamp(_lin(tone.tone_character, -63, 63, -100.0, 100.0) + lid_norm * 35.0, -100.0, 100.0)
    high_db = _clamp(tone.eq_high_db + lid_norm * 2.5 + _lin(tone.duplex_scale, 0, 127, -1.5, 1.5), -12.0, 12.0)
    board_db = _clamp(_level_127_to_db(tone.soundboard) + lid_norm * 2.0, -60.0, 12.0)
    width_pct = _clamp(_lin(tone.stereo_width, 0, 127, 0.0, 200.0) * (0.85 + 0.15 * (tone.lid / 6.0)), 0.0, 200.0)

    # Damper noise combines damper_noise + key_off_resonance
    damper_combined = round(0.7 * tone.damper_noise + 0.3 * tone.key_off_resonance)

    params = {
        1: round(_level_127_to_db(tone.level, -60.0, 12.0, nominal=100), 3),    # Level (dB)
        2: 256.0,                                                               # Polyphony Limit
        3: float(tone.fine_tune),                                               # Fine Tune (cents)
        4: round(_lin(tone.vel_curve, -63, 63, -100.0, 100.0), 3),              # Velocity Curve (%)
        5: round(_lin(tone.hammer_hardness, -63, 63, -100.0, 100.0), 3),        # Hammer Hardness (%)
        6: 100.0,                                                               # Strike Point (%)
        7: round(_level_127_to_db(tone.hammer_noise), 3),                       # Hammer Knock (dB)
        8: round(_lin(tone.unison_detune, 0, 127, 0.0, 400.0), 3),              # Unison Detune (%)
        9: round(_lin(tone.string_decay, 0, 127, 25.0, 400.0), 3),              # String Decay (%)
        10: round(_lin(tone.stretch_tuning, 0, 127, 0.0, 200.0), 3),            # Tuning Stretch (%)
        11: round(_level_127_to_db(tone.string_resonance), 3),                  # String Resonance (dB)
        12: round(board_db, 3),                                                 # Soundboard (dB)
        13: 100.0,                                                              # Board Decay (%)
        14: round(width_pct, 3),                                                # Stereo Width (%)
        15: round(_level_127_to_db(tone.damper_resonance), 3),                  # Pedal Resonance (dB)
        16: 0.0,                                                                # Half-Pedal Point (%)
        17: 100.0,                                                              # Soft Pedal Depth (%)
        18: round(_level_127_to_db(damper_combined), 3),                        # Damper Noise (dB)
        19: round(_level_127_to_db(tone.pedal_noise), 3),                       # Pedal Noise (dB)
        20: round(tone_pct, 3),                                                 # Tone (%)
        21: float(tone.eq_low_db),                                              # Low (dB)
        22: float(tone.eq_mid_db),                                              # Mid (dB)
        23: float(tone.eq_mid_hz),                                              # Mid Frequency (Hz)
        24: round(high_db, 3),                                                  # High (dB)
    }

    report.add(part_report, report.CONVERTED, tone.engine, "Lid")
    report.add(part_report, report.CONVERTED, tone.engine, "String/Damper Resonance")
    report.add(part_report, report.CONVERTED, tone.engine, "Hammer Hardness/Noise")
    report.add(part_report, report.CONVERTED, tone.engine, "Stretch Tuning")

    choice = None
    assets_refs = []
    item_choices = []
    archive_assets: dict[str, bytes] = {}
    if tone.per_note_voicing:
        model_doc, model_blob, model_sha, rel_path = _build_piano_voicing_model(tone, source_path)
        model_id = model_doc["info"]["id"]
        choice = {"picker": "model", "type": PIANO_MODEL_TYPE, "id": model_id, "sha256": model_sha}
        assets_refs.append(oscairn.model_asset(PIANO_MODEL_TYPE, model_id, model_sha))
        item_choices.append({"picker": "model", "type": PIANO_MODEL_TYPE, "id": model_id, "sha256": model_sha})
        archive_assets[rel_path] = model_blob
        report.add(part_report, report.CONVERTED, tone.engine, f"Per-Note Voicing ({len(tone.per_note_voicing)} keys)")

    state_bytes = encode_oscs_state(params, choice)

    fx_chain = []
    if with_effects and tone.mfx and not tone.mfx.bypass and tone.mfx.mfx_type != 0:
        from . import mfx as roland_mfx
        mapped = roland_mfx.convert_mfx(tone.mfx, plugins, part_report, role="insertion-a")
        if mapped is not None:
            fx_chain.append(mapped)

    return {
        "engine": tone.engine,
        "plugin_id": PIANO_PLUGIN_ID,
        "plugin_version": plugins.version(PIANO_PLUGIN_ID),
        "name": tone.name,
        "category": "Acoustic Piano",
        "level": _clamp_i(tone.level, 0, 127) / 127.0,
        "pan": max(-1.0, min(1.0, tone.pan / 63.0)),
        "state": state_bytes,
        "assets_refs": assets_refs,
        "item_choices": item_choices,
        "pooled": plugins.pooled(PIANO_PLUGIN_ID),
        "fx_chain": fx_chain,
        "archive_assets": archive_assets,
    }


# ---------------------------------------------------------------------------
# SuperNATURAL Electric Piano (SNEP)
# ---------------------------------------------------------------------------

def parse_snep(data: bytes, default_name: str = "") -> EpTone:
    """Parse an ``SNEP`` chunk payload into an :class:`EpTone`."""
    if len(data) < _EP_SIZE:
        raise svz.SvzFormatError(f"SNEP chunk too short ({len(data)} < {_EP_SIZE})")
    (raw_name, ep_type_id, hardness, bell, bark,
     pickup_sym, decay, damper, key_off_noise, vel_sens,
     bass_db, treble_db, drive,
     trem_on, trem_depth, trem_rate_x100, trem_stereo, trem_shape,
     cabinet, clav_pickup, clav_mute, clav_rocker_bits,
     bend_range, level, pan, vcount) = struct.unpack_from(_EP_FMT, data, 0)

    pos = _EP_SIZE
    voicing: list[EpNoteVoicing] = []
    for _ in range(min(vcount, 128)):
        if pos + _EP_NOTE_SIZE > len(data):
            raise svz.SvzFormatError("SNEP chunk truncated while reading per-note voicing")
        key, tune_10, lvl_10, bell_10, bark_10 = struct.unpack_from(_EP_NOTE_FMT, data, pos)
        pos += _EP_NOTE_SIZE
        if 0 <= key <= 127:
            voicing.append(EpNoteVoicing(
                key=key,
                tune_cents=_clamp(tune_10 / 10.0, -100.0, 100.0),
                level_db=_clamp(lvl_10 / 10.0, -24.0, 24.0),
                bell_db=_clamp(bell_10 / 10.0, -24.0, 24.0),
                bark_db=_clamp(bark_10 / 10.0, -24.0, 24.0),
            ))

    mfx = zencore.MfxBlock()
    if pos + 8 <= len(data) and data[pos:pos + 4] == b"MFXa":
        mfx_size = struct.unpack_from("<I", data, pos + 4)[0]
        if pos + 8 + mfx_size <= len(data):
            mfx = zencore._decode_mfx(data[pos + 8:pos + 8 + mfx_size])

    rocker = (
        bool(clav_rocker_bits & 1),
        bool(clav_rocker_bits & 2),
        bool(clav_rocker_bits & 4),
        bool(clav_rocker_bits & 8),
    )

    return EpTone(
        name=_ascii(raw_name) or default_name or "SuperNATURAL EP",
        ep_type=EP_TYPES.get(ep_type_id, "Tine"),
        hardness=_clamp_i(hardness, 0, 127),
        bell=_clamp_i(bell, 0, 127),
        bark=_clamp_i(bark, 0, 127),
        pickup_symmetry=_clamp_i(pickup_sym, 0, 127),
        decay=_clamp_i(decay, 0, 127),
        damper=_clamp_i(damper, 0, 127),
        key_off_noise=_clamp_i(key_off_noise, 0, 127),
        vel_sens=_clamp_i(vel_sens, 0, 127),
        bass_db=_clamp_i(bass_db, -15, 15),
        treble_db=_clamp_i(treble_db, -15, 15),
        drive=_clamp_i(drive, 0, 127),
        tremolo_on=bool(trem_on),
        tremolo_depth=_clamp_i(trem_depth, 0, 127),
        tremolo_rate_hz=_clamp(trem_rate_x100 / 100.0, 0.1, 12.0),
        tremolo_stereo=bool(trem_stereo),
        tremolo_shape=_clamp_i(trem_shape, 0, 5),
        cabinet=_clamp_i(cabinet, 0, 5),
        clavinet_pickup=_clamp_i(clav_pickup, 0, 3),
        clavinet_mute=_clamp_i(clav_mute, 0, 127),
        clavinet_rocker=rocker,
        bend_range=_clamp_i(bend_range, 0, 24),
        level=_clamp_i(level, 0, 127),
        pan=_clamp_i(pan, -63, 63),
        per_note_voicing=voicing,
        mfx=mfx,
    )


def pack_snep(tone: EpTone) -> bytes:
    """Serialize an :class:`EpTone` into an ``SNEP`` chunk payload."""
    voicing = sorted(tone.per_note_voicing, key=lambda v: v.key)[:128]
    rocker_bits = sum((1 << i) for i, on in enumerate(tone.clavinet_rocker[:4]) if on)
    head = struct.pack(
        _EP_FMT,
        _pad_ascii(tone.name, 16),
        EP_TYPE_IDS.get(tone.ep_type, 0),
        _clamp_i(tone.hardness, 0, 127),
        _clamp_i(tone.bell, 0, 127),
        _clamp_i(tone.bark, 0, 127),
        _clamp_i(tone.pickup_symmetry, 0, 127),
        _clamp_i(tone.decay, 0, 127),
        _clamp_i(tone.damper, 0, 127),
        _clamp_i(tone.key_off_noise, 0, 127),
        _clamp_i(tone.vel_sens, 0, 127),
        _clamp_i(tone.bass_db, -15, 15),
        _clamp_i(tone.treble_db, -15, 15),
        _clamp_i(tone.drive, 0, 127),
        1 if tone.tremolo_on else 0,
        _clamp_i(tone.tremolo_depth, 0, 127),
        _clamp_i(round(tone.tremolo_rate_hz * 100), 10, 1200),
        1 if tone.tremolo_stereo else 0,
        _clamp_i(tone.tremolo_shape, 0, 5),
        _clamp_i(tone.cabinet, 0, 5),
        _clamp_i(tone.clavinet_pickup, 0, 3),
        _clamp_i(tone.clavinet_mute, 0, 127),
        rocker_bits,
        _clamp_i(tone.bend_range, 0, 24),
        _clamp_i(tone.level, 0, 127),
        _clamp_i(tone.pan, -63, 63),
        len(voicing),
    )
    vbytes = b"".join(
        struct.pack(
            _EP_NOTE_FMT,
            _clamp_i(v.key, 0, 127),
            _clamp_i(round(v.tune_cents * 10), -1000, 1000),
            _clamp_i(round(v.level_db * 10), -240, 240),
            _clamp_i(round(v.bell_db * 10), -240, 240),
            _clamp_i(round(v.bark_db * 10), -240, 240),
        )
        for v in voicing
    )
    tail = svz.pack_chunk("MFXa", zencore._encode_mfx(tone.mfx)) if (
        tone.mfx and not tone.mfx.bypass and tone.mfx.mfx_type != 0
    ) else b""
    return head + vbytes + tail


def _build_ep_voicing_model(tone: EpTone, source_path: str) -> tuple[dict, bytes, str, str]:
    """Build a valid ``org.oscairn.ep.model`` JSON document for per-note voicing."""
    type_idx = EP_TYPE_IDS.get(tone.ep_type, 0)
    model_id = oscairn.stable_id("roland-ep-model", os.path.abspath(source_path), tone.name)
    doc: dict = {
        "format": EP_MODEL_TYPE,
        "version": 1,
        "info": {"id": model_id, "name": f"{tone.name} Voicing", "fits": {"type": type_idx}},
        "source": "modeled",
    }
    if tone.cabinet in EP_CABINETS and tone.cabinet != 0:
        doc["cabinet"] = EP_CABINETS[tone.cabinet]
    if tone.tremolo_shape in EP_TREMOLO_SHAPES and tone.tremolo_shape != 0:
        doc["tremolo"] = {"shape": EP_TREMOLO_SHAPES[tone.tremolo_shape], "stereo": bool(tone.tremolo_stereo)}
    if tone.ep_type == "Clavinet":
        doc["clavinet"] = {
            "pickup": CLAVINET_PICKUPS.get(tone.clavinet_pickup, "CB"),
            "rocker": {
                "brilliant": tone.clavinet_rocker[0],
                "treble": tone.clavinet_rocker[1],
                "medium": tone.clavinet_rocker[2],
                "soft": tone.clavinet_rocker[3],
            },
            "mute": round(tone.clavinet_mute / 127.0, 4),
        }
    seen_keys = set()
    voicing_entries = []
    for v in sorted(tone.per_note_voicing, key=lambda x: x.key):
        if v.key in seen_keys:
            continue
        seen_keys.add(v.key)
        entry: dict = {"key": int(v.key)}
        if abs(v.tune_cents) > 1e-6:
            entry["tune"] = round(_clamp(v.tune_cents, -100.0, 100.0), 3)
        if abs(v.level_db) > 1e-6:
            entry["level"] = round(_clamp(v.level_db, -24.0, 24.0), 3)
        if abs(v.bell_db) > 1e-6:
            entry["bell"] = round(_clamp(v.bell_db, -24.0, 24.0), 3)
        if abs(v.bark_db) > 1e-6:
            entry["bark"] = round(_clamp(v.bark_db, -24.0, 24.0), 3)
        voicing_entries.append(entry)
    if voicing_entries:
        doc["voicing"] = voicing_entries

    blob = (json.dumps(doc, indent=2) + "\n").encode("utf-8")
    sha = hashlib.sha256(blob).hexdigest()
    safe_name = _safe_filename(f"{tone.name} Voicing")
    rel_path = f"Items/{EP_MODEL_TYPE}/{safe_name}.oep-model/model.json"
    return doc, blob, sha, rel_path


def convert_ep_tone(tone: EpTone, source_path: str, plugins, part_report: dict,
                    with_effects: bool = True) -> dict:
    """Convert a SuperNATURAL EP :class:`EpTone` into an ``org.oscairn.ep`` node descriptor."""
    part_report["target"] = EP_PLUGIN_ID
    type_idx = EP_TYPE_IDS.get(tone.ep_type, 0)

    params = {
        1: float(type_idx),                                                 # Type (0=Tine, 1=Reed, 2=Clavinet)
        2: round(_level_127_to_db(tone.level, -48.0, 12.0, nominal=100), 3),  # Level (dB)
        3: round(tone.vel_sens / 127.0, 4),                                 # Velocity
        4: 256.0,                                                           # Polyphony
        5: round(tone.hardness / 127.0, 4),                                 # Hardness
        6: round(tone.bell / 127.0, 4),                                     # Bell
        7: round(tone.decay / 127.0, 4),                                    # Decay
        8: round(tone.bark / 127.0, 4),                                     # Pickup Distance (Bark)
        9: round(tone.pickup_symmetry / 127.0, 4),                          # Pickup Symmetry
        10: round(tone.damper / 127.0, 4),                                  # Damper
        11: round(tone.key_off_noise / 127.0, 4),                           # Key-Off Noise
        12: float(tone.bass_db),                                            # Bass (dB)
        13: float(tone.treble_db),                                          # Treble (dB)
        14: round(tone.drive / 127.0, 4),                                   # Drive
        15: round(tone.tremolo_depth / 127.0, 4) if tone.tremolo_on else 0.0,  # Tremolo Depth
        16: round(_clamp(tone.tremolo_rate_hz, 0.1, 12.0), 3),              # Tremolo Rate (Hz)
        17: 1.0 if tone.tremolo_stereo else 0.0,                            # Tremolo Mode (Mono/Stereo)
        18: float(tone.bend_range),                                         # Pitch Bend Range (st)
        19: float(tone.clavinet_pickup),                                    # Clavinet Pickup
        20: round(tone.clavinet_mute / 127.0, 4),                           # Mute Bar
        21: 1.0 if tone.clavinet_rocker[0] else 0.0,                        # Rocker Brilliant
        22: 1.0 if tone.clavinet_rocker[1] else 0.0,                        # Rocker Treble
        23: 1.0 if tone.clavinet_rocker[2] else 0.0,                        # Rocker Medium
        24: 1.0 if tone.clavinet_rocker[3] else 0.0,                        # Rocker Soft
        25: float(tone.cabinet),                                            # Cabinet
        26: float(tone.tremolo_shape),                                      # Tremolo Shape
    }

    report.add(part_report, report.CONVERTED, "SN-EP", f"Type ({tone.ep_type})")
    report.add(part_report, report.CONVERTED, "SN-EP", "Bell/Bark/Pickup")
    report.add(part_report, report.CONVERTED, "SN-EP", "Tremolo/Drive/Cabinet")

    choice = None
    assets_refs = []
    item_choices = []
    archive_assets: dict[str, bytes] = {}
    if tone.per_note_voicing:
        model_doc, model_blob, model_sha, rel_path = _build_ep_voicing_model(tone, source_path)
        model_id = model_doc["info"]["id"]
        choice = {"picker": "model", "type": EP_MODEL_TYPE, "id": model_id, "sha256": model_sha}
        assets_refs.append(oscairn.model_asset(EP_MODEL_TYPE, model_id, model_sha))
        item_choices.append({"picker": "model", "type": EP_MODEL_TYPE, "id": model_id, "sha256": model_sha})
        archive_assets[rel_path] = model_blob
        report.add(part_report, report.CONVERTED, "SN-EP", f"Per-Note Voicing ({len(tone.per_note_voicing)} keys)")

    state_bytes = encode_oscs_state(params, choice)

    fx_chain = []
    if with_effects and tone.mfx and not tone.mfx.bypass and tone.mfx.mfx_type != 0:
        from . import mfx as roland_mfx
        mapped = roland_mfx.convert_mfx(tone.mfx, plugins, part_report, role="insertion-a")
        if mapped is not None:
            fx_chain.append(mapped)

    return {
        "engine": "SN-EP",
        "plugin_id": EP_PLUGIN_ID,
        "plugin_version": plugins.version(EP_PLUGIN_ID),
        "name": tone.name,
        "category": "Electric Piano",
        "level": _clamp_i(tone.level, 0, 127) / 127.0,
        "pan": max(-1.0, min(1.0, tone.pan / 63.0)),
        "state": state_bytes,
        "assets_refs": assets_refs,
        "item_choices": item_choices,
        "pooled": plugins.pooled(EP_PLUGIN_ID),
        "fx_chain": fx_chain,
        "archive_assets": archive_assets,
    }
