"""User and library waveforms from the instrument plugin's own content folder -> a wave index.

Files (macOS, under /Library/Yamaha/Expanded Softsynth Plugin for MONTAGE M/):

* `contents/current/waveform/BBNNNN-Waveform.wfm`: one waveform; BB (hex) is its Wave Select
  (1 user, 2-25 libraries), NNNN (hex) its Wave Number. u32 LE keybank count, then 64-byte
  keybanks (little-endian):
  0 key low, 1 key high, 2 velocity low, 3 velocity high, 4 level (255 = full), 5 pan (64 =
  centre), 8 root key, 9 coarse (64 = 0), 10 fine (64 = 0), 0x0E sample format (5 = 16-bit
  linear, 4 = compressed), 0x0F 1 = no loop, 0x12 low nibble: the loop start's sample within its
  16-sample frame, 0x24 u32 sample rate, 0x28 u32 start, 0x2C u32 loop start frame, 0x30 u32
  last sample, 0x38 u32 storage item.
* `contents/current/waveform.cfg`: names. "PChd", u32 version, u32, then records "Entr" + u32 BE
  length + (u16 BE Wave Select, u16 BE number, 15 bytes, "<category>:<name>" NUL).
* `Resources/8O42_map`: MessagePack {"<item>": {"address": page, "size": pages}}.
* `Resources/8O42_usr`: sample storage; an item at page p starts at byte (p + 2) * 4096; linear
  samples are 16-bit big-endian.

Linear keybanks are written as WAV; compressed ones are reported (they need a decoder, see the
README's open decisions). A looped keybank's loop is written loop_shift() frames later in a WAV
that goes on with the loop cyclically for LOOP_PAD frames past the new loop end: an SFZ player
interpolating near the loop point reads a few frames on each side, and must find the loop's own
frames there, not the end of the file after the loop end or the frames before the loop after its
start (a click at every pass otherwise). The first pass plays what looping played before.
"""
import json
import os
import re
import struct
import wave

DEFAULT_ROOT = "/Library/Yamaha/Expanded Softsynth Plugin for MONTAGE M"
LOOP_PAD = 64  # frames; sfizz's interpolators read at most this far from a position


