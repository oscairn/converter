"""Plugins as a package repository publishes them (Oscairn's RFC 0031): the converter's default.

A library built from real sounds names the published, signed plugin packages, never builds of
this machine. `Repository` reads a repository's signed root and index and its package files,
checked the way Oscairn checks them: the root's index key signed by the trusted root key, the
root signed by the index key (both over `oscairn-index-1\\0` and the signed bytes), the index and
every package file by the SHA-256 the root and index give, each package's manifest by its
publisher's key (`oscairn-archive-1\\0` and `library.json`) and each build by its digest and the
publisher's build signature (`oscairn-build-1\\0` and the format, ID, version, platform and digest,
each followed by `\\0`). `Plugins` picks a plugin's newest supported release, or a pinned one,
reads what it declares from this platform's published build (perfconv/clapinfo.py), and writes
nodes that name it by ID and version; its `packer` gives an archive every platform's published
build with its signatures.

Anything missing or not verifying raises `Unavailable`, which stops the run: nothing falls back
to a local build.
"""
import gzip
import hashlib
import json
import os
import re
import shutil
import urllib.request
import zipfile

from . import clapinfo, ed25519, oscairn, performance

OFFICIAL = "https://packages.oscairn.org"
# Oscairn's official repository's root key (github.com/oscairn/packages, repository-config.json).
OFFICIAL_ROOT_KEY = "6a7eceba0a34104fea44e99e8c904fc53f410b4ad7ee615bbb51bf6876630841"
SMALL = 64 << 20  # the most read of a root, its signature or an index
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_ADDRESS = re.compile(r"^https://[a-z0-9.-]+(:[0-9]{1,5})?(/[^/?#@\s]+)*$")  # library-archive.md's pluginRepositories


class Unavailable(Exception):
    """A plugin, a version or a repository that cannot be used as published."""


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _signed(key, message, signature):
    try:
        return ed25519.verify(bytes.fromhex(key), message, bytes.fromhex(signature))
    except (TypeError, ValueError):
        return False


def key_id(key):
    """A key's ID as Oscairn shows it: the first 16 hex digits of the SHA-256 of its 32 bytes."""
    return hashlib.sha256(bytes.fromhex(key)).hexdigest()[:16]


