"""performance-converter: convert --from SOURCE --content SELECTOR --out DIR

`perfconv sources` lists the sources; `perfconv convert --from SOURCE --help` documents one (docs/sources/). Every option is a flag.
The old form, `convert INPUT... --out DIR` with `factory`, `user`, .pfm files or folders as positional inputs, still works: the
inputs are --content selectors and the source is yamaha-montage-m.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import traceback

from . import oscairn, published, report, sourcedocs, sources, targets, va
from .sources import ep as ep_source
from .sources import yamaha
from .sources.piano import pianoteq as piano_pianoteq, sfz as piano_sfz  # noqa: F401
from .sources.roland import d50
from .sources.yamaha import dx7, liveset, performance
from .sources.yamaha.waves import Waves
from .targets.oscairn_engines import _pcm_tool, _packs, _v1_options, find_plugins, pins, plugin_versions  # noqa: F401  (find_plugins, pins: public)

DEFAULT_SOURCE = "yamaha-montage-m"
DEFAULT_TARGET = "oscairn"
FACTORY, USER = yamaha.FACTORY, yamaha.USER


def inputs(args):
    """The files for `factory`, `user`, .pfm files and folders of them (the Yamaha source's selectors)."""
    return yamaha.resolve(args)


def main(argv=None):
    try:
        return _main(argv)
    except published.Unavailable as e:  # never a silent fallback to local builds
        raise SystemExit(f"performance-converter: {e}")


def _flags(parser):
    return {o for a in parser._actions for o in a.option_strings if o.startswith("--")}


def _release(text):
    if not oscairn.RELEASE.match(text):
        raise argparse.ArgumentTypeError(f"{text!r}: letters, digits, '.', '_' and '-', 1 to 64, not ending in '.'")
    return text


def build_parser(source, target=None):
    """(the whole parser, its `convert` parser) for one source: the shared flags, the target's and the source's own."""
    target = target or targets.get(DEFAULT_TARGET)
    ap = argparse.ArgumentParser(prog="performance-converter", description=__doc__.splitlines()[0])
    ap.add_argument("--list-sources", action="store_true", help="list supported and planned sources from perfconv/sources.json and exit")
    sub = ap.add_subparsers(dest="cmd", required=False)
    c = sub.add_parser("convert", help="convert performances", formatter_class=argparse.RawDescriptionHelpFormatter)
    c.add_argument("--from", dest="source", choices=sorted(sources.REGISTRY), default=DEFAULT_SOURCE, metavar="SOURCE",
                   help="the source instrument and format, which picks the reader (`perfconv sources` lists them; default: "
                        f"{DEFAULT_SOURCE}, as before this flag)")
    c.add_argument("--content", action="append", default=[], metavar="SELECTOR",
                   help="what to convert, repeatable; this source's selectors are listed below (default: "
                        f"{source.default_content})")
    c.add_argument("inputs", nargs="*", help="the old form of --content: the same selectors, as positional arguments")
    c.add_argument("--out", help="output folder (created; never inside this repository; required unless --dry-run)")
    c.add_argument("--name", default="Converted Performances", help="the library's name")
    c.add_argument("--unlocked", action="store_true",
                   help="the same archive (.olib); only the report's install instructions change: install it as the user's own items "
                        "(library.install with asLibrary false: each item is copied into the user's storage under a new id) instead of "
                        "as a locked library (asLibrary true, the default)")
    c.add_argument("--dry-run", action="store_true",
                   help="print what would convert, be approximated or be lost, and which plugin builds are missing, without writing any files")
    c.add_argument("--no-archive", action="store_true", help="write the library folder only")
    c.add_argument("--release", type=_release, default="1",
                   help="the library's own version (default: 1); raise it at every re-issue, as the engine refuses a "
                        "different library under a version it already has")
    c.add_argument("--limit", type=int, help="convert at most this many performances")
    target.add_flags(c)
    source.add_flags(c)
    c.epilog = sourcedocs.render_help(source, c)
    pc = sub.add_parser("pcm-coverage", help="count the sample Parts org.oscairn.sampler covers and rank what blocks the rest")
    vc = sub.add_parser("va-coverage", help="count the AN-X Parts org.oscairn.va covers and rank what blocks the rest")
    ls = sub.add_parser("liveset", help="print a Live Set file as JSON")
    dx = sub.add_parser("dx7", help="convert a DX7 / Dexed .syx bank or voice into an Oscairn FM Format 4 .olib archive")
    d5 = sub.add_parser("d50", help="convert a Roland D-50 .syx bank or patch into an Oscairn LA Format 4 .olib archive")
    ps = sub.add_parser("piano-sfz", help="convert an SFZ, DecentSampler (.dspreset) or SoundFont 2 (.sf2) acoustic piano into an Oscairn Piano model (.olib)")
    pi = sub.add_parser("piano", help="convert an SFZ, DecentSampler (.dspreset) or SoundFont 2 (.sf2) acoustic piano into an Oscairn Piano model (.olib)")
    ep_p = sub.add_parser("ep", help="convert an SFZ, DecentSampler (.dspreset) or SoundFont 2 (.sf2) electric piano into an Oscairn EP model (.olib)")
    sub.add_parser("sources", help="list the sources (--from values) with their status")
    pc.add_argument("inputs", nargs="+", help=".pfm files, folders, `factory` or `user`, or @FILE: a list of .pfm paths, one a line")
    pc.add_argument("--pcm-coverage", metavar="PCBENCH", help="the engine's pcbench (default: $PERFCONV_PCBENCH, or pcbench on the PATH)")
    pc.add_argument("--waves", help="preset wave provider, as for convert")
    pc.add_argument("--user-waves", help="user wave provider, as for convert")
    pc.add_argument("--wave-index", action="append", default=[], help="a wave index JSON, as for convert")
    pc.add_argument("--package-cache", default="~/.cache/performance-converter", metavar="DIR",
                    help="where packed samples are kept by their source file's hash")
    _v1_options(pc)
    pc.add_argument("--json", metavar="FILE", help="also write the summary and every sample Part's reasons as JSON")
    vc.add_argument("inputs", nargs="+", help=".pfm files, folders, `factory` or `user`, or @FILE: a list of .pfm paths, one a line")
    vc.add_argument("--va-coverage", metavar="VCBENCH", help="the engine's vcbench (default: $PERFCONV_VCBENCH, or vcbench on the PATH)")
    vc.add_argument("--json", metavar="FILE", help="also write the summary and every AN-X Part's reasons as JSON")
    ls.add_argument("file", help="a liveset/BBPPPP-LiveSet.lst file")
    ls.add_argument("--performances", default=yamaha.USER, help="user performance folder (default: the plugin's)")
    ls.add_argument("--factory", default=yamaha.FACTORY, help="preset performance folder (default: the plugin's)")
    dx.add_argument("file", help="DX7 / Dexed .syx file (32-voice VMEM or 1-voice VCED)")
    dx.add_argument("-o", "--out", required=True, help="output Format 4 .olib archive path")
    dx.add_argument("--name", help="library name (default: input filename stem)")
    dx.add_argument("--limit", type=int, help="convert at most this many voices")
    dx.add_argument("--no-checksum", action="store_true", help="ignore SysEx checksum errors")
    dx.add_argument("--mono", action="store_true", help="write voices in monophonic mode (mono_poly=0; default: polyphonic)")
    dx.add_argument("--plugin-version", help=f"org.oscairn.fm version to write (default: {performance.RELEASED['org.oscairn.fm']})")
    d5.add_argument("file", help="Roland D-50 .syx file (single edit-buffer patch or 64-patch bank dump)")
    d5.add_argument("-o", "--out", required=True, help="output Format 4 .olib archive path")
    d5.add_argument("--name", help="library name (default: input filename stem)")
    d5.add_argument("--limit", type=int, help="convert at most this many patches")
    d5.add_argument("--no-checksum", action="store_true", help="ignore SysEx checksum errors")
    d5.add_argument("--plugin-version", help=f"org.oscairn.la version to write (default: {d50.PLUGIN_VERSION})")
    for p in (ps, pi):
        p.add_argument("file", help="the piano's .sfz, .dspreset, or .sf2 file; external samples (WAV or FLAC) are read where named")
        p.add_argument("-o", "--out", required=True, help="output Format 4 .olib archive path")
        p.add_argument("--name", help="the model's and library's name (default: input filename stem)")
        p.add_argument("--pedal", choices=("up", "down"), default="up",
                       help="which recordings to take where the file has a layer for each position of the sustain pedal (CC 64): up (the default), "
                            "with modeled string resonance, or down, whose recordings already hold it")
        p.add_argument("--preset", help="SoundFont 2 (.sf2) preset to convert: 'bank:preset', preset number, or preset name (default: 0:0 or first melodic preset)")
        p.add_argument("--package-cache", default="~/.cache/performance-converter", metavar="DIR",
                       help="where packed samples are kept by their source file's hash")
        _v1_options(p)
    ep_p.add_argument("file", help="the electric piano's .sfz, .dspreset, or .sf2 file; external samples (WAV or FLAC) are read where named")
    ep_p.add_argument("-o", "--out", required=True, help="output Format 4 .olib archive path")
    ep_p.add_argument("--name", help="the model's and library's name (default: input filename stem)")
    ep_p.add_argument("--kind", choices=("tine", "reed", "clavinet"), default="tine",
                      help="the electric piano type this model fits: tine (default), reed, or clavinet")
    ep_p.add_argument("--mode", choices=("sampled", "hybrid"), default="sampled",
                      help="source mode: sampled (default; recordings through preamp/cabinet/tremolo/damper) or hybrid (layers recordings with physical modes)")
    ep_p.add_argument("--preset", help="SoundFont 2 (.sf2) preset to convert: 'bank:preset', preset number, or preset name (default: 0:0 or first melodic preset)")
    ep_p.add_argument("--package-cache", default="~/.cache/performance-converter", metavar="DIR",
                      help="where packed samples are kept by their source file's hash")
    _v1_options(ep_p)
    return ap, c


def _unknown_flag(ap, source, extras):
    others = {}
    for n, other in sources.REGISTRY.items():
        if other is not source:
            for f in _flags(build_parser(other)[1]) - _flags(build_parser(source)[1]):
                others.setdefault(f, []).append(other.name)
    for e in extras:
        flag = e.split("=")[0]
        if flag in others:
            ap.error(f"{flag} is not accepted by --from {source.name} (it belongs to {', '.join(sorted(set(others[flag])))})")
    ap.error("unrecognized arguments: " + " ".join(extras))


def _main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    pre = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    pre.add_argument("--from", dest="source")
    chosen = pre.parse_known_args(argv)[0].source or DEFAULT_SOURCE
    source = sources.REGISTRY.get(chosen) or sources.get(DEFAULT_SOURCE)  # an unknown name is refused by the parser
    target = targets.get(DEFAULT_TARGET)
    ap, c = build_parser(source, target)
    args, extras = ap.parse_known_args(argv)
    if extras:
        _unknown_flag(ap, source, extras)
    if args.list_sources or args.cmd == "sources":
        print(sources.listing())
        return 0

    if not args.cmd:
        ap.error("the following arguments are required: cmd")

    if args.cmd == "liveset":
        with open(args.file, "rb") as f:
            print(json.dumps(liveset.resolve(liveset.parse(f.read()), args.performances, args.factory),
                             indent=1, ensure_ascii=False))
        return 0

    if args.cmd == "dx7":
        res = _convert_syx(dx7, args)
        print(f"archive: {res['archive']} ({res['voices']} voices -> {res['sounds']} sounds, {res['performances']} performances)")
        return 0

    if args.cmd == "d50":
        res = _convert_syx(d50, args)
        print(f"archive: {res['archive']} ({res['patches']} patches -> {res['sounds']} sounds, {res['performances']} performances)")
        return 0

    if args.cmd in ("piano", "piano-sfz"):
        return _convert_piano(args)

    if args.cmd == "ep":
        return _convert_ep(args)

    if args.cmd == "pcm-coverage":
        return pcm_coverage(args)

    if args.cmd == "va-coverage":
        return va_coverage(args)

    target.check(args, c)
    if not args.dry_run and not args.out:
        c.error("the following arguments are required: --out")
    options = target.options(args) if getattr(source, "needs_target_tools", True) else {}
    args.content = [*args.content, *args.inputs]
    tmp_dry = tempfile.TemporaryDirectory(prefix="perfconv-dry-run-") if args.dry_run else None
    try:
        out = tmp_dry.name if tmp_dry else os.path.abspath(args.out)
        staging = os.path.join(out, "library")
        prep = source.prepare(args, out, staging, target)
        try:
            return _convert(args, prep, target, options, out, staging, ["perfconv", *argv], source)
        finally:
            prep.close()
    finally:
        if tmp_dry is not None:
            tmp_dry.cleanup()


def _convert_syx(module, args):
    extra = {"mono": True} if getattr(args, "mono", False) else {}
    try:
        return module.convert_syx(args.file, args.out, name=args.name, limit=args.limit,
                                  verify_checksum=not args.no_checksum, plugin_version=args.plugin_version, **extra)
    except (OSError, ValueError) as e:  # a file that cannot be read or written, or is not such a dump
        if os.environ.get("PERFCONV_TRACE"):
            traceback.print_exc()
        raise SystemExit(f"performance-converter: cannot convert {args.file}: {e}")


def _convert_piano(args):
    packs = _packs(args)
    try:
        res = piano_sfz.convert_piano(args.file, args.out, packs, name=args.name, pedal=args.pedal, preset=args.preset)
    except (OSError, ValueError) as e:  # a file that cannot be read or written, or no piano Oscairn Piano can play
        if os.environ.get("PERFCONV_TRACE"):
            traceback.print_exc()
        raise SystemExit(f"performance-converter: cannot convert {args.file}: {e}")
    print(f"archive: {res['archive']} ({res['model']['source']} piano, {res['regions']} regions, {res['samples']} samples, "
          f"{res['sample_bytes'] / (1 << 20):.1f} MiB decoded)")
    for title, counts in (("left out", res["left_out"]), ("opcode not converted", res["ignored"])):
        for what, n in sorted(counts.items()):
            print(f"{title}: {what} ({n} regions)")
    return 0


def _convert_ep(args):
    packs = _packs(args)
    try:
        res = ep_source.convert_ep(args.file, args.out, packs, name=args.name, kind=args.kind, mode=args.mode, preset=args.preset)
    except (OSError, ValueError) as e:
        if os.environ.get("PERFCONV_TRACE"):
            traceback.print_exc()
        raise SystemExit(f"performance-converter: cannot convert {args.file}: {e}")
    print(f"archive: {res['archive']} ({res['model']['source']} {args.kind} EP, {res['regions']} regions, {res['samples']} samples, "
          f"{res['sample_bytes'] / (1 << 20):.1f} MiB decoded)")
    for title, counts in (("left out", res["left_out"]), ("opcode not converted", res["ignored"])):
        for what, n in sorted(counts.items()):
            print(f"{title}: {what} ({n} regions)")
    return 0


def _remove_stale(staging, items):
    """Removes the Performances, Sounds and setlists an earlier run left in the library folder. Sample files stay: they are named by
    their content, and a later run uses them again."""
    written = {path for group in items for _, _, _, path in group}
    for top, suffix in (("Performances", ".oscairn"), ("Sounds", ".osound"), ("Setlists", ".osetlist")):
        folder = os.path.join(staging, top)
        for name in os.listdir(folder) if os.path.isdir(folder) else ():
            if name.endswith(suffix) and f"{top}/{name}" not in written:
                shutil.rmtree(os.path.join(folder, name), ignore_errors=True)


def _convert(args, prep, tgt, options, out, staging, command, source):
    files = prep.files
    plugins = tgt.plugins(args)
    reports, items, made, packs_used, used_plugins = [], [], {}, {}, {}  # packs_used: item path -> its Samples/ and Waveforms/ files in order
    for n, f in enumerate(files, 1):
        try:
            with open(f, "rb") as fh:
                data = fh.read()
            rep, (doc, states), sounds, assets = prep.convert(data, f, plugins, options)
            for node in doc["nodes"]:
                used_plugins[node["plugin"]["id"]] = node["plugin"]["version"]
            for sdoc, _ in sounds:
                for node in sdoc["nodes"]:
                    used_plugins[node["plugin"]["id"]] = node["plugin"]["version"]
            if args.dry_run:
                for sdoc, _ in sounds:
                    plugins.lock(sdoc["nodes"])
                plugins.lock(doc["nodes"])
                made[os.path.abspath(f)] = doc["info"]["id"]
            else:
                for path, blob in assets.items():
                    target = os.path.join(staging, path)
                    if not os.path.exists(target):
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        if isinstance(blob, str):
                            shutil.copyfile(blob, target)
                        else:
                            with open(target, "wb") as fh:
                                fh.write(blob)
                group = []
                for path, blob in assets.items():
                    if path.startswith("Items/") and path.endswith(("/model.json", "/voicing.json")):
                        parts_p = path.split("/")
                        if len(parts_p) == 4:
                            item_kind, item_folder = parts_p[1], parts_p[2]
                            mdoc = json.loads(blob.decode("utf-8") if isinstance(blob, bytes) else open(blob, encoding="utf-8").read())
                            minfo = mdoc.get("info", {})
                            group.append((item_kind, minfo.get("id", item_folder), minfo.get("name", item_folder),
                                          f"Items/{item_kind}/{item_folder}"))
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

    more, slot_reports = ([], []) if args.dry_run else prep.finish(staging, made)
    items += more
    if not args.dry_run:
        _remove_stale(staging, items)
    split = []  # the error, when a setlist's library did not fit one archive
    if not args.dry_run and not args.no_archive:
        lib_id = oscairn.stable_id("library", args.name)
        base = os.path.join(out, oscairn._UNSAFE.sub("_", args.name))
        paths = oscairn.write_archives(base, lib_id, args.name, staging, items,
                                       plugins=plugins.paths if args.pack_plugins else None,
                                       packer=plugins.packer if args.pack_published else None,
                                       repositories=plugins.repositories, packs=packs_used,
                                       dependencies=plugins.dependencies, release=args.release)
        for path in paths:
            print(f"archive: {path}")
        if more and len(paths) > 1:  # the reader refuses a slot whose Performance is not in the same archive
            split = ["the library was split into several archives; a setlist's Performances must all be in its own"]
            print(f"error: {split[0]}", file=sys.stderr)
    for p in plugins.packages():
        print(f"package: {p['id']} {p['version']} from {p['repository']} ("
              + ", ".join(f"{x['id']} {x['version']}" for x in p["plugins"]) + ")"
              + "".join(f"; needs asset library {a['id']} {a['version']}" for a in p["assets"]))
    if args.pack_published and any(p["assets"] for p in plugins.packages()):
        print("note: a library archive cannot carry asset libraries; install those named above from the repository",
              file=sys.stderr)
    s = report.summary(reports)
    warnings = [*prep.warnings, *getattr(plugins, "warnings", []), *split]
    text = report.summary_text(s)
    for sl in slot_reports:
        by = {}
        for r in sl["slots"]:
            by.setdefault(r["status"], []).append(r)
        text += f"\nSetlist {sl['setlist']!r}: " + ", ".join(f"{len(v)} {k}" for k, v in sorted(by.items()))
        for k in ("dependency", "placeholder"):
            for r in by.get(k, []):
                text += f"\n  {k}: page {r['page']} slot {r['slot']} {r['name']!r}" + (f" ({r['note']})" if k == "placeholder" else "")
    if not args.dry_run:
        with open(os.path.join(out, "report.json"), "w") as f:
            json.dump({"command": command, "source": source.name, "reference": prep.reference, "devices": args.device or None,
                       "install": {"asLibrary": not args.unlocked},
                       "plugins": dict(sorted(used_plugins.items())),
                       "warnings": warnings,
                       "summary": s, "packages": plugins.packages(), "setlists": slot_reports, "performances": [r.to_json() for r in reports]}, f,
                      indent=1, ensure_ascii=False)
        with open(os.path.join(out, "summary.txt"), "w") as f:
            f.write(text + "\n")
    print(text)
    return 1 if s["errors"] or split else 0


def _uncounted(*_):
    """The coverage of an engine whose Parts a coverage count leaves out: its tool is not asked."""
    return []


def pcm_coverage(args):
    """Every sample Part of the inputs through the engine's coverage (as `convert` decides it), counted."""
    coverage, packs = _pcm_tool(args), _packs(args)
    files, v1 = [], []
    for a in args.inputs:
        files += [x for x in open(a[1:]).read().splitlines() if x] if a.startswith("@") else inputs([a])
    waves = Waves(args.waves, args.user_waves, args.wave_index)
    parts, errors = [], []
    for f in files:
        try:
            with open(f, "rb") as fh:
                rep = performance.convert(fh.read(), f, waves, performance.Plugins(), with_effects=False,
                                          va_coverage=_uncounted, pcm_coverage=coverage, pcm_packs=packs, fm2_coverage=_uncounted)[0]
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


def va_coverage(args):
    """Every AN-X Part of the inputs through the engine's coverage (as `convert` decides it), counted."""
    tool = va.find_tool(args.va_coverage)
    if not tool:
        raise SystemExit("va-coverage needs the engine's vcbench (--va-coverage, $PERFCONV_VCBENCH or the PATH)")
    coverage = va.Coverage(tool)
    files = []
    for a in args.inputs:
        files += [x for x in open(a[1:]).read().splitlines() if x] if a.startswith("@") else inputs([a])
    waves = Waves(None, None, [])
    parts, errors = [], []
    for f in files:
        try:
            with open(f, "rb") as fh:
                rep = performance.convert(fh.read(), f, waves, performance.Plugins(), with_effects=False,
                                          va_coverage=coverage, pcm_coverage=_uncounted, fm2_coverage=_uncounted)[0]
        except Exception as e:
            errors.append({"source": f, "error": f"{type(e).__name__}: {e}"})
            continue
        parts += [{"source": f, "part": p["part"], "name": p["name"], "engine": p["engine"], "blocked": p["va_blocked"]}
                  for p in rep.parts if "va_blocked" in p]
    s = report.va_summary([frozenset(map(report.va_reason, p["blocked"])) for p in parts])
    if args.json:
        with open(args.json, "w") as fh:
            json.dump({"performances": len(files), "errors": errors, "summary": s, "parts": parts}, fh, indent=1, ensure_ascii=False)
    print(f"Performances: {len(files)}  errors: {len(errors)}")
    for e in errors[:20]:
        print(f"  error {e['source']}: {e['error']}")
    print(report.va_summary_text(s))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
