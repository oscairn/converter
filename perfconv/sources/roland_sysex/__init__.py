"""Classic Roland Analog SysEx (JUNO-106 & JX-8P ``.syx``) -> ``org.oscairn.va 0.20.0`` + ``org.oscairn.va.roland 0.1.0``."""
import os

from .. import Prepared, Source, register
from ... import oscairn

SUPPORTED_EXTENSIONS = (".syx",)


def resolve(selectors) -> list[str]:
    """Resolve ``--content`` selectors into deduplicated ``.syx`` file paths in order."""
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


class RolandAnalogSysexPrepared(Prepared):
    def __init__(
        self,
        files,
        *,
        dry_run: bool = False,
        model_filter: str = "auto",
        with_effects: bool = True,
        limit: int | None = None,
    ):
        self.files = files
        self.dry_run = dry_run
        self.model_filter = model_filter
        self.with_effects = with_effects
        self.limit = limit
        self._extra_perfs: list[tuple[dict, dict]] = []

    def convert(self, data, path, plugins, options):
        from . import convert as syx_convert
        rep, primary_perf, sounds, extra_perfs = syx_convert.convert_syx_bank(
            data,
            path,
            plugins,
            model_filter=self.model_filter,
            with_effects=self.with_effects,
            limit=self.limit,
        )
        if not self.dry_run:
            for pdoc, pstates in extra_perfs:
                pdoc["lock"]["plugins"] = plugins.lock(pdoc["nodes"])
                self._extra_perfs.append((pdoc, pstates))
        else:
            for pdoc, _ in extra_perfs:
                plugins.lock(pdoc["nodes"])
        return rep, primary_perf, sounds, {}

    def finish(self, staging, made):
        if not self._extra_perfs:
            return [], []
        groups = []
        for pdoc, pstates in self._extra_perfs:
            folder = oscairn.folder_name(pdoc["info"]["name"], pdoc["info"]["id"], ".oscairn")
            oscairn.write_item(os.path.join(staging, "Performances", folder), pdoc, pstates, "performance.json")
            groups.append([("performance", pdoc["info"]["id"], pdoc["info"]["name"], "Performances/" + folder)])
        return groups, []


class RolandAnalogSysexSource(Source):
    name = "roland-analog-syx"
    aliases = ("juno106", "jx8p")
    status = "experimental"
    needs_target_tools = False
    summary = "Classic Roland Analog SysEx (JUNO-106 & JX-8P .syx) to Oscairn VA 0.20.0"
    content = {"PATH": "a JUNO-106 or JX-8P .syx file, or a folder of them (repeatable)"}
    default_content = "."
    converts = (
        "Converts standard 1984 Roland JUNO-106 (F0 41 30/31/32, 18 data bytes) and 1985 Roland JX-8P "
        "(F0 41 35/36 ... 21 20 01, 59 data bytes) single-patch and multi-patch bank .syx dumps into "
        "org.oscairn.va 0.20.0 Sounds (.osound) and 1-to-1 Performances (.oscairn) in Format 4 .olib archives, "
        "referencing the org.oscairn.va.roland 0.1.0 models (org.oscairn.va.roland-juno-106 and "
        "org.oscairn.va.roland-jx-8p). Maps JUNO-106 LFO rate/delay, DCO range (16'/8'/4'), Saw/Pulse/Sub/Noise "
        "waves and PWM (LFO or Manual), 4-step HPF, 24 dB VCF cutoff/resonance/ENV (+/-)/LFO/key follow, VCA "
        "level/mode (ENV/Gate), ADSR, and BBD Chorus I/II; and JX-8P 10-character patch names, DCO 1/2 "
        "range/wave/tune/fine-tune/crossmod (Sync 1/2, XMod)/LFO/ENV, Mixer, 4-step HPF, 24 dB VCF, VCA "
        "level/mode/dynamics, LFO wave/delay/rate, dual ENV 1/2 ADSR, and Chorus I/II. Chains "
        "org.oscairn.effects.chorus (org.oscairn.chorus.roland-juno-106-chorus) when BBD Chorus is enabled."
    )
    loses = (
        "Standalone individual-parameter (IPR) SysEx messages and non-JUNO-106/JX-8P SysEx frames are skipped "
        "and reported. JUNO-106 HPF step 0 bass boost maps to HPF Thru; JX-8P DCO-2 mixer envelope modulation "
        "and envelope time key follow are approximated and reported."
    )

    def add_flags(self, parser_arg):
        parser_arg.add_argument(
            "--model",
            choices=("auto", "juno106", "jx8p"),
            default="auto",
            help="restrict decoding to JUNO-106 or JX-8P SysEx messages (default: auto-detect both)",
        )
        parser_arg.add_argument(
            "--no-chorus",
            action="store_true",
            help="omit the chained BBD Chorus effect node even when Chorus I/II is enabled in the patch",
        )

    def prepare(self, args, out, staging, targets):
        selectors = list(args.content) or [self.default_content]
        files = resolve(selectors)
        if not files:
            raise SystemExit(
                "roland-analog-syx: no .syx files found (pass --content FILE.syx or a folder)"
            )
        model_filter = args.model
        if model_filter == "auto" and args.source in ("juno106", "jx8p"):
            model_filter = args.source
        return RolandAnalogSysexPrepared(
            files,
            dry_run=args.dry_run,
            model_filter=model_filter,
            with_effects=not (args.no_effects or args.no_chorus),
            limit=args.limit,
        )


register(RolandAnalogSysexSource())
