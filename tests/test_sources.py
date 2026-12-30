"""The command line's sources: --from, --content, --esp, --device, --unlocked, the report's command line, flags a source refuses,
a stub source (what a second source takes), and the per-source pages against the code."""
import argparse
import contextlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

from perfconv import cli, oscairn, performance, pfm, sourcedocs, sources
from perfconv.oscairn import _platform as real_platform
from perfconv.sources import Prepared, Source, yamaha
from tests import fixtures as fx
from tests.test_published import REPOSITORY, ROOT_KEY, declared

DOCS_ROOT = os.path.join(os.path.dirname(__file__), "..", "docs")
DOCS = os.path.join(DOCS_ROOT, "sources")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = os.path.join(self.tmp.name, "src")
        os.makedirs(self.src)
        fx.stand_in_engines(self)
        for p in (mock.patch("perfconv.clapinfo.descriptors", declared), mock.patch("perfconv.oscairn._platform", lambda: "macos-arm64"),
                  mock.patch.dict(performance.SUPPORTED, {"org.oscairn.fm": "0.6"})):
            p.start()
            self.addCleanup(p.stop)

    def pfm(self, folder, name="400001-Performance.pfm", title="One"):
        os.makedirs(folder, exist_ok=True)
        perf = fx.performance(fx.part(2, "FM"), name=title)
        fx.set_values(perf["common"], ("variation",), "common.variation", _={"Variation Type": 0x04 * 128})  # a type the test repository holds
        with open(os.path.join(folder, name), "wb") as f:
            f.write(pfm.write(perf))
        return os.path.join(folder, name)

    def run_cli(self, *args, out="out"):
        out = os.path.join(self.tmp.name, out)
        err = io.StringIO()
        self.out = out
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                return cli.main(["convert", *([] if "stub-test" in args else ["--no-arps"]), "--repository", REPOSITORY,
                                 "--repository-key", ROOT_KEY, "--package-cache", os.path.join(self.tmp.name, "cache"), *args, "--out", out])
        finally:
            self.err = err.getvalue()

    def refused(self, *args):
        with self.assertRaises(SystemExit) as e:
            self.run_cli(*args)
        self.assertNotEqual(e.exception.code, 0)
        return self.err + str(e.exception.code)

    def report(self):
        with open(os.path.join(self.out, "report.json")) as f:
            return json.load(f)

    def names(self):
        return sorted(p["name"] for p in self.report()["performances"])


