"""What a conversion kept, approximated and lost, per performance and per part."""
import re
from collections import Counter, defaultdict

from .sources.yamaha import pfm

CONVERTED, APPROXIMATED, DROPPED, TODO = "converted", "approximated", "dropped", "todo"


class Report:
    """One performance's report. Parts get their own section; performance-level items go in `items`."""

    def __init__(self, source, name):
        self.source, self.name = source, name
        self.items = []  # performance-level entries
        self.parts = []
        self.error = None
        self.outputs = []
        self.zencore = None

    def part(self, index, name, engine):
        p = {"part": index + 1, "name": name, "engine": engine, "target": None, "converted": 0, "items": []}
        self.parts.append(p)
        return p

    def to_json(self):
        out = {"source": self.source, "name": self.name, "error": self.error, "outputs": self.outputs,
               "items": self.items, "parts": self.parts}
        if self.zencore is not None:
            out["zencore"] = self.zencore
        return out


def add(section, status, block, param, note="", value=None):
    """Adds one entry; converted entries are only counted."""
    if status == CONVERTED:
        section["converted"] += 1
        return
    entry = {"status": status, "block": block, "param": param}
    if value is not None:
        entry["value"] = value
    if note:
        entry["note"] = note
    section["items"].append(entry)


class Block:
    """A decoded block whose reads are tracked. Every parameter a mapping does not read and that
    is away from its documented default is reported as dropped by `finish`."""

    def __init__(self, section, name, data, label=None, defaults=None, instance=0):
        self.section, self.name, self.label = section, name, label or name
        self.values = pfm.decode(data, name)
        self.defaults = defaults or pfm.defaults(name, instance)
        self.seen = set()

    def __getitem__(self, key):
        self.seen.add(key)
        return self.values[key]

    def get(self, key, status=CONVERTED, note=""):
        """The raw value, recorded with a status."""
        v = self[key]
        add(self.section, status, self.label, key, note, None if status == CONVERTED else v)
        return v

    def peek(self, key):
        return self.values[key]

    def changed(self, key):
        return self.values[key] != self.defaults.get(key)

    def drop(self, key, note=""):
        """Explicitly not converted: reported only when away from its default."""
        self.seen.add(key)
        if self.changed(key):
            add(self.section, DROPPED, self.label, key, note, self.values[key])

    def skip(self, key):
        """Read and deliberately ignored (no effect on the sound, such as a reserved byte)."""
        self.seen.add(key)

    def finish(self, note="", whole=False):
        """Reports what was not read and is away from its default: each parameter, or with
        whole=True one entry for the block (for features that are not converted at all)."""
        left = [k for k, v in self.values.items()
                if k not in self.seen and v != self.defaults.get(k) and not k.startswith("reserved")]
        if whole and left:
            add(self.section, DROPPED, self.label, "(block)", f"{note}; {len(left)} values away from defaults, e.g. "
                + ", ".join(left[:4]), len(left))
        else:
            for key in left:
                add(self.section, DROPPED, self.label, key, note, self.values[key])
        self.seen.update(self.values)


def summary(reports):
    """Totals over many reports: performances, parts by engine and target, and the parameters
    dropped or approximated most often, per engine (counting parts, or performances for
    performance-level values; not values)."""
    parts = Counter()
    dropped = defaultdict(Counter)
    approximated = defaultdict(Counter)
    todo = defaultdict(Counter)
    errors = []
    fm2_boxes = {"played": Counter(), "not_played": Counter()}  # Oscairn FM's boxes, by destination number
    va_blocked, va_parts = Counter(), []  # features neutralised for Oscairn VA; each VA Part's reason set
    pcm, host, mute, v1 = [], [], [], []  # each sample Part's reasons for org.oscairn.sampler (none: covered), missing host targets, why muted
    zencore_covs = []
    for r in reports:
        if r.error:
            errors.append({"source": r.source, "error": r.error})
        if getattr(r, "zencore", None):
            zencore_covs.append(r.zencore)
        for p in r.parts:
            parts[(p["engine"], p["target"] or "none")] += 1
            va_blocked.update({b["param"] for b in p.get("va_blocked", [])})
            if "va_blocked" in p:
                va_parts.append(frozenset(va_reason(b) for b in p["va_blocked"]))
            if "pcm_blocked" in p:
                pcm.append(frozenset(pcm_reason(b) for b in p["pcm_blocked"]))
                host.append(p.get("pcm_host_missing", ()))
                mute.append(p.get("pcm_unplayable"))
            if "pcm_v1" in p:
                v1.append(p["pcm_v1"])
            for kind in ("played", "not_played"):
                fm2_boxes[kind].update(p.get("fm2_boxes", {}).get(kind, ()))
            seen = set()
            for it in p["items"]:
                k = (it["status"], it["block"].split("[")[0] + ": " + it["param"])
                if k in seen:
                    continue
                seen.add(k)
                {DROPPED: dropped, APPROXIMATED: approximated, TODO: todo}[it["status"]][p["engine"]][k[1]] += 1
        seen = set()
        for it in r.items:
            k = (it["status"], it["block"].split("[")[0] + ": " + it["param"])
            if k not in seen:
                seen.add(k)
                {DROPPED: dropped, APPROXIMATED: approximated, TODO: todo}[it["status"]]["performance"][k[1]] += 1
    return {
        "performances": len(reports),
        "errors": errors,
        "parts": [{"engine": e, "target": t, "count": n} for (e, t), n in sorted(parts.items())],
        "dropped": {e: c.most_common() for e, c in sorted(dropped.items())},
        "approximated": {e: c.most_common() for e, c in sorted(approximated.items())},
        "todo": {e: c.most_common() for e, c in sorted(todo.items())},
        "va_blocked": va_blocked.most_common(),
        "va": va_summary(va_parts),
        "pcm": pcm_summary(pcm, host, mute) if pcm else None,
        "pcm_v1": pcm_v1_summary(v1) if v1 else None,
        "fm2_boxes": {k: sorted(c.items()) for k, c in fm2_boxes.items()} if any(fm2_boxes.values()) else None,
        "zencore": _merge_zencore(zencore_covs) if zencore_covs else None,
    }


