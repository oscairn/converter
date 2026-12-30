"""Clonewheel organ -> ``org.oscairn.organ`` 0.3.0 converter.

Emits:
- RFC 0052 voicing model item:
  ``Items/org.oscairn.organ.voicing/<Name>.ovoicing/voicing.json`` conforming strictly to
  ``org.oscairn.organ.voicing`` v1 (Oscairn Organ 0.3.0, including ``wheel_level``, ``leakage``,
  ``key_taper``, ``wave``, ``drawbar_law``, ``key_click_model``, ``amp``, and ``rotary``).
- ``ORG1`` v10 binary CLAP state (28 parameters: drawbars 0..8, percussion, vibrato/chorus,
  volume, key click, generator/combo voicing, out-of-range, robbing depth, percussion 1' cancel,
  percussion drawbar drop, compat slot, overdrive, rotary speaker, rotary speed, plus voicing
  model ID and SHA-256).
- Oscairn Sound (``.osound``) per preset and Performance (``.oscairn``) in a Format 4 ``.olib`` archive.
"""
import copy
import hashlib
import json
import os
import re
import struct

from ... import oscairn, report
from . import models, parser

ORGAN_PLUGIN_ID = "org.oscairn.organ"
ORGAN_PLUGIN_VERSION = "0.3.1"
ORGAN_VOICING_TYPE = models.VOICING_FORMAT

STATE_MAGIC = b"ORG1"
STATE_VERSION = 10
PARAM_COUNT = 28

# org.oscairn.organ 0.3.0 CLAP parameter indices (docs/parameters.md)
PARAM_DRAWBAR_BASE = 0
PARAM_PERC_ENABLE = 9
PARAM_PERC_HARMONIC = 10      # 0 = 2nd, 1 = 3rd
PARAM_PERC_DECAY = 11         # 0 = fast, 1 = slow
PARAM_PERC_LEVEL = 12         # 0 = soft, 1 = normal
PARAM_PERC_TRIGGER = 13       # 0 = single, 1 = multi
PARAM_VIBRATO = 14            # 0 = off, 1..3 = V1..V3, 4..6 = C1..C3, 7 = Pitch
PARAM_VOLUME = 15             # 0.0..1.0 (continuous, millionths)
PARAM_PERC_SOURCE = 16        # 0 = wheel, 1 = oscillator
PARAM_KEY_CLICK = 17          # 0..10
PARAM_GENERATOR = 18          # 0 = tonewheel, 1 = transistor
PARAM_COMBO_VOICING = 19      # 0 = Vox Continental, 1 = Farfisa Compact
PARAM_OUT_OF_RANGE = 20       # 0 = Extend, 1 = Fold
PARAM_ROBBING_DEPTH = 21      # -12.0..0.0 dB (continuous, signed millionths)
PARAM_PERC_CANCEL = 22        # 0 = Off, 1 = On
PARAM_PERC_DROP = 23          # -6.0..0.0 dB (continuous, signed millionths)
PARAM_TONEWHEEL_COMPAT = 24   # hidden read-only 0.1.x compatibility slot
PARAM_OVERDRIVE = 25          # 0.0..1.0 (continuous, millionths)
PARAM_ROTARY_BYPASS = 26      # 0 = Off, 1 = On
PARAM_ROTARY_SPEED = 27       # 0 = Slow (Chorale), 1 = Fast (Tremolo), 2 = Brake (Stop)

CONTINUOUS_PARAMS = frozenset({PARAM_VOLUME, PARAM_ROBBING_DEPTH, PARAM_PERC_DROP, PARAM_OVERDRIVE})

