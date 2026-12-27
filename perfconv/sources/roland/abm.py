"""Roland ABM / ACB Model Expansion (``MDLa``) -> Oscairn VA (``org.oscairn.va``).

Converts Roland analog Model Expansion tones (JUNO-106, JUPITER-8, JX-8P, SH-101)
from ``.svz`` and ``.SVD`` ``MDLa`` chunks into ``org.oscairn.va`` Sounds and
Performance Parts referencing the data-driven ``org.oscairn.va.roland`` models:

- JUPITER-8 (``model_id=1``) -> ``org.oscairn.va.roland-jupiter-8``
- JUNO-106  (``model_id=2``) -> ``org.oscairn.va.roland-juno-106``
- JX-8P     (``model_id=3``) -> ``org.oscairn.va.roland-jx-8p``
- SH-101    (``model_id=4``) -> ``org.oscairn.va.roland-sh-101``

When the tone's BBD chorus is enabled (Juno-106 modes I / II / I+II, or CE-1
Chorus / Vibrato), an ``org.oscairn.effects.chorus`` node referencing
``org.oscairn.chorus.roland-juno-106-chorus`` or ``org.oscairn.chorus.roland-ce-1``
is chained after the VA instrument node. Non-analog Model Expansions (e.g., JD-800,
n/zyme, Vocal Designer) remain deferred cleanly.
"""
from dataclasses import dataclass, field
import struct

from ... import report, va
from . import mfx as roland_mfx, svz, zencore

# Supported ABM/ACB analog models: model_id -> (display_name, va_model_id, va_model_sha256)
ROLAND_VA_MODELS: dict[int, tuple[str, str, str]] = {
    1: ("JUPITER-8", va.MODEL_ROLAND_JUPITER_8, va.MODEL_ROLAND_JUPITER_8_SHA256),
    2: ("JUNO-106", va.MODEL_ROLAND_JUNO_106, va.MODEL_ROLAND_JUNO_106_SHA256),
    3: ("JX-8P", va.MODEL_ROLAND_JX_8P, va.MODEL_ROLAND_JX_8P_SHA256),
    4: ("SH-101", va.MODEL_ROLAND_SH_101, va.MODEL_ROLAND_SH_101_SHA256),
}

ABM_WAVES = {
    0: "Saw",
    1: "Pulse",
    2: "Triangle",
    3: "Sine",
    4: "Off",
}
ABM_WAVE_IDS = {v: k for k, v in ABM_WAVES.items()}

# Oscairn VA OscillatorWave enum: 0=Saw1, 1=Saw2, 2=Pulse/Square, 3=Triangle, 4=Sine
_ABM_WAVE_TO_VA = {
    "Saw": 0,
    "Pulse": 2,
    "Triangle": 3,
    "Sine": 4,
    "Off": 0,
}

ABM_LFO_WAVES = {
    0: "Triangle",
    1: "Sine",
    2: "Saw",
    3: "Square",
    4: "Random",
}
ABM_LFO_WAVE_IDS = {v: k for k, v in ABM_LFO_WAVES.items()}

# Oscairn VA LFO Wave enum: 0=Tri, 1=Saw, 2=Sin, 3=Sqr, 4=S&H
_ABM_LFO_TO_VA = {
    "Triangle": 0,
    "Saw": 1,
    "Sine": 2,
    "Square": 3,
    "Random": 4,
}

# BBD Chorus modes
CHORUS_MODES = {
    0: "Off",
    1: "Juno I",
    2: "Juno II",
    3: "Juno I+II",
    4: "CE-1 Chorus",
    5: "CE-1 Vibrato",
}

