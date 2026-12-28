"""Hammond XK-4 / XK-7 / SK personal voicing importer (``--from hammond-firmware``, alias ``hammond``)."""
from __future__ import annotations

import os

from .. import Prepared, Source, register
from ... import oscairn, report
from . import convert as hm_convert, parser as hm_parser, registry


def resolve(selectors) -> list[str]:
    """Resolve ``--content`` selectors into deduplicated firmware update files in order."""
    files = []
    for sel in selectors:
        path = os.path.expanduser(sel)
        if os.path.isdir(path):
            found = []
            for root, dirs, names in os.walk(path):
                dirs.sort()
                for name in sorted(names):
                    if os.path.splitext(name)[1].lower() in hm_parser.FIRMWARE_EXTENSIONS:
                        found.append(os.path.join(root, name))
            files.extend(found)
        elif os.path.isfile(path):
            files.append(path)
        else:
            raise SystemExit(f"hammond-firmware: no such file or folder: {sel}")
    seen = {}
    for f in files:
        seen.setdefault(os.path.abspath(f), f)
    return list(seen.values())


class HammondFirmwarePrepared(Prepared):
    def __init__(
        self,
        files: list[str],
        *,
        reference: list[dict],
        warnings: list[str],
        dry_run: bool = False,
        allow_unverified: bool = False,
        profile: str | None = None,
        voicing_name: str | None = None,
        rotary_override: str | None = None,
        drive_override: float | None = None,
        out_of_range_override: str | None = None,
    ):
        self.files = files
        self.reference = reference
        self.warnings = warnings
        self.dry_run = dry_run
        self.allow_unverified = allow_unverified
        self.profile = profile
        self.voicing_name = voicing_name
        self.rotary_override = rotary_override
        self.drive_override = drive_override
        self.out_of_range_override = out_of_range_override

    def convert(self, data, path, plugins, options):
        if self.dry_run:
            extracted = hm_parser.parse_firmware(
                data,
                path,
                allow_unverified=self.allow_unverified,
                profile=self.profile,
            )
            desc = extracted.verification.descriptor
            vname = self.voicing_name or extracted.name
            rep = report.Report(path, vname)
            part_rep = rep.part(0, vname, f"Hammond Firmware ({desc.model})")
            part_rep["target"] = hm_convert.ORGAN_PLUGIN_ID
            report.add(part_rep, report.CONVERTED, "Firmware", "Instrument", f"{desc.model} ({desc.id})")
            report.add(
                part_rep,
                report.CONVERTED if extracted.verification.verified else report.APPROXIMATED,
                "Firmware",
                "Verification",
                f"{extracted.verification.status} (SHA-256 {extracted.verification.sha256})",
            )
            report.add(part_rep, report.CONVERTED, "Organ", "Extracted Tables", ", ".join(extracted.extracted_sections))
            doc = {
                "info": {"id": oscairn.stable_id("hammond-fw-perf", os.path.abspath(path), vname), "name": vname},
                "nodes": [],
            }
            return rep, (doc, {}), [], {}
        return hm_convert.convert_hammond_firmware(
            data,
            path,
            plugins,
            allow_unverified=self.allow_unverified,
            profile=self.profile,
            voicing_name=self.voicing_name,
            rotary_override=self.rotary_override,
            drive_override=self.drive_override,
            out_of_range_override=self.out_of_range_override,
        )


class HammondFirmwareSource(Source):
    name = "hammond-firmware"
    aliases = ("hammond",)
    status = "experimental"
    needs_target_tools = False
    summary = "Hammond XK-4 / XK-7 / SK personal voicing importer (import from your own firmware) to Oscairn Organ 0.3.0"
    content = {"PATH": "a local Hammond XK-4 / XK-7 / SK firmware update file (.bin, .upd, .fw, .rom, .sys, .zip), or a folder containing one"}
    default_content = "."
    reference = (
        "Your own locally downloaded Hammond XK-4, XK-7, or SK firmware update file. Neither the firmware nor the "
        "built voicing package is distributed by the project; the importer verifies the input file's SHA-256 against "
        "known firmware versions and refuses unrecognized files by default."
    )
    converts = (
        "Import from your own firmware: verifies a locally supplied Hammond XK-4, XK-7, or SK firmware update file "
        "by SHA-256, extracts tonewheel levels (91 wheels), leakage (91 wheels), per-note key taper (61 keys), "
        "single-cycle waveforms, key-click parameters or PCM impulses, 9-step drawbar law, transistor-organ combo "
        "models, and registration presets, and packages them into a personal-use-only org.oscairn.organ 0.3.0 "
        "RFC 0052 voicing (.ovoicing), ORG1 v10 CLAP states, Sounds (.osound), and Performance (.oscairn) inside "
        "a Format 4 .olib archive."
    )
    loses = (
        "Unrecognized firmware hashes are refused by default (use --allow-unverified only for explicit synthetic "
        "or local testing). Non-organ instrument sections (extra voices, pianos, effects beyond tube amp and Leslie "
        "rotary) and unknown firmware container tags are skipped and reported."
    )

    def add_flags(self, parser_arg):
        parser_arg.add_argument(
            "--profile",
            choices=sorted(registry.DESCRIPTORS),
            default=None,
            help="target Hammond instrument descriptor (xk4, xk7, sk-pro, skx-pro) for disambiguation or synthetic testing",
        )
        parser_arg.add_argument(
            "--allow-unverified",
            action="store_true",
            default=False,
            help="allow importing a firmware file whose SHA-256 is not in the known-versions registry (for explicit synthetic/local testing only)",
        )
        parser_arg.add_argument(
            "--voicing-name",
            metavar="NAME",
            default=None,
            help="custom display name for the generated personal .ovoicing package",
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
                "hammond-firmware: no firmware update files found "
                "(pass --content PATH to your own Hammond XK-4 / XK-7 / SK firmware update file)"
            )
        if args.drive is not None and not (0.0 <= args.drive <= 1.0):
            raise SystemExit(f"hammond-firmware: --drive must be between 0.0 and 1.0, got {args.drive}")

        references: list[dict] = []
        warnings: list[str] = []
        for path in files:
            with open(path, "rb") as fh:
                data = fh.read()
            try:
                image, _ = hm_parser.unwrap_zip_if_needed(data, path)
                detected = hm_parser.peek_model_code(image)
                ver = registry.verify_firmware(
                    data,
                    path,
                    allow_unverified=args.allow_unverified,
                    profile=args.profile,
                    detected_model_code=detected,
                )
            except (registry.UnverifiedFirmwareError, ValueError) as exc:
                raise SystemExit(f"hammond-firmware: {exc}") from None

            references.append({
                "flag": "--content",
                "product": ver.descriptor.model,
                "version": ver.matched_version or ver.descriptor.version,
                "path": path,
                "sha256": ver.sha256,
                "verified": ver.verified,
                "personalUseOnly": True,
            })
            if not ver.verified:
                warnings.append(
                    f"hammond-firmware: importing unverified firmware {os.path.basename(path)} "
                    f"(SHA-256 {ver.sha256}) via --allow-unverified; personal local use only."
                )

        return HammondFirmwarePrepared(
            files,
            reference=references,
            warnings=warnings,
            dry_run=args.dry_run,
            allow_unverified=args.allow_unverified,
            profile=args.profile,
            voicing_name=args.voicing_name,
            rotary_override=args.rotary,
            drive_override=args.drive,
            out_of_range_override=args.out_of_range,
        )


register(HammondFirmwareSource())
