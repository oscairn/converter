"""Reading a MONTAGE M / MODX M software-instrument Live Set (`liveset/BBPPPP-LiveSet.lst`).

Layout (84585 bytes; names are NUL-terminated and padded, with stale bytes after the NUL):

* 2 bytes version (1), 2 bytes of unknown purpose ("Je" in every file seen), 21 bytes bank name;
* 16 pages, each 21 bytes page name + 16 slots;
* slot = 21 bytes slot name + nine 2-byte fields (LITTLE-endian u16) + 290 bytes that are not
  decoded (the Data List gives a 256-byte audio file path and a 32-byte identifier).

The nine fields follow the Data List's Live Set slot block: colour, Bank Select MSB, Bank Select
LSB, Performance Number (0-based as stored), Volume, Slot Switch, Slot Type, Content Number,
SSS Time.  The plugin's folder holds one file per bank; the file name's first byte is the bank
(0 Preset, 1-8 User 1-8, 9-24 Library 1-16, 25-32 Library 17-24) in the order of the System
"Power on Live Set Bank" parameter.
"""
import os
import struct

from . import pfm

USER = "/Library/Yamaha/Expanded Softsynth Plugin for MONTAGE M/contents/current/liveset"
COLORS = ["Black", "Red", "Yellow", "Green", "Blue", "Azure", "Pink", "Orange", "Purple", "Sakura", "Cream",
          "Lime", "Aqua", "Beige", "Mint", "Lilac"]
TYPES = ["Performance", "Song", "Audio", "Pattern"]
PAGE_SIZE, SLOT_SIZE, NAME = 21 + 16 * 329, 329, 21
SIZE = 25 + 16 * PAGE_SIZE


def _name(b):
    return b.split(b"\0")[0].decode("ascii", "replace")


def parse(data):
    """The Live Set as {"name", "pages": [{"page", "name", "slots": [...]}]}."""
    if len(data) != SIZE or struct.unpack(">H", data[:2])[0] != 1:
        raise ValueError(f"not a Live Set file ({len(data)} bytes, expected {SIZE})")
    pages = []
    for p in range(16):
        base = 25 + p * PAGE_SIZE
        slots = []
        for s in range(16):
            o = base + NAME + s * SLOT_SIZE
            color, msb, lsb, num, vol, on, kind, content, sss = struct.unpack("<9H", data[o + NAME:o + NAME + 18])
            slots.append({"slot": s + 1, "name": _name(data[o:o + NAME]), "color": color,
                          "colorName": COLORS[color] if color < len(COLORS) else None, "bankMsb": msb,
                          "bankLsb": lsb, "number": num, "volume": vol, "on": bool(on),
                          "type": TYPES[kind] if kind < len(TYPES) else kind, "content": content, "sssTime": sss})
        pages.append({"page": p + 1, "name": _name(data[base:base + NAME]), "slots": slots})
    return {"name": _name(data[4:25]), "pages": pages}


def locate(slot):
    """(bank, index): MSB 65 is the preset bank, 66 the user bank; index is LSB*128+number (the file
    name holds LSB and number as two bytes, see `resolve`)."""
    bank = {65: "preset", 66: "user"}.get(slot["bankMsb"])
    return bank, slot["bankLsb"] * 128 + slot["number"]


def resolve(ls, user_dir, factory_dir=None):
    """Add `performance` {bank, index, file, name} to each used performance slot (file/name None when
    the file is missing: another bank, or not installed)."""
    dirs = {"user": (0x40, user_dir), "preset": (0x3F, factory_dir)}
    for page in ls["pages"]:
        for s in page["slots"]:
            if not s["on"] or s["type"] != "Performance":
                continue
            bank, idx = locate(s)
            ref = {"bank": bank or f"msb{s['bankMsb']}", "index": idx, "file": None, "name": None}
            if bank and dirs[bank][1]:
                # the file name is the bank byte, then LSB and number as bytes of their own (7-bit, not LSB*128+number)
                path = os.path.join(dirs[bank][1], f"{dirs[bank][0]:02X}{s['bankLsb']:02X}{s['number']:02X}-Performance.pfm")
                if os.path.isfile(path):
                    with open(path, "rb") as f:
                        ref["name"] = pfm.decode(pfm.read(f.read())["common"]["name"], "common.name")
                    ref["file"] = path
            s["performance"] = ref
    return ls
