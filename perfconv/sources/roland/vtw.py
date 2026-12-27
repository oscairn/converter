"""Roland VTW (Virtual Tone Wheel Organ) parser, packer, and Oscairn Organ converter.

Decodes ``VTW `` / ``VTWa`` tone chunks from Roland ``.SVD`` / ``.svz`` containers into
:class:`VtwTone` and converts them to ``org.oscairn.organ`` (``ORG1`` v9 state with the
``org.oscairn.organ.roland-vtw`` voicing model) plus optional tube overdrive and
VK Rotary (``org.oscairn.rotary`` + ``org.oscairn.rotary.roland-vk-rotary``).
"""
from dataclasses import dataclass, field
import struct

from ... import oscairn, report
from . import svz, zencore

ROLAND_VTW_MODEL_ID = "org.oscairn.organ.roland-vtw"
ROLAND_VTW_ITEM_TYPE = "org.oscairn.organ.voicing"
ROLAND_VTW_MODEL_SHA256 = "d16c6d421aa4249203d7959bbd4d21a8fa9e567334a32ea3c89658d4e7baa587"

WHEEL_TYPES = {
    0: "Vintage 1",
    1: "Vintage 2",
    2: "Solid",
}
WHEEL_TYPE_IDS = {v: k for k, v in WHEEL_TYPES.items()}

VIBRATO_MODES = {
    0: "OFF",
    1: "V1",
    2: "V2",
    3: "V3",
    4: "C1",
    5: "C2",
    6: "C3",
}
VIBRATO_MODE_IDS = {v: k for k, v in VIBRATO_MODES.items()}

OVERDRIVE_TYPES = {
    0: "Tube",
    1: "Warm",
    2: "Aggressive",
}
OVERDRIVE_TYPE_IDS = {v: k for k, v in OVERDRIVE_TYPES.items()}

# org.oscairn.organ parameter indices (plugins/organ/src/params.rs)
_P_PERC_ENABLE = 9
_P_PERC_HARMONIC = 10   # 0 = 2nd, 1 = 3rd
_P_PERC_DECAY = 11      # 0 = fast, 1 = slow
_P_PERC_LEVEL = 12      # 0 = soft, 1 = normal
_P_PERC_TRIGGER = 13    # 0 = single, 1 = multi
_P_VIBRATO = 14         # 0 = off, 1..3 = V1..V3, 4..6 = C1..C3
_P_VOLUME = 15          # 0.0..1.0 (millionths)
_P_PERC_SOURCE = 16     # 0 = wheel, 1 = osc
_P_KEY_CLICK = 17       # 0..10
_P_GENERATOR = 18       # 0 = tonewheel
_P_VOICING = 19         # 0
_P_OUT_OF_RANGE = 20    # 0 = extend, 1 = fold
_P_ROBBING = 21         # -12.0..0.0 dB (millionths)
_P_PERC_CANCEL = 22     # 0 = off (Roland VTW never cancels 1'), 1 = on
_P_PERC_DROP = 23       # -6.0..0.0 dB (millionths; Roland VTW normal = -5.36 dB)
_P_MODEL_COMPAT = 24    # retired compatibility slot

# Little-endian binary payload layout for VTW / VTWa chunks:
# 16s name
# B wheel_type, B leakage (0..127), 9B drawbars (0..8)
# B key_click_on (0..127), B key_click_off (0..127)
# B perc_on, B perc_harmonic (0=2nd,1=3rd), B perc_decay (0=fast,1=slow), B perc_level (0=soft,1=normal), B perc_trigger (0=single,1=multi)
# B vibrato_chorus (0=OFF, 1..3=V1..V3, 4..6=C1..C3)
# B od_on, B od_type (0=Tube,1=Warm,2=Aggressive), B od_drive (0..127), B od_tone (0..127)
# B rotary_on, B rotary_fast, B rotary_brake, B rotary_woofer_slow, B rotary_woofer_fast,
# B rotary_tweeter_slow, B rotary_tweeter_fast, B rotary_balance (0..127, 64=even), B rotary_mic_dist (0..127)
# B level (0..127), b pan (-63..63)
_VTW_FMT = "<16sBB9B2B5BB4B9BBb"
_VTW_SIZE = struct.calcsize(_VTW_FMT)


