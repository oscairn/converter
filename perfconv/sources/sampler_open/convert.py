"""General-purpose open sample library (``.sfz``, ``.sf2``, ``.dspreset``) -> ``org.oscairn.sampler`` (``0.15.1``) converter.

Reuses the SFZ, SoundFont 2, and DecentSampler parsers from ``perfconv.sources.yamaha.waves`` and
``perfconv.sources.piano`` without duplicating format parsers, while extending voice mapping for
general-purpose instruments (strings, brass, drums, synths, pads, guitars):
- Key & velocity zones, root key, coarse/fine tune, volume, pan
- Sample start/end and loop points (``loop_mode`` / ``loop_start`` / ``loop_end``, WAV ``smpl`` fallback)
- One-shot / drum playback (``receive_note_off``) and mute/choke groups (``alternate_group``)
- Filter type, cutoff (Hz -> 0..1023), and resonance (0..127)
- AEG (amp) and FEG (filter) envelope times, sustain levels, and filter EG depth
- Safe relative sample path resolution (refuses ``..`` traversal, absolute paths, drive prefixes,
  NUL bytes, and symlink escapes outside the instrument / ``--samples`` root)

Emits ``org.oscairn.sampler 0.15.1`` Sound (``.osound``) + Performance (``.oscairn``) + ``.owf``
waveform(s) + optional ``.osp`` sample packs in a Format 4 ``.olib`` archive.
"""
from dataclasses import dataclass
import hashlib
import math
import os
import re
import struct
import tempfile
import xml.etree.ElementTree as ET

from ... import oscairn, pcm, report
from ..exs24 import convert as exs_convert
from ..grandorgue import odf
from ..piano import dspreset as piano_dspreset
from ..piano import sf2 as piano_sf2
from ..piano import sfz as piano_sfz
from ..yamaha import waves

SAMPLER_PLUGIN_ID = pcm.PLUGIN_ID
SAMPLER_DEFAULT_VERSION = "0.15.6"
MAX_SAMPLE_BYTES = 128 << 20
MAX_ELEMENTS = 73

SUPPORTED_EXTENSIONS = (".sfz", ".sf2", ".dspreset")

# Additional SF2 generator IDs beyond those read by piano_sf2
_GEN_INITIAL_FILTER_FC = 8
_GEN_INITIAL_FILTER_Q = 9
_GEN_MOD_ENV_TO_FILTER_FC = 11
_GEN_ATTACK_MOD_ENV = 26
_GEN_DECAY_MOD_ENV = 28
_GEN_SUSTAIN_MOD_ENV = 29
_GEN_RELEASE_MOD_ENV = 30
_GEN_ATTACK_VOL_ENV = 34
_GEN_DECAY_VOL_ENV = 36
_GEN_SUSTAIN_VOL_ENV = 37

# SFZ fil_type -> org.oscairn.sampler fil_type index
_SFZ_FILTER_MAP = {
    "lpf_1p": 1,   # LowLow (12 dB)
    "lpf_2p": 1,   # LowLow (12 dB)
    "lpf_4p": 0,   # LowPass2 (24 dB)
    "lpf_6p": 0,   # LowPass2 (24 dB)
    "hpf_1p": 7,   # High (12 dB)
    "hpf_2p": 7,   # High (12 dB)
    "hpf_4p": 6,   # HighHigh (24 dB)
    "hpf_6p": 6,   # HighHigh (24 dB)
    "bpf_1p": 11,  # Band1 (12 dB)
    "bpf_2p": 11,  # Band1 (12 dB)
    "bpf_4p": 8,   # Band2 (24 dB)
    "bpf_6p": 8,   # Band2 (24 dB)
    "pkf_2p": 22,  # Peaking (PKG)
    "brf_2p": 22,  # Peaking/Notch approximation
}

# DecentSampler <effect type="..."> -> org.oscairn.sampler fil_type index
_DS_FILTER_MAP = {
    "lowpass_4pl": 0,
    "lowpass": 0,
    "lowpass_2pl": 1,
    "lowpass_1pl": 1,
    "highpass_4pl": 6,
    "highpass": 7,
    "highpass_2pl": 7,
    "highpass_1pl": 7,
    "bandpass": 11,
    "bandpass_2pl": 11,
    "bandpass_4pl": 8,
}


def _clamp(v: float, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(round(v))))


def hz_to_fil_cutoff(hz: float) -> int:
    """Map filter cutoff frequency in Hz (20..20000) to Sampler ``fil_cutoff`` (0..1023) logarithmically."""
    f = max(20.0, min(20000.0, float(hz)))
    t = math.log(f / 20.0) / math.log(20000.0 / 20.0)
    return _clamp(t * 1023.0, 0, 1023)


def seconds_to_env_time(seconds: float) -> int:
    """Map envelope time in seconds (0.001..20.0) to Sampler envelope time (0..127) logarithmically."""
    s = float(seconds)
    if s <= 0.001:
        return 0
    if s >= 20.0:
        return 127
    t = math.log(s / 0.001) / math.log(20.0 / 0.001)
    return _clamp(t * 127.0, 0, 127)


def sf2_timecents_to_seconds(tc: int) -> float:
    """Convert SoundFont 2 timecents (1200 * log2(seconds)) to seconds."""
    if tc <= -12000:
        return 0.001
    return max(0.001, min(60.0, 2.0 ** (tc / 1200.0)))


def sf2_cents_to_hz(cents: int) -> float:
    """Convert SoundFont 2 absolute cents (``initialFilterFc``) to Hz."""
    return 8.176 * (2.0 ** (cents / 1200.0))


