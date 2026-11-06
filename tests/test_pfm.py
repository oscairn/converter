import unittest

from perfconv import pfm
from tests import fixtures as fx


class Container(unittest.TestCase):
    def test_round_trip_every_engine(self):
        perf = fx.performance(fx.part(0, elements=3), fx.part(1), fx.part(2), fx.part(3), fx.part(255))
        data = pfm.write(perf)
        back = pfm.read(data)
        self.assertEqual(pfm.write(back), data)
        self.assertEqual([p["engine"] for p in back["parts"]], [0, 1, 2, 3, 255])
        self.assertEqual(len(back["parts"][0]["elements"]), 3)

    def test_synthetic_parts_take_the_documented_defaults_per_instance(self):
        el = [pfm.decode(e["e1"], "el.e1")["Element Switch"] for e in fx.part(0, elements=3)["elements"]]
        self.assertEqual(el, [1, 0, 0])
        anx = fx.part(3)["anx"]
        osc = [pfm.decode(o["osc"], "anx.osc") for o in anx["osc"]]
        self.assertEqual([o["Oscillator Wave"] for o in osc], [0, 0, 4])
        self.assertEqual([o["Oscillator Out Level"] for o in osc], [511, 0, 0])
        flt = [pfm.decode(f["filt"], "anx.filt") for f in anx["filt"]]
        self.assertEqual([(f["Filter Type"], f["Filter Cutoff"]) for f in flt], [(1, 1023), (5, 0)])

    def test_block_sizes_as_stored(self):
        self.assertEqual(pfm.block_size("common.name"), 21)
        self.assertEqual(pfm.block_size("part.knobname"), 17)
        self.assertEqual(pfm.block_size("fmx.op"), 76)
        self.assertEqual(pfm.block_size("anx.common"), 110)

    def test_truncated_and_trailing_data_are_refused(self):
        data = pfm.write(fx.performance(fx.part(2)))
        with self.assertRaises(pfm.FormatError):
            pfm.read(data[:-5])
        with self.assertRaises(pfm.FormatError):
            pfm.read(data + b"\0")

    def test_wrong_block_length_is_refused(self):
        data = bytearray(pfm.write(fx.performance()))
        data[3] = 99  # the name block's length
        with self.assertRaises(pfm.FormatError):
            pfm.read(bytes(data))

    def test_encode_decode(self):
        b = pfm.encode({"Filter Cutoff Frequency": 777, "Filter Type": 3}, "fmx.filter")
        d = pfm.decode(b, "fmx.filter")
        self.assertEqual(d["Filter Cutoff Frequency"], 777)
        self.assertEqual(d["Filter Type"], 3)
        # two-byte values are little-endian 14-bit
        self.assertEqual(b[2:4], (777).to_bytes(2, "little"))

    def test_effect_types_are_byte_pairs(self):
        b = pfm.encode({"Reverb Type": 128}, "common.reverb")  # printed 01 00
        self.assertEqual(b[0:2], bytes([0x00, 0x01]))
        self.assertEqual(pfm.decode(b, "common.reverb")["Reverb Type"], 128)

    def test_names(self):
        b = pfm.encode("Bright Lead", "part.name")
        self.assertEqual(len(b), 21)
        self.assertEqual(pfm.decode(b, "part.name"), "Bright Lead")

    def test_defaults(self):
        d = pfm.decode(pfm.default_block("fmx.common"), "fmx.common")
        self.assertEqual(d, pfm.defaults("fmx.common"))


if __name__ == "__main__":
    unittest.main()