# Reasons whose value says which feature it is (a filter type, a box's destination): ranked per value.
_BY_VALUE = ("fil_type", "xa_control", "boxN_src", "boxN_dst", "boxN_bank", "boxN_curve")
_VA_BY_VALUE = ("Filter1FilterType", "Filter2FilterType", "BoxNControllerSetSource",
                "BoxNControllerSetDestination", "BoxNControllerSetCurveType")


def va_reason(b):
    """An AN-X blocker as one reason to rank: the engine's parameter id (boxes as BoxN), with the value where it names the feature."""
    pid = re.sub(r"^Box\d+", "BoxN", b["param"])
    return f"{pid}={b['value']}" if pid in _VA_BY_VALUE else pid


def va_summary(parts):
    """Coverage of AN-X Parts by org.oscairn.va from each Part's set of reasons: parts covered, best effort,
    then each reason with the parts it blocks and the parts it alone blocks (covered if it were built), and
    the commonest exact combinations."""
    blocks, alone = Counter(), Counter()
    for reasons in parts:
        blocks.update(reasons)
        if len(reasons) == 1:
            alone.update(reasons)
    covered = sum(not r for r in parts)
    return {"parts": len(parts), "covered": covered, "best_effort": len(parts) - covered,
            "reasons": sorted(([k, n, alone[k]] for k, n in blocks.items()), key=lambda x: (-x[2], -x[1], x[0])),
            "combinations": [[sorted(k), n] for k, n in Counter(r for r in parts if len(r) > 1).most_common(10)]}


def va_summary_text(s, top=25):
    lines = [f"AN-X parts on org.oscairn.va: {s['covered']} / {s['parts']} fully covered, {s['best_effort']} best effort"]
    lines.append("Reasons a part is not fully covered, parts it is the only reason for first (alone / blocks):")
    lines += [f"  {a:6} / {n:6}  {k}" for k, n, a in s["reasons"][:top]]
    if s["combinations"]:
        lines.append("Commonest combinations of two or more reasons:")
        lines += [f"  {n:6}  {' + '.join(k)}" for k, n in s["combinations"]]
    return "\n".join(lines)


def pcm_reason(b):
    """A blocker as one reason to rank: the engine's parameter id (boxes as boxN_), with the value where it names the feature."""
    pid = re.sub(r"^box\d+_", "boxN_", b["param"])
    return f"{pid}={b['value']}" if pid in _BY_VALUE else pid


def pcm_summary(parts, host=(), mute=()):
    """Coverage of sample Parts by org.oscairn.sampler from each Part's set of reasons: parts covered, then each reason with the
    parts it blocks and the parts it alone blocks (covered if it were built), the commonest exact combinations, and the
    host targets the converter lacks (`host`: each Part's names) with the parts they affect; `mute`: why each Part is muted
    (None: it plays), counted by class, the rest of the uncovered parts being best effort."""
    blocks, alone = Counter(), Counter()
    for reasons in parts:
        blocks.update(reasons)
        if len(reasons) == 1:
            alone.update(reasons)
    return {"parts": len(parts), "covered": sum(not r for r in parts),
            "reasons": sorted(([k, n, alone[k]] for k, n in blocks.items()), key=lambda x: (-x[2], -x[1], x[0])),
            "combinations": [[sorted(k), n] for k, n in Counter(r for r in parts if len(r) > 1).most_common(10)],
            "host_missing": Counter(name for names in host for name in set(names)).most_common(),
            "unplayable": Counter(m for m in mute if m).most_common()}


