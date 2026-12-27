"""SoundFont 2 (`.sf2`) acoustic piano -> an Oscairn Piano model (`org.oscairn.piano.model`, `.opiano-model`)
with its samples (`.osp`) and key map (`.owf`), as a Format 4 `.olib` archive.

Pure-Python RIFF `sfbk` reader (`sdta`/`smpl` 16-bit PCM + `pdta` hydra chunks) with zero external
binary dependencies. Supports preset/instrument global & local zones, key/velocity range intersection,
root keys, coarse/fine/sample pitch tuning, sample address offsets, loop modes, release envelope
damper times, and stereo linked samples (interleaved into stereo WAVs).
"""
from array import array
from collections import Counter
import hashlib
import math
import os
import struct
import sys
import tempfile

from ... import pcm
from . import sfz as piano_sfz

# Standard SoundFont 2 generator operators (SF2.01 / SF2.04 spec section 8.1.2)
GEN_START_ADDRS_OFFSET = 0
GEN_END_ADDRS_OFFSET = 1
GEN_STARTLOOP_ADDRS_OFFSET = 2
GEN_ENDLOOP_ADDRS_OFFSET = 3
GEN_START_ADDRS_COARSE = 4
GEN_END_ADDRS_COARSE = 12
GEN_PAN = 17
GEN_RELEASE_VOL_ENV = 38
GEN_INSTRUMENT = 41
GEN_KEY_RANGE = 43
GEN_VEL_RANGE = 44
GEN_STARTLOOP_ADDRS_COARSE = 45
GEN_INITIAL_ATTENUATION = 48
GEN_ENDLOOP_ADDRS_COARSE = 50
GEN_COARSE_TUNE = 51
GEN_FINE_TUNE = 52
GEN_SAMPLE_ID = 53
GEN_SAMPLE_MODES = 54
GEN_SCALE_TUNING = 56
GEN_EXCLUSIVE_CLASS = 57
GEN_OVERRIDING_ROOT_KEY = 58

_INST_ONLY_GENS = frozenset({
    GEN_START_ADDRS_OFFSET, GEN_END_ADDRS_OFFSET, GEN_STARTLOOP_ADDRS_OFFSET, GEN_ENDLOOP_ADDRS_OFFSET,
    GEN_START_ADDRS_COARSE, GEN_END_ADDRS_COARSE, GEN_STARTLOOP_ADDRS_COARSE, GEN_ENDLOOP_ADDRS_COARSE,
    GEN_SAMPLE_ID, GEN_SAMPLE_MODES, GEN_EXCLUSIVE_CLASS, GEN_OVERRIDING_ROOT_KEY,
})
_READ_GENS = _INST_ONLY_GENS | {
    GEN_PAN, GEN_RELEASE_VOL_ENV, GEN_INSTRUMENT, GEN_KEY_RANGE, GEN_VEL_RANGE,
    GEN_INITIAL_ATTENUATION, GEN_COARSE_TUNE, GEN_FINE_TUNE,
}
_GEN_NAMES = {
    5: "modLfoToPitch", 6: "vibLfoToPitch", 7: "modEnvToPitch", 8: "initialFilterFc", 9: "initialFilterQ",
    10: "modLfoToFilterFc", 11: "modEnvToFilterFc", 13: "modLfoToVolume", 15: "chorusEffectsSend",
    16: "reverbEffectsSend", 21: "delayModLFO", 22: "freqModLFO", 23: "delayVibLFO", 24: "freqVibLFO",
    25: "delayModEnv", 26: "attackModEnv", 27: "holdModEnv", 28: "decayModEnv", 29: "sustainModEnv",
    30: "releaseModEnv", 31: "keynumToModEnvHold", 32: "keynumToModEnvDecay", 33: "delayVolEnv",
    34: "attackVolEnv", 35: "holdVolEnv", 36: "decayVolEnv", 37: "sustainVolEnv",
    39: "keynumToVolEnvHold", 40: "keynumToVolEnvDecay", 46: "keynum", 47: "velocity",
    56: "scaleTuning", 57: "exclusiveClass",
}

SAMPLE_MONO = 1
SAMPLE_RIGHT = 2
SAMPLE_LEFT = 4
SAMPLE_ROM = 0x8000