class Content(Base):
    def test_the_old_positional_form_and_both_source_names_give_the_same_archive(self):
        self.pfm(self.src)
        self.assertEqual(self.run_cli(self.src, out="old"), 0)
        archives = []
        for args in (("--from", "yamaha-montage-m", "--content", self.src), ("--from", "yamaha-modx-m", "--content", self.src)):
            self.assertEqual(self.run_cli(*args, out="new"), 0)
            with open(os.path.join(self.out, "Converted Performances.olib"), "rb") as f:
                archives.append(f.read())
            self.assertEqual(self.report()["source"], "yamaha-montage-m")
        with open(os.path.join(self.tmp.name, "old", "Converted Performances.olib"), "rb") as f:
            self.assertEqual(archives, [f.read()] * 2)

    def test_selectors_user_preset_all_files_and_folders(self):
        esp = os.path.join(self.tmp.name, "ESP.component")
        self.pfm(os.path.join(esp, yamaha.CONTENTS, "performance"), title="Preset")
        user = os.path.join(self.tmp.name, "user")
        self.pfm(user, title="Mine")
        other = self.pfm(os.path.join(self.tmp.name, "other"), "400009-Performance.pfm", title="Single")
        with mock.patch.object(yamaha, "USER", user):
            for args, want in ((("--content", "user"), ["Mine"]), ((), ["Mine"]), (("--content", "preset"), ["Preset"]),
                               (("--content", "factory"), ["Preset"]), (("--content", "all"), ["Mine", "Preset"]),
                               (("--content", other, "--content", user), ["Mine", "Single"]), (("--content", os.path.dirname(other)), ["Single"])):
                with self.subTest(args=args):
                    self.assertEqual(self.run_cli("--esp", esp, *args), 0)
                    self.assertEqual(self.names(), want)

    def test_a_file_named_by_several_selectors_is_converted_once(self):
        esp = os.path.join(self.tmp.name, "ESP.component")
        self.pfm(os.path.join(esp, yamaha.CONTENTS, "performance"), title="Preset")
        user = os.path.join(self.tmp.name, "user")
        mine = self.pfm(user, title="Mine")
        with mock.patch.object(yamaha, "USER", user):
            self.assertEqual(self.run_cli("--esp", esp, "--content", "all", "--content", "user", "--content", os.path.relpath(mine)), 0)
        self.assertEqual([p["name"] for p in self.report()["performances"]], ["Preset", "Mine"])
        manifest, _ = oscairn.read_archive(os.path.join(self.out, "Converted Performances.olib"))
        ids = [i["id"] for p in manifest["parts"] if p["kind"] == "library" for i in p["items"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_unsupported_selectors_are_refused(self):
        self.assertIn("not supported yet", self.refused("--content", "favorites"))
        library = os.path.join(self.tmp.name, "x.Y2L")
        open(library, "wb").close()
        self.assertIn(".Y2L", self.refused("--content", library))
        self.assertIn("no such file", self.refused("--content", os.path.join(self.tmp.name, "nothing.pfm")))


class Esp(Base):
    def fake(self, root):
        self.pfm(os.path.join(root, "Mine.component", yamaha.CONTENTS, "performance"), title="Preset")
        return root

    def test_a_folder_holding_the_component_and_the_report_names_it(self):
        esp = self.fake(os.path.join(self.tmp.name, "folder"))
        self.assertEqual(self.run_cli("--esp", esp, "--content", "preset"), 0)
        ref = self.report()["reference"][0]
        self.assertEqual((ref["flag"], len(ref["sha256"])), ("--esp", 64))
        self.assertEqual(self.names(), ["Preset"])
        again = self.report()["reference"][0]["sha256"]
        self.assertEqual(self.run_cli("--esp", esp, "--content", "preset", out="again"), 0)
        self.assertEqual(self.report()["reference"][0]["sha256"], again)  # the same material, the same hash

    def test_an_installer_package_is_unpacked_to_a_temporary_folder_and_removed(self):
        pkg = os.path.join(self.tmp.name, "ESP.pkg")
        with open(pkg, "wb") as f:
            f.write(b"package")
        seen = []

        def expand(path, dest):
            seen.append(dest)
            return self.fake(os.path.join(dest, "pkg"))
        with mock.patch.object(yamaha, "_expand_pkg", expand):
            self.assertEqual(self.run_cli("--esp", pkg, "--content", "preset"), 0)
        ref = self.report()["reference"][0]
        self.assertEqual(ref["sha256"], yamaha._file_hash(pkg))
        self.assertEqual(self.names(), ["Preset"])
        self.assertFalse(os.path.exists(seen[0]))

    def test_a_missing_or_wrong_esp_says_what_is_wanted(self):
        self.assertIn("no such folder or installer package", self.refused("--esp", os.path.join(self.tmp.name, "none")))
        self.assertIn("no ESP found", self.refused("--esp", self.tmp.name))

    def test_preset_without_installed_esp_asks_for_esp_flag(self):
        missing = os.path.join(self.tmp.name, "no-such-esp.component")
        with mock.patch.object(yamaha, "COMPONENT", missing):
            err = self.refused("--content", "preset")
        self.assertIn("--esp is required", err)
        self.assertIn("Expanded Softsynth Plugin", err)


class Devices(Base):
    def test_every_device_asked_for_is_named_and_a_missing_build_is_warned_about(self):
        self.pfm(self.src)
        self.assertEqual(self.run_cli(self.src, "--device", "macos-arm64", "--device", "linux-arm64", "--device", "windows-x86_64"), 0)
        self.assertIn("org.oscairn.fm 0.6.1 has no windows-x86_64 build", self.err)
        self.assertTrue(any("windows-x86_64" in w for w in self.report()["warnings"]))
        _, files = oscairn.read_archive(os.path.join(self.out, "Converted Performances.olib"))
        lock = json.loads(next(v for n, v in files.items() if n.endswith("performance.json")))["lock"]["plugins"]
        self.assertEqual({e["platform"] for e in lock if e["id"] == "org.oscairn.fm"}, {"macos-arm64", "linux-arm64"})

    def test_a_device_limits_the_builds_and_a_profile_is_its_platform(self):
        self.pfm(self.src)
        self.assertEqual(self.run_cli(self.src, "--device", "fantom-07", "--pack-published"), 0)
        manifest, _ = oscairn.read_archive(os.path.join(self.out, "Converted Performances.olib"))
        fm_platforms = [p["platform"] for p in manifest["parts"]
                        if p["kind"] == "build" and any(b["id"] == "org.oscairn.fm" for b in p["builds"])]
        self.assertEqual(fm_platforms, ["linux-arm64"])
        self.assertEqual(self.report()["warnings"], [])

    def test_without_device_the_archive_names_only_this_machine(self):
        self.pfm(self.src)
        with mock.patch("perfconv.oscairn._platform", lambda: "linux-arm64"):
            self.assertEqual(self.run_cli(self.src, "--pack-published"), 0)
        manifest, files = oscairn.read_archive(os.path.join(self.out, "Converted Performances.olib"))
        lock = json.loads(next(v for n, v in files.items() if n.endswith("performance.json")))["lock"]["plugins"]
        fm_platforms = [p["platform"] for p in manifest["parts"]
                        if p["kind"] == "build" and any(b["id"] == "org.oscairn.fm" for b in p["builds"])]
        self.assertEqual(fm_platforms, ["linux-arm64"])
        self.assertEqual({e["platform"] for e in lock if e["id"] == "org.oscairn.fm"}, {"linux-arm64"})
        self.assertEqual(self.report()["warnings"], [])

    def test_device_overrides_this_machine(self):
        self.pfm(self.src)
        self.assertEqual(self.run_cli(self.src, "--device", "linux-arm64", "--pack-published"), 0)
        manifest, _ = oscairn.read_archive(os.path.join(self.out, "Converted Performances.olib"))
        fm_platforms = [p["platform"] for p in manifest["parts"]
                        if p["kind"] == "build" and any(b["id"] == "org.oscairn.fm" for b in p["builds"])]
        self.assertEqual(fm_platforms, ["linux-arm64"])

    def test_a_machine_without_an_oscairn_name_is_refused_without_device(self):
        self.pfm(self.src)
        with mock.patch("perfconv.oscairn._platform", lambda: "freebsd-x86_64"):
            self.assertIn("has no Oscairn name", self.refused(self.src))

    def test_the_running_platform_is_named_from_the_system_and_machine(self):
        for system, machine, name in (("Darwin", "arm64", "macos-arm64"), ("Darwin", "x86_64", "macos-x86_64"),
                                      ("Linux", "aarch64", "linux-arm64"), ("Linux", "x86_64", "linux-x86_64"),
                                      ("Windows", "AMD64", "windows-x86_64"), ("FreeBSD", "amd64", "freebsd-x86_64")):
            with mock.patch("platform.system", lambda system=system: system), mock.patch("platform.machine", lambda machine=machine: machine):
                self.assertEqual(real_platform(), name)

    def test_unknown_devices_and_local_builds_are_refused(self):
        self.pfm(self.src)
        self.assertIn("neither a platform", self.refused(self.src, "--device", "toaster"))
        self.assertIn("--device goes with published plugins", self.refused(self.src, "--device", "linux-arm64", "--plugin-dir", self.tmp.name))


class Output(Base):
    def test_unlocked_writes_the_same_archive_and_only_the_report_says_to_install_it_as_the_user_s_own(self):
        self.pfm(self.src)
        archives = []
        for args in ((), ("--unlocked",)):
            self.assertEqual(self.run_cli(self.src, *args, out="u" + str(len(args))), 0)
            with open(os.path.join(self.out, "Converted Performances.olib"), "rb") as f:
                archives.append(f.read())
            self.assertEqual(self.report()["install"], {"asLibrary": not args})
        self.assertEqual(archives[0], archives[1])

    def test_the_report_records_the_full_command_line(self):
        self.pfm(self.src)
        self.assertEqual(self.run_cli("--from", "yamaha-modx-m", "--content", self.src, "--limit", "1"), 0)
        rep = self.report()
        command = rep["command"]
        self.assertEqual(command[0], "perfconv")
        self.assertEqual(command[1:4], ["convert", "--no-arps", "--repository"])
        self.assertIn("yamaha-modx-m", command)
        self.assertEqual(command[-2:], ["--out", self.out])
        self.assertIn("org.oscairn.fm", rep["plugins"])

    def test_dry_run_prints_summary_and_missing_builds_without_writing(self):
        self.pfm(self.src)
        target_out = os.path.join(self.tmp.name, "dry-out")
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = cli.main(["convert", "--no-arps", "--repository", REPOSITORY, "--repository-key", ROOT_KEY,
                           "--package-cache", os.path.join(self.tmp.name, "cache"),
                           "--from", "yamaha-montage-m", "--content", self.src,
                           "--device", "macos-arm64", "--device", "windows-x86_64",
                           "--dry-run", "--out", target_out])
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(target_out))
        self.assertIn("Performances: 1", out_buf.getvalue())
        self.assertIn("org.oscairn.fm 0.6.1 has no windows-x86_64 build", err_buf.getvalue())

    def test_dry_run_works_without_out_and_real_run_requires_out(self):
        self.pfm(self.src)
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = cli.main(["convert", "--no-arps", "--repository", REPOSITORY, "--repository-key", ROOT_KEY,
                           "--package-cache", os.path.join(self.tmp.name, "cache"),
                           "--from", "yamaha-montage-m", "--content", self.src, "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("Performances: 1", out_buf.getvalue())
        err_missing = io.StringIO()
        with contextlib.redirect_stderr(err_missing), self.assertRaises(SystemExit) as e:
            cli.main(["convert", "--no-arps", "--from", "yamaha-montage-m", "--content", self.src])
        self.assertNotEqual(e.exception.code, 0)
        self.assertIn("--out", err_missing.getvalue())


class Stub(Source):
    name = "stub-test"
    status = "test"
    summary = "A stub source for the tests"
    content = {"all": "its one performance"}
    default_content = "all"
    converts, loses = "one performance", "everything else"

    def add_flags(self, parser):
        parser.add_argument("--stub-title", default="Stub", help="the performance's title")
        parser.add_argument("--stub-ref", metavar="PATH", help="optional reference file for the stub source")
        parser.add_argument("--require-stub-ref", action="store_true", help="require --stub-ref to be given")

    def prepare(self, args, out, staging, targets):
        if args.require_stub_ref and not args.stub_ref:
            raise SystemExit("--stub-ref is required for this run (provide a reference file from the stub instrument)")
        for top in ("Performances", "Sounds"):
            os.makedirs(os.path.join(staging, top), exist_ok=True)
        p = Prepared()
        if args.stub_ref:
            p.reference = [{"flag": "--stub-ref", "product": "Stub Reference", "version": "1.0",
                            "path": args.stub_ref, "sha256": yamaha._file_hash(args.stub_ref)}]
        p.files = [os.path.join(out, "stub.txt")]  # the source's own "file": any bytes the reader takes
        with open(p.files[0], "w") as f:
            f.write(args.stub_title)
        p.convert = lambda data, path, plugins, options: fx.convert(
            pfm.write(fx.performance(fx.part(2, "FM"), name=data.decode())), path, None, plugins, **options)
        return p


class StubSource(Base):
    def setUp(self):
        super().setUp()
        sources.register(Stub())
        self.addCleanup(sources.REGISTRY.pop, "stub-test")

    def test_a_source_needs_only_a_reader_a_mapping_and_its_flags(self):
        self.assertEqual(self.run_cli("--from", "stub-test", "--stub-title", "Mine"), 0)
        self.assertEqual(self.names(), ["Mine"])
        self.assertEqual(self.report()["source"], "stub-test")

    def test_a_stub_source_with_required_reference_refuses_missing_and_hashes_present(self):
        self.assertIn("--stub-ref is required", self.refused("--from", "stub-test", "--require-stub-ref"))
        ref_file = os.path.join(self.tmp.name, "ref.bin")
        with open(ref_file, "wb") as f:
            f.write(b"stub-reference-bytes")
        self.assertEqual(self.run_cli("--from", "stub-test", "--require-stub-ref", "--stub-ref", ref_file), 0)
        ref = self.report()["reference"][0]
        self.assertEqual(ref["flag"], "--stub-ref")
        self.assertEqual(ref["sha256"], yamaha._file_hash(ref_file))

    def test_a_flag_the_source_does_not_accept_is_an_error_naming_the_source(self):
        err = self.refused("--from", "stub-test", "--esp", "/x")
        self.assertIn("--esp is not accepted by --from stub-test", err)
        self.assertIn("yamaha-montage-m", err)
        self.assertIn("--stub-title is not accepted by --from yamaha-montage-m", self.refused("--stub-title", "x"))
        self.assertIn("unrecognized arguments: --nonsense", self.refused("--nonsense"))

    def test_sources_lists_every_one_and_an_unknown_one_is_refused(self):
        for argv in (["sources"], ["--list-sources"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(argv), 0)
            text = out.getvalue()
            for name in ("yamaha-montage-m", "yamaha-modx-m", "yamaha-dx7", "roland-d50",
                         "piano-sfz", "piano-dspreset", "piano-sf2",
                         "ep-sfz", "ep-dspreset", "ep-sf2",
                         "hauptwerk", "hauptwerk-xml", "exs24", "logic-exs",
                         "korg-kmp", "kmp", "korg", "stub-test"):
                self.assertIn(name, text)
        self.assertIn("invalid choice", self.refused("--from", "yamaha-montage"))


class Pages(unittest.TestCase):
    """docs/supported-sources.md and docs/sources/<source>.md match perfconv/sources.json and the CLI parsers."""

    @staticmethod
    def _subparsers():
        ap, _ = cli.build_parser(sources.get(cli.DEFAULT_SOURCE))
        for action in ap._actions:
            if isinstance(action, argparse._SubParsersAction):
                return action.choices
        return {}

    def test_supported_sources_master_doc_matches_catalog(self):
        with open(os.path.join(DOCS_ROOT, "supported-sources.md")) as f:
            page = f.read()
        self.assertEqual(page, sourcedocs.render_supported_sources(sources.catalog()),
                         "run python3 tools/source_docs.py")
        self.assertIn("## All Formats & Sources (by Maker & Format)", page)
        self.assertIn("## Coverage by Target Oscairn Engine", page)
        self.assertIn("## Adding a New Synth / Source", page)

    def test_every_source_has_a_page_that_matches_the_code(self):
        subs = self._subparsers()
        for entry in sources.catalog():
            if entry["status"] == "planned":
                continue
            sid = entry["id"]
            with self.subTest(source=sid):
                page_path = os.path.join(DOCS, sid + ".md")
                self.assertTrue(os.path.isfile(page_path), f"missing docs/sources/{sid}.md; run tools/source_docs.py")
                with open(page_path) as f:
                    page = f.read()
                if sid in sources.REGISTRY:
                    source = sources.REGISTRY[sid]
                    parser = cli.build_parser(source)[1]
                    expected = sourcedocs.render(source, parser, entry=entry)
                else:
                    subcmd = entry["command"].split()[1]
                    parser = subs[subcmd]
                    expected = sourcedocs.render_catalog_source(entry, parser)
                self.assertEqual(page, expected, "run python3 tools/source_docs.py")
                self.assertEqual(sourcedocs.doc_flags(page), sourcedocs.flags_of(parser) - {"--help"})
                if sid == "yamaha-montage-m":
                    self.assertIn("--esp", page)
                elif sid == "roland-zenology":
                    self.assertIn("--zenology-app", page)

    def test_a_page_that_disagrees_is_caught(self):
        source = sources.get("yamaha-montage-m")
        parser = cli.build_parser(source)[1]
        page = sourcedocs.render(source, parser).replace("| `--esp` |", "| `--espresso` |")
        self.assertNotEqual(sourcedocs.doc_flags(page), sourcedocs.flags_of(parser) - {"--help"})

    def test_key_assign_defaults_to_the_source_s(self):
        for name in ("yamaha-montage-m", "yamaha-modx-m"):
            with self.subTest(source=name):
                self.assertEqual(cli.build_parser(sources.get(name))[1].get_default("key_assign"), "source")

    def test_release_flag(self):
        parser = cli.build_parser(sources.get("yamaha-montage-m"))[0]
        self.assertEqual(parser.parse_args(["convert", "--out", "x"]).release, "1")
        self.assertEqual(parser.parse_args(["convert", "--out", "x", "--release", "3"]).release, "3")
        for bad in ("", "3.", "a b"):
            with self.subTest(release=bad), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parser.parse_args(["convert", "--out", "x", "--release", bad])

    def test_help_prints_the_source_s_selectors(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(["convert", "--from", "yamaha-modx-m", "--help"])
        self.assertIn("content selectors", out.getvalue())
        self.assertIn("--esp", out.getvalue())

    def test_sources_json_matches_registered_sources_and_tests(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        entries = {e["id"]: e for e in sources.catalog()}
        for source in {s.name: s for s in sources.REGISTRY.values()}.values():
            if source.status == "test":
                continue
            self.assertIn(source.name, entries, f"{source.name} missing from perfconv/sources.json")
            entry = entries[source.name]
            self.assertEqual(tuple(entry.get("aliases", ())), tuple(source.aliases))
            self.assertEqual(entry["status"], source.status)
            self.assertEqual(entry["summary"], source.summary)
        for entry in entries.values():
            sid = entry["id"]
            self.assertTrue(entry.get("formats"), f"{sid} must declare formats")
            for fmt in entry["formats"]:
                for key in ("extension", "container", "description"):
                    self.assertTrue(fmt.get(key), f"{sid} format missing {key}")
            self.assertTrue(entry.get("contains"), f"{sid} must declare contains")
            self.assertIsInstance(entry["contains"], list)
            conv = entry.get("converts_to")
            self.assertIsInstance(conv, dict, f"{sid} must declare converts_to")
            self.assertTrue(conv.get("plugins"), f"{sid} converts_to must declare plugins")
            for p in conv["plugins"]:
                for key in ("id", "name", "role"):
                    self.assertTrue(p.get(key), f"{sid} converts_to.plugins entry missing {key}")
            self.assertIsInstance(conv.get("models"), list, f"{sid} converts_to.models must be a list")
            self.assertTrue(conv.get("artifacts"), f"{sid} converts_to must declare artifacts")
            self.assertTrue(entry.get("targets"), f"{sid} must declare targets")
            self.assertTrue(entry.get("command"), f"{sid} must declare command")
            self.assertTrue(entry.get("not_carried"), f"{sid} must declare not_carried")
            if entry["status"] in ("supported", "experimental"):
                self.assertTrue(entry.get("tests"), f"{entry['status']} source {sid} must name its tests")
                for test_path in entry["tests"]:
                    self.assertTrue(os.path.isfile(os.path.join(root, test_path)),
                                    f"source {sid} references missing test {test_path}")

    def test_multi_maker_packages_and_compat_aliases(self):
        import perfconv
        from perfconv.sources.piano import dspreset, sf2, sfz
        from perfconv.sources.roland import d50
        from perfconv.sources.yamaha import dx7, pfm as yamaha_pfm
        self.assertIs(perfconv.pfm, yamaha_pfm)
        self.assertIs(perfconv.dx7, dx7)
        self.assertIs(perfconv.d50, d50)
        self.assertIs(perfconv.piano_sfz, sfz)
        self.assertIs(perfconv.piano_dspreset, dspreset)
        self.assertIs(perfconv.piano_sf2, sf2)


if __name__ == "__main__":
    unittest.main()
