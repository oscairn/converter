"""Pure-Python reader and writer for Roland FANTOM / FANTOM-0 ``.SVD`` Scene & User Backup containers.

Supports:
- RIFF-wrapped ``.SVD`` containers (``RIFF`` + size + ``SVDa`` / ``SVDb`` / ``SVD `` / ``FNTM`` / ``FT0 ``)
- Direct chunked ``.SVD`` streams (``SVDa`` / ``SVDb`` / ``SVD `` / ``FNTM`` / ``FT0 `` + size + optional version header)
- Hardware User Backup wrappers (``SVD\\x00`` + 16-byte model/revision header followed by RIFF or FourCC chunks)

Decodes ``SCEN`` (16-part Scenes), ``ZCOR`` (ZEN-Core 4-partial Tones), ``VTW `` / ``VTWa``
(Virtual Tone Wheel Organ Tones), ``VPN `` / ``VPNa`` (V-Piano Tones), ``SNAP``
(SuperNATURAL Acoustic Piano Tones), ``SNEP`` (SuperNATURAL Electric Piano Tones),
``MDLa`` (Model Expansion Tones), and ``WAVE`` / ``SMPL`` (embedded PCM waves) into a
unified :class:`zencore.SvzBank` so ``--dry-run``, Sound/Performance conversion, and
``.olib`` packaging work identically across ``.svz`` and ``.SVD``.
"""
from dataclasses import dataclass
import os
import struct

from . import drums, keys, sn_acoustic, svz, vtw, zencore


class SvdFormatError(svz.SvzFormatError):
    """Raised when an ``.SVD`` container is malformed, truncated, or has an invalid header."""


@dataclass(frozen=True)
class SvdContainer:
    """Parsed top-level ``.SVD`` container."""

    form_type: str
    format_version: int
    hardware_model: str
    chunks: tuple[svz.Chunk, ...]


_VALID_SVD_FORMS = ("SVDa", "SVDb", "SVD ", "FNTM", "FT0 ")
_VALID_SVD_MAGICS = tuple(f.encode("ascii") for f in _VALID_SVD_FORMS)
_BACKUP_MAGIC = b"SVD\x00"
_BACKUP_HDR_FMT = "<4sHH16s"  # magic, format_version, flags, hardware_model (16 bytes ASCII)
_BACKUP_HDR_SIZE = struct.calcsize(_BACKUP_HDR_FMT)


def _decode_fourcc(raw: bytes, offset: int) -> str:
    if len(raw) != 4 or any(b < 0x20 or b > 0x7E for b in raw):
        raise SvdFormatError(f"invalid chunk FourCC {raw!r} at offset {offset}")
    return raw.decode("ascii")


def _parse_subchunks(data: bytes, start: int, end: int) -> tuple[svz.Chunk, ...]:
    try:
        return svz._parse_subchunks(data, start, end)
    except svz.SvzFormatError as exc:
        raise SvdFormatError(str(exc)) from exc


def is_svd(data: bytes, path: str = "") -> bool:
    """Return True if *data* (or *path*) represents a Roland ``.SVD`` container."""
    if len(data) >= 4:
        magic = data[:4]
        if magic == _BACKUP_MAGIC or magic in _VALID_SVD_MAGICS:
            return True
        if magic == b"RIFF" and len(data) >= 12 and data[8:12] in _VALID_SVD_MAGICS:
            return True
    return os.path.splitext(path)[1].lower() == ".svd"


