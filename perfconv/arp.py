"""Arpeggios: the instrument's `.arp` files -> Oscairn phrases, and a Part's arpeggio settings ->
the Oscairn Arpeggiator's state.

Phrases are `oscairn-phrase 1` text (the arpeggiator's `doc/phrase-format.md`,
`oscairn/arpeggiator`). The plugin is `org.oscairn.arpeggiator`; its state is text, its parameter
IDs fixed (`src/plugin.cpp` there).

Files (macOS), read where the instrument's software installed them:

* factory: `<plugin bundle>/Contents/Resources/contents/arpeggio/NNNNNN-Arpeggio.arp`, NNNNNN the
  preset number in hex;
* user and library: `/Library/Yamaha/Expanded Softsynth Plugin for MONTAGE M/contents/current/
  arpeggio/BBNNNN-Arpeggio.arp`: BB the bank in hex (1 user, n + 1 for Library n), NNNN the
  arpeggio's index in its bank from 0;
* `arpeggio.cfg` beside each folder: "PChd", u32 version, u32 count, then records "Entr" + u32
  length + (u32 file number, 15 bytes, "<category>:<name>" NUL). All integers big-endian.

`Arp n Number` (with `Arp n Number Extra`), per the Data List's Arpeggio Number Table: 0 off,
1-10922 preset, 12032-12287 user, 12288 + 256 (n - 1) + index Library n (1-16, Library 16 ending
at 16382), and 16383 with Extra 1-2048 for Library 17-24 (Extra 0 is Library 16's last).

A `.arp` file is a list of chunks, each a 4-byte type, a u32 length and its bytes:

* `PHhd`: u16 at 4, ticks per quarter note.
* `ATrk`, `ATr2`: one track: a u32 length, a configuration block, then events.
* `ARPa`: u32 name length, the name, one byte, then (from there) u32 loop length in ticks at 11,
  meter numerator at 17, the denominator as a power of two at 18, 3 at 24 when the phrase has
  accent tracks, the random-SFX range count at 25 and 12-byte ranges from 26 (key low, key high,
  velocity low, velocity high, u32 gate, u32 unused).
* others (`TRKa`, `PHRa`, ...) hold nothing a phrase needs.

The configuration block: 0 accent track flag, 1 note list (0 held keys, 1 template then the held
keys but the first, other values template then held keys), 2-3 held-count range (a maximum of
128 or more: no maximum), 4 selection mode (below), 5 lift position (255: none), 6-7 a key-count
remapping (255 at 7: unused), 8-9 chord-filter root mask, 10-14 chord-filter type mask, then the
style chord: root and type; in `ATr2` the source-pitch range (low, high) and three 7-byte rules
(low, middle, high range) and one unused byte, in `ATrk` one rule for all three; then the template key, the template
note count, two bytes per note (key, 1 when it follows the chord), the randomize count and eight
bytes per randomize window (key low/high, velocity low/high, then signed key and velocity offset
ranges).

Selection modes 0-26: index, index-last, index-first, bounce, bounce2, cycle; then up, down,
updown, updown2 and random over 1-4 octaves each; 26 style. Higher modes play nothing.

Events are MIDI-like: a variable-length delta, a status byte (running status applies), data:

* `91`: a position note: position (low 4 bits; bits 4-6 the octave, 0-3 up, 4-7 down from -4),
  velocity, a flag byte, a variable-length gate (a negative 32-bit gate is one tick); on style
  tracks the position byte is the source pitch;
* `B0`, `E0`, `D0`: controller, pitch bend, channel pressure on the part's channel;
* `FF`: meta (`2F` ends the track); `F0`, `F7`: SysEx;
* `99` (6 bytes then a gate) and `C1` (3 bytes then a gate): literal notes of recorded user
  arpeggios, not converted;
* `B1`, `B2`, `D8`, `E8` (4 data bytes), `A8`, `B8`, `BB`, `BC` (5), `B9`, `BA` (6): records with
  no phrase equivalent, skipped and reported.
"""
import os
import struct

from . import oscairn, pfm

PLUGIN_ID = "org.oscairn.arpeggiator"
PLUGIN_FILE = "oscairn-arpeggiator.clap"

