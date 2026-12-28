"""Korg Multisample (``.kmp`` + ``.ksf``) -> Oscairn Sampler / Piano / EP converter.

Targets:
- ``--target sampler`` (default): emits ``org.oscairn.sampler`` (``0.15.1``) Sound (``.osound``)
  + Performance (``.oscairn``) + ``.owf`` waveform(s) + optional ``.osp`` sample packs in Format 4 ``.olib``.
- ``--target piano``: emits RFC 0052 ``org.oscairn.piano.model`` (``.opiano-model``) + ``.owf``
  + optional ``.osp`` + ``org.oscairn.piano`` Sound & Performance (``OSCS`` v1 CLAP state).
- ``--target ep``: emits RFC 0052 ``org.oscairn.ep.model`` (``.oep-model``) + ``.owf``
  + optional ``.osp`` + ``org.oscairn.ep`` Sound & Performance (``OSCS`` v1 CLAP state).
"""
import hashlib
import json
import os
import re
import tempfile

from ... import oscairn, pcm, report
from ..exs24 import convert as exs_convert
from ..roland import keys as roland_keys
from ..stagekeys import convert as sk_convert, models as sk_models
from . import kmp

TARGETS = ("sampler", "piano", "ep")
EP_KINDS = ("tine", "reed", "clavinet")
EP_MODES = ("sampled", "hybrid")
PEDAL_MODES = ("up", "down")

SAMPLER_PLUGIN_ID = pcm.PLUGIN_ID
SAMPLER_DEFAULT_VERSION = "0.15.1"
PIANO_PLUGIN_ID = sk_convert.PIANO_PLUGIN_ID
PIANO_MODEL_TYPE = sk_models.PIANO_MODEL_FORMAT
EP_PLUGIN_ID = sk_convert.EP_PLUGIN_ID
EP_MODEL_TYPE = sk_models.EP_MODEL_FORMAT

MAX_SAMPLE_BYTES = 128 << 20
MAX_ELEMENTS = 73


def _clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def _safe_folder_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip().lstrip(".")
    return cleaned[:64] or "KorgKMP"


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


class _KorgSampleStore:
    """Parses ``.ksf`` files, decodes PCM to 16-bit WAV, and packs ``.osp`` + ``.owf`` assets."""

    def __init__(self, packs=None):
        self.packs = packs
        self.by_path: dict[str, tuple[str, kmp.KsfSample]] = {}
        self.osp_assets: dict[str, str] = {}
        self.owf_assets: dict[str, bytes] = {}
        self.unpacked_count = 0
        self.pcm_bytes = 0
        self._counted: set[str] = set()
        self._staging = tempfile.TemporaryDirectory()

    def close(self):
        self._staging.cleanup()

    def load_ksf(self, full_path: str) -> tuple[str, kmp.KsfSample]:
        if full_path in self.by_path:
            return self.by_path[full_path]
        with open(full_path, "rb") as f:
            raw = f.read()
        ksf = kmp.parse_ksf(raw, source_name=full_path)
        wav_bytes = kmp.ksf_to_wav_bytes(ksf)
        wav_hash = hashlib.sha256(wav_bytes).hexdigest()
        if self.packs is not None:
            wav_path = os.path.join(self._staging.name, f"{wav_hash}.wav")
            with open(wav_path, "wb") as wf:
                wf.write(wav_bytes)
            sid, osp_path = self.packs.record(wav_path)
            self.osp_assets[oscairn.SAMPLES + sid + ".osp"] = osp_path
        else:
            sid = wav_hash
            self.unpacked_count += 1
        if sid not in self._counted:
            self._counted.add(sid)
            self.pcm_bytes += len(ksf.pcm16_le)
        self.by_path[full_path] = (sid, ksf)
        return sid, ksf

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


