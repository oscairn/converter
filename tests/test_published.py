"""Plugins from a package repository: tests/repository, made by tests/make_repository.sh with
Oscairn's oscairn-sign. Its builds are text files ("<IDs> <version> <platform>"), so reading
what a build declares is stood in for."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from perfconv import cli, ed25519, oscairn, pfm, published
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


class Published(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "src")
        os.makedirs(self.src)
        for p in (mock.patch("perfconv.clapinfo.descriptors", declared),
                  mock.patch("perfconv.oscairn._platform", lambda: "macos-arm64")):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def repository(self, root_key=ROOT_KEY, address=REPOSITORY):
        return published.Repository(address, root_key, os.path.join(self.tmp.name, "cache"))

    def convert(self, *parts, args=()):
        with open(os.path.join(self.src, "400001-Performance.pfm"), "wb") as f:
            f.write(pfm.write(fx.performance(*parts)))
        out = os.path.join(self.tmp.name, "out")
        with contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["convert", self.src, "--out", out, "--no-arps", "--repository", REPOSITORY,
                             "--repository-key", ROOT_KEY, "--package-cache", os.path.join(self.tmp.name, "cache"), *args])
        self.assertEqual(code, 0)
        return out

    def archive(self, out):
        z = zipfile.ZipFile(os.path.join(out, "Converted Performances.olib"))
        self.addCleanup(z.close)
        manifest = json.loads(z.read("library.json"))
        item = next(i for i in manifest["items"] if i["kind"] == "performance")
        return z, manifest, json.loads(z.read(item["path"] + "/performance.json"))

    def test_the_newest_stable_supported_version_is_taken(self):
        # 0.5.3 is yanked, 0.5.4 beta and 0.6.0 past the series the converter writes
        _, version, _, _, entry = self.repository().find("org.oscairn.fm")
        self.assertEqual((version["version"], entry["version"]), ("0.5.2", "0.5.2"))
        _, version, _, _, entry = self.repository().find("org.oscairn.effects.eq")  # under its package's ID
        self.assertEqual((version["version"], entry["version"]), ("0.1.0", "0.1.1"))

    def test_a_pinned_version_is_taken(self):
        _, _, doc = self.archive(self.convert(fx.part(2, "FM"), args=("--plugin-version", "org.oscairn.fm=0.5.1")))
        self.assertEqual({n["plugin"]["version"] for n in doc["nodes"] if n["plugin"]["id"] == "org.oscairn.fm"}, {"0.5.1"})
        with self.assertRaisesRegex(published.Unavailable, r"no version 0\.5\.3"):  # yanked
            self.repository().find("org.oscairn.fm", "0.5.3")

    def test_an_unpublished_plugin_stops_the_run(self):
        with self.assertRaisesRegex(SystemExit, r"org.oscairn.analog: .*\(no release holds it\)"):
            self.convert(fx.part(2, "FM"), fx.part(3, "AN"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "out", "Converted Performances.olib")))
        with self.assertRaisesRegex(published.Unavailable, r"no version 9\.9\.9 \(published: 0\.6\.0, 0\.5\.4, 0\.5\.2, 0\.5\.1\)"):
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
        out = self.convert(fx.part(2, "FM"))
        _, manifest, doc = self.archive(out)
        fm = [n["plugin"] for n in doc["nodes"] if n["plugin"]["id"] == "org.oscairn.fm"]
        self.assertEqual(fm, [{"format": "clap", "id": "org.oscairn.fm", "version": "0.5.2", "pathHint": "oscairn-fm.clap"}])
        self.assertEqual(manifest["plugins"], [])  # referenced, not carried
        locked = {(e["id"], e["platform"]) for e in doc["lock"]["plugins"]}
        self.assertIn(("org.oscairn.fm", "macos-arm64"), locked)
        self.assertIn(("org.oscairn.fm", "linux-arm64"), locked)
        _, _, archive, release, _ = self.repository().find("org.oscairn.fm")
        digests = {b["platform"]: b["sha256"] for b in release["plugins"][0]["builds"]}
        self.assertEqual({e["platform"]: e["sha256"] for e in doc["lock"]["plugins"] if e["id"] == "org.oscairn.fm"}, digests)
        with open(os.path.join(out, "report.json")) as f:
            needs = {p["id"]: p for p in json.load(f)["packages"]}
        self.assertEqual((needs["org.oscairn.fm"]["version"], needs["org.oscairn.fm"]["assets"]),
                         ("0.5.2", [{"id": "org.oscairn.fm-cartridges", "version": "1.0.0"}]))

    def test_pack_published_carries_every_platform_s_signed_build(self):
        z, manifest, doc = self.archive(self.convert(fx.part(2, "FM"), args=("--pack-published",)))
        fm = next(p for p in manifest["plugins"] if p["id"] == "org.oscairn.fm")
        self.assertEqual(sorted(b["platform"] for b in fm["builds"]), ["linux-arm64", "macos-arm64"])
        key = None
        for b in fm["builds"]:
            data = z.read(b["path"])
            self.assertEqual(data.decode().split(), ["org.oscairn.fm", "0.5.2", b["platform"]])
            self.assertEqual(oscairn.hashlib.sha256(data).hexdigest(), b["sha256"])
            self.assertEqual(manifest["files"][b["path"]], b["sha256"])
            message = b"oscairn-build-1\0" + b"".join(x.encode() + b"\0" for x in ("clap", "org.oscairn.fm", "0.5.2", b["platform"], b["sha256"]))
            key = b["signatures"][0]["key"]
            self.assertTrue(ed25519.verify(bytes.fromhex(key), message, bytes.fromhex(b["signatures"][0]["signature"])))
        self.assertEqual(published.key_id(key), self.repository().index["packages"][1]["publisher"]["key"])
        self.assertEqual(z.read("Licenses/org.oscairn.fm/LICENSE"), b"test licence\n")
        self.assertEqual(z.read("Licenses/org.oscairn.fm/SOURCE"), b"https://example.invalid/src v0.5.2\n")
        self.assertTrue(all(n["plugin"]["pathHint"] == n["plugin"]["pathHint"].rsplit("/", 1)[-1] for n in doc["nodes"]))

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
                    used = sorted({n["plugin"]["id"] for n in doc["nodes"]})
                    self.assertIn("org.oscairn.fm", used)
                    self.assertEqual(manifest["pluginRepositories"],
                                     [{"format": "clap", "id": i, "repository": {"address": web, "key": ROOT_KEY}} for i in used])
                    self.assertNotIn("pluginRepositories", doc)  # Performance 13 refuses it
            with self.assertRaisesRegex(published.Unavailable, "not a repository address"):
                self.repository(address="https://Packages.example.org/test")
        _, manifest, _ = self.archive(self.convert(fx.part(2, "FM")))  # a folder is never named
        self.assertNotIn("pluginRepositories", manifest)

    def test_local_builds_are_marked_for_testing(self):
        with open(os.path.join(self.src, "400001-Performance.pfm"), "wb") as f:
            f.write(pfm.write(fx.performance(fx.part(2, "FM"))))
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            cli.main(["convert", self.src, "--out", os.path.join(self.tmp.name, "out"), "--plugin-dir", self.tmp.name])
        self.assertIn("local, self-signed plugin builds and is for testing only", err.getvalue())


if __name__ == "__main__":
    unittest.main()
