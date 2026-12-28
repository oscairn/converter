"""Roland ZEN-Core Tone & Scene -> Oscairn Sampler / Effects Sound & Performance converter.

Converts parsed :class:`zencore.SvzBank` objects into real Oscairn Format 9 Sounds
(``.osound``), Format 14 Performances (``.oscairn``), and canonical ``.osp`` / ``.owf``
sample/waveform assets suitable for Format 4 ``.olib`` archives.

Architecture:
- Each ZEN-Core 4-partial Tone maps 1:1 to an ``org.oscairn.sampler`` Sound (``OSMP`` v1)
  plus an optional ``org.oscairn.effects.*`` MFX node in its chain.
- When targeting ``org.oscairn.sampler >= 0.15.0`` (Milestone 1C):
  - VA (Saw/Square/PWM/Triangle/Sine), SuperSAW, and White/Pink Noise partials emit native
    ``osc_type`` / ``osc_pw`` / ``osc_detune`` / ``osc_mix`` parameters instead of
    single-cycle VA bridge samples.
  - Paired-element structures emit native ``pair01_structure`` / ``pair01_depth`` and
    ``pair23_structure`` / ``pair23_depth`` for Sync/PCM-Sync, Ring, XMOD, and Booster.
  - Roland TVF modes emit native ``fil_type`` values (22 ``PKG``, 23 ``LPF2``, 24 ``LPF3``).
  - Second per-partial LFO (``elfo2_*``) and independent per-partial 16-step LFO
    (``estep_*``) are emitted natively.
  - Sounds reference ``org.oscairn.sampler.model:org.oscairn.sampler.roland-zencore``
    (from ``org.oscairn.sampler.roland``) so Sampler's responsive Elements widget displays
    ``Partials 1-4``.
- When targeting ``org.oscairn.sampler < 0.15.0`` (Milestone 1B fallback), basic VA and
  Noise partials bridge via compact band-limited single-cycle waveforms and Milestone 1C
  features are tracked in ``zencore_blocked``.
"""
import base64
import hashlib
import io
import math
import os
import re
import struct
import tempfile
import wave

from ... import oscairn, pcm, report
from . import (
    abm as roland_abm,
    calibration,
    drums as roland_drums,
    keys as roland_keys,
    mfx as roland_mfx,
    sn_acoustic as roland_sna,
    svz,
    vtw as roland_vtw,
    zencore,
)

# Single-cycle VA bridge waveform parameters (256 frames at 44100 Hz -> 172.265625 Hz)
_VA_SR = 44100
_VA_CYCLE = 256
_VA_FREQ = _VA_SR / _VA_CYCLE
_VA_MIDI_FLOAT = 69.0 + 12.0 * math.log2(_VA_FREQ / 440.0)
_VA_ROOT_KEY = int(round(_VA_MIDI_FLOAT))  # 53 (F3)
_VA_TUNE_HUNDREDTHS = int(round((_VA_MIDI_FLOAT - _VA_ROOT_KEY) * 10000.0))  # ~-2377

# Matrix Control source ID -> Sampler boxN_src (0-4, 6-21)
_MATRIX_TO_BOX_SRC = {
    1: 1,   # Modulation (CC1) -> Mod Wheel
    2: 7,   # Breath (CC2) -> Breath
    3: 4,   # Foot (CC4) -> Foot Controller 2
    4: 0,   # Pitch Bend -> Pitch Bend
    5: 2,   # Aftertouch -> Channel Pressure
    13: 3,  # Expression (CC11) -> Foot Controller 1
}

# Matrix Control source ID -> Oscairn physical control assignment (for Performance controls / MFX Ctrl)
_MATRIX_TO_PHYSICAL = {
    1: ("wheel:2", "Mod Wheel", 0.0),
    2: ("breath:1", "Breath", 0.0),
    3: ("pedal:2", "Foot Controller", 0.0),
    4: ("wheel:1", "Pitch Bend", 0.5),
    5: ("aftertouch:1", "Aftertouch", 0.0),
    13: ("pedal:1", "Expression", 1.0),
}

# Matrix Control dest ID -> Sampler boxN_dst
_MATRIX_TO_BOX_DST = {
    1: 54,  # Pitch -> PartPitch
    2: 85,  # Cutoff -> Cutoff
    3: 86,  # Resonance -> Resonance
    4: 60,  # Level -> Level
    5: 61,  # Pan -> Pan
    6: 64,  # LFO1 Pitch Depth -> ElfoPitch
    7: 66,  # LFO1 TVF Depth -> ElfoFilter
    8: 65,  # LFO1 TVA Depth -> ElfoAmp
    9: 63,  # LFO1 Rate -> ElfoSpeed
}

# TVF (filter_type, slope) -> Sampler fil_type index (sample-voice/src/plan.rs)
_TVF_TO_FIL_TYPE = {
    ("OFF", "-12dB"): 18,
    ("OFF", "-24dB"): 18,
    ("LPF", "-24dB"): 0,   # LowPass2
    ("LPF", "-12dB"): 1,   # LowLow
    ("BPF", "-24dB"): 8,   # Band2
    ("BPF", "-12dB"): 11,  # Band1
    ("HPF", "-24dB"): 6,   # HighHigh
    ("HPF", "-12dB"): 7,   # High
    ("LPF2", "-12dB"): 1,  # approximated (flagged for Milestone 1C on sampler < 0.15.0)
    ("LPF2", "-24dB"): 0,
    ("LPF3", "-12dB"): 0,
    ("LPF3", "-24dB"): 0,
    ("PKG", "-12dB"): 18,  # Thru fallback (flagged for Milestone 1C on sampler < 0.15.0)
    ("PKG", "-24dB"): 18,
}

# Native Roland TVF filter modes in org.oscairn.sampler >= 0.15.0
_TVF_TO_FIL_TYPE_1C = {
    **_TVF_TO_FIL_TYPE,
    ("PKG", "-12dB"): 22,
    ("PKG", "-24dB"): 22,
    ("LPF2", "-12dB"): 23,
    ("LPF2", "-24dB"): 23,
    ("LPF3", "-12dB"): 24,
    ("LPF3", "-24dB"): 24,
}

# Paired-element structure name -> Sampler pair01_structure / pair23_structure (>= 0.15.0)
_PAIR_STRUCT_TO_ID = {
    "Normal": 0,
    "Sync": 1,
    "Ring": 2,
    "XMOD": 3,
    "Booster": 4,
}

# LFO1 waveform -> Sampler elfo_wave (0=Saw, 1=Tri/Sin, 2=Sqr)
_LFO_WAVE_TO_ELFO = {
    "SAW-UP": 0,
    "SAW-DW": 0,
    "TRI": 1,
    "SIN": 1,
    "SQR": 2,
    "TRP": 1,
    "S&H": 2,
    "RND": 1,
    "STEP": 1,
}

# LFO2 waveform -> Sampler elfo2_wave (>= 0.15.0: 0 Sine, 1 Tri, 2 SawUp, 3 SawDown, 4 Square, 5 Trapezoid, 6 S&H, 7 Random, 8 Step16)
_LFO_WAVE_TO_ELFO2 = {
    "SIN": 0,
    "TRI": 1,
    "SAW-UP": 2,
    "SAW-DW": 3,
    "SQR": 4,
    "TRP": 5,
    "S&H": 6,
    "RND": 7,
    "STEP": 8,
}


def _native_osc_type(osc: zencore.OscillatorBlock) -> int:
    """Map a ZEN-Core OscillatorBlock to Sampler >= 0.15.0 ``osc_type`` (0..7)."""
    if osc.osc_type == "SuperSAW":
        return 5
    if osc.osc_type == "Noise":
        return 7 if osc.va_wave == "PinkNoise" else 6
    if osc.osc_type == "VA":
        return {
            "Saw": 1,
            "Ramp": 1,
            "Square": 2,
            "Triangle": 3,
            "Sine": 4,
            "SuperSAW": 5,
            "Noise": 6,
            "PinkNoise": 7,
        }.get(osc.va_wave, 1)
    return 0  # PCM or PCM-Sync


