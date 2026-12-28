"""Multi-maker clonewheel organ (``.cfg``/``.pgm``/``.json``/``.toml``/``.syx``) -> ``org.oscairn.organ`` 0.3.0 source."""
import os

from .. import Prepared, Source, register
from ... import oscairn, report
from . import convert as cw_convert, models, parser

SUPPORTED_EXTENSIONS = (".cfg", ".pgm", ".json", ".toml", ".syx")


def resolve(selectors) -> list[str]:
    """Resolve ``--content`` selectors into deduplicated clonewheel input files in order."""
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


class ClonewheelPrepared(Prepared):
    def __init__(
        self,
        files,
        *,
        dry_run: bool = False,
        config_path: str | None = None,
        model_override: str | None = None,
        rotary_override: str | None = None,
        drive_override: float | None = None,
        out_of_range_override: str | None = None,
    ):
        self.files = files
        self.dry_run = dry_run
        self.config_path = config_path
        self.model_override = model_override
        self.rotary_override = rotary_override
        self.drive_override = drive_override
        self.out_of_range_override = out_of_range_override
        self._cfg_data: bytes | None = None
        if config_path:
            with open(config_path, "rb") as fh:
                self._cfg_data = fh.read()

    def _pair_cfg(self, path: str) -> tuple[bytes | None, str]:
        if self._cfg_data is not None:
            return self._cfg_data, self.config_path or ""
        if os.path.splitext(path)[1].lower() == ".pgm":
            sibling = os.path.splitext(path)[0] + ".cfg"
            if os.path.isfile(sibling):
                with open(sibling, "rb") as fh:
                    return fh.read(), sibling
        return None, ""

    def convert(self, data, path, plugins, options):
        cfg_data, cfg_path = self._pair_cfg(path)
        if self.dry_run:
            bank = parser.parse_file(data, path, cfg_data=cfg_data, cfg_path=cfg_path)
            profile_key, profile = models.get_profile(self.model_override or bank.profile)
            rep = report.Report(path, bank.name)
            part_rep = rep.part(0, bank.name, f"Clonewheel ({bank.source_format})")
            part_rep["target"] = cw_convert.ORGAN_PLUGIN_ID
            report.add(part_rep, report.CONVERTED, "Organ", "Model", f"{profile['label']} ({profile_key})")
            report.add(part_rep, report.CONVERTED, "Organ", "Presets", f"{len(bank.presets)} preset(s)")
            doc = {"info": {"id": oscairn.stable_id("clonewheel-perf", os.path.abspath(path), bank.name), "name": bank.name}, "nodes": []}
            return rep, (doc, {}), [], {}
        return cw_convert.convert_clonewheel(
            data,
            path,
            plugins,
            cfg_data=cfg_data,
            cfg_path=cfg_path,
            model_override=self.model_override,
            rotary_override=self.rotary_override,
            drive_override=self.drive_override,
            out_of_range_override=self.out_of_range_override,
        )


class ClonewheelSource(Source):
    name = "clonewheel"
    aliases = ("clonewheel-organ", "setbfree")
    status = "experimental"
    needs_target_tools = False
    summary = "Multi-maker clonewheel organ configs, banks & SysEx (.cfg, .pgm, .json, .toml, .syx) to Oscairn Organ 0.3.0"
    content = {"PATH": "a .cfg, .pgm, .json, .toml, or .syx clonewheel file, or a folder of them (repeatable)"}
    default_content = "."
    converts = (
        "Converts setBfree .cfg engine/Leslie/overdrive configs and .pgm drawbar program banks, Open Clonewheel "
        ".json/.toml instrument definitions (with custom 91-wheel wheel_level/leakage, 61-key key_taper, custom "
        "single-cycle wave tables, drawbar_law, key_click_model, AO-28/6550 tube amp, and Leslie 122/147 rotary "
        "parameters), and open MIDI SysEx (.syx) tonewheel dumps into org.oscairn.organ 0.3.0 .ovoicing models "
        "(org.oscairn.organ.voicing v1), ORG1 v10 28-parameter CLAP states, Sounds (.osound), and Performances "
        "(.oscairn) in Format 4 .olib archives. Supports multi-maker profiles: Hammond (B-3, C-3, A-100, XK/SK), "
        "Nord (C2D, Organ 3), Roland (VTW), Korg (CX-3, CX-3 Mellow), Crumar (Mojo), setBfree, Vox Continental, "
        "and Farfisa Compact."
    )
    loses = (
        "Lower-manual and pedalboard drawbars in multi-manual .pgm files (reported per program), unrecognized "
        "setBfree .cfg keys, and non-matching SysEx manufacturer messages are skipped and reported."
    )

    def add_flags(self, parser_arg):
        parser_arg.add_argument(
            "--model",
            choices=sorted(models.PROFILES),
            default=None,
            help="override the target clonewheel voicing profile (e.g. hammond-b3, nord-c2d, roland-vtw, korg-cx3, crumar-mojo, setbfree)",
        )
        parser_arg.add_argument(
            "--config",
            metavar="FILE.cfg",
            default=None,
            help="optional setBfree .cfg engine/voicing config paired with .pgm program banks",
        )
        parser_arg.add_argument(
            "--rotary",
            choices=("on", "off"),
            default=None,
            help="force the built-in Leslie rotary speaker on or off in the emitted voicing and state",
        )
        parser_arg.add_argument(
            "--drive",
            type=float,
            default=None,
            metavar="0..1",
            help="override tube amp overdrive amount (0.0 to 1.0)",
        )
        parser_arg.add_argument(
            "--out-of-range",
            choices=("extend", "fold"),
            default=None,
            help="override Out of Range mode for keys outside C2-C7 (extend or fold)",
        )

    def prepare(self, args, out, staging, targets):
        selectors = list(args.content) or [self.default_content]
        files = resolve(selectors)[:args.limit]
        if not files:
            raise SystemExit(
                "clonewheel: no .cfg, .pgm, .json, .toml, or .syx files found (pass --content FILE or a folder)"
            )
        cfg_path = None
        if args.config:
            cfg_path = os.path.expanduser(args.config)
            if not os.path.isfile(cfg_path):
                raise SystemExit(f"clonewheel: --config file not found: {args.config}")
        if args.drive is not None and not (0.0 <= args.drive <= 1.0):
            raise SystemExit(f"clonewheel: --drive must be between 0.0 and 1.0, got {args.drive}")
        return ClonewheelPrepared(
            files,
            dry_run=args.dry_run,
            config_path=cfg_path,
            model_override=args.model,
            rotary_override=args.rotary,
            drive_override=args.drive,
            out_of_range_override=args.out_of_range,
        )


register(ClonewheelSource())