def _cstr(raw):
    return raw.split(b"\0", 1)[0].decode("latin-1", errors="replace").strip()


def _s16(v):
    return v - 65536 if v >= 32768 else v


def _range_u8(v):
    return v & 0xFF, (v >> 8) & 0xFF


def _iter_chunks(f, start, end):
    at = start
    while at + 8 <= end:
        f.seek(at)
        hdr = f.read(8)
        if len(hdr) < 8:
            break
        cid, size = struct.unpack("<4sI", hdr)
        data_start = at + 8
        data_end = min(data_start + size, end)
        yield cid, data_start, data_end - data_start
        at = data_start + size + (size & 1)


def parse_sf2(path):
    """Parses a SoundFont 2 RIFF `sfbk` file; returns metadata, `smpl` byte span and unpacked `pdta` tables."""
    file_size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
            raise ValueError(f"{path}: not a SoundFont 2 (RIFF sfbk) file")
        riff_end = min(8 + struct.unpack_from("<I", head, 4)[0], file_size)
        info_name, smpl, pdta = None, None, {}
        for cid, pos, size in _iter_chunks(f, 12, riff_end):
            if cid != b"LIST" or size < 4:
                continue
            f.seek(pos)
            ltype = f.read(4)
            if ltype == b"INFO":
                for sub_id, sub_pos, sub_size in _iter_chunks(f, pos + 4, pos + size):
                    if sub_id == b"INAM":
                        f.seek(sub_pos)
                        info_name = _cstr(f.read(sub_size))
            elif ltype == b"sdta":
                for sub_id, sub_pos, sub_size in _iter_chunks(f, pos + 4, pos + size):
                    if sub_id == b"smpl":
                        smpl = (sub_pos, sub_size)
            elif ltype == b"pdta":
                for sub_id, sub_pos, sub_size in _iter_chunks(f, pos + 4, pos + size):
                    if sub_id in (b"phdr", b"pbag", b"pgen", b"inst", b"ibag", b"igen", b"shdr"):
                        f.seek(sub_pos)
                        pdta[sub_id.decode("ascii")] = f.read(sub_size)

    if smpl is None:
        raise ValueError(f"{path}: missing sdta/smpl sample data chunk")
    for req, rec in (("phdr", 38), ("pbag", 4), ("pgen", 4), ("inst", 22), ("ibag", 4), ("igen", 4), ("shdr", 46)):
        if req not in pdta or len(pdta[req]) < rec or len(pdta[req]) % rec != 0:
            raise ValueError(f"{path}: missing or malformed pdta/{req} chunk")

    phdr_raw = [struct.unpack_from("<20sHHHIII", pdta["phdr"], i) for i in range(0, len(pdta["phdr"]), 38)]
    pbag = [struct.unpack_from("<HH", pdta["pbag"], i) for i in range(0, len(pdta["pbag"]), 4)]
    pgen = [struct.unpack_from("<HH", pdta["pgen"], i) for i in range(0, len(pdta["pgen"]), 4)]
    inst_raw = [struct.unpack_from("<20sH", pdta["inst"], i) for i in range(0, len(pdta["inst"]), 22)]
    ibag = [struct.unpack_from("<HH", pdta["ibag"], i) for i in range(0, len(pdta["ibag"]), 4)]
    igen = [struct.unpack_from("<HH", pdta["igen"], i) for i in range(0, len(pdta["igen"]), 4)]
    shdr_raw = [struct.unpack_from("<20sIIIIIBbHH", pdta["shdr"], i) for i in range(0, len(pdta["shdr"]), 46)]

    if len(phdr_raw) < 2 or len(inst_raw) < 2 or len(shdr_raw) < 2:
        raise ValueError(f"{path}: SoundFont contains no presets, instruments, or samples")

    presets = []
    for i in range(len(phdr_raw) - 1):
        pname, preset_num, bank_num, bag_lo, *_ = phdr_raw[i]
        bag_hi = phdr_raw[i + 1][3]
        presets.append({"name": _cstr(pname), "preset": preset_num, "bank": bank_num, "bag_lo": bag_lo, "bag_hi": bag_hi})

    insts = []
    for i in range(len(inst_raw) - 1):
        iname, bag_lo = inst_raw[i]
        bag_hi = inst_raw[i + 1][1]
        insts.append({"name": _cstr(iname), "bag_lo": bag_lo, "bag_hi": bag_hi})

    shdrs = []
    for i in range(len(shdr_raw) - 1):
        sname, start, end, lstart, lend, rate, pitch, corr, link, stype = shdr_raw[i]
        shdrs.append({
            "index": i, "name": _cstr(sname), "start": start, "end": end,
            "loop_start": lstart, "loop_end": lend, "rate": rate,
            "orig_pitch": pitch, "pitch_corr": corr, "link": link, "type": stype,
        })

    return {"name": info_name, "smpl": smpl, "presets": presets, "pbag": pbag, "pgen": pgen,
            "insts": insts, "ibag": ibag, "igen": igen, "shdrs": shdrs}


