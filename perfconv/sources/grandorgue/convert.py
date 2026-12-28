"""GrandOrgue ``.organ`` (ODF) -> ``org.oscairn.classical-organ`` (0.6.0) converter.

Emits:
- RFC 0052 organ model item: ``Items/org.oscairn.classical-organ.model/<slug>.oorgan-model/model.json``
  conforming to ``org.oscairn.classical-organ`` 0.6.0 (including ``generals``, ``bassCouplerTop``,
  and ``bassCouplerMode``).
- Optional one-record ``.osp`` sample packs under ``Items/org.oscairn.sample-types.sample/<id>.osp``
  when pipe WAV files are present and ``samplepack`` is available.
- Modeled pipe rank fallback when pipe WAV files are absent or ``--modeled`` is requested.
- Oscairn Sound (``.osound``) and Performance (``.oscairn``) with ``OSCS`` v2 CLAP state and
  ``itemChoices`` referencing the emitted ``.oorgan-model``.
"""
import hashlib
import json
import math
import os
import re
import struct

from ... import oscairn, report
from . import odf

CLASSICAL_ORGAN_PLUGIN_ID = "org.oscairn.classical-organ"
CLASSICAL_ORGAN_MODEL_TYPE = "org.oscairn.classical-organ.model"
MODEL_FORMAT_VERSION = 1
STATE_VERSION = 2

ENGINE_SAMPLE_BUDGET = 128 << 20  # 128 MiB uncompressed 16-bit PCM budget

# Limits from org.oscairn.classical-organ 0.6.0 (classical-organ-core)
MAX_CHESTS = 32
MAX_ENCLOSURES = 8
MAX_DIVISIONS = 8
MAX_RANKS = 512
MAX_STOPS = 512
MAX_COUPLERS = 64
MAX_TREMULANTS = 16
MAX_GENERALS = 10
MAX_ATTACKS = 4
MAX_RELEASES = 4
STOP_BLOCK = 32

# CLAP Parameter IDs for org.oscairn.classical-organ 0.6.0
PARAM_VOLUME = 0
PARAM_TUNING = 1
PARAM_CRESCENDO = 2
PARAM_TUTTI = 3
PARAM_BASS_COUPLER = 4
PARAM_MELODY_COUPLER = 5
PARAM_BASS_SPLIT = 6
PARAM_BASS_MODE = 7
PARAM_FLEXIBILITY = 10
PARAM_INSTABILITY = 11
PARAM_CHIFF = 12
PARAM_TREMULANT_RATE = 20
PARAM_TREMULANT_DEPTH = 21
PARAM_STOP_BASE = 1000
PARAM_COUPLER_BASE = 2000
PARAM_TREMULANT_BASE = 2100
PARAM_SHOE_BASE = 2200

BASS_COUPLER_MODES = ("lowest", "noRetrigger")
_OSCS_MAGIC = b"OSCS"


# ---------------------------------------------------------------------------
# OSCS v2 binary CLAP state codec for org.oscairn.classical-organ 0.6.0
# ---------------------------------------------------------------------------

def encode_oscs_state(params: dict[int, float], body: dict, state_version: int = STATE_VERSION) -> bytes:
    """Encode an ``OSCS`` binary CLAP state (oscairn-plugin SDK format)."""
    ordered = sorted(params.items())
    body_bytes = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    out = bytearray()
    out.extend(_OSCS_MAGIC)
    out.append(1)  # OSCS container format 1
    out.extend(struct.pack("<II", int(state_version), len(ordered)))
    for pid, val in ordered:
        out.extend(struct.pack("<Id", int(pid), float(val)))
    out.extend(struct.pack("<I", len(body_bytes)))
    out.extend(body_bytes)
    return bytes(out)


def decode_oscs_state(data: bytes) -> tuple[int, dict[int, float], dict]:
    """Decode an ``OSCS`` binary CLAP state into ``(state_version, params_by_id, body_dict)``."""
    if len(data) < 17 or data[:4] != _OSCS_MAGIC or data[4] != 1:
        raise ValueError("not an OSCS state")
    state_version, count = struct.unpack_from("<II", data, 5)
    pos = 13
    params: dict[int, float] = {}
    for _ in range(count):
        pid, val = struct.unpack_from("<Id", data, pos)
        params[pid] = val
        pos += 12
    body_len = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    body_bytes = data[pos:pos + body_len]
    body = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
    return state_version, params, body


# ---------------------------------------------------------------------------
# Text & ID sanitization matching classical-organ-core rules
# ---------------------------------------------------------------------------

