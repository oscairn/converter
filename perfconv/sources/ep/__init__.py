"""Open-format electric piano libraries (`.sfz`, `.dspreset`, `.sf2`) -> Oscairn EP (`org.oscairn.ep.model`, `.oep-model`)
with their samples (`.osp`) and key map (`.owf`), as a Format 4 `.olib` archive.

Reuses the SFZ, DecentSampler, and SoundFont 2 parsers from `perfconv.sources.piano` with zero duplication.
"""
import math
import os
import shutil
import statistics
import tempfile

from ... import oscairn, pcm
from ..piano import dspreset as piano_dspreset
from ..piano import sf2 as piano_sf2
from ..piano import sfz as piano_sfz

MODEL_TYPE = "org.oscairn.ep.model"
MODELS = f"Items/{MODEL_TYPE}/"
EP_PACKAGE = {"id": "org.oscairn.ep", "version": "0.3.0"}  # first release with sampled/hybrid .owf/.osp support
MAX_SAMPLE_BYTES = 128 << 20  # decoded; Oscairn EP refuses a model with more

KINDS = {"tine": 0, "reed": 1, "clavinet": 2}
KIND_LABELS = {"tine": "Tine", "reed": "Reed", "clavinet": "Clavinet"}
MODES = ("sampled", "hybrid")


def damper_seconds(regions):
    """Median damped decay time to -60 dB (seconds, clamped to 0.01..5.0) from region release times, or None."""
    times = []
    for r in regions:
        if "release_60db" in r:
            times.append(min(max(float(r["release_60db"]), 0.01), 5.0))
        elif "ampeg_release" in r:
            times.append(min(max(float(r["ampeg_release"]) * math.log(1000) / 9, 0.01), 5.0))
    if not times:
        return None
    return round(statistics.median(times), 4)


def model_doc(name, item_id, waveform, regions, *, kind="tine", mode="sampled", tag="SFZ"):
    """The `model.json` document for `org.oscairn.ep.model` (version 1)."""
    if kind not in KINDS:
        raise ValueError(f"unsupported EP kind {kind!r} (expected one of {', '.join(KINDS)})")
    if mode not in MODES:
        raise ValueError(f"unsupported EP mode {mode!r} (expected one of {', '.join(MODES)})")
    info = oscairn.info(item_id, name, "", ("Electric Piano", KIND_LABELS[kind], tag))
    info["fits"] = {"type": KINDS[kind]}
    doc = {
        "format": MODEL_TYPE,
        "version": 1,
        "info": info,
        "source": mode,
        "notes": {"waveform": waveform},
    }
    damper = damper_seconds(regions)
    if damper is not None:
        doc["damper"] = damper
    return doc


def emit_model(name, out_path, packs, banks, samples, sizes, kept, *, kind="tine", mode="sampled",
               id_prefix="ep-sfz", tag="SFZ", left_out=None, ignored=None):
    """Writes one `.oep-model`, its `.owf` key map and `.osp` samples as a Format 4 `.olib` archive."""
    try:
        wid, owf = pcm.waveform_file(banks)
    except pcm.Refused as e:
        raise ValueError(f"the key map is refused: {e}") from None
    packs.check(wid, owf)

    item_id = oscairn.stable_id(id_prefix, name, kind, mode, wid)
    item = MODELS + oscairn.folder_name(name, item_id, ".oep-model")
    assets = [f"{oscairn.SAMPLES}{s}.osp" for s in samples] + [f"{oscairn.WAVEFORMS}{wid}.owf"]
    with tempfile.TemporaryDirectory() as staging:
        library = os.path.join(staging, "library")
        for a in (oscairn.SAMPLES, oscairn.WAVEFORMS):
            os.makedirs(os.path.join(library, a))
        for a, osp in zip(assets, samples.values()):
            shutil.copyfile(osp, os.path.join(library, a))
        with open(os.path.join(library, assets[-1]), "wb") as f:
            f.write(owf)
        doc = oscairn.write_item(
            os.path.join(library, item),
            model_doc(name, item_id, wid, kept, kind=kind, mode=mode, tag=tag),
            {},
            "model.json",
        )
        out_abs = os.path.abspath(out_path)
        os.makedirs(os.path.dirname(out_abs), exist_ok=True)
        lib_id = oscairn.stable_id(f"{id_prefix}-library", item_id)
        oscairn.write_archive(
            out_abs, lib_id, name, library, [(MODEL_TYPE, item_id, name, item)],
            packs={item: assets},
            dependencies=lambda used, items: [dict(EP_PACKAGE)],
        )
    return {
        "archive": out_abs,
        "library_id": lib_id,
        "model": doc,
        "regions": len(kept),
        "samples": len(samples),
        "sample_bytes": sum(sizes.values()),
        "left_out": dict(left_out or {}),
        "ignored": dict(ignored or {}),
    }