def select_preset(sf2, spec=None):
    """Selects one preset from `sf2['presets']` by `None`, `'bank:preset'`, preset number, or name."""
    presets = sf2["presets"]
    if not presets:
        raise ValueError("SoundFont has no presets")
    if spec is None:
        for p in presets:
            if p["bank"] == 0 and p["preset"] == 0:
                return p
        for p in presets:
            if p["bank"] != 128:
                return p
        return presets[0]
    s = str(spec).strip()
    if ":" in s:
        parts = s.split(":", 1)
        if parts[0].isdigit() and parts[1].isdigit():
            bank_num, preset_num = int(parts[0]), int(parts[1])
            for p in presets:
                if p["bank"] == bank_num and p["preset"] == preset_num:
                    return p
            raise ValueError(f"preset {bank_num}:{preset_num} not found in SoundFont")
    if s.isdigit():
        preset_num = int(s)
        for p in presets:
            if p["bank"] == 0 and p["preset"] == preset_num:
                return p
        for p in presets:
            if p["preset"] == preset_num:
                return p
        raise ValueError(f"preset {preset_num} not found in SoundFont")
    low = s.lower()
    exact = [p for p in presets if p["name"].lower() == low]
    if len(exact) == 1:
        return exact[0]
    partial = [p for p in presets if low in p["name"].lower()]
    if len(partial) == 1:
        return partial[0]
    avail = ", ".join(f"{p['bank']}:{p['preset']} {p['name']!r}" for p in presets[:8])
    if len(partial) > 1:
        raise ValueError(f"preset {spec!r} is ambiguous (matches: {', '.join(p['name'] for p in partial[:6])})")
    raise ValueError(f"preset {spec!r} not found (available: {avail})")


def _expand_bags(bag_lo, bag_hi, bags, gens, target_op):
    """Expands a preset's or instrument's bags into [(merged_gens_dict, target_index)]."""
    if bag_lo >= bag_hi or bag_hi >= len(bags):
        return []
    global_gens = {}
    zones = []
    for bi in range(bag_lo, bag_hi):
        g_lo, g_hi = bags[bi][0], bags[bi + 1][0]
        zone_gens = dict(gens[g_lo:g_hi])
        if target_op not in zone_gens:
            if bi == bag_lo:
                global_gens = zone_gens
            continue
        merged = {**global_gens, **zone_gens}
        target = merged.pop(target_op)
        zones.append((merged, target))
    return zones


