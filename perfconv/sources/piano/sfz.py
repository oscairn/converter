"""SFZ acoustic piano -> an Oscairn Piano model (`org.oscairn.piano.model`, `.opiano-model`) with its samples (`.osp`) and
key map (`.owf`), as a Format 4 `.olib` archive.

The model is `"hybrid"`: the recordings play the notes, and Oscairn Piano models the open strings, the soundboard's color and
the dampers around them (oscairn/piano, docs/models.md). A piano recorded with the pedal down already holds that resonance,
so `pedal="down"` gives a `"sampled"` model.

One recording sounds a note, so what the model format has no place for is left out and counted in the result: release
samples, the other pedal position's layer, round robins and further microphones. Opcodes not read are counted too.
"""
from array import array
from collections import Counter
import hashlib
import math
import os
import random
import re
import shutil
import struct
import subprocess
import tempfile

from ... import oscairn, pcm
from ..yamaha import waves

MODEL_TYPE = "org.oscairn.piano.model"
MODELS = f"Items/{MODEL_TYPE}/"
PIANO_PACKAGE = {"id": "org.oscairn.piano", "version": "0.2.0"}  # declares the item type; the first release that plays samples
MAX_SAMPLE_BYTES = 128 << 20  # decoded; Oscairn Piano refuses a model with more
CURVE_POINTS = 12
CC_DEFAULTS = {7: 100, 10: 64, 11: 127}  # every other controller rests at 0, unless the file's set_ccN says otherwise
ALIASES = {"loopmode": "loop_mode", "loopstart": "loop_start", "loopend": "loop_end", "pitch": "tune"}
READ = {"sample", "key", "lokey", "hikey", "pitch_keycenter", "lovel", "hivel", "tune", "transpose", "volume", "pan", "amp_veltrack",
        "ampeg_release", "trigger", "offset", "end", "loop_mode", "loop_start", "loop_end", "seq_position", "seq_length", "lorand", "hirand"}
_CONDITION = re.compile(r"(lo|hi)cc(\d+)")
_CONTROLLER_TRIGGER = re.compile(r"(on|start)_(lo|hi)cc\d+")
_NOTE = re.compile(r"([a-g])([#b]?)(-?\d+)")
_DEFINE = re.compile(r"#define\s+(\$\w+)\s+(\S+)")
_INCLUDE = re.compile(r'#include\s+"([^"]+)"')


def expand(path, root=None, defines=None, depth=0):
    """The file's text with comments gone, `#define`s applied from where they stand and `#include`s (relative to the main file) in place."""
    if depth > 16:
        raise ValueError(f"{path}: #include nested too deep")
    root, defines, out = root or os.path.dirname(os.path.abspath(path)), {} if defines is None else defines, []
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            line = re.sub(r"//.*", "", line)
            defines.update(_DEFINE.findall(line))
            line = _DEFINE.sub("", line)
            for name in sorted(defines, key=len, reverse=True):
                line = line.replace(name, defines[name])
            parts = _INCLUDE.split(line)  # text, included file, text ...
            for i in range(1, len(parts), 2):
                parts[i] = "\n" + expand(os.path.join(root, parts[i].replace("\\", "/")), root, defines, depth + 1) + "\n"
            out.append("".join(parts).rstrip("\n") + "\n")
    return "".join(out)


def key_number(text, shift=0):
    """A key as SFZ writes it, a number or a name (c4 is 60); `shift` moves all but -1 (no key)."""
    m = _NOTE.fullmatch(text.strip().lower())
    n = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}[m[1]] + {"": 0, "#": 1, "b": -1}[m[2]] + 12 * (int(m[3]) + 1) if m else int(text)
    return n if n == -1 else n + shift


def _accepts(r, cc, pedal):
    """Whether the region's loccN/hiccN let it sound with the sustain pedal at `pedal` and every other controller at rest."""
    for k, v in r.items():
        m = _CONDITION.fullmatch(k)
        if m:
            at = pedal if m[2] == "64" else cc.get(int(m[2]), 0)
            if at < float(v) if m[1] == "lo" else at > float(v):
                return False
    return True


