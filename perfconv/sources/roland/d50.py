"""Roland D-50 `.syx` (single-patch edit buffer & 64-patch bulk bank dumps) -> Oscairn LA
(`org.oscairn.la`) Sounds, 1-to-1 Performances, and Format 4 `.olib` library archives.

Supported inputs:
  - Roland D-50 DT1 SysEx dumps (`F0 41 <dev> 14 12 <addr: 3 bytes> <data...> <checksum> F7`):
      * Temporary / edit buffer patch at 7-bit address 00-00-00 (448 bytes)
      * Bulk bank memory patches 1-1 .. 8-8 at 7-bit address 02-00-00 (64 x 448 bytes)
      * Any chunk size (e.g. 64-byte blocks or 256-byte bank messages) in any order
      * Non-D-50 / non-DT1 SysEx messages (e.g. Universal Identity) are skipped
  - Raw headerless 448-byte single-patch or 28,672-byte 64-patch dumps

Parameter tables, CLAP parameter IDs, and `OSCS` binary state encoding match `org.oscairn.la`
(`oscairn/la` `la-core/src/params.rs`, `la-core/src/syx.rs`, and `oscairn-plugin/src/state.rs`).
"""
from dataclasses import dataclass
import hashlib
import os
import struct
import sys
import tempfile

from ... import oscairn

PLUGIN_ID = "org.oscairn.la"
PLUGIN_FILE = "oscairn-la.clap"
PLUGIN_VERSION = "0.1.6"

STATE_MAGIC = b"OSCS"
STATE_FORMAT = 1
STATE_VERSION = 1

PATCH_BYTES = 448
TEMPORARY_ADDR = 0
MEMORY_ADDR = 2 << 14  # 02-00-00 in 7-bit Roland addressing (32768)
BANK_PATCHES = 64
MEMORY_END = MEMORY_ADDR + BANK_PATCHES * PATCH_BYTES

STRUCTURES = (
    "1: S+S",
    "2: S+S Ring",
    "3: P+S",
    "4: P+S Ring",
    "5: S+P Ring",
    "6: P+P",
    "7: P+P Ring",
)

KEY_MODES = (
    "Whole",
    "Dual",
    "Split",
    "Separate",
    "Whole Solo",
    "Dual Solo",
    "Split Upper Solo",
    "Split Lower Solo",
    "Separate Solo",
)


@dataclass(frozen=True)
class Spec:
    """One `org.oscairn.la` parameter specification (mirrors `la-core/src/params.rs`)."""
    name: str
    lo: float
    hi: float
    default: float
    at: int | None  # byte offset within its 64-byte D-50 block, or None for plugin-own params


