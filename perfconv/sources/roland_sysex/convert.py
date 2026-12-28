"""Classic Roland Analog SysEx (JUNO-106 & JX-8P) -> ``org.oscairn.va 0.20.0`` + ``org.oscairn.va.roland 0.1.0``.

Maps decoded :class:`parser.Juno106Patch` and :class:`parser.Jx8pPatch` objects to Oscairn VA
(``org.oscairn.va 0.20.0``) Sounds (``.osound``) and 1-to-1 Performances (``.oscairn``)
referencing the data-driven ``org.oscairn.va.roland 0.1.0`` models:

- JUNO-106 -> ``org.oscairn.va.roland-juno-106``
- JX-8P    -> ``org.oscairn.va.roland-jx-8p``

When BBD Chorus (I or II) is enabled and effects are not disabled, chains an
``org.oscairn.effects.chorus`` node referencing ``org.oscairn.chorus.roland-juno-106-chorus``
(from ``org.oscairn.effects.roland 0.1.0``).
"""
import hashlib
import os

from ... import oscairn, report, va
from ..roland import abm as roland_abm
from . import parser

VA_PLUGIN_ID = va.PLUGIN_ID
VA_PLUGIN_VERSION = "0.20.0"

_JUNO_RANGE_OCT = {16: -1, 8: 0, 4: 1}
_JX8P_RANGE_OCT = {0: -1, 1: 0, 2: 1, 3: 2}
_JX8P_LFO_TO_VA = {"Sine": 2, "Square": 3, "Random": 4}
_CHORUS_LABELS = {0: "Off", 1: "Chorus I", 2: "Chorus II"}


def _clamp(v: int, lo: int, hi: int) -> int:
    return hi if v > hi else lo if v < lo else int(v)


def _scale(v: int, in_lo: int, in_hi: int, out_lo: int, out_hi: int) -> int:
    if in_hi == in_lo:
        return out_lo
    t = max(0.0, min(1.0, (v - in_lo) / float(in_hi - in_lo)))
    return _clamp(round(out_lo + t * (out_hi - out_lo)), min(out_lo, out_hi), max(out_lo, out_hi))


