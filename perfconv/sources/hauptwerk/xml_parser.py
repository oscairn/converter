"""Hauptwerk ``.Organ_Hauptwerk_xml`` parser -> :class:`perfconv.sources.grandorgue.odf.OrganOdf`.

Pure-Python stdlib implementation using ``xml.etree.ElementTree`` with size bounds,
DOCTYPE/ENTITY rejection, and safe relative path resolution (via ``odf.resolve_safe_path``).
Supports both standard Hauptwerk ``<ObjectList ObjectType="...">`` sections and direct child
elements under ``<Hauptwerk>`` / ``<OrganDefinition>``.
"""
from dataclasses import dataclass, field
import math
import os
import re
import xml.etree.ElementTree as ET

from ..grandorgue import odf

MAX_XML_BYTES = 32 << 20  # 32 MiB
MAX_ELEMENTS = 200_000

_DOCTYPE_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_FRACTION_RE = re.compile(r"^\s*(\d+)\s+(\d+)\s*/\s*(\d+)\s*$")
_SIMPLE_FRAC_RE = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")


class HauptwerkFormatError(ValueError):
    """Raised when a Hauptwerk XML file is malformed, oversized, or missing organ data."""


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _child_map(elem: ET.Element) -> dict[str, list[ET.Element]]:
    out: dict[str, list[ET.Element]] = {}
    for ch in elem:
        key = _strip_ns(ch.tag).lower()
        out.setdefault(key, []).append(ch)
    return out


def _get_text(cmap: dict[str, list[ET.Element]], *names: str, attrs: dict[str, str] | None = None) -> str | None:
    for name in names:
        low = name.lower()
        nodes = cmap.get(low)
        if nodes:
            txt = (nodes[0].text or "").strip()
            if txt != "":
                return txt
        if attrs:
            for k, v in attrs.items():
                if k.lower() == low and v.strip() != "":
                    return v.strip()
    return None


def _get_int(cmap: dict[str, list[ET.Element]], *names: str, default: int | None = None,
             attrs: dict[str, str] | None = None) -> int | None:
    raw = _get_text(cmap, *names, attrs=attrs)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        try:
            return int(float(raw))
        except ValueError:
            return default


def _get_float(cmap: dict[str, list[ET.Element]], *names: str, default: float | None = None,
               attrs: dict[str, str] | None = None) -> float | None:
    raw = _get_text(cmap, *names, attrs=attrs)
    if raw is None:
        return default
    try:
        v = float(raw)
        return v if math.isfinite(v) else default
    except ValueError:
        return default


def _get_bool(cmap: dict[str, list[ET.Element]], *names: str, default: bool = False,
              attrs: dict[str, str] | None = None) -> bool:
    raw = _get_text(cmap, *names, attrs=attrs)
    if raw is None:
        return default
    low = raw.strip().lower()
    if low in ("y", "yes", "1", "true", "on"):
        return True
    if low in ("n", "no", "0", "false", "off"):
        return False
    return default


def _parse_footage_to_harmonic(raw: str | None) -> float | None:
    """Convert a footage string (e.g. ``8'``, ``4``, ``2 2/3'``, ``1 3/5``) to GrandOrgue HarmonicNumber."""
    if not raw:
        return None
    s = raw.strip().rstrip("'\"′")
    m = _FRACTION_RE.match(s)
    if m:
        whole, num, den = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if den > 0:
            ft = whole + num / den
            return 64.0 / ft if ft > 0 else None
    m2 = _SIMPLE_FRAC_RE.match(s)
    if m2:
        num, den = int(m2.group(1)), int(m2.group(2))
        if den > 0 and num > 0:
            return 64.0 / (num / den)
    try:
        ft = float(s)
        if math.isfinite(ft) and ft > 0:
            return 64.0 / ft
    except ValueError:
        pass
    return None


def _parse_id_list(raw: str | None) -> list[int]:
    if not raw:
        return []
    out: list[int] = []
    for tok in re.split(r"[\s,;]+", raw.strip()):
        if not tok:
            continue
        try:
            out.append(int(tok))
        except ValueError:
            pass
    return out


def _join_rel_path(base: str, rel: str) -> str:
    rel_clean = rel.strip().replace("\\", "/")
    base_clean = base.strip().replace("\\", "/").strip("/")
    if not base_clean or not rel_clean:
        return rel_clean
    if rel_clean.startswith("/") or (len(rel_clean) >= 2 and rel_clean[1] == ":"):
        return rel_clean
    return f"{base_clean}/{rel_clean}"


