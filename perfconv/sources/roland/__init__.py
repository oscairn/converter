"""Roland maker family sources: D-50 SysEx and ZEN-Core / ZENOLOGY / FANTOM (.svz)."""
import glob
import hashlib
import os
import plistlib

from .. import Prepared, Source, register
from ... import oscairn, report
from . import d50, svz, zencore  # noqa: F401


def _file_hash(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _path_hash(path: str) -> tuple[str, str]:
    """Return ``(sha256, description)`` for a reference file or directory without copying it."""
    if os.path.isfile(path):
        return _file_hash(path), "the reference file"
    h = hashlib.sha256()
    for root, dirs, names in os.walk(path):
        dirs.sort()
        for name in sorted(names):
            full = os.path.join(root, name)
            if os.path.isfile(full):
                h.update(os.path.relpath(full, path).encode() + b"\0" + _file_hash(full).encode() + b"\0")
    return h.hexdigest(), "the reference folder contents, by name and SHA-256"


def _fingerprint_reference(flag: str, product: str, path: str) -> dict:
    full = os.path.abspath(os.path.expanduser(path))
    if not os.path.exists(full):
        raise SystemExit(f"{flag}: no such file or folder: {full}")
    version = None
    plist = os.path.join(full, "Contents", "Info.plist")
    if os.path.isfile(plist):
        with open(plist, "rb") as f:
            info = plistlib.load(f)
        version = info.get("CFBundleShortVersionString") or info.get("CFBundleVersion")
    digest, digest_of = _path_hash(full)
    return {
        "flag": flag,
        "product": product,
        "version": version,
        "path": path,
        "sha256": digest,
        "sha256_of": digest_of,
    }


def resolve(selectors) -> list[str]:
    """Resolve ``--content`` selectors into deduplicated ``.svz`` file paths in order."""
    files = []
    for sel in selectors:
        path = os.path.expanduser(sel)
        if os.path.isdir(path):
            found = sorted(glob.glob(os.path.join(path, "**", "*.svz"), recursive=True))
            files.extend(found)
        elif os.path.isfile(path):
            files.append(path)
        else:
            raise SystemExit(f"no such file or folder: {sel}")
    seen = {}
    for f in files:
        seen.setdefault(os.path.abspath(f), f)
    return list(seen.values())


def _report_for_bank(bank: zencore.SvzBank, path: str) -> report.Report:
    name = bank.tones[0].common.name if len(bank.tones) == 1 else os.path.basename(path)
    rep = report.Report(path, name)
    rep.zencore = zencore.bank_coverage(bank)

    idx = 0
    for tone in bank.tones:
        part = rep.part(idx, tone.common.name, "ZEN-Core")
        part["target"] = "org.oscairn.sampler"
        idx += 1
        for pair_label, pair_struct in (("Structure 1-2", tone.common.structure_12),
                                        ("Structure 3-4", tone.common.structure_34)):
            if pair_struct in zencore._PHASE1C_STRUCTURES:
                report.add(part, report.TODO, "ToneCommon", pair_label,
                           f"{pair_struct} requires Milestone 1C paired-element DSP", pair_struct)
            else:
                report.add(part, report.CONVERTED, "ToneCommon", pair_label)
        for p in tone.partials:
            if not p.enabled:
                continue
            if p.osc.osc_type in zencore._PHASE1C_OSCS:
                report.add(part, report.TODO, f"Partial[{p.index}]", "OscType",
                           f"{p.osc.osc_type} requires Milestone 1C oscillator DSP", p.osc.osc_type)
            else:
                report.add(part, report.CONVERTED, f"Partial[{p.index}]", "OscType")
            if p.tvf.filter_type in zencore._PHASE1C_TVFS:
                report.add(part, report.TODO, f"Partial[{p.index}]", "TVFType",
                           f"{p.tvf.filter_type} requires Milestone 1C filter topology", p.tvf.filter_type)
            else:
                report.add(part, report.CONVERTED, f"Partial[{p.index}]", "TVFType")
            if p.step_lfo_enabled:
                report.add(part, report.TODO, f"Partial[{p.index}]", "StepLFO",
                           "Per-partial 16-step LFO requires Milestone 1C")
            if p.lfo2.active:
                report.add(part, report.TODO, f"Partial[{p.index}]", "LFO2",
                           "Second per-partial LFO requires Milestone 1C")
        if not tone.mfx.bypass and tone.mfx.mfx_type != 0 and not tone.mfx.mapped_in_phase1b:
            report.add(part, report.TODO, "MFX", tone.mfx.mfx_name, "MFX algorithm not yet mapped")

    for me in bank.model_expansions:
        part = rep.part(idx, me.name, "MDLa")
        part["target"] = "deferred (Phase 2)"
        idx += 1
        report.add(part, report.TODO, "MDLa", me.model_name,
                   f"Roland Model Expansion ({me.model_name}) is deferred to Phase 2", me.model_id)

    for scene in bank.scenes:
        part = rep.part(idx, scene.name, "ZEN-Core Scene")
        part["target"] = "performance"
        idx += 1
        report.add(part, report.CONVERTED, "Scene", "Zones")

    for unk in bank.unknown_chunks:
        rep.items.append({"status": report.DROPPED, "block": "SVZ", "param": unk,
                          "note": "unknown chunk skipped"})
    return rep


class RolandPrepared(Prepared):
    def __init__(self, files, reference=None):
        self.files = files
        self.reference = reference

    def convert(self, data, path, plugins, options):
        bank = zencore.parse_svz(data, source_name=path)
        rep = _report_for_bank(bank, path)
        doc = {"info": {"id": oscairn.stable_id("roland-svz", os.path.abspath(path)), "name": rep.name}, "nodes": []}
        return rep, (doc, {}), [], {}


class RolandZenology(Source):
    name = "roland-zenology"
    aliases = ("roland-fantom",)
    status = "experimental"
    needs_target_tools = False
    summary = "Roland ZEN-Core / ZENOLOGY / FANTOM tones and scenes (.svz)"
    content = {"PATH": "a .svz file, or a folder of them (repeatable)"}
    default_content = "."
    reference = (
        "`--zenology-app PATH` and `--firmware PATH`: optional user-supplied local ZENOLOGY / ZENOLOGY Pro bundle "
        "or Roland hardware backup/firmware path, read in place and never copied. The report records product, version "
        "and SHA-256."
    )
    converts = (
        "Milestone 1A: parses .svz containers (SVZa, ZCOR 4-partial ZEN-Core Tones, SCEN 16-part Scenes, WAVE embedded "
        "multisample headers) and prints a --dry-run coverage report covering oscillators (PCM/VA/SuperSAW/PCM-Sync/Noise), "
        "paired structures (Sync/Ring/XMOD/Booster), TVF/TVA/Pitch/LFO/Matrix/MFX usage, and MDLa Model Expansions. "
        "Full Oscairn Sampler/Effects archive emission lands in Milestone 1B."
    )
    loses = (
        "MDLa Model Expansion tones (JUPITER-8, JUNO-106, JX-8P, SH-101, JD-800) are detected and deferred to Phase 2. "
        "ROM wave resolution requires local reference material (Milestone 1C)."
    )

    def add_flags(self, parser):
        parser.add_argument(
            "--zenology-app",
            metavar="PATH",
            help="optional local Roland ZENOLOGY / ZENOLOGY Pro bundle or folder, read in place and never copied "
                 "(fingerprinted in the report; used for ROM wave resolution in Milestone 1C)",
        )
        parser.add_argument(
            "--firmware",
            metavar="PATH",
            help="optional local Roland FANTOM / ZEN-Core hardware backup or firmware path, read in place and never copied "
                 "(fingerprinted in the report; used for ROM wave resolution in Milestone 1C)",
        )
        parser.add_argument(
            "--waves",
            metavar="DIR",
            help="optional folder of pre-extracted wave assets for ROM wave resolution (Milestone 1C)",
        )

    def prepare(self, args, out, staging, targets):
        refs = []
        if args.zenology_app:
            refs.append(_fingerprint_reference("--zenology-app", "Roland ZENOLOGY", args.zenology_app))
        if args.firmware:
            refs.append(_fingerprint_reference("--firmware", "Roland ZEN-Core Firmware", args.firmware))

        selectors = list(args.content) or [self.default_content]
        files = resolve(selectors)[:args.limit]
        if not files:
            raise SystemExit("roland-zenology: no .svz files found (pass --content FILE.svz or a folder of .svz files)")

        if not args.dry_run:
            raise SystemExit(
                "roland-zenology: Milestone 1A implements .svz parsing and --dry-run coverage reporting; "
                "pass --dry-run (full Oscairn archive conversion lands in Milestone 1B)"
            )

        return RolandPrepared(files, reference=refs or None)


register(RolandZenology())