def parse_svd_container(data: bytes) -> SvdContainer:
    """Parse an ``.SVD`` binary buffer into an :class:`SvdContainer`."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise SvdFormatError("svd input must be bytes")
    buf = bytes(data)
    if len(buf) < 12:
        raise SvdFormatError(f"svd data too short ({len(buf)} bytes; minimum 12)")

    magic = buf[:4]
    format_version = 1
    hardware_model = "FANTOM"

    if magic == _BACKUP_MAGIC:
        if len(buf) < _BACKUP_HDR_SIZE:
            raise SvdFormatError(f"SVD backup header too short ({len(buf)} < {_BACKUP_HDR_SIZE})")
        _, format_version, _flags, raw_hw = struct.unpack_from(_BACKUP_HDR_FMT, buf, 0)
        hardware_model = raw_hw.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip() or "FANTOM"
        inner = buf[_BACKUP_HDR_SIZE:]
        if len(inner) >= 12 and (inner[:4] == b"RIFF" or inner[:4] in _VALID_SVD_MAGICS):
            sub = parse_svd_container(inner)
            return SvdContainer(
                form_type=sub.form_type,
                format_version=format_version or sub.format_version,
                hardware_model=hardware_model,
                chunks=sub.chunks,
            )
        chunks = _parse_subchunks(buf, _BACKUP_HDR_SIZE, len(buf))
        return SvdContainer(
            form_type="SVDa",
            format_version=format_version,
            hardware_model=hardware_model,
            chunks=chunks,
        )

    if magic == b"RIFF":
        riff_size = struct.unpack_from("<I", buf, 4)[0]
        if riff_size < 4:
            raise SvdFormatError(f"invalid RIFF payload size {riff_size}")
        container_end = 8 + riff_size
        if container_end > len(buf):
            raise SvdFormatError(f"RIFF size {riff_size} exceeds file length {len(buf)}")
        form_type = _decode_fourcc(buf[8:12], 8)
        if form_type not in _VALID_SVD_FORMS:
            raise SvdFormatError(f"unsupported RIFF form type {form_type!r} (expected one of {_VALID_SVD_FORMS})")
        if form_type == "FT0 ":
            hardware_model = "FANTOM-0"
        chunks = _parse_subchunks(buf, 12, container_end)
        return SvdContainer(
            form_type=form_type,
            format_version=format_version,
            hardware_model=hardware_model,
            chunks=chunks,
        )

    if magic in _VALID_SVD_MAGICS:
        form_type = magic.decode("ascii")
        payload_size = struct.unpack_from("<I", buf, 4)[0]
        container_end = 8 + payload_size
        if container_end > len(buf):
            raise SvdFormatError(f"{form_type} payload size {payload_size} exceeds file length {len(buf)}")
        start = 8
        if container_end - start >= 4 and any(b < 0x20 or b > 0x7E for b in buf[start:start + 4]):
            format_version = struct.unpack_from("<H", buf, start)[0]
            start += 4
        if form_type == "FT0 ":
            hardware_model = "FANTOM-0"
        chunks = _parse_subchunks(buf, start, container_end)
        return SvdContainer(
            form_type=form_type,
            format_version=format_version,
            hardware_model=hardware_model,
            chunks=chunks,
        )

    raise SvdFormatError(f"not an .SVD container (unexpected magic {magic!r})")


def parse_svd(data: bytes, source_name: str = "") -> zencore.SvzBank:
    """Parse an entire ``.SVD`` Scene or User Backup file into a :class:`zencore.SvzBank`."""
    container = parse_svd_container(data)
    default_name = ""
    default_category = 0
    format_version = container.format_version

    tones: list[zencore.ZenCoreTone] = []
    drum_kits: list[drums.DrumKit] = []
    sn_acoustic_tones: list[sn_acoustic.SuperNaturalAcousticTone] = []
    vtw_tones: list[vtw.VtwTone] = []
    piano_tones: list[keys.PianoTone] = []
    ep_tones: list[keys.EpTone] = []
    model_expansions: list[zencore.ModelExpansionTone] = []
    scenes: list[zencore.ZenCoreScene] = []
    embedded_waves: list[svz.WaveHeader] = []
    embedded_wave_pcm: dict[int, bytes] = {}
    unknown_chunks: list[str] = []

    for ch in container.chunks:
        if ch.fourcc in ("HDRa", "META", "INFO") and len(ch.data) >= zencore._HDR_SIZE:
            format_version, default_category, _flags, raw_name = struct.unpack_from(zencore._HDR_FMT, ch.data, 0)
            default_name = raw_name.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
        elif ch.fourcc == "ZCOR":
            tones.append(zencore.parse_zcor(
                ch.data, default_name=default_name, default_category=default_category, format_version=format_version,
            ))
        elif ch.fourcc in ("DKIT", "DRUM"):
            drum_kits.append(drums.parse_dkit(ch.data, default_name=default_name))
        elif ch.fourcc in ("SNAC", "SNA "):
            sn_acoustic_tones.append(sn_acoustic.parse_snac(ch.data, default_name=default_name))
        elif ch.fourcc in ("VTW ", "VTWa"):
            vtw_tones.append(vtw.parse_vtw(ch.data, default_name=default_name))
        elif ch.fourcc in ("VPN ", "VPNa"):
            piano_tones.append(keys.parse_vpiano(ch.data, default_name=default_name))
        elif ch.fourcc == "SNAP":
            piano_tones.append(keys.parse_snap(ch.data, default_name=default_name))
        elif ch.fourcc == "SNEP":
            ep_tones.append(keys.parse_snep(ch.data, default_name=default_name))
        elif ch.fourcc == "MDLa":
            model_expansions.append(zencore.parse_mdla(ch.data))
        elif ch.fourcc == "SCEN":
            scenes.append(zencore.parse_scen(ch.data))
        elif ch.fourcc in ("WAVE", "SMPL"):
            wh = svz.parse_wave_header(ch.data)
            embedded_waves.append(wh)
            embedded_wave_pcm[wh.wave_id] = ch.data[svz._WAVE_HDR_SIZE:]
        else:
            unknown_chunks.append(ch.fourcc)

    return zencore.SvzBank(
        source_name=source_name,
        format_version=format_version,
        container_kind="SVD",
        hardware_model=container.hardware_model,
        tones=tones,
        drum_kits=drum_kits,
        sn_acoustic_tones=sn_acoustic_tones,
        vtw_tones=vtw_tones,
        piano_tones=piano_tones,
        ep_tones=ep_tones,
        model_expansions=model_expansions,
        scenes=scenes,
        embedded_waves=embedded_waves,
        embedded_wave_pcm=embedded_wave_pcm,
        unknown_chunks=unknown_chunks,
    )


def pack_svd(chunks: list[tuple[str, bytes]], form_type: str = "SVDa",
             backup_wrapper: bool = False, hardware_model: str = "FANTOM",
             format_version: int = 1) -> bytes:
    """Serialize ``(fourcc, payload)`` pairs into an ``.SVD`` container."""
    form = form_type.encode("ascii")
    if len(form) != 4:
        raise ValueError(f"form_type must be 4 ASCII characters, got {form_type!r}")
    body = b"".join(svz.pack_chunk(fourcc, payload) for fourcc, payload in chunks)
    riff = b"RIFF" + struct.pack("<I", 4 + len(body)) + form + body
    if backup_wrapper:
        raw_hw = hardware_model.encode("ascii", errors="replace")[:16].ljust(16, b"\x00")
        hdr = struct.pack(_BACKUP_HDR_FMT, _BACKUP_MAGIC, format_version, 0, raw_hw)
        return hdr + riff
    return riff