def convert_sfz(path, out_path, packs, *, name=None, kind="tine", mode="sampled"):
    """Converts one SFZ electric piano into an `.olib` archive of one `.oep-model` with its samples."""
    name = piano_sfz.check_name(name or os.path.splitext(os.path.basename(path))[0])
    banks, samples, sizes, kept, left, ignored = piano_sfz.collect_sfz(path, packs, pedal="up", max_bytes=MAX_SAMPLE_BYTES)
    return emit_model(name, out_path, packs, banks, samples, sizes, kept, kind=kind, mode=mode,
                      id_prefix="ep-sfz", tag="SFZ", left_out=left, ignored=ignored)


def convert_dspreset(path, out_path, packs, *, name=None, kind="tine", mode="sampled"):
    """Converts one DecentSampler `.dspreset` electric piano into an `.olib` archive of one `.oep-model` with its samples."""
    name = piano_sfz.check_name(name or os.path.splitext(os.path.basename(path))[0])
    banks, samples, sizes, kept, left, ignored = piano_dspreset.collect_dspreset(path, packs, pedal="up", max_bytes=MAX_SAMPLE_BYTES)
    return emit_model(name, out_path, packs, banks, samples, sizes, kept, kind=kind, mode=mode,
                      id_prefix="ep-dspreset", tag="DecentSampler", left_out=left, ignored=ignored)


def convert_sf2(path, out_path, packs, *, name=None, kind="tine", mode="sampled", preset=None):
    """Converts one SoundFont 2 (`.sf2`) electric piano preset into an `.olib` archive of one `.oep-model` with its samples."""
    name = piano_sfz.check_name(name or os.path.splitext(os.path.basename(path))[0])
    banks, samples, sizes, kept, left, ignored = piano_sf2.collect_sf2(path, packs, preset=preset, max_bytes=MAX_SAMPLE_BYTES)
    return emit_model(name, out_path, packs, banks, samples, sizes, kept, kind=kind, mode=mode,
                      id_prefix="ep-sf2", tag="SF2", left_out=left, ignored=ignored)


def convert_ep(path, out_path, packs, *, name=None, kind="tine", mode="sampled", preset=None):
    """Auto-detects `.sfz`, `.dspreset` or `.sf2` by extension and converts it to an Oscairn EP `.olib` archive."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".sfz":
        if preset is not None:
            raise ValueError("--preset is only used with .sf2 files")
        return convert_sfz(path, out_path, packs, name=name, kind=kind, mode=mode)
    if ext == ".dspreset":
        if preset is not None:
            raise ValueError("--preset is only used with .sf2 files")
        return convert_dspreset(path, out_path, packs, name=name, kind=kind, mode=mode)
    if ext == ".sf2":
        return convert_sf2(path, out_path, packs, name=name, kind=kind, mode=mode, preset=preset)
    raise ValueError(f"unsupported EP format {ext!r} (expected .sfz, .dspreset, or .sf2)")