_ABM_MAGIC = b"ABM1"
# Open-spec little-endian parameter block following the 20-byte MDLa header:
# 4s magic("ABM1"),
# B mono, B unison, B unison_detune, B porta_on, B porta_time, B bend_up, B bend_down, B level, b pan, B age_drift,
# B osc1_wave, b osc1_oct, b osc1_tune, B osc1_pw, B osc1_pwm_lfo, b osc1_pwm_env, B osc1_level,
# B osc2_wave, b osc2_oct, b osc2_coarse, b osc2_detune, B osc2_pw, B osc2_level, B sync, B xmod, B ring,
# B sub_level, b sub_oct, B noise_level, B noise_tone,
# B hpf_cutoff, B filter_slope_12, B cutoff, B resonance, b feg_depth, B flfo_depth, B keyfollow, B drive,
# B feg_a, B feg_d, B feg_s, B feg_r,
# B aeg_a, B aeg_d, B aeg_s, B aeg_r, B amp_vel,
# B lfo_wave, B lfo_rate, B lfo_delay, B lfo_pitch_depth,
# B chorus_mode
_ABM_FMT = "<4sBBBBBBBBbBBbbBBbBBbbbBBBBBBbBBBBBBbBBBBBBBBBBBBBBBBB"
_ABM_SIZE = struct.calcsize(_ABM_FMT)


@dataclass
class AbmParams:
    """Open-spec parameter set for Roland ABM/ACB analog Model Expansion tones."""

    # Voice / Global
    mono: bool = False
    unison: int = 0             # 0=off, 1=2-voice, 2=4-voice
    unison_detune: int = 0      # 0..15
    portamento_on: bool = False
    portamento_time: int = 0    # 0..127
    bend_up: int = 2            # 0..24 semitones
    bend_down: int = 2          # 0..24 semitones
    level: int = 100            # 0..127
    pan: int = 0                # -63..63
    age_drift: int = 64         # 0..127 (analog voltage drift / age)

    # Oscillator 1 (DCO/VCO 1)
    osc1_wave: str = "Saw"      # Saw, Pulse, Triangle, Sine, Off
    osc1_octave: int = 0        # -3..+3
    osc1_tune: int = 0          # -63..63 fine
    osc1_pw: int = 64           # 0..127 (64 = 50% square)
    osc1_pwm_lfo: int = 0       # 0..127
    osc1_pwm_env: int = 0       # -63..63
    osc1_level: int = 127       # 0..127

    # Oscillator 2 (VCO/DCO 2: JUPITER-8, JX-8P)
    osc2_wave: str = "Off"      # Saw, Pulse, Triangle, Sine, Off
    osc2_octave: int = 0        # -3..+3
    osc2_coarse: int = 0        # -24..24 semitones
    osc2_detune: int = 0        # -63..63 fine
    osc2_pw: int = 64           # 0..127
    osc2_level: int = 0         # 0..127
    sync: bool = False          # hard sync
    xmod: int = 0               # 0..127 cross-mod / FM depth
    ring: int = 0               # 0..127 ring-mod depth

    # Sub-Oscillator & Noise (JUNO-106, SH-101)
    sub_level: int = 0          # 0..127
    sub_octave: int = -1        # -2 or -1
    noise_level: int = 0        # 0..127
    noise_tone: int = 64        # 0..127

    # VCF & HPF
    hpf_cutoff: int = 0         # 0..127 (0 = off/bypass)
    filter_slope: str = "-24dB"  # "-24dB" or "-12dB"
    cutoff: int = 96            # 0..127
    resonance: int = 0          # 0..127
    filter_env_depth: int = 32  # -63..63
    filter_lfo_depth: int = 0   # 0..127
    filter_keyfollow: int = 64  # 0..127
    filter_drive: int = 0       # 0..127

    # Filter Envelope (ADSR)
    feg_attack: int = 0         # 0..127
    feg_decay: int = 48         # 0..127
    feg_sustain: int = 64       # 0..127
    feg_release: int = 32       # 0..127

    # Amp Envelope (ADSR)
    aeg_attack: int = 0         # 0..127
    aeg_decay: int = 40         # 0..127
    aeg_sustain: int = 100      # 0..127
    aeg_release: int = 32       # 0..127
    amp_vel_sens: int = 32      # 0..127

    # LFO
    lfo_wave: str = "Triangle"  # Triangle, Sine, Saw, Square, Random
    lfo_rate: int = 48          # 0..127
    lfo_delay: int = 0          # 0..127
    lfo_pitch_depth: int = 0    # 0..127

    # BBD Chorus
    chorus_mode: int = 0        # 0=Off, 1=Juno I, 2=Juno II, 3=Juno I+II, 4=CE-1 Chorus, 5=CE-1 Vibrato

    # Optional MFX
    mfx: zencore.MfxBlock = field(default_factory=zencore.MfxBlock)


