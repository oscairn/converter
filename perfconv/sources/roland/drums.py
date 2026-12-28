"""Roland ZEN-Core Drum Kit (``DKIT`` / ``DRUM``) parser, packer, and Oscairn Sampler converter.

Decodes Roland ZEN-Core Drum Kits (up to 88 keys with up to 4 velocity-layered wave
partials per key, mute groups, one-shot/gated note-off, TVF, TVA, per-key EQ, Comp+EQ
group routing, and kit MFX) and converts them to ``org.oscairn.sampler`` Drum Kit Sounds
(``part["drum_kit"] = 1``, up to 73 active drum key elements).
"""
from dataclasses import dataclass, field
import math
import struct

from ... import oscairn, report
from . import calibration, svz, zencore

# Binary layout for DKIT / DRUM chunks (little-endian, versioned, fail-soft)
# Header: 16s name, B level (0..127), B comp_eq_mask (bit0..5), B key_count, B reserved
_DKIT_HEAD_FMT = "<16sBBBB"
_DKIT_HEAD_SIZE = struct.calcsize(_DKIT_HEAD_FMT)

# Drum Key header:
# B key (0..127), 16s name, B flags (bit0=enabled, bit1=receive_note_off, bit2=assign_single),
# B mute_group (0..31), B level (0..127), b pan (-63..63), B pan_random (0..127),
# b coarse (-48..48), b fine (-50..50), b vel_sens (-63..63),
# B tvf_type (0..6), H tvf_cutoff (0..1023), H tvf_res (0..1023), b tvf_vel_sens (-63..63),
# 4B tva_times, 4B tva_levels,
# b eq_low (-12..12), b eq_mid (-12..12), b eq_high (-12..12),
# B comp_eq_group (0..6), B chorus_send (0..127), B reverb_send (0..127), B partial_count (0..4)
_DKEY_FMT = "<B16sBBBbBbbbBHHb4B4BbbbBBBB"
_DKEY_SIZE = struct.calcsize(_DKEY_FMT)

# Drum Key Wave Partial (up to 4 velocity layers per key):
# B wave_bank (0=ROM,1=User,2=Embedded), H wave_id_l, H wave_id_r, b wave_gain (-6..12),
# B vel_low (1..127), B vel_high (1..127), b coarse (-48..48), b fine (-50..50),
# B level (0..127), b pan (-63..63)
_DPART_FMT = "<BHHbBBbbBb"
_DPART_SIZE = struct.calcsize(_DPART_FMT)


@dataclass
class DrumKeyPartial:
    """One velocity-layered wave partial inside a ZEN-Core Drum Kit key (1..4)."""

    wave_bank: str = "ROM"
    wave_id_l: int = 0
    wave_id_r: int = 0
    wave_gain: int = 0
    vel_low: int = 1
    vel_high: int = 127
    coarse_tune: int = 0
    fine_tune: int = 0
    level: int = 127
    pan: int = 0


@dataclass
class DrumKey:
    """One percussion key slot inside a ZEN-Core Drum Kit."""

    key: int = 36
    name: str = "Kick"
    enabled: bool = True
    receive_note_off: bool = False
    assign_single: bool = False
    mute_group: int = 0
    level: int = 110
    pan: int = 0
    pan_random: int = 0
    coarse_tune: int = 0
    fine_tune: int = 0
    vel_sens: int = 32
    tvf_type: str = "LPF"
    tvf_cutoff: int = 1023
    tvf_resonance: int = 0
    tvf_vel_sens: int = 0
    tva_env_times: tuple[int, int, int, int] = (0, 32, 64, 32)
    tva_env_levels: tuple[int, int, int, int] = (127, 96, 0, 0)
    eq_low_db: int = 0
    eq_mid_db: int = 0
    eq_high_db: int = 0
    comp_eq_group: int = 0
    chorus_send: int = 0
    reverb_send: int = 24
    partials: list[DrumKeyPartial] = field(default_factory=list)


@dataclass
class DrumKit:
    """Typed IR for a Roland ZEN-Core Drum Kit (``DKIT`` / ``DRUM``)."""

    name: str = "Standard Kit"
    level: int = 100
    comp_eq_switches: tuple[bool, bool, bool, bool, bool, bool] = (False, False, False, False, False, False)
    keys: list[DrumKey] = field(default_factory=list)
    mfx: zencore.MfxBlock = field(default_factory=zencore.MfxBlock)


