"""End to end: synthetic .pfm files through the command line."""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from unittest import mock

from perfconv import clapinfo, cli, oscairn, performance, pfm, report
from perfconv.waves import Waves
from tests import fixtures as fx


class Cli(unittest.TestCase):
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
            code = cli.main(["convert", "--sample-engine", "sfizz", "--analog-engine", "surge", "--fm-engine", "fm", self.src, "--out", out, "--plugin-dir", self.tmp.name, *args])
        return code, out


class Convert(Cli):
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
        self.assertTrue(targets[2].startswith("Oscairn Sampler") and targets[3].startswith("Oscairn Sampler"))
        self.assertEqual(targets[4], "off")
        manifest, files = oscairn.read_archive(os.path.join(out, "Converted Performances.olib"))
        lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
        kinds = sorted(i["kind"] for i in lib_part["items"])
        self.assertEqual(kinds, ["performance", "performance"] + ["sound"] * 6)  # sample Parts' too
        doc = next(json.loads(files[i["path"] + "/performance.json"]) for i in lib_part["items"] if i["name"] == "Twins")
        self.assertEqual(len({n["name"] for n in doc["nodes"]}), 4)  # node names unique (two parts, the Reverb and the Variation)
        self.assertTrue(all(p["from"]["sound"] for p in doc["parts"] if p["input"]["kind"] != "bus"))
        self.assertTrue(os.path.isdir(os.path.join(out, "sfz")))

    def test_converting_again_keeps_ids(self):
        self.write("400001-Performance.pfm", fx.performance(fx.part(2)))
        _, out = self.run_cli("--no-archive")
        first = sorted(os.listdir(os.path.join(out, "library", "Performances")))
        _, out = self.run_cli("--no-archive")
        self.assertEqual(sorted(os.listdir(os.path.join(out, "library", "Performances"))), first)

    def test_converting_again_removes_what_an_earlier_run_left(self):
        self.write("400001-Performance.pfm", fx.performance(fx.part(2), name="Old"))
        _, out = self.run_cli("--no-archive")
        library = os.path.join(out, "library")
        os.makedirs(os.path.join(library, "Setlists", "Old.osetlist"))
        open(os.path.join(library, "Performances", "notes.txt"), "w").close()  # not the converter's: kept
        old = {top: set(os.listdir(os.path.join(library, top))) for top in ("Performances", "Sounds")}
        os.remove(os.path.join(self.src, "400001-Performance.pfm"))
        self.write("400002-Performance.pfm", fx.performance(fx.part(2), name="New"))
        self.run_cli("--no-archive")
        for top in old:
            now = set(os.listdir(os.path.join(library, top)))
            self.assertEqual(now & old[top], {"notes.txt"} if top == "Performances" else set())
            self.assertTrue(any(n.startswith("New ") for n in now) if top == "Performances" else now)
        self.assertEqual(os.listdir(os.path.join(library, "Setlists")), [])


class Zones(unittest.TestCase):
    def convert(self, *parts, arps=None):
        from perfconv import performance
        from perfconv.waves import Waves
        rep, (doc, _), _, _ = performance.convert(pfm.write(fx.performance(*parts)), "x.pfm", Waves(None, None, []),
                                                  performance.Plugins(), None, arps)
        return rep, doc

    def test_zone_limits_the_keys_played_then_transposes(self):
        split, inside, outside = fx.part(3, "Split"), fx.part(3, "Inside"), fx.part(3, "Outside")
        fx.set_values(split, ("zone",), "part.zone", _={"Zone Octave Shift": 63, "Zone Transpose": 66,
                                                        "Zone Note Limit Low": 60, "Zone Velocity Limit Low": 30})
        fx.set_values(split, ("p2",), "part.p2", _={"Velocity Limit High": 100})
        fx.set_values(split, ("p3",), "part.p3", _={"Note Shift": 67})
        # The Part's limits act after the Zone's transpose: 50..70 played as -12 is keys 62..82.
        fx.set_values(inside, ("zone",), "part.zone", _={"Zone Octave Shift": 63, "Zone Note Limit Low": 60})
        fx.set_values(inside, ("p2",), "part.p2", _={"Note Limit Low": 50, "Note Limit High": 70})
        fx.set_values(outside, ("zone",), "part.zone", _={"Zone Octave Shift": 67, "Zone Note Limit High": 59})
        fx.set_values(outside, ("p2",), "part.p2", _={"Note Limit Low": 0, "Note Limit High": 30})
        rep, doc = self.convert(split, inside, outside)
        got = [[(z["keys"], round(z["velocities"][0] * 127), round(z["velocities"][1] * 127), z["transpose"])
                for z in p["input"]["zones"]] for p in doc["parts"] if p["input"]["kind"] != "bus"]
        self.assertEqual(got[0], [([60, 127], 30, 100, -12 + 2 + 3)])
        self.assertEqual(got[1], [([62, 82], 1, 127, -12)])
        self.assertEqual(got[2], [([127, 127], 1, 127, 1)])  # no key reaches the Part: past 127, nothing plays
        self.assertFalse([i for p in rep.parts for i in p["items"] if i["param"].startswith("Zone ")])