def version_key(version):
    """Dotted versions compared part by part, numbers as numbers (as Oscairn and the index builder do)."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"[.+-]", version)]


def supported(plugin_id, version):
    """Whether the converter writes states this version reads: one in the series performance.SUPPORTED names."""
    series = performance.SUPPORTED.get(plugin_id)
    return bool(series) and (version == series or version.startswith(series + "."))


class Repository:
    """A repository at an https:// address or in a folder, its root and index read and verified.
    `cache`: where package files are kept by their SHA-256 and unpacked."""

    def __init__(self, address, root_key, cache):
        self.address, self.web = address.rstrip("/"), address.startswith("https://")
        if self.web and not _ADDRESS.match(self.address):
            raise Unavailable(f"{address}: not a repository address as Oscairn lists one (https://, a lowercase host, "
                              "no user, query or fragment)")
        self.cache = os.path.abspath(os.path.expanduser(cache))
        root_bytes = self._read("repository.json")
        try:
            root, sigs = json.loads(root_bytes), json.loads(self._read("repository.sig"))
            index_key, named = root["indexKey"], root["index"]
            if root.get("format") != "oscairn.repository" or root.get("version") != 1:
                raise ValueError("not a version 1 repository root")
        except (ValueError, KeyError, TypeError) as e:
            raise Unavailable(f"{address}: its root cannot be read: {e}")
        if root.get("rootKey") != root_key:
            raise Unavailable(f"{address}: its root key {root.get('rootKey')} is not the one trusted ({root_key})")
        if not _signed(root_key, b"oscairn-index-1\0" + (str(index_key.get("key")) + "\n").encode(), str(index_key.get("signature"))):
            raise Unavailable(f"{address}: its index key is not signed by its root key")
        if not any(isinstance(s, dict) and s.get("key") == index_key["key"] and
                   _signed(index_key["key"], b"oscairn-index-1\0" + root_bytes, str(s.get("signature"))) for s in sigs):
            raise Unavailable(f"{address}: the signature over its root (repository.sig) does not verify")
        if not (_HEX64.match(str(named.get("sha256"))) and named.get("path") == f"index/{named['sha256']}.json.gz"):
            raise Unavailable(f"{address}: its root names its index wrongly")
        gz = self._read(named["path"])
        if hashlib.sha256(gz).hexdigest() != named["sha256"] or len(gz) != named.get("size"):
            raise Unavailable(f"{address}: its index is not the one its signed root names")
        self.index = json.loads(gzip.decompress(gz))
        if self.index.get("format") != "oscairn.repository-index" or self.index.get("repository") != root["repository"]:
            raise Unavailable(f"{address}: its index is not {root['repository']}'s")
        self.root = root

    def _open(self, where):
        if self.web:
            return urllib.request.urlopen(where, timeout=120)
        return open(where, "rb")

    def _read(self, path):
        where = f"{self.address}/{path}" if self.web else os.path.join(self.address, *path.split("/"))
        try:
            with self._open(where) as f:
                data = f.read(SMALL + 1)
        except OSError as e:
            raise Unavailable(f"{self.address}: {path} cannot be read: {e}")
        if len(data) > SMALL:
            raise Unavailable(f"{self.address}: {path} is too large")
        return data

    def blob(self, sha256, size):
        """A package file, by its SHA-256 and size: from the cache, else fetched there and checked."""
        if not _HEX64.match(sha256):
            raise Unavailable(f"{self.address}: the index names a package file wrongly: {sha256}")
        path = os.path.join(self.cache, "blobs", sha256)
        if os.path.isfile(path) and os.path.getsize(path) == size and _sha256_file(path) == sha256:
            return path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tail = f"{sha256[:2]}/{sha256}"
        if self.web:  # as Oscairn: the mirrors, the blob base, then the repository itself
            places = [f"{m.rstrip('/')}/blobs/{tail}" for m in self.root.get("mirrors", [])]
            places += [self.root["blobBase"] + tail] if str(self.root.get("blobBase", "")).startswith("https://") else []
            places.append(f"{self.address}/blobs/{tail}")
        else:
            places = [os.path.join(self.address, "blobs", sha256[:2], sha256)]
        problems = []
        for where in places:
            try:
                with self._open(where) as src, open(path + ".partial", "wb") as dst:
                    shutil.copyfileobj(src, dst)
                if os.path.getsize(path + ".partial") == size and _sha256_file(path + ".partial") == sha256:
                    os.replace(path + ".partial", path)
                    return path
                problems.append(f"{where}: not the file the index names")
            except OSError as e:
                problems.append(f"{where}: {e}")
        raise Unavailable(f"package file {sha256} cannot be fetched: " + "; ".join(problems))

    def release(self, package, version):
        """(the release's archive, its manifest), the manifest the one the index names and signed
        by the publisher's key the index names."""
        archive = self.blob(version["archive"]["sha256"], version["archive"]["size"])
        what = f"{package['id']} {version['version']}"
        with zipfile.ZipFile(archive) as z:
            manifest_bytes = z.read("library.json")
            try:
                sig = json.loads(z.read("library.sig"))
            except KeyError:
                raise Unavailable(f"{what} carries no package signature")
        if hashlib.sha256(manifest_bytes).hexdigest() != version["manifest"]["sha256"]:
            raise Unavailable(f"{what}: its manifest is not the one the index names")
        if not (isinstance(sig, dict) and _HEX64.match(str(sig.get("key"))) and key_id(sig["key"]) == package["publisher"]["key"]
                and _signed(sig["key"], b"oscairn-archive-1\0" + manifest_bytes, str(sig.get("signature")))):
            raise Unavailable(f"{what} is not signed by its publisher's key {package['publisher']['key']}")
        manifest = json.loads(manifest_bytes)
        if manifest.get("id") != package["id"]:
            raise Unavailable(f"{what}: its archive is {manifest.get('id')}'s")
        return archive, manifest

    def find(self, plugin_id, pinned=None):
        """The release holding the CLAP plugin: (package, version, archive, manifest, its manifest
        entry). The newest stable release not yanked whose plugin version the converter supports,
        or with `pinned`, the newest holding that plugin version. The package is the plugin's ID
        or one it is under (org.oscairn.effects for org.oscairn.effects.eq)."""
        packages = [p for p in self.index.get("packages", []) if p["id"] == plugin_id or plugin_id.startswith(p["id"] + ".")]
        releases = sorted(((p, v) for p in packages for v in p["versions"]),
                          key=lambda pv: (len(pv[0]["id"]), version_key(pv[1]["version"])), reverse=True)
        seen = []
        for p, v in releases:
            if v.get("yanked") or "clap" not in v.get("types", {}) or (not pinned and v.get("channel", "stable") != "stable"):
                continue
            archive, manifest = self.release(p, v)
            entry = next((e for e in manifest.get("plugins", []) if e.get("format") == "clap" and e.get("id") == plugin_id), None)
            if entry:
                seen.append(entry["version"])
                if entry["version"] == pinned if pinned else supported(plugin_id, entry["version"]):
                    return p, v, archive, manifest, entry
        want = f"version {pinned}" if pinned else f"version in {performance.SUPPORTED.get(plugin_id, 'no series')}.x (the series the converter writes)"
        raise Unavailable(f"{plugin_id}: {self.address} publishes no {want}"
                          + (f" (published: {', '.join(seen)})" if seen else " (no release holds it)"))

    def unpack(self, archive, names, files):
        """Extracts `names` (paths in the archive, each listed in the signed manifest's `files`
        with its SHA-256) into the cache; returns {name: file}, each checked."""
        into = os.path.join(self.cache, "unpacked", os.path.basename(archive))
        out = {}
        with zipfile.ZipFile(archive) as z:
            for name in names:
                parts = name.split("/")
                if name.startswith("/") or "\\" in name or any(p in ("", ".", "..") or p.startswith(".") for p in parts):
                    raise Unavailable(f"{archive}: an unsafe path {name!r}")
                target = os.path.join(into, *parts)
                if not (os.path.isfile(target) and _sha256_file(target) == files.get(name)):
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with z.open(name) as src, open(target + ".partial", "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    if _sha256_file(target + ".partial") != files.get(name):
                        raise Unavailable(f"{archive}: {name} is not the file its signed manifest lists")
                    os.replace(target + ".partial", target)
                out[name] = target
        return out


class Choice:
    """A plugin's published release: the package and version records, its archive and manifest,
    its manifest entry, and {platform: the unpacked build, checked}."""

    def __init__(self, package, version, archive, manifest, entry, builds):
        self.package, self.version, self.archive, self.manifest, self.entry, self.builds = \
            package, version, archive, manifest, entry, builds


class Plugins(performance.Plugins):
    """performance.Plugins from a repository: each plugin's release chosen when a node first
    needs it (`pins`: {plugin ID: version})."""

    def __init__(self, repository, pins=None):
        super().__init__(packed=True)
        self.repository, self.pins, self.chosen = repository, dict(pins or {}), {}

    def _need(self, plugin_id):
        if plugin_id in self.chosen:
            return self.chosen[plugin_id]
        package, version, archive, manifest, entry = self.repository.find(plugin_id, self.pins.get(plugin_id))
        what = f"{plugin_id} {entry['version']} ({package['id']} {version['version']})"
        names = []
        for b in entry.get("builds", []):
            names += [n for n in manifest.get("files", {}) if n == b["path"] or n.startswith(b["path"] + "/")]
        files = self.repository.unpack(archive, sorted(set(names)), manifest.get("files", {}))
        builds = {}
        for b in entry.get("builds", []):
            path = os.path.join(self.repository.cache, "unpacked", os.path.basename(archive), *b["path"].split("/"))
            if b["path"] not in files and not any(n.startswith(b["path"] + "/") for n in files):
                raise Unavailable(f"{what}: its {b['platform']} build is not in its archive")
            digest = oscairn.build_digest(path)
            message = b"oscairn-build-1\0" + b"".join(x.encode() + b"\0" for x in ("clap", plugin_id, entry["version"], b["platform"], digest))
            if digest != b["sha256"] or not any(s.get("key") and key_id(s["key"]) == package["publisher"]["key"] and
                                                 _signed(s["key"], message, str(s.get("signature"))) for s in b.get("signatures", [])):
                raise Unavailable(f"{what}: its {b['platform']} build is not the one its publisher signed")
            builds[b["platform"]] = path
        here = oscairn._platform()
        if here not in builds:
            raise Unavailable(f"{what} has no {here} build to read its capabilities from (published: {', '.join(sorted(builds)) or 'none'})")
        declared = clapinfo.descriptors(builds[here])
        if not declared or plugin_id not in declared or declared[plugin_id]["version"] != entry["version"]:
            raise Unavailable(f"{what}: its {here} build does not load here or does not declare {plugin_id} {entry['version']}")
        self.versions[plugin_id], self.contexts[plugin_id] = entry["version"], declared[plugin_id]["contexts"]
        if declared[plugin_id].get("outputs") is not None:
            self.outputs[plugin_id] = declared[plugin_id]["outputs"]
        self.chosen[plugin_id] = Choice(package, version, archive, manifest, entry, builds)
        return self.chosen[plugin_id]

    def version(self, plugin_id):
        self._need(plugin_id)
        return super().version(plugin_id)

    def pooled(self, plugin_id):
        self._need(plugin_id)
        return super().pooled(plugin_id)

    def hint(self, plugin_id):
        """The published bundle's name: Oscairn finds the build in its plugin store by ID and version."""
        return self._need(plugin_id).entry["builds"][0]["path"].rsplit("/", 1)[-1]

    def lock(self, nodes):
        """The document's lock: each published build of each plugin its nodes use, by platform and digest."""
        out, seen = [], set()
        for n in nodes:
            pid = n["plugin"]["id"]
            if pid in seen or pid not in self.chosen:
                continue
            seen.add(pid)
            entry = self.chosen[pid].entry
            out += [{"format": "clap", "id": pid, "version": entry["version"], "platform": b["platform"], "sha256": b["sha256"]}
                    for b in entry["builds"]]
        return out

    def repositories(self, used):
        """The library manifest's `pluginRepositories`: for each CLAP plugin in `used` ({(format,
        ID, version)}) taken from this repository, its address and root key. Only for a repository
        on the web (never a folder). Not in Performances or Sounds: their readers refuse it until
        Performance 14 and Sound 9 (Oscairn's docs/library-archive.md, "For converters")."""
        if not self.repository.web:
            return []
        where = {"address": self.repository.address, "key": self.repository.root["rootKey"]}
        return [{"format": "clap", "id": pid, "repository": dict(where)}
                for pid in sorted({pid for fmt, pid, _ in used if fmt == "clap" and pid in self.chosen})]

    def packages(self):
        """What a converted library needs from the repository: each package release, the plugins
        used from it and the asset libraries it brings (its `requires.packages`)."""
        out = {}
        for pid, c in sorted(self.chosen.items()):
            rec = out.setdefault((c.package["id"], c.version["version"]), {
                "repository": self.repository.address, "id": c.package["id"], "version": c.version["version"],
                "plugins": [], "assets": c.version.get("requires", {}).get("packages", [])})
            rec["plugins"].append({"format": "clap", "id": pid, "version": c.entry["version"]})
        return list(out.values())

    def packer(self, used):
        """write_archive's plugins for `used` ({(format, ID, version)}): each plugin's published
        builds, every platform, with their signatures, at their published paths; and each
        package's license texts and source under Licenses/<package ID>/."""
        plugins, files = [], {}
        for fmt, pid, version in sorted(used):
            c = self.chosen.get(pid)
            if fmt != "clap" or not c or c.entry["version"] != version:
                continue
            plugins.append(dict(c.entry))
            for name, path in self.repository.unpack(c.archive, [n for n in c.manifest.get("files", {}) if any(
                    n == b["path"] or n.startswith(b["path"] + "/") for b in c.entry["builds"])], c.manifest["files"]).items():
                files[name] = path
            licenses = [n for n in c.manifest.get("files", {}) if n.startswith("Licenses/")]
            for name, path in self.repository.unpack(c.archive, licenses, c.manifest["files"]).items():
                files[f"Licenses/{c.package['id']}/{name.removeprefix('Licenses/')}"] = path
            if c.manifest.get("source"):  # the object code's directions to its source (GPL §6) travel with it
                source = os.path.join(self.repository.cache, "unpacked", os.path.basename(c.archive), "SOURCE")
                with open(source, "w") as f:
                    f.write(f"{c.manifest['source']['url']} {c.manifest['source']['revision']}\n")
                files[f"Licenses/{c.package['id']}/SOURCE"] = source
        return plugins, files