def is_supported_model(model_id: int) -> bool:
    """Return True if *model_id* maps to a data-driven ``org.oscairn.va.roland`` model."""
    return model_id in ROLAND_VA_MODELS


def default_params_for_model(model_id: int) -> AbmParams:
    """Return sensible model-accurate defaults when an ``MDLa`` chunk carries only a header."""
    if model_id == 2:  # JUNO-106: DCO Saw + Sub + 24dB LPF + Chorus I
        return AbmParams(
            mono=False, osc1_wave="Saw", osc1_level=127,
            sub_level=56, sub_octave=-1,
            cutoff=88, resonance=18, filter_env_depth=28,
            feg_attack=4, feg_decay=52, feg_sustain=68, feg_release=40,
            aeg_attack=4, aeg_decay=48, aeg_sustain=108, aeg_release=44,
            chorus_mode=1,
        )
    if model_id == 1:  # JUPITER-8: Dual VCO Saw/Saw slightly detuned + 24dB LPF
        return AbmParams(
            mono=False, osc1_wave="Saw", osc1_level=115,
            osc2_wave="Saw", osc2_detune=6, osc2_level=110,
            cutoff=92, resonance=20, filter_env_depth=36,
            feg_attack=8, feg_decay=54, feg_sustain=64, feg_release=38,
            aeg_attack=6, aeg_decay=44, aeg_sustain=104, aeg_release=40,
            chorus_mode=0,
        )
    if model_id == 3:  # JX-8P: Dual DCO warm pad/brass + Chorus I
        return AbmParams(
            mono=False, osc1_wave="Saw", osc1_level=110,
            osc2_wave="Pulse", osc2_detune=8, osc2_pw=52, osc2_level=105,
            cutoff=84, resonance=14, filter_env_depth=26,
            feg_attack=14, feg_decay=60, feg_sustain=72, feg_release=48,
            aeg_attack=12, aeg_decay=52, aeg_sustain=112, aeg_release=52,
            chorus_mode=1,
        )
    if model_id == 4:  # SH-101: Mono VCO + Sub + punchy envelopes
        return AbmParams(
            mono=True, osc1_wave="Saw", osc1_level=127,
            sub_level=72, sub_octave=-1, noise_level=8,
            cutoff=76, resonance=36, filter_env_depth=44, filter_drive=24,
            feg_attack=0, feg_decay=36, feg_sustain=32, feg_release=24,
            aeg_attack=0, aeg_decay=32, aeg_sustain=96, aeg_release=20,
            chorus_mode=0,
        )
    return AbmParams()


