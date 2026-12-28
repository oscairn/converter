"""Hammond XK-4 / XK-7 / SK firmware version registry and extensible layout descriptors.

This module contains ONLY public structural metadata (instrument model descriptors,
section layout definitions, and SHA-256 verification logic). It contains NO vendor
firmware, NO audio samples, and NO proprietary data.

Users run the importer locally on a firmware update file they downloaded themselves
from the manufacturer. By default, the importer verifies the file's SHA-256 against
known firmware hashes and refuses unrecognized files with a clear message.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib

from ..clonewheel import models as cw_models

PERSONAL_USE_NOTICE = (
    "Personal use only — built locally from the user's own Hammond firmware update file; "
    "do not redistribute the firmware or the generated voicing package."
)

# Container magic for structured section-based Hammond voicing firmware images.
HSFW_MAGIC = b"HSFW"
HSFW_VERSION = 1


@dataclass(frozen=True)
class SectionLayout:
    """Layout descriptor for one voicing table inside a firmware image."""

    name: str
    tag: bytes
    encoding: str
    offset: int | None = None
    size: int | None = None
    required: bool = False


@dataclass(frozen=True)
class FirmwareDescriptor:
    """Extensible descriptor for a supported Hammond instrument family / firmware layout."""

    id: str
    model: str
    family: str
    version: str
    model_code: str
    color: str
    tags: tuple[str, ...]
    description: str
    endian: str = "<"
    sections: tuple[SectionLayout, ...] = ()
    base_voicing: dict = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of SHA-256 firmware verification."""

    verified: bool
    sha256: str
    descriptor: FirmwareDescriptor
    status: str  # "verified" or "unverified"
    matched_version: str = ""


class UnverifiedFirmwareError(ValueError):
    """Raised when an input firmware file's SHA-256 is not in the known-versions registry."""

    def __init__(self, message: str, *, sha256: str, path: str):
        super().__init__(message)
        self.sha256 = sha256
        self.path = path


def _default_sections() -> tuple[SectionLayout, ...]:
    """Standard logical voicing sections extracted from Hammond firmware images."""
    return (
        SectionLayout("wheel_levels", b"WHLV", "u16_lin_q12"),
        SectionLayout("leakage", b"LEAK", "u16_lin_q15"),
        SectionLayout("key_taper", b"TAPR", "i16_cdb"),
        SectionLayout("wave_cycles", b"WAVE", "wave_table"),
        SectionLayout("key_click", b"CLCK", "click_param_or_pcm"),
        SectionLayout("drawbar_law", b"DBLW", "u16_lin_q15"),
        SectionLayout("transistor_combo", b"CMBO", "combo_table"),
        SectionLayout("tonewheel_meta", b"META", "meta_block"),
        SectionLayout("amp_rotary", b"AMPR", "amp_rotary_block"),
        SectionLayout("presets", b"PRST", "preset_table"),
    )


def _xk_base_voicing(*, drive: float = 0.24, crosstalk: float = 0.008, rotary_enabled: bool = True) -> dict:
    """Baseline Organ 0.3.0 voicing defaults for Hammond XK/SK instruments."""
    return {
        "key_taper": cw_models._vintage_key_taper(),
        "leakage": cw_models._uniform_leakage(crosstalk),
        "compartment_crosstalk": crosstalk,
        "perc_cancel_1ft": True,
        "perc_normal_drawbar_drop_db": -3.0,
        "robbing_depth_db": -9.0,
        "out_of_range": "extend",
        "lowest_wheel": 1,
        "foldback_db_per_octave": 0.0,
        "noise_click": 0.95,
        "key_click_model": {
            "contact_bounce": 0.85,
            "bounce_spread_ms": 0.85,
            "transformer_hz": 2200.0,
            "transformer_q": 1.35,
            "transformer_sag": 0.12,
        },
        "amp": {
            "drive": drive,
            "asymmetry": 0.40,
            "sag": 0.22,
            "pre_emphasis_hz": 320.0,
            "tone_lpf_hz": 6000.0,
            "shaper_curve": cw_models._default_shaper_curve(),
        },
        "rotary": cw_models._leslie_122_rotary(enabled=rotary_enabled),
        "combo": cw_models._standard_combo_voicings(),
    }


# Extensible instrument/firmware descriptor table.
DESCRIPTORS: dict[str, FirmwareDescriptor] = {
    "xk4": FirmwareDescriptor(
        id="xk4",
        model="Hammond XK-4",
        family="XK-4",
        version="1.x",
        model_code="XK4",
        color="#b7791f",
        tags=("Hammond", "XK-4", "Tonewheel", "Personal-Use"),
        description="Hammond XK-4 personal voicing imported from user's own firmware update.",
        sections=_default_sections(),
        base_voicing=_xk_base_voicing(drive=0.26, crosstalk=0.008),
    ),
    "xk7": FirmwareDescriptor(
        id="xk7",
        model="Hammond XK-7",
        family="XK-7",
        version="1.x",
        model_code="XK7",
        color="#975a16",
        tags=("Hammond", "XK-7", "Tonewheel", "Personal-Use"),
        description="Hammond XK-7 personal voicing imported from user's own firmware update.",
        sections=_default_sections(),
        base_voicing=_xk_base_voicing(drive=0.28, crosstalk=0.009),
    ),
    "sk-pro": FirmwareDescriptor(
        id="sk-pro",
        model="Hammond SK PRO",
        family="SK",
        version="1.x",
        model_code="SKPRO",
        color="#8b5a2b",
        tags=("Hammond", "SK-PRO", "Tonewheel", "Personal-Use"),
        description="Hammond SK PRO personal voicing imported from user's own firmware update.",
        sections=_default_sections(),
        base_voicing=_xk_base_voicing(drive=0.24, crosstalk=0.007),
    ),
    "skx-pro": FirmwareDescriptor(
        id="skx-pro",
        model="Hammond SKX PRO",
        family="SK",
        version="1.x",
        model_code="SKXPRO",
        color="#744210",
        tags=("Hammond", "SKX-PRO", "Tonewheel", "Personal-Use"),
        description="Hammond SKX PRO personal voicing imported from user's own firmware update.",
        sections=_default_sections(),
        base_voicing=_xk_base_voicing(drive=0.25, crosstalk=0.007),
    ),
}

