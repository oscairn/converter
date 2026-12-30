"""Yamaha DX7 / Dexed `.syx` (32-voice packed VMEM & 1-voice VCED) -> Oscairn FM (`org.oscairn.fm`)
Sounds, 1-to-1 Performances, and Format 4 `.olib` library archives.

Supported inputs:
  - 4,104-byte SysEx 32-voice packed VMEM (`F0 43 0n 09 20 00 <4096 bytes> <checksum> F7`)
  - 163-byte SysEx 1-voice unpacked VCED (`F0 43 0n 00 01 1B <155 bytes> <checksum> F7`)
  - Concatenated SysEx dumps containing multiple VMEM / VCED messages
  - Raw headerless 4,096-byte VMEM (32 x 128 bytes) and 155-byte VCED dumps

All 32 DX7 algorithms are mapped with exact graph isomorphism (modulation edges, carriers, and
feedback paths, including the 3-op loop in algorithm 4 and 2-op loop in algorithm 6) onto
`org.oscairn.fm`'s 88 8-operator routings, with the two unused operators silenced (`level=0`).
"""
from dataclasses import dataclass
import hashlib
import math
import os
import tempfile

from ... import fm2, oscairn, plugins as plugin_catalog

VCED_PAYLOAD_SIZE = 155
VCED_SYSEX_SIZE = 163
VMEM_VOICE_SIZE = 128
VMEM_VOICES = 32
VMEM_PAYLOAD_SIZE = VMEM_VOICE_SIZE * VMEM_VOICES  # 4096
VMEM_SYSEX_SIZE = 4104
MAX_SYX_SIZE = 16 * 1024 * 1024  # 16 MiB cap against hostile/corrupt inputs

# DX7 algorithm (1..32) -> (org.oscairn.fm routing 1..88, (fm_op_for_dx1, ..., fm_op_for_dx6)).
# Verified by graph isomorphism (edges, carriers, feedback source/target) against org.oscairn.fm's
# 88 routings (crates/fm-core/src/routing.rs). Unused operators in each routing are silenced (level=0).
ALGORITHM_MAP = {
    1: (9, (8, 7, 6, 5, 4, 3)),
    2: (10, (8, 7, 6, 5, 4, 3)),
    3: (11, (8, 7, 6, 5, 4, 3)),
    4: (12, (8, 7, 6, 5, 4, 3)),
    5: (13, (6, 5, 8, 7, 4, 3)),
    6: (14, (6, 5, 8, 7, 4, 3)),
    7: (15, (8, 7, 6, 5, 4, 3)),
    8: (16, (8, 7, 6, 5, 4, 3)),
    9: (17, (8, 7, 6, 5, 4, 3)),
    10: (18, (5, 4, 3, 8, 6, 7)),
    11: (19, (5, 4, 3, 8, 6, 7)),
    12: (20, (4, 3, 8, 5, 6, 7)),
    13: (21, (4, 3, 8, 6, 7, 5)),
    14: (22, (8, 7, 6, 5, 4, 3)),
    15: (23, (8, 7, 6, 5, 3, 4)),
    16: (24, (8, 7, 6, 5, 4, 3)),
    17: (25, (8, 7, 4, 3, 6, 5)),
    18: (26, (8, 7, 6, 5, 4, 3)),
    19: (27, (8, 7, 6, 4, 5, 3)),
    20: (75, (2, 3, 1, 8, 5, 7)),
    21: (29, (7, 8, 6, 4, 5, 3)),
    22: (30, (8, 7, 4, 5, 6, 3)),
    23: (31, (8, 5, 4, 2, 3, 1)),
    24: (7, (7, 8, 2, 3, 4, 1)),
    25: (32, (6, 7, 8, 2, 3, 1)),
    26: (33, (8, 5, 4, 3, 2, 1)),
    27: (28, (8, 7, 6, 5, 3, 4)),
    28: (35, (5, 4, 3, 2, 1, 8)),
    29: (6, (7, 8, 4, 3, 2, 1)),
    30: (36, (6, 7, 3, 2, 1, 8)),
    31: (8, (5, 6, 7, 8, 2, 1)),
    32: (1, (4, 5, 6, 7, 8, 1)),
}