# A partial: WG, TVF, TVA (bytes 0x00..0x35 of a 64-byte D-50 partial block).
PARTIAL_SPECS = (
    Spec("WG Pitch Coarse", 0.0, 72.0, 36.0, 0x00),
    Spec("WG Pitch Fine", -50.0, 50.0, 0.0, 0x01),
    Spec("WG Pitch Keyfollow", 0.0, 16.0, 11.0, 0x02),
    Spec("WG LFO Mode", 0.0, 3.0, 1.0, 0x03),
    Spec("WG P-ENV Mode", 0.0, 2.0, 1.0, 0x04),
    Spec("WG Bender Mode", 0.0, 2.0, 2.0, 0x05),
    Spec("WG Waveform", 0.0, 1.0, 1.0, 0x06),
    Spec("WG PCM Wave", 1.0, 128.0, 1.0, 0x07),
    Spec("WG Pulse Width", 0.0, 100.0, 0.0, 0x08),
    Spec("WG PW Velocity", -7.0, 7.0, 0.0, 0x09),
    Spec("WG PW LFO Select", 0.0, 5.0, 0.0, 0x0A),
    Spec("WG PW LFO Depth", 0.0, 100.0, 0.0, 0x0B),
    Spec("WG PW Aftertouch", -7.0, 7.0, 0.0, 0x0C),
    Spec("TVF Cutoff", 0.0, 100.0, 55.0, 0x0D),
    Spec("TVF Resonance", 0.0, 30.0, 6.0, 0x0E),
    Spec("TVF Keyfollow", 0.0, 14.0, 7.0, 0x0F),
    Spec("TVF Bias Point", 0.0, 127.0, 64.0, 0x10),
    Spec("TVF Bias Level", -7.0, 7.0, 0.0, 0x11),
    Spec("TVF ENV Depth", 0.0, 100.0, 40.0, 0x12),
    Spec("TVF ENV Velocity", 0.0, 100.0, 30.0, 0x13),
    Spec("TVF ENV Depth Keyfollow", 0.0, 4.0, 0.0, 0x14),
    Spec("TVF ENV Time Keyfollow", 0.0, 4.0, 0.0, 0x15),
    Spec("TVF ENV T1", 0.0, 100.0, 0.0, 0x16),
    Spec("TVF ENV T2", 0.0, 100.0, 35.0, 0x17),
    Spec("TVF ENV T3", 0.0, 100.0, 45.0, 0x18),
    Spec("TVF ENV T4", 0.0, 100.0, 55.0, 0x19),
    Spec("TVF ENV T5", 0.0, 100.0, 45.0, 0x1A),
    Spec("TVF ENV L1", 0.0, 100.0, 100.0, 0x1B),
    Spec("TVF ENV L2", 0.0, 100.0, 70.0, 0x1C),
    Spec("TVF ENV L3", 0.0, 100.0, 55.0, 0x1D),
    Spec("TVF ENV Sustain", 0.0, 100.0, 45.0, 0x1E),
    Spec("TVF ENV End", 0.0, 1.0, 0.0, 0x1F),
    Spec("TVF LFO Select", 0.0, 5.0, 0.0, 0x20),
    Spec("TVF LFO Depth", 0.0, 100.0, 0.0, 0x21),
    Spec("TVF Aftertouch", -7.0, 7.0, 0.0, 0x22),
    Spec("TVA Level", 0.0, 100.0, 80.0, 0x23),
    Spec("TVA Velocity", -50.0, 50.0, 25.0, 0x24),
    Spec("TVA Bias Point", 0.0, 127.0, 64.0, 0x25),
    Spec("TVA Bias Level", -12.0, 0.0, 0.0, 0x26),
    Spec("TVA ENV T1", 0.0, 100.0, 0.0, 0x27),
    Spec("TVA ENV T2", 0.0, 100.0, 30.0, 0x28),
    Spec("TVA ENV T3", 0.0, 100.0, 40.0, 0x29),
    Spec("TVA ENV T4", 0.0, 100.0, 50.0, 0x2A),
    Spec("TVA ENV T5", 0.0, 100.0, 40.0, 0x2B),
    Spec("TVA ENV L1", 0.0, 100.0, 100.0, 0x2C),
    Spec("TVA ENV L2", 0.0, 100.0, 90.0, 0x2D),
    Spec("TVA ENV L3", 0.0, 100.0, 85.0, 0x2E),
    Spec("TVA ENV Sustain", 0.0, 100.0, 80.0, 0x2F),
    Spec("TVA ENV End", 0.0, 1.0, 0.0, 0x30),
    Spec("TVA ENV Velocity Follow", 0.0, 4.0, 0.0, 0x31),
    Spec("TVA ENV Time Keyfollow", 0.0, 4.0, 0.0, 0x32),
    Spec("TVA LFO Select", 0.0, 5.0, 0.0, 0x33),
    Spec("TVA LFO Depth", 0.0, 100.0, 0.0, 0x34),
    Spec("TVA Aftertouch", -7.0, 7.0, 0.0, 0x35),
)

