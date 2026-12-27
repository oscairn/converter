"""Where the converter finds the audio of a waveform.

The converter reads no sample data itself. A *wave provider* is a folder holding one SFZ file
per waveform, named by the waveform's number (`0002 Name.sfz`: four digits, a space, any
name), whose regions name the waveform's samples (relative to the SFZ's folder, or to its
`default_path`). Whatever decodes the samples on the user's machine writes that folder; the
converter then maps elements and drum keys onto those regions.

Providers: `--waves` for preset waveforms (Wave Select 0) and `--user-waves` for user
waveforms (Wave Select 1). A *wave index* (`--wave-index`) covers any Wave Select, libraries
included: a JSON file {"waveforms": [{"wave_select": s, "number": n, "sfz": path}, ...]} with
each path relative to the index file.
"""
import json
import os
import re

_OPCODE = re.compile(r"(\w+)=(.*?)(?=\s+\w+=|$)")


def parse_sfz(text):
    """SFZ text -> (control opcodes, [region opcodes with global, master and group opcodes merged in])."""
    text = re.sub(r"//[^\n]*", "", text)
    control, levels, regions, current = {}, {"global": {}, "master": {}, "group": {}}, [], None
    for token in re.split(r"(<\w+>)", text):
        token = token.strip()
        if not token:
            continue
        if token.startswith("<"):
            header = token[1:-1]
            if header == "region":
                current = {k: v for level in levels.values() for k, v in level.items()}
                regions.append(current)
            elif header in levels:  # a header starts its level and the ones inside it afresh
                for inner in list(levels)[list(levels).index(header):]:
                    levels[inner] = {}
                current = levels[header]
            elif header == "control":
                current = control
            else:
                current = None
            continue
        if current is None:
            continue
        for line in token.splitlines():
            for k, v in _OPCODE.findall(line.strip()):
                current[k] = v.strip()
    return control, regions


class Provider:
    def __init__(self, folder):
        self.folder = os.path.abspath(folder)
        self.files = {}
        for name in os.listdir(self.folder):
            m = re.match(r"(\d{1,5}) .*\.sfz$", name)
            if m:
                self.files.setdefault(int(m.group(1)), name)
        self._cache = {}

    def regions(self, number):
        """The waveform's regions, each with an absolute `sample` path; None if not provided."""
        if number not in self.files:
            return None
        if number not in self._cache:
            path = os.path.join(self.folder, self.files[number])
            with open(path, encoding="utf-8", errors="replace") as f:
                control, regions = parse_sfz(f.read())
            base = os.path.normpath(os.path.join(os.path.dirname(path), control.get("default_path", "")))
            for r in regions:
                if "sample" in r:
                    r["sample"] = os.path.normpath(os.path.join(base, r["sample"].replace("\\", "/")))
            self._cache[number] = regions
        return self._cache[number]

    def name(self, number):
        f = self.files.get(number)
        return f[:-4].split(" ", 1)[1] if f else None


class Index(Provider):
    """A wave index: one SFZ per (Wave Select, Wave Number)."""

    def __init__(self, path):
        self.folder = os.path.dirname(os.path.abspath(path))
        with open(path, encoding="utf-8") as f:
            entries = json.load(f)["waveforms"]
        self.files = {(int(e["wave_select"]), int(e["number"])): e["sfz"] for e in entries}
        self.names = {(int(e["wave_select"]), int(e["number"])): e.get("name") for e in entries}
        self._cache = {}

    def name(self, key):
        return self.names.get(key)


class Waves:
    """The providers for one run, by Wave Select."""

    def __init__(self, preset=None, user=None, indexes=()):
        self.preset = Provider(preset) if preset else None
        self.user = Provider(user) if user else None
        self.indexes = [Index(i) for i in indexes]

    def regions(self, select, number):
        """(regions or None, why not)"""
        for index in self.indexes:
            r = index.regions((select, number))
            if r is not None:
                return r, ""
        if select == 0:
            p = self.preset
            if p is None:
                return None, "no preset wave provider given (--waves)"
        elif select == 1:
            p = self.user
            if p is None:
                return None, "no user wave provider given (--user-waves)"
        else:
            return None, f"library waveform {select}:{number} is in no wave index (--wave-index)"
        r = p.regions(number)
        return (r, "") if r is not None else (None, f"waveform {number} is not in the provider")