# DX7 Amp Mod Sensitivity (0..3 -> 0, 1/4, 1/2, 1) mapped to org.oscairn.fm lfo_amp_offset (0..7),
# whose amplitude shares are [0, 1, 2, 4, 5, 6, 7, 8] / 8 -> exact 0, 1/4, 1/2, 1 shares.
AMS_TO_LFO_AMP_OFFSET = (0, 2, 3, 7)

# org.oscairn.fm A4 reference frequency for fixed-mode step conversion (laws::A4_STEPS = 440.169 Hz).
_FMX_A4_HZ = 440.169


@dataclass(frozen=True)
class Operator:
    """One DX7 operator (all values clamped to their documented DX7 ranges)."""
    eg_r1: int
    eg_r2: int
    eg_r3: int
    eg_r4: int
    eg_l1: int
    eg_l2: int
    eg_l3: int
    eg_l4: int
    kls_break_point: int
    kls_left_depth: int
    kls_right_depth: int
    kls_left_curve: int
    kls_right_curve: int
    rate_scaling: int
    amp_mod_sens: int
    key_vel_sens: int
    output_level: int
    osc_mode: int
    freq_coarse: int
    freq_fine: int
    detune: int  # 0..14 (center 7 -> -7..+7)


@dataclass(frozen=True)
class Voice:
    """One decoded DX7 voice. `operators` are ordered OP1..OP6 (index 0 is DX7 OP1)."""
    name: str
    operators: tuple  # tuple[Operator, ...] of length 6
    peg_r1: int
    peg_r2: int
    peg_r3: int
    peg_r4: int
    peg_l1: int
    peg_l2: int
    peg_l3: int
    peg_l4: int
    algorithm: int  # 1..32
    feedback: int  # 0..7
    osc_key_sync: int  # 0..1
    lfo_speed: int  # 0..99
    lfo_delay: int  # 0..99
    lfo_pmd: int  # 0..99
    lfo_amd: int  # 0..99
    lfo_sync: int  # 0..1
    lfo_wave: int  # 0..5
    lfo_pms: int  # 0..7
    transpose: int  # 0..48 (24 = C3 = 0 semitones)


def _clamp(v, lo, hi):
    return hi if v > hi else lo if v < lo else v


def _clean_name(raw, fallback="Init Voice"):
    text = "".join(chr(b) if 32 <= b <= 126 else " " for b in raw).strip()
    return text or fallback


def checksum(payload):
    """Yamaha 7-bit two's-complement SysEx checksum: (-sum(payload)) & 0x7F."""
    return (-sum(payload)) & 0x7F


