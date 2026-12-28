"""Korg Multisample (``.kmp`` + ``.ksf``) -> Oscairn Sampler / Piano / EP source."""
import os
import shutil

from .. import Prepared, Source, register
from ... import oscairn, report
from . import kmp

TARGETS = ("sampler", "piano", "ep")
EP_KINDS = ("tine", "reed", "clavinet")
EP_MODES = ("sampled", "hybrid")
PEDAL_MODES = ("up", "down")


def resolve(selectors) -> list[str]:
    """Resolve ``--content`` selectors into deduplicated ``.kmp`` file paths in order."""
    files = []
    for sel in selectors:
        path = os.path.expanduser(sel)
        if os.path.isdir(path):
            found = []
            for root, dirs, names in os.walk(path):
                dirs.sort()
                for name in sorted(names):
                    if os.path.splitext(name)[1].lower() == ".kmp":
                        found.append(os.path.join(root, name))
            files.extend(found)
        elif os.path.isfile(path):
            files.append(path)
        else:
            raise SystemExit(f"no such file or folder: {sel}")
    seen = {}
    for f in files:
        seen.setdefault(os.path.abspath(f), f)
    return list(seen.values())


class KorgKmpPrepared(Prepared):
    def __init__(
        self,
        files,
        *,
        dry_run: bool = False,
        target: str = "sampler",
        packs=None,
        samples_dir: str | None = None,
        pedal: str = "up",
        ep_kind: str = "tine",
        ep_mode: str = "sampled",
    ):
        self.files = files
        self.dry_run = dry_run
        self.target = target
        self.packs = packs
        self.samples_dir = samples_dir
        self.pedal = pedal
        self.ep_kind = ep_kind
        self.ep_mode = ep_mode

    def convert(self, data, path, plugins, options):
        if self.dry_run:
            ms = kmp.parse_kmp(data, source_name=path)
            root = os.path.dirname(os.path.abspath(path)) if path else None
            kmp_stem = os.path.splitext(os.path.basename(path))[0] if path else ""
            active = [e for e in ms.samples if not e.skipped]
            found = 0
            missing = 0
            refused: list[str] = []
            for entry in active:
                try:
                    resolved = kmp.resolve_ksf_path(
                        root, entry.ksf_filename, kmp_stem=kmp_stem, samples_dir=self.samples_dir,
                    )
                except ValueError as exc:
                    refused.append(str(exc))
                    continue
                if resolved is not None:
                    found += 1
                else:
                    missing += 1
            rep = report.Report(path, ms.name)
            part_rep = rep.part(0, ms.name, f"Korg KMP ({self.target})")
            part_rep["target"] = {
                "sampler": "org.oscairn.sampler",
                "piano": "org.oscairn.piano",
                "ep": "org.oscairn.ep",
            }[self.target]
            report.add(part_rep, report.CONVERTED, "Korg KMP", "Zones", f"{len(active)} active zone(s)")
            report.add(part_rep, report.CONVERTED, "Korg KMP", "Samples", f"{found} found, {missing} missing")
            for w in ms.warnings:
                report.add(part_rep, report.APPROXIMATED, "Korg KMP", "Multisample", w)
            for msg in refused:
                report.add(part_rep, report.APPROXIMATED, "Korg KMP", "Sample path", msg)
            doc = {"info": {"id": oscairn.stable_id("korg-kmp", os.path.abspath(path)), "name": ms.name}, "nodes": []}
            return rep, (doc, {}), [], {}
        from . import convert as korg_convert
        return korg_convert.convert_kmp(
            data,
            path,
            plugins,
            target=self.target,
            packs=self.packs,
            samples_dir=self.samples_dir,
            pedal=self.pedal,
            ep_kind=self.ep_kind,
            ep_mode=self.ep_mode,
        )


class KorgKmpSource(Source):
    name = "korg-kmp"
    aliases = ("kmp", "korg")
    status = "experimental"
    needs_target_tools = False
    summary = "Korg Multisample (.kmp + .ksf) to Oscairn Sampler, Piano & EP"
    content = {"PATH": "a .kmp multisample file, or a folder of them (repeatable)"}
    default_content = "."
    converts = (
        "Parses Korg Multisample (.kmp) and Sample (.ksf) binary files used across Trinity, Triton, "
        "M3, OASYS, Kronos, Nautilus, and Pa-series keyboards: MLT1/MSP1 headers (name, sample count, "
        "attributes), KMP1/RLP1 per-sample key zones (top key, original key, level, transpose, tune, "
        ".ksf filename, filter/attack/decay offsets), MNM1/MNO1 extended 24-character names, and .ksf "
        "SMP1/SMD1 headers and 8-bit/16-bit big-endian mono/stereo PCM decoding with safe relative "
        "path resolution. Converts to --target sampler (org.oscairn.sampler 0.15.1 "
        ".osound/.oscairn/.owf/.osp), --target piano (org.oscairn.piano .opiano-model + Sound/Performance), "
        "or --target ep (org.oscairn.ep .oep-model + Sound/Performance) in a Format 4 .olib archive."
    )
    loses = (
        "Compressed KSF audio streams, Korg PCG program/combination synthesis parameters beyond KMP "
        "relative offsets, SKIPPEDSAMPL silent zones, and sample paths escaping the multisample/--samples "
        "folder (.. traversal or symlink escapes) are skipped or refused and listed in the report."
    )

    def add_flags(self, parser_arg):
        parser_arg.add_argument(
            "--target",
            choices=TARGETS,
            default="sampler",
            help="target Oscairn engine: sampler (default), piano (.opiano-model), or ep (.oep-model)",
        )
        parser_arg.add_argument(
            "--samples",
            metavar="DIR",
            default=None,
            help="optional folder to search for .ksf sample files referenced by the .kmp multisample",
        )
        parser_arg.add_argument(
            "--pedal",
            choices=PEDAL_MODES,
            default="up",
            help="sustain pedal layer for --target piano: up (default, hybrid) or down (sampled)",
        )
        parser_arg.add_argument(
            "--ep-kind",
            choices=EP_KINDS,
            default="tine",
            help="electric piano type for --target ep: tine (default), reed, or clavinet",
        )
        parser_arg.add_argument(
            "--ep-mode",
            choices=EP_MODES,
            default="sampled",
            help="source mode for --target ep: sampled (default) or hybrid",
        )

    def prepare(self, args, out, staging, targets):
        selectors = list(args.content) or [self.default_content]
        files = resolve(selectors)[:args.limit]
        if not files:
            raise SystemExit("korg-kmp: no .kmp files found (pass --content FILE.kmp or a folder)")

        packs = None
        if not args.dry_run:
            tool = args.samplepack or os.environ.get("PERFCONV_SAMPLEPACK") or shutil.which("samplepack")
            if tool:
                from ... import pcm
                packs = pcm.Packs(tool, args.package_cache, args.pcm_verify)

        return KorgKmpPrepared(
            files,
            dry_run=args.dry_run,
            target=args.target,
            packs=packs,
            samples_dir=os.path.expanduser(args.samples) if args.samples else None,
            pedal=args.pedal,
            ep_kind=args.ep_kind,
            ep_mode=args.ep_mode,
        )


register(KorgKmpSource())