def juno106_to_va_values(p: parser.Juno106Patch) -> dict[str, tuple[int, str, str]]:
    """Map a :class:`parser.Juno106Patch` into ``va.patch_text`` parameter entries."""
    vals: dict[str, tuple[int, str, str]] = {}

    def put(name: str, value: int):
        if name in va.PARAMS:
            _, lo, hi, _ = va.PARAMS[name]
            vals[name] = (_clamp(value, lo, hi), "juno106", name)

    oct_shift = _JUNO_RANGE_OCT.get(p.dco_range, 0)

    # Global
    put("Part Mono/Poly Mode", 1)  # 6-voice Poly
    put("Voltage Drift", 64)

    # DCO: Saw and Pulse can both be active simultaneously on JUNO-106
    pw = _scale(p.dco_pwm_depth, 0, 127, 128, 245) if p.pwm_manual else 128
    pwm_lfo = 128 if p.pwm_manual else 128 + _scale(p.dco_pwm_depth, 0, 127, 0, 127)

    if p.saw_on and p.pulse_on:
        put("Osc1 Oscillator Wave", 0)  # Saw1
        put("Osc1 Oscillator Octave", 3 + oct_shift)
        put("Osc1 Oscillator Out Level", 511)
        put("Osc2 Oscillator Wave", 2)  # Pulse
        put("Osc2 Oscillator Octave", 3 + oct_shift)
        put("Osc2 Oscillator Pulse Width", pw)
        put("Osc2 Oscillator Pulse Width LFO Depth", pwm_lfo)
        put("Osc2 Oscillator Out Level", 511)
    elif p.saw_on:
        put("Osc1 Oscillator Wave", 0)  # Saw1
        put("Osc1 Oscillator Octave", 3 + oct_shift)
        put("Osc1 Oscillator Out Level", 511)
        put("Osc2 Oscillator Out Level", 0)
    elif p.pulse_on:
        put("Osc1 Oscillator Wave", 2)  # Pulse
        put("Osc1 Oscillator Octave", 3 + oct_shift)
        put("Osc1 Oscillator Pulse Width", pw)
        put("Osc1 Oscillator Pulse Width LFO Depth", pwm_lfo)
        put("Osc1 Oscillator Out Level", 511)
        put("Osc2 Oscillator Out Level", 0)
    else:
        put("Osc1 Oscillator Out Level", 0)
        put("Osc2 Oscillator Out Level", 0)

    # Sub-Oscillator (Square, 1 octave below DCO) on Osc3
    put("Osc3 Oscillator Wave", 2)  # Pulse/Square
    put("Osc3 Oscillator Octave", _clamp(2 + oct_shift, 0, 6))
    put("Osc3 Oscillator Out Level", _scale(p.dco_sub_level, 0, 127, 0, 511))

    # Noise Generator
    put("Noise Generator Out Level", _scale(p.dco_noise_level, 0, 127, 0, 511))
    put("Noise Generator Tone", 64)

    # HPF (Filter 2): step 0=Boost/Thru, 1=Flat/Thru, 2=Mid HPF, 3=High HPF
    if p.hpf_step >= 2:
        put("Filter2 Filter Type", 7)  # HPF12
        put("Filter2 Filter Cutoff", 260 if p.hpf_step == 2 else 440)
    else:
        put("Filter2 Filter Type", 0)  # Thru

    # VCF (Filter 1: 24dB LPF)
    put("Filter1 Filter Type", 1)  # LPF24
    put("Filter1 Filter Cutoff", _scale(p.vcf_cutoff, 0, 127, 0, 1023))
    put("Filter1 Filter Resonance", _scale(p.vcf_resonance, 0, 127, 0, 255))
    env_delta = _scale(p.vcf_env_depth, 0, 127, 0, 192)
    put("Filter1 Filter Cutoff EG Depth", 256 - env_delta if p.vcf_env_inverted else 256 + env_delta)
    put("Filter1 Filter Cutoff LFO Depth", 256 + _scale(p.vcf_lfo_depth, 0, 127, 0, 192))
    put("Filter1 Filter Cutoff Key Follow", _scale(p.vcf_key_follow, 0, 127, 0, 5))

    # Shared ADSR -> Filter EG & Amp EG (or Gate on VCA)
    eg_a = _scale(p.env_attack, 0, 127, 0, 255)
    eg_d = _scale(p.env_decay, 0, 127, 0, 255)
    eg_s = _scale(p.env_sustain, 0, 127, 0, 511)
    eg_r = _scale(p.env_release, 0, 127, 0, 255)

    put("Filter Cutoff EG Attack Time", eg_a)
    put("Filter Cutoff EG Decay Time", eg_d)
    put("Filter Cutoff EG Sustain Level", eg_s)
    put("Filter Cutoff EG Release Time", eg_r)

    put("Amplitude Level", _scale(p.vca_level, 0, 127, 0, 511))
    if p.vca_gate_mode:
        put("Amplitude EG Attack Time", 0)
        put("Amplitude EG Decay Time", 0)
        put("Amplitude EG Sustain Level", 511)
        put("Amplitude EG Release Time", 8)
    else:
        put("Amplitude EG Attack Time", eg_a)
        put("Amplitude EG Decay Time", eg_d)
        put("Amplitude EG Sustain Level", eg_s)
        put("Amplitude EG Release Time", eg_r)

    # Single Sine LFO routed to Pitch, Filter, and PWM
    lfo_spd = _scale(p.lfo_rate, 0, 127, 0, 415)
    put("Pitch LFO Wave", 2)  # Sine
    put("Pitch LFO Speed", lfo_spd)
    put("Pitch LFO Delay Time", p.lfo_delay)

    if p.dco_lfo_depth > 0:
        pdepth = 247 + _scale(p.dco_lfo_depth, 0, 127, 0, 247)
        if p.saw_on or p.pulse_on:
            put("Osc1 Oscillator Pitch LFO Depth", pdepth)
        if p.saw_on and p.pulse_on:
            put("Osc2 Oscillator Pitch LFO Depth", pdepth)
        if p.dco_sub_level > 0:
            put("Osc3 Oscillator Pitch LFO Depth", pdepth)

    put("Filter Cutoff LFO Wave", 2)
    put("Filter Cutoff LFO Speed", lfo_spd)
    put("Filter Cutoff LFO Delay Time", p.lfo_delay)

    for osc_prefix in ("Osc1", "Osc2"):
        put(f"{osc_prefix} Oscillator LFO Wave", 2)
        put(f"{osc_prefix} Oscillator LFO Speed", lfo_spd)
        put(f"{osc_prefix} Oscillator LFO Delay Time", p.lfo_delay)

    return vals


