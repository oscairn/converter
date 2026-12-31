"""Motion sequences and envelope followers (perfconv/motion.py): the nodes that make them and the controls they drive."""
import struct
import tempfile
import unittest

from perfconv import controls, effects, fm2, motion, pcm, performance, pfm, va
from perfconv.sources.yamaha.waves import Waves
from tests import fixtures as fx
from tests.test_controls import box, drive
from tests.test_effects import ins
from tests.test_lfo import values

VERSIONS = {effects.PACKAGE_ID: "0.7.5", va.PLUGIN_ID: "0.18.2", pcm.PLUGIN_ID: "0.13.5", fm2.PLUGIN_ID: "0.6.17"}
PLUGIN = {0: pcm.PLUGIN_ID, 2: fm2.PLUGIN_ID, 3: va.PLUGIN_ID}
LANE_INPUT = {0: 71, 2: 267, 3: 86}  # each engine's parameter for lane 1
CUTOFF = {0: 65, 2: 97, 3: 131}  # a box destination each engine plays itself
VOLUME = controls.PART_VOLUME
HOLD, FALLING = (0, 17, 5, 0), (0, 3, 5, 0)


class OneWave(Waves):
    def regions(self, wave_set, number):
        return self.preset.regions(1), ""


def convert(*parts, common=None, versions=(), **kw):
    """(report, document, states, sounds) of a Performance with these parts; `common(c)` changes its common blocks."""
    perf = fx.performance(*parts)
    fx.set_values(perf["common"], ("c1",), "common.c1", Motion_Seq_Master_Switch=1)
    if common:
        common(perf["common"])
    with tempfile.TemporaryDirectory() as tmp:
        waves = OneWave(fx.write_waves(tmp, 1), None, [])
        rep, (doc, states), sounds, _ = fx.convert(pfm.write(perf), "t.pfm", waves, performance.Plugins(versions={**VERSIONS, **dict(versions)}),
                                                   pcm_packs=fx.FakePacks(), **kw)
    return rep, doc, states, sounds


def by_place(tree, path, block, at):
    """Sets a block's values by their place, as the lanes' three kinds of blocks hold them alike."""
    *head, last = path
    for h in head:
        tree = tree[h]
    names = list(pfm.decode(tree[last], block))
    tree[last] = pfm.encode({names[i]: v for i, v in at.items()}, block, tree[last])


def sequence(steps, types=(), curve_a=HOLD, curve_b=(0, 0, 5, 0), amplitude=127, smooth=0, polarity=0, grid=3, loop_start=0):
    return {0: amplitude, 1: smooth, 2: len(steps) - 1, 3: polarity, 4: grid, 5: loop_start, **dict(enumerate(steps, 7)), **dict(enumerate(types, 23)),
            **dict(enumerate(curve_a, 39)), **dict(enumerate(curve_b, 45))}


def set_lane(tree, n=1, prefix="part", on=1, sync=1, select=0, switches=(), timing=(), steps=(0, 127), **seq):
    lane = tree["lanes"][n - 1]
    by_place(lane, ("l1",), prefix + ".lane1", {0: on, **dict(switches)})
    by_place(lane, ("l2",), prefix + ".lane2", {0: sync, **dict(timing)})
    by_place(lane, ("seq", select), prefix + ".laneseq", sequence(steps, **seq))


def moved(engine=2, dst=None, ratio=32, bipolar=False, src=18, name="Lead", **lane):
    """A Part whose lane 1 plays a box: on its engine's own cutoff unless `dst` says."""
    p = fx.part(engine, name)
    box(p, 0, src, CUTOFF[engine] if dst is None else dst, ratio, bipolar)
    if src in motion.LANES:
        set_lane(p, src - 17, **lane)
    return p


def lanes(doc, plugin=motion.PLUGIN_ID):
    return [n["key"] for n in doc["nodes"] if n["plugin"]["id"] == plugin]


def followers(doc):
    return lanes(doc, motion.FOLLOWER_ID)


def control(doc, name):
    return next(c for c in doc["controls"] if c["name"] == name)


def names(doc):
    return [c["name"] for c in doc["controls"]]


def params(state):
    """({parameter: value}, Curve A's points, Curve B's) of a lane's state (oscs, version 1)."""
    raw = state.state
    magic, form, version, count = struct.unpack_from("<4sBII", raw)
    assert (magic, form, version) == (b"OSCS", 1, 1), raw[:13]
    at, out, curves = 13, {}, []
    for _ in range(count):
        k, v = struct.unpack_from("<Id", raw, at)
        out[k], at = v, at + 12
    assert struct.unpack_from("<I", raw, at)[0] == len(raw) - at - 4
    at += 4
    for _ in range(2):
        n = raw[at]
        curves.append(list(struct.unpack_from(f"<{n}d", raw, at + 1)))
        at += 1 + 8 * n
    assert at == len(raw)
    return out, *curves


def notes(items, status, block=None):
    return [(i["param"], i["note"]) for i in items if i["status"] == status and (block is None or i["block"] == block)]


