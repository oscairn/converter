"""Roland SuperNATURAL Acoustic (``SNAC`` / ``SNA ``) parser, packer, and Oscairn converter.

Decodes Roland SuperNATURAL Acoustic tones across instrument families (Strings, Brass,
Woodwind, Guitar, Bass, Plucked, Mallet, Choir, Percussion, Acoustic Piano, Electric
Piano, Organ, Synth) and routes each tone to the matching Oscairn engine:
- Acoustic Piano -> ``org.oscairn.piano``
- Electric Piano -> ``org.oscairn.ep``
- Organ -> ``org.oscairn.organ``
- Synth -> ``org.oscairn.va``
- Orchestral & Band acoustic families -> ``org.oscairn.sampler`` (with family-calibrated
  TVF/TVA/LFO/Mod-Wheel/Expression curves, optional stereo layering, and articulation
  bow/breath/fret noise partial when enabled) + MFX chain.
"""
from dataclasses import dataclass, field
import struct

from ... import report
from . import svz, zencore

SN_ACOUSTIC_FAMILIES = {
    0: "Strings",
    1: "Brass",
    2: "Woodwind",
    3: "Guitar",
    4: "Bass",
    5: "Plucked",
    6: "Mallet",
    7: "Choir",
    8: "Percussion",
    9: "Acoustic Piano",
    10: "Electric Piano",
    11: "Organ",
    12: "Synth",
}
SN_ACOUSTIC_FAMILY_IDS = {v: k for k, v in SN_ACOUSTIC_FAMILIES.items()}

# Binary layout for SNAC / SNA  chunks (little-endian, versioned, fail-soft)
# 16s name, B family_id, 16s sub_model,
# b tone_color (-63..63), b attack (-63..63), b decay (-63..63), b release (-63..63),
# B vib_rate (0..127), B vib_depth (0..127), B vib_delay (0..127),
# B dyn_sens (0..127), B legato (0/1), B porta_time (0..127),
# B art_noise (0..127), B body_res (0..127), B stereo_width (0..127),
# B bend_up (0..24), B bend_down (0..24), b fine_tune (-50..50),
# B level (0..127), b pan (-63..63), H wave_id_l
_SNAC_FMT = "<16sB16sbbbbBBBBBBBBBBBbBbH"
_SNAC_SIZE = struct.calcsize(_SNAC_FMT)

# Family voicing profiles for Sampler-targeted SuperNATURAL Acoustic tones:
# (va_wave, base_cutoff, base_res, base_atk, base_dec, base_sus, base_rel, default_legato, noise_wave)
_FAMILY_PROFILES: dict[str, tuple[str, int, int, int, int, int, int, bool, str]] = {
    "Strings":    ("Saw",      680,  40, 34, 48, 118, 46, False, "PinkNoise"),
    "Brass":      ("Saw",      740,  75, 16, 40, 112, 24, False, "WhiteNoise"),
    "Woodwind":   ("Triangle", 640,  55, 18, 36, 116, 22, True,  "PinkNoise"),
    "Guitar":     ("Triangle", 760,  30,  2, 58,  24, 34, False, "WhiteNoise"),
    "Bass":       ("Triangle", 540,  35,  2, 54,  40, 26, False, "PinkNoise"),
    "Plucked":    ("Saw",      820,  28,  1, 52,  16, 40, False, "WhiteNoise"),
    "Mallet":     ("Sine",     860,  20,  0, 62,  12, 48, False, "WhiteNoise"),
    "Choir":      ("Triangle", 600,  65, 38, 44, 120, 48, False, "PinkNoise"),
    "Percussion": ("Triangle", 800,  30,  0, 42,   0, 28, False, "WhiteNoise"),
}


@dataclass
class SuperNaturalAcousticTone:
    """Typed IR for a Roland SuperNATURAL Acoustic (``SNAC`` / ``SNA ``) tone."""

    name: str = "SN Strings"
    family: str = "Strings"
    sub_model: str = "Ensemble"
    tone_color: int = 0          # -63..63 (darker..brighter)
    attack: int = 0              # -63..63 offset
    decay: int = 0               # -63..63 offset
    release: int = 0             # -63..63 offset
    vibrato_rate: int = 56       # 0..127
    vibrato_depth: int = 24      # 0..127
    vibrato_delay: int = 20      # 0..127
    dynamics_sens: int = 64      # 0..127
    legato: bool = False
    portamento_time: int = 0     # 0..127
    articulation_noise: int = 0  # 0..127 (bow / breath / fret / hammer noise)
    body_resonance: int = 48     # 0..127
    stereo_width: int = 64       # 0..127
    bend_up: int = 2             # 0..24
    bend_down: int = 2           # 0..24
    fine_tune: int = 0           # -50..50
    level: int = 100             # 0..127
    pan: int = 0                 # -63..63
    wave_id_l: int = 0
    mfx: zencore.MfxBlock = field(default_factory=zencore.MfxBlock)