def _combine_zone(inst_gens, preset_gens, shdr, smpl_frames):
    """Combines instrument and preset generators for one sample header into a normalized zone dict (or None + reason)."""
    if shdr["type"] & SAMPLE_ROM:
        return None, "ROM sample"

    ik_lo, ik_hi = _range_u8(inst_gens[GEN_KEY_RANGE]) if GEN_KEY_RANGE in inst_gens else (0, 127)
    iv_lo, iv_hi = _range_u8(inst_gens[GEN_VEL_RANGE]) if GEN_VEL_RANGE in inst_gens else (0, 127)
    pk_lo, pk_hi = _range_u8(preset_gens[GEN_KEY_RANGE]) if GEN_KEY_RANGE in preset_gens else (0, 127)
    pv_lo, pv_hi = _range_u8(preset_gens[GEN_VEL_RANGE]) if GEN_VEL_RANGE in preset_gens else (0, 127)

    keys = (max(ik_lo, pk_lo, 0), min(ik_hi, pk_hi, 127))
    vels = (max(iv_lo, pv_lo, 1), min(iv_hi, pv_hi, 127))
    if keys[0] > keys[1] or vels[0] > vels[1]:
        return None, "not played by a key"

    s_start = shdr["start"] + _s16(inst_gens.get(GEN_START_ADDRS_OFFSET, 0)) + 32768 * _s16(inst_gens.get(GEN_START_ADDRS_COARSE, 0))
    s_end = shdr["end"] + _s16(inst_gens.get(GEN_END_ADDRS_OFFSET, 0)) + 32768 * _s16(inst_gens.get(GEN_END_ADDRS_COARSE, 0))
    if s_start < 0 or s_end <= s_start or s_end > smpl_frames:
        return None, "no recording"

    l_start = shdr["loop_start"] + _s16(inst_gens.get(GEN_STARTLOOP_ADDRS_OFFSET, 0)) + 32768 * _s16(inst_gens.get(GEN_STARTLOOP_ADDRS_COARSE, 0))
    l_end = shdr["loop_end"] + _s16(inst_gens.get(GEN_ENDLOOP_ADDRS_OFFSET, 0)) + 32768 * _s16(inst_gens.get(GEN_ENDLOOP_ADDRS_COARSE, 0))
    mode = inst_gens.get(GEN_SAMPLE_MODES, 0) & 3
    loops = mode in (1, 3)
    frames = s_end - s_start
    ls, le = (l_start - s_start, l_end - s_start) if loops else (0, 0)
    if loops and not (0 <= ls < le <= frames):
        loops, ls, le = False, 0, 0

    override_root = _s16(inst_gens[GEN_OVERRIDING_ROOT_KEY]) if GEN_OVERRIDING_ROOT_KEY in inst_gens else -1
    if 0 <= override_root <= 127:
        root = override_root
    elif 0 <= shdr["orig_pitch"] <= 127:
        root = shdr["orig_pitch"]
    else:
        root = 60

    coarse = _s16(inst_gens.get(GEN_COARSE_TUNE, 0)) + _s16(preset_gens.get(GEN_COARSE_TUNE, 0))
    fine = _s16(inst_gens.get(GEN_FINE_TUNE, 0)) + _s16(preset_gens.get(GEN_FINE_TUNE, 0)) + shdr["pitch_corr"]
    atten_cb = _s16(inst_gens.get(GEN_INITIAL_ATTENUATION, 0)) + _s16(preset_gens.get(GEN_INITIAL_ATTENUATION, 0))
    pan_raw = _s16(inst_gens.get(GEN_PAN, 0)) + _s16(preset_gens.get(GEN_PAN, 0))
    pan = max(-100.0, min(100.0, pan_raw / 5.0))

    has_rel = GEN_RELEASE_VOL_ENV in inst_gens or GEN_RELEASE_VOL_ENV in preset_gens
    rel_60db = None
    if has_rel:
        rel_tc = _s16(inst_gens.get(GEN_RELEASE_VOL_ENV, -12000)) + _s16(preset_gens.get(GEN_RELEASE_VOL_ENV, 0))
        rel_60db = 0.6 * (2.0 ** (rel_tc / 1200.0))

    ignored = [op for op in set(inst_gens) | set(preset_gens)
               if op not in _READ_GENS and not (op == GEN_SCALE_TUNING and _s16(inst_gens.get(op, 100)) == 100)]

    return {
        "keys": keys, "vels": vels, "root": root, "coarse": coarse, "fine": fine,
        "atten_db": -atten_cb / 10.0, "pan": pan, "loops": loops, "ls": ls, "le": le,
        "s_start": s_start, "s_end": s_end, "rate": shdr["rate"],
        "shdr_index": shdr["index"], "shdr_type": shdr["type"], "shdr_link": shdr["link"],
        "release_60db": rel_60db, "ignored_ops": ignored,
    }, None