class Names(unittest.TestCase):
    def test_no_name_carries_the_source_engine(self):
        from perfconv import performance
        from perfconv.waves import Waves
        suffixed, bare = fx.part(3, f"Init Normal ({pfm.ENGINES[3]})"), fx.part(3, f"({pfm.ENGINES[3]})")
        rep, (doc, _), sounds, _ = performance.convert(pfm.write(fx.performance(suffixed, bare)), "x.pfm", Waves(None, None, []),
                                                       performance.Plugins(), None)
        instruments = [p for p in doc["parts"] if p["input"]["kind"] != "bus"]
        self.assertEqual([p["name"] for p in instruments], ["Init Normal", "Analog"])
        self.assertEqual([doc["nodes"][int(p["chain"][0].split("-")[1]) - 1]["name"] for p in instruments], ["Init Normal", "Analog"])
        self.assertEqual([s["info"]["name"] for s, _ in sounds], ["Init Normal", "Analog"])
        self.assertEqual([p["name"] for p in rep.parts], ["Init Normal", "Analog"])


class Receive(unittest.TestCase):
    convert = Zones.convert

    def test_a_part_that_ignores_the_pedals_says_so_and_one_that_hears_them_says_nothing(self):
        off, on = fx.part(3, "Off"), fx.part(3, "On")
        fx.set_values(off, ("p1",), "part.p1", _={"Receive Sustain / Sostenuto": 0})
        rep, doc = self.convert(off, on)
        got = [p["input"].get("receive") for p in doc["parts"] if p["input"]["kind"] != "bus"]
        self.assertEqual(got, [{"sustain": "none", "sostenuto": "none"}, None])
        self.assertFalse([i for p in rep.parts for i in p["items"] if "Sustain" in i["param"]])

    def test_the_host_functions_a_part_does_not_receive_are_left_out_and_not_reported(self):
        part = fx.part(3, "Part")
        fx.set_values(part, ("p1",), "part.p1", _={"Receive Pitch Bend": 0, "Receive Modulation Wheel": 0, "Receive Breath Controller": 0,
                                                   "Receive Portamento Switch": 0, "Receive After Touch": 0, "Receive PAT": 0})
        rep, doc = self.convert(part)
        self.assertEqual(doc["parts"][0]["input"]["receive"], {"pitchBend": "none", "modulation": "none", "breath": "none",
                                                               "portamento": "none", "aftertouch": "none"})
        self.assertFalse([i for i in rep.parts[0]["items"] if i["param"].startswith("Receive ")])

    def test_volume_expression_off_leaves_out_expression_and_says_volume_still_reaches(self):
        part = fx.part(3, "Part")
        fx.set_values(part, ("p1",), "part.p1", _={"Receive Volume / Expression": 0})
        rep, doc = self.convert(part)
        self.assertEqual(doc["parts"][0]["input"]["receive"], {"expression": "none"})
        (i,) = [i for i in rep.parts[0]["items"] if i["param"].startswith("Receive ")]
        self.assertEqual((i["status"], i["param"]), ("approximated", "Receive Volume / Expression"))

    def test_one_pressure_switch_off_or_an_unmapped_switch_off_is_reported_and_writes_nothing(self):
        part = fx.part(3, "Part")
        fx.set_values(part, ("p1",), "part.p1", _={"Receive PAT": 0, "Receive Ribbon Controller": 0})
        rep, doc = self.convert(part)
        self.assertNotIn("receive", doc["parts"][0]["input"])
        items = [i for i in rep.parts[0]["items"] if i["param"].startswith("Receive ")]
        self.assertEqual([(i["status"], i["param"]) for i in items], [("dropped", "Receive PAT"), ("dropped", "Receive Ribbon Controller")])
        self.assertIn("no per-part receive setting", items[1]["note"])

    def test_in_channel_mode_receive_after_touch_alone_decides(self):
        # measured: channel pressure reaches a part by Receive After Touch alone, whatever Receive PAT says
        for rat, rpat, want in ((0, 1, {"aftertouch": "none"}), (1, 0, None), (0, 0, {"aftertouch": "none"})):
            with self.subTest(rat=rat, rpat=rpat):
                perf = fx.performance(fx.part(3, "Part"))
                fx.set_values(perf, ("common", "c1"), "common.c1", _={"Keyboard After Touch Mode": 1})
                fx.set_values(perf["parts"][0], ("p1",), "part.p1", _={"Receive After Touch": rat, "Receive PAT": rpat})
                from perfconv import performance
                from perfconv.waves import Waves
                rep, (doc, _), _, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), performance.Plugins(), None)
                self.assertEqual(doc["parts"][0]["input"].get("receive"), want)
                self.assertFalse([i for i in rep.parts[0]["items"] if i["param"].startswith("Receive ")])