def _clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def _ascii(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()


def _pad_ascii(text: str, length: int = 16) -> bytes:
    return text.encode("ascii", errors="replace")[:length].ljust(length, b"\x00")


def parse_snac(data: bytes, default_name: str = "") -> SuperNaturalAcousticTone:
    """Parse an ``SNAC`` / ``SNA `` chunk payload into a :class:`SuperNaturalAcousticTone`."""
    if len(data) < _SNAC_SIZE:
        raise svz.SvzFormatError(f"SNAC chunk too short ({len(data)} < {_SNAC_SIZE})")
    (raw_name, fam_id, raw_sub,
     tcolor, atk, dec, rel,
     vrate, vdepth, vdelay,
     dyn, legato, porta,
     anoise, bres, width,
     bup, bdn, ftune,
     level, pan, wid_l) = struct.unpack_from(_SNAC_FMT, data, 0)

    pos = _SNAC_SIZE
    mfx = zencore.MfxBlock()
    if pos + 8 <= len(data) and data[pos:pos + 4] == b"MFXa":
        mfx_size = struct.unpack_from("<I", data, pos + 4)[0]
        if pos + 8 + mfx_size <= len(data):
            mfx = zencore._decode_mfx(data[pos + 8:pos + 8 + mfx_size])

    return SuperNaturalAcousticTone(
        name=_ascii(raw_name) or default_name or "SN Acoustic",
        family=SN_ACOUSTIC_FAMILIES.get(fam_id, "Strings"),
        sub_model=_ascii(raw_sub) or "Standard",
        tone_color=_clamp(tcolor, -63, 63),
        attack=_clamp(atk, -63, 63),
        decay=_clamp(dec, -63, 63),
        release=_clamp(rel, -63, 63),
        vibrato_rate=_clamp(vrate, 0, 127),
        vibrato_depth=_clamp(vdepth, 0, 127),
        vibrato_delay=_clamp(vdelay, 0, 127),
        dynamics_sens=_clamp(dyn, 0, 127),
        legato=bool(legato),
        portamento_time=_clamp(porta, 0, 127),
        articulation_noise=_clamp(anoise, 0, 127),
        body_resonance=_clamp(bres, 0, 127),
        stereo_width=_clamp(width, 0, 127),
        bend_up=_clamp(bup, 0, 24),
        bend_down=_clamp(bdn, 0, 24),
        fine_tune=_clamp(ftune, -50, 50),
        level=_clamp(level, 0, 127),
        pan=_clamp(pan, -63, 63),
        wave_id_l=wid_l,
        mfx=mfx,
    )


def pack_snac(tone: SuperNaturalAcousticTone) -> bytes:
    """Serialize a :class:`SuperNaturalAcousticTone` into an ``SNAC`` chunk payload."""
    head = struct.pack(
        _SNAC_FMT,
        _pad_ascii(tone.name, 16),
        SN_ACOUSTIC_FAMILY_IDS.get(tone.family, 0),
        _pad_ascii(tone.sub_model, 16),
        _clamp(tone.tone_color, -63, 63),
        _clamp(tone.attack, -63, 63),
        _clamp(tone.decay, -63, 63),
        _clamp(tone.release, -63, 63),
        _clamp(tone.vibrato_rate, 0, 127),
        _clamp(tone.vibrato_depth, 0, 127),
        _clamp(tone.vibrato_delay, 0, 127),
        _clamp(tone.dynamics_sens, 0, 127),
        1 if tone.legato else 0,
        _clamp(tone.portamento_time, 0, 127),
        _clamp(tone.articulation_noise, 0, 127),
        _clamp(tone.body_resonance, 0, 127),
        _clamp(tone.stereo_width, 0, 127),
        _clamp(tone.bend_up, 0, 24),
        _clamp(tone.bend_down, 0, 24),
        _clamp(tone.fine_tune, -50, 50),
        _clamp(tone.level, 0, 127),
        _clamp(tone.pan, -63, 63),
        tone.wave_id_l,
    )
    tail = svz.pack_chunk("MFXa", zencore._encode_mfx(tone.mfx)) if (
        tone.mfx and not tone.mfx.bypass and tone.mfx.mfx_type != 0
    ) else b""
    return head + tail


def convert_sn_acoustic_tone(tone: SuperNaturalAcousticTone, source_path: str,
                             embedded_by_id: dict[int, svz.WaveHeader],
                             embedded_pcm: dict[int, bytes], plugins, store, part_report: dict,
                             waves_dir: str | None = None, with_effects: bool = True,
                             key_assign: str = "source") -> dict:
    """Convert a :class:`SuperNaturalAcousticTone` into the matching Oscairn engine."""
    from . import abm, keys, vtw
    # Dedicated physical-modeling engines for keyboard/synth families
    if tone.family == "Acoustic Piano":
        pt = keys.PianoTone(
            name=tone.name, engine="SN-AP", piano_model="Concert Grand",
            lid=_clamp(4 + round(tone.tone_color / 24.0), 0, 6),
            string_resonance=tone.body_resonance,
            hammer_hardness=tone.tone_color,
            hammer_noise=tone.articulation_noise,
            stereo_width=tone.stereo_width,
            fine_tune=tone.fine_tune,
            level=tone.level, pan=tone.pan,
            mfx=tone.mfx,
        )
        return keys.convert_piano_tone(pt, source_path, plugins, part_report, with_effects=with_effects)

    if tone.family == "Electric Piano":
        et = keys.EpTone(
            name=tone.name, ep_type="Tine",
            hardness=_clamp(64 + tone.tone_color, 0, 127),
            bell=_clamp(64 + tone.tone_color // 2, 0, 127),
            bark=tone.body_resonance,
            decay=_clamp(64 + tone.decay, 0, 127),
            key_off_noise=tone.articulation_noise,
            vel_sens=tone.dynamics_sens,
            bend_range=tone.bend_up,
            level=tone.level, pan=tone.pan,
            mfx=tone.mfx,
        )
        return keys.convert_ep_tone(et, source_path, plugins, part_report, with_effects=with_effects)

    if tone.family == "Organ":
        vt = vtw.VtwTone(
            name=tone.name,
            key_click_on=tone.articulation_noise,
            od_on=tone.body_resonance > 80,
            od_drive=_clamp(tone.body_resonance - 64, 0, 127),
            level=tone.level, pan=tone.pan,
            mfx=tone.mfx,
        )
        return vtw.convert_vtw_tone(vt, plugins, part_report, with_effects=with_effects)

    if tone.family == "Synth":
        me = zencore.ModelExpansionTone(
            name=tone.name, category="Synth Lead", model_id=1, model_name="JUPITER-8", chunk_size=32,
            abm_params=abm.AbmParams(
                cutoff=_clamp(64 + tone.tone_color, 0, 127),
                resonance=tone.body_resonance // 2,
                aeg_attack=_clamp(8 + tone.attack, 0, 127),
                aeg_decay=_clamp(48 + tone.decay, 0, 127),
                aeg_sustain=100,
                aeg_release=_clamp(28 + tone.release, 0, 127),
                lfo_rate=tone.vibrato_rate,
                lfo_delay=tone.vibrato_delay,
                lfo_pitch_depth=tone.vibrato_depth // 4,
                mono=tone.legato,
                portamento_on=tone.portamento_time > 0,
                portamento_time=tone.portamento_time,
                bend_up=tone.bend_up,
                bend_down=tone.bend_down,
                level=tone.level,
                pan=tone.pan,
            ),
        )
        return abm.convert_abm_tone(me, plugins, part_report, with_effects=with_effects)

    # Orchestral / band acoustic families -> calibrated multi-partial ZEN-Core Sampler Sound
    from . import convert as roland_convert
    va_wave, base_cut, base_res, base_atk, base_dec, base_sus, base_rel, def_legato, noise_wave = _FAMILY_PROFILES.get(
        tone.family, _FAMILY_PROFILES["Strings"]
    )
    cutoff = _clamp(base_cut + tone.tone_color * 5, 80, 1023)
    res = _clamp(base_res + round(tone.body_resonance * 2.5), 0, 512)
    atk = _clamp(base_atk + tone.attack, 0, 127)
    dec = _clamp(base_dec + tone.decay, 0, 127)
    rel = _clamp(base_rel + tone.release, 0, 127)
    vel_sens = _clamp(round((tone.dynamics_sens - 32) * 0.65), -63, 63)
    use_pcm = tone.wave_id_l != 0
    osc_primary = zencore.OscillatorBlock(
        osc_type="PCM" if use_pcm else "VA",
        va_wave=va_wave,
        wave_bank="Embedded" if tone.wave_id_l in embedded_by_id else "ROM",
        wave_id_l=tone.wave_id_l,
    )
    lfo1 = zencore.LfoBlock(
        waveform="SIN",
        rate=tone.vibrato_rate,
        delay_time=tone.vibrato_delay,
        fade_time=max(8, tone.vibrato_delay // 2),
        pitch_depth=_clamp(round(tone.vibrato_depth * 0.25), 0, 63),
    )

    pan_spread = _clamp(round((tone.stereo_width - 64) * 0.5), 0, 32)
    partials = [
        zencore.Partial(
            index=1, enabled=True,
            osc=osc_primary,
            pitch=zencore.PitchBlock(fine=tone.fine_tune),
            tvf=zencore.TvfBlock(
                filter_type="LPF", slope="-24dB", cutoff=cutoff, resonance=res,
                keyfollow=50, vel_sens=vel_sens, env_depth=18,
                env_times=(atk, dec, 64, rel), env_levels=(110, 80, 60, 0),
            ),
            tva=zencore.TvaBlock(
                level=120, vel_sens=vel_sens, pan=-pan_spread if pan_spread else 0,
                env_times=(atk, dec, 64, rel), env_levels=(127, base_sus, base_sus, 0),
            ),
            lfo1=lfo1,
        )
    ]

    # Optional stereo detuned acoustic body layer for wide ensemble tones
    if pan_spread >= 8:
        partials.append(zencore.Partial(
            index=2, enabled=True,
            osc=osc_primary,
            pitch=zencore.PitchBlock(fine=_clamp(tone.fine_tune + 4, -50, 50)),
            tvf=zencore.TvfBlock(
                filter_type="LPF", slope="-24dB", cutoff=_clamp(cutoff - 24, 80, 1023), resonance=res,
                keyfollow=50, vel_sens=vel_sens, env_depth=16,
                env_times=(atk, dec, 64, rel), env_levels=(106, 78, 58, 0),
            ),
            tva=zencore.TvaBlock(
                level=112, vel_sens=vel_sens, pan=pan_spread,
                env_times=(atk, dec, 64, rel), env_levels=(127, base_sus, base_sus, 0),
            ),
            lfo1=lfo1,
        ))

    # Optional articulation noise partial (bow rosin / breath / fret noise)
    if tone.articulation_noise > 0:
        n_idx = len(partials) + 1
        partials.append(zencore.Partial(
            index=n_idx, enabled=True,
            osc=zencore.OscillatorBlock(osc_type="Noise", va_wave=noise_wave),
            tvf=zencore.TvfBlock(filter_type="BPF", slope="-12dB", cutoff=640, resonance=120),
            tva=zencore.TvaBlock(
                level=_clamp(round(tone.articulation_noise * 0.45), 1, 80),
                vel_sens=24,
                env_times=(0, 16, 28, 12),
                env_levels=(127, 40, 0, 0),
            ),
        ))

    # Expressive controller routing: Mod Wheel -> LFO1 Vibrato, Expression -> Level, Breath -> Cutoff
    pmask = tuple(i < len(partials) for i in range(4))
    routes = [
        zencore.MatrixRoute(1, "Modulation (CC1)", 6, "LFO1 Pitch Depth",
                            _clamp(max(12, tone.vibrato_depth // 2), 1, 63), pmask),
        zencore.MatrixRoute(13, "Expression (CC11)", 4, "Level", 48, pmask),
    ]
    if tone.family in ("Brass", "Woodwind", "Strings"):
        routes.append(zencore.MatrixRoute(2, "Breath (CC2)", 2, "Cutoff", 36, pmask))

    zc = zencore.ZenCoreTone(
        common=zencore.ToneCommon(
            name=tone.name,
            category=tone.family,
            level=tone.level,
            pan=tone.pan,
            mono=tone.legato or def_legato,
            legato=tone.legato or def_legato,
            portamento_switch=tone.portamento_time > 0,
            portamento_time=tone.portamento_time,
            bend_up=tone.bend_up,
            bend_down=tone.bend_down,
            partial_switches=pmask,
        ),
        partials=partials,
        matrix=zencore.MatrixControl(routes=routes),
        mfx=tone.mfx,
    )
    res_dict = roland_convert.convert_tone(
        zc, embedded_by_id, embedded_pcm, plugins, store, part_report,
        waves_dir=waves_dir, with_effects=with_effects, key_assign=key_assign,
    )
    res_dict["engine"] = "ZEN-Core"
    res_dict["category"] = tone.family
    report.add(part_report, report.CONVERTED, "SN-Acoustic", f"{tone.family} ({tone.sub_model})")
    return res_dict