FACTORY = ("/Library/Audio/Plug-Ins/Components/Expanded Softsynth Plugin for MONTAGE M.component"
           "/Contents/Resources/contents/arpeggio")
USER = "/Library/Yamaha/Expanded Softsynth Plugin for MONTAGE M/contents/current/arpeggio"

RULES = ["index", "index-last", "index-first", "bounce", "bounce2", "cycle"]
WALKERS = ["up", "down", "updown", "updown2", "random"]
OCTAVE_SHIFT = [0, 1, 2, 3, -4, -3, -2, -1]
DATA_BYTES = {0x80: 2, 0x90: 2, 0xA0: 2, 0xB0: 2, 0xE0: 2, 0xC0: 1, 0xD0: 1}
SKIPPED = {0xB1: 4, 0xB2: 4, 0xD8: 4, 0xE8: 4, 0xA8: 5, 0xB8: 5, 0xBB: 5, 0xBC: 5, 0xB9: 6, 0xBA: 6}


class FormatError(ValueError):
    pass


def selection(mode):
    """(rule, walker octaves) of a selection mode, or None for a mode that plays nothing."""
    if mode < 6:
        return RULES[mode], 1
    if mode < 26:
        return WALKERS[(mode - 6) // 4], (mode - 6) % 4 + 1
    return ("style", 1) if mode == 26 else None


# --- Arpeggio numbers ---------------------------------------------------------------------

USER_FIRST, LIBRARY_FIRST, LIBRARY_EXTRA = 12032, 12288, 16383
PRESET_LAST = 10922


def locate(number, extra=0):
    """Where an `Arp n Number` lives: ("preset", file number), ("user", file number) for user
    and library arpeggios (the BBNNNN of the file name), or None (off or unknown)."""
    if 1 <= number <= PRESET_LAST:
        return "preset", number
    if USER_FIRST <= number < LIBRARY_FIRST:
        return "user", 1 << 16 | number - USER_FIRST
    if LIBRARY_FIRST <= number < LIBRARY_EXTRA:
        k = number - LIBRARY_FIRST
        return "user", (k // 256 + 2) << 16 | k % 256
    if number == LIBRARY_EXTRA:
        if extra == 0:
            return "user", 17 << 16 | 255  # Library 16's last
        if 1 <= extra <= 2048:
            return "user", (17 + (extra - 1) // 256 + 1) << 16 | (extra - 1) % 256
    return None


def file_name(file_number):
    return "%06X-Arpeggio.arp" % file_number


def read_index(path):
    """arpeggio.cfg -> {file number: (category, name)}."""
    with open(path, "rb") as f:
        b = f.read()
    if b[:4] != b"PChd":
        raise FormatError(f"{path}: not an index")
    out = {}
    for kind, d in chunks(b[12:]):
        if kind != b"Entr" or len(d) < 20:
            continue
        cat, _, name = d[19:].split(b"\0")[0].decode("latin1").partition(":")
        out[int.from_bytes(d[:4], "big")] = (cat, name)
    return out


# --- .arp files ---------------------------------------------------------------------------

def chunks(b):
    i = 0
    while i + 8 <= len(b):
        n = struct.unpack_from(">I", b, i + 4)[0]
        if i + 8 + n > len(b):
            raise FormatError(f"chunk at 0x{i:x} runs past the end")
        yield b[i:i + 4], b[i + 8:i + 8 + n]
        i += 8 + n


def _vlq(b, i):
    v = 0
    while True:
        if i >= len(b):
            raise FormatError("event data ends inside a number")
        c = b[i]
        i += 1
        v = v << 7 | c & 0x7F
        if not c & 0x80:
            return v, i


def _config(c, v2):
    f = {"accent": c[0], "keys": c[1], "min": c[2], "max": c[3], "mode": c[4], "lift": c[5],
         "count_rule": c[6], "count": c[7], "roots": c[8] << 8 | c[9], "types": int.from_bytes(c[10:15], "big"),
         "root": c[15], "type": c[16]}
    if v2:
        f["range"] = (c[17], c[18])
        f["rules"] = [tuple(c[19 + 7 * k:26 + 7 * k]) for k in range(3)]
        p = 41
    else:
        f["range"] = (0, 127)
        f["rules"] = [tuple(c[17:24])] * 3
        p = 24
    f["key"], n = c[p], c[p + 1]
    p += 2
    f["template"] = [(c[p + 2 * k], c[p + 2 * k + 1]) for k in range(n)]
    p += 2 * n
    m = c[p]
    p += 1
    f["randomize"] = [tuple(c[p + 8 * k:p + 8 * k + 8]) for k in range(m)]
    p += 8 * m
    if p != len(c):
        raise FormatError(f"track configuration has {len(c) - p} bytes left over")
    return f


def _events(e, problems):
    """[(tick, kind, ...)]: ("note", position byte, velocity, gate), ("cc", number, value),
    ("bend", value), ("pressure", value)."""
    i, t, status, out = 0, 0, None, []
    while i < len(e):
        d, i = _vlq(e, i)
        t += d
        if e[i] & 0x80:
            status = e[i]
            i += 1
        if status is None:
            raise FormatError("event without a status")
        s = status
        if s == 0xFF:
            n, j = _vlq(e, i + 1)
            if e[i] == 0x2F:
                break
            i = j + n
        elif s in (0xF0, 0xF7):
            n, i = _vlq(e, i)
            i += n
            problems.add("SysEx event skipped")
        elif s == 0x91:
            pos, vel, flag = e[i:i + 3]
            gate, i = _vlq(e, i + 3)
            out.append((t, "note", pos, vel, gate))
            if flag:
                problems.add(f"note flag byte {flag} ignored")
        elif s in (0x99, 0xC1):
            _, i = _vlq(e, i + (6 if s == 0x99 else 3))
            problems.add(f"recorded-note event {s:02X} not converted")
        elif s in SKIPPED:
            i += SKIPPED[s]
            problems.add(f"event {s:02X} skipped")
        elif s & 0x0F == 0 and s & 0xF0 in DATA_BYTES:
            data = e[i:i + DATA_BYTES[s & 0xF0]]
            i += len(data)
            k = s & 0xF0
            if k == 0xB0:
                out.append((t, "cc", data[0], data[1]))
            elif k == 0xE0:
                out.append((t, "bend", (data[0] | data[1] << 7) - 8192))
            elif k == 0xD0:
                out.append((t, "pressure", data[0]))
            else:
                problems.add(f"event {s:02X} not converted")
        else:
            raise FormatError(f"unknown status {s:02X}")
    return out


def read(data):
    """A .arp file -> {name, ppq, length, meter, accent, sfx, tracks: [(config, events)],
    problems}."""
    problems, tracks, other = set(), [], {}
    for kind, d in chunks(data):
        if kind in (b"ATrk", b"ATr2"):
            n = struct.unpack_from(">I", d)[0]
            tracks.append((_config(d[4:4 + n], kind == b"ATr2"), _events(d[4 + n:], problems)))
        else:
            other[kind] = d
    if b"ARPa" not in other or b"PHhd" not in other:
        raise FormatError("no header")
    a = other[b"ARPa"]
    n = struct.unpack_from(">I", a)[0]
    name = a[4:4 + n].decode("latin1")
    r = a[4 + n + 1:]
    if len(r) < 26:
        raise FormatError("header too short")
    sfx = []
    for k in range(r[25] if len(r) >= 38 else 0):
        q = r[26 + 12 * k:38 + 12 * k]
        if len(q) < 12:
            raise FormatError("random-SFX range runs past the header")
        sfx.append((q[0], q[1], q[2], q[3], int.from_bytes(q[4:8], "big"), int.from_bytes(q[8:12], "big")))
    return {"name": name, "ppq": struct.unpack_from(">H", other[b"PHhd"], 4)[0],
            "length": int.from_bytes(r[11:15], "big"), "meter": (r[17], 1 << r[18]), "accent": r[24] == 3,
            "sfx": sfx, "tracks": tracks, "problems": problems}


def phrase(arp):
    """An arpeggio from `read` -> (phrase text, [problems]). Style tracks are marked approximate:
    the plugin's transposition follows the chord by its own rules."""
    problems = set(arp["problems"])
    length = arp["length"]
    lines = ["oscairn-phrase 1", 'name "%s"' % arp["name"].replace('"', "'").strip(), "ppq %d" % arp["ppq"],
             "length %d" % length, "meter %d %d" % arp["meter"]]
    for s in arp["sfx"]:
        lines.append("sfx %d %d %d %d %d" % (s[0], s[1], s[2], s[3], max(1, s[4])))
        if s[5]:
            problems.add(f"random-SFX second value {s[5]} ignored")
    for f, events in arp["tracks"]:
        sel = selection(f["mode"])
        if sel is None:
            problems.add(f"track mode {f['mode']} plays nothing; left out")
            continue
        rule, octaves = sel
        lines += ["track", "  select " + rule]
        if f["keys"]:
            lines.append("  keys " + ("template+upper" if f["keys"] == 1 else "template+held"))
        if f["accent"]:
            lines.append("  accent")
        lo, hi = max(1, f["min"]), f["max"]
        if lo != 1 or hi < 128:
            lines.append("  held %d %s" % (lo, "any" if hi >= 128 else max(1, hi)))
        if octaves != 1:
            lines.append("  octaves %d" % octaves)
        if f["lift"] != 255:
            lines.append("  lift %d" % min(15, f["lift"]))
        if f["count_rule"] or f["count"] != 255:
            problems.add(f"key-count rule {f['count_rule']}/{f['count']} not converted")
        if f["template"]:
            lines.append("  template %d " % f["key"] +
                         " ".join("%s%d" % ("c" if follow else "a", key) for key, follow in f["template"]))
        for w in f["randomize"]:
            offsets = [max(-64, min(63, x - 256 if x > 127 else x)) for x in w[4:]]
            lines.append("  randomize %d %d %d %d %d %d %d %d" % (*w[:4], *offsets))
        if f["roots"] != 0xFFF or f["types"] != 0x7FFFFFFFF:
            lines.append("  chords 0x%03x 0x%09x" % (f["roots"] & 0xFFF, f["types"] & 0x7FFFFFFFF))
        if rule == "style":
            problems.add("style track: transposition approximated")
            lines.append("  style %d %d" % (f["root"] % 12, min(34, f["type"])))
            if f["range"] != (0, 127):
                lines.append("  style-range %d %d" % f["range"])
            for which, r in zip(("low", "mid", "high"), f["rules"]):
                lines.append("  rule %s %d %d %d %d %d %d %d" % (which, min(2, r[0]), min(10, r[1]), 1 if r[2] else 0,
                                                              min(11, r[3]), r[4], r[5], min(4, r[6])))
        for ev in sorted(events, key=lambda e: e[0]):
            t = ev[0]
            if t >= length:
                continue
            if ev[1] == "note":
                _, _, pos, vel, gate = ev
                if vel < 1:
                    continue
                if rule == "style":
                    source = "k%d" % pos
                else:
                    o = OCTAVE_SHIFT[pos >> 4 & 7]
                    source = "p%d%s" % (pos & 15, "%+d" % o if o else "")
                if gate >= 1 << 31:
                    problems.add("negative gate played as one tick")
                    gate = 1
                lines.append("  note %d %s v%d g%d" % (t, source, vel, max(1, min(gate, (1 << 28) - 1))))
            elif ev[1] == "cc":
                lines.append("  cc %d %d %d" % (t, ev[2], ev[3]))
            elif ev[1] == "bend":
                lines.append("  bend %d %d" % (t, ev[2]))
            else:
                lines.append("  pressure %d %d" % (t, ev[2]))
        lines.append("end")
    return "\n".join(lines) + "\n", sorted(problems)


class Library:
    """The arpeggios on this machine: phrase text by arpeggio number, converted once each."""

    def __init__(self, factory=FACTORY, user=USER):
        self.folders = {"preset": factory, "user": user}
        self.names = {}
        for kind, folder in self.folders.items():
            cfg = os.path.join(os.path.dirname(folder), "arpeggio.cfg") if folder else None
            try:
                self.names[kind] = read_index(cfg) if cfg and os.path.isfile(cfg) else {}
            except (OSError, FormatError):
                self.names[kind] = {}
        self.cache = {}

    def get(self, number, extra=0):
        """(name, phrase text, [problems]) or (None, None, [why]) when there is none to play."""
        where = locate(number, extra)
        if where is None:
            return None, None, [f"arpeggio number {number} (extra {extra}) is not a preset, user or library number"]
        if where not in self.cache:
            kind, n = where
            path = os.path.join(self.folders[kind] or "", file_name(n))
            try:
                with open(path, "rb") as f:
                    a = read(f.read())
                text, problems = phrase(a)
                name = self.names[kind].get(n, (None, None))[1] or a["name"].strip()
                self.cache[where] = (name, text, problems)
            except FileNotFoundError:
                self.cache[where] = (None, None, [f"{kind} arpeggio {number}: {file_name(n)} is not on this machine"])
            except (OSError, ValueError, IndexError, struct.error) as e:  # FormatError is a ValueError
                self.cache[where] = (None, None, [f"{kind} arpeggio {number}: unreadable ({e})"])
        return self.cache[where]


# --- The plugin's state ------------------------------------------------------------------

# Parameter IDs of org.oscairn.arpeggiator (fixed; src/plugin.cpp there).
PARAMS = {name: i + 1 for i, name in enumerate((
    "Switch", "Hold", "Key Mode", "Velocity Mode", "Trigger", "Loop", "Play Only", "Unit Multiply",
    "Quantize Value", "Quantize Strength", "Swing", "Velocity Rate", "Gate Rate", "Octave Range", "Output Octave",
    "Note Low", "Note High", "Velocity Low", "Velocity High", "Change Timing", "Accent Threshold",
    "Accent Quantize", "Random SFX", "SFX Velocity Offset", "SFX Key Velocity", "Fixed SD/BD", "Sync Quantize",
    "Slot"))}
SLOT_VELOCITY, SLOT_GATE = 29, 37


def state(values, slots):
    """The plugin's state text: {parameter ID: value} and {slot 0-7: phrase text}. Each phrase is
    also named as the library asset it is a copy of (`asset` line), which the plugin resolves on
    load and falls back from to the embedded text when it is missing."""
    out = "oscairn-arpeggiator 1\n" + "".join("param %d %d\n" % (k, v) for k, v in sorted(values.items()))
    for s, (name, text) in sorted(slots.items()):
        ref, _ = phrase_asset(s, name, text)
        b = text.encode()
        out += "asset %d %s %s %s\n" % (s, ref["library"], ref["sha256"], ref["path"])
        out += "slot %d %d\n" % (s, len(b)) + text + "\n"
    return out


def phrase_asset(slot, name, text):
    """A phrase as an archive asset: (reference, path in the archive)."""
    file_name = (oscairn._UNSAFE.sub("_", name or "").strip()[:80] or f"Arp {slot + 1}") + ".ophr"
    return oscairn.asset(file_name, text.encode())


def has_arpeggio(arp_block):
    return any(arp_block.peek(f"Arp {n} Number") for n in range(1, 9))


def can_sound(part_switch, master, scenes):
    """Whether a part's arpeggio can sound as stored: its Part Arp Switch and the Common master switch are on, or a
    Scene that memorizes the arpeggio switches it on (scenes.py sets the part's switch to its own and the scene's
    master switch). `scenes`: the performance's raw scene blocks (common.c["scenes"])."""
    if not part_switch:
        return False
    if master:
        return True
    for s in scenes:
        b = pfm.decode(s["s1"], "common.scene1")
        if b["Scene Arpeggio Memorize Switch"] and b["Scene Arpeggio Master Switch"]:
            return True
    return False


def common_settings(c1, c2, carp):
    """The Performance-level values each part folds in (read from the Common blocks once)."""
    return {"master": c1["Arpeggio Master Switch"], "swing": c2["Swing Offset"] - 128, "unit": c2["Unit Multiply"],
            "select": carp["Arpeggio Select"], "sync": carp["Arpeggio Synchro Quantize Value"],
            "strength": carp["Arpeggio Quantize Strength Offset"] - 128,
            "gate": carp["Arpeggio Gate Time Rate Offset"] - 128,
            "velocity": carp["Arpeggio Velocity Rate Offset"] - 128,
            "octave": carp["Arpeggio Octave Range Offset"] - 64,
            "shift": carp["Arpeggio Output Octave Shift Offset"] - 64}


def convert(pb, perf, sec, library, add, approximated, dropped, drum=False):
    """A Part's arpeggio (blocks `pb`, Common values `perf`) -> (state text, [(slot, name, phrase
    text)]). `add(sec, status, block, param, note, value)` reports. `drum`: a Drum Part, the only kind
    Fixed SD/BD acts on (measured: on an FM-X Part it changes nothing)."""
    a, p1, p2 = pb["arp"], pb["p1"], pb["p2"]

    def summed(name, value, offset, lo, hi, what):
        v = value + offset
        if not lo <= v <= hi:
            add(sec, approximated, "part.arp", name, f"{what} sums to {v}, beyond {lo}..{hi}; limited", v)
        return max(lo, min(hi, v))

    switch = p1["Part Arp Switch"]
    if switch and not perf["master"]:
        add(sec, approximated, "common.c1", "Arpeggio Master Switch",
            "off: folded into the part's arpeggio Switch (no Performance-level switch yet)", 0)
    unit = a["Arp Unit Multiply"]
    v = {"Switch": int(bool(switch and perf["master"])), "Hold": a["Arp Hold"], "Key Mode": a["Arp Key Mode"],
         "Velocity Mode": a["Arp Velocity Mode"], "Trigger": a["Arp Trigger Mode"], "Loop": p1["Arp Loop"],
         "Play Only": p1["Arp Play Only"], "Unit Multiply": perf["unit"] if unit == 10 else unit,
         "Quantize Value": max(0, min(6, a["Arp Quantize Value"] - 1)),
         "Quantize Strength": summed("Arp Quantize Strength", a["Arp Quantize Strength"], perf["strength"], 0, 100,
                                     "with the Common offset it"),
         "Swing": summed("Swing", p2["Swing"] - 128, perf["swing"], -120, 120, "with the Common Swing Offset it"),
         "Velocity Rate": summed("Arp Velocity Rate", a["Arp Velocity Rate"], perf["velocity"], 0, 200,
                                 "with the Common offset it"),
         "Gate Rate": summed("Arp Gate Time Rate", a["Arp Gate Time Rate"], perf["gate"], 0, 200,
                             "with the Common offset it"),
         "Octave Range": summed("Arp Octave Range", a["Arp Octave Range"] - 64, perf["octave"], -3, 3,
                                "with the Common offset it"),
         "Output Octave": summed("Arp Output Octave Shift", a["Arp Output Octave Shift"] - 64, perf["shift"], -10, 10,
                                 "with the Common offset it"),
         "Note Low": a["Arp Note Limit Low"], "Note High": a["Arp Note Limit High"],
         "Velocity Low": a["Arp Velocity Limit Low"], "Velocity High": a["Arp Velocity Limit High"],
         "Change Timing": a["Arp Change Timing"], "Accent Threshold": a["Arp Accent Velocity Threshold"],
         "Accent Quantize": p1["Arp Accent Start Quantize"], "Random SFX": p1["Arp Random SFX"],
         "SFX Velocity Offset": a["Arp Random SFX Velocity Offset"] - 64,
         "SFX Key Velocity": p1["Arp Random SFX Key On Control"], "Fixed SD/BD": p1["Arp Fixed SD/BD"] if drum else 0,
         "Sync Quantize": perf["sync"], "Slot": max(0, min(7, perf["select"]))}
    if p1["Arp Fixed SD/BD"] and not drum:
        add(sec, dropped, "part.p1", "Arp Fixed SD/BD", "acts only on Drum Parts (measured); off here", 1)
    values = {PARAMS[k]: x for k, x in v.items()}
    slots, phrases = {}, []
    for n in range(1, 9):
        values[SLOT_VELOCITY + n - 1] = a[f"Arp {n} Velocity Rate Offset"] - 128
        values[SLOT_GATE + n - 1] = a[f"Arp {n} Gate Time Rate Offset"] - 128
        number, extra = a[f"Arp {n} Number"], a[f"Arp {n} Number Extra"]
        if not number:
            continue
        name, text, problems = library.get(number, extra)
        if text is None:
            add(sec, dropped, "part.arp", f"Arp {n} Number", "; ".join(problems), number)
            continue
        slots[n - 1] = (name, text)
        phrases.append((n - 1, name, text))
        for why in problems:
            add(sec, approximated if why.startswith("style") else dropped, "part.arp", f"Arp {n} Number",
                f"{name}: {why}", number)
    return state(values, slots), phrases
