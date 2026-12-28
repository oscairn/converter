"""Roland ZEN-Core MFX and Scene Effects -> Oscairn Effects (`org.oscairn.effects.*`).

Maps 55+ common Roland MFX algorithms (EQ, Filter/Wah, Dynamics, Overdrive/Distortion,
Amp Sim/JC-120, Chorus/CE-1/Juno-106/SDD-320 Dimension D, Flanger/SBF-325, Phaser/PH-1,
Rotary/VK Rotary, Tremolo/Auto-Pan/Slicer/Ring Mod, Delays/RE-201 Space Echo, Reverbs,
Lo-Fi) to `org.oscairn.effects.*` plugins and `org.oscairn.effects.roland` RFC 0052
model references where available. Unmapped exotic MFX types bypass cleanly and are
recorded in the conversion report.
"""
from dataclasses import dataclass
import math

from ... import effects, oscairn, report
from . import calibration, zencore

# RFC 0052 Roland effect models shipped in `org.oscairn.effects.roland`
ROLAND_MODELS = {
    "ce1": (
        effects.CHORUS,
        8,
        "org.oscairn.chorus.roland-ce-1",
        "org.oscairn.effects.chorus-model",
        "model",
        "9b6b7dbdde0b22fe68167a7f36326e12f072c1f1c2500bb6365a922e30231815",
    ),
    "juno106": (
        effects.CHORUS,
        7,
        "org.oscairn.chorus.roland-juno-106-chorus",
        "org.oscairn.effects.chorus-model",
        "model",
        "dc63628d91db7534f7f02bc683af42ea0023f4becea3d1edbfdf61b463869c55",
    ),
    "sdd320": (
        effects.CHORUS,
        9,
        "org.oscairn.chorus.roland-sdd-320",
        "org.oscairn.effects.chorus-model",
        "model",
        "a1e3a3b59f000616cd1f20928e08dac064ae3eb5e51329341bcae7a7e80a39ce",
    ),
    "sbf325": (
        effects.CHORUS,
        3,
        "org.oscairn.chorus.roland-sbf-325",
        "org.oscairn.effects.chorus-model",
        "model",
        "1180e11cce2dd0899d4b6d97eccc380b28724bba98f653a5a87b987bce34bb03",
    ),
    "ph1": (
        effects.CHORUS,
        4,
        "org.oscairn.chorus.roland-ph-1",
        "org.oscairn.effects.chorus-model",
        "model",
        "13ad55c3095cccf041aedcc782dbec0d4506783579bb9e3a8f329a269e32bcc5",
    ),
    "re201": (
        effects.DELAY,
        4,
        "org.oscairn.delay.roland-re-201-space-echo",
        "org.oscairn.effects.delay-model",
        "model",
        "4c7bea70ef2440105d76a0a0199ff4cfa8ad6fa8742b71a055d090e15b186804",
    ),
    "jc120": (
        effects.AMP_CHAIN_PLUGIN,
        1,
        "org.oscairn.amp.roland-jc-120-clean",
        "org.oscairn.effects.amp-model",
        "model",
        "99e049a1021b732b810b228ebe16f4db972b12ba81a849df8792aa018e2069bb",
    ),
    "od1": (
        effects.AMP_CHAIN_PLUGIN,
        10,
        "org.oscairn.amp.boss-od-1",
        "org.oscairn.effects.amp-model",
        "model",
        "b863951049f3e0fcc98d3e694d3cbea1b8fc9bbce02ebe0f406521331d8ca03d",
    ),
    "ds1": (
        effects.AMP_CHAIN_PLUGIN,
        10,
        "org.oscairn.amp.boss-ds-1",
        "org.oscairn.effects.amp-model",
        "model",
        "419ce490a1d20412859dcd931af2a08a2023a4c7f76094fdc42484810d0dd609",
    ),
    "vk_rotary": (
        effects.ROTARY,
        0,
        "org.oscairn.rotary.roland-vk-rotary",
        "org.oscairn.effects.rotary-model",
        "model",
        "c6482e7f5aa2bd1121db8258cbaef81a7bb01ee124c18ea890eb68b6bce3952b",
    ),
}

# Comprehensive Roland MFX catalog: mfx_id -> (display_name, mapped_in_phase1b)
MFX_CATALOG: dict[int, tuple[str, bool]] = zencore.MFX_TYPES


