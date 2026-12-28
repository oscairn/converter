"""Pure-Python stdlib parser for classic Roland analog MIDI SysEx dumps (JUNO-106 & JX-8P).

Supports standard publicly documented 1984/1985 Roland MIDI SysEx patch formats:

- **JUNO-106** (1984):
  - 23-byte message: ``F0 41 30/31/32 <ch> <18 data bytes> F7``
  - 24-byte message: ``F0 41 30/31/32 <ch> <patch_num> <18 data bytes> F7``
  - Supports single patches and multi-patch concatenated ``.syx`` banks.

- **JX-8P** (1985):
  - 67-byte APR/IPR message: ``F0 41 35/36 <ch> 21 20 01 <59 data bytes> F7``
  - 68-byte bank message: ``F0 41 35/36 <ch> 21 20 01 <patch_num> <59 data bytes> F7``
  - Supports single patches and multi-patch concatenated ``.syx`` banks.
"""
from dataclasses import dataclass, field

ROLAND_MANUFACTURER_ID = 0x41

JUNO106_MSG_TYPES = frozenset({0x30, 0x31, 0x32})
JUNO106_DATA_LEN = 18

JX8P_MSG_TYPES = frozenset({0x35, 0x36})
JX8P_FORMAT_ID = (0x21, 0x20, 0x01)
JX8P_DATA_LEN = 59

JX8P_RANGES = (16, 8, 4, 2)
JX8P_WAVES = ("Noise", "Square", "Pulse", "Saw")
JX8P_WAVE_IDS = {name: idx for idx, name in enumerate(JX8P_WAVES)}
JX8P_CROSSMODS = ("Off", "Sync 1", "Sync 2", "XMod")
JX8P_LFO_WAVES = ("Random", "Square", "Sine")
JX8P_LFO_WAVE_IDS = {name: idx for idx, name in enumerate(JX8P_LFO_WAVES)}


def _clamp(v: int, lo: int, hi: int) -> int:
    return hi if v > hi else lo if v < lo else int(v)


def _clean_ascii(raw: bytes, fallback: str) -> str:
    text = "".join(chr(b) if 32 <= b <= 126 else " " for b in raw).strip()
    return text or fallback


def _decode_4step(byte_val: int) -> int:
    """Decode a JX-8P 4-step 7-bit parameter (0..31 -> 0, 32..63 -> 1, 64..95 -> 2, 96..127 -> 3)."""
    return _clamp((byte_val & 0x7F) >> 5, 0, 3)


def _encode_4step(step: int) -> int:
    """Encode a 0..3 step into a JX-8P 7-bit parameter byte (0x00, 0x20, 0x40, 0x60)."""
    return _clamp(step, 0, 3) << 5


