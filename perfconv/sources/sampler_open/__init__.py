"""General-purpose open sample libraries (``.sfz``, ``.sf2``, ``.dspreset``) -> ``org.oscairn.sampler 0.15.1`` source."""
import os
import shutil

from .. import Prepared, Source, register
from ... import oscairn, report

SUPPORTED_EXTENSIONS = (".sfz", ".sf2", ".dspreset")
SAMPLER_PLUGIN_ID = "org.oscairn.sampler"


def resolve(selectors) -> list[str]:
    """Resolve ``--content`` selectors into deduplicated ``.sfz``/``.sf2``/``.dspreset`` file paths in order."""
    files = []
    exts = set(SUPPORTED_EXTENSIONS)
    for sel in selectors:
        path = os.path.expanduser(sel)
        if os.path.isdir(path):
            found = []
            for root, dirs, names in os.walk(path):
                dirs.sort()
                for name in sorted(names):
                    if os.path.splitext(name)[1].lower() in exts:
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


class SampleLibPrepared(Prepared):
    def __init__(
        self,
        files,
        *,
        dry_run: bool = False,
        packs=None,
        samples_dir: str | None = None,
        preset: str | None = None,
        name_override: str | None = None,
    ):
        self.files = files
        self.dry_run = dry_run
        self.packs = packs
        self.samples_dir = samples_dir
        self.preset = preset
        self.name_override = name_override

    def convert(self, data, path, plugins, options):
        if self.dry_run:
            ext = os.path.splitext(path)[1].lower()
            fmt = {".sfz": "SFZ", ".sf2": "SF2", ".dspreset": "DecentSampler"}.get(ext, ext)
            inst_name = self.name_override or os.path.splitext(os.path.basename(path))[0]
            if ext == ".sf2":
                from ..piano import sf2 as piano_sf2
                parsed = piano_sf2.parse_sf2(path)
                chosen = piano_sf2.select_preset(parsed, self.preset)
                inst_name = self.name_override or chosen["name"] or parsed["name"] or inst_name
            rep = report.Report(path, inst_name)
            part_rep = rep.part(0, inst_name, fmt)
            part_rep["target"] = SAMPLER_PLUGIN_ID
            report.add(part_rep, report.CONVERTED, fmt, "Format", f"{fmt} -> org.oscairn.sampler")
            doc = {"info": {"id": oscairn.stable_id("sample-lib", os.path.abspath(path)), "name": inst_name}, "nodes": []}
            return rep, (doc, {}), [], {}
        from . import convert as open_convert
        return open_convert.convert_sample_lib(
            data,
            path,
            plugins,
            packs=self.packs,
            samples_dir=self.samples_dir,
            preset=self.preset,
            name_override=self.name_override,
        )


class SampleLibSource(Source):
    name = "sample-lib"
    aliases = ("sfz-sampler", "sf2-sampler", "dspreset-sampler")
    status = "experimental"
    needs_target_tools = False
    summary = "General-purpose SFZ, SoundFont 2 & DecentSampler libraries (.sfz, .sf2, .dspreset) to Oscairn Sampler"
    content = {"PATH": "an .sfz, .sf2, or .dspreset file, or a folder of them (repeatable)"}
    default_content = "."
    converts = (
        "Converts general-purpose SFZ (.sfz), SoundFont 2 (.sf2), and DecentSampler (.dspreset) sample libraries "
        "(strings, brass, drums, synths, pads, guitars, percussion, and multisampled instruments) into "
        "org.oscairn.sampler 0.15.1 Sounds (.osound), Performances (.oscairn), key-mapped waveforms (.owf), "
        "and optional .osp sample packs in a Format 4 .olib archive. Maps key/velocity zones, root keys, "
        "coarse/fine tuning, pan, volume, sample start/end and loop points (loop_mode/loop_start/loop_end "
        "or WAV smpl fallback), one-shot/drum playback (receive_note_off), mute/choke groups (alternate_group), "
        "filter type/cutoff/resonance, and AEG/FEG envelope times and levels. Enforces safe relative path "
        "resolution (refusing .. traversal, absolute paths, drive prefixes, and symlink escapes)."
    )
    loses = (
        "Release-triggered regions, round-robin sequences beyond the primary layer, SF2 ROM samples, "
        "DecentSampler UI/MIDI/modulators/non-filter effects, elements beyond 73, and sample paths escaping "
        "the instrument/--samples folder are skipped or refused and listed in the report."
    )

    def add_flags(self, parser_arg):
        parser_arg.add_argument(
            "--samples",
            metavar="DIR",
            default=None,
            help="optional folder to search for WAV/FLAC audio files referenced by .sfz or .dspreset instruments",
        )
        parser_arg.add_argument(
            "--preset",
            metavar="SPEC",
            default=None,
            help="SoundFont 2 (.sf2) preset selector: bank:preset, preset number, or preset name",
        )
        parser_arg.add_argument(
            "--instrument-name",
            metavar="NAME",
            default=None,
            help="optional instrument name override (used for the Sound and Performance name)",
        )

    def prepare(self, args, out, staging, targets):
        selectors = list(args.content) or [self.default_content]
        files = resolve(selectors)[:args.limit]
        if not files:
            raise SystemExit(
                "sample-lib: no .sfz, .sf2, or .dspreset files found (pass --content FILE or a folder)"
            )

        packs = None
        if not args.dry_run:
            tool = args.samplepack or os.environ.get("PERFCONV_SAMPLEPACK") or shutil.which("samplepack")
            if tool:
                from ... import pcm
                packs = pcm.Packs(tool, args.package_cache, args.pcm_verify)

        return SampleLibPrepared(
            files,
            dry_run=args.dry_run,
            packs=packs,
            samples_dir=os.path.expanduser(args.samples) if args.samples else None,
            preset=args.preset,
            name_override=args.instrument_name,
        )


register(SampleLibSource())