@dataclass
class VtwTone:
    """Typed IR for a Roland VTW (Virtual Tone Wheel) Organ tone."""

    name: str = "VTW Organ"
    wheel_type: str = "Vintage 1"
    leakage_level: int = 24
    drawbars: tuple[int, ...] = (8, 8, 8, 0, 0, 0, 0, 0, 0)
    key_click_on: int = 40
    key_click_off: int = 24
    perc_on: bool = False
    perc_harmonic: str = "2nd"      # "2nd" or "3rd"
    perc_decay: str = "Fast"        # "Fast" or "Slow"
    perc_level: str = "Soft"        # "Soft" or "Normal"
    perc_trigger: str = "Single"    # "Single" or "Multi"
    vibrato_chorus: str = "OFF"     # "OFF", "V1".."V3", "C1".."C3"
    od_on: bool = False
    od_type: str = "Tube"
    od_drive: int = 32
    od_tone: int = 64
    rotary_on: bool = True
    rotary_fast: bool = False
    rotary_brake: bool = False
    rotary_woofer_slow: int = 40    # 0..127 -> ~0.3..1.5 Hz
    rotary_woofer_fast: int = 80    # 0..127 -> ~4.0..8.5 Hz
    rotary_tweeter_slow: int = 45   # 0..127 -> ~0.3..1.5 Hz
    rotary_tweeter_fast: int = 86   # 0..127 -> ~4.5..9.0 Hz
    rotary_balance: int = 64        # 0..127 (0=woofer, 64=even, 127=horn)
    rotary_mic_dist: int = 64       # 0..127 (stereo spread / mic distance)
    level: int = 100
    pan: int = 0
    mfx: zencore.MfxBlock = field(default_factory=zencore.MfxBlock)


def _clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def _lin(v: float, lo: float, hi: float, out_lo: float, out_hi: float) -> float:
    t = max(0.0, min(1.0, (v - lo) / (hi - lo))) if hi != lo else 0.0
    return out_lo + t * (out_hi - out_lo)