def _clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def _ascii(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()


def _pad_ascii(text: str, length: int = 16) -> bytes:
    return text.encode("ascii", errors="replace")[:length].ljust(length, b"\x00")


def parse_dkit(data: bytes, default_name: str = "") -> DrumKit:
    """Parse a ``DKIT`` / ``DRUM`` chunk payload into a :class:`DrumKit`."""
    if len(data) < _DKIT_HEAD_SIZE:
        raise svz.SvzFormatError(f"DKIT chunk too short ({len(data)} < {_DKIT_HEAD_SIZE})")
    raw_name, level, comp_mask, key_count, _res = struct.unpack_from(_DKIT_HEAD_FMT, data, 0)
    pos = _DKIT_HEAD_SIZE

    keys: list[DrumKey] = []
    for _ in range(min(key_count, 88)):
        if pos + _DKEY_SIZE > len(data):
            raise svz.SvzFormatError(f"DKIT chunk truncated while reading drum key {len(keys) + 1}")
        vals = struct.unpack_from(_DKEY_FMT, data, pos)
        pos += _DKEY_SIZE
        (note, kname, flags, mute_grp, klvl, kpan, pan_rnd, coarse, fine, vsens,
         ft, fcut, fres, fvel) = vals[:14]
        tva_t = tuple(vals[14:18])
        tva_l = tuple(vals[18:22])
        eq_l, eq_m, eq_h, ceq_grp, csend, rsend, pcount = vals[22:29]

        partials: list[DrumKeyPartial] = []
        for _ in range(min(pcount, 4)):
            if pos + _DPART_SIZE > len(data):
                raise svz.SvzFormatError(f"DKIT chunk truncated while reading partial for key {note}")
            (wb, wid_l, wid_r, wgain, vlo, vhi, pc, pf, plvl, ppan) = struct.unpack_from(_DPART_FMT, data, pos)
            pos += _DPART_SIZE
            partials.append(DrumKeyPartial(
                wave_bank=zencore.WAVE_BANKS.get(wb, "ROM"),
                wave_id_l=wid_l,
                wave_id_r=wid_r,
                wave_gain=wgain,
                vel_low=_clamp(vlo, 1, 127),
                vel_high=_clamp(vhi, 1, 127),
                coarse_tune=_clamp(pc, -48, 48),
                fine_tune=_clamp(pf, -50, 50),
                level=_clamp(plvl, 0, 127),
                pan=_clamp(ppan, -63, 63),
            ))

        keys.append(DrumKey(
            key=_clamp(note, 0, 127),
            name=_ascii(kname) or f"Key {note}",
            enabled=bool(flags & 0x01),
            receive_note_off=bool(flags & 0x02),
            assign_single=bool(flags & 0x04),
            mute_group=_clamp(mute_grp, 0, 31),
            level=_clamp(klvl, 0, 127),
            pan=_clamp(kpan, -63, 63),
            pan_random=_clamp(pan_rnd, 0, 127),
            coarse_tune=_clamp(coarse, -48, 48),
            fine_tune=_clamp(fine, -50, 50),
            vel_sens=_clamp(vsens, -63, 63),
            tvf_type=zencore.TVF_TYPES.get(ft, "LPF"),
            tvf_cutoff=_clamp(fcut, 0, 1023),
            tvf_resonance=_clamp(fres, 0, 1023),
            tvf_vel_sens=_clamp(fvel, -63, 63),
            tva_env_times=tva_t,
            tva_env_levels=tva_l,
            eq_low_db=_clamp(eq_l, -12, 12),
            eq_mid_db=_clamp(eq_m, -12, 12),
            eq_high_db=_clamp(eq_h, -12, 12),
            comp_eq_group=_clamp(ceq_grp, 0, 6),
            chorus_send=_clamp(csend, 0, 127),
            reverb_send=_clamp(rsend, 0, 127),
            partials=partials,
        ))

    mfx = zencore.MfxBlock()
    if pos + 8 <= len(data) and data[pos:pos + 4] == b"MFXa":
        mfx_size = struct.unpack_from("<I", data, pos + 4)[0]
        if pos + 8 + mfx_size <= len(data):
            mfx = zencore._decode_mfx(data[pos + 8:pos + 8 + mfx_size])

    return DrumKit(
        name=_ascii(raw_name) or default_name or "Standard Kit",
        level=_clamp(level, 0, 127),
        comp_eq_switches=tuple(bool(comp_mask & (1 << i)) for i in range(6)),
        keys=keys,
        mfx=mfx,
    )


def pack_dkit(kit: DrumKit) -> bytes:
    """Serialize a :class:`DrumKit` into a ``DKIT`` chunk payload."""
    comp_mask = sum((1 << i) for i, on in enumerate(kit.comp_eq_switches[:6]) if on)
    out = bytearray(struct.pack(
        _DKIT_HEAD_FMT,
        _pad_ascii(kit.name, 16),
        _clamp(kit.level, 0, 127),
        comp_mask,
        min(len(kit.keys), 88),
        0,
    ))
    for dk in kit.keys[:88]:
        flags = (1 if dk.enabled else 0) | (2 if dk.receive_note_off else 0) | (4 if dk.assign_single else 0)
        parts = dk.partials[:4]
        out.extend(struct.pack(
            _DKEY_FMT,
            _clamp(dk.key, 0, 127),
            _pad_ascii(dk.name, 16),
            flags,
            _clamp(dk.mute_group, 0, 31),
            _clamp(dk.level, 0, 127),
            _clamp(dk.pan, -63, 63),
            _clamp(dk.pan_random, 0, 127),
            _clamp(dk.coarse_tune, -48, 48),
            _clamp(dk.fine_tune, -50, 50),
            _clamp(dk.vel_sens, -63, 63),
            zencore.TVF_TYPE_IDS.get(dk.tvf_type, 1),
            _clamp(dk.tvf_cutoff, 0, 1023),
            _clamp(dk.tvf_resonance, 0, 1023),
            _clamp(dk.tvf_vel_sens, -63, 63),
            *(_clamp(t, 0, 127) for t in dk.tva_env_times[:4]),
            *(_clamp(lv, 0, 127) for lv in dk.tva_env_levels[:4]),
            _clamp(dk.eq_low_db, -12, 12),
            _clamp(dk.eq_mid_db, -12, 12),
            _clamp(dk.eq_high_db, -12, 12),
            _clamp(dk.comp_eq_group, 0, 6),
            _clamp(dk.chorus_send, 0, 127),
            _clamp(dk.reverb_send, 0, 127),
            len(parts),
        ))
        for dp in parts:
            out.extend(struct.pack(
                _DPART_FMT,
                zencore.WAVE_BANK_IDS.get(dp.wave_bank, 0),
                dp.wave_id_l,
                dp.wave_id_r,
                _clamp(dp.wave_gain, -6, 12),
                _clamp(dp.vel_low, 1, 127),
                _clamp(dp.vel_high, 1, 127),
                _clamp(dp.coarse_tune, -48, 48),
                _clamp(dp.fine_tune, -50, 50),
                _clamp(dp.level, 0, 127),
                _clamp(dp.pan, -63, 63),
            ))
    if kit.mfx and not kit.mfx.bypass and kit.mfx.mfx_type != 0:
        out.extend(svz.pack_chunk("MFXa", zencore._encode_mfx(kit.mfx)))
    return bytes(out)


def _synth_drum_placeholder_wav(note: int) -> tuple[bytes, int]:
    """Generate a compact, playable percussive one-shot WAV when a ROM drum wave is unresolved."""
    from . import convert as roland_convert
    sr = 44100
    n = 1024
    state = (0x9E3779B9 ^ (note * 2654435761)) & 0xFFFFFFFF
    samples = []
    # Shape transient by GM percussion range (kick < 37, snare 37..40, hat/cymbal 42..59, tom/other)
    if note <= 36:
        f0, f1, noise_mix, decay = 140.0, 48.0, 0.08, 0.012
    elif note in (37, 38, 39, 40):
        f0, f1, noise_mix, decay = 210.0, 160.0, 0.65, 0.018
    elif note in (42, 44, 46, 49, 51, 52, 55, 57, 59):
        f0, f1, noise_mix, decay = 4800.0, 3200.0, 0.92, 0.025
    else:
        f0, f1, noise_mix, decay = 180.0 + (note % 12) * 22.0, 110.0, 0.15, 0.015

    phase = 0.0
    for i in range(n):
        t = i / float(sr)
        env = math.exp(-t / decay)
        freq = f1 + (f0 - f1) * math.exp(-t / 0.005)
        phase += 2.0 * math.pi * freq / sr
        tone_s = math.sin(phase)
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        noise_s = ((state >> 16) - 32768) / 32768.0
        s = env * ((1.0 - noise_mix) * tone_s + noise_mix * noise_s)
        samples.append(_clamp(round(s * 26000.0), -32767, 32767))
    return roland_convert._encode_wav_pcm16(samples, sr, 1), n


def _resolve_drum_key_waveform(dk: DrumKey, embedded_by_id: dict[int, svz.WaveHeader],
                               embedded_pcm: dict[int, bytes], waves_dir: str | None,
                               store, part_report: dict) -> str:
    """Pack up to 4 velocity-layered partials of a DrumKey into one canonical ``.owf`` waveform."""
    from . import convert as roland_convert
    partials = dk.partials or [DrumKeyPartial(wave_bank="ROM", wave_id_l=0, vel_low=1, vel_high=127)]
    banks = []

    for dp in partials[:4]:
        vlo, vhi = _clamp(dp.vel_low, 1, 127), _clamp(dp.vel_high, 1, 127)
        if vlo > vhi:
            vlo, vhi = vhi, vlo
        wid_l = dp.wave_id_l
        level_cb = _clamp(round(dp.wave_gain * 100 + (dp.level - 127) * 20), -14400, 4800)
        pan_cb = _clamp(round(dp.pan * 10000 / 63.0), -10000, 10000)
        tune_cb = _clamp(round(dp.fine_tune * 100), -10000, 10000)
        tr = _clamp(dp.coarse_tune, -128, 127)

        if wid_l in embedded_by_id:
            hdr = embedded_by_id[wid_l]
            wav_bytes, frames = roland_convert._embedded_wave_to_wav(hdr, embedded_pcm.get(wid_l, b""))
            sid = store.pack_wav_bytes(wav_bytes)
            loop = 1 if hdr.loop_mode and 0 <= hdr.loop_start < hdr.loop_end <= frames else 0
            ls, le = (hdr.loop_start, hdr.loop_end) if loop else (0, 0)
            banks.append((dk.key, dk.key, vlo, vhi, dk.key, tr, loop, bytes.fromhex(sid),
                          tune_cb, level_cb, pan_cb, 0, 0, ls, le))
            continue

        resolved_wid = roland_convert._resolve_wave_from_dir(waves_dir, wid_l, store)
        if resolved_wid is not None:
            # Reuse sample IDs from resolved waveform if single-bank, else return directly
            if len(partials) == 1:
                return resolved_wid
            wf_data = store.waveforms[resolved_wid]
            sid_bytes = wf_data[20:52]
            banks.append((dk.key, dk.key, vlo, vhi, dk.key, tr, 0, sid_bytes,
                          tune_cb, level_cb, pan_cb, 0, 0, 0, 0))
            continue

        if wid_l:
            part_report.setdefault("zencore_rom_waves_missing", []).append(wid_l)
            report.add(part_report, report.DROPPED, f"DrumKey[{dk.key}]", "WaveID",
                       f"ROM wave #{wid_l} not resolved (pass --waves DIR; bridged with percussive placeholder)", wid_l)
        wav_bytes, _frames = _synth_drum_placeholder_wav(dk.key)
        sid = store.pack_wav_bytes(wav_bytes)
        banks.append((dk.key, dk.key, vlo, vhi, dk.key, tr, 0, bytes.fromhex(sid),
                      tune_cb, level_cb, pan_cb, 0, 0, 0, 0))

    return store.pack_waveform(banks)


def convert_drum_kit(kit: DrumKit, embedded_by_id: dict[int, svz.WaveHeader],
                     embedded_pcm: dict[int, bytes], plugins, store, part_report: dict,
                     waves_dir: str | None = None, with_effects: bool = True,
                     key_assign: str = "source") -> dict:
    """Convert a :class:`DrumKit` into an ``org.oscairn.sampler`` Drum Kit Sound + optional MFX."""
    from ... import pcm
    from . import convert as roland_convert, mfx as roland_mfx

    part_report["target"] = pcm.PLUGIN_ID
    sampler_version = plugins.version(pcm.PLUGIN_ID)
    pooled = plugins.pooled(pcm.PLUGIN_ID)
    native_1c = pcm._v0_15_0(sampler_version)
    max_elements = pcm.LIMITS["elements"] if pcm._v0_13_4(sampler_version) else pcm.LIMITS_0_13_3["elements"]

    part_params: dict[str, int] = {
        "drum_kit": 1,
        "key_assign": 0 if key_assign == "single" else 1,
    }
    for k in range(1, 9):
        part_params[f"knob{k}"] = 512

    active_keys = [dk for dk in kit.keys if dk.enabled]
    if not active_keys:
        active_keys = [DrumKey(key=36, name="Kick", enabled=True)]

    if len(active_keys) > max_elements:
        report.add(part_report, report.DROPPED, "DrumKit", "Keys",
                   f"Kit has {len(active_keys)} active keys; Sampler holds {max_elements}; extra keys omitted",
                   len(active_keys))
        active_keys = active_keys[:max_elements]

    elements: list[dict[str, int]] = []
    used_wids: list[str] = []
    tvf_table = roland_convert._TVF_TO_FIL_TYPE_1C if native_1c else roland_convert._TVF_TO_FIL_TYPE

    for idx, dk in enumerate(active_keys, 1):
        wid = _resolve_drum_key_waveform(dk, embedded_by_id, embedded_pcm, waves_dir, store, part_report)
        if wid not in used_wids:
            used_wids.append(wid)
        wf_num = used_wids.index(wid) + 1

        fil_type = tvf_table.get((dk.tvf_type, "-24dB"), 0)
        el: dict[str, int] = {
            "element_number": idx,
            "waveform": wf_num,
            "key_lo": _clamp(dk.key, 0, 127),
            "key_hi": _clamp(dk.key, 0, 127),
            "vel_lo": 1,
            "vel_hi": 127,
            "receive_note_off": 1 if dk.receive_note_off else 0,
            "alternate_group": _clamp(dk.mute_group, 0, 31),
            "coarse": _clamp(dk.coarse_tune, -48, 48),
            "fine": _clamp(dk.fine_tune, -64, 63),
            "fil_type": fil_type,
            "fil_cutoff": calibration.calibrate_tvf_cutoff(dk.tvf_cutoff, native_1c=native_1c),
            "fil_resonance": calibration.calibrate_tvf_resonance(dk.tvf_resonance, native_1c=native_1c),
            "fil_velsens": _clamp(dk.tvf_vel_sens, -64, 63),
            "amp_level": _clamp(dk.level, 0, 127),
            "amp_velsens": _clamp(dk.vel_sens, -64, 63),
            "amp_pan": _clamp(64 + dk.pan, 0, 127),
            "pan_random": _clamp(dk.pan_random, 0, 127),
            "ampeg_attack": calibration.calibrate_env_time(dk.tva_env_times[0], native_1c=native_1c),
            "ampeg_decay1": calibration.calibrate_env_time(dk.tva_env_times[1], native_1c=native_1c),
            "ampeg_decay2": calibration.calibrate_env_time(dk.tva_env_times[2], native_1c=native_1c),
            "ampeg_release": calibration.calibrate_env_time(dk.tva_env_times[3], native_1c=native_1c),
            "ampeg_attack_level": _clamp(dk.tva_env_levels[0], 0, 127),
            "ampeg_decay1_level": _clamp(dk.tva_env_levels[1], 0, 127),
            "ampeg_decay2_level": _clamp(dk.tva_env_levels[2], 0, 127),
        }
        if pcm._v0_11(sampler_version):
            el["key_assign"] = 0 if (key_assign == "single" or dk.assign_single) else 1

        # Per-key EQ -> Sampler 2-band peaking/shelving Element EQ (eq_type=1)
        if dk.eq_low_db or dk.eq_high_db or dk.eq_mid_db:
            el["eq_type"] = 1
            el["eq_freq1"] = 14  # ~120 Hz low shelf/band
            el["eq_gain1"] = _clamp(64 + dk.eq_low_db * 4, 0, 127)
            el["eq_freq2"] = 48  # ~5 kHz high shelf/band
            el["eq_gain2"] = _clamp(64 + dk.eq_high_db * 4, 0, 127)

        elements.append(el)

    report.add(part_report, report.CONVERTED, "DrumKit", f"Keys ({len(elements)})")
    if any(dk.mute_group for dk in active_keys):
        report.add(part_report, report.CONVERTED, "DrumKit", "Mute Groups")

    snd = {
        "part": part_params,
        "elements": elements,
        "regions": [],
        "waveform_ids": used_wids,
    }
    snd["blob"] = pcm.blob(snd, [], version=sampler_version)
    model_id = pcm.MODEL_ROLAND_ZENCORE if native_1c else None
    sampler_state = roland_convert._sampler_state_bytes(snd, kit.name, sampler_version, pooled, model_id=model_id)
    sampler_assets = (
        [oscairn.model_asset(pcm.MODEL_ITEM_TYPE, pcm.MODEL_ROLAND_ZENCORE, pcm.MODEL_ROLAND_ZENCORE_SHA256)]
        if native_1c else []
    )

    mapped_mfx = roland_mfx.convert_mfx(kit.mfx, plugins, part_report, role="insertion-a") if with_effects else None

    return {
        "engine": "ZEN-Core",
        "name": kit.name,
        "category": "Drums",
        "level": _clamp(kit.level, 0, 127) / 127.0,
        "pan": 0.0,
        "sampler_state": sampler_state,
        "sampler_assets": sampler_assets,
        "sampler_version": sampler_version,
        "pooled": pooled,
        "waveform_ids": used_wids,
        "assets": store.archive_assets(used_wids),
        "mfx": mapped_mfx,
        "mfx_controls": [],
    }
