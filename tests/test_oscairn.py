import hashlib
import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

from perfconv import oscairn


def info_span(text):
    """The info object's span, found as Oscairn finds it (by its key, outside strings)."""
    at = text.index(',"info":{') + 8
    depth, quoted, escaped = 0, False, False
    for i in range(at, len(text)):
        ch = text[i]
        if quoted:
            escaped, quoted = (not escaped and ch == "\\"), (quoted and not (ch == '"' and not escaped))
            continue
        if ch == '"':
            quoted = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return at, i + 1


class Documents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def write_performance(self):
        n = oscairn.node("node-1", "Lead", "org.oscairn.fm", "0.1.0", "/x/oscairn-fm.clap")
        doc = oscairn.performance_doc(oscairn.info("0123456789abcdef", 'Lead "x"'), 120, [n],
                                      [oscairn.wire("notes", 1, "input", "node-1", False),
                                       oscairn.wire("audio", 1, "node-1", "output", True)],
                                      [oscairn.part(1, "Lead", ["node-1"], [oscairn.zone((36, 60), (1, 127))])])
        folder = os.path.join(self.tmp.name, "P.oscairn")
        oscairn.write_item(folder, doc, {"node-1": oscairn.NodeState("org.oscairn.fm", "oscairn-fm-contexts 2\n")}, "performance.json")
        return folder

    def test_content_hash_as_the_reader_recomputes_it(self):
        folder = self.write_performance()
        text = open(os.path.join(folder, "performance.json")).read()
        doc = json.loads(text)
        a, b = info_span(text)
        summary = text[:a] + text[b:] + "\n"
        for rel in ["node-1/snapshot", "node-1/state/plugin.id", "node-1/state/state.clap"]:
            data = open(os.path.join(folder, "nodes", rel), "rb").read()
            summary += rel + " " + hashlib.sha256(data).hexdigest() + "\n"
        self.assertEqual(doc["info"]["hash"], hashlib.sha256(summary.encode()).hexdigest())

    def test_document_shape(self):
        doc = json.load(open(os.path.join(self.write_performance(), "performance.json")))
        self.assertEqual((doc["format"], doc["version"]), ("oscairn.performance", 14))
        self.assertEqual(doc["dependencies"], {"items": []})
        self.assertEqual(list(doc)[:5], ["format", "version", "info", "libraries", "dependencies"])
        self.assertTrue(all("sound" in n and n["sound"] is None for n in doc["nodes"]))  # no shared instance
        sound = oscairn.sound_doc(oscairn.info("0123456789abcdee", "Lead"), *doc["nodes"])
        self.assertEqual((sound["format"], sound["version"]), ("oscairn.sound", 9))
        self.assertEqual(sound["dependencies"], {"items": []})
        self.assertEqual(list(sound)[:5], ["format", "version", "info", "libraries", "dependencies"])
        self.assertEqual(doc["master"], {"level": 1.0, "pan": 0.0})
        self.assertEqual(len(doc["pads"]["banks"]), 8)
        self.assertEqual(doc["parts"][0]["input"]["zones"][0]["keys"], [36, 60])
        self.assertEqual(open(os.path.join(self.tmp.name, "P.oscairn/nodes/node-1/state/plugin.id")).read(), "org.oscairn.fm")

    def test_item_dependencies_normalized_and_hashed(self):
        h1, h2 = "a" * 64, "b" * 64
        assets = [
            # ordinary user asset (optional or not): not a model item dependency
            {"library": "user", "path": "0123456789abcdef/phrase.oarp", "sha256": h1, "optional": True},
            # draft-4 sample/waveform refs: not model item dependencies
            {"library": "", "path": "sample:abc123", "sha256": h1, "optional": True},
            {"library": "", "path": "waveform:def456", "sha256": h1, "optional": True},
            # non-optional empty-library ref: not a model item dependency
            {"library": "", "path": "org.oscairn.effects.rotary-model:ignored", "sha256": h1},
            # model item references, unsorted and with duplicates
            {"library": "", "path": "org.oscairn.organ.voicing:b3-classic", "sha256": h2, "optional": True},
            {"library": "", "path": "org.oscairn.effects.rotary-model:yamaha-vcm-classic", "sha256": h1, "optional": True},
            {"library": "", "path": "org.oscairn.effects.rotary-model:yamaha-vcm-classic", "sha256": h1, "optional": True},
        ]
        n = oscairn.node("node-1", "Organ", "org.oscairn.organ", "0.2.3", "/x/oscairn-organ.clap", assets=assets)
        expected = {"items": [
            {"type": "org.oscairn.effects.rotary-model", "id": "yamaha-vcm-classic", "sha256": h1},
            {"type": "org.oscairn.organ.voicing", "id": "b3-classic", "sha256": h2},
        ]}
        doc = oscairn.performance_doc(oscairn.info("0123456789abcdef", "Organ"), 120, [n],
                                      [oscairn.wire("notes", 1, "input", "node-1", False),
                                       oscairn.wire("audio", 1, "node-1", "output", True)],
                                      [oscairn.part(1, "Organ", ["node-1"], [oscairn.zone()])])
        self.assertEqual(doc["dependencies"], expected)
        sound = oscairn.sound_doc(oscairn.info("0123456789abcdee", "Organ"), n)
        self.assertEqual(sound["dependencies"], expected)
        folder = os.path.join(self.tmp.name, "O.oscairn")
        oscairn.write_item(folder, doc, {"node-1": oscairn.NodeState("org.oscairn.organ", b"state")}, "performance.json")
        text = open(os.path.join(folder, "performance.json")).read()
        written = json.loads(text)
        self.assertEqual(written["dependencies"], expected)
        a, b = info_span(text)
        summary = text[:a] + text[b:] + "\n"
        for rel in ["node-1/snapshot", "node-1/state/plugin.id", "node-1/state/state.clap"]:
            data = open(os.path.join(folder, "nodes", rel), "rb").read()
            summary += rel + " " + hashlib.sha256(data).hexdigest() + "\n"
        self.assertEqual(written["info"]["hash"], hashlib.sha256(summary.encode()).hexdigest())

    def test_item_dependencies_reject_invalid_references(self):
        good_hash = "0" * 64
        for bad in (
            {"library": "", "path": "notdotted:id", "sha256": good_hash, "optional": True},
            {"library": "", "path": "org.oscairn.model:", "sha256": good_hash, "optional": True},
            {"library": "", "path": "org.oscairn.model:" + "x" * 65, "sha256": good_hash, "optional": True},
            {"library": "", "path": "org.oscairn.model:id", "sha256": "ABCDEF" + "0" * 58, "optional": True},
        ):
            n = oscairn.node("node-1", "X", "org.oscairn.fm", "0.1.0", "/x/a.clap", assets=[bad])
            with self.assertRaises(ValueError):
                oscairn.item_dependencies([n])

    def test_item_dependencies_collect_and_deduplicate_item_choices(self):
        h1, h2 = "1" * 64, "2" * 64
        n1 = oscairn.effect_node("node-1", "Rev", "org.oscairn.effects.reverb", "0.8.1", "/x/fx.clap",
                                 assets=[oscairn.model_asset("org.oscairn.effects.reverb-model", "org.oscairn.reverb.yamaha-spx-hall", h1)],
                                 item_choices=[{"picker": "model", "value": 0, "type": "org.oscairn.effects.reverb-model",
                                                "id": "org.oscairn.reverb.yamaha-spx-hall", "sha256": h1}])
        n2 = oscairn.effect_node("node-2", "Dly", "org.oscairn.effects.delay", "0.3.1", "/x/fx.clap",
                                 item_choices=[{"picker": "model", "value": 1, "type": "org.oscairn.effects.delay-model",
                                                "id": "org.oscairn.delay.yamaha-delay-lr", "sha256": h2}])
        self.assertEqual(oscairn.item_dependencies([n1, n2]), {"items": [
            {"type": "org.oscairn.effects.delay-model", "id": "org.oscairn.delay.yamaha-delay-lr", "sha256": h2},
            {"type": "org.oscairn.effects.reverb-model", "id": "org.oscairn.reverb.yamaha-spx-hall", "sha256": h1},
        ]})

    def test_model_package_mapping_and_archive_dependencies(self):
        self.assertEqual(oscairn.model_package_for("org.oscairn.effects.reverb-model", "org.oscairn.reverb.yamaha-rev-x-hall"),
                         "org.oscairn.effects.yamaha")
        self.assertEqual(oscairn.model_package_for("org.oscairn.effects.chorus-model", "org.oscairn.chorus.roland-ce-1"),
                         "org.oscairn.effects.roland")
        self.assertEqual(oscairn.model_package_for("org.oscairn.fm.model", "org.oscairn.fm.yamaha-fm-x"),
                         "org.oscairn.fm.yamaha")
        self.assertEqual(oscairn.model_package_for("org.oscairn.sampler.model", "org.oscairn.sampler.yamaha-awm2"),
                         "org.oscairn.sampler.yamaha")
        self.assertEqual(oscairn.model_package_for("org.oscairn.va.model", "org.oscairn.va.yamaha-an-x"),
                         "org.oscairn.va.yamaha")
        self.assertEqual(oscairn.model_package_for("org.oscairn.organ.voicing", "org.oscairn.organ.roland-vtw"),
                         "org.oscairn.organ.roland")
        self.assertEqual(oscairn.model_package_for("org.oscairn.organ.voicing", "org.oscairn.organ.setbfree"),
                         "org.oscairn.organ.setbfree")
        self.assertIsNone(oscairn.model_package_for("org.oscairn.effects.rotary-model", "org.oscairn.rotary.oscairn"))
        self.assertIsNone(oscairn.model_package_for("org.oscairn.organ.voicing", "org.oscairn.organ.oscairn"))
        self.assertIsNone(oscairn.model_package_for("org.oscairn.effects.reverb-model", "org.oscairn.reverb.unknown-hall"))

        sha = "a" * 64
        root = os.path.join(self.tmp.name, "model-lib")
        nodes = [
            oscairn.node("node-1", "FM", "org.oscairn.fm", "0.6.16", "oscairn-fm.clap",
                         assets=[oscairn.model_asset("org.oscairn.fm.model", "org.oscairn.fm.yamaha-fm-x", sha)]),
            oscairn.node("node-2", "VA", "org.oscairn.va", "0.18.2", "oscairn-va.clap",
                         assets=[oscairn.model_asset("org.oscairn.va.model", "org.oscairn.va.yamaha-an-x", sha)]),
            oscairn.node("node-3", "PCM", "org.oscairn.sampler", "0.13.4", "oscairn-sampler.clap",
                         assets=[oscairn.model_asset("org.oscairn.sampler.model", "org.oscairn.sampler.yamaha-awm2", sha)]),
            oscairn.effect_node("node-4", "Rev", "org.oscairn.effects.reverb", "0.11.1", "oscairn-effects.clap",
                                item_choices=[{"picker": "model", "value": 0, "type": "org.oscairn.effects.reverb-model",
                                               "id": "org.oscairn.reverb.yamaha-rev-x-hall", "sha256": sha}]),
        ]
        parts = [oscairn.part(1, "P", ["node-1", "node-2", "node-3", "node-4"], [oscairn.zone()])]
        doc = oscairn.performance_doc(oscairn.info("0123456789abcdef", "All"), 120, nodes, oscairn.part_wires(parts, nodes), parts)
        oscairn.write_item(os.path.join(root, "Performances", "All.oscairn"), doc, {}, "performance.json")
        path = os.path.join(self.tmp.name, "models.olib")
        items = [("performance", "0123456789abcdef", "All", "Performances/All.oscairn")]

        # Without a dependencies callback, model packs are still pinned.
        manifest = oscairn.write_archive(path, "lib-id", "Lib", root, items)
        self.assertEqual(manifest["dependencies"], {"packages": [
            {"id": "org.oscairn.effects.yamaha", "version": oscairn.MODEL_PACKAGES["org.oscairn.effects.yamaha"]},
            {"id": "org.oscairn.fm.yamaha", "version": oscairn.MODEL_PACKAGES["org.oscairn.fm.yamaha"]},
            {"id": "org.oscairn.sampler.yamaha", "version": oscairn.MODEL_PACKAGES["org.oscairn.sampler.yamaha"]},
            {"id": "org.oscairn.va.yamaha", "version": oscairn.MODEL_PACKAGES["org.oscairn.va.yamaha"]},
        ]})

        # With a 1-arg dependencies callback, model packs are merged and sorted by ID.
        manifest2 = oscairn.write_archive(path, "lib-id", "Lib", root, items,
                                          dependencies=lambda _: [{"id": "org.oscairn.fm", "version": "0.6.16"}])
        self.assertEqual([p["id"] for p in manifest2["dependencies"]["packages"]], [
            "org.oscairn.effects.yamaha", "org.oscairn.fm", "org.oscairn.fm.yamaha",
            "org.oscairn.sampler.yamaha", "org.oscairn.va.yamaha",
        ])

    def test_pool_snapshot(self):
        d = os.path.join(self.tmp.name, "n")
        oscairn.NodeState("org.oscairn.va", b"patch", pool=True, name="Bass").write(d)
        lines = open(os.path.join(d, "snapshot")).read().splitlines()
        self.assertEqual(lines[:2], ["pool 1", '1 "Bass"'])
        self.assertEqual(len(lines), 10)
        self.assertEqual(lines[9].split(), ["0"] * 16)
        self.assertTrue(os.path.isfile(os.path.join(d, "0", "state", "state.clap")))

    def test_pool_name_as_std_quoted_reads_it(self):
        d = os.path.join(self.tmp.name, "n")
        oscairn.NodeState("x", b"", pool=True, name='Brass "Hi" \\ é' + "x" * 80).write(d)
        line = open(os.path.join(d, "snapshot"), encoding="utf-8").read().splitlines()[1]
        self.assertTrue(line.startswith('1 "Brass \\"Hi\\" \\\\ é'))
        self.assertEqual(len(line[2:].replace('\\"', '"').replace("\\\\", "\\").encode()) - 2, 63)

    def test_instruments_are_pooled_and_effects_are_not(self):
        # Oscairn wraps an instrument without its sound contexts (draft 5) in a pool, whose
        # snapshot is `pool 1`; note effects and audio effects keep their own `state 1`.
        from perfconv import performance, pfm
        from perfconv.sources.yamaha.waves import Waves
        from tests import fixtures as fx
        builds = {"org.oscairn.fm": True, "org.oscairn.sampler": False}  # as builds might declare them
        waves = Waves(preset=fx.write_waves(self.tmp.name, 6))
        for engine, plugins in [(e, p) for e in (0, 2, 3) for p in (performance.Plugins(), performance.Plugins(contexts=builds))]:
            p = fx.part(engine)
            if engine == 0:
                fx.set_values(p, ("p3",), "part.p3", _={"2-band EQ 1 Type": 1})
            _, (doc, states), _, _ = fx.convert(pfm.write(fx.performance(p)), "x.pfm", waves, plugins, pcm_packs=fx.FakePacks())
            for key, ns in states.items():
                node = next(n for n in doc["nodes"] if n["key"] == key)
                pid = node["plugin"]["id"]
                instrument = not node["inputs"] and node["outputs"] and not node["noteOutputs"]
                native = plugins.contexts.get(pid, pid in oscairn.NATIVE_CONTEXTS)
                self.assertEqual(ns.pool, bool(instrument) and not native, (engine, pid))
                if pid == "org.oscairn.fm":  # it hosts its own contexts: no pool
                    self.assertTrue(ns.state.startswith(b"fm-state 1\n"))
                if pid == "org.oscairn.sampler":  # pooled, each instance takes the plain state
                    self.assertTrue(ns.state.startswith(b"oscairn-sampler-state " if ns.pool else b"oscairn-sampler-contexts/"))

    def test_released_engines_without_a_build_here(self):
        # Oscairn FM, Sampler and VA host their own sound contexts
        from perfconv import performance
        self.assertEqual({p: performance.Plugins().pooled(p) for p in ("org.oscairn.fm", "org.oscairn.sampler", "org.oscairn.va")},
                         {"org.oscairn.fm": False, "org.oscairn.sampler": False, "org.oscairn.va": False})
        self.assertEqual(performance.Plugins().version("org.oscairn.va"), "0.18.2")

    def test_part_inputs_carry_the_voice_budget_fields(self):
        # Oscairn requires them (RFC 0018 step 2); 0 and 0 are the behaviour before them
        doc = json.load(open(os.path.join(self.write_performance(), "performance.json")))
        self.assertTrue(doc["parts"])
        for p in doc["parts"]:
            self.assertEqual((p["input"]["reserve"], p["input"]["priority"]), (0, 0))

    def test_schema_when_available(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed")
        schema = os.environ.get("OSCAIRN_PERFORMANCE_SCHEMA")
        if not schema:
            self.skipTest("set OSCAIRN_PERFORMANCE_SCHEMA to Oscairn's docs/performance.schema.json")
        doc = json.load(open(os.path.join(self.write_performance(), "performance.json")))
        jsonschema.validate(doc, json.load(open(schema)))

    def test_archive_lists_every_file(self):
        folder = self.write_performance()
        root = os.path.join(self.tmp.name, "lib")
        os.makedirs(os.path.join(root, "Performances"))
        os.rename(folder, os.path.join(root, "Performances", "P.oscairn"))
        path = os.path.join(self.tmp.name, "x.olib")
        oscairn.write_archive(path, "lib-id", "Lib", root, [("performance", "0123456789abcdef", "Lead", "Performances/P.oscairn")])
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            names = [i.filename for i in infos]
            manifest = json.loads(z.read("library.json"))
            self.assertEqual(names[0], "library.json")
            self.assertTrue(all(i.flag_bits & 0x08 == 0 for i in infos))  # no data descriptors
            for n in names[1:]:
                self.assertRegex(n, r"^blobs/[0-9a-f]{2}/[0-9a-f]{64}$")
                sha = n.rsplit("/", 1)[1]
                self.assertEqual(n.split("/")[1], sha[:2])
                self.assertEqual(hashlib.sha256(z.read(n)).hexdigest(), sha)
        self.assertEqual((manifest["format"], manifest["version"], manifest["release"]), ("oscairn.package", 4, "1"))
        lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
        self.assertEqual(lib_part["items"], [{"kind": "performance", "id": "0123456789abcdef", "name": "Lead",
                                              "path": "Performances/P.oscairn", "signatures": []}])
        _, files = oscairn.read_archive(path)
        self.assertIn("Performances/P.oscairn/performance.json", files)
        self.assertEqual(lib_part["installed"], sum(len(v) for v in files.values()))

    def test_archive_packs_whole_blobs_and_chunks_round_trip(self):
        root = os.path.join(self.tmp.name, "lib")
        os.makedirs(os.path.join(root, "Performances", "P.oscairn"))
        small = b'{"nodes":[]}\n'
        medium = b"M" * 40
        large = b"L" * 130
        with open(os.path.join(root, "Performances", "P.oscairn", "performance.json"), "wb") as f:
            f.write(small)
        with open(os.path.join(root, "Performances", "P.oscairn", "medium.bin"), "wb") as f:
            f.write(medium)
        with open(os.path.join(root, "Performances", "P.oscairn", "large.bin"), "wb") as f:
            f.write(large)
        path = os.path.join(self.tmp.name, "x.olib")
        with mock.patch.object(oscairn, "MIN_BLOB", 32), mock.patch.object(oscairn, "CHUNK_SIZE", 64):
            manifest = oscairn.write_archive(path, "lib-id", "Lib", root,
                                             [("performance", "0123456789abcdef", "Lead", "Performances/P.oscairn")])
        with zipfile.ZipFile(path) as z:
            lib_part = manifest["parts"][0]
            listing = json.loads(z.read(f"blobs/{lib_part['listing']['sha256'][:2]}/{lib_part['listing']['sha256']}"))
            by_path = {f["path"]: f for f in listing["files"]}
            self.assertIn("pack", by_path["Performances/P.oscairn/performance.json"])
            self.assertNotIn("pack", by_path["Performances/P.oscairn/medium.bin"])
            self.assertNotIn("chunks", by_path["Performances/P.oscairn/medium.bin"])
            self.assertEqual(len(by_path["Performances/P.oscairn/large.bin"]["chunks"]), 3)
            files = oscairn.read_part(z, lib_part)
        self.assertEqual(files["Performances/P.oscairn/performance.json"], small)
        self.assertEqual(files["Performances/P.oscairn/medium.bin"], medium)
        self.assertEqual(files["Performances/P.oscairn/large.bin"], large)

    def test_archive_verifies_with_oscairn_sign(self):
        import shutil, subprocess
        sign = os.environ.get("OSCAIRN_SIGN") or shutil.which("oscairn-sign")
        if not sign:
            self.skipTest("set OSCAIRN_SIGN or put oscairn-sign on PATH to verify format 4 with the Rust reader")
        folder = self.write_performance()
        root = os.path.join(self.tmp.name, "lib")
        os.makedirs(os.path.join(root, "Performances"))
        os.rename(folder, os.path.join(root, "Performances", "P.oscairn"))
        bundle = os.path.join(self.tmp.name, "oscairn-fm.clap")
        with open(bundle, "wb") as f:
            f.write(b"fake clap payload")
        path = os.path.join(self.tmp.name, "x.olib")
        oscairn.write_archive(path, "lib-id", "Lib", root,
                              [("performance", "0123456789abcdef", "Lead", "Performances/P.oscairn")],
                              plugins={"org.oscairn.fm": bundle},
                              dependencies=lambda _: [{"id": "org.oscairn.fm", "version": "0.6.14", "repository": "https://packages.oscairn.org"}])
        r = subprocess.run([sign, "verify", path], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("part library lib-id 1", r.stdout)
        self.assertIn("build clap org.oscairn.fm 0.1.0", r.stdout)

    def test_the_same_content_gives_the_same_archive(self):
        folder = self.write_performance()
        root = os.path.join(self.tmp.name, "lib")
        os.makedirs(os.path.join(root, "Performances"))
        os.rename(folder, os.path.join(root, "Performances", "P.oscairn"))
        build = os.path.join(self.tmp.name, "oscairn-fm.clap")
        with open(build, "wb") as f:
            f.write(b"code")
        items = [("performance", "0123456789abcdef", "Lead", "Performances/P.oscairn")]
        archives = []
        for k in range(2):
            for r, _, names in os.walk(root):
                for n in names:
                    os.utime(os.path.join(r, n), (946684800 + 86400 * k,) * 2)  # files written at another time
            os.utime(build, (946684800 + 86400 * k,) * 2)
            path = os.path.join(self.tmp.name, f"{k}.olib")
            oscairn.write_archive(path, "lib-id", "Lib", root, items, {"org.oscairn.fm": build})
            archives.append(open(path, "rb").read())
        self.assertEqual(archives[0], archives[1])

    def test_archive_carries_the_plugins_its_items_use(self):
        # Format 4: each bundle is a build part at its root (`<bundle.clap>`), its digest matching
        # bundleDigest, hidden files excluded.
        folder = self.write_performance()
        root = os.path.join(self.tmp.name, "lib")
        os.makedirs(os.path.join(root, "Performances"))
        os.rename(folder, os.path.join(root, "Performances", "P.oscairn"))
        bundle = os.path.join(self.tmp.name, "oscairn-fm.clap")
        os.makedirs(os.path.join(bundle, "Contents", "MacOS"))
        for rel, data in [("Contents/MacOS/fm", b"code"), ("Contents/Info.plist", b"plist"), (".DS_Store", b"x")]:
            with open(os.path.join(bundle, rel), "wb") as f:
                f.write(data)
        unused = os.path.join(self.tmp.name, "other.clap")
        with open(unused, "wb") as f:
            f.write(b"other")
        path = os.path.join(self.tmp.name, "x.olib")
        oscairn.write_archive(path, "lib-id", "Lib", root, [("performance", "0123456789abcdef", "Lead", "Performances/P.oscairn")],
                              {"org.oscairn.fm": bundle, "org.oscairn.va": unused})
        sha = lambda b: hashlib.sha256(b).hexdigest()
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read("library.json"))
            build_parts = [p for p in manifest["parts"] if p["kind"] == "build"]
            self.assertEqual(len(build_parts), 1)
            bp = build_parts[0]
            bp_files = oscairn.read_part(z, bp)
            self.assertEqual(bp_files["oscairn-fm.clap/Contents/MacOS/fm"], b"code")
            self.assertNotIn("oscairn-fm.clap/.DS_Store", bp_files)
        digest = sha(f"Contents/Info.plist\n{sha(b'plist')}\nContents/MacOS/fm\n{sha(b'code')}\n".encode())
        self.assertEqual(manifest["plugins"], [{"format": "clap", "id": "org.oscairn.fm", "version": "0.1.0", "name": "oscairn-fm"}])
        self.assertEqual(bp["platform"], oscairn._platform())
        self.assertEqual(bp["builds"], [{"format": "clap", "id": "org.oscairn.fm", "version": "0.1.0",
                                         "path": "oscairn-fm.clap", "sha256": digest, "signatures": []}])
        self.assertEqual(oscairn.build_digest(unused), sha(b"other"))

    def test_archives_split_to_fit_the_manifest_limit(self):
        root = os.path.join(self.tmp.name, "lib")
        groups = []
        for k in range(5):
            folder = f"Performances/P{k}.oscairn"
            os.makedirs(os.path.join(root, folder, "nodes"))
            with open(os.path.join(root, folder, "performance.json"), "w") as f:
                f.write("{}")
            groups.append([("performance", f"{k:016x}", f"P{k}", folder)])
        base = os.path.join(self.tmp.name, "Lib")
        paths = oscairn.write_archives(base, "lib-id", "Lib", root, groups, budget=250)
        self.assertGreater(len(paths), 1)
        seen = []
        for p in paths:
            m, _ = oscairn.read_archive(p)
            lib_part = next(pt for pt in m["parts"] if pt["kind"] == "library")
            seen += [i["name"] for i in lib_part["items"]]
            self.assertTrue(m["name"].startswith("Lib ("))
        self.assertEqual(sorted(seen), [f"P{k}" for k in range(5)])
        self.assertEqual(oscairn.write_archives(os.path.join(self.tmp.name, "One"), "id", "One", root, groups),
                         [os.path.join(self.tmp.name, "One.olib")])

    def test_release_is_written_and_checked(self):
        # A re-issue needs a new release: the engine keeps one set of files per version.
        root = os.path.join(self.tmp.name, "lib")
        os.makedirs(os.path.join(root, "Performances", "P.oscairn", "nodes"))
        with open(os.path.join(root, "Performances", "P.oscairn", "performance.json"), "w") as f:
            f.write("{}")
        groups = [[("performance", "0123456789abcdef", "P", "Performances/P.oscairn")]]
        base = os.path.join(self.tmp.name, "Lib")
        m1 = oscairn.read_archive(oscairn.write_archives(base, "id", "Lib", root, groups)[0])[0]
        self.assertEqual(m1["release"], "1")
        self.assertEqual(next(p for p in m1["parts"] if p["kind"] == "library")["version"], "1")
        m3 = oscairn.read_archive(oscairn.write_archives(base, "id", "Lib", root, groups, release="3")[0])[0]
        m4 = oscairn.read_archive(oscairn.write_archives(base, "id", "Lib", root, groups, release="4")[0])[0]
        v3 = next(p for p in m3["parts"] if p["kind"] == "library")["version"]
        v4 = next(p for p in m4["parts"] if p["kind"] == "library")["version"]
        self.assertEqual((m3["release"], v3), ("3", "3"))
        self.assertEqual((m4["release"], v4), ("4", "4"))
        self.assertNotEqual(v3, v4)
        for bad in ("", "2.", ".2", "a b", "x" * 65, "2/3"):
            with self.subTest(release=bad), self.assertRaises(ValueError):
                oscairn.write_archive(os.path.join(self.tmp.name, "bad.olib"), "id", "Lib", root, groups[0], release=bad)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "bad.olib.tmp")))

    def test_limits_are_the_readers(self):
        # docs/library-archive.md: a manifest over 64 MiB or more than 1,048,576 entries is refused.
        # A run stays one archive up to those limits and splits only past them.
        def chunks(groups):
            got = []
            with mock.patch.object(oscairn, "_item_files", lambda root, path, packs=(): files[path]), \
                    mock.patch.object(oscairn.os.path, "getsize", lambda f: sizes.get(os.path.basename(f), 0)), \
                    mock.patch.object(oscairn, "write_archive", lambda path, *a: got.append(a[3])):
                oscairn.write_archives("/nowhere/x", "id", "x", "/nowhere", groups)
            return [len(c) for c in got]

        def group(name, n, length):
            files[name] = [f"{name}/{i:0{length}d}" for i in range(n)]
            return [("performance", name, name, name)]

        files, sizes = {}, {}
        # 40,000 entries and 12 MiB of manifest: past the old 65,536-entry and 4 MiB limits' budgets
        self.assertEqual(chunks([group(f"g{k}", 10000, 220) for k in range(4)]), [4])
        # past half the entry limit (the run's entry budget): split
        self.assertEqual(chunks([group(f"h{k}", 200000, 4) for k in range(3)]), [2, 1])
        # past three quarters of the manifest limit (its size budget): split
        self.assertEqual(chunks([group(f"m{k}", 60000, 400) for k in range(2)]), [1, 1])
        # 8 GiB in all (samples): split past seven eighths of it, a sample shared within an archive counted once
        files.update(a=["Assets/1/big.wav", "a.json"], b=["Assets/1/big.wav", "b.json"], c=["Assets/2/other.wav", "c.json"])
        sizes.update({"big.wav": 4 << 30, "other.wav": 7 << 29})
        self.assertEqual(chunks([[("performance", k, k, k)] for k in "abc"]), [2, 1])

    def test_archive_refuses_an_entry_over_file_limit(self):
        root = os.path.join(self.tmp.name, "lib")
        os.makedirs(os.path.join(root, "P"))
        with open(os.path.join(root, "P", "performance.json"), "w") as f:
            f.write("{}")
        with mock.patch.object(oscairn, "FILE_LIMIT", 1):
            with self.assertRaisesRegex(ValueError, "Oscairn reads no file over"):
                oscairn.write_archive(os.path.join(self.tmp.name, "x.olib"), "id", "x", root, [("performance", "p", "p", "P")])

    def test_folder_names_are_safe(self):
        name = oscairn.folder_name("../A:B\\C", "0123456789abcdef", ".oscairn")
        self.assertNotIn("/", name)
        self.assertNotIn(":", name)
        self.assertNotIn("\\", name)
        self.assertFalse(name.startswith("."))

    def test_stable_ids(self):
        self.assertEqual(oscairn.stable_id("a", "b"), oscairn.stable_id("a", "b"))
        self.assertNotEqual(oscairn.stable_id("a", "b"), oscairn.stable_id("a", "c"))
        self.assertEqual(len(oscairn.stable_id("x")), 16)