def _amp_to_db(amp_pct: float | None, gain_db: float | None) -> float:
    db = 0.0 if gain_db is None else float(gain_db)
    if amp_pct is not None and amp_pct > 0.0 and abs(amp_pct - 100.0) > 1e-6:
        db += 20.0 * math.log10(max(0.01, amp_pct) / 100.0)
    return max(-60.0, min(24.0, db))


@dataclass
class _RawSample:
    sample_id: int
    pipe_id: int | None
    rank_id: int | None
    midi_note: int | None
    path: str
    is_release: bool = False
    max_silence_ms: float | None = None
    max_hold_ms: float | None = None
    loops: list[tuple[int, int]] = field(default_factory=list)
    load_release: bool = True
    cue_point: int | None = None


@dataclass
class _RawPipe:
    pipe_id: int
    rank_id: int
    midi_note: int
    tune_cents: float = 0.0
    gain_db: float = 0.0
    path: str = ""
    sample_id: int | None = None
    samples: list[_RawSample] = field(default_factory=list)


def _collect_objects(root: ET.Element) -> dict[str, list[ET.Element]]:
    """Collect Hauptwerk objects by canonical lowercase object type name."""
    buckets: dict[str, list[ET.Element]] = {}
    count = 0

    def _add(obj_type: str, elem: ET.Element) -> None:
        nonlocal count
        count += 1
        if count > MAX_ELEMENTS:
            raise HauptwerkFormatError(f"Hauptwerk XML exceeds {MAX_ELEMENTS} objects")
        buckets.setdefault(obj_type.lower(), []).append(elem)

    for child in root:
        tag = _strip_ns(child.tag)
        low = tag.lower()
        if low == "objectlist":
            otype = (child.attrib.get("ObjectType") or child.attrib.get("objectType") or "").strip()
            for item in child:
                item_tag = _strip_ns(item.tag)
                _add(otype or item_tag, item)
        else:
            _add(tag, child)
    return buckets


def _parse_sample_elem(elem: ET.Element, default_pipe_id: int | None = None,
                       default_rank_id: int | None = None, default_midi: int | None = None,
                       rank_folder: str = "") -> _RawSample | None:
    cmap = _child_map(elem)
    attrs = elem.attrib
    path = _get_text(cmap, "Path", "FileName", "SamplePath", "File", attrs=attrs) or ""
    if not path:
        return None
    if rank_folder:
        path = _join_rel_path(rank_folder, path)
    sample_id = _get_int(cmap, "SampleID", "ID", default=0, attrs=attrs) or 0
    pipe_id = _get_int(cmap, "PipeID", default=default_pipe_id, attrs=attrs)
    rank_id = _get_int(cmap, "RankID", default=default_rank_id, attrs=attrs)
    midi = _get_int(cmap, "NormalMIDINoteNumber", "MIDINoteNumber", "MidiNote", "Key",
                    default=default_midi, attrs=attrs)

    tag_low = _strip_ns(elem.tag).lower()
    stype = (_get_text(cmap, "SampleType", "LayerType", "Type", attrs=attrs) or "").lower()
    is_release = (
        tag_low in ("release", "releasetail", "releasesample")
        or "release" in stype
        or _get_bool(cmap, "IsRelease", "IsReleaseTail", default=False, attrs=attrs)
    )
    max_silence = _get_float(cmap, "MaxTimeSinceLastReleaseMS", "MaxSilenceMS", "MaxTimeSinceLastRelease", attrs=attrs)
    max_hold = _get_float(cmap, "MaxKeyPressTimeMS", "MaxHoldMS", "ReleaseMaxKeyHoldMS", "MaxKeyPressTime", attrs=attrs)
    load_release = _get_bool(cmap, "LoadRelease", "HasEmbeddedRelease", default=True, attrs=attrs)
    cue_point = _get_int(cmap, "CuePoint", "ReleaseStartSample", "ReleaseMarker", attrs=attrs)

    loops: list[tuple[int, int]] = []
    ls = _get_int(cmap, "LoopStart", "Loop1Start", attrs=attrs)
    le = _get_int(cmap, "LoopEnd", "Loop1End", attrs=attrs)
    if ls is not None and le is not None and 0 <= ls < le:
        loops.append((ls, le))
    for loop_el in cmap.get("loop", []):
        lc = _child_map(loop_el)
        s = _get_int(lc, "Start", "LoopStart", attrs=loop_el.attrib)
        e = _get_int(lc, "End", "LoopEnd", attrs=loop_el.attrib)
        if s is not None and e is not None and 0 <= s < e:
            loops.append((s, e))

    return _RawSample(
        sample_id=sample_id,
        pipe_id=pipe_id,
        rank_id=rank_id,
        midi_note=midi,
        path=path,
        is_release=is_release,
        max_silence_ms=max_silence,
        max_hold_ms=max_hold,
        loops=loops,
        load_release=load_release,
        cue_point=cue_point,
    )


