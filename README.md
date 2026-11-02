# performance-converter

Converts MONTAGE M / MODX M performances (`.pfm` files: the factory set and your own, as the
instrument's software installs them) into content for [Oscairn](https://github.com/oscairn/oscairn):
a library archive (`.olib`) holding one Oscairn Performance per performance and one Sound per
converted Part, plus SFZ instruments for the sample Parts, and a report of what converted,
what was approximated and what was lost.

This repository holds the converter only. It contains no instrument data: it reads your own
installed files when it runs, and its tests build their own synthetic files from the format
description in `perfconv/pfm.py` and `perfconv/layout.json`. Converted output is written where
you ask and never belongs in this repository.

Status: early. FM-X and AN-X Parts become playable Octet and Oscairn Analog sounds; AWM2 and
Drum Parts become SFZ files that wait for Oscairn's sample engine; arpeggios become the Oscairn
Arpeggiator in front of each Part; effects, motion sequences, scenes, the Super Knob and
controller assignments are reported, not converted.

## Use

Python 3.10 or later, standard library only.

```
python3 -m perfconv convert factory user --out ~/converted/all
python3 -m perfconv convert path/to/400001-Performance.pfm path/to/folder --out ~/converted/some
```

`factory` and `user` are the folders where the instrument's macOS plugin keeps its factory and
user performances; any `.pfm` files or folders of them work too. Options:

| Option | What |
| --- | --- |
| `--out DIR` | Output folder (required) |
| `--name NAME` | The library's name (default "Converted Performances") |
| `--waves DIR` | Preset waveforms: a *wave provider* (below) |
| `--user-waves DIR` | User waveforms, the same layout |
| `--wave-index FILE` | A wave index for any Wave Select, libraries included (below); repeatable |
| `--user-content [DIR]` | Read user and library waveforms from the instrument plugin's content folder (its default macOS folder if none given) into `DIR/userwaves` and use them; 16-bit linear samples only, compressed ones are reported |
| `--plugin-dir DIR` | Where `oscairn-fm.clap` and `oscairn-analog.clap` are, for the Performances' plugin path hints (standard CLAP folders are searched too) |
| `--factory-arps DIR`, `--user-arps DIR` | The instrument plugin's factory and user/library arpeggio folders (default: where it installs them) |
| `--no-arps` | Leave arpeggios out (reported) |
| `--no-archive` | Write the library folder only |
| `--limit N` | Convert at most N performances |

Output:

```
DIR/Converted Performances.olib   the library archive; install it from Oscairn's library
DIR/library/                      the same, unpacked: Performances/ and Sounds/
DIR/sfz/<performance>/            one SFZ per sample Part
DIR/report.json                   per performance and per Part: converted, approximated, dropped, to do
DIR/summary.txt                   totals, and the parameters dropped or approximated most often per engine
```

A file that cannot be read is reported and skipped; the run goes on. A run is one archive.
Only past what Oscairn reads (a 64 MiB manifest, 1,048,576 entries) is it split into
`NAME 1.olib`, `NAME 2.olib` ..., each a library of its own; a Performance and its Sounds always
stay in one archive.

## What converts

| Part | Becomes | Notes |
| --- | --- | --- |
| FM-X | Octet (`org.oscairn.fm`) Extended sound | Almost one to one: the Extended profile has the documented ranges. Mapping per Octet's plan, section 6, and its decisions in section 11 (`oscairn/dexed`, branch `oscairn`, `docs/oscairn-plan.md`). Controller sets and per-operator controller sensitivities are reported (Performance-level, not converted yet) |
| AN-X | Oscairn Analog (`org.oscairn.analog`) patch with the reference-matching engine options on | Oscillators (Saw1, Saw2, square, triangle, sine on Surge's Modern oscillator), mixer, both filters with their fitted cutoff tables, filter EG, amplitude level, EG and velocity law, unison, OSC reset, key-on delay, mono/poly, portamento and pitch bend. Mapping per the Surge fork's plan, section 5 and the converter notes in its section 10 log. Oscillator pitch, pitch EG and pitch LFO depths, self sync, wave shaper, FM and ring, wave folder, saturators, drift, ageing, the other velocity sensitivities and the modulators whose depths are set are reported as to do or dropped |
| AWM2, Drum | SFZ for sfizz, and an empty placeholder Part in the Performance | One `<group>` per element or drum key with its waveform's regions clipped to the element's key and velocity range; coarse and fine tune, pan position, XA cycle and random, key-off and legato triggers, drum alternate groups. Element levels, envelopes, filters and modulation wait for measured scales |
| Arpeggio | The Oscairn Arpeggiator (`org.oscairn.arpeggiator`) first in the Part's chain, also in front of a sample Part's placeholder | Every Part arpeggio setting, the Part switches, swing and the eight `Arp n Number` phrases, by the value tables in the arpeggiator's `doc/phrase-format.md`. Performance-level values are folded into each Part: the Arpeggio Master Switch into its Switch, Arpeggio Select into its Slot, Synchro Quantize, Unit Multiply Common and the Common offsets (summed and limited to the Part ranges, reported when limited). Phrases are read from your installation (`perfconv/arp.py`: factory, user and library numbers, their `.arp` files and `arpeggio.cfg`), embedded in the plugin state and carried as assets in the archive. Style tracks are reported as approximated; scene arpeggio values with the scenes |
| Performance | Oscairn Performance | Name, tempo, Parts with their note and velocity limits as zones, mute, and a Sound per converted Part (`from` points at it) |

Each Part's level and pan come from its Part Volume, Dry Level and Part Pan and the
Performance Volume, by the reference's measured curves (`perfconv/levels.py`): the volumes add
in dB, Part Pan is equal-power, written as Oscairn's balance pan with the louder side's gain in
the level. Oscairn has no Performance-wide level or pan, so Performance Volume is folded into
every Part and Performance Pan is reported.

### Fitted tables

AN-X index values (times, levels, cutoffs, speeds) become Surge values through tables measured
for Oscairn Analog: `perfconv/analog_tables.json`, copied by `tools/import_analog_tables.py` from
the Surge fork's `src/oscairn-clap/tests/FittedTables.h`, which `oscairn/measurement`
(`analog/export.py`) generates. Values outside a table's checked range are used and reported
as approximated.

## Wave providers

The converter reads no sample data itself. For sample Parts it needs a *wave provider*: a
folder holding one SFZ per waveform, named by the waveform's number (`0002 Name.sfz`), whose
regions name that waveform's samples. A *wave index* is a JSON file listing an SFZ for each
(Wave Select, Wave Number): `{"waveforms": [{"wave_select": 1, "number": 1, "sfz": "sfz/..."}]}`,
paths relative to the index. Whatever decodes the waveforms on your machine writes these; the
converter then maps elements and drum keys onto their regions.

`--user-content` writes such an index itself for user and library waveforms stored as 16-bit
linear samples (`perfconv/userwaves.py` describes the files). Compressed samples, which all
preset waveforms and some libraries use, need a decoder the converter does not have yet.

## Tests

```
python3 -m unittest discover -s tests -t .
```

Set `OSCAIRN_PERFORMANCE_SCHEMA` to Oscairn's `docs/performance.schema.json` (and install
`jsonschema`) to check written Performances against the schema too.

## What changes next

- Oscairn's package format (RFC 0006) is still being written; the archive follows library
  archive format 3 as Oscairn reads it today and carries no plugin builds.
- Sample Parts move into the Performance once Oscairn's sfizz-based engine exists; its
  Oscairn-specific SFZ extensions will come from that fork's plan.
- Element levels and envelopes follow their measured curves.

## Open decisions

- How waveforms are decoded on the user's machine (wave providers are the interface either way).
- Whether `perfconv/layout.json` (block layout: parameter names, offsets, sizes, defaults) stays
  as it is, keeps names but drops defaults, or keeps offsets only.

## Licence

MIT, see `LICENSE`.

Data from elsewhere: `perfconv/analog_tables.json` is generated by `oscairn/measurement` (MIT,
the Oscairn contributors); `perfconv/templates/analog-init.xml` is the init patch Oscairn
Analog (Surge XT) saves for a new instance, whose metadata marks it CC0.