# A tone's common values (bytes 0x0A..0x2F of a 64-byte D-50 tone common block; 0x00..0x09 is the name).
TONE_SPECS = (
    Spec("Structure", 0.0, 6.0, 0.0, 0x0A),
    Spec("P-ENV Velocity", 0.0, 2.0, 0.0, 0x0B),
    Spec("P-ENV Time Keyfollow", 0.0, 4.0, 0.0, 0x0C),
    Spec("P-ENV T1", 0.0, 50.0, 0.0, 0x0D),
    Spec("P-ENV T2", 0.0, 50.0, 0.0, 0x0E),
    Spec("P-ENV T3", 0.0, 50.0, 0.0, 0x0F),
    Spec("P-ENV T4", 0.0, 50.0, 0.0, 0x10),
    Spec("P-ENV L0", -50.0, 50.0, 0.0, 0x11),
    Spec("P-ENV L1", -50.0, 50.0, 0.0, 0x12),
    Spec("P-ENV L2", -50.0, 50.0, 0.0, 0x13),
    Spec("P-ENV Sustain", -50.0, 50.0, 0.0, 0x14),
    Spec("P-ENV End", -50.0, 50.0, 0.0, 0x15),
    Spec("Pitch LFO Depth", 0.0, 100.0, 0.0, 0x16),
    Spec("Pitch Lever Depth", 0.0, 100.0, 30.0, 0x17),
    Spec("Pitch Aftertouch Depth", 0.0, 100.0, 0.0, 0x18),
    Spec("LFO1 Waveform", 0.0, 3.0, 0.0, 0x19),
    Spec("LFO1 Rate", 0.0, 100.0, 50.0, 0x1A),
    Spec("LFO1 Delay", 0.0, 100.0, 0.0, 0x1B),
    Spec("LFO1 Sync", 0.0, 2.0, 0.0, 0x1C),
    Spec("LFO2 Waveform", 0.0, 3.0, 0.0, 0x1D),
    Spec("LFO2 Rate", 0.0, 100.0, 30.0, 0x1E),
    Spec("LFO2 Delay", 0.0, 100.0, 0.0, 0x1F),
    Spec("LFO2 Sync", 0.0, 1.0, 0.0, 0x20),
    Spec("LFO3 Waveform", 0.0, 3.0, 0.0, 0x21),
    Spec("LFO3 Rate", 0.0, 100.0, 70.0, 0x22),
    Spec("LFO3 Delay", 0.0, 100.0, 0.0, 0x23),
    Spec("LFO3 Sync", 0.0, 1.0, 0.0, 0x24),
    Spec("Low EQ Frequency", 0.0, 15.0, 4.0, 0x25),
    Spec("Low EQ Gain", -12.0, 12.0, 0.0, 0x26),
    Spec("High EQ Frequency", 0.0, 21.0, 14.0, 0x27),
    Spec("High EQ Q", 0.0, 8.0, 3.0, 0x28),
    Spec("High EQ Gain", -12.0, 12.0, 0.0, 0x29),
    Spec("Chorus Type", 0.0, 7.0, 0.0, 0x2A),
    Spec("Chorus Rate", 0.0, 100.0, 30.0, 0x2B),
    Spec("Chorus Depth", 0.0, 100.0, 50.0, 0x2C),
    Spec("Chorus Balance", 0.0, 100.0, 50.0, 0x2D),
    Spec("Partial Mute", 0.0, 3.0, 3.0, 0x2E),
    Spec("Partial Balance", 0.0, 100.0, 50.0, 0x2F),
)

# Patch common values (bytes 0x12..0x29 of the 64-byte patch block; 0x00..0x11 is the name) + 3 plugin-own values.
PATCH_SPECS = (
    Spec("Key Mode", 0.0, 8.0, 0.0, 0x12),
    Spec("Split Point", 0.0, 60.0, 24.0, 0x13),
    Spec("Portamento Mode", 0.0, 2.0, 2.0, 0x14),
    Spec("Hold Mode", 0.0, 2.0, 2.0, 0x15),
    Spec("Upper Key Shift", -24.0, 24.0, 0.0, 0x16),
    Spec("Lower Key Shift", -24.0, 24.0, 0.0, 0x17),
    Spec("Upper Fine Tune", -50.0, 50.0, 0.0, 0x18),
    Spec("Lower Fine Tune", -50.0, 50.0, 0.0, 0x19),
    Spec("Bender Range", 0.0, 12.0, 2.0, 0x1A),
    Spec("Aftertouch Bend", -12.0, 12.0, 0.0, 0x1B),
    Spec("Portamento Time", 0.0, 100.0, 0.0, 0x1C),
    Spec("Reverb Type", 0.0, 31.0, 1.0, 0x1E),
    Spec("Reverb Balance", 0.0, 100.0, 25.0, 0x1F),
    Spec("Total Volume", 0.0, 100.0, 80.0, 0x20),
    Spec("Tone Balance", 0.0, 100.0, 50.0, 0x21),
    Spec("Chase Mode", 0.0, 2.0, 0.0, 0x22),
    Spec("Chase Level", 0.0, 100.0, 50.0, 0x23),
    Spec("Chase Time", 0.0, 100.0, 30.0, 0x24),
    Spec("Chase", 0.0, 1.0, 0.0, 0x28),
    Spec("Portamento", 0.0, 1.0, 0.0, 0x29),
    Spec("Level", -48.0, 12.0, 0.0, None),
    Spec("Polyphony", 1.0, 32.0, 32.0, None),
    Spec("32 kHz Character", 0.0, 1.0, 0.0, None),
)