@dataclass(frozen=True)
class MappedEffect:
    """Converted Oscairn effect node payload ready for a Sound or Performance chain."""

    plugin_id: str
    display_name: str
    state: bytes | str
    assets: list[dict]
    item_choices: list[dict]
    role: str
    primary_param_id: int
    primary_param_range: tuple[float, float]


def _p(params: tuple[int, ...], index: int, default: int) -> int:
    return params[index] if index < len(params) else default


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _lin(raw: int, raw_lo: float, raw_hi: float, out_lo: float, out_hi: float) -> float:
    t = _clamp((raw - raw_lo) / (raw_hi - raw_lo), 0.0, 1.0)
    return out_lo + t * (out_hi - out_lo)


def _log(raw: int, raw_lo: float, raw_hi: float, out_lo: float, out_hi: float) -> float:
    t = _clamp((raw - raw_lo) / (raw_hi - raw_lo), 0.0, 1.0)
    return out_lo * ((out_hi / out_lo) ** t)


def _text_state(plugin_id: str, mode: int, values: list[float]) -> str:
    lines = [f"oscairn-effects-1 {plugin_id}", f"1={mode}"]
    lines.extend(f"{(mode << 8) | i}={float(v)!r}" for i, v in enumerate(values))
    return "\n".join(lines) + "\n"


def _roland_model_state(model_key: str, mode: int, values: list[float], plugins,
                        type_only: bool = False) -> tuple[bytes | str, list[dict], list[dict]]:
    """Build state + RFC 0052 model refs for a shipped `org.oscairn.effects.roland` model."""
    plugin_id, effect_type, model_id, item_type, picker_id, sha256 = ROLAND_MODELS[model_key]
    model_assets = [oscairn.model_asset(item_type, model_id, sha256)]
    if plugin_id == effects.ROTARY:
        # org.oscairn.rotary uses OSCS v4 + MDL1 model body
        param_map = {i + 1: float(v) for i, v in enumerate(values)}
        st = effects.rotary_state(param_map, model_id)
        choices = [{"picker": picker_id, "value": effect_type, "type": item_type, "id": model_id, "sha256": sha256}]
        return st, model_assets, choices

    # Mode-based effects plugin (>= 0.5.0 uses OSCS v2 + MDL2; older falls back to text state)
    ver = tuple(int(x) for x in plugins.version(plugin_id).split(".")[:3])
    if ver >= (0, 5, 0):
        params = {effects.TYPE_PARAM_ID: effect_type} if type_only else {effects.MODE_PARAM_ID: mode, effects.TYPE_PARAM_ID: effect_type}
        for i, v in enumerate(values):
            params[(mode << 8) | i] = float(v)
        st = effects.oscs_state(
            effects.MODE_STATE_VERSION,
            params,
            effects.mode_model_body(effect_type, model_id, sha256),
        )
    else:
        st = _text_state(plugin_id, mode, values)
    choices = [{"picker": picker_id, "value": effect_type, "type": item_type, "id": model_id, "sha256": sha256}]
    return st, model_assets, choices