def extract_zones(sf2, preset):
    """Expands a chosen preset into normalized mono/stereo regions, plus `(left_out, ignored)` Counters."""
    smpl_frames = sf2["smpl"][1] // 2
    pzones = _expand_bags(preset["bag_lo"], preset["bag_hi"], sf2["pbag"], sf2["pgen"], GEN_INSTRUMENT)
    kept, seen, left, ignored = [], set(), Counter(), Counter()

    for preset_gens, inst_idx in pzones:
        if not (0 <= inst_idx < len(sf2["insts"])):
            continue
        inst = sf2["insts"][inst_idx]
        izones = _expand_bags(inst["bag_lo"], inst["bag_hi"], sf2["ibag"], sf2["igen"], GEN_SAMPLE_ID)
        raw_zones = []
        for inst_gens, sample_idx in izones:
            if not (0 <= sample_idx < len(sf2["shdrs"])):
                left["no recording"] += 1
                continue
            z, why = _combine_zone(inst_gens, preset_gens, sf2["shdrs"][sample_idx], smpl_frames)
            if why:
                left[why] += 1
                continue
            raw_zones.append(z)

        # Pair stereo linked samples within this instrument before deduplicating (keys, vels)
        consumed = set()
        for i, z in enumerate(raw_zones):
            if i in consumed:
                continue
            consumed.add(i)
            left_z, right_z = z, None
            if z["shdr_type"] & SAMPLE_LEFT:
                for j, cand in enumerate(raw_zones):
                    if j not in consumed and (cand["shdr_type"] & SAMPLE_RIGHT) and cand["shdr_index"] == z["shdr_link"] \
                            and cand["keys"] == z["keys"] and cand["vels"] == z["vels"] and cand["rate"] == z["rate"]:
                        consumed.add(j)
                        right_z = cand
                        break
            elif z["shdr_type"] & SAMPLE_RIGHT:
                for j, cand in enumerate(raw_zones):
                    if j not in consumed and (cand["shdr_type"] & SAMPLE_LEFT) and z["shdr_index"] == cand["shdr_link"] \
                            and cand["keys"] == z["keys"] and cand["vels"] == z["vels"] and cand["rate"] == z["rate"]:
                        consumed.add(j)
                        left_z, right_z = cand, z
                        break

            kv = (left_z["keys"], left_z["vels"])
            if kv in seen:
                left["same keys and velocities as an earlier region"] += 1
                continue
            seen.add(kv)

            if right_z is not None:
                nframes = min(left_z["s_end"] - left_z["s_start"], right_z["s_end"] - right_z["s_start"])
                loops, ls, le = left_z["loops"], left_z["ls"], left_z["le"]
                if loops and le > nframes:
                    le = nframes
                    if ls >= le:
                        loops, ls, le = False, 0, 0
                region = {
                    "keys": left_z["keys"], "vels": left_z["vels"], "root": left_z["root"],
                    "coarse": left_z["coarse"], "fine": left_z["fine"],
                    "atten_db": (left_z["atten_db"] + right_z["atten_db"]) / 2.0,
                    "pan": (left_z["pan"] + right_z["pan"]) / 2.0,
                    "loops": loops, "ls": ls, "le": le, "rate": left_z["rate"], "channels": 2,
                    "slice": (left_z["s_start"], left_z["s_start"] + nframes, right_z["s_start"], right_z["s_start"] + nframes),
                }
                ops = set(left_z["ignored_ops"]) | set(right_z["ignored_ops"])
            else:
                region = {
                    "keys": left_z["keys"], "vels": left_z["vels"], "root": left_z["root"],
                    "coarse": left_z["coarse"], "fine": left_z["fine"],
                    "atten_db": left_z["atten_db"], "pan": left_z["pan"],
                    "loops": left_z["loops"], "ls": left_z["ls"], "le": left_z["le"], "rate": left_z["rate"], "channels": 1,
                    "slice": (left_z["s_start"], left_z["s_end"]),
                }
                ops = set(left_z["ignored_ops"])
            if left_z["release_60db"] is not None:
                region["release_60db"] = left_z["release_60db"]
            for op in ops:
                ignored[_GEN_NAMES.get(op, f"gen{op}")] += 1
            kept.append(region)

    if not kept:
        raise ValueError(f"preset {preset['name']!r} has no playable key regions")
    return kept, left, ignored


def _write_wav(path, pcm_bytes, channels, rate):
    with open(path, "wb") as f:
        f.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm_bytes), b"WAVE",
                            b"fmt ", 16, 1, channels, rate, rate * channels * 2, channels * 2, 16,
                            b"data", len(pcm_bytes)))
        f.write(pcm_bytes)


