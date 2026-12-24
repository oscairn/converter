import copy
import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from perfconv import cli, oscairn, pfm, setlist
from tests import fixtures as fx
from tests.test_liveset import build


class Export(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = os.path.join(self.tmp.name, "user")
        self.factory = os.path.join(self.tmp.name, "factory")
        os.makedirs(self.user)
        os.makedirs(self.factory)
        for folder, name, perf in ((self.user, "400000", "Input One"), (self.user, "400007", "Dependency Seven"),
                                   (self.user, "400102", "Bank One Two"), (self.factory, "3F0003", "Preset Three")):
            with open(os.path.join(folder, f"{name}-Performance.pfm"), "wb") as f:
                f.write(pfm.write(fx.performance(fx.part(2, "FM"), name=perf)))
        # (page, slot): (name, colour, MSB, LSB, number, volume)
        self.live = os.path.join(self.tmp.name, "010000-LiveSet.lst")
        with open(self.live, "wb") as f:
            f.write(build({(0, 0): ("Opener", 4, 66, 0, 0, 100), (0, 2): ("", 1, 66, 0, 7, 100),
                           (0, 3): ("Again", 0, 66, 0, 0, 100), (0, 4): ("", 0, 65, 0, 3, 100),
                           (0, 5): ("Lost", 0, 66, 0, 99, 100), (1, 0): ("", 15, 66, 1, 2, 100)},
                          page_names=("Set A",), bank="T Street"))

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, code=0):
        want = code
        out = os.path.join(self.tmp.name, "out")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["convert", "--sample-engine", "sfizz", "--analog-engine", "surge", "--fm-engine", "fm", os.path.join(self.user, "400000-Performance.pfm"), "--out", out,
                             "--plugin-dir", self.tmp.name, "--liveset", self.live,
                             "--liveset-performances", self.user, "--liveset-factory", self.factory, *args])
        self.assertEqual(code, want)
        if want:
            return out
        manifest, files = oscairn.read_archive(os.path.join(out, "Converted Performances.olib"))
        text = files["Setlists/T Street.osetlist/setlist.json"].decode()
        names = list(files)
        with open(os.path.join(out, "summary.txt")) as f:
            return manifest, text, names, f.read()

    def test_document_manifest_and_hash(self):
        manifest, text, names, _ = self.run_cli()
        self.assertTrue(text.startswith('{"format":"oscairn.setlist","version":2,"info":{'))
        doc = json.loads(text)
        self.assertEqual(list(doc), ["format", "version", "info", "display", "pages"])
        self.assertEqual(doc["display"], {"mode": "grid", "columns": 4, "rows": 4})
        self.assertEqual(doc["info"]["name"], "T Street")
        self.assertEqual([i for i in names if i.startswith("Setlists/")], ["Setlists/T Street.osetlist/setlist.json"])
        lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
        entry = [i for i in lib_part["items"] if i["kind"] == "setlist"]
        self.assertEqual(entry, [{"kind": "setlist", "id": doc["info"]["id"], "name": "T Street",
                                  "path": "Setlists/T Street.osetlist", "signatures": []}])
        self.assertEqual((manifest["format"], manifest["version"]), ("oscairn.package", 4))

    def test_slots_dependencies_placeholders(self):
        manifest, text, _, summary = self.run_cli()
        doc = json.loads(text)
        self.assertEqual([p["name"] for p in doc["pages"]], ["Set A", "Live Set Page 2"])  # unused trailing pages dropped
        a, b = doc["pages"]
        self.assertEqual((len(a["slots"]), len(b["slots"])), (16, 16))
        lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
        perfs = {i["id"]: i["name"] for i in lib_part["items"] if i["kind"] == "performance"}
        self.assertEqual(sorted(perfs.values()), ["Bank One Two", "Dependency Seven", "Input One"])  # presets off
        s = a["slots"]
        self.assertEqual((perfs[s[0]["id"]], s[0]["name"], s[0]["label"], s[0]["color"]), ("Input One", "Input One", "Opener", setlist.COLORS[4]))
        self.assertIsNone(s[1])
        self.assertEqual((perfs[s[2]["id"]], s[2]["label"], s[2]["color"]), ("Dependency Seven", "", setlist.COLORS[1]))
        self.assertEqual((s[3]["id"], s[3]["label"]), (s[0]["id"], "Again"))  # the same Performance: one item
        self.assertEqual(s[4], {"id": "", "name": "Preset Three", "color": setlist.COLORS[0], "label": ""})
        self.assertEqual(s[5], {"id": "", "name": "Lost", "color": setlist.COLORS[0], "label": "Lost"})
        self.assertEqual(perfs[b["slots"][0]["id"]], "Bank One Two")  # file 400102: LSB 1, number 2
        self.assertEqual(b["slots"][1:], [None] * 15)
        self.assertEqual(len(perfs), len(set(perfs)))
        self.assertIn("Setlist 'T Street': 2 dependency, 2 placeholder, 2 resolved", summary)
        self.assertIn("dependency: page 1 slot 3 'Dependency Seven'", summary)
        self.assertIn("placeholder: page 1 slot 5 'Preset Three' (factory preset, not included", summary)

    def test_the_same_out_takes_run_after_run(self):
        first, text, _, _ = self.run_cli()
        for _ in range(3):
            manifest, again, names, _ = self.run_cli()
            self.assertEqual((manifest["parts"][0]["items"], json.loads(again)["pages"]), (first["parts"][0]["items"], json.loads(text)["pages"]))
            self.assertEqual([n for n in names if n.startswith("Setlists/")], ["Setlists/T Street.osetlist/setlist.json"])

    def test_a_split_library_fails_with_its_report_written(self):
        write, err = oscairn.write_archives, io.StringIO()
        with mock.patch.object(oscairn, "write_archives", lambda *a, **k: write(*a, **k, budget=1)), redirect_stderr(err):
            out = self.run_cli(code=1)
        self.assertIn("error: the library was split into several archives", err.getvalue())
        with open(os.path.join(out, "report.json")) as f:
            report = json.load(f)
        self.assertEqual(len(report["performances"]), 3)
        self.assertTrue(any("split into several archives" in w for w in report["warnings"]))
        with open(os.path.join(out, "summary.txt")) as f:
            self.assertIn("Setlist 'T Street'", f.read())

    def test_presets_are_included_on_request(self):
        manifest, text, _, _ = self.run_cli("--liveset-include-presets")
        lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
        perfs = {i["id"]: i["name"] for i in lib_part["items"] if i["kind"] == "performance"}
        slot = json.loads(text)["pages"][0]["slots"][4]
        self.assertEqual(perfs[slot["id"]], "Preset Three")


