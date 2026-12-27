"""DecentSampler (`.dspreset`) acoustic piano -> an Oscairn Piano model (`org.oscairn.piano.model`, `.opiano-model`)
with its samples (`.osp`) and key map (`.owf`), as a Format 4 `.olib` archive.

Reuses the same `.opiano-model` emission, sample packing and validation pipeline as `piano_sfz.py`.
UI, MIDI, modulator and `<effects>` elements are ignored gracefully; release triggers, round robins,
disabled groups, the other pedal layer and duplicate key/velocity zones are left out and counted.
"""
from collections import Counter
import math
import os
import re
import tempfile
import xml.etree.ElementTree as ET

from ... import pcm
from . import sfz as piano_sfz

_CC_ATTR = re.compile(r"(lo|hi)cc(\d+)", re.IGNORECASE)
_READ_ATTRS = frozenset({
    "path", "loNote", "hiNote", "rootNote", "loVel", "hiVel", "volume", "pan", "tuning",
    "ampVelTrack", "release", "trigger", "start", "end", "loopEnabled", "loopStart", "loopEnd",
    "seqPosition", "seqLength", "seqMode", "enabled", "name",
})
_IGNORED_TAGS = frozenset({"ui", "midi", "modulators", "noteSequences", "tags", "buses", "effects", "effect"})


def parse_volume(text):
    """DecentSampler volume attribute -> dB. Accepts dB ('-6dB', '+3 dB') or linear amplitude ('0.5', '1.0')."""
    s = str(text).strip()
    if s.lower().endswith("db"):
        return float(s[:-2].strip())
    v = float(s)
    if v < 0:
        return v
    return -100.0 if v == 0 else 20.0 * math.log10(v)


def _parse_bool(text):
    return str(text).strip().lower() in ("true", "1", "yes")


def _merge_attrs(parent, child):
    """Merges `<groups>` -> `<group>` -> `<sample>` attributes: `volume` (dB) and `tuning` (semitones) add; others override."""
    out = dict(parent)
    for k, v in child.items():
        if k == "volume":
            out["_volume_db"] = out.get("_volume_db", 0.0) + parse_volume(v)
        elif k == "tuning":
            out["_tuning_st"] = out.get("_tuning_st", 0.0) + float(v)
        else:
            out[k] = v
    return out


def parse_dspreset(text):
    """DecentSampler XML text -> list of merged region dicts (inheriting `<groups>` and `<group>` attributes)."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ValueError(f"invalid DecentSampler XML: {e}") from None
    if root.tag != "DecentSampler":
        raise ValueError(f"expected <DecentSampler> root element, got <{root.tag}>")

    regions = []
    for child in root:
        if child.tag in _IGNORED_TAGS:
            continue
        if child.tag == "groups":
            groups_attrs = _merge_attrs({}, child.attrib)
            for grp in child:
                if grp.tag == "group":
                    grp_attrs = _merge_attrs(groups_attrs, grp.attrib)
                    for elem in grp:
                        if elem.tag == "sample":
                            regions.append(_merge_attrs(grp_attrs, elem.attrib))
                elif grp.tag == "sample":
                    regions.append(_merge_attrs(groups_attrs, grp.attrib))
        elif child.tag == "group":
            grp_attrs = _merge_attrs({}, child.attrib)
            for elem in child:
                if elem.tag == "sample":
                    regions.append(_merge_attrs(grp_attrs, elem.attrib))
    return regions


def _accepts_cc(r, pedal):
    """Whether any loCC<N>/hiCC<N> attributes on the region allow it with sustain pedal at `pedal` and other CCs at rest."""
    for k, v in r.items():
        m = _CC_ATTR.fullmatch(k)
        if m:
            cc_num = int(m[2])
            at = pedal if cc_num == 64 else piano_sfz.CC_DEFAULTS.get(cc_num, 0)
            if at < float(v) if m[1].lower() == "lo" else at > float(v):
                return False
    return True


def select(regions, pedal="up"):
    """(kept regions with `keys`, `vels`, `volume_db`, `tuning_st`, `pedal_only`; Counter of left-out reasons)."""
    here, other = (127, 0) if pedal == "down" else (0, 127)
    kept, seen, left = [], set(), Counter()
    for r in regions:
        lo_key = piano_sfz.key_number(r.get("loNote", "0"))
        hi_key = piano_sfz.key_number(r.get("hiNote", "127"))
        keys = (max(lo_key, 0), min(hi_key, 127))
        vels = (max(int(r.get("loVel", 1)), 1), min(int(r.get("hiVel", 127)), 127))
        trigger = r.get("trigger", "attack").strip().lower()
        why = None
        if "enabled" in r and not _parse_bool(r["enabled"]):
            why = "disabled group"
        elif not r.get("path", "").strip():
            why = "no recording"
        elif trigger.startswith("release"):
            why = "release sample"
        elif trigger != "attack":
            why = f"trigger={trigger}"
        elif keys[0] > keys[1] or vels[0] > vels[1]:
            why = "not played by a key"
        elif not _accepts_cc(r, here):
            why = f"pedal-{'up' if pedal == 'down' else 'down'} layer" if _accepts_cc(r, other) else "needs another controller"
        elif int(r.get("seqPosition", 1)) != 1:
            why = "round robin"
        elif (keys, vels) in seen:
            why = "same keys and velocities as an earlier region"
        if why:
            left[why] += 1
            continue
        seen.add((keys, vels))
        entry = {**r, "keys": keys, "vels": vels, "volume_db": r.get("_volume_db", 0.0),
                 "tuning_st": r.get("_tuning_st", 0.0), "pedal_only": not _accepts_cc(r, other)}
        if "release" in r:
            entry["release_60db"] = float(r["release"])
        kept.append(entry)
    if not kept:
        raise ValueError(f"no region is played by a key with the sustain pedal {pedal}")
    if pedal == "down" and not any(r["pedal_only"] for r in kept):
        raise ValueError("the file has no pedal-down layer (no region needs CC 64)")
    return kept, left


def _level(r):
    """The region's level at the top of its velocity range, dB."""
    track = float(r.get("ampVelTrack", 1.0))
    if track > 1.0:  # tolerate 0..100 percentage form
        track /= 100.0
    curve = abs(track) * (1 - (r["vels"][1] / 127) ** 2)
    db = r["volume_db"] + 20 * math.log10(max(curve if track < 0 else 1 - curve, 1e-5))
    return max(-144.0, min(48.0, db))


