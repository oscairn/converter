"""Reading and writing `.pfm` performance files (MONTAGE M / MODX M).

The container is a sequence of length-prefixed blocks and counted arrays, big-endian, with no
header, checksum or trailer:

* block = u32 length + payload; the payload is one parameter block in the order of
  `layout.json` (1-byte parameters as bytes, 2-byte parameters as little-endian u16 holding
  the 14-bit value MSB*128 + LSB);
* name blocks carry one extra NUL (20-character names in 21 bytes, 16-character knob names
  in 17);
* array = u32 count + that many items;
* a part record is u32 1 + u8 engine + the part's common blocks; after all part records,
  each part's engine data follows, in part order.

`read` gives a tree of raw block bytes, `write` turns it back into identical bytes, and
`decode` gives named values for a block.
"""
import json
import os
import struct

ENGINES = {0: "AWM2", 1: "Drum", 2: "FM-X", 3: "AN-X", 255: "Empty"}

with open(os.path.join(os.path.dirname(__file__), "layout.json")) as _f:
    LAYOUT = json.load(_f)

# Block name in the tree -> layout key.
BLOCKS = {
    "common.name": "06 00 00 00", "common.c1": "06 00 01 00", "common.c2": "06 00 02 00",
    "common.ctrl": "06 00 03 00", "common.ins.0": "06 00 04 00", "common.ins.1": "06 00 05 00",
    "common.arp": "06 00 06 00", "common.reverb": "06 00 07 00", "common.variation": "06 00 08 00",
    "common.rotary": "06 00 09 00", "common.meq": "06 00 0A 00", "common.mfx": "06 00 0B 00",
    "common.msq": "06 00 0C 00", "common.superknob": "06 00 0D 00", "common.ad": "06 00 0E 00",
    "common.usb": "06 00 0F 00", "common.sklane": "06 00 12 00", "common.skseq": "06 01 0m 00",
    "common.scene1": "06 02 0c 00", "common.scene2": "06 03 0c 00", "common.knobname": "06 04 0k 00",
    "common.ctrlbox": "06 05 bb 00", "common.lane1": "06 06 L0 00", "common.lane2": "06 07 L0 00",
    "common.laneseq": "06 08 L 00",
    "part.name": "1p 00 00 00", "part.p1": "1p 00 01 00", "part.p2": "1p 00 02 00",
    "part.p3": "1p 00 03 00", "part.ins.0": "1p 00 04 00", "part.ins.1": "1p 00 05 00",
    "part.arp": "1p 00 06 00", "part.lfo": "1p 00 07 00", "part.zone": "1p 00 08 00",
    "part.keyctrl": "1p 00 09 00", "part.scene": "1p 03 0c 00", "part.knobname": "1p 04 0k 00",
    "part.ctrlbox": "1p 05 bb 00", "part.lane1": "1p 06 L0 00", "part.lane2": "1p 07 L0 00",
    "part.laneseq": "1p 08 Lm 00",
    "el.e1": "2p 00 ee 00", "el.osc": "2p 01 ee 00", "el.amp": "2p 02 ee 00",
    "el.pitch": "2p 03 ee 00", "el.filter": "2p 04 ee 00", "drum.key": "2p 10 kk 00",
    "fmx.common": "3p 00 00 00", "fmx.filter": "3p 00 01 00", "fmx.opsw": "3p 01 0o 00",
    "fmx.op": "3p 02 0o 00",
    "anx.common": "4p 00 00 00", "anx.oscsw": "4p 01 0o 00", "anx.osc": "4p 02 0o 00",
    "anx.filtsw": "4p 03 0f 00", "anx.filt": "4p 04 0f 00", "anx.fold": "4p 05 00 00",
}

# Effect types are stored as the two 7-bit bytes kept as two 8-bit bytes ((MSB << 8) | LSB);
# every other 2-byte parameter is the 14-bit value.
PAIRS = {"Reverb Type", "Variation Type", "VCM Rotary Speaker Type", "Master Effect Type",
         "Insertion-A Type", "Insertion-B Type"}


def block_size(name):
    """Bytes of a block as stored (names with their extra NUL)."""
    t = LAYOUT[BLOCKS[name]]
    return t["size"] + 1 if t.get("string") else t["size"]


def params(name):
    """[(key, offset, size, default)] of a block; a default may be a list, one per instance."""
    return [tuple(p) for p in LAYOUT[BLOCKS[name]].get("params", [])]


class FormatError(ValueError):
    pass