DESCRIPTOR_ALIASES: dict[str, str] = {
    "xk-4": "xk4",
    "hammond-xk4": "xk4",
    "hammond-xk-4": "xk4",
    "xk-7": "xk7",
    "hammond-xk7": "xk7",
    "hammond-xk-7": "xk7",
    "sk": "sk-pro",
    "skpro": "sk-pro",
    "hammond-sk": "sk-pro",
    "hammond-sk-pro": "sk-pro",
    "skx": "skx-pro",
    "skxpro": "skx-pro",
    "hammond-skx-pro": "skx-pro",
}

# Verified firmware SHA-256 registry: lowercase 64-hex SHA-256 -> (descriptor_id, version_label).
# Populated only with verified public release hashes (never firmware bytes).
KNOWN_FIRMWARE_HASHES: dict[str, tuple[str, str]] = {}


def sha256_bytes(data: bytes) -> str:
    """Return lowercase SHA-256 hex digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def resolve_descriptor(name: str | None) -> FirmwareDescriptor:
    """Resolve a profile/model name or alias to a :class:`FirmwareDescriptor`."""
    if not name:
        return DESCRIPTORS["xk4"]
    key = name.strip().lower().replace("_", "-").replace(" ", "-")
    key = DESCRIPTOR_ALIASES.get(key, key)
    if key not in DESCRIPTORS:
        valid = ", ".join(sorted(DESCRIPTORS))
        raise ValueError(f"unknown Hammond profile {name!r} (expected one of: {valid})")
    return DESCRIPTORS[key]


def descriptor_for_model_code(model_code: str) -> FirmwareDescriptor | None:
    """Match an ASCII model code from a firmware header to a :class:`FirmwareDescriptor`."""
    cleaned = model_code.strip().upper().replace("-", "").replace("_", "").replace(" ", "")
    for desc in DESCRIPTORS.values():
        if desc.model_code.upper() == cleaned:
            return desc
    return None


def base_voicing_copy(desc: FirmwareDescriptor) -> dict:
    """Return a deep copy of the descriptor's baseline Organ 0.3.0 voicing dictionary."""
    return copy.deepcopy(desc.base_voicing)


def supported_models_summary() -> str:
    """Human-readable list of supported Hammond instrument families."""
    return ", ".join(d.model for d in DESCRIPTORS.values())


def verify_firmware(
    data: bytes,
    path: str,
    *,
    allow_unverified: bool = False,
    profile: str | None = None,
    detected_model_code: str | None = None,
    extra_hashes: dict[str, tuple[str, str]] | None = None,
) -> VerificationResult:
    """Verify ``data``'s SHA-256 against the known-versions registry.

    Refuses unrecognized firmware with :class:`UnverifiedFirmwareError` unless
    ``allow_unverified=True`` is explicitly passed (intended for synthetic or
    local experimental testing only).
    """
    digest = sha256_bytes(data)
    lookup = dict(KNOWN_FIRMWARE_HASHES)
    if extra_hashes:
        lookup.update({k.lower(): v for k, v in extra_hashes.items()})

    if digest in lookup:
        desc_id, version_label = lookup[digest]
        desc = resolve_descriptor(profile or desc_id)
        return VerificationResult(
            verified=True,
            sha256=digest,
            descriptor=desc,
            status="verified",
            matched_version=version_label,
        )

    if not allow_unverified:
        supported = supported_models_summary()
        known_count = len(lookup)
        raise UnverifiedFirmwareError(
            f"unrecognized Hammond firmware file: {path}\n"
            f"  SHA-256: {digest}\n"
            f"  This hash does not match any verified firmware version in the registry "
            f"({known_count} registered; supported models: {supported}).\n"
            f"  For safety and integrity, unrecognized firmware files are refused by default.\n"
            f"  Provide an unmodified official Hammond XK-4 / XK-7 / SK update file you downloaded yourself,\n"
            f"  or pass --allow-unverified (optionally with --profile) ONLY for explicit synthetic/local testing.",
            sha256=digest,
            path=path,
        )

    desc = None
    if profile:
        desc = resolve_descriptor(profile)
    elif detected_model_code:
        desc = descriptor_for_model_code(detected_model_code)
    if desc is None:
        desc = DESCRIPTORS["xk4"]

    return VerificationResult(
        verified=False,
        sha256=digest,
        descriptor=desc,
        status="unverified",
        matched_version="unverified",
    )
