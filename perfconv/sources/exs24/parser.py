"""Apple Logic / GarageBand EXS24 (``.exs``) binary instrument parser.

Pure-Python stdlib implementation supporting both little-endian (``TBOS``/``JBOS``/``MBOS``)
and big-endian (``SOBT``/``SOBJ``/``SOBM``) chunk headers:
- ``0x00`` Instrument / Header
- ``0x01`` Zone (key/velocity ranges, root note, coarse/fine tune, volume, pan, sample start/end, loop start/end, one-shot, reverse)
- ``0x02`` Group (volume, pan, polyphony, exclusive class, velocity range, release trigger, filter offsets)
- ``0x03`` Sample (length, sample rate, bit depth, channels, directory path, filename)
- ``0x04`` Options / Parameters (filter on/type/cutoff/resonance, Env1 filter ADSR, Env2 amp ADSR, pitch bend, glide, master volume/tune)

Sample path resolution refuses directory traversal (``..``), absolute escapes, drive prefixes,
NUL bytes, and symlink escapes via :func:`perfconv.sources.grandorgue.odf.resolve_safe_path`.
"""
from dataclasses import dataclass, field
import os
import struct

from ..grandorgue import odf

MAX_EXS_BYTES = 16 << 20  # 16 MiB
MAX_CHUNKS = 32_768
HEADER_SIZE = 84

_LE_MAGICS = frozenset((b"TBOS", b"JBOS", b"MBOS"))
_BE_MAGICS = frozenset((b"SOBT", b"SOBJ", b"SOBM"))

CHUNK_HEADER = 0x00
CHUNK_ZONE = 0x01
CHUNK_GROUP = 0x02
CHUNK_SAMPLE = 0x03
CHUNK_PARAMS = 0x04


class ExsFormatError(ValueError):
    """Raised when an EXS24 ``.exs`` binary file is truncated, oversized, or has invalid magic."""


@dataclass
class ExsSample:
    index: int
    name: str
    length: int = 0
    sample_rate: int = 44100
    bit_depth: int = 16
    channels: int = 1
    file_path: str = ""
    file_name: str = ""

    @property
    def effective_filename(self) -> str:
        return self.file_name or self.name


@dataclass
class ExsGroup:
    index: int
    name: str
    volume_db: int = 0
    pan: int = 0
    polyphony: int = 0
    exclusive_class: int = 0
    vel_low: int = 0
    vel_high: int = 127
    release_trigger: bool = False
    output: int = 0
    cutoff_offset: int = 0
    resonance_offset: int = 0


@dataclass
class ExsZone:
    index: int
    name: str
    root_key: int = 60
    fine_tune: int = 0        # cents (-64..+63)
    coarse_tune: int = 0      # semitones (-48..+48)
    pan: int = 0              # -64..+63
    volume_db: int = 0        # dB (-96..+12)
    key_low: int = 0
    key_high: int = 127
    vel_low: int = 1
    vel_high: int = 127
    vel_range_on: bool = False
    pitch_track: bool = True
    one_shot: bool = False
    reverse: bool = False
    sample_start: int = 0
    sample_end: int = 0
    loop_start: int = 0
    loop_end: int = 0
    loop_on: bool = False
    loop_crossfade_ms: int = 0
    group_index: int = -1
    sample_index: int = -1


@dataclass
class ExsParams:
    volume_db: int = 0
    coarse_tune: int = 0
    fine_tune: int = 0
    bend_up: int = 2
    bend_down: int = 2
    glide: int = 0
    filter_on: bool = False
    filter_type: int = 0       # 0=LP24, 1=LP18, 2=LP12, 3=LP6, 4=HP12, 5=BP12
    filter_cutoff: int = 1000  # 0..1000
    filter_resonance: int = 0  # 0..1000
    env1_attack: int = 0       # 0..127 (Filter EG)
    env1_decay: int = 64
    env1_sustain: int = 127
    env1_release: int = 32
    env2_attack: int = 0       # 0..127 (Amp EG)
    env2_decay: int = 64
    env2_sustain: int = 127
    env2_release: int = 32
    raw: dict[int, int] = field(default_factory=dict)


@dataclass
class ExsInstrument:
    name: str
    endian: str  # "<" or ">"
    zones: list[ExsZone] = field(default_factory=list)
    groups: list[ExsGroup] = field(default_factory=list)
    samples: list[ExsSample] = field(default_factory=list)
    params: ExsParams = field(default_factory=ExsParams)
    warnings: list[str] = field(default_factory=list)


