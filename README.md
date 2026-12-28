# performance-converter

Converts synth performances, patches, scenes, and sampled instrument libraries into content for
[Oscairn](https://github.com/oscairn/oscairn): library archives (`.olib`) holding Oscairn
Performances (`.oscairn`), Sounds (`.osound`), Setlists (`.osetlist`), Piano/EP models
(`.opiano-model`, `.oep-model`), and sample packs (`.owf`/`.osp`), plus a report of what
converted, what was approximated, and what was lost.

> **Supported formats & engines:** see [**`docs/supported-sources.md`**](docs/supported-sources.md)
> for the complete table of every input format (`.pfm`, `.lst`, `.syx`, `.svz`, `.SVD`, `.sfz`,
> `.dspreset`, `.sf2`, `.fxp`), what each format contains, which Oscairn plugins/models/artifacts
> it converts to, and per-source CLI references in [docs/sources/](docs/sources/) (also via
> `python3 -m perfconv sources` or `python3 -m perfconv --list-sources`).

This repository holds the converter only. It contains no instrument data: it reads your own
installed files when it runs, and its tests build their own synthetic files from the format
description in `perfconv/sources/yamaha/pfm.py` and `perfconv/sources/yamaha/layout.json`. Converted output is written where
you ask and never belongs in this repository.

The defaults in `perfconv/sources/yamaha/layout.json` are the printed defaults of the MIDI Data Table in the
MONTAGE M Data List. Where it prints one per element, oscillator or filter, the layout holds a
list, one per instance (the last for the rest); where the default depends on a type, it is the
one for that type's own default (EQ 1 Frequency: 2-band's). Only where nothing is printed
(the effect parameters, whose default is a named preset, and a few blank rows) is it the lowest
value of the printed range, or 0.

Status: early. FM-X, AN-X, AWM2 and Drum Parts become Oscairn FM, Oscairn VA and Oscairn Sampler
sounds; arpeggios become the Oscairn Arpeggiator in front of each Part; Part levels and pans,
the Assignable Knobs, the Super Knob and the controller boxes whose law is measured become the
Performance's mix and controls; the effects the effects plugins build go where RFC 0016 puts them
and scenes become Oscairn scenes. Motion sequences and envelope followers become nodes that drive controls.

## Use

Python 3.10 or later, standard library only.

```
python3 -m perfconv sources
python3 -m perfconv convert --from yamaha-montage-m --content preset --content user --out ~/converted/all
python3 -m perfconv convert --from yamaha-montage-m --content path/to/400001-Performance.pfm --content path/to/folder --out ~/converted/some
python3 -m perfconv convert --from yamaha-modx-m --content user --esp path/to/ESP-installer.pkg --device linux-arm64 --device macos-arm64 --out ~/converted/mine
```

