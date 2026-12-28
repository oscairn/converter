"""Roland maker family sources: D-50 SysEx and ZEN-Core / ZENOLOGY / FANTOM (.svz, .SVD)."""
import glob
import hashlib
import os
import plistlib
import shutil

from .. import Prepared, Source, register
from ... import oscairn, report
from . import d50, svd, svz, zencore  # noqa: F401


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
    """Resolve ``--content`` selectors into deduplicated ``.svz`` / ``.SVD`` file paths in order."""
    files = []
    for sel in selectors:
        path = os.path.expanduser(sel)
        if os.path.isdir(path):
            found = []
            for root, dirs, names in os.walk(path):
                dirs.sort()
                for name in sorted(names):
                    if os.path.splitext(name)[1].lower() in (".svz", ".svd"):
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


def _report_for_bank(bank: zencore.SvzBank, path: str) -> report.Report:
    if bank.scenes:
        name = bank.scenes[0].name
    elif len(bank.tones) == 1 and not (bank.drum_kits or bank.sn_acoustic_tones or bank.vtw_tones or bank.piano_tones or bank.ep_tones or bank.model_expansions):
        name = bank.tones[0].common.name
    elif len(bank.drum_kits) == 1 and not (bank.tones or bank.sn_acoustic_tones or bank.vtw_tones or bank.piano_tones or bank.ep_tones or bank.model_expansions):
        name = bank.drum_kits[0].name
    elif len(bank.sn_acoustic_tones) == 1 and not (bank.tones or bank.drum_kits or bank.vtw_tones or bank.piano_tones or bank.ep_tones or bank.model_expansions):
        name = bank.sn_acoustic_tones[0].name
    elif len(bank.vtw_tones) == 1 and not (bank.tones or bank.drum_kits or bank.sn_acoustic_tones or bank.piano_tones or bank.ep_tones or bank.model_expansions):
        name = bank.vtw_tones[0].name
    elif len(bank.piano_tones) == 1 and not (bank.tones or bank.drum_kits or bank.sn_acoustic_tones or bank.vtw_tones or bank.ep_tones or bank.model_expansions):
        name = bank.piano_tones[0].name
    elif len(bank.ep_tones) == 1 and not (bank.tones or bank.drum_kits or bank.sn_acoustic_tones or bank.vtw_tones or bank.piano_tones or bank.model_expansions):
        name = bank.ep_tones[0].name
    elif len(bank.model_expansions) == 1 and not (bank.tones or bank.drum_kits or bank.sn_acoustic_tones or bank.vtw_tones or bank.piano_tones or bank.ep_tones):
        name = bank.model_expansions[0].name
    else:
        name = os.path.basename(path)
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

    for dk in bank.drum_kits:
        part = rep.part(idx, dk.name, "ZEN-Core Drum Kit")
        part["target"] = "org.oscairn.sampler"
        idx += 1
        active_k = sum(1 for k in dk.keys if k.enabled)
        report.add(part, report.CONVERTED, "DrumKit", f"Keys ({active_k})")

    for sna in bank.sn_acoustic_tones:
        part = rep.part(idx, sna.name, f"SN-Acoustic ({sna.family})")
        part["target"] = {
            "Acoustic Piano": "org.oscairn.piano",
            "Electric Piano": "org.oscairn.ep",
            "Organ": "org.oscairn.organ",
            "Synth": "org.oscairn.va",
        }.get(sna.family, "org.oscairn.sampler")
        idx += 1
        report.add(part, report.CONVERTED, "SN-Acoustic", f"{sna.family} ({sna.sub_model})")

    for vt in bank.vtw_tones:
        part = rep.part(idx, vt.name, "VTW Organ")
        part["target"] = "org.oscairn.organ"
        idx += 1
        report.add(part, report.CONVERTED, "VTW", "Drawbars")
        if vt.rotary_on:
            report.add(part, report.CONVERTED, "VTW", "VK Rotary")

    for pt in bank.piano_tones:
        part = rep.part(idx, pt.name, pt.engine)
        part["target"] = "org.oscairn.piano"
        idx += 1
        report.add(part, report.CONVERTED, pt.engine, "Acoustic Piano")

    for et in bank.ep_tones:
        part = rep.part(idx, et.name, "SN-EP")
        part["target"] = "org.oscairn.ep"
        idx += 1
        report.add(part, report.CONVERTED, "SN-EP", f"Electric Piano ({et.ep_type})")

    for me in bank.model_expansions:
        from . import abm
        if abm.is_supported_model(me.model_id):
            part = rep.part(idx, me.name, f"MDLa ({me.model_name})")
            part["target"] = "org.oscairn.va"
            idx += 1
            report.add(part, report.CONVERTED, "MDLa", me.model_name)
        else:
            part = rep.part(idx, me.name, "MDLa")
            part["target"] = "deferred"
            idx += 1
            report.add(part, report.TODO, "MDLa", me.model_name,
                       f"Roland Model Expansion ({me.model_name}) is not yet mapped", me.model_id)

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
    def __init__(self, files, reference=None, dry_run=False, packs=None, waves_dir=None,
                 with_effects=True, key_assign="source"):
        self.files = files
        self.reference = reference
        self.dry_run = dry_run
        self.packs = packs
        self.waves_dir = waves_dir
        self.with_effects = with_effects
        self.key_assign = key_assign

    def convert(self, data, path, plugins, options):
        bank = svd.parse_svd(data, source_name=path) if svd.is_svd(data, path) else zencore.parse_svz(data, source_name=path)
        if self.dry_run:
            rep = _report_for_bank(bank, path)
            kind = "roland-svd" if bank.container_kind == "SVD" else "roland-svz"
            doc = {"info": {"id": oscairn.stable_id(kind, os.path.abspath(path)), "name": rep.name}, "nodes": []}
            return rep, (doc, {}), [], {}
        from . import convert as roland_convert
        return roland_convert.convert_bank(
            bank, path, plugins,
            packs=self.packs,
            waves_dir=self.waves_dir,
            with_effects=self.with_effects,
            key_assign=self.key_assign,
        )