class Limits(unittest.TestCase):
    def doc(self, pages=1, per=1, **display):
        slot = {"id": "a", "name": "n", "color": "", "label": ""}
        return {"info": {"name": "x"}, "display": {"mode": "grid", "columns": 4, "rows": 4, **display},
                "pages": [{"name": "p", "slots": [dict(slot) for _ in range(per)]} for _ in range(pages)]}

    def bad(self, doc):
        with self.assertRaises(ValueError):
            setlist.validate(doc)

    def test_limits(self):
        setlist.validate(self.doc(100, 10))
        self.bad(self.doc(101))
        self.bad(self.doc(0))
        self.bad(self.doc(2, 501))
        self.bad(self.doc(columns=9))
        self.bad(self.doc(rows=0))
        self.bad(self.doc(mode="cover"))
        for key, size in (("id", 65), ("name", 257), ("label", 257)):
            d = self.doc()
            d["pages"][0]["slots"][0][key] = "é" * (size // 2 + 1)
            self.bad(d)
        d = self.doc()
        d["pages"][0]["slots"][0].update(id="", name="")
        self.bad(d)  # a placeholder needs a name
        d = self.doc()
        d["pages"][0]["slots"][0]["color"] = "red"
        self.bad(d)
        d = copy.deepcopy(self.doc())
        d["pages"][0]["name"] = "x" * 257
        self.bad(d)