# Sections in `Patch::values` / `La::PARAMS` order: (section_key, block_offset_in_448, id_base, specs).
SECTIONS = (
    ("patch", 384, 0, PATCH_SPECS),
    ("upper", 128, 100, TONE_SPECS),
    ("lower", 320, 200, TONE_SPECS),
    ("upper_p1", 0, 300, PARTIAL_SPECS),
    ("upper_p2", 64, 400, PARTIAL_SPECS),
    ("lower_p1", 192, 500, PARTIAL_SPECS),
    ("lower_p2", 256, 600, PARTIAL_SPECS),
)

PARAM_COUNT = sum(len(specs) for _, _, _, specs in SECTIONS)  # 315


@dataclass(frozen=True)
class Patch:
    """One decoded Roland D-50 patch.

    `number` is 0 for the edit buffer (temporary area) or 1..64 for bank patches 1-1..8-8.
    `params` maps CLAP parameter ID -> float value for all 315 `org.oscairn.la` parameters.
    """
    number: int
    name: str
    tones: tuple  # (upper_name, lower_name)
    params: dict  # {clap_param_id: float}


def _clamp(v, lo, hi):
    return hi if v > hi else lo if v < lo else v


def decode_char(code):
    """Decode one D-50 character byte (0..63): space, A-Z, a-z, 1-9, 0, '-'."""
    code &= 0x7F
    if 1 <= code <= 26:
        return chr(ord("A") + code - 1)
    if 27 <= code <= 52:
        return chr(ord("a") + code - 27)
    if 53 <= code <= 61:
        return chr(ord("1") + code - 53)
    if code == 62:
        return "0"
    if code == 63:
        return "-"
    return " "


def encode_char(ch):
    """Encode one D-50 character to its 6-bit code (unknown characters encode as space = 0)."""
    if "A" <= ch <= "Z":
        return ord(ch) - ord("A") + 1
    if "a" <= ch <= "z":
        return ord(ch) - ord("a") + 27
    if "1" <= ch <= "9":
        return ord(ch) - ord("1") + 53
    if ch == "0":
        return 62
    if ch == "-":
        return 63
    return 0


def decode_name(raw, fallback=""):
    """Decode a D-50 fixed-width name slice."""
    text = "".join(decode_char(b) for b in raw).rstrip()
    return text or fallback


def checksum(addr_and_data):
    """Roland 7-bit SysEx checksum: `(128 - (sum(addr_and_data) % 128)) % 128`."""
    return (-sum(addr_and_data)) & 0x7F


def patch_bank_label(number):
    """Format a patch number as D-50 bank-patch notation (`Edit` for 0, `1-1`..`8-8` for 1..64)."""
    if number == 0:
        return "Edit"
    return f"{(number - 1) // 8 + 1}-{(number - 1) % 8 + 1}"


