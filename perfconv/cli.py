"""performance-converter: convert <inputs> --out <dir>

Inputs are .pfm files, folders of them, or `factory` / `user` for the folders where the
instrument's software installs its factory and user performances on this machine.
"""
import argparse
import glob
import json
import os
import shutil
import sys
import traceback

from . import anx, arp, clapinfo, fm2, fmx, oscairn, pcm, performance, published, report, va
from . import liveset, setlist, userwaves
from .waves import Waves

# Where the instrument's plugin keeps performances (macOS).
FACTORY = "/Library/Audio/Plug-Ins/Components/Expanded Softsynth Plugin for MONTAGE M.component/Contents/Resources/contents/performance"
USER = "/Library/Yamaha/Expanded Softsynth Plugin for MONTAGE M/contents/current/performance"

PLUGIN_FILES = performance.PLUGIN_FILES
CLAP_DIRS = ["~/Library/Audio/Plug-Ins/CLAP", "/Library/Audio/Plug-Ins/CLAP", "~/.clap", "/usr/lib/clap", "/usr/local/lib/clap"]


def inputs(args):
    files = []
    for a in args:
        path = {"factory": FACTORY, "user": USER}.get(a, a)
        if os.path.isdir(path):
            files += sorted(glob.glob(os.path.join(path, "*.pfm")))
        elif os.path.isfile(path):
            files.append(path)
        else:
            raise SystemExit(f"no such file or folder: {path}")
    return files


def find_plugins(extra):
    found = {}
    for d in [*extra, *CLAP_DIRS]:
        d = os.path.abspath(os.path.expanduser(d))  # a path hint must not depend on the working folder
        for pid, f in PLUGIN_FILES.items():
            if pid not in found and os.path.exists(os.path.join(d, f)):
                found[pid] = os.path.join(d, f)
    return found


def plugin_versions(found, overrides=()):
    """({plugin ID: version}, {plugin ID: hosts its own sound contexts}, {plugin ID: its audio
    outputs}): what each found build declares (a build that does not declare the ID it was found
    for is dropped from `found`), then `ID=VERSION` overrides."""
    versions, contexts, outputs, read = {}, {}, {}, {}
    for pid, build in list(found.items()):
        if build not in read:
            read[build] = clapinfo.descriptors(build)
        declared = read[build]
        if declared is None:
            continue  # not loadable here: the override or the default version
        if pid not in declared:
            print(f"{build} does not declare {pid}; not used for it", file=sys.stderr)
            del found[pid]
            continue
        versions[pid], contexts[pid] = declared[pid]["version"], declared[pid]["contexts"]
        if declared[pid].get("outputs") is not None:
            outputs[pid] = declared[pid]["outputs"]
    versions.update(pins(overrides))
    return versions, contexts, outputs


def pins(overrides):
    """{plugin ID: version} from `ID=VERSION` arguments."""
    out = {}
    for o in overrides:
        pid, sep, version = o.partition("=")
        if not sep or not pid or not version:
            raise SystemExit(f"--plugin-version wants ID=VERSION, not {o!r}")
        out[pid] = version
    return out


LOCAL_WARNING = ("warning: --plugin-dir/--pack-plugins: this library uses local, self-signed plugin builds and is for "
                 "testing only. A library of real sounds names the published, signed packages (--published, the "
                 "default) or carries them (--pack-published).")


def main(argv=None):
    try:
        return _main(argv)
    except published.Unavailable as e:  # never a silent fallback to local builds
        raise SystemExit(f"performance-converter: {e}")


