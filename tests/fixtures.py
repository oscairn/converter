"""Synthetic performances built from the documented block layout (every value at its default
unless a test sets it). No file from any instrument is used."""
import copy
import os
import wave
from unittest import mock

from perfconv import oscairn, pcm, performance as converter, pfm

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


# The engines' coverage tools and samplepack are not in CI: these engines cover everything a Part uses.
COVERED = {"va_coverage": lambda text: [], "pcm_coverage": lambda text, store: [], "fm2_coverage": lambda text: []}


def convert(*args, **kw):
    """performance.convert with the stand-in coverage where the test gives none."""
    return converter.convert(*args, **{**COVERED, **kw})


def write_waves(folder, *numbers):
    """Preset waveforms `numbers`, each one short sample over every key, as an extraction holds them; the folder for --waves."""
    sfz, samples = os.path.join(folder, "sfz"), os.path.join(folder, "samples")
    os.makedirs(sfz)
    os.makedirs(samples)
    for n in numbers:
        with wave.open(os.path.join(samples, f"{n}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(bytes(2000))
        with open(os.path.join(sfz, f"{n:04d} Wave.sfz"), "w") as f:
            f.write(f"<region> sample=../samples/{n}.wav lokey=0 hikey=127 pitch_keycenter=60\n")
    return sfz


class FakePacks(pcm.Packs):
    """Packs without samplepack's tool: a sample's id is its file's SHA-256 and its pack the file itself."""

    def __init__(self):
        self.ids, self.by_id, self.source, self.checked, self.seconds, self.verify = {}, {}, {}, set(), 0.0, False

    def record(self, path):
        if path not in self.ids:
            sid = oscairn._sha256_file(path)
            self.ids[path] = (sid, path)
            self.by_id[sid] = self.source[sid] = path
        return self.ids[path]


def stand_in_engines(test):
    """For a test of the command line: the same stand-ins in place of the tools it looks for."""
    for name, stand_in in (("va.find_tool", lambda explicit: "vcbench"), ("va.Coverage", lambda tool: COVERED["va_coverage"]),
                           ("pcm.find_tool", lambda explicit: "pcbench"), ("pcm.Coverage", lambda tool: COVERED["pcm_coverage"]),
                           ("fm2.find_tool", lambda explicit: "fmbench"), ("fm2.Coverage", lambda tool: COVERED["fm2_coverage"]),
                           ("targets.oscairn_engines._packs", lambda args: FakePacks())):
        p = mock.patch("perfconv." + name, stand_in)
        p.start()
        test.addCleanup(p.stop)
