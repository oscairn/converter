"""Korg Multisample (``.kmp``) and Sample (``.ksf``) binary parser.

Pure-Python stdlib implementation of the publicly documented Korg KMP/KSF chunk format
used across Korg Trinity, Triton, M3, OASYS, Kronos, Nautilus, and Pa-series keyboards.

``.kmp`` chunks (big-endian FourCC + uint32 size):
- ``MLT1`` / ``MSP1``: multisample header (16-char name, sample count, attributes)
- ``KMP1`` / ``RLP1``: per-sample key mapping & relative parameters (original key, top key,
  tune, level, filter cutoff offset, attack/decay offsets, transpose, 12-char ``.ksf`` filename)
- ``MNM1`` / ``MNO1``: optional extended 24-char multisample name

``.ksf`` chunks (big-endian FourCC + uint32 size):
- ``SMP1``: sample header (16-char name, default bank, 24-bit start, 32-bit 2nd start,
  loop start, loop end)
- ``SMD1``: sample data (sample rate, compression/attributes, loop tune, channels,
  8-bit/16-bit big-endian PCM, sample frame count, raw PCM payload)
- ``SMN1`` / ``SNO1``: optional extended 24-char sample name

Sample path resolution refuses directory traversal (``..``), absolute paths, drive prefixes,
NUL bytes, and symlink escapes via :func:`perfconv.sources.grandorgue.odf.resolve_safe_path`.
"""
import array
from dataclasses import dataclass, field
import io
import os
import struct
import wave

from ..grandorgue import odf

MAX_KMP_BYTES = 16 << 20   # 16 MiB
MAX_KSF_BYTES = 128 << 20  # 128 MiB
MAX_CHUNKS = 4096

SKIPPED_SAMPLE_NAMES = frozenset(("SKIPPEDSAMPL", "SKIPPED SAMPLE", ""))


class KorgFormatError(ValueError):
    """Raised when a Korg ``.kmp`` or ``.ksf`` binary file is truncated, oversized, or invalid."""


@dataclass
class KmpSampleEntry:
    index: int
    key_low: int
    top_key: int
    orig_key: int
    no_transpose: bool = False
    use_2nd_start: bool = False
    transpose: int = 0
    tune: int = 0            # cents (-99..+99)
    level: int = 0           # relative level offset (-99..+99)
    filter_cutoff: int = 0   # filter cutoff offset (-50..+50 / -99..+99)
    attack_offset: int = 0   # EG attack offset (-50..+50 / -99..+99)
    decay_offset: int = 0    # EG decay offset (-50..+50 / -99..+99)
    ksf_filename: str = ""
    skipped: bool = False


