"""Apple Logic / GarageBand EXS24 (``.exs``) -> Oscairn Sampler / Piano / EP source."""
import os
import shutil

from .. import Prepared, Source, register
from ... import oscairn, report
from . import parser

TARGETS = ("sampler", "piano", "ep")
EP_KINDS = ("tine", "reed", "clavinet")
EP_MODES = ("sampled", "hybrid")
PEDAL_MODES = ("up", "down")


def resolve(selectors) -> list[str]:
    """Resolve ``--content`` selectors into deduplicated ``.exs`` file paths in order."""
    files = []
    for sel in selectors:
        path = os.path.expanduser(sel)
        if os.path.isdir(path):
            found = []
            for root, dirs, names in os.walk(path):
                dirs.sort()
                for name in sorted(names):
                    if os.path.splitext(name)[1].lower() == ".exs":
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


class Exs24Prepared(Prepared):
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
            inst = parser.parse_exs(data, source_name=path)
            rep = report.Report(path, inst.name)
            part_rep = rep.part(0, inst.name, f"EXS24 ({self.target})")
            part_rep["target"] = {
                "sampler": "org.oscairn.sampler",
                "piano": "org.oscairn.piano",
                "ep": "org.oscairn.ep",
            }[self.target]
            report.add(part_rep, report.CONVERTED, "EXS24", "Zones", f"{len(inst.zones)} zone(s)")
            report.add(part_rep, report.CONVERTED, "EXS24", "Samples", f"{len(inst.samples)} sample(s)")
            doc = {"info": {"id": oscairn.stable_id("exs24", os.path.abspath(path)), "name": inst.name}, "nodes": []}
            return rep, (doc, {}), [], {}
        from . import convert as exs_convert
        return exs_convert.convert_exs(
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


class Exs24Source(Source):
    name = "exs24"
    aliases = ("logic-exs",)
    status = "experimental"
    needs_target_tools = False
    summary = "Apple Logic / GarageBand EXS24 instruments (.exs) to Oscairn Sampler, Piano & EP"
    content = {"PATH": "an .exs instrument file, or a folder of them (repeatable)"}
    default_content = "."
    converts = (
        "Parses Apple Logic / GarageBand EXS24 .exs binary instruments (both little-endian TBOS/JBOS/MBOS "
        "and big-endian SOBT/SOBJ/SOBM chunk headers): Instrument (0x00), Zone (0x01: key/velocity ranges, "
        "root note, coarse/fine tune, volume, pan, sample start/end, loop start/end, one-shot), Group (0x02: "
        "volume, pan, polyphony, exclusive class, velocity range, filter offsets), Sample (0x03: safe relative "
        "WAV resolution), and Options/Parameters (0x04: filter type/cutoff/resonance, filter & amp envelopes, "
        "pitch bend, glide). Converts to --target sampler (org.oscairn.sampler 0.15.1 .osound/.oscairn/.owf/.osp), "
        "--target piano (org.oscairn.piano .opiano-model + Sound/Performance), or --target ep (org.oscairn.ep "
        ".oep-model + Sound/Performance) in a Format 4 .olib archive."
    )
    loses = (
        "Release-triggered groups, EXS24 modulation matrix slots, round-robin group select chains, and sample "
        "paths escaping the instrument/--samples folder (.. traversal or symlink escapes) are skipped or refused "
        "and listed in the report."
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
            help="optional folder to search for WAV audio files referenced by the .exs instrument",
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
            raise SystemExit("exs24: no .exs files found (pass --content FILE.exs or a folder)")

        packs = None
        if not args.dry_run:
            tool = args.samplepack or os.environ.get("PERFCONV_SAMPLEPACK") or shutil.which("samplepack")
            if tool:
                from ... import pcm
                packs = pcm.Packs(tool, args.package_cache, args.pcm_verify)

        return Exs24Prepared(
            files,
            dry_run=args.dry_run,
            target=args.target,
            packs=packs,
            samples_dir=os.path.expanduser(args.samples) if args.samples else None,
            pedal=args.pedal,
            ep_kind=args.ep_kind,
            ep_mode=args.ep_mode,
        )


register(Exs24Source())
