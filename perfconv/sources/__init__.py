"""Sources: one module per maker family, behind the small interface `Source` that the command line dispatches on.

A source is a reader (what its content selectors and reference material are, and how one file becomes the
shared intermediate that `performance.convert` produces), its flags and its documentation text. The shared
output side (Oscairn documents, packaging, signing, reports) and the target engines (perfconv/targets) know
nothing of a particular source. To add one: subclass `Source`, `register` an instance, and write its page
with tools/source_docs.py (tests/test_sources.py fails when a page and the code disagree).
"""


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

    def add_flags(self, parser):
        """Adds this source's own flags to the convert parser."""

    def prepare(self, args, out, staging, targets):
        """Returns a `Prepared`: the files to convert (args.content, the default selectors applied), read in place."""
        raise NotImplementedError


class Prepared:
    """What a source hands the shared side for one run: `files` (paths, in order), `convert(data, path, sfz_dir,
    plugins, options)` giving what `performance.convert` gives, `reference` (a JSON-able record of the reference
    material used, for the report), `warnings`, and `finish(staging, made)` giving ([item groups for the archive],
    [extra reports]) for what the source adds after the files (a setlist); `close()` releases temporary files."""
    files = ()
    reference = None
    warnings = ()

    def convert(self, data, path, sfz_dir, plugins, options):
        raise NotImplementedError

    def finish(self, staging, made):
        return [], []

    def close(self):
        pass


REGISTRY = {}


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
    """Every --from value with its status and summary, one line each."""
    return "\n".join(f"{n:<22}{REGISTRY[n].status:<12}{REGISTRY[n].summary}" + (f" (same reader as {REGISTRY[n].name})" if n != REGISTRY[n].name else "")
                     for n in sorted(REGISTRY))


from . import yamaha  # noqa: E402,F401  (registers the built-in sources)