def _decode_cstr(raw: bytes) -> str:
    zero = raw.find(b"\x00")
    if zero >= 0:
        raw = raw[:zero]
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return raw.decode("mac_roman", errors="replace").strip()


def _detect_endian(data: bytes) -> str:
    if len(data) < HEADER_SIZE:
        raise ExsFormatError("EXS24 file smaller than 84-byte chunk header")
    magic = data[16:20]
    if magic in _LE_MAGICS:
        return "<"
    if magic in _BE_MAGICS:
        return ">"
    raise ExsFormatError(f"not an EXS24 file (unexpected magic {magic!r} at offset 16)")


def _parse_zone(body: bytes, endian: str, index: int, name: str) -> ExsZone:
    def _u8(off: int, default: int = 0) -> int:
        return body[off] if off < len(body) else default

    def _i8(off: int, default: int = 0) -> int:
        return struct.unpack_from("b", body, off)[0] if off < len(body) else default

    def _u32(off: int, default: int = 0) -> int:
        return struct.unpack_from(f"{endian}I", body, off)[0] if off + 4 <= len(body) else default

    def _i32(off: int, default: int = -1) -> int:
        return struct.unpack_from(f"{endian}i", body, off)[0] if off + 4 <= len(body) else default

    opts = _u8(0, 0x01)
    pitch_track = bool(opts & 0x01)
    one_shot = bool(opts & 0x02)
    reverse = bool(opts & 0x04)
    vel_range_on = bool(opts & 0x08)

    root_key = max(0, min(127, _u8(1, 60)))
    fine_tune = max(-64, min(63, _i8(2, 0)))
    pan = max(-64, min(63, _i8(3, 0)))
    volume_db = max(-96, min(24, _i8(4, 0)))
    key_low = max(0, min(127, _u8(6, 0)))
    key_high = max(0, min(127, _u8(7, 127)))
    if key_low > key_high:
        key_low, key_high = key_high, key_low

    raw_vlo = _u8(9, 0)
    raw_vhi = _u8(10, 127)
    if vel_range_on:
        vel_low = max(1, min(127, raw_vlo if raw_vlo > 0 else 1))
        vel_high = max(1, min(127, raw_vhi if raw_vhi > 0 else 127))
        if vel_low > vel_high:
            vel_low, vel_high = vel_high, vel_low
    else:
        vel_low, vel_high = 1, 127

    sample_start = _u32(12, 0)
    sample_end = _u32(16, 0)
    loop_start = _u32(20, 0)
    loop_end = _u32(24, 0)
    loop_xfade = _u32(28, 0)
    loop_opts = _u8(33, 0)
    loop_on = bool(loop_opts & 0x01)

    coarse_tune = max(-48, min(48, _i8(80, 0)))
    group_index = _i32(88, -1)
    sample_index = _i32(92, -1)

    return ExsZone(
        index=index,
        name=name,
        root_key=root_key,
        fine_tune=fine_tune,
        coarse_tune=coarse_tune,
        pan=pan,
        volume_db=volume_db,
        key_low=key_low,
        key_high=key_high,
        vel_low=vel_low,
        vel_high=vel_high,
        vel_range_on=vel_range_on,
        pitch_track=pitch_track,
        one_shot=one_shot,
        reverse=reverse,
        sample_start=sample_start,
        sample_end=sample_end,
        loop_start=loop_start,
        loop_end=loop_end,
        loop_on=loop_on,
        loop_crossfade_ms=loop_xfade,
        group_index=group_index,
        sample_index=sample_index,
    )


def _parse_group(body: bytes, endian: str, index: int, name: str) -> ExsGroup:
    def _u8(off: int, default: int = 0) -> int:
        return body[off] if off < len(body) else default

    def _i8(off: int, default: int = 0) -> int:
        return struct.unpack_from("b", body, off)[0] if off < len(body) else default

    volume_db = max(-96, min(24, _i8(0, 0)))
    pan = max(-64, min(63, _i8(1, 0)))
    polyphony = _u8(2, 0)
    exclusive_class = _u8(4, 0)
    vlo = max(0, min(127, _u8(5, 0)))
    vhi = max(0, min(127, _u8(6, 127)))
    if vhi == 0:
        vhi = 127
    if vlo > vhi:
        vlo, vhi = vhi, vlo
    release_trigger = bool(_u8(16, 0) & 0x01)
    output = _u8(24, 0)
    cutoff_off = max(-64, min(63, _i8(80, 0)))
    res_off = max(-64, min(63, _i8(81, 0)))

    return ExsGroup(
        index=index,
        name=name,
        volume_db=volume_db,
        pan=pan,
        polyphony=polyphony,
        exclusive_class=exclusive_class,
        vel_low=vlo,
        vel_high=vhi,
        release_trigger=release_trigger,
        output=output,
        cutoff_offset=cutoff_off,
        resonance_offset=res_off,
    )


