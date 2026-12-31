"""Shared Oscairn plugin catalog and local-build Plugins base class.

Decouples the shared output/packaging/published core (`published.py`, `targets/oscairn_engines.py`)
from any individual maker's performance converter.
"""
import os
import sys

from . import effects, fm2, organ, oscairn, pcm, va

ARP_PLUGIN_ID = "org.oscairn.arpeggiator"
ARP_PLUGIN_FILE = "oscairn-arpeggiator.clap"
PIANO_PLUGIN_ID = "org.oscairn.piano"
PIANO_PLUGIN_FILE = "oscairn-piano.clap"
EP_PLUGIN_ID = "org.oscairn.ep"
EP_PLUGIN_FILE = "oscairn-ep.clap"
CLASSICAL_ORGAN_PLUGIN_ID = "org.oscairn.classical-organ"
CLASSICAL_ORGAN_PLUGIN_FILE = "oscairn-classical-organ.clap"
LA_PLUGIN_ID = "org.oscairn.la"
LA_PLUGIN_FILE = "oscairn-la.clap"
MATRIARCH_PLUGIN_ID = "org.oscairn.matriarch"
MATRIARCH_PLUGIN_FILE = "oscairn-matriarch.clap"

DEFAULT_VERSION = "0.1.0"  # for an engine whose build is not here, or not loadable on this machine
RELEASED = {
    va.PLUGIN_ID: "0.21.0",
    pcm.PLUGIN_ID: "0.16.0",
    fm2.PLUGIN_ID: "0.8.0",
    ARP_PLUGIN_ID: "0.4.1",
    organ.PLUGIN_ID: "0.3.3",  # engines whose current release is past DEFAULT_VERSION
    PIANO_PLUGIN_ID: "0.4.4",
    EP_PLUGIN_ID: "0.5.4",
    CLASSICAL_ORGAN_PLUGIN_ID: "0.7.4",
    LA_PLUGIN_ID: "0.1.8",
    MATRIARCH_PLUGIN_ID: "0.2.5",
    # the effect plugins as org.oscairn.effects 0.9.2 holds them
    effects.REVERB: "0.11.7",
    effects.EQ: "0.5.7",
    effects.DELAY: "0.6.7",
    effects.DYNAMICS: "0.7.7",
    effects.TREMOLO_ROTARY: "0.6.7",
    effects.CHORUS: "0.6.7",
    effects.AMP_CHAIN_PLUGIN: "0.6.7",
    effects.ROTARY: "0.5.7",
}
# The plugin versions whose formats the converter writes, by series (0.x: a new minor version may
# change them): --published takes the newest published release in its plugin's series.
SUPPORTED = {
    ARP_PLUGIN_ID: "0.4",
    va.PLUGIN_ID: "0.21",
    pcm.PLUGIN_ID: "0.16",
    fm2.PLUGIN_ID: "0.8",
    organ.PLUGIN_ID: "0.3",
    PIANO_PLUGIN_ID: "0.4",
    EP_PLUGIN_ID: "0.5",
    CLASSICAL_ORGAN_PLUGIN_ID: "0.7",
    LA_PLUGIN_ID: "0.1",
    MATRIARCH_PLUGIN_ID: "0.2",
    effects.EQ: "0.5",
    effects.DELAY: "0.6",
    effects.DYNAMICS: effects.DYNAMICS_SERIES,
    effects.REVERB: "0.11",
    effects.TREMOLO_ROTARY: "0.6",
    effects.CHORUS: effects.CHORUS_SERIES,
    effects.AMP_CHAIN_PLUGIN: effects.AMP_CHAIN_SERIES,
    effects.ROTARY: effects.ROTARY_SERIES,
}
PLUGIN_FILES = {
    ARP_PLUGIN_ID: ARP_PLUGIN_FILE,
    va.PLUGIN_ID: va.PLUGIN_FILE,
    pcm.PLUGIN_ID: pcm.PLUGIN_FILE,
    fm2.PLUGIN_ID: fm2.PLUGIN_FILE,
    organ.PLUGIN_ID: organ.PLUGIN_FILE,
    PIANO_PLUGIN_ID: PIANO_PLUGIN_FILE,
    EP_PLUGIN_ID: EP_PLUGIN_FILE,
    CLASSICAL_ORGAN_PLUGIN_ID: CLASSICAL_ORGAN_PLUGIN_FILE,
    LA_PLUGIN_ID: LA_PLUGIN_FILE,
    MATRIARCH_PLUGIN_ID: MATRIARCH_PLUGIN_FILE,
    effects.EQ: effects.PLUGIN_FILE,
    effects.DELAY: effects.PLUGIN_FILE,
    effects.DYNAMICS: effects.PLUGIN_FILE,
    effects.REVERB: effects.PLUGIN_FILE,
    effects.TREMOLO_ROTARY: effects.PLUGIN_FILE,
    effects.CHORUS: effects.PLUGIN_FILE,
    effects.AMP_CHAIN_PLUGIN: effects.PLUGIN_FILE,
    effects.ROTARY: effects.PLUGIN_FILE,
}
ENGINE_NAMES = {
    va.PLUGIN_ID: "Oscairn VA",
    pcm.PLUGIN_ID: "Oscairn Sampler",
    fm2.PLUGIN_ID: "Oscairn FM",
    organ.PLUGIN_ID: "Oscairn Organ",
    PIANO_PLUGIN_ID: "Oscairn Piano",
    EP_PLUGIN_ID: "Oscairn EP",
    CLASSICAL_ORGAN_PLUGIN_ID: "Oscairn Classical Organ",
    LA_PLUGIN_ID: "Oscairn LA",
    MATRIARCH_PLUGIN_ID: "Oscairn Matriarch",
}