def _ascii(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()


def _pad_ascii(text: str, size: int) -> bytes:
    return text.encode("ascii", errors="replace")[:size].ljust(size, b"\x00")


def parse_vtw(data: bytes, default_name: str = "") -> VtwTone:
    """Parse a ``VTW `` / ``VTWa`` chunk payload into a :class:`VtwTone`."""
    if len(data) < _VTW_SIZE:
        raise svz.SvzFormatError(f"VTW chunk too short ({len(data)} < {_VTW_SIZE})")
    fields = struct.unpack_from(_VTW_FMT, data, 0)
    raw_name = fields[0]
    wheel_id = fields[1]
    leakage = fields[2]
    drawbars = tuple(_clamp(d, 0, 8) for d in fields[3:12])
    (click_on, click_off, perc_on, perc_harm, perc_dec, perc_lvl, perc_trig,
     vib, od_on, od_type, od_drive, od_tone,
     rot_on, rot_fast, rot_brake, rw_slow, rw_fast, rt_slow, rt_fast, rot_bal, rot_mic,
     level, pan) = fields[12:]

    mfx = zencore.MfxBlock()
    if len(data) > _VTW_SIZE:
        # Optional trailing MFXa sub-chunk
        tail = data[_VTW_SIZE:]
        if len(tail) >= 8 and tail[:4] == b"MFXa":
            mfx_size = struct.unpack_from("<I", tail, 4)[0]
            if 8 + mfx_size <= len(tail):
                mfx = zencore._decode_mfx(tail[8:8 + mfx_size])

    return VtwTone(
        name=_ascii(raw_name) or default_name or "VTW Organ",
        wheel_type=WHEEL_TYPES.get(wheel_id, "Vintage 1"),
        leakage_level=_clamp(leakage, 0, 127),
        drawbars=drawbars,
        key_click_on=_clamp(click_on, 0, 127),
        key_click_off=_clamp(click_off, 0, 127),
        perc_on=bool(perc_on),
        perc_harmonic="3rd" if perc_harm else "2nd",
        perc_decay="Slow" if perc_dec else "Fast",
        perc_level="Normal" if perc_lvl else "Soft",
        perc_trigger="Multi" if perc_trig else "Single",
        vibrato_chorus=VIBRATO_MODES.get(vib, "OFF"),
        od_on=bool(od_on),
        od_type=OVERDRIVE_TYPES.get(od_type, "Tube"),
        od_drive=_clamp(od_drive, 0, 127),
        od_tone=_clamp(od_tone, 0, 127),
        rotary_on=bool(rot_on),
        rotary_fast=bool(rot_fast),
        rotary_brake=bool(rot_brake),
        rotary_woofer_slow=_clamp(rw_slow, 0, 127),
        rotary_woofer_fast=_clamp(rw_fast, 0, 127),
        rotary_tweeter_slow=_clamp(rt_slow, 0, 127),
        rotary_tweeter_fast=_clamp(rt_fast, 0, 127),
        rotary_balance=_clamp(rot_bal, 0, 127),
        rotary_mic_dist=_clamp(rot_mic, 0, 127),
        level=_clamp(level, 0, 127),
        pan=_clamp(pan, -63, 63),
        mfx=mfx,
    )


def pack_vtw(tone: VtwTone) -> bytes:
    """Serialize a :class:`VtwTone` into a ``VTW `` chunk payload."""
    bars = tuple(_clamp(tone.drawbars[i] if i < len(tone.drawbars) else 0, 0, 8) for i in range(9))
    head = struct.pack(
        _VTW_FMT,
        _pad_ascii(tone.name, 16),
        WHEEL_TYPE_IDS.get(tone.wheel_type, 0),
        _clamp(tone.leakage_level, 0, 127),
        *bars,
        _clamp(tone.key_click_on, 0, 127),
        _clamp(tone.key_click_off, 0, 127),
        1 if tone.perc_on else 0,
        1 if tone.perc_harmonic == "3rd" else 0,
        1 if tone.perc_decay == "Slow" else 0,
        1 if tone.perc_level == "Normal" else 0,
        1 if tone.perc_trigger == "Multi" else 0,
        VIBRATO_MODE_IDS.get(tone.vibrato_chorus, 0),
        1 if tone.od_on else 0,
        OVERDRIVE_TYPE_IDS.get(tone.od_type, 0),
        _clamp(tone.od_drive, 0, 127),
        _clamp(tone.od_tone, 0, 127),
        1 if tone.rotary_on else 0,
        1 if tone.rotary_fast else 0,
        1 if tone.rotary_brake else 0,
        _clamp(tone.rotary_woofer_slow, 0, 127),
        _clamp(tone.rotary_woofer_fast, 0, 127),
        _clamp(tone.rotary_tweeter_slow, 0, 127),
        _clamp(tone.rotary_tweeter_fast, 0, 127),
        _clamp(tone.rotary_balance, 0, 127),
        _clamp(tone.rotary_mic_dist, 0, 127),
        _clamp(tone.level, 0, 127),
        _clamp(tone.pan, -63, 63),
    )
    if tone.mfx and not tone.mfx.bypass and tone.mfx.mfx_type != 0:
        return head + svz.pack_chunk("MFXa", zencore._encode_mfx(tone.mfx))
    return head


def encode_organ_state(values: list, model_id: str = ROLAND_VTW_MODEL_ID,
                       model_sha256: str = ROLAND_VTW_MODEL_SHA256) -> bytes:
    """Encode an ``ORG1`` v9 binary state for ``org.oscairn.organ`` with voicing model reference."""
    from ... import organ
    words = [round(x * 1_000_000) & 0xFFFFFFFF if i in organ.CONTINUOUS else int(x) for i, x in enumerate(values)]
    mid = model_id.encode("utf-8")
    msha = model_sha256.encode("utf-8")
    return (
        organ.STATE_MAGIC
        + struct.pack(f"<I{len(words)}I", organ.STATE_VERSION, *words)
        + struct.pack("<I", len(mid)) + mid
        + struct.pack("<I", len(msha)) + msha
    )


def _build_vk_rotary(tone: VtwTone, plugins, part_report: dict):
    """Build a VK Rotary (``org.oscairn.rotary`` + ``org.oscairn.rotary.roland-vk-rotary``) node."""
    from ... import effects
    from . import mfx as roland_mfx
    fast = 1.0 if tone.rotary_fast else 0.0
    brake = 1.0 if tone.rotary_brake else 0.0
    horn_slow = _lin(tone.rotary_tweeter_slow, 0, 127, 0.3, 1.5)
    horn_fast = _lin(tone.rotary_tweeter_fast, 0, 127, 4.5, 9.0)
    drum_slow = _lin(tone.rotary_woofer_slow, 0, 127, 0.3, 1.5)
    drum_fast = _lin(tone.rotary_woofer_fast, 0, 127, 4.0, 8.5)
    # Balance: 0=woofer heavy, 64=even (1.0/1.0), 127=horn heavy
    bal = (tone.rotary_balance - 64) / 63.0
    horn_lvl = max(0.2, min(1.5, 1.0 + 0.5 * bal))
    drum_lvl = max(0.2, min(1.5, 1.0 - 0.5 * bal))
    spread = _lin(tone.rotary_mic_dist, 0, 127, 0.2, 1.0)
    drive = _lin(tone.od_drive, 0, 127, 0.0, 1.0) if tone.od_on else 0.0
    tone_val = _lin(tone.od_tone, 0, 127, 0.0, 1.0) if tone.od_on else 0.5
    if tone.od_on and tone.od_type == "Aggressive":
        drive = min(1.0, drive * 1.15)
    elif tone.od_on and tone.od_type == "Warm":
        tone_val = max(0.0, tone_val * 0.85)

    if plugins is not None and plugins.available(effects.ROTARY):
        vals = [
            fast, brake, horn_lvl, drum_lvl,
            horn_slow, horn_fast, 1.84, 1.84,
            drum_slow, drum_fast, 3.0, 3.0,
            spread, spread, 180.0, 0.0, 0.0,
            drive, tone_val,
        ]
        st, m_assets, m_choices = roland_mfx._roland_model_state("vk_rotary", 0, vals, plugins)
        report.add(part_report, report.CONVERTED, "VTW", "VK Rotary")
        if tone.od_on:
            report.add(part_report, report.CONVERTED, "VTW", f"Overdrive ({tone.od_type})")
        return roland_mfx.MappedEffect(
            effects.ROTARY, "VK Rotary", st, m_assets, m_choices, "insertion-a", 1, (0.0, 1.0),
        )

    # Fallback to tremolo-rotary if dedicated rotary plugin is unavailable
    vals = [fast, drum_slow, horn_slow, drum_fast, horn_fast, 3.0, 1.8, 70.0, 80.0, 0.0, 100.0, 0.0, 8000.0, 0.0, 120.0]
    report.add(part_report, report.APPROXIMATED, "VTW", "VK Rotary", "fallback to Rotary A")
    return roland_mfx.MappedEffect(
        effects.TREMOLO_ROTARY, "VK Rotary",
        roland_mfx._text_state(effects.TREMOLO_ROTARY, effects.ROTARY_A, vals),
        [], [], "insertion-a", (effects.ROTARY_A << 8) | 0, (0.0, 1.0),
    )


def convert_vtw_tone(tone: VtwTone, plugins, part_report: dict, with_effects: bool = True) -> dict:
    """Convert a :class:`VtwTone` into an ``org.oscairn.organ`` node descriptor and effect chain."""
    from ... import organ
    from . import mfx as roland_mfx
    part_report["target"] = "org.oscairn.organ"
    vals = list(organ.DEFAULTS)

    # 9 Drawbars (0..8)
    for i in range(9):
        vals[i] = _clamp(tone.drawbars[i] if i < len(tone.drawbars) else 0, 0, 8)
    report.add(part_report, report.CONVERTED, "VTW", "Drawbars")

    # Percussion
    vals[_P_PERC_ENABLE] = 1 if tone.perc_on else 0
    vals[_P_PERC_HARMONIC] = 1 if tone.perc_harmonic == "3rd" else 0
    vals[_P_PERC_DECAY] = 1 if tone.perc_decay == "Slow" else 0
    vals[_P_PERC_LEVEL] = 1 if tone.perc_level == "Normal" else 0
    vals[_P_PERC_TRIGGER] = 1 if tone.perc_trigger == "Multi" else 0
    vals[_P_PERC_SOURCE] = 0
    vals[_P_PERC_CANCEL] = 0       # Roland VTW does not cancel 1' bar
    vals[_P_PERC_DROP] = -5.36     # Measured Roland VTW normal percussion drawbar drop
    report.add(part_report, report.CONVERTED, "VTW", "Percussion")

    # Vibrato / Chorus (OFF, V1-V3, C1-C3)
    vals[_P_VIBRATO] = VIBRATO_MODE_IDS.get(tone.vibrato_chorus, 0)
    report.add(part_report, report.CONVERTED, "VTW", "Vibrato/Chorus")

    # Key Click (0..127 -> 0..10, weighted on key-on + key-off click)
    click_combined = 0.75 * tone.key_click_on + 0.25 * tone.key_click_off
    vals[_P_KEY_CLICK] = _clamp(round(click_combined * 10.0 / 127.0), 0, 10)
    report.add(part_report, report.CONVERTED, "VTW", "Key Click")

    # Volume, generator, robbing
    vals[_P_VOLUME] = round(_lin(tone.level, 0, 127, 0.0, 1.0), 4)
    vals[_P_GENERATOR] = 0
    vals[_P_VOICING] = 0
    vals[_P_OUT_OF_RANGE] = 0
    vals[_P_ROBBING] = -9.0
    vals[_P_MODEL_COMPAT] = 0

    # Leakage & Wheel Type (carried via org.oscairn.organ.roland-vtw voicing model)
    if tone.leakage_level > 0 or tone.wheel_type != "Vintage 1":
        report.add(
            part_report, report.APPROXIMATED, "VTW", "Leakage/WheelType",
            f"wheel={tone.wheel_type}, leakage={tone.leakage_level} carried by {ROLAND_VTW_MODEL_ID} voicing model",
            tone.leakage_level,
        )
    else:
        report.add(part_report, report.CONVERTED, "VTW", "Leakage/WheelType")

    state_bytes = encode_organ_state(vals, ROLAND_VTW_MODEL_ID, ROLAND_VTW_MODEL_SHA256)
    organ_assets = [oscairn.model_asset(ROLAND_VTW_ITEM_TYPE, ROLAND_VTW_MODEL_ID, ROLAND_VTW_MODEL_SHA256)]
    organ_choices = [{"picker": "voicing", "type": ROLAND_VTW_ITEM_TYPE, "id": ROLAND_VTW_MODEL_ID, "sha256": ROLAND_VTW_MODEL_SHA256}]

    # Effect chain: VK Rotary (with built-in tube overdrive) or standalone Overdrive, plus optional MFX
    fx_chain: list[roland_mfx.MappedEffect] = []
    if with_effects:
        if tone.rotary_on:
            rot = _build_vk_rotary(tone, plugins, part_report)
            if rot is not None:
                fx_chain.append(rot)
        elif tone.od_on:
            # Direct organ + tube overdrive (no rotary) -> Tube Preamp / OD-1
            od_mfx = zencore.MfxBlock(
                mfx_type=17 if tone.od_type == "Aggressive" else 27,
                mfx_name=f"VTW {tone.od_type} Overdrive",
                bypass=False,
                params=(tone.od_drive, tone.od_tone, 100, 64),
            )
            mapped_od = roland_mfx.convert_mfx(od_mfx, plugins, part_report, role="insertion-a")
            if mapped_od is not None:
                fx_chain.append(mapped_od)

        if tone.mfx and not tone.mfx.bypass and tone.mfx.mfx_type != 0:
            role = "insertion-b" if fx_chain else "insertion-a"
            mapped_mfx = roland_mfx.convert_mfx(tone.mfx, plugins, part_report, role=role)
            if mapped_mfx is not None:
                fx_chain.append(mapped_mfx)

    return {
        "engine": "VTW",
        "plugin_id": organ.PLUGIN_ID,
        "plugin_version": plugins.version(organ.PLUGIN_ID),
        "name": tone.name,
        "category": "Organ",
        "level": _clamp(tone.level, 0, 127) / 127.0,
        "pan": max(-1.0, min(1.0, tone.pan / 63.0)),
        "state": state_bytes,
        "assets_refs": organ_assets,
        "item_choices": organ_choices,
        "pooled": plugins.pooled(organ.PLUGIN_ID),
        "fx_chain": fx_chain,
        "archive_assets": {},
    }