def parse_vced(payload):
    """Parse a 155-byte unpacked DX7 VCED voice payload into a `Voice`."""
    if len(payload) != VCED_PAYLOAD_SIZE:
        raise ValueError(f"VCED payload must be {VCED_PAYLOAD_SIZE} bytes, got {len(payload)}")
    # DX7 SysEx stores OP6 first down to OP1 last (6 x 21 bytes).
    ops_rev = []
    for i in range(6):
        b = i * 21
        ops_rev.append(Operator(
            eg_r1=_clamp(payload[b + 0] & 0x7F, 0, 99),
            eg_r2=_clamp(payload[b + 1] & 0x7F, 0, 99),
            eg_r3=_clamp(payload[b + 2] & 0x7F, 0, 99),
            eg_r4=_clamp(payload[b + 3] & 0x7F, 0, 99),
            eg_l1=_clamp(payload[b + 4] & 0x7F, 0, 99),
            eg_l2=_clamp(payload[b + 5] & 0x7F, 0, 99),
            eg_l3=_clamp(payload[b + 6] & 0x7F, 0, 99),
            eg_l4=_clamp(payload[b + 7] & 0x7F, 0, 99),
            kls_break_point=_clamp(payload[b + 8] & 0x7F, 0, 99),
            kls_left_depth=_clamp(payload[b + 9] & 0x7F, 0, 99),
            kls_right_depth=_clamp(payload[b + 10] & 0x7F, 0, 99),
            kls_left_curve=_clamp(payload[b + 11] & 0x03, 0, 3),
            kls_right_curve=_clamp(payload[b + 12] & 0x03, 0, 3),
            rate_scaling=_clamp(payload[b + 13] & 0x07, 0, 7),
            amp_mod_sens=_clamp(payload[b + 14] & 0x03, 0, 3),
            key_vel_sens=_clamp(payload[b + 15] & 0x07, 0, 7),
            output_level=_clamp(payload[b + 16] & 0x7F, 0, 99),
            osc_mode=payload[b + 17] & 0x01,
            freq_coarse=_clamp(payload[b + 18] & 0x1F, 0, 31),
            freq_fine=_clamp(payload[b + 19] & 0x7F, 0, 99),
            detune=_clamp(payload[b + 20] & 0x0F, 0, 14),
        ))
    ops = tuple(reversed(ops_rev))  # OP1..OP6
    return Voice(
        name=_clean_name(payload[145:155]),
        operators=ops,
        peg_r1=_clamp(payload[126] & 0x7F, 0, 99),
        peg_r2=_clamp(payload[127] & 0x7F, 0, 99),
        peg_r3=_clamp(payload[128] & 0x7F, 0, 99),
        peg_r4=_clamp(payload[129] & 0x7F, 0, 99),
        peg_l1=_clamp(payload[130] & 0x7F, 0, 99),
        peg_l2=_clamp(payload[131] & 0x7F, 0, 99),
        peg_l3=_clamp(payload[132] & 0x7F, 0, 99),
        peg_l4=_clamp(payload[133] & 0x7F, 0, 99),
        algorithm=_clamp(payload[134] & 0x1F, 0, 31) + 1,
        feedback=_clamp(payload[135] & 0x07, 0, 7),
        osc_key_sync=payload[136] & 0x01,
        lfo_speed=_clamp(payload[137] & 0x7F, 0, 99),
        lfo_delay=_clamp(payload[138] & 0x7F, 0, 99),
        lfo_pmd=_clamp(payload[139] & 0x7F, 0, 99),
        lfo_amd=_clamp(payload[140] & 0x7F, 0, 99),
        lfo_sync=payload[141] & 0x01,
        lfo_wave=_clamp(payload[142] & 0x07, 0, 5),
        lfo_pms=_clamp(payload[143] & 0x07, 0, 7),
        transpose=_clamp(payload[144] & 0x7F, 0, 48),
    )


def unpack_vmem_voice(packed):
    """Unpack one 128-byte packed VMEM voice into a 155-byte VCED payload."""
    if len(packed) != VMEM_VOICE_SIZE:
        raise ValueError(f"VMEM voice must be {VMEM_VOICE_SIZE} bytes, got {len(packed)}")
    out = bytearray(VCED_PAYLOAD_SIZE)
    for i in range(6):
        sb = i * 17
        db = i * 21
        out[db:db + 11] = packed[sb:sb + 11]  # R1..R4, L1..L4, BP, LD, RD
        b11 = packed[sb + 11]
        out[db + 11] = b11 & 0x03  # left curve
        out[db + 12] = (b11 >> 2) & 0x03  # right curve
        b12 = packed[sb + 12]
        out[db + 13] = b12 & 0x07  # rate scaling
        out[db + 20] = (b12 >> 3) & 0x0F  # detune
        b13 = packed[sb + 13]
        out[db + 14] = b13 & 0x03  # amp mod sens
        out[db + 15] = (b13 >> 2) & 0x07  # key vel sens
        out[db + 16] = packed[sb + 14] & 0x7F  # output level
        b15 = packed[sb + 15]
        out[db + 17] = b15 & 0x01  # osc mode
        out[db + 18] = (b15 >> 1) & 0x1F  # freq coarse
        out[db + 19] = packed[sb + 16] & 0x7F  # freq fine
    out[126:134] = packed[102:110]  # PEG R1..R4, L1..L4
    out[134] = packed[110] & 0x1F  # algorithm
    b111 = packed[111]
    out[135] = b111 & 0x07  # feedback
    out[136] = (b111 >> 3) & 0x01  # osc key sync
    out[137:141] = packed[112:116]  # LFO speed, delay, PMD, AMD
    b116 = packed[116]
    out[141] = b116 & 0x01  # LFO sync
    out[142] = (b116 >> 1) & 0x07  # LFO wave
    out[143] = (b116 >> 4) & 0x07  # LFO PMS
    out[144] = packed[117] & 0x7F  # transpose
    out[145:155] = packed[118:128]  # voice name
    return bytes(out)