def _entry_to_bank(
    entry: kmp.KmpSampleEntry,
    sid: str,
    frames: int,
    *,
    ksf: kmp.KsfSample | None = None,
    no_use_2nd_start: bool = False,
    root_override: int | None = None,
    tune_override: int | None = None,
) -> tuple:
    """Convert one :class:`kmp.KmpSampleEntry` + optional :class:`kmp.KsfSample` into a ``.owf`` bank tuple."""
    if ksf is not None:
        raw_start = ksf.second_start if (entry.use_2nd_start and not no_use_2nd_start and 0 < ksf.second_start < frames) else ksf.start
        start = max(0, min(raw_start, max(0, frames - 1)))
        # Korg KSF loop_end is inclusive; convert to exclusive end frame clamped to frames
        lend_excl = min(ksf.loop_end + 1, frames) if ksf.loop_end < frames else frames
        loops = 1 if (not ksf.loop_off and start <= ksf.loop_start < lend_excl <= frames) else 0
        lstart = ksf.loop_start if loops else 0
        lend = lend_excl if loops else 0
        extra_tune = ksf.loop_tune
    else:
        start, loops, lstart, lend, extra_tune = 0, 0, 0, 0, 0

    root = root_override if root_override is not None else entry.orig_key
    coarse = _clamp(entry.transpose, -127, 127)
    fine_hundredths = (
        tune_override
        if tune_override is not None
        else _clamp((entry.tune + extra_tune) * 100, -1200000, 1200000)
    )
    # KMP relative level is -99..+99 (~0.25 dB per step -> +/-24.75 dB)
    level_hundredths = _clamp(entry.level * 25, -14400, 4800)
    pan_hundredths = 0

    return (
        entry.key_low,
        entry.top_key,
        1,
        127,
        _clamp(root, 0, 127),
        coarse,
        loops,
        bytes.fromhex(sid),
        fine_hundredths,
        level_hundredths,
        pan_hundredths,
        start,
        0,
        lstart,
        lend,
    )


def _voice_signature(entry: kmp.KmpSampleEntry) -> tuple[int, int, int]:
    return (entry.filter_cutoff, entry.attack_offset, entry.decay_offset)


