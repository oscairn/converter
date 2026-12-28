"""Sources: one package per maker family, behind the small interface `Source` that the command line dispatches on.

A source is a reader (what its content selectors and reference material are, and how one file becomes the
shared intermediate that `performance.convert` produces), its flags and its documentation text. The shared
output side (Oscairn documents, packaging, signing, reports) and the target engines (perfconv/targets) know
nothing of a particular source. To add one: subclass `Source`, `register` an instance, add its entry to
`perfconv/sources.json`, and write its page with tools/source_docs.py (tests/test_sources.py fails when a
page or registry entry and the code disagree).
"""
import json
import os


class Source:
    name = ""               # the value of --from
    aliases = ()            # other --from values for the same reader
    status = ""             # shown by `perfconv sources`
    summary = ""            # one line
    content = {}            # selector -> what it is
    default_content = ""    # used when --content is not given
    converts = ""           # docs: what it converts
    loses = ""              # docs: what it loses
    reference = ""          # docs: the reference material it takes, in words
    needs_target_tools = True  # whether convert requires external target coverage/packing tools

    def add_flags(self, parser):
        """Adds this source's own flags to the convert parser."""

    def prepare(self, args, out, staging, targets):
        """Returns a `Prepared`: the files to convert (args.content, the default selectors applied), read in place."""
        raise NotImplementedError


class Prepared:
    """What a source hands the shared side for one run: `files` (paths, in order), `convert(data, path, plugins,
    options)` giving what `performance.convert` gives, `reference` (a JSON-able record of the reference
    material used, for the report), `warnings`, and `finish(staging, made)` giving ([item groups for the archive],
    [extra reports]) for what the source adds after the files (a setlist); `close()` releases temporary files."""
    files = ()
    reference = None
    warnings = ()

    def convert(self, data, path, plugins, options):
        raise NotImplementedError

    def finish(self, staging, made):
        return [], []

    def close(self):
        pass


REGISTRY = {}
SOURCES_JSON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sources.json")


def catalog():
    """The machine-readable source registry (perfconv/sources.json)."""
    with open(SOURCES_JSON) as f:
        return json.load(f)["sources"]


def register(source):
    for n in (source.name, *source.aliases):
        REGISTRY[n] = source
    return source


def get(name):
    try:
        return REGISTRY[name]
    except KeyError:
        raise SystemExit(f"performance-converter: unknown source {name!r} (perfconv sources lists them)") from None


def listing():
    """Every source in perfconv/sources.json (plus any runtime-registered sources) with its status and summary."""
    rows = {}
    for entry in catalog():
        cmd = entry.get("command", "")
        via = f" [{cmd}]" if cmd and not cmd.startswith("perfconv convert --from ") else ""
        rows[entry["id"]] = f"{entry['id']:<22}{entry['status']:<12}{entry['summary']}{via}"
        for alias in entry.get("aliases", ()):
            rows[alias] = f"{alias:<22}{entry['status']:<12}{entry['summary']} (same reader as {entry['id']})"
    for n, src in REGISTRY.items():
        if n not in rows:
            suffix = f" (same reader as {src.name})" if n != src.name else ""
            rows[n] = f"{n:<22}{src.status:<12}{src.summary}{suffix}"
    return "\n".join(rows[k] for k in sorted(rows))


from . import clonewheel, exs24, grandorgue, hammond, hauptwerk, korg, piano, roland, roland_sysex, sampler_open, stagekeys, yamaha  # noqa: E402,F401  (registers the built-in sources)