def _clamp_i(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def encode_abm_payload(params: AbmParams) -> bytes:
    """Serialize :class:`AbmParams` into the ``ABM1`` binary payload (plus optional ``MFXa``)."""
    body = struct.pack(
        _ABM_FMT,
        _ABM_MAGIC,
        1 if params.mono else 0,
        _clamp_i(params.unison, 0, 2),
        _clamp_i(params.unison_detune, 0, 15),
        1 if params.portamento_on else 0,
        _clamp_i(params.portamento_time, 0, 127),
        _clamp_i(params.bend_up, 0, 24),
        _clamp_i(params.bend_down, 0, 24),
        _clamp_i(params.level, 0, 127),
        _clamp_i(params.pan, -63, 63),
        _clamp_i(params.age_drift, 0, 127),
        ABM_WAVE_IDS.get(params.osc1_wave, 0),
        _clamp_i(params.osc1_octave, -3, 3),
        _clamp_i(params.osc1_tune, -63, 63),
        _clamp_i(params.osc1_pw, 0, 127),
        _clamp_i(params.osc1_pwm_lfo, 0, 127),
        _clamp_i(params.osc1_pwm_env, -63, 63),
        _clamp_i(params.osc1_level, 0, 127),
        ABM_WAVE_IDS.get(params.osc2_wave, 4),
        _clamp_i(params.osc2_octave, -3, 3),
        _clamp_i(params.osc2_coarse, -24, 24),
        _clamp_i(params.osc2_detune, -63, 63),
        _clamp_i(params.osc2_pw, 0, 127),
        _clamp_i(params.osc2_level, 0, 127),
        1 if params.sync else 0,
        _clamp_i(params.xmod, 0, 127),
        _clamp_i(params.ring, 0, 127),
        _clamp_i(params.sub_level, 0, 127),
        _clamp_i(params.sub_octave, -2, -1),
        _clamp_i(params.noise_level, 0, 127),
        _clamp_i(params.noise_tone, 0, 127),
        _clamp_i(params.hpf_cutoff, 0, 127),
        1 if params.filter_slope == "-12dB" else 0,
        _clamp_i(params.cutoff, 0, 127),
        _clamp_i(params.resonance, 0, 127),
        _clamp_i(params.filter_env_depth, -63, 63),
        _clamp_i(params.filter_lfo_depth, 0, 127),
        _clamp_i(params.filter_keyfollow, 0, 127),
        _clamp_i(params.filter_drive, 0, 127),
        _clamp_i(params.feg_attack, 0, 127),
        _clamp_i(params.feg_decay, 0, 127),
        _clamp_i(params.feg_sustain, 0, 127),
        _clamp_i(params.feg_release, 0, 127),
        _clamp_i(params.aeg_attack, 0, 127),
        _clamp_i(params.aeg_decay, 0, 127),
        _clamp_i(params.aeg_sustain, 0, 127),
        _clamp_i(params.aeg_release, 0, 127),
        _clamp_i(params.amp_vel_sens, 0, 127),
        ABM_LFO_WAVE_IDS.get(params.lfo_wave, 0),
        _clamp_i(params.lfo_rate, 0, 127),
        _clamp_i(params.lfo_delay, 0, 127),
        _clamp_i(params.lfo_pitch_depth, 0, 127),
        _clamp_i(params.chorus_mode, 0, 5),
    )
    tail = svz.pack_chunk("MFXa", zencore._encode_mfx(params.mfx)) if (
        params.mfx and not params.mfx.bypass and params.mfx.mfx_type != 0
    ) else b""
    return body + tail


def decode_abm_payload(extra: bytes, model_id: int) -> AbmParams | None:
    """Decode an ``ABM1`` parameter block following the 20-byte ``MDLa`` header, or return None."""
    if len(extra) < _ABM_SIZE or extra[:4] != _ABM_MAGIC:
        return None
    vals = struct.unpack_from(_ABM_FMT, extra, 0)
    (
        _magic,
        mono, unison, unison_detune, porta_on, porta_time, bend_up, bend_down, level, pan, age_drift,
        o1_wave, o1_oct, o1_tune, o1_pw, o1_pwm_lfo, o1_pwm_env, o1_lvl,
        o2_wave, o2_oct, o2_coarse, o2_detune, o2_pw, o2_lvl, sync, xmod, ring,
        sub_lvl, sub_oct, noise_lvl, noise_tone,
        hpf_cut, flt_slope_12, cutoff, res, feg_depth, flfo_depth, keyfollow, drive,
        feg_a, feg_d, feg_s, feg_r,
        aeg_a, aeg_d, aeg_s, aeg_r, amp_vel,
        lfo_wave, lfo_rate, lfo_delay, lfo_pitch,
        chorus_mode,
    ) = vals

    mfx = zencore.MfxBlock()
    pos = _ABM_SIZE
    if pos + 8 <= len(extra) and extra[pos:pos + 4] == b"MFXa":
        mfx_size = struct.unpack_from("<I", extra, pos + 4)[0]
        if pos + 8 + mfx_size <= len(extra):
            mfx = zencore._decode_mfx(extra[pos + 8:pos + 8 + mfx_size])

    return AbmParams(
        mono=bool(mono),
        unison=_clamp_i(unison, 0, 2),
        unison_detune=_clamp_i(unison_detune, 0, 15),
        portamento_on=bool(porta_on),
        portamento_time=_clamp_i(porta_time, 0, 127),
        bend_up=_clamp_i(bend_up, 0, 24),
        bend_down=_clamp_i(bend_down, 0, 24),
        level=_clamp_i(level, 0, 127),
        pan=_clamp_i(pan, -63, 63),
        age_drift=_clamp_i(age_drift, 0, 127),
        osc1_wave=ABM_WAVES.get(o1_wave, "Saw"),
        osc1_octave=_clamp_i(o1_oct, -3, 3),
        osc1_tune=_clamp_i(o1_tune, -63, 63),
        osc1_pw=_clamp_i(o1_pw, 0, 127),
        osc1_pwm_lfo=_clamp_i(o1_pwm_lfo, 0, 127),
        osc1_pwm_env=_clamp_i(o1_pwm_env, -63, 63),
        osc1_level=_clamp_i(o1_lvl, 0, 127),
        osc2_wave=ABM_WAVES.get(o2_wave, "Off"),
        osc2_octave=_clamp_i(o2_oct, -3, 3),
        osc2_coarse=_clamp_i(o2_coarse, -24, 24),
        osc2_detune=_clamp_i(o2_detune, -63, 63),
        osc2_pw=_clamp_i(o2_pw, 0, 127),
        osc2_level=_clamp_i(o2_lvl, 0, 127),
        sync=bool(sync),
        xmod=_clamp_i(xmod, 0, 127),
        ring=_clamp_i(ring, 0, 127),
        sub_level=_clamp_i(sub_lvl, 0, 127),
        sub_octave=-2 if sub_oct <= -2 else -1,
        noise_level=_clamp_i(noise_lvl, 0, 127),
        noise_tone=_clamp_i(noise_tone, 0, 127),
        hpf_cutoff=_clamp_i(hpf_cut, 0, 127),
        filter_slope="-12dB" if flt_slope_12 else "-24dB",
        cutoff=_clamp_i(cutoff, 0, 127),
        resonance=_clamp_i(res, 0, 127),
        filter_env_depth=_clamp_i(feg_depth, -63, 63),
        filter_lfo_depth=_clamp_i(flfo_depth, 0, 127),
        filter_keyfollow=_clamp_i(keyfollow, 0, 127),
        filter_drive=_clamp_i(drive, 0, 127),
        feg_attack=_clamp_i(feg_a, 0, 127),
        feg_decay=_clamp_i(feg_d, 0, 127),
        feg_sustain=_clamp_i(feg_s, 0, 127),
        feg_release=_clamp_i(feg_r, 0, 127),
        aeg_attack=_clamp_i(aeg_a, 0, 127),
        aeg_decay=_clamp_i(aeg_d, 0, 127),
        aeg_sustain=_clamp_i(aeg_s, 0, 127),
        aeg_release=_clamp_i(aeg_r, 0, 127),
        amp_vel_sens=_clamp_i(amp_vel, 0, 127),
        lfo_wave=ABM_LFO_WAVES.get(lfo_wave, "Triangle"),
        lfo_rate=_clamp_i(lfo_rate, 0, 127),
        lfo_delay=_clamp_i(lfo_delay, 0, 127),
        lfo_pitch_depth=_clamp_i(lfo_pitch, 0, 127),
        chorus_mode=_clamp_i(chorus_mode, 0, 5),
        mfx=mfx,
    )


def pack_mdla_abm(tone: zencore.ModelExpansionTone, params: AbmParams | None = None) -> bytes:
    """Serialize a :class:`zencore.ModelExpansionTone` with full :class:`AbmParams` into an ``MDLa`` chunk."""
    p = params if params is not None else (tone.abm_params if isinstance(tone.abm_params, AbmParams) else default_params_for_model(tone.model_id))
    return zencore.pack_mdla(tone, encode_abm_payload(p))


def _scale(v: int, in_lo: int, in_hi: int, out_lo: int, out_hi: int) -> int:
    if in_hi == in_lo:
        return out_lo
    t = max(0.0, min(1.0, (v - in_lo) / float(in_hi - in_lo)))
    return _clamp_i(round(out_lo + t * (out_hi - out_lo)), min(out_lo, out_hi), max(out_lo, out_hi))


def _abm_to_va_values(p: AbmParams) -> dict[str, tuple[int, str, str]]:
    """Map :class:`AbmParams` into ``va.patch_text`` parameter dictionary entries."""
    vals: dict[str, tuple[int, str, str]] = {}

    def put(name: str, value: int):
        if name in va.PARAMS:
            _, lo, hi, _ = va.PARAMS[name]
            vals[name] = (_clamp_i(value, lo, hi), "mdla", name)

    # Global / Voice
    put("Part Mono/Poly Mode", 0 if p.mono else 1)
    put("Unison", p.unison)
    put("Unison Detune", p.unison_detune)
    put("Portamento Master Switch", 1 if p.portamento_on else 0)
    put("Part Portamento Switch", 1 if p.portamento_on else 0)
    put("Part Portamento Time", p.portamento_time)
    put("Part Pitch Bend Range Upper", 64 + _clamp_i(p.bend_up, 0, 24))
    put("Part Pitch Bend Range Lower", 64 - _clamp_i(p.bend_down, 0, 24))
    put("Voltage Drift", p.age_drift)

    # Oscillator 1
    o1_lvl = 0 if p.osc1_wave == "Off" else _scale(p.osc1_level, 0, 127, 0, 511)
    put("Osc1 Oscillator Wave", _ABM_WAVE_TO_VA.get(p.osc1_wave, 0))
    put("Osc1 Oscillator Octave", 3 + p.osc1_octave)
    put("Osc1 Oscillator Pitch", 504 + _clamp_i(round(p.osc1_tune * 4), -252, 252))
    put("Osc1 Oscillator Pulse Width", _scale(p.osc1_pw, 0, 127, 0, 255))
    put("Osc1 Oscillator Pulse Width LFO Depth", 128 + _scale(p.osc1_pwm_lfo, 0, 127, 0, 127))
    put("Osc1 Oscillator Pulse Width EG Depth", 128 + _scale(p.osc1_pwm_env, -63, 63, -127, 127))
    put("Osc1 Oscillator Out Level", o1_lvl)

    # Oscillator 2
    o2_lvl = 0 if p.osc2_wave == "Off" else _scale(p.osc2_level, 0, 127, 0, 511)
    o2_pitch = 504 + p.osc2_coarse * 21 + round(p.osc2_detune * 4)
    put("Osc2 Oscillator Wave", _ABM_WAVE_TO_VA.get(p.osc2_wave, 0))
    put("Osc2 Oscillator Octave", 3 + p.osc2_octave)
    put("Osc2 Oscillator Pitch", _clamp_i(o2_pitch, 0, 1008))
    put("Osc2 Oscillator Pulse Width", _scale(p.osc2_pw, 0, 127, 0, 255))
    put("Osc2 Oscillator Out Level", o2_lvl)
    if p.sync:
        put("Osc2 Oscillator Self Sync Pitch", 64)
    if p.xmod > 0:
        put("Osc1 Oscillator FM Level", _scale(p.xmod, 0, 127, 0, 255))
    if p.ring > 0:
        put("Osc2 Oscillator Ring Level", _scale(p.ring, 0, 127, 0, 255))

    # Oscillator 3 as Sub-Oscillator (Square at -1 or -2 octaves)
    put("Osc3 Oscillator Wave", 2)  # Pulse/Square
    put("Osc3 Oscillator Octave", 3 + p.sub_octave)
    put("Osc3 Oscillator Out Level", _scale(p.sub_level, 0, 127, 0, 511))

    # Noise Generator
    put("Noise Generator Out Level", _scale(p.noise_level, 0, 127, 0, 511))
    put("Noise Generator Tone", p.noise_tone)

    # Filter 1 (LPF24 or LPF12)
    put("Filter1 Filter Type", 3 if p.filter_slope == "-12dB" else 1)
    put("Filter1 Filter Cutoff", _scale(p.cutoff, 0, 127, 0, 1023))
    put("Filter1 Filter Resonance", _scale(p.resonance, 0, 127, 0, 255))
    put("Filter1 Filter Cutoff EG Depth", _scale(p.filter_env_depth, -63, 63, 64, 448))
    put("Filter1 Filter Cutoff LFO Depth", 256 + _scale(p.filter_lfo_depth, 0, 127, 0, 192))
    put("Filter1 Filter Cutoff Key Follow", _scale(p.filter_keyfollow, 0, 127, 0, 5))
    put("Filter1 Filter Saturator Drive", _scale(p.filter_drive, 0, 127, 0, 80))

    # Filter 2 (HPF12 when hpf_cutoff > 0, else thru)
    if p.hpf_cutoff > 0:
        put("Filter2 Filter Type", 7)  # HPF12
        put("Filter2 Filter Cutoff", _scale(p.hpf_cutoff, 0, 127, 0, 768))
    else:
        put("Filter2 Filter Type", 0)  # Thru

    # Filter EG (ADSR)
    put("Filter Cutoff EG Attack Time", _scale(p.feg_attack, 0, 127, 0, 255))
    put("Filter Cutoff EG Decay Time", _scale(p.feg_decay, 0, 127, 0, 255))
    put("Filter Cutoff EG Sustain Level", _scale(p.feg_sustain, 0, 127, 0, 511))
    put("Filter Cutoff EG Release Time", _scale(p.feg_release, 0, 127, 0, 255))

    # Amp EG & Level
    put("Amplitude Level", _scale(p.level, 0, 127, 0, 511))
    put("Amplitude Level Velocity Sensitivity", 256 + _scale(p.amp_vel_sens, 0, 127, 0, 255))
    put("Amplitude EG Attack Time", _scale(p.aeg_attack, 0, 127, 0, 255))
    put("Amplitude EG Decay Time", _scale(p.aeg_decay, 0, 127, 0, 255))
    put("Amplitude EG Sustain Level", _scale(p.aeg_sustain, 0, 127, 0, 511))
    put("Amplitude EG Release Time", _scale(p.aeg_release, 0, 127, 0, 255))

    # LFO (shared rate/wave routed to Pitch, Filter, and Osc1 PWM)
    lfo_w = _ABM_LFO_TO_VA.get(p.lfo_wave, 0)
    lfo_spd = _scale(p.lfo_rate, 0, 127, 0, 415)
    put("Pitch LFO Wave", lfo_w)
    put("Pitch LFO Speed", lfo_spd)
    put("Pitch LFO Delay Time", p.lfo_delay)
    if p.lfo_pitch_depth > 0:
        pdepth = 247 + _scale(p.lfo_pitch_depth, 0, 127, 0, 247)
        put("Osc1 Oscillator Pitch LFO Depth", pdepth)
        if o2_lvl > 0:
            put("Osc2 Oscillator Pitch LFO Depth", pdepth)

    put("Filter Cutoff LFO Wave", lfo_w)
    put("Filter Cutoff LFO Speed", lfo_spd)
    put("Filter Cutoff LFO Delay Time", p.lfo_delay)

    put("Osc1 Oscillator LFO Wave", lfo_w)
    put("Osc1 Oscillator LFO Speed", lfo_spd)
    put("Osc1 Oscillator LFO Delay Time", p.lfo_delay)

    return vals


def _build_bbd_chorus(chorus_mode: int, plugins, role: str = "insertion-a") -> roland_mfx.MappedEffect | None:
    """Build a Juno-106 or CE-1 BBD Chorus effect node when *chorus_mode* > 0."""
    if chorus_mode == 1:  # Juno I
        return roland_mfx.map_mfx(42, (24, 64, 64), plugins=plugins, role=role)
    if chorus_mode == 2:  # Juno II
        return roland_mfx.map_mfx(42, (38, 88, 68), plugins=plugins, role=role)
    if chorus_mode == 3:  # Juno I+II
        return roland_mfx.map_mfx(42, (72, 104, 72), plugins=plugins, role=role)
    if chorus_mode == 4:  # CE-1 Chorus
        return roland_mfx.map_mfx(41, (30, 72, 0, 36, 64), plugins=plugins, role=role)
    if chorus_mode == 5:  # CE-1 Vibrato
        return roland_mfx.map_mfx(41, (58, 92, 0, 28, 127), plugins=plugins, role=role)
    return None


def convert_abm_tone(me: zencore.ModelExpansionTone, plugins, part_report: dict,
                     with_effects: bool = True) -> dict:
    """Convert a supported Roland ``MDLa`` tone into an ``org.oscairn.va`` node descriptor."""
    if not is_supported_model(me.model_id):
        raise ValueError(f"unsupported Roland Model Expansion {me.model_name!r} (id={me.model_id})")

    model_label, va_model_id, va_model_sha = ROLAND_VA_MODELS[me.model_id]
    part_report["target"] = va.PLUGIN_ID

    params = me.abm_params if isinstance(me.abm_params, AbmParams) else default_params_for_model(me.model_id)
    va_vals = _abm_to_va_values(params)
    patch_str, _outside = va.patch_text(va_vals)

    va_version = plugins.version(va.PLUGIN_ID)
    pooled = plugins.pooled(va.PLUGIN_ID)
    state_bytes = (
        va.state(patch_str, version=va_version, model_id=va_model_id)
        if pooled
        else va.snapshot(patch_str, me.name, version=va_version, model_id=va_model_id)
    )
    assets_refs = va.model_assets(va_version, model_id=va_model_id, sha256=va_model_sha)

    report.add(part_report, report.CONVERTED, "MDLa", f"{model_label} ({va_model_id})")
    report.add(part_report, report.CONVERTED, "MDLa", "Oscillators/Filter/Envelopes")

    fx_chain: list[roland_mfx.MappedEffect] = []
    if with_effects and params.chorus_mode > 0:
        chorus = _build_bbd_chorus(params.chorus_mode, plugins, role="insertion-a")
        if chorus is not None:
            fx_chain.append(chorus)
            report.add(part_report, report.CONVERTED, "MDLa",
                       f"BBD Chorus ({CHORUS_MODES.get(params.chorus_mode, params.chorus_mode)})")

    if with_effects and params.mfx and not params.mfx.bypass and params.mfx.mfx_type != 0:
        mfx_role = "insertion-b" if fx_chain else "insertion-a"
        mapped = roland_mfx.convert_mfx(params.mfx, plugins, part_report, role=mfx_role)
        if mapped is not None:
            fx_chain.append(mapped)

    return {
        "engine": f"ABM {model_label}",
        "plugin_id": va.PLUGIN_ID,
        "plugin_version": va_version,
        "model_id": va_model_id,
        "name": me.name,
        "category": me.category or "Synth",
        "level": _clamp_i(params.level, 0, 127) / 127.0,
        "pan": max(-1.0, min(1.0, params.pan / 63.0)),
        "state": state_bytes,
        "assets_refs": assets_refs,
        "item_choices": None,
        "pooled": pooled,
        "fx_chain": fx_chain,
        "archive_assets": {},
    }
