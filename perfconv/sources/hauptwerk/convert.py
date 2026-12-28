"""Hauptwerk ``.Organ_Hauptwerk_xml`` -> ``org.oscairn.classical-organ`` (0.6.0) converter.

Reuses :func:`perfconv.sources.grandorgue.convert.build_model_doc` and ``OSCS`` v2 CLAP state
encoding so Hauptwerk and GrandOrgue emit identical RFC 0052 ``.oorgan-model`` schemas,
``.osp`` sample packs, Sounds (``.osound``), and Performances (``.oscairn``).
"""
import hashlib
import json
import os

from ... import oscairn, report
from ..grandorgue import convert as go_convert
from . import xml_parser

CLASSICAL_ORGAN_PLUGIN_ID = go_convert.CLASSICAL_ORGAN_PLUGIN_ID
CLASSICAL_ORGAN_MODEL_TYPE = go_convert.CLASSICAL_ORGAN_MODEL_TYPE
STATE_VERSION = go_convert.STATE_VERSION
BASS_COUPLER_MODES = go_convert.BASS_COUPLER_MODES


def convert_organ(
    data: bytes,
    path: str,
    plugins,
    *,
    packs=None,
    mono: bool = False,
    max_releases: int = 4,
    force_modeled: bool = False,
    bass_coupler_top: int = 59,
    bass_coupler_mode: str = "lowest",
):
    """Convert one Hauptwerk ``.Organ_Hauptwerk_xml`` buffer into ``(report, (doc, states), sounds, assets)``."""
    organ = xml_parser.parse_hauptwerk_xml(data, source_name=path)
    root = os.path.dirname(os.path.abspath(path)) if path else None

    model_doc, osp_assets, stats = go_convert.build_model_doc(
        organ,
        root=root,
        packs=packs,
        mono=mono,
        max_releases=max_releases,
        force_modeled=force_modeled,
        bass_coupler_top=bass_coupler_top,
        bass_coupler_mode=bass_coupler_mode,
    )

    model_id = model_doc["info"]["id"]
    organ_name = model_doc["info"]["name"]
    model_bytes = (json.dumps(model_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    model_sha256 = hashlib.sha256(model_bytes).hexdigest()
    model_folder = f"{go_convert._safe_folder_stem(organ_name)}.oorgan-model"
    model_rel_path = f"Items/{CLASSICAL_ORGAN_MODEL_TYPE}/{model_folder}/model.json"

    assets: dict[str, bytes | str] = {model_rel_path: model_bytes}
    assets.update(osp_assets)

    params = go_convert._build_plugin_params(model_doc, organ)
    state_body = {
        "model": {"type": CLASSICAL_ORGAN_MODEL_TYPE, "id": model_id, "sha256": model_sha256},
        "drawn": list(model_doc.get("initial", ())),
        "bassSplit": float(model_doc.get("bassCouplerTop", 59)),
    }
    state_bytes = go_convert.encode_oscs_state(params, state_body, state_version=STATE_VERSION)

    item_choices = [{
        "picker": "model",
        "type": CLASSICAL_ORGAN_MODEL_TYPE,
        "id": model_id,
        "sha256": model_sha256,
    }]
    node_assets = [oscairn.model_asset(CLASSICAL_ORGAN_MODEL_TYPE, model_id, model_sha256)]

    onode = oscairn.node(
        "node-1",
        organ_name,
        CLASSICAL_ORGAN_PLUGIN_ID,
        plugins.version(CLASSICAL_ORGAN_PLUGIN_ID),
        plugins.hint(CLASSICAL_ORGAN_PLUGIN_ID),
        assets=node_assets,
        outputs=plugins.outputs.get(CLASSICAL_ORGAN_PLUGIN_ID),
        item_choices=item_choices,
    )
    states = {
        "node-1": oscairn.NodeState(
            CLASSICAL_ORGAN_PLUGIN_ID,
            state_bytes,
            pool=plugins.pooled(CLASSICAL_ORGAN_PLUGIN_ID),
            name=organ_name,
        ),
    }

    desc = f"Converted from Hauptwerk XML ({stats['divisions']} divisions, {stats['stops']} stops)"
    tags = ["Hauptwerk", "Classical Organ", "Pipe Organ"]
    sid = oscairn.stable_id("hauptwerk-sound", os.path.abspath(path), organ_name)
    sdoc = oscairn.sound_doc(oscairn.info(sid, organ_name, desc, tags), onode)

    parts = [oscairn.part(1, organ_name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
    wires = oscairn.part_wires(parts, [onode])
    pid = oscairn.stable_id("hauptwerk-perf", os.path.abspath(path), organ_name)
    pdoc = oscairn.performance_doc(oscairn.info(pid, organ_name, desc, tags), 120.0, [onode], wires, parts)

    rep = report.Report(path, organ_name)
    part_rep = rep.part(0, organ_name, "Hauptwerk XML")
    part_rep["target"] = CLASSICAL_ORGAN_PLUGIN_ID
    report.add(part_rep, report.CONVERTED, "Organ", "Divisions", f"{stats['divisions']} division(s)")
    report.add(part_rep, report.CONVERTED, "Organ", "Stops", f"{stats['stops']} stop(s), {stats['ranks']} rank(s)")
    if stats["couplers"]:
        report.add(part_rep, report.CONVERTED, "Organ", "Couplers", f"{stats['couplers']} coupler(s)")
    if stats["tremulants"]:
        report.add(part_rep, report.CONVERTED, "Organ", "Tremulants", f"{stats['tremulants']} tremulant(s)")
    if stats["enclosures"]:
        report.add(part_rep, report.CONVERTED, "Organ", "Enclosures", f"{stats['enclosures']} enclosure(s)")
    if stats["generals"]:
        report.add(part_rep, report.CONVERTED, "Organ", "Generals", f"{stats['generals']} general piston(s)")
    for warn in stats["warnings"]:
        report.add(part_rep, report.APPROXIMATED, "Hauptwerk", "XML", warn)

    return rep, (pdoc, states), [(sdoc, states)], assets
