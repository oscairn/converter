"""Plugins as a package repository publishes them (Oscairn's RFC 0031 and RFC 0050): the converter's default.

A library built from real sounds names the published, signed plugin packages, never builds of
this machine. `Repository` reads a repository's signed root and index (version 1 pieces or
version 2 / format 4 parts) and its package files,
checked the way Oscairn checks them: the root's index key signed by the trusted root key, the
root signed by the index key (both over `oscairn-index-1\\0` and the signed bytes), the index, the
revocation list and every blob by the SHA-256 the root, index, pieces list or part listing give, each
package's manifest by its publisher's key (`oscairn-archive-1\\0` and `library.json`) and each
build by its digest and the publisher's build signature (`oscairn-build-1\\0` and the format, ID,
version, platform and digest, each followed by `\\0`). A repository in the oldest form, whose
versions name one whole archive each, is refused: Oscairn does not read it either.
`Plugins` picks a plugin's newest supported release, or a pinned one,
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
import sys
import urllib.request
import zipfile

from . import clapinfo, ed25519, oscairn, plugins as plugin_catalog

OFFICIAL = "https://packages.oscairn.org"
# Oscairn's official repository's root key (github.com/oscairn/packages, repository-config.json).
OFFICIAL_ROOT_KEY = "6a7eceba0a34104fea44e99e8c904fc53f410b4ad7ee615bbb51bf6876630841"
SMALL = 64 << 20  # the most read of a root, its signature or an index
CHUNK = 16 << 20  # a version 4 package's fixed chunk size (RFC 0050)
MAX_CHUNKS = 4096
MAX_FILES = 1 << 20
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_ADDRESS = re.compile(r"^https://[a-z0-9.-]+(:[0-9]{1,5})?(/[^/?#@\s]+)*$")  # library-archive.md's pluginRepositories


class Unavailable(Exception):
    """A plugin, a version or a repository that cannot be used as published."""


class NotPublished(Unavailable):
    """No release in the repository holds the plugin at all."""


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _slurp(path):
    with open(path, "rb") as f:
        return f.read()


def _signed(key, message, signature):
    try:
        return ed25519.verify(bytes.fromhex(key), message, bytes.fromhex(signature))
    except (TypeError, ValueError):
        return False


def _safe(path):
    """A safe archive path (Oscairn's reading rules): relative, forward slashes, no empty, . or .. part."""
    return isinstance(path, str) and bool(path) and not path.startswith("/") and "\\" not in path and "\0" not in path \
        and not any(p in ("", ".", "..") for p in path.split("/"))


def _is_size(value, limit=None):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0 and (limit is None or value <= limit)


def _blob_ref(named, limit=SMALL):
    if not (isinstance(named, dict) and _HEX64.match(str(named.get("sha256"))) and _is_size(named.get("size"), limit)):
        raise ValueError(f"bad blob reference: {named!r}")
    return named["sha256"], named["size"]


def key_id(key):
    """A key's ID as Oscairn shows it: the first 16 hex digits of the SHA-256 of its 32 bytes."""
    return hashlib.sha256(bytes.fromhex(key)).hexdigest()[:16]


def version_key(version):
    """Dotted versions compared part by part, numbers as numbers (as Oscairn and the index builder do)."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"[.+-]", version)]


def supported(plugin_id, version):
    """Whether the converter writes states this version reads: one in the series plugins.SUPPORTED names."""
    series = plugin_catalog.SUPPORTED.get(plugin_id)
    return bool(series) and (version == series or version.startswith(series + "."))


def holds(package_id, plugin_id):
    """Whether a package of this ID is where the plugin is looked for: its own ID, or one it is under
    (org.oscairn.effects for org.oscairn.effects.eq and org.oscairn.rotary)."""
    return (plugin_id == package_id or plugin_id.startswith(package_id + ".")
            or (package_id == "org.oscairn.effects" and plugin_id == "org.oscairn.rotary"))


class _Capped:
    """A file's first `limit` bytes only: a piece is never read past the size the index gives it."""

    def __init__(self, f, limit):
        self.f, self.left = f, limit

    def read(self, n=-1):
        data = self.f.read(self.left if n < 0 else min(n, self.left))
        self.left -= len(data)
        return data


class Release:
    """One version's manifest, the manifest the one the index names and signed by the publisher's
    key the index names. For index v1 (`format4=False`), `pieces` is `{path: piece}`; for index v2
    / format 4 (`format4=True`), `pieces` is `None` and the manifest's `parts` describe its files."""

    def __init__(self, package, version, manifest, pieces=None, format4=False):
        self.package, self.version, self.manifest, self.pieces = package, version, manifest, pieces
        self.format4 = format4
        self.name = f"{package['id']} {version['version']}"
        self.unpacked = None  # set by Repository.release: where this release's entries are unpacked
        self._listings = {}  # {listing sha256: parsed oscairn.part listing}
        self._item_keys = None

    def item_keys(self):
        """{(kind, id)} of every library item this release carries."""
        if self._item_keys is None:
            if self.format4:
                self._item_keys = {
                    (it.get("kind"), it.get("id"))
                    for part in self.manifest.get("parts", ())
                    if isinstance(part, dict) and part.get("kind") == "library"
                    for it in part.get("items", ())
                    if isinstance(it, dict)
                }
            else:
                self._item_keys = {
                    (it.get("kind"), it.get("id"))
                    for it in self.manifest.get("items", ())
                    if isinstance(it, dict)
                }
        return self._item_keys

    def builds_for(self, plugin_id, plugin_version, fmt="clap"):
        """`[(build, part)]` for this plugin, each `build` carrying `platform`. For v1, `part` is `None`."""
        if not self.format4:
            entry = next((e for e in self.manifest.get("plugins", [])
                          if e.get("format") == fmt and e.get("id") == plugin_id and e.get("version") == plugin_version), None)
            return [(b, None) for b in (entry.get("builds", []) if entry else [])]
        out = []
        for part in self.manifest.get("parts", []):
            if not isinstance(part, dict) or part.get("kind") != "build":
                continue
            platform = part.get("platform")
            for b in part.get("builds", []):
                if isinstance(b, dict) and b.get("format") == fmt and b.get("id") == plugin_id \
                        and b.get("version") == plugin_version:
                    out.append(({**b, "platform": platform}, part))
        return out


class Repository:
    """A repository at an https:// address or in a folder, its root and index read and verified.
    `cache`: where package files are kept by their SHA-256 and unpacked."""

    def __init__(self, address, root_key, cache):
        self.address, self.web = address.rstrip("/"), address.startswith("https://")
        if self.web and not _ADDRESS.match(self.address):
            raise Unavailable(f"{address}: not a repository address as Oscairn lists one (https://, a lowercase host, "
                              "no user, query or fragment)")
        self.cache = os.path.abspath(os.path.expanduser(cache))
        self._releases = {}
        self._item_packages = {}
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
        if self.index.get("format") != "oscairn.repository-index" or self.index.get("repository") != root["repository"] \
                or self.index.get("serial") != root.get("serial"):
            raise Unavailable(f"{address}: its index is not {root['repository']}'s at serial {root.get('serial')}")
        if self.index.get("version") not in (1, 2):
            raise Unavailable(f"{address}: unsupported index version {self.index.get('version')!r} (expected 1 or 2)")
        if any("archive" in v for p in self.index.get("packages", []) for v in p.get("versions", [])):
            raise Unavailable(f"{address}: its versions name a whole archive each: a repository in the form before "
                              "releases were stored in pieces, which is not read; its owner rebuilds it with the current template")
        self.root = root
        self.revoked = self._revocations(root, root_key, index_key["key"])

    def _revocations(self, root, *own_keys):
        """The root's revocation list, read by the hash and size the root gives and as strictly as
        a device reads it: all three lists present and well formed, a reason and a date on each entry."""
        named = root.get("revocations")
        if not (isinstance(named, dict) and _HEX64.match(str(named.get("sha256"))) and isinstance(named.get("path"), str)
                and named["path"] == f"revocations/{named['sha256']}.json"):
            raise Unavailable(f"{self.address}: its root names no revocation list")
        data = self._read(named["path"])
        if hashlib.sha256(data).hexdigest() != named["sha256"] or len(data) != named.get("size"):
            raise Unavailable(f"{self.address}: its revocation list is not the one its signed root names")
        try:
            doc = json.loads(data)
        except ValueError as e:
            raise Unavailable(f"{self.address}: its revocation list cannot be read: {e}")
        bad = Unavailable(f"{self.address}: its revocation list is malformed")
        if not isinstance(doc, dict) or doc.get("format") != "oscairn.repository-revocations" or doc.get("version") != 1:
            raise bad
        for name, fields in (("keys", ("key",)), ("versions", ("id", "version")), ("builds", ("sha256",))):
            if not isinstance(doc.get(name), list):
                raise Unavailable(f"{self.address}: the revocation list has no `{name}` list")
            for e in doc[name]:
                if not (isinstance(e, dict) and all(isinstance(e.get(f), str) for f in fields) and
                        isinstance(e.get("reason"), str) and e["reason"] and re.match(r"^\d{4}-\d\d-\d\d$", str(e.get("date")))):
                    raise bad
                if name != "versions" and not _HEX64.match(e[fields[0]]):
                    raise bad
        out = {"keys": {e["key"]: e["reason"] for e in doc["keys"]}, "builds": {e["sha256"]: e["reason"] for e in doc["builds"]},
               "versions": {(e["id"], e["version"]): e["reason"] for e in doc["versions"]}}
        if any(k in out["keys"] for k in own_keys):
            raise Unavailable(f"{self.address}: its revocation list revokes its own root or index key")
        return out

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
                    shutil.copyfileobj(_Capped(src, size + 1), dst)
                if os.path.getsize(path + ".partial") == size and _sha256_file(path + ".partial") == sha256:
                    os.replace(path + ".partial", path)
                    return path
                problems.append(f"{where}: not the file the index names")
            except OSError as e:
                problems.append(f"{where}: {e}")
        raise Unavailable(f"package file {sha256} cannot be fetched: " + "; ".join(problems))

    def _verify_manifest(self, what, package, manifest_bytes, sig_bytes):
        """Checks `library.sig` over `oscairn-archive-1\\0` + `library.json` against the publisher's key."""
        try:
            sig = json.loads(sig_bytes)
        except ValueError:
            raise Unavailable(f"{what}: its package signature cannot be read")
        if not (isinstance(sig, dict) and _HEX64.match(str(sig.get("key"))) and key_id(sig["key"]) == package["publisher"]["key"]
                and _signed(sig["key"], b"oscairn-archive-1\0" + manifest_bytes, str(sig.get("signature")))):
            raise Unavailable(f"{what} is not signed by its publisher's key {package['publisher']['key']}")
        if sig["key"] in self.revoked["keys"]:
            raise Unavailable(f"{what}: its publisher's key was revoked: {self.revoked['keys'][sig['key']]}")
        try:
            manifest = json.loads(manifest_bytes)
        except ValueError as e:
            raise Unavailable(f"{what}: its manifest cannot be read: {e}")
        if not isinstance(manifest, dict) or manifest.get("id") != package["id"]:
            raise Unavailable(f"{what}: its package is {manifest.get('id') if isinstance(manifest, dict) else None}'s")
        return manifest

    def release(self, package, version):
        """The Release of a version: its manifest (`library.json`, the one the index names) and
        `library.sig`, checked against the publisher's key the index names, before anything else
        of it is fetched. Supports both index v1 (pieces list) and index v2 (format 4 parts)."""
        what = f"{package['id']} {version['version']}"
        key = (package["id"], version["version"])
        if key in self._releases:
            return self._releases[key]
        if self.index.get("version") == 2 and "pieces" not in version:
            try:
                m_sha, m_size = _blob_ref(version["manifest"], limit=16 << 20)
                if "signature" not in version or version["signature"] is None:
                    raise Unavailable(f"{what} carries no package signature")
                s_sha, s_size = _blob_ref(version["signature"], limit=SMALL)
            except (KeyError, TypeError, ValueError) as e:
                raise Unavailable(f"{what}: its manifest or signature reference cannot be read: {e!r}")
            manifest_bytes = _slurp(self.blob(m_sha, m_size))
            sig_bytes = _slurp(self.blob(s_sha, s_size))
            manifest = self._verify_manifest(what, package, manifest_bytes, sig_bytes)
            if manifest.get("format") != "oscairn.package" or manifest.get("version") != 4:
                raise Unavailable(f"{what}: its manifest is not format oscairn.package, version 4")
            if manifest.get("release") != version["version"]:
                raise Unavailable(f"{what}: its manifest release is {manifest.get('release')!r}, not {version['version']!r}")
            if not isinstance(manifest.get("parts"), list):
                raise Unavailable(f"{what}: its manifest has no parts list")
            rel = Release(package, version, manifest, pieces=None, format4=True)
            rel.unpacked = os.path.join(self.cache, "unpacked", m_sha)
            self._releases[key] = rel
            return rel
        try:
            named, manifest_named = version["pieces"], version["manifest"]
            listing = json.loads(_slurp(self.blob(named["sha256"], named["size"])))
            if listing.get("format") != "oscairn.repository-pieces" or listing.get("version") != 1:
                raise Unavailable(f"{what}: its pieces list is not format oscairn.repository-pieces, version 1")
            pieces = {}
            for p in listing["pieces"]:
                if not (_HEX64.match(str(p["sha256"])) and isinstance(p["size"], int) and isinstance(p["installed"], int)
                        and p["type"] in ("file", "zip") and _safe(p["path"]) and p["path"] not in pieces):
                    raise Unavailable(f"{what}: its pieces list has a piece wrongly written or listed twice: {p.get('path')!r}")
                pieces[p["path"]] = p
            if len(pieces) > MAX_FILES:
                raise Unavailable(f"{what}: its pieces list is too long")
        except (KeyError, TypeError, ValueError) as e:
            raise Unavailable(f"{what}: its pieces list cannot be read: {e!r}")
        lib = pieces.get("library.json")
        if not lib or lib["type"] != "file" or lib["sha256"] != manifest_named["sha256"] or lib["size"] != manifest_named["size"]:
            raise Unavailable(f"{what}: its manifest is not the one the index names")
        if "library.sig" not in pieces or pieces["library.sig"]["type"] != "file":
            raise Unavailable(f"{what} carries no package signature")
        manifest_bytes = _slurp(self.blob(lib["sha256"], lib["size"]))
        sig_bytes = _slurp(self.blob(pieces["library.sig"]["sha256"], pieces["library.sig"]["size"]))
        manifest = self._verify_manifest(what, package, manifest_bytes, sig_bytes)
        self._releases[key] = Release(package, version, manifest, pieces, format4=False)
        self._releases[key].unpacked = os.path.join(self.cache, "unpacked", lib["sha256"])
        return self._releases[key]

    def find(self, plugin_id, pinned=None, newest=False):
        """The release holding the CLAP plugin: (package, version, Release, its manifest entry).
        The newest stable release not yanked or withdrawn whose plugin version the converter
        supports (with `newest`, the newest stable one, whatever its series), or with `pinned`, the
        newest holding that plugin version. The package is the
        plugin's ID or one it is under (org.oscairn.effects for org.oscairn.effects.eq)."""
        packages = [p for p in self.index.get("packages", []) if holds(p["id"], plugin_id)]
        releases = sorted(((p, v) for p in packages for v in p["versions"]),
                          key=lambda pv: (len(pv[0]["id"]), version_key(pv[1]["version"])), reverse=True)
        seen = []
        for p, v in releases:
            if v.get("yanked") or "clap" not in v.get("types", {}) or (not pinned and v.get("channel", "stable") != "stable") \
                    or (p["id"], v["version"]) in self.revoked["versions"]:
                continue
            release = self.release(p, v)
            entry = next((e for e in release.manifest.get("plugins", []) if e.get("format") == "clap" and e.get("id") == plugin_id), None)
            if entry:
                seen.append(entry["version"])
                if entry["version"] == pinned if pinned else newest or supported(plugin_id, entry["version"]):
                    return p, v, release, entry
        want = f"version {pinned}" if pinned else f"version in {plugin_catalog.SUPPORTED.get(plugin_id, 'no series')}.x (the series the converter writes)"
        raise (Unavailable if seen else NotPublished)(f"{plugin_id}: {self.address} publishes no {want}"
                                                      + (f" (published: {', '.join(seen)})" if seen else " (no release holds it)"))

    def find_item_package(self, item_type, item_id):
        """The newest stable, non-yanked, non-revoked release carrying library item `(item_type, item_id)`:
        `(package, version, Release)`, or None if no release in this repository holds it."""
        key = (item_type, item_id)
        if key in self._item_packages:
            return self._item_packages[key]
        hint = oscairn.model_package_for(item_type, item_id)
        candidates = []
        for p in self.index.get("packages", []):
            for v in p.get("versions", []):
                if v.get("yanked") or v.get("channel", "stable") != "stable" \
                        or item_type not in v.get("types", {}) \
                        or (p["id"], v["version"]) in self.revoked["versions"]:
                    continue
                candidates.append((p, v))
        candidates.sort(key=lambda pv: (pv[0]["id"] == hint, version_key(pv[1]["version"])), reverse=True)
        for p, v in candidates:
            release = self.release(p, v)
            if key in release.item_keys():
                found = (p, v, release)
                self._item_packages[key] = found
                return found
        self._item_packages[key] = None
        return None

    def unpack(self, release, path):
        """Extracts the piece at `path` into the cache and returns {entry: file}. Each entry must
        be a safe path at or under the piece's path, no link, not repeated, listed in the signed
        manifest's `files` with its SHA-256, and all together no more than the piece's `installed`."""
        piece = release.pieces.get(path)
        if not piece or piece["type"] != "zip":
            raise Unavailable(f"{release.name}: it has no piece {path}")
        out, total = {}, 0
        with zipfile.ZipFile(self.blob(piece["sha256"], piece["size"])) as z:
            for info in z.infolist():
                name = info.filename
                if not _safe(name) or not (name == path or name.startswith(path + "/")) or name in out \
                        or (info.external_attr >> 16) & 0o170000 in (0o120000, 0o040000) or info.flag_bits & 1:
                    raise Unavailable(f"{release.name}: its piece {path} holds an entry that is not allowed: {name!r}")
                total += info.file_size
                if total > piece["installed"]:
                    raise Unavailable(f"{release.name}: its piece {path} holds more than it says")
                want = release.manifest.get("files", {}).get(name)
                target = os.path.join(release.unpacked, *name.split("/"))
                if not (os.path.isfile(target) and _sha256_file(target) == want):
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with z.open(info) as src, open(target + ".partial", "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    if want is None or _sha256_file(target + ".partial") != want:
                        raise Unavailable(f"{release.name}: {name} is not the file its signed manifest lists")
                    os.replace(target + ".partial", target)
                out[name] = target
        return out

    def _read_listing(self, release, part):
        """Fetches, validates and caches a format 4 part's `oscairn.part` v1 listing."""
        try:
            sha, size = _blob_ref(part["listing"], limit=SMALL)
        except (KeyError, TypeError, ValueError) as e:
            raise Unavailable(f"{release.name}: a part listing reference is invalid: {e!r}")
        if sha in release._listings:
            return sha, release._listings[sha]
        try:
            doc = json.loads(_slurp(self.blob(sha, size)))
            if not isinstance(doc, dict) or doc.get("format") != "oscairn.part" or doc.get("version") != 1:
                raise ValueError("not format oscairn.part, version 1")
            files = doc["files"]
            packs = doc.get("packs", [])
            if not isinstance(files, list) or not files or len(files) > MAX_FILES:
                raise ValueError("invalid files list")
            if not isinstance(packs, list):
                raise ValueError("invalid packs list")
            for p in packs:
                _blob_ref(p, limit=None)
            seen, lower, total = set(), set(), 0
            for f in files:
                if not isinstance(f, dict) or not _safe(f.get("path")) or not _HEX64.match(str(f.get("sha256"))) \
                        or not _is_size(f.get("size")):
                    raise ValueError(f"bad file entry: {f!r}")
                p = f["path"]
                pl = p.lower()
                if p in seen or pl in lower:
                    raise ValueError(f"duplicate path: {p!r}")
                seen.add(p)
                lower.add(pl)
                has_pack, has_chunks = "pack" in f, "chunks" in f
                if has_pack and has_chunks:
                    raise ValueError(f"file names both pack and chunks: {p!r}")
                if has_pack and (not isinstance(f["pack"], int) or isinstance(f["pack"], bool) or not (0 <= f["pack"] < len(packs))):
                    raise ValueError(f"bad pack index for {p!r}")
                if has_chunks:
                    chunks = f["chunks"]
                    want_n = (f["size"] + CHUNK - 1) // CHUNK
                    if not isinstance(chunks, list) or f["size"] <= CHUNK or len(chunks) != want_n \
                            or len(chunks) > MAX_CHUNKS or not all(_HEX64.match(str(c)) for c in chunks):
                        raise ValueError(f"bad chunks list for {p!r}")
                total += f["size"]
            ordered = sorted(lower)
            for a, b in zip(ordered, ordered[1:]):
                if b.startswith(a + "/"):
                    raise ValueError(f"path is both file and folder: {a!r}")
            installed = part.get("installed")
            if not _is_size(installed) or total > installed:
                raise ValueError("files exceed part installed size")
        except (KeyError, TypeError, ValueError) as e:
            raise Unavailable(f"{release.name}: its part listing {sha} cannot be read: {e}")
        release._listings[sha] = doc
        return sha, doc

    def unpack_part(self, release, part, only_prefix=None):
        """Extracts a format 4 part's files (or those at/under `only_prefix`) into the cache and
        returns `{rel_path: file}`. Handles packed (zip), direct blob, and chunked files."""
        sha, listing = self._read_listing(release, part)
        base = os.path.join(release.unpacked, "parts", sha)
        all_files = listing["files"]
        want_files = all_files if only_prefix is None else [
            f for f in all_files if f["path"] == only_prefix or f["path"].startswith(only_prefix + "/")]
        need_packs, need_direct, need_chunks = set(), [], []
        out = {}
        for f in want_files:
            target = os.path.join(base, *f["path"].split("/"))
            out[f["path"]] = target
            if os.path.isfile(target) and os.path.getsize(target) == f["size"] and _sha256_file(target) == f["sha256"]:
                continue
            if "pack" in f:
                need_packs.add(f["pack"])
            elif "chunks" in f:
                need_chunks.append((f, target))
            else:
                need_direct.append((f, target))
        packs = listing.get("packs", [])
        want_set = set(out)
        for idx in sorted(need_packs):
            pack = packs[idx]
            expected = {f["path"]: f for f in all_files if f.get("pack") == idx}
            pack_path = self.blob(pack["sha256"], pack["size"])
            got = set()
            try:
                with zipfile.ZipFile(pack_path) as z:
                    for info in z.infolist():
                        name = info.filename
                        if not _safe(name) or name not in expected or name in got \
                                or (info.external_attr >> 16) & 0o170000 in (0o120000, 0o040000) or info.flag_bits & 1:
                            raise Unavailable(f"{release.name}: its pack {idx} holds an entry that is not allowed: {name!r}")
                        entry = expected[name]
                        if info.file_size != entry["size"]:
                            raise Unavailable(f"{release.name}: {name} in pack {idx} is not the size its listing names")
                        got.add(name)
                        if name not in want_set:
                            continue
                        target = out[name]
                        if os.path.isfile(target) and os.path.getsize(target) == entry["size"] and _sha256_file(target) == entry["sha256"]:
                            continue
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        with z.open(info) as src, open(target + ".partial", "wb") as dst:
                            shutil.copyfileobj(_Capped(src, entry["size"] + 1), dst)
                        if os.path.getsize(target + ".partial") != entry["size"] or _sha256_file(target + ".partial") != entry["sha256"]:
                            raise Unavailable(f"{release.name}: {name} is not the file its signed listing names")
                        os.replace(target + ".partial", target)
            except zipfile.BadZipFile as e:
                raise Unavailable(f"{release.name}: its pack {idx} is not a valid zip: {e}")
            if got != set(expected):
                raise Unavailable(f"{release.name}: its pack {idx} is missing expected entries")
        for f, target in need_direct:
            src_path = self.blob(f["sha256"], f["size"])
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(src_path, target + ".partial")
            os.replace(target + ".partial", target)
        for f, target in need_chunks:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            h = hashlib.sha256()
            written = 0
            with open(target + ".partial", "wb") as dst:
                for n, c in enumerate(f["chunks"]):
                    csize = min(CHUNK, f["size"] - n * CHUNK)
                    with open(self.blob(c, csize), "rb") as src:
                        for chunk in iter(lambda: src.read(1 << 20), b""):
                            dst.write(chunk)
                            h.update(chunk)
                            written += len(chunk)
            if written != f["size"] or h.hexdigest() != f["sha256"]:
                raise Unavailable(f"{release.name}: {f['path']} is not the file its signed listing names")
            os.replace(target + ".partial", target)
        return out


class Choice:
    """A plugin's published release: the package and version records, its Release, its manifest
    entry, and {platform: the unpacked build, checked}."""

    def __init__(self, package, version, release, entry, builds):
        self.package, self.version, self.release, self.entry, self.builds = package, version, release, entry, builds


class Plugins(plugin_catalog.Plugins):
    """plugins.Plugins from a repository: each plugin's release chosen when a node first
    needs it (`pins`: {plugin ID: version})."""

    def __init__(self, repository, pins=None, no_carry=(), newest=False, devices=None):
        super().__init__(packed=True)
        self.repository, self.pins, self.chosen, self.newest = repository, dict(pins or {}), {}, newest
        self.devices = list(devices) if devices else None  # the platforms whose builds the library names and carries; None: all
        self.warnings = []  # a plugin without a build for a device asked for
        self.no_carry = frozenset(no_carry)  # package IDs `packer` leaves out: named as when not carried

    def _need(self, plugin_id):
        if plugin_id in self.chosen:
            return self.chosen[plugin_id]
        package, version, release, entry = self.repository.find(plugin_id, self.pins.get(plugin_id), self.newest)
        what = f"{plugin_id} {entry['version']} ({release.name})"
        builds = {}
        for b, part in release.builds_for(plugin_id, entry["version"]):
            if self.devices and b["platform"] not in (*self.devices, oscairn._platform()):
                continue  # a device not asked for: its build is neither fetched nor named (this one's is read for capabilities)
            if release.format4:
                if not _safe(b.get("path")):
                    raise Unavailable(f"{what}: its {b['platform']} build path is not allowed: {b.get('path')!r}")
                unpacked = self.repository.unpack_part(release, part, only_prefix=b["path"])
                if not unpacked:
                    raise Unavailable(f"{what}: its {b['platform']} build is not in its part listing")
                path = os.path.join(release.unpacked, "parts", part["listing"]["sha256"], *b["path"].split("/"))
            else:
                piece = release.pieces.get(b["path"])
                if not piece or piece.get("platform") != b["platform"]:
                    raise Unavailable(f"{what}: its {b['platform']} build is not among its pieces")
                self.repository.unpack(release, b["path"])
                path = os.path.join(release.unpacked, *b["path"].split("/"))
            digest = oscairn.build_digest(path)
            message = b"oscairn-build-1\0" + b"".join(x.encode() + b"\0" for x in ("clap", plugin_id, entry["version"], b["platform"], digest))
            if digest != b["sha256"] or not any(s.get("key") and key_id(s["key"]) == package["publisher"]["key"] and
                                                 _signed(s["key"], message, str(s.get("signature"))) for s in b.get("signatures", [])):
                raise Unavailable(f"{what}: its {b['platform']} build is not the one its publisher signed")
            if digest in self.repository.revoked["builds"]:
                raise Unavailable(f"{what}: its {b['platform']} build was revoked: {self.repository.revoked['builds'][digest]}")
            builds[b["platform"]] = path
        for d in self.devices or ():
            if d not in builds:
                self.warnings.append(f"{plugin_id} {entry['version']} has no {d} build; the library names and carries no {d} build of it")
                print(f"warning: {self.warnings[-1]}", file=sys.stderr)
        here = oscairn._platform()
        if here not in builds:
            raise Unavailable(f"{what} has no {here} build to read its capabilities from (published: {', '.join(sorted(builds)) or 'none'})")
        declared = clapinfo.descriptors(builds[here])
        if not declared or plugin_id not in declared or declared[plugin_id]["version"] != entry["version"]:
            raise Unavailable(f"{what}: its {here} build does not load here or does not declare {plugin_id} {entry['version']}")
        self.versions[plugin_id], self.contexts[plugin_id] = entry["version"], declared[plugin_id]["contexts"]
        if declared[plugin_id].get("outputs") is not None:
            self.outputs[plugin_id] = declared[plugin_id]["outputs"]
        if declared[plugin_id].get("params") is not None:
            self.params[plugin_id] = set(declared[plugin_id]["params"])
        self.chosen[plugin_id] = Choice(package, version, release, entry, builds)
        return self.chosen[plugin_id]

    def version(self, plugin_id):
        self._need(plugin_id)
        return super().version(plugin_id)

    def available(self, plugin_id):
        """Whether a release holds the plugin; any other failure to take it still stops the run."""
        try:
            self._need(plugin_id)
        except NotPublished:
            return False
        return True

    def package_version(self, plugin_id):
        """The published package release version holding `plugin_id`, or None if unavailable.
        Does not mark `plugin_id` as chosen/used."""
        if plugin_id in self.chosen:
            return self.chosen[plugin_id].version["version"]
        try:
            _, version, _, _ = self.repository.find(plugin_id, self.pins.get(plugin_id), self.newest)
            return version["version"]
        except NotPublished:
            return None

    def pooled(self, plugin_id):
        self._need(plugin_id)
        return super().pooled(plugin_id)

    def hint(self, plugin_id):
        """The published bundle's name: Oscairn finds the build in its plugin store by ID and version."""
        c = self._need(plugin_id)
        return c.release.builds_for(c.entry["id"], c.entry["version"])[0][0]["path"].rsplit("/", 1)[-1]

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
                    for b in self._named(self.chosen[pid])]
        return out

    def _named(self, c):
        """The builds of a chosen plugin the library names: every published one, or those of the devices asked for."""
        return [b for b, _ in c.release.builds_for(c.entry["id"], c.entry["version"])
                if not self.devices or b["platform"] in self.devices]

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

    def dependencies(self, used, used_items=()):
        """The library manifest's `dependencies.packages` for `used` ({(format, ID, version)}) and `used_items`
        ({(type, id, sha256)}): each package holding a CLAP plugin or model item the items use, by ID and the
        release taken as the least version (Oscairn's docs/library-archive.md, "Package dependencies"), with
        `repository` when fetched from a web repository, whether or not its builds are carried, as the host's
        own export names them."""
        chosen = [self.chosen[pid] for fmt, pid, _ in used if fmt == "clap" and pid in self.chosen]
        repo = {"repository": self.repository.address} if self.repository.web else {}
        by_id = {c.package["id"]: {"id": c.package["id"], "version": c.version["version"], **repo} for c in chosen}
        for item_type, item_id, _ in sorted(used_items):
            found = self.repository.find_item_package(item_type, item_id)
            if found:
                pkg, ver, _ = found
                by_id.setdefault(pkg["id"], {"id": pkg["id"], "version": ver["version"], **repo})
            else:
                pkg_id = oscairn.model_package_for(item_type, item_id)
                if pkg_id:
                    by_id.setdefault(pkg_id, {"id": pkg_id, "version": oscairn.MODEL_PACKAGES[pkg_id]})
        return [by_id[k] for k in sorted(by_id)]

    def packages(self):
        """What a converted library needs from the repository: each package release, the plugins
        used from it and the asset libraries it brings (its `requires.packages`, plus for format 4
        any asset libraries listed on the chosen plugins)."""
        out = {}
        for pid, c in sorted(self.chosen.items()):
            rec = out.setdefault((c.package["id"], c.version["version"]), {
                "repository": self.repository.address, "id": c.package["id"], "version": c.version["version"],
                "plugins": [], "assets": list(c.version.get("requires", {}).get("packages", []))})
            rec["plugins"].append({"format": "clap", "id": pid, "version": c.entry["version"]})
            if c.release.format4:
                have = {(a["id"], a["version"]) for a in rec["assets"]}
                for a in c.entry.get("assets", []):
                    key = (a["id"], a["version"])
                    if key not in have:
                        rec["assets"].append({"id": a["id"], "version": a["version"]})
                        have.add(key)
        return list(out.values())

    def packer(self, used):
        """write_archive's format 4 plugin declarations, build parts, and license files for `used`
        ({(format, ID, version)}): each plugin's published builds, every platform, with their
        signatures; and each package's license texts and source under `<package ID>/` in the
        licenses part. A package in `no_carry` is left out: its nodes, lock entries and
        dependencies stay as without packing."""
        plugins, by_bundle, license_files = [], {}, {}
        seen_packages = set()
        for fmt, pid, version in sorted(used):
            c = self.chosen.get(pid)
            if fmt != "clap" or not c or c.entry["version"] != version or c.package["id"] in self.no_carry:
                continue
            plugin_decl = {k: v for k, v in c.entry.items() if k != "builds"}
            pkg_id = c.package["id"]
            added_build = False
            if c.release.format4:
                for b, part in c.release.builds_for(pid, version):
                    if self.devices and b["platform"] not in self.devices:
                        continue
                    added_build = True
                    leaf = b["path"].rsplit("/", 1)[-1]
                    key = (b["platform"], leaf)
                    part_rec = by_bundle.get(key)
                    if part_rec is None:
                        part_files = {}
                        for name, path in self.repository.unpack_part(c.release, part, only_prefix=b["path"]).items():
                            part_files[leaf + name[len(b["path"]):]] = path
                        part_rec = {
                            "platform": b["platform"],
                            "license": part.get("license") or c.release.manifest.get("license") or "NOASSERTION",
                            "source": part.get("source") or c.release.manifest.get("source"),
                            "builds": [],
                            "files": part_files,
                        }
                        by_bundle[key] = part_rec
                    part_rec["builds"].append({
                        "format": fmt, "id": pid, "version": version, "path": leaf, "sha256": b["sha256"],
                        "signatures": b.get("signatures", []),
                        **({"estimate": b["estimate"]} if "estimate" in b else {}),
                    })
                if not added_build:
                    continue
                plugins.append(plugin_decl)
                if pkg_id not in seen_packages:
                    seen_packages.add(pkg_id)
                    lic_part = next((p for p in c.release.manifest.get("parts", [])
                                     if isinstance(p, dict) and p.get("kind") == "licenses"), None)
                    if lic_part:
                        for name, path in self.repository.unpack_part(c.release, lic_part).items():
                            license_files[f"{pkg_id}/{name.removeprefix('Licenses/')}"] = path
            else:
                for b in self._named(c):
                    added_build = True
                    leaf = b["path"].rsplit("/", 1)[-1]
                    key = (b["platform"], leaf)
                    part_rec = by_bundle.get(key)
                    if part_rec is None:
                        part_files = {}
                        for name, path in self.repository.unpack(c.release, b["path"]).items():
                            part_files[leaf + name[len(b["path"]):]] = path
                        part_rec = {
                            "platform": b["platform"],
                            "license": c.release.manifest.get("license") or "NOASSERTION",
                            "source": c.release.manifest.get("source"),
                            "builds": [],
                            "files": part_files,
                        }
                        by_bundle[key] = part_rec
                    part_rec["builds"].append({
                        "format": fmt, "id": pid, "version": version, "path": leaf, "sha256": b["sha256"],
                        "signatures": b.get("signatures", []),
                        **({"estimate": b["estimate"]} if "estimate" in b else {}),
                    })
                if not added_build:
                    continue
                plugins.append(plugin_decl)
                if pkg_id not in seen_packages:
                    seen_packages.add(pkg_id)
                    if "Licenses" in c.release.pieces:
                        for name, path in self.repository.unpack(c.release, "Licenses").items():
                            license_files[f"{pkg_id}/{name.removeprefix('Licenses/')}"] = path
            if c.release.manifest.get("source") and f"{pkg_id}/SOURCE" not in license_files:
                os.makedirs(c.release.unpacked, exist_ok=True)
                source = os.path.join(c.release.unpacked, "SOURCE")
                with open(source, "w") as f:
                    f.write(f"{c.release.manifest['source']['url']} {c.release.manifest['source']['revision']}\n")
                license_files[f"{pkg_id}/SOURCE"] = source
        return plugins, list(by_bundle.values()), license_files