def jx8p_to_va_values(p: parser.Jx8pPatch) -> dict[str, tuple[int, str, str]]:
    """Map a :class:`parser.Jx8pPatch` into ``va.patch_text`` parameter entries."""
    vals: dict[str, tuple[int, str, str]] = {}

    def put(name: str, value: int):
        if name in va.PARAMS:
            _, lo, hi, _ = va.PARAMS[name]
            vals[name] = (_clamp(value, lo, hi), "jx8p", name)

    # Global
    put("Part Mono/Poly Mode", 1)  # 6-voice Poly
    put("Voltage Drift", 64)

    # DCO 1
    o1_oct = _JX8P_RANGE_OCT.get(p.dco1_range, 0)
    o1_noise = p.dco1_wave == "Noise"
    put("Osc1 Oscillator Wave", 0 if p.dco1_wave in ("Saw", "Noise") else 2)
    put("Osc1 Oscillator Octave", 3 + o1_oct)
    put("Osc1 Oscillator Pitch", 504 + round((p.dco1_tune - 64) / 64.0 * 252))
    put("Osc1 Oscillator Pulse Width", 64 if p.dco1_wave == "Pulse" else 128)
    put("Osc1 Oscillator Out Level", 0 if o1_noise else _scale(p.mix_dco1, 0, 127, 0, 511))

    # DCO 2
    o2_oct = _JX8P_RANGE_OCT.get(p.dco2_range, 0)
    o2_noise = p.dco2_wave == "Noise"
    semi = round((p.dco2_tune - 64) / 64.0 * 12)
    fine_units = round((p.dco2_fine_tune - 64) / 64.0 * 10.5)
    put("Osc2 Oscillator Wave", 0 if p.dco2_wave in ("Saw", "Noise") else 2)
    put("Osc2 Oscillator Octave", 3 + o2_oct)
    put("Osc2 Oscillator Pitch", _clamp(504 + semi * 21 + fine_units, 0, 1008))
    put("Osc2 Oscillator Pulse Width", 64 if p.dco2_wave == "Pulse" else 128)
    put("Osc2 Oscillator Out Level", 0 if o2_noise else _scale(p.mix_dco2, 0, 127, 0, 511))

    # Crossmod (0=Off, 1=Sync 1, 2=Sync 2, 3=XMod)
    if p.dco2_crossmod == 1:
        put("Osc2 Oscillator Self Sync Pitch", 48)
    elif p.dco2_crossmod == 2:
        put("Osc2 Oscillator Self Sync Pitch", 96)
    elif p.dco2_crossmod == 3:
        put("Osc1 Oscillator FM Level", 160)

    # Noise (when either DCO selects Noise waveform)
    noise_lvl = max(p.mix_dco1 if o1_noise else 0, p.mix_dco2 if o2_noise else 0)
    put("Noise Generator Out Level", _scale(noise_lvl, 0, 127, 0, 511))
    put("Noise Generator Tone", 64)

    # DCO Pitch LFO & Pitch EG
    if p.dco1_lfo_depth > 0:
        put("Osc1 Oscillator Pitch LFO Depth", 247 + _scale(p.dco1_lfo_depth, 0, 127, 0, 247))
    if p.dco2_lfo_depth > 0:
        put("Osc2 Oscillator Pitch LFO Depth", 247 + _scale(p.dco2_lfo_depth, 0, 127, 0, 247))

    dco_sign = -1 if p.dco_env_mode in (0, 2) else 1
    if p.dco1_env_depth > 0:
        put("Osc1 Oscillator Pitch EG Depth", 247 + dco_sign * _scale(p.dco1_env_depth, 0, 127, 0, 247))
    if p.dco2_env_depth > 0:
        put("Osc2 Oscillator Pitch EG Depth", 247 + dco_sign * _scale(p.dco2_env_depth, 0, 127, 0, 247))

    use_env1_for_pitch = p.dco_env_mode in (2, 3)
    peg = (
        (p.env1_attack, p.env1_decay, p.env1_sustain, p.env1_release)
        if use_env1_for_pitch
        else (p.env2_attack, p.env2_decay, p.env2_sustain, p.env2_release)
    )
    put("Pitch EG Attack Time", _scale(peg[0], 0, 127, 0, 255))
    put("Pitch EG Decay Time", _scale(peg[1], 0, 127, 0, 255))
    put("Pitch EG Sustain Level", _scale(peg[2], 0, 127, 0, 511))
    put("Pitch EG Release Time", _scale(peg[3], 0, 127, 0, 255))

    # HPF (Filter 2: 0=Off, 1..3=HPF steps)
    if p.hpf_step > 0:
        put("Filter2 Filter Type", 7)  # HPF12
        put("Filter2 Filter Cutoff", (0, 180, 340, 520)[_clamp(p.hpf_step, 0, 3)])
    else:
        put("Filter2 Filter Type", 0)  # Thru

    # VCF (Filter 1: 24dB LPF)
    put("Filter1 Filter Type", 1)  # LPF24
    put("Filter1 Filter Cutoff", _scale(p.vcf_cutoff, 0, 127, 0, 1023))
    put("Filter1 Filter Resonance", _scale(p.vcf_resonance, 0, 127, 0, 255))
    vcf_sign = -1 if p.vcf_env_mode in (0, 2) else 1
    put("Filter1 Filter Cutoff EG Depth", 256 + vcf_sign * _scale(p.vcf_env_depth, 0, 127, 0, 192))
    put("Filter1 Filter Cutoff EG Depth Velocity Sensitivity", 256 + _scale(p.vcf_dynamics, 0, 3, 0, 255))
    put("Filter1 Filter Cutoff LFO Depth", 256 + _scale(p.vcf_lfo_depth, 0, 127, 0, 192))
    put("Filter1 Filter Cutoff Key Follow", _scale(p.vcf_key_follow, 0, 127, 0, 5))

    use_env1_for_vcf = p.vcf_env_mode in (2, 3)
    feg = (
        (p.env1_attack, p.env1_decay, p.env1_sustain, p.env1_release)
        if use_env1_for_vcf
        else (p.env2_attack, p.env2_decay, p.env2_sustain, p.env2_release)
    )
    put("Filter Cutoff EG Attack Time", _scale(feg[0], 0, 127, 0, 255))
    put("Filter Cutoff EG Decay Time", _scale(feg[1], 0, 127, 0, 255))
    put("Filter Cutoff EG Sustain Level", _scale(feg[2], 0, 127, 0, 511))
    put("Filter Cutoff EG Release Time", _scale(feg[3], 0, 127, 0, 255))

    # VCA & Amp EG (ENV-2 or Gate)
    put("Amplitude Level", _scale(p.vca_level, 0, 127, 0, 511))
    put("Amplitude Level Velocity Sensitivity", 256 + _scale(p.vca_dynamics, 0, 3, 0, 255))
    if p.vca_gate_mode:
        put("Amplitude EG Attack Time", 0)
        put("Amplitude EG Decay Time", 0)
        put("Amplitude EG Sustain Level", 511)
        put("Amplitude EG Release Time", 8)
    else:
        put("Amplitude EG Attack Time", _scale(p.env2_attack, 0, 127, 0, 255))
        put("Amplitude EG Decay Time", _scale(p.env2_decay, 0, 127, 0, 255))
        put("Amplitude EG Sustain Level", _scale(p.env2_sustain, 0, 127, 0, 511))
        put("Amplitude EG Release Time", _scale(p.env2_release, 0, 127, 0, 255))

    # LFO
    lfo_w = _JX8P_LFO_TO_VA.get(p.lfo_wave, 2)
    lfo_spd = _scale(p.lfo_rate, 0, 127, 0, 415)
    put("Pitch LFO Wave", lfo_w)
    put("Pitch LFO Speed", lfo_spd)
    put("Pitch LFO Delay Time", p.lfo_delay)
    put("Filter Cutoff LFO Wave", lfo_w)
    put("Filter Cutoff LFO Speed", lfo_spd)
    put("Filter Cutoff LFO Delay Time", p.lfo_delay)

    return vals


