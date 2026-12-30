"""Apple Logic / GarageBand EXS24 (``.exs``) -> Oscairn Sampler / Piano / EP converter.

Targets:
- ``--target sampler`` (default): emits ``org.oscairn.sampler`` (``0.15.1``) Sound (``.osound``)
  + Performance (``.oscairn``) + ``.owf`` waveform(s) + optional ``.osp`` sample packs in Format 4 ``.olib``.
- ``--target piano``: emits RFC 0052 ``org.oscairn.piano.model`` (``.opiano-model``) + ``.owf``
  + optional ``.osp`` + ``org.oscairn.piano`` Sound & Performance (``OSCS`` v1 CLAP state).
- ``--target ep``: emits RFC 0052 ``org.oscairn.ep.model`` (``.oep-model``) + ``.owf``
  + optional ``.osp`` + ``org.oscairn.ep`` Sound & Performance (``OSCS`` v1 CLAP state).
"""
import base64
import hashlib
import io
import json
import math
import os
import re
import struct
import wave

from ... import oscairn, pcm, report
from ..grandorgue import odf
from ..roland import keys as roland_keys
from ..stagekeys import convert as sk_convert, models as sk_models
from . import parser

TARGETS = ("sampler", "piano", "ep")
EP_KINDS = ("tine", "reed", "clavinet")
EP_MODES = ("sampled", "hybrid")
PEDAL_MODES = ("up", "down")

SAMPLER_PLUGIN_ID = pcm.PLUGIN_ID
SAMPLER_DEFAULT_VERSION = "0.15.4"
PIANO_PLUGIN_ID = sk_convert.PIANO_PLUGIN_ID
PIANO_MODEL_TYPE = sk_models.PIANO_MODEL_FORMAT
EP_PLUGIN_ID = sk_convert.EP_PLUGIN_ID
EP_MODEL_TYPE = sk_models.EP_MODEL_FORMAT

MAX_SAMPLE_BYTES = 128 << 20

# EXS24 filter type (0..5) -> Sampler fil_type index
_EXS_FILTER_TO_SAMPLER = {
    0: 0,   # LP24 -> LowPass2
    1: 0,   # LP18 -> LowPass2
    2: 1,   # LP12 -> LowLow
    3: 1,   # LP6  -> LowLow
    4: 7,   # HP12 -> High
    5: 11,  # BP12 -> Band1
}


def _clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def _safe_folder_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip().lstrip(".")
    return cleaned[:64] or "EXS24"


def _slugify(raw: str, fallback: str, max_len: int = 32) -> str:
    out = []
    last_dash = False
    for ch in raw.lower():
        if ch.isascii() and ch.isalnum():
            out.append(ch)
            last_dash = False
        elif out and not last_dash:
            out.append("-")
            last_dash = True
        if len(out) >= max_len:
            break
    return "".join(out).rstrip("-") or fallback


def _synth_sine_wav(rate: int = 44100, frames: int = 256) -> tuple[bytes, int, int, int]:
    """Compact 16-bit single-cycle sine WAV used only as a fallback when EXS24 WAVs are absent on disk."""
    samples = [int(round(28000.0 * math.sin(2.0 * math.pi * i / frames))) for i in range(frames)]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{frames}h", *samples))
    freq = rate / frames
    midi_f = 69.0 + 12.0 * math.log2(freq / 440.0)
    root = int(round(midi_f))
    tune_hundredths = int(round((midi_f - root) * 10000.0))
    return buf.getvalue(), frames, root, tune_hundredths


def _env_release_seconds(val_0_127: int) -> float:
    """Approximate EXS24 0..127 envelope release value to -60 dB decay time in seconds (0.05..5.0)."""
    norm = max(0.0, min(1.0, val_0_127 / 127.0))
    return round(0.05 * (100.0 ** norm), 4)