def select(control, regions, pedal="up"):
    """(the regions one recorded note is chosen from, each with its `keys` and `vels`; {why: how many were left out})."""
    shift = int(control.get("note_offset", 0)) + 12 * int(control.get("octave_offset", 0))
    cc = {**CC_DEFAULTS, **{int(k[6:]): float(v) for k, v in control.items() if re.fullmatch(r"set_cc\d+", k)}}
    here, other = (127, 0) if pedal == "down" else (0, 127)
    kept, seen, left = [], set(), Counter()
    for r in regions:
        r = {ALIASES.get(k, k): v for k, v in r.items()}
        keys = tuple(key_number(r.get(k, r.get("key", d)), shift) for k, d in (("lokey", "0"), ("hikey", "127")))
        keys = (max(keys[0], 0), min(keys[1], 127))
        vels = (max(int(r.get("lovel", 0)), 1), min(int(r.get("hivel", 127)), 127))
        trigger = r.get("trigger", "attack")
        why = None
        if r.get("sample", "*").startswith("*") or int(r.get("end", 1)) <= 0:
            why = "no recording"
        elif trigger.startswith("release"):
            why = "release sample"
        elif trigger != "attack":
            why = f"trigger={trigger}"
        elif any(_CONTROLLER_TRIGGER.fullmatch(k) for k in r) or keys[0] > keys[1] or vels[0] > vels[1]:
            why = "not played by a key"
        elif not _accepts(r, cc, here):
            why = f"pedal-{'up' if pedal == 'down' else 'down'} layer" if _accepts(r, cc, other) else "needs another controller"
        elif int(r.get("seq_position", 1)) != 1 or float(r.get("lorand", 0)) > 0:
            why = "round robin"
        elif (keys, vels) in seen:
            why = "same keys and velocities as an earlier region"
        if why:
            left[why] += 1
            continue
        seen.add((keys, vels))
        kept.append({**r, "keys": keys, "vels": vels, "root": r.get("pitch_keycenter", r.get("key", "60")), "shift": shift,
                     "pedal_only": not _accepts(r, cc, other)})
    if not kept:
        raise ValueError(f"no region is played by a key with the sustain pedal {pedal}")
    if pedal == "down" and not any(r["pedal_only"] for r in kept):
        raise ValueError("the file has no pedal-down layer (no region needs CC 64)")
    return kept, left


def _header(path):
    """{"bits", "float", "channels", "rate", "frames", "data": (offset, size) in a WAV, "loop": (first, last frame) or None, "root"}."""
    with open(path, "rb") as f:
        head = f.read(42)
        if head[:4] == b"fLaC" and len(head) == 42:
            v = int.from_bytes(head[18:26], "big")
            return {"bits": (v >> 36 & 31) + 1, "float": False, "channels": (v >> 41 & 7) + 1, "rate": v >> 44, "frames": v & (1 << 36) - 1,
                    "data": None, "loop": None, "root": 60}
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise ValueError(f"{path}: neither WAV nor FLAC")
        out, at, size = {"loop": None, "root": 60}, 12, os.path.getsize(path)
        while at + 8 <= size:
            f.seek(at)
            name, n = struct.unpack("<4sI", f.read(8))
            if name == b"fmt ":
                fmt = f.read(min(n, 40)).ljust(40, b"\0")
                tag, out["channels"], out["rate"], _, _, out["bits"] = struct.unpack_from("<HHIIHH", fmt)
                tag = struct.unpack_from("<H", fmt, 24)[0] if tag == 0xFFFE else tag
                if tag not in (1, 3) or not out["channels"]:
                    raise ValueError(f"{path}: compressed WAV")
                out["float"] = tag == 3
            elif name == b"data":
                out["data"] = (at + 8, min(n, size - at - 8))
            elif name == b"smpl" and n >= 36:
                smpl = f.read(min(n, 60))
                out["root"] = struct.unpack_from("<I", smpl, 12)[0]
                if struct.unpack_from("<I", smpl, 28)[0] and len(smpl) == 60:
                    out["loop"] = struct.unpack_from("<II", smpl, 44)
            at += 8 + n + (n & 1)
    if "bits" not in out or "data" not in out:
        raise ValueError(f"{path}: a WAV without format or audio")
    out["frames"] = out["data"][1] // (out["channels"] * ((out["bits"] + 7) // 8))
    return out


