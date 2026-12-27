"""Oscairn Organ (org.oscairn.organ, oscairn/organ) for AWM2 Parts built from the tonewheel drawbar waveforms
(--drawbar-organ). Its state is the plugin's own (`ORG1`, version 9: one 32-bit word per parameter, then the voicing
model's id and SHA-256); the built-in voicing model plays, so the node needs no item.

A Part is a drawbar organ when every element that sounds plays a preset drawbar footage, percussion or key click
waveform (DRAWBARS, PERCUSSION, KEY_CLICK) at its own pitch, over every key and velocity, with no XA; anything else
stays on the sample engine. Element levels are the elements' amplitudes by the instrument's level law (awm2.grid_db),
with their element level boxes held at their sources' positions, summed per footage and set to the nearest drawbar step of
the organ's built-in law (position n gives n/8 of full)."""
import math
import struct

from .sources.yamaha import pfm
from .sources.yamaha.awm2 import grid_db, rest_level
from .report import APPROXIMATED, Block, add

PLUGIN_ID = "org.oscairn.organ"
PLUGIN_FILE = "oscairn-organ.clap"
STATE_MAGIC, STATE_VERSION = b"ORG1", 9
BUILT_IN_MODEL = "org.oscairn.organ.oscairn"  # the organ's built-in voicing model: no item to install
FOOTAGES = ("16'", "5 1/3'", "8'", "4'", "2 2/3'", "2'", "1 3/5'", "1 1/3'", "1'")  # the organ's drawbars 0-8
# preset waveform number -> drawbar: the footages 16' to 1', then the same footages' second set
DRAWBARS = {**{491 + i: i for i in range(9)}, **{500 + i: i for i in range(9)}}
PERCUSSION = (521, 522, 523)
# measured on the waveform's own samples: 521 sounds the key's 3rd harmonic (393 Hz on C3, the 2 2/3' wheel) and dies within
# about 0.3 s, nearer the organ's fast decay than its slow one; 522 and 523 are not measured
PERCUSSION_THIRD = (521,)
KEY_CLICK = (524,)
# the organ's parameters (oscairn/organ docs/parameters.md): id -> default; continuous values are stored in millionths
DEFAULTS = [8, 8, 8, 8, 8, 8, 8, 8, 8, 0, 0, 0, 0, 0, 0, 0.7, 0, 3, 0, 0, 0, -9.0, 1, -3.0, 0]
CONTINUOUS = frozenset({15, 21, 23})
PERCUSSION_ON, PERCUSSION_HARMONIC, KEY_CLICK_LEVEL, ROBBING, CANCEL_1FT = 9, 10, 17, 21, 22
# what recognise checks: the organ holds them (as its drawbars, at their pitch, on every key)
RECOGNISED = ("Element Switch", "Wave Select", "Wave Number", "XA Control", "Coarse Tune", "Note Limit Low", "Note Limit High",
              "Velocity Limit Low", "Velocity Limit High")


def _amplitude(level):
    return 10 ** (grid_db(level) / 20) if level else 0.0


def recognise(p, boxes=()):
    """(elements, why): the sounding elements of AWM2 Part `p` as [(element number, waveform number)] when it is a
    drawbar organ, else (None, why it is not; None when it has no drawbar waveform at all). `boxes`: the Part's
    controller boxes (performance._raw_boxes), whose element level boxes count at their sources' positions."""
    found, drawbar, why = [], False, None
    for i, e in enumerate(p["elements"], 1):
        e1, osc, amp, pitch = (pfm.decode(e[k], n) for k, n in (("e1", "el.e1"), ("osc", "el.osc"), ("amp", "el.amp"),
                                                                ("pitch", "el.pitch")))
        if not e1["Element Switch"] or not rest_level(amp["Element Level"], e1, boxes)[0]:
            continue
        number = osc["Wave Number"] if osc["Wave Select"] == 0 else None
        drawbar |= number in DRAWBARS
        if number not in DRAWBARS and number not in PERCUSSION and number not in KEY_CLICK:
            why = why or f"element {i} plays another waveform ({osc['Wave Select']}:{osc['Wave Number']})"
        elif osc["XA Control"]:
            why = why or f"element {i} has XA Control {osc['XA Control']}"
        elif pitch["Coarse Tune"] != 64:
            why = why or f"element {i} is tuned {pitch['Coarse Tune'] - 64} semitones"
        elif (osc["Note Limit Low"], osc["Note Limit High"], osc["Velocity Limit Low"], osc["Velocity Limit High"]) != (0, 127, 1, 127):
            why = why or f"element {i} has key or velocity limits"
        found.append((i, number))
    if not drawbar:
        return None, None
    return (None, why) if why else (found, None)


