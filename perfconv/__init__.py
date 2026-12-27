"""Converts instrument performances and patches into Oscairn content."""
import importlib

_ALIASES = {
    # Yamaha maker family
    "arp": ".sources.yamaha.arp",
    "awm2": ".sources.yamaha.awm2",
    "controls": ".sources.yamaha.controls",
    "dx7": ".sources.yamaha.dx7",
    "fmx": ".sources.yamaha.fmx",
    "levels": ".sources.yamaha.levels",
    "lfo": ".sources.yamaha.lfo",
    "liveset": ".sources.yamaha.liveset",
    "motion": ".sources.yamaha.motion",
    "performance": ".sources.yamaha.performance",
    "pfm": ".sources.yamaha.pfm",
    "scenes": ".sources.yamaha.scenes",
    "setlist": ".sources.yamaha.setlist",
    "userwaves": ".sources.yamaha.userwaves",
    "waves": ".sources.yamaha.waves",
    # Roland maker family
    "d50": ".sources.roland.d50",
    # Acoustic piano formats
    "piano_sfz": ".sources.piano.sfz",
    "piano_dspreset": ".sources.piano.dspreset",
    "piano_sf2": ".sources.piano.sf2",
    # Electric piano formats
    "ep": ".sources.ep",
}


def __getattr__(name):
    target = _ALIASES.get(name)
    if target is not None:
        return importlib.import_module(target, __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
