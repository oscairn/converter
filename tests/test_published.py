"""Plugins from a package repository: tests/repository, made by tests/make_repository.sh with
Oscairn's oscairn-sign. Its builds are text files ("<IDs> <version> <platform>"), so reading
what a build declares is stood in for."""
import contextlib
import gzip
import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from perfconv import arp, cli, ed25519, effects, fm2, oscairn, pcm, performance, pfm, published, va
from tests import fixtures as fx

REPOSITORY = os.path.join(os.path.dirname(__file__), "repository")
with open(os.path.join(REPOSITORY, "ROOT_KEY")) as _f:
    ROOT_KEY = _f.read().strip()


def declared(build, timeout=20):
    """clapinfo.descriptors for a test build: every plugin it names, at its version."""
    with open(build) as f:
        ids, version, _ = f.read().split()
    out = {}
    for i in ids.split(","):
        pid, _, own = i.partition("@")
        out[pid] = {"version": own or version, "contexts": True, "outputs": None}
    return out


def _keys(seed):
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little") & ((1 << 254) - 8) | (1 << 254)
    return seed, h, a, ed25519._encode(ed25519._mul(a, ed25519._B)).hex()


def _sign(keys, message):
    _, h, a, public = keys
    r = int.from_bytes(hashlib.sha512(h[32:] + message).digest(), "little") % ed25519._L
    big_r = ed25519._encode(ed25519._mul(r, ed25519._B))
    k = int.from_bytes(hashlib.sha512(big_r + bytes.fromhex(public) + message).digest(), "little") % ed25519._L
    return (big_r + ((r + k * a) % ed25519._L).to_bytes(32, "little")).hex()


ROOT, INDEX = _keys(b"r" * 32), _keys(b"i" * 32)


def remake(dest, edit=None, revocations=None):
    """tests/repository copied to `dest`, its index changed by edit(index, put, blobs) (put(data) stores
    a blob and gives {sha256, size}), its revocation list replaced, and the chain signed again with keys
    of this module (ROOT[3] is the root key): every hash consistent, so only what `edit` did is wrong."""
    shutil.copytree(REPOSITORY, dest)
    blobs = os.path.join(dest, "blobs")

    def put(data):
        sha = hashlib.sha256(data).hexdigest()
        os.makedirs(os.path.join(blobs, sha[:2]), exist_ok=True)
        with open(os.path.join(blobs, sha[:2], sha), "wb") as f:
            f.write(data)
        return {"sha256": sha, "size": len(data)}

    with open(os.path.join(dest, "repository.json")) as f:
        root = json.load(f)
    with open(os.path.join(dest, root["index"]["path"]), "rb") as f:
        index = json.loads(gzip.decompress(f.read()))
    if edit:
        edit(index, put, blobs)
    gz = gzip.compress(json.dumps(index).encode(), mtime=0)
    named = {"sha256": hashlib.sha256(gz).hexdigest(), "size": len(gz)}
    named["path"] = f"index/{named['sha256']}.json.gz"
    with open(os.path.join(dest, named["path"]), "wb") as f:
        f.write(gz)
    if revocations is not None:
        data = json.dumps(revocations).encode()
        sha = hashlib.sha256(data).hexdigest()
        with open(os.path.join(dest, "revocations", sha + ".json"), "wb") as f:
            f.write(data)
        root["revocations"] = {"path": f"revocations/{sha}.json", "sha256": sha, "size": len(data)}
    root.update(rootKey=ROOT[3], index=named, indexKey={"key": INDEX[3], "signature": _sign(ROOT, b"oscairn-index-1\0" + (INDEX[3] + "\n").encode())})
    data = json.dumps(root).encode()
    with open(os.path.join(dest, "repository.json"), "wb") as f:
        f.write(data)
    with open(os.path.join(dest, "repository.sig"), "w") as f:
        json.dump([{"key": INDEX[3], "signature": _sign(INDEX, b"oscairn-index-1\0" + data)}], f)
    return dest


def pieces(index, put, blobs, package, version, change):
    """Edits a version's pieces list: change(list of pieces); the list stored again, the index naming it."""
    v = next(v for p in index["packages"] if p["id"] == package for v in p["versions"] if v["version"] == version)
    sha = v["pieces"]["sha256"]
    with open(os.path.join(blobs, sha[:2], sha)) as f:
        doc = json.load(f)
    change(doc["pieces"])
    v["pieces"] = put(json.dumps(doc).encode())
    return v, doc["pieces"]


def revoke(**lists):
    return {"format": "oscairn.repository-revocations", "version": 1, "keys": [], "builds": [], "versions": [], **lists}


