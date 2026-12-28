"""Roland ZEN-Core Tone, Scene, and Model Expansion parser and coverage analyzer.

Decodes ``ZCOR`` (4-partial hybrid PCM/VA/SuperSAW/Noise ZEN-Core Tones), ``MDLa``
(Roland ABM/ACB Model Expansion Tones: JUNO-106, JUPITER-8, JX-8P, SH-101 ->
``org.oscairn.va``), ``SCEN`` (16-part Scenes), and ``WAVE`` (embedded user
multisample headers) from ``.svz`` containers into a typed Python IR, and
computes structured ``--dry-run`` coverage reports.
"""
from collections import Counter
from dataclasses import dataclass, field
import struct

from . import svz

# Public ZEN-Core parameter enumerations
OSC_TYPES = {
    0: "PCM",
    1: "VA",
    2: "PCM-Sync",
    3: "SuperSAW",
    4: "Noise",
}
OSC_TYPE_IDS = {v: k for k, v in OSC_TYPES.items()}

VA_WAVES = {
    0: "Saw",
    1: "Square",
    2: "Triangle",
    3: "Sine",
    4: "Ramp",
    5: "SuperSAW",
    6: "Noise",
}
VA_WAVE_IDS = {v: k for k, v in VA_WAVES.items()}

WAVE_BANKS = {
    0: "ROM",
    1: "User",
    2: "Embedded",
}
WAVE_BANK_IDS = {v: k for k, v in WAVE_BANKS.items()}

STRUCTURES = {
    0: "Normal",
    1: "Sync",
    2: "Ring",
    3: "XMOD",
    4: "Booster",
}
STRUCTURE_IDS = {v: k for k, v in STRUCTURES.items()}

TVF_TYPES = {
    0: "OFF",
    1: "LPF",
    2: "BPF",
    3: "HPF",
    4: "PKG",
    5: "LPF2",
    6: "LPF3",
}
TVF_TYPE_IDS = {v: k for k, v in TVF_TYPES.items()}

TVF_SLOPES = {
    0: "-12dB",
    1: "-24dB",
}

LFO_WAVES = {
    0: "SIN",
    1: "TRI",
    2: "SAW-UP",
    3: "SAW-DW",
    4: "SQR",
    5: "TRP",
    6: "S&H",
    7: "RND",
    8: "STEP",
}
LFO_WAVE_IDS = {v: k for k, v in LFO_WAVES.items()}

CATEGORIES = {
    0: "No Assign",
    1: "Acoustic Piano",
    2: "Electric Piano",
    3: "Organ",
    4: "Synth Lead",
    5: "Synth Pad",
    6: "Synth Brass",
    7: "Synth Bass",
    8: "Strings",
    9: "Guitar",
    10: "Drums",
    11: "Brass",
    12: "Woodwind",
    13: "Plucked",
    14: "FX",
}

MODEL_EXPANSIONS = {
    1: "JUPITER-8",
    2: "JUNO-106",
    3: "JX-8P",
    4: "SH-101",
    5: "JD-800",
    6: "n/zyme",
    7: "Vocal Designer",
}
MODEL_EXPANSION_IDS = {v: k for k, v in MODEL_EXPANSIONS.items()}

# Comprehensive Roland MFX catalog: mfx_id -> (display_name, mapped_in_phase1b)
MFX_TYPES: dict[int, tuple[str, bool]] = {
    0: ("Thru", True),
    # EQ & Filters
    1: ("Equalizer", True),
    2: ("Spectrum", True),
    3: ("Low Boost", True),
    4: ("Super Filter", True),
    5: ("Step Filter", False),
    6: ("Isolator", True),
    7: ("Auto Wah", True),
    8: ("Touch Wah", True),
    9: ("Humanizer", True),
    10: ("Enhancer", True),
    11: ("Exciter", True),
    12: ("3-Band Isolator", True),
    13: ("4-Band EQ", True),
    14: ("Graphic EQ", True),
    # Overdrive, Distortion & Amp Sim
    15: ("Overdrive", True),
    16: ("Distortion", True),
    17: ("OD-1 Overdrive", True),
    18: ("DS-1 Distortion", True),
    19: ("Fuzz", True),
    20: ("Guitar Amp Sim", True),
    21: ("JC-120 Jazz Chorus", True),
    22: ("Clean Combo", True),
    23: ("Crunch Stack", True),
    24: ("Lead Stack", True),
    25: ("Metal Distortion", True),
    26: ("Speaker Simulator", True),
    27: ("Tube Preamp", True),
    28: ("Warm Saturator", True),
    29: ("FDRV Filter Drive", True),
    # Dynamics
    30: ("Compressor", True),
    31: ("Limiter", True),
    32: ("Sustainer", True),
    33: ("Noise Gate", True),
    34: ("Multiband Compressor", True),
    35: ("Vintage Compressor", True),
    # Chorus, Flanger & Phaser
    40: ("Stereo Chorus", True),
    41: ("CE-1 Chorus", True),
    42: ("Juno-106 Chorus", True),
    43: ("SDD-320 Dimension D", True),
    44: ("Hexa-Chorus", True),
    45: ("Stereo Flanger", True),
    46: ("SBF-325 Flanger", True),
    47: ("Symphonic Chorus", True),
    48: ("Ensemble Detune", True),
    49: ("Dual Chorus", True),
    50: ("Phaser", True),
    51: ("Step Phaser", False),
    52: ("PH-1 Phaser", True),
    53: ("Bi-Phase Phaser", True),
    54: ("Tremolo Chorus", True),
    # Rotary, Tremolo, Auto-Pan, Slicer & Ring Mod
    55: ("Rotary", True),
    56: ("VK Rotary", True),
    57: ("Rotary 2", True),
    58: ("Tone Wheel Rotary", True),
    60: ("Auto Pan", True),
    61: ("Tremolo", True),
    62: ("Slicer", True),
    63: ("Stereo Tremolo", True),
    64: ("Vibrato", True),
    65: ("Ring Modulator", True),
    66: ("Slicer 2", True),
    # Delays
    68: ("Mono Delay", True),
    69: ("Mod Delay", True),
    70: ("Delay", True),
    71: ("Stereo Delay", True),
    72: ("Tape Echo (RE-201)", True),
    73: ("3-Tap Pan Delay", True),
    74: ("Tempo Sync Delay", True),
    # Lo-Fi
    75: ("Lo-Fi Comp", True),
    76: ("Lo-Fi Radio", False),
    77: ("Bit Crusher", True),
    78: ("Tape Delay", True),
    79: ("Reverse Delay", True),
    # Reverbs
    80: ("Hall Reverb", True),
    81: ("Room Reverb", True),
    82: ("Plate Reverb", True),
    83: ("Stage Reverb", True),
    84: ("SRV-2000 Hall", True),
    85: ("RSS 3D", False),
    86: ("Phonograph", False),
    87: ("Pitch Shifter", False),
    88: ("Gated Reverb", True),
    89: ("Spring Reverb", True),
    90: ("Modulation Reverb", True),
}