class _Reader:
    def __init__(self, data):
        self.d, self.i = data, 0

    def u32(self):
        if self.i + 4 > len(self.d):
            raise FormatError(f"file ends at 0x{self.i:x}")
        v = struct.unpack_from(">I", self.d, self.i)[0]
        self.i += 4
        return v

    def u8(self):
        if self.i >= len(self.d):
            raise FormatError(f"file ends at 0x{self.i:x}")
        self.i += 1
        return self.d[self.i - 1]

    def block(self, name):
        at, n = self.i, self.u32()
        if n != block_size(name):
            raise FormatError(f"{name}: expected {block_size(name)} bytes, found {n} at 0x{at:x}")
        if self.i + n > len(self.d):
            raise FormatError(f"{name}: file ends inside the block at 0x{at:x}")
        b = bytes(self.d[self.i:self.i + n])
        self.i += n
        return b

    def array(self, fn, count=None, name="", limit=4096):
        at, n = self.i, self.u32()
        if (count is not None and n != count) or n > limit:
            raise FormatError(f"{name}: unexpected count {n} at 0x{at:x}")
        return [fn() for _ in range(n)]


def _lane(r, prefix):
    return {"l1": r.block(prefix + ".lane1"), "l2": r.block(prefix + ".lane2"),
            "seq": r.array(lambda: r.block(prefix + ".laneseq"), 8, "lane sequence")}


def _common(r):
    c = {k: r.block("common." + k) for k in ("name", "c1", "c2", "ctrl")}
    c["ins"] = [r.block("common.ins.0"), r.block("common.ins.1")] if r.u32() == 2 else _bad(r, "common insertion")
    for k in ("arp", "reverb", "variation", "rotary", "meq", "mfx", "msq", "superknob", "ad", "usb", "sklane"):
        c[k] = r.block("common." + k)
    c["skseq"] = r.array(lambda: r.block("common.skseq"), 8, "super knob sequence")
    c["scenes"] = r.array(lambda: {"s1": r.block("common.scene1"), "s2": r.block("common.scene2")}, 8, "scenes")
    c["knobnames"] = r.array(lambda: r.block("common.knobname"), 8, "knob names")
    c["ctrlbox"] = r.array(lambda: r.block("common.ctrlbox"), 32, "controller boxes")
    c["lanes"] = r.array(lambda: _lane(r, "common"), 4, "lanes")
    return c


def _bad(r, what):
    raise FormatError(f"{what}: unexpected count at 0x{r.i - 4:x}")


def _part(r):
    p = {"hdr": r.u32(), "engine": r.u8()}
    for k in ("name", "p1", "p2", "p3"):
        p[k] = r.block("part." + k)
    p["ins"] = [r.block("part.ins.0"), r.block("part.ins.1")] if r.u32() == 2 else _bad(r, "part insertion")
    for k in ("arp", "lfo", "zone", "keyctrl"):
        p[k] = r.block("part." + k)
    p["scenes"] = r.array(lambda: r.block("part.scene"), 8, "part scenes")
    p["knobnames"] = r.array(lambda: r.block("part.knobname"), 8, "part knob names")
    p["ctrlbox"] = r.array(lambda: r.block("part.ctrlbox"), None, "part controller boxes", 64)
    p["lanes"] = r.array(lambda: _lane(r, "part"), 4, "part lanes")
    return p


def _engine(r, p):
    e = p["engine"]
    if e == 0:
        p["elements"] = r.array(lambda: {k: r.block("el." + k) for k in ("e1", "osc", "amp", "pitch", "filter")},
                                None, "elements", 128)
    elif e == 1:
        p["keys"] = r.array(lambda: r.block("drum.key"), 73, "drum keys")
    elif e == 2:
        p["fmx"] = {"common": r.block("fmx.common"), "filter": r.block("fmx.filter"),
                    "op": r.array(lambda: {"sw": r.block("fmx.opsw"), "op": r.block("fmx.op")}, 8, "operators")}
    elif e == 3:
        p["anx"] = {"common": r.block("anx.common"),
                    "osc": r.array(lambda: {"sw": r.block("anx.oscsw"), "osc": r.block("anx.osc")}, 3, "oscillators"),
                    "filt": r.array(lambda: {"sw": r.block("anx.filtsw"), "filt": r.block("anx.filt")}, 2, "filters"),
                    "fold": r.block("anx.fold")}
    elif e != 255:
        raise FormatError(f"unknown engine {e}")


def read(data):
    """Bytes of a .pfm file -> tree of raw blocks. Raises FormatError on anything unexpected."""
    r = _Reader(data)
    perf = {"common": _common(r)}
    perf["parts"] = r.array(lambda: _part(r), None, "parts", 16)
    for p in perf["parts"]:
        _engine(r, p)
    if r.i != len(data):
        raise FormatError(f"{len(data) - r.i} bytes after the last part's engine data")
    return perf


