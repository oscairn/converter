"""GrandOrgue ``.organ`` (ODF) INI parser and RIFF/WAVE ``smpl``/``cue `` metadata reader.

Pure-Python stdlib implementation with bounded sizes and safe relative path resolution
(refuses ``..``, absolute paths, Windows drive prefixes, NUL bytes, and symlink escapes).
"""
from dataclasses import dataclass, field
import math
import os
import struct

MAX_ODF_BYTES = 8 << 20   # 8 MiB
MAX_SECTIONS = 16_384
MAX_WAV_BYTES = 64 << 20  # 64 MiB
MAX_LOOPS = 16

_WAVE_FORMAT_PCM = 1
_WAVE_FORMAT_IEEE_FLOAT = 3
_WAVE_FORMAT_EXTENSIBLE = 0xFFFE


class OdfFormatError(ValueError):
    """Raised when a GrandOrgue ``.organ`` ODF file is malformed, oversized, or missing ``[Organ]``."""


class Ini:
    """Case-insensitive INI parser preserving section order."""

    def __init__(self, sections: dict[str, dict[str, str]], order: list[str]):
        self.sections = sections
        self.order = order

    @classmethod
    def parse(cls, text: str) -> "Ini":
        sections: dict[str, dict[str, str]] = {}
        order: list[str] = []
        current: str | None = None
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(";") or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                name = line[1:-1].strip().lower()
                if not name:
                    continue
                if name not in sections:
                    if len(sections) >= MAX_SECTIONS:
                        raise OdfFormatError(f"ODF exceeds {MAX_SECTIONS} sections")
                    order.append(name)
                    sections[name] = {}
                current = name
            elif "=" in line and current is not None:
                k, v = line.split("=", 1)
                sections[current][k.strip().lower()] = v.strip()
        return cls(sections, order)

    def has_section(self, name: str) -> bool:
        return name.lower() in self.sections

    def section(self, name: str) -> dict[str, str] | None:
        return self.sections.get(name.lower())

    def get(self, sec: str, key: str, default: str | None = None) -> str | None:
        s = self.sections.get(sec.lower())
        if s is None:
            return default
        return s.get(key.lower(), default)

    def get_int(self, sec: str, key: str, default: int | None = None) -> int | None:
        raw = self.get(sec, key)
        if raw is None or raw == "":
            return default
        try:
            return int(raw)
        except ValueError:
            try:
                return int(float(raw))
            except ValueError:
                return default

    def get_float(self, sec: str, key: str, default: float | None = None) -> float | None:
        raw = self.get(sec, key)
        if raw is None or raw == "":
            return default
        try:
            v = float(raw)
            return v if math.isfinite(v) else default
        except ValueError:
            return default

    def get_bool(self, sec: str, key: str, default: bool = False) -> bool:
        raw = self.get(sec, key)
        if raw is None:
            return default
        low = raw.strip().lower()
        if low in ("y", "yes", "1", "true"):
            return True
        if low in ("n", "no", "0", "false"):
            return False
        return default


# ---------------------------------------------------------------------------
# Safe relative path resolution & WAV metadata reader
# ---------------------------------------------------------------------------

def resolve_safe_path(root: str, raw: str) -> str:
    """Resolve a relative sample path inside ``root``, refusing traversal, absolute paths,
    drive prefixes, NUL bytes, and symlink escapes. Falls back to case-insensitive segment
    lookup so Windows-authored ODFs work on case-sensitive filesystems."""
    trimmed = raw.strip()
    if not trimmed:
        raise ValueError("empty sample path")
    if "\x00" in trimmed:
        raise ValueError("sample path contains NUL byte")
    norm = trimmed.replace("\\", "/")
    if norm.startswith("/") or norm.startswith("//"):
        raise ValueError(f"absolute sample path {trimmed!r} is refused")
    if len(norm) >= 2 and norm[1] == ":":
        raise ValueError(f"drive-prefixed sample path {trimmed!r} is refused")
    parts = []
    for seg in norm.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise ValueError(f"sample path {trimmed!r} escapes organ folder")
        parts.append(seg)
    if not parts:
        raise ValueError(f"empty sample path {trimmed!r}")

    cur = root
    for seg in parts:
        direct = os.path.join(cur, seg)
        if os.path.exists(direct):
            cur = direct
            continue
        found = None
        if os.path.isdir(cur):
            seg_low = seg.lower()
            for entry in sorted(os.listdir(cur)):
                if entry.lower() == seg_low:
                    found = os.path.join(cur, entry)
                    break
        if found is None:
            raise FileNotFoundError(f"sample file not found: {trimmed!r}")
        cur = found

    canon_root = os.path.realpath(root)
    canon_file = os.path.realpath(cur)
    if os.path.commonpath([canon_root, canon_file]) != canon_root:
        raise ValueError(f"sample path {trimmed!r} resolves outside organ folder")
    return canon_file


