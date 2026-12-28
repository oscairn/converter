"""Hammond XK-4 / XK-7 / SK personal firmware -> ``org.oscairn.organ`` 0.3.0 converter.

Emits:
- Personal RFC 0052 voicing model item:
  ``Items/org.oscairn.organ.voicing/<Name>.ovoicing/voicing.json`` conforming strictly to
  ``org.oscairn.organ.voicing`` v1 (Oscairn Organ 0.3.0), clearly marked for personal local use
  only (never distributed).
- ``ORG1`` v10 binary CLAP states (28 parameters + voicing model ID and SHA-256).
- Oscairn Sounds (``.osound``) and a playable Performance (``.oscairn``) in a personal Format 4
  ``.olib`` archive.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re

from ... import oscairn, report
from ..clonewheel import convert as cw_convert, models as cw_models, parser as cw_parser
from . import parser as hm_parser, registry

ORGAN_PLUGIN_ID = cw_convert.ORGAN_PLUGIN_ID
ORGAN_PLUGIN_VERSION = cw_convert.ORGAN_PLUGIN_VERSION
ORGAN_VOICING_TYPE = cw_models.VOICING_FORMAT


def _clean_text(raw: str, fallback: str, max_bytes: int = 128) -> str:
    cleaned = "".join(ch for ch in raw.strip() if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    s = cleaned or fallback
    return s.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore") or fallback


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


def _safe_folder_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip().lstrip(".")
    return cleaned[:64] or "Hammond_Personal"


def _deep_merge(base: dict, overrides: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in overrides.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def build_voicing_doc(
    extracted: hm_parser.ExtractedHammondFirmware,
    *,
    voicing_name: str | None = None,
    rotary_override: str | None = None,
    drive_override: float | None = None,
    out_of_range_override: str | None = None,
) -> dict:
    """Build and strictly validate an ``org.oscairn.organ.voicing`` v1 document for personal use."""
    desc = extracted.verification.descriptor
    merged = _deep_merge(registry.base_voicing_copy(desc), extracted.voicing_overrides)

    if rotary_override == "on":
        merged.setdefault("rotary", copy.deepcopy(cw_models._leslie_122_rotary(enabled=True)))
        merged["rotary"]["enabled"] = True
    elif rotary_override == "off":
        merged.setdefault("rotary", copy.deepcopy(cw_models._leslie_122_rotary(enabled=False)))
        merged["rotary"]["enabled"] = False

    if drive_override is not None:
        merged.setdefault("amp", {})
        merged["amp"]["drive"] = round(max(0.0, min(1.0, float(drive_override))), 4)

    if out_of_range_override in ("extend", "fold"):
        merged["out_of_range"] = out_of_range_override

    name = _clean_text(voicing_name or extracted.name, f"{desc.model} Personal Voicing", 256)
    # Prefix leaf with `organ-` so oscairn.model_package_for treats this embedded item as self-contained.
    model_id = f"org.oscairn.converted.organ-{_slugify(name, desc.id, 32)}"
    full_desc = f"{desc.description} {registry.PERSONAL_USE_NOTICE}"
    tags = list(dict.fromkeys([*desc.tags, "Personal-Use", "Do-Not-Distribute"]))[:32]

    voicing_doc: dict = {
        "format": cw_models.VOICING_FORMAT,
        "version": cw_models.VOICING_VERSION,
        "info": {
            "id": model_id,
            "name": name,
            "description": full_desc[:4096],
            "tags": tags,
            "color": desc.color,
            "revision": "",
            "parent": "",
            "hash": "",
            "origin": {
                "kind": "personal-firmware-import",
                "personalUseOnly": True,
                "redistributable": False,
                "instrument": desc.model,
                "firmwareSha256": extracted.verification.sha256,
                "verified": extracted.verification.verified,
            },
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

    cw_models.validate_voicing_doc(voicing_doc)
    return voicing_doc


def build_preset_params(
    preset: hm_parser.HammondPreset,
    voicing_doc: dict,
    *,
    rotary_override: str | None = None,
    drive_override: float | None = None,
    out_of_range_override: str | None = None,
) -> list[int | float]:
    """Compute the 28 CLAP parameter values for ``org.oscairn.organ`` 0.3.0."""
    vals = list(cw_convert.DEFAULTS)

    for i in range(9):
        vals[cw_convert.PARAM_DRAWBAR_BASE + i] = max(
            0, min(8, int(preset.drawbars[i] if i < len(preset.drawbars) else 0))
        )

    vals[cw_convert.PARAM_PERC_ENABLE] = 1 if preset.perc_on else 0
    vals[cw_convert.PARAM_PERC_HARMONIC] = 1 if preset.perc_harmonic == "3rd" else 0
    vals[cw_convert.PARAM_PERC_DECAY] = 1 if preset.perc_decay == "slow" else 0
    vals[cw_convert.PARAM_PERC_LEVEL] = 1 if preset.perc_level == "normal" else 0
    vals[cw_convert.PARAM_PERC_TRIGGER] = 1 if preset.perc_trigger == "multi" else 0
    vals[cw_convert.PARAM_PERC_SOURCE] = 1 if preset.perc_source == "oscillator" else 0

    vals[cw_convert.PARAM_VIBRATO] = cw_parser.VIBRATO_LABELS.get(preset.vibrato_chorus.lower(), 0)
    vals[cw_convert.PARAM_VOLUME] = round(max(0.0, min(1.0, float(preset.volume))), 6)
    vals[cw_convert.PARAM_KEY_CLICK] = max(0, min(10, int(preset.key_click)))
    vals[cw_convert.PARAM_GENERATOR] = 1 if preset.generator == "transistor" else 0
    vals[cw_convert.PARAM_COMBO_VOICING] = 1 if preset.combo_voicing == "farfisa" else 0

    oor = out_of_range_override or voicing_doc.get("out_of_range", "extend")
    vals[cw_convert.PARAM_OUT_OF_RANGE] = 1 if oor == "fold" else 0
    vals[cw_convert.PARAM_ROBBING_DEPTH] = round(
        max(-12.0, min(0.0, float(voicing_doc.get("robbing_depth_db", -9.0)))), 6
    )
    vals[cw_convert.PARAM_PERC_CANCEL] = 1 if voicing_doc.get("perc_cancel_1ft", True) else 0
    vals[cw_convert.PARAM_PERC_DROP] = round(
        max(-6.0, min(0.0, float(voicing_doc.get("perc_normal_drawbar_drop_db", -3.0)))), 6
    )
    vals[cw_convert.PARAM_TONEWHEEL_COMPAT] = 0

    amp_drive = voicing_doc.get("amp", {}).get("drive", 0.0)
    if drive_override is not None:
        od = drive_override
    elif preset.overdrive is not None:
        od = preset.overdrive
    else:
        od = amp_drive
    vals[cw_convert.PARAM_OVERDRIVE] = round(max(0.0, min(1.0, float(od))), 6)

    rot_default = bool(voicing_doc.get("rotary", {}).get("enabled", False))
    if rotary_override == "on":
        rot_on = True
    elif rotary_override == "off":
        rot_on = False
    elif preset.rotary_enabled is not None:
        rot_on = preset.rotary_enabled
    else:
        rot_on = rot_default
    vals[cw_convert.PARAM_ROTARY_BYPASS] = 1 if rot_on else 0
    vals[cw_convert.PARAM_ROTARY_SPEED] = cw_parser.ROTARY_SPEED_LABELS.get(preset.rotary_speed.lower(), 0)
    return vals


def convert_hammond_firmware(
    data: bytes,
    path: str,
    plugins,
    *,
    allow_unverified: bool = False,
    profile: str | None = None,
    voicing_name: str | None = None,
    rotary_override: str | None = None,
    drive_override: float | None = None,
    out_of_range_override: str | None = None,
    extra_hashes: dict[str, tuple[str, str]] | None = None,
):
    """Convert one Hammond firmware update file into ``(report, (perf_doc, states), sounds, assets)``."""
    extracted = hm_parser.parse_firmware(
        data,
        path,
        allow_unverified=allow_unverified,
        profile=profile,
        extra_hashes=extra_hashes,
    )
    voicing_doc = build_voicing_doc(
        extracted,
        voicing_name=voicing_name,
        rotary_override=rotary_override,
        drive_override=drive_override,
        out_of_range_override=out_of_range_override,
    )

    desc = extracted.verification.descriptor
    model_id = voicing_doc["info"]["id"]
    vname = voicing_doc["info"]["name"]
    voicing_bytes = (json.dumps(voicing_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    voicing_sha256 = hashlib.sha256(voicing_bytes).hexdigest()
    voicing_folder = f"{_safe_folder_stem(vname)}.ovoicing"
    voicing_rel_path = f"Items/{ORGAN_VOICING_TYPE}/{voicing_folder}/voicing.json"

    assets: dict[str, bytes] = {voicing_rel_path: voicing_bytes}
    item_choices = [{
        "picker": "voicing",
        "type": ORGAN_VOICING_TYPE,
        "id": model_id,
        "sha256": voicing_sha256,
    }]
    node_assets = [oscairn.model_asset(ORGAN_VOICING_TYPE, model_id, voicing_sha256)]

    plugin_ver = plugins.versions.get(ORGAN_PLUGIN_ID) or ORGAN_PLUGIN_VERSION
    plugin_hint = plugins.hint(ORGAN_PLUGIN_ID)
    plugin_outputs = plugins.outputs.get(ORGAN_PLUGIN_ID)
    plugin_pooled = plugins.pooled(ORGAN_PLUGIN_ID)

    sounds: list[tuple[dict, dict]] = []
    primary_node = None
    primary_states = None
    primary_name = vname

    for idx, preset in enumerate(extracted.presets):
        pname = _clean_text(preset.name, f"{vname} {idx + 1}", 128)
        params = build_preset_params(
            preset,
            voicing_doc,
            rotary_override=rotary_override,
            drive_override=drive_override,
            out_of_range_override=out_of_range_override,
        )
        state_bytes = cw_convert.encode_organ_state_v10(params, model_id, voicing_sha256)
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
        sdesc = f"Personal Sound built from user's own {desc.model} firmware. {registry.PERSONAL_USE_NOTICE}"
        stags = list(dict.fromkeys(["Hammond", desc.family, "Organ", "Personal-Use"]))[:16]
        sid = oscairn.stable_id("hammond-fw-sound", os.path.abspath(path), str(idx), pname)
        sdoc = oscairn.sound_doc(oscairn.info(sid, pname, sdesc, stags), onode)
        sounds.append((sdoc, sstates))
        if idx == 0:
            primary_node = onode
            primary_states = sstates
            primary_name = pname

    perf_desc = (
        f"Personal Performance built locally from user's own {desc.model} firmware "
        f"({len(extracted.presets)} preset(s)). {registry.PERSONAL_USE_NOTICE}"
    )
    perf_tags = list(dict.fromkeys(["Hammond", desc.family, "Organ", "Personal-Use"]))[:16]
    parts = [oscairn.part(1, primary_name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
    wires = oscairn.part_wires(parts, [primary_node])
    pid = oscairn.stable_id("hammond-fw-perf", os.path.abspath(path), vname)
    pdoc = oscairn.performance_doc(
        oscairn.info(pid, vname, perf_desc, perf_tags),
        120.0,
        [primary_node],
        wires,
        parts,
    )

    rep = report.Report(path, vname)
    part_rep = rep.part(0, vname, f"Hammond Firmware ({desc.model})")
    part_rep["target"] = ORGAN_PLUGIN_ID
    report.add(part_rep, report.CONVERTED, "Firmware", "Instrument", f"{desc.model} ({desc.id})")
    report.add(
        part_rep,
        report.CONVERTED if extracted.verification.verified else report.APPROXIMATED,
        "Firmware",
        "Verification",
        f"{extracted.verification.status} (SHA-256 {extracted.verification.sha256})",
    )
    report.add(part_rep, report.CONVERTED, "Organ", "Voicing", model_id)
    report.add(part_rep, report.CONVERTED, "Organ", "Extracted Tables", ", ".join(extracted.extracted_sections))
    report.add(part_rep, report.CONVERTED, "Organ", "Distribution", "Personal use only — do not distribute")
    for warn in extracted.warnings:
        report.add(part_rep, report.APPROXIMATED, "Hammond Firmware", desc.id, warn)

    return rep, (pdoc, primary_states), sounds, assets