@dataclass
class KmpMultisample:
    name: str
    short_name: str = ""
    extended_name: str = ""
    num_samples: int = 0
    attributes: int = 0
    no_use_2nd_start: bool = False
    fixed_pitch: bool = False
    samples: list[KmpSampleEntry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class KsfSample:
    name: str
    default_bank: int = 0
    start: int = 0
    second_start: int = 0
    loop_start: int = 0
    loop_end: int = 0
    sample_rate: int = 44100
    attributes: int = 0
    compressed: bool = False
    loop_off: bool = False
    loop_tune: int = 0
    channels: int = 1
    bit_depth: int = 16
    num_samples: int = 0
    pcm16_le: bytes = b""
    warnings: list[str] = field(default_factory=list)


def _decode_ascii(raw: bytes) -> str:
    zero = raw.find(b"\x00")
    if zero >= 0:
        raw = raw[:zero]
    return raw.decode("ascii", errors="replace").strip()


def _iter_chunks(data: bytes, label: str):
    """Yield ``(fourcc, body)`` tuples from a big-endian Korg chunk stream."""
    offset = 0
    count = 0
    total = len(data)
    while offset + 8 <= total:
        count += 1
        if count > MAX_CHUNKS:
            raise KorgFormatError(f"{label} exceeds {MAX_CHUNKS} chunks")
        fourcc = data[offset:offset + 4]
        size = struct.unpack_from(">I", data, offset + 4)[0]
        body_start = offset + 8
        body_end = body_start + size
        if body_end > total:
            raise KorgFormatError(
                f"{label} chunk {fourcc!r} at offset {offset} declares {size} bytes "
                f"but only {total - body_start} remain"
            )
        yield fourcc, data[body_start:body_end]
        offset = body_end


def _parse_extended_name(body: bytes) -> str:
    """Decode a 24-char extended name from ``MNM1``/``MNO1``/``SMN1``/``SNO1``."""
    if len(body) >= 28:
        # Some models store a 4-byte index prefix before the 24-byte ASCII name
        prefix = body[:4]
        if any(b < 0x20 or b > 0x7E for b in prefix):
            return _decode_ascii(body[4:28])
    if len(body) >= 24:
        return _decode_ascii(body[:24])
    if len(body) > 4:
        return _decode_ascii(body)
    return ""


def _parse_rlp_entries(
    body: bytes,
    num_samples: int,
    *,
    fixed_pitch_ms: bool,
) -> list[KmpSampleEntry]:
    """Parse per-sample mapping entries from ``KMP1`` or ``RLP1``."""
    if not body:
        return []
    # Standard Korg RLP1/KMP1 record is 18 bytes; extended variant with explicit transpose & attack is 20 bytes.
    if num_samples > 0 and len(body) == num_samples * 20:
        stride = 20
        count = num_samples
    else:
        stride = 18
        count = min(num_samples, len(body) // 18) if num_samples > 0 else len(body) // 18

    entries: list[KmpSampleEntry] = []
    prev_top = -1
    for i in range(count):
        rec = body[i * stride:(i + 1) * stride]
        orig_raw = rec[0]
        top_key = max(0, min(127, rec[1]))
        orig_key = orig_raw & 0x7F
        flag_bit = bool(orig_raw & 0x80)

        if stride == 20:
            transpose = max(-48, min(48, struct.unpack_from("b", rec, 2)[0]))
            tune = max(-99, min(99, struct.unpack_from("b", rec, 3)[0]))
            level = max(-99, min(99, struct.unpack_from("b", rec, 4)[0]))
            filter_cutoff = max(-99, min(99, struct.unpack_from("b", rec, 5)[0]))
            attack_offset = max(-99, min(99, struct.unpack_from("b", rec, 6)[0]))
            decay_offset = max(-99, min(99, struct.unpack_from("b", rec, 7)[0]))
            fname = _decode_ascii(rec[8:20])
        else:
            transpose = 0
            tune = max(-99, min(99, struct.unpack_from("b", rec, 2)[0]))
            level = max(-99, min(99, struct.unpack_from("b", rec, 3)[0]))
            filter_cutoff = max(-99, min(99, struct.unpack_from("b", rec, 4)[0]))
            attack_offset = 0
            decay_offset = max(-99, min(99, struct.unpack_from("b", rec, 5)[0]))
            fname = _decode_ascii(rec[6:18])

        key_low = 0 if prev_top < 0 else min(127, prev_top + 1)
        if key_low > top_key:
            key_low = top_key
        prev_top = top_key

        skipped = fname.upper() in SKIPPED_SAMPLE_NAMES
        entries.append(KmpSampleEntry(
            index=i,
            key_low=key_low,
            top_key=top_key,
            orig_key=orig_key,
            no_transpose=fixed_pitch_ms or flag_bit,
            use_2nd_start=flag_bit,
            transpose=transpose,
            tune=tune,
            level=level,
            filter_cutoff=filter_cutoff,
            attack_offset=attack_offset,
            decay_offset=decay_offset,
            ksf_filename=fname,
            skipped=skipped,
        ))
    return entries


def parse_kmp(data: bytes, source_name: str = "") -> KmpMultisample:
    """Parse a Korg Multisample (``.kmp``) binary buffer."""
    if len(data) > MAX_KMP_BYTES:
        raise KorgFormatError(f"KMP file exceeds {MAX_KMP_BYTES >> 20} MiB limit")
    if len(data) < 8:
        raise KorgFormatError("KMP file is smaller than 8-byte chunk header")

    fallback_name = os.path.splitext(os.path.basename(source_name))[0] if source_name else "Korg Multisample"
    short_name = ""
    extended_name = ""
    num_samples = 0
    attributes = 0
    saw_header = False
    rlp_body: bytes | None = None
    warnings: list[str] = []

    for fourcc, body in _iter_chunks(data, "KMP"):
        if fourcc in (b"MLT1", b"MSP1"):
            saw_header = True
            if len(body) < 18:
                raise KorgFormatError(f"KMP {fourcc.decode('ascii')} header is truncated ({len(body)} bytes)")
            short_name = _decode_ascii(body[0:16])
            num_samples = body[16]
            attributes = body[17]
        elif fourcc in (b"KMP1", b"RLP1"):
            rlp_body = body
        elif fourcc in (b"MNM1", b"MNO1"):
            ext = _parse_extended_name(body)
            if ext:
                extended_name = ext

    if not saw_header and rlp_body is None:
        raise KorgFormatError("not a Korg KMP file (missing MLT1/MSP1 and KMP1/RLP1 chunks)")

    no_use_2nd_start = bool(attributes & 0x01)
    fixed_pitch = bool(attributes & 0x80)
    entries = _parse_rlp_entries(rlp_body or b"", num_samples, fixed_pitch_ms=fixed_pitch)

    if num_samples and len(entries) < num_samples:
        warnings.append(f"KMP header declares {num_samples} sample(s) but table contains {len(entries)}")
    if not entries:
        raise KorgFormatError("KMP file contains no sample entries")

    name = extended_name or short_name or fallback_name
    return KmpMultisample(
        name=name,
        short_name=short_name,
        extended_name=extended_name,
        num_samples=num_samples or len(entries),
        attributes=attributes,
        no_use_2nd_start=no_use_2nd_start,
        fixed_pitch=fixed_pitch,
        samples=entries,
        warnings=warnings,
    )


def _decode_ksf_pcm(raw: bytes, bit_depth: int, channels: int, num_samples: int) -> bytes:
    """Decode big-endian 8-bit or 16-bit KSF PCM into 16-bit signed little-endian PCM."""
    total_vals = num_samples * channels
    if bit_depth == 16:
        need = total_vals * 2
        if len(raw) < need:
            raise KorgFormatError(f"KSF 16-bit PCM truncated: expected {need} bytes, got {len(raw)}")
        arr = array.array("h")
        arr.frombytes(raw[:need])
        # Always swap byte order: KSF input is big-endian, WAV output is little-endian.
        arr.byteswap()
        return arr.tobytes()
    if bit_depth == 8:
        need = total_vals
        if len(raw) < need:
            raise KorgFormatError(f"KSF 8-bit PCM truncated: expected {need} bytes, got {len(raw)}")
        vals = struct.unpack_from(f"{total_vals}b", raw, 0)
        return struct.pack(f"<{total_vals}h", *(v << 8 for v in vals))
    raise KorgFormatError(f"unsupported KSF bit depth {bit_depth} (expected 8 or 16)")


def parse_ksf(data: bytes, source_name: str = "") -> KsfSample:
    """Parse a Korg Sample File (``.ksf``) binary buffer and decode PCM to 16-bit LE."""
    if len(data) > MAX_KSF_BYTES:
        raise KorgFormatError(f"KSF file exceeds {MAX_KSF_BYTES >> 20} MiB limit")
    if len(data) < 8:
        raise KorgFormatError("KSF file is smaller than 8-byte chunk header")

    fallback_name = os.path.splitext(os.path.basename(source_name))[0] if source_name else "Korg Sample"
    short_name = ""
    extended_name = ""
    default_bank = 0
    start = 0
    second_start = 0
    loop_start = 0
    loop_end = 0
    saw_smp = False
    saw_smd = False

    sample_rate = 44100
    attributes = 0
    loop_tune = 0
    channels = 1
    bit_depth = 16
    num_samples = 0
    pcm16_le = b""
    warnings: list[str] = []

    for fourcc, body in _iter_chunks(data, "KSF"):
        if fourcc == b"SMP1":
            saw_smp = True
            if len(body) < 32:
                raise KorgFormatError(f"KSF SMP1 chunk truncated ({len(body)} bytes, expected 32)")
            short_name = _decode_ascii(body[0:16])
            default_bank = body[16]
            start = (body[17] << 16) | (body[18] << 8) | body[19]
            second_start, loop_start, loop_end = struct.unpack_from(">III", body, 20)
        elif fourcc == b"SMD1":
            saw_smd = True
            if len(body) < 12:
                raise KorgFormatError(f"KSF SMD1 chunk truncated ({len(body)} bytes, expected >= 12)")
            sample_rate = struct.unpack_from(">I", body, 0)[0] or 44100
            attributes = body[4]
            loop_tune = max(-99, min(99, struct.unpack_from("b", body, 5)[0]))
            channels = body[6]
            bit_depth = body[7]
            num_samples = struct.unpack_from(">I", body, 8)[0]
            if channels not in (1, 2):
                raise KorgFormatError(f"unsupported KSF channel count {channels} (expected 1 or 2)")
            compressed = bool(attributes & 0x80) or ((attributes & 0x0F) != 0)
            if compressed:
                raise KorgFormatError(f"compressed KSF audio (attributes=0x{attributes:02x}) is not supported")
            pcm16_le = _decode_ksf_pcm(body[12:], bit_depth, channels, num_samples)
        elif fourcc in (b"SMN1", b"SNO1"):
            ext = _parse_extended_name(body)
            if ext:
                extended_name = ext

    if not saw_smp and not saw_smd:
        raise KorgFormatError("not a Korg KSF file (missing SMP1 and SMD1 chunks)")
    if not saw_smd:
        raise KorgFormatError("KSF file is missing SMD1 sample data chunk")

    loop_off = bool(attributes & 0x20) or loop_end == 0 or loop_start >= loop_end
    name = extended_name or short_name or fallback_name
    return KsfSample(
        name=name,
        default_bank=default_bank,
        start=start,
        second_start=second_start,
        loop_start=loop_start,
        loop_end=loop_end,
        sample_rate=sample_rate,
        attributes=attributes,
        compressed=False,
        loop_off=loop_off,
        loop_tune=loop_tune,
        channels=channels,
        bit_depth=bit_depth,
        num_samples=num_samples,
        pcm16_le=pcm16_le,
        warnings=warnings,
    )


def ksf_to_wav_bytes(ksf: KsfSample) -> bytes:
    """Wrap decoded 16-bit LE PCM from a :class:`KsfSample` into a standard RIFF/WAVE buffer."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(ksf.channels)
        w.setsampwidth(2)
        w.setframerate(ksf.sample_rate)
        w.writeframes(ksf.pcm16_le)
    return buf.getvalue()


def _find_case_insensitive_in_dir(base_root: str, subdir_rel: str, target_name: str) -> str | None:
    """Find ``target_name`` case-insensitively inside ``base_root/subdir_rel``, verified via ``resolve_safe_path``."""
    if subdir_rel:
        try:
            search_dir = odf.resolve_safe_path(base_root, subdir_rel)
        except (FileNotFoundError, ValueError):
            return None
        if not os.path.isdir(search_dir):
            return None
    else:
        search_dir = base_root
    want = target_name.lower()
    try:
        entries = sorted(os.listdir(search_dir))
    except OSError:
        return None
    for entry in entries:
        if entry.lower() == want:
            rel = f"{subdir_rel}/{entry}" if subdir_rel else entry
            try:
                resolved = odf.resolve_safe_path(base_root, rel)
            except (FileNotFoundError, ValueError):
                return None
            if os.path.isfile(resolved):
                return resolved
    return None


def resolve_ksf_path(
    root: str | None,
    ksf_filename: str,
    *,
    kmp_stem: str = "",
    samples_dir: str | None = None,
) -> str | None:
    """Safely resolve a ``.ksf`` filename strictly within ``root`` (and optional ``samples_dir``).

    Refuses ``..`` traversal, absolute paths, Windows drive prefixes, NUL bytes, and symlink
    escapes by raising ``ValueError``. Returns the canonical path or ``None`` if not found.
    """
    raw = ksf_filename.strip()
    if not raw:
        return None
    if "\x00" in raw:
        raise ValueError("KSF sample path contains NUL byte")
    norm = raw.replace("\\", "/")
    if norm.startswith("/") or norm.startswith("//"):
        raise ValueError(f"absolute KSF sample path {raw!r} is refused")
    if len(norm) >= 2 and norm[1] == ":":
        raise ValueError(f"drive-prefixed KSF sample path {raw!r} is refused")
    if ".." in norm.split("/"):
        raise ValueError(f"KSF sample path {raw!r} contains '..' traversal")

    subdirs: list[str] = [""]
    if kmp_stem:
        safe_stem = kmp_stem.strip().replace("/", "_").replace("\\", "_")
        if safe_stem and safe_stem not in (".", ".."):
            subdirs.append(safe_stem)
    subdirs.append("Samples")

    search_roots = [r for r in (root, samples_dir) if r and os.path.isdir(r)]
    for base in search_roots:
        # 1. Exact relative match first (validates symlink confinement via odf.resolve_safe_path)
        for sub in subdirs:
            rel = f"{sub}/{norm}" if sub else norm
            try:
                resolved = odf.resolve_safe_path(base, rel)
                if os.path.isfile(resolved):
                    return resolved
            except FileNotFoundError:
                continue
        # 2. Case-insensitive fallback (DOS 8.3 uppercase names like MS000000.KSF on case-sensitive FS)
        if "/" not in norm:
            for sub in subdirs:
                found = _find_case_insensitive_in_dir(base, sub, norm)
                if found is not None:
                    return found
    return None
