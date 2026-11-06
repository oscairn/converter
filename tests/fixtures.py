"""Synthetic performances built from the documented block layout (every value at its default
unless a test sets it). No file from any instrument is used."""
import copy

from perfconv import pfm

D = pfm.default_block


def lane(prefix):
    return {"l1": D(prefix + ".lane1"), "l2": D(prefix + ".lane2"), "seq": [D(prefix + ".laneseq") for _ in range(8)]}


def common(name="Test Performance"):
    c = {"name": pfm.encode(name, "common.name"), "c1": D("common.c1"), "c2": D("common.c2"), "ctrl": D("common.ctrl"),
         "ins": [D("common.ins.0"), D("common.ins.1")]}
    for k in ("arp", "reverb", "variation", "rotary", "meq", "mfx", "msq", "superknob", "ad", "usb", "sklane"):
        c[k] = D("common." + k)
    c["skseq"] = [D("common.skseq") for _ in range(8)]
    c["scenes"] = [{"s1": D("common.scene1"), "s2": D("common.scene2")} for _ in range(8)]
    c["knobnames"] = [D("common.knobname") for _ in range(8)]
    c["ctrlbox"] = [D("common.ctrlbox") for _ in range(32)]
    c["lanes"] = [lane("common") for _ in range(4)]
    return c


def part(engine, name="Part", elements=1):
    p = {"hdr": 1, "engine": engine, "name": pfm.encode(name, "part.name")}
    for k in ("p1", "p2", "p3"):
        p[k] = D("part." + k)
    p["ins"] = [D("part.ins.0"), D("part.ins.1")]
    for k in ("arp", "lfo", "zone", "keyctrl"):
        p[k] = D("part." + k)
    p["scenes"] = [D("part.scene") for _ in range(8)]
    p["knobnames"] = [D("part.knobname") for _ in range(8)]
    p["ctrlbox"] = [D("part.ctrlbox") for _ in range(16)]
    p["lanes"] = [lane("part") for _ in range(4)]
    if engine == 0:
        p["elements"] = [{k: D("el." + k, i) for k in ("e1", "osc", "amp", "pitch", "filter")} for i in range(elements)]
    elif engine == 1:
        p["keys"] = [D("drum.key") for _ in range(73)]
    elif engine == 2:
        p["fmx"] = {"common": D("fmx.common"), "filter": D("fmx.filter"),
                    "op": [{"sw": D("fmx.opsw"), "op": D("fmx.op")} for _ in range(8)]}
    elif engine == 3:
        p["anx"] = {"common": D("anx.common"), "osc": [{"sw": D("anx.oscsw"), "osc": D("anx.osc", i)} for i in range(3)],
                    "filt": [{"sw": D("anx.filtsw"), "filt": D("anx.filt", i)} for i in range(2)], "fold": D("anx.fold")}
    return p


def performance(*parts, name="Test Performance"):
    return {"common": common(name), "parts": list(parts)}


def set_values(tree, path, block, **values):
    """Sets named values in tree[path...] (a raw block), keys given with spaces as underscores
    or through a dict in `values['_']`."""
    named = dict(values.pop("_", {}))
    named.update({k.replace("_", " "): v for k, v in values.items()})
    *head, last = path
    node = tree
    for h in head:
        node = node[h]
    node[last] = pfm.encode(named, block, node[last])
    return tree