def targets(c):
    return [(t["node"], t["param"]) for t in c["targets"]]


class PartLane(unittest.TestCase):
    def test_every_engine_gets_the_lane_on_its_own_input(self):
        for engine, plugin in PLUGIN.items():
            with self.subTest(plugin):
                rep, doc, states, sounds = convert(moved(engine))
                nodes = {n["key"]: n for n in doc["nodes"]}
                lane, sound = doc["parts"][0]["chain"]
                self.assertEqual([nodes[k]["plugin"]["id"] for k in (lane, sound)], [motion.PLUGIN_ID, plugin])
                self.assertEqual(nodes[lane]["plugin"]["version"], "0.1.1")
                self.assertEqual([nodes[lane][k] for k in ("inputs", "outputs", "noteInputs", "noteOutputs")], [[], [], 1, 0])
                self.assertEqual([(w["kind"], w["from"], w["to"]) for w in doc["wires"] if w["part"] == 1],
                                 [("notes", "input", lane), ("notes", "input", sound), ("audio", sound, "output")])
                c = control(doc, "Motion Lane 1")
                self.assertEqual((c["part"], c["value"], c["source"]), (1, 0.0, {"node": lane, "lane": 0}))
                (t,) = c["targets"]  # the lane's value as it is: the engine has the box
                self.assertEqual((t["node"], t["param"], t["start"], t["end"], t["relative"]), (sound, LANE_INPUT[engine], 0.0, 1.0, False))
                self.assertEqual([i for i in rep.parts[0]["items"] if "ctrlbox" in i["block"] or "lane" in i["block"]], [])
                self.assertEqual(doc["assignments"], [])  # nothing for a hand to move
                (sdoc, sstates), = sounds
                skeys = sdoc["part"]["chain"]
                sc = control(sdoc, "Motion Lane 1")
                self.assertEqual((sc["source"]["node"], targets(sc)), (skeys[0], [(skeys[1], LANE_INPUT[engine])]))
                self.assertEqual(sstates[skeys[0]].state, states[lane].state)

    def test_lanes_two_to_four_have_the_next_inputs(self):
        p = fx.part(2)
        for n in (2, 3, 4):
            box(p, n, 17 + n, 96 + n, 20)
            set_lane(p, n)
        _, doc, _, _ = convert(p)
        self.assertEqual(doc["parts"][0]["chain"][:3], lanes(doc))
        self.assertEqual([control(doc, f"Motion Lane {n}")["targets"][0]["param"] for n in (2, 3, 4)], [268, 269, 270])

    def test_an_engine_before_its_lane_inputs_reports_the_lane(self):
        for engine, old in ((0, "0.13.4"), (2, "0.6.16")):
            rep, doc, _, _ = convert(moved(engine), versions={PLUGIN[engine]: old})
            self.assertEqual(lanes(doc), [])
            self.assertTrue([1 for i in rep.parts[0]["items"] if i["status"] == "dropped" and ("lane" in i["block"] or i["block"] == "part.ctrlbox[1]")])

    def test_a_lane_that_is_off_or_moves_nothing_has_no_node(self):
        for p in (moved(on=0), moved(on=0, polarity=1), fx.part(2)):
            rep, doc, _, _ = convert(p)
            self.assertEqual((lanes(doc), names(doc)), ([], []))
            self.assertEqual(notes(rep.parts[0]["items"], "dropped"), [])

    def test_the_boxes_on_the_level_an_effect_and_a_send_are_targets(self):
        _, doc, _, _ = convert(moved(dst=VOLUME, ratio=-32))
        (t,) = control(doc, "Motion Lane 1")["targets"]
        self.assertEqual((t["kind"], t["part"]), ("partLevel", 1))
        self.assertGreater(drive((t, 0.0)), drive((t, 1.0)))

        p = moved(dst=2, ratio=16)  # Presence's Parameter 3
        ins(p, 0, effects.PRESENCE, **{"1": 5, "2": 5, "3": 60})
        _, doc, _, _ = convert(p)
        chain = doc["parts"][0]["chain"]
        self.assertEqual({t["node"] for t in control(doc, "Motion Lane 1")["targets"]}, {chain[-1]})

        _, doc, _, _ = convert(moved(dst=50))
        reverb = next(p["id"] for p in doc["parts"] if p["name"] == "Reverb")
        self.assertEqual([(t["kind"], t["part"], t["bus"]) for t in control(doc, "Motion Lane 1")["targets"]], [("sendLevel", 1, reverb)])

    def test_one_lane_drives_all_its_boxes_from_one_control(self):
        p = moved()
        box(p, 1, 18, VOLUME, 20)
        _, doc, _, _ = convert(p)
        self.assertEqual(len(lanes(doc)), 1)
        self.assertEqual([t["kind"] for t in control(doc, "Motion Lane 1")["targets"]], ["partLevel", "parameter"])

    def test_bipolar_lane_control_starts_at_center_and_unipolar_at_zero(self):
        off = lambda c: fx.set_values(c, ("c1",), "common.c1", Motion_Seq_Master_Switch=0)
        for polarity, common, want in ((0, None, 0.0), (1, None, 0.5), (1, off, 0.5)):
            with self.subTest(polarity=polarity, master_on=common is None):
                _, doc, states, sounds = convert(moved(polarity=polarity), common=common)
                (lane,) = lanes(doc)
                self.assertEqual(params(states[lane])[0][motion.POLARITY], polarity)
                self.assertEqual(control(doc, "Motion Lane 1")["value"], want)
                self.assertEqual(control(sounds[0][0], "Motion Lane 1")["value"], want)