DEFAULTS: list[int | float] = [
    8, 8, 8, 8, 8, 8, 8, 8, 8,  # 0..8 drawbars
    0, 0, 0, 0, 0,              # 9..13 percussion
    0,                          # 14 vibrato/chorus
    0.7,                        # 15 volume
    0,                          # 16 perc source
    3,                          # 17 key click
    0,                          # 18 generator type
    0,                          # 19 combo voicing
    0,                          # 20 out of range
    -9.0,                       # 21 robbing depth dB
    1,                          # 22 perc 1' cancel
    -3.0,                       # 23 perc drawbar drop dB
    0,                          # 24 hidden compat slot
    0.0,                        # 25 overdrive
    0,                          # 26 rotary speaker
    0,                          # 27 rotary speed
]

_MAX_MODEL_ID = 128
_MAX_MODEL_SHA = 64


# ---------------------------------------------------------------------------
# ORG1 v10 binary CLAP state codec (matches org.oscairn.organ 0.3.0 src/state.rs)
# ---------------------------------------------------------------------------

def encode_organ_state_v10(values: list[int | float], model_id: str, model_sha256: str = "") -> bytes:
    """Encode an ``ORG1`` v10 binary state for ``org.oscairn.organ`` 0.3.0 (28 parameters + model id + sha256)."""
    if len(values) != PARAM_COUNT:
        raise ValueError(f"expected {PARAM_COUNT} parameter values, got {len(values)}")
    words = [
        round(float(x) * 1_000_000) & 0xFFFFFFFF if i in CONTINUOUS_PARAMS else int(round(float(x))) & 0xFFFFFFFF
        for i, x in enumerate(values)
    ]
    mid = model_id.encode("utf-8")[:_MAX_MODEL_ID]
    msha = model_sha256.encode("utf-8")[:_MAX_MODEL_SHA]
    return (
        STATE_MAGIC
        + struct.pack(f"<I{PARAM_COUNT}I", STATE_VERSION, *words)
        + struct.pack("<I", len(mid)) + mid
        + struct.pack("<I", len(msha)) + msha
    )