class PerformanceControls(unittest.TestCase):
    def convert(self, common, c2=()):
        from perfconv import performance
        from perfconv.waves import Waves
        perf = fx.performance(fx.part(3))
        fx.set_values(perf, ("common", "c1"), "common.c1", _=common)
        fx.set_values(perf, ("common", "c2"), "common.c2", _=dict(c2))
        rep, (doc, _), _, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), performance.Plugins(), None)
        return [i["param"] for i in rep.items], doc

    def test_a_momentary_assignable_switch_does_not_latch(self):
        items, doc = self.convert({"Assignable Switch 2 Mode": 0})
        self.assertEqual(doc["physicalControls"], {"button:2": {"latch": False}})
        self.assertNotIn("Assignable Switch 2 Mode", items)
        items, doc = self.convert({"Assignable Switch 1 Mode": 1, "Assignable Switch 2 Mode": 1})  # Latch, the default
        self.assertNotIn("physicalControls", doc)

    def test_split_points_are_not_reported(self):  # measured: they change nothing in the sound
        for n in range(4):
            items, _ = self.convert({}, {"Split Points": n, "Split Point 1": 40, "Split Point 2": 70, "Split Point 3": 90})
            self.assertFalse([i for i in items if i.startswith("Split Point")], n)

    def test_legato_slope_is_never_reported(self):
        from perfconv import performance
        from perfconv.waves import Waves
        for engine, poly in ((0, 0), (0, 1), (2, 0), (2, 1), (3, 0), (3, 1)):
            p = fx.part(engine)
            fx.set_values(p, ("p1",), "part.p1", _={"Mono/Poly Mode": poly})
            fx.set_values(p, ("p3",), "part.p3", _={"Legato Slope": 5})
            rep, _, _, _ = performance.convert(pfm.write(fx.performance(p)), "x.pfm", Waves(None, None, []), performance.Plugins(), None)
            self.assertNotIn("Legato Slope", [i["param"] for i in rep.parts[0]["items"]], (engine, poly))

    def _part_items(self, p, c1=None, c2=None):
        from perfconv import performance
        from perfconv.waves import Waves
        perf = fx.performance(p)
        fx.set_values(perf, ("common", "c1"), "common.c1", _=c1 or {})
        fx.set_values(perf, ("common", "c2"), "common.c2", _=c2 or {})
        rep, _, _, _ = performance.convert(pfm.write(perf), "x.pfm", Waves(None, None, []), performance.Plugins(), None)
        return rep

    def test_sends_to_a_switched_off_effect_are_not_reported(self):  # they reach nothing on the reference either
        for engine in (0, 1, 3):
            p = fx.part(engine)
            fx.set_values(p, ("p2",), "part.p2", _={"Reverb Send": 90, "Variation Send": 80})
            fx.set_values(p, ("p3",), "part.p3", _={"Insertion to Reverb Send Level": 90, "Insertion to Variation Send Level": 80})
            rep = self._part_items(p, {"Reverb Switch": 0, "Variation Switch": 0})
            self.assertFalse([i for i in rep.parts[0]["items"] if "Send" in i["param"]], engine)

    def test_the_master_effects_side_chain_is_not_reported_while_it_is_off(self):
        rep = self._part_items(fx.part(3), {"Master Effect Switch": 0}, {"Master Effect Side Chain Part": 3})
        self.assertNotIn("Master Effect Side Chain Part", [i["param"] for i in rep.items])

    def test_motion_sequence_and_envelope_follower_values_are_not_reported_on_their_own(self):
        # they act through the Part's lanes and the boxes that take its envelope follower, each reported itself
        p = fx.part(0)
        fx.set_values(p, ("p1",), "part.p1", _={"Motion Seq Part Switch": 0})
        fx.set_values(p, ("p2",), "part.p2", _={"Motion Seq Amplitude": 90, "Motion Seq Pulse Shape": 90, "Motion Seq Smooth": 90,
                                                "Motion Seq Random": 30, "Envelope Follower Gain": 90, "Envelope Follower Attack": 40,
                                                "Envelope Follower Release": 40})
        rep = self._part_items(p)
        self.assertFalse([i for i in rep.parts[0]["items"] if i["param"].startswith(("Motion Seq", "Envelope Follower"))])

    def test_channel_aftertouch_is_written_and_poly_is_not(self):
        items, doc = self.convert({"Keyboard After Touch Mode": 1})
        self.assertEqual(doc["input"], {"aftertouch": "channel"})
        items, doc = self.convert({"Keyboard After Touch Mode": 0})  # Poly, the host's default
        self.assertNotIn("input", doc)
        self.assertNotIn("Keyboard After Touch Mode", items)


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
            self.assertEqual(found["org.oscairn.fm-dexed"], os.path.join(os.path.realpath(d), "oscairn-fm.clap"))


