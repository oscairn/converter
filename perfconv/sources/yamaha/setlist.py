"""A Live Set as an Oscairn setlist (docs/setlist-format.md, version 2 in the Oscairn host's repository)."""
import os

from . import liveset
from ... import oscairn

# The instrument's 16 slot colours by index, as "#rrggbb" chosen to read as their names. Not measured
# against the instrument's screen.
COLORS = ["#2b2b2b", "#e5484d", "#f5d90a", "#30a46c", "#3e63dd", "#0091ff", "#e93d82", "#f76b15",
          "#8e4ec6", "#f9b8d0", "#fff1c9", "#a7d93d", "#12a594", "#d6c3a1", "#7fe3b8", "#c8b6f0"]
assert len(COLORS) == len(liveset.COLORS)


def slot_report(page, slot, name, status, note=""):
    return {"page": page["page"], "slot": slot["slot"], "name": name, "status": status, "note": note}


def build(ls, made, have, include_presets, source):
    """(document, [per-slot report]) for a resolved Live Set. `made`: {absolute file: Performance ID}
    of the Performances in the archive; `have`: the files that were inputs (others are added
    dependencies). A used slot whose Performance is not in `made` is a placeholder."""
    pages, reports = [], []
    for page in ls["pages"]:
        slots = []
        for s in page["slots"]:
            if not s["on"]:
                slots.append(None)
                continue
            ref = s.get("performance")
            if ref is None:
                note = f"a {s['type']} slot, not a Performance"
            elif ref["file"] is None:
                note = f"{ref['bank']} index {ref['index']}: no such file"
            elif os.path.abspath(ref["file"]) not in made:
                note = ("factory preset, not included (--liveset-include-presets)"
                        if ref["bank"] == "preset" and not include_presets else "conversion of its file failed")
            else:
                note = ""
            perf = (ref or {}).get("name")
            slot = {"id": "", "name": perf or s["name"] or (f"{ref['bank']} {ref['index']}" if ref else s["type"]),
                    "color": COLORS[s["color"]] if s["color"] < len(COLORS) else "",
                    "label": s["name"] if s["name"] != perf else ""}
            if note:
                reports.append(slot_report(page, s, slot["name"], "placeholder", note))
            else:
                slot["id"] = made[os.path.abspath(ref["file"])]
                reports.append(slot_report(page, s, slot["name"], "resolved" if os.path.abspath(ref["file"]) in have else "dependency",
                                           ref["file"]))
            slots.append(slot)
        pages.append({"name": page["name"], "slots": slots})
    while len(pages) > 1 and not any(pages[-1]["slots"]):
        pages.pop()  # a Live Set always has 16 pages; the unused ones at the end are not kept
    name = ls["name"] or "Live Set"
    doc = {"format": "oscairn.setlist", "version": 2,
           "info": oscairn.info(oscairn.stable_id("setlist", name, source), name),
           "display": {"mode": "grid", "columns": 4, "rows": 4}, "pages": pages}
    validate(doc)
    return doc, reports


def _text(v, limit, what):
    if not isinstance(v, str) or len(v.encode()) > limit:
        raise ValueError(f"setlist {what} must be text of at most {limit} bytes")


def validate(doc):
    """Raises ValueError for what the Oscairn reader refuses (the limits in setlist-format.md)."""
    d = doc["display"]
    if d["mode"] not in ("list", "scroll", "grid") or not all(isinstance(d[k], int) and 1 <= d[k] <= 8 for k in ("columns", "rows")):
        raise ValueError("setlist display: mode list|scroll|grid, columns and rows 1 to 8")
    if not 1 <= len(doc["pages"]) <= 100:
        raise ValueError("a setlist has 1 to 100 pages")
    if sum(len(p["slots"]) for p in doc["pages"]) > 1000:
        raise ValueError("a setlist has at most 1000 slots")
    _text(doc["info"]["name"], 256, "name")
    for p in doc["pages"]:
        _text(p["name"], 256, "page name")
        for s in p["slots"]:
            if s is None:
                continue
            _text(s["id"], 64, "slot id")
            _text(s["name"], 256, "slot name")
            _text(s["label"], 256, "slot label")
            if not s["id"] and not s["name"]:
                raise ValueError("a placeholder slot needs a name")
            if s["color"] and not (len(s["color"]) == 7 and s["color"][0] == "#" and all(c in "0123456789abcdefABCDEF" for c in s["color"][1:])):
                raise ValueError(f"slot color {s['color']!r} is not #rrggbb")


def write(staging, doc):
    """Writes Setlists/<name>.osetlist/setlist.json under `staging`; the archive group for it."""
    safe = oscairn._UNSAFE.sub("_", doc["info"]["name"]).strip().lstrip(".") or "Setlist"
    folder = f"{safe[:80]}.osetlist"
    if os.path.exists(os.path.join(staging, "Setlists", folder)):
        folder = f"{safe[:80]} {doc['info']['id']}.osetlist"
    os.makedirs(os.path.join(staging, "Setlists", folder))
    text = oscairn._compact(doc)
    if len(text.encode()) > 1 << 20:
        raise ValueError("a setlist file is at most 1 MiB")
    with open(os.path.join(staging, "Setlists", folder, "setlist.json"), "w", encoding="utf-8") as f:
        f.write(text)
    return [("setlist", doc["info"]["id"], doc["info"]["name"], "Setlists/" + folder)]
