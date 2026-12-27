"""Oscairn documents: Performances (format 14), Sounds (format 9) and library archives (format 4).

Formats: oscairn/docs/performance-format.md and docs/library-archive.md (RFC 0021, RFC 0006, RFC 0050).
Documents are written compactly, as Oscairn writes them; `info.hash` is computed as Oscairn
computes it: SHA-256 over the document without its info object, a newline, then each file
under nodes/ as "<path> <sha256>\\n" in path order.
"""
import hashlib
import inspect
import io
import json
import os
import platform
import re
import shutil
import zipfile

PERFORMANCE_VERSION = 14
SOUND_VERSION = 9
LIBRARY_VERSION = 4
MAJOR = {"root": 0, "scale": [0, 2, 4, 5, 7, 9, 11]}  # a Performance's key, C major by default


def stable_id(*parts):
    """A 16-hex-digit ID derived from where an item came from, so converting again keeps it."""
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]


def pads():
    return {"bank": 0, "banks": [[{"note": (36 + 16 * b + i) % 128, "channel": -1, "velocity": 0, "pressure": "poly"}
                                  for i in range(16)] for b in range(8)]}


MAIN_OUTPUT = [{"id": 0, "channels": 2, "flags": 1}]  # one stereo main output


def node(key, name, plugin_id, version, path_hint, note_effect=False, assets=(), role=None, outputs=None,
         item_choices=None):
    """A plugin node: an instrument (notes in, stereo out) or a note effect (notes in and out).
    `role`: RFC 0016's node role (insertion-a, part-eq, reverb, arpeggiator ...) or None.
    `outputs`: an instrument's audio outputs as its build declares them (Oscairn refuses a node
    whose list differs; wires use the first, its main output); None: MAIN_OUTPUT.
    `item_choices`: RFC 0052 per-picker/filter-value model choices (omitted when empty)."""
    n = {"key": key, "name": name,
         "plugin": {"format": "clap", "id": plugin_id, "version": version, "pathHint": path_hint},
         "engine": key, "inputs": [], "outputs": [] if note_effect else [dict(o) for o in outputs or MAIN_OUTPUT],
         "noteInputs": 1, "noteOutputs": 1 if note_effect else 0, "assets": list(assets), "enabled": True,
         "sound": None}  # an instance of its own: no parts share one (RFC 0021 slice 3)
    if role:
        n["role"] = role
    if item_choices:
        n["itemChoices"] = list(item_choices)
    return n


def effect_node(key, name, plugin_id, version, path_hint, role=None, assets=(), item_choices=None):
    """An audio effect: stereo in and out, no notes."""
    n = node(key, name, plugin_id, version, path_hint, assets=assets, role=role, item_choices=item_choices)
    return {**n, "inputs": [{"id": 0, "channels": 2, "flags": 1}], "noteInputs": 0}


def model_asset(item_type, item_id, sha256):
    """An optional RFC 0052 model item reference for a node's `assets` list."""
    return {"library": "", "path": f"{item_type}:{item_id}", "sha256": sha256, "optional": True}


def asset(file_name, data):
    """A file a node uses, kept once by its hash: (reference for the node, path in an archive).
    Installing the archive copies it into the user's assets at the same path (RFC 0009)."""
    h = hashlib.sha256(data).hexdigest()
    path = f"{h[:16]}/{file_name}"
    return {"library": "user", "path": path, "sha256": h}, "Assets/" + path


def wire(kind, part, src, dst, fader, level=1, pan=0, mute=False, zones=(), send=0):
    w = {"kind": kind, "owner": "part", "part": part, "from": src, "to": dst, "fromPort": 0, "toPort": 0,
         "channels": [], "level": level, "pan": pan, "mute": mute, "solo": False, "zones": list(zones), "send": send,
         "split": 0, "lane": 0, "fader": fader, "enabled": True}
    return w


def wire_ref(w):
    """How a scene's `offWires` names a wire."""
    return {k: w[k] for k in ("kind", "part", "from", "to", "fromPort", "toPort", "send", "split", "lane", "fader")}


