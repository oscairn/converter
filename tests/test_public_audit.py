"""Public-release wording, privacy, and provenance audit (docs/going-public.md step 1 & step 7)."""
import glob
import json
import os
import pathlib
import re
import subprocess
import unittest

from perfconv import performance, pfm
from perfconv.sources.yamaha.waves import Waves
from tests import fixtures as fx

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Disallowed private paths, personal names, and reverse-engineering terms outside LICENSE / test repo blobs.
FORBIDDEN = [
    ("local user path", re.compile(r"/Users/|/home/")),
    ("private workspace name", re.compile(r"OpenSynthProject|RolandRevEng|YamahaRevEng|YamahaMODXRevEng")),
    ("private device/key path", re.compile(r"fantom-ssh|CORE0")),
    ("personal name", re.compile(r"\b(?:jacob|schooley)\b", re.I)),
    ("reverse-engineering wording", re.compile(r"\b(?:ghidra|disassembl\w*|decompil\w*|reverse.?engineer\w*|Audio Unit)\b", re.I)),
]

SKIP_PATHS = {"LICENSE", "tests/test_public_audit.py"}
SKIP_PREFIXES = ("tests/repository/",)


def _tracked_files():
    out = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True)
    return [line for line in out.splitlines() if line]


class PublicAuditTest(unittest.TestCase):
    def test_no_private_paths_names_or_forbidden_wording(self):
        hits = []
        for rel in _tracked_files():
            if rel in SKIP_PATHS or rel.startswith(SKIP_PREFIXES):
                continue
            path = ROOT / rel
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                for label, pat in FORBIDDEN:
                    if pat.search(line):
                        hits.append(f"{rel}:{lineno}: {label}: {line.strip()[:120]}")
        self.assertEqual(hits, [], "Public-release audit violations:\n" + "\n".join(hits))

    def test_generated_parameter_tables_declare_provenance(self):
        tables = sorted(
            glob.glob(str(ROOT / "perfconv" / "**" / "*_params.json"), recursive=True)
            + glob.glob(str(ROOT / "perfconv" / "**" / "box_curves.json"), recursive=True)
        )
        self.assertTrue(tables)
        for path in tables:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            has_source = "source" in data or ("commit" in data and ("plugin_version" in data or "plugin" in data))
            self.assertTrue(has_source, f"{os.path.relpath(path, ROOT)} is missing provenance metadata")

    def test_synthetic_performance_converts_without_personal_content(self):
        perf = fx.performance(fx.part(2, "Synthetic Lead"))
        rep, (doc, _), _, _ = fx.convert(pfm.write(perf), "synthetic.pfm", Waves(None, None, []), performance.Plugins())
        self.assertEqual(rep.name, "Test Performance")
        self.assertGreaterEqual(len(doc["parts"]), 1)
        self.assertIsNone(rep.error)


if __name__ == "__main__":
    unittest.main()