def _sampler_state_bytes(snd: dict, name: str, version: str, pooled: bool) -> bytes:
    """Serialize an ``org.oscairn.sampler`` state/snapshot (using Sampler's built-in default model)."""
    knobs = [snd["part"].get(f"knob{n}", 512) for n in range(1, 9)]
    v011 = pcm._v0_11(version)
    v4 = pcm._v4(version)
    levels = pcm.ELEMENT_LEVELS + (pcm.EXTRA_DESTINATIONS if v011 else 0) if v4 else 0
    precision = 9 if pooled else 17
    patch = (
        f'{pcm._shell(knobs, precision, 0.0, levels)} {oscairn._quoted("")} {oscairn._quoted("")} '
        + base64.b64encode(snd["blob"]).decode()
    )
    if pooled:
        hdr = pcm.HEADER6 if v011 else pcm.HEADER if v4 else pcm.HEADER3
        return f"{hdr}\n {patch}\n".encode()
    hdr = pcm.SNAPSHOT6 if v011 else pcm.SNAPSHOT if v4 else pcm.SNAPSHOT3
    return (f"{hdr}\n1 {oscairn._quoted(name)} {patch}\n" + "0\n" * (pcm.CONTEXTS - 1) + "0 " * 16 + "\n").encode()


class _ExsSampleStore:
    """Loads, validates, and optionally packs EXS24 WAV files into ``.osp`` + ``.owf`` assets."""

    def __init__(self, packs=None):
        self.packs = packs
        self.by_path: dict[str, tuple[str, odf.WavInfo]] = {}
        self.osp_assets: dict[str, str] = {}
        self.owf_assets: dict[str, bytes] = {}
        self.unpacked_count = 0
        self.pcm_bytes = 0
        self._counted: set[str] = set()

    def load_file(self, full_path: str) -> tuple[str, odf.WavInfo]:
        if full_path in self.by_path:
            return self.by_path[full_path]
        info = odf.read_wav_info(full_path)
        if self.packs is not None:
            sid, osp_path = self.packs.record(full_path)
            self.osp_assets[oscairn.SAMPLES + sid + ".osp"] = osp_path
        else:
            h = hashlib.sha256()
            with open(full_path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            sid = h.hexdigest()
            self.unpacked_count += 1
        if sid not in self._counted:
            self._counted.add(sid)
            self.pcm_bytes += info.pcm16_bytes
        self.by_path[full_path] = (sid, info)
        return sid, info

    def load_placeholder(self) -> tuple[str, int, int, int]:
        wav_bytes, frames, root, tune_hundredths = _synth_sine_wav()
        sid = hashlib.sha256(wav_bytes).hexdigest()
        return sid, frames, root, tune_hundredths

    def pack_waveform(self, banks: list[tuple]) -> str:
        wid, owf_bytes = pcm.waveform_file(banks)
        if self.packs is not None:
            self.packs.check(wid, owf_bytes)
        self.owf_assets[oscairn.WAVEFORMS + wid + ".owf"] = owf_bytes
        return wid


def _zone_to_bank(
    z: parser.ExsZone,
    sid: str,
    frames: int,
    *,
    root_override: int | None = None,
    tune_override: int | None = None,
    group: parser.ExsGroup | None = None,
) -> tuple:
    """Convert an :class:`parser.ExsZone` into a ``pcm.waveform_file`` key bank tuple."""
    start = max(0, min(z.sample_start, max(0, frames - 1)))
    end = z.sample_end if (0 < z.sample_end < frames and z.sample_end > start) else 0
    eff_end = end or frames

    loops = 1 if (z.loop_on and z.loop_start < z.loop_end <= eff_end) else 0
    lstart = z.loop_start if loops else 0
    lend = z.loop_end if loops else 0

    root = root_override if root_override is not None else z.root_key
    coarse = z.coarse_tune
    fine_hundredths = tune_override if tune_override is not None else z.fine_tune * 100

    vol_db = z.volume_db + (group.volume_db if group else 0)
    level_hundredths = _clamp(vol_db * 100, -14400, 4800)

    pan_raw = z.pan + (group.pan if group else 0)
    pan_pct = max(-100.0, min(100.0, pan_raw * 100.0 / 63.0))
    pan_hundredths = _clamp(round(pan_pct * 100), -10000, 10000)

    return (
        z.key_low,
        z.key_high,
        z.vel_low,
        z.vel_high,
        root,
        coarse,
        loops,
        bytes.fromhex(sid),
        fine_hundredths,
        level_hundredths,
        pan_hundredths,
        start,
        end,
        lstart,
        lend,
    )


def _convert_to_sampler(
    inst: parser.ExsInstrument,
    path: str,
    plugins,
    *,
    packs=None,
    samples_dir: str | None = None,
):
    root = os.path.dirname(os.path.abspath(path)) if path else None
    store = _ExsSampleStore(packs=packs)
    warnings: list[str] = list(inst.warnings)

    group_by_idx = {g.index: g for g in inst.groups}
    sample_by_idx = {s.index: s for s in inst.samples}

    # Group zones by group_index (skipping release-triggered groups with warning)
    grouped_zones: dict[int, list[parser.ExsZone]] = {}
    release_skipped = 0
    for z in inst.zones:
        grp = group_by_idx.get(z.group_index)
        if grp and grp.release_trigger:
            release_skipped += 1
            continue
        grouped_zones.setdefault(z.group_index, []).append(z)

    if release_skipped:
        warnings.append(f"{release_skipped} release-triggered zone(s) skipped")
    if not grouped_zones:
        raise parser.ExsFormatError("EXS24 instrument has no attack zones to convert")

    sampler_version = plugins.version(SAMPLER_PLUGIN_ID)
    if pcm._version(sampler_version) < pcm.V0_15_0_FROM:
        sampler_version = SAMPLER_DEFAULT_VERSION
    pooled = plugins.pooled(SAMPLER_PLUGIN_ID)

    p = inst.params
    part_params: dict[str, int] = {
        "bend_up": _clamp(p.bend_up, -48, 24),
        "bend_down": _clamp(-abs(p.bend_down), -48, 24),
        "portamento": _clamp(p.glide, 0, 127),
        "detune": _clamp(p.fine_tune, -128, 127),
    }
    for k in range(1, 9):
        part_params[f"knob{k}"] = 512

    elements: list[dict[str, int]] = []
    used_wids: list[str] = []
    resolved_samples = 0
    missing_samples = 0
    total_zones = 0

    for el_num, (gidx, zlist) in enumerate(sorted(grouped_zones.items()), 1):
        if el_num > 73:
            warnings.append(f"EXS24 group {gidx} skipped: exceeds 73-element limit")
            break
        grp = group_by_idx.get(gidx)
        banks: list[tuple] = []

        for z in zlist:
            samp = sample_by_idx.get(z.sample_index)
            resolved_path = None
            if samp is not None:
                try:
                    resolved_path = parser.resolve_sample_path(
                        root, samp, instrument_name=inst.name, samples_dir=samples_dir,
                    )
                except ValueError as exc:
                    warnings.append(f"Zone {z.name!r}: {exc}")
                    continue

            if resolved_path is not None:
                try:
                    sid, info = store.load_file(resolved_path)
                    banks.append(_zone_to_bank(z, sid, info.frames, group=grp))
                    resolved_samples += 1
                    total_zones += 1
                    continue
                except (OSError, ValueError) as exc:
                    warnings.append(f"Zone {z.name!r} WAV error: {exc}")

            # Fallback placeholder so metadata-only .exs produces a valid archive
            missing_samples += 1
            sid, frames, ph_root, ph_tune = store.load_placeholder()
            banks.append(_zone_to_bank(
                z, sid, frames,
                root_override=ph_root,
                tune_override=ph_tune + z.fine_tune * 100,
                group=grp,
            ))
            total_zones += 1

        if not banks:
            continue

        wid = store.pack_waveform(banks)
        if wid not in used_wids:
            used_wids.append(wid)
        wf_num = used_wids.index(wid) + 1

        klo = min(z.key_low for z in zlist)
        khi = max(z.key_high for z in zlist)
        vlo = min(z.vel_low for z in zlist)
        vhi = max(z.vel_high for z in zlist)
        if grp is not None:
            vlo = max(vlo, max(1, grp.vel_low))
            vhi = min(vhi, max(1, grp.vel_high))
            if vlo > vhi:
                vlo, vhi = 1, 127

        fil_type = _EXS_FILTER_TO_SAMPLER.get(p.filter_type, 0) if p.filter_on else 18  # 18 = Thru
        cutoff_127 = _clamp(round(p.filter_cutoff * 127 / 1000.0) + (grp.cutoff_offset if grp else 0), 0, 127)
        res_127 = _clamp(round(p.filter_resonance * 127 / 1000.0) + (grp.resonance_offset if grp else 0), 0, 127)
        any_oneshot = all(z.one_shot for z in zlist)

        el: dict[str, int] = {
            "element_number": el_num,
            "waveform": wf_num,
            "key_lo": klo,
            "key_hi": khi,
            "vel_lo": vlo,
            "vel_hi": vhi,
            "coarse": _clamp(p.coarse_tune, -48, 48),
            "fine": 0,
            "amp_level": _clamp(100 + p.volume_db, 0, 127),
            "amp_pan": _clamp(64 + (grp.pan if grp else 0), 0, 127),
            "receive_note_off": 0 if any_oneshot else 1,
            "alternate_group": _clamp(grp.exclusive_class, 0, 127) if grp else 0,
            "fil_type": fil_type,
            "fil_cutoff": cutoff_127,
            "fil_resonance": res_127,
            "fileg_attack": _clamp(p.env1_attack, 0, 127),
            "fileg_decay1": _clamp(p.env1_decay, 0, 127),
            "fileg_decay1_level": _clamp(p.env1_sustain, 0, 127),
            "fileg_release": _clamp(p.env1_release, 0, 127),
            "ampeg_attack": _clamp(p.env2_attack, 0, 127),
            "ampeg_decay1": _clamp(p.env2_decay, 0, 127),
            "ampeg_decay1_level": _clamp(p.env2_sustain, 0, 127),
            "ampeg_release": _clamp(p.env2_release, 0, 127),
        }
        elements.append(el)

    if not elements:
        raise parser.ExsFormatError("EXS24 instrument produced no playable elements")

    if missing_samples:
        warnings.append(
            f"{missing_samples} zone sample(s) not found on disk; bridged with neutral waveform "
            f"(pass --samples DIR if audio files are in another folder)"
        )
    if store.unpacked_count:
        warnings.append(
            f"{store.unpacked_count} unique WAV sample(s) referenced without --samplepack; "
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
    state_bytes = _sampler_state_bytes(snd, inst.name, sampler_version, pooled)

    onode = oscairn.node(
        "node-1",
        inst.name,
        SAMPLER_PLUGIN_ID,
        sampler_version,
        plugins.hint(SAMPLER_PLUGIN_ID),
        outputs=plugins.outputs.get(SAMPLER_PLUGIN_ID),
    )
    states = {
        "node-1": oscairn.NodeState(SAMPLER_PLUGIN_ID, state_bytes, pool=pooled, name=inst.name),
    }

    desc = f"Converted from EXS24 ({total_zones} zones, {len(elements)} element(s))"
    tags = ["EXS24", "Logic", "Sampler"]
    sid = oscairn.stable_id("exs24-sound", os.path.abspath(path), inst.name)
    sdoc = oscairn.sound_doc(oscairn.info(sid, inst.name, desc, tags), onode)

    parts = [oscairn.part(1, inst.name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
    wires = oscairn.part_wires(parts, [onode])
    pid = oscairn.stable_id("exs24-perf", os.path.abspath(path), inst.name)
    pdoc = oscairn.performance_doc(oscairn.info(pid, inst.name, desc, tags), 120.0, [onode], wires, parts)

    assets: dict[str, bytes | str] = {}
    assets.update(store.osp_assets)
    assets.update(store.owf_assets)

    rep = report.Report(path, inst.name)
    part_rep = rep.part(0, inst.name, "EXS24")
    part_rep["target"] = SAMPLER_PLUGIN_ID
    report.add(part_rep, report.CONVERTED, "EXS24", "Zones", f"{total_zones} zone(s), {len(elements)} element(s)")
    report.add(part_rep, report.CONVERTED, "EXS24", "Samples", f"{resolved_samples} resolved, {missing_samples} bridged")
    for w in warnings:
        report.add(part_rep, report.APPROXIMATED, "EXS24", "Instrument", w)

    return rep, (pdoc, states), [(sdoc, states)], assets


def _collect_model_banks(
    inst: parser.ExsInstrument,
    root: str | None,
    store: _ExsSampleStore,
    samples_dir: str | None,
    warnings: list[str],
) -> tuple[list[tuple], int, int]:
    """Collect deduplicated key/velocity banks for ``.opiano-model`` / ``.oep-model``."""
    group_by_idx = {g.index: g for g in inst.groups}
    sample_by_idx = {s.index: s for s in inst.samples}
    banks: list[tuple] = []
    seen_kv: set[tuple[int, int, int, int]] = set()
    resolved = 0
    missing = 0

    for z in inst.zones:
        grp = group_by_idx.get(z.group_index)
        if grp and grp.release_trigger:
            continue
        kv = (z.key_low, z.key_high, z.vel_low, z.vel_high)
        if kv in seen_kv:
            continue
        samp = sample_by_idx.get(z.sample_index)
        if samp is None:
            missing += 1
            continue
        try:
            full = parser.resolve_sample_path(root, samp, instrument_name=inst.name, samples_dir=samples_dir)
        except ValueError as exc:
            warnings.append(f"Zone {z.name!r}: {exc}")
            continue
        if full is None:
            missing += 1
            continue
        try:
            sid, info = store.load_file(full)
        except (OSError, ValueError) as exc:
            warnings.append(f"Zone {z.name!r} WAV error: {exc}")
            continue
        seen_kv.add(kv)
        banks.append(_zone_to_bank(z, sid, info.frames, group=grp))
        resolved += 1

    return banks, resolved, missing


def _convert_to_piano(
    inst: parser.ExsInstrument,
    path: str,
    plugins,
    *,
    packs=None,
    samples_dir: str | None = None,
    pedal: str = "up",
):
    if pedal not in PEDAL_MODES:
        raise ValueError(f"pedal must be one of {PEDAL_MODES}, got {pedal!r}")
    root = os.path.dirname(os.path.abspath(path)) if path else None
    store = _ExsSampleStore(packs=packs)
    warnings: list[str] = list(inst.warnings)

    banks, resolved, missing = _collect_model_banks(inst, root, store, samples_dir, warnings)
    damper_s = _env_release_seconds(inst.params.env2_release)

    model_id = f"org.oscairn.converted.exs24-piano-{_slugify(inst.name, 'piano', 28)}"
    if banks:
        wid = store.pack_waveform(banks)
        source_mode = "sampled" if pedal == "down" else "hybrid"
        model_doc: dict = {
            "format": PIANO_MODEL_TYPE,
            "version": 1,
            "info": oscairn.info(model_id, inst.name, f"Converted from EXS24 ({resolved} sampled zones)", ("Piano", "EXS24")),
            "source": source_mode,
            "notes": {"waveform": wid, "pedal": pedal},
            "level": [[60, 0.0]],
            "tuning": {"stretch": [[60, 0.0]]},
            "damper": {"time": [[60, damper_s]]},
        }
    else:
        warnings.append("no EXS24 WAV samples found on disk; emitted modeled acoustic piano fallback")
        model_doc = {
            "format": PIANO_MODEL_TYPE,
            "version": 1,
            "info": oscairn.info(model_id, inst.name, "Converted from EXS24 (modeled fallback)", ("Piano", "EXS24")),
            "source": "modeled",
            "damper": {"time": [[60, damper_s]]},
        }

    if store.unpacked_count:
        warnings.append(
            f"{store.unpacked_count} unique WAV sample(s) referenced without --samplepack; "
            f"pass --samplepack to embed .osp sample packs"
        )

    model_bytes = (json.dumps(model_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    model_sha256 = hashlib.sha256(model_bytes).hexdigest()
    model_folder = f"{_safe_folder_stem(inst.name)}.opiano-model"
    model_rel_path = f"Items/{PIANO_MODEL_TYPE}/{model_folder}/model.json"

    assets: dict[str, bytes | str] = {model_rel_path: model_bytes}
    assets.update(store.osp_assets)
    assets.update(store.owf_assets)

    params = dict(sk_convert.PIANO_DEFAULTS)
    params[1] = float(max(-24.0, min(12.0, inst.params.volume_db)))
    params[3] = float(max(-50.0, min(50.0, inst.params.fine_tune)))
    state_body = {"model": {"type": PIANO_MODEL_TYPE, "id": model_id, "sha256": model_sha256}}
    state_bytes = roland_keys.encode_oscs_state(params, state_body)

    item_choices = [{"picker": "model", "type": PIANO_MODEL_TYPE, "id": model_id, "sha256": model_sha256}]
    node_assets = [oscairn.model_asset(PIANO_MODEL_TYPE, model_id, model_sha256)]
    pver = plugins.version(PIANO_PLUGIN_ID)

    onode = oscairn.node(
        "node-1", inst.name, PIANO_PLUGIN_ID, pver, plugins.hint(PIANO_PLUGIN_ID),
        assets=node_assets, outputs=plugins.outputs.get(PIANO_PLUGIN_ID), item_choices=item_choices,
    )
    states = {"node-1": oscairn.NodeState(PIANO_PLUGIN_ID, state_bytes, pool=plugins.pooled(PIANO_PLUGIN_ID), name=inst.name)}

    desc = f"Converted from EXS24 ({model_doc['source']} piano, {resolved} sampled zone(s))"
    tags = ["EXS24", "Piano"]
    sid = oscairn.stable_id("exs24-piano-sound", os.path.abspath(path), inst.name)
    sdoc = oscairn.sound_doc(oscairn.info(sid, inst.name, desc, tags), onode)

    parts = [oscairn.part(1, inst.name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
    wires = oscairn.part_wires(parts, [onode])
    pid = oscairn.stable_id("exs24-piano-perf", os.path.abspath(path), inst.name)
    pdoc = oscairn.performance_doc(oscairn.info(pid, inst.name, desc, tags), 120.0, [onode], wires, parts)

    rep = report.Report(path, inst.name)
    part_rep = rep.part(0, inst.name, "EXS24 -> Piano")
    part_rep["target"] = PIANO_PLUGIN_ID
    report.add(part_rep, report.CONVERTED, "EXS24", "Model", f"{model_doc['source']} .opiano-model ({resolved} zones)")
    for w in warnings:
        report.add(part_rep, report.APPROXIMATED, "EXS24", "Piano", w)

    return rep, (pdoc, states), [(sdoc, states)], assets


def _convert_to_ep(
    inst: parser.ExsInstrument,
    path: str,
    plugins,
    *,
    packs=None,
    samples_dir: str | None = None,
    ep_kind: str = "tine",
    ep_mode: str = "sampled",
):
    if ep_kind not in EP_KINDS:
        raise ValueError(f"ep_kind must be one of {EP_KINDS}, got {ep_kind!r}")
    if ep_mode not in EP_MODES:
        raise ValueError(f"ep_mode must be one of {EP_MODES}, got {ep_mode!r}")

    root = os.path.dirname(os.path.abspath(path)) if path else None
    store = _ExsSampleStore(packs=packs)
    warnings: list[str] = list(inst.warnings)

    banks, resolved, missing = _collect_model_banks(inst, root, store, samples_dir, warnings)
    damper_s = _env_release_seconds(inst.params.env2_release)

    kind_idx = {"tine": 0, "reed": 1, "clavinet": 2}[ep_kind]
    kind_label = {"tine": "Tine", "reed": "Reed", "clavinet": "Clavinet"}[ep_kind]
    model_id = f"org.oscairn.converted.exs24-ep-{_slugify(inst.name, 'ep', 28)}"
    info = oscairn.info(model_id, inst.name, f"Converted from EXS24 ({kind_label} EP)", ("Electric Piano", kind_label, "EXS24"))
    info["fits"] = {"type": kind_idx}

    if banks:
        wid = store.pack_waveform(banks)
        model_doc: dict = {
            "format": EP_MODEL_TYPE,
            "version": 1,
            "info": info,
            "source": ep_mode,
            "notes": {"waveform": wid},
            "damper": damper_s,
        }
    else:
        warnings.append("no EXS24 WAV samples found on disk; emitted modeled electric piano fallback")
        model_doc = {
            "format": EP_MODEL_TYPE,
            "version": 1,
            "info": info,
            "source": "modeled",
            "damper": damper_s,
        }

    if store.unpacked_count:
        warnings.append(
            f"{store.unpacked_count} unique WAV sample(s) referenced without --samplepack; "
            f"pass --samplepack to embed .osp sample packs"
        )

    model_bytes = (json.dumps(model_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    model_sha256 = hashlib.sha256(model_bytes).hexdigest()
    model_folder = f"{_safe_folder_stem(inst.name)}.oep-model"
    model_rel_path = f"Items/{EP_MODEL_TYPE}/{model_folder}/model.json"

    assets: dict[str, bytes | str] = {model_rel_path: model_bytes}
    assets.update(store.osp_assets)
    assets.update(store.owf_assets)

    params = dict(sk_convert.EP_DEFAULTS)
    params[1] = float(kind_idx)
    params[2] = float(max(-24.0, min(12.0, inst.params.volume_db)))
    params[18] = float(max(0, min(24, inst.params.bend_up)))
    state_body = {"model": {"type": EP_MODEL_TYPE, "id": model_id, "sha256": model_sha256}}
    state_bytes = roland_keys.encode_oscs_state(params, state_body)

    item_choices = [{"picker": "model", "type": EP_MODEL_TYPE, "id": model_id, "sha256": model_sha256}]
    node_assets = [oscairn.model_asset(EP_MODEL_TYPE, model_id, model_sha256)]
    epver = plugins.version(EP_PLUGIN_ID)

    onode = oscairn.node(
        "node-1", inst.name, EP_PLUGIN_ID, epver, plugins.hint(EP_PLUGIN_ID),
        assets=node_assets, outputs=plugins.outputs.get(EP_PLUGIN_ID), item_choices=item_choices,
    )
    states = {"node-1": oscairn.NodeState(EP_PLUGIN_ID, state_bytes, pool=plugins.pooled(EP_PLUGIN_ID), name=inst.name)}

    desc = f"Converted from EXS24 ({model_doc['source']} {kind_label} EP, {resolved} sampled zone(s))"
    tags = ["EXS24", "Electric Piano", kind_label]
    sid = oscairn.stable_id("exs24-ep-sound", os.path.abspath(path), inst.name)
    sdoc = oscairn.sound_doc(oscairn.info(sid, inst.name, desc, tags), onode)

    parts = [oscairn.part(1, inst.name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
    wires = oscairn.part_wires(parts, [onode])
    pid = oscairn.stable_id("exs24-ep-perf", os.path.abspath(path), inst.name)
    pdoc = oscairn.performance_doc(oscairn.info(pid, inst.name, desc, tags), 120.0, [onode], wires, parts)

    rep = report.Report(path, inst.name)
    part_rep = rep.part(0, inst.name, f"EXS24 -> EP ({kind_label})")
    part_rep["target"] = EP_PLUGIN_ID
    report.add(part_rep, report.CONVERTED, "EXS24", "Model", f"{model_doc['source']} .oep-model ({resolved} zones)")
    for w in warnings:
        report.add(part_rep, report.APPROXIMATED, "EXS24", "EP", w)

    return rep, (pdoc, states), [(sdoc, states)], assets


def convert_exs(
    data: bytes,
    path: str,
    plugins,
    *,
    target: str = "sampler",
    packs=None,
    samples_dir: str | None = None,
    pedal: str = "up",
    ep_kind: str = "tine",
    ep_mode: str = "sampled",
):
    """Convert one EXS24 ``.exs`` buffer into ``(report, (doc, states), sounds, assets)``."""
    if target not in TARGETS:
        raise ValueError(f"target must be one of {TARGETS}, got {target!r}")
    inst = parser.parse_exs(data, source_name=path)
    if target == "piano":
        return _convert_to_piano(inst, path, plugins, packs=packs, samples_dir=samples_dir, pedal=pedal)
    if target == "ep":
        return _convert_to_ep(inst, path, plugins, packs=packs, samples_dir=samples_dir, ep_kind=ep_kind, ep_mode=ep_mode)
    return _convert_to_sampler(inst, path, plugins, packs=packs, samples_dir=samples_dir)
