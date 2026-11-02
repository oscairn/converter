"""End to end: synthetic .pfm files through the command line."""
import io
import json
import os
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout

from perfconv import cli, pfm, report
from tests import fixtures as fx


class Convert(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "src")
        os.makedirs(self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, perf):
        with open(os.path.join(self.src, name), "wb") as f:
            f.write(pfm.write(perf))

    def run_cli(self, *args):
        out = os.path.join(self.tmp.name, "out")
        with redirect_stdout(io.StringIO()):
            code = cli.main(["convert", self.src, "--out", out, *args])
        return code, out

    def test_every_engine(self):
        off = fx.part(2, "Off")
        fx.set_values(off, ("p1",), "part.p1", Part_Switch=0)
        self.write("400001-Performance.pfm", fx.performance(fx.part(2, "FM"), fx.part(3, "AN"), fx.part(0, "PCM"),
                                                           fx.part(1, "Kit"), fx.part(255), off, name="All"))
        self.write("400002-Performance.pfm", fx.performance(fx.part(3, "AN"), fx.part(3, "AN"), name="Twins"))
        with open(os.path.join(self.src, "400003-Performance.pfm"), "wb") as f:
            f.write(b"\0\0\0\x15broken")
        code, out = self.run_cli()
        self.assertEqual(code, 1)  # one file could not be read
        data = json.load(open(os.path.join(out, "report.json")))
        self.assertEqual(len(data["summary"]["errors"]), 1)
        perfs = {p["name"]: p for p in data["performances"]}
        targets = [p["target"] for p in perfs["All"]["parts"]]
        self.assertEqual(targets[:2], ["Octet", "Oscairn Analog"])
        self.assertTrue(targets[2].startswith("Oscairn sfizz") and targets[3].startswith("Oscairn sfizz"))
        self.assertEqual(targets[4], "off")
        with zipfile.ZipFile(os.path.join(out, "Converted Performances.olib")) as z:
            manifest = json.loads(z.read("library.json"))
            kinds = sorted(i["kind"] for i in manifest["items"])
            self.assertEqual(kinds, ["performance", "performance"] + ["sound"] * 6)  # sample Parts' too
            doc = next(json.loads(z.read(i["path"] + "/performance.json")) for i in manifest["items"] if i["name"] == "Twins")
        self.assertEqual(len({n["name"] for n in doc["nodes"]}), 2)  # node names unique
        self.assertTrue(all(p["from"]["sound"] for p in doc["parts"] if p["input"]["kind"] != "bus"))
        self.assertTrue(os.path.isdir(os.path.join(out, "sfz")))

    def test_converting_again_keeps_ids(self):
        self.write("400001-Performance.pfm", fx.performance(fx.part(2)))
        _, out = self.run_cli("--no-archive")
        first = sorted(os.listdir(os.path.join(out, "library", "Performances")))
        _, out = self.run_cli("--no-archive")
        self.assertEqual(sorted(os.listdir(os.path.join(out, "library", "Performances"))), first)


class Plugins(unittest.TestCase):
    def test_hints_are_absolute(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "oscairn-fm.clap"), "w").close()
            here = os.getcwd()
            try:
                os.chdir(d)
                found = cli.find_plugins(["."])
            finally:
                os.chdir(here)
            self.assertEqual(found["org.oscairn.fm"], os.path.join(os.path.realpath(d), "oscairn-fm.clap"))


class Reporting(unittest.TestCase):
    def test_block_reports_unread_changed_values(self):
        sec = {"converted": 0, "items": []}
        data = pfm.encode({"Filter Cutoff Frequency": 10, "Filter Gain": 3}, "fmx.filter")
        b = report.Block(sec, "fmx.filter", data)
        b.get("Filter Cutoff Frequency")
        b.finish("why")
        self.assertEqual(sec["converted"], 1)
        self.assertEqual([(i["param"], i["value"]) for i in sec["items"]], [("Filter Gain", 3)])

    def test_whole_block(self):
        sec = {"converted": 0, "items": []}
        data = pfm.encode({"Reverb Type": 5, "Reverb Return": 1}, "common.reverb")
        report.Block(sec, "common.reverb", data).finish("effects", whole=True)
        self.assertEqual(len(sec["items"]), 1)
        self.assertEqual(sec["items"][0]["param"], "(block)")

    def test_summary(self):
        r = report.Report("f", "n")
        p = r.part(0, "P", "FM-X")
        p["target"] = "Octet"
        report.add(p, report.DROPPED, "fmx.op[1]", "X", "", 1)
        report.add(p, report.DROPPED, "fmx.op[2]", "X", "", 1)
        s = report.summary([r])
        self.assertEqual(s["dropped"]["FM-X"], [("fmx.op: X", 1)])
        self.assertIn("Octet", report.summary_text(s))


if __name__ == "__main__":
    unittest.main()