def parse_vmem_voice(packed):
    """Parse one 128-byte packed VMEM voice into a `Voice`."""
    return parse_vced(unpack_vmem_voice(packed))


def parse_vmem(payload):
    """Parse a 4,096-byte packed 32-voice VMEM payload into a list of 32 `Voice` objects."""
    if len(payload) != VMEM_PAYLOAD_SIZE:
        raise ValueError(f"VMEM payload must be {VMEM_PAYLOAD_SIZE} bytes, got {len(payload)}")
    return [parse_vmem_voice(payload[i * VMEM_VOICE_SIZE:(i + 1) * VMEM_VOICE_SIZE]) for i in range(VMEM_VOICES)]


def _parse_sysex_message(msg, *, verify_checksum=True):
    if len(msg) < 8 or msg[0] != 0xF0 or msg[-1] != 0xF7:
        raise ValueError(f"invalid DX7 SysEx framing (length {len(msg)})")
    if 0xF0 in msg[1:-1]:
        raise ValueError("nested SysEx start byte 0xF0 inside DX7 SysEx message")
    if msg[1] != 0x43:
        raise ValueError(f"not a Yamaha SysEx dump (manufacturer 0x{msg[1]:02X}, expected 0x43)")
    if (msg[2] & 0xF0) != 0x00:
        raise ValueError(f"unsupported Yamaha SysEx sub-status 0x{msg[2]:02X} (expected 0x00..0x0F)")
    if msg[4] >= 0x80 or msg[5] >= 0x80:
        raise ValueError(f"invalid DX7 SysEx byte-count bytes 0x{msg[4]:02X} 0x{msg[5]:02X} (must be 7-bit)")
    fmt = msg[3]
    byte_count = (msg[4] << 7) | msg[5]
    payload = msg[6:-2]
    cksum = msg[-2]
    if cksum >= 0x80:
        raise ValueError(f"invalid DX7 SysEx checksum byte 0x{cksum:02X} (must be 7-bit)")
    if fmt == 0x09:
        if byte_count != VMEM_PAYLOAD_SIZE or len(payload) != VMEM_PAYLOAD_SIZE:
            raise ValueError(
                f"invalid DX7 VMEM dump size: header says {byte_count}, payload has {len(payload)} "
                f"(expected {VMEM_PAYLOAD_SIZE})"
            )
    elif fmt == 0x00:
        if byte_count != VCED_PAYLOAD_SIZE or len(payload) != VCED_PAYLOAD_SIZE:
            raise ValueError(
                f"invalid DX7 VCED dump size: header says {byte_count}, payload has {len(payload)} "
                f"(expected {VCED_PAYLOAD_SIZE})"
            )
    else:
        raise ValueError(f"unsupported DX7 SysEx format 0x{fmt:02X} (expected 0x09 VMEM or 0x00 VCED)")
    if verify_checksum:
        expected = checksum(payload)
        if cksum != expected:
            raise ValueError(f"DX7 SysEx checksum mismatch: got 0x{cksum:02X}, expected 0x{expected:02X}")
    return parse_vmem(payload) if fmt == 0x09 else [parse_vced(payload)]