def resolve_safe_sample_path(
    root: str | None,
    raw_rel: str,
    *,
    prefix: str = "",
    samples_dir: str | None = None,
) -> str | None:
    """Safely resolve a relative sample path within ``root`` (or ``samples_dir``).

    Refuses ``..`` traversal, absolute paths, drive prefixes, NUL bytes, and symlink escapes
    by raising ``ValueError``. Returns ``None`` if the path is valid but the file does not exist.
    """
    combined = (prefix.replace("\\", "/") + raw_rel.replace("\\", "/")).strip()
    if not combined:
        raise ValueError("empty sample path")
    # Validate path syntax before checking existence even if root is None
    if "\x00" in combined:
        raise ValueError("sample path contains NUL byte")
    if combined.startswith("/") or combined.startswith("//"):
        raise ValueError(f"absolute sample path {combined!r} is refused")
    if len(combined) >= 2 and combined[1] == ":":
        raise ValueError(f"drive-prefixed sample path {combined!r} is refused")
    for seg in combined.split("/"):
        if seg == "..":
            raise ValueError(f"sample path {combined!r} escapes instrument folder")

    roots = [r for r in (root, samples_dir) if r and os.path.isdir(r)]
    for base in roots:
        try:
            return odf.resolve_safe_path(base, combined)
        except FileNotFoundError:
            continue
    return None


def _safe_expand_sfz(path: str, root: str | None = None, defines: dict | None = None, depth: int = 0) -> str:
    """Expand SFZ comments, ``#define``, and ``#include`` while enforcing safe relative paths."""
    if depth > 16:
        raise ValueError(f"{path}: #include nested too deep")
    base_root = root or os.path.dirname(os.path.abspath(path))
    defs = {} if defines is None else defines
    out: list[str] = []
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            line = re.sub(r"//.*", "", line)
            defs.update(piano_sfz._DEFINE.findall(line))
            line = piano_sfz._DEFINE.sub("", line)
            for name in sorted(defs, key=len, reverse=True):
                line = line.replace(name, defs[name])
            parts = piano_sfz._INCLUDE.split(line)
            for i in range(1, len(parts), 2):
                inc_path = odf.resolve_safe_path(base_root, parts[i])
                parts[i] = "\n" + _safe_expand_sfz(inc_path, base_root, defs, depth + 1) + "\n"
            out.append("".join(parts).rstrip("\n") + "\n")
    return "".join(out)


@dataclass
class VoiceParams:
    """Element-level voice parameters for ``org.oscairn.sampler 0.15.1``."""
    one_shot: bool = False
    alternate_group: int = 0       # 0..127
    fil_type: int = 18             # 18 = Thru
    fil_cutoff: int = 1023         # 0..1023
    fil_resonance: int = 0         # 0..127
    ampeg_attack: int = 0          # 0..127
    ampeg_decay1: int = 64         # 0..127
    ampeg_decay1_level: int = 127  # 0..127 (sustain)
    ampeg_release: int = 50        # 0..127
    fileg_attack: int = 0          # 0..127
    fileg_decay1: int = 64         # 0..127
    fileg_decay1_level: int = 255  # 0..255 (128 = 0, 255 = +100%)
    fileg_release: int = 80        # 0..127
    fileg_depth: int = 0           # -64..63

    def signature(self) -> tuple:
        return (
            self.one_shot,
            self.alternate_group,
            self.fil_type,
            self.fil_cutoff,
            self.fil_resonance,
            self.ampeg_attack,
            self.ampeg_decay1,
            self.ampeg_decay1_level,
            self.ampeg_release,
            self.fileg_attack,
            self.fileg_decay1,
            self.fileg_decay1_level,
            self.fileg_release,
            self.fileg_depth,
        )


@dataclass
class SamplerZone:
    """Normalized key/velocity zone ready to pack into ``.owf`` + ``org.oscairn.sampler``."""
    key_low: int
    key_high: int
    vel_low: int
    vel_high: int
    root: int
    transpose: int
    tune_hundredths: int
    level_hundredths: int
    pan_hundredths: int
    loops: bool
    start: int
    end: int
    loop_start: int
    loop_end: int
    sid: str
    voice: VoiceParams


