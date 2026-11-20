"""FM-X Part -> Octet (org.oscairn.fm-dexed) Extended sound.

Mapping: Octet's plan, section 6 ("FM-X Part conversion") and the decisions in section 11
(oscairn/dexed, branch oscairn, docs/oscairn-plan.md). The Extended profile uses the
documented ranges, so most values only lose their storage offset. Parameter IDs are Octet's
fixed IDs (source/oscairn/Parameters.cpp).
"""
from .report import APPROXIMATED, Block, DROPPED, add

# Octet was org.oscairn.fm up to 0.5.4 and is retired: that id is now Oscairn FM's (fm2), so this path writes its own.
PLUGIN_ID = "org.oscairn.fm-dexed"
PROFILE, EXTENDED = 5, 1

# Filter Type: the stored values skip 9, 18 and 20; Octet numbers the 19 types 0-18 in the
# documented order (plan, section 11, decision 15).
FILTER_TYPES = {v: i for i, v in enumerate([0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15, 16, 17, 19, 21])}

# Part LFO destinations: Octet's list Off, Pan, LFO 2 Speed, Filter Cutoff, Filter Resonance,
# Feedback, Operator Frequency, Operator Wave, Operator Detune, Operator Level is the order of
# the stored destinations 70-78 (decision 30). Other destinations (insertion effects) are dropped.
def lfo_destination(raw):
    return raw - 69 if 70 <= raw <= 78 else None