def values(sec, p, found, boxes=()):
    """The organ's parameter values for a recognised Part (recognise, with the same `boxes`); reads and finishes its
    element blocks."""
    v = list(DEFAULTS)
    # as the source plays: no loudness robbing, the 1' drawbar sounding with the percussion, a click only from an element
    v[ROBBING], v[CANCEL_1FT], v[KEY_CLICK_LEVEL] = 0.0, 0, 0
    bars = [0.0] * 9
    click = perc = None
    third = False
    sounding = dict(found)
    for i, e in enumerate(p["elements"], 1):
        blocks = [Block(sec, name, e[k], f"el[{i}].{k}", instance=i - 1 if k == "e1" else 0)
                  for k, name in (("e1", "el.e1"), ("osc", "el.osc"), ("amp", "el.amp"), ("pitch", "el.pitch"), ("filter", "el.filter"))]
        if i not in sounding:  # off or silent
            for b in blocks:
                for key in b.values:
                    b.skip(key)
            continue
        level, held = rest_level(blocks[2]["Element Level"], blocks[0].values, boxes)
        for k, ratio, known in held:
            add(sec, APPROXIMATED, blocks[0].label, f"Controller Set {k + 1} Switch", "an element level box, held at its "
                "source's position (the drawbar does not follow the control) by Part Volume's scale (not measured)"
                + ("" if known else "; the source's resting position is not known: taken as 0"), ratio)
        for key in blocks[0].values:
            if key.startswith("Controller Set "):
                blocks[0].skip(key)  # the boxes are the Part's: reported there, or above
        a, number = _amplitude(level), sounding[i]
        if number in DRAWBARS:
            bars[DRAWBARS[number]] += a
        elif number in PERCUSSION:
            perc = (perc or 0.0) + a
            third = third or number in PERCUSSION_THIRD
        else:
            click = (click or 0.0) + a
        for b in blocks:  # what the organ does not have: the elements' envelopes, filters, LFOs ...
            for key in RECOGNISED:
                if key in b.values:
                    b.skip(key)
            b.finish("the organ plays its drawbars with its own envelope and tone")
    for d, a in enumerate(bars):
        v[d] = min(8, round(8 * a))
        if a and abs(v[d] / 8 - a) > 1e-9:
            add(sec, APPROXIMATED, "organ", f"Drawbar {FOOTAGES[d]}", "the elements' level as the nearest step of the organ's "
                f"n/8 law: {20 * math.log10(a):.1f} dB to position {v[d]}", round(a, 4))
    if perc is not None:
        v[PERCUSSION_ON], v[PERCUSSION_HARMONIC] = 1, int(third)
        add(sec, APPROXIMATED, "organ", "Percussion", "on for the percussion waveform: " + (
            "3rd harmonic and fast decay, as the waveform sounds (measured); its level is the organ's soft" if third else
            "the waveform is not measured: harmonic, decay and level are the organ's defaults (2nd, fast, soft)"), round(perc, 4))
    if click is not None:
        v[KEY_CLICK_LEVEL] = min(10, round(10 * click))
        add(sec, APPROXIMATED, "organ", "Key Click", "the key click element's amplitude times 10 (not measured)", round(click, 4))
    add(sec, APPROXIMATED, "organ", "Volume", "the organ's output level against the elements' is not measured: its default", 0.7)
    return v


def state(v):
    """The organ's plugin state for parameter values `v` (one per parameter, in id order)."""
    words = [round(x * 1_000_000) & 0xFFFFFFFF if i in CONTINUOUS else int(x) for i, x in enumerate(v)]
    model = BUILT_IN_MODEL.encode()
    return STATE_MAGIC + struct.pack(f"<I{len(words)}I", STATE_VERSION, *words) + struct.pack("<I", len(model)) + model + struct.pack("<I", 0)
