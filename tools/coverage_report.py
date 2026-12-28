#!/usr/bin/env python3
"""Turns a converter report.json into a coverage report for a library (oscairn/oscairn#563).

    tools/coverage_report.py REPORT.json [--out coverage-report]

Each gap is classed audible (yes / no / unknown, with a reason) by RULES; the headline counts Performances by audible gaps
only (unknown counts as audible), and summary.json also keeps the count over every gap.

Writes, to --out (gitignored): per-performance.md (each dropped or approximated item per Performance,
grouped by kind), ranking.tsv (each gap and how many Performances it affects), gaps-ranked.tsv
(ranked gap table with Performances and Parts affected), packages.tsv (greedy build order by kind
for bringing Performances to 0 audible drops), and summary.json (counts and greedy order).
Only Performance names and the converter's own wording are used; no sample data or other source content.
"""
import argparse
import collections
import json
import os
import re

KINDS = ["effect type", "motion sequence", "Sampler feature", "FM-X feature", "AN-X feature", "controller", "other"]
# Can the gap be heard? First matching rule wins on the gap's label; then a fallback by kind. Short reason each.
RULES = [
    (r"Main Category|Sub Category", "no", "a label for browsing"),
    (r"View Mode|Knob Mode|Slider Mode", "no", "how the panel shows the knobs"),
    (r"Audition Phrase Number|Audition Note Shift", "no", "only the audition button uses it"),
    (r"Selected Part", "no", "which part the panel shows"),
    (r"\bis off;|switched off", "no", "the item is off, so nothing sounds through it"),
    (r"unused by this type", "no", "a value this effect type does not read"),
    (r"no arpeggio is selected", "no", "no arpeggio to play"),
    (r"Ribbon Controller Mode|Multi Knob Function Select|AWMN Knob Function Select|A/D Part", "unknown", "panel or input routing; effect on sound not checked"),
]
FALLBACK = {"effect type": ("yes", "an effect or its setting"), "motion sequence": ("yes", "a motion sequence moves the sound"),
            "Sampler feature": ("yes", "a sound parameter"), "FM-X feature": ("yes", "a sound parameter"), "AN-X feature": ("yes", "a sound parameter"),
            "controller": ("yes", "a controller destination changes the sound when moved"), "other": ("yes", "a sound, scene or effect setting")}


def audible(k, lab):
    """(yes | no | unknown, reason) for one gap."""
    for pat, v, why in RULES:
        if re.search(pat, lab):
            return v, why
    return FALLBACK.get(k, ("unknown", "kind not classified"))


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


def verdict(gs, audible_only):
    """full / approximated / dropped for one Performance; audible_only ignores gaps known not to be heard (unknown ones count)."""
    gs = [g for g in gs if not audible_only or audible(g[0], g[1])[0] != "no"]
    return "dropped" if any(g[2] == "dropped" for g in gs) else "approximated" if gs else "full"


def build(report):
    perfs = [(p["name"], gaps(p)) for p in report["performances"] if not p.get("error")]
    rank = collections.Counter(g for _, gs in perfs for g in gs)
    count = lambda only: collections.Counter(verdict(gs, only) for _, gs in perfs)
    return perfs, rank, count(False), count(True)


def part_counts(report):
    """Counter of distinct Parts affected per (kind, label, status) across non-errored Performances."""
    counts = collections.Counter()
    for p in report["performances"]:
        if p.get("error"):
            continue
        for part in p.get("parts", ()):
            eng = part.get("engine", "")
            seen = {(kind(eng, i["block"], i["note"]), label(i["block"], i["param"], i["note"], i["status"]), i["status"])
                    for i in part.get("items", ())}
            counts.update(seen)
    return counts