class Samples(Cli):
    def test_pack_samples_carries_them_as_assets(self):
        waves_dir, samples = os.path.join(self.tmp.name, "sfz"), os.path.join(self.tmp.name, "samples")
        os.makedirs(waves_dir)
        os.makedirs(samples)
        with open(os.path.join(waves_dir, "0006 Wave.sfz"), "w") as f:
            f.write("<region> sample=../samples/low.wav lokey=0 hikey=127 pitch_keycenter=60\n")
        with open(os.path.join(samples, "low.wav"), "wb") as f:
            f.write(b"RIFFlow")
        self.write("400001-Performance.pfm", fx.performance(fx.part(0, "PCM"), fx.part(0, "PCM 2")))
        _, out = self.run_cli("--waves", waves_dir, "--pack-samples")
        h = hashlib.sha256(b"RIFFlow").hexdigest()
        ref = {"library": "user", "path": f"{h[:16]}/low.wav", "sha256": h}
        manifest, files = oscairn.read_archive(os.path.join(out, "Converted Performances.olib"))
        lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
        self.assertEqual(files[f"Assets/{h[:16]}/low.wav"], b"RIFFlow")
        docs = [json.loads(files[i["path"] + ("/performance.json" if i["kind"] == "performance" else "/sound.json")])
                for i in lib_part["items"]]
        sfizz = [n for d in docs for n in d["nodes"] if n["plugin"]["id"] == "org.oscairn.sfizz"]
        self.assertEqual(len(sfizz), 4)  # both parts, in the Performance and in their Sounds
        self.assertTrue(all(n["assets"] == [ref] for n in sfizz))

    def test_sample_library_references_them_and_leaves_them_out_of_the_archive(self):
        waves_dir, samples = os.path.join(self.tmp.name, "sfz"), os.path.join(self.tmp.name, "samples")
        os.makedirs(waves_dir)
        os.makedirs(samples)
        with open(os.path.join(waves_dir, "0006 Wave.sfz"), "w") as f:
            f.write("<region> sample=../samples/low.wav lokey=0 hikey=127 pitch_keycenter=60\n")
        with open(os.path.join(samples, "low.wav"), "wb") as f:
            f.write(b"RIFFlow")
        self.write("400001-Performance.pfm", fx.performance(fx.part(0, "PCM")))
        _, out = self.run_cli("--waves", waves_dir, "--sample-library", "local.samples")
        h = hashlib.sha256(b"RIFFlow").hexdigest()
        ref = {"library": "local.samples", "path": f"{h[:16]}/low.wav", "sha256": h}
        with open(os.path.join(out, "sample-library", h[:16], "low.wav"), "rb") as f:
            self.assertEqual(f.read(), b"RIFFlow")
        manifest, files = oscairn.read_archive(os.path.join(out, "Converted Performances.olib"))
        lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
        self.assertFalse([n for n in files if n.startswith("Assets/")])
        docs = [json.loads(files[i["path"] + ("/performance.json" if i["kind"] == "performance" else "/sound.json")])
                for i in lib_part["items"]]
        sfizz = [n for d in docs for n in d["nodes"] if n["plugin"]["id"] == "org.oscairn.sfizz"]
        self.assertEqual(len(sfizz), 2)  # the part, in the Performance and in its Sound
        self.assertTrue(all(n["assets"] == [ref] for n in sfizz))

    def test_a_packed_archive_holds_no_path_of_this_machine(self):
        waves_dir, samples, plugins = (os.path.join(self.tmp.name, d) for d in ("sfz", "samples", "plugins"))
        for d in (waves_dir, samples, plugins):
            os.makedirs(d)
        with open(os.path.join(waves_dir, "0006 Wave.sfz"), "w") as f:
            f.write("<region> sample=../samples/low.wav lokey=0 hikey=127 pitch_keycenter=60\n")
        with open(os.path.join(samples, "low.wav"), "wb") as f:
            f.write(b"RIFFlow")
        with open(os.path.join(plugins, "oscairn-fm.clap"), "wb") as f:
            f.write(b"another platform's build")
        self.write("400001-Performance.pfm", fx.performance(fx.part(0, "PCM"), fx.part(2, "FM"), fx.part(3, "AN")))
        _, out = self.run_cli("--waves", waves_dir, "--plugin-dir", plugins, "--plugin-version", "org.oscairn.fm-dexed=1.0.0",
                              "--pack-plugins", "--pack-samples")
        local = [p.encode() for p in {self.tmp.name, os.path.realpath(self.tmp.name), os.path.expanduser("~")}]
        manifest, files = oscairn.read_archive(os.path.join(out, "Converted Performances.olib"))
        hints = {json.loads(data)["nodes"][0]["plugin"]["pathHint"] for n, data in files.items()
                 if n.endswith(("/performance.json", "/sound.json"))}
        manifest_bytes = json.dumps(manifest).encode()
        self.assertFalse([p for p in local if p in manifest_bytes], "library.json")
        self.assertNotRegex(manifest_bytes, rb'"(/|[A-Za-z]:[\\\\/]|~/)', "library.json")
        for name, data in files.items():
            self.assertFalse([p for p in local if p in data], name)
            self.assertNotRegex(data, rb'"(/|[A-Za-z]:[\\\\/]|~/)', name)
        self.assertIn("oscairn-fm.clap", hints)


