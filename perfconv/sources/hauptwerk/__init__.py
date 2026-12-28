"""Hauptwerk (``.Organ_Hauptwerk_xml``) -> ``org.oscairn.classical-organ`` source."""
import os
import shutil

from .. import Prepared, Source, register
from ... import oscairn, report
from . import convert as hw_convert, xml_parser


def resolve(selectors) -> list[str]:
    """Resolve ``--content`` selectors into deduplicated ``.Organ_Hauptwerk_xml`` file paths in order."""
    files = []
    for sel in selectors:
        path = os.path.expanduser(sel)
        if os.path.isdir(path):
            found = []
            for root, dirs, names in os.walk(path):
                dirs.sort()
                for name in sorted(names):
                    if name.lower().endswith(".organ_hauptwerk_xml"):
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


class HauptwerkPrepared(Prepared):
    def __init__(
        self,
        files,
        *,
        dry_run: bool = False,
        packs=None,
        mono: bool = False,
        max_releases: int = 4,
        force_modeled: bool = False,
        bass_coupler_top: int = 59,
        bass_coupler_mode: str = "lowest",
    ):
        self.files = files
        self.dry_run = dry_run
        self.packs = packs
        self.mono = mono
        self.max_releases = max_releases
        self.force_modeled = force_modeled
        self.bass_coupler_top = bass_coupler_top
        self.bass_coupler_mode = bass_coupler_mode

    def convert(self, data, path, plugins, options):
        if self.dry_run:
            organ = xml_parser.parse_hauptwerk_xml(data, source_name=path)
            rep = report.Report(path, organ.name)
            part_rep = rep.part(0, organ.name, "Hauptwerk XML")
            part_rep["target"] = hw_convert.CLASSICAL_ORGAN_PLUGIN_ID
            report.add(part_rep, report.CONVERTED, "Organ", "Divisions", f"{len(organ.manuals)} division(s)")
            report.add(part_rep, report.CONVERTED, "Organ", "Stops", f"{len(organ.stops)} stop(s)")
            doc = {"info": {"id": oscairn.stable_id("hauptwerk-xml", os.path.abspath(path)), "name": organ.name}, "nodes": []}
            return rep, (doc, {}), [], {}
        return hw_convert.convert_organ(
            data,
            path,
            plugins,
            packs=self.packs,
            mono=self.mono,
            max_releases=self.max_releases,
            force_modeled=self.force_modeled,
            bass_coupler_top=self.bass_coupler_top,
            bass_coupler_mode=self.bass_coupler_mode,
        )


class HauptwerkSource(Source):
    name = "hauptwerk"
    aliases = ("hauptwerk-xml",)
    status = "experimental"
    needs_target_tools = False
    summary = "Hauptwerk pipe organ definitions (.Organ_Hauptwerk_xml) to Oscairn Classical Organ"
    content = {"PATH": "a .Organ_Hauptwerk_xml file, or a folder of them (repeatable)"}
    default_content = "."
    converts = (
        "Parses Hauptwerk .Organ_Hauptwerk_xml definitions (ObjectList or direct XML elements): Organ metadata, "
        "Divisions (including Pedal), WindchestGroups, Enclosures, Ranks (footage/HarmonicNumber, pitch/gain), "
        "Pipes, Stops & StopRank links (with pitch shift), Couplers (intermanual, octave, sub-octave, UnisonOff), "
        "Tremulants, General Combinations (up to 10), and Sample attack/loop/release layers (plus WAV smpl/cue "
        "markers). Emits org.oscairn.classical-organ 0.6.0 .oorgan-model items (including generals, bassCouplerTop, "
        "and bassCouplerMode), optional .osp sample packs (when --samplepack is provided), and Oscairn Sound + "
        "Performance documents with OSCS v2 CLAP state in a Format 4 .olib archive. Falls back to synthesized "
        "modeled ranks when pipe WAV files are absent or --modeled is passed."
    )
    loses = (
        "Display pages/console graphics, logic switches, divisional combinations, generals beyond 10, recursive "
        "coupler chaining, and wave tremulant recordings (approximated as wind tremulants) are listed in the report. "
        "Sample paths outside the organ folder (.. or absolute paths) and XML DOCTYPE/ENTITY declarations are refused."
    )

    def add_flags(self, parser):
        parser.add_argument(
            "--modeled",
            action="store_true",
            help="synthesize modeled pipe ranks instead of sampled ranks (fits large organs within the 128 MiB budget)",
        )
        parser.add_argument(
            "--mono",
            action="store_true",
            help="fold stereo pipe recordings to mono to halve sample memory",
        )
        parser.add_argument(
            "--max-releases",
            type=int,
            default=4,
            choices=range(0, 5),
            metavar="0..4",
            help="maximum release tails per pipe (0..4, default 4)",
        )
        parser.add_argument(
            "--bass-coupler-top",
            type=int,
            default=59,
            metavar="MIDI",
            help="highest Great MIDI key taken by the Bass Coupler (36..67, default 59 = B3)",
        )
        parser.add_argument(
            "--bass-coupler-mode",
            choices=hw_convert.BASS_COUPLER_MODES,
            default="lowest",
            help="Bass Coupler mode written to model.json (lowest or noRetrigger, default lowest)",
        )

    def prepare(self, args, out, staging, targets):
        selectors = list(args.content) or [self.default_content]
        files = resolve(selectors)[:args.limit]
        if not files:
            raise SystemExit("hauptwerk: no .Organ_Hauptwerk_xml files found (pass --content FILE or a folder)")

        packs = None
        if not args.dry_run and not args.modeled:
            tool = args.samplepack or os.environ.get("PERFCONV_SAMPLEPACK") or shutil.which("samplepack")
            if tool:
                from ... import pcm
                packs = pcm.Packs(tool, args.package_cache, args.pcm_verify)

        return HauptwerkPrepared(
            files,
            dry_run=args.dry_run,
            packs=packs,
            mono=args.mono,
            max_releases=args.max_releases,
            force_modeled=args.modeled,
            bass_coupler_top=args.bass_coupler_top,
            bass_coupler_mode=args.bass_coupler_mode,
        )


register(HauptwerkSource())