def _read_slice_pcm(f, smpl_offset, r):
    if r["channels"] == 1:
        s0, s1 = r["slice"]
        f.seek(smpl_offset + s0 * 2)
        return f.read((s1 - s0) * 2), s1 - s0
    l0, l1, r0, r1 = r["slice"]
    n = l1 - l0
    f.seek(smpl_offset + l0 * 2)
    left = array("h")
    left.frombytes(f.read(n * 2))
    f.seek(smpl_offset + r0 * 2)
    right = array("h")
    right.frombytes(f.read(n * 2))
    interleaved = array("h", [0]) * (2 * n)
    if sys.byteorder != "little":
        left.byteswap()
        right.byteswap()
    interleaved[0::2] = left
    interleaved[1::2] = right
    if sys.byteorder != "little":
        interleaved.byteswap()
    return interleaved.tobytes(), n


def bank(r, sid):
    """An SF2 region as a key bank of `pcm.waveform_file`."""
    transpose = max(-127, min(127, r["coarse"]))
    tune = max(-1200000, min(1200000, round(r["fine"] * 100)))
    # SF2 concave velocity curve matches Oscairn Piano's quadratic velocity response
    level_db = r["atten_db"] + 40.0 * math.log10(max(r["vels"][1] / 127.0, 1e-5))
    level_db = max(-144.0, min(48.0, level_db))
    pan = max(-100.0, min(100.0, r["pan"]))
    return (*r["keys"], *r["vels"], r["root"], transpose, int(r["loops"]), bytes.fromhex(sid),
            tune, round(level_db * 100), round(pan * 100), 0, 0, r["ls"] if r["loops"] else 0, r["le"] if r["loops"] else 0)


def collect_sf2(path, packs, *, preset=None, max_bytes=None):
    """Parses one SoundFont 2 (`.sf2`) preset and packs its samples; returns `(banks, samples, sizes, kept, left, ignored)`."""
    limit = piano_sfz.MAX_SAMPLE_BYTES if max_bytes is None else max_bytes
    sf2 = parse_sf2(path)
    chosen = select_preset(sf2, preset)
    kept, left, ignored = extract_zones(sf2, chosen)
    smpl_offset = sf2["smpl"][0]
    banks, samples, sizes, cache = [], {}, {}, {}

    with tempfile.TemporaryDirectory() as staging, open(path, "rb") as f:
        for r in kept:
            key = (r["channels"], r["rate"], r["slice"])
            if key not in cache:
                pcm_bytes, frames = _read_slice_pcm(f, smpl_offset, r)
                tag = hashlib.sha256(struct.pack("<II", r["channels"], r["rate"]) + pcm_bytes).hexdigest()
                wav_path = os.path.join(staging, f"{tag}.wav")
                _write_wav(wav_path, pcm_bytes, r["channels"], r["rate"])
                try:
                    sid, osp = packs.record(wav_path)
                except pcm.Refused as e:
                    raise ValueError(f"samplepack refuses SF2 sample: {e}") from None
                cache[key] = (sid, osp, frames * r["channels"] * 2)
            sid, osp, byte_size = cache[key]
            samples[sid], sizes[sid] = osp, byte_size
            if sum(sizes.values()) > limit:
                raise ValueError(f"the samples need more than {limit >> 20} MiB decoded, which the model refuses; "
                                 "use a SoundFont preset with fewer velocity layers or keys, or shorter samples")
            banks.append(bank(r, sid))
    return banks, samples, sizes, kept, left, ignored


def convert_sf2(path, out_path, packs, *, name=None, pedal="up", preset=None):
    """Converts one SoundFont 2 (`.sf2`) piano preset into an `.olib` archive of one model with its samples."""
    name = piano_sfz.check_name(name or os.path.splitext(os.path.basename(path))[0])
    banks, samples, sizes, kept, left, ignored = collect_sf2(path, packs, preset=preset)
    return piano_sfz.emit_model(name, out_path, packs, banks, samples, sizes, kept, pedal=pedal,
                                id_prefix="piano-sf2", tag="SF2", left_out=left, ignored=ignored)
