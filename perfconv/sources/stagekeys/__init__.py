"""Multi-maker Stage Piano & Electric Piano (``.json``/``.toml``/``.llp``/``.ini``/``.xml``/``.syx``) ->
``org.oscairn.piano`` 0.3.2 & ``org.oscairn.ep`` 0.4.0 source."""
import os

from .. import Prepared, Source, register
from ... import oscairn, report
from . import convert as sk_convert, models, parser

SUPPORTED_EXTENSIONS = (".json", ".toml", ".llp", ".ini", ".xml", ".syx")


def resolve(selectors) -> list[str]:
    """Resolve ``--content`` selectors into deduplicated stage-keys input files in order."""
    files = []
    for sel in selectors:
        path = os.path.expanduser(sel)
        if os.path.isdir(path):
            found = []
            for root, dirs, names in os.walk(path):
                dirs.sort()
                for name in sorted(names):
                    if os.path.splitext(name)[1].lower() in SUPPORTED_EXTENSIONS:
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


class StageKeysPrepared(Prepared):
    def __init__(
        self,
        files,
        *,
        dry_run: bool = False,
        model_override: str | None = None,
        cabinet_override: str | None = None,
        tremolo_shape_override: str | None = None,
        with_effects: bool = True,
    ):
        self.files = files
        self.dry_run = dry_run
        self.model_override = model_override
        self.cabinet_override = cabinet_override
        self.tremolo_shape_override = tremolo_shape_override
        self.with_effects = with_effects

    def convert(self, data, path, plugins, options):
        if self.dry_run:
            bank = parser.parse_file(data, path)
            profile_key, profile = models.get_profile(self.model_override or bank.profile)
            is_piano = profile["engine"] == "piano"
            plugin_id = sk_convert.PIANO_PLUGIN_ID if is_piano else sk_convert.EP_PLUGIN_ID
            rep = report.Report(path, bank.name)
            part_rep = rep.part(0, bank.name, f"Stage Keys ({bank.source_format})")
            part_rep["target"] = plugin_id
            cat = "Acoustic Piano" if is_piano else "Electric Piano"
            report.add(part_rep, report.CONVERTED, cat, "Model", f"{profile['label']} ({profile_key})")
            report.add(part_rep, report.CONVERTED, cat, "Presets", f"{len(bank.presets)} preset(s)")
            doc = {
                "info": {
                    "id": oscairn.stable_id("stagekeys-perf", os.path.abspath(path), bank.name),
                    "name": bank.name,
                },
                "nodes": [],
            }
            return rep, (doc, {}), [], {}
        return sk_convert.convert_stagekeys(
            data,
            path,
            plugins,
            model_override=self.model_override,
            cabinet_override=self.cabinet_override,
            tremolo_shape_override=self.tremolo_shape_override,
            with_effects=self.with_effects,
        )


class StageKeysSource(Source):
    name = "stage-keys"
    aliases = ("piano-ep", "stage-piano")
    status = "experimental"
    needs_target_tools = False
    summary = "Multi-maker stage piano & electric piano models, presets & SysEx (.json, .toml, .llp, .ini, .xml, .syx) to Oscairn Piano 0.4.4 & EP 0.5.4"
    content = {"PATH": "a .json, .toml, .llp, .ini, .xml, or .syx stage-keys file, or a folder of them (repeatable)"}
    default_content = "."
    converts = (
        "Converts Open Stage Keys .json/.toml banks (including direct RFC 0052 .opiano-model / .oep-model JSON), "
        "physical-modeling EP & piano text presets (.llp, .ini, .xml, including Lounge Lizard EP style parameters), "
        "and open Stage Keys MIDI SysEx dumps (.syx, F0 7D 50/45) into org.oscairn.piano 0.3.2 .opiano-model items "
        "(hammer/string/damper/stretch curves and soundboard modes) or org.oscairn.ep 0.4.0 .oep-model items "
        "(tine/reed/clavinet modes, thump, attack, named or custom-curve cabinets, tremolo, Clavinet D6 pickup/rocker/mute, "
        "and per-key voicing), with OSCS v1 CLAP states, optional Reverb/Chorus effects, Sounds (.osound), and "
        "Performances (.oscairn) in Format 4 .olib archives."
    )
    loses = (
        "Unrecognized preset parameter keys, non-stage-keys MIDI SysEx messages, and effect chains beyond "
        "Reverb and Chorus are skipped and reported."
    )

    def add_flags(self, parser_arg):
        parser_arg.add_argument(
            "--model",
            choices=sorted(models.PROFILES),
            default=None,
            help="override the target acoustic piano or electric piano voicing profile (e.g. yamaha-cfx, kawai-sk-ex, nord-royal-grand, rhodes-mk1-suitcase, wurli-200a, clavinet-d6, cp80-electric-grand)",
        )
        parser_arg.add_argument(
            "--cabinet",
            choices=models.EP_CABINET_PRESETS,
            default=None,
            help="override the EP preamp/speaker cabinet preset in the emitted .oep-model",
        )
        parser_arg.add_argument(
            "--tremolo-shape",
            choices=models.EP_TREMOLO_SHAPES,
            default=None,
            help="override the EP tremolo waveform shape in the emitted .oep-model",
        )

    def prepare(self, args, out, staging, targets):
        selectors = list(args.content) or [self.default_content]
        files = resolve(selectors)[:args.limit]
        if not files:
            raise SystemExit(
                "stage-keys: no .json, .toml, .llp, .ini, .xml, or .syx files found (pass --content FILE or a folder)"
            )
        return StageKeysPrepared(
            files,
            dry_run=getattr(args, "dry_run", False),
            model_override=args.model,
            cabinet_override=args.cabinet,
            tremolo_shape_override=args.tremolo_shape,
            with_effects=not getattr(args, "no_effects", False),
        )


register(StageKeysSource())