class Settings(unittest.TestCase):
    def played(self, **lane):
        rep, doc, states, _ = convert(moved(**lane))
        return (rep, *params(states[lanes(doc)[0]]))

    def test_steps_and_their_curves(self):
        steps, types = (0, 32, 127, 64), (0, 1, 2, 3)
        rep, v, a, b = self.played(steps=steps, types=types, loop_start=2)
        self.assertEqual([v[motion.VALUES + i] for i in range(4)], [s / 127 for s in steps])
        self.assertEqual([v[motion.TYPES + i] for i in range(4)], list(types))
        self.assertEqual((v[motion.LENGTH], v[motion.LOOP_START], v[motion.LOOP], v[motion.SWITCH]), (4, 3, 1, 1))
        self.assertEqual((v[motion.CURVE_A], v[motion.CURVE_B], a, b), (motion.HOLD, motion.RAMP, [], []))
        self.assertEqual(sorted(v), list(range(1, 51)))  # every parameter is in the state
        self.assertEqual(notes(rep.parts[0]["items"], "approximated"), [])

    def test_a_measured_curve_is_in_the_state_and_a_falling_one_ends_at_0(self):
        _, v, a, _ = self.played(curve_a=FALLING)
        self.assertEqual(v[motion.CURVE_A], motion.CUSTOM)
        self.assertEqual((round(a[0], 3), round(a[-1], 3)), (1.0, 0.0))
        self.assertTrue(2 <= len(a) <= 128 and all(0 <= y <= 1 for y in a))

    def test_an_unmeasured_curve_is_linear_and_reported(self):
        curve = next((0, t, p1, 0) for t in range(17) for p1 in range(10) if controls.curve_points((0, t, p1, 0)) is None)
        rep, v, a, _ = self.played(curve_a=curve)
        self.assertEqual((v[motion.CURVE_A], a), (motion.RAMP, []))
        self.assertEqual(notes(rep.parts[0]["items"], "approximated", "part.lane[1]"),
                         [("Step Curve A", "the curve is not measured: taken as linear")])

    def test_speed_and_sync(self):
        _, v, _, _ = self.played(sync=0, timing={1: 127})
        self.assertEqual((v[motion.SYNC], v[motion.SPEED]), (0, 8.0))  # measured: 8 x speed / 127 steps a second
        for sync, theirs in ((1, 1), (2, 2)):
            self.assertEqual(self.played(sync=sync)[1][motion.SYNC], theirs)

    def test_grid_and_unit_multiply_are_the_same_length_of_step(self):
        multipliers = (0.5, 2 / 3, 0.75, 1, 4 / 3, 1.5, 2, 8 / 3, 3, 4, 6, 8, 16, 32, 64)
        self.assertEqual(motion.MULTIPLIERS, multipliers)
        for grid in range(1, 8):
            for unit, times in enumerate(motion.UNITS):
                _, v, _, _ = self.played(grid=grid, timing={2: unit})
                beats = motion.GRIDS[grid - 1] * times
                if v[motion.SYNC]:
                    ours = motion.GRIDS[int(v[motion.GRID])] * multipliers[int(v[motion.MULTIPLY])]
                else:  # no pair is as long: its speed at the tempo, 120
                    ours = 2 / v[motion.SPEED]
                self.assertAlmostEqual(ours, beats, 9, (grid, unit))

    def test_a_step_with_no_pair_is_reported(self):
        rep, v, _, _ = self.played(grid=6, timing={2: 14})  # 2/3 of a beat x 24 = 16 beats: 1 x 16
        self.assertEqual((v[motion.SYNC], notes(rep.parts[0]["items"], "approximated")), (1, []))
        rep, v, _, _ = self.played(grid=7, timing={2: 14})  # 24 beats
        self.assertEqual(v[motion.SYNC], 0)
        self.assertEqual([p for p, _ in notes(rep.parts[0]["items"], "approximated")], ["Lane Unit Multiply"])

    def test_the_common_unit_multiply(self):
        p = moved(timing={2: motion.COMMON_UNIT})
        _, doc, states, _ = convert(p, common=lambda c: fx.set_values(c, ("c2",), "common.c2", Unit_Multiply=6))
        self.assertEqual(params(states[lanes(doc)[0]])[0][motion.MULTIPLY], motion.MULTIPLIERS.index(2))

    def test_key_on_reset_loop_and_velocities(self):
        # stored Off, Each-On, 1st-On; the plugin's list is Off, First, Each
        self.assertEqual([self.played(timing={3: k})[1][motion.KEY_RESET] for k in range(3)], [0, 2, 1])
        _, v, _, _ = self.played(switches={3: 0}, timing={4: 20, 5: 90})
        self.assertEqual((v[motion.LOOP], v[motion.VELOCITY_LOW], v[motion.VELOCITY_HIGH]), (0, 20, 90))

    def test_delay_and_fade_are_steps_with_sync(self):
        times = {6: 50, 7: 4, 8: 60, 9: 6}
        _, v, _, _ = self.played(timing=times)
        self.assertEqual((v[motion.DELAY], v[motion.FADE_IN]), (4, 6))
        rep, v, _, _ = self.played(sync=0, timing=times)
        self.assertEqual((v[motion.DELAY], v[motion.FADE_IN]), (0, 0))
        self.assertEqual([p for p, _ in notes(rep.parts[0]["items"], "approximated")], ["Lane Key On Delay Time Length", "Lane Fade In Time Length"])

    def test_amplitude_and_smoothness_take_the_offsets_with_fx_receive(self):
        def common(c):
            fx.set_values(c, ("msq",), "common.msq", _={"Motion Seq Amplitude Performance Offset": 128 - 20,
                                                        "Motion Seq Smoothness Performance Offset": 128 + 10})
        for receive, amplitude, smooth in ((1, 100 - 20 - 7, 40), (0, 100, 32)):
            p = moved(amplitude=100, smooth=32, switches={1: receive})
            fx.set_values(p, ("p2",), "part.p2", _={"Motion Seq Amplitude": 128 - 7, "Motion Seq Smooth": 128 - 2})
            _, doc, states, _ = convert(p, common=common)
            v = params(states[lanes(doc)[0]])[0]
            self.assertAlmostEqual(v[motion.AMPLITUDE], amplitude / 127)
            self.assertAlmostEqual(v[motion.SMOOTHING], motion.smoothing(smooth))

    def test_smoothing_is_the_measured_table_with_lines_between(self):
        self.assertEqual([motion.smoothing(s) for s in (0, 16, 48, 127)], [0.0, .010, .0577, .178])
        self.assertAlmostEqual(motion.smoothing(20), (.010 + .0196) / 2)

    def test_what_the_plugin_lacks_is_reported(self):
        p = moved(switches={2: 1})
        fx.set_values(p, ("p2",), "part.p2", _={"Motion Seq Random": 30, "Swing": 128 + 20})
        rep, _, _, _ = convert(p)
        self.assertEqual({k for k, _ in notes(rep.parts[0]["items"], "approximated", "part.lane[1]")},
                         {"Lane Trigger Receive", "Motion Seq Random", "Swing"})

    def test_a_lane_synced_to_lane_1_has_its_clock_and_its_own_step(self):
        p = moved(src=19, sync=4, timing={2: 6})
        set_lane(p, 1, sync=2, timing={3: 1, 4: 30})
        rep, doc, states, _ = convert(p)
        v = params(states[lanes(doc)[0]])[0]
        self.assertEqual([v[k] for k in (motion.SYNC, motion.MULTIPLY, motion.KEY_RESET, motion.VELOCITY_LOW)], [2, 6, 2, 30])
        self.assertEqual([k for k, _ in notes(rep.parts[0]["items"], "approximated")], ["Lane Sync"])

    def test_a_lane_synced_to_an_arpeggio_that_does_not_run_rests(self):
        for dst in (None, VOLUME):
            rep, doc, _, _ = convert(moved(dst=dst, bipolar=True, sync=3))
            self.assertEqual((lanes(doc), [c for c in doc["controls"] if "source" in c]), ([], []))  # at 0, as it is without a node
            rep, doc, states, _ = convert(moved(dst=dst, bipolar=True, sync=3, polarity=1))
            v = params(states[lanes(doc)[0]])[0]
            self.assertEqual((v[motion.SWITCH], v[motion.POLARITY], v[motion.AMPLITUDE]), (1, 1, 0))  # its middle, whatever its steps
            self.assertEqual(notes(rep.parts[0]["items"], "approximated"), [])


