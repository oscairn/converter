"""The Oscairn target: the engines a source converts to (Oscairn FM, VA, Sampler ... ), the plugin packages they come from, and the
archive. Its flags, the plugins a run names (published, or local builds for testing) and the keyword arguments of the conversion."""
import os
import shutil
import sys

from . import Target, register
from .. import clapinfo, fm2, oscairn, pcm, plugins as plugin_catalog, published, va

PLUGIN_FILES = plugin_catalog.PLUGIN_FILES
CLAP_DIRS = ["~/Library/Audio/Plug-Ins/CLAP", "/Library/Audio/Plug-Ins/CLAP", "~/.clap", "/usr/lib/clap", "/usr/local/lib/clap"]


def find_plugins(extra):
    found = {}
    for d in [*extra, *CLAP_DIRS]:
        d = os.path.abspath(os.path.expanduser(d))  # a path hint must not depend on the working folder
        for pid, f in PLUGIN_FILES.items():
            if pid not in found and os.path.exists(os.path.join(d, f)):
                found[pid] = os.path.join(d, f)
    return found


def plugin_versions(found, overrides=()):
    """({plugin ID: version}, {plugin ID: hosts its own sound contexts}, {plugin ID: its audio
    outputs}, {plugin ID: its parameter IDs}): what each found build declares (a build that does not declare the ID it was found
    for is dropped from `found`), then `ID=VERSION` overrides."""
    versions, contexts, outputs, params, read = {}, {}, {}, {}, {}
    for pid, build in list(found.items()):
        if build not in read:
            read[build] = clapinfo.descriptors(build)
        declared = read[build]
        if declared is None:
            continue  # not loadable here: the override or the default version
        if pid not in declared:
            print(f"{build} does not declare {pid}; not used for it", file=sys.stderr)
            del found[pid]
            continue
        versions[pid], contexts[pid] = declared[pid]["version"], declared[pid]["contexts"]
        if declared[pid].get("outputs") is not None:
            outputs[pid] = declared[pid]["outputs"]
        if declared[pid].get("params") is not None:
            params[pid] = set(declared[pid]["params"])
    versions.update(pins(overrides))
    return versions, contexts, outputs, params


def pins(overrides):
    """{plugin ID: version} from `ID=VERSION` arguments."""
    out = {}
    for o in overrides:
        pid, sep, version = o.partition("=")
        if not sep or not pid or not version:
            raise SystemExit(f"--plugin-version wants ID=VERSION, not {o!r}")
        out[pid] = version
    return out


LOCAL_WARNING = ("warning: --plugin-dir/--pack-plugins: this library uses local, self-signed plugin builds and is for "
                 "testing only. A library of real sounds names the published, signed packages (--published, the "
                 "default) or carries them (--pack-published).")


def add_flags(c):
    c.add_argument("--device", action="append", default=[], metavar="PLATFORM",
                   help="a platform whose plugin builds the library names and (with --pack-published) carries: linux-arm64, "
                        "linux-x86_64, macos-arm64, macos-x86_64, windows-x86_64, or a device profile (fantom-07). Repeatable. "
                        "Default: this machine's platform. A plugin with no build for a platform asked for is "
                        "warned about; the library keeps the other builds and every Performance")
    c.add_argument("--published", action="store_true",
                   help="(the default) name each plugin's published, signed release from the package repository by "
                        "ID and version: the newest the converter supports, or the one --plugin-version pins")
    c.add_argument("--pack-published", action="store_true",
                   help="as --published, and carry the published, signed build of each platform --device names (default: this machine's) in the archive")
    c.add_argument("--no-carry", action="append", default=[], metavar="PACKAGE",
                   help="with --pack-published: leave this package's builds out of the archive and name its plugins as "
                        "--published does, for the device to take from its repository (repeatable)")
    c.add_argument("--repository", default=published.OFFICIAL, metavar="ADDRESS",
                   help="the package repository, in RFC 0031's form with releases in pieces: an https:// address or a "
                        "folder of the same layout (default: Oscairn's official one)")
    c.add_argument("--repository-key", default=published.OFFICIAL_ROOT_KEY, metavar="HEX",
                   help="the repository's root key, trusted (default: the official repository's)")
    c.add_argument("--package-cache", default="~/.cache/performance-converter", metavar="DIR",
                   help="where package files are kept by their hash")
    c.add_argument("--plugin-dir", action="append", default=[],
                   help="testing only: a folder holding local builds of the engines' .clap files")
    c.add_argument("--plugin-version", action="append", default=[], metavar="ID=VERSION",
                   help="pin a plugin's published version; with local builds, the version of one not here or not loadable")
    c.add_argument("--pin-newest", action="store_true",
                   help="with --published: take every plugin's newest stable published version, whatever its series "
                        "(--plugin-version still pins one), as a re-issue of a library on newer plugins wants")
    c.add_argument("--va-coverage", metavar="VCBENCH",
                   help="Oscairn VA's own coverage report, for AN-X Parts: its vcbench, built from the source of the pinned Oscairn VA "
                        "(default: $PERFCONV_VCBENCH, or vcbench on the PATH)")
    c.add_argument("--key-assign", choices=("single", "source"), default="source",
                   help="the Key Assign of a sample, Oscairn VA or Oscairn FM Part. source (the default): the source's "
                        "value is carried, the faithful mapping. single: every such Part is written as Single, a difference from "
                        "the source instrument, which stacks a voice on every strike of a sounding key in its Multi mode (the "
                        "report says so for each Part whose source is Multi)")
    c.add_argument("--drawbar-organ", action="store_true",
                   help="an AWM2 Part built from the tonewheel drawbar waveforms becomes Oscairn Organ (org.oscairn.organ): its "
                        "element levels as drawbar positions, its percussion and key click elements as the organ's; a Part with "
                        "drawbar waveforms it cannot map stays on the sample engine, the reason in the report (organ_not_mapped). "
                        "Off by default: Oscairn Sampler plays every AWM2 Part")
    c.add_argument("--pcm-coverage", metavar="PCBENCH",
                   help="Oscairn Sampler's own coverage report, for AWM2 and drum Parts: its pcbench, built from the source of the pinned org.oscairn.sampler "
                        "(default: $PERFCONV_PCBENCH, or pcbench on the PATH)")
    c.add_argument("--fm2-coverage", metavar="FMBENCH",
                   help="Oscairn FM's own coverage report, for FM-X Parts: its fmbench, built from the source of the pinned org.oscairn.fm "
                        "(default: $PERFCONV_FMBENCH, or fmbench on the PATH)")
    _v1_options(c)
    c.add_argument("--no-effects", action="store_true", help="leave effects out (reported), as for comparisons")
    c.add_argument("--pack-plugins", action="store_true",
                   help="testing only: carry local builds (from --plugin-dir or the standard CLAP folders) in the archive")


