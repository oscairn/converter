"""Yamaha MONTAGE M / MODX M (the same format: --from yamaha-montage-m, yamaha-modx-m): .pfm performances read from the
instrument's own Expanded Softsynth Plugin (ESP), its user folders and given files. The reader is perfconv/pfm.py, the mapping
perfconv/performance.py; this module is the source's flags, its content selectors and its reference material (the ESP)."""
import glob
import hashlib
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile

from .. import Prepared, Source, register
from ... import report

COMPONENT = "/Library/Audio/Plug-Ins/Components/Expanded Softsynth Plugin for MONTAGE M.component"
CONTENTS = "Contents/Resources/contents"
FACTORY = COMPONENT + "/" + CONTENTS + "/performance"
USER = "/Library/Yamaha/Expanded Softsynth Plugin for MONTAGE M/contents/current/performance"
USER_CONTENT_DEFAULT = "/Library/Yamaha/Expanded Softsynth Plugin for MONTAGE M/contents/current"


def add_flags(c):
    c.add_argument("--esp", metavar="PATH",
                   help="the Expanded Softsynth Plugin, read in place and never copied: its .component bundle, a folder holding one, or "
                        "its installer package (.pkg, unpacked to a temporary folder with pkgutil). It is where the factory performances "
                        "(--content preset), the factory arpeggios and --liveset-factory come from. Default: the installed ESP, if found")
    c.add_argument("--waves", help="preset wave provider: a folder with one SFZ per waveform (see perfconv/waves.py)")
    c.add_argument("--user-waves", help="user wave provider, the same layout")
    c.add_argument("--wave-index", action="append", default=[], help="a wave index JSON (any Wave Select, libraries included)")
    c.add_argument("--user-content", nargs="?", const=USER_CONTENT_DEFAULT, metavar="DIR",
                   help="read user and library waveforms from the instrument plugin's content folder "
                        "(default folder if none given) into DIR/userwaves")
    c.add_argument("--factory-arps", metavar="DIR",
                   help="the instrument plugin's factory arpeggio folder (default: the ESP's)")
    c.add_argument("--user-arps", metavar="DIR",
                   help="its user and library arpeggio folder (default: where it keeps them)")
    c.add_argument("--no-arps", action="store_true", help="leave arpeggios out (reported)")
    c.add_argument("--arp-only-when-on", action="store_true",
                   help="leave the arpeggiator out of a part whose arpeggio cannot sound as stored (its Part Arp Switch or the "
                        "Common master switch off in the performance and in every scene); reported per part")
    c.add_argument("--liveset", action="append", default=[], metavar="FILE",
                   help="also write this Live Set (a liveset/BBPPPP-LiveSet.lst file) as a setlist; every Performance "
                        "its slots point at is converted and included, as a dependency if it is not among the inputs "
                        "(a slot that cannot be found becomes a placeholder). Repeatable")
    c.add_argument("--liveset-performances", metavar="DIR", help="user performance folder for --liveset (default: where the plugin keeps them)")
    c.add_argument("--liveset-factory", metavar="DIR", help="preset performance folder for --liveset (default: the ESP's)")
    c.add_argument("--liveset-include-presets", action="store_true",
                   help="also convert and include the factory presets a Live Set uses (default: those slots become "
                        "placeholders). Factory content: an archive made with this must never be shared")


def _tree_hash(*folders):
    """SHA-256 over the names and SHA-256 of every file under the folders, in order."""
    h = hashlib.sha256()
    for folder in folders:
        for root, dirs, names in os.walk(folder):
            dirs.sort()
            for n in sorted(names):
                path = os.path.join(root, n)
                h.update(os.path.relpath(path, folder).encode() + b"\0" + _file_hash(path).encode() + b"\0")
    return h.hexdigest()


def _file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _expand_pkg(pkg, dest):
    """Unpacks an installer package into dest (macOS pkgutil); the package itself is only read."""
    subprocess.run(["pkgutil", "--expand-full", pkg, os.path.join(dest, "pkg")], check=True, capture_output=True)
    return os.path.join(dest, "pkg")


