import json
import os
import struct
import tempfile
import unittest
import wave

from perfconv import userwaves


def pack(v):
    """A tiny MessagePack encoder for the test files."""
    if isinstance(v, dict):
        return bytes([0x80 | len(v)]) + b"".join(pack(k) + pack(x) for k, x in v.items())
    if isinstance(v, str):
        b = v.encode()
        return bytes([0xA0 | len(b)]) + b
    if v < 128:
        return bytes([v])
    return b"\xce" + struct.pack(">I", v)


def keybank(lo, hi, root, fmt, item, samples, loop=None, pan=64, level=255, fine=0):
    b = bytearray(64)
    b[0:6] = bytes([lo, hi, 1, 127, level, pan])
    b[8:11] = bytes([root, 64, 64 + fine])
    b[0x0E], b[0x0F] = fmt, 1 if loop is None else 0
    b[0x12] = (loop or 0) & 0x0F
    struct.pack_into("<IIII", b, 0x24, 44100, 0, (loop or 0) >> 4, samples - 1)
    struct.pack_into("<I", b, 0x38, item)
    return bytes(b)


class UserWaves(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.root = self.tmp.name
        os.makedirs(os.path.join(r, "contents", "current", "waveform"))
        os.makedirs(os.path.join(r, "Resources"))
        banks = [keybank(0, 59, 48, 5, 7, 40, loop=21), keybank(60, 127, 72, 5, 8, 16, pan=1, level=243, fine=-27), keybank(0, 127, 60, 4, 9, 16)]
        with open(os.path.join(r, "contents", "current", "waveform", "190003-Waveform.wfm"), "wb") as f:
            f.write(struct.pack("<I", len(banks)) + b"".join(banks))
        with open(os.path.join(r, "Resources", "8O42_map"), "wb") as f:
            f.write(pack({"7": {"address": 0, "size": 1}, "8": {"address": 1, "size": 1}, "9": {"address": 2, "size": 1}}))
        storage = bytearray(6 * 4096)
        self.first = list(range(-20, 20))
        storage[2 * 4096:2 * 4096 + 80] = b"".join(struct.pack(">h", v * 100) for v in self.first)
        with open(os.path.join(r, "Resources", "8O42_usr"), "wb") as f:
            f.write(storage)
        rec = struct.pack(">HH", 0x19, 3) + bytes(15) + b"0:Test Organ\0"
        with open(os.path.join(r, "contents", "current", "waveform.cfg"), "wb") as f:
            f.write(b"PChd" + struct.pack(">II", 4, 32) + b"Entr" + struct.pack(">I", len(rec)) + rec)

    def tearDown(self):
        self.tmp.cleanup()

    def test_msgpack(self):
        self.assertEqual(userwaves.msgpack(pack({"1": {"address": 70000, "size": 3}})), {"1": {"address": 70000, "size": 3}})

    def test_extract(self):
        out = os.path.join(self.root, "out")
        index, skipped = userwaves.extract(self.root, out)
        self.assertEqual(skipped, [("190003-Waveform.wfm", 2, "compressed samples need a decoder")])
        entries = json.load(open(index))["waveforms"]
        self.assertEqual([(e["wave_select"], e["number"], e["name"]) for e in entries], [(25, 3, "Test Organ")])
        with wave.open(os.path.join(out, "samples", "190003-000.wav")) as w:
            self.assertEqual((w.getframerate(), w.getnframes()), (44100, 40 + userwaves.LOOP_PAD))
            got = struct.unpack("<%dh" % (40 + userwaves.LOOP_PAD), w.readframes(40 + userwaves.LOOP_PAD))
        self.assertEqual(list(got[:40]), [v * 100 for v in self.first])
        # after the loop end, the loop again from its start (samples 21-39, repeated)
        self.assertEqual(list(got[40:]), [self.first[21 + k % 19] * 100 for k in range(userwaves.LOOP_PAD)])
        with wave.open(os.path.join(out, "samples", "190003-001.wav")) as w:
            self.assertEqual(w.getnframes(), 16)  # no loop, nothing added
        sfz = open(os.path.join(out, entries[0]["sfz"])).read()
        self.assertIn("loop_start=21 loop_end=39", sfz)
        self.assertIn("pan=-100", sfz)

    def test_index_feeds_the_wave_provider(self):
        from perfconv.sources.yamaha.waves import Waves
        index, _ = userwaves.extract(self.root, os.path.join(self.root, "out"))
        regions, why = Waves(indexes=[index]).regions(25, 3)
        self.assertEqual(why, "")
        self.assertTrue(os.path.isfile(regions[0]["sample"]))
        # level 243: 12 steps of 0.375 dB under full; fine -27: 1/64 semitone steps; at rest neither is written
        self.assertEqual([(r.get("volume"), r.get("tune")) for r in regions], [(None, None), ("-4.5", "-42.1875")])


if __name__ == "__main__":
    unittest.main()