class Switches(unittest.TestCase):
    def test_a_parts_and_the_one_for_all(self):
        for master, part, on in ((1, 1, 1), (1, 0, 0), (0, 1, 0), (0, 0, 0)):
            p = moved()
            fx.set_values(p, ("p1",), "part.p1", Motion_Seq_Part_Switch=part)
            _, doc, states, sounds = convert(p, common=lambda c: fx.set_values(c, ("c1",), "common.c1", Motion_Seq_Master_Switch=master))
            (lane,) = lanes(doc)
            self.assertEqual(params(states[lane])[0][motion.SWITCH], on)
            own, every = control(doc, "Part Motion"), control(doc, "Motion")
            self.assertEqual([(c["part"], c["value"], targets(c)) for c in (own, every)],
                             [(1, part, [(lane, motion.SWITCH)]), (0, master, [(lane, motion.SWITCH)])])
            # as the host adds them: both at 1 play, either at 0 stops the lane
            self.assertEqual(drive((own["targets"][0], part), (every["targets"][0], master)), on)
            sdoc, sstates = sounds[0]  # the Sound has no switch for all
            self.assertEqual((params(sstates[sdoc["part"]["chain"][0]])[0][motion.SWITCH], "Motion" in names(sdoc)), (part, False))

    def test_a_bipolar_lane_the_master_stops_is_reported(self):
        # measured: the reference's rests at its middle; the host's says 0 when it is off
        off = {"common": lambda c: fx.set_values(c, ("c1",), "common.c1", Motion_Seq_Master_Switch=0)}
        for polarity, want in ((0, []), (1, ["Lane Motion Seq Polarity"])):
            rep, _, _, _ = convert(moved(polarity=polarity), **off)
            self.assertEqual([k for k, _ in notes(rep.parts[0]["items"], "approximated")], want)
        self.assertEqual(notes(convert(moved(polarity=1))[0].parts[0]["items"], "approximated"), [])