def loop_shift(length):
    """Frames a loop of `length` frames moves: LOOP_PAD, or the whole loops that make at least that."""
    return LOOP_PAD if length >= LOOP_PAD else length * -(-LOOP_PAD // length)


def msgpack(data):
    """A minimal MessagePack decoder (maps, strings, integers, arrays, nil, booleans)."""
    def at(i):
        b = data[i]
        if b <= 0x7F:
            return b, i + 1
        if 0x80 <= b <= 0x8F:
            return mapping(b & 0x0F, i + 1)
        if 0x90 <= b <= 0x9F:
            return array(b & 0x0F, i + 1)
        if 0xA0 <= b <= 0xBF:
            n = b & 0x1F
            return data[i + 1:i + 1 + n].decode(), i + 1 + n
        if b >= 0xE0:
            return b - 256, i + 1
        if b == 0xC0:
            return None, i + 1
        if b in (0xC2, 0xC3):
            return b == 0xC3, i + 1
        fmt = {0xCC: ">B", 0xCD: ">H", 0xCE: ">I", 0xCF: ">Q", 0xD0: ">b", 0xD1: ">h", 0xD2: ">i", 0xD3: ">q"}
        if b in fmt:
            return struct.unpack_from(fmt[b], data, i + 1)[0], i + 1 + struct.calcsize(fmt[b])
        if b in (0xD9, 0xDA, 0xDB):
            w = {0xD9: 1, 0xDA: 2, 0xDB: 4}[b]
            n = int.from_bytes(data[i + 1:i + 1 + w], "big")
            return data[i + 1 + w:i + 1 + w + n].decode(), i + 1 + w + n
        if b in (0xDC, 0xDD):
            w = 2 if b == 0xDC else 4
            return array(int.from_bytes(data[i + 1:i + 1 + w], "big"), i + 1 + w)
        if b in (0xDE, 0xDF):
            w = 2 if b == 0xDE else 4
            return mapping(int.from_bytes(data[i + 1:i + 1 + w], "big"), i + 1 + w)
        raise ValueError(f"unsupported MessagePack byte 0x{b:02x} at {i}")

    def mapping(n, i):
        out = {}
        for _ in range(n):
            k, i = at(i)
            v, i = at(i)
            out[k] = v
        return out, i

    def array(n, i):
        out = []
        for _ in range(n):
            v, i = at(i)
            out.append(v)
        return out, i

    return at(0)[0]


def names(data):
    """waveform.cfg -> {(wave select, number): name}"""
    if data[:4] != b"PChd":
        raise ValueError("not a waveform.cfg")
    out, i = {}, 12
    while i + 8 <= len(data) and data[i:i + 4] == b"Entr":
        n = struct.unpack_from(">I", data, i + 4)[0]
        rec = data[i + 8:i + 8 + n]
        select, number = struct.unpack_from(">HH", rec, 0)
        text = rec[19:].split(b"\0")[0].decode("latin-1")
        out[(select, number)] = text.split(":", 1)[-1]
        i += 8 + n
    return out


def keybanks(data):
    count = struct.unpack_from("<I", data, 0)[0]
    if len(data) < 4 + 64 * count:
        raise ValueError("waveform file too short")
    out = []
    for k in range(count):
        b = data[4 + 64 * k:4 + 64 * (k + 1)]
        rate, start, loop, end = struct.unpack_from("<IIII", b, 0x24)
        item = struct.unpack_from("<I", b, 0x38)[0]
        samples = end + 1
        out.append({"lokey": b[0], "hikey": b[1], "lovel": b[2], "hivel": b[3], "level": b[4], "pan": b[5],
                    "root": b[8], "coarse": b[9] - 64, "fine": b[10] - 64, "format": b[0x0E], "noloop": b[0x0F] == 1,
                    "rate": rate, "start": start, "loop_start": loop * 16 + (b[0x12] & 0x0F),
                    "item": item, "samples": samples})
    return out


def read_linear(storage, page, start, samples):
    """16-bit big-endian samples of a linear keybank -> little-endian bytes."""
    storage.seek((page + 2) * 4096 + 2 * start)  # start: frame << 4 | sample in frame
    raw = storage.read(2 * samples)
    if len(raw) != 2 * samples:
        raise ValueError("sample storage ends inside a keybank")
    return b"".join(struct.pack("<h", v) for (v,) in struct.iter_unpack(">h", raw))


def extract(root, out):
    """Writes WAVs, one SFZ per waveform and `index.json` under `out`; returns (index path,
    [(waveform, keybank, why)] skipped)."""
    content = os.path.join(root, "contents", "current")
    folder = os.path.join(content, "waveform")
    with open(os.path.join(root, "Resources", "8O42_map"), "rb") as f:
        items = msgpack(f.read())
    try:
        with open(os.path.join(content, "waveform.cfg"), "rb") as f:
            wave_names = names(f.read())
    except (OSError, ValueError):
        wave_names = {}
    os.makedirs(os.path.join(out, "samples"), exist_ok=True)
    os.makedirs(os.path.join(out, "sfz"), exist_ok=True)
    index, skipped = [], []
    with open(os.path.join(root, "Resources", "8O42_usr"), "rb") as storage:
        for fname in sorted(os.listdir(folder)):
            m = re.match(r"([0-9A-Fa-f]{2})([0-9A-Fa-f]{4})-Waveform\.wfm$", fname)
            if not m:
                continue
            select, number = int(m.group(1), 16), int(m.group(2), 16)
            with open(os.path.join(folder, fname), "rb") as f:
                banks = keybanks(f.read())
            name = wave_names.get((select, number), f"{select}:{number}")
            regions = []
            for k, kb in enumerate(banks):
                where = items.get(str(kb["item"]))
                if kb["format"] != 5:
                    skipped.append((fname, k, "compressed samples need a decoder"))
                    continue
                if not where:
                    skipped.append((fname, k, "no storage item"))
                    continue
                pcm = read_linear(storage, where["address"], kb["start"], kb["samples"])
                shift = 0
                if not kb["noloop"]:
                    loop = [pcm[i:i + 2] for i in range(2 * kb["loop_start"], len(pcm), 2)]
                    shift = loop_shift(len(loop))
                    pcm += b"".join(loop[k % len(loop)] for k in range(shift + LOOP_PAD))
                wav = f"{select:02X}{number:04X}-{k:03d}.wav"
                with wave.open(os.path.join(out, "samples", wav), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(kb["rate"])
                    w.writeframes(pcm)
                r = [f"sample={wav}", f"lokey={kb['lokey']}", f"hikey={kb['hikey']}", f"lovel={kb['lovel']}",
                     f"hivel={kb['hivel']}", f"pitch_keycenter={kb['root']}"]
                if kb["coarse"]:
                    r.append(f"transpose={kb['coarse']}")
                if kb["pan"] != 64:
                    r.append(f"pan={max(-100, min(100, round((kb['pan'] - 64) / 63 * 100)))}")
                if not kb["noloop"]:
                    r += ["loop_mode=loop_continuous", f"loop_start={kb['loop_start'] + shift}",
                          f"loop_end={kb['samples'] - 1 + shift}"]
                regions.append("<region> " + " ".join(r))
            if not regions:
                continue
            sfz = f"sfz/{select:02X}{number:04X} {re.sub(r'[^A-Za-z0-9 ._-]', '_', name)}.sfz"
            with open(os.path.join(out, sfz), "w") as f:
                f.write(f"// Wave Select {select}, Wave Number {number}: {name}\n<control>\ndefault_path=../samples/\n"
                        + "\n".join(regions) + "\n")
            index.append({"wave_select": select, "number": number, "name": name, "sfz": sfz})
    path = os.path.join(out, "index.json")
    with open(path, "w") as f:
        json.dump({"waveforms": index}, f, indent=1)
    return path, skipped