class Plugins:
    """Where the engines are installed on this machine (pathHint) and their versions: {plugin ID:
    version} as the builds declare them (cli reads them, perfconv/clapinfo.py). `packed`: the
    archive carries the builds, so a hint names only the bundle, never a folder on this machine.
    `contexts`: {plugin ID: whether its build hosts its own sound contexts}, as the builds declare it.
    `outputs`: {plugin ID: its audio outputs}, as the builds declare them.
    `params`: {plugin ID: set of parameter IDs}, as the builds declare them."""

    def __init__(self, paths=None, versions=None, packed=False, contexts=None, outputs=None, params=None):
        self.paths, self.versions, self.packed, self.contexts = paths or {}, versions or {}, packed, contexts or {}
        self.outputs = outputs or {}
        self.params = {k: set(v) for k, v in (params or {}).items()}

    def version(self, plugin_id):
        return self.versions.get(plugin_id, RELEASED.get(plugin_id, DEFAULT_VERSION))

    def available(self, plugin_id):
        """Whether a node may use the plugin: local builds are named whether installed here or not."""
        return True

    def package_version(self, plugin_id):
        """The bundle/package version holding `plugin_id`, if known (e.g. '0.4.2' for org.oscairn.effects)."""
        return self.versions.get(effects.PACKAGE_ID) if plugin_id in effects.PACKAGE_PLUGINS else None

    def pooled(self, plugin_id):
        """Whether Oscairn wraps this instrument in a pool: unless its build hosts its own sound
        contexts (for a build not read here, oscairn.NATIVE_CONTEXTS says)."""
        return not self.contexts.get(plugin_id, plugin_id in oscairn.NATIVE_CONTEXTS)

    def hint(self, plugin_id):
        """The installed build, or where a CLAP would usually be installed (Oscairn then tries
        its plugin store, and opens a stand-in if the plugin is nowhere)."""
        if self.packed:  # Oscairn requires a hint; with no folder it falls through to its plugin store
            return PLUGIN_FILES[plugin_id]
        if plugin_id in self.paths:
            return self.paths[plugin_id]
        folder = os.path.expanduser("~/Library/Audio/Plug-Ins/CLAP") if sys.platform == "darwin" else os.path.expanduser("~/.clap")
        return os.path.join(folder, PLUGIN_FILES[plugin_id])

    def lock(self, nodes):
        """A document's lock entries for these nodes: none for local builds."""
        return []

    def repositories(self, used):
        """A library manifest's `pluginRepositories`: none for local builds."""
        return []

    def packages(self):
        """The repository packages a converted library needs: none for local builds."""
        return []

    def dependencies(self, used, used_items=()):
        """A library manifest's `dependencies.packages`: no plugin packages for local builds,
        but any model-pack packages their items reference."""
        return oscairn.model_packages(used_items)
