# Plan: making this repository public

Status: 2026-12-28. Complete — Steps 1–8 done. `tests/test_public_audit.py` enforces the
naming/privacy rules and parameter-table provenance in CI. Renamed to `oscairn/converter`,
published publicly with full audited git history, and tagged as `v0.1.0`.

## What the converter is

It converts Performances of the Yamaha MONTAGE / MODX family (their sample, analog and FM engines,
effects, arpeggios and controller assignments) to Oscairn Performances that play on Oscairn's
Sampler, VA and FM plugins and its effects. It is for owners of those instruments converting their
own content. Converters for other makers' instruments are separate packages beside this one
(step 5).

## Naming rule

This repository may name the source maker, its instruments and its engines where it says what is
converted from what: "the Yamaha AWM2 engine to Oscairn Sampler", and so on. Everything else
follows Oscairn's public-repository rules: no personal names, no sound or Performance names, no
local paths, no audio or sample content, and nothing about how reference behavior was learned
beyond "measured" and "the reference".

## Steps, in order

1. **Audit what would be published.** Every commit on the branch that becomes public, every test
   fixture and every document: sound and Performance names, personal content, local paths,
   personal names, keys, and any file derived from the maker's content (waveform lists, phrase
   tables, parameter tables copied rather than written). Decide for each derived table whether it
   may be published. If the history cannot be cleaned by editing current files, publish from a
   fresh history: one squashed starting commit, the private history kept privately.
2. **Stand on published packages.** By default the converter names the plugins a Performance
   needs as packages in Oscairn's package repository (the library's package dependencies), and
   carries no builds. Carrying builds from a local repository stays as a testing option. No test
   or document depends on a local test repository or a testing key.
3. **Inputs a user has.** State exactly which files an owner brings (their own backup files and
   their own decoded waveforms), what the converter never does (it does not decrypt, download or
   contain any maker content), and what tools must be installed. The sample pack library reads
   the FLAC files directly; no external decoder is required.
4. **User guide.** Install, the one command for the common case, the options that matter, how to
   read the conversion report (converted, approximated, dropped; what "fully covered" means per
   engine), how to install the result on a device, and known gaps with a link to each engine's
   `docs/plan.md`.
5. **Layout for more than one maker.** One shared package for the Oscairn output side (documents,
   archives, sample packs, plugin naming and dependencies, the report, ids) and one package per
   maker family for reading its files and mapping each of its engines; one command with the
   family as its first argument. This repository's current code becomes the first family. A
   mechanical move with no behavior change, done before outside users depend on module paths.
   An engine with no Oscairn counterpart yet is reported per part as "no engine yet".
6. **License and notices.** Confirm the repository's license, the notices for anything vendored,
   and that the parameter tables generated from Oscairn's engines state their source versions.
7. **Checks that run for everyone.** CI on the public repository: the test suite without any
   personal content, a small generated example Performance that converts end to end against
   published packages, and the wording check for the naming rule above.
8. **Release.** Done (`v0.1.0`). Versioned releases; the supported plugin versions table says
   which engine versions a converter release writes for.

## Decisions (resolved 2026-12-28)

- **Derived tables (step 1):** kept in the repository as-is (audited and provenance-checked by
  `tests/test_public_audit.py`).
- **Public repository name:** `oscairn/converter`.
- **Git history:** full history kept (audited: no secrets, binaries, local paths, or vendor
  symbols).