def _wide(raw, bits, is_float):
    """Little-endian PCM of 24 or 32 bits as 32-bit integers."""
    if is_float and bits == 32:
        return array("i", (max(-0x80000000, min(0x7FFFFFFF, int(x * 0x80000000))) for x in array("f", raw)))
    if bits == 24 and not is_float:
        wide = bytearray(len(raw) // 3 * 4)
        for i in range(3):
            wide[i + 1::4] = raw[i::3]
        return array("i", bytes(wide))
    if bits == 32:
        return array("i", raw)
    raise ValueError(f"{bits}-bit {'float ' if is_float else ''}audio is not supported")


def to_16_bit(path, info, folder):
    """The file itself when it is 16-bit, else a 16-bit WAV of it in `folder` (packs hold 16 bits): dithered, the same each time;
    audio that is exact at 16 bits is only narrowed. A deeper FLAC needs the `flac` tool."""
    if info["bits"] == 16 and not info["float"]:
        return path
    out = os.path.join(folder, hashlib.sha256(path.encode()).hexdigest() + ".wav")
    if info["data"] is None:
        tool = shutil.which("flac")
        if not tool:
            raise ValueError(f"{path}: {info['bits']}-bit FLAC needs the flac tool on the PATH, or the samples as WAV")
        wav = out + ".deep.wav"
        r = subprocess.run([tool, "-d", "-s", "-f", "-o", wav, path], capture_output=True, text=True, timeout=600)
        if r.returncode:
            raise ValueError(f"{path}: {r.stderr.strip()}")
        path, info = wav, _header(wav)
    width = info["channels"] * info["bits"] // 8
    with open(path, "rb") as f:
        f.seek(info["data"][0])
        raw = f.read(info["frames"] * width)
    try:
        wide = _wide(raw, info["bits"], info["float"])
    except ValueError as e:
        raise ValueError(f"{path}: {e}") from None
    if any(x & 0xFFFF for x in wide):
        rng = random.Random(0)
        noise = [rng.randrange(65536) - rng.randrange(65536) + 32768 for _ in range(65537)]  # triangular, one step wide each way
        pcm16 = array("h", (max(-32768, min(32767, x + noise[i % 65537] >> 16)) for i, x in enumerate(wide)))
    else:
        pcm16 = array("h", (x >> 16 for x in wide))
    data, ch, rate = pcm16.tobytes(), info["channels"], info["rate"]
    with open(out, "wb") as f:
        f.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(data), b"WAVE", b"fmt ", 16, 1, ch, rate, rate * ch * 2, ch * 2, 16, b"data", len(data)))
        f.write(data)
    return out


def _level(r):
    """The region's level at the top of its velocity range, dB: from there down Oscairn Piano follows the touch itself."""
    track = float(r.get("amp_veltrack", 100)) / 100
    curve = abs(track) * (1 - (r["vels"][1] / 127) ** 2)
    return float(r.get("volume", 0)) + 20 * math.log10(max(curve if track < 0 else 1 - curve, 1e-5))