def decode_patch(raw, number=0):
    """Decode a 448-byte D-50 patch block into a `Patch`."""
    if len(raw) != PATCH_BYTES:
        raise ValueError(f"D-50 patch must be {PATCH_BYTES} bytes, got {len(raw)}")
    params = {}
    for _, block_offset, id_base, specs in SECTIONS:
        for i, spec in enumerate(specs):
            param_id = id_base + 1 + i
            if spec.at is None:
                val = spec.default
            else:
                b = raw[block_offset + spec.at] & 0x7F
                val = _clamp(spec.lo + float(b), spec.lo, spec.hi)
            params[param_id] = val
    upper_name = decode_name(raw[128:138])
    lower_name = decode_name(raw[320:330])
    patch_name = decode_name(raw[384:402], fallback=f"D-50 {patch_bank_label(number)}")
    return Patch(number=number, name=patch_name, tones=(upper_name, lower_name), params=params)


def parse_syx(data, *, verify_checksum=True):
    """Parse a Roland D-50 `.syx` byte buffer into a list of `Patch` objects.

    Accepts:
      - Roland D-50 DT1 SysEx messages (`F0 41 <dev> 14 12 <a b c> <data...> <sum> F7`)
        for the edit buffer (`00-00-00`) and/or bank memory (`02-00-00`, patches 1-1..8-8),
        in any chunk size or order; non-D-50/non-DT1 SysEx messages are skipped.
      - Raw headerless 448-byte single-patch or 28,672-byte 64-patch dumps.
    """
    if not data:
        raise ValueError("empty D-50 SysEx data")
    if 0xF0 not in data:
        if len(data) == PATCH_BYTES:
            return [decode_patch(data, 0)]
        if len(data) == BANK_PATCHES * PATCH_BYTES:
            return [decode_patch(data[i * PATCH_BYTES:(i + 1) * PATCH_BYTES], i + 1) for i in range(BANK_PATCHES)]
        raise ValueError("data holds no whole D-50 patch")

    image = bytearray(MEMORY_END)
    have = bytearray(MEMORY_END)
    pos = 0
    n = len(data)
    while True:
        start = data.find(0xF0, pos)
        if start == -1:
            break
        end = data.find(0xF7, start + 1)
        if end == -1:
            raise ValueError(f"unterminated SysEx message starting at offset {start} (no F7)")
        msg = data[start:end]
        pos = end + 1
        # F0 41 <dev> 14 12 <a b c> <data...> <sum>
        if len(msg) < 10 or msg[1] != 0x41 or msg[3] != 0x14 or msg[4] != 0x12:
            continue
        addr = ((msg[5] & 0x7F) << 14) | ((msg[6] & 0x7F) << 7) | (msg[7] & 0x7F)
        if verify_checksum and (sum(msg[5:]) & 0x7F) != 0:
            raise ValueError(
                f"D-50 SysEx checksum mismatch at {addr >> 14:02X}-{(addr >> 7) & 0x7F:02X}-{addr & 0x7F:02X}"
            )
        payload = msg[8:-1]
        if addr < MEMORY_END:
            take = min(len(payload), MEMORY_END - addr)
            image[addr:addr + take] = payload[:take]
            have[addr:addr + take] = b"\x01" * take

    patches = []
    starts = [(TEMPORARY_ADDR, 0)] + [(MEMORY_ADDR + i * PATCH_BYTES, i + 1) for i in range(BANK_PATCHES)]
    for addr, number in starts:
        got = sum(have[addr:addr + PATCH_BYTES])
        if got == PATCH_BYTES:
            patches.append(decode_patch(bytes(image[addr:addr + PATCH_BYTES]), number))
        elif got:
            print(f"warning: D-50 patch {patch_bank_label(number)} is incomplete ({got} of {PATCH_BYTES} bytes); skipped", file=sys.stderr)
    if not patches:
        raise ValueError("SysEx dump holds no whole D-50 patch")
    return patches


def encode_state(params, *, version=STATE_VERSION, body=b""):
    """Encode `{clap_param_id: float}` into `org.oscairn.la`'s `OSCS` CLAP state format."""
    ordered = []
    for _, _, id_base, specs in SECTIONS:
        for i, spec in enumerate(specs):
            pid = id_base + 1 + i
            ordered.append((pid, float(params.get(pid, spec.default))))
    out = bytearray(STATE_MAGIC)
    out.append(STATE_FORMAT)
    out.extend(struct.pack("<II", version, len(ordered)))
    for pid, val in ordered:
        out.extend(struct.pack("<Id", pid, val))
    out.extend(struct.pack("<I", len(body)))
    out.extend(body)
    return bytes(out)