class Wires(unittest.TestCase):
    """Part wires as Oscairn compiles them from the parts (it reads them as written)."""

    def nodes(self):
        synth = oscairn.node("s", "Synth", "org.oscairn.fm", "0.1.0", "/x")
        arp = oscairn.node("a", "Arp", "org.oscairn.arpeggiator", "0.1.0", "/x", note_effect=True)
        fx = {**oscairn.node("e", "EQ", "org.oscairn.effects.eq", "0.1.0", "/x"),
              "inputs": [{"id": 0, "channels": 2, "flags": 1}], "noteInputs": 0}
        return [synth, arp, fx]

    def test_fader_and_zones_on_the_wires(self):
        z = [oscairn.zone((36, 60), (1, 127))]
        p = {**oscairn.part(1, "Lead", ["a", "s", "e"], z), "level": 0.25, "pan": -0.5, "mute": True}
        got = [(w["kind"], w["from"], w["to"], w["fader"], w["level"], w["pan"], w["mute"], w["zones"])
               for w in oscairn.part_wires([p], self.nodes())]
        self.assertEqual(got, [("notes", "input", "a", False, 1, 0, False, z),
                               ("notes", "a", "s", False, 1, 0, False, []),
                               ("audio", "s", "e", False, 1, 0, False, []),
                               ("audio", "e", "output", True, 0.25, -0.5, True, [])])

    def test_buses_and_sends(self):
        lead = {**oscairn.part(1, "Lead", ["s"], []), "level": 0.5, "bus": 3, "sends": [{"bus": 2, "level": 0.4}]}
        rev = {**oscairn.part(2, "Reverb", [], []), "input": {"kind": "bus", "port": 0, "zones": [], "devices": [],
                                                            "maxNotes": 0}, "bus": 3}
        master = {**oscairn.part(3, "Master", ["e"], []), "input": rev["input"]}
        got = [(w["part"], w["from"], w["to"], w["fader"], w["send"], w["level"])
               for w in oscairn.part_wires([lead, rev, master], self.nodes()) if w["kind"] == "audio"]
        self.assertEqual(got, [(1, "s", "e", True, 0, 0.5), (1, "s", "e", False, 2, 0.2),  # the empty bus: its destination
                               (3, "e", "output", True, 0, 1)])


if __name__ == "__main__":
    unittest.main()