def pcm_summary_text(s, top=25):
    muted = sum(n for _, n in s.get("unplayable", ()))
    lines = [f"Sample parts on org.oscairn.sampler: {s['covered']} / {s['parts']} fully covered, {s['parts'] - s['covered'] - muted} best effort, "
             f"{muted} muted (boxes on host destinations do not count against the engine; those without a host target yet are under "
             "'host targets missing')"]
    lines += [f"  muted: {n:6}  {k}" for k, n in s.get("unplayable", ())]
    lines.append("Reasons a part is not fully covered, parts it is the only reason for first (alone / blocks):")
    lines += [f"  {a:6} / {n:6}  {k}" for k, n, a in s["reasons"][:top]]
    if s["combinations"]:
        lines.append("Commonest combinations of two or more reasons:")
        lines += [f"  {n:6}  {' + '.join(k)}" for k, n in s["combinations"]]
    if s.get("host_missing"):
        lines.append("Host targets missing (boxes on host destinations the converter cannot target yet), parts affected:")
        lines += [f"  {n:6}  {k}" for k, n in s["host_missing"][:top]]
    return "\n".join(lines)


def pcm_v1_summary(parts):
    """The sample engine's sounds over the Parts that have one ({"waveforms", "findings", "samples"} each): distinct samples
    and waveforms, the packs' bytes against the source files', the waveforms most sounds share, the findings by kind."""
    samples = {sid: (osp, loose) for p in parts for sid, osp, loose in p["samples"]}
    shared = Counter(w for p in parts for w in set(p["waveforms"]))
    return {"samples": len(samples), "osp_bytes": sum(o for o, _ in samples.values()), "loose_bytes": sum(n for _, n in samples.values()),
            "waveforms": len(shared), "shared": shared.most_common(10),
            "findings": Counter(f"{f['param']}: {f['why']}" for p in parts for f in p["findings"]).most_common()}


def pcm_v1_summary_text(s):
    lines = [f"Sample engine sounds: {s['samples']} distinct samples "
             f"in {s['osp_bytes']:,} bytes of packs ({s['loose_bytes']:,} as source files), {s['waveforms']} distinct waveforms"]
    lines += ["Waveforms most shared (sounds using it):"] + [f"  {n:6}  {w}" for w, n in s["shared"]]
    lines += ["Waveform and pack findings (elements):"] + [f"  {n:6}  {k}" for k, n in s["findings"]] if s["findings"] else []
    return "\n".join(lines)


def summary_text(s, top=25):
    lines = [f"Performances: {s['performances']}  errors: {len(s['errors'])}"]
    for e in s["errors"][:20]:
        lines.append(f"  error {e['source']}: {e['error']}")
    lines.append("Parts (engine -> target):")
    for p in s["parts"]:
        lines.append(f"  {p['engine']:6} -> {p['target']:22} {p['count']}")
    for title in ("dropped", "approximated", "todo"):
        for engine, rows in s[title].items():
            lines.append(f"{title.capitalize()} ({engine}): {len(rows)} parameters; parts affected, most first:")
            for name, n in rows[:top]:
                lines.append(f"  {n:6}  {name}")
    if s.get("va", {}).get("parts"):
        v = s["va"]
        lines.append(f"Analog parts on Oscairn VA: {v['covered']} / {v['parts']} fully covered, {v['parts'] - v['covered']} best effort")
    if s.get("va_blocked"):
        lines.append(f"Neutralised for Oscairn VA (best effort): {len(s['va_blocked'])} features; parts affected, most first:")
        lines += [f"  {n:6}  {name}" for name, n in s["va_blocked"][:top]]
    if s.get("pcm"):
        lines.append(pcm_summary_text(s["pcm"], top))
    if s.get("pcm_v1"):
        lines.append(pcm_v1_summary_text(s["pcm_v1"]))
    if s.get("fm2_boxes"):
        for kind in ("played", "not_played"):
            rows = s["fm2_boxes"][kind]
            lines.append(f"Oscairn FM boxes {kind.replace('_', ' ')}: {sum(n for _, n in rows)}; by destination number: "
                         + ", ".join(f"{d}: {n}" for d, n in rows))
    if s.get("zencore"):
        from .sources.roland import zencore as _zc
        lines.append(_zc.format_coverage(s["zencore"]))
    return "\n".join(lines)


def _merge_zencore(coverages):
    from .sources.roland import zencore as _zc
    return _zc.merge_coverage(coverages)