def decode_state(data):
    """Decode an `OSCS` CLAP state buffer into `(version, {param_id: float}, body)`."""
    if not data.startswith(STATE_MAGIC):
        raise ValueError("missing OSCS state magic")
    if len(data) < 13:
        raise ValueError("OSCS state cut short")
    fmt = data[4]
    if fmt != STATE_FORMAT:
        raise ValueError(f"unsupported OSCS state format {fmt}")
    version, count = struct.unpack_from("<II", data, 5)
    offset = 13
    if offset + count * 12 + 4 > len(data):
        raise ValueError("OSCS state cut short")
    params = {}
    for _ in range(count):
        pid, val = struct.unpack_from("<Id", data, offset)
        params[pid] = val
        offset += 12
    (body_len,) = struct.unpack_from("<I", data, offset)
    offset += 4
    if offset + body_len != len(data):
        raise ValueError("OSCS state body length mismatch")
    return version, params, data[offset:]


def patch_to_items(patch, source_id, index, *, plugin_version=None, plugin_hint=None):
    """Build `((sound_doc, sound_states), (perf_doc, perf_states))` for one D-50 `Patch`."""
    version = plugin_version or PLUGIN_VERSION
    hint = plugin_hint or PLUGIN_FILE
    state_bytes = encode_state(patch.params)
    # org.oscairn.la uses plain clap.state (no oscairn.sound-contexts/draft-5), so Oscairn wraps it in a pool.
    ns = oscairn.NodeState(PLUGIN_ID, state_bytes, pool=True, name=patch.name)
    label = patch_bank_label(patch.number)
    desc = f"D-50 patch {label}: {patch.name}"

    s_id = oscairn.stable_id("d50-sound", source_id, str(index))
    s_info = oscairn.info(s_id, patch.name, desc, ("LA", "D-50"))
    s_node = oscairn.node("node-1", patch.name, PLUGIN_ID, version, hint)
    s_doc = oscairn.sound_doc(s_info, s_node)

    p_id = oscairn.stable_id("d50-performance", source_id, str(index))
    p_info = oscairn.info(p_id, patch.name, desc, ("LA", "D-50"))
    p_node = oscairn.node("node-1", patch.name, PLUGIN_ID, version, hint)
    origin = {"sound": s_id, "revision": s_info["revision"], "name": patch.name, "modified": False}
    p_part = oscairn.part(1, patch.name, ["node-1"], [oscairn.zone()], source=origin)
    p_wires = oscairn.part_wires([p_part], [p_node])
    p_doc = oscairn.performance_doc(p_info, 120, [p_node], p_wires, [p_part])

    return (s_doc, {"node-1": ns}), (p_doc, {"node-1": ns})


def convert_syx(syx_path, out_path, *, name=None, limit=None, verify_checksum=True,
                plugin_version=None, plugin_hint=None):
    """Convert a Roland D-50 `.syx` file into a Format 4 `.olib` archive of `org.oscairn.la`
    Sounds and 1-to-1 Performances. Returns a summary dict."""
    with open(syx_path, "rb") as f:
        data = f.read()
    patches = parse_syx(data, verify_checksum=verify_checksum)
    if limit is not None:
        patches = patches[:limit]
    if not patches:
        raise ValueError(f"{syx_path}: no D-50 patches found")

    stem = os.path.splitext(os.path.basename(syx_path))[0]
    lib_name = name or stem or "D-50 Bank"
    source_id = hashlib.sha256(data).hexdigest()  # the content, not the name: two folders can each hold a bank.syx
    lib_id = oscairn.stable_id("d50-library", lib_name, source_id)

    out_abs = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)

    with tempfile.TemporaryDirectory() as staging:
        items = []
        for idx, patch in enumerate(patches):
            (s_doc, s_states), (p_doc, p_states) = patch_to_items(
                patch, source_id, idx, plugin_version=plugin_version, plugin_hint=plugin_hint,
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
        "patches": len(patches),
        "sounds": len(patches),
        "performances": len(patches),
        "names": [p.name for p in patches],
    }
