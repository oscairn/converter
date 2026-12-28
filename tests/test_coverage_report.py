import importlib.util
import pathlib
import unittest

spec = importlib.util.spec_from_file_location("coverage_report", pathlib.Path(__file__).parent.parent / "tools" / "coverage_report.py")
cr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cr)


def item(block, param, status="dropped", note="not converted yet"):
    return {"status": status, "block": block, "param": param, "note": note}


class CoverageReportTest(unittest.TestCase):
    def test_classification(self):
        for k, lab, want in [
            ("other", "common.cN / Performance Main Category: not converted yet", "no"),
            ("controller", "common.ctrl / Knob Mode: not converted yet", "no"),
            ("effect type", "common.mfx / (block): the Master Effect is off; N values", "no"),
            ("effect type", "common.reverb / Reverb Type: REV-X Hall as Hall A, whose decay is off for some settings", "yes"),
            ("controller", "common.ctrl / Ribbon Grid Control Destination: not converted yet", "yes"),
            ("motion sequence", "common.lane[N] / (block): not converted yet", "yes"),
            ("other", "common.cN / A/D Part Motion Seq Part Switch: not converted yet", "unknown"),
        ]:
            verdict, why = cr.audible(k, lab)
            self.assertEqual(verdict, want, lab)
            self.assertTrue(why)

    def test_headline_counts_audible_gaps_only(self):
        report = {"performances": [
            {"name": "A", "items": [item("common.c1", "Performance Main Category")], "parts": []},
            {"name": "B", "items": [item("common.lane1", "(block)")], "parts": []},
            {"name": "C", "items": [item("common.c1", "Audition Phrase Number"), item("common.c1", "X", "approximated")], "parts": []}]}
        _, _, everything, heard = cr.build(report)
        self.assertEqual(dict(everything), {"dropped": 3})
        self.assertEqual(dict(heard), {"full": 1, "dropped": 1, "approximated": 1})

    def test_parts_affected_greedy_order_and_cli_outputs(self):
        import json, subprocess, sys, tempfile
        report = {"performances": [
            {"name": "P1", "items": [], "parts": [
                {"engine": "AWM2", "items": [item("part.p1", "Elem Switch")]},
                {"engine": "AWM2", "items": [item("part.p1", "Elem Switch")]},
            ]},
            {"name": "P2", "items": [item("common.ctrl", "Ribbon Mode")], "parts": [
                {"engine": "AWM2", "items": [item("part.p1", "Elem Switch")]},
            ]},
            {"name": "P3", "items": [], "parts": []},
        ]}
        perfs, _, _, _ = cr.build(report)
        parts = cr.part_counts(report)
        self.assertEqual(parts[("Sampler feature", "part.pN / Elem Switch: not converted yet", "dropped")], 3)
        order = cr.greedy_order(perfs)
        self.assertEqual([r["kind"] for r in order], ["Sampler feature", "controller"])
        self.assertEqual(order[0]["only_kind_left"], 1)
        self.assertEqual(order[0]["cumulative_clear"], 2)
        self.assertEqual(order[1]["cumulative_clear"], 3)

        with tempfile.TemporaryDirectory() as tmp:
            rep_path = pathlib.Path(tmp) / "report.json"
            out_dir = pathlib.Path(tmp) / "out"
            rep_path.write_text(json.dumps(report))
            res = subprocess.run([sys.executable, str(pathlib.Path(__file__).parent.parent / "tools" / "coverage_report.py"),
                                  str(rep_path), "--out", str(out_dir)], capture_output=True, text=True, check=True)
            self.assertIn("3", res.stdout)
            for fname in ("per-performance.md", "ranking.tsv", "gaps-ranked.tsv", "packages.tsv", "summary.json"):
                self.assertTrue((out_dir / fname).is_file(), fname)
            gaps_lines = (out_dir / "gaps-ranked.tsv").read_text().splitlines()
            self.assertEqual(gaps_lines[0], "rank\tkind\tgap\tperformances_affected\tparts_affected\taudible\tstatus\treason")
            self.assertIn("\t2\t3\tyes\tdropped\t", gaps_lines[1])
            pkg_lines = (out_dir / "packages.tsv").read_text().splitlines()
            self.assertEqual(pkg_lines[0], "rank\tkind\tperformances_touched\tgaps\tonly_kind_left\tcumulative_clear")
            summary = json.loads((out_dir / "summary.json").read_text())
            self.assertEqual(len(summary["greedy_order"]), 2)


if __name__ == "__main__":
    unittest.main()