def greedy_order(perfs):
    """Greedy build order across KINDS for clearing Performances with audible dropped items.

    Returns a list of dicts: {rank, kind, performances_touched, gaps, only_kind_left, cumulative_clear}.
    """
    perf_kinds = []
    kind_gaps = collections.defaultdict(set)
    for _, gs in perfs:
        ks = set()
        for k, lab, st in gs:
            if st == "dropped" and audible(k, lab)[0] != "no":
                ks.add(k)
                kind_gaps[k].add(lab)
        perf_kinds.append(ks)
    total_touched = collections.Counter(k for ks in perf_kinds for k in ks)
    only_left = collections.Counter(next(iter(ks)) for ks in perf_kinds if len(ks) == 1)
    remaining = [set(ks) for ks in perf_kinds]
    cleared = sum(1 for ks in remaining if not ks)
    chosen, rows = set(), []
    candidates = [k for k in KINDS if total_touched[k] > 0]
    while candidates:
        def gain(k):
            newly = sum(1 for ks in remaining if ks and ks == {k})
            return (newly, total_touched[k], -KINDS.index(k))
        best = max(candidates, key=gain)
        candidates.remove(best)
        chosen.add(best)
        for ks in remaining:
            ks.discard(best)
        cleared = sum(1 for ks in remaining if not ks)
        rows.append({
            "rank": len(rows) + 1,
            "kind": best,
            "performances_touched": total_touched[best],
            "gaps": len(kind_gaps[best]),
            "only_kind_left": only_left[best],
            "cumulative_clear": cleared,
        })
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--out", default="coverage-report")
    a = ap.parse_args()
    with open(a.report) as f:
        report = json.load(f)
    perfs, rank, state, audible_counts = build(report)
    parts = part_counts(report)
    order = greedy_order(perfs)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "per-performance.md"), "w") as f:
        for name, gs in perfs:
            f.write(f"## {name}\n\n")
            for k in KINDS:
                for g in sorted(x for x in gs if x[0] == k):
                    f.write(f"- {k}: {g[2]}: audible {audible(k, g[1])[0]}: {g[1]}\n")
            f.write("\n" if gs else "converts fully\n\n")
    ranked = sorted(rank.items(), key=lambda x: (-x[1], -parts.get(x[0], 0), x[0]))
    with open(os.path.join(a.out, "ranking.tsv"), "w") as f:
        f.write("performances\tkind\tstatus\taudible\treason\tgap\n")
        for (k, lab, st), n in ranked:
            aud, why = audible(k, lab)
            f.write(f"{n}\t{k}\t{st}\t{aud}\t{why}\t{lab}\n")
    with open(os.path.join(a.out, "gaps-ranked.tsv"), "w") as f:
        f.write("rank\tkind\tgap\tperformances_affected\tparts_affected\taudible\tstatus\treason\n")
        for idx, ((k, lab, st), n) in enumerate(ranked, 1):
            aud, why = audible(k, lab)
            p_aff = parts.get((k, lab, st), 0)
            f.write(f"{idx}\t{k}\t{lab}\t{n}\t{p_aff or ''}\t{aud}\t{st}\t{why}\n")
    with open(os.path.join(a.out, "packages.tsv"), "w") as f:
        f.write("rank\tkind\tperformances_touched\tgaps\tonly_kind_left\tcumulative_clear\n")
        for row in order:
            f.write(f"{row['rank']}\t{row['kind']}\t{row['performances_touched']}\t{row['gaps']}\t{row['only_kind_left']}\t{row['cumulative_clear']}\n")
    with open(os.path.join(a.out, "summary.json"), "w") as f:
        json.dump({"performances": len(perfs), "all_items": dict(state), "audible_only": dict(audible_counts),
                   "greedy_order": order}, f, indent=2)
    print(len(perfs), dict(state), dict(audible_counts))


def _selfcheck():
    r = {"performances": [
        {"name": "A", "items": [], "parts": []},
        {"name": "B", "items": [{"status": "approximated", "block": "common.cN", "param": "p", "note": "x"}], "parts": []},
        {"name": "C", "items": [], "parts": [{"engine": "AWM2", "items": [
            {"status": "dropped", "block": "part.lane1", "param": "(block)", "note": "motion sequences are not converted yet"}]}]}]}
    _, rank, state, _ = build(r)
    assert state == {"full": 1, "approximated": 1, "dropped": 1} and len(rank) == 2
    assert audible("other", "common.cN / Performance Main Category: not converted yet")[0] == "no"
    assert audible("effect type", "common.mfx / (block): the Master Effect is off; N values")[0] == "no"
    assert audible("controller", "common.ctrl / Knob Mode: not converted yet")[0] == "no"
    assert audible("controller", "common.ctrl / Ribbon Grid Control Destination: not converted yet")[0] == "yes"
    assert audible("motion sequence", "common.lane[N] / (block): not converted yet")[0] == "yes"
    assert audible("other", "common.cN / A/D Part Motion Seq Part Switch: not converted yet")[0] == "unknown"
    q = lambda b, p: {"status": "dropped", "block": b, "param": p, "note": "not converted yet"}
    r2 = {"performances": [{"name": "D", "items": [q("common.c1", "Performance Main Category")], "parts": []},
                           {"name": "E", "items": [q("common.lane1", "(block)")], "parts": []}]}
    _, _, st_all, st_aud = build(r2)
    assert st_all == {"dropped": 2} and st_aud == {"full": 1, "dropped": 1}
    assert kind("AWM2", "part.lane1", "") == "motion sequence" and kind("AWM2", "part.p1", "") == "Sampler feature"


if __name__ == "__main__":
    _selfcheck()
    main()
