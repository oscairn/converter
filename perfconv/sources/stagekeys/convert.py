"""Multi-maker Stage Piano & Electric Piano -> Oscairn Piano 0.3.2 / Oscairn EP 0.4.0 converter.

Emits:
- RFC 0052 model item:
  - ``Items/org.oscairn.piano.model/<Name>.opiano-model/model.json`` (``org.oscairn.piano.model`` v1)
  - ``Items/org.oscairn.ep.model/<Name>.oep-model/model.json`` (``org.oscairn.ep.model`` v1)
- ``OSCS`` v1 binary CLAP state (24 parameters for ``org.oscairn.piano`` or 26 parameters for
  ``org.oscairn.ep``) referencing the emitted model item by ID and SHA-256.
- Optional ``org.oscairn.effects.reverb`` / ``org.oscairn.effects.chorus`` nodes when requested.
- Oscairn Sound (``.osound``) per preset and Performance (``.oscairn``) in a Format 4 ``.olib`` archive.
"""
import copy
import hashlib
import json
import os
import re

from ... import effects, oscairn, report
from ..roland import keys as roland_keys
from . import models, parser

PIANO_PLUGIN_ID = "org.oscairn.piano"
PIANO_PLUGIN_VERSION = "0.4.4"
PIANO_MODEL_TYPE = models.PIANO_MODEL_FORMAT

EP_PLUGIN_ID = "org.oscairn.ep"
EP_PLUGIN_VERSION = "0.5.4"
EP_MODEL_TYPE = models.EP_MODEL_FORMAT

# Default CLAP parameters for org.oscairn.piano (docs/parameters.md, IDs 1..24)
PIANO_DEFAULTS: dict[int, float] = {
    1: 0.0,     # Level (dB)
    2: 256.0,   # Polyphony Limit
    3: 0.0,     # Fine Tune (cents)
    4: 0.0,     # Velocity Curve (%)
    5: 0.0,     # Hammer Hardness (%)
    6: 100.0,   # Strike Point (%)
    7: 0.0,     # Hammer Knock (dB)
    8: 100.0,   # Unison Detune (%)
    9: 100.0,   # String Decay (%)
    10: 100.0,  # Tuning Stretch (%)
    11: 0.0,    # String Resonance (dB)
    12: 0.0,    # Soundboard (dB)
    13: 100.0,  # Board Decay (%)
    14: 100.0,  # Stereo Width (%)
    15: 0.0,    # Pedal Resonance (dB)
    16: 0.0,    # Half-Pedal Point (%)
    17: 100.0,  # Soft Pedal Depth (%)
    18: 0.0,    # Damper Noise (dB)
    19: 0.0,    # Pedal Noise (dB)
    20: 0.0,    # Tone (%)
    21: 0.0,    # Low (dB)
    22: 0.0,    # Mid (dB)
    23: 1000.0, # Mid Frequency (Hz)
    24: 0.0,    # High (dB)
}

# Default CLAP parameters for org.oscairn.ep 0.4.0 (IDs 1..26)
EP_DEFAULTS: dict[int, float] = {
    1: 0.0,     # Type (0=Tine, 1=Reed, 2=Clavinet)
    2: 0.0,     # Level (dB)
    3: 0.5,     # Velocity
    4: 256.0,   # Polyphony
    5: 0.5,     # Hardness
    6: 0.5,     # Bell
    7: 0.5,     # Decay
    8: 0.5,     # Pickup Distance (Bark)
    9: 0.5,     # Pickup Symmetry
    10: 0.5,    # Damper
    11: 0.5,    # Key-Off Noise
    12: 0.0,    # Bass (dB)
    13: 0.0,    # Treble (dB)
    14: 0.0,    # Drive
    15: 0.0,    # Tremolo Depth
    16: 5.0,    # Tremolo Rate (Hz)
    17: 1.0,    # Tremolo Stereo
    18: 2.0,    # Pitch Bend Range (st)
    19: 0.0,    # Clavinet Pickup (0=CB, 1=CA, 2=DB, 3=DA)
    20: 0.0,    # Mute Bar
    21: 0.0,    # Rocker Brilliant
    22: 0.0,    # Rocker Treble
    23: 0.0,    # Rocker Medium
    24: 0.0,    # Rocker Soft
    25: 0.0,    # Cabinet (0=Model)
    26: 0.0,    # Tremolo Shape (0=Model)
}

_CLAV_PICKUP_TO_IDX = {"CB": 0, "CA": 1, "DB": 2, "DA": 3}