def patch_to_items(
    patch: parser.Juno106Patch | parser.Jx8pPatch,
    source_id: str,
    index: int,
    plugins,
    part_report: dict,
    *,
    with_effects: bool = True,
) -> tuple[tuple[dict, dict], tuple[dict, dict]]:
    """Build ``((sound_doc, sound_states), (perf_doc, perf_states))`` for one JUNO-106 or JX-8P patch."""
    is_juno = isinstance(patch, parser.Juno106Patch)
    if is_juno:
        model_label = "JUNO-106"
        va_model_id = va.MODEL_ROLAND_JUNO_106
        va_model_sha = va.MODEL_ROLAND_JUNO_106_SHA256
        va_vals = juno106_to_va_values(patch)
        tags = ("Roland", "JUNO-106", "VA")
    else:
        model_label = "JX-8P"
        va_model_id = va.MODEL_ROLAND_JX_8P
        va_model_sha = va.MODEL_ROLAND_JX_8P_SHA256
        va_vals = jx8p_to_va_values(patch)
        tags = ("Roland", "JX-8P", "VA")

    part_report["target"] = VA_PLUGIN_ID
    patch_str, outside = va.patch_text(va_vals)
    if outside:
        raise ValueError(f"{model_label} -> Oscairn VA: out-of-range parameters: {', '.join(outside)}")

    va_version = plugins.version(VA_PLUGIN_ID)
    if va._version(va_version) < va._version(VA_PLUGIN_VERSION):
        va_version = VA_PLUGIN_VERSION
    va_hint = plugins.hint(VA_PLUGIN_ID)
    va_outputs = plugins.outputs.get(VA_PLUGIN_ID)
    pooled = plugins.pooled(VA_PLUGIN_ID)

    state_bytes = (
        va.state(patch_str, version=va_version, model_id=va_model_id)
        if pooled
        else va.snapshot(patch_str, patch.name, version=va_version, model_id=va_model_id)
    )
    assets_refs = va.model_assets(va_version, model_id=va_model_id, sha256=va_model_sha)

    report.add(part_report, report.CONVERTED, model_label, "Model", f"{model_label} ({va_model_id})")
    report.add(part_report, report.CONVERTED, model_label, "DCO/VCF/VCA/ENV/LFO")

    if is_juno:
        if patch.hpf_step == 0:
            report.add(
                part_report,
                report.APPROXIMATED,
                model_label,
                "HPF Boost (0)",
                "JUNO-106 HPF step 0 bass boost mapped to HPF Thru",
            )
    else:
        if patch.mix_env_depth > 0:
            report.add(
                part_report,
                report.APPROXIMATED,
                model_label,
                "Mixer ENV Depth",
                "JX-8P DCO-2 mixer envelope modulation is not directly modeled in VA",
            )
        if patch.env1_key_follow > 0 or patch.env2_key_follow > 0:
            report.add(
                part_report,
                report.APPROXIMATED,
                model_label,
                "ENV Key Follow",
                "JX-8P envelope time key follow is approximated",
            )

    fx_chain = []
    if with_effects and patch.chorus_mode > 0:
        chorus = roland_abm._build_bbd_chorus(patch.chorus_mode, plugins, role="insertion-a")
        if chorus is not None:
            fx_chain.append(chorus)
            report.add(
                part_report,
                report.CONVERTED,
                model_label,
                f"BBD Chorus ({_CHORUS_LABELS.get(patch.chorus_mode, patch.chorus_mode)})",
            )

    def _build_chain():
        nodes = [
            oscairn.node(
                "node-1",
                patch.name,
                VA_PLUGIN_ID,
                va_version,
                va_hint,
                assets=assets_refs,
                outputs=va_outputs,
            )
        ]
        states = {
            "node-1": oscairn.NodeState(VA_PLUGIN_ID, state_bytes, pool=pooled, name=patch.name),
        }
        for fx in fx_chain:
            fkey = f"node-{len(nodes) + 1}"
            nodes.append(
                oscairn.effect_node(
                    fkey,
                    fx.display_name,
                    fx.plugin_id,
                    plugins.version(fx.plugin_id),
                    plugins.hint(fx.plugin_id),
                    role=fx.role,
                    assets=fx.assets,
                    item_choices=fx.item_choices,
                )
            )
            states[fkey] = oscairn.NodeState(fx.plugin_id, fx.state)
        return nodes, states

    desc = f"Converted from Roland {model_label} SysEx patch {index + 1}: {patch.name}"

    snodes, sstates = _build_chain()
    s_id = oscairn.stable_id("roland-analog-syx-sound", source_id, str(index), patch.name)
    s_info = oscairn.info(s_id, patch.name, desc, tags)
    s_doc = oscairn.sound_doc(s_info, *snodes)

    pnodes, pstates = _build_chain()
    p_id = oscairn.stable_id("roland-analog-syx-perf", source_id, str(index), patch.name)
    p_info = oscairn.info(p_id, patch.name, desc, tags)
    origin = {"sound": s_id, "revision": s_info["revision"], "name": patch.name, "modified": False}
    p_part = oscairn.part(1, patch.name, [n["key"] for n in pnodes], [oscairn.zone()], source=origin)
    p_wires = oscairn.part_wires([p_part], pnodes)
    p_doc = oscairn.performance_doc(p_info, 120.0, pnodes, p_wires, [p_part])

    return (s_doc, sstates), (p_doc, pstates)