class Scenes(unittest.TestCase):
    def scenes(self, *settings, fx_scenes=(), select=0, master=1):
        """`settings`: per scene (its sequence, its master switch), or None for one that does not memorize them."""
        def common(c):
            fx.set_values(c, ("msq",), "common.msq", Motion_Seq_Select=select)
            for i, s in enumerate(settings):
                if s:
                    fx.set_values(c, ("scenes", i, "s1"), "common.scene1", _={"Scene Motion Seq Memorize Switch": 1, "Scene Motion Seq Master Switch": s[1]})
                    fx.set_values(c, ("scenes", i, "s2"), "common.scene2", Scene_Motion_Seq_Select=s[0])
            for i, offset in fx_scenes:
                fx.set_values(c, ("scenes", i, "s1"), "common.scene1", _={"Scene Arp/MS FX Memorize Switch": 1})
                fx.set_values(c, ("scenes", i, "s2"), "common.scene2", _={"Motion Seq Amplitude Performance Offset": 128 + offset})
        return common

    def part(self, **more):
        p = moved(steps=(0, 127))
        by_place(p["lanes"][0], ("seq", 1), "part.laneseq", sequence((127, 64, 0), grid=5, **more))
        return p

    def test_a_scene_holds_the_other_sequence_and_the_switch(self):
        _, doc, _, _ = convert(self.part(), common=self.scenes((0, 1), (1, 1), (1, 0)))
        (lane,) = lanes(doc)
        switch = control(doc, "Motion")["id"]
        held = [{v["param"]: v["value"] for v in s["values"] if v["node"] == lane} for s in doc["scenes"][:3]]
        self.assertTrue(all("parameters" in s["scope"] for s in doc["scenes"][:3]))
        self.assertEqual([[c["value"] for c in s["controls"] if c["control"] == switch] for s in doc["scenes"][:3]], [[1.0], [1.0], [0.0]])
        self.assertEqual((held[0][motion.LENGTH], held[1][motion.LENGTH]), (2, 3))
        self.assertEqual([held[1][motion.VALUES + i] for i in range(2)], [1.0, 64 / 127])
        self.assertEqual((held[0][motion.GRID], held[1][motion.GRID]), (2, 4))
        self.assertEqual(held[1], held[2])
        self.assertEqual({frozenset(h) for h in held}, {frozenset(held[0])})  # every scene sets what any of them moves
        self.assertNotIn(motion.SWITCH, held[0])

    def test_the_selected_sequence_is_the_nodes_own(self):
        _, doc, states, _ = convert(self.part(), common=self.scenes(select=1))
        v = params(states[lanes(doc)[0]])[0]
        self.assertEqual((v[motion.LENGTH], v[motion.VALUES], v[motion.GRID]), (3, 1.0, 4))
        self.assertEqual(doc["scenes"], [])

    def test_a_curve_only_a_scene_plays_is_in_the_state(self):
        rep, doc, states, _ = convert(self.part(curve_a=FALLING), common=self.scenes((0, 1), (1, 1)))
        v, a, _ = params(states[lanes(doc)[0]])
        self.assertEqual((v[motion.CURVE_A], round(a[0], 3)), (motion.HOLD, 1.0))
        self.assertEqual([x["value"] for s in doc["scenes"][:2] for x in s["values"] if x["param"] == motion.CURVE_A], [motion.HOLD, motion.CUSTOM])
        self.assertEqual(notes(rep.parts[0]["items"], "approximated"), [])

    def test_two_curves_do_not_fit_and_the_second_is_reported(self):
        p = moved(steps=(0, 127), curve_a=FALLING)
        by_place(p["lanes"][0], ("seq", 1), "part.laneseq", sequence((127, 0), curve_a=(0, 3, 4, 0)))
        self.assertNotIn(controls.curve_points((0, 3, 4, 0)), (None, controls.curve_points(FALLING)))
        rep, doc, _, _ = convert(p, common=self.scenes((0, 1), (1, 1)))
        self.assertEqual([x["value"] for x in doc["scenes"][1]["values"] if x["param"] == motion.CURVE_A], [motion.RAMP])
        self.assertEqual([k for k, _ in notes(rep.parts[0]["items"], "approximated")], ["Step Curve A"])

    def test_the_fx_memory_moves_the_amplitude_alone(self):
        _, doc, _, _ = convert(moved(amplitude=100), common=self.scenes(fx_scenes=((0, 0), (1, -40))))
        (lane,) = lanes(doc)
        held = [[(v["param"], round(v["value"] * 127, 6)) for v in s["values"] if v["node"] == lane] for s in doc["scenes"][:2]]
        self.assertEqual(held, [[(motion.AMPLITUDE, 100)], [(motion.AMPLITUDE, 60)]])
        self.assertEqual([s["controls"] for s in doc["scenes"][:2]], [[], []])


