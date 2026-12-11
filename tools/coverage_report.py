#!/usr/bin/env python3
"""Turns a converter report.json into a coverage report for a library (oscairn/oscairn#563).

    tools/coverage_report.py REPORT.json [--out coverage-report]

Writes, to --out (gitignored): per-performance.md (each dropped or approximated item per Performance,
grouped by kind), ranking.tsv (each gap and how many Performances it affects) and summary.json (counts).
Only Performance names and the converter's own wording are used; no sample data or other source content.
"""
import argparse
import collections
import json
import os
import re

KINDS = ["effect type", "motion sequence", "Sampler feature", "FM-X feature", "AN-X feature", "controller", "other"]
# Display and category settings: dropping them changes nothing heard.
SILENT = ("Main Category", "Sub Category", "View Mode", "Knob Mode", "Slider Mode", "Audition Phrase Number", "Selected Part")


def kind(engine, block, note):
    if "lane" in block or "skseq" in block or "motion sequence" in note:
        return "motion sequence"
    if re.search(r"\.(mfx|reverb|variation|meq|msq|rotary|ad)\b|\.ins\b|\.ins\.", block):
        return "effect type"
    if "ctrl" in block or "superknob" in block or "controller" in note:
        return "controller"
    return {"AWM2": "Sampler feature", "FM-X": "FM-X feature", "AN-X": "AN-X feature"}.get(engine, "other")


def label(block, param, note, status):
    mask = lambda s: re.sub(r"\d+", "N", s)
    m = re.search(r"type ([0-9A-F]{2} [0-9A-F]{2})", note)
    if m:
        return f"{mask(block)} type {m.group(1)} not built"
    if block.startswith("part.arp") or block == "common.c1":
        note = note.split(": ", 1)[-1]  # the arpeggio's name comes before the colon
    return f"{mask(block)} / {mask(param)}: {mask(note)[:70]}".rstrip(": ")


def gaps(perf):
    """The distinct (kind, label, status) of one Performance, from its own items and its Parts'."""
    out = {}
    rows = [("", i) for i in perf["items"]] + [(p["engine"], i) for p in perf["parts"] for i in p["items"]]
    for engine, i in rows:
        k = kind(engine, i["block"], i["note"])
        out[(k, label(i["block"], i["param"], i["note"], i["status"]), i["status"])] = 1
    return list(out)


def build(report):
    perfs = [(p["name"], gaps(p)) for p in report["performances"] if not p.get("error")]
    rank = collections.Counter(g for _, gs in perfs for g in gs)
    def tally(skip_silent):
        def of(gs):
            gs = [g for g in gs if not (skip_silent and any(t in g[1] for t in SILENT))]
            return "dropped" if any(g[2] == "dropped" for g in gs) else "approximated" if gs else "full"
        return collections.Counter(of(gs) for _, gs in perfs)
    state, audible = tally(False), tally(True)
    return perfs, rank, state, audible


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--out", default="coverage-report")
    a = ap.parse_args()
    perfs, rank, state, audible = build(json.load(open(a.report)))
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "per-performance.md"), "w") as f:
        for name, gs in perfs:
            f.write(f"## {name}\n\n")
            for k in KINDS:
                for g in sorted(x for x in gs if x[0] == k):
                    f.write(f"- {k}: {g[2]}: {g[1]}\n")
            f.write("\n" if gs else "converts fully\n\n")
    with open(os.path.join(a.out, "ranking.tsv"), "w") as f:
        f.write("performances\tkind\tstatus\tgap\n")
        for (k, lab, st), n in sorted(rank.items(), key=lambda x: (-x[1], x[0])):
            f.write(f"{n}\t{k}\t{st}\t{lab}\n")
    json.dump({"performances": len(perfs), "all_items": state, "without_display_settings": audible}, open(os.path.join(a.out, "summary.json"), "w"))
    print(len(perfs), dict(state), dict(audible))


def _selfcheck():
    r = {"performances": [
        {"name": "A", "items": [], "parts": []},
        {"name": "B", "items": [{"status": "approximated", "block": "common.cN", "param": "p", "note": "x"}], "parts": []},
        {"name": "C", "items": [], "parts": [{"engine": "AWM2", "items": [
            {"status": "dropped", "block": "part.lane1", "param": "(block)", "note": "motion sequences are not converted yet"}]}]}]}
    _, rank, state, _ = build(r)
    assert state == {"full": 1, "approximated": 1, "dropped": 1} and len(rank) == 2
    assert kind("AWM2", "part.lane1", "") == "motion sequence" and kind("AWM2", "part.p1", "") == "Sampler feature"


if __name__ == "__main__":
    _selfcheck()
    main()