class Published(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "src")
        os.makedirs(self.src)
        fx.stand_in_engines(self)
        for p in (mock.patch("perfconv.clapinfo.descriptors", declared),
                  mock.patch("perfconv.oscairn._platform", lambda: "macos-arm64"),
                  mock.patch.dict(performance.SUPPORTED, {fm2.PLUGIN_ID: "0.6"})):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def repository(self, root_key=ROOT_KEY, address=REPOSITORY):
        return published.Repository(address, root_key, os.path.join(self.tmp.name, "cache"))

    def convert(self, *parts, args=()):
        perf = fx.performance(*parts)
        # the default Variation type is built (the chorus plugin), which this test repository does not hold
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": 0x04 * 128})
        with open(os.path.join(self.src, "400001-Performance.pfm"), "wb") as f:
            f.write(pfm.write(perf))
        out = os.path.join(self.tmp.name, "out")
        with contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["convert", self.src, "--out", out, "--no-arps", "--repository", REPOSITORY,
                             "--repository-key", ROOT_KEY, "--package-cache", os.path.join(self.tmp.name, "cache"), *args])
        self.assertEqual(code, 0)
        return out

    def convert_again(self, *parts, args=()):
        shutil.rmtree(os.path.join(self.tmp.name, "out"))
        return self.convert(*parts, args=args)

    def archive(self, out):
        z = zipfile.ZipFile(os.path.join(out, "Converted Performances.olib"))
        self.addCleanup(z.close)
        manifest = json.loads(z.read("library.json"))
        lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
        files = oscairn.read_part(z, lib_part)
        item = next(i for i in lib_part["items"] if i["kind"] == "performance")
        return z, manifest, json.loads(files[item["path"] + "/performance.json"])

    def test_the_newest_stable_supported_version_is_taken(self):
        # 0.6.2 is yanked, 0.6.3 beta and 0.7.0 past the series the converter writes
        _, version, _, entry = self.repository().find("org.oscairn.fm")
        self.assertEqual((version["version"], entry["version"]), ("0.6.1", "0.6.1"))
        _, version, _, entry = self.repository().find("org.oscairn.effects.eq")  # under its package's ID
        self.assertEqual((version["version"], entry["version"]), ("0.7.4", "0.5.1"))
        for plugin, want in (("chorus", "0.6.1"), ("amp-chain", "0.6.1"), ("dynamics", "0.7.1"), ("reverb", "0.11.1"),
                             ("delay", "0.6.1"), ("tremolo-rotary", "0.6.1")):  # in the converter's series
            _, version, _, entry = self.repository().find("org.oscairn.effects." + plugin)
            self.assertEqual((version["version"], entry["version"]), ("0.7.4", want))
        _, version, _, entry = self.repository().find(effects.ROTARY)
        self.assertEqual((version["version"], entry["version"]), ("0.7.4", "0.5.1"))

    def test_a_pinned_version_is_taken(self):
        _, _, doc = self.archive(self.convert(fx.part(2, "FM"), args=("--plugin-version", "org.oscairn.fm=0.6.0")))
        self.assertEqual({n["plugin"]["version"] for n in doc["nodes"] if n["plugin"]["id"] == "org.oscairn.fm"}, {"0.6.0"})
        with self.assertRaisesRegex(published.Unavailable, r"no version 0\.6\.2"):  # yanked
            self.repository().find("org.oscairn.fm", "0.6.2")

    def test_pin_newest_takes_the_newest_stable_version_and_a_pin_still_wins(self):
        self.assertEqual(self.repository().find("org.oscairn.fm", newest=True)[3]["version"], "0.7.0")  # past the series, not beta 0.6.3
        out = self.convert(fx.part(2, "FM"), args=("--pin-newest",))
        z, manifest, doc = self.archive(out)
        self.assertEqual({n["plugin"]["version"] for n in doc["nodes"] if n["plugin"]["id"] == "org.oscairn.fm"}, {"0.7.0"})
        again = self.archive(self.convert_again(fx.part(2, "FM"), args=("--pin-newest", "--plugin-version", "org.oscairn.fm=0.6.0")))
        self.assertEqual({n["plugin"]["version"] for n in again[2]["nodes"] if n["plugin"]["id"] == "org.oscairn.fm"}, {"0.6.0"})
        self.assertEqual(again[1]["id"], manifest["id"])  # a re-issue keeps the library's ID

    def test_an_unpublished_plugin_stops_the_run(self):
        with self.assertRaisesRegex(SystemExit, r"org.oscairn.va: .*\(no release holds it\)"):
            self.convert(fx.part(2, "FM"), fx.part(3, "AN"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "out", "Converted Performances.olib")))
        with self.assertRaisesRegex(published.Unavailable, r"no version 9\.9\.9 \(published: 0\.7\.0, 0\.6\.3, 0\.6\.1, 0\.6\.0\)"):
            self.repository().find("org.oscairn.fm", "9.9.9")

    def test_a_bad_signature_or_an_untrusted_root_key_is_refused(self):
        bad = os.path.join(self.tmp.name, "bad")
        shutil.copytree(REPOSITORY, bad)
        with open(os.path.join(bad, "repository.sig")) as f:
            sig = json.load(f)
        sig[0]["signature"] = ("0" if sig[0]["signature"][0] != "0" else "1") + sig[0]["signature"][1:]
        with open(os.path.join(bad, "repository.sig"), "w") as f:
            json.dump(sig, f)
        with self.assertRaisesRegex(published.Unavailable, "does not verify"):
            self.repository(address=bad)
        with self.assertRaisesRegex(published.Unavailable, "is not the one trusted"):
            self.repository(root_key=published.OFFICIAL_ROOT_KEY)

    def test_nodes_name_the_published_release_by_id_and_version(self):
        out = self.convert(fx.part(2, "FM"), args=("--device", "macos-arm64", "--device", "linux-arm64"))
        _, manifest, doc = self.archive(out)
        fm = [n["plugin"] for n in doc["nodes"] if n["plugin"]["id"] == "org.oscairn.fm"]
        self.assertEqual(fm, [{"format": "clap", "id": "org.oscairn.fm", "version": "0.6.1", "pathHint": "oscairn-fm.clap"}])
        self.assertEqual(manifest["plugins"], [])  # referenced, not carried
        locked = {(e["id"], e["platform"]) for e in doc["lock"]["plugins"]}
        self.assertIn(("org.oscairn.fm", "macos-arm64"), locked)
        self.assertIn(("org.oscairn.fm", "linux-arm64"), locked)
        release = self.repository().find("org.oscairn.fm")[2].manifest
        digests = {b["platform"]: b["sha256"] for b in release["plugins"][0]["builds"]}
        self.assertEqual({e["platform"]: e["sha256"] for e in doc["lock"]["plugins"] if e["id"] == "org.oscairn.fm"}, digests)
        with open(os.path.join(out, "report.json")) as f:
            needs = {p["id"]: p for p in json.load(f)["packages"]}
        self.assertEqual((needs["org.oscairn.fm"]["version"], needs["org.oscairn.fm"]["assets"]),
                         ("0.6.1", [{"id": "org.oscairn.fm-cartridges", "version": "1.0.0"}]))

    def test_the_library_names_the_packages_it_needs(self):
        for args in ((), ("--pack-published",)):  # named whether or not the builds are carried, as the host's export does
            with self.subTest(args=args):
                _, manifest, doc = self.archive(self.convert(fx.part(2, "FM"), args=args))
                used = {n["plugin"]["id"] for n in doc["nodes"]}
                self.assertIn(effects.REVERB, used)  # the default Reverb type: two plugins from one package, named once
                self.assertEqual(manifest["dependencies"], {"packages": [
                    {"id": "org.oscairn.effects", "version": "0.7.4"},
                    {"id": "org.oscairn.effects.yamaha", "version": oscairn.MODEL_PACKAGES["org.oscairn.effects.yamaha"]},
                    {"id": "org.oscairn.fm", "version": "0.6.1"}]})

    def test_pack_published_carries_every_platform_s_signed_build(self):
        args = ("--pack-published", "--device", "macos-arm64", "--device", "linux-arm64")
        z, manifest, doc = self.archive(self.convert(fx.part(2, "FM"), args=args))
        fm_parts = [p for p in manifest["parts"] if p["kind"] == "build" and any(b["id"] == "org.oscairn.fm" for b in p["builds"])]
        self.assertEqual(sorted(p["platform"] for p in fm_parts), ["linux-arm64", "macos-arm64"])
        key = None
        for part in fm_parts:
            b = next(x for x in part["builds"] if x["id"] == "org.oscairn.fm")
            part_files = oscairn.read_part(z, part)
            data = part_files[b["path"]]
            self.assertEqual(data.decode().split(), ["org.oscairn.fm", "0.6.1", part["platform"]])
            self.assertEqual(oscairn.hashlib.sha256(data).hexdigest(), b["sha256"])
            message = b"oscairn-build-1\0" + b"".join(x.encode() + b"\0" for x in ("clap", "org.oscairn.fm", "0.6.1", part["platform"], b["sha256"]))
            key = b["signatures"][0]["key"]
            self.assertTrue(ed25519.verify(bytes.fromhex(key), message, bytes.fromhex(b["signatures"][0]["signature"])))
        self.assertEqual(published.key_id(key), next(p for p in self.repository().index["packages"] if p["id"] == "org.oscairn.fm")["publisher"]["key"])
        lic_part = next(p for p in manifest["parts"] if p["kind"] == "licenses")
        lic_files = oscairn.read_part(z, lic_part)
        self.assertEqual(lic_files["org.oscairn.fm/LICENSE"], b"test licence\n")
        self.assertEqual(lic_files["org.oscairn.fm/SOURCE"], b"https://example.invalid/src v0.6.1\n")
        self.assertTrue(all(n["plugin"]["pathHint"] == n["plugin"]["pathHint"].rsplit("/", 1)[-1] for n in doc["nodes"]))

    def test_a_package_left_out_of_the_carried_builds_is_named_as_when_not_carried(self):
        _, plain, plain_doc = self.archive(self.convert(fx.part(2, "FM"), args=("--published",)))
        _, packed, _ = self.archive(self.convert(fx.part(2, "FM"), args=("--pack-published",)))
        z, manifest, doc = self.archive(self.convert(fx.part(2, "FM"), args=("--pack-published", "--no-carry", "org.oscairn.fm")))
        carried = {p["id"] for p in packed["plugins"]}
        self.assertIn("org.oscairn.fm", carried)
        self.assertTrue(carried - {"org.oscairn.fm"})  # the others stay carried
        self.assertEqual(manifest["plugins"], [p for p in packed["plugins"] if p["id"] != "org.oscairn.fm"])
        self.assertFalse([p for p in manifest["parts"] if p["kind"] == "build" and any(b["id"] == "org.oscairn.fm" for b in p["builds"])])
        lic_part = next((p for p in manifest["parts"] if p["kind"] == "licenses"), None)
        if lic_part:
            self.assertFalse([n for n in oscairn.read_part(z, lic_part) if n.startswith("org.oscairn.fm/")])
        self.assertEqual((doc["nodes"], doc["lock"]), (plain_doc["nodes"], plain_doc["lock"]))
        self.assertEqual(manifest.get("dependencies"), plain.get("dependencies"))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.convert(fx.part(2, "FM"), args=("--no-carry", "org.oscairn.fm"))

    def remade(self, edit=None, revocations=None):
        dest = os.path.join(self.tmp.name, f"remade{len(os.listdir(self.tmp.name))}")
        return self.repository(root_key=ROOT[3], address=remake(dest, edit, revocations))

    def piece(self, package, version, path):
        v = next(v for p in self.repository().index["packages"] if p["id"] == package for v in p["versions"] if v["version"] == version)
        with open(os.path.join(REPOSITORY, "blobs", v["pieces"]["sha256"][:2], v["pieces"]["sha256"])) as f:
            return next(p for p in json.load(f)["pieces"] if p["path"] == path)

    def publisher_key(self):
        _, _, release, _ = self.repository().find("org.oscairn.fm")
        with open(self.repository().blob(release.pieces["library.sig"]["sha256"], release.pieces["library.sig"]["size"])) as f:
            return json.load(f)["key"]

    def test_the_chain_remade_with_other_keys_reads_the_same(self):
        self.assertEqual(self.remade().find("org.oscairn.fm")[3]["version"], "0.6.1")

    def test_a_bad_signature_at_each_level_is_refused(self):
        def tamper(path, change):
            bad = os.path.join(self.tmp.name, "bad" + path.replace("/", ""))
            shutil.copytree(REPOSITORY, bad)
            with open(os.path.join(bad, path)) as f:
                doc = json.load(f)
            change(doc)
            with open(os.path.join(bad, path), "w") as f:
                json.dump(doc, f)
            return bad
        flip = lambda s: ("0" if s[0] != "0" else "1") + s[1:]
        # the root key's signature over the index key
        bad = tamper("repository.json", lambda d: d["indexKey"].update(signature=flip(d["indexKey"]["signature"])))
        with self.assertRaisesRegex(published.Unavailable, "index key is not signed by its root key"):
            self.repository(address=bad)

        # the package's own signature, library.sig, with every hash in the chain consistent
        def edit(index, put, blobs):
            def change(ps):
                old = next(p for p in ps if p["path"] == "library.sig")
                with open(os.path.join(blobs, old["sha256"][:2], old["sha256"])) as f:
                    sig = json.load(f)
                sig["signature"] = flip(sig["signature"])
                old.update(put(json.dumps(sig).encode()), installed=old["installed"])
            pieces(index, put, blobs, "org.oscairn.fm", "0.6.1", change)
        repository = self.remade(edit)
        with self.assertRaisesRegex(published.Unavailable, r"org.oscairn.fm 0.6.1 is not signed by its publisher's key"):
            repository.find("org.oscairn.fm")

    def test_a_piece_that_is_not_the_one_the_index_names_is_refused(self):
        build = self.piece("org.oscairn.fm", "0.6.1", "Plugins/clap/org.oscairn.fm@0.6.1/macos-arm64/oscairn-fm.clap")
        bad = os.path.join(self.tmp.name, "bad")
        shutil.copytree(REPOSITORY, bad)
        path = os.path.join(bad, "blobs", build["sha256"][:2], build["sha256"])
        with open(path, "rb") as f:
            data = bytearray(f.read())
        data[-1] ^= 1  # one bit, the size the same
        with open(path, "wb") as f:
            f.write(data)
        with self.assertRaisesRegex(published.Unavailable, "not the file the index names"):
            published.Plugins(self.repository(address=bad)).version("org.oscairn.fm")
        with self.assertRaisesRegex(published.Unavailable, "not the file the index names"):  # a pieces list too
            v = next(v for p in self.repository().index["packages"] if p["id"] == "org.oscairn.fm" for v in p["versions"] if v["version"] == "0.6.1")
            with open(os.path.join(bad, "blobs", v["pieces"]["sha256"][:2], v["pieces"]["sha256"]), "a") as f:
                f.write(" ")
            published.Repository(bad, ROOT_KEY, os.path.join(self.tmp.name, "fresh")).find("org.oscairn.fm")

    def test_an_entry_the_manifest_does_not_list_or_a_changed_build_is_refused(self):
        def edit(index, put, blobs):
            def change(ps):
                p = next(p for p in ps if p["path"].endswith("macos-arm64/oscairn-fm.clap"))
                with zipfile.ZipFile(os.path.join(blobs, p["sha256"][:2], p["sha256"])) as z:
                    name = z.namelist()[0]
                    data = z.read(name)
                out = io.BytesIO()
                with zipfile.ZipFile(out, "w") as z:
                    z.writestr(name, data[:-2] + b"X\n")
                p.update(put(out.getvalue()))
            pieces(index, put, blobs, "org.oscairn.fm", "0.6.1", change)
        with self.assertRaisesRegex(published.Unavailable, "is not the file its signed manifest lists"):
            published.Plugins(self.remade(edit)).version("org.oscairn.fm")

    def test_a_revoked_key_a_withdrawn_version_and_a_revoked_build_are_refused(self):
        key = self.publisher_key()
        with self.assertRaisesRegex(published.Unavailable, "publisher's key was revoked: stolen"):
            self.remade(revocations=revoke(keys=[{"key": key, "reason": "stolen", "date": "2026-11-13"}])).find("org.oscairn.fm")
        # a withdrawn version is not chosen, nor taken when named
        repository = self.remade(revocations=revoke(versions=[{"id": "org.oscairn.fm", "version": "0.6.1", "reason": "bad", "date": "2026-11-13"}]))
        self.assertEqual(repository.find("org.oscairn.fm")[3]["version"], "0.6.0")
        with self.assertRaisesRegex(published.Unavailable, r"no version 0\.6\.1 \(published: 0\.7\.0, 0\.6\.3, 0\.6\.0\)"):
            repository.find("org.oscairn.fm", "0.6.1")
        # a revoked build: only its release's use on that platform's plugin is refused
        digest = next(b["sha256"] for b in self.repository().find("org.oscairn.fm")[2].manifest["plugins"][0]["builds"] if b["platform"] == "macos-arm64")
        repository = self.remade(revocations=revoke(builds=[{"sha256": digest, "reason": "malware", "date": "2026-11-13"}]))
        with self.assertRaisesRegex(published.Unavailable, "build was revoked: malware"):
            published.Plugins(repository).version("org.oscairn.fm")
        # the repository's own root or index key cannot be revoked in its own list
        with self.assertRaisesRegex(published.Unavailable, "revokes its own root or index key"):
            self.remade(revocations=revoke(keys=[{"key": INDEX[3], "reason": "x", "date": "2026-11-13"}]))

    def test_a_revocation_list_that_is_malformed_or_missing_is_refused(self):
        bad = revoke()
        del bad["builds"]
        with self.assertRaisesRegex(published.Unavailable, "no `builds` list"):
            self.remade(revocations=bad)
        with self.assertRaisesRegex(published.Unavailable, "malformed"):
            self.remade(revocations=revoke(keys=[{"key": "ab" * 32, "reason": "", "date": "2026-11-13"}]))
        dest = os.path.join(self.tmp.name, "norev")
        remake(dest)
        with open(os.path.join(dest, "repository.json")) as f:
            root = json.load(f)
        del root["revocations"]
        data = json.dumps(root).encode()
        with open(os.path.join(dest, "repository.json"), "wb") as f:
            f.write(data)
        with open(os.path.join(dest, "repository.sig"), "w") as f:
            json.dump([{"key": INDEX[3], "signature": _sign(INDEX, b"oscairn-index-1\0" + data)}], f)
        with self.assertRaisesRegex(published.Unavailable, "names no revocation list"):
            self.repository(root_key=ROOT[3], address=dest)

    def test_a_repository_in_the_form_naming_whole_archives_is_refused(self):
        def edit(index, put, blobs):
            index["packages"][0]["versions"][0]["archive"] = {"sha256": "0" * 64, "size": 1}
        with self.assertRaisesRegex(published.Unavailable, "name a whole archive each"):
            self.remade(edit)

    def test_a_platform_missing_from_a_package_is_refused(self):
        # the repository's one package with a macos-arm64 build only, standing for the sample engine
        only = "org.oscairn.sfizz"
        for p in (mock.patch.object(pcm, "PLUGIN_ID", only), mock.patch.dict(performance.SUPPORTED, {only: "0.8"}),
                  mock.patch.dict(performance.PLUGIN_FILES, {only: pcm.PLUGIN_FILE}),
                  mock.patch.dict(performance.ENGINE_NAMES, {only: "Oscairn Sampler"})):
            p.start()
            self.addCleanup(p.stop)
        with mock.patch("perfconv.oscairn._platform", lambda: "linux-arm64"):
            with self.assertRaisesRegex(published.Unavailable, r"org\.oscairn\.sfizz 0\.8\.1 .* has no linux-arm64 build .*published: macos-arm64"):
                published.Plugins(self.repository()).version(only)
        # a build the manifest lists but the pieces do not hold
        def edit(index, put, blobs):
            pieces(index, put, blobs, "org.oscairn.fm", "0.6.1", lambda ps: ps.remove(next(p for p in ps if p.get("platform") == "linux-arm64")))
        with self.assertRaisesRegex(published.Unavailable, "its linux-arm64 build is not among its pieces"):
            published.Plugins(self.remade(edit)).version("org.oscairn.fm")
        # packing carries the builds there are
        _, manifest, _ = self.archive(self.convert(fx.part(0), args=("--pack-published", "--waves", fx.write_waves(self.tmp.name, 6))))
        sampler_platforms = [p["platform"] for p in manifest["parts"]
                             if p["kind"] == "build" and any(b["id"] == only for b in p["builds"])]
        self.assertEqual(sampler_platforms, ["macos-arm64"])

    def test_the_library_names_the_repository_of_each_plugin_on_the_web(self):
        web = "https://packages.example.org/test"

        def urlopen(url, timeout=None):  # the fixture as a web host: its files, and its blobs at the blob base
            for base, folder in ((web + "/", REPOSITORY), ("https://example.invalid/blobs-", os.path.join(REPOSITORY, "blobs"))):
                if url.startswith(base):
                    return open(os.path.join(folder, *url[len(base):].split("/")), "rb")
            raise OSError(f"not here: {url}")

        with mock.patch("urllib.request.urlopen", urlopen):
            for args in ((), ("--pack-published",)):
                with self.subTest(args=args):
                    _, manifest, doc = self.archive(self.convert(fx.part(2, "FM"), args=("--repository", web, *args)))
                    self.assertNotIn("pluginRepositories", manifest)  # format 4 carries repository on dependencies.packages
                    self.assertEqual(manifest["dependencies"], {"packages": [
                        {"id": "org.oscairn.effects", "version": "0.7.4", "repository": web},
                        {"id": "org.oscairn.effects.yamaha", "version": oscairn.MODEL_PACKAGES["org.oscairn.effects.yamaha"]},
                        {"id": "org.oscairn.fm", "version": "0.6.1", "repository": web}]})
                    self.assertNotIn("pluginRepositories", doc)
            with self.assertRaisesRegex(published.Unavailable, "not a repository address"):
                self.repository(address="https://Packages.example.org/test")
        _, manifest, _ = self.archive(self.convert(fx.part(2, "FM")))  # a folder is never named
        self.assertTrue(all("repository" not in d for d in manifest["dependencies"]["packages"]))

    def test_local_builds_are_marked_for_testing(self):
        with open(os.path.join(self.src, "400001-Performance.pfm"), "wb") as f:
            f.write(pfm.write(fx.performance(fx.part(2, "FM"))))
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            cli.main(["convert", self.src, "--out", os.path.join(self.tmp.name, "out"), "--plugin-dir", self.tmp.name])
        self.assertIn("local, self-signed plugin builds and is for testing only", err.getvalue())