def convert_syx_bank(
    data: bytes,
    path: str,
    plugins,
    *,
    model_filter: str = "auto",
    with_effects: bool = True,
    limit: int | None = None,
) -> tuple[report.Report, tuple[dict, dict], list[tuple[dict, dict]], list[tuple[dict, dict]]]:
    """Convert a JUNO-106 / JX-8P ``.syx`` buffer.

    Returns ``(report, primary_perf, all_sounds, extra_perfs)``.
    """
    bank = parser.parse_syx(data, model_filter=model_filter)
    patches = bank.patches[:limit] if limit is not None else bank.patches
    if not patches:
        raise ValueError(f"{path}: no patches selected after applying limit={limit}")

    source_id = hashlib.sha256(data).hexdigest()
    bank_title = patches[0].name if len(patches) == 1 else (os.path.splitext(os.path.basename(path))[0] or patches[0].name)
    rep = report.Report(path, bank_title)

    sounds: list[tuple[dict, dict]] = []
    perfs: list[tuple[dict, dict]] = []

    for idx, patch in enumerate(patches):
        engine = "JUNO-106" if isinstance(patch, parser.Juno106Patch) else "JX-8P"
        p_rep = rep.part(idx, patch.name, engine)
        (s_doc, s_states), (p_doc, p_states) = patch_to_items(
            patch,
            source_id,
            idx,
            plugins,
            p_rep,
            with_effects=with_effects,
        )
        sounds.append((s_doc, s_states))
        perfs.append((p_doc, p_states))

    for warn in bank.warnings:
        rep.items.append({"status": report.DROPPED, "block": "SysEx", "param": "Message", "note": warn})

    return rep, perfs[0], sounds, perfs[1:]