def part_wires(parts, nodes):
    """Every part's own wires, as Oscairn compiles them from its parts (it reads them as written,
    so they must agree with the parts): the input into the first node, node to node along main
    ports and notes, the last node to its output or into the bus it plays through with the part's
    level, pan and mute (its fader), and a wire per send into the bus with the send's level times
    the part's. A bus's entry is its first node, or for an empty bus where that bus plays.
    A node that sends parameter-target lanes alone (Oscairn LFO: neither audio nor notes out) gets its input and lets the part by.
    Chains are plain lists of node keys (no splits)."""
    by_key = {n["key"]: n for n in nodes}
    by_id = {p["id"]: p for p in parts}

    def entry(bus_id):
        bus = by_id[bus_id]
        first = next((k for k in bus["chain"] if by_key[k]["inputs"]), None)
        if first:
            return first
        return entry(bus["bus"]) if bus["bus"] else "output"

    wires = []
    for p in parts:
        kind = p["input"]["kind"]
        ends = [("input", kind == "audio", kind == "notes", p["input"]["zones"] if kind == "notes" else [])]
        for key in p["chain"]:
            n = by_key[key]
            for src, audio, notes, zones in ends:
                if audio and n["inputs"]:
                    wires.append(wire("audio", p["id"], src, key, False))
                if notes and n["noteInputs"]:
                    wires.append(wire("notes", p["id"], src, key, False, zones=zones))
            if not n["outputs"] and not n["noteOutputs"]:
                continue
            ends = [(key, bool(n["outputs"]), bool(n["noteOutputs"]), [])]
        for src, audio, _, _ in ends:
            if not audio:
                continue
            wires.append(wire("audio", p["id"], src, entry(p["bus"]) if p["bus"] else "output", True,
                              level=p["level"], pan=p["pan"], mute=p["mute"]))
            for s in p["sends"]:
                wires.append(wire("audio", p["id"], src, entry(s["bus"]), False, level=s["level"] * p["level"],
                                  mute=p["mute"], send=s["bus"]))
    return wires


def zone(keys=(0, 127), velocities=(1, 127), transpose=0):
    return {"keys": [int(keys[0]), int(keys[1])], "velocities": [velocities[0] / 127, velocities[1] / 127],
            "channels": 65535, "transpose": int(transpose), "curve": 1, "fixedVelocity": 0}


def info(item_id, name, description="", tags=()):
    return {"id": item_id, "name": name, "description": description, "tags": list(tags)[:32], "color": "",
            "revision": stable_id(item_id, "revision"), "parent": "", "hash": "", "origin": None}


def _compact(doc):
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def content_hash(doc, nodes_dir):
    """Oscairn's content hash of a document whose node files are already written."""
    text = _compact({**doc, "info": None}) + "\n"
    summary = text.replace(',"info":null', ',"info":', 1) + "\n"
    files = []
    if os.path.isdir(nodes_dir):
        for root, _, names in os.walk(nodes_dir):
            files += [os.path.join(root, n) for n in names]
    for f in sorted(files, key=lambda p: os.path.relpath(p, nodes_dir).split(os.sep)):
        summary += os.path.relpath(f, nodes_dir).replace(os.sep, "/") + " " + _sha256_file(f) + "\n"
    return hashlib.sha256(summary.encode()).hexdigest()


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# Instruments Oscairn hosts with their own sound contexts (oscairn.sound-contexts/draft-5); every
# other instrument (notes in, audio out, no audio in, no notes out) it wraps in a pool of prepared
# instances, whose snapshot is `pool 1`, and a native one refuses a pool. The converter asks each
# build it finds (perfconv/clapinfo.py); this set is only for an engine whose build is not here or
# not loadable here: the released builds of these speak draft 5.
NATIVE_CONTEXTS = frozenset({"org.oscairn.fm", "org.oscairn.va", "org.oscairn.sampler"})


def _quoted(name):
    """A name as C++'s std::quoted reads it, at most 63 bytes (Oscairn's limit for a pool sound)."""
    b = name.encode()[:63].decode(errors="ignore")
    return '"' + b.replace("\\", "\\\\").replace('"', '\\"') + '"'


class NodeState:
    """What a node saves: `state` (one plugin state) or `pool` (one prepared instance)."""

    def __init__(self, plugin_id, state, pool=False, name="Default"):
        self.plugin_id, self.state, self.pool, self.name = plugin_id, state, pool, name

    def write(self, folder):
        os.makedirs(folder, exist_ok=True)
        inner = folder
        if self.pool:
            with open(os.path.join(folder, "snapshot"), "w") as f:
                f.write("pool 1\n" + f"1 {_quoted(self.name)}\n" + "0\n" * 7 + "0 " * 16 + "\n")
            inner = os.path.join(folder, "0")
            os.makedirs(inner, exist_ok=True)
        with open(os.path.join(inner, "snapshot"), "w") as f:
            f.write("state 1\n")
        os.makedirs(os.path.join(inner, "state"), exist_ok=True)
        with open(os.path.join(inner, "state", "plugin.id"), "w") as f:
            f.write(self.plugin_id)
        with open(os.path.join(inner, "state", "state.clap"), "wb") as f:
            f.write(self.state if isinstance(self.state, bytes) else self.state.encode())