def _convert_to_sampler(
    ms: kmp.KmpMultisample,
    path: str,
    plugins,
    *,
    packs=None,
    samples_dir: str | None = None,
):
    root = os.path.dirname(os.path.abspath(path)) if path else None
    kmp_stem = os.path.splitext(os.path.basename(path))[0] if path else ""
    store = _KorgSampleStore(packs=packs)
    warnings: list[str] = list(ms.warnings)

    try:
        active = [e for e in ms.samples if not e.skipped]
        skipped_count = len(ms.samples) - len(active)
        if not active:
            raise kmp.KorgFormatError("KMP multisample has no active sample zones")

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

        # Group active zones by voice offset signature (filter_cutoff, attack_offset, decay_offset)
        grouped: dict[tuple[int, int, int], list[kmp.KmpSampleEntry]] = {}
        for entry in active:
            grouped.setdefault(_voice_signature(entry), []).append(entry)

        elements: list[dict[str, int]] = []
        used_wids: list[str] = []
        resolved_samples = 0
        missing_samples = 0
        total_zones = 0

        for el_num, (vsig, elist) in enumerate(grouped.items(), 1):
            if el_num > MAX_ELEMENTS:
                warnings.append(f"truncated at {MAX_ELEMENTS} elements ({len(grouped) - MAX_ELEMENTS} group(s) omitted)")
                break
            banks: list[tuple] = []
            any_looping = False
            for entry in elist:
                try:
                    resolved_path = kmp.resolve_ksf_path(
                        root, entry.ksf_filename, kmp_stem=kmp_stem, samples_dir=samples_dir,
                    )
                except ValueError as exc:
                    warnings.append(f"Zone {entry.index} ({entry.ksf_filename!r}): {exc}")
                    continue

                if resolved_path is not None:
                    try:
                        sid, ksf = store.load_ksf(resolved_path)
                        bank = _entry_to_bank(
                            entry, sid, ksf.num_samples, ksf=ksf, no_use_2nd_start=ms.no_use_2nd_start,
                        )
                        if bank[6]:
                            any_looping = True
                        banks.append(bank)
                        resolved_samples += 1
                        total_zones += 1
                        continue
                    except (OSError, ValueError) as exc:
                        warnings.append(f"Zone {entry.index} ({entry.ksf_filename!r}) KSF error: {exc}")

                # Fallback placeholder so metadata-only .kmp produces a valid archive
                missing_samples += 1
                sid, frames, ph_root, ph_tune = store.load_placeholder()
                banks.append(_entry_to_bank(
                    entry, sid, frames,
                    root_override=ph_root,
                    tune_override=ph_tune + entry.tune * 100,
                ))
                total_zones += 1

            if not banks:
                continue

            wid = store.pack_waveform(banks)
            if wid not in used_wids:
                used_wids.append(wid)
            wf_num = used_wids.index(wid) + 1

            klo = min(e.key_low for e in elist)
            khi = max(e.top_key for e in elist)
            fcut_off, atk_off, dec_off = vsig
            fil_type = 1 if fcut_off != 0 else 18  # LowLow (12 dB) if filter offset set, else Thru
            fil_cutoff = _clamp(1023 + fcut_off * 10, 0, 1023) if fcut_off != 0 else 1023

            elements.append({
                "element_number": el_num,
                "waveform": wf_num,
                "key_lo": klo,
                "key_hi": khi,
                "vel_lo": 1,
                "vel_hi": 127,
                "coarse": 0,
                "fine": 0,
                "amp_level": 100,
                "amp_pan": 64,
                "receive_note_off": 0 if (ms.fixed_pitch and not any_looping) else 1,
                "alternate_group": 0,
                "fil_type": fil_type,
                "fil_cutoff": fil_cutoff,
                "fil_resonance": 0,
                "fileg_attack": 0,
                "fileg_decay1": 64,
                "fileg_decay1_level": 255,
                "fileg_release": 80,
                "ampeg_attack": _clamp(max(0, atk_off), 0, 127),
                "ampeg_decay1": _clamp(64 + dec_off, 0, 127),
                "ampeg_decay1_level": 127,
                "ampeg_release": _clamp(50 + dec_off // 2, 0, 127),
            })

        if not elements:
            raise kmp.KorgFormatError("KMP multisample produced no playable elements")

        if skipped_count:
            warnings.append(f"{skipped_count} SKIPPEDSAMPL zone(s) omitted")
        if missing_samples:
            warnings.append(
                f"{missing_samples} .ksf sample(s) not found on disk; bridged with neutral waveform "
                f"(pass --samples DIR if .ksf files are in another folder)"
            )
        if store.unpacked_count:
            warnings.append(
                f"{store.unpacked_count} unique .ksf sample(s) referenced without --samplepack; "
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
        state_bytes = exs_convert._sampler_state_bytes(snd, ms.name, sampler_version, pooled)

        onode = oscairn.node(
            "node-1",
            ms.name,
            SAMPLER_PLUGIN_ID,
            sampler_version,
            plugins.hint(SAMPLER_PLUGIN_ID),
            outputs=plugins.outputs.get(SAMPLER_PLUGIN_ID),
        )
        states = {
            "node-1": oscairn.NodeState(SAMPLER_PLUGIN_ID, state_bytes, pool=pooled, name=ms.name),
        }

        desc = f"Converted from Korg KMP ({total_zones} zone(s), {len(elements)} element(s))"
        tags = ["Korg", "KMP", "Sampler"]
        sid = oscairn.stable_id("korg-kmp-sound", os.path.abspath(path), ms.name)
        sdoc = oscairn.sound_doc(oscairn.info(sid, ms.name, desc, tags), onode)

        parts = [oscairn.part(1, ms.name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
        wires = oscairn.part_wires(parts, [onode])
        pid = oscairn.stable_id("korg-kmp-perf", os.path.abspath(path), ms.name)
        pdoc = oscairn.performance_doc(oscairn.info(pid, ms.name, desc, tags), 120.0, [onode], wires, parts)

        assets: dict[str, bytes | str] = {}
        assets.update(store.osp_assets)
        assets.update(store.owf_assets)

        rep = report.Report(path, ms.name)
        part_rep = rep.part(0, ms.name, "Korg KMP")
        part_rep["target"] = SAMPLER_PLUGIN_ID
        report.add(part_rep, report.CONVERTED, "Korg KMP", "Zones", f"{total_zones} zone(s), {len(elements)} element(s)")
        report.add(part_rep, report.CONVERTED, "Korg KMP", "Samples", f"{resolved_samples} resolved, {missing_samples} bridged")
        for w in warnings:
            report.add(part_rep, report.APPROXIMATED, "Korg KMP", "Multisample", w)

        return rep, (pdoc, states), [(sdoc, states)], assets
    finally:
        store.close()


def _collect_model_banks(
    ms: kmp.KmpMultisample,
    root: str | None,
    kmp_stem: str,
    store: _KorgSampleStore,
    samples_dir: str | None,
    warnings: list[str],
) -> tuple[list[tuple], int, int]:
    """Collect deduplicated key banks for ``.opiano-model`` / ``.oep-model``."""
    banks: list[tuple] = []
    seen_k: set[tuple[int, int]] = set()
    resolved = 0
    missing = 0

    for entry in ms.samples:
        if entry.skipped:
            continue
        kr = (entry.key_low, entry.top_key)
        if kr in seen_k:
            continue
        try:
            full = kmp.resolve_ksf_path(root, entry.ksf_filename, kmp_stem=kmp_stem, samples_dir=samples_dir)
        except ValueError as exc:
            warnings.append(f"Zone {entry.index} ({entry.ksf_filename!r}): {exc}")
            continue
        if full is None:
            missing += 1
            continue
        try:
            sid, ksf = store.load_ksf(full)
        except (OSError, ValueError) as exc:
            warnings.append(f"Zone {entry.index} ({entry.ksf_filename!r}) KSF error: {exc}")
            continue
        seen_k.add(kr)
        banks.append(_entry_to_bank(entry, sid, ksf.num_samples, ksf=ksf, no_use_2nd_start=ms.no_use_2nd_start))
        resolved += 1

    return banks, resolved, missing


def _convert_to_piano(
    ms: kmp.KmpMultisample,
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
    kmp_stem = os.path.splitext(os.path.basename(path))[0] if path else ""
    store = _KorgSampleStore(packs=packs)
    warnings: list[str] = list(ms.warnings)

    try:
        banks, resolved, missing = _collect_model_banks(ms, root, kmp_stem, store, samples_dir, warnings)
        damper_s = 0.28

        model_id = f"org.oscairn.converted.korg-kmp-piano-{_slugify(ms.name, 'piano', 28)}"
        if banks:
            wid = store.pack_waveform(banks)
            source_mode = "sampled" if pedal == "down" else "hybrid"
            model_doc: dict = {
                "format": PIANO_MODEL_TYPE,
                "version": 1,
                "info": oscairn.info(model_id, ms.name, f"Converted from Korg KMP ({resolved} sampled zone(s))", ("Piano", "Korg", "KMP")),
                "source": source_mode,
                "notes": {"waveform": wid, "pedal": pedal},
                "level": [[60, 0.0]],
                "tuning": {"stretch": [[60, 0.0]]},
                "damper": {"time": [[60, damper_s]]},
            }
        else:
            warnings.append("no Korg .ksf samples found on disk; emitted modeled acoustic piano fallback")
            model_doc = {
                "format": PIANO_MODEL_TYPE,
                "version": 1,
                "info": oscairn.info(model_id, ms.name, "Converted from Korg KMP (modeled fallback)", ("Piano", "Korg", "KMP")),
                "source": "modeled",
                "damper": {"time": [[60, damper_s]]},
            }

        if store.unpacked_count:
            warnings.append(
                f"{store.unpacked_count} unique .ksf sample(s) referenced without --samplepack; "
                f"pass --samplepack to embed .osp sample packs"
            )

        model_bytes = (json.dumps(model_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        model_sha256 = hashlib.sha256(model_bytes).hexdigest()
        model_folder = f"{_safe_folder_stem(ms.name)}.opiano-model"
        model_rel_path = f"Items/{PIANO_MODEL_TYPE}/{model_folder}/model.json"

        assets: dict[str, bytes | str] = {model_rel_path: model_bytes}
        assets.update(store.osp_assets)
        assets.update(store.owf_assets)

        params = dict(sk_convert.PIANO_DEFAULTS)
        state_body = {"model": {"type": PIANO_MODEL_TYPE, "id": model_id, "sha256": model_sha256}}
        state_bytes = roland_keys.encode_oscs_state(params, state_body)

        item_choices = [{"picker": "model", "type": PIANO_MODEL_TYPE, "id": model_id, "sha256": model_sha256}]
        node_assets = [oscairn.model_asset(PIANO_MODEL_TYPE, model_id, model_sha256)]
        pver = plugins.version(PIANO_PLUGIN_ID)

        onode = oscairn.node(
            "node-1", ms.name, PIANO_PLUGIN_ID, pver, plugins.hint(PIANO_PLUGIN_ID),
            assets=node_assets, outputs=plugins.outputs.get(PIANO_PLUGIN_ID), item_choices=item_choices,
        )
        states = {"node-1": oscairn.NodeState(PIANO_PLUGIN_ID, state_bytes, pool=plugins.pooled(PIANO_PLUGIN_ID), name=ms.name)}

        desc = f"Converted from Korg KMP ({model_doc['source']} piano, {resolved} sampled zone(s))"
        tags = ["Korg", "KMP", "Piano"]
        sid = oscairn.stable_id("korg-kmp-piano-sound", os.path.abspath(path), ms.name)
        sdoc = oscairn.sound_doc(oscairn.info(sid, ms.name, desc, tags), onode)

        parts = [oscairn.part(1, ms.name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
        wires = oscairn.part_wires(parts, [onode])
        pid = oscairn.stable_id("korg-kmp-piano-perf", os.path.abspath(path), ms.name)
        pdoc = oscairn.performance_doc(oscairn.info(pid, ms.name, desc, tags), 120.0, [onode], wires, parts)

        rep = report.Report(path, ms.name)
        part_rep = rep.part(0, ms.name, "Korg KMP -> Piano")
        part_rep["target"] = PIANO_PLUGIN_ID
        report.add(part_rep, report.CONVERTED, "Korg KMP", "Model", f"{model_doc['source']} .opiano-model ({resolved} zones)")
        for w in warnings:
            report.add(part_rep, report.APPROXIMATED, "Korg KMP", "Piano", w)

        return rep, (pdoc, states), [(sdoc, states)], assets
    finally:
        store.close()


def _convert_to_ep(
    ms: kmp.KmpMultisample,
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
    kmp_stem = os.path.splitext(os.path.basename(path))[0] if path else ""
    store = _KorgSampleStore(packs=packs)
    warnings: list[str] = list(ms.warnings)

    try:
        banks, resolved, missing = _collect_model_banks(ms, root, kmp_stem, store, samples_dir, warnings)
        damper_s = 0.25

        kind_idx = {"tine": 0, "reed": 1, "clavinet": 2}[ep_kind]
        kind_label = {"tine": "Tine", "reed": "Reed", "clavinet": "Clavinet"}[ep_kind]
        model_id = f"org.oscairn.converted.korg-kmp-ep-{_slugify(ms.name, 'ep', 28)}"
        info = oscairn.info(model_id, ms.name, f"Converted from Korg KMP ({kind_label} EP)", ("Electric Piano", kind_label, "Korg", "KMP"))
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
            warnings.append("no Korg .ksf samples found on disk; emitted modeled electric piano fallback")
            model_doc = {
                "format": EP_MODEL_TYPE,
                "version": 1,
                "info": info,
                "source": "modeled",
                "damper": damper_s,
            }

        if store.unpacked_count:
            warnings.append(
                f"{store.unpacked_count} unique .ksf sample(s) referenced without --samplepack; "
                f"pass --samplepack to embed .osp sample packs"
            )

        model_bytes = (json.dumps(model_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        model_sha256 = hashlib.sha256(model_bytes).hexdigest()
        model_folder = f"{_safe_folder_stem(ms.name)}.oep-model"
        model_rel_path = f"Items/{EP_MODEL_TYPE}/{model_folder}/model.json"

        assets: dict[str, bytes | str] = {model_rel_path: model_bytes}
        assets.update(store.osp_assets)
        assets.update(store.owf_assets)

        params = dict(sk_convert.EP_DEFAULTS)
        params[1] = float(kind_idx)
        state_body = {"model": {"type": EP_MODEL_TYPE, "id": model_id, "sha256": model_sha256}}
        state_bytes = roland_keys.encode_oscs_state(params, state_body)

        item_choices = [{"picker": "model", "type": EP_MODEL_TYPE, "id": model_id, "sha256": model_sha256}]
        node_assets = [oscairn.model_asset(EP_MODEL_TYPE, model_id, model_sha256)]
        epver = plugins.version(EP_PLUGIN_ID)

        onode = oscairn.node(
            "node-1", ms.name, EP_PLUGIN_ID, epver, plugins.hint(EP_PLUGIN_ID),
            assets=node_assets, outputs=plugins.outputs.get(EP_PLUGIN_ID), item_choices=item_choices,
        )
        states = {"node-1": oscairn.NodeState(EP_PLUGIN_ID, state_bytes, pool=plugins.pooled(EP_PLUGIN_ID), name=ms.name)}

        desc = f"Converted from Korg KMP ({model_doc['source']} {kind_label} EP, {resolved} sampled zone(s))"
        tags = ["Korg", "KMP", "Electric Piano", kind_label]
        sid = oscairn.stable_id("korg-kmp-ep-sound", os.path.abspath(path), ms.name)
        sdoc = oscairn.sound_doc(oscairn.info(sid, ms.name, desc, tags), onode)

        parts = [oscairn.part(1, ms.name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
        wires = oscairn.part_wires(parts, [onode])
        pid = oscairn.stable_id("korg-kmp-ep-perf", os.path.abspath(path), ms.name)
        pdoc = oscairn.performance_doc(oscairn.info(pid, ms.name, desc, tags), 120.0, [onode], wires, parts)

        rep = report.Report(path, ms.name)
        part_rep = rep.part(0, ms.name, f"Korg KMP -> EP ({kind_label})")
        part_rep["target"] = EP_PLUGIN_ID
        report.add(part_rep, report.CONVERTED, "Korg KMP", "Model", f"{model_doc['source']} .oep-model ({resolved} zones)")
        for w in warnings:
            report.add(part_rep, report.APPROXIMATED, "Korg KMP", "EP", w)

        return rep, (pdoc, states), [(sdoc, states)], assets
    finally:
        store.close()


def convert_kmp(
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
    """Convert one Korg ``.kmp`` buffer into ``(report, (doc, states), sounds, assets)``."""
    if target not in TARGETS:
        raise ValueError(f"target must be one of {TARGETS}, got {target!r}")
    ms = kmp.parse_kmp(data, source_name=path)
    if target == "piano":
        return _convert_to_piano(ms, path, plugins, packs=packs, samples_dir=samples_dir, pedal=pedal)
    if target == "ep":
        return _convert_to_ep(ms, path, plugins, packs=packs, samples_dir=samples_dir, ep_kind=ep_kind, ep_mode=ep_mode)
    return _convert_to_sampler(ms, path, plugins, packs=packs, samples_dir=samples_dir)