# (block key, Octet ID, storage offset) for values that map one to one: Octet value = stored
# value - offset. Two-byte values are 7-bit byte pairs, so a centre printed "01 00" is 128 and
# "00 40" is 64 (plan, section 11, seventh session). Algorithm numbers are stored 0-87.
COMMON = [
    ("Random Pan Depth", 52, 0), ("Alternate Pan Depth", 53, 64), ("Scaling Pan Depth", 54, 64),
    ("Key On Delay Time Length", 58, 0), ("Key On Delay Tempo Sync Switch", 59, 0),
    ("Key On Delay Note Length", 96, 5), ("Pitch Velocity Sensitivity", 51, 64),
    ("Random Pitch Depth", 55, 0), ("Pitch Key Follow Sensitivity", 56, 0),
    ("Pitch Key Follow Sensitivity Center Note", 57, 0),
    ("PEG Initial Level", 28, 50), ("PEG Attack Level", 29, 50), ("PEG Decay 1 Level", 30, 50),
    ("PEG Decay 2 Level", 31, 50), ("PEG Release Level", 32, 50),
    ("PEG Attack Time", 33, 0), ("PEG Decay 1 Time", 34, 0), ("PEG Decay 2 Time", 35, 0),
    ("PEG Release Time", 36, 0), ("PEG Depth Velocity Sensitivity", 38, 0), ("PEG Depth", 37, 0),
    ("PEG Time Key Follow Sensitivity", 39, 0),
    ("2nd LFO Wave", 42, 0), ("2nd LFO Speed", 43, 0), ("2nd LFO Phase", 44, 0),
    ("2nd LFO Delay Time", 45, 0), ("2nd LFO Key On Reset", 46, 0),
    ("2nd LFO Pitch Modulation Depth", 47, 0), ("2nd LFO Amplitude Modulation Depth", 48, 0),
    ("2nd LFO Filter Modulation Depth", 95, 0), ("Algorithm Number", 40, -1), ("Feedback Level", 41, 0),
    ("LFO Speed Range", 49, 0), ("LFO Extended Speed", 50, 0),
    ("FM Depth", 246, 128), ("FM Harmonics", 247, 128), ("FM Attack", 248, 128), ("FM Decay", 249, 128),
    ("FM Sustain", 250, 128), ("FM Release", 251, 128), ("FM Texture", 252, 128),
]
FILTER = [
    ("Filter Cutoff Frequency", 61, 0), ("Filter Cutoff Velocity Sensitivity", 62, 64),
    ("Filter Resonance/ Width", 63, 0), ("Filter Resonance Velocity Sensitivity", 64, 64),
    ("HPF Cutoff Frequency", 65, 0), ("Distance", 66, 128), ("Filter Gain", 67, 0),
    ("FEG Hold Time", 68, 0), ("FEG Attack Time", 69, 0), ("FEG Decay 1 Time", 70, 0),
    ("FEG Decay 2 Time", 71, 0), ("FEG Release Time", 72, 0),
    ("FEG Hold Level", 73, 128), ("FEG Attack Level", 74, 128), ("FEG Decay 1 Level", 75, 128),
    ("FEG Decay 2 Level", 76, 128), ("FEG Release Level", 77, 128), ("FEG Depth", 78, 64),
    ("FEG Time Velocity Sensitivity Segment", 79, 0), ("FEG Time Velocity Sensitivity", 80, 64),
    ("FEG Depth Velocity Sensitivity", 81, 64), ("FEG Depth Velocity Sensitivity Curve", 82, 0),
    ("FEG Time Key Follow Sensitivity", 83, 64), ("FEG Time Key Follow Sensitivity Center Note", 84, 0),
    ("Filter Cutoff Key Follow Sensitivity", 85, 64),
    ("Filter Cutoff Scaling Break Point 1", 86, 0), ("Filter Cutoff Scaling Break Point 2", 87, 0),
    ("Filter Cutoff Scaling Break Point 3", 88, 0), ("Filter Cutoff Scaling Break Point 4", 89, 0),
    ("Filter Cutoff Scaling Offset 1", 90, 128), ("Filter Cutoff Scaling Offset 2", 91, 128),
    ("Filter Cutoff Scaling Offset 3", 92, 128), ("Filter Cutoff Scaling Offset 4", 93, 128),
    ("HPF Cutoff Key Follow Sensitivity", 94, 64),
]
# Operator n: ID 1000 n + k.
OPERATOR = [
    ("Oscillator Key On Reset", 30, 0), ("Oscillator Frequency Mode", 31, 0), ("Tune Coarse", 32, 0),
    ("Tune Fine", 33, 0), ("Detune", 34, 15), ("Pitch Key Follow Sensitivity", 35, 0),
    ("Pitch Velocity Sensitivity", 36, 7), ("Spectral Form", 60, 0), ("Spectral Skirt", 61, 0),
    ("Spectral Resonance", 62, 0), ("PEG Initial Level", 37, 50), ("PEG Attack Level", 38, 50),
    ("PEG Attack Time", 39, 0), ("PEG Decay Time", 40, 0),
    ("AEG Attack Level", 41, 0), ("AEG Decay 1 Level", 42, 0), ("AEG Decay 2 Level", 43, 0),
    ("AEG Release (Hold) Level", 44, 0), ("AEG Attack Time", 45, 0), ("AEG Decay 1 Time", 46, 0),
    ("AEG Decay 2 Time", 47, 0), ("AEG Release Time", 48, 0), ("AEG Hold Time", 49, 0),
    ("AEG Time Key Follow Sensitivity", 50, 0), ("Operator Level", 51, 0),
    ("Level Scaling Break Point", 52, 0), ("Level Scaling Low Depth", 53, 0),
    ("Level Scaling High Depth", 54, 0), ("Level Scaling Low Curve −Linear, −Exp,", 55, 0),
    ("Level Scaling High Curve", 56, 0), ("Level Velocity Sensitivity", 57, 7),
    ("2nd LFO Pitch Modulation Depth Offset", 58, 0), ("2nd LFO Amplitude Modulation Depth Offset", 59, 0),
    ("Part LFO Destination 1 Depth Ratio", 66, 0), ("Part LFO Destination 2 Depth Ratio", 67, 0),
    ("Part LFO Destination 3 Depth Ratio", 68, 0),
]
# Part blocks (part.p2, part.p3): the Part-level values Octet holds (decision 33, 37, 39).
PART_P2 = [
    ("Velocity Sensitivity Depth", 235, 0), ("Velocity Sensitivity Offset", 236, 0),
    ("AEG Attack Time", 237, 64), ("AEG Decay Time", 238, 64), ("AEG Sustain Level", 239, 64),
    ("AEG Release Time", 240, 64), ("FEG Depth", 241, 64), ("Filter Cutoff Frequency", 242, 64),
    ("Filter Resonance/ Width", 243, 64),
]
# Performance offsets (common.c2) -> the Part offset they add to.
COMMON_OFFSETS = {"AEG Attack Time": "AEG Attack Time", "AEG Decay Time": "AEG Decay Time",
                  "AEG Sustain Level": "AEG Sustain Level", "AEG Release Time": "AEG Release Time",
                  "FEG Depth": "FEG Depth", "Cutoff Frequency": "Filter Cutoff Frequency",
                  "Resonance": "Filter Resonance/ Width"}