class ParameterState:
    """What a node saves for a plugin that keeps no state of its own: `state`, its parameters' values as "ID=value" lines."""

    def __init__(self, plugin_id, state):
        self.plugin_id, self.state = plugin_id, state

    def write(self, folder):
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "snapshot"), "w") as f:
            f.write("parameters 1\n" + self.state.replace("=", " "))


_ITEM_TYPE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")
_ITEM_HASH = re.compile(r"^[0-9a-f]{64}$")


def _validate_item_ref(item_type, item_id, sha256):
    if (len(item_type) > 128 or not _ITEM_TYPE.match(item_type)
            or not item_id or len(item_id.encode("utf-8")) > 64 or "\0" in item_id):
        raise ValueError(f"invalid model item reference: {item_type}:{item_id!r}")
    if not _ITEM_HASH.match(sha256):
        raise ValueError(f"invalid item sha256: {sha256!r}")


def item_dependencies(nodes):
    """Model item dependencies of `nodes` (RFC 0052): optional asset refs with an empty library
    and `<type ID>:<id>` path (excluding `sample:` and `waveform:`), plus any node `itemChoices`,
    deduplicated and sorted by (type, id, sha256), at most 4096."""
    seen = set()
    for n in nodes:
        for a in n.get("assets", ()):
            if not a.get("optional") or a.get("library", "") != "":
                continue
            path = a.get("path", "")
            if ":" not in path:
                continue
            item_type, item_id = path.split(":", 1)
            if item_type in ("sample", "waveform"):
                continue
            sha256 = a.get("sha256", "")
            _validate_item_ref(item_type, item_id, sha256)
            seen.add((item_type, item_id, sha256))
        for c in n.get("itemChoices", ()):
            item_type, item_id, sha256 = c.get("type", ""), c.get("id", ""), c.get("sha256", "")
            _validate_item_ref(item_type, item_id, sha256)
            seen.add((item_type, item_id, sha256))
    if len(seen) > 4096:
        raise ValueError("too many model item dependencies")
    return {"items": [{"type": t, "id": i, "sha256": h} for t, i, h in sorted(seen)]}


def write_item(folder, doc, node_states, document_name):
    """Writes a Performance (document_name performance.json) or Sound (sound.json) folder and
    fills in its content hash. node_states: {node key: NodeState}."""
    if os.path.exists(folder):
        shutil.rmtree(folder)
    os.makedirs(folder)
    nodes = os.path.join(folder, "nodes")
    for key, ns in node_states.items():
        ns.write(os.path.join(nodes, key))
    if doc.get("format") in ("oscairn.performance", "oscairn.sound"):
        doc["dependencies"] = item_dependencies(doc.get("nodes", ()))
    doc["info"]["hash"] = content_hash(doc, nodes)
    with open(os.path.join(folder, document_name), "w", encoding="utf-8") as f:
        f.write(_compact(doc) + "\n")
    return doc


def performance_doc(item_info, tempo, nodes, wires, parts):
    return {"format": "oscairn.performance", "version": PERFORMANCE_VERSION, "info": item_info, "libraries": [],
            "dependencies": item_dependencies(nodes),
            "transport": {"tempo": tempo, "clockSource": "internal"}, "audioInputs": [],
            "audioOutputs": [{"id": 0, "channels": 2, "flags": 0}], "nodes": nodes, "wires": wires,
            "parts": parts, "mappings": [], "pads": pads(), "key": dict(MAJOR), "master": {"level": 1.0, "pan": 0.0}, "scenes": [], "sceneUntouched": [],
            "scene": 0, "controls": [], "assignments": [], "lock": {"plugins": []}}


def sound_doc(item_info, *sound_nodes):
    """A Sound: its nodes, in chain order."""
    return {"format": "oscairn.sound", "version": SOUND_VERSION, "info": item_info, "libraries": [],
            "dependencies": item_dependencies(sound_nodes),
            "nodes": list(sound_nodes), "wires": [], "part": {"chain": [n["key"] for n in sound_nodes], "splits": []},
            "mappings": [], "controls": [], "assignments": [], "lock": {"plugins": []}}


def part(part_id, name, chain, zones, level=1, pan=0, source=None):
    return {"id": part_id, "name": name,
            "input": {"kind": "notes", "port": 0, "zones": zones, "devices": [], "maxNotes": 0, "reserve": 0, "priority": 0},
            "chain": chain, "splits": [], "output": 0, "level": level, "pan": pan, "mute": False, "solo": False,
            "bus": 0, "sends": [], "midiOut": {"devices": [], "channel": 0}, "key": None, "from": source}


_UNSAFE = re.compile(r"[^A-Za-z0-9 ._()+,&'#@!=-]")