def _silent_trigger_wav() -> bytes:
    """Tiny 64-frame silent mono WAV used as a zero-overhead key/vel trigger bank for native VA/Noise partials."""
    return _encode_wav_pcm16([0] * 64, _VA_SR, 1)


def _clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def _unique(base: str, nodes: list[dict]) -> str:
    used = {n["name"] for n in nodes}
    if base not in used:
        return base
    i = 2
    while f"{base} ({i})" in used:
        i += 1
    return f"{base} ({i})"


def _encode_wav_pcm16(samples: list[int], sample_rate: int = _VA_SR, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def _synth_va_wav(va_wave: str, pulse_width: int = 64) -> tuple[bytes, int, int, int]:
    """Generate a compact band-limited single-cycle VA (or Noise) 16-bit mono WAV.

    Returns ``(wav_bytes, frame_count, root_key, tune_hundredths)``.
    """
    if va_wave == "Noise":
        # Deterministic LCG white noise (4096 frames, looped)
        n = 4096
        state = 0x12345678
        samples = []
        for _ in range(n):
            state = (1664525 * state + 1013904223) & 0xFFFFFFFF
            s = ((state >> 16) - 32768) * 0.75
            samples.append(_clamp(round(s), -32767, 32767))
        return _encode_wav_pcm16(samples, _VA_SR, 1), n, 60, 0

    n = _VA_CYCLE
    max_h = 32  # well below Nyquist at 44.1 kHz across playable range
    floats = [0.0] * n

    if va_wave == "Sine":
        for i in range(n):
            floats[i] = math.sin(2.0 * math.pi * i / n)
    elif va_wave in ("Saw", "Ramp", "SuperSAW"):
        sign = -1.0 if va_wave == "Ramp" else 1.0
        for h in range(1, max_h + 1):
            sigma = math.sin(math.pi * h / (max_h + 1)) / (math.pi * h / (max_h + 1))
            amp = sign * (2.0 / math.pi) * ((-1.0) ** (h + 1)) * sigma / h
            for i in range(n):
                floats[i] += amp * math.sin(2.0 * math.pi * h * i / n)
    elif va_wave == "Square":
        duty = max(0.05, min(0.95, pulse_width / 127.0))
        for h in range(1, max_h + 1):
            sigma = math.sin(math.pi * h / (max_h + 1)) / (math.pi * h / (max_h + 1))
            amp = (4.0 / math.pi) * math.sin(math.pi * h * duty) * sigma / h
            for i in range(n):
                floats[i] += amp * math.cos(2.0 * math.pi * h * i / n)
    elif va_wave == "Triangle":
        for h in range(1, max_h + 1, 2):
            sigma = math.sin(math.pi * h / (max_h + 1)) / (math.pi * h / (max_h + 1))
            sign = 1.0 if ((h - 1) // 2) % 2 == 0 else -1.0
            amp = sign * (8.0 / (math.pi * math.pi)) * sigma / (h * h)
            for i in range(n):
                floats[i] += amp * math.sin(2.0 * math.pi * h * i / n)
    else:
        for i in range(n):
            floats[i] = math.sin(2.0 * math.pi * i / n)

    peak = max((abs(x) for x in floats), default=1.0) or 1.0
    scale = 28000.0 / peak
    samples = [_clamp(round(x * scale), -32767, 32767) for x in floats]
    return _encode_wav_pcm16(samples, _VA_SR, 1), n, _VA_ROOT_KEY, _VA_TUNE_HUNDREDTHS


def _embedded_wave_to_wav(hdr: svz.WaveHeader, raw_pcm: bytes) -> tuple[bytes, int]:
    """Wrap an embedded ``WAVE`` chunk header + raw PCM bytes into a standard WAV buffer."""
    sr = hdr.sample_rate if 8000 <= hdr.sample_rate <= 192000 else 44100
    ch = hdr.channels if hdr.channels in (1, 2) else 1
    sampwidth = 2 if hdr.bit_depth in (0, 16) else (3 if hdr.bit_depth == 24 else 2)
    frame_bytes = ch * sampwidth
    if raw_pcm and len(raw_pcm) >= frame_bytes:
        frames = len(raw_pcm) // frame_bytes
        payload = raw_pcm[:frames * frame_bytes]
    else:
        frames = max(64, min(hdr.frame_count or 256, 44100))
        payload = bytes(frames * frame_bytes)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(sampwidth)
        w.setframerate(sr)
        w.writeframes(payload)
    return buf.getvalue(), frames


class WaveStore:
    """Packs WAV bytes or files into ``.osp`` / ``.owf`` archive entries, deduplicated by content hash.

    Uses ``pcm.Packs`` (wrapping ``samplepack pack``) when available, and falls back to
    pure-Python SHA-256 WAV packing when ``samplepack`` is not installed.
    """

    def __init__(self, packs: pcm.Packs | None = None):
        self.packs = packs
        self._tmp = tempfile.TemporaryDirectory(prefix="perfconv-roland-wavs-")
        self._wav_ids: dict[str, tuple[str, bytes | str]] = {}  # wav_sha256 -> (sample_id, osp_blob_or_path)
        self.samples: dict[str, bytes | str] = {}   # sample_id -> bytes or file path
        self.waveforms: dict[str, bytes] = {}       # waveform_id -> .owf bytes

    def close(self):
        self._tmp.cleanup()

    def pack_wav_bytes(self, wav_bytes: bytes) -> str:
        """Pack raw WAV bytes into a sample record and return its 64-hex sample ID."""
        h = hashlib.sha256(wav_bytes).hexdigest()
        if h not in self._wav_ids:
            if self.packs is not None:
                wav_path = os.path.join(self._tmp.name, f"{h}.wav")
                with open(wav_path, "wb") as f:
                    f.write(wav_bytes)
                sid, osp_path = self.packs.record(wav_path)
                self._wav_ids[h] = (sid, osp_path)
                self.samples[sid] = osp_path
            else:
                self._wav_ids[h] = (h, wav_bytes)
                self.samples[h] = wav_bytes
        return self._wav_ids[h][0]

    def pack_wav_file(self, wav_path: str) -> str:
        """Pack a WAV file on disk into a sample record and return its 64-hex sample ID."""
        if self.packs is not None:
            sid, osp_path = self.packs.record(wav_path)
            self.samples[sid] = osp_path
            return sid
        with open(wav_path, "rb") as f:
            return self.pack_wav_bytes(f.read())

    def pack_waveform(self, banks: list[tuple]) -> str:
        """Build and cache a canonical ``OPWF`` v1 ``.owf`` waveform and return its 64-hex ID."""
        wid, data = pcm.waveform_file(banks)
        if self.packs is not None:
            self.packs.check(wid, data)
        self.waveforms[wid] = data
        return wid

    def archive_assets(self, used_wids: list[str]) -> list[tuple[str, bytes | str]]:
        """Return ``[(archive_path, bytes_or_path)]`` in Oscairn's required sample-then-waveform order."""
        sample_order = []
        for wid in used_wids:
            data = self.waveforms[wid]
            count = struct.unpack_from("<H", data, 16)[0]
            for k in range(count):
                sid = data[20 + 32 * k:52 + 32 * k].hex()
                if sid not in sample_order:
                    sample_order.append(sid)
        out: list[tuple[str, bytes | str]] = [(f"{oscairn.SAMPLES}{sid}.osp", self.samples[sid]) for sid in sample_order]
        out.extend((f"{oscairn.WAVEFORMS}{wid}.owf", self.waveforms[wid]) for wid in used_wids)
        return out


def _parse_simple_sfz(sfz_path: str) -> list[dict]:
    """Parse basic ``<region>`` opcodes from a user-supplied ``--waves`` SFZ file."""
    with open(sfz_path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    text = re.sub(r"//.*", "", text)
    base_dir = os.path.dirname(sfz_path)
    regions = []
    parts = re.split(r"<region>", text, flags=re.IGNORECASE)
    for block in parts[1:]:
        block = re.split(r"<(?:group|control|global|master)>", block, flags=re.IGNORECASE)[0]
        reg = {}
        for m in re.finditer(r"(\w+)=([^\s]+)", block):
            reg[m.group(1).lower()] = m.group(2)
        if "sample" in reg:
            reg["sample"] = os.path.normpath(os.path.join(base_dir, reg["sample"].replace("\\", "/")))
            if os.path.isfile(reg["sample"]):
                regions.append(reg)
    return regions


def _resolve_wave_from_dir(waves_dir: str | None, wave_id: int, store: WaveStore) -> str | None:
    """Resolve a ROM/User wave ID from a ``--waves DIR`` folder (SFZ or WAV) into a waveform ID."""
    if not waves_dir or not os.path.isdir(waves_dir) or not wave_id:
        return None
    prefixes = (f"{wave_id:04d}", str(wave_id))
    search_dirs = [waves_dir]
    for sub in ("sfz", "samples"):
        p = os.path.join(waves_dir, sub)
        if os.path.isdir(p):
            search_dirs.append(p)

    for d in search_dirs:
        for name in sorted(os.listdir(d)):
            low = name.lower()
            stem = os.path.splitext(low)[0]
            matched = any(stem == pfx or stem.startswith(pfx + " ") or stem.startswith(pfx + "_") or stem.startswith(pfx + "-")
                          for pfx in prefixes)
            if not matched:
                continue
            full = os.path.join(d, name)
            if low.endswith(".sfz"):
                regs = _parse_simple_sfz(full)
                if regs:
                    banks = [pcm._bank(r, store.pack_wav_file(r["sample"])) for r in regs]
                    return store.pack_waveform(banks)
            elif low.endswith(".wav"):
                sid = store.pack_wav_file(full)
                bank = (0, 127, 1, 127, 60, 0, 0, bytes.fromhex(sid), 0, 0, 0, 0, 0, 0, 0)
                return store.pack_waveform([bank])
    return None


def _sampler_state_bytes(snd: dict, name: str, version: str, pooled: bool, model_id: str | None = None) -> bytes:
    """Serialize an ``org.oscairn.sampler`` state/snapshot.

    Uses ``model=org.oscairn.sampler.roland-zencore`` when targeting Sampler >= 0.15.0
    (never Yamaha AWM2), and Sampler's built-in default model on older versions.
    """
    knobs = [snd["part"].get(f"knob{n}", 512) for n in range(1, 9)]
    v011 = pcm._v0_11(version)
    v4 = pcm._v4(version)
    levels = pcm.ELEMENT_LEVELS + (pcm.EXTRA_DESTINATIONS if v011 else 0) if v4 else 0
    precision = 9 if pooled else 17
    tail = f" model={model_id}" if model_id else ""
    patch = (
        f'{pcm._shell(knobs, precision, 0.0, levels)} {oscairn._quoted("")} {oscairn._quoted("")} '
        + base64.b64encode(snd["blob"]).decode()
        + tail
    )
    if pooled:
        hdr = pcm.HEADER6 if v011 else pcm.HEADER if v4 else pcm.HEADER3
        return f"{hdr}\n {patch}\n".encode()
    hdr = pcm.SNAPSHOT6 if v011 else pcm.SNAPSHOT if v4 else pcm.SNAPSHOT3
    return (f"{hdr}\n1 {oscairn._quoted(name)} {patch}\n" + "0\n" * (pcm.CONTEXTS - 1) + "0 " * 16 + "\n").encode()


def _resolve_partial_waveform(p: zencore.Partial, embedded_by_id: dict[int, svz.WaveHeader],
                              embedded_pcm: dict[int, bytes], waves_dir: str | None,
                              store: WaveStore, part_report: dict, native_1c: bool = False) -> str:
    """Resolve a ZEN-Core partial's oscillator into a packed ``.owf`` waveform ID."""
    osc = p.osc
    if osc.osc_type in ("VA", "SuperSAW", "Noise"):
        if native_1c:
            # Native osc_type handles synthesis in sample-voice; attach one shared silent trigger bank (root=60, tune=0).
            sid = store.pack_wav_bytes(_silent_trigger_wav())
            bank = (0, 127, 1, 127, 60, 0, 0, bytes.fromhex(sid), 0, 0, 0, 0, 0, 0, 0)
            return store.pack_waveform([bank])
        wave_kind = "Noise" if osc.osc_type == "Noise" else osc.va_wave
        pw = osc.pulse_width if wave_kind == "Square" else 64
        wav_bytes, frames, root, tune = _synth_va_wav(wave_kind, pw)
        sid = store.pack_wav_bytes(wav_bytes)
        bank = (0, 127, 1, 127, root, 0, 1, bytes.fromhex(sid), tune, 0, 0, 0, 0, 0, frames)
        return store.pack_waveform([bank])

    # PCM or PCM-Sync: try embedded WAVE first, then --waves directory, else clean placeholder
    wid_l = osc.wave_id_l
    if wid_l in embedded_by_id:
        hdr = embedded_by_id[wid_l]
        wav_bytes, frames = _embedded_wave_to_wav(hdr, embedded_pcm.get(wid_l, b""))
        sid = store.pack_wav_bytes(wav_bytes)
        loop = 1 if hdr.loop_mode and 0 <= hdr.loop_start < hdr.loop_end <= frames else 0
        ls, le = (hdr.loop_start, hdr.loop_end) if loop else (0, 0)
        root = _clamp(hdr.root_key if hdr.root_key else 60, 0, 127)
        bank = (0, 127, 1, 127, root, 0, loop, bytes.fromhex(sid), 0, _clamp(osc.wave_gain * 100, -14400, 4800), 0, 0, 0, ls, le)
        return store.pack_waveform([bank])

    from_dir = _resolve_wave_from_dir(waves_dir, wid_l, store)
    if from_dir is not None:
        return from_dir

    # Unresolved ROM wave ID -> bridge with clean band-limited sine so Sound stays valid & playable
    if wid_l:
        part_report.setdefault("zencore_rom_waves_missing", []).append(wid_l)
        report.add(part_report, report.DROPPED, f"Partial[{p.index}]", "WaveID",
                   f"ROM wave #{wid_l} not resolved (pass --waves DIR; bridged with neutral waveform)", wid_l)
    wav_bytes, frames, root, tune = _synth_va_wav("Sine", 64)
    sid = store.pack_wav_bytes(wav_bytes)
    bank = (0, 127, 1, 127, root, 0, 1, bytes.fromhex(sid), tune, 0, 0, 0, 0, 0, frames)
    return store.pack_waveform([bank])


def _booster_eq_type(boost_db: int) -> int:
    if boost_db >= 18:
        return 4  # Boost18
    if boost_db >= 12:
        return 3  # Boost12
    if boost_db >= 6:
        return 2  # Boost6
    return 0


def convert_tone(tone: zencore.ZenCoreTone, embedded_by_id: dict[int, svz.WaveHeader],
                 embedded_pcm: dict[int, bytes], plugins, store: WaveStore, part_report: dict,
                 waves_dir: str | None = None, with_effects: bool = True, key_assign: str = "source") -> dict:
    """Convert one :class:`zencore.ZenCoreTone` into an Oscairn Sampler Sound + optional MFX.

    Returns a dict with ``name``, ``sampler_state``, ``sampler_version``, ``pooled``,
    ``waveform_ids``, ``assets``, ``mfx`` (:class:`roland_mfx.MappedEffect` or ``None``),
    and ``mfx_controls`` (list of MFX Control route dicts for Performance controls).
    """
    part_report["target"] = pcm.PLUGIN_ID
    blocked = part_report.setdefault("zencore_blocked", [])

    def _flag_1c(feature: str, block: str, param: str, note: str, value=None):
        if feature not in blocked:
            blocked.append(feature)
        report.add(part_report, report.TODO, block, param, note, value)

    sampler_version = plugins.version(pcm.PLUGIN_ID)
    pooled = plugins.pooled(pcm.PLUGIN_ID)
    native_1c = pcm._v0_15_0(sampler_version)

    comm = tone.common
    part_params: dict[str, int] = {
        "bend_up": _clamp(comm.bend_up, -48, 24),
        "bend_down": _clamp(-abs(comm.bend_down), -48, 24),
        "mono": 1 if comm.mono else 0,
        "key_assign": 0 if key_assign == "single" else 1,
        "portamento": _clamp(comm.portamento_time, 0, 127) if comm.portamento_switch else 0,
        "portamento_mode": 0 if comm.legato else 1,
        "detune": _clamp(comm.fine_tune, -128, 127),
    }
    for k in range(1, 9):
        part_params[f"knob{k}"] = 512

    active_partials = [p for p in tone.partials if p.enabled]
    if not active_partials:
        # Fallback: include Partial 1 so the Sound is always structurally valid
        active_partials = [tone.partials[0] if tone.partials else zencore.Partial(index=1, enabled=True)]

    # Paired structures (1-2 and 3-4)
    for label, struct_name, boost_db, pair_prefix, pair_indices in (
        ("Structure 1-2", comm.structure_12, comm.booster_12, "pair01", (1, 2)),
        ("Structure 3-4", comm.structure_34, comm.booster_34, "pair23", (3, 4)),
    ):
        if native_1c:
            pair_id = _PAIR_STRUCT_TO_ID.get(struct_name, 0)
            if pair_id == 0 and any(p.index in pair_indices and p.osc.osc_type == "PCM-Sync" for p in active_partials):
                pair_id = 1  # Sync
            if pair_id:
                part_params[f"{pair_prefix}_structure"] = pair_id
                if pair_id == 4:  # Booster: 0..24 dB -> 0..127
                    part_params[f"{pair_prefix}_depth"] = _clamp(round(boost_db * 127 / 24.0), 0, 127)
            report.add(part_report, report.CONVERTED, "ToneCommon", label)
        elif struct_name in zencore._PHASE1C_STRUCTURES:
            _flag_1c(f"Structure:{struct_name}", "ToneCommon", label,
                     f"{struct_name} paired-partial routing awaits Milestone 1C sample-voice extension", struct_name)
        else:
            report.add(part_report, report.CONVERTED, "ToneCommon", label)

    # Convert active partials (1..4) -> Sampler elements
    elements: list[dict[str, int]] = []
    partial_idx_to_el: dict[int, int] = {}
    used_wids: list[str] = []
    step_lfo_mapped = False

    for p in active_partials:
        pblk = f"Partial[{p.index}]"
        if native_1c:
            report.add(part_report, report.CONVERTED, pblk, "OscType")
        else:
            if p.osc.osc_type in zencore._PHASE1C_OSCS:
                _flag_1c(f"Osc:{p.osc.osc_type}", pblk, "OscType",
                         f"{p.osc.osc_type} bridged via single-cycle wave; native DSP awaits Milestone 1C", p.osc.osc_type)
            else:
                report.add(part_report, report.CONVERTED, pblk, "OscType")
            if p.osc.osc_type == "VA" and p.osc.pw_mod_depth != 0:
                _flag_1c("Osc:PWM", pblk, "PWModDepth",
                         "Dynamic pulse-width modulation awaits Milestone 1C VA oscillator mode", p.osc.pw_mod_depth)

        wid = _resolve_partial_waveform(p, embedded_by_id, embedded_pcm, waves_dir, store, part_report,
                                        native_1c=native_1c)
        if wid not in used_wids:
            used_wids.append(wid)
        wf_num = used_wids.index(wid) + 1

        klo, khi = _clamp(p.key_low, 0, 127), _clamp(p.key_high, 0, 127)
        if klo > khi:
            klo, khi = khi, klo
        vlo, vhi = _clamp(p.vel_low, 1, 127), _clamp(p.vel_high, 1, 127)
        if vlo > vhi:
            vlo, vhi = vhi, vlo

        # TVF mapping
        tvf_table = _TVF_TO_FIL_TYPE_1C if native_1c else _TVF_TO_FIL_TYPE
        fil_type = tvf_table.get((p.tvf.filter_type, p.tvf.slope), 0)
        if not native_1c and p.tvf.filter_type in zencore._PHASE1C_TVFS:
            _flag_1c(f"TVF:{p.tvf.filter_type}", pblk, "TVFType",
                     f"{p.tvf.filter_type} filter topology awaits Milestone 1C; approximated", p.tvf.filter_type)
        else:
            report.add(part_report, report.CONVERTED, pblk, "TVFType")

        # Booster structure -> native pair*_structure=4 on >= 0.15.0, else Element EQ Boost
        pair_struct = comm.structure_12 if p.index in (1, 2) else comm.structure_34
        pair_boost = comm.booster_12 if p.index in (1, 2) else comm.booster_34
        eq_type = 0 if native_1c else (_booster_eq_type(pair_boost) if pair_struct == "Booster" and pair_boost > 0 else 0)

        el: dict[str, int] = {
            "element_number": _clamp(p.index, 1, 128),
            "waveform": wf_num,
            "key_lo": klo,
            "key_hi": khi,
            "vel_lo": vlo,
            "vel_hi": vhi,
            "vel_xfade": _clamp(max(p.vel_fade_low, p.vel_fade_high), 0, 127),
            "coarse": _clamp(p.pitch.coarse + comm.coarse_tune, -48, 48),
            "fine": _clamp(p.pitch.fine, -64, 63),
            "pitch_random": _clamp(p.pitch.random_depth, 0, 127),
            "pitch_keyfollow": _clamp(round(64 + p.pitch.keyfollow * 32 / 100.0), 0, 127),
            # Pitch EG
            "pitcheg_depth": _clamp(p.pitch.env_depth, -64, 63),
            "pitcheg_veldepth": _clamp(p.pitch.env_vel_sens, -64, 63),
            "pitcheg_attack": calibration.calibrate_env_time(p.pitch.env_times[0], native_1c=native_1c),
            "pitcheg_decay1": calibration.calibrate_env_time(p.pitch.env_times[1], native_1c=native_1c),
            "pitcheg_decay2": calibration.calibrate_env_time(p.pitch.env_times[2], native_1c=native_1c),
            "pitcheg_release": calibration.calibrate_env_time(p.pitch.env_times[3], native_1c=native_1c),
            "pitcheg_hold_level": 128,
            "pitcheg_attack_level": _clamp(128 + p.pitch.env_levels[0] * 2, 0, 255),
            "pitcheg_decay1_level": _clamp(128 + p.pitch.env_levels[1] * 2, 0, 255),
            "pitcheg_decay2_level": _clamp(128 + p.pitch.env_levels[2] * 2, 0, 255),
            "pitcheg_release_level": _clamp(128 + p.pitch.env_levels[3] * 2, 0, 255),
            # TVF & FEG (calibrated to 48 kHz SVF bounds when targeting sampler < 0.15.0)
            "fil_type": fil_type,
            "fil_cutoff": calibration.calibrate_tvf_cutoff(p.tvf.cutoff, native_1c=native_1c),
            "fil_resonance": calibration.calibrate_tvf_resonance(p.tvf.resonance, native_1c=native_1c),
            "fil_keyfollow": calibration.calibrate_tvf_keyfollow(p.tvf.keyfollow),
            "fil_velsens": _clamp(p.tvf.vel_sens, -64, 63),
            "fileg_depth": _clamp(p.tvf.env_depth, -64, 63),
            "fileg_attack": calibration.calibrate_env_time(p.tvf.env_times[0], native_1c=native_1c),
            "fileg_decay1": calibration.calibrate_env_time(p.tvf.env_times[1], native_1c=native_1c),
            "fileg_decay2": calibration.calibrate_env_time(p.tvf.env_times[2], native_1c=native_1c),
            "fileg_release": calibration.calibrate_env_time(p.tvf.env_times[3], native_1c=native_1c),
            "fileg_hold_level": 128,
            "fileg_attack_level": _clamp(128 + p.tvf.env_levels[0], 0, 255),
            "fileg_decay1_level": _clamp(128 + p.tvf.env_levels[1], 0, 255),
            "fileg_decay2_level": _clamp(128 + p.tvf.env_levels[2], 0, 255),
            "fileg_release_level": _clamp(128 + p.tvf.env_levels[3], 0, 255),
            # TVA & AEG
            "amp_level": _clamp(p.tva.level, 0, 127),
            "amp_velsens": _clamp(p.tva.vel_sens, -64, 63),
            "amp_pan": _clamp(64 + p.tva.pan, 0, 127),
            "pan_random": _clamp(p.tva.pan_random, 0, 127),
            "pan_alternate": _clamp(p.tva.pan_alternate, -64, 63),
            "pan_scaling": _clamp(p.tva.pan_keyfollow, -64, 63),
            "ampeg_attack": calibration.calibrate_env_time(p.tva.env_times[0], native_1c=native_1c),
            "ampeg_decay1": calibration.calibrate_env_time(p.tva.env_times[1], native_1c=native_1c),
            "ampeg_decay2": calibration.calibrate_env_time(p.tva.env_times[2], native_1c=native_1c),
            "ampeg_release": calibration.calibrate_env_time(p.tva.env_times[3], native_1c=native_1c),
            "ampeg_attack_level": _clamp(p.tva.env_levels[0], 0, 127),
            "ampeg_decay1_level": _clamp(p.tva.env_levels[1], 0, 127),
            "ampeg_decay2_level": _clamp(p.tva.env_levels[2], 0, 127),
            # Booster / Element EQ
            "eq_type": eq_type,
            # LFO1 -> Element LFO
            "elfo_wave": _LFO_WAVE_TO_ELFO.get(p.lfo1.waveform, 1),
            "elfo_speed": calibration.calibrate_lfo1_rate(p.lfo1.rate, native_1c=native_1c),
            "elfo_delay": _clamp(p.lfo1.delay_time, 0, 127),
            "elfo_fade": _clamp(p.lfo1.fade_time, 0, 127),
            "elfo_pitch_depth": _clamp(abs(p.lfo1.pitch_depth), 0, 127),
            "elfo_filter_depth": _clamp(abs(p.lfo1.tvf_depth), 0, 127),
            "elfo_amp_depth": _clamp(abs(p.lfo1.tva_depth), 0, 127),
        }

        # TVA Level Bias -> Sampler 4-breakpoint amp_scaling_key/offset
        if p.tva.bias_level:
            el.update(calibration.tva_bias_to_amp_scaling(
                p.tva.bias_point, p.tva.bias_direction, p.tva.bias_level
            ))

        # Native Milestone 1C per-element VA / SuperSAW / Noise oscillator (>= 0.15.0)
        if native_1c:
            osc_id = _native_osc_type(p.osc)
            if osc_id != 0:
                el["osc_type"] = osc_id
                if osc_id == 2:  # Square / PWM
                    el["osc_pw"] = _clamp(p.osc.pulse_width, 0, 127)
                elif osc_id == 5:  # SuperSAW
                    el["osc_detune"] = _clamp(p.osc.supersaw_detune, 0, 127)
                    el["osc_mix"] = _clamp(p.osc.supersaw_mix, 0, 127)

        # 16-Step LFO: native per-element estep_* on >= 0.15.0, else Part User LFO (plfo_wave=12) for 1st partial
        if p.step_lfo_enabled:
            if native_1c:
                el["estep_mode"] = 1
                el["estep_speed"] = _clamp(p.lfo1.rate, 0, 127)
                el["estep_tempo_sync"] = 1 if p.lfo1.tempo_sync else 0
                el["estep_slope"] = 0
                el["estep_cycle"] = 16
                el["estep_pitch_depth"] = _clamp(p.lfo1.pitch_depth, -64, 63)
                el["estep_filter_depth"] = _clamp(p.lfo1.tvf_depth, -64, 63)
                el["estep_amp_depth"] = _clamp(p.lfo1.tva_depth, -64, 63)
                curves = p.lfo1.step_curves or (0,) * 16
                for s_i in range(16):
                    raw_step = curves[s_i] if s_i < len(curves) else 0
                    el[f"estep_step{s_i + 1}"] = _clamp(round((raw_step - 18) * 3.5), -64, 63)
                report.add(part_report, report.CONVERTED, pblk, "StepLFO")
            elif not step_lfo_mapped:
                step_lfo_mapped = True
                part_params["plfo_wave"] = 12
                part_params["plfo_tempo_sync"] = 1 if p.lfo1.tempo_sync else 0
                part_params["plfo_speed"] = _clamp(p.lfo1.rate // 2, 0, 63)
                part_params["plfo_user_cycle"] = 6
                curves = p.lfo1.step_curves or (0,) * 16
                for s_i in range(16):
                    raw_step = curves[s_i] if s_i < len(curves) else 0
                    part_params[f"plfo_user_step{s_i + 1}"] = _clamp(round((raw_step - 18) * 3.5), -64, 63)
                if p.lfo1.tvf_depth:
                    part_params["plfo_dst1"] = 66  # Cutoff
                    part_params["plfo_depth1"] = _clamp(abs(p.lfo1.tvf_depth) * 2, 0, 127)
                elif p.lfo1.pitch_depth:
                    part_params["plfo_dst1"] = 65  # Pitch
                    part_params["plfo_depth1"] = _clamp(abs(p.lfo1.pitch_depth) * 2, 0, 127)
                elif p.lfo1.tva_depth:
                    part_params["plfo_dst1"] = 64  # Level
                    part_params["plfo_depth1"] = _clamp(abs(p.lfo1.tva_depth) * 2, 0, 127)
                report.add(part_report, report.CONVERTED, pblk, "StepLFO")
            else:
                _flag_1c("StepLFO", pblk, "StepLFO",
                         "Independent per-partial 16-step LFOs await Milestone 1C")

        if p.lfo2.active:
            if native_1c:
                el["elfo2_wave"] = _LFO_WAVE_TO_ELFO2.get(p.lfo2.waveform, 0)
                el["elfo2_speed"] = _clamp(p.lfo2.rate, 0, 127)
                el["elfo2_tempo_sync"] = 1 if p.lfo2.tempo_sync else 0
                el["elfo2_delay"] = _clamp(p.lfo2.delay_time, 0, 127)
                el["elfo2_fade"] = _clamp(p.lfo2.fade_time, 0, 127)
                el["elfo2_pitch_depth"] = _clamp(p.lfo2.pitch_depth, -64, 63)
                el["elfo2_filter_depth"] = _clamp(p.lfo2.tvf_depth, -64, 63)
                el["elfo2_amp_depth"] = _clamp(p.lfo2.tva_depth, -64, 63)
                el["elfo2_pan_depth"] = _clamp(p.lfo2.pan_depth, -64, 63)
                report.add(part_report, report.CONVERTED, pblk, "LFO2")
            else:
                _flag_1c("LFO2", pblk, "LFO2", "Second per-partial LFO (LFO2) awaits Milestone 1C")

        partial_idx_to_el[p.index] = len(elements)
        elements.append(el)

    # Matrix Control 1–4 -> Sampler Controller Boxes (box1..16) + direct sensitivities
    box_num = 1
    for route in tone.matrix.routes[:16]:
        if not route.active:
            continue
        # Direct Velocity / Keyfollow / LFO1 routing into element sensitivities
        if route.source_id == 6:  # Velocity
            vel_map = {1: "pitch_velsens", 2: "fil_velsens", 3: "fil_res_velsens", 4: "amp_velsens"}
            if route.dest_id in vel_map:
                param_key = vel_map[route.dest_id]
                for pidx, el_i in partial_idx_to_el.items():
                    if route.partial_switches[pidx - 1]:
                        elements[el_i][param_key] = _clamp(elements[el_i].get(param_key, 0) + route.depth, -64, 63)
                report.add(part_report, report.CONVERTED, "Matrix", f"{route.source_name}->{route.dest_name}")
                continue
        if route.source_id == 7:  # Keyfollow
            kf_map = {2: "fil_keyfollow", 4: "amp_keyfollow", 5: "pan_scaling"}
            if route.dest_id in kf_map:
                param_key = kf_map[route.dest_id]
                lo, hi = pcm.ELEMENT[param_key][1], pcm.ELEMENT[param_key][2]
                for pidx, el_i in partial_idx_to_el.items():
                    if route.partial_switches[pidx - 1]:
                        elements[el_i][param_key] = _clamp(elements[el_i].get(param_key, 0) + route.depth, lo, hi)
                report.add(part_report, report.CONVERTED, "Matrix", f"{route.source_name}->{route.dest_name}")
                continue
        if route.source_id == 8:  # LFO1
            lfo_map = {1: "elfo_pitch_depth", 2: "elfo_filter_depth", 4: "elfo_amp_depth"}
            if route.dest_id in lfo_map:
                param_key = lfo_map[route.dest_id]
                for pidx, el_i in partial_idx_to_el.items():
                    if route.partial_switches[pidx - 1]:
                        elements[el_i][param_key] = _clamp(elements[el_i].get(param_key, 0) + abs(route.depth), 0, 127)
                report.add(part_report, report.CONVERTED, "Matrix", f"{route.source_name}->{route.dest_name}")
                continue

        # Standard MIDI / Physical controller -> Sampler box1..16
        box_src = _MATRIX_TO_BOX_SRC.get(route.source_id)
        box_dst = _MATRIX_TO_BOX_DST.get(route.dest_id)
        if box_src is not None and box_dst is not None and box_num <= 16:
            part_params[f"box{box_num}_src"] = box_src
            part_params[f"box{box_num}_dst"] = box_dst
            part_params[f"box{box_num}_ratio"] = _clamp(route.depth * 2, -128, 127)
            part_params[f"box{box_num}_pol"] = 1 if route.source_id == 4 else 0  # Pitch Bend bipolar
            part_params[f"box{box_num}_bank"] = 0
            part_params[f"box{box_num}_curve"] = 0
            part_params[f"box{box_num}_p1"] = 5
            part_params[f"box{box_num}_p2"] = 0
            for pidx, el_i in partial_idx_to_el.items():
                elements[el_i][f"box_sw{box_num}"] = 1 if route.partial_switches[pidx - 1] else 0
            box_num += 1
            report.add(part_report, report.CONVERTED, "Matrix", f"{route.source_name}->{route.dest_name}")
        else:
            _flag_1c(f"Matrix:{route.dest_name}", "Matrix", f"{route.source_name}->{route.dest_name}",
                     "Matrix destination/source awaits Milestone 1C", route.depth)

    # Assemble OSMP v1 binary blob + state
    snd = {
        "part": part_params,
        "elements": elements,
        "regions": [],
        "waveform_ids": used_wids,
    }
    snd["blob"] = pcm.blob(snd, [], version=sampler_version)
    model_id = pcm.MODEL_ROLAND_ZENCORE if native_1c else None
    sampler_state = _sampler_state_bytes(snd, comm.name, sampler_version, pooled, model_id=model_id)
    sampler_assets = (
        [oscairn.model_asset(pcm.MODEL_ITEM_TYPE, pcm.MODEL_ROLAND_ZENCORE, pcm.MODEL_ROLAND_ZENCORE_SHA256)]
        if native_1c else []
    )

    # Convert Tone MFX
    mapped_mfx = roland_mfx.convert_mfx(tone.mfx, plugins, part_report, role="insertion-a") if with_effects else None

    # MFX Control routes -> Performance controls targeting MFX node
    mfx_controls = []
    if mapped_mfx is not None:
        for cr in tone.mfx.control_routes:
            if cr.source_id in _MATRIX_TO_PHYSICAL and cr.depth != 0:
                phys, label, rest = _MATRIX_TO_PHYSICAL[cr.source_id]
                mfx_controls.append({
                    "physical": phys,
                    "name": f"{comm.name} {label} -> {mapped_mfx.display_name}",
                    "rest": rest,
                    "param_id": mapped_mfx.primary_param_id,
                    "depth": cr.depth / 63.0,
                })
                report.add(part_report, report.CONVERTED, "MFXControl", f"{cr.source_name}->Param[{cr.dest_param}]")

    return {
        "name": comm.name,
        "category": comm.category,
        "level": _clamp(comm.level, 0, 127) / 127.0,
        "pan": max(-1.0, min(1.0, comm.pan / 63.0)),
        "sampler_state": sampler_state,
        "sampler_assets": sampler_assets,
        "sampler_version": sampler_version,
        "pooled": pooled,
        "waveform_ids": used_wids,
        "assets": store.archive_assets(used_wids),
        "mfx": mapped_mfx,
        "mfx_controls": mfx_controls,
    }


def _build_sound_item(tone_res: dict, source_path: str, tone_index: int, plugins) -> tuple[dict, dict]:
    """Build an Oscairn Format 9 Sound ``(sdoc, sstates)`` for one converted Tone."""
    snodes = []
    sstates = {}
    skey = "node-1"
    engine = tone_res.get("engine", "ZEN-Core")
    if engine == "ZEN-Core":
        snodes.append(oscairn.node(
            skey, tone_res["name"], pcm.PLUGIN_ID, tone_res["sampler_version"],
            plugins.hint(pcm.PLUGIN_ID), assets=tone_res["sampler_assets"],
            outputs=plugins.outputs.get(pcm.PLUGIN_ID),
        ))
        sstates[skey] = oscairn.NodeState(pcm.PLUGIN_ID, tone_res["sampler_state"],
                                          pool=tone_res["pooled"], name=tone_res["name"])
        fx_list = [tone_res["mfx"]] if tone_res.get("mfx") is not None else []
        desc = "Converted from Roland ZEN-Core .svz/.SVD"
        tag_engine = "ZEN-Core"
        id_ns = "roland-zencore-sound"
    else:
        pid = tone_res["plugin_id"]
        snodes.append(oscairn.node(
            skey, tone_res["name"], pid, tone_res["plugin_version"],
            plugins.hint(pid), assets=tone_res.get("assets_refs", ()),
            outputs=plugins.outputs.get(pid), item_choices=tone_res.get("item_choices"),
        ))
        sstates[skey] = oscairn.NodeState(pid, tone_res["state"],
                                          pool=tone_res["pooled"], name=tone_res["name"])
        fx_list = list(tone_res.get("fx_chain", ()))
        desc = f"Converted from Roland {engine} .SVD/.svz"
        tag_engine = engine
        id_ns = f"roland-{engine.lower().replace(' ', '-')}-sound"

    for fx in fx_list:
        fkey = f"node-{len(snodes) + 1}"
        snodes.append(oscairn.effect_node(
            fkey, _unique(fx.display_name, snodes), fx.plugin_id, plugins.version(fx.plugin_id),
            plugins.hint(fx.plugin_id), role=fx.role, assets=fx.assets, item_choices=fx.item_choices,
        ))
        sstates[fkey] = oscairn.NodeState(fx.plugin_id, fx.state)

    tags = [t for t in ("Roland", tag_engine, tone_res["category"]) if t and t != "No Assign"]
    sid = oscairn.stable_id(id_ns, os.path.abspath(source_path), str(tone_index), tone_res["name"])
    sdoc = oscairn.sound_doc(oscairn.info(sid, tone_res["name"], desc, tags), *snodes)
    return sdoc, sstates


def _append_tone_chain(tone_res: dict, nodes: list[dict], states: dict, plugins,
                       part_id: int, pending_controls: list) -> list[str]:
    """Append instrument + effect nodes for one converted tone into a Performance and return the chain keys."""
    chain = []
    engine = tone_res.get("engine", "ZEN-Core")
    skey = f"node-{len(nodes) + 1}"
    if engine == "ZEN-Core":
        nodes.append(oscairn.node(
            skey, _unique(tone_res["name"], nodes), pcm.PLUGIN_ID, tone_res["sampler_version"],
            plugins.hint(pcm.PLUGIN_ID), assets=tone_res["sampler_assets"],
            outputs=plugins.outputs.get(pcm.PLUGIN_ID),
        ))
        states[skey] = oscairn.NodeState(pcm.PLUGIN_ID, tone_res["sampler_state"],
                                         pool=tone_res["pooled"], name=tone_res["name"])
        chain.append(skey)
        fx = tone_res.get("mfx")
        if fx is not None:
            fkey = f"node-{len(nodes) + 1}"
            nodes.append(oscairn.effect_node(
                fkey, _unique(fx.display_name, nodes), fx.plugin_id, plugins.version(fx.plugin_id),
                plugins.hint(fx.plugin_id), role=fx.role, assets=fx.assets, item_choices=fx.item_choices,
            ))
            states[fkey] = oscairn.NodeState(fx.plugin_id, fx.state)
            chain.append(fkey)
            if tone_res.get("mfx_controls"):
                pending_controls.append((part_id, fkey, tone_res["mfx_controls"]))
    else:
        pid = tone_res["plugin_id"]
        nodes.append(oscairn.node(
            skey, _unique(tone_res["name"], nodes), pid, tone_res["plugin_version"],
            plugins.hint(pid), assets=tone_res.get("assets_refs", ()),
            outputs=plugins.outputs.get(pid), item_choices=tone_res.get("item_choices"),
        ))
        states[skey] = oscairn.NodeState(pid, tone_res["state"],
                                         pool=tone_res["pooled"], name=tone_res["name"])
        chain.append(skey)
        for fx in tone_res.get("fx_chain", ()):
            fkey = f"node-{len(nodes) + 1}"
            nodes.append(oscairn.effect_node(
                fkey, _unique(fx.display_name, nodes), fx.plugin_id, plugins.version(fx.plugin_id),
                plugins.hint(fx.plugin_id), role=fx.role, assets=fx.assets, item_choices=fx.item_choices,
            ))
            states[fkey] = oscairn.NodeState(fx.plugin_id, fx.state)
            chain.append(fkey)
    return chain


def _attach_mfx_controls(doc: dict, part_id: int, mfx_node_key: str, mfx_controls: list[dict]):
    """Attach MFX Control routes to Performance ``controls`` and ``assignments``."""
    for mc in mfx_controls:
        ctrl_id = len(doc["controls"]) + 1
        delta = max(-0.5, min(0.5, mc["depth"] * 0.5))
        doc["controls"].append({
            "id": ctrl_id,
            "name": mc["name"],
            "part": part_id,
            "value": mc["rest"],
            "targets": [{
                "kind": "param",
                "node": mfx_node_key,
                "param": mc["param_id"],
                "start": 0.5,
                "end": max(0.0, min(1.0, 0.5 + delta)),
                "curve": "linear",
                "relative": True,
                "base": 0.0,
                "offIn": [],
            }],
        })
        doc["assignments"].append({"control": ctrl_id, "source": mc["physical"]})


def convert_bank(bank: zencore.SvzBank, path: str, plugins, packs: pcm.Packs | None = None,
                 waves_dir: str | None = None, with_effects: bool = True, key_assign: str = "source"):
    """Convert a parsed :class:`zencore.SvzBank` into ``(report, (doc, states), sounds, assets)``."""
    store = WaveStore(packs)
    try:
        return _convert_bank_inner(bank, path, plugins, store, waves_dir, with_effects, key_assign)
    finally:
        store.close()


def _convert_bank_inner(bank: zencore.SvzBank, path: str, plugins, store: WaveStore,
                        waves_dir: str | None, with_effects: bool, key_assign: str):
    supported_mdla = [me for me in bank.model_expansions if roland_abm.is_supported_model(me.model_id)]
    total_non_zcor = (
        len(bank.drum_kits) + len(bank.sn_acoustic_tones)
        + len(bank.vtw_tones) + len(bank.piano_tones) + len(bank.ep_tones) + len(supported_mdla)
    )
    if bank.scenes:
        perf_name = bank.scenes[0].name
    elif len(bank.tones) == 1 and total_non_zcor == 0:
        perf_name = bank.tones[0].common.name
    elif len(bank.tones) == 0 and total_non_zcor == 1:
        only = (bank.drum_kits + bank.sn_acoustic_tones + bank.vtw_tones + bank.piano_tones + bank.ep_tones + supported_mdla)[0]
        perf_name = only.name
    else:
        perf_name = os.path.splitext(os.path.basename(path))[0] or "Roland Bank"

    rep = report.Report(path, perf_name)
    rep.zencore = zencore.bank_coverage(bank)

    embedded_by_id = {w.wave_id: w for w in bank.embedded_waves}
    embedded_pcm = bank.embedded_wave_pcm

    sounds: list[tuple[dict, dict]] = []
    converted_tones: list[dict] = []
    assets: dict[str, bytes | str] = {}

    for idx, tone in enumerate(bank.tones):
        p_rep = rep.part(len(rep.parts), tone.common.name, "ZEN-Core")
        res = convert_tone(tone, embedded_by_id, embedded_pcm, plugins, store, p_rep,
                           waves_dir=waves_dir, with_effects=with_effects, key_assign=key_assign)
        res["engine"] = "ZEN-Core"
        converted_tones.append(res)
        sdoc, sstates = _build_sound_item(res, path, len(sounds), plugins)
        sounds.append((sdoc, sstates))
        for apath, ablob in res["assets"]:
            if apath not in assets:
                # Copy bytes out of temp dir when backed by WaveStore's temp WAVs
                if isinstance(ablob, str) and ablob.startswith(store._tmp.name):
                    with open(ablob, "rb") as fh:
                        assets[apath] = fh.read()
                else:
                    assets[apath] = ablob

    for dk in bank.drum_kits:
        p_rep = rep.part(len(rep.parts), dk.name, "ZEN-Core Drum Kit")
        res = roland_drums.convert_drum_kit(
            dk, embedded_by_id, embedded_pcm, plugins, store, p_rep,
            waves_dir=waves_dir, with_effects=with_effects, key_assign=key_assign,
        )
        converted_tones.append(res)
        sdoc, sstates = _build_sound_item(res, path, len(sounds), plugins)
        sounds.append((sdoc, sstates))
        for apath, ablob in res["assets"]:
            if apath not in assets:
                if isinstance(ablob, str) and ablob.startswith(store._tmp.name):
                    with open(ablob, "rb") as fh:
                        assets[apath] = fh.read()
                else:
                    assets[apath] = ablob

    for sna in bank.sn_acoustic_tones:
        p_rep = rep.part(len(rep.parts), sna.name, f"SN-Acoustic ({sna.family})")
        res = roland_sna.convert_sn_acoustic_tone(
            sna, path, embedded_by_id, embedded_pcm, plugins, store, p_rep,
            waves_dir=waves_dir, with_effects=with_effects, key_assign=key_assign,
        )
        converted_tones.append(res)
        sdoc, sstates = _build_sound_item(res, path, len(sounds), plugins)
        sounds.append((sdoc, sstates))
        for apath, ablob in res.get("assets", ()):
            if apath not in assets:
                if isinstance(ablob, str) and ablob.startswith(store._tmp.name):
                    with open(ablob, "rb") as fh:
                        assets[apath] = fh.read()
                else:
                    assets[apath] = ablob
        for apath, ablob in res.get("archive_assets", {}).items():
            assets.setdefault(apath, ablob)

    for vt in bank.vtw_tones:
        p_rep = rep.part(len(rep.parts), vt.name, "VTW Organ")
        res = roland_vtw.convert_vtw_tone(vt, plugins, p_rep, with_effects=with_effects)
        converted_tones.append(res)
        sdoc, sstates = _build_sound_item(res, path, len(sounds), plugins)
        sounds.append((sdoc, sstates))
        for apath, ablob in res["archive_assets"].items():
            assets.setdefault(apath, ablob)

    for pt in bank.piano_tones:
        p_rep = rep.part(len(rep.parts), pt.name, pt.engine)
        res = roland_keys.convert_piano_tone(pt, path, plugins, p_rep, with_effects=with_effects)
        converted_tones.append(res)
        sdoc, sstates = _build_sound_item(res, path, len(sounds), plugins)
        sounds.append((sdoc, sstates))
        for apath, ablob in res["archive_assets"].items():
            assets.setdefault(apath, ablob)

    for et in bank.ep_tones:
        p_rep = rep.part(len(rep.parts), et.name, "SN-EP")
        res = roland_keys.convert_ep_tone(et, path, plugins, p_rep, with_effects=with_effects)
        converted_tones.append(res)
        sdoc, sstates = _build_sound_item(res, path, len(sounds), plugins)
        sounds.append((sdoc, sstates))
        for apath, ablob in res["archive_assets"].items():
            assets.setdefault(apath, ablob)

    for me in bank.model_expansions:
        if roland_abm.is_supported_model(me.model_id):
            p_rep = rep.part(len(rep.parts), me.name, f"MDLa ({me.model_name})")
            res = roland_abm.convert_abm_tone(me, plugins, p_rep, with_effects=with_effects)
            converted_tones.append(res)
            sdoc, sstates = _build_sound_item(res, path, len(sounds), plugins)
            sounds.append((sdoc, sstates))
            for apath, ablob in res["archive_assets"].items():
                assets.setdefault(apath, ablob)
        else:
            p_rep = rep.part(len(rep.parts), me.name, "MDLa")
            p_rep["target"] = "deferred"
            report.add(p_rep, report.TODO, "MDLa", me.model_name,
                       f"Roland Model Expansion ({me.model_name}) is not yet mapped", me.model_id)

    for unk in bank.unknown_chunks:
        rep.items.append({"status": report.DROPPED, "block": "SVZ", "param": unk,
                          "note": "unknown chunk skipped"})

    # Build Oscairn Performance: from SCEN if present, else from the primary Tone
    nodes: list[dict] = []
    states: dict[str, oscairn.NodeState] = {}
    parts: list[dict] = []
    part_sends: dict[int, list[tuple[str, float]]] = {}
    pending_controls: list[tuple[int, str, list[dict]]] = []
    tempo = 120.0

    if bank.scenes:
        scene = bank.scenes[0]
        tempo = scene.tempo if scene.tempo > 0 else 120.0
        s_rep = rep.part(len(rep.parts), scene.name, "ZEN-Core Scene")
        s_rep["target"] = "performance"

        tone_by_name = {t["name"].lower(): t for t in converted_tones}
        enabled_zones = [z for z in scene.zones if z.enabled]
        for z_idx, z in enumerate(enabled_zones):
            tone_res = tone_by_name.get(z.tone_name.lower()) if z.tone_name else None
            if tone_res is None and converted_tones:
                tone_res = converted_tones[(z.part - 1) % len(converted_tones)]
            if tone_res is None:
                # Synthesize a clean Init Tone for zones referencing external tones
                init_tone = zencore.ZenCoreTone(common=zencore.ToneCommon(name=z.tone_name or f"Part {z.part}"))
                z_rep = rep.part(len(rep.parts), init_tone.common.name, "ZEN-Core")
                tone_res = convert_tone(init_tone, embedded_by_id, embedded_pcm, plugins, store, z_rep,
                                        waves_dir=waves_dir, with_effects=with_effects, key_assign=key_assign)
                tone_res["engine"] = "ZEN-Core"
                for apath, ablob in tone_res["assets"]:
                    if apath not in assets:
                        assets[apath] = ablob

            part_id = len(parts) + 1
            chain = _append_tone_chain(tone_res, nodes, states, plugins, part_id, pending_controls)

            z_obj = oscairn.zone(keys=(z.key_low, z.key_high), velocities=(z.vel_low, z.vel_high), transpose=z.transpose)
            if 1 <= z.midi_channel <= 16:
                z_obj["channels"] = 1 << (z.midi_channel - 1)
            level = _clamp(z.level, 0, 127) / 127.0
            pan = max(-1.0, min(1.0, z.pan / 63.0))
            p_doc = oscairn.part(part_id, z.tone_name or tone_res["name"], chain, [z_obj], level=level, pan=pan)
            p_doc["mute"] = bool(z.mute)
            parts.append(p_doc)

            sends = []
            if with_effects and scene.chorus_type and z.chorus_send > 0:
                sends.append(("chorus", _clamp(z.chorus_send, 0, 127) / 127.0))
            if with_effects and scene.reverb_type and z.reverb_send > 0:
                sends.append(("reverb", _clamp(z.reverb_send, 0, 127) / 127.0))
            if sends:
                part_sends[part_id] = sends

        # Scene Chorus & Scene Reverb shared buses
        if with_effects:
            players = list(parts)
            bus_ids: dict[str, int] = {}
            for kind, fx_type, role in (("chorus", scene.chorus_type, "variation"),
                                        ("reverb", scene.reverb_type, "reverb")):
                if not fx_type:
                    continue
                mapped = roland_mfx.map_mfx(fx_type, (), plugins=plugins, role=role, wet_only=True)
                if mapped is None:
                    report.add(s_rep, report.TODO, "Scene", f"{kind.title()} ({fx_type})",
                               "Scene bus effect type not mapped")
                    continue
                b_id = len(parts) + 1
                bkey = f"node-{len(nodes) + 1}"
                nodes.append(oscairn.effect_node(
                    bkey, _unique(mapped.display_name, nodes), mapped.plugin_id, plugins.version(mapped.plugin_id),
                    plugins.hint(mapped.plugin_id), role=role, assets=mapped.assets, item_choices=mapped.item_choices,
                ))
                states[bkey] = oscairn.NodeState(mapped.plugin_id, mapped.state)
                bp = oscairn.part(b_id, kind.title(), [bkey], [], level=1.0, pan=0.0)
                bp["input"] = {"kind": "bus", "port": 0, "zones": [], "devices": [],
                               "maxNotes": 0, "reserve": 0, "priority": 0}
                parts.append(bp)
                bus_ids[kind] = b_id
            for p_doc in players:
                p_doc["sends"] = [{"bus": bus_ids[k], "level": g}
                                  for k, g in part_sends.get(p_doc["id"], []) if k in bus_ids]

        report.add(s_rep, report.CONVERTED, "Scene", "Zones")
    elif converted_tones:
        # Single-tone (or tone-bank) Performance hosting the primary Tone
        primary = converted_tones[0]
        chain = _append_tone_chain(primary, nodes, states, plugins, 1, pending_controls)
        parts.append(oscairn.part(1, primary["name"], chain, [oscairn.zone()],
                                  level=primary["level"], pan=primary["pan"]))

    wires = oscairn.part_wires(parts, nodes)
    perf_id = oscairn.stable_id("roland-zencore-perf", os.path.abspath(path), perf_name)
    tags = ["Roland"]
    if bank.tones:
        tags.append("ZEN-Core")
    if bank.drum_kits:
        tags.append("Drums")
    if bank.sn_acoustic_tones:
        tags.append("SN-Acoustic")
    if bank.vtw_tones:
        tags.append("VTW")
    if bank.piano_tones:
        tags.append("Piano")
    if bank.ep_tones:
        tags.append("EP")
    if supported_mdla:
        tags.append("VA")
    if bank.scenes:
        tags.append("Scene")
    ext_label = ".SVD" if bank.container_kind == "SVD" else ".svz"
    doc = oscairn.performance_doc(
        oscairn.info(perf_id, perf_name, f"Converted from Roland {ext_label}", tags),
        tempo, nodes, wires, parts,
    )
    for pid, fkey, mfx_ctrls in pending_controls:
        _attach_mfx_controls(doc, pid, fkey, mfx_ctrls)

    return rep, (doc, states), sounds, assets