PART_P3 = [
    ("Pitch Bend Range Upper", 253, 64), ("Pitch Bend Range Lower", 254, 64), ("Detune", 245, 128),
    ("Note Shift", 244, 64), ("Portamento Time", 258, 0), ("Portamento Mode", 259, 0),
    ("Portamento Time Mode", 260, 0),
]
PART_LFO = [
    ("LFO Phase", 200, 0), ("LFO Wave", 201, 0), ("LFO Speed", 202, 0), ("LFO Tempo Speed", 204, 5),
    ("LFO Delay Time", 205, 0), ("LFO Fade In Time", 206, 0), ("LFO Hold Time", 207, 0),
    ("LFO Fade Out Time", 208, 0), ("LFO Key On Reset", 209, 0), ("LFO Depth 1", 211, 0),
    ("LFO Depth 2", 213, 0), ("LFO Depth 3", 215, 0), ("User LFO Cycle", 216, 0), ("User LFO Slope", 217, 0),
    ("Part LFO Random Speed Depth", 234, 0),
] + [(f"User LFO Step Value {i + 1}", 218 + i, 64) for i in range(16)]

# Octet's range of every ID the converter writes (as the plugin lists them), for clamping.
RANGES = {
    5: (0, 1),
    28: (-50, 50),
    29: (-50, 50),
    30: (-50, 50),
    31: (-50, 50),
    32: (-50, 50),
    33: (0, 99),
    34: (0, 99),
    35: (0, 99),
    36: (0, 99),
    37: (0, 3),
    38: (0, 7),
    39: (0, 7),
    40: (1, 88),
    41: (0, 7),
    42: (0, 5),
    43: (0, 99),
    44: (0, 3),
    45: (0, 99),
    46: (0, 1),
    47: (0, 99),
    48: (0, 99),
    49: (0, 1),
    50: (0, 415),
    51: (-64, 63),
    52: (0, 127),
    53: (-64, 63),
    54: (-64, 63),
    55: (0, 127),
    56: (0, 127),
    57: (0, 127),
    58: (0, 127),
    59: (0, 1),
    60: (0, 18),
    61: (0, 1023),
    62: (-64, 63),
    63: (0, 127),
    64: (-64, 63),
    65: (0, 1023),
    66: (-128, 127),
    67: (0, 255),
    68: (0, 127),
    69: (0, 127),
    70: (0, 127),
    71: (0, 127),
    72: (0, 127),
    73: (-128, 127),
    74: (-128, 127),
    75: (-128, 127),
    76: (-128, 127),
    77: (-128, 127),
    78: (-64, 63),
    79: (0, 4),
    80: (-64, 63),
    81: (-64, 63),
    82: (0, 4),
    83: (-64, 63),
    84: (0, 127),
    85: (-64, 63),
    86: (0, 127),
    87: (0, 127),
    88: (0, 127),
    89: (0, 127),
    90: (-128, 127),
    91: (-128, 127),
    92: (-128, 127),
    93: (-128, 127),
    94: (-64, 63),
    95: (0, 99),
    96: (0, 16),
    200: (0, 5),
    201: (0, 12),
    202: (0, 63),
    203: (0, 1),
    204: (0, 19),
    205: (0, 127),
    206: (0, 127),
    207: (0, 127),
    208: (0, 127),
    209: (0, 2),
    210: (0, 9),
    211: (0, 127),
    212: (0, 9),
    213: (0, 127),
    214: (0, 9),
    215: (0, 127),
    216: (0, 6),
    217: (0, 3),
    218: (-64, 63),
    219: (-64, 63),
    220: (-64, 63),
    221: (-64, 63),
    222: (-64, 63),
    223: (-64, 63),
    224: (-64, 63),
    225: (-64, 63),
    226: (-64, 63),
    227: (-64, 63),
    228: (-64, 63),
    229: (-64, 63),
    230: (-64, 63),
    231: (-64, 63),
    232: (-64, 63),
    233: (-64, 63),
    234: (0, 127),
    235: (0, 127),
    236: (0, 127),
    237: (-64, 63),
    238: (-64, 63),
    239: (-64, 63),
    240: (-64, 63),
    241: (-64, 63),
    242: (-64, 63),
    243: (-64, 63),
    244: (-127, 127),
    245: (-128, 127),
    246: (-99, 99),
    247: (-99, 99),
    248: (-99, 99),
    249: (-99, 99),
    250: (-99, 99),
    251: (-99, 99),
    252: (-99, 99),
    253: (-127, 127),
    254: (-127, 127),
    255: (0, 1),
    256: (0, 1),
    257: (0, 1),
    258: (0, 127),
    259: (0, 1),
    260: (0, 3),
}
# Operator n's ID 1000 n + k, by k (the same for every operator).
OP_RANGES = {
    30: (0, 1),
    31: (0, 1),
    32: (0, 31),
    33: (0, 127),
    34: (-15, 15),
    35: (0, 99),
    36: (-7, 7),
    37: (-50, 50),
    38: (-50, 50),
    39: (0, 99),
    40: (0, 99),
    41: (0, 99),
    42: (0, 99),
    43: (0, 99),
    44: (0, 99),
    45: (0, 99),
    46: (0, 99),
    47: (0, 99),
    48: (0, 99),
    49: (0, 99),
    50: (0, 7),
    51: (0, 99),
    52: (0, 99),
    53: (0, 99),
    54: (0, 99),
    55: (0, 3),
    56: (0, 3),
    57: (-7, 7),
    58: (0, 7),
    59: (0, 7),
    60: (0, 6),
    61: (0, 7),
    62: (0, 99),
    63: (0, 1),
    64: (0, 1),
    65: (0, 1),
    66: (0, 127),
    67: (0, 127),
    68: (0, 127),
}