def _parse_sample(body: bytes, endian: str, index: int, name: str) -> ExsSample:
    def _u32(off: int, default: int = 0) -> int:
        return struct.unpack_from(f"{endian}I", body, off)[0] if off + 4 <= len(body) else default

    length = _u32(4, 0)
    sample_rate = _u32(8, 44100) or 44100
    bit_depth = body[12] if len(body) > 12 and body[12] in (8, 16, 24, 32) else 16
    channels = _u32(28, 1)
    if channels not in (1, 2):
        channels = 1
    file_path = _decode_cstr(body[80:336]) if len(body) >= 336 else ""
    file_name = _decode_cstr(body[336:592]) if len(body) >= 592 else ""
    return ExsSample(
        index=index,
        name=name,
        length=length,
        sample_rate=sample_rate,
        bit_depth=bit_depth,
        channels=channels,
        file_path=file_path,
        file_name=file_name,
    )


def _parse_params(body: bytes, endian: str) -> ExsParams:
    params = ExsParams()
    if len(body) < 4:
        return params
    count = struct.unpack_from(f"{endian}I", body, 0)[0]
    max_entries = min(count, (len(body) - 4) // 4, 256)
    pos = 4
    for _ in range(max_entries):
        pid, val = struct.unpack_from(f"{endian}Hh", body, pos)
        pos += 4
        params.raw[pid] = val
        if pid == 3:
            params.coarse_tune = max(-48, min(48, val))
        elif pid == 4:
            params.fine_tune = max(-64, min(63, val))
        elif pid == 5:
            params.glide = max(0, min(127, val))
        elif pid == 7:
            params.volume_db = max(-96, min(24, val))
        elif pid == 14:
            params.bend_up = max(0, min(24, val))
        elif pid == 15:
            params.bend_down = max(0, min(48, abs(val)))
        elif pid == 44:
            params.filter_on = bool(val)
        elif pid == 45:
            params.filter_type = max(0, min(5, val))
        elif pid == 46:
            params.filter_cutoff = max(0, min(1000, val))
        elif pid == 47:
            params.filter_resonance = max(0, min(1000, val))
        elif pid == 72:
            params.env1_attack = max(0, min(127, val))
        elif pid == 73:
            params.env1_decay = max(0, min(127, val))
        elif pid == 74:
            params.env1_sustain = max(0, min(127, val))
        elif pid == 75:
            params.env1_release = max(0, min(127, val))
        elif pid == 76:
            params.env2_attack = max(0, min(127, val))
        elif pid == 77:
            params.env2_decay = max(0, min(127, val))
        elif pid == 78:
            params.env2_sustain = max(0, min(127, val))
        elif pid == 79:
            params.env2_release = max(0, min(127, val))
    return params


def parse_exs(data: bytes, source_name: str = "") -> ExsInstrument:
    """Parse an Apple Logic / GarageBand EXS24 ``.exs`` binary buffer."""
    if len(data) > MAX_EXS_BYTES:
        raise ExsFormatError(f"EXS24 file exceeds {MAX_EXS_BYTES >> 20} MiB limit")
    endian = _detect_endian(data)
    valid_magics = _LE_MAGICS if endian == "<" else _BE_MAGICS

    fallback_name = os.path.splitext(os.path.basename(source_name))[0] if source_name else "EXS24 Instrument"
    inst_name = fallback_name
    zones: list[ExsZone] = []
    groups: list[ExsGroup] = []
    samples: list[ExsSample] = []
    params = ExsParams()
    warnings: list[str] = []

    offset = 0
    chunk_count = 0
    while offset + HEADER_SIZE <= len(data):
        chunk_count += 1
        if chunk_count > MAX_CHUNKS:
            raise ExsFormatError(f"EXS24 file exceeds {MAX_CHUNKS} chunks")
        magic = data[offset + 16:offset + 20]
        if magic not in valid_magics:
            if offset == 0:
                raise ExsFormatError(f"invalid EXS24 header magic {magic!r}")
            warnings.append(f"stopped parsing at offset {offset}: unexpected chunk magic {magic!r}")
            break
        chunk_id, chunk_size, chunk_idx, _flags = struct.unpack_from(f"{endian}IIII", data, offset)
        chunk_type = (chunk_id >> 24) & 0x0F
        chunk_name = _decode_cstr(data[offset + 20:offset + HEADER_SIZE])

        # Some older EXS24 header chunks set chunk_size to the entire remaining file size.
        if offset == 0 and chunk_type == CHUNK_HEADER and (offset + HEADER_SIZE + chunk_size >= len(data)):
            # Check if a sub-chunk begins after the 40-byte header body (offset 124)
            if len(data) >= 124 + HEADER_SIZE and data[124 + 16:124 + 20] in valid_magics:
                body_end = 124
            else:
                body_end = min(len(data), offset + HEADER_SIZE + chunk_size)
        else:
            body_end = min(len(data), offset + HEADER_SIZE + chunk_size)

        body = data[offset + HEADER_SIZE:body_end]

        if chunk_type == CHUNK_HEADER:
            if chunk_name:
                inst_name = chunk_name
        elif chunk_type == CHUNK_ZONE:
            zones.append(_parse_zone(body, endian, len(zones), chunk_name or f"Zone {len(zones) + 1}"))
        elif chunk_type == CHUNK_GROUP:
            groups.append(_parse_group(body, endian, len(groups), chunk_name or f"Group {len(groups) + 1}"))
        elif chunk_type == CHUNK_SAMPLE:
            samples.append(_parse_sample(body, endian, len(samples), chunk_name or f"Sample {len(samples) + 1}"))
        elif chunk_type == CHUNK_PARAMS:
            params = _parse_params(body, endian)

        next_offset = body_end
        if next_offset <= offset:
            break
        offset = next_offset

    if not zones:
        raise ExsFormatError("EXS24 file contains no zones")

    return ExsInstrument(
        name=inst_name or fallback_name,
        endian=endian,
        zones=zones,
        groups=groups,
        samples=samples,
        params=params,
        warnings=warnings,
    )


def resolve_sample_path(
    root: str | None,
    sample: ExsSample,
    *,
    instrument_name: str = "",
    samples_dir: str | None = None,
) -> str | None:
    """Safely resolve an EXS24 sample file strictly within ``root`` (and optional ``samples_dir``).

    Refuses ``..`` traversal, absolute path escapes, Windows drive prefixes, NUL bytes,
    and symlink escapes. Returns the resolved canonical path or ``None`` if not found.
    """
    fname = sample.effective_filename.strip()
    if not fname:
        return None
    if "\x00" in fname or "\x00" in sample.file_path:
        raise ValueError("sample path contains NUL byte")

    raw_dir = sample.file_path.strip().replace("\\", "/")
    # Explicit traversal in relative path is refused loudly
    if ".." in raw_dir.split("/") or ".." in fname.replace("\\", "/").split("/"):
        raise ValueError(f"sample path {sample.file_path!r}/{fname!r} contains '..' traversal")

    candidates: list[str] = []
    # 1. If file_path is relative, try file_path/fname first
    if raw_dir and not raw_dir.startswith("/") and not (len(raw_dir) >= 2 and raw_dir[1] == ":"):
        candidates.append(f"{raw_dir.rstrip('/')}/{fname}")
    # 2. Direct sibling, Samples/, <instrument_name>/
    candidates.append(fname)
    candidates.append(f"Samples/{fname}")
    if instrument_name:
        safe_inst = instrument_name.strip().replace("/", "_").replace("\\", "_")
        if safe_inst and safe_inst not in (".", ".."):
            candidates.append(f"{safe_inst}/{fname}")
    # 3. Last 1..2 safe segments of an absolute DAW path (strictly resolved inside root)
    if raw_dir:
        segs = [s for s in raw_dir.split("/") if s and s not in (".", "..") and ":" not in s]
        if len(segs) >= 2:
            candidates.append(f"{segs[-2]}/{segs[-1]}/{fname}")
        if segs:
            candidates.append(f"{segs[-1]}/{fname}")

    search_roots = [r for r in (root, samples_dir) if r and os.path.isdir(r)]
    for base in search_roots:
        for rel in candidates:
            try:
                return odf.resolve_safe_path(base, rel)
            except FileNotFoundError:
                continue
    return None