class _OpenSampleStore:
    """Loads, validates, converts to 16-bit if needed, and optionally packs WAV/FLAC/PCM samples."""

    def __init__(self, packs=None):
        self.packs = packs
        self.by_path: dict[str, tuple[str, dict]] = {}
        self.by_pcm_key: dict[tuple, tuple[str, int]] = {}
        self.osp_assets: dict[str, str] = {}
        self.owf_assets: dict[str, bytes] = {}
        self.unpacked_count = 0
        self.pcm_bytes = 0
        self._counted: set[str] = set()
        self._staging = tempfile.TemporaryDirectory()

    def close(self):
        self._staging.cleanup()

    def _record_wav_file(self, wav_path: str, byte_size: int) -> str:
        if self.packs is not None:
            sid, osp_path = self.packs.record(wav_path)
            self.osp_assets[oscairn.SAMPLES + sid + ".osp"] = osp_path
        else:
            h = hashlib.sha256()
            with open(wav_path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            sid = h.hexdigest()
            self.unpacked_count += 1
        if sid not in self._counted:
            self._counted.add(sid)
            self.pcm_bytes += byte_size
        return sid

    def load_file(self, full_path: str) -> tuple[str, dict]:
        if full_path in self.by_path:
            return self.by_path[full_path]
        info = piano_sfz._header(full_path)
        wav_16 = piano_sfz.to_16_bit(full_path, info, self._staging.name)
        byte_size = info["frames"] * info["channels"] * 2
        sid = self._record_wav_file(wav_16, byte_size)
        self.by_path[full_path] = (sid, info)
        return sid, info

    def load_pcm_slice(self, key: tuple, pcm_bytes: bytes, channels: int, rate: int, frames: int) -> str:
        if key in self.by_pcm_key:
            return self.by_pcm_key[key][0]
        tag = hashlib.sha256(struct.pack("<II", channels, rate) + pcm_bytes).hexdigest()
        wav_path = os.path.join(self._staging.name, f"{tag}.wav")
        piano_sf2._write_wav(wav_path, pcm_bytes, channels, rate)
        byte_size = frames * channels * 2
        sid = self._record_wav_file(wav_path, byte_size)
        self.by_pcm_key[key] = (sid, frames)
        return sid

    def load_placeholder(self) -> tuple[str, int, int, int]:
        wav_bytes, frames, root, tune_hundredths = exs_convert._synth_sine_wav()
        sid = hashlib.sha256(wav_bytes).hexdigest()
        return sid, frames, root, tune_hundredths

    def pack_waveform(self, banks: list[tuple]) -> str:
        wid, owf_bytes = pcm.waveform_file(banks)
        if self.packs is not None:
            self.packs.check(wid, owf_bytes)
        self.owf_assets[oscairn.WAVEFORMS + wid + ".owf"] = owf_bytes
        return wid


def _sfz_voice_params(r: dict, mute_groups: set[int]) -> VoiceParams:
    """Extract element-level voice parameters from one SFZ region dict."""
    mode = r.get("loop_mode", "").strip().lower()
    one_shot = mode == "one_shot"

    alt_group = 0
    off_by = int(r["off_by"]) if "off_by" in r and str(r["off_by"]).lstrip("-").isdigit() else 0
    grp_num = int(r["group"]) if "group" in r and str(r["group"]).lstrip("-").isdigit() else 0
    if off_by > 0:
        alt_group = _clamp(off_by, 1, 127)
    elif grp_num > 0 and grp_num in mute_groups:
        alt_group = _clamp(grp_num, 1, 127)

    has_filter = "cutoff" in r or "fil_type" in r or "resonance" in r
    if has_filter:
        ft_raw = r.get("fil_type", "lpf_2p").strip().lower()
        fil_type = _SFZ_FILTER_MAP.get(ft_raw, 1)
        fil_cutoff = hz_to_fil_cutoff(float(r["cutoff"])) if "cutoff" in r else 1023
        res_db = float(r.get("resonance", 0.0))
        fil_resonance = _clamp(max(0.0, min(24.0, res_db)) * 127.0 / 24.0, 0, 127)
    else:
        fil_type, fil_cutoff, fil_resonance = 18, 1023, 0

    ampeg_attack = seconds_to_env_time(float(r["ampeg_attack"])) if "ampeg_attack" in r else 0
    ampeg_decay1 = seconds_to_env_time(float(r["ampeg_decay"])) if "ampeg_decay" in r else 64
    ampeg_decay1_level = _clamp(float(r["ampeg_sustain"]) * 127.0 / 100.0, 0, 127) if "ampeg_sustain" in r else 127
    ampeg_release = seconds_to_env_time(float(r["ampeg_release"])) if "ampeg_release" in r else 50

    has_feg = any(k in r for k in ("fileg_attack", "fileg_decay", "fileg_sustain", "fileg_release", "fileg_depth"))
    if has_feg:
        fileg_attack = seconds_to_env_time(float(r["fileg_attack"])) if "fileg_attack" in r else 0
        fileg_decay1 = seconds_to_env_time(float(r["fileg_decay"])) if "fileg_decay" in r else 64
        sustain_pct = float(r["fileg_sustain"]) if "fileg_sustain" in r else 100.0
        fileg_decay1_level = _clamp(128.0 + max(0.0, min(100.0, sustain_pct)) * 127.0 / 100.0, 0, 255)
        fileg_release = seconds_to_env_time(float(r["fileg_release"])) if "fileg_release" in r else 80
        depth_cents = float(r.get("fileg_depth", 0.0))
        fileg_depth = _clamp(depth_cents * 63.0 / 9600.0, -64, 63)
    else:
        fileg_attack, fileg_decay1, fileg_decay1_level, fileg_release, fileg_depth = 0, 64, 255, 80, 0

    return VoiceParams(
        one_shot=one_shot,
        alternate_group=alt_group,
        fil_type=fil_type,
        fil_cutoff=fil_cutoff,
        fil_resonance=fil_resonance,
        ampeg_attack=ampeg_attack,
        ampeg_decay1=ampeg_decay1,
        ampeg_decay1_level=ampeg_decay1_level,
        ampeg_release=ampeg_release,
        fileg_attack=fileg_attack,
        fileg_decay1=fileg_decay1,
        fileg_decay1_level=fileg_decay1_level,
        fileg_release=fileg_release,
        fileg_depth=fileg_depth,
    )


def _extract_sfz_zones(
    path: str,
    store: _OpenSampleStore,
    *,
    samples_dir: str | None = None,
) -> tuple[str, list[SamplerZone], list[str], int, int]:
    """Parse an SFZ file into normalized :class:`SamplerZone` entries."""
    root = os.path.dirname(os.path.abspath(path))
    text = _safe_expand_sfz(path, root=root)
    control, raw_regions = waves.parse_sfz(text)

    shift = int(control.get("note_offset", 0)) + 12 * int(control.get("octave_offset", 0))
    prefix = control.get("default_path", "")
    warnings: list[str] = []

    # Normalize aliases and discover mute groups (any group referenced by off_by)
    regions = [{piano_sfz.ALIASES.get(k, k): v for k, v in r.items()} for r in raw_regions]
    mute_groups: set[int] = set()
    for r in regions:
        if "off_by" in r and str(r["off_by"]).lstrip("-").isdigit():
            val = int(r["off_by"])
            if val > 0:
                mute_groups.add(val)

    zones: list[SamplerZone] = []
    resolved_count = 0
    missing_count = 0
    skipped_release = 0

    for r in regions:
        sample_ref = r.get("sample", "").strip()
        if not sample_ref or sample_ref.startswith("*"):
            continue
        trigger = r.get("trigger", "attack").strip().lower()
        if trigger.startswith("release"):
            skipped_release += 1
            continue
        if trigger != "attack":
            continue

        lo_key = piano_sfz.key_number(r.get("lokey", r.get("key", "0")), shift)
        hi_key = piano_sfz.key_number(r.get("hikey", r.get("key", "127")), shift)
        lo_key, hi_key = max(0, lo_key), min(127, hi_key)
        lo_vel = max(1, int(r.get("lovel", 1)))
        hi_vel = min(127, int(r.get("hivel", 127)))
        if lo_key > hi_key or lo_vel > hi_vel:
            continue

        try:
            resolved_path = resolve_safe_sample_path(root, sample_ref, prefix=prefix, samples_dir=samples_dir)
        except ValueError as exc:
            warnings.append(f"SFZ sample {sample_ref!r}: {exc}")
            continue

        voice = _sfz_voice_params(r, mute_groups)
        vol_db = max(-144.0, min(48.0, float(r.get("volume", 0.0))))
        pan_pct = max(-100.0, min(100.0, float(r.get("pan", 0.0))))
        transpose = _clamp(int(r.get("transpose", 0)), -127, 127)
        tune_c = float(r.get("tune", 0.0))
        root_raw = r.get("pitch_keycenter", r.get("key", "60"))

        if resolved_path is not None:
            try:
                sid, info = store.load_file(resolved_path)
            except (OSError, ValueError) as exc:
                warnings.append(f"SFZ sample {sample_ref!r}: {exc}")
                continue
            frames = info["frames"]
            start = max(0, min(int(r.get("offset", 0)), max(0, frames - 1)))
            end = int(r["end"]) + 1 if "end" in r else 0
            end = 0 if (end <= start or end >= frames) else end
            eff_end = end or frames

            mode = r.get("loop_mode", "").strip().lower()
            wav_loop = info["loop"]
            if mode in ("loop_continuous", "loop_sustain"):
                loops = True
            elif mode in ("no_loop", "one_shot"):
                loops = False
            else:
                loops = wav_loop is not None

            if loops:
                def_ls, def_le = wav_loop if wav_loop else (start, eff_end - 1)
                ls = int(r.get("loop_start", def_ls))
                le = min(int(r.get("loop_end", def_le)) + 1, eff_end)
                if not (start <= ls < le <= eff_end):
                    loops, ls, le = False, 0, 0
            else:
                ls, le = 0, 0

            root_key = info["root"] if root_raw == "sample" else piano_sfz.key_number(root_raw, shift)
            root_key = _clamp(root_key, 0, 127)
            resolved_count += 1
        else:
            missing_count += 1
            sid, frames, ph_root, ph_tune = store.load_placeholder()
            start, end, loops, ls, le = 0, 0, False, 0, 0
            root_key = ph_root
            tune_c = ph_tune / 100.0 + tune_c

        zones.append(SamplerZone(
            key_low=lo_key,
            key_high=hi_key,
            vel_low=lo_vel,
            vel_high=hi_vel,
            root=root_key,
            transpose=transpose,
            tune_hundredths=_clamp(tune_c * 100.0, -1200000, 1200000),
            level_hundredths=_clamp(vol_db * 100.0, -14400, 4800),
            pan_hundredths=_clamp(pan_pct * 100.0, -10000, 10000),
            loops=loops,
            start=start,
            end=end,
            loop_start=ls,
            loop_end=le,
            sid=sid,
            voice=voice,
        ))

    if skipped_release:
        warnings.append(f"{skipped_release} release-triggered SFZ region(s) skipped")
    name = os.path.splitext(os.path.basename(path))[0]
    return name, zones, warnings, resolved_count, missing_count


def _sf2_voice_params(inst_gens: dict, preset_gens: dict, *, is_drum_bank: bool, loops: bool) -> VoiceParams:
    """Extract element-level voice parameters from combined SF2 instrument + preset generators."""
    def _gen(op: int, default: int, *, inst_only: bool = False) -> int:
        if inst_only:
            return piano_sf2._s16(inst_gens[op]) if op in inst_gens else default
        iv = piano_sf2._s16(inst_gens[op]) if op in inst_gens else default
        pv = piano_sf2._s16(preset_gens[op]) if op in preset_gens else 0
        return iv + pv

    excl = _gen(piano_sf2.GEN_EXCLUSIVE_CLASS, 0, inst_only=True)
    alt_group = _clamp(excl, 0, 127) if excl > 0 else 0
    one_shot = is_drum_bank and not loops

    has_fc = _GEN_INITIAL_FILTER_FC in inst_gens or _GEN_INITIAL_FILTER_FC in preset_gens
    has_q = _GEN_INITIAL_FILTER_Q in inst_gens or _GEN_INITIAL_FILTER_Q in preset_gens
    fc_cents = _gen(_GEN_INITIAL_FILTER_FC, 13500)
    q_cb = _gen(_GEN_INITIAL_FILTER_Q, 0)
    if (has_fc and fc_cents < 13500) or (has_q and q_cb > 0):
        fil_type = 1  # SF2 2-pole resonant low-pass -> LowLow (12 dB)
        fil_cutoff = hz_to_fil_cutoff(sf2_cents_to_hz(fc_cents))
        fil_resonance = _clamp(max(0, q_cb) * 127.0 / 240.0, 0, 127)
    else:
        fil_type, fil_cutoff, fil_resonance = 18, 1023, 0

    ampeg_attack = seconds_to_env_time(sf2_timecents_to_seconds(_gen(_GEN_ATTACK_VOL_ENV, -12000)))
    ampeg_decay1 = seconds_to_env_time(sf2_timecents_to_seconds(_gen(_GEN_DECAY_VOL_ENV, -12000)))
    sus_cb = max(0, min(1440, _gen(_GEN_SUSTAIN_VOL_ENV, 0)))
    # SF2 sustainVolEnv is centibels of attenuation (0 = full sustain, 1440 = -144 dB)
    sus_lin = 10.0 ** (-sus_cb / 200.0) if sus_cb < 1440 else 0.0
    ampeg_decay1_level = _clamp(sus_lin * 127.0, 0, 127)
    ampeg_release = seconds_to_env_time(sf2_timecents_to_seconds(_gen(piano_sf2.GEN_RELEASE_VOL_ENV, -12000)))

    mod_to_fc = _gen(_GEN_MOD_ENV_TO_FILTER_FC, 0)
    if mod_to_fc != 0:
        fileg_attack = seconds_to_env_time(sf2_timecents_to_seconds(_gen(_GEN_ATTACK_MOD_ENV, -12000)))
        fileg_decay1 = seconds_to_env_time(sf2_timecents_to_seconds(_gen(_GEN_DECAY_MOD_ENV, -12000)))
        msus = max(0, min(1000, _gen(_GEN_SUSTAIN_MOD_ENV, 0)))  # 0.1% decrease
        fileg_decay1_level = _clamp(128.0 + (1000 - msus) * 127.0 / 1000.0, 0, 255)
        fileg_release = seconds_to_env_time(sf2_timecents_to_seconds(_gen(_GEN_RELEASE_MOD_ENV, -12000)))
        fileg_depth = _clamp(mod_to_fc * 63.0 / 9600.0, -64, 63)
    else:
        fileg_attack, fileg_decay1, fileg_decay1_level, fileg_release, fileg_depth = 0, 64, 255, 80, 0

    return VoiceParams(
        one_shot=one_shot,
        alternate_group=alt_group,
        fil_type=fil_type,
        fil_cutoff=fil_cutoff,
        fil_resonance=fil_resonance,
        ampeg_attack=ampeg_attack,
        ampeg_decay1=ampeg_decay1,
        ampeg_decay1_level=ampeg_decay1_level,
        ampeg_release=ampeg_release,
        fileg_attack=fileg_attack,
        fileg_decay1=fileg_decay1,
        fileg_decay1_level=fileg_decay1_level,
        fileg_release=fileg_release,
        fileg_depth=fileg_depth,
    )


def _extract_sf2_zones(
    path: str,
    store: _OpenSampleStore,
    *,
    preset: str | None = None,
) -> tuple[str, list[SamplerZone], list[str], int, int]:
    """Parse one SoundFont 2 preset into normalized :class:`SamplerZone` entries."""
    sf2 = piano_sf2.parse_sf2(path)
    chosen = piano_sf2.select_preset(sf2, preset)
    smpl_offset, smpl_size = sf2["smpl"]
    smpl_frames = smpl_size // 2
    is_drum_bank = chosen["bank"] == 128

    pzones = piano_sf2._expand_bags(chosen["bag_lo"], chosen["bag_hi"], sf2["pbag"], sf2["pgen"], piano_sf2.GEN_INSTRUMENT)
    warnings: list[str] = []
    zones: list[SamplerZone] = []
    rom_skipped = 0

    with open(path, "rb") as f:
        for preset_gens, inst_idx in pzones:
            if not (0 <= inst_idx < len(sf2["insts"])):
                continue
            inst = sf2["insts"][inst_idx]
            izones = piano_sf2._expand_bags(inst["bag_lo"], inst["bag_hi"], sf2["ibag"], sf2["igen"], piano_sf2.GEN_SAMPLE_ID)
            raw_entries = []
            for inst_gens, sample_idx in izones:
                if not (0 <= sample_idx < len(sf2["shdrs"])):
                    continue
                shdr = sf2["shdrs"][sample_idx]
                z, why = piano_sf2._combine_zone(inst_gens, preset_gens, shdr, smpl_frames)
                if why:
                    if why == "ROM sample":
                        rom_skipped += 1
                    continue
                voice = _sf2_voice_params(inst_gens, preset_gens, is_drum_bank=is_drum_bank, loops=z["loops"])
                raw_entries.append((z, voice))

            # Pair stereo-linked samples within this instrument
            consumed: set[int] = set()
            for i, (z, voice) in enumerate(raw_entries):
                if i in consumed:
                    continue
                consumed.add(i)
                left_z, right_z = z, None
                if z["shdr_type"] & piano_sf2.SAMPLE_LEFT:
                    for j, (cand, _) in enumerate(raw_entries):
                        if (j not in consumed and (cand["shdr_type"] & piano_sf2.SAMPLE_RIGHT)
                                and cand["shdr_index"] == z["shdr_link"]
                                and cand["keys"] == z["keys"] and cand["vels"] == z["vels"]
                                and cand["rate"] == z["rate"]):
                            consumed.add(j)
                            right_z = cand
                            break
                elif z["shdr_type"] & piano_sf2.SAMPLE_RIGHT:
                    for j, (cand, _) in enumerate(raw_entries):
                        if (j not in consumed and (cand["shdr_type"] & piano_sf2.SAMPLE_LEFT)
                                and z["shdr_index"] == cand["shdr_link"]
                                and cand["keys"] == z["keys"] and cand["vels"] == z["vels"]
                                and cand["rate"] == z["rate"]):
                            consumed.add(j)
                            left_z, right_z = cand, z
                            break

                if right_z is not None:
                    nframes = min(left_z["s_end"] - left_z["s_start"], right_z["s_end"] - right_z["s_start"])
                    loops, ls, le = left_z["loops"], left_z["ls"], left_z["le"]
                    if loops and le > nframes:
                        le = nframes
                        if ls >= le:
                            loops, ls, le = False, 0, 0
                    channels = 2
                    slc = (left_z["s_start"], left_z["s_start"] + nframes, right_z["s_start"], right_z["s_start"] + nframes)
                    atten_db = (left_z["atten_db"] + right_z["atten_db"]) / 2.0
                    pan_pct = (left_z["pan"] + right_z["pan"]) / 2.0
                else:
                    channels = 1
                    slc = (left_z["s_start"], left_z["s_end"])
                    loops, ls, le = left_z["loops"], left_z["ls"], left_z["le"]
                    atten_db = left_z["atten_db"]
                    pan_pct = left_z["pan"]

                rec = {"channels": channels, "slice": slc}
                pcm_bytes, frames = piano_sf2._read_slice_pcm(f, smpl_offset, rec)
                pcm_key = (channels, left_z["rate"], slc)
                sid = store.load_pcm_slice(pcm_key, pcm_bytes, channels, left_z["rate"], frames)

                zones.append(SamplerZone(
                    key_low=left_z["keys"][0],
                    key_high=left_z["keys"][1],
                    vel_low=left_z["vels"][0],
                    vel_high=left_z["vels"][1],
                    root=_clamp(left_z["root"], 0, 127),
                    transpose=_clamp(left_z["coarse"], -127, 127),
                    tune_hundredths=_clamp(left_z["fine"] * 100.0, -1200000, 1200000),
                    level_hundredths=_clamp(atten_db * 100.0, -14400, 4800),
                    pan_hundredths=_clamp(pan_pct * 100.0, -10000, 10000),
                    loops=loops,
                    start=0,
                    end=0,
                    loop_start=ls if loops else 0,
                    loop_end=le if loops else 0,
                    sid=sid,
                    voice=voice,
                ))

    if rom_skipped:
        warnings.append(f"{rom_skipped} ROM sample zone(s) skipped")
    name = chosen["name"] or sf2["name"] or os.path.splitext(os.path.basename(path))[0]
    return name, zones, warnings, len(zones), 0


def _parse_dspreset_global_filter(text: str) -> tuple[int, int, int]:
    """Extract optional global ``<effects><effect type="lowpass*">`` filter settings from DecentSampler XML."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return 18, 1023, 0
    for fx_container in root.findall("effects"):
        for eff in fx_container.findall("effect"):
            etype = eff.attrib.get("type", "").strip().lower()
            if etype in _DS_FILTER_MAP:
                ft = _DS_FILTER_MAP[etype]
                freq = float(eff.attrib.get("frequency", "20000"))
                cutoff = hz_to_fil_cutoff(freq)
                res_raw = float(eff.attrib.get("resonance", "0.7"))
                # DecentSampler resonance is typically Q (0.7..10.0)
                res_norm = max(0.0, min(1.0, (res_raw - 0.7) / 9.3)) if res_raw >= 0.7 else 0.0
                return ft, cutoff, _clamp(res_norm * 127.0, 0, 127)
    return 18, 1023, 0


def _extract_dspreset_zones(
    path: str,
    store: _OpenSampleStore,
    *,
    samples_dir: str | None = None,
) -> tuple[str, list[SamplerZone], list[str], int, int]:
    """Parse a DecentSampler ``.dspreset`` file into normalized :class:`SamplerZone` entries."""
    root = os.path.dirname(os.path.abspath(path))
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        text = f.read()

    raw_regions = piano_dspreset.parse_dspreset(text)
    global_fil = _parse_dspreset_global_filter(text)
    warnings: list[str] = []

    # Discover tag-based mute/choke groups (silencedByTags / tags)
    choke_tag_ids: dict[str, int] = {}
    for r in raw_regions:
        for raw_tag in r.get("silencedByTags", "").split(","):
            t = raw_tag.strip()
            if t and t not in choke_tag_ids:
                choke_tag_ids[t] = min(127, len(choke_tag_ids) + 1)

    zones: list[SamplerZone] = []
    resolved_count = 0
    missing_count = 0
    skipped_release = 0

    for r in raw_regions:
        if "enabled" in r and not piano_dspreset._parse_bool(r["enabled"]):
            continue
        sample_ref = r.get("path", "").strip()
        if not sample_ref:
            continue
        trigger = r.get("trigger", "attack").strip().lower()
        if trigger.startswith("release"):
            skipped_release += 1
            continue
        if trigger != "attack":
            continue

        lo_key = max(0, piano_sfz.key_number(r.get("loNote", "0")))
        hi_key = min(127, piano_sfz.key_number(r.get("hiNote", "127")))
        lo_vel = max(1, int(r.get("loVel", 1)))
        hi_vel = min(127, int(r.get("hiVel", 127)))
        if lo_key > hi_key or lo_vel > hi_vel:
            continue

        try:
            resolved_path = resolve_safe_sample_path(root, sample_ref, samples_dir=samples_dir)
        except ValueError as exc:
            warnings.append(f"DecentSampler sample {sample_ref!r}: {exc}")
            continue

        # Mute group via silencedByTags or tags
        alt_group = 0
        for field_name in ("silencedByTags", "tags"):
            for raw_tag in r.get(field_name, "").split(","):
                t = raw_tag.strip()
                if t in choke_tag_ids:
                    alt_group = choke_tag_ids[t]
                    break
            if alt_group:
                break

        one_shot = piano_dspreset._parse_bool(r["oneShot"]) if "oneShot" in r else False

        fil_type, fil_cutoff, fil_resonance = global_fil
        if "cutoff" in r:
            fil_type = 1 if fil_type == 18 else fil_type
            fil_cutoff = hz_to_fil_cutoff(float(r["cutoff"]))
        if "resonance" in r:
            res_raw = float(r["resonance"])
            res_norm = max(0.0, min(1.0, (res_raw - 0.7) / 9.3)) if res_raw >= 0.7 else max(0.0, min(1.0, res_raw))
            fil_resonance = _clamp(res_norm * 127.0, 0, 127)

        ampeg_attack = seconds_to_env_time(float(r["attack"])) if "attack" in r else 0
        ampeg_decay1 = seconds_to_env_time(float(r["decay"])) if "decay" in r else 64
        if "sustain" in r:
            sus_val = float(r["sustain"])
            if sus_val > 1.0:
                sus_val /= 100.0
            ampeg_decay1_level = _clamp(max(0.0, min(1.0, sus_val)) * 127.0, 0, 127)
        else:
            ampeg_decay1_level = 127
        ampeg_release = seconds_to_env_time(float(r["release"])) if "release" in r else 50

        voice = VoiceParams(
            one_shot=one_shot,
            alternate_group=alt_group,
            fil_type=fil_type,
            fil_cutoff=fil_cutoff,
            fil_resonance=fil_resonance,
            ampeg_attack=ampeg_attack,
            ampeg_decay1=ampeg_decay1,
            ampeg_decay1_level=ampeg_decay1_level,
            ampeg_release=ampeg_release,
        )

        vol_db = max(-144.0, min(48.0, float(r.get("_volume_db", 0.0))))
        pan_pct = max(-100.0, min(100.0, float(r.get("pan", 0.0))))
        st = float(r.get("_tuning_st", 0.0))
        transpose = _clamp(round(st), -127, 127)
        tune_hundredths = _clamp((st - transpose) * 10000.0, -1200000, 1200000)

        if resolved_path is not None:
            try:
                sid, info = store.load_file(resolved_path)
            except (OSError, ValueError) as exc:
                warnings.append(f"DecentSampler sample {sample_ref!r}: {exc}")
                continue
            frames = info["frames"]
            start = max(0, min(int(r.get("start", 0)), max(0, frames - 1)))
            end = int(r["end"]) if "end" in r else 0
            end = 0 if (end <= start or end >= frames) else end
            eff_end = end or frames

            loop_attr = r.get("loopEnabled")
            wav_loop = info["loop"]
            loops = piano_dspreset._parse_bool(loop_attr) if loop_attr is not None else (wav_loop is not None)
            if loops:
                def_ls = wav_loop[0] if wav_loop else start
                def_le = (wav_loop[1] + 1) if wav_loop else eff_end
                ls = int(r["loopStart"]) if "loopStart" in r else def_ls
                le = min(int(r["loopEnd"]) if "loopEnd" in r else def_le, eff_end)
                if not (start <= ls < le <= eff_end):
                    loops, ls, le = False, 0, 0
            else:
                ls, le = 0, 0

            if "rootNote" in r:
                root_key = piano_sfz.key_number(r["rootNote"])
            elif lo_key == hi_key:
                root_key = lo_key
            else:
                root_key = info["root"]
            root_key = _clamp(root_key, 0, 127)
            resolved_count += 1
        else:
            missing_count += 1
            sid, frames, ph_root, ph_tune = store.load_placeholder()
            start, end, loops, ls, le = 0, 0, False, 0, 0
            root_key = ph_root
            tune_hundredths = _clamp(ph_tune + tune_hundredths, -1200000, 1200000)

        zones.append(SamplerZone(
            key_low=lo_key,
            key_high=hi_key,
            vel_low=lo_vel,
            vel_high=hi_vel,
            root=root_key,
            transpose=transpose,
            tune_hundredths=tune_hundredths,
            level_hundredths=_clamp(vol_db * 100.0, -14400, 4800),
            pan_hundredths=_clamp(pan_pct * 100.0, -10000, 10000),
            loops=loops,
            start=start,
            end=end,
            loop_start=ls,
            loop_end=le,
            sid=sid,
            voice=voice,
        ))

    if skipped_release:
        warnings.append(f"{skipped_release} release-triggered DecentSampler region(s) skipped")
    name = os.path.splitext(os.path.basename(path))[0]
    return name, zones, warnings, resolved_count, missing_count


def _zone_to_bank(z: SamplerZone) -> tuple:
    return (
        z.key_low,
        z.key_high,
        z.vel_low,
        z.vel_high,
        z.root,
        z.transpose,
        int(z.loops),
        bytes.fromhex(z.sid),
        z.tune_hundredths,
        z.level_hundredths,
        z.pan_hundredths,
        z.start,
        z.end,
        z.loop_start if z.loops else 0,
        z.loop_end if z.loops else 0,
    )


def _group_zones_into_elements(zones: list[SamplerZone]) -> list[tuple[VoiceParams, list[SamplerZone]]]:
    """Group zones by voice signature, splitting duplicate (key, vel) layers into separate elements."""
    buckets: dict[tuple, list[list[SamplerZone]]] = {}
    voices: dict[tuple, VoiceParams] = {}
    for z in zones:
        sig = z.voice.signature()
        voices.setdefault(sig, z.voice)
        layers = buckets.setdefault(sig, [])
        kv = (z.key_low, z.key_high, z.vel_low, z.vel_high)
        placed = False
        for layer in layers:
            if not any((ez.key_low, ez.key_high, ez.vel_low, ez.vel_high) == kv for ez in layer):
                layer.append(z)
                placed = True
                break
        if not placed:
            layers.append([z])

    grouped: list[tuple[VoiceParams, list[SamplerZone]]] = []
    for sig, layers in buckets.items():
        v = voices[sig]
        for layer in layers:
            grouped.append((v, layer))
    return grouped


def convert_sample_lib(
    data: bytes,
    path: str,
    plugins,
    *,
    packs=None,
    samples_dir: str | None = None,
    preset: str | None = None,
    name_override: str | None = None,
):
    """Convert one ``.sfz``, ``.sf2``, or ``.dspreset`` file into ``org.oscairn.sampler 0.15.1``."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"unsupported sample library format {ext!r} (expected .sfz, .sf2, or .dspreset)")
    if ext != ".sf2" and preset is not None:
        raise ValueError("--preset is only used with .sf2 files")

    format_label = {".sfz": "SFZ", ".sf2": "SF2", ".dspreset": "DecentSampler"}[ext]
    store = _OpenSampleStore(packs=packs)
    try:
        if ext == ".sfz":
            inst_name, zones, warnings, resolved_count, missing_count = _extract_sfz_zones(
                path, store, samples_dir=samples_dir,
            )
        elif ext == ".sf2":
            inst_name, zones, warnings, resolved_count, missing_count = _extract_sf2_zones(
                path, store, preset=preset,
            )
        else:
            inst_name, zones, warnings, resolved_count, missing_count = _extract_dspreset_zones(
                path, store, samples_dir=samples_dir,
            )

        if name_override:
            inst_name = name_override
        if not zones:
            raise ValueError(f"{format_label} instrument {inst_name!r} has no playable attack zones")

        sampler_version = plugins.version(SAMPLER_PLUGIN_ID)
        if pcm._version(sampler_version) < pcm.V0_15_0_FROM:
            sampler_version = SAMPLER_DEFAULT_VERSION
        pooled = plugins.pooled(SAMPLER_PLUGIN_ID)

        part_params: dict[str, int] = {
            "bend_up": 2,
            "bend_down": -2,
            "portamento": 0,
            "detune": 0,
        }
        for k in range(1, 9):
            part_params[f"knob{k}"] = 512

        grouped = _group_zones_into_elements(zones)
        elements: list[dict[str, int]] = []
        used_wids: list[str] = []

        for el_num, (voice, zlist) in enumerate(grouped, 1):
            if el_num > MAX_ELEMENTS:
                warnings.append(f"truncated at {MAX_ELEMENTS} elements ({len(grouped) - MAX_ELEMENTS} layer(s) omitted)")
                break
            banks = [_zone_to_bank(z) for z in zlist]
            wid = store.pack_waveform(banks)
            if wid not in used_wids:
                used_wids.append(wid)
            wf_num = used_wids.index(wid) + 1

            klo = min(z.key_low for z in zlist)
            khi = max(z.key_high for z in zlist)
            vlo = min(z.vel_low for z in zlist)
            vhi = max(z.vel_high for z in zlist)

            elements.append({
                "element_number": el_num,
                "waveform": wf_num,
                "key_lo": klo,
                "key_hi": khi,
                "vel_lo": vlo,
                "vel_hi": vhi,
                "coarse": 0,
                "fine": 0,
                "amp_level": 100,
                "amp_pan": 64,
                "receive_note_off": 0 if voice.one_shot else 1,
                "alternate_group": voice.alternate_group,
                "fil_type": voice.fil_type,
                "fil_cutoff": voice.fil_cutoff,
                "fil_resonance": voice.fil_resonance,
                "fileg_attack": voice.fileg_attack,
                "fileg_decay1": voice.fileg_decay1,
                "fileg_decay1_level": voice.fileg_decay1_level,
                "fileg_release": voice.fileg_release,
                "fileg_depth": voice.fileg_depth,
                "ampeg_attack": voice.ampeg_attack,
                "ampeg_decay1": voice.ampeg_decay1,
                "ampeg_decay1_level": voice.ampeg_decay1_level,
                "ampeg_release": voice.ampeg_release,
            })

        if missing_count:
            warnings.append(
                f"{missing_count} zone sample(s) not found on disk; bridged with neutral waveform "
                f"(pass --samples DIR if audio files are in another folder)"
            )
        if store.unpacked_count:
            warnings.append(
                f"{store.unpacked_count} unique sample(s) referenced without --samplepack; "
                f"pass --samplepack to embed .osp sample packs"
            )
        if store.pcm_bytes > MAX_SAMPLE_BYTES:
            warnings.append(
                f"uncompressed samples ({store.pcm_bytes / (1024 * 1024):.1f} MiB) exceed "
                f"{MAX_SAMPLE_BYTES >> 20} MiB device budget"
            )

        snd = {
            "part": part_params,
            "elements": elements,
            "regions": [],
            "waveform_ids": used_wids,
        }
        snd["blob"] = pcm.blob(snd, [], version=sampler_version)
        state_bytes = exs_convert._sampler_state_bytes(snd, inst_name, sampler_version, pooled)

        onode = oscairn.node(
            "node-1",
            inst_name,
            SAMPLER_PLUGIN_ID,
            sampler_version,
            plugins.hint(SAMPLER_PLUGIN_ID),
            outputs=plugins.outputs.get(SAMPLER_PLUGIN_ID),
        )
        states = {
            "node-1": oscairn.NodeState(SAMPLER_PLUGIN_ID, state_bytes, pool=pooled, name=inst_name),
        }

        desc = f"Converted from {format_label} ({len(zones)} zone(s), {len(elements)} element(s))"
        tags = [format_label, "Sampler"]
        sid = oscairn.stable_id("sample-lib-sound", os.path.abspath(path), inst_name)
        sdoc = oscairn.sound_doc(oscairn.info(sid, inst_name, desc, tags), onode)

        parts = [oscairn.part(1, inst_name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
        wires = oscairn.part_wires(parts, [onode])
        pid = oscairn.stable_id("sample-lib-perf", os.path.abspath(path), inst_name)
        pdoc = oscairn.performance_doc(oscairn.info(pid, inst_name, desc, tags), 120.0, [onode], wires, parts)

        assets: dict[str, bytes | str] = {}
        assets.update(store.osp_assets)
        assets.update(store.owf_assets)

        rep = report.Report(path, inst_name)
        part_rep = rep.part(0, inst_name, format_label)
        part_rep["target"] = SAMPLER_PLUGIN_ID
        report.add(part_rep, report.CONVERTED, format_label, "Zones", f"{len(zones)} zone(s), {len(elements)} element(s)")
        report.add(part_rep, report.CONVERTED, format_label, "Samples", f"{resolved_count} resolved, {missing_count} bridged")
        for w in warnings:
            report.add(part_rep, report.APPROXIMATED, format_label, "Instrument", w)

        return rep, (pdoc, states), [(sdoc, states)], assets
    finally:
        store.close()