def _main(argv=None):
    ap = argparse.ArgumentParser(prog="performance-converter", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("convert", help="convert performances")
    c.add_argument("inputs", nargs="+", help=".pfm files, folders, `factory` or `user`")
    c.add_argument("--out", required=True, help="output folder (created; never inside this repository)")
    c.add_argument("--name", default="Converted Performances", help="the library's name")
    c.add_argument("--waves", help="preset wave provider: a folder with one SFZ per waveform (see perfconv/waves.py)")
    c.add_argument("--user-waves", help="user wave provider, the same layout")
    c.add_argument("--wave-index", action="append", default=[], help="a wave index JSON (any Wave Select, libraries included)")
    c.add_argument("--user-content", nargs="?", const=userwaves.DEFAULT_ROOT, metavar="DIR",
                   help="read user and library waveforms from the instrument plugin's content folder "
                        "(default folder if none given) into DIR/userwaves")
    c.add_argument("--published", action="store_true",
                   help="(the default) name each plugin's published, signed release from the package repository by "
                        "ID and version: the newest the converter supports, or the one --plugin-version pins")
    c.add_argument("--pack-published", action="store_true",
                   help="as --published, and carry every platform's published, signed build in the archive")
    c.add_argument("--no-carry", action="append", default=[], metavar="PACKAGE",
                   help="with --pack-published: leave this package's builds out of the archive and name its plugins as "
                        "--published does, for the device to take from its repository (repeatable)")
    c.add_argument("--repository", default=published.OFFICIAL, metavar="ADDRESS",
                   help="the package repository, in RFC 0031's form with releases in pieces: an https:// address or a "
                        "folder of the same layout (default: Oscairn's official one)")
    c.add_argument("--repository-key", default=published.OFFICIAL_ROOT_KEY, metavar="HEX",
                   help="the repository's root key, trusted (default: the official repository's)")
    c.add_argument("--package-cache", default="~/.cache/performance-converter", metavar="DIR",
                   help="where package files are kept by their hash")
    c.add_argument("--plugin-dir", action="append", default=[],
                   help="testing only: a folder holding local builds of the engines' .clap files")
    c.add_argument("--plugin-version", action="append", default=[], metavar="ID=VERSION",
                   help="pin a plugin's published version; with local builds, the version of one not here or not loadable")
    c.add_argument("--pin-newest", action="store_true",
                   help="with --published: take every plugin's newest stable published version, whatever its series "
                        "(--plugin-version still pins one), as a re-issue of a library on newer plugins wants")
    c.add_argument("--factory-arps", default=arp.FACTORY, metavar="DIR",
                   help="the instrument plugin's factory arpeggio folder (default: where it installs them)")
    c.add_argument("--user-arps", default=arp.USER, metavar="DIR",
                   help="its user and library arpeggio folder (default: where it keeps them)")
    c.add_argument("--no-arps", action="store_true", help="leave arpeggios out (reported)")
    c.add_argument("--arp-only-when-on", action="store_true",
                   help="leave the arpeggiator out of a part whose arpeggio cannot sound as stored (its Part Arp Switch or the "
                        "Common master switch off in the performance and in every scene); reported per part")
    c.add_argument("--analog-engine", choices=("va", "surge"), default="va",
                   help="what an AN-X Part becomes: Oscairn VA (va, the default), best effort: what the engine does not cover is "
                        "neutralised and listed in the report (va_blocked); or Oscairn Analog (surge)")
    c.add_argument("--va-coverage", metavar="VCBENCH",
                   help="the engine's own coverage report for va: its vcbench, built from the source of the pinned Oscairn VA "
                        "(default: $PERFCONV_VCBENCH, or vcbench on the PATH)")
    c.add_argument("--sample-engine", choices=("pcm", "sfizz"), default="pcm",
                   help="what an AWM2 or drum Part becomes: org.oscairn.sampler (pcm, the default), best effort: what the engine does not "
                        "cover is left out and listed in the report (pcm_blocked), a Part it cannot play is muted (pcm_unplayable); "
                        "or Oscairn Sampler (sfizz)")
    c.add_argument("--key-assign", choices=("single", "source"), default="single",
                   help="the Key Assign of a sample, Oscairn VA or Oscairn FM Part. single (the default): every such Part is "
                        "written as Single, a deliberate difference from the source instrument, which stacks a voice on every "
                        "strike of a sounding key in its Multi mode (the report says so for each Part whose source is Multi). "
                        "source: the source's value is carried, the faithful mapping")
    c.add_argument("--pcm-coverage", metavar="PCBENCH",
                   help="the engine's own coverage report: its pcbench, built from the source of the pinned org.oscairn.sampler "
                        "(default: $PERFCONV_PCBENCH, or pcbench on the PATH)")
    c.add_argument("--fm-engine", choices=("fm", "fm2"), default="fm2",
                   help="what an eight-operator FM Part becomes: Oscairn FM, org.oscairn.fm (fm2, the default): what the engine "
                        "does not play is listed in the report (fm2_blocked); or the retired Octet, org.oscairn.fm-dexed (fm)")
    c.add_argument("--fm2-coverage", metavar="FMBENCH",
                   help="the engine's own coverage report for fm2: its fmbench, built from the source of the pinned org.oscairn.fm "
                        "(default: $PERFCONV_FMBENCH, or fmbench on the PATH)")
    _v1_options(c)
    c.add_argument("--no-effects", action="store_true", help="leave effects out (reported), as for comparisons")
    c.add_argument("--pack-plugins", action="store_true",
                   help="testing only: carry local builds (from --plugin-dir or the standard CLAP folders) in the archive")
    c.add_argument("--pack-samples", action="store_true",
                   help="carry sample Parts' samples in the archive as assets, for a library that plays on any device")
    c.add_argument("--sample-library", metavar="ID",
                   help="make sample Parts' samples assets of a local asset library with this ID, written to "
                        "DIR/sample-library/ for packing as an asset package; the archive does not carry them")
    c.add_argument("--no-archive", action="store_true", help="write the library folder only")
    c.add_argument("--limit", type=int, help="convert at most this many performances")
    c.add_argument("--liveset", action="append", default=[], metavar="FILE",
                   help="also write this Live Set (a liveset/BBPPPP-LiveSet.lst file) as a setlist; every Performance "
                        "its slots point at is converted and included, as a dependency if it is not among the inputs "
                        "(a slot that cannot be found becomes a placeholder). Repeatable")
    c.add_argument("--liveset-performances", default=USER, metavar="DIR", help="user performance folder for --liveset")
    c.add_argument("--liveset-factory", default=FACTORY, metavar="DIR", help="preset performance folder for --liveset")
    c.add_argument("--liveset-include-presets", action="store_true",
                   help="also convert and include the factory presets a Live Set uses (default: those slots become "
                        "placeholders). Factory content: an archive made with this must never be shared")
    pc = sub.add_parser("pcm-coverage", help="count the sample Parts org.oscairn.sampler covers and rank what blocks the rest")
    pc.add_argument("inputs", nargs="+", help=".pfm files, folders, `factory` or `user`, or @FILE: a list of .pfm paths, one a line")
    pc.add_argument("--pcm-coverage", metavar="PCBENCH", help="the engine's pcbench (default: $PERFCONV_PCBENCH, or pcbench on the PATH)")
    pc.add_argument("--waves", help="preset wave provider, as for convert")
    pc.add_argument("--user-waves", help="user wave provider, as for convert")
    pc.add_argument("--wave-index", action="append", default=[], help="a wave index JSON, as for convert")
    pc.add_argument("--package-cache", default="~/.cache/performance-converter", metavar="DIR",
                    help="where packed samples are kept by their source file's hash")
    _v1_options(pc)
    pc.add_argument("--json", metavar="FILE", help="also write the summary and every sample Part's reasons as JSON")
    ls = sub.add_parser("liveset", help="print a Live Set file as JSON")
    ls.add_argument("file", help="a liveset/BBPPPP-LiveSet.lst file")
    ls.add_argument("--performances", default=USER, help="user performance folder (default: the plugin's)")
    ls.add_argument("--factory", default=FACTORY, help="preset performance folder (default: the plugin's)")
    args = ap.parse_args(argv)

    if args.cmd == "liveset":
        with open(args.file, "rb") as f:
            print(json.dumps(liveset.resolve(liveset.parse(f.read()), args.performances, args.factory),
                             indent=1, ensure_ascii=False))
        return 0

    if args.cmd == "pcm-coverage":
        return pcm_coverage(args)

    coverage = None
    if args.analog_engine != "surge":
        tool = va.find_tool(args.va_coverage)
        if not tool:
            raise SystemExit("--analog-engine va (the default) needs the engine's vcbench (--va-coverage, $PERFCONV_VCBENCH or the PATH)")
        coverage = va.Coverage(tool)
    sample_coverage = _pcm_tool(args) if args.sample_engine == "pcm" else None
    packs = _packs(args) if args.sample_engine == "pcm" else None
    fm_coverage = None
    if args.fm_engine == "fm2":
        tool = fm2.find_tool(args.fm2_coverage)
        if not tool:
            raise SystemExit("--fm-engine fm2 (the default) needs the engine's fmbench (--fm2-coverage, $PERFCONV_FMBENCH or the PATH)")
        fm_coverage = fm2.Coverage(tool)
    files = inputs(args.inputs)[:args.limit]
    lives = []  # (resolved Live Set, source file)
    for path in args.liveset:
        with open(path, "rb") as f:
            lives.append((liveset.resolve(liveset.parse(f.read()), args.liveset_performances, args.liveset_factory),
                          os.path.basename(path)))
    have = {os.path.abspath(f) for f in files}  # the inputs; the rest of `known` are dependencies
    known = set(have)
    for ls, _ in lives:  # a setlist's references are dependencies: converted even when not among the inputs
        for page in ls["pages"]:
            for s in page["slots"]:
                ref = s.get("performance")
                if ref and ref["file"] and (ref["bank"] == "user" or args.liveset_include_presets) \
                        and os.path.abspath(ref["file"]) not in known:
                    known.add(os.path.abspath(ref["file"]))
                    files.append(ref["file"])
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    staging = os.path.join(out, "library")
    for top in ("Performances", "Sounds"):
        os.makedirs(os.path.join(staging, top), exist_ok=True)
    indexes = list(args.wave_index)
    if args.user_content:
        index, skipped = userwaves.extract(args.user_content, os.path.join(out, "userwaves"))
        indexes.append(index)
        if skipped:
            print(f"user waveforms: {len(skipped)} compressed keybanks left out (they need a decoder)", file=sys.stderr)
    waves = Waves(args.waves, args.user_waves, indexes)
    if args.no_carry and not args.pack_published:
        ap.error("--no-carry goes with --pack-published")
    if args.pin_newest and (args.plugin_dir or args.pack_plugins):
        ap.error("--pin-newest goes with published plugins, not local builds")
    if args.plugin_dir or args.pack_plugins:
        if args.published or args.pack_published:
            ap.error("--plugin-dir and --pack-plugins (local builds, for testing) go with neither --published nor --pack-published")
        print(LOCAL_WARNING, file=sys.stderr)
        found = find_plugins(args.plugin_dir)
        versions, contexts, outputs = plugin_versions(found, args.plugin_version)
        plugins = performance.Plugins(found, versions, packed=args.pack_plugins, contexts=contexts, outputs=outputs)
    else:
        plugins = published.Plugins(published.Repository(args.repository, args.repository_key, args.package_cache),
                                    pins(args.plugin_version), no_carry=args.no_carry,
                                    newest=args.pin_newest)
    arps = None if args.no_arps else arp.Library(args.factory_arps, args.user_arps)
    reports, items, made, packs_used = [], [], {}, {}  # packs_used: item path -> its Samples/ and Waveforms/ files in order
    for n, f in enumerate(files, 1):
        try:
            with open(f, "rb") as fh:
                data = fh.read()
            rep, (doc, states), sounds, assets = performance.convert(data, f, waves, plugins, os.path.join(out, "sfz"), arps,
                                                                     with_effects=not args.no_effects, arp_only_when_on=args.arp_only_when_on,
                                                                     pack_samples=args.sample_library or args.pack_samples,
                                                                     analog_engine=args.analog_engine, va_coverage=coverage,
                                                                     sample_engine=args.sample_engine, pcm_coverage=sample_coverage,
                                                                     pcm_packs=packs, fm_engine=args.fm_engine,
                                                                     fm2_coverage=fm_coverage, key_assign=args.key_assign)
            for path, blob in assets.items():
                sample = isinstance(blob, str) and not path.startswith((oscairn.SAMPLES, oscairn.WAVEFORMS))
                target = (os.path.join(out, "sample-library", path.removeprefix("Assets/")) if sample and args.sample_library
                          else os.path.join(staging, path))
                if not os.path.exists(target):
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    if sample and args.sample_library:
                        try:
                            os.link(blob, target)  # the library can be large: no second copy where a link will do
                        except OSError:
                            shutil.copyfile(blob, target)
                    elif isinstance(blob, str):
                        shutil.copyfile(blob, target)
                    else:
                        with open(target, "wb") as fh:
                            fh.write(blob)
            group = []
            for sdoc, sstates in sounds:
                sdoc["lock"]["plugins"] = plugins.lock(sdoc["nodes"])
                folder = oscairn.folder_name(sdoc["info"]["name"], sdoc["info"]["id"], ".osound")
                oscairn.write_item(os.path.join(staging, "Sounds", folder), sdoc, sstates, "sound.json")
                group.append(("sound", sdoc["info"]["id"], sdoc["info"]["name"], "Sounds/" + folder))
            doc["lock"]["plugins"] = plugins.lock(doc["nodes"])
            folder = oscairn.folder_name(doc["info"]["name"], doc["info"]["id"], ".oscairn")
            oscairn.write_item(os.path.join(staging, "Performances", folder), doc, states, "performance.json")
            group.append(("performance", doc["info"]["id"], doc["info"]["name"], "Performances/" + folder))
            packs_used["Performances/" + folder] = [p for p in assets if p.startswith((oscairn.SAMPLES, oscairn.WAVEFORMS))]
            items.append(group)
            made[os.path.abspath(f)] = doc["info"]["id"]
        except published.Unavailable:
            raise  # the run stops: a library without its plugins' releases is not made
        except Exception as e:  # one bad file must not stop the run; it is reported
            rep = report.Report(f, os.path.basename(f))
            rep.error = f"{type(e).__name__}: {e}"
            if os.environ.get("PERFCONV_TRACE"):
                traceback.print_exc()
        reports.append(rep)
        if n % 250 == 0:
            print(f"{n}/{len(files)}", file=sys.stderr)

    slot_reports = []
    for ls, source in lives:
        doc, rep = setlist.build(ls, made, have, args.liveset_include_presets, source)
        items.append(setlist.write(staging, doc))
        slot_reports.append({"setlist": doc["info"]["name"], "slots": rep})
    if not args.no_archive:
        lib_id = oscairn.stable_id("library", args.name)
        base = os.path.join(out, oscairn._UNSAFE.sub("_", args.name))
        paths = oscairn.write_archives(base, lib_id, args.name, staging, items,
                                       plugins=plugins.paths if args.pack_plugins else None,
                                       packer=plugins.packer if args.pack_published else None,
                                       repositories=plugins.repositories, packs=packs_used,
                                       dependencies=plugins.dependencies)
        for path in paths:
            print(f"archive: {path}")
        if lives and len(paths) > 1:  # the reader refuses a slot whose Performance is not in the same archive
            print("error: the library was split into several archives; a setlist's Performances must all be in its own",
                  file=sys.stderr)
            return 1
    for p in plugins.packages():
        print(f"package: {p['id']} {p['version']} from {p['repository']} ("
              + ", ".join(f"{x['id']} {x['version']}" for x in p["plugins"]) + ")"
              + "".join(f"; needs asset library {a['id']} {a['version']}" for a in p["assets"]))
    if args.pack_published and any(p["assets"] for p in plugins.packages()):
        print("note: a library archive cannot carry asset libraries; install those named above from the repository",
              file=sys.stderr)
    s = report.summary(reports)
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump({"summary": s, "packages": plugins.packages(), "setlists": slot_reports, "performances": [r.to_json() for r in reports]}, f,
                  indent=1, ensure_ascii=False)
    text = report.summary_text(s)
    for sl in slot_reports:
        by = {}
        for r in sl["slots"]:
            by.setdefault(r["status"], []).append(r)
        text += f"\nSetlist {sl['setlist']!r}: " + ", ".join(f"{len(v)} {k}" for k, v in sorted(by.items()))
        for k in ("dependency", "placeholder"):
            for r in by.get(k, []):
                text += f"\n  {k}: page {r['page']} slot {r['slot']} {r['name']!r}" + (f" ({r['note']})" if k == "placeholder" else "")
    with open(os.path.join(out, "summary.txt"), "w") as f:
        f.write(text + "\n")
    print(text)
    return 1 if s["errors"] else 0


def _v1_options(p):
    p.add_argument("--samplepack", metavar="TOOL", help="samplepack's command-line tool, for the sample engine's packs (default: $PERFCONV_SAMPLEPACK, or "
                   "samplepack on the PATH)")
    p.add_argument("--pcm-verify", action="store_true", help="check every waveform written with samplepack waveform check and show")


def _packs(args):
    tool = args.samplepack or os.environ.get("PERFCONV_SAMPLEPACK") or shutil.which("samplepack")
    if not tool:
        raise SystemExit("the sample engine needs samplepack's tool (--samplepack, $PERFCONV_SAMPLEPACK or the PATH)")
    return pcm.Packs(tool, args.package_cache, args.pcm_verify)


def _pcm_tool(args):
    tool = pcm.find_tool(args.pcm_coverage)
    if not tool:
        raise SystemExit("--sample-engine pcm (the default) and pcm-coverage need the engine's pcbench (--pcm-coverage, $PERFCONV_PCBENCH or the PATH)")
    return pcm.Coverage(tool)


def pcm_coverage(args):
    """Every sample Part of the inputs through the engine's coverage (as `convert --sample-engine auto` decides it), counted."""
    coverage, packs = _pcm_tool(args), _packs(args)
    files, v1 = [], []
    for a in args.inputs:
        files += [x for x in open(a[1:]).read().splitlines() if x] if a.startswith("@") else inputs([a])
    waves = Waves(args.waves, args.user_waves, args.wave_index)
    parts, errors = [], []
    for f in files:
        try:
            with open(f, "rb") as fh:
                rep = performance.convert(fh.read(), f, waves, performance.Plugins(), None, None, with_effects=False,
                                          sample_engine="pcm", pcm_coverage=coverage, pcm_packs=packs)[0]
        except Exception as e:  # reported; the count goes on
            errors.append({"source": f, "error": f"{type(e).__name__}: {e}"})
            continue
        v1 += [p["pcm_v1"] for p in rep.parts if "pcm_v1" in p]
        parts += [{"source": f, "part": p["part"], "name": p["name"], "engine": p["engine"], "blocked": p["pcm_blocked"],
                   "host_missing": p.get("pcm_host_missing", []), "unplayable": p.get("pcm_unplayable")}
                  for p in rep.parts if "pcm_blocked" in p]
    s = report.pcm_summary([frozenset(map(report.pcm_reason, p["blocked"])) for p in parts], [p["host_missing"] for p in parts],
                           [p["unplayable"] for p in parts])
    if args.json:
        with open(args.json, "w") as fh:
            json.dump({"performances": len(files), "errors": errors, "summary": s, "parts": parts}, fh, indent=1, ensure_ascii=False)
    print(f"Performances: {len(files)}  errors: {len(errors)}")
    for e in errors[:20]:
        print(f"  error {e['source']}: {e['error']}")
    print(report.pcm_summary_text(s))
    if v1:
        s1 = report.pcm_v1_summary(v1)
        print(report.pcm_v1_summary_text(s1) + f"\nPacking time: {packs.seconds:.1f} s of samplepack pack (cached records cost none)")
        if args.json:
            with open(args.json) as fh:
                d = json.load(fh)
            d["format1"] = {**s1, "pack_seconds": packs.seconds}
            with open(args.json, "w") as fh:
                json.dump(d, fh, indent=1, ensure_ascii=False)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
