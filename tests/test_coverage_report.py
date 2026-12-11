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
        self.assertEqual(dict(everything), {"dropped": 2, "approximated": 1})
        self.assertEqual(dict(heard), {"full": 1, "dropped": 1, "approximated": 1})


if __name__ == "__main__":
    unittest.main()
