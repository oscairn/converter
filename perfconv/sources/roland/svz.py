"""Pure-Python reader and writer for Roland .svz chunked containers.

Supports RIFF-wrapped ``SVZa`` containers (``RIFF`` + size + ``SVZa`` + sub-chunks)
as well as direct ``SVZa`` chunk streams. Unknown chunks are preserved verbatim so
hardware/software format revisions fail soft and can be reported in ``--dry-run``.
"""
from dataclasses import dataclass
import struct


class SvzFormatError(ValueError):
    """Raised when an .svz container is malformed, truncated, or has an invalid header."""


@dataclass(frozen=True)
class Chunk:
    """A single FourCC-tagged binary chunk inside an .svz container."""

    fourcc: str
    offset: int
    size: int
    data: bytes


@dataclass(frozen=True)
class WaveHeader:
    """Metadata header for an embedded PCM multisample wave (``WAVE`` / ``SMPL`` chunk)."""

    wave_id: int
    name: str
    sample_rate: int
    channels: int
    bit_depth: int
    frame_count: int
    loop_start: int
    loop_end: int
    loop_mode: int
    root_key: int


@dataclass(frozen=True)
class SvzContainer:
    """Parsed top-level .svz container."""

    form_type: str
    format_version: int
    chunks: tuple[Chunk, ...]


_VALID_FORMS = ("SVZa", "SVZb", "SVZ ")
_WAVE_HDR_FMT = "<IIBBBBIII16s"
_WAVE_HDR_SIZE = struct.calcsize(_WAVE_HDR_FMT)


def _decode_fourcc(raw: bytes, offset: int) -> str:
    if len(raw) != 4 or any(b < 0x20 or b > 0x7E for b in raw):
        raise SvzFormatError(f"invalid chunk FourCC {raw!r} at offset {offset}")
    return raw.decode("ascii")


def _parse_subchunks(data: bytes, start: int, end: int) -> tuple[Chunk, ...]:
    chunks = []
    pos = start
    while pos < end:
        if end - pos < 8:
            raise SvzFormatError(f"truncated chunk header at offset {pos} (only {end - pos} bytes remaining)")
        fourcc = _decode_fourcc(data[pos:pos + 4], pos)
        size = struct.unpack_from("<I", data, pos + 4)[0]
        payload_start = pos + 8
        payload_end = payload_start + size
        if payload_end > end:
            raise SvzFormatError(
                f"chunk {fourcc!r} at offset {pos} declares {size} bytes, exceeding container end ({end})"
            )
        chunks.append(Chunk(fourcc=fourcc, offset=pos, size=size, data=data[payload_start:payload_end]))
        pos = payload_end
        if size & 1 and pos < end and data[pos] == 0:
            # RIFF word-alignment pad byte when present
            pos += 1
    return tuple(chunks)


def parse_svz_container(data: bytes) -> SvzContainer:
    """Parse an .svz binary buffer into an :class:`SvzContainer`."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise SvzFormatError("svz input must be bytes")
    buf = bytes(data)
    if len(buf) < 12:
        raise SvzFormatError(f"svz data too short ({len(buf)} bytes; minimum 12)")

    magic = buf[0:4]
    format_version = 1

    if magic == b"RIFF":
        riff_size = struct.unpack_from("<I", buf, 4)[0]
        if riff_size < 4:
            raise SvzFormatError(f"invalid RIFF payload size {riff_size}")
        container_end = 8 + riff_size
        if container_end > len(buf):
            raise SvzFormatError(
                f"RIFF size {riff_size} exceeds file length {len(buf)}"
            )
        form_type = _decode_fourcc(buf[8:12], 8)
        if form_type not in _VALID_FORMS:
            raise SvzFormatError(f"unsupported RIFF form type {form_type!r} (expected SVZa)")
        chunks = _parse_subchunks(buf, 12, container_end)
        return SvzContainer(form_type=form_type, format_version=format_version, chunks=chunks)

    if magic in (b"SVZa", b"SVZb", b"SVZ "):
        form_type = magic.decode("ascii")
        payload_size = struct.unpack_from("<I", buf, 4)[0]
        container_end = 8 + payload_size
        if container_end > len(buf):
            raise SvzFormatError(
                f"{form_type} payload size {payload_size} exceeds file length {len(buf)}"
            )
        start = 8
        # Optional 4-byte version header (uint16 version, uint16 flags) when bytes 8..12 are not printable ASCII FourCC
        if container_end - start >= 4 and any(b < 0x20 or b > 0x7E for b in buf[start:start + 4]):
            format_version = struct.unpack_from("<H", buf, start)[0]
            start += 4
        chunks = _parse_subchunks(buf, start, container_end)
        return SvzContainer(form_type=form_type, format_version=format_version, chunks=chunks)

    raise SvzFormatError(f"not an .svz container (unexpected magic {magic!r})")


def iter_chunks(container: SvzContainer, *fourccs: str):
    """Yield chunks in *container* whose FourCC is in *fourccs* (or all if none given)."""
    wanted = set(fourccs)
    for chunk in container.chunks:
        if not wanted or chunk.fourcc in wanted:
            yield chunk


def parse_wave_header(data: bytes) -> WaveHeader:
    """Decode an embedded ``WAVE`` / ``SMPL`` header chunk."""
    if len(data) < _WAVE_HDR_SIZE:
        raise SvzFormatError(f"WAVE chunk too short ({len(data)} bytes; need at least {_WAVE_HDR_SIZE})")
    (wave_id, sample_rate, channels, bit_depth, loop_mode, root_key,
     frame_count, loop_start, loop_end, raw_name) = struct.unpack_from(_WAVE_HDR_FMT, data, 0)
    name = raw_name.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
    return WaveHeader(
        wave_id=wave_id,
        name=name,
        sample_rate=sample_rate,
        channels=channels,
        bit_depth=bit_depth,
        frame_count=frame_count,
        loop_start=loop_start,
        loop_end=loop_end,
        loop_mode=loop_mode,
        root_key=root_key,
    )


def pack_wave_header(header: WaveHeader, pcm_payload: bytes = b"") -> bytes:
    """Encode a :class:`WaveHeader` (plus optional PCM bytes) into a ``WAVE`` chunk payload."""
    raw_name = header.name.encode("ascii", errors="replace")[:16].ljust(16, b"\x00")
    head = struct.pack(
        _WAVE_HDR_FMT,
        header.wave_id,
        header.sample_rate,
        header.channels,
        header.bit_depth,
        header.loop_mode,
        header.root_key,
        header.frame_count,
        header.loop_start,
        header.loop_end,
        raw_name,
    )
    return head + pcm_payload


def pack_chunk(fourcc: str, payload: bytes) -> bytes:
    """Serialize one FourCC chunk with RIFF even-byte padding."""
    tag = fourcc.encode("ascii")
    if len(tag) != 4:
        raise ValueError(f"FourCC must be 4 ASCII characters, got {fourcc!r}")
    out = tag + struct.pack("<I", len(payload)) + payload
    if len(payload) & 1:
        out += b"\x00"
    return out


def pack_svz(chunks: list[tuple[str, bytes]], form_type: str = "SVZa") -> bytes:
    """Build a RIFF-wrapped .svz container from ``(fourcc, payload)`` pairs."""
    form = form_type.encode("ascii")
    if len(form) != 4:
        raise ValueError(f"form_type must be 4 ASCII characters, got {form_type!r}")
    body = b"".join(pack_chunk(fourcc, payload) for fourcc, payload in chunks)
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + form + body