MATRIX_SOURCES = {
    0: "OFF",
    1: "Modulation (CC1)",
    2: "Breath (CC2)",
    3: "Foot (CC4)",
    4: "Pitch Bend",
    5: "Aftertouch",
    6: "Velocity",
    7: "Keyfollow",
    8: "LFO1",
    9: "LFO2",
    10: "Pitch Env",
    11: "TVF Env",
    12: "TVA Env",
    13: "Expression (CC11)",
}

MATRIX_DESTS = {
    0: "OFF",
    1: "Pitch",
    2: "Cutoff",
    3: "Resonance",
    4: "Level",
    5: "Pan",
    6: "LFO1 Pitch Depth",
    7: "LFO1 TVF Depth",
    8: "LFO1 TVA Depth",
    9: "LFO1 Rate",
    10: "LFO2 Rate",
    11: "Pulse Width",
    12: "XMOD Depth",
    13: "FXM Depth",
}

# Features flagged as needing Milestone 1C engine extensions in Phase 1B bridge
_PHASE1C_OSCS = frozenset({"SuperSAW", "PCM-Sync"})
_PHASE1C_STRUCTURES = frozenset({"Sync", "Ring", "XMOD"})
_PHASE1C_TVFS = frozenset({"PKG", "LPF2", "LPF3"})


@dataclass
class ToneCommon:
    name: str = "Init Tone"
    category_id: int = 0
    category: str = "No Assign"
    level: int = 100
    pan: int = 0
    coarse_tune: int = 0
    fine_tune: int = 0
    mono: bool = False
    legato: bool = False
    portamento_switch: bool = False
    portamento_time: int = 0
    bend_up: int = 2
    bend_down: int = 2
    structure_12: str = "Normal"
    structure_34: str = "Normal"
    booster_12: int = 0
    booster_34: int = 0
    partial_switches: tuple[bool, bool, bool, bool] = (True, False, False, False)
    tone_eq_switch: bool = False


@dataclass
class OscillatorBlock:
    osc_type: str = "PCM"
    va_wave: str = "Saw"
    pulse_width: int = 64
    pw_mod_depth: int = 0
    supersaw_detune: int = 0
    supersaw_mix: int = 0
    wave_bank: str = "ROM"
    wave_id_l: int = 0
    wave_id_r: int = 0
    wave_gain: int = 0
    fxm_switch: bool = False


@dataclass
class PitchBlock:
    coarse: int = 0
    fine: int = 0
    random_depth: int = 0
    keyfollow: int = 100
    env_depth: int = 0
    env_vel_sens: int = 0
    env_times: tuple[int, int, int, int] = (0, 0, 0, 0)
    env_levels: tuple[int, int, int, int] = (0, 0, 0, 0)


@dataclass
class TvfBlock:
    filter_type: str = "LPF"
    slope: str = "-24dB"
    cutoff: int = 1023
    resonance: int = 0
    keyfollow: int = 0
    vel_sens: int = 0
    env_depth: int = 0
    env_times: tuple[int, int, int, int] = (0, 0, 0, 0)
    env_levels: tuple[int, int, int, int] = (0, 0, 0, 0)


@dataclass
class TvaBlock:
    level: int = 127
    vel_sens: int = 0
    bias_point: int = 60
    bias_direction: int = 0
    bias_level: int = 0
    pan: int = 0
    pan_random: int = 0
    pan_alternate: int = 0
    pan_keyfollow: int = 0
    env_times: tuple[int, int, int, int] = (0, 0, 0, 0)
    env_levels: tuple[int, int, int, int] = (127, 127, 127, 0)


@dataclass
class LfoBlock:
    waveform: str = "SIN"
    rate: int = 64
    tempo_sync: bool = False
    fade_time: int = 0
    delay_time: int = 0
    pitch_depth: int = 0
    tvf_depth: int = 0
    tva_depth: int = 0
    pan_depth: int = 0
    step_curves: tuple[int, ...] = ()

    @property
    def active(self) -> bool:
        return any((self.pitch_depth, self.tvf_depth, self.tva_depth, self.pan_depth))


@dataclass
class Partial:
    index: int = 1
    enabled: bool = True
    key_low: int = 0
    key_high: int = 127
    key_fade_low: int = 0
    key_fade_high: int = 0
    vel_low: int = 1
    vel_high: int = 127
    vel_fade_low: int = 0
    vel_fade_high: int = 0
    osc: OscillatorBlock = field(default_factory=OscillatorBlock)
    pitch: PitchBlock = field(default_factory=PitchBlock)
    tvf: TvfBlock = field(default_factory=TvfBlock)
    tva: TvaBlock = field(default_factory=TvaBlock)
    lfo1: LfoBlock = field(default_factory=LfoBlock)
    lfo2: LfoBlock = field(default_factory=LfoBlock)
    step_lfo_enabled: bool = False


@dataclass
class MatrixRoute:
    source_id: int
    source_name: str
    dest_id: int
    dest_name: str
    depth: int
    partial_switches: tuple[bool, bool, bool, bool] = (True, True, True, True)

    @property
    def active(self) -> bool:
        return self.source_id != 0 and self.dest_id != 0 and self.depth != 0 and any(self.partial_switches)