class Esp:
    """The Expanded Softsynth Plugin as reference material: where its factory performances and arpeggios are, and what it is
    (product, version, SHA-256) for the report. `path` is what the user named (None: the installed one)."""

    def __init__(self, path=None):
        self.path, self.tmp, self.package_hash = path, None, None
        if path is None:
            self.contents = os.path.join(COMPONENT, CONTENTS)
            self.root = COMPONENT
            return
        path = os.path.abspath(os.path.expanduser(path))
        if os.path.isfile(path) and path.endswith(".pkg"):
            self.package_hash = _file_hash(path)
            self.tmp = tempfile.mkdtemp(prefix="perfconv-esp-")
            path = _expand_pkg(path, self.tmp)
        elif not os.path.isdir(path):
            raise SystemExit(f"--esp: no such folder or installer package: {path}")
        self.root = self._bundle(path)
        if not self.root:
            self.close()
            raise SystemExit(f"--esp: no ESP found in {path} (a .component bundle holding {CONTENTS}/performance; the ESP installer "
                             "package or the installed ESP, from Yamaha's MONTAGE M / MODX M software)")
        self.contents = os.path.join(self.root, CONTENTS)

    @staticmethod
    def _bundle(path):
        if os.path.isdir(os.path.join(path, CONTENTS, "performance")):
            return path
        found = sorted(glob.glob(os.path.join(path, "**", "*.component"), recursive=True))
        return next((f for f in found if os.path.isdir(os.path.join(f, CONTENTS, "performance"))), None)

    @property
    def performance(self):
        return os.path.join(self.contents, "performance")

    @property
    def arpeggio(self):
        return os.path.join(self.contents, "arpeggio")

    def record(self):
        """What the report says of it: a product, its version and SHA-256 (of the installer package when that was given, else of the
        performance and arpeggio files read)."""
        info = {}
        plist = os.path.join(self.root, "Contents", "Info.plist")
        if os.path.exists(plist):
            with open(plist, "rb") as f:
                info = plistlib.load(f)
        have = os.path.isdir(self.performance)
        return {"flag": "--esp", "product": "Yamaha Expanded Softsynth Plugin (MONTAGE M / MODX M)",
                "version": info.get("CFBundleShortVersionString") or info.get("CFBundleVersion"),
                "path": self.path if self.path is not None else self.root,
                "sha256": self.package_hash or (_tree_hash(*[d for d in (self.performance, self.arpeggio) if os.path.isdir(d)]) if have else None),
                "sha256_of": "the installer package" if self.package_hash else "the performance and arpeggio files, by name and SHA-256"}

    def close(self):
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)
            self.tmp = None


LIBRARIES = (".y2l", ".y2u", ".x8l", ".x8u")


def resolve(selectors, esp=None):
    """The .pfm files for --content selectors, in order: all (preset then user), user, preset (factory is the same), a .pfm file, or a
    folder of them. A file several selectors name is given once, where it comes first."""
    factory = (esp or Esp()).performance
    files = []
    for a in selectors:
        for sel in (["preset", "user"] if a == "all" else [a]):
            path = {"factory": factory, "preset": factory, "user": USER}.get(sel, sel)
            if os.path.isdir(path):
                files += sorted(glob.glob(os.path.join(path, "*.pfm")))
            elif os.path.isfile(path):
                if path.lower().endswith(LIBRARIES):
                    raise SystemExit(f"--content {path}: library and user files (.Y2L, .Y2U, .X8L, .X8U) are not read yet; "
                                     "give .pfm files or folders of them")
                files.append(path)
            elif sel == "favorites":
                raise SystemExit("--content favorites is not supported yet")
            elif sel in ("preset", "factory"):
                raise SystemExit(f"--esp is required for --content {sel}: the Expanded Softsynth Plugin was not found at {factory} "
                                 "(pass --esp PATH to the ESP .component bundle, a folder holding one, or its .pkg installer "
                                 "from Yamaha's MONTAGE M / MODX M software)")
            else:
                raise SystemExit(f"no such file or folder: {path}")
    first = {}
    for f in files:
        first.setdefault(os.path.abspath(f), f)
    return list(first.values())