def bank(r, sid, info):
    """A DecentSampler region as a key bank of `pcm.waveform_file`."""
    frames = info["frames"]
    start = int(r.get("start", 0))
    end = int(r["end"]) if "end" in r else 0
    end = 0 if end >= frames else end
    if start >= (end or frames):
        raise ValueError(f"{r['path']}: the region starts after its end")
    loop_attr = r.get("loopEnabled")
    wav_loop = info["loop"]
    loops = _parse_bool(loop_attr) if loop_attr is not None else (wav_loop is not None)
    if loops:
        default_ls = wav_loop[0] if wav_loop else start
        default_le = (wav_loop[1] + 1) if wav_loop else (end or frames)
        ls = int(r["loopStart"]) if "loopStart" in r else default_ls
        le = min(int(r["loopEnd"]) if "loopEnd" in r else default_le, end or frames)
        if not (start <= ls < le):
            loops, ls, le = False, 0, 0
    else:
        ls, le = 0, 0
    if "rootNote" in r:
        root = piano_sfz.key_number(r["rootNote"])
    elif r["keys"][0] == r["keys"][1]:
        root = r["keys"][0]
    else:
        root = info["root"]
    root = max(0, min(127, root))
    st = r["tuning_st"]
    transpose = max(-127, min(127, round(st)))
    tune = max(-1200000, min(1200000, round((st - transpose) * 10000)))
    pan = max(-100.0, min(100.0, float(r.get("pan", 0))))
    return (*r["keys"], *r["vels"], root, transpose, int(loops), bytes.fromhex(sid), tune,
            round(_level(r) * 100), round(pan * 100), start, end, ls, le)


def collect_dspreset(path, packs, *, pedal="up", max_bytes=None):
    """Parses one DecentSampler `.dspreset` file and packs its samples; returns `(banks, samples, sizes, kept, left, ignored)`."""
    limit = piano_sfz.MAX_SAMPLE_BYTES if max_bytes is None else max_bytes
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        text = f.read()
    regions = parse_dspreset(text)
    kept, left = select(regions, pedal)
    folder = os.path.dirname(os.path.abspath(path))
    internal = {"keys", "vels", "volume_db", "tuning_st", "pedal_only", "release_60db", "_volume_db", "_tuning_st"}
    ignored = Counter(k for r in kept for k in r if k not in _READ_ATTRS | internal and not _CC_ATTR.fullmatch(k))
    banks, samples, sizes, files = [], {}, {}, {}
    with tempfile.TemporaryDirectory() as staging:
        for r in kept:
            src = os.path.normpath(os.path.join(folder, r["path"].replace("\\", "/")))
            if src not in files:
                info = piano_sfz._header(src)
                try:
                    files[src] = (*packs.record(piano_sfz.to_16_bit(src, info, staging)), info)
                except pcm.Refused as e:
                    raise ValueError(f"{r['path']}: samplepack refuses it: {e}") from None
            sid, osp, info = files[src]
            samples[sid], sizes[sid] = osp, info["frames"] * info["channels"] * 2
            if sum(sizes.values()) > limit:
                raise ValueError(f"the samples need more than {limit >> 20} MiB decoded, which the model refuses; "
                                 "use a preset with fewer velocity layers or keys, or shorter samples")
            banks.append(bank(r, sid, info))
    return banks, samples, sizes, kept, left, ignored


def convert_dspreset(path, out_path, packs, *, name=None, pedal="up"):
    """Converts one DecentSampler `.dspreset` piano into an `.olib` archive of one model with its samples."""
    name = piano_sfz.check_name(name or os.path.splitext(os.path.basename(path))[0])
    banks, samples, sizes, kept, left, ignored = collect_dspreset(path, packs, pedal=pedal)
    return piano_sfz.emit_model(name, out_path, packs, banks, samples, sizes, kept, pedal=pedal,
                                id_prefix="piano-dspreset", tag="DecentSampler", left_out=left, ignored=ignored)