@dataclass
class MatrixControl:
    routes: list[MatrixRoute] = field(default_factory=list)


@dataclass
class MfxControlRoute:
    source_id: int
    source_name: str
    dest_param: int
    depth: int


@dataclass
class MfxBlock:
    mfx_type: int = 0
    mfx_name: str = "Thru"
    mapped_in_phase1b: bool = True
    bypass: bool = False
    params: tuple[int, ...] = ()
    control_routes: list[MfxControlRoute] = field(default_factory=list)


@dataclass
class ZenCoreTone:
    common: ToneCommon = field(default_factory=ToneCommon)
    partials: list[Partial] = field(default_factory=list)
    matrix: MatrixControl = field(default_factory=MatrixControl)
    mfx: MfxBlock = field(default_factory=MfxBlock)
    unknown_chunks: list[str] = field(default_factory=list)
    format_version: int = 1


@dataclass
class ModelExpansionTone:
    name: str
    category: str
    model_id: int
    model_name: str
    chunk_size: int
    abm_params: object | None = None


@dataclass
class SceneZone:
    part: int
    enabled: bool = True
    mute: bool = False
    midi_channel: int = 1
    key_low: int = 0
    key_high: int = 127
    vel_low: int = 1
    vel_high: int = 127
    transpose: int = 0
    level: int = 100
    pan: int = 0
    chorus_send: int = 0
    reverb_send: int = 0
    bank_msb: int = 0
    bank_lsb: int = 0
    pc: int = 0
    tone_name: str = ""


@dataclass
class ZenCoreScene:
    name: str
    tempo: float = 120.0
    chorus_type: int = 0
    reverb_type: int = 0
    ifx_types: tuple[int, int] = (0, 0)
    zones: list[SceneZone] = field(default_factory=list)


@dataclass
class SvzBank:
    source_name: str
    format_version: int = 1
    container_kind: str = "SVZ"
    hardware_model: str = ""
    tones: list[ZenCoreTone] = field(default_factory=list)
    drum_kits: list = field(default_factory=list)
    sn_acoustic_tones: list = field(default_factory=list)
    vtw_tones: list = field(default_factory=list)
    piano_tones: list = field(default_factory=list)
    ep_tones: list = field(default_factory=list)
    model_expansions: list[ModelExpansionTone] = field(default_factory=list)
    scenes: list[ZenCoreScene] = field(default_factory=list)
    embedded_waves: list[svz.WaveHeader] = field(default_factory=list)
    embedded_wave_pcm: dict[int, bytes] = field(default_factory=dict)
    unknown_chunks: list[str] = field(default_factory=list)


# Binary block formats (little-endian, versioned, fail-soft on trailing bytes)
_HDR_FMT = "<HBB16s"
_HDR_SIZE = struct.calcsize(_HDR_FMT)

_COMM_FMT = "<16sBBbBbBBBBBBBBBBBB"
_COMM_SIZE = struct.calcsize(_COMM_FMT)

_PRTL_HEAD_FMT = "<BBBBBBBBBB"  # index, enabled, key_lo/hi, key_fade_lo/hi, vel_lo/hi, vel_fade_lo/hi
_OSC_FMT = "<BBBBBBBHHbB"       # osc_type, va_wave, pw, pw_mod, ss_detune, ss_mix, wave_bank, wave_l, wave_r, wave_gain, fxm
_PITCH_FMT = "<bbBbbb4B4b"      # coarse, fine, rand, kf, env_depth, env_vel, t1..4, l1..4
_TVF_FMT = "<BBHHbbb4B4B"       # type, slope, cutoff, res, kf, vel, env_depth, t1..4, l1..4
_TVA_FMT = "<BbBBbbBBb4B4B"     # level, vel, bias_pt, bias_dir, bias_lvl, pan, pan_rnd, pan_alt, pan_kf, t1..4, l1..4
_LFO_FMT = "<BBBBBBbbbb"        # wave, rate, sync, fade, delay, reserved, pitch, tvf, tva, pan
_PRTL_FMT = _PRTL_HEAD_FMT + _OSC_FMT[1:] + _PITCH_FMT[1:] + _TVF_FMT[1:] + _TVA_FMT[1:] + _LFO_FMT[1:] + _LFO_FMT[1:] + "B"
_PRTL_SIZE = struct.calcsize(_PRTL_FMT)

_MTRX_ROUTE_FMT = "<BBbB"
_MTRX_ROUTE_SIZE = struct.calcsize(_MTRX_ROUTE_FMT)

_MFX_HEAD_FMT = "<HBBB"  # mfx_type, bypass, param_count, ctrl_count
_MFX_HEAD_SIZE = struct.calcsize(_MFX_HEAD_FMT)
_MFX_CTRL_FMT = "<BBbB"

_MDLA_FMT = "<HBB16s"
_MDLA_SIZE = struct.calcsize(_MDLA_FMT)

_SCEN_HEAD_FMT = "<16sHBBBBBB"
_SCEN_HEAD_SIZE = struct.calcsize(_SCEN_HEAD_FMT)
_SCEN_ZONE_FMT = "<BBBBBBBBbBbBBBBB16s"
_SCEN_ZONE_SIZE = struct.calcsize(_SCEN_ZONE_FMT)