def _blk(b):
    return struct.pack(">I", len(b)) + b


def _arr(items, fn):
    return struct.pack(">I", len(items)) + b"".join(fn(x) for x in items)


def _wlane(l):
    return _blk(l["l1"]) + _blk(l["l2"]) + _arr(l["seq"], _blk)


def write(perf):
    """Tree of raw blocks -> .pfm bytes (the inverse of read)."""
    c = perf["common"]
    out = b"".join(_blk(c[k]) for k in ("name", "c1", "c2", "ctrl")) + _arr(c["ins"], _blk)
    out += b"".join(_blk(c[k]) for k in ("arp", "reverb", "variation", "rotary", "meq", "mfx", "msq",
                                         "superknob", "ad", "usb", "sklane"))
    out += _arr(c["skseq"], _blk) + _arr(c["scenes"], lambda s: _blk(s["s1"]) + _blk(s["s2"]))
    out += _arr(c["knobnames"], _blk) + _arr(c["ctrlbox"], _blk) + _arr(c["lanes"], _wlane)

    def part(p):
        b = struct.pack(">IB", p["hdr"], p["engine"]) + b"".join(_blk(p[k]) for k in ("name", "p1", "p2", "p3"))
        b += _arr(p["ins"], _blk) + b"".join(_blk(p[k]) for k in ("arp", "lfo", "zone", "keyctrl"))
        return b + _arr(p["scenes"], _blk) + _arr(p["knobnames"], _blk) + _arr(p["ctrlbox"], _blk) + _arr(p["lanes"], _wlane)

    out += _arr(perf["parts"], part)
    for p in perf["parts"]:
        if "elements" in p:
            out += _arr(p["elements"], lambda e: b"".join(_blk(e[k]) for k in ("e1", "osc", "amp", "pitch", "filter")))
        elif "keys" in p:
            out += _arr(p["keys"], _blk)
        elif "fmx" in p:
            f = p["fmx"]
            out += _blk(f["common"]) + _blk(f["filter"]) + _arr(f["op"], lambda o: _blk(o["sw"]) + _blk(o["op"]))
        elif "anx" in p:
            a = p["anx"]
            out += _blk(a["common"]) + _arr(a["osc"], lambda o: _blk(o["sw"]) + _blk(o["osc"]))
            out += _arr(a["filt"], lambda o: _blk(o["sw"]) + _blk(o["filt"])) + _blk(a["fold"])
    return out


def decode(data, name):
    """Raw block bytes -> {key: value}; a name block -> its text."""
    t = LAYOUT[BLOCKS[name]]
    if t.get("string"):
        return data.split(b"\0")[0].decode("latin-1").rstrip()
    out = {}
    for key, off, size, _ in t["params"]:
        if size == 1:
            out[key] = data[off]
        else:
            raw = struct.unpack_from("<H", data, off)[0]
            out[key] = ((raw >> 8) << 7) | (raw & 0x7F) if key in PAIRS else raw
    return out


def encode(values, name, template=None):
    """{key: value} -> raw block bytes; keys left out keep the template's (or the default) value."""
    t = LAYOUT[BLOCKS[name]]
    if t.get("string"):
        return values.encode("latin-1")[:t["size"]].ljust(t["size"]) + b"\0"
    buf = bytearray(template) if template is not None else bytearray(default_block(name))
    for key, off, size, _ in t["params"]:
        if key not in values:
            continue
        v = int(values[key])
        if size == 1:
            buf[off] = v & 0xFF
        else:
            if key in PAIRS:
                v = ((v >> 7) << 8) | (v & 0x7F)
            struct.pack_into("<H", buf, off, v & 0xFFFF)
    return bytes(buf)


def _default(d, instance):
    # A list holds one default per instance (element, oscillator, filter); the last is the rest's.
    return d[min(instance, len(d) - 1)] if isinstance(d, list) else d


def default_block(name, instance=0):
    """A block holding every parameter's documented default (`instance`: 0-based element,
    oscillator or filter number)."""
    t = LAYOUT[BLOCKS[name]]
    if t.get("string"):
        return encode("", name)
    buf = bytearray(t["size"])
    for key, off, size, d in t["params"]:
        d = _default(d, instance)
        if size == 1:
            buf[off] = d & 0xFF
        else:
            struct.pack_into("<H", buf, off, (((d >> 7) << 8) | (d & 0x7F)) if key in PAIRS else d)
    return bytes(buf)


def defaults(name, instance=0):
    return {key: _default(d, instance) for key, _, _, d in params(name)}