def folder_name(name, item_id, suffix):
    base = _UNSAFE.sub("_", name).strip().lstrip(".") or "Untitled"
    return f"{base[:80]} {item_id}{suffix}"


MANIFEST_LIMIT = 16 << 20  # Oscairn refuses a larger library.json (format 4)
LISTING_LIMIT = 64 << 20  # or a larger part listing
ENTRY_LIMIT = 1 << 20  # or more files in a part listing
SIZE_LIMIT = 8 << 30  # default per-archive split budget for write_archives
MAX_INSTALLED = 256 << 30  # format 4 maximum installed bytes per package
MIN_BLOB = 1 << 20  # files under 1 MiB go in packs; up to CHUNK_SIZE each is one blob
CHUNK_SIZE = 16 << 20  # files larger than 16 MiB travel as 16 MiB chunks
MAX_CHUNKS_PER_FILE = 4096
FILE_LIMIT = MAX_CHUNKS_PER_FILE * CHUNK_SIZE  # 64 GiB max single file
MAX_PACK = 64 << 20  # max pack zip size
MAX_PACK_ENTRIES = 65_536  # max files per pack


def _item_files(root, item_path, packs=()):
    """An item's files under `root`, the assets its nodes use (`Assets/...`, written there) and `packs`: the
    Items/org.oscairn.sample-types.{sample,waveform}/ files its sounds use, in the order they use them."""
    out = list(packs)
    for r, _, names in os.walk(os.path.join(root, item_path)):
        out += [os.path.relpath(os.path.join(r, n), root).replace(os.sep, "/") for n in names if not n.startswith(".")]
    for doc in ("performance.json", "sound.json"):
        path = os.path.join(root, item_path, doc)
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                # only the user library's: another library's files are installed from its own package
                out += ["Assets/" + a["path"] for n in json.load(f).get("nodes", []) for a in n.get("assets", [])
                        if a.get("library", "user") == "user"]
    return out


# Samples (one-record packs, `Items/org.oscairn.sample-types.sample/<id>.osp`) and waveforms
# (`Items/org.oscairn.sample-types.waveform/<id>.owf`), the host's layout, named by their id alone and listed in the
# manifest's `files` like any file; no node lists them (the plugin reports its dependencies as `sample:<id>`,
# `waveform:<id>`). The device installs in entry order: every sample, grouped by sound in the order the sound uses them,
# then every waveform, then the other files, sorted. Defined once here.
SAMPLES = "Items/org.oscairn.sample-types.sample/"
WAVEFORMS = "Items/org.oscairn.sample-types.waveform/"
# Those two item types, as the host's types package org.oscairn.sample-types declares them (Oscairn's
# core/control/types/org.oscairn.sample-types/, byte for byte): an archive holding either carries them and names the
# package, published in the official repository, in `dependencies.packages`, as sample content does (docs/library-archive.md).
SAMPLE_TYPES = {f"Types/org.oscairn.sample-types/{kind}.json": (
    f'{{"format": "oscairn.type", "version": 1, "id": "org.oscairn.sample-types.{kind}", "name": "{kind.title()}", "plural": "{plural}",\n'
    f' "recognize": {{"extensions": [".{ext}"]}}, "storage": "content", "folder": "Items/org.oscairn.sample-types.{kind}", "identity": "content", "handler": "{kind}", "fields": []}}\n').encode()
    for kind, plural, ext in (("sample", "Samples", "osp"), ("waveform", "Waveforms", "owf"))}
SAMPLE_TYPES_PACKAGE = {"id": "org.oscairn.sample-types", "version": "1.0.2"}
# Model-pack packages published in the official repository, pinned to their minimum release versions
# (used when no repository is queried, or when a custom/local repository does not publish the pack).
MODEL_PACKAGES = {
    "org.oscairn.effects.yamaha": "0.4.1",
    "org.oscairn.effects.roland": "0.1.0",
    "org.oscairn.fm.yamaha": "0.1.1",
    "org.oscairn.sampler.yamaha": "0.1.1",
    "org.oscairn.sampler.roland": "0.1.0",
    "org.oscairn.va.yamaha": "0.1.1",
    "org.oscairn.va.roland": "0.1.0",
    "org.oscairn.organ.hammond": "0.1.1",
    "org.oscairn.organ.nord": "0.1.1",
    "org.oscairn.organ.roland": "0.1.1",
    "org.oscairn.organ.setbfree": "0.1.1",
}

_VENDOR_PACKAGE_ALIAS = {
    "boss": "roland",  # Boss pedals (OD-1, DS-1) ship in org.oscairn.effects.roland
}