def _ascii(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()


def _pad_ascii(text: str, length: int = 16) -> bytes:
    return text.encode("ascii", errors="replace")[:length].ljust(length, b"\x00")


def _mfx_info(mfx_type: int) -> tuple[str, bool]:
    if mfx_type in MFX_TYPES:
        return MFX_TYPES[mfx_type]
    return (f"MFX #{mfx_type}", False)


def _decode_comm(data: bytes) -> ToneCommon:
    if len(data) < _COMM_SIZE:
        raise svz.SvzFormatError(f"COMM block too short ({len(data)} < {_COMM_SIZE})")
    (raw_name, cat_id, level, pan, mono_flags, coarse, fine, porta_time,
     bend_up, bend_down, struct_12, struct_34, boost_12, boost_34,
     partial_mask, eq_sw, _r1, _r2) = struct.unpack_from(_COMM_FMT, data, 0)
    return ToneCommon(
        name=_ascii(raw_name) or "Init Tone",
        category_id=cat_id,
        category=CATEGORIES.get(cat_id, f"Category #{cat_id}"),
        level=level,
        pan=pan,
        coarse_tune=coarse,
        fine_tune=fine,
        mono=bool(mono_flags & 0x01),
        legato=bool(mono_flags & 0x02),
        portamento_switch=bool(mono_flags & 0x04),
        portamento_time=porta_time,
        bend_up=bend_up,
        bend_down=bend_down,
        structure_12=STRUCTURES.get(struct_12, f"Structure #{struct_12}"),
        structure_34=STRUCTURES.get(struct_34, f"Structure #{struct_34}"),
        booster_12=boost_12,
        booster_34=boost_34,
        partial_switches=tuple(bool(partial_mask & (1 << i)) for i in range(4)),
        tone_eq_switch=bool(eq_sw),
    )


def _encode_comm(comm: ToneCommon) -> bytes:
    mono_flags = (1 if comm.mono else 0) | (2 if comm.legato else 0) | (4 if comm.portamento_switch else 0)
    mask = sum((1 << i) for i, on in enumerate(comm.partial_switches[:4]) if on)
    return struct.pack(
        _COMM_FMT,
        _pad_ascii(comm.name, 16),
        comm.category_id,
        comm.level,
        comm.pan,
        mono_flags,
        comm.coarse_tune,
        comm.fine_tune,
        comm.portamento_time,
        comm.bend_up,
        comm.bend_down,
        STRUCTURE_IDS.get(comm.structure_12, 0),
        STRUCTURE_IDS.get(comm.structure_34, 0),
        comm.booster_12,
        comm.booster_34,
        mask,
        1 if comm.tone_eq_switch else 0,
        0,
        0,
    )


def _decode_partial(data: bytes) -> Partial:
    if len(data) < _PRTL_SIZE:
        raise svz.SvzFormatError(f"PRTL block too short ({len(data)} < {_PRTL_SIZE})")
    vals = struct.unpack_from(_PRTL_FMT, data, 0)
    idx = 0

    (p_index, enabled, key_lo, key_hi, kf_lo, kf_hi, vel_lo, vel_hi, vf_lo, vf_hi) = vals[idx:idx + 10]
    idx += 10

    (osc_t, va_w, pw, pw_mod, ss_det, ss_mix, wbank, wid_l, wid_r, wgain, fxm) = vals[idx:idx + 11]
    idx += 11
    osc = OscillatorBlock(
        osc_type=OSC_TYPES.get(osc_t, f"Osc #{osc_t}"),
        va_wave=VA_WAVES.get(va_w, f"Wave #{va_w}"),
        pulse_width=pw,
        pw_mod_depth=pw_mod,
        supersaw_detune=ss_det,
        supersaw_mix=ss_mix,
        wave_bank=WAVE_BANKS.get(wbank, f"Bank #{wbank}"),
        wave_id_l=wid_l,
        wave_id_r=wid_r,
        wave_gain=wgain,
        fxm_switch=bool(fxm),
    )

    p_coarse, p_fine, p_rand, p_kf, p_edepth, p_evel = vals[idx:idx + 6]
    idx += 6
    p_times = tuple(vals[idx:idx + 4])
    idx += 4
    p_levels = tuple(vals[idx:idx + 4])
    idx += 4
    pitch = PitchBlock(
        coarse=p_coarse, fine=p_fine, random_depth=p_rand, keyfollow=p_kf,
        env_depth=p_edepth, env_vel_sens=p_evel, env_times=p_times, env_levels=p_levels,
    )

    f_type, f_slope, f_cut, f_res, f_kf, f_vel, f_edepth = vals[idx:idx + 7]
    idx += 7
    f_times = tuple(vals[idx:idx + 4])
    idx += 4
    f_levels = tuple(vals[idx:idx + 4])
    idx += 4
    tvf = TvfBlock(
        filter_type=TVF_TYPES.get(f_type, f"TVF #{f_type}"),
        slope=TVF_SLOPES.get(f_slope, "-24dB"),
        cutoff=f_cut, resonance=f_res, keyfollow=f_kf, vel_sens=f_vel,
        env_depth=f_edepth, env_times=f_times, env_levels=f_levels,
    )

    a_lvl, a_vel, a_bpt, a_bdir, a_blvl, a_pan, a_prnd, a_palt, a_pkf = vals[idx:idx + 9]
    idx += 9
    a_times = tuple(vals[idx:idx + 4])
    idx += 4
    a_levels = tuple(vals[idx:idx + 4])
    idx += 4
    tva = TvaBlock(
        level=a_lvl, vel_sens=a_vel, bias_point=a_bpt, bias_direction=a_bdir, bias_level=a_blvl,
        pan=a_pan, pan_random=a_prnd, pan_alternate=a_palt, pan_keyfollow=a_pkf,
        env_times=a_times, env_levels=a_levels,
    )

    def _read_lfo(offset_idx):
        w, rate, sync, fade, delay, _res, pd, fd, ad, pand = vals[offset_idx:offset_idx + 10]
        return LfoBlock(
            waveform=LFO_WAVES.get(w, f"LFO #{w}"),
            rate=rate, tempo_sync=bool(sync), fade_time=fade, delay_time=delay,
            pitch_depth=pd, tvf_depth=fd, tva_depth=ad, pan_depth=pand,
        )

    lfo1 = _read_lfo(idx)
    idx += 10
    lfo2 = _read_lfo(idx)
    idx += 10
    step_lfo_enabled = bool(vals[idx])

    step_curves = ()
    if step_lfo_enabled and len(data) >= _PRTL_SIZE + 16:
        step_curves = struct.unpack_from("<16B", data, _PRTL_SIZE)
        lfo1.step_curves = step_curves

    return Partial(
        index=p_index,
        enabled=bool(enabled),
        key_low=key_lo, key_high=key_hi,
        key_fade_low=kf_lo, key_fade_high=kf_hi,
        vel_low=vel_lo, vel_high=vel_hi,
        vel_fade_low=vf_lo, vel_fade_high=vf_hi,
        osc=osc, pitch=pitch, tvf=tvf, tva=tva,
        lfo1=lfo1, lfo2=lfo2,
        step_lfo_enabled=step_lfo_enabled,
    )


def _encode_partial(p: Partial) -> bytes:
    def _lfo_tuple(lfo: LfoBlock):
        return (
            LFO_WAVE_IDS.get(lfo.waveform, 0), lfo.rate, 1 if lfo.tempo_sync else 0,
            lfo.fade_time, lfo.delay_time, 0,
            lfo.pitch_depth, lfo.tvf_depth, lfo.tva_depth, lfo.pan_depth,
        )

    body = struct.pack(
        _PRTL_FMT,
        p.index, 1 if p.enabled else 0,
        p.key_low, p.key_high, p.key_fade_low, p.key_fade_high,
        p.vel_low, p.vel_high, p.vel_fade_low, p.vel_fade_high,
        OSC_TYPE_IDS.get(p.osc.osc_type, 0),
        VA_WAVE_IDS.get(p.osc.va_wave, 0),
        p.osc.pulse_width, p.osc.pw_mod_depth, p.osc.supersaw_detune, p.osc.supersaw_mix,
        WAVE_BANK_IDS.get(p.osc.wave_bank, 0),
        p.osc.wave_id_l, p.osc.wave_id_r, p.osc.wave_gain, 1 if p.osc.fxm_switch else 0,
        p.pitch.coarse, p.pitch.fine, p.pitch.random_depth, p.pitch.keyfollow,
        p.pitch.env_depth, p.pitch.env_vel_sens, *p.pitch.env_times, *p.pitch.env_levels,
        TVF_TYPE_IDS.get(p.tvf.filter_type, 0), 1 if p.tvf.slope == "-24dB" else 0,
        p.tvf.cutoff, p.tvf.resonance, p.tvf.keyfollow, p.tvf.vel_sens, p.tvf.env_depth,
        *p.tvf.env_times, *p.tvf.env_levels,
        p.tva.level, p.tva.vel_sens, p.tva.bias_point, p.tva.bias_direction, p.tva.bias_level,
        p.tva.pan, p.tva.pan_random, p.tva.pan_alternate, p.tva.pan_keyfollow,
        *p.tva.env_times, *p.tva.env_levels,
        *_lfo_tuple(p.lfo1),
        *_lfo_tuple(p.lfo2),
        1 if p.step_lfo_enabled else 0,
    )
    if p.step_lfo_enabled:
        curves = list(p.lfo1.step_curves[:16]) + [0] * max(0, 16 - len(p.lfo1.step_curves))
        body += struct.pack("<16B", *curves)
    return body


def _decode_matrix(data: bytes) -> MatrixControl:
    routes = []
    count = len(data) // _MTRX_ROUTE_SIZE
    for i in range(min(count, 16)):
        src_id, dst_id, depth, pmask = struct.unpack_from(_MTRX_ROUTE_FMT, data, i * _MTRX_ROUTE_SIZE)
        routes.append(MatrixRoute(
            source_id=src_id,
            source_name=MATRIX_SOURCES.get(src_id, f"Source #{src_id}"),
            dest_id=dst_id,
            dest_name=MATRIX_DESTS.get(dst_id, f"Dest #{dst_id}"),
            depth=depth,
            partial_switches=tuple(bool(pmask & (1 << b)) for b in range(4)),
        ))
    return MatrixControl(routes=routes)


def _encode_matrix(matrix: MatrixControl) -> bytes:
    parts = []
    for r in matrix.routes[:16]:
        mask = sum((1 << i) for i, on in enumerate(r.partial_switches[:4]) if on)
        parts.append(struct.pack(_MTRX_ROUTE_FMT, r.source_id, r.dest_id, r.depth, mask))
    return b"".join(parts)


def _decode_mfx(data: bytes) -> MfxBlock:
    if len(data) < _MFX_HEAD_SIZE:
        raise svz.SvzFormatError(f"MFXa block too short ({len(data)} < {_MFX_HEAD_SIZE})")
    mfx_type, bypass, param_count, ctrl_count = struct.unpack_from(_MFX_HEAD_FMT, data, 0)
    pos = _MFX_HEAD_SIZE
    params = ()
    if param_count and pos + param_count * 2 <= len(data):
        params = struct.unpack_from(f"<{param_count}h", data, pos)
        pos += param_count * 2
    routes = []
    for _ in range(min(ctrl_count, 4)):
        if pos + 4 > len(data):
            break
        src_id, dst_param, depth, _res = struct.unpack_from(_MFX_CTRL_FMT, data, pos)
        pos += 4
        routes.append(MfxControlRoute(
            source_id=src_id,
            source_name=MATRIX_SOURCES.get(src_id, f"Source #{src_id}"),
            dest_param=dst_param,
            depth=depth,
        ))
    name, mapped = _mfx_info(mfx_type)
    return MfxBlock(
        mfx_type=mfx_type,
        mfx_name=name,
        mapped_in_phase1b=mapped,
        bypass=bool(bypass),
        params=params,
        control_routes=routes,
    )


def _encode_mfx(mfx: MfxBlock) -> bytes:
    out = struct.pack(_MFX_HEAD_FMT, mfx.mfx_type, 1 if mfx.bypass else 0, len(mfx.params), len(mfx.control_routes))
    if mfx.params:
        out += struct.pack(f"<{len(mfx.params)}h", *mfx.params)
    for r in mfx.control_routes[:4]:
        out += struct.pack(_MFX_CTRL_FMT, r.source_id, r.dest_param, r.depth, 0)
    return out


def parse_zcor(data: bytes, default_name: str = "", default_category: int = 0, format_version: int = 1) -> ZenCoreTone:
    """Parse a ``ZCOR`` chunk containing tagged ZEN-Core Tone sub-blocks."""
    subchunks = svz._parse_subchunks(data, 0, len(data))
    common = ToneCommon(
        name=default_name or "Init Tone",
        category_id=default_category,
        category=CATEGORIES.get(default_category, f"Category #{default_category}"),
    )
    partials_by_idx: dict[int, Partial] = {}
    matrix = MatrixControl()
    mfx = MfxBlock()
    unknown = []

    for ch in subchunks:
        if ch.fourcc == "COMM":
            common = _decode_comm(ch.data)
        elif ch.fourcc in ("PRTL", "PRT1", "PRT2", "PRT3", "PRT4"):
            p = _decode_partial(ch.data)
            if p.index < 1 or p.index > 4:
                p.index = len(partials_by_idx) + 1
            partials_by_idx[p.index] = p
        elif ch.fourcc == "MTRX":
            matrix = _decode_matrix(ch.data)
        elif ch.fourcc == "MFXa":
            mfx = _decode_mfx(ch.data)
        else:
            unknown.append(ch.fourcc)

    partials = []
    for i in range(1, 5):
        if i in partials_by_idx:
            p = partials_by_idx[i]
            # Respect common partial_switches if set
            if not common.partial_switches[i - 1]:
                p.enabled = False
            partials.append(p)
        else:
            partials.append(Partial(index=i, enabled=False))

    return ZenCoreTone(
        common=common,
        partials=partials,
        matrix=matrix,
        mfx=mfx,
        unknown_chunks=unknown,
        format_version=format_version,
    )


def pack_zcor(tone: ZenCoreTone) -> bytes:
    """Serialize a :class:`ZenCoreTone` into a ``ZCOR`` chunk payload."""
    parts = [svz.pack_chunk("COMM", _encode_comm(tone.common))]
    for p in tone.partials:
        parts.append(svz.pack_chunk("PRTL", _encode_partial(p)))
    if tone.matrix.routes:
        parts.append(svz.pack_chunk("MTRX", _encode_matrix(tone.matrix)))
    parts.append(svz.pack_chunk("MFXa", _encode_mfx(tone.mfx)))
    return b"".join(parts)


def parse_mdla(data: bytes) -> ModelExpansionTone:
    """Parse an ``MDLa`` Model Expansion Tone chunk (with optional ``ABM1`` parameter block)."""
    if len(data) < _MDLA_SIZE:
        raise svz.SvzFormatError(f"MDLa chunk too short ({len(data)} < {_MDLA_SIZE})")
    model_id, cat_id, _flags, raw_name = struct.unpack_from(_MDLA_FMT, data, 0)
    abm_params = None
    if len(data) > _MDLA_SIZE:
        from . import abm
        abm_params = abm.decode_abm_payload(data[_MDLA_SIZE:], model_id)
    return ModelExpansionTone(
        name=_ascii(raw_name) or "Model Tone",
        category=CATEGORIES.get(cat_id, f"Category #{cat_id}"),
        model_id=model_id,
        model_name=MODEL_EXPANSIONS.get(model_id, f"Model Expansion #{model_id}"),
        chunk_size=len(data),
        abm_params=abm_params,
    )


def pack_mdla(tone: ModelExpansionTone, extra_payload: bytes = b"") -> bytes:
    """Serialize a :class:`ModelExpansionTone` into an ``MDLa`` chunk payload."""
    cat_id = next((k for k, v in CATEGORIES.items() if v == tone.category), 0)
    return struct.pack(_MDLA_FMT, tone.model_id, cat_id, 0, _pad_ascii(tone.name, 16)) + extra_payload


def parse_scen(data: bytes) -> ZenCoreScene:
    """Parse a ``SCEN`` 16-Part Scene chunk."""
    if len(data) < _SCEN_HEAD_SIZE:
        raise svz.SvzFormatError(f"SCEN chunk too short ({len(data)} < {_SCEN_HEAD_SIZE})")
    raw_name, tempo_x10, chorus_t, reverb_t, ifx1, ifx2, zone_count, _res = struct.unpack_from(_SCEN_HEAD_FMT, data, 0)
    pos = _SCEN_HEAD_SIZE
    zones = []
    for _ in range(min(zone_count, 16)):
        if pos + _SCEN_ZONE_SIZE > len(data):
            raise svz.SvzFormatError(f"SCEN chunk truncated while reading zone {len(zones) + 1}")
        (part, enabled, mute, midi_ch, klo, khi, vlo, vhi, transpose, level, pan,
         csend, rsend, bmsb, blsb, pc, zname) = struct.unpack_from(_SCEN_ZONE_FMT, data, pos)
        pos += _SCEN_ZONE_SIZE
        zones.append(SceneZone(
            part=part, enabled=bool(enabled), mute=bool(mute), midi_channel=midi_ch,
            key_low=klo, key_high=khi, vel_low=vlo, vel_high=vhi,
            transpose=transpose, level=level, pan=pan,
            chorus_send=csend, reverb_send=rsend,
            bank_msb=bmsb, bank_lsb=blsb, pc=pc,
            tone_name=_ascii(zname),
        ))
    return ZenCoreScene(
        name=_ascii(raw_name) or "Init Scene",
        tempo=tempo_x10 / 10.0,
        chorus_type=chorus_t,
        reverb_type=reverb_t,
        ifx_types=(ifx1, ifx2),
        zones=zones,
    )


def pack_scen(scene: ZenCoreScene) -> bytes:
    """Serialize a :class:`ZenCoreScene` into a ``SCEN`` chunk payload."""
    head = struct.pack(
        _SCEN_HEAD_FMT,
        _pad_ascii(scene.name, 16),
        int(round(scene.tempo * 10)),
        scene.chorus_type,
        scene.reverb_type,
        scene.ifx_types[0],
        scene.ifx_types[1],
        len(scene.zones),
        0,
    )
    zbytes = [
        struct.pack(
            _SCEN_ZONE_FMT,
            z.part, 1 if z.enabled else 0, 1 if z.mute else 0, z.midi_channel,
            z.key_low, z.key_high, z.vel_low, z.vel_high, z.transpose, z.level, z.pan,
            z.chorus_send, z.reverb_send, z.bank_msb, z.bank_lsb, z.pc,
            _pad_ascii(z.tone_name, 16),
        )
        for z in scene.zones[:16]
    ]
    return head + b"".join(zbytes)


def pack_hdr(name: str, category_id: int = 0, format_version: int = 1) -> bytes:
    """Serialize an ``HDRa`` bank/tone metadata chunk."""
    return struct.pack(_HDR_FMT, format_version, category_id, 0, _pad_ascii(name, 16))


def parse_svz(data: bytes, source_name: str = "") -> SvzBank:
    """Parse an entire ``.svz`` file into a :class:`SvzBank`."""
    container = svz.parse_svz_container(data)
    default_name = ""
    default_category = 0
    format_version = container.format_version

    tones = []
    drum_kits = []
    sn_acoustic_tones = []
    vtw_tones = []
    piano_tones = []
    ep_tones = []
    model_expansions = []
    scenes = []
    embedded_waves = []
    embedded_wave_pcm = {}
    unknown_chunks = []

    for ch in container.chunks:
        if ch.fourcc in ("HDRa", "META", "INFO") and len(ch.data) >= _HDR_SIZE:
            format_version, default_category, _flags, raw_name = struct.unpack_from(_HDR_FMT, ch.data, 0)
            default_name = _ascii(raw_name)
        elif ch.fourcc == "ZCOR":
            tones.append(parse_zcor(ch.data, default_name=default_name, default_category=default_category,
                                    format_version=format_version))
        elif ch.fourcc in ("DKIT", "DRUM"):
            from . import drums as roland_drums
            drum_kits.append(roland_drums.parse_dkit(ch.data, default_name=default_name))
        elif ch.fourcc in ("SNAC", "SNA "):
            from . import sn_acoustic as roland_sna
            sn_acoustic_tones.append(roland_sna.parse_snac(ch.data, default_name=default_name))
        elif ch.fourcc in ("VTW ", "VTWa"):
            from . import vtw as roland_vtw
            vtw_tones.append(roland_vtw.parse_vtw(ch.data, default_name=default_name))
        elif ch.fourcc in ("VPN ", "VPNa"):
            from . import keys as roland_keys
            piano_tones.append(roland_keys.parse_vpiano(ch.data, default_name=default_name))
        elif ch.fourcc == "SNAP":
            from . import keys as roland_keys
            piano_tones.append(roland_keys.parse_snap(ch.data, default_name=default_name))
        elif ch.fourcc == "SNEP":
            from . import keys as roland_keys
            ep_tones.append(roland_keys.parse_snep(ch.data, default_name=default_name))
        elif ch.fourcc == "MDLa":
            model_expansions.append(parse_mdla(ch.data))
        elif ch.fourcc == "SCEN":
            scenes.append(parse_scen(ch.data))
        elif ch.fourcc in ("WAVE", "SMPL"):
            wh = svz.parse_wave_header(ch.data)
            embedded_waves.append(wh)
            embedded_wave_pcm[wh.wave_id] = ch.data[svz._WAVE_HDR_SIZE:]
        else:
            unknown_chunks.append(ch.fourcc)

    return SvzBank(
        source_name=source_name,
        format_version=format_version,
        container_kind="SVZ",
        tones=tones,
        drum_kits=drum_kits,
        sn_acoustic_tones=sn_acoustic_tones,
        vtw_tones=vtw_tones,
        piano_tones=piano_tones,
        ep_tones=ep_tones,
        model_expansions=model_expansions,
        scenes=scenes,
        embedded_waves=embedded_waves,
        embedded_wave_pcm=embedded_wave_pcm,
        unknown_chunks=unknown_chunks,
    )


def bank_coverage(bank: SvzBank) -> dict:
    """Build a structured JSON-serializable coverage report for one parsed :class:`SvzBank`."""
    osc_types = Counter()
    structures = Counter()
    tvf_types = Counter()
    mfx_types = Counter()
    mfx_unmapped = Counter()
    model_expansions = Counter()
    phase1c_needed = Counter()
    rom_wave_ids = set()
    unknown_chunks = Counter(bank.unknown_chunks)

    partials_total = 0
    partials_enabled = 0
    step_lfo_partials = 0
    lfo2_active_partials = 0
    matrix_routes_active = 0

    for tone in bank.tones:
        unknown_chunks.update(tone.unknown_chunks)
        for pair_struct in (tone.common.structure_12, tone.common.structure_34):
            structures[pair_struct] += 1
            if pair_struct in _PHASE1C_STRUCTURES:
                phase1c_needed[f"Structure:{pair_struct}"] += 1

        if not tone.mfx.bypass and tone.mfx.mfx_type != 0:
            mfx_types[tone.mfx.mfx_name] += 1
            if not tone.mfx.mapped_in_phase1b:
                mfx_unmapped[tone.mfx.mfx_name] += 1
        else:
            mfx_types["Thru"] += 1

        matrix_routes_active += sum(1 for r in tone.matrix.routes if r.active)

        for p in tone.partials:
            partials_total += 1
            if not p.enabled:
                continue
            partials_enabled += 1
            osc_types[p.osc.osc_type] += 1
            if p.osc.osc_type in _PHASE1C_OSCS:
                phase1c_needed[f"Osc:{p.osc.osc_type}"] += 1
            if p.osc.osc_type in ("PCM", "PCM-Sync") and p.osc.wave_bank == "ROM":
                if p.osc.wave_id_l:
                    rom_wave_ids.add(p.osc.wave_id_l)
                if p.osc.wave_id_r:
                    rom_wave_ids.add(p.osc.wave_id_r)
            tvf_types[p.tvf.filter_type] += 1
            if p.tvf.filter_type in _PHASE1C_TVFS:
                phase1c_needed[f"TVF:{p.tvf.filter_type}"] += 1
            if p.step_lfo_enabled:
                step_lfo_partials += 1
                phase1c_needed["StepLFO"] += 1
            if p.lfo2.active:
                lfo2_active_partials += 1
                phase1c_needed["LFO2"] += 1

    for me in bank.model_expansions:
        model_expansions[me.model_name] += 1

    drum_keys_active = sum(sum(1 for k in dk.keys if k.enabled) for dk in bank.drum_kits)
    for dk in bank.drum_kits:
        if dk.mfx and not dk.mfx.bypass and dk.mfx.mfx_type != 0:
            mfx_types[dk.mfx.mfx_name] += 1
            if not dk.mfx.mapped_in_phase1b:
                mfx_unmapped[dk.mfx.mfx_name] += 1
    for sna in bank.sn_acoustic_tones:
        if sna.mfx and not sna.mfx.bypass and sna.mfx.mfx_type != 0:
            mfx_types[sna.mfx.mfx_name] += 1
            if not sna.mfx.mapped_in_phase1b:
                mfx_unmapped[sna.mfx.mfx_name] += 1

    return {
        "files": 1,
        "tones": len(bank.tones),
        "drum_kits": len(bank.drum_kits),
        "drum_keys_active": drum_keys_active,
        "sn_acoustic_tones": len(bank.sn_acoustic_tones),
        "vtw_tones": len(bank.vtw_tones),
        "piano_tones": len(bank.piano_tones),
        "ep_tones": len(bank.ep_tones),
        "scenes": len(bank.scenes),
        "model_expansions": dict(sorted(model_expansions.items())),
        "model_expansions_total": len(bank.model_expansions),
        "partials_total": partials_total,
        "partials_enabled": partials_enabled,
        "osc_types": dict(sorted(osc_types.items())),
        "structures": dict(sorted(structures.items())),
        "tvf_types": dict(sorted(tvf_types.items())),
        "mfx_types": dict(sorted(mfx_types.items())),
        "mfx_unmapped": dict(sorted(mfx_unmapped.items())),
        "step_lfo_partials": step_lfo_partials,
        "lfo2_active_partials": lfo2_active_partials,
        "matrix_routes_active": matrix_routes_active,
        "embedded_waves": len(bank.embedded_waves),
        "rom_wave_ids": sorted(rom_wave_ids),
        "phase1c_needed": dict(sorted(phase1c_needed.items())),
        "unknown_chunks": dict(sorted(unknown_chunks.items())),
    }


def merge_coverage(coverages: list[dict]) -> dict:
    """Merge multiple per-file coverage dicts into one aggregate summary."""
    sum_keys = ("files", "tones", "drum_kits", "drum_keys_active", "sn_acoustic_tones",
                "vtw_tones", "piano_tones", "ep_tones", "scenes",
                "model_expansions_total", "partials_total", "partials_enabled",
                "step_lfo_partials", "lfo2_active_partials", "matrix_routes_active", "embedded_waves")
    map_keys = ("model_expansions", "osc_types", "structures", "tvf_types", "mfx_types",
                "mfx_unmapped", "phase1c_needed", "unknown_chunks")
    out = {k: sum(c.get(k, 0) for c in coverages) for k in sum_keys}
    for k in map_keys:
        agg = Counter()
        for c in coverages:
            agg.update(c.get(k, {}))
        out[k] = dict(sorted(agg.items()))
    rom_ids = set()
    for c in coverages:
        rom_ids.update(c.get("rom_wave_ids", ()))
    out["rom_wave_ids"] = sorted(rom_ids)
    return out


def format_coverage(cov: dict) -> str:
    """Format a ZEN-Core coverage summary for human-readable ``--dry-run`` CLI output."""
    def _pairs(d):
        return ", ".join(f"{k}: {v}" for k, v in d.items()) if d else "none"

    extra_engines = []
    if cov.get("drum_kits"):
        extra_engines.append(f"{cov['drum_kits']} drum kits")
    if cov.get("sn_acoustic_tones"):
        extra_engines.append(f"{cov['sn_acoustic_tones']} SN-Acoustic")
    if cov.get("vtw_tones"):
        extra_engines.append(f"{cov['vtw_tones']} VTW organs")
    if cov.get("piano_tones"):
        extra_engines.append(f"{cov['piano_tones']} V-Piano/SN-AP")
    if cov.get("ep_tones"):
        extra_engines.append(f"{cov['ep_tones']} SN-EP")
    extra_str = (", " + ", ".join(extra_engines)) if extra_engines else ""

    file_label = ".svz/.SVD" if extra_engines else ".svz"
    lines = [
        f"ZEN-Core coverage ({cov['files']} {file_label} files): "
        f"{cov['tones']} tones{extra_str}, {cov['scenes']} scenes, "
        f"{cov['partials_enabled']}/{cov['partials_total']} active partials, "
        f"{cov['model_expansions_total']} Model Expansions (MDLa)",
        f"  Oscillators: {_pairs(cov['osc_types'])}",
        f"  Structures (pairs): {_pairs(cov['structures'])}",
        f"  TVF types: {_pairs(cov['tvf_types'])}",
        f"  MFX types: {_pairs(cov['mfx_types'])}",
        f"  Modulation: {cov['matrix_routes_active']} active Matrix Control routes, "
        f"{cov['lfo2_active_partials']} LFO2 partials, {cov['step_lfo_partials']} Step LFO partials",
        f"  Waves: {cov['embedded_waves']} embedded, {len(cov['rom_wave_ids'])} distinct ROM wave IDs",
    ]
    if cov["model_expansions"]:
        lines.append(f"  Model Expansions (MDLa): {_pairs(cov['model_expansions'])}")
    if cov["mfx_unmapped"]:
        lines.append(f"  MFX unmapped: {_pairs(cov['mfx_unmapped'])}")
    if cov["phase1c_needed"]:
        lines.append(f"  Needs Milestone 1C extensions: {_pairs(cov['phase1c_needed'])}")
    if cov["unknown_chunks"]:
        lines.append(f"  Unknown chunks (skipped): {_pairs(cov['unknown_chunks'])}")
    return "\n".join(lines)
