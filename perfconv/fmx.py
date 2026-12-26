"""The storage offsets of an FM-X Part's values: {source key: offset}, value = stored value - offset (fm2.py names the
engine's parameters). Two-byte values are 7-bit byte pairs, so a centre printed "01 00" is 128 and "00 40" is 64. Algorithm
numbers are stored 0-87."""

COMMON = {
    "Random Pan Depth": 0, "Alternate Pan Depth": 64, "Scaling Pan Depth": 64,
    "Key On Delay Time Length": 0, "Key On Delay Tempo Sync Switch": 0,
    "Key On Delay Note Length": 5, "Pitch Velocity Sensitivity": 64,
    "Random Pitch Depth": 0, "Pitch Key Follow Sensitivity": 0,
    "Pitch Key Follow Sensitivity Center Note": 0,
    "PEG Initial Level": 50, "PEG Attack Level": 50, "PEG Decay 1 Level": 50,
    "PEG Decay 2 Level": 50, "PEG Release Level": 50,
    "PEG Attack Time": 0, "PEG Decay 1 Time": 0, "PEG Decay 2 Time": 0,
    "PEG Release Time": 0, "PEG Depth Velocity Sensitivity": 0, "PEG Depth": 0,
    "PEG Time Key Follow Sensitivity": 0,
    "2nd LFO Wave": 0, "2nd LFO Speed": 0, "2nd LFO Phase": 0,
    "2nd LFO Delay Time": 0, "2nd LFO Key On Reset": 0,
    "2nd LFO Pitch Modulation Depth": 0, "2nd LFO Amplitude Modulation Depth": 0,
    "2nd LFO Filter Modulation Depth": 0, "Algorithm Number": -1, "Feedback Level": 0,
    "LFO Speed Range": 0, "LFO Extended Speed": 0,
    "FM Depth": 128, "FM Harmonics": 128, "FM Attack": 128, "FM Decay": 128,
    "FM Sustain": 128, "FM Release": 128, "FM Texture": 128,
}
FILTER = {
    "Filter Cutoff Frequency": 0, "Filter Cutoff Velocity Sensitivity": 64,
    "Filter Resonance/ Width": 0, "Filter Resonance Velocity Sensitivity": 64,
    "HPF Cutoff Frequency": 0, "Distance": 128, "Filter Gain": 0,
    "FEG Hold Time": 0, "FEG Attack Time": 0, "FEG Decay 1 Time": 0,
    "FEG Decay 2 Time": 0, "FEG Release Time": 0,
    "FEG Hold Level": 128, "FEG Attack Level": 128, "FEG Decay 1 Level": 128,
    "FEG Decay 2 Level": 128, "FEG Release Level": 128, "FEG Depth": 64,
    "FEG Time Velocity Sensitivity Segment": 0, "FEG Time Velocity Sensitivity": 64,
    "FEG Depth Velocity Sensitivity": 64, "FEG Depth Velocity Sensitivity Curve": 0,
    "FEG Time Key Follow Sensitivity": 64, "FEG Time Key Follow Sensitivity Center Note": 0,
    "Filter Cutoff Key Follow Sensitivity": 64,
    "Filter Cutoff Scaling Break Point 1": 0, "Filter Cutoff Scaling Break Point 2": 0,
    "Filter Cutoff Scaling Break Point 3": 0, "Filter Cutoff Scaling Break Point 4": 0,
    "Filter Cutoff Scaling Offset 1": 128, "Filter Cutoff Scaling Offset 2": 128,
    "Filter Cutoff Scaling Offset 3": 128, "Filter Cutoff Scaling Offset 4": 128,
    "HPF Cutoff Key Follow Sensitivity": 64,
}
OPERATOR = {
    "Oscillator Key On Reset": 0, "Oscillator Frequency Mode": 0, "Tune Coarse": 0,
    "Tune Fine": 0, "Detune": 15, "Pitch Key Follow Sensitivity": 0,
    "Pitch Velocity Sensitivity": 7, "Spectral Form": 0, "Spectral Skirt": 0,
    "Spectral Resonance": 0, "PEG Initial Level": 50, "PEG Attack Level": 50,
    "PEG Attack Time": 0, "PEG Decay Time": 0,
    "AEG Attack Level": 0, "AEG Decay 1 Level": 0, "AEG Decay 2 Level": 0,
    "AEG Release (Hold) Level": 0, "AEG Attack Time": 0, "AEG Decay 1 Time": 0,
    "AEG Decay 2 Time": 0, "AEG Release Time": 0, "AEG Hold Time": 0,
    "AEG Time Key Follow Sensitivity": 0, "Operator Level": 0,
    "Level Scaling Break Point": 0, "Level Scaling Low Depth": 0,
    "Level Scaling High Depth": 0, "Level Scaling Low Curve −Linear, −Exp,": 0,
    "Level Scaling High Curve": 0, "Level Velocity Sensitivity": 7,
    "2nd LFO Pitch Modulation Depth Offset": 0, "2nd LFO Amplitude Modulation Depth Offset": 0,
    "Part LFO Destination 1 Depth Ratio": 0, "Part LFO Destination 2 Depth Ratio": 0,
    "Part LFO Destination 3 Depth Ratio": 0,
}
# Part blocks: part.p2, part.p3, part.lfo.
PART_P2 = {
    "Velocity Sensitivity Depth": 0, "Velocity Sensitivity Offset": 0,
    "AEG Attack Time": 64, "AEG Decay Time": 64, "AEG Sustain Level": 64,
    "AEG Release Time": 64, "FEG Depth": 64, "Filter Cutoff Frequency": 64,
    "Filter Resonance/ Width": 64,
}
PART_P3 = {
    "Pitch Bend Range Upper": 64, "Pitch Bend Range Lower": 64, "Detune": 128,
    "Note Shift": 64, "Portamento Time": 0, "Portamento Mode": 0,
    "Portamento Time Mode": 0,
}
PART_LFO = {
    "LFO Phase": 0, "LFO Wave": 0, "LFO Speed": 0, "LFO Tempo Speed": 5,
    "LFO Delay Time": 0, "LFO Fade In Time": 0, "LFO Hold Time": 0,
    "LFO Fade Out Time": 0, "LFO Key On Reset": 0, "LFO Depth 1": 0,
    "LFO Depth 2": 0, "LFO Depth 3": 0, "User LFO Cycle": 0, "User LFO Slope": 0,
    "Part LFO Random Speed Depth": 0,
    **{f"User LFO Step Value {i + 1}": 64 for i in range(16)},
}
# Performance offsets (common.c2) -> the Part offset they add to.
COMMON_OFFSETS = {"AEG Attack Time": "AEG Attack Time", "AEG Decay Time": "AEG Decay Time",
                  "AEG Sustain Level": "AEG Sustain Level", "AEG Release Time": "AEG Release Time",
                  "FEG Depth": "FEG Depth", "Cutoff Frequency": "Filter Cutoff Frequency",
                  "Resonance": "Filter Resonance/ Width"}