def model_package_for(item_type, item_id):
    """The model-pack package ID providing `(item_type, item_id)`, or None if built-in or unknown."""
    leaf = item_id.rsplit(".", 1)[-1]
    vendor = leaf.split("-", 1)[0]
    vendor = _VENDOR_PACKAGE_ALIAS.get(vendor, vendor)
    if item_type.startswith("org.oscairn.effects.") and item_type.endswith("-model"):
        candidate = f"org.oscairn.effects.{vendor}"
    elif item_type in ("org.oscairn.fm.model", "org.oscairn.sampler.model", "org.oscairn.va.model"):
        candidate = f"{item_type.removesuffix('.model')}.{vendor}"
    elif item_type == "org.oscairn.organ.voicing":
        candidate = f"org.oscairn.organ.{vendor}"
    else:
        return None
    return candidate if candidate in MODEL_PACKAGES else None


def model_packages(used_items):
    """`dependencies.packages` entries for known model-pack packages referenced by `used_items`
    ({(type, id, sha256)})."""
    pkgs = {pkg_id for item_type, item_id, _ in used_items if (pkg_id := model_package_for(item_type, item_id))}
    return [{"id": pkg_id, "version": MODEL_PACKAGES[pkg_id]} for pkg_id in sorted(pkgs)]


def _in_order(paths):
    """Paths without repeats: the samples and the waveforms in their first order, then the others sorted."""
    seen = list(dict.fromkeys(paths))
    return [p for p in seen if p.startswith(SAMPLES)] + [p for p in seen if p.startswith(WAVEFORMS)] + \
        sorted(p for p in seen if not p.startswith((SAMPLES, WAVEFORMS)))


def _platform():
    """This device's platform as Oscairn names it (macos-arm64, linux-x86_64 ...)."""
    system = {"Darwin": "macos", "Windows": "windows"}.get(platform.system(), platform.system().lower())
    machine = {"aarch64": "arm64", "amd64": "x86_64"}.get(platform.machine().lower(), platform.machine().lower())
    return f"{system}-{machine}"


def _build_files(build):
    """A plugin build's files as Oscairn packs and hashes them: [(path in the bundle, file)], a
    single-file build as [("", build)]; hidden files left out, links refused."""
    if os.path.isfile(build) and not os.path.islink(build):
        return [("", build)]
    out = []
    for r, dirs, names in os.walk(build):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for n in dirs + names:
            if os.path.islink(os.path.join(r, n)):
                raise ValueError(f"a link in a plugin build: {os.path.join(r, n)}")
        out += [(os.path.relpath(os.path.join(r, n), build).replace(os.sep, "/"), os.path.join(r, n))
                for n in names if not n.startswith(".")]
    return sorted(out, key=lambda e: e[0].split("/"))


def build_digest(build):
    """A build's digest as a Performance's lock and an archive's manifest give it: a file's SHA-256,
    or for a bundle the SHA-256 of each file's path and SHA-256, one per line, in path order."""
    files = _build_files(build)
    if files == [("", build)]:
        return _sha256_file(build)
    return hashlib.sha256("".join(f"{r}\n{_sha256_file(f)}\n" for r, f in files).encode()).hexdigest()


def _used(root, items):
    """{(format, ID, version)} of every plugin the items' nodes use."""
    used = set()
    for it in items:
        for doc in ("performance.json", "sound.json"):
            p = os.path.join(root, it[3], doc)
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    used |= {(n["plugin"]["format"], n["plugin"]["id"], n["plugin"]["version"]) for n in json.load(f).get("nodes", [])}
    return used


def _used_items(root, items):
    """{(type, id, sha256)} of every model item dependency the items' documents declare."""
    used = set()
    for it in items:
        for doc in ("performance.json", "sound.json"):
            p = os.path.join(root, it[3], doc)
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    for dep in json.load(f).get("dependencies", {}).get("items", ()):
                        used.add((dep["type"], dep["id"], dep["sha256"]))
    return used


def plugin_packages(used, used_items=()):
    """write_archive's `dependencies` for plugins published each in a package of its own ID and version,
    plus any model-pack packages their items reference."""
    by_id = {pid: {"id": pid, "version": version} for _, pid, version in sorted(used)}
    for pkg in model_packages(used_items):
        by_id.setdefault(pkg["id"], pkg)
    return [by_id[k] for k in sorted(by_id)]


def _call_dependencies(dependencies, used, used_items):
    params = list(inspect.signature(dependencies).parameters.values())
    accepts_two = len(params) >= 2 or any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    if accepts_two:
        return list(dependencies(used, used_items))
    return list(dependencies(used)) + model_packages(used_items)