Every option is a flag. `--from SOURCE` names the source instrument and format and picks the reader (`python3 -m perfconv sources`
lists them; `yamaha-montage-m` and `yamaha-modx-m` are one reader, the MODX M using the MONTAGE M's format); each source has a page in
[docs/sources/](docs/sources/) listing its content selectors, its reference material, its flags (required or not, default) and what it
converts and loses, and `convert --from SOURCE --help` prints the same selectors. The pages are generated from the code
(`tools/source_docs.py`), and `tests/test_sources.py` fails when a page and the code disagree. A flag a source does not accept is an error
naming it. The code is split by maker family: `perfconv/sources/` (one module per family behind `Source`), `perfconv/targets/` (the engines
and packaging a source converts to, behind `Target`; the Oscairn target is the only one) and the shared output side
(`oscairn.py`, `published.py`, `report.py`). The old form, `convert INPUT... --out DIR` with `factory`, `user`, `.pfm` files or folders as
positional inputs, still works: the inputs are `--content` selectors, `--from` defaults to `yamaha-montage-m`, and `--published`,
`--no-archive` and every other earlier flag are unchanged.

`report.json` records the full command line (`command`), the source, the reference material used (its product, version
and SHA-256), the devices asked for and the warnings (a plugin without a build for a device).

`python3 -m perfconv pcm-coverage INPUTS --pcm-coverage PCBENCH --waves DIR [--wave-index FILE] [--json FILE]` counts
the sample Parts the sample engine fully covers, those converted best effort and those muted (by reason), as
`convert` decides it, and ranks what keeps the rest from full coverage: each reason with the parts it affects and the
parts it is the only reason for, the commonest combinations, and the host targets the converter lacks. INPUTS as for `convert`, or `@FILE` for a list of `.pfm` paths, one a line. It writes no library.

`python3 -m perfconv va-coverage INPUTS --va-coverage VCBENCH [--json FILE]` counts the AN-X Parts Oscairn VA
(`org.oscairn.va`) fully covers and those converted best effort, and ranks what blocks the rest by Parts affected and by
Parts each reason alone blocks, plus the commonest combinations. INPUTS as for `pcm-coverage`. It writes no library.

For archive builds of personal patches add `--arp-only-when-on`:

```
python3 -m perfconv convert user --out ~/converted/mine --arp-only-when-on
```

`python3 -m perfconv piano PIANO.{sfz,dspreset,sf2} -o PIANO.olib` (also `piano-sfz`) converts an SFZ, DecentSampler
(`.dspreset`) or SoundFont 2 (`.sf2`) acoustic piano into a model for Oscairn Piano (`org.oscairn.piano` 0.2.0 or later):
a library archive with one `.opiano-model`, its key map (`.owf`) and its samples (one `.osp` pack each, stored once
however many regions use it). It needs `samplepack` (`--samplepack`, below). The recordings play the notes and Oscairn
Piano models the open strings, soundboard and dampers around them.

- **SFZ (`.sfz`)**: `<control>`, `<global>`, `<master>`, `<group>` and `<region>`, `#include` and `#define`; keys, velocities,
  tuning, `volume`, `amp_veltrack`, `pan`, `offset`/`end`, loops (the WAV's own too) and `ampeg_release`, which sets the dampers' time.
- **DecentSampler (`.dspreset`)**: `<groups>`, `<group>`, `<sample>` (`path`, `rootNote`, `loNote`, `hiNote`, `loVel`, `hiVel`,
  `volume` in dB or linear amplitude, `tuning` in semitones, `pan`, `ampVelTrack`, `start`/`end`, `loopEnabled`/`loopStart`/`loopEnd`,
  `release`, `trigger`, `loCC*`/`hiCC*`); UI, MIDI, modulator and `<effects>` tags are ignored gracefully.
- **SoundFont 2 (`.sf2`)**: pure-Python RIFF `sfbk` (`sdta`/`smpl` 16-bit PCM and `pdta` `phdr`/`pbag`/`pgen`/`inst`/`ibag`/`igen`/`shdr`)
  with key/velocity range intersection, root keys, coarse/fine/sample pitch tuning, sample address offsets, loop modes, `releaseVolEnv`
  damper times and stereo linked samples interleaved into stereo WAVs. Use `--preset` (`bank:preset`, preset number, or name) when an
  `.sf2` holds more than one preset.
- `--pedal up` (the default) takes the recordings that play with the sustain pedal (CC 64) up. `--pedal down` takes the pedal-down
  layer instead and leaves the modeled resonance off, since those recordings hold it. A model has one of the two.
- Left out, and printed with the number of regions: release samples and the other pedal layer, which the model format has no place
  for; round robins, disabled groups, ROM samples and further microphones, as one recording sounds a note. Opcodes, attributes or
  generators not converted are printed too.
- 24- and 32-bit samples are dithered to 16 bits, the packs' depth; a 24-bit FLAC needs the `flac` tool on the PATH.
- Oscairn Piano holds at most 128 MiB of decoded samples, so a larger piano is refused: thin out its velocity layers first.

`python3 -m perfconv liveset path/to/010000-LiveSet.lst` prints a Live Set (pages, slots, the performance
each slot points at) as JSON; see `perfconv/sources/yamaha/liveset.py` for the file layout.

`factory` (or `preset`) and `user` are the folders where the instrument's macOS plugin keeps its factory and
user performances; any `.pfm` files or folders of them work too. Options:

| Option | What |
| --- | --- |
| `--from SOURCE` | The source instrument and format (default `yamaha-montage-m`; `yamaha-modx-m` is the same reader) |
| `--content SELECTOR` | What to convert, repeatable: `user` (the default), `preset`, `all`, a `.pfm` file or a folder of them. Library and user files (`.Y2L`, `.Y2U`, `.X8L`, `.X8U`) and favorites are refused as not supported yet |
| `--esp PATH` | The Expanded Softsynth Plugin (its `.component` bundle, a folder holding one, or its installer `.pkg`, unpacked to a temporary folder with `pkgutil`), read in place and never copied: the factory performances, factory arpeggios and `--liveset-factory` come from it. Default: the installed one. The report names its version and SHA-256 |
| `--device PLATFORM` | A platform whose plugin builds the library names and (with `--pack-published`) carries: `linux-arm64`, `linux-x86_64`, `macos-arm64`, `macos-x86_64`, `windows-x86_64` or a device profile (`fantom-07`). Repeatable. Default: this machine's platform (a machine without an Oscairn platform name is refused). A plugin with no build for a platform asked for is warned about (stderr and `report.json`); the library keeps the other builds and every Performance |
| `--unlocked` | The same archive; `report.json` says to install it as the user's own items (`library.install` with `asLibrary` false) instead of as a locked library (`asLibrary` true, the default) |
| `--out DIR` | Output folder (required) |
| `--name NAME` | The library's name (default "Converted Performances") |
| `--waves DIR` | Preset waveforms: a *wave provider* (below) |
| `--user-waves DIR` | User waveforms, the same layout |
| `--wave-index FILE` | A wave index for any Wave Select, libraries included (below); repeatable |
| `--user-content [DIR]` | Read user and library waveforms from the instrument plugin's content folder (its default macOS folder if none given) into `DIR/userwaves` and use them; 16-bit linear samples only, compressed ones are reported |
| `--published` | The default: each plugin is the published, signed release from the package repository, named by plugin ID and version ([Plugins](#plugins)) |
| `--pack-published` | As `--published`, and the archive carries the published build of each plugin used for each platform `--device` names (default: this machine's), with its publisher's signatures, for offline installs |
| `--no-carry PACKAGE` | With `--pack-published`: leave this package's builds (and its license texts) out of the archive; its plugins are named exactly as `--published` names them (nodes, lock, repository hints), for the device to take from its repository (repeatable) |
| `--plugin-version ID=VERSION` | Pin a plugin's published version (repeatable; the plugin's own version, such as `org.oscairn.effects.reverb=0.6.1`). With local builds: the version of one not found or not loadable here |
| `--pin-newest` | With `--published`: every plugin takes the newest stable published version, whatever its series (`--plugin-version` still pins one). To re-issue a library on newer plugins: the library's ID comes from `--name` alone, so converting again with the same `--name` gives the same ID, and the host replaces that library's items that differ ([RFC 0043](https://github.com/oscairn/oscairn/blob/main/docs/rfcs/0043-moving-sounds-to-newer-plugin-versions.md#locked-library-items)). A library archive has no version of its own: the host reads one only from a repository's index |
| `--repository ADDRESS` | The package repository, releases in pieces (RFC 0031): an `https://` address or a folder in the same layout (default `https://packages.oscairn.org`) |
| `--repository-key HEX` | The repository's root key, trusted (default: the official repository's, `6a7eceba...0841`) |
| `--package-cache DIR` | Where package files are kept by their SHA-256 (default `~/.cache/performance-converter`) |
| `--plugin-dir DIR` | **Testing only.** Local builds of the engines (`oscairn-fm.clap` ...), for the path hints; the standard CLAP folders are searched too. Each node carries the version its build declares, read by loading the build in a child process (`perfconv/clapinfo.py`), or 0.1.0. The run warns that the library is for testing |
| `--factory-arps DIR`, `--user-arps DIR` | The instrument plugin's factory and user/library arpeggio folders (default: where it installs them) |
| `--no-arps` | Leave arpeggios out (reported) |
| `--arp-only-when-on` | Leave the Oscairn Arpeggiator out of a Part whose stored arpeggio cannot sound: its Part Arp Switch is off, or the Performance's Arpeggio Master Switch is off and no Scene that memorizes the arpeggio switches it on. The Part converts to the plain instrument, its notes passing straight through, and the summary counts it as without the arpeggiator; the report says once per Part that the stored (inactive) arpeggio settings were left out because of the option. Off by default; meant for personal patches. Turning an arpeggio on later on the device then means adding the arpeggiator there |
| `--va-coverage VCBENCH` | Oscairn VA's `vcbench`, needed for AN-X Parts, built from the source of the pinned plugin (default: `$PERFCONV_VCBENCH`, or `vcbench` on the PATH) |
| `--key-assign single\|source` | The Key Assign of a sample, Oscairn VA or Oscairn FM Part; default `source`. `source`: the source's Key Assign Mode is carried as stored (0 single, 1 multi), the faithful mapping; nothing is reported. `single`: every such Part is written as Single (0, in all three engines), whatever the source says. This differs from the source instrument, which in its Multi mode (its default) stacks a voice on every strike of a sounding key; each Part whose source says Multi gets an entry in the report, class approximated. What Single does: on Oscairn VA it takes over the sounding voice and restarts its envelopes from their current level, on Oscairn FM it fades the earlier notes over a few milliseconds, and on the Sampler it fades them over 3 ms. |
| `--drawbar-organ` | Off by default: every AWM2 Part goes to Oscairn Sampler. On: an AWM2 Part built from the tonewheel drawbar waveforms becomes Oscairn Organ (`org.oscairn.organ`, series 0.2, its version 9 state with the built-in voicing model, so the node names no item; `perfconv/organ.py`). A Part is a drawbar organ when every element that sounds (switched on, level above 0) plays a preset drawbar footage waveform (numbers 491-499, 16' to 1', and the second set 500-508), the percussion waveform (521-523) or the key click waveform (524), at Coarse Tune 0, over every key and velocity and with XA Control Normal, and at least one plays a footage. Each element's level, with its element level boxes held at their sources' positions (reported, as on the Sampler), is taken as its amplitude by the instrument's level law, the amplitudes of one footage are added and the drawbar is set to the nearest step of the organ's built-in law (position n is n/8 of full), so a drawbar under about -24 dB is out; every drawbar that is not exact is reported as approximated with its level in dB. A percussion element turns the organ's Percussion on (reported): waveform 521 as the 3rd harmonic with the fast decay, as its samples sound (measured: the 2 2/3' pitch, gone within about 0.3 s), 522 and 523 (not measured) with the organ's defaults, 2nd and fast; the level stays soft with 1' Cancel off, so the 1' drawbar keeps sounding as on the source; a key click element sets Key Click to its amplitude times 10 (not measured, reported), and without one Key Click is 0. Loudness robbing is 0 dB (the source has none); the organ's Volume stays at its default (its level against the elements' is not measured, reported). What the organ does not have (the elements' envelopes, filters, LFOs, pan, fine tune ...) is reported per element as dropped. The Part's level, pan, zones, sends and insertion effects (the rotary as Oscairn Rotary) convert as for any Part. A Part that has drawbar waveforms but is not a drawbar organ by these rules stays on the sample engine, the first reason in the Part's `organ_not_mapped` (another waveform such as the rotor noises, XA, a tuned element, key or velocity limits) |
| `--pcm-coverage PCBENCH` | Oscairn Sampler's `pcbench`, needed for AWM2 and drum Parts, built from the source of the pinned plugin (default: `$PERFCONV_PCBENCH`, or `pcbench` on the PATH) |
| `--fm2-coverage FMBENCH` | Oscairn FM's `fmbench`, needed for FM-X Parts, built from the source of the pinned plugin (default: `$PERFCONV_FMBENCH`, or `fmbench` on the PATH) |
| `--samplepack TOOL` | samplepack's command-line tool, which makes the sample engine's packs (default: `$PERFCONV_SAMPLEPACK`, or `samplepack` on the PATH) |
| `--pcm-verify` | Check every waveform written with `samplepack waveform check`, and its id against `samplepack waveform show` |
| `--no-effects` | Leave effects out (reported), as for comparisons with effects off |
| `--pack-plugins` | **Testing only** (warns, as `--plugin-dir`). Carry the engines' local builds the Performances use (from `--plugin-dir`, else the standard CLAP folders) in the archive, as this machine's platform; installing puts them into Oscairn's plugin store, unsigned, so Oscairn asks to install anyway. The nodes' path hints then name only the bundle (`oscairn-fm.clap`), no folder of this machine, so Oscairn finds each build in its store by ID and version, and the archive holds no local path |
| `--no-archive` | Write the library folder only. With or without it, each run removes from `DIR/library` the Performances, Sounds and setlists it did not write itself |
| `--limit N` | Convert at most N performances |

Output:

```
DIR/Converted Performances.olib   the library archive; install it from Oscairn's library
DIR/library/                      the same, unpacked: Performances/ and Sounds/
DIR/report.json                   per performance and per Part: converted, approximated, dropped, to do
DIR/summary.txt                   totals, and the parameters dropped or approximated most often per engine
```

A file that cannot be read is reported and skipped; the run goes on. A run is one archive.
Only past what Oscairn reads (a 64 MiB manifest, 1,048,576 entries, 8 GiB in all) is it split into
`NAME 1.olib`, `NAME 2.olib` ..., each a library of its own; a Performance and its Sounds always
stay in one archive.

## Plugins

**The rule:** a library built from the user's own sounds, the Yamaha stock sounds or future
Roland sounds either carries the published, signed packages from Oscairn's package repository
(`packages.oscairn.org`), or names them by plugin ID and version so Oscairn downloads them. Local
self-signed builds (`--plugin-dir`, `--pack-plugins`) are only for active testing.

With `--published` (the default) the converter reads the repository's signed root and index as
Oscairn does ([RFC 0031](https://github.com/oscairn/oscairn/blob/main/docs/rfcs/0031-package-repository-and-distribution.md),
`perfconv/published.py`): the index key signed by the trusted root key, the root signed by the
index key, the index and the revocation list by the SHA-256 the root names them by, each release's
pieces list by the one the index names, every piece by the one the pieces list names (a release is
stored in pieces: its manifest and signature, each build as a zip, shared files; only the
manifest, the signature, the builds the converter needs and `Licenses` are fetched), each
package's manifest by its publisher's key and each build by its digest and its publisher's build
signature (Ed25519, `perfconv/ed25519.py`). The revocation list is applied to the repository's own
packages: a revoked root or index key refuses the repository, a revoked publisher key or a
withdrawn version refuses (or skips, when choosing) a release, and a revoked build refuses its
plugin. The official repository's `keys` and `builds` apply to other repositories too (RFC 0031):
that is not applied here, since a run reads one repository. A repository in the form before
2026-11-12, whose versions name one whole archive each, is not read (the RFC says the same); the
pieces are fetched rather than the ready-made per-platform archives under `exports/` because the
signed hashes reach each piece and nothing signed names an export. For each plugin a converted item needs it takes the
newest stable release, not yanked, whose plugin version is in the series the converter writes
(`performance.SUPPORTED`: FM 0.6, VA 0.18.2, Sampler 0.13, Organ 0.2, Arpeggiator 0.3, FX EQ 0.5, Delay 0.6,
Dynamics 0.7, Reverb 0.11, Tremolo & Rotary 0.6, Chorus 0.6, Amp Chain 0.6, Rotary 0.5), or the version `--plugin-version` pins. A plugin is found in the
package of its own ID or one it is under (`org.oscairn.effects` holds `org.oscairn.effects.eq`).
Its capabilities (sound contexts draft 5, audio outputs) are read from the published build for
this machine's platform, downloaded to the cache, checked and loaded in a child process.

- **References** (`--published`): each node names the plugin by ID and version, its path hint
  only the bundle's name (`oscairn-fm.clap`), so Oscairn finds the build in its plugin store,
  and each document's `lock` lists every published platform build by its digest, each hashed by
  the converter. The archive carries no builds. `library.json`'s `pluginRepositories` names, for
  each plugin the items use, the repository's address and root key (a folder repository is never
  named; Performances and Sounds do not carry it until their next format versions). Its
  `dependencies.packages` names each package holding a plugin the items use, by ID and the release
  taken as the least version (`org.oscairn.effects` once for all its effect plugins), with or
  without `--pack-published`, and `org.oscairn.sample-types` 1.0.2 when the archive holds
  `Items/org.oscairn.sample-types.sample/` or `Items/org.oscairn.sample-types.waveform/` (it still carries the two type files); Oscairn's install offers each
  missing one from its repositories (its `docs/library-archive.md`, "Package dependencies"). The run
  prints them too (`package: org.oscairn.fm 0.6.0 from ...`, also in `report.json`'s `packages`).
- **Packed** (`--pack-published`): `pluginRepositories` as above, and each plugin's published
  builds, for each platform `--device` names (default: this machine's), at their published paths with their
  publisher's signatures, and each package's license texts and source under
  `Licenses/<package ID>/`. Installing it puts them
  into the plugin store, trusted wherever the publisher is. A library archive cannot carry an
  asset library or name one it needs, so the asset libraries a plugin package brings
  (`org.oscairn.analog-factory`, `org.oscairn.fm-cartridges`) are only printed and listed in
  `report.json`; converted sounds carry their own patches and do not need them.
- A plugin or version that is not published, a package file that does not match the index, or a
  signature that does not verify stops the run with the reason. Nothing falls back to local
  builds.

## What converts

| Part | Becomes | Notes |
| --- | --- | --- |
| FM-X | Oscairn FM (`org.oscairn.fm`) | The sound is the engine's text form (`fm-sound/1`) of the Part's values by the engine's names (`perfconv/fm2.py`, ranges from `perfconv/fm2_params.json`); a value outside its range stops the run, except the Part offsets that add the Performance's (AEG, FEG depth, cutoff and resonance) and the note shift, which are clamped and reported. Nothing is neutralised: the engine's own coverage (`fmbench coverage` on the sound) lists, per Part in the report (dropped, and in `fm2_blocked`), every value away from its default that it does not play. Controller boxes on the engine's destinations are in the sound; a box from a knob, the ribbon or an Assign Switch is driven through the plugin's own parameter for that source. The state is `fm-state 1`: the sound in slot 0 on the main bus, every channel on it |
| AN-X | Oscairn VA (`org.oscairn.va`) | Best effort: what the engine reports as not covered is neutralised and listed per Part in the report (dropped or approximated, with the engine's reason, and in `va_blocked`: empty when fully covered), each patch checked again (a patch the engine refuses to read stops the run: a converter bug). Rules: a controller box it does not build is switched off; a value outside the range the engine's law was measured over (its report says "measured A-B") is clamped into it; anything else, or a clamped value still reported, goes to the engine's default; a value still reported at its default (the gap lies elsewhere, such as resonance at a high cutoff) is put back and kept, noted as approximated; values outside the engine's range are clamped. The Part's blocks are copied by name into the engine's patch (`perfconv/va_params.json`, from the engine's `core/params.inc` by `tools/import_va_params.py`; the Part's volume, pan, key and velocity limits and note shift stay on the Oscairn part and wire). A controller box from an Assignable Knob is the engine's: the knob's control (and the Super Knob chain into it) targets the plugin's knob parameters 3-10, and the report carries a warning per box because the engine judges coverage at the knob's stored value; a box from the ribbon or an Assign Switch likewise targets the plugin's parameters 11-13, and one from the mod wheel, breath, foot controller 1, pitch bend or aftertouch reaches the engine as MIDI (no control); every box but those on the host's destinations (the insertion and system effects' parameters, the sends, Part Volume ...: as for the sample engine below) is the engine's. The Performance's filter offsets (FEG Depth, Cutoff Frequency, and the other offsets FM-X Parts take) are folded into the Part's own, unit for unit and clamped. Written for Oscairn VA's state 5 (`oscairn-va-state 5`, `oscairn-va-contexts/5`; its Output Bus is written as 0, Main, the host's to set) |
| AWM2, Drum | Oscairn Sampler (`org.oscairn.sampler`); with `--drawbar-organ`, Oscairn Organ for a drawbar organ | Best effort: what the engine does not cover is left out or neutralised and every such feature is listed per Part in the report (dropped or approximated, with the engine's or the converter's reason, and in `pcm_blocked`: empty when fully covered). Rules: a filter type the engine does not build plays as type 0 when it is a low-pass type (LPF24A, LPF18, LPF18s, DualLPF, LPF12+BPF6), else through (type 18); a box it does not build is left out; a part LFO destination slot it does not move gets depth 0 and loses the boxes on its depth (one on an insertion's parameter is the host's: Controllers); Legato elements play as Normal, of Cycle and Random elements the first of each element group plays, A.SW Off elements play as Normal and A.SW 1/2 On elements are left out (the switches rest off); anything else it reports (such as mono or portamento) goes to the engine's default; Detune, micro tuning, the element values its coverage table marks "no" and boxes 17-32 are left out (not guessed); the Part LFO and the Part's cutoff, resonance and filter envelope depth offsets (with the Performance's) are the engine's own parameters; so are the portamento time, mode and time mode, the Performance's Portamento Time added to the Part's (measured on a sample Part, taken alike for the other engines); elements keep their numbers 1-32 and elements past 32 are left out; values outside the engine's range are clamped. Every sound is checked again and must leave nothing uncovered and load (a sound the engine refuses stops the run: a converter bug). A Part it cannot play is muted, the reason in the report and `pcm_unplayable`: a drum kit or no element left (the engine streams, so no Part is muted for the size of its samples). The sound is the engine's sound format v1 (`perfconv/pcm.py`; the only format the engine 0.9.6 loads, from packs only): the elements' raw values by the ids of its `core/params.inc` (`perfconv/pcm_params.json`, from the engine's `core/params.inc` and `core/partparams.inc` by `tools/import_pcm_params.py`), each element names its waveform (the provider's key banks with their own values, one canonical Oscairn Waveform per distinct set, `Items/org.oscairn.sample-types.waveform/<waveform id>.owf`) with its key and velocity limits, coarse and fine tune as element parameters (`waveform`, `key_lo`, `key_hi`, `vel_lo`, `vel_hi`, `coarse`, `fine`); an element whose key or velocity limits are inverted, or whose waveform the rules refuse, keeps explicit regions naming their samples as `sample:<id>`; each distinct sample is a one-record Oscairn Sample Pack made by samplepack's own packer (`Items/org.oscairn.sample-types.sample/<sample id>.osp`, cached by the source file's SHA-256 under `--package-cache`), the part's bend range, mono, key assign (the source's, see `--key-assign`), portamento, velocity sensitivity, controller boxes 1-16 raw and knob values; the Part's level, pan, key and velocity limits and note shift stay on the Oscairn part and wire, boxes on host destinations (the insertion and system effects' parameters, the sends, Part Volume, the part knobs, the non-tone-generator parameters) stay outside the sound and convert as described under Controllers; one with no host target yet is reported by name and listed under "host targets missing" in the summary, and does not count against the engine, and the mod wheel's element LFO boxes are the elements' LFO ratios. Coverage is the engine's own report (`pcbench coverage` on the v1 sound, against a store folder holding its packs and waveforms) plus what the format cannot hold (drum kits, boxes 17-32, Detune, micro tuning, the Part LFO, the element values its coverage table marks "no", the Part offsets whose step is not known, a waveform the provider lacks). Boxes from a knob, the ribbon or an Assign Switch drive the plugin's parameters 3-13. In an archive the packs are `Items/org.oscairn.sample-types.sample/<id>.osp` and the waveforms `Items/org.oscairn.sample-types.waveform/<id>.owf` (64 lowercase hex digits, nothing else in those folders), each listed in the manifest's `files` with its SHA-256 and in no node's `assets` (the plugin reports `sample:<id>` and `waveform:<id>`). The entries are written in the order the device installs them: all `Items/org.oscairn.sample-types.sample/` (grouped by sound, in the order each sound's waveforms and regions use them, each sample once at its first use), then all `Items/org.oscairn.sample-types.waveform/`, then everything else; every entry is deflated. Written for the engine's state 3 (`oscairn-sampler-state 3`, `oscairn-sampler-contexts/3`, the sound as its binary blob; its Output Bus is written as 0, Main, and parameters 25 and 26 are the host's) |
| Arpeggio | The Oscairn Arpeggiator (`org.oscairn.arpeggiator`) first in the Part's chain | Every Part arpeggio setting, the Part switches, swing and the eight `Arp n Number` phrases, by the value tables in the arpeggiator's `doc/phrase-format.md`. The Arpeggio Master Switch is the Performance Arp Switch parameter of every arpeggiator (plugin 0.2 and later), driven by one Performance control named Arpeggio that targets them all (a scene's own master switch is that control's value in the scene); the other Performance-level values are folded into each Part: Arpeggio Select into its Slot, Synchro Quantize, Unit Multiply Common and the Common offsets (summed and limited to the Part ranges, reported when limited). Phrases are read from your installation (`perfconv/arp.py`: factory, user and library numbers, their `.arp` files and `arpeggio.cfg`), embedded in the plugin state and carried as assets in the archive, named in the state by `asset` lines and referenced as optional (the plugin plays its embedded copy when one is missing). Fixed SD/BD is set only on Drum Parts (it does nothing on others). With an arpeggio, the Part's note limits and Note Shift go on the wire after the arpeggiator, as every Part's arpeggio hears every key and its limits act on what it plays; the input keeps the velocity limits. Style tracks are reported as approximated; scene arpeggio values with the scenes |
| Effects | Oscairn FX EQ (`org.oscairn.effects.eq`), FX Delay (`org.oscairn.effects.delay`), FX Dynamics (`org.oscairn.effects.dynamics`), FX Reverb (`org.oscairn.effects.reverb`) and FX Tremolo & Rotary (`org.oscairn.effects.tremolo-rotary`) where the type is built, placed per RFC 0016 (`perfconv/effects.py`) | Insertion A and B in the part's chain in the Part's connection order, then the 3-band and 2-band Part EQs; Reverb and Variation as shared buses fed by the parts' sends (after the fader, so a send makes up for Dry Level and pan; a Drum Part's send is multiplied by each key's own, or by the Insertion to Reverb or Variation Send Level for a key that goes through an insertion, and Oscairn has one send a Part, so it is the mean of the keys that sound, reported when they differ) with the returns as their level and pan (the Variation bus plays an effect 6.02 dB over the same effect as an insertion, so its level is twice the return's gain; the Reverb's models hold that already, but for REV-X Hall from org.oscairn.effects 0.7.5 on, which gets it too; where a common box moves the return, the gain is on the sends into the bus, as a control's level stops at 1); the Variation's send to the Reverb as a send of its bus (the reference takes it before the Variation Return, so the send makes up for it; at Return 0 it is reported; at 127 it is 3.01 dB over a Part's Reverb Send of 127); the Master Effect and then the Master EQ on a bus every part and both buses play through. Built: VCM EQ 501 (five-band mode); Cross Delay, Tempo Cross Delay, Tempo Delay Mono, Tempo Delay Stereo, Delay LR and Delay LCR (as Insertion A or B or the Variation, Delay LR also as the Master Effect; stored values to the delay's displayed ones, each with its output EQ); Rotary Speaker 1 (Rotary A), Auto Pan and Tremolo (as Insertion A or B or the Variation; Rotary Speaker 1's Speed Control boxes as below); VCM Compressor 376 (Circuit Compressor mode, as Insertion A or B, the Variation or the Master Effect; a side-chain part other than Off is reported, as the plugin has no side-chain input yet), Classic Compressor (Compressor A mode, as Insertion A or B or the Variation, there by the model of its own level on that bus from Effects 0.7.5, before it reported as not measured there; it has no Master Effect use, and a side-chain part other than Off is reported), from Effects 0.6.0 only (before it they are reported as not built) Multi-band Comp (Type Multiband Compressor, as Insertion A or B, the Variation or the Master Effect; side chain as above), Jazz Combo (Type Clean Combo; Distortion above 2.5 is reported as approximated) and Analog Delay Retro and Modern (Type Analog Delay, reported as approximated), the last three as Insertion A or B or the Variation, and all four reported as not measured outside an insertion, REV-X Room, R3 Room, R3 Plate and Space Simulator (on the Reverb bus; REV-X Room reported as approximated at reverb times from 5 s and at room sizes 4 and 13), Shimmer Reverb (on the Reverb bus, reported as approximated: matched by levels, decay and pitch only), SPX Room (on the Reverb bus, and as Insertion A or B or the Variation, reported there: the model is the Reverb bus's version, and as an insertion the reference's is another) and Gated and Reverse Reverb (as Insertion A or B or the Variation, not measured on the latter), all fully wet on the Reverb and Variation buses, VCM Flanger, Classic Flanger and Tempo Flanger (Type Flanger) and VCM Phaser Stereo and Mono (Type Phaser), as Insertion A or B or the Variation (reported there as not measured; the flangers are taken as wet only on it; Classic Flanger's random wave, Tempo Flanger's LFO Phase Reset and VCM Flanger's highest feedback at long delays are reported as approximated), Pitch Change (Type Pitch Shifter) and Harmonic Enhancer (Type Harmonic Enhancer), as Insertion A or B or the Variation, and Lo-Fi (Type Lo-Fi, as Insertion A or B, the Variation or the Master Effect; a Pre-LPF Cutoff of 250 Hz or less and an Output Level from +18 dB are reported as approximated), all three reported as not measured outside an insertion, Pitch Change and Lo-Fi taken as wet only on the Variation, U.S. Combo (Type Scooped Combo), British Combo (Type Two-Channel Combo), British Lead (Type Lead Stack), Small Stereo (Type Stereo Preamp) and Amp Simulator 1 (Type Amp Simulator, taken as wet only on the Variation), as Insertion A or B or the Variation (reported there as not measured; where they are driven hard, and for British Lead's Hi-Gain and Lead types, they are likenesses, reported as approximated), Comp Distortion Delay (Type Comp Distortion Delay, as Insertion A or B, the Variation or the Master Effect; Fuzz above 70 % overdrive and a Compress below -37 dB are reported as approximated), Control Filter (Type Control Filter; the highest resonances at low cutoffs and on the high-pass are reported as approximated) and Tech Modulation (Type Tech Modulation; reported as approximated wherever its modulator is heard), the last two as Insertion A or B or the Variation, all three reported as not measured outside an insertion and taken as wet only on the Variation, from Effects 0.6.1 only Tempo Phaser and Dynamic Phaser (Type Phaser), Dynamic Flanger (Type Flanger), GS1 Ensemble & Tremolo (Type Ensemble Tremolo) and Control Delay (Type Control Delay), as Insertion A or B or the Variation (reported there as not measured; the phasers and the flanger are taken as wet only on it; Tempo Phaser's LFO Phase Reset, Control Delay's Scratch type, a side-chain part of the dynamic two and Dynamic Phaser's lowest feedback without a Dyna Level Offset are reported as approximated), from Effects 0.7.0 only Early Reflection (Type Early Reflection) and Noise Gate+Comp+EQ (Type Channel Strip), as Insertion A or B or the Variation, and Uni Comp Down (Type Downward Compressor), Uni Comp Up (Type Upward Compressor), Parallel Comp (Type Parallel Compressor) and M/S EQ Compressor (Type Mid/Side Compressor), as Insertion A or B, the Variation or the Master Effect (all six reported as not measured outside an insertion; Early Reflection and the Uni Comps are taken as wet only on the Variation, where the Uni Comps' Clipper Source is always Wet; a side-chain part of the Uni Comps, 15 dB or more of their side-chain EQ, an Initial Delay of 30.0 ms, Rich at the highest Texture, M/S EQ Compressor thresholds of -45 dB or less and Noise Gate+Comp+EQ's low shelf boosted at 32 or 36 Hz are reported as approximated), from Effects 0.7.0 only VCM Mini Filter (Type Mini Filter), Dynamic Filter (Type Dynamic Filter), Isolator (Type Isolator) and Presence (Type Presence), as Insertion A or B, the Variation or the Master Effect, and VCM Auto Wah (Type Auto Wah), VCM Touch Wah (Type Touch Wah), VCM Pedal Wah (Type Pedal Wah), Talking Modulator (Type Talking Modulator) and Stereophonic Optimizer (Type Stereo Optimizer), as Insertion A or B or the Variation (all nine reported as not measured outside an insertion; Mini Filter and Dynamic Filter are taken as wet only on the Variation; an Isolator or Stereophonic Optimizer whose switch is off is set flat, reported for the Isolator, whose crossovers still turn the phase; Mini Filter's nearly closed cutoffs, high resonances and Input Levels from +18 dB, Dynamic Filter's low-passes without a Dyna Level Offset and its high-pass at the highest resonances, and its side-chain part are reported as approximated), from Effects 0.7.0 only Bit Crusher (Type Bit Crusher), Wave Folder (Type Wave Folder) and VCM Mini Booster (Type Booster), as Insertion A or B, the Variation or the Master Effect, and Amp Simulator 2 (Type Amp Simulator), Comp Distortion (Type Comp Distortion), Noisy (Type Modulated Drive), Digital Turntable (Type Turntable), U.S. High Gain and British Legend (Type Lead Stack) and Multi FX (Type Amp, with every distortion, pre-EQ and speaker, its pedal wah, phasers and delays; before 0.7.0 only some of its settings are built, as an insertion), as Insertion A or B or the Variation (all ten reported as not measured outside an insertion, but for Multi FX on the Variation from Effects 0.7.5, which has a model of its own level there; Amp Simulator 2, Comp Distortion, Noisy, Bit Crusher and Wave Folder are taken as wet only on the Variation; Multi FX's auto wahs, Vibe, Tremolo and flangers have no target and are off, reported, as is Wave Folder's SEQ Phase Reset; Bit Crusher's lowest bits, Wave Folder's sequencer, Mini Booster's high band from 2.5 kHz and resonances from 65 %, U.S. High Gain above Gain 2.0 and its Modern types with the Master away from 5.0, British Legend's High sensitivity, Multi FX's Modern distortion, Digital Turntable's clicks and full Dry Send to Noise and Noisy's highest feedback are reported as approximated), from Effects 0.7.0 only Ring Modulator (Type Ring Modulator), CS Ring Modulator (Type Envelope Ring Modulator), Spiralizer P and Tempo Spiralizer P (Type Spiral Phaser) and Spiralizer F and Tempo Spiralizer F (Type Spiral Flanger), as Insertion A or B, the Variation or the Master Effect, and Dynamic Ring Modulator (Type Dynamic Ring Modulator), Auto Synth (Type Auto Synth), Control Flanger (Type Flanger) and Control Phaser (Type Phaser), as Insertion A or B or the Variation (all ten reported as not measured outside an insertion; the Ring and Dynamic Ring Modulator, the Spiralizers and Control Flanger are taken as wet only on the Variation; a side-chain part of the Ring and Dynamic Ring Modulator, a Spiral Switch that is off, Ring Modulator's fastest LFO, Dynamic Ring Modulator's moving frequency, CS Ring Modulator's envelope, which starts with a sound out of silence and not with a key, and its Drive, Auto Synth's sine, Spiralizer P's fastest speeds with high feedback and Control Flanger's highest feedback are reported as approximated), from Effects 0.7.0 only Slice (Type Slice), Vinyl Break (Type Vinyl Break) and Beat Repeat Even, Triplet, Even+Triplet and Free (one model, Type Beat Repeat, whose Lengths hold all four's), as Insertion A or B, the Variation or the Master Effect (all six reported as not measured outside an insertion and taken as wet only on the Variation; the beats of Slice and the Beat Repeats, which are counted from the plugin's start and not from the song position, Slice's triplet steps and its Phase Reset, which has no target, Vinyl Break's stops, and of the Beat Repeats Lengths of 1/32 of a beat and less and those of Free found not to match, repeats with an attack or release that their cycle can cut short, sweeps at their ends, the low-pass below 100 Hz, resonances above 4.0 from 5 kHz, Random and Retrigger Quantize are reported as approximated), REV-X Hall (Hall A mode on the Reverb bus; before Effects 0.7.5 reported as approximated: Hall A's decay is off for some settings, the fork's known difference 23; from 0.7.5 Hall A is rebuilt on the reference's own coefficients and delays and nothing is reported), reverb types 01 02, 01 30 and 01 01 (Hall B, Stage A and Hall C modes, which need Reverb 0.6.1; Dry/Wet is the Mix of an insertion, reported as approximated (its law is not measured on these types), and fully wet on the Reverb and Variation buses; Feedback Level has no target, except type 01 02's, SPX Hall, from Effects 0.6.0: its Feedback, reported as approximated on a bus), Damper Resonance (from Effects 0.6.0 only, as Insertion A or B or the Variation: Damper Control and Dry/Wet as its Damper and Mix, reported on the Variation as not measured; as an insertion the sustain pedal moves its Damper, below), reverb types 01 03, 01 13 and 01 21 (HD Hall, HD Room and HD Plate as the Hall D, Room A and Plate A modes, which need Reverb 0.7.0; Reverb bus only, and parameters 5 and 7-12, always 0, have no target), the Part EQs and the Master EQ, by the value laws the effects fork measured (its plan, section 15; the three-band frequency scale by its measured table, the Master EQ's by the scale the instrument displays). Other insertion types are left out, other Reverb and Variation types get no bus (the parts' sends and the boxes on them are dropped, reported), and other Master Effect types and the A/D input are reported. The VCM Rotary Speaker block becomes Oscairn Rotary (`org.oscairn.rotary`, oscairn/effects) with the Yamaha VCM model of its type (Studio, Classic or Overdrive) in Part 1's Insertion B slot, which the block takes on the instrument (measured: Insertion B's own type is not heard while it is on, and it plays only while that slot's switch is on); its background noise becomes the rotary's Noise by the reference's level table; a box on any of its parameters moves it by the measured law (the stored value plus the parameter's number of values x ratio / 64 x the source, truncated toward zero), Speed Control's as targets on the rotary's Speed and Stop, the others as a table target on the parameter. While no release holds the rotary, `--published` reports it left out; local builds name it. Parallel insertions play A then B; elements routed to Thru or to the other insertion are reported. Each effect node is named by the effect it is: its type as the instrument shows it (`effects.TYPE_NAMES`, the Data List's Effect Preset List spellings: SPX Hall, VCM Compressor 376 ...), or 3-band EQ, 2-band EQ and Master EQ; a second of one name in a Performance (or Sound) is numbered (SPX Hall 2). Scenes, controls and sends refer to nodes by key. Send and return laws as measured (`levels.SEND`, `levels.RETURN`: dB against 127, straight between measured points; a send of 0 or 1 is silent) |
| Scenes | Oscairn scenes (`perfconv/scenes.py`) | Each scene's scope holds what its memorize switches name: the Parts' levels, pans, mutes and sends; the arpeggiators' Slot and Switch; their swing, unit multiply, gate and velocity rates; the Super Knob's value; each Part's Keyboard Control as its input note wire on or off; its note range as its input zones; the Reverb and Variation Return as their buses' levels; which Assignable Knobs the Super Knob moves; a Part's attack, decay, sustain and release offsets (AEG memorize) and cutoff, resonance and filter envelope depth offsets (Mixing memorize, as the reference recalls them) as parameters of Oscairn Sampler, Oscairn FM or Oscairn VA (0.18.2 and later), the Part's and the Performance's added. Scene Mixing / AEG Value Mode changes nothing a scene recalls (measured on a sample Part), so it is not carried. A scene that memorizes the motion sequences sets the switch for every lane and the lanes' parameters for its sequence; the Arp/MS FX memory sets the lanes' amplitude, smoothing and unit multiply. The offsets of a Part on another engine where a scene changes them are reported. No memorize switch on: no scenes |
| Performance | Oscairn Performance (format 14; Sounds format 9) | Name, tempo, master level and pan, Parts with their note and velocity limits and their Zone (its key and velocity limits act on the keys played, before its Octave Shift and Transpose; the Part's limits on the moved note) as zones, mute, level and pan, Keyboard Control (off: the input note wire is off, so the Part takes no keyboard notes, as on the reference; when no unmuted Part has it on, each Part with it off is reported as approximated: the Performance plays no Part from the keyboard, where the reference would still play its selected Part), controls and assignments (below), and a Sound per converted Part (`from` points at it) |

A part's wires are written as Oscairn compiles them from the part (its fader wire carries the
part's level, pan and mute, its input's note wire the zones), since Oscairn plays the wires as
written until the part is edited.

Each Part's level and pan come from its Part Volume, Dry Level and Part Pan by the reference's
measured curves (`perfconv/levels.py`): Part Pan is equal-power, written
as Oscairn's balance pan with the louder side's gain against centre in the level (the engines'
levels are fitted at centre pan, so a centred Part plays at its Part Volume alone). Performance Volume
is the Performance's master level, after every part and bus. The reference multiplies the two volumes and
cuts the product to a whole step before its curve, so a Part's level also holds what that differs by from
the two curves added (Part Volume 71 under Performance Volume 118: 0.375 dB less). Performance Pan
(not measured) is taken as the master's balance and reported. A scene that stores the mix holds
the master with its own Pan.

### Ribbon Grid

With Ribbon Grid Mode at 5 step or 3 step, the ribbon sets one destination to a stored value in each of five or three equal zones.
It becomes an absolute table target on the ribbon's control (`strip:1`), of the Ribbon Grid Control Part or of the Performance
(Common), for these destinations: a Part's Volume, Reverb and Variation Send and insertion parameters, Part 1's VCM Rotary
parameters, and in Common a Reverb, Variation or Master Effect parameter and the Reverb and Variation Return. Any other is
reported with its reason. Nothing moves until the ribbon is touched. At Continuous, the usual setting, the ribbon plays the
controller boxes and the grid's settings do nothing (Yamaha's Operation Manual), so they are not reported.

### Controllers

`perfconv/controls.py`. A controller box moves its destination by s × ratio × c(x), x being the
source's position from 0 to 1 and c = 2x for a unipolar box, 2x − 1 for a bipolar one, the boxes on
one destination adding; s was
measured on the reference for Part Volume (1). A box on an engine's own destination is the engine's (What converts); boxes
to Part Volume from an Assignable Knob,
the mod wheel, aftertouch, breath, the ribbon, a foot controller, the foot switch or Assign
Switch 1 or 2 become targets of a part control for that source (`knob:n`, `wheel:2`,
`aftertouch:1`, `breath:1`, `strip:1`, `pedal:n`, `footswitch:1`, `button:1`, `button:2` as the Sound's own
assignments), each box a target that Oscairn's summing rule (RFC 0011) adds around the
destination's value without the boxes: part level targets with a 128-point table of the Part Volume law
(relative, absolute past half the range).
Every box's effect at its source's stored position (knobs) or resting position (wheel, aftertouch,
breath and switches at 0, ribbon centred) is already in the converted state and level, so a Part a knob fades in
starts where the knob stands. The Performance's Assignable Knobs that drive Part knobs through
a common box, and the Super Knob with its left, mid and right values, become Performance controls
driving them; the Part knob takes the common knob's position whatever the box's ratio, polarity and curve (measured), and a
common box from the mod wheel into a Part knob moves nothing (measured). The common boxes on a Reverb, Variation or Master Effect
parameter and on the Reverb and Variation Return follow the insertion parameters' law below (measured) and are already in the
converted state. Boxes on an insertion effect's parameter (Insertion A or B Parameter 1-16 of a built type: the plugin
parameter the type's mapping in `perfconv/effects.py` moves, its range from `perfconv/effect_params.json`, read from the
published effects build by `tools/import_effect_params.py`) become targets of their source's control on that parameter. The
reference adds whole steps to the stored raw value: N × ratio / 64 of the source (half of it either way for a bipolar box),
truncated toward zero, N the number of values the parameter has (`effects.RAW_RANGES`, the documented ranges), limited to those
values. So the target is an absolute one with a 128-point table: the plugin's value, by the type's own law, at each source value
under the box's curve. The law is measured on VCM EQ 501's Output Level, the VCM Rotary and Reverb and Variation Send, and taken for
the other parameters. A box on a switch keeps the host's controller box form (Oscairn's `docs/performance-format.md`,
"Controller boxes"): relative around the stored value, start 0.5 and end 0.5 + ratio / 64 unipolar, 0.5 ∓ ratio / 128 bipolar.
Rotary Speaker 1's Speed Control, as an organ Performance drives it from the mod wheel, turns at wheel value 69 at +60 and at 32 at
+127, as on the reference; Rotary Speaker 2's turns at the same values (measured). Several boxes on one parameter from one source are one table; from several sources they are relative
targets that add before the range limits them, reported where the type's law is not straight.

The Part LFO's slots on an insertion's parameter (LFO destinations 0-23 and 32-55, with any engine but a Drum Part's, `perfconv/lfo.py`)
become an Oscairn LFO node (`org.oscairn.lfo`, bundled with Oscairn, so in no package) first in the Part's chain and a control named Part
LFO that it moves (`source`), in the Performance and the Sound; the engine gets those slots at depth 0. **Such a file needs an Oscairn that
lets a Part by such a node (oscairn/oscairn#916): an older one reads it, but the Part is silent.** Measured on the reference: a slot at depth d adds N × d / 128 × the wave to the stored raw
value, truncated toward zero, slots and boxes on one parameter adding, whatever the engine. So each target is relative around the
stored value, as are those of the boxes on the same plugin parameter, through a table of the steps. The duty squares, the trapezoid and the user wave are
that table over a saw or triangle. A box on a slot's depth moves the Depth of a node of its own (not for those table waves:
dropped), one on the LFO's speed every node's Rate. Reported as approximated: a restart at the first key only (Oscairn LFO restarts at every note), delay,
fade-in, a finite hold, one cycle only, random speed, S/H 2, speeds under 0.01 Hz, and in tempo the note lengths Oscairn LFO does
not have (played at the stored tempo) and a restart by the key while the transport plays.

Motion sequences (`perfconv/motion.py`): a lane that is on and that a box uses becomes an Oscairn Motion Sequencer node
(`org.oscairn.motion-sequencer`, bundled with Oscairn), the `source` of a control whose targets are the lane's boxes. A Part's lanes stand first
in its chain; a Common lane and the Super Knob's sequence are nodes in no part, with a note wire of their own, and the Super Knob's is the source
of the Super Knob control. The controls Part Motion and Motion are the Part's switch and the one for every lane. The other sequences are the
scenes' `values`. A box on an engine's own destination stays the engine's, which reads the lane on a parameter of its own: Oscairn VA 0.18.2,
Oscairn FM 0.6.17 and Oscairn Sampler 0.13.5 and later; with an older one the box is reported. Reported as approximated: Random, Swing, Pulse
Shape on a shaped step, the trigger button, sync to the arpeggio (it follows the tempo from the note), delay and fade-in in time without
sync, step curves that are not measured (linear), a second curve that only a scene plays (a scene holds no curve), and a bipolar lane that
the Master or Part switch stops (Oscairn's says 0; the reference's rests at its middle).

Envelope followers: a box from Envelope Follower 1-16 puts an Oscairn Envelope Follower node (`org.oscairn.envelope-follower`, also bundled)
last in the chain of the part it follows, with that Part's Attack and Release and its Gain with the part's level added (held to 24 dB either way,
reported). On its own Part the box's control is the Part's; on another Part it is the Performance's, and the Part's own Sound goes without
(reported). The A/D input's follower stands in a part that plays Oscairn's audio input 1. Oscairn VA 0.18.4 has inputs for the followers; an
engine without them reads a follower on a Motion Lane input that no box of the Part uses, and a box that finds none is switched off and
reported. The Master's follower is reported: Oscairn has none. **Such files need an Oscairn with both plugins (oscairn/oscairn#564, #16).**

The sustain pedal moves the Damper of a Damper Resonance insertion without any controller box: the reference adds CC 64
to the stored Damper Control, up to 127 (measured as an insertion). So the Part gets a control named Sustain Pedal, assigned to
`footswitch:1` (the sustain pedal in Oscairn's device profiles) with a relative target over the Damper's whole range, `passes` on,
so the pedal still holds the notes, and `physicalControls` makes that control momentary instead of a switch each press toggles. A
pedal over MIDI is read as on or off; a panel's pedal input is continuous. A Sound cannot hold the momentary setting, so in a Sound
loaded alone each press of a MIDI pedal toggles the Damper. With the Part's Receive Sustain off the pedal gets no target,
which is reported (not measured). Boxes on a Part's Reverb or Variation Send move the stored send by the same law (N = 128) and the send law
gives the level, as an absolute target with a table curve; several sources on one send are reported. A parameter the plugin does not have, an effect that is off or of a type not built,
a source that Oscairn has no control for and common boxes on other destinations are reported. A Part Volume
box with a curve other than the linear preset (bank 0, type 0, parameter 1 at 5) takes the curve measured on the reference
in place of the source's position (`perfconv/box_curves.json`, copied by `tools/import_box_curves.py` from the sample
engine's `crates/sample-voice/src/curves.rs`); a curve not measured there, and other curves on the other destinations here, are taken as
linear and reported.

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

`tests/repository` is a small signed package repository (releases in pieces) whose builds are text
files, made with Oscairn's `oscairn-sign` and the official repository's index builder by
`tests/make_repository.sh`; the tests need no network. Tests of a bad signature, a revoked key and
the like make a changed copy of it and sign the chain again with their own keys.

Set `OSCAIRN_PERFORMANCE_SCHEMA` to Oscairn's `docs/performance.schema.json` (and install
`jsonschema`) to check written Performances against the schema too.

`tests/test_pcm.py` asks the sample engine itself when `PCBENCH` names its `pcbench`; with `PCM_SOURCE` (an export of
the engine) and `PCM_PLUGIN` (its built `.clap`) too, it builds `tests/pcm_state_check.cpp` against the engine's test
host and checks that the plugin loads the converter's state and snapshot, saves them back byte-identical and sounds.
With `SAMPLEPACK` (samplepack's tool) it packs synthetic samples and checks the waveforms it writes with the tool; the sample engine's tests that need both `PCBENCH` and `SAMPLEPACK` run the real coverage on real packs.

## What changes next

- `pluginRepositories` in Performances and Sounds once Performance 14 and Sound 9 take it.
- More effect types as the effects fork builds them (each a mode of a category plugin), and the
  compressor's side-chain input once the dynamics plugin has one.
- Performance format 14 is written (with `dependencies.items` per RFC 0052; every node with an instance of its own, `sound` null; master level and pan, optional arp phrase assets with their
  `asset` lines; Part Volume controls with a table curve; summed controls, one target per source
  around the destination's base; aftertouch, breath and `button:1`/`button:2` sources; node
  roles; the delays, Rotary A, Auto Pan and Tremolo).
- An instrument whose build offers Oscairn's sound contexts draft 5 (Oscairn FM, VA and
  Sampler) gets its own contexts snapshot; any other is written as Oscairn's instrument pool (`pool 1`), as
  Oscairn hosts engines without draft 5 that way and refuses a pool for one with it. The
  converter asks each build it finds; for an engine whose build is not here or not loadable
  here, `oscairn.NATIVE_CONTEXTS` decides.

## Decisions

- A unipolar box with a negative ratio follows the measured law: no change at rest, its full
  amount at the top (relative target start 0.5, end 0.5 − u), not the swapped ends of RFC 0011's
  converter note (2026-11-05).
- With several controls on one Part Volume, the part's level at rest is Oscairn's sum of their
  targets, so the first touch of a control does not jump; the reference adds the volumes
  before the curve, so the level differs slightly (0.4 %, 0.04 dB, in the test's case)
  (2026-11-05).

- The three-band Part EQ's frequency scale is the effects fork's measured table (its decision
  17; the closed form above index 241, where it was not measured), and the Master EQ's the scale
  the instrument displays, which the measurements confirm, rather than the nearest closed forms
  (within 1.52% and 5.16%).
- `perfconv/layout.json` keeps its names, offsets, sizes and defaults, the defaults taken from
  the Data List as described at the top (2026-11-06).

## Open decisions

- How waveforms are decoded on the user's machine (wave providers are the interface either way).

## Licence

MIT, see `LICENSE`.

Data from elsewhere: the three-band EQ frequency table in `perfconv/effects.py` was measured
from renders for the effects fork (`oscairn/sst-effects`, branch `oscairn`, its plan's decision
17).