def parse_syx(data, *, verify_checksum=True):
    """Parse a DX7 / Dexed `.syx` byte buffer into a list of `Voice` objects.

    Accepts:
      - Standard 4,104-byte 32-voice VMEM SysEx (`F0 43 0n 09 20 00 ... F7`)
      - Standard 163-byte 1-voice VCED SysEx (`F0 43 0n 00 01 1B ... F7`)
      - Multiple concatenated SysEx messages in one file
      - Raw headerless 4,096-byte VMEM or 155-byte VCED payloads
    """
    if not data:
        raise ValueError("empty DX7 SysEx data")
    if len(data) > MAX_SYX_SIZE:
        raise ValueError(f"DX7 SysEx data too large ({len(data)} bytes, limit {MAX_SYX_SIZE})")
    if data[0] == 0xF0:
        voices = []
        pos = 0
        n = len(data)
        while pos < n:
            if data[pos] != 0xF0:
                raise ValueError(f"unexpected byte 0x{data[pos]:02X} at offset {pos} (expected 0xF0)")
            end = data.find(0xF7, pos + 1)
            if end == -1:
                raise ValueError(f"unterminated SysEx message starting at offset {pos}")
            voices.extend(_parse_sysex_message(data[pos:end + 1], verify_checksum=verify_checksum))
            pos = end + 1
        return voices
    if len(data) == VMEM_PAYLOAD_SIZE:
        return parse_vmem(data)
    if len(data) == VCED_PAYLOAD_SIZE:
        return [parse_vced(data)]
    raise ValueError(
        f"unrecognized DX7 data (length {len(data)}, first byte 0x{data[0]:02X}): "
        f"expected SysEx (0xF0..0xF7), raw {VMEM_PAYLOAD_SIZE}-byte VMEM, or raw {VCED_PAYLOAD_SIZE}-byte VCED"
    )