class RolandZenology(Source):
    name = "roland-zenology"
    aliases = ("roland-fantom",)
    status = "experimental"
    needs_target_tools = False
    summary = "Roland ZEN-Core / ZENOLOGY / FANTOM tones and scenes (.svz, .SVD)"
    content = {"PATH": "a .svz or .SVD file, or a folder of them (repeatable)"}
    default_content = "."
    reference = (
        "`--zenology-app PATH` and `--firmware PATH`: optional user-supplied local ZENOLOGY / ZENOLOGY Pro bundle "
        "or Roland hardware backup/firmware path, read in place and never copied. The report records product, version "
        "and SHA-256."
    )
    converts = (
        "Parses .svz and FANTOM / FANTOM-0 .SVD containers (SVZa/SVDa/SVD backup headers, ZCOR 4-partial ZEN-Core Tones, "
        "DKIT/DRUM ZEN-Core Drum Kits, SNAC/SNA SuperNATURAL Acoustic Tones, VTW Virtual Tone Wheel Organs, VPN V-Piano & "
        "SNAP SuperNATURAL Acoustic Pianos, SNEP SuperNATURAL Electric Pianos, MDLa ABM/ACB Model Expansions, SCEN 16-part "
        "Scenes, and WAVE embedded multisamples). Converts ZEN-Core Tones & Drum Kits (up to 73 active drum keys with "
        "velocity-layered partials, mute groups, one-shot/gated note-off, TVF/TVA, and per-key EQ) to org.oscairn.sampler "
        "Sounds (OSMP v1) with hardware-calibrated filter, envelope, TVA bias, and LFO curves, Matrix Control 1-4 to Sampler "
        "Controller Boxes, 65+ Roland MFX algorithms to org.oscairn.effects.* (with org.oscairn.effects.roland models for CE-1, "
        "Juno-106, SDD-320 Dimension D, SBF-325 Flanger, PH-1 Phaser, VK Rotary, RE-201 Space Echo, JC-120 Clean, Boss OD-1, "
        "and Boss DS-1), SuperNATURAL Acoustic Tones across Strings/Brass/Woodwind/Guitar/Bass/Plucked/Mallet/Choir/Keyboard/"
        "Synth families to org.oscairn.sampler/piano/ep/organ/va, VTW Organ Tones to org.oscairn.organ (with "
        "org.oscairn.organ.roland-vtw voicing, tube overdrive, and VK Rotary), V-Piano / SuperNATURAL Acoustic Piano Tones to "
        "org.oscairn.piano (with lid, resonance, hammer, stretch tuning, and per-note voicing models), SuperNATURAL EP Tones to "
        "org.oscairn.ep (tine/reed/clavinet, bell, bark/pickup, tremolo, drive, cabinet, and per-note voicing models), MDLa "
        "ABM/ACB Model Expansions (JUNO-106, JUPITER-8, JX-8P, SH-101) to org.oscairn.va (referencing org.oscairn.va.roland "
        "models plus Juno-106/CE-1 BBD Chorus when enabled), and mixed-engine 16-part Scenes to multi-zone Oscairn Performances "
        "and Format 4 .olib archives. When targeting org.oscairn.sampler >= 0.15.0, VA (Saw/Square/PWM/Triangle/Sine), "
        "SuperSAW, and White/Pink Noise partials, paired-element Sync/PCM-Sync/Ring/XMOD/Booster structures, PKG/LPF2/LPF3 TVF "
        "modes, LFO2, and per-element 16-step LFOs emit natively with the org.oscairn.sampler.roland-zencore model; older "
        "Sampler builds fall back to single-cycle VA bridge waveforms."
    )
    loses = (
        "Non-analog MDLa Model Expansions (JD-800, n/zyme, Vocal Designer) are detected and deferred. "
        "When targeting org.oscairn.sampler < 0.15.0, SuperSAW, PWM, PCM-Sync, Ring, XMOD, PKG/LPF2/LPF3, LFO2, and "
        "multi-partial Step LFO are flagged in the report. Unresolved ROM wave IDs require --waves DIR."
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
            help="optional folder of pre-extracted SFZ/WAV wave assets for ROM wave resolution",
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
            raise SystemExit("roland-zenology: no .svz or .SVD files found (pass --content FILE.svz/.SVD or a folder)")

        packs = None
        if not args.dry_run:
            tool = args.samplepack or os.environ.get("PERFCONV_SAMPLEPACK") or shutil.which("samplepack")
            if tool:
                from ... import pcm
                packs = pcm.Packs(tool, args.package_cache, args.pcm_verify)

        return RolandPrepared(
            files,
            reference=refs or None,
            dry_run=args.dry_run,
            packs=packs,
            waves_dir=args.waves,
            with_effects=not args.no_effects,
            key_assign=args.key_assign,
        )


register(RolandZenology())
