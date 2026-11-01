"""Patches for Oscairn Analog (org.oscairn.analog, a Surge XT fork): the plugin's state is a
Surge patch, "sub3" + u32 XML size + six u32 wavetable sizes (all little-endian) + the XML.

Patches start from `templates/analog-init.xml`, the init patch the plugin saves for a new
instance (its metadata marks it CC0). Parameters are set by their Surge storage names in
Surge's own units; modulation routings are added as children of their destination.
"""
import os
import struct
import xml.etree.ElementTree as ET

TEMPLATE = os.path.join(os.path.dirname(__file__), "templates", "analog-init.xml")

# Parameters newer than the template, with their storage type (0 int, 2 float). A plugin loads
# a patch without them at their defaults, so they are written only when set.
NEWER = {"a_keyon_delay": 2, "a_portamento_octave_limit": 0, "a_noise_tilt": 2, "a_noise_tilt_freq": 2}

# Surge modulation sources (enum modsources) the converter uses, and how patches number them:
# voice LFOs 7-12 were added after the scene LFOs and are stored after the last source.
MS = {"velocity": 1, "keytrack": 2, "ampeg": 15, "filtereg": 16, "lfo1": 17, "slfo1": 29,
      "random_bipolar": 37, "alternate_bipolar": 39}
N_MODSOURCES, LFO7, SLFO1 = 47, 23, 29


def streamed_source(ms):
    added = SLFO1 - LFO7
    if LFO7 <= ms < SLFO1:
        return N_MODSOURCES - added + ms - LFO7
    if SLFO1 <= ms < N_MODSOURCES:
        return ms - added
    return ms


def _num(v, kind):
    return str(int(round(v))) if kind == "0" else f"{float(v):.14f}"


class Patch:
    def __init__(self, name="Init"):
        with open(TEMPLATE, encoding="utf-8") as f:
            self.root = ET.fromstring(f.read())
        self.params = self.root.find("parameters")
        self.root.find("meta").set("name", name)
        self.root.find("meta").set("category", "Converted")
        self.root.find("meta").set("author", "")
        self.root.find("meta").set("license", "")

    def _el(self, name):
        el = self.params.find(name)
        if el is None:
            if name not in NEWER:
                raise KeyError(f"no parameter {name} in the patch")
            el = ET.SubElement(self.params, name, {"type": str(NEWER[name]), "value": "0"})
        return el

    def get(self, name):
        el = self._el(name)
        return float(el.get("value"))

    def set(self, name, value, **attrs):
        """Sets a value (and attributes such as deactivated=0, deform_type=2, temposync=1)."""
        el = self._el(name)
        el.set("value", _num(value, el.get("type")))
        for k, v in attrs.items():
            el.set(k, str(int(v)) if isinstance(v, (bool, int)) else str(v))

    def set_type(self, name, kind, value):
        el = self._el(name)
        el.set("type", str(kind))
        self.set(name, value)

    def modulate(self, source, target, depth):
        """A routing from a modulation source (enum modsources) to a scene parameter, depth in
        the target's units (Surge stores 0..1 depth times the parameter's range)."""
        ET.SubElement(self._el(target), "modrouting",
                      {"source": str(streamed_source(source)), "depth": f"{float(depth):.14f}",
                       "muted": "0", "source_index": "0"})

    def option(self, name):
        """Turns on a patch-level engine option (nonparamconfig child with v=1)."""
        cfg = self.root.find("nonparamconfig")
        el = cfg.find(name)
        if el is None:
            el = ET.SubElement(cfg, name)
        el.set("v", "1")

    def xml(self):
        return b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>' + ET.tostring(self.root, encoding="utf-8", xml_declaration=False)

    def state(self):
        x = self.xml()
        return b"sub3" + struct.pack("<7I", len(x), 0, 0, 0, 0, 0, 0) + x


def parse_state(data):
    """Inverse of Patch.state, for tests and checks: the patch's XML root."""
    if data[:4] != b"sub3":
        raise ValueError("not a sub3 patch")
    size = struct.unpack_from("<I", data, 4)[0]
    return ET.fromstring(data[32:32 + size])