@dataclass
class WavInfo:
    """Decoded RIFF/WAVE header, frame count, ``smpl`` sustain loops, and ``cue `` release markers."""

    rate: int
    channels: int
    bits_per_sample: int
    frames: int
    pcm16_bytes: int
    loops: list[tuple[int, int]] = field(default_factory=list)
    cues: list[int] = field(default_factory=list)


def parse_wav_info(data: bytes, *, mono: bool = False) -> WavInfo:
    """Parse RIFF/WAVE metadata including ``fmt ``, ``data``, ``smpl`` loops, and ``cue `` markers."""
    if len(data) < 12 or data[0:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE file")
    riff_size = struct.unpack_from("<I", data, 4)[0]
    riff_end = min(8 + riff_size, len(data))

    fmt = None
    data_len = None
    raw_loops: list[tuple[int, int]] = []
    cues: list[int] = []

    pos = 12
    while pos + 8 <= riff_end:
        cid = data[pos:pos + 4]
        csize = struct.unpack_from("<I", data, pos + 4)[0]
        bstart = pos + 8
        bend = bstart + csize
        if bend > len(data):
            raise ValueError("truncated WAV chunk")
        body = data[bstart:bend]
        if cid == b"fmt ":
            if len(body) < 16:
                raise ValueError("truncated fmt chunk")
            tag, channels, rate, _byte_rate, _block_align, bits = struct.unpack_from("<HHIIHH", body, 0)
            if tag == _WAVE_FORMAT_EXTENSIBLE and len(body) >= 40:
                tag = struct.unpack_from("<H", body, 24)[0]
            fmt = (tag, channels, rate, bits)
        elif cid == b"data":
            data_len = len(body)
        elif cid == b"smpl":
            _parse_smpl(body, raw_loops)
        elif cid == b"cue ":
            _parse_cue(body, cues)
        pos = bend + (csize & 1)

    if fmt is None:
        raise ValueError("missing fmt chunk")
    if data_len is None:
        raise ValueError("missing data chunk")
    tag, channels, rate, bits = fmt
    if tag not in (_WAVE_FORMAT_PCM, _WAVE_FORMAT_IEEE_FLOAT):
        raise ValueError(f"unsupported WAV format tag {tag}")
    if channels not in (1, 2):
        raise ValueError(f"unsupported channel count {channels}")
    if not (8000 <= rate <= 1_048_575):
        raise ValueError(f"unsupported sample rate {rate} Hz")
    bytes_per_sample = bits // 8
    if bits not in (8, 16, 24, 32) or bytes_per_sample <= 0:
        raise ValueError(f"unsupported bit depth {bits}")
    frame_bytes = bytes_per_sample * channels
    frames = data_len // frame_bytes
    if frames <= 0:
        raise ValueError("empty WAV audio data")

    loops = []
    for s, e in raw_loops:
        if s < e <= frames:
            loops.append((s, e))
            if len(loops) >= MAX_LOOPS:
                break
    valid_cues = [c for c in cues if 0 < c < frames]
    out_channels = 1 if (mono and channels == 2) else channels
    pcm16_bytes = frames * out_channels * 2
    return WavInfo(
        rate=rate,
        channels=out_channels,
        bits_per_sample=bits,
        frames=frames,
        pcm16_bytes=pcm16_bytes,
        loops=loops,
        cues=valid_cues,
    )


def _parse_smpl(body: bytes, out: list[tuple[int, int]]) -> None:
    if len(body) < 36:
        return
    num_loops = struct.unpack_from("<I", body, 28)[0]
    offset = 36
    for _ in range(min(num_loops, MAX_LOOPS)):
        if offset + 24 > len(body):
            break
        loop_type = struct.unpack_from("<I", body, offset + 4)[0]
        start = struct.unpack_from("<I", body, offset + 8)[0]
        end = struct.unpack_from("<I", body, offset + 12)[0]
        if loop_type == 0 and start <= end:
            out.append((start, end + 1))  # WAV smpl end is inclusive -> half-open [start, end+1)
        offset += 24


def _parse_cue(body: bytes, out: list[int]) -> None:
    if len(body) < 4:
        return
    count = struct.unpack_from("<I", body, 0)[0]
    offset = 4
    for _ in range(min(count, 64)):
        if offset + 24 > len(body):
            break
        sample_offset = struct.unpack_from("<I", body, offset + 20)[0]
        out.append(sample_offset)
        offset += 24


def read_wav_info(path: str, *, mono: bool = False) -> WavInfo:
    size = os.path.getsize(path)
    if size > MAX_WAV_BYTES:
        raise ValueError(f"{path}: larger than {MAX_WAV_BYTES >> 20} MiB")
    with open(path, "rb") as f:
        data = f.read()
    return parse_wav_info(data, mono=mono)


# ---------------------------------------------------------------------------
# Typed GrandOrgue ODF IR
# ---------------------------------------------------------------------------

def _amp_level_to_db(amp_pct: float | None, gain_db: float | None) -> float:
    """Combine GrandOrgue ``Gain`` (dB) and ``AmplitudeLevel`` (% linear, default 100)."""
    db = 0.0 if gain_db is None else float(gain_db)
    if amp_pct is not None and amp_pct > 0.0 and abs(amp_pct - 100.0) > 1e-6:
        db += 20.0 * math.log10(max(0.01, amp_pct) / 100.0)
    return max(-60.0, min(24.0, db))


@dataclass
class EnclosureOdf:
    index: int
    name: str
    amp_min_level: float = 15.0  # 0..100%


@dataclass
class WindchestOdf:
    index: int
    name: str
    enclosure_indices: list[int] = field(default_factory=list)
    tremulant_indices: list[int] = field(default_factory=list)


@dataclass
class AttackOdf:
    path: str
    loops: list[tuple[int, int]] = field(default_factory=list)
    max_silence_ms: float | None = None
    load_release: bool = True
    cue_point: int | None = None


@dataclass
class ReleaseOdf:
    path: str
    max_hold_ms: float | None = None


@dataclass
class PipeOdf:
    pipe_num: int
    key: int
    path: str  # WAV path, "DUMMY", or "REF:MMM:SSS:PPP"
    tune_cents: float = 0.0
    gain_db: float = 0.0
    harmonic_number: float | None = None
    loops: list[tuple[int, int]] = field(default_factory=list)
    extra_attacks: list[AttackOdf] = field(default_factory=list)
    releases: list[ReleaseOdf] = field(default_factory=list)
    load_release: bool = True
    cue_point: int | None = None


@dataclass
class RankOdf:
    index: int
    section: str
    name: str
    first_midi: int = 36
    harmonic_number: float = 8.0
    windchest_index: int | None = None
    gain_db: float = 0.0
    pitch_tuning_cents: float = 0.0
    percussive: bool = False
    pipes: list[PipeOdf] = field(default_factory=list)


@dataclass
class StopRankRefOdf:
    rank_index: int
    shift: int = 0


@dataclass
class StopOdf:
    index: int
    manual_index: int
    name: str
    default_engaged: bool = False
    rank_refs: list[StopRankRefOdf] = field(default_factory=list)
    inline_rank: RankOdf | None = None


@dataclass
class CouplerOdf:
    index: int
    manual_index: int
    name: str
    dest_manual: int | None = None
    shift: int = 0
    unison_off: bool = False
    default_engaged: bool = False
    coupler_type: str = "Normal"  # Normal, Bass, Melody
    recursive: bool = False


@dataclass
class TremulantOdf:
    index: int
    name: str
    trem_type: str = "Synth"  # Synth or Wave
    period_ms: float = 180.0
    amp_mod_depth_pct: float = 10.0
    default_engaged: bool = False


@dataclass
class GeneralOdf:
    index: int
    name: str
    stops: list[tuple[int, int]] = field(default_factory=list)      # (manual_idx, stop_idx_on_manual)
    couplers: list[tuple[int, int]] = field(default_factory=list)   # (manual_idx, coupler_idx_on_manual)
    tremulants: list[int] = field(default_factory=list)             # tremulant_idx


@dataclass
class ManualOdf:
    index: int
    name: str
    first_midi: int = 36
    logical_keys: int = 61
    stop_indices: list[int] = field(default_factory=list)
    coupler_indices: list[int] = field(default_factory=list)
    tremulant_indices: list[int] = field(default_factory=list)


@dataclass
class OrganOdf:
    name: str
    church_name: str = ""
    organ_builder: str = ""
    recording_details: str = ""
    pitch_tuning_cents: float = 0.0
    gain_db: float = 0.0
    has_pedals: bool = False
    enclosures: list[EnclosureOdf] = field(default_factory=list)
    windchests: list[WindchestOdf] = field(default_factory=list)
    manuals: list[ManualOdf] = field(default_factory=list)
    ranks: dict[int, RankOdf] = field(default_factory=dict)
    stops: list[StopOdf] = field(default_factory=list)
    couplers: list[CouplerOdf] = field(default_factory=list)
    tremulants: list[TremulantOdf] = field(default_factory=list)
    generals: list[GeneralOdf] = field(default_factory=list)
    divisionals_count: int = 0
    panels_count: int = 0
    switches_count: int = 0
    warnings: list[str] = field(default_factory=list)


def _parse_rank_section(ini: Ini, sec: str, index: int, fallback_name: str) -> RankOdf | None:
    n_pipes = ini.get_int(sec, "numberoflogicalpipes", 0) or 0
    if n_pipes <= 0:
        return None
    first_midi = max(0, min(127, ini.get_int(sec, "firstmidinotenumber", 36) or 36))
    harmonic = ini.get_float(sec, "harmonicnumber", 8.0)
    if harmonic is None or harmonic <= 0.0:
        harmonic = 8.0
    windchest_idx = ini.get_int(sec, "windchestgroup")
    gain_db = _amp_level_to_db(ini.get_float(sec, "amplitudelevel"), ini.get_float(sec, "gain"))
    pitch_tuning = max(-2400.0, min(2400.0, ini.get_float(sec, "pitchtuning", 0.0) or 0.0))
    percussive = ini.get_bool(sec, "percussive", False)
    name = (ini.get(sec, "name") or fallback_name).strip() or fallback_name

    pipes: list[PipeOdf] = []
    for p in range(1, n_pipes + 1):
        key = first_midi + (p - 1)
        if key > 127:
            break
        pkey = f"pipe{p:03d}"
        val = ini.get(sec, pkey)
        if val is None:
            continue
        val = val.strip()
        if not val or val.lower() == "dummy":
            continue

        # Explicit ODF loop overrides
        loops: list[tuple[int, int]] = []
        loop_count = ini.get_int(sec, f"{pkey}loopcount", 0) or 0
        for l_idx in range(1, min(loop_count, MAX_LOOPS) + 1):
            ls = ini.get_int(sec, f"{pkey}loop{l_idx:03d}start")
            le = ini.get_int(sec, f"{pkey}loop{l_idx:03d}end")
            if ls is not None and le is not None and 0 <= ls <= le:
                loops.append((ls, le + 1))

        # Extra attacks
        extra_attacks: list[AttackOdf] = []
        atk_count = ini.get_int(sec, f"{pkey}attackcount", 0) or 0
        for a_idx in range(1, min(atk_count, 4) + 1):
            akey = f"{pkey}attack{a_idx:03d}"
            apath = ini.get(sec, akey)
            if not apath:
                continue
            max_sil = ini.get_float(sec, f"{akey}maxtimesincelastrelease")
            if max_sil is not None and max_sil < 0:
                max_sil = None
            a_loops: list[tuple[int, int]] = []
            alc = ini.get_int(sec, f"{akey}loopcount", 0) or 0
            for l_idx in range(1, min(alc, MAX_LOOPS) + 1):
                ls = ini.get_int(sec, f"{akey}loop{l_idx:03d}start")
                le = ini.get_int(sec, f"{akey}loop{l_idx:03d}end")
                if ls is not None and le is not None and 0 <= ls <= le:
                    a_loops.append((ls, le + 1))
            extra_attacks.append(AttackOdf(
                path=apath.strip(),
                loops=a_loops,
                max_silence_ms=max_sil,
                load_release=ini.get_bool(sec, f"{akey}loadrelease", True),
                cue_point=ini.get_int(sec, f"{akey}cuepoint"),
            ))

        # Explicit releases
        releases: list[ReleaseOdf] = []
        rel_count = ini.get_int(sec, f"{pkey}releasecount", 0) or 0
        for r_idx in range(1, rel_count + 1):
            rkey = f"{pkey}release{r_idx:03d}"
            rpath = ini.get(sec, rkey)
            if not rpath:
                continue
            max_hold = ini.get_float(sec, f"{rkey}maxkeypresstime")
            if max_hold is not None and max_hold <= 0.0:
                max_hold = None
            releases.append(ReleaseOdf(path=rpath.strip(), max_hold_ms=max_hold))

        pipe_tune = max(-2400.0, min(2400.0, ini.get_float(sec, f"{pkey}pitchtuning", 0.0) or 0.0))
        pipe_gain = _amp_level_to_db(ini.get_float(sec, f"{pkey}amplitudelevel"), ini.get_float(sec, f"{pkey}gain"))
        pipe_harm = ini.get_float(sec, f"{pkey}harmonicnumber")
        load_rel = ini.get_bool(sec, f"{pkey}loadrelease", True)
        cue_pt = ini.get_int(sec, f"{pkey}cuepoint")
        if cue_pt is not None and cue_pt < 0:
            cue_pt = None

        pipes.append(PipeOdf(
            pipe_num=p,
            key=key,
            path=val,
            tune_cents=pipe_tune,
            gain_db=pipe_gain,
            harmonic_number=pipe_harm,
            loops=loops,
            extra_attacks=extra_attacks,
            releases=releases,
            load_release=load_rel,
            cue_point=cue_pt,
        ))

    if not pipes:
        return None
    return RankOdf(
        index=index,
        section=sec,
        name=name,
        first_midi=first_midi,
        harmonic_number=harmonic,
        windchest_index=windchest_idx,
        gain_db=gain_db,
        pitch_tuning_cents=pitch_tuning,
        percussive=percussive,
        pipes=pipes,
    )


def parse_odf(data: bytes, source_name: str = "") -> OrganOdf:
    """Parse a GrandOrgue ``.organ`` (ODF) byte buffer into an :class:`OrganOdf`."""
    if len(data) > MAX_ODF_BYTES:
        raise OdfFormatError(f"ODF exceeds {MAX_ODF_BYTES >> 20} MiB")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
        if text.startswith("\ufeff"):
            text = text[1:]

    ini = Ini.parse(text)
    if not ini.has_section("organ"):
        raise OdfFormatError("missing [Organ] section in GrandOrgue ODF")

    fallback_name = os.path.splitext(os.path.basename(source_name))[0] if source_name else "Converted Organ"
    church_name = (ini.get("organ", "churchname") or "").strip()
    organ_name = church_name or fallback_name or "Converted Organ"

    organ = OrganOdf(
        name=organ_name,
        church_name=church_name,
        organ_builder=(ini.get("organ", "organbuilder") or "").strip(),
        recording_details=(ini.get("organ", "recordingdetails") or "").strip(),
        pitch_tuning_cents=max(-1200.0, min(1200.0, ini.get_float("organ", "pitchtuning", 0.0) or 0.0)),
        gain_db=_amp_level_to_db(ini.get_float("organ", "amplitudelevel"), ini.get_float("organ", "gain")),
        has_pedals=ini.get_bool("organ", "haspedals", False),
    )

    # 1. Enclosures
    num_enclosures = ini.get_int("organ", "numberofenclosures", 0) or 0
    for i in range(1, num_enclosures + 1):
        sec = f"enclosure{i:03d}"
        if not ini.has_section(sec):
            continue
        ename = (ini.get(sec, "name") or f"Enclosure {i}").strip() or f"Enclosure {i}"
        amp_min = ini.get_float(sec, "ampminimumlevel", 15.0)
        if amp_min is None:
            amp_min = 15.0
        organ.enclosures.append(EnclosureOdf(index=i, name=ename, amp_min_level=max(0.01, min(100.0, amp_min))))

    # 2. WindchestGroups
    num_chests = ini.get_int("organ", "numberofwindchestgroups", 0) or 0
    for i in range(1, num_chests + 1):
        sec = f"windchestgroup{i:03d}"
        if not ini.has_section(sec):
            continue
        wname = (ini.get(sec, "name") or f"Windchest {i}").strip() or f"Windchest {i}"
        n_enc = ini.get_int(sec, "numberofenclosures", 0) or 0
        enc_list = []
        for k in range(1, n_enc + 1):
            eidx = ini.get_int(sec, f"enclosure{k:03d}")
            if eidx is not None:
                enc_list.append(eidx)
        n_trem = ini.get_int(sec, "numberoftremulants", 0) or 0
        trem_list = []
        for k in range(1, n_trem + 1):
            tidx = ini.get_int(sec, f"tremulant{k:03d}")
            if tidx is not None:
                trem_list.append(tidx)
        organ.windchests.append(WindchestOdf(
            index=i, name=wname, enclosure_indices=enc_list, tremulant_indices=trem_list,
        ))

    # 3. Manuals (Manual000 is Pedal when HasPedals=Y)
    num_manuals = ini.get_int("organ", "numberofmanuals", 1)
    if num_manuals is None:
        num_manuals = 1
    first_manual = 0 if organ.has_pedals else 1
    for m in range(first_manual, num_manuals + 1):
        sec = f"manual{m:03d}"
        if not ini.has_section(sec):
            continue
        fallback = "Pedal" if m == 0 else f"Manual {m}"
        mname = (ini.get(sec, "name") or fallback).strip() or fallback
        first_midi = ini.get_int(sec, "firstaccessiblekeymidinotenumber", 36) or 36
        logical_keys = ini.get_int(sec, "numberoflogicalkeys", 32 if m == 0 else 61) or (32 if m == 0 else 61)
        stop_indices = []
        for s_idx in range(1, (ini.get_int(sec, "numberofstops", 0) or 0) + 1):
            sn = ini.get_int(sec, f"stop{s_idx:03d}")
            if sn is not None:
                stop_indices.append(sn)
        coupler_indices = []
        for c_idx in range(1, (ini.get_int(sec, "numberofcouplers", 0) or 0) + 1):
            cn = ini.get_int(sec, f"coupler{c_idx:03d}")
            if cn is not None:
                coupler_indices.append(cn)
        trem_indices = []
        for t_idx in range(1, (ini.get_int(sec, "numberoftremulants", 0) or 0) + 1):
            tn = ini.get_int(sec, f"tremulant{t_idx:03d}")
            if tn is not None:
                trem_indices.append(tn)
        organ.manuals.append(ManualOdf(
            index=m,
            name=mname,
            first_midi=max(0, min(127, first_midi)),
            logical_keys=max(1, min(128, logical_keys)),
            stop_indices=stop_indices,
            coupler_indices=coupler_indices,
            tremulant_indices=trem_indices,
        ))

    # 4. Standalone [RankNNN]
    num_ranks = ini.get_int("organ", "numberofranks", 0) or 0
    for r in range(1, num_ranks + 1):
        sec = f"rank{r:03d}"
        if not ini.has_section(sec):
            continue
        rank = _parse_rank_section(ini, sec, r, f"Rank {r}")
        if rank is not None:
            organ.ranks[r] = rank

    # 5. Stops referenced by manuals
    for manual in organ.manuals:
        for stop_num in manual.stop_indices:
            ssec = f"stop{stop_num:03d}"
            if not ini.has_section(ssec):
                continue
            sname = (ini.get(ssec, "name") or f"Stop {stop_num}").strip() or f"Stop {stop_num}"
            default_engaged = ini.get_bool(ssec, "defaulttoengaged", False)
            n_ranks = ini.get_int(ssec, "numberofranks", 0) or 0
            rank_refs: list[StopRankRefOdf] = []
            inline_rank: RankOdf | None = None
            if n_ranks > 0:
                for r_idx in range(1, n_ranks + 1):
                    rnum = ini.get_int(ssec, f"rank{r_idx:03d}")
                    if rnum is not None:
                        first_key = ini.get_int(ssec, f"rank{r_idx:03d}firstaccessiblekeynumber", 1) or 1
                        first_pipe = ini.get_int(ssec, f"rank{r_idx:03d}firstpipenumber", 1) or 1
                        shift = max(-24, min(24, first_pipe - first_key))
                        rank_refs.append(StopRankRefOdf(rank_index=rnum, shift=shift))
            else:
                inline_rank = _parse_rank_section(ini, ssec, stop_num, sname)

            organ.stops.append(StopOdf(
                index=stop_num,
                manual_index=manual.index,
                name=sname,
                default_engaged=default_engaged,
                rank_refs=rank_refs,
                inline_rank=inline_rank,
            ))

    # 6. Couplers referenced by manuals
    for manual in organ.manuals:
        for c_num in manual.coupler_indices:
            csec = f"coupler{c_num:03d}"
            if not ini.has_section(csec):
                continue
            cname = (ini.get(csec, "name") or f"Coupler {c_num}").strip() or f"Coupler {c_num}"
            unison_off = ini.get_bool(csec, "unisonoff", False)
            dest = ini.get_int(csec, "destinationmanual")
            shift = max(-24, min(24, ini.get_int(csec, "destinationkeyshift", 0) or 0))
            default_engaged = ini.get_bool(csec, "defaulttoengaged", False)
            ctype = (ini.get(csec, "couplertype") or "Normal").strip() or "Normal"
            recursive = any(
                ini.get_bool(csec, k, False)
                for k in (
                    "coupletosubsequentunisonintermanualcouplers",
                    "coupletosubsequentupwardintermanualcouplers",
                    "coupletosubsequentdownwardintermanualcouplers",
                    "coupletosubsequentupwardintramanualcouplers",
                    "coupletosubsequentdownwardintramanualcouplers",
                )
            )
            organ.couplers.append(CouplerOdf(
                index=c_num,
                manual_index=manual.index,
                name=cname,
                dest_manual=dest,
                shift=shift,
                unison_off=unison_off,
                default_engaged=default_engaged,
                coupler_type=ctype,
                recursive=recursive,
            ))

    # 7. Tremulants
    num_trems = ini.get_int("organ", "numberoftremulants", 0) or 0
    for t in range(1, num_trems + 1):
        tsec = f"tremulant{t:03d}"
        if not ini.has_section(tsec):
            continue
        tname = (ini.get(tsec, "name") or f"Tremulant {t}").strip() or f"Tremulant {t}"
        ttype = (ini.get(tsec, "tremulanttype") or "Synth").strip() or "Synth"
        period = ini.get_float(tsec, "period", 180.0)
        if period is None:
            period = 180.0
        amp_mod = ini.get_float(tsec, "ampmoddepth", 10.0)
        if amp_mod is None:
            amp_mod = 10.0
        organ.tremulants.append(TremulantOdf(
            index=t,
            name=tname,
            trem_type=ttype,
            period_ms=max(50.0, min(10_000.0, period)),
            amp_mod_depth_pct=max(0.0, min(50.0, amp_mod)),
            default_engaged=ini.get_bool(tsec, "defaulttoengaged", False),
        ))

    # 8. Generals (combinations)
    num_generals = ini.get_int("organ", "numberofgenerals", 0) or 0
    for g in range(1, num_generals + 1):
        gsec = f"general{g:03d}"
        if not ini.has_section(gsec):
            continue
        gname = (ini.get(gsec, "name") or f"General {g}").strip() or f"General {g}"
        g_stops: list[tuple[int, int]] = []
        for k in range(1, (ini.get_int(gsec, "numberofstops", 0) or 0) + 1):
            sm = ini.get_int(gsec, f"stopmanual{k:03d}")
            sn = ini.get_int(gsec, f"stopnumber{k:03d}")
            if sm is not None and sn is not None:
                g_stops.append((sm, sn))
        g_couplers: list[tuple[int, int]] = []
        for k in range(1, (ini.get_int(gsec, "numberofcouplers", 0) or 0) + 1):
            cm = ini.get_int(gsec, f"couplermanual{k:03d}")
            cn = ini.get_int(gsec, f"couplernumber{k:03d}")
            if cm is not None and cn is not None:
                g_couplers.append((cm, cn))
        g_trems: list[int] = []
        for k in range(1, (ini.get_int(gsec, "numberoftremulants", 0) or 0) + 1):
            tn = ini.get_int(gsec, f"tremulantnumber{k:03d}")
            if tn is not None:
                g_trems.append(tn)
        organ.generals.append(GeneralOdf(
            index=g, name=gname, stops=g_stops, couplers=g_couplers, tremulants=g_trems,
        ))

    # 9. Count unconverted sections for non-silent reporting
    for sec in ini.order:
        if sec.startswith("divisional") and sec != "divisionals":
            organ.divisionals_count += 1
        elif sec.startswith("panel") and sec != "panels":
            organ.panels_count += 1
        elif sec.startswith("switch") and sec != "switches":
            organ.switches_count += 1

    return organ