def _plugin_entries(used, builds):
    """Format 4 plugin declarations and build parts for each CLAP plugin in `used` that
    `builds` ({plugin ID: path}) has, as this device's build."""
    plugins, by_bundle, here = [], {}, _platform()
    for fmt, pid, version in sorted(used):
        build = (builds or {}).get(pid)
        if fmt != "clap" or not build:
            continue
        leaf = os.path.basename(os.path.normpath(build))
        plugins.append({"format": fmt, "id": pid, "version": version, "name": os.path.splitext(leaf)[0]})
        part_rec = by_bundle.get((here, leaf))
        if part_rec is None:
            part_files = {leaf + ("/" + r if r else ""): f for r, f in _build_files(build)}
            part_rec = {"platform": here, "license": "NOASSERTION", "source": None, "builds": [], "files": part_files}
            by_bundle[(here, leaf)] = part_rec
        part_rec["builds"].append({"format": fmt, "id": pid, "version": version, "path": leaf,
                                   "sha256": build_digest(build), "signatures": []})
    return plugins, list(by_bundle.values()), {}


def _read_source(src):
    if isinstance(src, bytes):
        return src
    if isinstance(src, tuple):
        path, offset, length = src
        with open(path, "rb") as f:
            f.seek(offset)
            return f.read(length)
    with open(src, "rb") as f:
        return f.read()


def _source_size(src):
    return len(src) if isinstance(src, bytes) else os.path.getsize(src)


def _group_key(path, item_paths):
    for item_path in item_paths:
        if path.startswith(item_path + "/"):
            return item_path
    return path.split("/", 1)[0] if "/" in path else ""


def _write_part(entries, blobs, item_paths=()):
    """Packs one format 4 part's files into `blobs` ({sha256: (source, compress_type)}) and
    returns (listing_ref, installed_bytes). `entries`: [(rel_path, file_path_or_bytes)]."""
    if len(entries) > ENTRY_LIMIT:
        raise ValueError(f"too many files for one part ({len(entries)} > {ENTRY_LIMIT})")
    listed = []  # [(rel_path, sha256, size, travel_kind, travel_data)]
    small = {}  # {group_key: [(rel_path, size, source)]}
    for rel, src in entries:
        size = _source_size(src)
        if size > FILE_LIMIT:
            raise ValueError(f"Oscairn reads no file over {FILE_LIMIT} bytes: {rel}")
        if size < MIN_BLOB:
            sha = hashlib.sha256(src).hexdigest() if isinstance(src, bytes) else _sha256_file(src)
            small.setdefault(_group_key(rel, item_paths), []).append((rel, size, src))
            listed.append((rel, sha, size, "pack", None))
        elif size <= CHUNK_SIZE:
            sha = hashlib.sha256(src).hexdigest() if isinstance(src, bytes) else _sha256_file(src)
            blobs.setdefault(sha, (src, zipfile.ZIP_DEFLATED))
            listed.append((rel, sha, size, "whole", None))
        else:
            file_hash = hashlib.sha256()
            chunks = []
            offset = 0
            if isinstance(src, bytes):
                while offset < size:
                    piece = src[offset:offset + CHUNK_SIZE]
                    file_hash.update(piece)
                    ch = hashlib.sha256(piece).hexdigest()
                    blobs.setdefault(ch, (piece, zipfile.ZIP_DEFLATED))
                    chunks.append(ch)
                    offset += len(piece)
            else:
                with open(src, "rb") as f:
                    while offset < size:
                        piece = f.read(CHUNK_SIZE)
                        if not piece:
                            break
                        file_hash.update(piece)
                        ch = hashlib.sha256(piece).hexdigest()
                        blobs.setdefault(ch, ((src, offset, len(piece)), zipfile.ZIP_DEFLATED))
                        chunks.append(ch)
                        offset += len(piece)
            listed.append((rel, file_hash.hexdigest(), size, "chunks", chunks))

    packs = []
    pack_index = {}  # {pack_sha256: index}
    pack_of = {}  # {rel_path: pack_index}

    def flush(batch):
        if not batch:
            return
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as pz:
            for rel, _, src in batch:
                pz.writestr(zipfile.ZipInfo(rel, _EPOCH), _read_source(src), zipfile.ZIP_DEFLATED)
        pack_bytes = buf.getvalue()
        if len(pack_bytes) > MAX_PACK:
            raise ValueError(f"pack exceeds {MAX_PACK} bytes")
        psha = hashlib.sha256(pack_bytes).hexdigest()
        idx = pack_index.get(psha)
        if idx is None:
            idx = len(packs)
            pack_index[psha] = idx
            packs.append({"sha256": psha, "size": len(pack_bytes)})
            blobs.setdefault(psha, (pack_bytes, zipfile.ZIP_STORED))
        for rel, _, _ in batch:
            pack_of[rel] = idx

    for key in sorted(small):
        batch, est = [], 22
        for item in small[key]:
            rel, size, _ = item
            entry_cost = 76 + 2 * len(rel.encode("utf-8")) + size
            if batch and (est + entry_cost > MAX_PACK or len(batch) >= MAX_PACK_ENTRIES):
                flush(batch)
                batch, est = [], 22
            batch.append(item)
            est += entry_cost
        flush(batch)

    files_json = []
    installed = 0
    for rel, sha, size, kind, data in listed:
        installed += size
        rec = {"path": rel, "sha256": sha, "size": size}
        if kind == "pack":
            rec["pack"] = pack_of[rel]
        elif kind == "chunks":
            rec["chunks"] = data
        files_json.append(rec)

    listing = {"format": "oscairn.part", "version": 1, "files": files_json}
    if packs:
        listing["packs"] = packs
    listing_bytes = (_compact(listing) + "\n").encode("utf-8")
    if len(listing_bytes) > LISTING_LIMIT:
        raise ValueError(f"part listing exceeds {LISTING_LIMIT} bytes")
    lsha = hashlib.sha256(listing_bytes).hexdigest()
    blobs.setdefault(lsha, (listing_bytes, zipfile.ZIP_DEFLATED))
    return {"sha256": lsha, "size": len(listing_bytes)}, installed