def bank(r, sid, info):
    """A region as a key bank of `pcm.waveform_file`."""
    start, frames = int(r.get("offset", 0)), info["frames"]
    end = int(r["end"]) + 1 if "end" in r else 0
    end = 0 if end >= frames else end
    if start >= (end or frames):
        raise ValueError(f"{r['sample']}: the region starts after its end")
    mode, loop = r.get("loop_mode"), info["loop"]
    loops = mode in ("loop_continuous", "loop_sustain") or mode is None and loop is not None
    first, last = loop or (start, (end or frames) - 1)
    first, last = int(r.get("loop_start", first)), min(int(r.get("loop_end", last)), (end or frames) - 1)
    root = info["root"] if r["root"] == "sample" else key_number(r["root"], r["shift"])
    return (*r["keys"], *r["vels"], root, int(r.get("transpose", 0)), int(loops), bytes.fromhex(sid), round(float(r.get("tune", 0)) * 100),
            round(_level(r) * 100), round(float(r.get("pan", 0)) * 100), start, end, first if loops else 0, last + 1 if loops else 0)


def damper_time(regions):
    """`damper.time` from `release_60db` (seconds to -60 dB) or SFZ `ampeg_release`, or None when no region sets it.
    An SFZ release of t seconds falls by e^-9 in that time (as sfizz plays it), the damper's time is the one for 60 dB."""
    at = {}
    for r in regions:
        if "release_60db" in r:
            at.setdefault(sum(r["keys"]) / 2, round(min(max(float(r["release_60db"]), 0.01), 10), 4))
        elif "ampeg_release" in r:
            at.setdefault(sum(r["keys"]) / 2, round(min(max(float(r["ampeg_release"]) * math.log(1000) / 9, 0.01), 10), 4))
    points = [[k, at[k]] for k in sorted(at)]
    points = [p for i, p in enumerate(points) if i in (0, len(points) - 1) or not points[i - 1][1] == p[1] == points[i + 1][1]]
    if len(points) > CURVE_POINTS:  # shortcut: evenly picked keys, fit the curve if a piano's releases jump about
        points = [points[round(i * (len(points) - 1) / (CURVE_POINTS - 1))] for i in range(CURVE_POINTS)]
    return points or None


def model_doc(name, item_id, waveform, regions, pedal="up", *, tag="SFZ"):
    """The model.json document. The recordings carry their own levels and stretched tuning, so the built-in model's are zeroed; the
    strings and soundboard left out are the built-in model's."""
    doc = {"format": MODEL_TYPE, "version": 1, "info": oscairn.info(item_id, name, "", ("Piano", tag)),
           "source": "sampled" if pedal == "down" else "hybrid", "notes": {"waveform": waveform, "pedal": pedal},
           "level": [[60, 0.0]], "tuning": {"stretch": [[60, 0.0]]}}
    time = damper_time(regions)
    if time:
        doc["damper"] = {"time": time}
    return doc


def check_name(name):
    """Validates a model/library name against Oscairn's item-info rules."""
    if not 1 <= len(name) <= 128 or len(name.encode()) > 256 or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in name):
        raise ValueError("the name is not 1 to 128 characters of text")
    return name


def emit_model(name, out_path, packs, banks, samples, sizes, kept, *, pedal="up", id_prefix="piano-sfz", tag="SFZ",
               left_out=None, ignored=None):
    """Writes one `.opiano-model`, its `.owf` key map and `.osp` samples as a Format 4 `.olib` archive."""
    try:
        wid, owf = pcm.waveform_file(banks)
    except pcm.Refused as e:
        raise ValueError(f"the key map is refused: {e}") from None
    packs.check(wid, owf)

    item_id = oscairn.stable_id(id_prefix, name, pedal, wid)
    item = MODELS + oscairn.folder_name(name, item_id, ".opiano-model")
    assets = [f"{oscairn.SAMPLES}{s}.osp" for s in samples] + [f"{oscairn.WAVEFORMS}{wid}.owf"]
    with tempfile.TemporaryDirectory() as staging:
        library = os.path.join(staging, "library")
        for a in (oscairn.SAMPLES, oscairn.WAVEFORMS):
            os.makedirs(os.path.join(library, a))
        for a, osp in zip(assets, samples.values()):
            shutil.copyfile(osp, os.path.join(library, a))
        with open(os.path.join(library, assets[-1]), "wb") as f:
            f.write(owf)
        doc = oscairn.write_item(os.path.join(library, item), model_doc(name, item_id, wid, kept, pedal, tag=tag), {}, "model.json")
        out_abs = os.path.abspath(out_path)
        os.makedirs(os.path.dirname(out_abs), exist_ok=True)
        lib_id = oscairn.stable_id(f"{id_prefix}-library", item_id)
        oscairn.write_archive(out_abs, lib_id, name, library, [(MODEL_TYPE, item_id, name, item)], packs={item: assets},
                              dependencies=lambda used, items: [dict(PIANO_PACKAGE)])
    return {"archive": out_abs, "library_id": lib_id, "model": doc, "regions": len(kept), "samples": len(samples),
            "sample_bytes": sum(sizes.values()), "left_out": dict(left_out or {}), "ignored": dict(ignored or {})}


