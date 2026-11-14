"""Oscairn VA's patch and states (perfconv/va.py)."""
import hashlib
import os
import unittest

from perfconv import va
from tests import fixtures as fx


class Table(unittest.TestCase):
    def test_every_engine_parameter_comes_from_a_block(self):
        p = fx.part(3)
        vals = va.values(p["anx"], p, 1)
        self.assertEqual(len(va.PARAMS), 671)
        self.assertEqual(set(vals), set(va.PARAMS))

    def test_the_table_matches_the_engine_source(self):
        root = os.environ.get("VA_SOURCE")
        if not root:
            self.skipTest("VA_SOURCE (a checkout or export of the engine) is not set")
        data = open(os.path.join(root, "core", "params.inc"), "rb").read()
        self.assertEqual(hashlib.sha256(data).hexdigest(), va.TABLE["params_sha256"],
                         "va_params.json is stale: run tools/import_va_params.py against the engine")

    def test_the_text_is_what_the_engine_writes(self):
        p = fx.part(3)
        fx.set_values(p, ("anx", "common"), "anx.common", Voltage_Drift=0, Amplitude_Level=300)
        text, outside = va.patch_text(va.values(p["anx"], p, 0))
        self.assertEqual(outside, [])
        self.assertEqual(text.split()[0], "vcore-patch/1")
        ids = [t.split("=")[0] for t in text.split()[1:]]
        order = [r[0] for r in va.TABLE["params"]]
        self.assertEqual(ids, sorted(ids, key=order.index))  # the engine's order
        self.assertIn("AmplitudeLevel=300", text)
        self.assertIn("VoltageDrift=0", text)  # the engine's default is 64, the converter's too: only a value away from it is named
        self.assertNotIn("Unison", text)


class Forms(unittest.TestCase):
    def test_the_states_are_the_shells_own_text(self):
        # as the shell saves them (src/plugin.cpp saveState; the SDK's saveSnapshot): shell values, then the patch text quoted
        self.assertEqual(va.state("vcore-patch/1 Ageing=90"), b'oscairn-va-state 2\n 1 0 16 "vcore-patch/1 Ageing=90"\n')
        self.assertEqual(va.snapshot("vcore-patch/1", 'He said "hi"'),
                         b'oscairn-va-contexts/2\n1 "He said \\"hi\\"" 1 0 16 "vcore-patch/1"\n' + b"0\n" * 7 + b"0 " * 16 + b"\n")