def read_part(z, part):
    """Reads every file of a format 4 part from an open ZipFile `z`, verifying its listing and
    blob SHA-256 digests. Returns {rel_path: bytes} in listing order."""
    def blob(sha, size=None):
        data = z.read(f"blobs/{sha[:2]}/{sha}")
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError(f"blob digest mismatch: {sha}")
        if size is not None and len(data) != size:
            raise ValueError(f"blob size mismatch: {sha}")
        return data

    listing = json.loads(blob(part["listing"]["sha256"], part["listing"]["size"]))
    pack_zips = []
    for p in listing.get("packs", []):
        pack_zips.append(zipfile.ZipFile(io.BytesIO(blob(p["sha256"], p["size"]))))
    try:
        out = {}
        for f in listing["files"]:
            if "pack" in f:
                data = pack_zips[f["pack"]].read(f["path"])
            elif "chunks" in f:
                data = b"".join(blob(c) for c in f["chunks"])
            else:
                data = blob(f["sha256"], f["size"])
            if len(data) != f["size"] or hashlib.sha256(data).hexdigest() != f["sha256"]:
                raise ValueError(f"file digest or size mismatch: {f['path']}")
            out[f["path"]] = data
        return out
    finally:
        for pz in pack_zips:
            pz.close()


def read_archive(path):
    """Opens a format 4 `.olib` archive and returns (manifest, library_files) where
    `library_files` is {rel_path: bytes} for the library part."""
    with zipfile.ZipFile(path) as z:
        manifest = json.loads(z.read("library.json"))
        lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
        return manifest, read_part(z, lib_part)