class Official(unittest.TestCase):
    """The official repository's published releases (tests/published_records.json: the release records and the plugins
    their manifests list, from the package repository's records; no network)."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(os.path.dirname(__file__), "published_records.json")) as f:
            cls.records = json.load(f)

    def test_the_default_repository_key_is_the_published_root_key(self):
        self.assertEqual(published.OFFICIAL_ROOT_KEY, self.records["rootKey"])

    def test_every_plugin_the_converter_writes_by_default_is_published_in_its_series(self):
        for pid in (fm2.PLUGIN_ID, pcm.PLUGIN_ID, va.PLUGIN_ID, arp.PLUGIN_ID, effects.REVERB, effects.EQ, effects.DELAY,
                    effects.DYNAMICS, effects.TREMOLO_ROTARY, effects.CHORUS, effects.AMP_CHAIN_PLUGIN, effects.ROTARY):
            with self.subTest(plugin=pid):
                found = [(r["id"], v) for r in self.records["releases"] if published.holds(r["id"], pid) for i, v in r["plugins"] if i == pid]
                self.assertEqual(len(found), 1)
                self.assertTrue(published.supported(pid, found[0][1]))
                self.assertEqual(performance.RELEASED.get(pid, found[0][1]), found[0][1])
        self.assertIn(("org.oscairn.sample-types", "1.0.2"), [(r["id"], r["release"]) for r in self.records["releases"]])
        releases = {(r["id"], r["release"]) for r in self.records["releases"]}
        for pkg_id in ("org.oscairn.effects.yamaha", "org.oscairn.fm.yamaha", "org.oscairn.sampler.yamaha", "org.oscairn.va.yamaha"):
            with self.subTest(model_pack=pkg_id):
                self.assertIn((pkg_id, oscairn.MODEL_PACKAGES[pkg_id]), releases)


PUB = _keys(b"p" * 32)


def _zip_bytes(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in sorted(entries.items()):
            z.writestr(zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0)), data)
    return buf.getvalue()


def _make_repo_v2(dest, packages, blobs_data, index_version=2, revocations=None):
    """Writes a signed index v2 (format 4) repository at `dest`."""
    os.makedirs(os.path.join(dest, "index"), exist_ok=True)
    os.makedirs(os.path.join(dest, "revocations"), exist_ok=True)
    for sha, data in blobs_data.items():
        p = os.path.join(dest, "blobs", sha[:2])
        os.makedirs(p, exist_ok=True)
        with open(os.path.join(p, sha), "wb") as f:
            f.write(data)
    index = {"format": "oscairn.repository-index", "version": index_version, "repository": "org.example.v2",
             "serial": 1, "packages": packages}
    gz = gzip.compress(json.dumps(index).encode(), mtime=0)
    idx_sha = hashlib.sha256(gz).hexdigest()
    idx_path = f"index/{idx_sha}.json.gz"
    with open(os.path.join(dest, idx_path), "wb") as f:
        f.write(gz)
    rev_bytes = json.dumps(revocations if revocations is not None else revoke()).encode()
    rev_sha = hashlib.sha256(rev_bytes).hexdigest()
    rev_path = f"revocations/{rev_sha}.json"
    with open(os.path.join(dest, rev_path), "wb") as f:
        f.write(rev_bytes)
    root = {
        "format": "oscairn.repository", "version": 1, "repository": "org.example.v2", "name": "Test V2",
        "serial": 1, "rootKey": ROOT[3],
        "indexKey": {"key": INDEX[3], "signature": _sign(ROOT, b"oscairn-index-1\0" + (INDEX[3] + "\n").encode())},
        "index": {"path": idx_path, "sha256": idx_sha, "size": len(gz)},
        "revocations": {"path": rev_path, "sha256": rev_sha, "size": len(rev_bytes)},
    }
    root_bytes = json.dumps(root).encode()
    with open(os.path.join(dest, "repository.json"), "wb") as f:
        f.write(root_bytes)
    with open(os.path.join(dest, "repository.sig"), "w") as f:
        json.dump([{"key": INDEX[3], "signature": _sign(INDEX, b"oscairn-index-1\0" + root_bytes)}], f)
    return dest


def _sign_build(plugin_id, version, platform, digest, keys=PUB):
    msg = b"oscairn-build-1\0" + b"".join(x.encode() + b"\0" for x in ("clap", plugin_id, version, platform, digest))
    return {"key": keys[3], "signature": _sign(keys, msg)}


def _build_fm_v2_repo(dest, manifest_edit=None, version_edit=None, index_version=2, revocations=None):
    """Creates a minimal format 4 repo containing org.oscairn.fm 0.6.13 (packed macOS + direct Linux + licenses)
    and org.oscairn.effects 0.5.1 (two plugins sharing one direct-blob build)."""
    blobs = {}

    def put(data):
        sha = hashlib.sha256(data).hexdigest()
        blobs[sha] = data
        return {"sha256": sha, "size": len(data)}

    def sign_pkg(pkg_id, release_ver, manifest, index_parts=()):
        m_bytes = json.dumps(manifest).encode()
        m_ref = put(m_bytes)
        s_ref = put(json.dumps({"key": PUB[3], "signature": _sign(PUB, b"oscairn-archive-1\0" + m_bytes)}).encode())
        ver = {
            "version": release_ver, "channel": "stable", "manifest": m_ref, "signature": s_ref,
            "packageSignature": True, "requires": {}, "types": {"clap": len(manifest["plugins"])},
            "parts": list(index_parts), "yanked": None,
        }
        return ver

    # FM: macOS build is packed (pack 0 = build, pack 1 = Layouts/), Linux build is direct blob
    mac_data = b"org.oscairn.fm 0.6.13 macos-arm64\n"
    mac_sha = hashlib.sha256(mac_data).hexdigest()
    layout_data = b'{"layout":true}\n'
    layout_sha = hashlib.sha256(layout_data).hexdigest()
    pack0 = put(_zip_bytes({"oscairn-fm-macos-arm64.clap": mac_data}))
    pack1 = put(_zip_bytes({"Layouts/fm.json": layout_data}))
    mac_listing = put(json.dumps({
        "format": "oscairn.part", "version": 1,
        "files": [
            {"path": "Layouts/fm.json", "sha256": layout_sha, "size": len(layout_data), "pack": 1},
            {"path": "oscairn-fm-macos-arm64.clap", "sha256": mac_sha, "size": len(mac_data), "pack": 0},
        ],
        "packs": [pack0, pack1],
    }).encode())

    lin_data = b"org.oscairn.fm 0.6.13 linux-arm64\n"
    lin_ref = put(lin_data)
    lin_listing = put(json.dumps({
        "format": "oscairn.part", "version": 1,
        "files": [{"path": "oscairn-fm-linux-arm64.clap", "sha256": lin_ref["sha256"], "size": len(lin_data)}],
    }).encode())

    lic_data = b"MIT test license\n"
    lic_sha = hashlib.sha256(lic_data).hexdigest()
    lic_pack = put(_zip_bytes({"LICENSE": lic_data}))
    lic_listing = put(json.dumps({
        "format": "oscairn.part", "version": 1,
        "files": [{"path": "LICENSE", "sha256": lic_sha, "size": len(lic_data), "pack": 0}],
        "packs": [lic_pack],
    }).encode())

    fm_manifest = {
        "format": "oscairn.package", "version": 4, "id": "org.oscairn.fm", "name": "Oscairn FM",
        "release": "0.6.13", "license": "MIT",
        "source": {"url": "https://example.invalid/fm", "revision": "v0.6.13"},
        "plugins": [{"format": "clap", "id": "org.oscairn.fm", "version": "0.6.13", "name": "Oscairn FM",
                     "assets": [{"id": "org.oscairn.fm.models", "version": "1.0.0"}]}],
        "parts": [
            {"kind": "build", "role": "required", "platform": "macos-arm64", "listing": mac_listing,
             "installed": len(mac_data) + len(layout_data),
             "builds": [{"format": "clap", "id": "org.oscairn.fm", "version": "0.6.13",
                         "path": "oscairn-fm-macos-arm64.clap", "sha256": mac_sha,
                         "signatures": [_sign_build("org.oscairn.fm", "0.6.13", "macos-arm64", mac_sha)]}]},
            {"kind": "build", "role": "required", "platform": "linux-arm64", "listing": lin_listing,
             "installed": len(lin_data),
             "builds": [{"format": "clap", "id": "org.oscairn.fm", "version": "0.6.13",
                         "path": "oscairn-fm-linux-arm64.clap", "sha256": lin_ref["sha256"],
                         "signatures": [_sign_build("org.oscairn.fm", "0.6.13", "linux-arm64", lin_ref["sha256"])]}]},
            {"kind": "licenses", "role": "required", "listing": lic_listing, "installed": len(lic_data)},
        ],
    }
    if manifest_edit:
        manifest_edit(fm_manifest, put, blobs)
    fm_ver = sign_pkg("org.oscairn.fm", "0.6.13", fm_manifest,
                      index_parts=[{"kind": "assets", "role": "required", "id": "org.oscairn.fm.models", "version": "1.0.0"}])
    if version_edit:
        version_edit(fm_ver, put, blobs)

    # Effects: two plugins sharing one direct-blob macOS build
    eff_data = b"org.oscairn.effects.reverb@0.11.0,org.oscairn.effects.eq@0.5.0 0.7.1 macos-arm64\n"
    eff_ref = put(eff_data)
    eff_listing = put(json.dumps({
        "format": "oscairn.part", "version": 1,
        "files": [{"path": "oscairn-effects-macos-arm64.clap", "sha256": eff_ref["sha256"], "size": len(eff_data)}],
    }).encode())
    eff_manifest = {
        "format": "oscairn.package", "version": 4, "id": "org.oscairn.effects", "name": "Oscairn Effects",
        "release": "0.7.1", "license": "MIT",
        "plugins": [
            {"format": "clap", "id": "org.oscairn.effects.reverb", "version": "0.11.0", "name": "Reverb"},
            {"format": "clap", "id": "org.oscairn.effects.eq", "version": "0.5.0", "name": "EQ"},
        ],
        "parts": [
            {"kind": "build", "role": "required", "platform": "macos-arm64", "listing": eff_listing,
             "installed": len(eff_data),
             "builds": [
                 {"format": "clap", "id": "org.oscairn.effects.reverb", "version": "0.11.0",
                  "path": "oscairn-effects-macos-arm64.clap", "sha256": eff_ref["sha256"],
                  "signatures": [_sign_build("org.oscairn.effects.reverb", "0.11.0", "macos-arm64", eff_ref["sha256"])]},
                 {"format": "clap", "id": "org.oscairn.effects.eq", "version": "0.5.0",
                  "path": "oscairn-effects-macos-arm64.clap", "sha256": eff_ref["sha256"],
                  "signatures": [_sign_build("org.oscairn.effects.eq", "0.5.0", "macos-arm64", eff_ref["sha256"])]},
             ]},
        ],
    }
    eff_ver = sign_pkg("org.oscairn.effects", "0.7.1", eff_manifest)

    pub_info = {"id": "org.example", "name": "Example", "key": published.key_id(PUB[3])}
    packages = [
        {"id": "org.oscairn.fm", "name": "Oscairn FM", "publisher": pub_info, "versions": [fm_ver]},
        {"id": "org.oscairn.effects", "name": "Oscairn Effects", "publisher": pub_info, "versions": [eff_ver]},
    ]
    return _make_repo_v2(dest, packages, blobs, index_version=index_version, revocations=revocations), pack1["sha256"]


class Format4(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch("perfconv.clapinfo.descriptors", declared),
                  mock.patch("perfconv.oscairn._platform", lambda: "macos-arm64"),
                  mock.patch.dict(performance.SUPPORTED, {fm2.PLUGIN_ID: "0.6"})):
            p.start()
            self.addCleanup(p.stop)

    def _repo(self, name="repo", **kw):
        dest, _ = _build_fm_v2_repo(os.path.join(self.tmp.name, name), **kw)
        return published.Repository(dest, ROOT[3], os.path.join(self.tmp.name, "cache-" + name))

    def test_reads_packed_and_direct_builds_and_multi_plugin_package(self):
        repo = self._repo()
        plugins = published.Plugins(repo)
        self.assertEqual(plugins.version("org.oscairn.fm"), "0.6.13")
        self.assertEqual(plugins.hint("org.oscairn.fm"), "oscairn-fm-macos-arm64.clap")
        self.assertEqual(sorted(plugins.chosen["org.oscairn.fm"].builds), ["linux-arm64", "macos-arm64"])
        # Shared build part for two plugins
        self.assertEqual(plugins.version("org.oscairn.effects.reverb"), "0.11.0")
        self.assertEqual(plugins.version("org.oscairn.effects.eq"), "0.5.0")
        # Asset libraries declared on format 4 plugin entries are surfaced in packages()
        fm_pkg = next(p for p in plugins.packages() if p["id"] == "org.oscairn.fm")
        self.assertEqual(fm_pkg["assets"], [{"id": "org.oscairn.fm.models", "version": "1.0.0"}])

    def test_packer_exports_format4_builds_licenses_and_source(self):
        repo = self._repo()
        plugins = published.Plugins(repo, devices=("macos-arm64", "linux-arm64"))
        plugins.version("org.oscairn.fm")
        plugins.version("org.oscairn.effects.reverb")
        plugins.version("org.oscairn.effects.eq")
        packed, build_parts, license_files = plugins.packer({
            ("clap", "org.oscairn.fm", "0.6.13"),
            ("clap", "org.oscairn.effects.reverb", "0.11.0"),
            ("clap", "org.oscairn.effects.eq", "0.5.0"),
        })
        fm = next(p for p in packed if p["id"] == "org.oscairn.fm")
        self.assertNotIn("builds", fm)
        fm_parts = [p for p in build_parts if any(b["id"] == "org.oscairn.fm" for b in p["builds"])]
        self.assertEqual(sorted(p["platform"] for p in fm_parts), ["linux-arm64", "macos-arm64"])
        self.assertTrue(all(any(k.endswith(".clap") for k in p["files"]) for p in fm_parts))
        # Layouts/ is not pulled into the build path
        self.assertFalse(any("Layouts" in k for p in build_parts for k in p["files"]))
        with open(license_files["org.oscairn.fm/LICENSE"], "rb") as f:
            self.assertEqual(f.read(), b"MIT test license\n")
        with open(license_files["org.oscairn.fm/SOURCE"], "rb") as f:
            self.assertEqual(f.read(), b"https://example.invalid/fm v0.6.13\n")
        # Both effects plugins share one build part (no duplicate blob)
        eff_parts = [p for p in build_parts if any(b["id"].startswith("org.oscairn.effects.") for b in p["builds"])]
        self.assertEqual(len(eff_parts), 1)
        self.assertEqual(sorted(b["id"] for b in eff_parts[0]["builds"]),
                         ["org.oscairn.effects.eq", "org.oscairn.effects.reverb"])
        self.assertEqual({b["path"] for b in eff_parts[0]["builds"]}, {"oscairn-effects-macos-arm64.clap"})

    def test_unused_pack_is_not_fetched_when_only_build_is_needed(self):
        dest, pack1_sha = _build_fm_v2_repo(os.path.join(self.tmp.name, "lazy"))
        os.remove(os.path.join(dest, "blobs", pack1_sha[:2], pack1_sha))
        plugins = published.Plugins(published.Repository(dest, ROOT[3], os.path.join(self.tmp.name, "cache-lazy")))
        self.assertEqual(plugins.version("org.oscairn.fm"), "0.6.13")

    def test_chunked_file_and_directory_bundle_unpack(self):
        blobs = {}

        def put(data):
            sha = hashlib.sha256(data).hexdigest()
            blobs[sha] = data
            return {"sha256": sha, "size": len(data)}

        with mock.patch.object(published, "CHUNK", 16):
            payload = b"0123456789abcdef" + b"ghijklmnopqrstuv" + b"wxyz"
            c0, c1, c2 = put(payload[:16]), put(payload[16:32]), put(payload[32:])
            plist = b"<plist/>"
            plist_ref = put(plist)
            listing = put(json.dumps({
                "format": "oscairn.part", "version": 1,
                "files": [
                    {"path": "foo.clap/Contents/Info.plist", "sha256": plist_ref["sha256"], "size": len(plist)},
                    {"path": "foo.clap/Contents/MacOS/foo", "sha256": hashlib.sha256(payload).hexdigest(),
                     "size": len(payload), "chunks": [c0["sha256"], c1["sha256"], c2["sha256"]]},
                ],
            }).encode())
            bundle_digest = hashlib.sha256(
                f"Contents/Info.plist\n{plist_ref['sha256']}\nContents/MacOS/foo\n{hashlib.sha256(payload).hexdigest()}\n".encode()
            ).hexdigest()
            manifest = {
                "format": "oscairn.package", "version": 4, "id": "org.example.foo", "name": "Foo", "release": "0.1.0",
                "plugins": [{"format": "clap", "id": "org.example.foo", "version": "0.1.0", "name": "Foo"}],
                "parts": [{"kind": "build", "role": "required", "platform": "macos-arm64", "listing": listing,
                           "installed": len(payload) + len(plist),
                           "builds": [{"format": "clap", "id": "org.example.foo", "version": "0.1.0",
                                       "path": "foo.clap", "sha256": bundle_digest,
                                       "signatures": [_sign_build("org.example.foo", "0.1.0", "macos-arm64", bundle_digest)]}]}],
            }
            m_bytes = json.dumps(manifest).encode()
            ver = {"version": "0.1.0", "manifest": put(m_bytes),
                   "signature": put(json.dumps({"key": PUB[3], "signature": _sign(PUB, b"oscairn-archive-1\0" + m_bytes)}).encode()),
                   "types": {"clap": 1}}
            pub_info = {"id": "org.example", "name": "Example", "key": published.key_id(PUB[3])}
            dest = _make_repo_v2(os.path.join(self.tmp.name, "chunked"),
                                 [{"id": "org.example.foo", "publisher": pub_info, "versions": [ver]}], blobs)
            repo = published.Repository(dest, ROOT[3], os.path.join(self.tmp.name, "cache-chunked"))
            with mock.patch("perfconv.clapinfo.descriptors", lambda p: {"org.example.foo": {"version": "0.1.0", "contexts": True}}):
                plugins = published.Plugins(repo, pins={"org.example.foo": "0.1.0"})
                self.assertEqual(plugins.version("org.example.foo"), "0.1.0")
                with open(os.path.join(plugins.chosen["org.example.foo"].builds["macos-arm64"], "Contents/MacOS/foo"), "rb") as f:
                    self.assertEqual(f.read(), payload)
                _, build_parts, _ = plugins.packer({("clap", "org.example.foo", "0.1.0")})
                self.assertEqual(len(build_parts), 1)
                self.assertIn("foo.clap/Contents/MacOS/foo", build_parts[0]["files"])

    def test_refuses_invalid_index_v2_and_format4_packages(self):
        # Unsupported index version
        with self.assertRaisesRegex(published.Unavailable, "unsupported index version"):
            self._repo("badver", index_version=3)
        # Missing signature
        with self.assertRaisesRegex(published.Unavailable, "carries no package signature"):
            self._repo("nosig", version_edit=lambda v, put, b: v.pop("signature")).find("org.oscairn.fm")
        # Bad manifest version
        with self.assertRaisesRegex(published.Unavailable, "not format oscairn.package, version 4"):
            self._repo("mver", manifest_edit=lambda m, put, b: m.update(version=3)).find("org.oscairn.fm")
        # Mismatched release
        with self.assertRaisesRegex(published.Unavailable, "manifest release"):
            self._repo("mrel", manifest_edit=lambda m, put, b: m.update(release="0.6.11")).find("org.oscairn.fm")
        # Revoked publisher key
        with self.assertRaisesRegex(published.Unavailable, "publisher's key was revoked"):
            self._repo("revk", revocations=revoke(keys=[{"key": PUB[3], "reason": "bad", "date": "2026-12-17"}])).find("org.oscairn.fm")
        # Extra entry in pack
        def add_extra(m, put, b):
            mac = m["parts"][0]
            lst = json.loads(b[mac["listing"]["sha256"]])
            lst["packs"][0] = put(_zip_bytes({"oscairn-fm-macos-arm64.clap": b"org.oscairn.fm 0.6.13 macos-arm64\n", "evil": b"x"}))
            mac["listing"] = put(json.dumps(lst).encode())
        with self.assertRaisesRegex(published.Unavailable, "not allowed: 'evil'"):
            published.Plugins(self._repo("extra", manifest_edit=add_extra)).version("org.oscairn.fm")

    def test_model_pack_dependencies_resolved_from_format4_repository(self):
        blobs = {}

        def put(data):
            sha = hashlib.sha256(data).hexdigest()
            blobs[sha] = data
            return {"sha256": sha, "size": len(data)}

        def make_model_ver(pkg_id, rel, items_list, *, channel="stable", yanked=None):
            listing = put(json.dumps({"format": "oscairn.part", "version": 1, "files": [
                {"path": "Models/m.json", "sha256": hashlib.sha256(b"{}").hexdigest(), "size": 2},
            ]}).encode())
            manifest = {
                "format": "oscairn.package", "version": 4, "id": pkg_id, "name": pkg_id, "release": rel,
                "plugins": [],
                "parts": [{
                    "kind": "library", "role": "required", "id": pkg_id, "version": "1", "name": pkg_id,
                    "listing": listing, "installed": 2,
                    "items": [{"kind": k, "id": i, "name": i, "path": f"Models/{i}", "signatures": []} for k, i in items_list],
                }],
            }
            m_bytes = json.dumps(manifest).encode()
            types = {}
            for k, _ in items_list:
                types[k] = types.get(k, 0) + 1
            return {
                "version": rel, "channel": channel, "yanked": yanked,
                "manifest": put(m_bytes),
                "signature": put(json.dumps({"key": PUB[3], "signature": _sign(PUB, b"oscairn-archive-1\0" + m_bytes)}).encode()),
                "types": types,
            }

        pub_info = {"id": "org.example", "name": "Example", "key": published.key_id(PUB[3])}
        packages = [
            {"id": "org.oscairn.fm.yamaha", "publisher": pub_info, "versions": [
                make_model_ver("org.oscairn.fm.yamaha", "0.1.1", [("org.oscairn.fm.model", "org.oscairn.fm.yamaha-fm-x")]),
                make_model_ver("org.oscairn.fm.yamaha", "0.2.0", [("org.oscairn.fm.model", "org.oscairn.fm.yamaha-fm-x")]),
                make_model_ver("org.oscairn.fm.yamaha", "0.2.1", [("org.oscairn.fm.model", "org.oscairn.fm.yamaha-fm-x")], yanked="bad"),
                make_model_ver("org.oscairn.fm.yamaha", "0.3.0-beta.1", [("org.oscairn.fm.model", "org.oscairn.fm.yamaha-fm-x")], channel="beta"),
            ]},
            {"id": "org.oscairn.effects.yamaha", "publisher": pub_info, "versions": [
                make_model_ver("org.oscairn.effects.yamaha", "0.4.4", [("org.oscairn.effects.reverb-model", "org.oscairn.reverb.yamaha-rev-x-hall")]),
            ]},
            {"id": "org.oscairn.effects.roland", "publisher": pub_info, "versions": [
                make_model_ver("org.oscairn.effects.roland", "0.1.0", [("org.oscairn.effects.chorus-model", "org.oscairn.chorus.roland-ce-1")]),
            ]},
            {"id": "org.oscairn.organ.roland", "publisher": pub_info, "versions": [
                make_model_ver("org.oscairn.organ.roland", "0.1.2", [("org.oscairn.organ.voicing", "org.oscairn.organ.roland-vtw")]),
            ]},
        ]
        dest = _make_repo_v2(os.path.join(self.tmp.name, "models-repo"), packages, blobs)
        repo = published.Repository(dest, ROOT[3], os.path.join(self.tmp.name, "cache-models"))
        plugins = published.Plugins(repo)

        # Picks newest stable non-yanked release (0.2.0, not yanked 0.2.1 or beta 0.3.0-beta.1)
        sha = "b" * 64
        deps = plugins.dependencies(set(), {
            ("org.oscairn.fm.model", "org.oscairn.fm.yamaha-fm-x", sha),
            ("org.oscairn.effects.reverb-model", "org.oscairn.reverb.yamaha-rev-x-hall", sha),
            ("org.oscairn.organ.voicing", "org.oscairn.organ.roland-vtw", sha),
            ("org.oscairn.va.model", "org.oscairn.va.yamaha-an-x", sha),  # not in this repo -> static fallback
        })
        self.assertEqual(deps, [
            {"id": "org.oscairn.effects.yamaha", "version": "0.4.4"},
            {"id": "org.oscairn.fm.yamaha", "version": "0.2.0"},
            {"id": "org.oscairn.organ.roland", "version": "0.1.2"},
            {"id": "org.oscairn.va.yamaha", "version": oscairn.MODEL_PACKAGES["org.oscairn.va.yamaha"]},
        ])

        # Web repository attaches `repository` only to packs resolved from that repository.
        web = "https://packages.example.org/models"

        def urlopen(url, timeout=None):
            if url.startswith(web + "/"):
                return open(os.path.join(dest, *url[len(web) + 1:].split("/")), "rb")
            raise OSError(f"not here: {url}")

        with mock.patch("urllib.request.urlopen", urlopen):
            web_repo = published.Repository(web, ROOT[3], os.path.join(self.tmp.name, "cache-models-web"))
            web_plugins = published.Plugins(web_repo)
            root = os.path.join(self.tmp.name, "lib-web")
            nodes = [
                oscairn.node("node-1", "FM", "org.oscairn.fm", "0.6.16", "oscairn-fm.clap",
                             assets=[oscairn.model_asset("org.oscairn.fm.model", "org.oscairn.fm.yamaha-fm-x", sha)]),
                oscairn.effect_node("node-2", "Rev", "org.oscairn.effects.reverb", "0.11.1", "oscairn-effects.clap",
                                    assets=[oscairn.model_asset("org.oscairn.effects.reverb-model", "org.oscairn.reverb.yamaha-rev-x-hall", sha)]),
                oscairn.node("node-3", "VA", "org.oscairn.va", "0.18.2", "oscairn-va.clap",
                             assets=[oscairn.model_asset("org.oscairn.va.model", "org.oscairn.va.yamaha-an-x", sha)]),
            ]
            parts = [oscairn.part(1, "P", ["node-1", "node-2", "node-3"], [oscairn.zone()])]
            doc = oscairn.performance_doc(oscairn.info("0123456789abcdef", "Web"), 120, nodes, oscairn.part_wires(parts, nodes), parts)
            oscairn.write_item(os.path.join(root, "Performances", "Web.oscairn"), doc, {}, "performance.json")
            out_olib = os.path.join(self.tmp.name, "web.olib")
            manifest = oscairn.write_archive(out_olib, "lib-id", "Web", root,
                                             [("performance", "0123456789abcdef", "Web", "Performances/Web.oscairn")],
                                             dependencies=web_plugins.dependencies, release="2")
            self.assertEqual(manifest["release"], "2")
            self.assertEqual(manifest["dependencies"], {"packages": [
                {"id": "org.oscairn.effects.yamaha", "version": "0.4.4", "repository": web},
                {"id": "org.oscairn.fm.yamaha", "version": "0.2.0", "repository": web},
                {"id": "org.oscairn.va.yamaha", "version": oscairn.MODEL_PACKAGES["org.oscairn.va.yamaha"]},
            ]})


if __name__ == "__main__":
    unittest.main()