# A CLAP build that declares one plugin (ID, VERSION), as perfconv/clapinfo.py reads it; with
# CONTEXTS defined it offers oscairn.sound-contexts/draft-5 with that capacity.
FAKE_CLAP = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef ID
#define ID "org.oscairn.fm-dexed"
#endif
#ifndef VERSION
#define VERSION "2.3.4"
#endif
typedef struct { uint32_t major, minor, revision; } V;
typedef struct { V v; const char *id, *name, *vendor, *url, *manual, *support, *version, *description;
                 const char *const *features; } D;
typedef struct P { const D *desc; void *data; bool (*init)(const struct P *); void (*destroy)(const struct P *);
                   void *activate, *deactivate, *start, *stop, *reset, *process;
                   const void *(*get_extension)(const struct P *, const char *); void *on_main_thread; } P;
typedef struct { uint32_t (*count)(const void *); const D *(*get)(const void *, uint32_t);
                 const P *(*create)(const void *, const void *, const char *); } F;
static const D desc = {{1, 2, 0}, ID, "Fake", "", "", "", "", VERSION, "", 0};
static uint32_t capacity(const P *p) {
#ifdef CONTEXTS
    return CONTEXTS;
#else
    return 0;
#endif
}
static const void *contexts[7] = {(void *)capacity};
#ifdef BUSES
typedef struct { uint32_t id; char name[256]; uint32_t flags, channel_count; const char *port_type; uint32_t in_place_pair; } I;
static uint32_t port_count(const P *p, bool input) { return input ? 0 : 1 + BUSES; }
static bool port_get(const P *p, uint32_t i, bool input, I *info) {
    if (input || i > BUSES) return false;
    memset(info, 0, sizeof *info); info->id = i; info->flags = i == 0; info->channel_count = 2; return true; }
static const void *audio_ports[2] = {(void *)port_count, (void *)port_get};
#endif
#ifdef PARAMS
typedef struct { uint32_t id, flags; void *cookie; char name[256]; char module[1024]; double lo, hi, def; } PI;
static const uint32_t param_ids[] = {PARAMS};
static uint32_t param_count(const P *p) { return (uint32_t)(sizeof param_ids / sizeof param_ids[0]); }
static bool param_get(const P *p, uint32_t i, PI *info) {
    if (i >= param_count(p)) return false;
    memset(info, 0, sizeof *info); info->id = param_ids[i]; return true; }