class CommonLanes(unittest.TestCase):
    def common(self, part_switch=1, **lane):
        def change(c):
            fx.set_values(c, ("c1",), "common.c1", _={"A/D Part Motion Seq Part Switch": part_switch, "Reverb Switch": 1})
            set_lane(c, 1, "common", **lane)
            fx.set_values(c, ("ctrlbox", 0), "common.ctrlbox", _={"Controller Set Switch": 1, "Controller Set Source": 18,
                                                                  "Controller Set Destination": 359, "Controller Set Ratio": 128 + 32})
        return change

    def test_a_common_lane_is_in_no_part_and_hears_the_notes(self):
        _, doc, states, sounds = convert(fx.part(2), common=self.common(steps=(127, 0, 64)))
        (lane,) = lanes(doc)
        self.assertFalse([p for p in doc["parts"] if lane in p["chain"]])
        (w,) = [w for w in doc["wires"] if lane in (w["from"], w["to"])]
        self.assertEqual((w["kind"], w["from"], w["to"], w["owner"], "part" in w), ("notes", "input", lane, "user", False))
        c = control(doc, "Common Motion Lane 1")
        self.assertEqual((c["part"], c["value"], c["source"]), (0, 0.0, {"node": lane, "lane": 0}))
        self.assertTrue(c["targets"])
        self.assertEqual(params(states[lane])[0][motion.LENGTH], 3)
        self.assertEqual(targets(control(doc, "Motion")), [(lane, motion.SWITCH)])
        self.assertEqual(lanes(sounds[0][0]), [])

    def test_its_part_switch_off_stops_it_for_good(self):
        rep, doc, _, _ = convert(fx.part(2), common=self.common(part_switch=0))
        self.assertEqual((lanes(doc), names(doc)), ([], []))
        self.assertEqual(notes(rep.items, "dropped", "common.ctrlbox[1]"), [])

    def test_bipolar_common_lane_control_starts_at_center_and_unipolar_at_zero(self):
        for polarity, want in ((0, 0.0), (1, 0.5)):
            with self.subTest(polarity=polarity):
                _, doc, states, _ = convert(fx.part(2), common=self.common(polarity=polarity))
                (lane,) = lanes(doc)
                self.assertEqual(params(states[lane])[0][motion.POLARITY], polarity)
                self.assertEqual(control(doc, "Common Motion Lane 1")["value"], want)


class SuperKnob(unittest.TestCase):
    def convert(self, on=1, knob=300, scenes=()):
        p = fx.part(2)
        box(p, 0, 8, CUTOFF[2], 32)

        def common(c):
            fx.set_values(c, ("c1",), "common.c1", _={"Super Knob Motion Seq Switch": on, "Assignable Knob1 Link Switch": 1})
            fx.set_values(c, ("superknob",), "common.superknob", Super_Knob_Value=knob)
            fx.set_values(c, ("ctrlbox", 0), "common.ctrlbox", _={"Controller Set Switch": 1, "Controller Set Source": 8,
                                                                  "Controller Set Destination": controls.PART_KNOB_FIRST})
            by_place(c, ("sklane",), "common.sklane", {0: 1})
            by_place(c, ("skseq", 0), "common.skseq", sequence((0, 127, 30)))
        return convert(p, common=common)

    def test_the_sequence_is_the_source_of_the_super_knob(self):
        _, doc, states, _ = self.convert()
        (lane,) = lanes(doc)
        sk = control(doc, "Super Knob")
        self.assertEqual((sk["part"], sk["source"], round(sk["value"] * 1023)), (0, {"node": lane, "lane": 0}, 300))
        self.assertEqual([t["kind"] for t in sk["targets"]], ["control"])
        self.assertEqual(params(states[lane])[0][motion.VALUES + 1], 1.0)
        self.assertEqual([w["from"] for w in doc["wires"] if w["to"] == lane], ["input"])
        self.assertEqual(next(c["name"] for c in doc["controls"] if c["part"] == 0), "Super Knob")  # a device's first knob

    def test_off_the_knob_is_a_hands_alone(self):
        _, doc, _, _ = self.convert(on=0)
        self.assertEqual((lanes(doc), "source" in control(doc, "Super Knob")), ([], False))