def value_range(pid):
    """Octet's range of a parameter the converter writes."""
    return RANGES[pid] if pid < 1000 else OP_RANGES[pid % 1000]


def _apply(values, block, rows, base=0):
    for key, pid, offset in rows:
        values[base + pid] = block[key] - offset


def convert(f, pb, section, portamento_master, offsets=None, note_shift=0):
    """f: the part's FM-X engine data (raw blocks); pb: its part blocks (report.Block by name:
    p1, p2, p3, lfo), shared with the Performance converter. Returns the values by Octet ID.
    Engine parameters Octet cannot hold are reported dropped."""
    values = {PROFILE: EXTENDED}
    common = Block(section, "fmx.common", f["common"])
    _apply(values, common, COMMON)
    common.finish()

    filt = Block(section, "fmx.filter", f["filter"])
    t = filt["Filter Type"]
    if t in FILTER_TYPES:
        values[60] = FILTER_TYPES[t]
    else:
        add(section, DROPPED, "fmx.filter", "Filter Type", "not a documented filter type", t)
    _apply(values, filt, FILTER)
    filt.finish()

    for n, o in enumerate(f["op"], 1):
        op = Block(section, "fmx.op", o["op"], f"fmx.op[{n}]")
        _apply(values, op, OPERATOR, 1000 * n)
        # Controller sensitivities act through the controller sets, which are Performance-level.
        op.drop("Pitch Controller Sensitivity", "controller sets are not converted yet")
        op.drop("Level Controller Sensitivity", "not measured: boxes reach the operator as at the default 7")
        op.finish()
        sw = Block(section, "fmx.opsw", o["sw"], f"fmx.opsw[{n}]")
        for b in range(3):
            values[1000 * n + 63 + b] = sw[f"LFO Box {b + 1} Switch"]
        for k in list(sw.values):
            if k.startswith("Controller Set"):
                sw.skip(k)  # which boxes reach the operator: read with the boxes (controls.py)
            elif "Controller Set" in k:
                sw.drop(k, "key controller sets are not converted yet")
        sw.finish()

    # Part-level values the engine holds.
    p1 = pb["p1"]
    values[255] = p1["Mono/Poly Mode"]
    values[256] = p1["Key Assign Mode"]
    # One portamento switch in Octet: on only when the Performance's and the Part's are (decision 39).
    values[257] = 1 if (p1["Portamento Switch"] and portamento_master) else 0
    values[203] = p1["LFO Tempo Sync"]
    _apply(values, pb["p2"], PART_P2)
    for key, pid, _ in PART_P2:
        values[pid] += (offsets or {}).get(key, 0)  # clamped below with the rest
    _apply(values, pb["p3"], PART_P3)
    values[244] += note_shift  # the Performance's, added to the Part's
    lfo = pb["lfo"]
    _apply(values, lfo, PART_LFO)
    for d in range(3):
        dest, depth = lfo[f"LFO Destination {d + 1}"], lfo.peek(f"LFO Depth {d + 1}")
        mapped = lfo_destination(dest)
        if mapped is None:
            values[210 + 2 * d] = 0
            if depth:
                add(section, DROPPED, "part.lfo", f"LFO Destination {d + 1}",
                    "destination outside the engine (insertion effect)", dest)
        else:
            values[210 + 2 * d] = mapped
    for pid in values:
        lo, hi = RANGES[pid] if pid < 1000 else OP_RANGES[pid % 1000]
        if not lo <= values[pid] <= hi:
            add(section, APPROXIMATED, "fmx", str(pid), f"clamped to {lo}..{hi}", values[pid])
            values[pid] = min(hi, max(lo, values[pid]))
    return values


def voice_name(name):
    """Octet's 10-character voice name: printable ASCII, space padded."""
    s = "".join(c if 32 <= ord(c) < 127 else " " for c in name)[:10]
    return s.ljust(10)


def patch_text(values, name):
    """Octet's patch text ("oscairn-fm-state 2"); parameters left out take Octet's defaults (the
    Output Bus, 134, is Main)."""
    lines = ["oscairn-fm-state 2", "name " + voice_name(name).encode("ascii").hex()]
    for pid in sorted(values):
        v = values[pid]
        lines.append(f"p {pid} {int(v) if float(v).is_integer() else repr(float(v))}")
    return "\n".join(lines) + "\n"


def snapshot(values, name, context_name):
    """The plugin's state as Oscairn saves it ("oscairn-fm-contexts 2"): one sound context, every
    channel on it."""
    text = patch_text(values, name)
    hex_name = context_name.encode("utf-8")[:63].hex() or "-"
    return f"oscairn-fm-contexts 2\ncontext 0 {hex_name} {text.count(chr(10))}\n{text}channels {' '.join(['0'] * 16)}\n"