class YamahaPrepared(Prepared):
    def __init__(self, args, out, staging, esp, files):
        from . import arp, userwaves
        from .waves import Waves
        self.esp, self.args, self.files = esp, args, files
        self.reference = [esp.record()] if esp.path is not None else None
        indexes = list(args.wave_index)
        if args.user_content:
            index, skipped = userwaves.extract(args.user_content, os.path.join(out, "userwaves"))
            indexes.append(index)
            if skipped:
                print(f"user waveforms: {len(skipped)} compressed keybanks left out (they need a decoder)", file=sys.stderr)
        self.waves = Waves(args.waves, args.user_waves, indexes)
        self.arps = None if args.no_arps else arp.Library(args.factory_arps or esp.arpeggio, args.user_arps or arp.USER)

    def convert(self, data, path, plugins, options):
        from . import performance
        return performance.convert(data, path, self.waves, plugins, self.arps, arp_only_when_on=self.args.arp_only_when_on, **options)

    def finish(self, staging, made):
        from . import setlist
        items, slots = [], []
        if self.lives:  # setlists an earlier run left in the same --out
            shutil.rmtree(os.path.join(staging, "Setlists"), ignore_errors=True)
        for ls, source in self.lives:
            doc, rep = setlist.build(ls, made, self.have, self.args.liveset_include_presets, source)
            items.append(setlist.write(staging, doc))
            slots.append({"setlist": doc["info"]["name"], "slots": rep})
        return items, slots

    def close(self):
        self.esp.close()


class YamahaMontageM(Source):
    name = "yamaha-montage-m"
    aliases = ("yamaha-modx-m",)  # the MODX M uses the MONTAGE M's format: one reader
    status = "supported"
    summary = "Yamaha MONTAGE M / MODX M performances (.pfm), with their Live Sets"
    content = {"all": "the factory presets, then your own", "user": "your own performances, in the ESP's user folder (the default)",
               "preset": "the factory presets, from the ESP (`factory` also works)",
               "PATH": "a .pfm file, or a folder of them (repeatable)"}
    default_content = "user"
    reference = ("`--esp PATH`: the Expanded Softsynth Plugin, read in place and never copied or stored in the output. The report names "
                 "its product, version (from its Info.plist) and SHA-256. Optional: the installed ESP is used when it is not given.")
    converts = ("FM-X, AN-X, AWM2 and drum Parts, their arpeggios, motion sequences, effects, controllers, scenes and Live Sets, to the engines "
                "of the Oscairn target. A source file that cannot be read is reported and skipped.")
    loses = ("What an engine does not cover is listed per Part in the report "
             "(report.json: dropped, approximated, to do). Library and user files (.Y2L, .Y2U, .X8L, .X8U) and favorites are not read yet.")

    def add_flags(self, parser):
        add_flags(parser)

    def prepare(self, args, out, staging, targets):
        from . import liveset
        esp = Esp(args.esp)
        try:
            selectors = list(args.content) or [self.default_content]
            files = resolve(selectors, esp)[:args.limit]
            lives = []  # (resolved Live Set, source file)
            for path in args.liveset:
                with open(path, "rb") as f:
                    lives.append((liveset.resolve(liveset.parse(f.read()), args.liveset_performances or USER,
                                                  args.liveset_factory or esp.performance),
                                  os.path.basename(path)))
            have = {os.path.abspath(f) for f in files}  # the inputs; the rest of `known` are dependencies
            known = set(have)
            for ls, _ in lives:  # a setlist's references are dependencies: converted even when not among the inputs
                for page in ls["pages"]:
                    for s in page["slots"]:
                        ref = s.get("performance")
                        if ref and ref["file"] and (ref["bank"] == "user" or args.liveset_include_presets) \
                                and os.path.abspath(ref["file"]) not in known:
                            known.add(os.path.abspath(ref["file"]))
                            files.append(ref["file"])
            os.makedirs(out, exist_ok=True)
            for top in ("Performances", "Sounds"):
                os.makedirs(os.path.join(staging, top), exist_ok=True)
            p = YamahaPrepared(args, out, staging, esp, files)
        except BaseException:
            esp.close()
            raise
        p.lives, p.have = lives, have
        return p


register(YamahaMontageM())