def _clean_text(raw: str, fallback: str, max_bytes: int = 128) -> str:
    cleaned = "".join(ch for ch in raw.strip() if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    s = cleaned or fallback
    return s.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore") or fallback


def _slugify(raw: str, fallback: str, max_len: int = 28) -> str:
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
    return cleaned[:64] or "StageKeys"


def _deep_merge(base: dict, overrides: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in overrides.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


# ---------------------------------------------------------------------------
# RFC 0052 model document builders
# ---------------------------------------------------------------------------

def build_model_doc(
    bank: parser.StageKeysBank,
    *,
    model_override: str | None = None,
    cabinet_override: str | None = None,
    tremolo_shape_override: str | None = None,
) -> tuple[dict, str, dict]:
    """Build and strictly validate a ``.opiano-model`` or ``.oep-model`` document.

    Returns ``(model_doc, canonical_profile_key, profile_meta)``.
    """
    profile_key, profile = models.get_profile(model_override or bank.profile)
    engine = profile["engine"]
    merged = _deep_merge(profile["model"], bank.model_overrides)
    model_name = _clean_text(bank.name, profile["label"], 256)
    desc = bank.description or profile["description"]
    tags = list(dict.fromkeys([*(bank.tags or []), *profile["tags"]]))[:32]
    color = bank.color or profile["color"]

    if engine == "piano":
        # Piano info.id must be <= 64 chars
        model_id = f"org.oscairn.converted.piano-{_slugify(model_name, profile_key, 28)}"
        doc: dict = {
            "format": models.PIANO_MODEL_FORMAT,
            "version": models.PIANO_MODEL_VERSION,
            "info": {
                "id": model_id,
                "name": model_name,
                "description": desc[:4096],
                "tags": tags,
                "color": color,
            },
            "source": "modeled",
        }
        for key in ("level", "tuning", "hammer", "strings", "damper", "soundboard"):
            if key in merged:
                doc[key] = merged[key]
        models.validate_piano_model_doc(doc)
        return doc, profile_key, profile

    # Electric piano (.oep-model)
    kind = profile.get("kind", "tine")
    kind_idx = models.EP_KINDS[kind]
    if cabinet_override in models.EP_CABINET_PRESETS:
        merged["cabinet"] = cabinet_override
    if tremolo_shape_override in models.EP_TREMOLO_SHAPES:
        merged.setdefault("tremolo", {"shape": tremolo_shape_override, "stereo": kind == "tine"})
        merged["tremolo"]["shape"] = tremolo_shape_override

    model_id = f"org.oscairn.converted.ep-{_slugify(model_name, profile_key, 32)}"
    doc = {
        "format": models.EP_MODEL_FORMAT,
        "version": models.EP_MODEL_VERSION,
        "info": {
            "id": model_id,
            "name": model_name,
            "description": desc[:4096],
            "tags": tags,
            "color": color,
            "fits": {"type": kind_idx},
        },
        "source": "modeled",
    }
    for key in (
        "modes", "decay", "contact", "reach", "offset", "corner",
        "damper", "thump", "attack", "cabinet", "tremolo", "clavinet", "voicing", "level",
    ):
        if key in merged:
            doc[key] = merged[key]
    models.validate_ep_model_doc(doc)
    return doc, profile_key, profile


# ---------------------------------------------------------------------------
# Optional effects helpers
# ---------------------------------------------------------------------------

def _build_reverb_node(patch: parser.StageKeysPatch, plugins, key: str = "node-2"):
    if patch.reverb_mix is None or patch.reverb_mix <= 0.0:
        return None
    decay = patch.reverb_decay if patch.reverb_decay is not None else 2.2
    params = {
        1: 0.0,  # Hall
        2: round(max(0.2, min(12.0, decay)), 3),
        3: 20.0,
        4: 0.5,
        5: 6000.0,
        6: round(max(0.0, min(1.0, patch.reverb_mix)), 4),
    }
    state = roland_keys.encode_oscs_state(params)
    node = oscairn.node(
        key, "Stage Reverb", effects.REVERB,
        plugins.version(effects.REVERB), plugins.hint(effects.REVERB),
        outputs=plugins.outputs.get(effects.REVERB),
    )
    return node, oscairn.NodeState(effects.REVERB, state, pool=False, name="Stage Reverb")


def _build_chorus_node(patch: parser.StageKeysPatch, plugins, key: str = "node-3"):
    if patch.chorus_mix is None or patch.chorus_mix <= 0.0:
        return None
    rate = patch.chorus_rate if patch.chorus_rate is not None else 0.7
    params = {
        1: 0.0,  # Stereo Chorus
        2: round(max(0.05, min(8.0, rate)), 3),
        3: 0.45,
        4: 0.25,
        5: round(max(0.0, min(1.0, patch.chorus_mix)), 4),
    }
    state = roland_keys.encode_oscs_state(params)
    node = oscairn.node(
        key, "Stage Chorus", effects.CHORUS,
        plugins.version(effects.CHORUS), plugins.hint(effects.CHORUS),
        outputs=plugins.outputs.get(effects.CHORUS),
    )
    return node, oscairn.NodeState(effects.CHORUS, state, pool=False, name="Stage Chorus")


# ---------------------------------------------------------------------------
# Patch parameter builders
# ---------------------------------------------------------------------------

def build_piano_params(patch: parser.StageKeysPatch) -> dict[int, float]:
    params = dict(PIANO_DEFAULTS)
    for pid, val in patch.piano_params.items():
        if pid in PIANO_DEFAULTS:
            params[pid] = float(val)
    return params


def build_ep_params(
    patch: parser.StageKeysPatch,
    model_doc: dict,
    profile: dict,
    *,
    cabinet_override: str | None = None,
    tremolo_shape_override: str | None = None,
) -> dict[int, float]:
    params = dict(EP_DEFAULTS)
    kind_idx = models.EP_KINDS[profile.get("kind", "tine")]
    params[1] = float(kind_idx)

    # Seed stereo tremolo & clavinet defaults from the model document
    if "tremolo" in model_doc and "stereo" in model_doc["tremolo"]:
        params[17] = 1.0 if model_doc["tremolo"]["stereo"] else 0.0
    if "clavinet" in model_doc:
        clav = model_doc["clavinet"]
        if "pickup" in clav:
            params[19] = float(_CLAV_PICKUP_TO_IDX.get(clav["pickup"], 0))
        if "mute" in clav:
            params[20] = float(clav["mute"])
        rk = clav.get("rocker", {})
        params[21] = 1.0 if rk.get("brilliant") else 0.0
        params[22] = 1.0 if rk.get("treble") else 0.0
        params[23] = 1.0 if rk.get("medium") else 0.0
        params[24] = 1.0 if rk.get("soft") else 0.0

    for pid, val in patch.ep_params.items():
        if pid in EP_DEFAULTS:
            params[pid] = float(val)

    # Ensure model-driven overrides take precedence when explicitly forced
    if cabinet_override is not None:
        params[25] = 0.0  # "Model"
    if tremolo_shape_override is not None:
        params[26] = 0.0  # "Model"
    return params


# ---------------------------------------------------------------------------
# High-level converter -> (Report, (perf_doc, states), [(sound_doc, states)], assets)
# ---------------------------------------------------------------------------

def convert_stagekeys(
    data: bytes,
    path: str,
    plugins,
    *,
    model_override: str | None = None,
    cabinet_override: str | None = None,
    tremolo_shape_override: str | None = None,
    with_effects: bool = True,
):
    """Convert one stage-keys file into ``(report, (perf_doc, states), sounds, assets)``."""
    bank = parser.parse_file(data, path)
    model_doc, profile_key, profile = build_model_doc(
        bank,
        model_override=model_override,
        cabinet_override=cabinet_override,
        tremolo_shape_override=tremolo_shape_override,
    )
    engine = profile["engine"]
    is_piano = engine == "piano"

    plugin_id = PIANO_PLUGIN_ID if is_piano else EP_PLUGIN_ID
    default_ver = PIANO_PLUGIN_VERSION if is_piano else EP_PLUGIN_VERSION
    model_type = PIANO_MODEL_TYPE if is_piano else EP_MODEL_TYPE
    model_ext = ".opiano-model" if is_piano else ".oep-model"

    model_id = model_doc["info"]["id"]
    model_name = model_doc["info"]["name"]
    model_bytes = (json.dumps(model_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    model_sha256 = hashlib.sha256(model_bytes).hexdigest()
    model_folder = f"{_safe_folder_stem(model_name)}{model_ext}"
    model_rel_path = f"Items/{model_type}/{model_folder}/model.json"

    assets: dict[str, bytes] = {model_rel_path: model_bytes}
    choice = {
        "picker": "model",
        "type": model_type,
        "id": model_id,
        "sha256": model_sha256,
    }
    item_choices = [choice]
    node_assets = [oscairn.model_asset(model_type, model_id, model_sha256)]

    plugin_ver = plugins.versions.get(plugin_id) or default_ver
    plugin_hint = plugins.hint(plugin_id)
    plugin_outputs = plugins.outputs.get(plugin_id)
    plugin_pooled = plugins.pooled(plugin_id)

    sounds: list[tuple[dict, dict]] = []
    primary_nodes = None
    primary_states = None
    primary_name = model_name

    for idx, patch in enumerate(bank.presets):
        pname = _clean_text(patch.name, f"{model_name} {idx + 1}", 128)
        if is_piano:
            params = build_piano_params(patch)
        else:
            params = build_ep_params(
                patch, model_doc, profile,
                cabinet_override=cabinet_override,
                tremolo_shape_override=tremolo_shape_override,
            )
        state_bytes = roland_keys.encode_oscs_state(params, choice)
        inst_node = oscairn.node(
            "node-1",
            pname,
            plugin_id,
            plugin_ver,
            plugin_hint,
            assets=node_assets,
            outputs=plugin_outputs,
            item_choices=item_choices,
        )
        nodes = [inst_node]
        sstates: dict[str, oscairn.NodeState] = {
            "node-1": oscairn.NodeState(plugin_id, state_bytes, pool=plugin_pooled, name=pname),
        }

        if with_effects:
            next_idx = 2
            chorus = _build_chorus_node(patch, plugins, key=f"node-{next_idx}")
            if chorus is not None:
                cnode, cstate = chorus
                nodes.append(cnode)
                sstates[cnode["key"]] = cstate
                next_idx += 1
            reverb = _build_reverb_node(patch, plugins, key=f"node-{next_idx}")
            if reverb is not None:
                rnode, rstate = reverb
                nodes.append(rnode)
                sstates[rnode["key"]] = rstate

        sdesc = f"Converted from {bank.source_format} ({profile['label']})"
        base_cat = "Acoustic Piano" if is_piano else "Electric Piano"
        stags = list(dict.fromkeys([profile["maker"], base_cat, *bank.tags]))[:16]
        sid = oscairn.stable_id("stagekeys-sound", os.path.abspath(path), str(idx), pname)
        sdoc = oscairn.sound_doc(oscairn.info(sid, pname, sdesc, stags), *nodes)
        sounds.append((sdoc, sstates))
        if idx == 0:
            primary_nodes = nodes
            primary_states = sstates
            primary_name = pname

    perf_desc = f"Converted from {bank.source_format} ({profile['label']}, {len(bank.presets)} preset(s))"
    base_cat = "Acoustic Piano" if is_piano else "Electric Piano"
    perf_tags = list(dict.fromkeys([profile["maker"], base_cat, *bank.tags]))[:16]
    chain = [n["key"] for n in primary_nodes]
    parts = [oscairn.part(1, primary_name, chain, [oscairn.zone()], level=1.0, pan=0.0)]
    wires = oscairn.part_wires(parts, primary_nodes)
    pid = oscairn.stable_id("stagekeys-perf", os.path.abspath(path), model_name)
    pdoc = oscairn.performance_doc(
        oscairn.info(pid, model_name, perf_desc, perf_tags),
        120.0,
        primary_nodes,
        wires,
        parts,
    )

    rep = report.Report(path, model_name)
    part_rep = rep.part(0, model_name, f"Stage Keys ({bank.source_format})")
    part_rep["target"] = plugin_id
    report.add(part_rep, report.CONVERTED, base_cat, "Model", f"{profile['label']} ({profile_key})")
    report.add(part_rep, report.CONVERTED, base_cat, "Item", model_id)
    report.add(part_rep, report.CONVERTED, base_cat, "Presets", f"{len(bank.presets)} preset(s)")
    if is_piano:
        sb_count = len(model_doc.get("soundboard", {}).get("modes", ()))
        report.add(part_rep, report.CONVERTED, base_cat, "Soundboard Modes", str(sb_count))
    else:
        cab = model_doc.get("cabinet", "model")
        cab_label = cab if isinstance(cab, str) else "custom-curve"
        report.add(part_rep, report.CONVERTED, base_cat, "Cabinet", cab_label)
        if "voicing" in model_doc:
            report.add(part_rep, report.CONVERTED, base_cat, "Per-Key Voicing", f"{len(model_doc['voicing'])} keys")
    for warn in bank.warnings:
        report.add(part_rep, report.APPROXIMATED, "Stage Keys", bank.source_format, warn)

    return rep, (pdoc, primary_states), sounds, assets