def parse_hauptwerk_xml(data: bytes, source_name: str = "") -> odf.OrganOdf:
    """Parse a Hauptwerk ``.Organ_Hauptwerk_xml`` buffer into :class:`odf.OrganOdf`."""
    if len(data) > MAX_XML_BYTES:
        raise HauptwerkFormatError(f"Hauptwerk XML exceeds {MAX_XML_BYTES >> 20} MiB limit")
    if _DOCTYPE_RE.search(data[:65536]):
        raise HauptwerkFormatError("XML DOCTYPE/ENTITY declarations are refused for security")

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")

    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise HauptwerkFormatError(f"malformed Hauptwerk XML: {exc}") from exc

    root_tag = _strip_ns(root.tag).lower()
    if root_tag not in ("hauptwerk", "organ", "organdefinition"):
        raise HauptwerkFormatError(f"unexpected root element <{_strip_ns(root.tag)}> (expected <Hauptwerk>)")

    buckets = _collect_objects(root)
    warnings: list[str] = []

    # 1. Organ metadata
    fallback_name = os.path.splitext(os.path.basename(source_name))[0] if source_name else "Converted Organ"
    if fallback_name.lower().endswith(".organ_hauptwerk_xml"):
        fallback_name = fallback_name[: -len(".organ_hauptwerk_xml")]

    organ_elems = buckets.get("organ") or buckets.get("_general") or buckets.get("general") or []
    organ_name = fallback_name
    church_name = ""
    organ_builder = ""
    recording_details = ""
    pitch_tuning = 0.0
    gain_db = 0.0

    if organ_elems:
        oc = _child_map(organ_elems[0])
        oa = organ_elems[0].attrib
        organ_name = _get_text(oc, "Name", "OrganName", "Identification_Name", "ChurchName", attrs=oa) or fallback_name
        church_name = _get_text(oc, "ChurchName", "Location", attrs=oa) or ""
        organ_builder = _get_text(oc, "OrganBuilder", "Builder", "Identification_Builder", attrs=oa) or ""
        recording_details = _get_text(oc, "RecordingDetails", "Comments", "Identification_Comments", attrs=oa) or ""
        pitch_tuning = max(-2400.0, min(2400.0, _get_float(
            oc, "PitchTuning", "DefaultPitchAdjustmentCents", "GlobalPitchTuningCents", default=0.0, attrs=oa
        ) or 0.0))
        gain_db = _amp_to_db(
            _get_float(oc, "AmplitudeLevel", attrs=oa),
            _get_float(oc, "Gain", "MasterGainDB", "VolumeDB", attrs=oa),
        )

    # 2. Enclosures
    enclosures: list[odf.EnclosureOdf] = []
    enc_div_map: dict[int, int] = {}  # division_id -> enclosure_id
    for idx, el in enumerate(buckets.get("enclosure", []), 1):
        cm = _child_map(el)
        at = el.attrib
        eid = _get_int(cm, "EnclosureID", "ID", default=idx, attrs=at) or idx
        ename = _get_text(cm, "Name", attrs=at) or f"Enclosure {eid}"
        min_pct = _get_float(cm, "MinimumAmplitudeLevel", "AmpMinimumLevel", "MinimumVolumePercent", attrs=at)
        if min_pct is None:
            min_db = _get_float(cm, "MinimumVolumeDB", "ClosedLevelDB", attrs=at)
            if min_db is not None:
                min_pct = 100.0 * (10.0 ** (max(-80.0, min(0.0, min_db)) / 20.0))
            else:
                min_pct = 15.0
        min_pct = max(0.0, min(100.0, float(min_pct)))
        div_id = _get_int(cm, "DivisionID", attrs=at)
        if div_id is not None:
            enc_div_map[div_id] = eid
        enclosures.append(odf.EnclosureOdf(index=eid, name=ename, amp_min_level=min_pct))

    # 3. Tremulants
    tremulants: list[odf.TremulantOdf] = []
    trem_wc_links: dict[int, list[int]] = {}  # windchest_id -> [trem_id]
    trem_div_links: dict[int, list[int]] = {}  # division_id -> [trem_id]
    for idx, el in enumerate(buckets.get("tremulant", []), 1):
        cm = _child_map(el)
        at = el.attrib
        tid = _get_int(cm, "TremulantID", "ID", default=idx, attrs=at) or idx
        tname = _get_text(cm, "Name", attrs=at) or f"Tremulant {tid}"
        period_ms = _get_float(cm, "PeriodMS", "Period", attrs=at)
        if period_ms is None:
            rate_hz = _get_float(cm, "RateHz", "FrequencyHz", "Rate", attrs=at)
            period_ms = (1000.0 / rate_hz) if (rate_hz and rate_hz > 0.0) else 180.0
        period_ms = max(20.0, min(10000.0, float(period_ms)))
        depth_pct = max(0.0, min(100.0, _get_float(
            cm, "AmpModDepth", "AmplitudeModulationDepth", "DepthPercent", default=10.0, attrs=at
        ) or 10.0))
        ttype = _get_text(cm, "TremulantType", "Type", attrs=at) or "Synth"
        engaged = _get_bool(cm, "DefaultEngaged", "InitialState", "Engaged", default=False, attrs=at)
        wc_id = _get_int(cm, "WindchestGroupID", "WindchestID", attrs=at)
        if wc_id is not None:
            trem_wc_links.setdefault(wc_id, []).append(tid)
        div_id = _get_int(cm, "DivisionID", attrs=at)
        if div_id is not None:
            trem_div_links.setdefault(div_id, []).append(tid)
        tremulants.append(odf.TremulantOdf(
            index=tid,
            name=tname,
            trem_type=ttype,
            period_ms=period_ms,
            amp_mod_depth_pct=depth_pct,
            default_engaged=engaged,
        ))

    # 4. WindchestGroups
    windchests: list[odf.WindchestOdf] = []
    wc_by_id: dict[int, odf.WindchestOdf] = {}
    wc_elems = buckets.get("windchestgroup", []) + buckets.get("windchest", []) + buckets.get("windsupplymodel", [])
    for idx, el in enumerate(wc_elems, 1):
        cm = _child_map(el)
        at = el.attrib
        wid = _get_int(cm, "WindchestGroupID", "WindchestID", "ID", default=idx, attrs=at) or idx
        wname = _get_text(cm, "Name", attrs=at) or f"Windchest {wid}"
        enc_ids: list[int] = []
        for k in ("EnclosureID", "EnclosureID1", "Enclosure"):
            v = _get_int(cm, k, attrs=at)
            if v is not None and v not in enc_ids:
                enc_ids.append(v)
        trem_ids: list[int] = []
        for k in ("TremulantID", "TremulantID1", "Tremulant"):
            v = _get_int(cm, k, attrs=at)
            if v is not None and v not in trem_ids:
                trem_ids.append(v)
        for tid in trem_wc_links.get(wid, ()):
            if tid not in trem_ids:
                trem_ids.append(tid)
        wc = odf.WindchestOdf(index=wid, name=wname, enclosure_indices=enc_ids, tremulant_indices=trem_ids)
        windchests.append(wc)
        wc_by_id[wid] = wc

    # 5. Divisions -> Manuals (map Pedal division to manual_index=0 so canonical ID is "pedal")
    manuals: list[odf.ManualOdf] = []
    div_id_to_manual_idx: dict[int, int] = {}
    div_id_to_wc_id: dict[int, int] = {}
    has_pedals = False
    next_manual_idx = 1

    for idx, el in enumerate(buckets.get("division", []), 1):
        cm = _child_map(el)
        at = el.attrib
        did = _get_int(cm, "DivisionID", "ID", default=idx, attrs=at) or idx
        dname = _get_text(cm, "Name", attrs=at) or f"Division {did}"
        is_pedal = _get_bool(cm, "IsPedal", "Pedal", default=False, attrs=at) or (
            "pedal" in dname.lower() or "pédale" in dname.lower()
        )
        if is_pedal and not has_pedals:
            m_idx = 0
            has_pedals = True
        else:
            m_idx = next_manual_idx
            next_manual_idx += 1
        div_id_to_manual_idx[did] = m_idx
        first_midi = max(0, min(127, _get_int(cm, "FirstMidiNoteNumber", "LowestMidiNoteNumber", default=36, attrs=at) or 36))
        n_keys = max(1, min(128, _get_int(cm, "NumberOfKeys", "KeyCount", default=(32 if is_pedal else 61), attrs=at) or 61))
        manuals.append(odf.ManualOdf(index=m_idx, name=dname, first_midi=first_midi, logical_keys=n_keys))

        # If enclosure or tremulant linked to division without a windchest, create a synthetic windchest
        div_wc = _get_int(cm, "WindchestGroupID", "WindchestID", attrs=at)
        if div_wc is not None and div_wc in wc_by_id:
            div_id_to_wc_id[did] = div_wc
            if did in enc_div_map and enc_div_map[did] not in wc_by_id[div_wc].enclosure_indices:
                wc_by_id[div_wc].enclosure_indices.append(enc_div_map[did])
            for tid in trem_div_links.get(did, ()):
                if tid not in wc_by_id[div_wc].tremulant_indices:
                    wc_by_id[div_wc].tremulant_indices.append(tid)
        elif did in enc_div_map or did in trem_div_links:
            syn_wid = max(wc_by_id.keys(), default=0) + 1
            wc = odf.WindchestOdf(
                index=syn_wid,
                name=f"{dname} Chest",
                enclosure_indices=[enc_div_map[did]] if did in enc_div_map else [],
                tremulant_indices=list(trem_div_links.get(did, ())),
            )
            windchests.append(wc)
            wc_by_id[syn_wid] = wc
            div_id_to_wc_id[did] = syn_wid

    # 6. Flat <Sample> objects indexed by SampleID, PipeID, and (RankID, MidiNote)
    samples_by_id: dict[int, _RawSample] = {}
    samples_by_pipe: dict[int, list[_RawSample]] = {}
    samples_by_rank_midi: dict[tuple[int, int], list[_RawSample]] = {}
    for el in buckets.get("sample", []):
        s = _parse_sample_elem(el)
        if s is None:
            continue
        if s.sample_id:
            samples_by_id[s.sample_id] = s
        if s.pipe_id is not None:
            samples_by_pipe.setdefault(s.pipe_id, []).append(s)
        elif s.rank_id is not None and s.midi_note is not None:
            samples_by_rank_midi.setdefault((s.rank_id, s.midi_note), []).append(s)

    # 7. Flat <Pipe> objects indexed by RankID
    flat_pipes_by_rank: dict[int, list[_RawPipe]] = {}
    for idx, el in enumerate(buckets.get("pipe", []), 1):
        cm = _child_map(el)
        at = el.attrib
        rank_id = _get_int(cm, "RankID", attrs=at)
        if rank_id is None:
            continue
        pipe_id = _get_int(cm, "PipeID", "PipeNumber", "ID", default=idx, attrs=at) or idx
        midi = _get_int(cm, "NormalMIDINoteNumber", "MIDINoteNumber", "MidiNote", "Key", attrs=at)
        if midi is None:
            continue
        midi = max(0, min(127, midi))
        tune = max(-2400.0, min(2400.0, _get_float(cm, "PitchTuning", "PitchAdjustmentCents", default=0.0, attrs=at) or 0.0))
        gain = _amp_to_db(_get_float(cm, "AmplitudeLevel", attrs=at), _get_float(cm, "Gain", "VolumeDB", attrs=at))
        path = _get_text(cm, "Path", "SamplePath", "FileName", attrs=at) or ""
        sid = _get_int(cm, "SampleID", attrs=at)
        nested_samples: list[_RawSample] = []
        for s_tag in ("sample", "attack", "release", "releasetail"):
            for sel in cm.get(s_tag, []):
                parsed_s = _parse_sample_elem(sel, default_pipe_id=pipe_id, default_rank_id=rank_id, default_midi=midi)
                if parsed_s is not None:
                    nested_samples.append(parsed_s)
        flat_pipes_by_rank.setdefault(rank_id, []).append(_RawPipe(
            pipe_id=pipe_id, rank_id=rank_id, midi_note=midi,
            tune_cents=tune, gain_db=gain, path=path, sample_id=sid, samples=nested_samples,
        ))

    # 8. Ranks
    ranks: dict[int, odf.RankOdf] = {}
    for idx, el in enumerate(buckets.get("rank", []), 1):
        cm = _child_map(el)
        at = el.attrib
        rid = _get_int(cm, "RankID", "ID", default=idx, attrs=at) or idx
        rname = _get_text(cm, "Name", attrs=at) or f"Rank {rid}"
        div_id = _get_int(cm, "DivisionID", attrs=at)
        wc_id = _get_int(cm, "WindchestGroupID", "WindchestID", attrs=at)
        if wc_id is None and div_id is not None:
            wc_id = div_id_to_wc_id.get(div_id)
        harmonic = _get_float(cm, "HarmonicNumber", attrs=at)
        if harmonic is None or harmonic <= 0.0:
            harmonic = _parse_footage_to_harmonic(_get_text(cm, "Footage", "PitchFootage", attrs=at)) or 8.0
        first_midi = max(0, min(127, _get_int(cm, "FirstMidiNoteNumber", "LowestMidiNoteNumber", default=36, attrs=at) or 36))
        gain = _amp_to_db(_get_float(cm, "AmplitudeLevel", attrs=at), _get_float(cm, "Gain", "VolumeDB", attrs=at))
        pitch_t = max(-2400.0, min(2400.0, _get_float(cm, "PitchTuning", "PitchAdjustmentCents", default=0.0, attrs=at) or 0.0))
        perc = _get_bool(cm, "Percussive", "IsPercussive", default=False, attrs=at)
        rank_folder = _get_text(cm, "SamplePath", "InstallationPackagePath", "Folder", attrs=at) or ""

        raw_pipes: list[_RawPipe] = list(flat_pipes_by_rank.get(rid, ()))
        for p_idx, pel in enumerate(cm.get("pipe", []), 1):
            pcm_map = _child_map(pel)
            pat = pel.attrib
            pid = _get_int(pcm_map, "PipeID", "PipeNumber", "ID", default=p_idx, attrs=pat) or p_idx
            midi = _get_int(pcm_map, "NormalMIDINoteNumber", "MIDINoteNumber", "MidiNote", "Key", attrs=pat)
            if midi is None:
                midi = first_midi + (p_idx - 1)
            if not (0 <= midi <= 127):
                continue
            ptune = max(-2400.0, min(2400.0, _get_float(pcm_map, "PitchTuning", "PitchAdjustmentCents", default=0.0, attrs=pat) or 0.0))
            pgain = _amp_to_db(_get_float(pcm_map, "AmplitudeLevel", attrs=pat), _get_float(pcm_map, "Gain", "VolumeDB", attrs=pat))
            ppath = _get_text(pcm_map, "Path", "SamplePath", "FileName", attrs=pat) or ""
            psid = _get_int(pcm_map, "SampleID", attrs=pat)
            nsamp: list[_RawSample] = []
            for s_tag in ("sample", "attack", "release", "releasetail"):
                for sel in pcm_map.get(s_tag, []):
                    parsed_s = _parse_sample_elem(sel, default_pipe_id=pid, default_rank_id=rid, default_midi=midi,
                                                  rank_folder=rank_folder)
                    if parsed_s is not None:
                        nsamp.append(parsed_s)
            raw_pipes.append(_RawPipe(
                pipe_id=pid, rank_id=rid, midi_note=midi,
                tune_cents=ptune, gain_db=pgain, path=ppath, sample_id=psid, samples=nsamp,
            ))

        pipes_out: list[odf.PipeOdf] = []
        for p_num, rp in enumerate(raw_pipes, 1):
            pipe_samples: list[_RawSample] = list(rp.samples)
            if rp.sample_id and rp.sample_id in samples_by_id:
                pipe_samples.append(samples_by_id[rp.sample_id])
            for s in samples_by_pipe.get(rp.pipe_id, ()):
                if s not in pipe_samples:
                    pipe_samples.append(s)
            for s in samples_by_rank_midi.get((rid, rp.midi_note), ()):
                if s not in pipe_samples:
                    pipe_samples.append(s)

            attacks = [s for s in pipe_samples if not s.is_release]
            releases = [s for s in pipe_samples if s.is_release]

            primary_path = _join_rel_path(rank_folder, rp.path) if rp.path else ""
            primary_loops: list[tuple[int, int]] = []
            load_release = True
            cue_point: int | None = None
            extra_attacks: list[odf.AttackOdf] = []

            if attacks:
                # Primary attack: prefer one without max_silence_ms, else first
                attacks_sorted = sorted(attacks, key=lambda a: (a.max_silence_ms is not None, a.max_silence_ms or 0.0))
                first_atk = attacks_sorted[0]
                primary_path = _join_rel_path(rank_folder, first_atk.path) if not primary_path else primary_path
                primary_loops = list(first_atk.loops)
                load_release = first_atk.load_release
                cue_point = first_atk.cue_point
                for ea in attacks_sorted[1:]:
                    extra_attacks.append(odf.AttackOdf(
                        path=_join_rel_path(rank_folder, ea.path),
                        loops=list(ea.loops),
                        max_silence_ms=ea.max_silence_ms,
                        load_release=ea.load_release,
                        cue_point=ea.cue_point,
                    ))

            rel_odfs = [
                odf.ReleaseOdf(path=_join_rel_path(rank_folder, r.path), max_hold_ms=r.max_hold_ms)
                for r in releases
            ]
            if not primary_path:
                # Keep key metadata for modeled fallback
                primary_path = ""
            pipes_out.append(odf.PipeOdf(
                pipe_num=p_num,
                key=rp.midi_note,
                path=primary_path,
                tune_cents=rp.tune_cents,
                gain_db=rp.gain_db,
                loops=primary_loops,
                extra_attacks=extra_attacks,
                releases=rel_odfs,
                load_release=load_release,
                cue_point=cue_point,
            ))

        if pipes_out:
            first_midi = min(p.key for p in pipes_out)
        ranks[rid] = odf.RankOdf(
            index=rid,
            section=f"Rank{rid:03d}",
            name=rname,
            first_midi=first_midi,
            harmonic_number=harmonic,
            windchest_index=wc_id,
            gain_db=gain,
            pitch_tuning_cents=pitch_t,
            percussive=perc,
            pipes=pipes_out,
        )

    # 9. StopRank links (flat <ObjectList ObjectType="StopRank">)
    stop_ranks_by_stop: dict[int, list[odf.StopRankRefOdf]] = {}
    for el in buckets.get("stoprank", []):
        cm = _child_map(el)
        at = el.attrib
        sid = _get_int(cm, "StopID", attrs=at)
        rid = _get_int(cm, "RankID", attrs=at)
        if sid is None or rid is None:
            continue
        shift = max(-24, min(24, _get_int(cm, "PitchShiftSemitones", "TransposeSemitones", "Shift", default=0, attrs=at) or 0))
        stop_ranks_by_stop.setdefault(sid, []).append(odf.StopRankRefOdf(rank_index=rid, shift=shift))

    # 10. Stops
    stops: list[odf.StopOdf] = []
    stop_manual_pos_by_id: dict[int, tuple[int, int]] = {}
    manual_stop_counts: dict[int, int] = {}
    default_manual = manuals[0].index if manuals else 1
    for idx, el in enumerate(buckets.get("stop", []), 1):
        cm = _child_map(el)
        at = el.attrib
        sid = _get_int(cm, "StopID", "ID", default=idx, attrs=at) or idx
        sname = _get_text(cm, "Name", attrs=at) or f"Stop {sid}"
        div_id = _get_int(cm, "DivisionID", attrs=at)
        m_idx = div_id_to_manual_idx.get(div_id, default_manual) if div_id is not None else default_manual
        engaged = _get_bool(cm, "DefaultEngaged", "InitialState", "Engaged", default=False, attrs=at)

        refs = list(stop_ranks_by_stop.get(sid, ()))
        for srel in cm.get("stoprank", []):
            scm = _child_map(srel)
            rid = _get_int(scm, "RankID", attrs=srel.attrib)
            if rid is not None:
                shift = max(-24, min(24, _get_int(scm, "PitchShiftSemitones", "TransposeSemitones", "Shift",
                                                  default=0, attrs=srel.attrib) or 0))
                refs.append(odf.StopRankRefOdf(rank_index=rid, shift=shift))
        direct_rid = _get_int(cm, "RankID", attrs=at)
        if direct_rid is not None and not refs:
            refs.append(odf.StopRankRefOdf(rank_index=direct_rid, shift=0))

        stops.append(odf.StopOdf(
            index=sid,
            manual_index=m_idx,
            name=sname,
            default_engaged=engaged,
            rank_refs=refs,
        ))
        if refs:
            pos = manual_stop_counts.get(m_idx, 0) + 1
            manual_stop_counts[m_idx] = pos
            stop_manual_pos_by_id[sid] = (m_idx, pos)

    # 11. Couplers
    couplers: list[odf.CouplerOdf] = []
    coupler_manual_pos_by_id: dict[int, tuple[int, int]] = {}
    manual_coupler_counts: dict[int, int] = {}
    for idx, el in enumerate(buckets.get("coupler", []), 1):
        cm = _child_map(el)
        at = el.attrib
        cid = _get_int(cm, "CouplerID", "ID", default=idx, attrs=at) or idx
        cname = _get_text(cm, "Name", attrs=at) or f"Coupler {cid}"
        src_div = _get_int(cm, "SourceDivisionID", "FromDivisionID", "DivisionID", attrs=at)
        dst_div = _get_int(cm, "DestinationDivisionID", "DestDivisionID", "ToDivisionID", attrs=at)
        src_m = div_id_to_manual_idx.get(src_div) if src_div is not None else None
        dst_m = div_id_to_manual_idx.get(dst_div) if dst_div is not None else None
        if src_m is None:
            continue
        shift = max(-24, min(24, _get_int(cm, "KeyShiftSemitones", "PitchShiftSemitones", "Shift", "KeyShift",
                                          default=0, attrs=at) or 0))
        unison_off = _get_bool(cm, "UnisonOff", "IsUnisonOff", default=False, attrs=at)
        engaged = _get_bool(cm, "DefaultEngaged", "InitialState", "Engaged", default=False, attrs=at)
        ctype = _get_text(cm, "CouplerType", "Type", attrs=at) or "Normal"
        recursive = _get_bool(cm, "Recursive", default=False, attrs=at)
        couplers.append(odf.CouplerOdf(
            index=cid,
            manual_index=src_m,
            name=cname,
            dest_manual=dst_m,
            shift=shift,
            unison_off=unison_off,
            default_engaged=engaged,
            coupler_type=ctype,
            recursive=recursive,
        ))
        if unison_off or dst_m is not None:
            pos = manual_coupler_counts.get(src_m, 0) + 1
            manual_coupler_counts[src_m] = pos
            coupler_manual_pos_by_id[cid] = (src_m, pos)

    # 12. Combinations / Generals
    comb_stops_flat: dict[int, list[int]] = {}
    comb_couplers_flat: dict[int, list[int]] = {}
    comb_trems_flat: dict[int, list[int]] = {}
    for el in buckets.get("combinationelement", []) + buckets.get("combinationstop", []):
        cm = _child_map(el)
        at = el.attrib
        comb_id = _get_int(cm, "CombinationID", "GeneralID", attrs=at)
        if comb_id is None:
            continue
        s_id = _get_int(cm, "StopID", attrs=at)
        if s_id is not None:
            comb_stops_flat.setdefault(comb_id, []).append(s_id)
        c_id = _get_int(cm, "CouplerID", attrs=at)
        if c_id is not None:
            comb_couplers_flat.setdefault(comb_id, []).append(c_id)
        t_id = _get_int(cm, "TremulantID", attrs=at)
        if t_id is not None:
            comb_trems_flat.setdefault(comb_id, []).append(t_id)

    generals: list[odf.GeneralOdf] = []
    divisionals_count = 0
    for idx, el in enumerate(buckets.get("combination", []) + buckets.get("general", []), 1):
        cm = _child_map(el)
        at = el.attrib
        comb_id = _get_int(cm, "CombinationID", "GeneralID", "ID", default=idx, attrs=at) or idx
        scope = (_get_text(cm, "Scope", "CombinationType", "Type", attrs=at) or "").lower()
        div_id = _get_int(cm, "DivisionID", attrs=at)
        if scope == "divisional" or (div_id is not None and div_id > 0 and scope != "general"):
            divisionals_count += 1
            continue
        gname = _get_text(cm, "Name", attrs=at) or f"General {comb_id}"
        s_ids = _parse_id_list(_get_text(cm, "StopIDs", "Stops", attrs=at)) + list(comb_stops_flat.get(comb_id, ()))
        c_ids = _parse_id_list(_get_text(cm, "CouplerIDs", "Couplers", attrs=at)) + list(comb_couplers_flat.get(comb_id, ()))
        t_ids = _parse_id_list(_get_text(cm, "TremulantIDs", "Tremulants", attrs=at)) + list(comb_trems_flat.get(comb_id, ()))
        for se in cm.get("stopid", []):
            if se.text and se.text.strip().isdigit():
                s_ids.append(int(se.text.strip()))
        for ce in cm.get("couplerid", []):
            if ce.text and ce.text.strip().isdigit():
                c_ids.append(int(ce.text.strip()))
        for te in cm.get("tremulantid", []):
            if te.text and te.text.strip().isdigit():
                t_ids.append(int(te.text.strip()))

        gen_stops: list[tuple[int, int]] = []
        for s_id in s_ids:
            mp = stop_manual_pos_by_id.get(s_id)
            if mp is not None:
                gen_stops.append(mp)
        gen_couplers: list[tuple[int, int]] = []
        for c_id in c_ids:
            mp = coupler_manual_pos_by_id.get(c_id)
            if mp is not None:
                gen_couplers.append(mp)
        generals.append(odf.GeneralOdf(
            index=comb_id,
            name=gname,
            stops=gen_stops,
            couplers=gen_couplers,
            tremulants=t_ids,
        ))

    panels_count = len(buckets.get("displaypage", [])) + len(buckets.get("panel", []))
    switches_count = len(buckets.get("switch", []))

    if not manuals and not stops and not ranks:
        raise HauptwerkFormatError("Hauptwerk XML contains no divisions, ranks, or stops")

    return odf.OrganOdf(
        name=organ_name,
        church_name=church_name,
        organ_builder=organ_builder,
        recording_details=recording_details,
        pitch_tuning_cents=pitch_tuning,
        gain_db=gain_db,
        has_pedals=has_pedals,
        enclosures=enclosures,
        windchests=windchests,
        manuals=manuals,
        ranks=ranks,
        stops=stops,
        couplers=couplers,
        tremulants=tremulants,
        generals=generals,
        divisionals_count=divisionals_count,
        panels_count=panels_count,
        switches_count=switches_count,
        warnings=warnings,
    )