static const void *params_ext[2] = {(void *)param_count, (void *)param_get};
#endif
static bool plugin_init(const P *p) { return true; }
static void destroy(const P *p) {}
static const void *get_extension(const P *p, const char *id) {
#ifdef CONTEXTS
    if (strcmp(id, "oscairn.sound-contexts/draft-5") == 0) return contexts;
#endif
#ifdef BUSES
    if (strcmp(id, "clap.audio-ports") == 0) return audio_ports;
#endif
#ifdef PARAMS
    if (strcmp(id, "clap.params") == 0) return params_ext;
#endif
    return 0;
}
static const P plugin = {&desc, 0, plugin_init, destroy, 0, 0, 0, 0, 0, 0, get_extension, 0};
static uint32_t count(const void *f) { return 1; }
static const D *get(const void *f, uint32_t i) { return i == 0 ? &desc : 0; }
static const P *create(const void *f, const void *host, const char *id) { return strcmp(id, ID) == 0 ? &plugin : 0; }
static const F factory = {count, get, create};
static bool init(const char *p) {
#ifdef STDOUT
    printf("junk"); fflush(stdout);
#endif
#ifdef EXIT
    exit(0);
#endif
    return true; }
static void deinit(void) {}
static const void *get_factory(const char *id) { return strcmp(id, "clap.plugin-factory") == 0 ? &factory : 0; }
typedef struct { V v; bool (*init)(const char *); void (*deinit)(void); const void *(*get_factory)(const char *); } E;
__attribute__((visibility("default"))) const E clap_entry = {{1, 2, 0}, init, deinit, get_factory};
"""


def build_fake_clap(folder, file, *defines):
    """Compiles FAKE_CLAP as folder/file with `-D` defines."""
    os.makedirs(folder, exist_ok=True)
    src = os.path.join(folder, file + ".c")
    with open(src, "w") as f:
        f.write(FAKE_CLAP)
    subprocess.run(["cc", "-shared", "-fPIC", *[f"-D{d}" for d in defines], "-o", os.path.join(folder, file), src], check=True)
    os.remove(src)


class Versions(Cli):
    def performance_nodes(self, out):
        manifest, files = oscairn.read_archive(os.path.join(out, "Converted Performances.olib"))
        lib_part = next(p for p in manifest["parts"] if p["kind"] == "library")
        doc = next(json.loads(files[i["path"] + "/performance.json"]) for i in lib_part["items"] if i["kind"] == "performance")
        return manifest, {n["plugin"]["id"]: n["plugin"]["version"] for n in doc["nodes"]}

    @unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
    def test_versions_come_from_the_builds(self):
        plugins = os.path.join(self.tmp.name, "plugins")
        build_fake_clap(plugins, "oscairn-fm.clap")
        self.write("400001-Performance.pfm", fx.performance(fx.part(2, "FM")))
        _, out = self.run_cli("--plugin-dir", plugins, "--pack-plugins")
        manifest, versions = self.performance_nodes(out)
        self.assertEqual(versions["org.oscairn.fm-dexed"], "2.3.4")
        self.assertEqual([(p["id"], p["version"]) for p in manifest["plugins"]], [("org.oscairn.fm-dexed", "2.3.4")])
        build_parts = [p for p in manifest["parts"] if p["kind"] == "build"]
        self.assertEqual([(b["id"], b["version"], b["path"]) for p in build_parts for b in p["builds"]],
                         [("org.oscairn.fm-dexed", "2.3.4", "oscairn-fm.clap")])

    @unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
    def test_builds_declare_their_sound_contexts(self):
        d = os.path.join(self.tmp.name, "builds")
        build_fake_clap(d, "none.clap")
        build_fake_clap(d, "empty.clap", "CONTEXTS=0")
        build_fake_clap(d, "eight.clap", "CONTEXTS=8")
        self.assertEqual({f: clapinfo.descriptors(os.path.join(d, f))["org.oscairn.fm-dexed"]["contexts"]
                          for f in ("none.clap", "empty.clap", "eight.clap")},
                         {"none.clap": False, "empty.clap": False, "eight.clap": True})

    @unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
    def test_an_instrument_node_lists_every_audio_output_its_build_declares(self):
        main = {"id": 0, "channels": 2, "flags": 1}
        for defines, outputs in (([], [main]), (["BUSES=2"], [main, {"id": 1, "channels": 2, "flags": 0},
                                                              {"id": 2, "channels": 2, "flags": 0}])):
            with self.subTest(defines=defines):
                plugins = os.path.join(self.tmp.name, "plugins")
                shutil.rmtree(plugins, ignore_errors=True)
                build_fake_clap(plugins, "oscairn-fm.clap", "CONTEXTS=8", *defines)
                self.write("400001-Performance.pfm", fx.performance(fx.part(2, "FM")))
                _, out = self.run_cli("--plugin-dir", plugins)
                _, files = oscairn.read_archive(os.path.join(out, "Converted Performances.olib"))
                doc = json.loads(next(v for n, v in files.items() if n.endswith("/performance.json")))
                node = next(n for n in doc["nodes"] if n["plugin"]["id"] == "org.oscairn.fm-dexed")
                self.assertEqual(node["outputs"], outputs)

    @unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
    def test_builds_declare_their_parameter_ids(self):
        d = os.path.join(self.tmp.name, "builds")
        build_fake_clap(d, "none.clap")
        build_fake_clap(d, "some.clap", "PARAMS=1,42,49")
        self.assertIsNone(clapinfo.descriptors(os.path.join(d, "none.clap"))["org.oscairn.fm-dexed"]["params"])
        self.assertEqual(clapinfo.descriptors(os.path.join(d, "some.clap"))["org.oscairn.fm-dexed"]["params"], [1, 42, 49])

    def test_a_control_targeting_an_undeclared_parameter_is_refused(self):
        from perfconv import performance
        doc = {"nodes": [{"key": "node-1", "plugin": {"id": "org.oscairn.arpeggiator", "version": "0.1.9"}}],
               "controls": [{"id": 1, "name": "Arpeggio", "targets": [{"kind": "parameter", "node": "node-1", "param": 49}]}]}
        performance._check_targets(doc, performance.Plugins(params={"org.oscairn.arpeggiator": [0, 1, 49]}))
        performance._check_targets(doc, performance.Plugins())  # no params probed: allowed
        with self.assertRaisesRegex(ValueError, "org.oscairn.arpeggiator 0.1.9 parameter 49"):
            performance._check_targets(doc, performance.Plugins(params={"org.oscairn.arpeggiator": [0, 1, 48]}))

    @unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
    def test_a_build_that_writes_to_stdout_or_exits_is_read_or_given_up(self):
        d = os.path.join(self.tmp.name, "builds")
        build_fake_clap(d, "noisy.clap", "STDOUT")
        build_fake_clap(d, "quits.clap", "EXIT")
        self.assertEqual(clapinfo.descriptors(os.path.join(d, "noisy.clap"))["org.oscairn.fm-dexed"]["version"], "2.3.4")
        with mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertIsNone(clapinfo.descriptors(os.path.join(d, "quits.clap")))
        self.assertIn("cannot read its descriptors", err.getvalue())

    def test_the_child_has_a_memory_limit_where_the_system_enforces_one(self):
        r = subprocess.run([sys.executable, "-c", "import resource; print(resource.getrlimit(resource.RLIMIT_AS))"],
                           capture_output=True, text=True, preexec_fn=clapinfo._limit)
        self.assertEqual(r.returncode, 0, r.stderr)
        if sys.platform.startswith("linux"):
            self.assertEqual(r.stdout.strip(), str((clapinfo.MEMORY_LIMIT, clapinfo.MEMORY_LIMIT)))

    @unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
    def test_a_sample_part_is_pooled_or_not_as_its_build_declares(self):
        # Oscairn refuses a pool for an instrument that hosts its own sound contexts, and needs one otherwise
        for defines, pooled in (([], True), (["CONTEXTS=8"], False)):
            with self.subTest(defines=defines):
                plugins = os.path.join(self.tmp.name, "plugins")
                shutil.rmtree(plugins, ignore_errors=True)
                build_fake_clap(plugins, "oscairn-sampler.clap", 'ID="org.oscairn.sfizz"', *defines)
                self.write("400001-Performance.pfm", fx.performance(fx.part(0, "Piano")))
                _, out = self.run_cli("--plugin-dir", plugins)
                _, files = oscairn.read_archive(os.path.join(out, "Converted Performances.olib"))
                item = next(n for n in files if n.endswith("/performance.json"))[:-len("performance.json")]
                doc = json.loads(files[item + "performance.json"])
                key = next(n["key"] for n in doc["nodes"] if n["plugin"]["id"] == "org.oscairn.sfizz")
                snapshot = files[f"{item}nodes/{key}/snapshot"]
                state = files[f"{item}nodes/{key}/{'0/' if pooled else ''}state/state.clap"]
                self.assertEqual(snapshot.startswith(b"pool 1\n"), pooled)
                self.assertTrue(state.startswith(b"oscairn-sampler-4\n" if pooled else b"oscairn-sampler-contexts-3\n"))

    def test_an_analog_part_is_pooled_or_not_as_its_build_declares(self):
        for defines, pooled in (([], True), (["CONTEXTS=8"], False)):
            with self.subTest(defines=defines):
                plugins = os.path.join(self.tmp.name, "plugins")
                shutil.rmtree(plugins, ignore_errors=True)
                build_fake_clap(plugins, "oscairn-analog.clap", 'ID="org.oscairn.analog"', *defines)
                self.write("400001-Performance.pfm", fx.performance(fx.part(3, "Lead")))
                _, out = self.run_cli("--plugin-dir", plugins)
                _, files = oscairn.read_archive(os.path.join(out, "Converted Performances.olib"))
                item = next(n for n in files if n.endswith("/performance.json"))[:-len("performance.json")]
                doc = json.loads(files[item + "performance.json"])
                key = next(n["key"] for n in doc["nodes"] if n["plugin"]["id"] == "org.oscairn.analog")
                state = files[f"{item}nodes/{key}/{'0/' if pooled else ''}state/state.clap"]
                if pooled:
                    self.assertTrue(state.startswith(b"sub3"))
                else:  # the plugin's own snapshot: the patch, on Main, in hex, as its one sound, every channel on it
                    lines = state.decode().split("\n")
                    self.assertEqual(lines[0], "oscairn-analog-sounds-2")
                    used, name, bus, patch = lines[1].split(" ")
                    self.assertEqual((used, name, bus), ("1", '"Lead"', "0"))
                    self.assertTrue(bytes.fromhex(patch).startswith(b"sub3"))
                    self.assertEqual(lines[2:], ["0"] * 15 + ["0 " * 16, ""])  # Oscairn Analog 0.4 has 16 sounds

    def test_a_build_that_cannot_be_loaded_takes_the_given_version(self):
        plugins = os.path.join(self.tmp.name, "plugins")
        os.makedirs(plugins)
        with open(os.path.join(plugins, "oscairn-fm.clap"), "wb") as f:
            f.write(b"another platform's build")
        self.write("400001-Performance.pfm", fx.performance(fx.part(2, "FM")))
        _, out = self.run_cli("--plugin-dir", plugins, "--plugin-version", "org.oscairn.fm-dexed=5.0.1", "--pack-plugins")
        manifest, versions = self.performance_nodes(out)
        self.assertEqual(versions["org.oscairn.fm-dexed"], "5.0.1")
        build_parts = [p for p in manifest["parts"] if p["kind"] == "build"]
        self.assertEqual([(b["id"], b["version"], b["path"]) for p in build_parts for b in p["builds"]],
                         [("org.oscairn.fm-dexed", "5.0.1", "oscairn-fm.clap")])


class Reporting(unittest.TestCase):
    def test_block_reports_unread_changed_values(self):
        sec = {"converted": 0, "items": []}
        data = pfm.encode({"Filter Cutoff Frequency": 10, "Filter Gain": 3}, "fmx.filter")
        b = report.Block(sec, "fmx.filter", data)
        b.get("Filter Cutoff Frequency")
        b.finish("why")
        self.assertEqual(sec["converted"], 1)
        self.assertEqual([(i["param"], i["value"]) for i in sec["items"]], [("Filter Gain", 3)])

    def test_block_compares_with_its_instances_own_defaults(self):
        sec = {"converted": 0, "items": []}
        filter2 = pfm.encode({"Filter Type": 5, "Filter Cutoff": 0}, "anx.filt")
        report.Block(sec, "anx.filt", filter2, instance=1).finish("why")
        self.assertEqual(sec["items"], [])
        report.Block(sec, "anx.filt", filter2).finish("why")  # Filter 1's defaults: LPF24, cutoff 1023
        self.assertEqual([(i["param"], i["value"]) for i in sec["items"]], [("Filter Type", 5), ("Filter Cutoff", 0)])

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


class Ids(unittest.TestCase):
    def test_the_ids_do_not_depend_on_how_the_path_is_typed(self):
        data = pfm.write(fx.performance(fx.part(2, "FM")))
        def ids(path):
            _, (doc, _), sounds, _ = performance.convert(data, path, Waves(None, None, []), performance.Plugins(), None, None)
            return doc["info"]["id"], sounds[0][0]["info"]["id"]
        self.assertEqual(ids("x.pfm"), ids("./x.pfm"))
        self.assertEqual(ids("x.pfm"), ids(os.path.abspath("x.pfm")))
        self.assertNotEqual(ids("x.pfm"), ids("y.pfm"))


if __name__ == "__main__":
    unittest.main()