def map_mfx(mfx_type: int, params: tuple[int, ...] = (), plugins=None, role: str = "insertion-a",
            wet_only: bool = False) -> MappedEffect | None:
    """Map a Roland MFX type + parameter tuple to an Oscairn effect node specification.

    Returns ``None`` for ``Thru`` (0) or unmapped exotic MFX types.
    """
    if mfx_type == 0:
        return None
    entry = MFX_CATALOG.get(mfx_type)
    if entry is None or not entry[1]:
        return None
    name = entry[0]

    # --- EQ & Filters (org.oscairn.effects.eq) ---
    if mfx_type in (1, 6, 12):  # Equalizer, Isolator, 3-Band Isolator -> Three-band EQ (mode 3)
        low_g = _clamp(_p(params, 0, 0), -12, 12)
        mid_g = _clamp(_p(params, 1, 0), -12, 12)
        high_g = _clamp(_p(params, 2, 0), -12, 12)
        low_f = calibration.clamp_svf_cutoff(_log(_p(params, 3, 40), 0, 127, 40.0, 800.0))
        mid_f = calibration.clamp_svf_cutoff(_log(_p(params, 4, 64), 0, 127, 200.0, 6000.0))
        high_f = calibration.clamp_svf_cutoff(_log(_p(params, 5, 88), 0, 127, 2000.0, 16000.0))
        vals = [low_f, low_g, mid_f, mid_g, 1.4, high_f, high_g]
        return MappedEffect(effects.EQ, name, _text_state(effects.EQ, effects.THREE_BAND, vals),
                            [], [], role, (effects.THREE_BAND << 8) | 3, (-12.0, 12.0))

    if mfx_type in (2, 13, 14):  # Spectrum, 4-Band EQ, Graphic EQ -> Five-band EQ (mode 1)
        g1 = _clamp(_p(params, 0, 0), -12, 12)
        g2 = _clamp(_p(params, 1, 0), -18, 18)
        g3 = _clamp(_p(params, 2, 0), -18, 18)
        g4 = _clamp(_p(params, 3, 0), -18, 18)
        g5 = _clamp(_p(params, 4, 0), -12, 12)
        vals = [120.0, g1, 2.0, 400.0, g2, 2.0, 1200.0, g3, 2.0, 3200.0, g4, 8000.0, g5, 0.0]
        return MappedEffect(effects.EQ, name, _text_state(effects.EQ, effects.FIVE_BAND, vals),
                            [], [], role, (effects.FIVE_BAND << 8) | 7, (-18.0, 18.0))

    if mfx_type in (3, 4, 7, 8, 9, 10, 11):  # Low Boost, Super Filter, Auto/Touch Wah, Humanizer, Enhancer, Exciter
        if mfx_type == 3:  # Low Boost
            f1 = calibration.clamp_svf_cutoff(_log(_p(params, 0, 32), 0, 127, 50.0, 400.0))
            g1, q1 = _lin(_p(params, 1, 64), 0, 127, 0.0, 12.0), calibration.clamp_svf_q(1.0)
            f2, g2, q2 = 2500.0, 0.0, calibration.SVF_DEFAULT_Q
        elif mfx_type in (10, 11):  # Enhancer / Exciter
            f1, g1, q1 = 120.0, 0.0, calibration.clamp_svf_q(0.8)
            f2 = calibration.clamp_svf_cutoff(_log(_p(params, 0, 88), 0, 127, 1500.0, 12000.0))
            g2, q2 = _lin(_p(params, 1, 64), 0, 127, 0.0, 10.0), calibration.clamp_svf_q(1.5)
        else:  # Super Filter / Auto Wah / Touch Wah / Humanizer
            f1 = calibration.clamp_svf_cutoff(_log(_p(params, 0, 64), 0, 127, 120.0, 8000.0))
            g1 = _lin(_p(params, 1, 70), 0, 127, 0.0, 12.0)
            q1 = calibration.clamp_svf_q(_lin(_p(params, 2, 48), 0, 127, calibration.SVF_DEFAULT_Q, 8.0))
            f2, g2, q2 = 4000.0, 0.0, calibration.SVF_DEFAULT_Q
        vals = [0.0, f1, g1, q1, 0.0, f2, g2, q2, 0.0]
        return MappedEffect(effects.EQ, name, _text_state(effects.EQ, effects.TWO_BAND, vals),
                            [], [], role, (effects.TWO_BAND << 8) | 1, (20.0, 20000.0))

    # --- Overdrive, Distortion & Amp Sim (org.oscairn.effects.amp-chain) ---
    if mfx_type == 21 and plugins is not None:  # JC-120 Jazz Chorus -> Clean Combo + org.oscairn.amp.roland-jc-120-clean
        vol = _lin(_p(params, 0, 64), 0, 127, 0.0, 10.0)
        dist = _lin(_p(params, 1, 16), 0, 127, 0.0, 10.0)
        treble = _lin(_p(params, 2, 64), 0, 127, 0.0, 10.0)
        hi_treble = _lin(_p(params, 3, 64), 0, 127, 0.0, 10.0)
        out_lvl = float(_clamp(_p(params, 4, 100), 0, 127))
        vals = [5.0, vol, dist, 5.0, 5.0, treble, hi_treble, 1.0, 0.0, 0.0, 1.0, 5.0, 5.0, out_lvl]
        st, m_assets, m_choices = _roland_model_state("jc120", effects.CLEAN_COMBO_SET, vals, plugins, type_only=True)
        return MappedEffect(effects.AMP_CHAIN_PLUGIN, name, st, m_assets, m_choices, role,
                            (effects.CLEAN_COMBO_SET << 8) | 1, (0.0, 10.0))

    if mfx_type in (17, 18) and plugins is not None:  # OD-1 Overdrive / DS-1 Distortion -> Comp Distortion + Boss models
        model_key = "od1" if mfx_type == 17 else "ds1"
        od = _lin(_p(params, 0, 64 if mfx_type == 17 else 76), 0, 127, 0.0, 100.0)
        edge = float(_clamp(_p(params, 1, 64), 0, 127))
        out_lvl = _lin(_p(params, 2, 100), 0, 127, 0.0, 100.0)
        low_hz, mid_hz, lp_hz = (220.0, 800.0, 4200.0) if mfx_type == 17 else (140.0, 900.0, 5200.0)
        vals = [od, edge, -12.0, 2.0, 10.0, 100.0, low_hz, 0.0, mid_hz, 0.0, 1.0, lp_hz, out_lvl, 63.0]
        st, m_assets, m_choices = _roland_model_state(model_key, effects.COMP_DISTORTION_SET, vals, plugins, type_only=True)
        return MappedEffect(effects.AMP_CHAIN_PLUGIN, name, st, m_assets, m_choices, role,
                            (effects.COMP_DISTORTION_SET << 8) | 0, (0.0, 100.0))

    if mfx_type in (15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 77):
        dist_mode = 0.0 if mfx_type in (21, 22, 26) else (1.0 if mfx_type in (15, 17, 20, 23, 27, 28, 29) else 2.0)
        speaker = 0.0 if mfx_type in (15, 16, 17, 18, 19, 27, 28, 29, 77) else (1.0 if mfx_type in (20, 21, 22, 26) else 2.0)
        drive = calibration.calibrate_mfx_drive(_p(params, 0, 50 if dist_mode else 20))
        tone = _lin(_p(params, 1, 64), 0, 127, 0.0, 10.0)
        level = _clamp(_p(params, 2, 100), 0, 127)
        presence = _lin(_p(params, 3, 64), 0, 127, 0.0, 10.0)
        vals = [0.0, dist_mode, drive, 0.0, tone, presence, speaker, 0.0, 0.0, 0.0, float(level)]
        return MappedEffect(effects.AMP_CHAIN_PLUGIN, name,
                            _text_state(effects.AMP_CHAIN_PLUGIN, effects.AMP_CHAIN_A_MODE, vals),
                            [], [], role, (effects.AMP_CHAIN_A_MODE << 8) | 2, (0.0, 10.0))

    # --- Dynamics (org.oscairn.effects.dynamics) ---
    if mfx_type in (30, 31, 33, 34):  # Compressor, Limiter, Gate, Multiband Comp -> Compressor A (mode 2)
        attack = _lin(_p(params, 0, 20), 0, 127, 1.0, 40.0)
        release = _lin(_p(params, 1, 40), 0, 127, 10.0, 680.0)
        thresh = _lin(_p(params, 2, 64), 0, 127, -48.0, -6.0)
        ratio = 20.0 if mfx_type == 31 else _lin(_p(params, 3, 40), 0, 127, 1.0, 12.0)
        out_db = _lin(_p(params, 4, 110), 0, 127, -24.0, 0.0)
        vals = [attack, release, thresh, ratio, out_db]
        return MappedEffect(effects.DYNAMICS, name, _text_state(effects.DYNAMICS, effects.COMPRESSOR_A_MODE, vals),
                            [], [], role, (effects.COMPRESSOR_A_MODE << 8) | 2, (-48.0, -6.0))

    if mfx_type in (32, 35, 75):  # Sustainer, Vintage Compressor, Lo-Fi Comp -> Circuit Compressor (mode 1)
        in_db = _lin(_p(params, 0, 90), 0, 127, -36.0, 0.0)
        out_db = _lin(_p(params, 1, 100), 0, 127, -36.0, 0.0)
        ratio_idx = float(min(4, max(0, _p(params, 2, 2))))
        attack = _lin(_p(params, 3, 30), 0, 127, 0.05, 50.0)
        release = _lin(_p(params, 4, 48), 0, 127, 12.0, 540.0)
        vals = [in_db, out_db, ratio_idx, attack, release]
        return MappedEffect(effects.DYNAMICS, name, _text_state(effects.DYNAMICS, effects.CIRCUIT_COMPRESSOR, vals),
                            [], [], role, (effects.CIRCUIT_COMPRESSOR << 8) | 0, (-139.0, 0.0))

    # --- Chorus / Flanger / Phaser (org.oscairn.effects.chorus) ---
    if mfx_type == 46 and plugins is not None:  # SBF-325 Flanger -> Flanger + org.oscairn.chorus.roland-sbf-325
        speed = _log(_p(params, 0, 32), 0, 127, 0.05, 12.0)
        depth = float(_clamp(_p(params, 1, 64), 0, 127))
        fb = float(_clamp(_p(params, 2, 42), -100, 100))
        delay_ms = _lin(_p(params, 3, 24), 0, 127, 0.35, 14.5)
        mix = 63.0 if wet_only else float(_clamp(_p(params, 4, 64) - 64, -63, 63))
        vals = [speed, depth, 0.0, 0.0, delay_ms, fb, 0.6, 4.0, 100.0, 0.0, 8000.0, 0.0, 1000.0, 0.0, 1.0, mix]
        st, m_assets, m_choices = _roland_model_state("sbf325", effects.CLASSIC_FLANGER_SET, vals, plugins, type_only=True)
        return MappedEffect(effects.CHORUS, name, st, m_assets, m_choices, role,
                            (effects.CLASSIC_FLANGER_SET << 8) | 1, (0.0, 127.0))

    if mfx_type in (40, 41, 45, 46):  # Stereo Chorus, CE-1 Chorus, Stereo Flanger, SBF-325 Flanger (fallback)
        is_flanger = mfx_type in (45, 46)
        rate = _log(_p(params, 0, 32), 0, 127, 0.05, 10.0)
        depth = _clamp(_p(params, 1, 64), 0, 127)
        fb = _clamp(_p(params, 2, 42 if is_flanger else 0), -63, 63)
        delay_ms = _lin(_p(params, 3, 12 if is_flanger else 36), 0, 127, 0.5, 12.0 if is_flanger else 30.0)
        mix = 63.0 if wet_only else _clamp(_p(params, 4, 64) - 64, -63, 63)
        vals = [rate, float(depth), float(fb), delay_ms, 100.0, 0.0, 8000.0, 0.0, 1000.0, 0.0, 1.0, float(mix), 0.0]
        if mfx_type == 41 and plugins is not None:
            st, m_assets, m_choices = _roland_model_state("ce1", effects.CHORUS_A_MODE, vals, plugins)
        else:
            st, m_assets, m_choices = _text_state(effects.CHORUS, effects.CHORUS_A_MODE, vals), [], []
        return MappedEffect(effects.CHORUS, name, st, m_assets, m_choices, role,
                            (effects.CHORUS_A_MODE << 8) | 1, (0.0, 127.0))

    if mfx_type == 42:  # Juno-106 Chorus -> Chorus B + org.oscairn.chorus.roland-juno-106-chorus
        rate = _log(_p(params, 0, 28), 0, 127, 0.1, 8.0)
        depth = _clamp(_p(params, 1, 72), 0, 127)
        mix = 63.0 if wet_only else _clamp(_p(params, 2, 64) - 64, -63, 63)
        vals = [rate, float(depth), 0.0, 8.0, 100.0, 0.0, 8000.0, 0.0, 1000.0, 0.0, 1.0, float(mix), 0.0]
        if plugins is not None:
            st, m_assets, m_choices = _roland_model_state("juno106", effects.CHORUS_B_MODE, vals, plugins)
        else:
            st, m_assets, m_choices = _text_state(effects.CHORUS, effects.CHORUS_B_MODE, vals), [], []
        return MappedEffect(effects.CHORUS, name, st, m_assets, m_choices, role,
                            (effects.CHORUS_B_MODE << 8) | 1, (0.0, 127.0))

    if mfx_type in (43, 44, 47):  # SDD-320 Dimension D, Hexa-Chorus, Symphonic Chorus -> Chorus C
        rate = _log(_p(params, 0, 24), 0, 127, 0.1, 6.0)
        depth = _clamp(_p(params, 1, 64), 0, 127)
        mix = 63.0 if wet_only else _clamp(_p(params, 2, 64) - 64, -63, 63)
        vals = [rate, float(depth), 10.0, 100.0, 0.0, 8000.0, 0.0, 1000.0, 0.0, 1.0, float(mix)]
        if mfx_type == 43 and plugins is not None:
            st, m_assets, m_choices = _roland_model_state("sdd320", effects.CHORUS_C_MODE, vals, plugins)
        else:
            st, m_assets, m_choices = _text_state(effects.CHORUS, effects.CHORUS_C_MODE, vals), [], []
        return MappedEffect(effects.CHORUS, name, st, m_assets, m_choices, role,
                            (effects.CHORUS_C_MODE << 8) | 1, (0.0, 127.0))

    if mfx_type == 48:  # Ensemble Detune
        detune = _clamp(_p(params, 0, 10), -50, 50)
        mix = 63.0 if wet_only else _clamp(_p(params, 1, 64) - 64, -63, 63)
        vals = [float(detune), 6.0, 10.0, 32.0, 100.0, 0.0, 8000.0, 0.0, float(mix)]
        return MappedEffect(effects.CHORUS, name, _text_state(effects.CHORUS, effects.ENSEMBLE_DETUNE_MODE, vals),
                            [], [], role, (effects.ENSEMBLE_DETUNE_MODE << 8) | 0, (-50.0, 50.0))

    if mfx_type == 52 and plugins is not None:  # PH-1 Phaser -> Phaser + org.oscairn.chorus.roland-ph-1
        speed = _log(_p(params, 0, 30), 0, 127, 0.08, 9.5)
        manual = float(_clamp(_p(params, 1, 64), 0, 127))
        depth = float(_clamp(_p(params, 2, 72), 0, 127))
        fb = float(_clamp(_p(params, 3, 40), 0, 127))
        vals = [speed, manual, depth, fb, 4.0, 1.0, 0.0, 64.0]
        st, m_assets, m_choices = _roland_model_state("ph1", effects.PHASER_STEREO_SET, vals, plugins, type_only=True)
        return MappedEffect(effects.CHORUS, name, st, m_assets, m_choices, role,
                            (effects.PHASER_STEREO_SET << 8) | 0, (0.08, 9.5))

    if mfx_type in (49, 50, 52, 53, 54):  # Dual Chorus, Phaser, PH-1 Phaser (fallback), Bi-Phase, Tremolo Chorus
        rate = _log(_p(params, 0, 30), 0, 127, 0.05, 12.0)
        am_depth = _clamp(_p(params, 1, 64 if mfx_type == 54 else 32), 0, 127)
        pm_depth = _clamp(_p(params, 2, 72), 0, 127)
        fb = _clamp(_p(params, 3, 35 if mfx_type in (50, 52, 53) else 0), -63, 63)
        mix = 63.0 if wet_only else _clamp(_p(params, 4, 64) - 64, -63, 63)
        vals = [rate, float(am_depth), float(pm_depth), float(fb), 4.0, 100.0, 0.0, 8000.0, 0.0, 1000.0, 0.0, 1.0,
                float(mix), 0.0]
        return MappedEffect(effects.CHORUS, name, _text_state(effects.CHORUS, effects.DUAL_MODULATOR_MODE, vals),
                            [], [], role, (effects.DUAL_MODULATOR_MODE << 8) | 0, (0.0, 39.71))

    # --- Rotary / Tremolo / Auto-Pan / Slicer / Ring Mod ---
    if mfx_type in (56, 58) and plugins is not None and plugins.available(effects.ROTARY):
        # VK Rotary / Tone Wheel Rotary -> org.oscairn.rotary + org.oscairn.rotary.roland-vk-rotary model
        fast = 1.0 if _p(params, 0, 0) > 0 else 0.0
        drive = _lin(_p(params, 1, 20), 0, 127, 0.0, 1.0)
        tone = _lin(_p(params, 2, 64), 0, 127, 0.0, 1.0)
        vals = [fast, 0.0, 1.0, 1.0, 0.7, 7.0, 1.84, 1.84, 0.6, 6.2, 3.0, 3.0, 0.7, 0.7, 180.0, 0.0, 0.0, drive, tone]
        st, m_assets, m_choices = _roland_model_state("vk_rotary", 0, vals, plugins)
        return MappedEffect(effects.ROTARY, name, st, m_assets, m_choices, role, 1, (0.0, 1.0))

    if mfx_type in (55, 56, 57, 58):  # Rotary / Rotary 2 / VK Rotary fallback -> Tremolo-Rotary Rotary A
        fast = 1.0 if _p(params, 0, 0) > 0 else 0.0
        vals = [fast, 0.6, 0.7, 6.2, 7.0, 3.0, 1.8, 70.0, 80.0, 0.0, 100.0, 0.0, 8000.0, 0.0, 120.0]
        return MappedEffect(effects.TREMOLO_ROTARY, name,
                            _text_state(effects.TREMOLO_ROTARY, effects.ROTARY_A, vals),
                            [], [], role, (effects.ROTARY_A << 8) | 0, (0.0, 1.0))

    if mfx_type == 60:  # Auto Pan
        rate = _log(_p(params, 0, 48), 0, 127, 0.1, 20.0)
        depth = _lin(_p(params, 1, 80), 0, 127, 0.0, 100.0)
        vals = [rate, depth, 0.0, 0.0, 0.0, 100.0, 0.0, 8000.0, 0.0, 1000.0, 0.0, 1.0, 0.0]
        return MappedEffect(effects.TREMOLO_ROTARY, name,
                            _text_state(effects.TREMOLO_ROTARY, effects.AUTO_PAN_MODE, vals),
                            [], [], role, (effects.AUTO_PAN_MODE << 8) | 1, (0.0, 100.0))

    if mfx_type in (61, 62, 63, 64, 65, 66):  # Tremolo, Slicer, Stereo Tremolo, Vibrato, Ring Modulator, Slicer 2
        rate = _log(_p(params, 0, 96 if mfx_type == 65 else 48), 0, 127, 0.2, 39.7)
        am = 0.0 if mfx_type == 64 else _lin(_p(params, 1, 100 if mfx_type in (62, 65, 66) else 72), 0, 127, 0.0, 100.0)
        pm = _lin(_p(params, 1, 64), 0, 127, 0.0, 100.0) if mfx_type == 64 else 0.0
        phase = 180.0 if mfx_type in (63, 66) else 0.0
        vals = [rate, am, pm, 100.0, 0.0, 8000.0, 0.0, 1000.0, 0.0, 1.0, phase, 0.0]
        return MappedEffect(effects.TREMOLO_ROTARY, name,
                            _text_state(effects.TREMOLO_ROTARY, effects.TREMOLO_MODE, vals),
                            [], [], role, (effects.TREMOLO_MODE << 8) | 1, (0.0, 100.0))

    # --- Delays (org.oscairn.effects.delay) ---
    if mfx_type in (68, 70, 79):  # Mono Delay, Delay, Reverse Delay -> Cross Delay (mode 2)
        time_ms = _lin(_p(params, 0, 48), 0, 127, 10.0, 1200.0)
        fb = _clamp(_p(params, 1, 28), -63, 63)
        mix = 63.0 if wet_only else _clamp(_p(params, 2, 48) - 64, -63, 63)
        vals = [time_ms, time_ms, float(fb), 0.0, 0.7, float(mix), 120.0, 0.0, 6000.0, 0.0]
        return MappedEffect(effects.DELAY, name, _text_state(effects.DELAY, effects.CROSS, vals),
                            [], [], role, (effects.CROSS << 8) | 5, (-63.0, 63.0))

    if mfx_type in (72, 78) and plugins is not None:  # Tape Echo (RE-201), Tape Delay -> Analog Delay + RE-201 model
        time_ms = _lin(_p(params, 0, 48), 0, 127, 60.0, 680.0)
        inp = float(_clamp(_p(params, 1, 90), 0, 127))
        fb = float(_clamp(_p(params, 2, 56), 0, 127))
        mix = 63.0 if wet_only else float(_clamp(_p(params, 3, 52) - 64, -63, 63))
        voicing = float(_clamp(_p(params, 4, 4), 0, 4))
        vals = [time_ms, fb, inp, voicing, mix]
        st, m_assets, m_choices = _roland_model_state("re201", effects.ANALOG_DELAY_SET, vals, plugins, type_only=True)
        return MappedEffect(effects.DELAY, name, st, m_assets, m_choices, role,
                            (effects.ANALOG_DELAY_SET << 8) | 4, (-63.0, 63.0))

    if mfx_type in (69, 71, 72, 78):  # Mod Delay, Stereo Delay, Tape Echo/Delay fallback -> L/R Delay (mode 4)
        time_l = _lin(_p(params, 0, 44), 0, 127, 10.0, 1200.0)
        time_r = _lin(_p(params, 1, 56), 0, 127, 10.0, 1200.0)
        fb = _clamp(_p(params, 2, 34 if mfx_type in (72, 78) else 28), -63, 63)
        damp = 0.45 if mfx_type in (72, 78) else 0.75
        mix = 63.0 if wet_only else _clamp(_p(params, 3, 52) - 64, -63, 63)
        hi_shelf_gain = -4.0 if mfx_type in (72, 78) else 0.0
        vals = [time_l, time_r, time_l, time_r, float(fb), damp, float(mix), 120.0, 0.0, 4500.0, hi_shelf_gain]
        return MappedEffect(effects.DELAY, name, _text_state(effects.DELAY, effects.LR, vals),
                            [], [], role, (effects.LR << 8) | 6, (-63.0, 63.0))

    if mfx_type == 73:  # 3-Tap Pan Delay -> L/C/R Delay (mode 5)
        tl = _lin(_p(params, 0, 36), 0, 127, 10.0, 1200.0)
        tr = _lin(_p(params, 1, 54), 0, 127, 10.0, 1200.0)
        tc = _lin(_p(params, 2, 45), 0, 127, 10.0, 1200.0)
        fb = _clamp(_p(params, 3, 26), -63, 63)
        mix = 63.0 if wet_only else _clamp(_p(params, 4, 50) - 64, -63, 63)
        vals = [tl, tr, tc, tc, float(fb), 80.0, 0.7, float(mix), 120.0, 0.0, 6000.0, 0.0]
        return MappedEffect(effects.DELAY, name, _text_state(effects.DELAY, effects.LCR, vals),
                            [], [], role, (effects.LCR << 8) | 7, (-63.0, 63.0))

    if mfx_type == 74:  # Tempo Sync Delay -> Tempo Stereo Delay (mode 3)
        note_idx = float(_clamp(_p(params, 0, 8), 0, 19))
        fb = _clamp(_p(params, 1, 28), -63, 63)
        mix = 63.0 if wet_only else _clamp(_p(params, 2, 50) - 64, -63, 63)
        vals = [note_idx, float(fb), 0.7, 0.0, 0.0, float(mix), 120.0, 0.0, 6000.0, 0.0]
        return MappedEffect(effects.DELAY, name, _text_state(effects.DELAY, effects.TEMPO_STEREO, vals),
                            [], [], role, (effects.TEMPO_STEREO << 8) | 5, (-63.0, 63.0))

    # --- Reverbs (org.oscairn.effects.reverb) ---
    if mfx_type in (80, 84, 90):  # Hall Reverb, SRV-2000 Hall, Modulation Reverb -> Hall A (mode 3)
        rev_time = calibration.calibrate_reverb_time(_p(params, 0, 48 if mfx_type == 90 else 40), 0.4, 12.0)
        pre_delay = _lin(_p(params, 1, 16), 0, 127, 0.5, 120.0)
        hi_ratio = _lin(_p(params, 2, 80), 0, 127, 0.2, 1.0)
        vals = [rev_time, 7.0, pre_delay, 120.0, 12000.0, 18.0, hi_ratio, 1.0, 32.0]
        return MappedEffect(effects.REVERB, name, _text_state(effects.REVERB, effects.HALL_A, vals),
                            [], [], role, (effects.HALL_A << 8) | 0, (0.3, 18.0))

    if mfx_type in (81, 82, 83, 88, 89):  # Room, Plate, Stage, Gated, Spring Reverb -> Hall B / Hall C / Stage A
        mode = {
            81: effects.HALL_B,
            82: effects.HALL_C,
            83: effects.STAGE_A,
            88: effects.STAGE_A,
            89: effects.HALL_C,
        }[mfx_type]
        default_t = 18 if mfx_type == 88 else (24 if mfx_type in (81, 89) else 36)
        rev_time = calibration.calibrate_reverb_time(_p(params, 0, default_t), 0.3, 10.0)
        pre_delay = _lin(_p(params, 1, 12), 0, 127, 0.5, 100.0)
        hi_damp = _lin(_p(params, 2, 80), 0, 127, 0.2, 1.0)
        mix = 63.0 if wet_only else _clamp(_p(params, 3, 50) - 64, -63, 63)
        vals = [rev_time, 6.0, pre_delay, 100.0, 12000.0, 10.0, 3.0, 0.0, hi_damp, float(mix)]
        return MappedEffect(effects.REVERB, name, _text_state(effects.REVERB, mode, vals),
                            [], [], role, (mode << 8) | 9, (-63.0, 63.0))

    return None


def convert_mfx(mfx_block, plugins, part_report: dict, role: str = "insertion-a") -> MappedEffect | None:
    """Convert a parsed :class:`zencore.MfxBlock`, recording status in *part_report*."""
    if mfx_block.bypass or mfx_block.mfx_type == 0:
        return None
    mapped = map_mfx(mfx_block.mfx_type, mfx_block.params, plugins=plugins, role=role, wet_only=False)
    if mapped is None:
        report.add(part_report, report.TODO, "MFX", mfx_block.mfx_name,
                   "MFX algorithm not yet mapped; bypassed", mfx_block.mfx_type)
        part_report.setdefault("fx_unmapped", []).append(mfx_block.mfx_name)
        return None
    report.add(part_report, report.CONVERTED, "MFX", mfx_block.mfx_name)
    return mapped