class Follower(unittest.TestCase):
    def followed(self, engine, follow, *others, versions=(), common=None, **p2):
        p = moved(engine, src=follow, name="Moved")
        fx.set_values(p, ("p2",), "part.p2", _={k.replace("_", " "): v for k, v in p2.items()})
        return convert(p, *others, versions=versions, common=common)

    def test_its_own_part_on_every_engine(self):
        for engine, plugin in PLUGIN.items():
            with self.subTest(plugin):
                rep, doc, states, sounds = self.followed(engine, 22)
                sound, follower = doc["parts"][0]["chain"]
                node = next(n for n in doc["nodes"] if n["key"] == follower)
                self.assertEqual((node["plugin"]["id"], node["plugin"]["version"], len(node["inputs"]), len(node["outputs"])),
                                 (motion.FOLLOWER_ID, "0.1.0", 1, 1))
                self.assertEqual([(w["from"], w["to"]) for w in doc["wires"] if w["kind"] == "audio" and w["part"] == 1], [(sound, follower), (follower, "output")])
                c = control(doc, "Envelope Follower 1")
                self.assertEqual((c["part"], c["source"], c["value"]), (1, {"node": follower, "lane": 0}, 0.0))
                self.assertEqual(targets(c), [(sound, LANE_INPUT[engine])])  # on a motion lane's input that no box uses
                self.assertEqual([i for i in rep.parts[0]["items"] if "ctrlbox" in i["block"]], [])
                sdoc, sstates = sounds[0]
                self.assertEqual(control(sdoc, "Envelope Follower 1")["source"]["node"], sdoc["part"]["chain"][-1])
                self.assertEqual(sstates[sdoc["part"]["chain"][-1]].state, states[follower].state)

    def test_the_vas_own_inputs_from_0_18_4(self):
        for src in (22, 29, 37):
            others = [fx.part(2, f"P{i}") for i in range(2, src - 20)]
            _, doc, _, _ = self.followed(3, src, *others, versions={va.PLUGIN_ID: "0.18.4"})
            self.assertEqual(control(doc, f"Envelope Follower {src - 21}")["targets"][0]["param"], 110 + src - 22)

    def test_the_samplers_own_inputs_from_0_13_9(self):
        for src in (22, 29, 37):
            others = [fx.part(2, f"P{i}") for i in range(2, src - 20)]
            _, doc, _, _ = self.followed(0, src, *others, versions={pcm.PLUGIN_ID: "0.13.9"})
            self.assertEqual(control(doc, f"Envelope Follower {src - 21}")["targets"][0]["param"], 75 + src - 22)

    def test_another_part(self):
        for engine in PLUGIN:
            rep, doc, _, sounds = self.followed(engine, 23, fx.part(2, "Drums"))
            (follower,) = followers(doc)
            self.assertEqual((follower in doc["parts"][0]["chain"], doc["parts"][1]["chain"][-1]), (False, follower))
            c = control(doc, "Envelope Follower 2")
            self.assertEqual((c["part"], c["source"]["node"], targets(c)), (0, follower, [(doc["parts"][0]["chain"][0], LANE_INPUT[engine])]))
            self.assertEqual([followers(s) for s, _ in sounds], [[], []])  # a Sound has no other part
            self.assertNotIn("Envelope Follower 2", names(sounds[0][0]))
            self.assertEqual([k for k, _ in notes(rep.parts[0]["items"], "approximated")], ["Controller Set Source"])

    def test_two_parts_that_follow_one_share_its_follower(self):
        parts = [moved(2, src=24, name="A"), moved(3, src=24, name="B"), fx.part(2, "Drums")]
        _, doc, _, _ = convert(*parts)
        (follower,) = followers(doc)
        self.assertEqual([(c["part"], c["source"]["node"]) for c in doc["controls"]], [(0, follower)] * 2)

    def test_gain_attack_and_release(self):
        _, doc, states, _ = self.followed(2, 22, Envelope_Follower_Gain=72, Envelope_Follower_Attack=0, Envelope_Follower_Release=0, Volume=127)
        v = values(states[followers(doc)[0]])
        level = doc["parts"][0]["level"]
        self.assertAlmostEqual(v[1], (72 - 64) / 2 + effects.math.log10(level) * 20)
        self.assertEqual((v[2], v[3]), (motion.ATTACK_MS[0], effects.COMP_A_RELEASE_MS[0]))
        lower = self.followed(2, 22, Envelope_Follower_Gain=72, Volume=60)
        self.assertLess(values(lower[2][followers(lower[1])[0]])[1], v[1])  # the reference's follower is after the volume

    def test_a_gain_out_of_reach_is_held_and_reported(self):
        rep, doc, states, _ = self.followed(2, 22, Envelope_Follower_Gain=0, Volume=127)
        self.assertEqual(values(states[followers(doc)[0]])[1], -24.0)
        self.assertEqual([k for k, _ in notes(rep.parts[0]["items"], "approximated")], ["Envelope Follower Gain"])

    def test_a_part_that_is_not_there_leaves_the_box_at_rest(self):
        off = fx.part(2, "Off")
        fx.set_values(off, ("p1",), "part.p1", Part_Switch=0)
        for others in ((), (off,)):
            rep, doc, _, _ = self.followed(2, 23, *others)
            self.assertEqual(followers(doc), [])
            self.assertFalse([c for c in doc["controls"] if "source" in c])
            self.assertEqual(notes(rep.parts[0]["items"], "dropped", "part.ctrlbox[1]"), [])

    def test_the_audio_input_is_a_part_of_its_own(self):
        for engine in PLUGIN:
            def common(c):
                fx.set_values(c, ("ad",), "common.ad", _={"A/D Part Envelope Follower Gain": 80, "A/D Part Volume": 127})
            _, doc, states, _ = self.followed(engine, motion.AD_FOLLOWER, common=common)
            (follower,) = followers(doc)
            (ad,) = [p for p in doc["parts"] if p["input"]["kind"] == "audio"]
            self.assertEqual((ad["input"]["kind"], ad["input"]["port"], ad["chain"]), ("audio", 0, [follower]))
            self.assertEqual(doc["audioInputs"], [{"id": 0, "channels": 2, "flags": 0}])
            self.assertEqual([(w["from"], w["to"]) for w in doc["wires"] if follower in (w["from"], w["to"])], [("input", follower), (follower, "output")])
            c = control(doc, "A/D Envelope Follower")
            self.assertEqual((c["part"], c["source"]["node"], targets(c)), (0, follower, [(doc["parts"][0]["chain"][0], LANE_INPUT[engine])]))
            self.assertAlmostEqual(values(states[follower])[1], 8 + 20 * effects.math.log10(ad["level"]))

    def test_no_audio_input_without_it(self):
        _, doc, _, _ = self.followed(2, 22)
        self.assertEqual((doc["audioInputs"], [p for p in doc["parts"] if p["input"]["kind"] == "audio"]), ([], []))

    def test_the_masters_stays_reported(self):
        for engine in PLUGIN:
            rep, doc, _, _ = self.followed(engine, motion.MASTER_FOLLOWER)
            self.assertEqual((followers(doc), names(doc)), ([], []))
            self.assertIn(("Controller Set Source", "the Master's envelope follower: Oscairn has none"), notes(rep.parts[0]["items"], "dropped"))

    def test_an_insertion_effects_parameter(self):
        p = moved(2, dst=2, ratio=16, src=22)
        ins(p, 0, effects.PRESENCE, **{"1": 5, "2": 5, "3": 60})
        _, doc, _, _ = convert(p)
        sound, effect, follower = doc["parts"][0]["chain"]
        self.assertEqual({t["node"] for t in control(doc, "Envelope Follower 1")["targets"]}, {effect})

    def test_the_performances_own_boxes(self):
        def common(c):
            fx.set_values(c, ("c1",), "common.c1", Reverb_Switch=1)
            fx.set_values(c, ("ctrlbox", 0), "common.ctrlbox", _={"Controller Set Switch": 1, "Controller Set Source": 22,
                                                                  "Controller Set Destination": 359, "Controller Set Ratio": 128 + 32})
        _, doc, _, _ = convert(fx.part(2), common=common)
        self.assertEqual(followers(doc), doc["parts"][0]["chain"][-1:])
        self.assertEqual(control(doc, "Envelope Follower 1")["part"], 0)

    def test_the_engine_reads_followers_on_the_lanes_no_box_uses(self):
        p = fx.part(2)
        sources = (18, 22, 23, 24, 25)
        for k, src in enumerate(sources):
            box(p, k, src, CUTOFF[2], 10 + k)
        sound, inputs = motion.engine_part(p, lambda src: fm2.motion_lane_param(src, "0.6.17"))
        self.assertEqual(inputs, {19: 22, 20: 23, 21: 24})
        boxes = [pfm.decode(raw, "part.ctrlbox") for raw in sound["ctrlbox"][:5]]
        self.assertEqual([(b["Controller Set Source"], b["Controller Set Switch"]) for b in boxes], [(18, 1), (19, 1), (20, 1), (21, 1), (25, 0)])
        self.assertEqual([b["Controller Set Ratio"] for b in boxes], [138, 139, 140, 141, 142])
        rep, _, _, _ = convert(p, *(fx.part(2) for _ in range(3)))  # the fifth source finds none left
        self.assertEqual(notes(rep.parts[0]["items"], "dropped", "part.ctrlbox[5]"),
                         [("Controller Set Source", "an envelope follower: this Part or its engine has no input free for it")])


if __name__ == "__main__":
    unittest.main()