def write_archive(path, library_id, name, root, items, plugins=None, packer=None, repositories=None, packs=None, dependencies=None,
                  release="1"):
    """Packs the given items (folders under `root`) into one format 4 library archive (RFC 0050).
    items: [(kind, id, name, path in the archive)]. `plugins`: {plugin ID: build path} of builds
    to carry, each one the items use. `packer`, instead: a function from {(format, ID, version)}
    used to (manifest `plugins`, build_parts, license_files), such as published.Plugins.packer.
    `repositories`: accepted for compatibility (format 4 carries repository URLs on
    `dependencies.packages`). `packs`: {item path: the sample and waveform files it uses, in order}.
    `dependencies`: a function from those to the packages the plugins need, for
    `dependencies.packages` (with the sample types package when the archive holds samples or
    waveforms; written when there are any). `release`: the package's own version; a re-issue needs a
    new one, as the engine keeps one set of files per version."""
    if not RELEASE.match(release):
        raise ValueError(f"release {release!r}: not a plainId (letters, digits, '.', '_', '-'; at most 64, not ending in '.')")
    rel = _in_order([f for it in items for f in _item_files(root, it[3], (packs or {}).get(it[3], ()))])
    used = _used(root, items)
    used_items = _used_items(root, items)
    packed, build_parts, license_files = packer(used) if packer else _plugin_entries(used, plugins)
    types = SAMPLE_TYPES if any(r.startswith((SAMPLES, WAVEFORMS)) for r in rel) else {}

    blobs = {}
    lib_entries = [(r, os.path.join(root, r)) for r in rel] + list(types.items())
    item_paths = tuple(it[3] for it in items)
    lib_listing, lib_installed = _write_part(lib_entries, blobs, item_paths=item_paths)

    safe_name = name[:128]
    parts = [{
        "kind": "library",
        "role": "required",
        "id": library_id,
        "version": release,
        "name": safe_name,
        "listing": lib_listing,
        "installed": lib_installed,
        "items": [{"kind": k, "id": i, "name": n, "path": p, "signatures": []} for k, i, n, p in items],
    }]

    total_installed = lib_installed
    for bp in build_parts:
        bp_entries = sorted(bp["files"].items(), key=lambda e: e[0].split("/"))
        bp_listing, bp_installed = _write_part(bp_entries, blobs)
        total_installed += bp_installed
        part_doc = {
            "kind": "build",
            "role": "required",
            "platform": bp["platform"],
            **({"license": bp["license"]} if bp.get("license") else {}),
            **({"source": bp["source"]} if bp.get("source") else {}),
            "listing": bp_listing,
            "installed": bp_installed,
            "builds": bp["builds"],
        }
        parts.append(part_doc)

    if license_files:
        lic_entries = sorted(license_files.items(), key=lambda e: e[0].split("/"))
        lic_listing, lic_installed = _write_part(lic_entries, blobs)
        total_installed += lic_installed
        parts.append({
            "kind": "licenses",
            "role": "required",
            "listing": lic_listing,
            "installed": lic_installed,
        })

    if total_installed > MAX_INSTALLED:
        raise ValueError(f"{path}: over Oscairn's 256 GiB for one package; split it (write_archives)")

    manifest = {
        "format": "oscairn.package",
        "version": LIBRARY_VERSION,
        "id": library_id,
        "name": safe_name,
        "release": release,
    }
    needs = (_call_dependencies(dependencies, used, used_items) if dependencies else model_packages(used_items))
    if types:
        needs.append(SAMPLE_TYPES_PACKAGE)
    if needs:
        by_id = {}
        for d in needs:
            by_id.setdefault(d["id"], d)
        manifest["dependencies"] = {"packages": [by_id[k] for k in sorted(by_id)]}
    manifest["plugins"] = packed
    manifest["parts"] = parts

    text = (_compact(manifest) + "\n").encode("utf-8")
    if len(text) > MANIFEST_LIMIT:
        raise ValueError(f"{path}: manifest exceeds 16 MiB; split it (write_archives)")

    tmp = path + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("library.json", _EPOCH), text, zipfile.ZIP_DEFLATED)
        for h in sorted(blobs):
            src, comp = blobs[h]
            z.writestr(zipfile.ZipInfo(f"blobs/{h[:2]}/{h}", _EPOCH), _read_source(src), comp)
    os.replace(tmp, path)
    return manifest


RELEASE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}(?<!\.)\Z")  # the package schema's plainId


_EPOCH = (1980, 1, 1, 0, 0, 0)  # every entry's time: the same content gives the same archive


def write_archives(base, library_id, name, root, groups, budget=LISTING_LIMIT * 3 // 4, plugins=None,
                   byte_budget=SIZE_LIMIT * 7 // 8, packer=None, repositories=None, packs=None, dependencies=None,
                   release="1"):
    """Packs groups of items (a Performance with its Sounds, kept together) into as few archives
    as fit Oscairn's manifest and size limits: `base.olib`, or `base 1.olib`, `base 2.olib` ...
    (a sample several groups use goes into each archive that needs it; the plugin builds are
    left out of `byte_budget`, which leaves room for them). Returns the paths."""
    chunks, current, size, entries, held = [], [], 0, 0, {}
    for group in groups:
        files = [f for it in group for f in _item_files(root, it[3], (packs or {}).get(it[3], ()))]
        cost = sum(len(f) + 72 for f in files) + sum(len(it[2]) + len(it[3]) + 64 for it in group)
        new = {f: os.path.getsize(os.path.join(root, f)) for f in files}
        if current and (size + cost > budget or entries + len(files) > ENTRY_LIMIT // 2 or
                        sum(held.values()) + sum(n for f, n in new.items() if f not in held) > byte_budget):
            chunks.append(current)
            current, size, entries, held = [], 0, 0, {}
        current += group
        size += cost
        entries += len(files)
        held.update(new)
    if current or not chunks:
        chunks.append(current)
    paths = []
    for k, items in enumerate(chunks, 1):
        one = len(chunks) == 1
        path = f"{base}.olib" if one else f"{base} {k}.olib"
        write_archive(path, library_id if one else stable_id(library_id, str(k)),
                      name if one else f"{name} ({k} of {len(chunks)})", root, items, plugins, packer, repositories, packs,
                      dependencies, release)
        paths.append(path)
    return paths