def juno106_patch_label(patch_num: int) -> str:
    """Format a 0..127 JUNO-106 patch number as ``A11``..``A88`` / ``B11``..``B88``."""
    p = _clamp(patch_num, 0, 127)
    group = "A" if p < 64 else "B"
    idx = p % 64
    bank = (idx // 8) + 1
    slot = (idx % 8) + 1
    return f"{group}{bank}{slot}"


@dataclass(frozen=True)
class Juno106Patch:
    """Decoded Roland JUNO-106 patch (18 data bytes)."""

    name: str
    channel: int = 0
    patch_num: int | None = None

    # LFO
    lfo_rate: int = 48            # 0..127
    lfo_delay: int = 0            # 0..127

    # DCO
    dco_lfo_depth: int = 0        # 0..127
    dco_pwm_depth: int = 0        # 0..127
    dco_noise_level: int = 0      # 0..127
    dco_sub_level: int = 0        # 0..127
    dco_range: int = 8            # 16, 8, or 4 (feet)
    pulse_on: bool = False
    saw_on: bool = True
    pwm_manual: bool = False      # False = LFO, True = Manual

    # HPF & VCF
    hpf_step: int = 1             # 0=Boost, 1=Flat, 2=Mid HPF, 3=High HPF
    vcf_cutoff: int = 96          # 0..127
    vcf_resonance: int = 0        # 0..127
    vcf_env_depth: int = 32       # 0..127
    vcf_env_inverted: bool = False
    vcf_lfo_depth: int = 0        # 0..127
    vcf_key_follow: int = 64      # 0..127

    # VCA & ADSR
    vca_level: int = 100          # 0..127
    vca_gate_mode: bool = False   # False = ENV, True = GATE
    env_attack: int = 0           # 0..127
    env_decay: int = 48           # 0..127
    env_sustain: int = 80         # 0..127
    env_release: int = 32         # 0..127

    # BBD Chorus
    chorus_mode: int = 0          # 0 = Off, 1 = Chorus I, 2 = Chorus II


@dataclass(frozen=True)
class Jx8pPatch:
    """Decoded Roland JX-8P patch (59 data bytes)."""

    name: str
    channel: int = 0
    patch_num: int | None = None

    # DCO 1
    dco1_range: int = 1           # 0=16', 1=8', 2=4', 3=2'
    dco1_wave: str = "Saw"        # Noise, Square, Pulse, Saw
    dco1_tune: int = 64           # 0..127 (center 64)
    dco1_lfo_depth: int = 0       # 0..127
    dco1_env_depth: int = 0       # 0..127

    # DCO 2
    dco2_range: int = 1           # 0=16', 1=8', 2=4', 3=2'
    dco2_wave: str = "Saw"        # Noise, Square, Pulse, Saw
    dco2_crossmod: int = 0        # 0=Off, 1=Sync 1, 2=Sync 2, 3=XMod
    dco2_tune: int = 64           # 0..127 (-12..+12 semitones, center 64)
    dco2_fine_tune: int = 64      # 0..127 (-50..+50 cents, center 64)
    dco2_lfo_depth: int = 0       # 0..127
    dco2_env_depth: int = 0       # 0..127

    # DCO Mod
    dco_dynamics: int = 0         # 0..3
    dco_env_mode: int = 3         # 0=ENV2 inv, 1=ENV2 norm, 2=ENV1 inv, 3=ENV1 norm

    # Mixer
    mix_dco1: int = 110           # 0..127
    mix_dco2: int = 100           # 0..127
    mix_env_depth: int = 0        # 0..127
    mix_dynamics: int = 0         # 0..3
    mix_env_mode: int = 3         # 0..3

    # HPF & VCF
    hpf_step: int = 0             # 0..3 (0=Off)
    vcf_cutoff: int = 88          # 0..127
    vcf_resonance: int = 16       # 0..127
    vcf_lfo_depth: int = 0        # 0..127
    vcf_env_depth: int = 32       # 0..127
    vcf_key_follow: int = 64      # 0..127
    vcf_dynamics: int = 1         # 0..3
    vcf_env_mode: int = 3         # 0=ENV2 inv, 1=ENV2 norm, 2=ENV1 inv, 3=ENV1 norm

    # VCA & Chorus
    vca_level: int = 100          # 0..127
    vca_dynamics: int = 1         # 0..3
    vca_gate_mode: bool = False   # False = ENV-2, True = GATE
    chorus_mode: int = 0          # 0=Off, 1=Chorus I, 2=Chorus II

    # LFO
    lfo_wave: str = "Sine"        # Random, Square, Sine
    lfo_delay: int = 0            # 0..127
    lfo_rate: int = 48            # 0..127

    # ENV 1 (typically Filter / Pitch)
    env1_attack: int = 8          # 0..127
    env1_decay: int = 56          # 0..127
    env1_sustain: int = 64        # 0..127
    env1_release: int = 40        # 0..127
    env1_key_follow: int = 0      # 0..3

    # ENV 2 (typically Amp / secondary)
    env2_attack: int = 8          # 0..127
    env2_decay: int = 48          # 0..127
    env2_sustain: int = 104       # 0..127
    env2_release: int = 44        # 0..127
    env2_key_follow: int = 0      # 0..3


@dataclass
class SysexBank:
    """Result of parsing one ``.syx`` file containing JUNO-106 and/or JX-8P patches."""

    patches: list[Juno106Patch | Jx8pPatch] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skipped_messages: int = 0


def parse_juno106_data(
    payload: bytes,
    *,
    channel: int = 0,
    patch_num: int | None = None,
    fallback_index: int = 1,
) -> Juno106Patch:
    """Decode an 18-byte JUNO-106 patch payload into :class:`Juno106Patch`."""
    if len(payload) != JUNO106_DATA_LEN:
        raise ValueError(f"JUNO-106 payload must be {JUNO106_DATA_LEN} bytes, got {len(payload)}")

    b = [x & 0x7F for x in payload]
    sw1 = b[16]
    sw2 = b[17]

    # Switches 1: bits 0..2 = 16'/8'/4', bit 3 = Pulse, bit 4 = Saw,
    # bit 5 = Chorus OFF (0=ON, 1=OFF), bit 6 = Chorus Level (0=II, 1=I)
    if sw1 & 0x01:
        dco_range = 16
    elif sw1 & 0x04:
        dco_range = 4
    else:
        dco_range = 8

    pulse_on = bool(sw1 & 0x08)
    saw_on = bool(sw1 & 0x10)
    chorus_off = bool(sw1 & 0x20)
    if chorus_off:
        chorus_mode = 0
    else:
        chorus_mode = 1 if (sw1 & 0x40) else 2

    # Switches 2: bit 0 = PWM Manual, bit 1 = VCF ENV Polarity (1=Neg),
    # bit 2 = VCA Gate (1=Gate), bits 3..4 = HPF (00=3, 01=2, 10=1, 11=0)
    pwm_manual = bool(sw2 & 0x01)
    vcf_env_inverted = bool(sw2 & 0x02)
    vca_gate_mode = bool(sw2 & 0x04)
    hpf_step = 3 - ((sw2 >> 3) & 0x03)

    if patch_num is not None:
        name = f"JUNO-106 {juno106_patch_label(patch_num)}"
    else:
        name = f"JUNO-106 Patch {fallback_index:02d}"

    return Juno106Patch(
        name=name,
        channel=channel & 0x0F,
        patch_num=patch_num,
        lfo_rate=b[0],
        lfo_delay=b[1],
        dco_lfo_depth=b[2],
        dco_pwm_depth=b[3],
        dco_noise_level=b[4],
        vcf_cutoff=b[5],
        vcf_resonance=b[6],
        vcf_env_depth=b[7],
        vcf_lfo_depth=b[8],
        vcf_key_follow=b[9],
        vca_level=b[10],
        env_attack=b[11],
        env_decay=b[12],
        env_sustain=b[13],
        env_release=b[14],
        dco_sub_level=b[15],
        dco_range=dco_range,
        pulse_on=pulse_on,
        saw_on=saw_on,
        pwm_manual=pwm_manual,
        hpf_step=hpf_step,
        vcf_env_inverted=vcf_env_inverted,
        vca_gate_mode=vca_gate_mode,
        chorus_mode=chorus_mode,
    )


def encode_juno106_syx(
    patch: Juno106Patch,
    *,
    msg_type: int = 0x30,
    include_patch_num: bool = True,
) -> bytes:
    """Encode a :class:`Juno106Patch` into a standard 23- or 24-byte Roland JUNO-106 SysEx message."""
    if msg_type not in JUNO106_MSG_TYPES:
        raise ValueError(f"unsupported JUNO-106 SysEx message type 0x{msg_type:02X}")

    range_bit = {16: 0x01, 8: 0x02, 4: 0x04}.get(patch.dco_range, 0x02)
    sw1 = range_bit
    if patch.pulse_on:
        sw1 |= 0x08
    if patch.saw_on:
        sw1 |= 0x10
    if patch.chorus_mode == 0:
        sw1 |= 0x20
    elif patch.chorus_mode == 1:
        sw1 |= 0x40  # bit 5 = 0 (ON), bit 6 = 1 (Chorus I)
    # chorus_mode == 2 -> bit 5 = 0 (ON), bit 6 = 0 (Chorus II)

    sw2 = 0
    if patch.pwm_manual:
        sw2 |= 0x01
    if patch.vcf_env_inverted:
        sw2 |= 0x02
    if patch.vca_gate_mode:
        sw2 |= 0x04
    sw2 |= (3 - _clamp(patch.hpf_step, 0, 3)) << 3

    body = bytes([
        _clamp(patch.lfo_rate, 0, 127),
        _clamp(patch.lfo_delay, 0, 127),
        _clamp(patch.dco_lfo_depth, 0, 127),
        _clamp(patch.dco_pwm_depth, 0, 127),
        _clamp(patch.dco_noise_level, 0, 127),
        _clamp(patch.vcf_cutoff, 0, 127),
        _clamp(patch.vcf_resonance, 0, 127),
        _clamp(patch.vcf_env_depth, 0, 127),
        _clamp(patch.vcf_lfo_depth, 0, 127),
        _clamp(patch.vcf_key_follow, 0, 127),
        _clamp(patch.vca_level, 0, 127),
        _clamp(patch.env_attack, 0, 127),
        _clamp(patch.env_decay, 0, 127),
        _clamp(patch.env_sustain, 0, 127),
        _clamp(patch.env_release, 0, 127),
        _clamp(patch.dco_sub_level, 0, 127),
        sw1 & 0x7F,
        sw2 & 0x7F,
    ])
    header = bytes([0xF0, ROLAND_MANUFACTURER_ID, msg_type, patch.channel & 0x0F])
    if include_patch_num:
        pnum = 0 if patch.patch_num is None else _clamp(patch.patch_num, 0, 127)
        header += bytes([pnum])
    return header + body + b"\xF7"


def parse_jx8p_data(
    payload: bytes,
    *,
    channel: int = 0,
    patch_num: int | None = None,
    fallback_index: int = 1,
) -> Jx8pPatch:
    """Decode a 59-byte JX-8P APR patch payload into :class:`Jx8pPatch`."""
    if len(payload) != JX8P_DATA_LEN:
        raise ValueError(f"JX-8P payload must be {JX8P_DATA_LEN} bytes, got {len(payload)}")

    b = [x & 0x7F for x in payload]
    fallback = f"JX-8P Patch {fallback_index:02d}"
    name = _clean_ascii(bytes(b[0:10]), fallback)

    chorus_step = _decode_4step(b[43])
    chorus_mode = 0 if chorus_step == 0 else (1 if chorus_step == 1 else 2)

    lfo_step = _decode_4step(b[44])
    lfo_wave = "Random" if lfo_step == 0 else ("Square" if lfo_step == 1 else "Sine")

    # Byte 58: VCA Mode (0..63 = Gate, 64..127 = ENV-2)
    vca_gate_mode = b[58] < 64

    return Jx8pPatch(
        name=name,
        channel=channel & 0x0F,
        patch_num=patch_num,
        dco1_range=_decode_4step(b[11]),
        dco1_wave=JX8P_WAVES[_decode_4step(b[12])],
        dco1_tune=b[13],
        dco1_lfo_depth=b[14],
        dco1_env_depth=b[15],
        dco2_range=_decode_4step(b[16]),
        dco2_wave=JX8P_WAVES[_decode_4step(b[17])],
        dco2_crossmod=_decode_4step(b[18]),
        dco2_tune=b[19],
        dco2_fine_tune=b[20],
        dco2_lfo_depth=b[21],
        dco2_env_depth=b[22],
        dco_dynamics=_decode_4step(b[26]),
        dco_env_mode=_decode_4step(b[27]),
        mix_dco1=b[28],
        mix_dco2=b[29],
        mix_env_depth=b[30],
        mix_dynamics=_decode_4step(b[31]),
        mix_env_mode=_decode_4step(b[32]),
        hpf_step=_decode_4step(b[33]),
        vcf_cutoff=b[34],
        vcf_resonance=b[35],
        vcf_lfo_depth=b[36],
        vcf_env_depth=b[37],
        vcf_key_follow=b[38],
        vcf_dynamics=_decode_4step(b[39]),
        vcf_env_mode=_decode_4step(b[40]),
        vca_level=b[41],
        vca_dynamics=_decode_4step(b[42]),
        vca_gate_mode=vca_gate_mode,
        chorus_mode=chorus_mode,
        lfo_wave=lfo_wave,
        lfo_delay=b[45],
        lfo_rate=b[46],
        env1_attack=b[47],
        env1_decay=b[48],
        env1_sustain=b[49],
        env1_release=b[50],
        env1_key_follow=_decode_4step(b[51]),
        env2_attack=b[52],
        env2_decay=b[53],
        env2_sustain=b[54],
        env2_release=b[55],
        env2_key_follow=_decode_4step(b[56]),
    )


def encode_jx8p_syx(
    patch: Jx8pPatch,
    *,
    msg_type: int = 0x35,
    include_patch_num: bool = False,
) -> bytes:
    """Encode a :class:`Jx8pPatch` into a standard 67-byte (or 68-byte) Roland JX-8P SysEx message."""
    if msg_type not in JX8P_MSG_TYPES:
        raise ValueError(f"unsupported JX-8P SysEx message type 0x{msg_type:02X}")

    name_bytes = patch.name.encode("ascii", errors="replace")[:10].ljust(10, b" ")
    body = bytearray(JX8P_DATA_LEN)
    body[0:10] = name_bytes
    body[10] = 0
    body[11] = _encode_4step(patch.dco1_range)
    body[12] = _encode_4step(JX8P_WAVE_IDS.get(patch.dco1_wave, 3))
    body[13] = _clamp(patch.dco1_tune, 0, 127)
    body[14] = _clamp(patch.dco1_lfo_depth, 0, 127)
    body[15] = _clamp(patch.dco1_env_depth, 0, 127)
    body[16] = _encode_4step(patch.dco2_range)
    body[17] = _encode_4step(JX8P_WAVE_IDS.get(patch.dco2_wave, 3))
    body[18] = _encode_4step(patch.dco2_crossmod)
    body[19] = _clamp(patch.dco2_tune, 0, 127)
    body[20] = _clamp(patch.dco2_fine_tune, 0, 127)
    body[21] = _clamp(patch.dco2_lfo_depth, 0, 127)
    body[22] = _clamp(patch.dco2_env_depth, 0, 127)
    body[23] = 0
    body[24] = 0
    body[25] = 0
    body[26] = _encode_4step(patch.dco_dynamics)
    body[27] = _encode_4step(patch.dco_env_mode)
    body[28] = _clamp(patch.mix_dco1, 0, 127)
    body[29] = _clamp(patch.mix_dco2, 0, 127)
    body[30] = _clamp(patch.mix_env_depth, 0, 127)
    body[31] = _encode_4step(patch.mix_dynamics)
    body[32] = _encode_4step(patch.mix_env_mode)
    body[33] = _encode_4step(patch.hpf_step)
    body[34] = _clamp(patch.vcf_cutoff, 0, 127)
    body[35] = _clamp(patch.vcf_resonance, 0, 127)
    body[36] = _clamp(patch.vcf_lfo_depth, 0, 127)
    body[37] = _clamp(patch.vcf_env_depth, 0, 127)
    body[38] = _clamp(patch.vcf_key_follow, 0, 127)
    body[39] = _encode_4step(patch.vcf_dynamics)
    body[40] = _encode_4step(patch.vcf_env_mode)
    body[41] = _clamp(patch.vca_level, 0, 127)
    body[42] = _encode_4step(patch.vca_dynamics)
    body[43] = _encode_4step(_clamp(patch.chorus_mode, 0, 2))
    body[44] = _encode_4step(JX8P_LFO_WAVE_IDS.get(patch.lfo_wave, 2))
    body[45] = _clamp(patch.lfo_delay, 0, 127)
    body[46] = _clamp(patch.lfo_rate, 0, 127)
    body[47] = _clamp(patch.env1_attack, 0, 127)
    body[48] = _clamp(patch.env1_decay, 0, 127)
    body[49] = _clamp(patch.env1_sustain, 0, 127)
    body[50] = _clamp(patch.env1_release, 0, 127)
    body[51] = _encode_4step(patch.env1_key_follow)
    body[52] = _clamp(patch.env2_attack, 0, 127)
    body[53] = _clamp(patch.env2_decay, 0, 127)
    body[54] = _clamp(patch.env2_sustain, 0, 127)
    body[55] = _clamp(patch.env2_release, 0, 127)
    body[56] = _encode_4step(patch.env2_key_follow)
    body[57] = 0
    body[58] = 0x00 if patch.vca_gate_mode else 0x40

    header = bytes([0xF0, ROLAND_MANUFACTURER_ID, msg_type, patch.channel & 0x0F, *JX8P_FORMAT_ID])
    if include_patch_num:
        pnum = 0 if patch.patch_num is None else _clamp(patch.patch_num, 0, 127)
        header += bytes([pnum])
    return header + bytes(body) + b"\xF7"


def _iter_sysex_messages(data: bytes) -> list[bytes]:
    """Extract all ``F0 ... F7`` SysEx frames from *data*."""
    messages: list[bytes] = []
    pos = 0
    n = len(data)
    while pos < n:
        start = data.find(0xF0, pos)
        if start == -1:
            break
        end = data.find(0xF7, start + 1)
        if end == -1:
            raise ValueError(f"unterminated SysEx message starting at offset {start}")
        messages.append(data[start:end + 1])
        pos = end + 1
    return messages


def parse_syx(data: bytes, *, model_filter: str = "auto") -> SysexBank:
    """Parse a JUNO-106 and/or JX-8P ``.syx`` byte buffer into a :class:`SysexBank`.

    Args:
        data: Raw ``.syx`` file bytes containing one or more SysEx messages.
        model_filter: ``"auto"`` (default, accepts both), ``"juno106"``, or ``"jx8p"``.
    """
    if not data:
        raise ValueError("empty Roland analog SysEx data")
    if model_filter not in ("auto", "juno106", "jx8p"):
        raise ValueError(f"unsupported model filter {model_filter!r} (expected auto, juno106, or jx8p)")

    frames = _iter_sysex_messages(data)
    if not frames:
        raise ValueError("no SysEx messages (F0..F7) found in input")

    bank = SysexBank()
    juno_count = 0
    jx8p_count = 0

    for msg_idx, msg in enumerate(frames, 1):
        if len(msg) < 6 or msg[1] != ROLAND_MANUFACTURER_ID:
            bank.skipped_messages += 1
            mfr = f"0x{msg[1]:02X}" if len(msg) > 1 else "none"
            bank.warnings.append(f"message #{msg_idx}: skipped non-Roland SysEx (manufacturer {mfr}, {len(msg)} bytes)")
            continue

        msg_type = msg[2]
        channel = msg[3] & 0x0F

        # JUNO-106: F0 41 30/31/32 <ch> [<patch_num>] <18 data bytes> F7
        if msg_type in JUNO106_MSG_TYPES:
            if len(msg) == 23:
                if model_filter == "jx8p":
                    bank.skipped_messages += 1
                    continue
                juno_count += 1
                bank.patches.append(
                    parse_juno106_data(msg[4:22], channel=channel, patch_num=None, fallback_index=juno_count)
                )
                continue
            if len(msg) == 24:
                if model_filter == "jx8p":
                    bank.skipped_messages += 1
                    continue
                juno_count += 1
                bank.patches.append(
                    parse_juno106_data(msg[5:23], channel=channel, patch_num=msg[4] & 0x7F, fallback_index=juno_count)
                )
                continue
            if msg_type == 0x32 and len(msg) == 7:
                bank.skipped_messages += 1
                bank.warnings.append(f"message #{msg_idx}: skipped JUNO-106 individual parameter (IPR) message")
                continue

        # JX-8P: F0 41 35/36 <ch> 21 20 01 [<patch_num>] <59 data bytes> F7
        if msg_type in JX8P_MSG_TYPES and len(msg) >= 8 and tuple(msg[4:7]) == JX8P_FORMAT_ID:
            if len(msg) == 67:
                if model_filter == "juno106":
                    bank.skipped_messages += 1
                    continue
                jx8p_count += 1
                bank.patches.append(
                    parse_jx8p_data(msg[7:66], channel=channel, patch_num=None, fallback_index=jx8p_count)
                )
                continue
            if len(msg) == 68:
                if model_filter == "juno106":
                    bank.skipped_messages += 1
                    continue
                jx8p_count += 1
                bank.patches.append(
                    parse_jx8p_data(msg[8:67], channel=channel, patch_num=msg[7] & 0x7F, fallback_index=jx8p_count)
                )
                continue
            if msg_type == 0x36 and len(msg) == 10:
                bank.skipped_messages += 1
                bank.warnings.append(f"message #{msg_idx}: skipped JX-8P individual parameter (IPR) message")
                continue

        bank.skipped_messages += 1
        bank.warnings.append(
            f"message #{msg_idx}: unrecognized Roland SysEx (type 0x{msg_type:02X}, {len(msg)} bytes)"
        )

    if not bank.patches:
        raise ValueError(
            f"no supported JUNO-106 or JX-8P SysEx patches found "
            f"(model={model_filter}, scanned {len(frames)} SysEx message(s))"
        )
    return bank