def _v1_options(p):
    p.add_argument("--samplepack", metavar="TOOL", help="samplepack's command-line tool, for the sample engine's packs (default: $PERFCONV_SAMPLEPACK, or "
                   "samplepack on the PATH)")
    p.add_argument("--pcm-verify", action="store_true", help="check every waveform written with samplepack waveform check and show")


def _packs(args):
    tool = args.samplepack or os.environ.get("PERFCONV_SAMPLEPACK") or shutil.which("samplepack")
    if not tool:
        raise SystemExit("the sample engine needs samplepack's tool (--samplepack, $PERFCONV_SAMPLEPACK or the PATH)")
    return pcm.Packs(tool, args.package_cache, args.pcm_verify)


def _pcm_tool(args):
    tool = pcm.find_tool(args.pcm_coverage)
    if not tool:
        raise SystemExit("convert and pcm-coverage need Oscairn Sampler's pcbench (--pcm-coverage, $PERFCONV_PCBENCH or the PATH)")
    return pcm.Coverage(tool)


PLATFORMS = ("linux-arm64", "linux-x86_64", "macos-arm64", "macos-x86_64", "windows-x86_64")
DEVICES = {"fantom-07": "linux-arm64"}  # device profile -> its platform


def platforms(devices):
    """The platforms --device names, in order and once each (a device profile as its platform); without --device, this
    machine's platform, which must have an Oscairn name."""
    if not devices:
        here = oscairn._platform()
        if here not in PLATFORMS:
            raise SystemExit(f"this machine's platform ({here}) has no Oscairn name ({', '.join(PLATFORMS)}); "
                             "name the platforms the library is for with --device")
        return [here]
    out = []
    for d in devices:
        p = DEVICES.get(d, d)
        if p not in PLATFORMS:
            raise SystemExit(f"--device {d!r} is neither a platform ({', '.join(PLATFORMS)}) nor a device profile ({', '.join(DEVICES)})")
        if p not in out:
            out.append(p)
    return out


class OscairnTarget(Target):
    name = "oscairn"

    def add_flags(self, parser):
        add_flags(parser)

    def check(self, args, ap):
        if args.no_carry and not args.pack_published:
            ap.error("--no-carry goes with --pack-published")
        if args.pin_newest and (args.plugin_dir or args.pack_plugins):
            ap.error("--pin-newest goes with published plugins, not local builds")
        if (args.plugin_dir or args.pack_plugins) and (args.published or args.pack_published):
            ap.error("--plugin-dir and --pack-plugins (local builds, for testing) go with neither --published nor --pack-published")
        if args.device and (args.plugin_dir or args.pack_plugins):
            ap.error("--device goes with published plugins, not local builds")

    def options(self, args):
        """The conversion's keyword arguments; the engines' coverage tools are found here (a missing one stops the run)."""
        va_tool = va.find_tool(args.va_coverage)
        if not va_tool:
            raise SystemExit("convert needs Oscairn VA's vcbench (--va-coverage, $PERFCONV_VCBENCH or the PATH)")
        sample_coverage, packs = _pcm_tool(args), _packs(args)
        fm_tool = fm2.find_tool(args.fm2_coverage)
        if not fm_tool:
            raise SystemExit("convert needs Oscairn FM's fmbench (--fm2-coverage, $PERFCONV_FMBENCH or the PATH)")
        return dict(with_effects=not args.no_effects, va_coverage=va.Coverage(va_tool), pcm_coverage=sample_coverage, pcm_packs=packs,
                    fm2_coverage=fm2.Coverage(fm_tool), key_assign=args.key_assign, drawbar_organ=args.drawbar_organ)

    def plugins(self, args):
        """The run's plugins: published releases (the default) or, for testing, local builds."""
        if args.plugin_dir or args.pack_plugins:
            print(LOCAL_WARNING, file=sys.stderr)
            found = find_plugins(args.plugin_dir)
            versions, contexts, outputs, params = plugin_versions(found, args.plugin_version)
            return plugin_catalog.Plugins(found, versions, packed=args.pack_plugins, contexts=contexts, outputs=outputs, params=params)
        return published.Plugins(published.Repository(args.repository, args.repository_key, args.package_cache),
                                 pins(args.plugin_version), no_carry=args.no_carry, newest=args.pin_newest,
                                 devices=platforms(args.device))


register(OscairnTarget())