def fixed_freq_to_fmx(coarse, fine):
    """Convert DX7 fixed-mode (coarse 0..31, fine 0..99) to org.oscairn.fm (coarse 0..31, fine 0..127).

    DX7 fixed frequency is `10 ** ((coarse & 3) + fine / 100)` Hz (1.0 Hz .. 9772.37 Hz).
    org.oscairn.fm fixed frequency is `440.169 * 2 ** ((coarse - 16) + fine / 128)` Hz.
    """
    hz = 10.0 ** ((coarse & 3) + _clamp(fine, 0, 99) / 100.0)
    units = round(math.log2(hz / _FMX_A4_HZ) * 128.0)
    fmx_coarse = 16 + (units // 128)
    fmx_fine = units % 128
    if fmx_coarse < 0:
        return 0, 0
    if fmx_coarse > 31:
        return 31, 127
    return int(fmx_coarse), int(fmx_fine)


def lfo_pmd_to_fmx(pmd):
    """Convert DX7 LFO Pitch Mod Depth (0..99) to org.oscairn.fm `lfo_pitch_depth` (0..99).

    org.oscairn.fm's voice LFO pitch swing is twice the six-operator DX7's (±2400 cents vs
    ±1200 cents at depth 99, offset 7; see `laws::lfo_pitch_cents`), so the DX7 depth maps
    to the engine depth whose swing units `(256 if d >= 99 else d * 165 // 64)` are closest
    to half of the DX7's. Nonzero DX7 depths stay nonzero (>= 1).
    """
    pmd = _clamp(int(pmd), 0, 99)
    if pmd == 0:
        return 0
    dx7_units = 256 if pmd >= 99 else (pmd * 165) // 64
    target = dx7_units / 2.0
    return min(range(1, 100), key=lambda d: abs((256 if d >= 99 else (d * 165) // 64) - target))


def to_fm_params(voice, *, mono=False):
    """Map a decoded DX7 `Voice` to `{param_name: int}` for `org.oscairn.fm` (`fm2.PARAMS`)."""
    fmx_alg, op_map = ALGORITHM_MAP[voice.algorithm]
    values = {
        "algorithm": fmx_alg,
        "feedback": voice.feedback,
        # Pitch EG: DX7 starts at L4 on key-on, moves R1->L1, R2->L2, R3->L3 (sustain), R4->L4 (release).
        # DX7 rates 0..99 (99 fastest) invert to FM-X times 0..99 (0 fastest); depth 0 = 8 octaves.
        "pitch_eg_depth": 0,
        "pitch_eg_level_initial": voice.peg_l4 - 50,
        "pitch_eg_level_attack": voice.peg_l1 - 50,
        "pitch_eg_level_decay1": voice.peg_l2 - 50,
        "pitch_eg_level_decay2": voice.peg_l3 - 50,
        "pitch_eg_level_release": voice.peg_l4 - 50,
        "pitch_eg_time_attack": 99 - voice.peg_r1,
        "pitch_eg_time_decay1": 99 - voice.peg_r2,
        "pitch_eg_time_decay2": 99 - voice.peg_r3,
        "pitch_eg_time_release": 99 - voice.peg_r4,
        # Voice LFO: select normal speed range (0..99) instead of FM-X's extended default (1).
        "lfo_speed_range": 0,
        "lfo_wave": voice.lfo_wave,
        "lfo_speed": voice.lfo_speed,
        "lfo_delay": voice.lfo_delay,
        "lfo_key_on_reset": voice.lfo_sync,
        "lfo_pitch_depth": lfo_pmd_to_fmx(voice.lfo_pmd),
        "lfo_amp_depth": voice.lfo_amd,
        # Part settings: DX7 transpose 0..48 (24 = C3 = 0 semitones); portamento off; poly default.
        "note_shift": voice.transpose - 24,
        "portamento": 0,
        "mono_poly": 0 if mono else 1,
    }
    used_ops = set(op_map)
    for fm_op in range(1, fm2.OPS + 1):
        if fm_op not in used_ops:
            values[f"op{fm_op}.level"] = 0
    for dx_idx, op in enumerate(voice.operators):
        fm_op = op_map[dx_idx]
        p = f"op{fm_op}."
        if op.osc_mode == 1:
            coarse, fine = fixed_freq_to_fmx(op.freq_coarse, op.freq_fine)
        else:
            coarse, fine = op.freq_coarse, op.freq_fine
        values.update({
            p + "key_on_reset": voice.osc_key_sync,
            p + "mode": op.osc_mode,
            p + "coarse": coarse,
            p + "fine": fine,
            p + "detune": op.detune - 7,
            p + "eg_time_attack": 99 - op.eg_r1,
            p + "eg_time_decay1": 99 - op.eg_r2,
            p + "eg_time_decay2": 99 - op.eg_r3,
            p + "eg_time_release": 99 - op.eg_r4,
            p + "eg_time_hold": 0,
            p + "eg_level_attack": op.eg_l1,
            p + "eg_level_decay1": op.eg_l2,
            p + "eg_level_decay2": op.eg_l3,
            p + "eg_level_release": op.eg_l4,
            p + "eg_time_key_follow": op.rate_scaling,
            p + "level": op.output_level,
            p + "scaling_break": op.kls_break_point,
            p + "scaling_low_depth": op.kls_left_depth,
            p + "scaling_high_depth": op.kls_right_depth,
            p + "scaling_low_curve": op.kls_left_curve,
            p + "scaling_high_curve": op.kls_right_curve,
            p + "level_velocity": op.key_vel_sens,
            p + "lfo_pitch_offset": voice.lfo_pms,
            p + "lfo_amp_offset": AMS_TO_LFO_AMP_OFFSET[op.amp_mod_sens],
        })
    for name, val in values.items():
        lo, hi = fm2.PARAMS[name][1:3]
        if not (lo <= val <= hi):
            raise ValueError(f"DX7 -> Oscairn FM: {name}={val} is outside {lo}..{hi}")
    return values


def voice_to_items(voice, source_id, index, *, plugin_version=None, plugin_hint=None, mono=False):
    """Build `((sound_doc, sound_states), (perf_doc, perf_states))` for one DX7 `Voice`."""
    version = plugin_version or plugin_catalog.RELEASED[fm2.PLUGIN_ID]
    hint = plugin_hint or fm2.PLUGIN_FILE
    values = to_fm_params(voice, mono=mono)
    text = fm2.sound_text(values)
    state_bytes = fm2.state(text, voice.name, version=version)
    ns = oscairn.NodeState(fm2.PLUGIN_ID, state_bytes, pool=False, name=voice.name)
    node_assets = fm2.model_assets(version)

    s_id = oscairn.stable_id("dx7-sound", source_id, str(index))
    s_info = oscairn.info(s_id, voice.name, f"DX7 voice {index + 1}: {voice.name}", ("FM", "DX7"))
    s_node = oscairn.node("node-1", voice.name, fm2.PLUGIN_ID, version, hint, assets=node_assets)
    s_doc = oscairn.sound_doc(s_info, s_node)

    p_id = oscairn.stable_id("dx7-performance", source_id, str(index))
    p_info = oscairn.info(p_id, voice.name, f"DX7 voice {index + 1}: {voice.name}", ("FM", "DX7"))
    p_node = oscairn.node("node-1", voice.name, fm2.PLUGIN_ID, version, hint, assets=node_assets)
    origin = {"sound": s_id, "revision": s_info["revision"], "name": voice.name, "modified": False}
    p_part = oscairn.part(1, voice.name, ["node-1"], [oscairn.zone()], source=origin)
    p_wires = oscairn.part_wires([p_part], [p_node])
    p_doc = oscairn.performance_doc(p_info, 120, [p_node], p_wires, [p_part])

    return (s_doc, {"node-1": ns}), (p_doc, {"node-1": ns})


def convert_syx(syx_path, out_path, *, name=None, limit=None, verify_checksum=True,
                plugin_version=None, plugin_hint=None, mono=False):
    """Convert a DX7 / Dexed `.syx` file into a Format 4 `.olib` archive of `org.oscairn.fm`
    Sounds and 1-to-1 Performances. Returns a summary dict."""
    if limit is not None and limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")
    with open(syx_path, "rb") as f:
        data = f.read(MAX_SYX_SIZE + 1)
    if len(data) > MAX_SYX_SIZE:
        raise ValueError(f"{syx_path}: file exceeds {MAX_SYX_SIZE}-byte limit")
    voices = parse_syx(data, verify_checksum=verify_checksum)
    if limit is not None:
        voices = voices[:limit]
    if not voices:
        raise ValueError(f"{syx_path}: no DX7 voices found")

    stem = os.path.splitext(os.path.basename(syx_path))[0]
    lib_name = name or stem or "DX7 Bank"
    source_id = hashlib.sha256(data).hexdigest()  # the content, not the name: two folders can each hold a bank.syx
    lib_id = oscairn.stable_id("dx7-library", lib_name, source_id)

    out_abs = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)

    with tempfile.TemporaryDirectory() as staging:
        items = []
        for idx, voice in enumerate(voices):
            (s_doc, s_states), (p_doc, p_states) = voice_to_items(
                voice, source_id, idx, plugin_version=plugin_version, plugin_hint=plugin_hint, mono=mono,
            )
            s_folder = oscairn.folder_name(s_doc["info"]["name"], s_doc["info"]["id"], ".osound")
            oscairn.write_item(os.path.join(staging, "Sounds", s_folder), s_doc, s_states, "sound.json")
            items.append(("sound", s_doc["info"]["id"], s_doc["info"]["name"], "Sounds/" + s_folder))

            p_folder = oscairn.folder_name(p_doc["info"]["name"], p_doc["info"]["id"], ".oscairn")
            oscairn.write_item(os.path.join(staging, "Performances", p_folder), p_doc, p_states, "performance.json")
            items.append(("performance", p_doc["info"]["id"], p_doc["info"]["name"], "Performances/" + p_folder))

        oscairn.write_archive(out_abs, lib_id, lib_name, staging, items, dependencies=oscairn.plugin_packages)

    return {
        "archive": out_abs,
        "library_id": lib_id,
        "library_name": lib_name,
        "voices": len(voices),
        "sounds": len(voices),
        "performances": len(voices),
        "names": [v.name for v in voices],
    }