def clean_text(raw: str, fallback: str) -> str:
    """Sanitize a human-readable name to 1..=64 non-control UTF-8 bytes."""
    cleaned = "".join(ch for ch in raw.strip() if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    s = cleaned or fallback
    b = s.encode("utf-8")[:64]
    return b.decode("utf-8", errors="ignore") or fallback


def slugify(raw: str, fallback: str, max_len: int = 48) -> str:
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
    slug = "".join(out).rstrip("-")
    return slug or fallback


def unique_id(base: str, used: set[str]) -> str:
    base = clean_text(base, "item")
    if base not in used:
        used.add(base)
        return base
    for n in range(2, 10_000):
        suffix = f"-{n}"
        cut = base.encode("utf-8")[: 64 - len(suffix)].decode("utf-8", errors="ignore")
        cand = f"{cut}{suffix}"
        if cand not in used:
            used.add(cand)
            return cand
    cand = f"id-{len(used)}"
    used.add(cand)
    return cand


def _canonical_division_id(manual: odf.ManualOdf, used: set[str]) -> str:
    """Prefer ``pedal``, ``great``, ``swell`` IDs when unambiguous so Bass & Melody Couplers work."""
    low = manual.name.lower()
    if manual.index == 0 or "pedal" in low or "pédale" in low:
        base = "pedal"
    elif any(k in low for k in ("great", "hauptwerk", "grand orgue", "grand-orgue", "hoofdwerk")):
        base = "great"
    elif any(k in low for k in ("swell", "récit", "recit", "schwellwerk", "zwelwerk")):
        base = "swell"
    else:
        base = slugify(manual.name, f"manual-{manual.index}", 32)
    return unique_id(base, used)


def _safe_folder_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip().lstrip(".")
    return cleaned[:64] or "Organ"


# ---------------------------------------------------------------------------
# Sampled release & attack normalization
# ---------------------------------------------------------------------------

def finalize_releases(raw_releases: list[tuple[float | None, dict]], max_releases: int = 4) -> list[dict]:
    """Normalize ``(max_hold_ms, ReleaseDoc)`` pairs to strictly rising finite limits with ``None`` last."""
    cap = max(0, min(MAX_RELEASES, int(max_releases)))
    if cap == 0 or not raw_releases:
        return []
    ordered = sorted(raw_releases, key=lambda pair: (pair[0] is None, pair[0] if pair[0] is not None else 0.0))
    if len(ordered) > cap:
        last = ordered[-1]
        ordered = ordered[: cap - 1] + [last]
    out: list[dict] = []
    prev = 0.0
    total = len(ordered)
    for idx, (limit, rel) in enumerate(ordered):
        entry = dict(rel)
        if idx + 1 == total:
            entry.pop("max_hold_ms", None)
            out.append(entry)
        elif limit is not None:
            clamped = max(1.0, min(599_000.0, float(limit)))
            if clamped > prev:
                entry["max_hold_ms"] = round(clamped, 3)
                prev = clamped
                out.append(entry)
    return out


def finalize_attacks(raw_attacks: list[tuple[float | None, dict]]) -> list[dict]:
    """Normalize ``(max_silence_ms, AttackDoc)`` pairs to strictly rising finite limits with ``None`` last."""
    if not raw_attacks:
        return []
    ordered = sorted(raw_attacks, key=lambda pair: (pair[0] is None, pair[0] if pair[0] is not None else 0.0))
    if len(ordered) > MAX_ATTACKS:
        last = ordered[-1]
        ordered = ordered[: MAX_ATTACKS - 1] + [last]
    out: list[dict] = []
    prev = 0.0
    total = len(ordered)
    for idx, (limit, atk) in enumerate(ordered):
        entry = dict(atk)
        if idx + 1 == total:
            entry.pop("max_silence_ms", None)
            out.append(entry)
        elif limit is not None:
            clamped = max(1.0, min(599_000.0, float(limit)))
            if clamped > prev:
                entry["max_silence_ms"] = round(clamped, 3)
                prev = clamped
                out.append(entry)
    return out


# ---------------------------------------------------------------------------
# Modeled pipe voicing fallback (for metadata-only ODFs or --modeled)
# ---------------------------------------------------------------------------

def _synthesize_modeled_pipe(rank: odf.RankOdf) -> dict:
    """Build a valid ``org.oscairn.classical-organ`` modeled ``pipe`` voicing from ODF metadata."""
    low = rank.name.lower()
    is_reed = any(k in low for k in (
        "trumpet", "trompette", "trompete", "oboe", "hautbois", "posaune", "trombone",
        "fagott", "bassoon", "clarion", "clairon", "vox humana", "cromorne", "krummhorn",
        "schalmei", "reed", "bombarde", "tuba", "cor anglais", "dulzian",
    ))
    is_flute = any(k in low for k in (
        "flute", "flöte", "flote", "gedackt", "gedeckt", "bourdon", "bordun", "subbass",
        "rohr", "koppel", "holz", "spitz", "nachthorn", "piccolo", "wald", "block",
    ))
    is_string = any(k in low for k in (
        "gamba", "gambe", "salicional", "celeste", "céleste", "voix", "viola", "violone", "string", "aeoline",
    ))

    if is_reed:
        pipe: dict = {
            "kind": "reed",
            "harmonics": [
                [36, [0.0, -2.0, -4.0, -6.0, -9.0, -12.0, -16.0, -20.0]],
                [96, [0.0, -4.0, -8.0, -14.0, -20.0]],
            ],
            "speaking": {"ms": [[36, 40.0], [96, 12.0]], "tilt": -4.0},
            "breath": -52.0,
            "drift": 1.2,
            "variation": 0.45,
            "release": [[36, 120.0], [96, 45.0]],
        }
    elif is_flute:
        pipe = {
            "kind": "flue",
            "harmonics": [
                [36, [0.0, -24.0, -14.0, -34.0, -26.0]],
                [96, [0.0, -32.0, -24.0]],
            ],
            "speaking": {"ms": [[36, 85.0], [96, 18.0]], "tilt": -8.0},
            "chiff": {"level": -18.0, "ms": [[36, 65.0], [96, 16.0]]},
            "breath": -54.0,
            "drift": 1.0,
            "variation": 0.5,
            "release": [[36, 150.0], [96, 55.0]],
        }
    elif is_string:
        pipe = {
            "kind": "flue",
            "harmonics": [
                [36, [0.0, -3.0, -6.0, -9.0, -12.0, -16.0, -22.0]],
                [96, [0.0, -6.0, -12.0, -20.0]],
            ],
            "speaking": {"ms": [[36, 110.0], [96, 25.0]], "tilt": -6.0},
            "breath": -56.0,
            "drift": 1.2,
            "variation": 0.5,
            "release": [[36, 160.0], [96, 60.0]],
        }
    else:
        # Principal / Diapason / Octave / Mixture default
        pipe = {
            "kind": "flue",
            "harmonics": [
                [36, [0.0, -4.0, -8.0, -12.0, -16.0, -20.0]],
                [96, [0.0, -8.0, -14.0, -22.0]],
            ],
            "speaking": {"ms": [[36, 65.0], [96, 15.0]], "tilt": -6.0},
            "chiff": {"level": -22.0, "ms": [[36, 45.0], [96, 12.0]]},
            "breath": -58.0,
            "drift": 0.8,
            "variation": 0.4,
            "release": [[36, 140.0], [96, 50.0]],
        }

    detune = round(max(-100.0, min(100.0, rank.pitch_tuning_cents)), 3)
    if abs(detune) > 1e-6:
        pipe["detune"] = detune
    if rank.percussive:
        pipe["struck"] = True
    return pipe


# ---------------------------------------------------------------------------
# Sample loading & caching
# ---------------------------------------------------------------------------

class _SampleLoader:
    """Loads, validates, and optionally packs WAV pipe recordings with deduplication."""

    def __init__(self, root: str | None, packs, mono: bool):
        self.root = root
        self.packs = packs
        self.mono = mono
        self.cache: dict[str, tuple[str, odf.WavInfo]] = {}
        self.osp_assets: dict[str, str] = {}
        self.unpacked_count = 0
        self.pcm_bytes = 0
        self._counted_ids: set[str] = set()

    def load(self, rel_path: str) -> tuple[str, odf.WavInfo]:
        key = rel_path.strip().replace("\\", "/").lower()
        if key in self.cache:
            return self.cache[key]
        if not self.root:
            raise FileNotFoundError(f"no organ root directory for {rel_path!r}")
        full = odf.resolve_safe_path(self.root, rel_path)
        info = odf.read_wav_info(full, mono=self.mono)
        if self.packs is not None:
            sid, osp_path = self.packs.record(full)
            self.osp_assets[oscairn.SAMPLES + sid + ".osp"] = osp_path
        else:
            h = hashlib.sha256()
            with open(full, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            sid = h.hexdigest()
            self.unpacked_count += 1
        if sid not in self._counted_ids:
            self._counted_ids.add(sid)
            self.pcm_bytes += info.pcm16_bytes
        self.cache[key] = (sid, info)
        return sid, info


# ---------------------------------------------------------------------------
# Model document builder
# ---------------------------------------------------------------------------

def build_model_doc(
    organ: odf.OrganOdf,
    root: str | None = None,
    packs=None,
    *,
    mono: bool = False,
    max_releases: int = 4,
    force_modeled: bool = False,
    bass_coupler_top: int = 59,
    bass_coupler_mode: str = "lowest",
) -> tuple[dict, dict, dict]:
    """Convert :class:`odf.OrganOdf` into ``(model_doc, osp_assets, stats)``.

    ``model_doc`` conforms strictly to ``org.oscairn.classical-organ`` 0.6.0
    (``org.oscairn.classical-organ.model`` v1).
    """
    if bass_coupler_mode not in BASS_COUPLER_MODES:
        raise ValueError(f"bass_coupler_mode must be one of {BASS_COUPLER_MODES}, got {bass_coupler_mode!r}")
    bass_top = max(36, min(67, int(bass_coupler_top)))

    organ_name = clean_text(organ.name, "Converted Organ")
    organ_id = f"org.oscairn.converted.{slugify(organ_name, 'organ', 40)}"
    warnings: list[str] = list(organ.warnings)

    # 1. Enclosures
    enclosures: list[dict] = []
    enclosure_ids: dict[int, str] = {}
    used_enc_ids: set[str] = set()
    for enc in organ.enclosures:
        if len(enclosures) >= MAX_ENCLOSURES:
            warnings.append(f"Enclosure{enc.index:03d} skipped: exceeds {MAX_ENCLOSURES} enclosures limit")
            continue
        ename = clean_text(enc.name, f"Enclosure {enc.index}")
        eid = unique_id(slugify(ename, f"enc-{enc.index}", 32), used_enc_ids)
        level_db = round(max(-80.0, min(0.0, 20.0 * math.log10(max(0.01, enc.amp_min_level) / 100.0))), 3)
        enclosure_ids[enc.index] = eid
        enclosures.append({
            "id": eid,
            "name": ename,
            "closed": {"level": level_db, "shelf_hz": 900.0, "shelf": -12.0},
        })

    # 2. Windchests
    chests: list[dict] = []
    chest_ids: dict[int, str] = {}
    used_chest_ids: set[str] = set()
    for wc in organ.windchests:
        if len(chests) >= MAX_CHESTS:
            warnings.append(f"WindchestGroup{wc.index:03d} skipped: exceeds {MAX_CHESTS} chests limit")
            continue
        cid = unique_id(slugify(wc.name, f"chest-{wc.index}", 32), used_chest_ids)
        chest_doc: dict = {"id": cid, "capacity": 400.0, "supply": 2000.0}
        if wc.enclosure_indices:
            enc_id = enclosure_ids.get(wc.enclosure_indices[0])
            if enc_id:
                chest_doc["enclosure"] = enc_id
            if len(wc.enclosure_indices) > 1:
                warnings.append(f"WindchestGroup{wc.index:03d}: multiple enclosures approximated by Enclosure001")
        chest_ids[wc.index] = cid
        chests.append(chest_doc)
    if not chests:
        chest_ids[1] = "main"
        chests.append({"id": "main", "capacity": 400.0, "supply": 2000.0})
    default_chest = chests[0]["id"]

    # 3. Divisions (from Manuals)
    divisions: list[dict] = []
    manual_div_id: dict[int, str] = {}
    used_div_ids: set[str] = set()
    for manual in organ.manuals:
        if len(divisions) >= MAX_DIVISIONS:
            warnings.append(f"Manual{manual.index:03d} skipped: exceeds {MAX_DIVISIONS} divisions limit")
            continue
        mname = clean_text(manual.name, "Pedal" if manual.index == 0 else f"Manual {manual.index}")
        did = _canonical_division_id(manual, used_div_ids)
        manual_div_id[manual.index] = did
        divisions.append({"id": did, "name": mname, "channel": len(divisions) + 1})
    if not divisions:
        manual_div_id[1] = "great"
        divisions.append({"id": "great", "name": "Great", "channel": 1})

    # 4. Build pipes & ranks (with two-pass REF:MMM:SSS:PPP borrowing)
    loader = _SampleLoader(root, packs, mono)
    pipe_registry: dict[tuple[int, int, int], dict] = {}
    ranks_out: list[dict] = []
    used_rank_ids: set[str] = set()
    rank_by_num: dict[int, str] = {}
    total_pipes = 0
    sampled_ranks = 0
    modeled_ranks = 0

    def _build_sampled_pipe(pipe_odf: odf.PipeOdf, rank_pitch_cents: float) -> dict | None:
        sid, info = loader.load(pipe_odf.path)
        loops = list(pipe_odf.loops) if pipe_odf.loops else list(info.loops)
        primary_atk: dict = {"sample": sid}
        if loops:
            primary_atk["loops"] = [[int(s), int(e)] for s, e in loops]
        raw_attacks: list[tuple[float | None, dict]] = [(None, primary_atk)]
        for extra in pipe_odf.extra_attacks:
            try:
                esid, einfo = loader.load(extra.path)
            except (OSError, ValueError) as exc:
                warnings.append(f"Pipe{pipe_odf.pipe_num:03d} extra attack {extra.path!r} skipped: {exc}")
                continue
            eloops = list(extra.loops) if extra.loops else list(einfo.loops)
            eatk: dict = {"sample": esid}
            if eloops:
                eatk["loops"] = [[int(s), int(e)] for s, e in eloops]
            raw_attacks.append((extra.max_silence_ms, eatk))
        attacks = finalize_attacks(raw_attacks)

        raw_releases: list[tuple[float | None, dict]] = []
        for rel in pipe_odf.releases:
            try:
                rsid, _rinfo = loader.load(rel.path)
            except (OSError, ValueError) as exc:
                warnings.append(f"Pipe{pipe_odf.pipe_num:03d} release {rel.path!r} skipped: {exc}")
                continue
            raw_releases.append((rel.max_hold_ms, {"sample": rsid}))
        if not raw_releases and pipe_odf.load_release:
            cue = pipe_odf.cue_point if pipe_odf.cue_point is not None else (info.cues[-1] if info.cues else None)
            if cue is not None and 0 < cue < info.frames:
                raw_releases.append((None, {"sample": sid, "start": int(cue)}))
        releases = finalize_releases(raw_releases, max_releases=max_releases)

        pdoc: dict = {"key": int(pipe_odf.key), "attacks": attacks}
        tune = round(max(-2400.0, min(2400.0, pipe_odf.tune_cents + rank_pitch_cents)), 3)
        if abs(tune) > 1e-6:
            pdoc["tune"] = tune
        if abs(pipe_odf.gain_db) > 1e-6:
            pdoc["level"] = round(pipe_odf.gain_db, 3)
        if releases:
            pdoc["releases"] = releases
        return pdoc

    # Pass 1: register non-borrowed inline stop pipes so REF:MMM:SSS:PPP works across manuals
    if not force_modeled:
        for stop in organ.stops:
            if stop.inline_rank is None or stop.manual_index not in manual_div_id:
                continue
            for pipe_odf in stop.inline_rank.pipes:
                if pipe_odf.path.upper().startswith("REF:"):
                    continue
                try:
                    pdoc = _build_sampled_pipe(pipe_odf, stop.inline_rank.pitch_tuning_cents)
                    if pdoc is not None:
                        pipe_registry[(stop.manual_index, stop.index, pipe_odf.pipe_num)] = pdoc
                except FileNotFoundError:
                    pass
                except ValueError as exc:
                    warnings.append(f"Stop{stop.index:03d} Pipe{pipe_odf.pipe_num:03d}: {exc}")

    def _build_rank(rank_odf: odf.RankOdf, fallback_id: str, manual_index: int | None = None,
                    stop_index: int | None = None) -> dict | None:
        nonlocal total_pipes, sampled_ranks, modeled_ranks
        if len(ranks_out) >= MAX_RANKS:
            warnings.append(f"Rank {rank_odf.name!r} skipped: exceeds {MAX_RANKS} ranks limit")
            return None
        footage = round(max(0.25, min(64.0, 64.0 / rank_odf.harmonic_number)), 4)
        chest = chest_ids.get(rank_odf.windchest_index, default_chest) if rank_odf.windchest_index else default_chest
        rid = unique_id(slugify(rank_odf.name, fallback_id, 48), used_rank_ids)

        sampled_pipes: list[dict] = []
        missing_wavs = 0
        if not force_modeled:
            for pipe_odf in rank_odf.pipes:
                if pipe_odf.path.upper().startswith("REF:"):
                    parts = pipe_odf.path[4:].split(":")
                    resolved_ref = None
                    if len(parts) == 3:
                        try:
                            ref_key = (int(parts[0]), int(parts[1]), int(parts[2]))
                            resolved_ref = pipe_registry.get(ref_key)
                        except ValueError:
                            resolved_ref = None
                    if resolved_ref is not None:
                        borrowed = dict(resolved_ref)
                        borrowed["key"] = int(pipe_odf.key)
                        sampled_pipes.append(borrowed)
                    else:
                        warnings.append(f"[{rank_odf.section}] Pipe{pipe_odf.pipe_num:03d}: unresolved borrowed reference {pipe_odf.path!r}")
                    continue

                if manual_index is not None and stop_index is not None and (manual_index, stop_index, pipe_odf.pipe_num) in pipe_registry:
                    sampled_pipes.append(dict(pipe_registry[(manual_index, stop_index, pipe_odf.pipe_num)]))
                    continue
                try:
                    pdoc = _build_sampled_pipe(pipe_odf, rank_odf.pitch_tuning_cents)
                    if pdoc is not None:
                        sampled_pipes.append(pdoc)
                except FileNotFoundError:
                    missing_wavs += 1
                except ValueError as exc:
                    warnings.append(f"[{rank_odf.section}] Pipe{pipe_odf.pipe_num:03d}: {exc}")

        if sampled_pipes:
            # Sort & deduplicate by key
            by_key = {}
            for p in sampled_pipes:
                by_key.setdefault(p["key"], p)
            pipes_sorted = [by_key[k] for k in sorted(by_key)]
            rdoc: dict = {
                "id": rid,
                "source": "sampled",
                "footage": footage,
                "low": pipes_sorted[0]["key"],
                "high": pipes_sorted[-1]["key"],
                "chest": chest,
                "spread": 0.35,
                "pipes": pipes_sorted,
            }
            if abs(rank_odf.gain_db) > 1e-6:
                rdoc["level"] = round(rank_odf.gain_db, 3)
            total_pipes += len(pipes_sorted)
            sampled_ranks += 1
            return rdoc

        # Modeled fallback when --modeled or WAV files are missing on disk
        keys = [p.key for p in rank_odf.pipes]
        low_key = min(keys) if keys else rank_odf.first_midi
        high_key = max(keys) if keys else min(127, rank_odf.first_midi + 60)
        if not force_modeled and missing_wavs > 0:
            warnings.append(
                f"Rank {rank_odf.name!r}: {missing_wavs} pipe WAV(s) not found on disk; synthesized modeled rank fallback"
            )
        rdoc = {
            "id": rid,
            "source": "modeled",
            "footage": footage,
            "low": int(low_key),
            "high": int(high_key),
            "chest": chest,
            "spread": 0.35,
            "pipe": _synthesize_modeled_pipe(rank_odf),
        }
        if abs(rank_odf.gain_db) > 1e-6:
            rdoc["level"] = round(rank_odf.gain_db, 3)
        modeled_ranks += 1
        return rdoc

    # Standalone [RankNNN]
    for r_num in sorted(organ.ranks):
        rdoc = _build_rank(organ.ranks[r_num], f"rank-{r_num}")
        if rdoc is not None:
            rank_by_num[r_num] = rdoc["id"]
            ranks_out.append(rdoc)

    # 5. Stops
    stops_out: list[dict] = []
    initial: list[str] = []
    used_control_ids: set[str] = set()
    # Map (manual_idx, stop_num_on_manual_1based_or_stop_id) -> stop_id for Generals
    stop_id_by_manual_and_num: dict[tuple[int, int], str] = {}
    stop_id_by_manual_and_pos: dict[tuple[int, int], str] = {}
    manual_stop_pos: dict[int, int] = {}

    for stop in organ.stops:
        div_id = manual_div_id.get(stop.manual_index)
        if div_id is None:
            continue
        if len(stops_out) >= MAX_STOPS:
            warnings.append(f"Stop{stop.index:03d} skipped: exceeds {MAX_STOPS} stops limit")
            continue
        sname = clean_text(stop.name, f"Stop {stop.index}")
        sid = unique_id(slugify(sname, f"stop-{stop.index}", 48), used_control_ids)

        stop_ranks: list[dict] = []
        if stop.rank_refs:
            for ref in stop.rank_refs[:16]:
                rid = rank_by_num.get(ref.rank_index)
                if rid:
                    sr: dict = {"rank": rid}
                    if ref.shift != 0:
                        sr["shift"] = int(ref.shift)
                    stop_ranks.append(sr)
        elif stop.inline_rank is not None:
            rdoc = _build_rank(stop.inline_rank, f"stop-{stop.index}-rank",
                               manual_index=stop.manual_index, stop_index=stop.index)
            if rdoc is not None:
                ranks_out.append(rdoc)
                stop_ranks.append({"rank": rdoc["id"]})

        if not stop_ranks:
            warnings.append(f"Stop{stop.index:03d} ({sname!r}) has no sounding ranks; skipped")
            continue

        if stop.default_engaged:
            initial.append(sid)
        slot = len(stops_out)
        stops_out.append({
            "slot": slot,
            "id": sid,
            "name": sname,
            "division": div_id,
            "ranks": stop_ranks,
        })
        pos = manual_stop_pos.get(stop.manual_index, 0) + 1
        manual_stop_pos[stop.manual_index] = pos
        stop_id_by_manual_and_num[(stop.manual_index, stop.index)] = sid
        stop_id_by_manual_and_pos[(stop.manual_index, pos)] = sid

    if not ranks_out or not stops_out:
        raise odf.OdfFormatError("GrandOrgue ODF produced no playable ranks or stops")

    # 6. Couplers
    couplers_out: list[dict] = []
    coupler_id_by_manual_and_num: dict[tuple[int, int], str] = {}
    coupler_id_by_manual_and_pos: dict[tuple[int, int], str] = {}
    manual_coupler_pos: dict[int, int] = {}

    for cpl in organ.couplers:
        from_div = manual_div_id.get(cpl.manual_index)
        if from_div is None:
            continue
        if len(couplers_out) >= MAX_COUPLERS:
            warnings.append(f"Coupler{cpl.index:03d} skipped: exceeds {MAX_COUPLERS} couplers limit")
            continue
        cname = clean_text(cpl.name, f"Coupler {cpl.index}")
        cid = unique_id(slugify(cname, f"coupler-{cpl.index}", 48), used_control_ids)
        if cpl.recursive:
            warnings.append(f"Coupler{cpl.index:03d} ({cname!r}): recursive coupler chaining approximated as direct coupler")
        if cpl.coupler_type.lower() in ("bass", "melody"):
            warnings.append(
                f"Coupler{cpl.index:03d} ({cname!r}): GrandOrgue CouplerType={cpl.coupler_type} "
                f"(use Oscairn's built-in Bass/Melody Coupler parameters)"
            )
        cdoc: dict = {"slot": len(couplers_out), "id": cid, "name": cname, "from": from_div}
        if cpl.unison_off:
            cdoc["unison_off"] = True
        else:
            to_div = manual_div_id.get(cpl.dest_manual) if cpl.dest_manual is not None else None
            if to_div is None:
                warnings.append(f"Coupler{cpl.index:03d} ({cname!r}) targets unmapped manual; skipped")
                continue
            cdoc["to"] = to_div
        if cpl.shift != 0:
            cdoc["shift"] = int(cpl.shift)
        if cpl.default_engaged:
            initial.append(cid)
        couplers_out.append(cdoc)
        pos = manual_coupler_pos.get(cpl.manual_index, 0) + 1
        manual_coupler_pos[cpl.manual_index] = pos
        coupler_id_by_manual_and_num[(cpl.manual_index, cpl.index)] = cid
        coupler_id_by_manual_and_pos[(cpl.manual_index, pos)] = cid

    # 7. Tremulants
    tremulants_out: list[dict] = []
    trem_id_by_num: dict[int, str] = {}
    for trem in organ.tremulants:
        if len(tremulants_out) >= MAX_TREMULANTS:
            warnings.append(f"Tremulant{trem.index:03d} skipped: exceeds {MAX_TREMULANTS} tremulants limit")
            continue
        tname = clean_text(trem.name, f"Tremulant {trem.index}")
        tid = unique_id(slugify(tname, f"trem-{trem.index}", 48), used_control_ids)
        linked_chests = [
            chest_ids[wc.index]
            for wc in organ.windchests
            if trem.index in wc.tremulant_indices and wc.index in chest_ids
        ]
        if not linked_chests:
            linked_chests = [default_chest]
        rate = round(max(0.1, min(20.0, 1000.0 / trem.period_ms)), 3)
        depth = round(max(0.0, min(0.5, trem.amp_mod_depth_pct / 100.0)), 4)
        if trem.trem_type.lower() == "wave":
            warnings.append(f"Tremulant{trem.index:03d} ({tname!r}): wave tremulant approximated as wind tremulant")
        if trem.default_engaged:
            initial.append(tid)
        tremulants_out.append({
            "slot": len(tremulants_out),
            "id": tid,
            "name": tname,
            "chests": linked_chests,
            "rate": rate,
            "depth": depth,
        })
        trem_id_by_num[trem.index] = tid

    # 8. Generals (up to 10 in org.oscairn.classical-organ 0.6.0)
    generals_out: list[list[str]] = []
    for gen in organ.generals:
        if len(generals_out) >= MAX_GENERALS:
            warnings.append(f"General{gen.index:03d} skipped: exceeds {MAX_GENERALS} generals limit")
            continue
        reg: list[str] = []
        for sm, sn in gen.stops:
            sid = stop_id_by_manual_and_pos.get((sm, sn)) or stop_id_by_manual_and_num.get((sm, sn))
            if sid and sid not in reg:
                reg.append(sid)
        for cm, cn in gen.couplers:
            cid = coupler_id_by_manual_and_pos.get((cm, cn)) or coupler_id_by_manual_and_num.get((cm, cn))
            if cid and cid not in reg:
                reg.append(cid)
        for tn in gen.tremulants:
            tid = trem_id_by_num.get(tn)
            if tid and tid not in reg:
                reg.append(tid)
        generals_out.append(reg)

    # 9. Non-silent reporting of unconverted ODF sections & sample budget
    if organ.divisionals_count:
        warnings.append(f"{organ.divisionals_count} GrandOrgue divisional piston(s) not converted")
    if organ.panels_count:
        warnings.append(f"{organ.panels_count} GrandOrgue console panel(s) not converted")
    if organ.switches_count:
        warnings.append(f"{organ.switches_count} GrandOrgue logic switch(es) not converted")
    if loader.unpacked_count:
        warnings.append(
            f"{loader.unpacked_count} unique WAV sample(s) referenced without --samplepack; "
            f"pass --samplepack to embed .osp sample packs"
        )
    if loader.pcm_bytes > ENGINE_SAMPLE_BUDGET:
        warnings.append(
            f"uncompressed samples ({loader.pcm_bytes / (1024 * 1024):.1f} MiB) exceed "
            f"{ENGINE_SAMPLE_BUDGET >> 20} MiB device budget; try --mono, --max-releases, or --modeled"
        )

    credit_parts = [p for p in (organ.church_name, organ.organ_builder, organ.recording_details) if p]
    info_block: dict = {"id": organ_id, "name": organ_name}
    if credit_parts:
        info_block["description"] = " | ".join(credit_parts)[:256]

    model_doc: dict = {
        "format": CLASSICAL_ORGAN_MODEL_TYPE,
        "version": MODEL_FORMAT_VERSION,
        "info": info_block,
        "chests": chests,
        "divisions": divisions,
        "ranks": ranks_out,
        "stops": stops_out,
        "bassCouplerTop": bass_top,
        "bassCouplerMode": bass_coupler_mode,
    }
    if enclosures:
        model_doc["enclosures"] = enclosures
    if couplers_out:
        model_doc["couplers"] = couplers_out
    if tremulants_out:
        model_doc["tremulants"] = tremulants_out
    if initial:
        model_doc["initial"] = initial
    if generals_out:
        model_doc["generals"] = generals_out

    stats = {
        "divisions": len(divisions),
        "chests": len(chests),
        "enclosures": len(enclosures),
        "ranks": len(ranks_out),
        "sampled_ranks": sampled_ranks,
        "modeled_ranks": modeled_ranks,
        "pipes": total_pipes,
        "stops": len(stops_out),
        "couplers": len(couplers_out),
        "tremulants": len(tremulants_out),
        "generals": len(generals_out),
        "unique_samples": len(loader._counted_ids),
        "pcm_bytes": loader.pcm_bytes,
        "warnings": warnings,
    }
    return model_doc, loader.osp_assets, stats


# ---------------------------------------------------------------------------
# High-level converter -> (Report, (perf_doc, states), [(sound_doc, states)], assets)
# ---------------------------------------------------------------------------

def _build_plugin_params(model_doc: dict, organ: odf.OrganOdf) -> dict[int, float]:
    """Build CLAP parameter values matching ``org.oscairn.classical-organ`` 0.6.0 (STATE_VERSION 2)."""
    tuning_hz = max(390.0, min(470.0, 440.0 * (2.0 ** (organ.pitch_tuning_cents / 1200.0))))
    volume_db = max(-60.0, min(12.0, organ.gain_db))
    bass_top = float(model_doc.get("bassCouplerTop", 59))

    params: dict[int, float] = {
        PARAM_VOLUME: round(volume_db, 3),
        PARAM_TUNING: round(tuning_hz, 3),
        PARAM_CRESCENDO: 0.0,
        PARAM_TUTTI: 0.0,
        PARAM_BASS_COUPLER: 0.0,
        PARAM_MELODY_COUPLER: 0.0,
        PARAM_BASS_SPLIT: bass_top,
        PARAM_BASS_MODE: 0.0,  # 0 = Model (uses model.json bassCouplerMode)
        PARAM_FLEXIBILITY: 100.0,
        PARAM_INSTABILITY: 100.0,
        PARAM_CHIFF: 100.0,
        PARAM_TREMULANT_RATE: 100.0,
        PARAM_TREMULANT_DEPTH: 100.0,
    }

    initial_set = set(model_doc.get("initial", ()))

    # Stops: STATE_VERSION 2 assigns each division its own 32-slot block
    div_order = {d["id"]: idx for idx, d in enumerate(model_doc["divisions"])}
    div_counts: dict[str, int] = {}
    for stop in model_doc["stops"]:
        did = stop["division"]
        d_idx = div_order.get(did, 0)
        s_in_div = div_counts.get(did, 0)
        div_counts[did] = s_in_div + 1
        slot = d_idx * STOP_BLOCK + s_in_div
        if slot < MAX_STOPS:
            params[PARAM_STOP_BASE + slot] = 1.0 if stop["id"] in initial_set else 0.0

    for cpl in model_doc.get("couplers", ()):
        params[PARAM_COUPLER_BASE + int(cpl["slot"])] = 1.0 if cpl["id"] in initial_set else 0.0

    for trem in model_doc.get("tremulants", ()):
        params[PARAM_TREMULANT_BASE + int(trem["slot"])] = 1.0 if trem["id"] in initial_set else 0.0

    for idx in range(len(model_doc.get("enclosures", ()))):
        params[PARAM_SHOE_BASE + idx] = 100.0

    return params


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
    """Convert one GrandOrgue ``.organ`` buffer into ``(report, (doc, states), sounds, assets)``."""
    organ = odf.parse_odf(data, source_name=path)
    root = os.path.dirname(os.path.abspath(path)) if path else None

    model_doc, osp_assets, stats = build_model_doc(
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
    model_folder = f"{_safe_folder_stem(organ_name)}.oorgan-model"
    model_rel_path = f"Items/{CLASSICAL_ORGAN_MODEL_TYPE}/{model_folder}/model.json"

    assets: dict[str, bytes | str] = {model_rel_path: model_bytes}
    assets.update(osp_assets)

    params = _build_plugin_params(model_doc, organ)
    state_body = {
        "model": {"type": CLASSICAL_ORGAN_MODEL_TYPE, "id": model_id, "sha256": model_sha256},
        "drawn": list(model_doc.get("initial", ())),
        "bassSplit": float(model_doc.get("bassCouplerTop", 59)),
    }
    state_bytes = encode_oscs_state(params, state_body, state_version=STATE_VERSION)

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

    desc = f"Converted from GrandOrgue .organ ({stats['divisions']} divisions, {stats['stops']} stops)"
    tags = ["GrandOrgue", "Classical Organ", "Pipe Organ"]
    sid = oscairn.stable_id("grandorgue-sound", os.path.abspath(path), organ_name)
    sdoc = oscairn.sound_doc(oscairn.info(sid, organ_name, desc, tags), onode)

    parts = [oscairn.part(1, organ_name, ["node-1"], [oscairn.zone()], level=1.0, pan=0.0)]
    wires = oscairn.part_wires(parts, [onode])
    pid = oscairn.stable_id("grandorgue-perf", os.path.abspath(path), organ_name)
    pdoc = oscairn.performance_doc(oscairn.info(pid, organ_name, desc, tags), 120.0, [onode], wires, parts)

    rep = report.Report(path, organ_name)
    part_rep = rep.part(0, organ_name, "GrandOrgue ODF")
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
        report.add(part_rep, report.APPROXIMATED, "GrandOrgue", "ODF", warn)

    return rep, (pdoc, states), [(sdoc, states)], assets