def decode_organ_state_v10(data: bytes) -> tuple[int, list[int | float], str, str]:
    """Decode an ``ORG1`` v10 binary state into ``(version, values, model_id, model_sha256)``."""
    min_len = 8 + 4 * PARAM_COUNT + 8
    if len(data) < min_len or data[:4] != STATE_MAGIC:
        raise ValueError("not an ORG1 state")
    version = struct.unpack_from("<I", data, 4)[0]
    if version != STATE_VERSION:
        raise ValueError(f"expected ORG1 version {STATE_VERSION}, got {version}")
    raw_words = struct.unpack_from(f"<{PARAM_COUNT}I", data, 8)
    values: list[int | float] = []
    for idx, word in enumerate(raw_words):
        if idx in CONTINUOUS_PARAMS:
            signed = struct.unpack("<i", struct.pack("<I", word))[0]
            values.append(round(signed / 1_000_000.0, 6))
        else:
            values.append(int(word))
    pos = 8 + 4 * PARAM_COUNT
    id_len = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    model_id = data[pos:pos + id_len].decode("utf-8")
    pos += id_len
    sha_len = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    model_sha = data[pos:pos + sha_len].decode("utf-8")
    return version, values, model_id, model_sha


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _clean_text(raw: str, fallback: str, max_bytes: int = 128) -> str:
    cleaned = "".join(ch for ch in raw.strip() if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    s = cleaned or fallback
    return s.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore") or fallback


def _slugify(raw: str, fallback: str, max_len: int = 36) -> str:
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


def _safe_folder_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip().lstrip(".")
    return cleaned[:64] or "Organ"


def _deep_merge(base: dict, overrides: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in overrides.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


# ---------------------------------------------------------------------------
# Voicing model & parameter builders
# ---------------------------------------------------------------------------

def build_voicing_doc(
    bank: parser.ClonewheelBank,
    *,
    model_override: str | None = None,
    rotary_override: str | None = None,
    drive_override: float | None = None,
    out_of_range_override: str | None = None,
) -> tuple[dict, str, dict]:
    """Build and strictly validate an ``org.oscairn.organ.voicing`` v1 document.

    Returns ``(voicing_doc, canonical_profile_key, profile_meta)``.
    """
    profile_key, profile = models.get_profile(model_override or bank.profile)
    merged = _deep_merge(profile["voicing"], bank.voicing_overrides)

    if rotary_override == "on":
        merged.setdefault("rotary", copy.deepcopy(models._leslie_122_rotary(enabled=True)))
        merged["rotary"]["enabled"] = True
    elif rotary_override == "off":
        merged.setdefault("rotary", copy.deepcopy(models._leslie_122_rotary(enabled=False)))
        merged["rotary"]["enabled"] = False

    if drive_override is not None:
        merged.setdefault("amp", {})
        merged["amp"]["drive"] = round(max(0.0, min(1.0, float(drive_override))), 4)

    if out_of_range_override in ("extend", "fold"):
        merged["out_of_range"] = out_of_range_override

    voicing_name = _clean_text(bank.name, profile["label"], 256)
    # Prefix leaf with `organ-` so oscairn.model_package_for treats this embedded item as self-contained
    model_id = f"org.oscairn.converted.organ-{_slugify(voicing_name, profile_key, 32)}"
    desc = bank.description or profile["description"]
    tags = list(dict.fromkeys([*(bank.tags or []), *profile["tags"]]))[:32]
    color = bank.color or profile["color"]

    voicing_doc: dict = {
        "format": models.VOICING_FORMAT,
        "version": models.VOICING_VERSION,
        "info": {
            "id": model_id,
            "name": voicing_name,
            "description": desc[:4096],
            "tags": tags,
            "color": color,
            "revision": "",
            "parent": "",
            "hash": "",
            "origin": None,
        },
    }
    for key in (
        "wheel_level", "leakage", "key_taper", "wave", "noise_click", "combo",
        "out_of_range", "compartment_crosstalk", "perc_cancel_1ft",
        "perc_normal_drawbar_drop_db", "robbing_depth_db", "drawbar_law",
        "foldback_db_per_octave", "lowest_wheel", "key_click_model", "amp", "rotary",
    ):
        if key in merged:
            voicing_doc[key] = merged[key]

    models.validate_voicing_doc(voicing_doc)
    return voicing_doc, profile_key, profile


def build_patch_params(
    patch: parser.ClonewheelPatch,
    voicing_doc: dict,
    profile: dict,
    *,
    rotary_override: str | None = None,
    drive_override: float | None = None,
    out_of_range_override: str | None = None,
) -> list[int | float]:
    """Compute the 28 CLAP parameter values for ``org.oscairn.organ`` 0.3.0."""
    vals = list(DEFAULTS)

    for i in range(9):
        vals[PARAM_DRAWBAR_BASE + i] = max(0, min(8, int(patch.drawbars[i] if i < len(patch.drawbars) else 0)))

    vals[PARAM_PERC_ENABLE] = 1 if patch.perc_on else 0
    vals[PARAM_PERC_HARMONIC] = 1 if patch.perc_harmonic == "3rd" else 0
    vals[PARAM_PERC_DECAY] = 1 if patch.perc_decay == "slow" else 0
    vals[PARAM_PERC_LEVEL] = 1 if patch.perc_level == "normal" else 0
    vals[PARAM_PERC_TRIGGER] = 1 if patch.perc_trigger == "multi" else 0
    vals[PARAM_PERC_SOURCE] = 1 if patch.perc_source == "oscillator" else 0

    vals[PARAM_VIBRATO] = parser.VIBRATO_LABELS.get(patch.vibrato_chorus.lower(), 0)
    vals[PARAM_VOLUME] = round(max(0.0, min(1.0, float(patch.volume))), 6)
    vals[PARAM_KEY_CLICK] = max(0, min(10, int(patch.key_click)))

    if patch.generator is not None:
        vals[PARAM_GENERATOR] = 1 if patch.generator == "transistor" else 0
    else:
        vals[PARAM_GENERATOR] = int(profile.get("generator", 0))

    if patch.combo_voicing is not None:
        vals[PARAM_COMBO_VOICING] = 1 if patch.combo_voicing == "farfisa" else 0
    else:
        vals[PARAM_COMBO_VOICING] = int(profile.get("combo_voicing", 0))

    oor = out_of_range_override or patch.out_of_range or voicing_doc.get("out_of_range", "extend")
    vals[PARAM_OUT_OF_RANGE] = 1 if oor == "fold" else 0

    robbing = patch.robbing_depth_db if patch.robbing_depth_db is not None else voicing_doc.get("robbing_depth_db", -9.0)
    vals[PARAM_ROBBING_DEPTH] = round(max(-12.0, min(0.0, float(robbing))), 6)

    cancel_1ft = patch.perc_cancel_1ft if patch.perc_cancel_1ft is not None else voicing_doc.get("perc_cancel_1ft", True)
    vals[PARAM_PERC_CANCEL] = 1 if cancel_1ft else 0

    drop = (
        patch.perc_normal_drawbar_drop_db
        if patch.perc_normal_drawbar_drop_db is not None
        else voicing_doc.get("perc_normal_drawbar_drop_db", -3.0)
    )
    vals[PARAM_PERC_DROP] = round(max(-6.0, min(0.0, float(drop))), 6)
    vals[PARAM_TONEWHEEL_COMPAT] = 0

    amp_drive = voicing_doc.get("amp", {}).get("drive", 0.0)
    if drive_override is not None:
        od = drive_override
    elif patch.overdrive is not None:
        od = patch.overdrive
    else:
        od = amp_drive
    vals[PARAM_OVERDRIVE] = round(max(0.0, min(1.0, float(od))), 6)

    rot_default = bool(voicing_doc.get("rotary", {}).get("enabled", False))
    if rotary_override == "on":
        rot_on = True
    elif rotary_override == "off":
        rot_on = False
    elif patch.rotary_enabled is not None:
        rot_on = patch.rotary_enabled
    else:
        rot_on = rot_default
    vals[PARAM_ROTARY_BYPASS] = 1 if rot_on else 0
    vals[PARAM_ROTARY_SPEED] = parser.ROTARY_SPEED_LABELS.get(patch.rotary_speed.lower(), 0)

    return vals


# ---------------------------------------------------------------------------
# High-level converter -> (Report, (perf_doc, states), [(sound_doc, states)], assets)
# ---------------------------------------------------------------------------

def convert_clonewheel(
    data: bytes,
    path: str,
    plugins,
    *,
    cfg_data: bytes | None = None,
    cfg_path: str = "",
    model_override: str | None = None,
    rotary_override: str | None = None,
    drive_override: float | None = None,
    out_of_range_override: str | None = None,
):
    """Convert one clonewheel file into ``(report, (perf_doc, states), sounds, assets)``."""
    bank = parser.parse_file(data, path, cfg_data=cfg_data, cfg_path=cfg_path)
    voicing_doc, profile_key, profile = build_voicing_doc(
        bank,
        model_override=model_override,
        rotary_override=rotary_override,
        drive_override=drive_override,
        out_of_range_override=out_of_range_override,
    )

    model_id = voicing_doc["info"]["id"]
    voicing_name = voicing_doc["info"]["name"]
    voicing_bytes = (json.dumps(voicing_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    voicing_sha256 = hashlib.sha256(voicing_bytes).hexdigest()
    voicing_folder = f"{_safe_folder_stem(voicing_name)}.ovoicing"
    voicing_rel_path = f"Items/{ORGAN_VOICING_TYPE}/{voicing_folder}/voicing.json"

    assets: dict[str, bytes] = {voicing_rel_path: voicing_bytes}
    item_choices = [{
        "picker": "voicing",
        "type": ORGAN_VOICING_TYPE,
        "id": model_id,
        "sha256": voicing_sha256,
    }]
    node_assets = [oscairn.model_asset(ORGAN_VOICING_TYPE, model_id, voicing_sha256)]

    # Use explicit plugin override if given, otherwise target org.oscairn.organ 0.3.0
    plugin_ver = plugins.versions.get(ORGAN_PLUGIN_ID) or ORGAN_PLUGIN_VERSION
    plugin_hint = plugins.hint(ORGAN_PLUGIN_ID)
    plugin_outputs = plugins.outputs.get(ORGAN_PLUGIN_ID)
    plugin_pooled = plugins.pooled(ORGAN_PLUGIN_ID)

    sounds: list[tuple[dict, dict]] = []
    primary_node = None
    primary_states = None
    primary_name = voicing_name

    for idx, patch in enumerate(bank.presets):
        pname = _clean_text(patch.name, f"{voicing_name} {idx + 1}", 128)
        params = build_patch_params(
            patch,
            voicing_doc,
            profile,
            rotary_override=rotary_override,
            drive_override=drive_override,
            out_of_range_override=out_of_range_override,
        )
        state_bytes = encode_organ_state_v10(params, model_id, voicing_sha256)
        onode = oscairn.node(
            "node-1",
            pname,
            ORGAN_PLUGIN_ID,
            plugin_ver,
            plugin_hint,
            assets=node_assets,
            outputs=plugin_outputs,
            item_choices=item_choices,
        )
        sstates = {
            "node-1": oscairn.NodeState(
                ORGAN_PLUGIN_ID,
                state_bytes,
                pool=plugin_pooled,
                name=pname,
            ),
        }
        sdesc = f"Converted from {bank.source_format} ({profile['label']})"
        stags = list(dict.fromkeys([profile["maker"], "Organ", "Clonewheel", *bank.tags]))[:16]
        sid = oscairn.stable_id("clonewheel-sound", os.path.abspath(path), str(idx), pname)
        sdoc = oscairn.sound_doc(oscairn.info(sid, pname, sdesc, stags), onode)
        sounds.append((sdoc, sstates))
        if idx == 0:
            primary_node = onode
            primary_states = sstates
            primary_name = pname

    perf_desc = f"Converted from {bank.source_format} ({profile['label']}, {len(bank.presets)} preset(s))"
    perf_tags = list(dict.fromkeys([profile["maker"], "Organ", "Clonewheel", *bank.tags]))[:16]
    parts = [oscairn.part(1, primary_name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
    wires = oscairn.part_wires(parts, [primary_node])
    pid = oscairn.stable_id("clonewheel-perf", os.path.abspath(path), voicing_name)
    pdoc = oscairn.performance_doc(
        oscairn.info(pid, voicing_name, perf_desc, perf_tags),
        120.0,
        [primary_node],
        wires,
        parts,
    )

    rep = report.Report(path, voicing_name)
    part_rep = rep.part(0, voicing_name, f"Clonewheel ({bank.source_format})")
    part_rep["target"] = ORGAN_PLUGIN_ID
    report.add(part_rep, report.CONVERTED, "Organ", "Model", f"{profile['label']} ({profile_key})")
    report.add(part_rep, report.CONVERTED, "Organ", "Voicing", model_id)
    report.add(part_rep, report.CONVERTED, "Organ", "Presets", f"{len(bank.presets)} preset(s)")
    if "amp" in voicing_doc:
        report.add(part_rep, report.CONVERTED, "Organ", "Tube Amp", f"drive={voicing_doc['amp'].get('drive', 0.0)}")
    if "rotary" in voicing_doc:
        report.add(
            part_rep,
            report.CONVERTED,
            "Organ",
            "Rotary",
            "enabled" if voicing_doc["rotary"].get("enabled") else "bypassed",
        )
    for warn in bank.warnings:
        report.add(part_rep, report.APPROXIMATED, "Clonewheel", bank.source_format, warn)

    return rep, (pdoc, primary_states), sounds, assets
