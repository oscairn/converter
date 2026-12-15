"""Targets: the engines and packaging a source converts to, behind the small interface `Target`.

The command line adds a target's flags, and the target turns the parsed flags into what `performance.convert`
and the packaging need. Only the Oscairn target exists; another engine family adds a module here and registers it.
"""


class Target:
    name = ""

    def add_flags(self, parser):
        """Adds this target's flags to the convert parser."""

    def check(self, args, parser):
        """Refuses flag combinations that do not go together (parser.error)."""

    def options(self, args):
        """The keyword arguments of the shared conversion for these flags."""
        raise NotImplementedError


REGISTRY = {}


def register(target):
    REGISTRY[target.name] = target
    return target


def get(name):
    return REGISTRY[name]


from . import oscairn_engines  # noqa: E402,F401