def collect_sfz(path, packs, *, pedal="up", max_bytes=None):
    """Parses one SFZ file and packs its samples; returns `(banks, samples, sizes, kept, left, ignored)`."""
    limit = MAX_SAMPLE_BYTES if max_bytes is None else max_bytes
    text = expand(path)
    control, regions = waves.parse_sfz(text)
    kept, left = select(control, regions, pedal)
    folder, prefix = os.path.dirname(os.path.abspath(path)), control.get("default_path", "")
    ignored = Counter(k for r in kept for k in r
                      if k not in READ | {"keys", "vels", "root", "shift", "pedal_only"} and not _CONDITION.fullmatch(k))
    banks, samples, sizes, files = [], {}, {}, {}  # samples: {sample id: .osp file}, in first use
    with tempfile.TemporaryDirectory() as staging:
        for r in kept:
            src = os.path.normpath(os.path.join(folder, (prefix + r["sample"]).replace("\\", "/")))
            if src not in files:
                info = _header(src)
                try:
                    files[src] = (*packs.record(to_16_bit(src, info, staging)), info)
                except pcm.Refused as e:
                    raise ValueError(f"{r['sample']}: samplepack refuses it: {e}") from None
            sid, osp, info = files[src]
            samples[sid], sizes[sid] = osp, info["frames"] * info["channels"] * 2
            if sum(sizes.values()) > limit:
                raise ValueError(f"the samples need more than {limit >> 20} MiB decoded, which the model refuses; "
                                 "use an SFZ with fewer velocity layers or keys, or shorter samples")
            banks.append(bank(r, sid, info))
    return banks, samples, sizes, kept, left, ignored


def convert_sfz(path, out_path, packs, *, name=None, pedal="up"):
    """Converts one SFZ piano into an `.olib` archive of one model with its samples; `packs`: a pcm.Packs. Returns a summary dict."""
    name = check_name(name or os.path.splitext(os.path.basename(path))[0])
    banks, samples, sizes, kept, left, ignored = collect_sfz(path, packs, pedal=pedal)
    return emit_model(name, out_path, packs, banks, samples, sizes, kept, pedal=pedal, id_prefix="piano-sfz", tag="SFZ",
                      left_out=left, ignored=ignored)


def convert_piano(path, out_path, packs, *, name=None, pedal="up", preset=None):
    """Auto-detects `.sfz`, `.dspreset` or `.sf2` by extension and converts it to an Oscairn Piano `.olib` archive."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".sfz":
        if preset is not None:
            raise ValueError("--preset is only used with .sf2 files")
        return convert_sfz(path, out_path, packs, name=name, pedal=pedal)
    if ext == ".dspreset":
        if preset is not None:
            raise ValueError("--preset is only used with .sf2 files")
        from . import dspreset as piano_dspreset
        return piano_dspreset.convert_dspreset(path, out_path, packs, name=name, pedal=pedal)
    if ext == ".sf2":
        from . import sf2 as piano_sf2
        return piano_sf2.convert_sf2(path, out_path, packs, name=name, pedal=pedal, preset=preset)
    raise ValueError(f"unsupported piano format {ext!r} (expected .sfz, .dspreset, or .sf2)")
