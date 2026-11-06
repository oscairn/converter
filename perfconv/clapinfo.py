"""The plugin IDs and versions a CLAP build declares, read from its plugin factory, and whether each
plugin hosts its own sound contexts (Oscairn's oscairn.sound-contexts/draft-5 with a capacity).

Loading a build runs its code, so `descriptors` does it in a child process with a timeout and
its output captured; `python3 perfconv/clapinfo.py BUILD` prints them as JSON.
"""
import ctypes
import json
import os
import subprocess
import sys


class _Version(ctypes.Structure):
    _fields_ = [("major", ctypes.c_uint32), ("minor", ctypes.c_uint32), ("revision", ctypes.c_uint32)]


class _Entry(ctypes.Structure):
    _fields_ = [("version", _Version), ("init", ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_char_p)),
                ("deinit", ctypes.CFUNCTYPE(None)), ("get_factory", ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_char_p))]


class _Descriptor(ctypes.Structure):
    _fields_ = [("version", _Version)] + [(k, ctypes.c_char_p) for k in (
        "id", "name", "vendor", "url", "manual_url", "support_url", "version_", "description")]


_COUNT = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
_GET = ctypes.CFUNCTYPE(ctypes.POINTER(_Descriptor), ctypes.c_void_p, ctypes.c_uint32)
_CREATE = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)
_HOST_EXT = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)
_HOST_CALL = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
_PLUGIN_CALL = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p)
_PLUGIN_EXT = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)
_CAPACITY = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
SOUND_CONTEXTS = b"oscairn.sound-contexts/draft-5"


class _Host(ctypes.Structure):  # clap_host_t: offers no extensions, ignores requests
    _fields_ = [("version", _Version), ("host_data", ctypes.c_void_p)] + \
        [(k, ctypes.c_char_p) for k in ("name", "vendor", "url", "version_")] + \
        [("get_extension", _HOST_EXT)] + [(k, _HOST_CALL) for k in ("request_restart", "request_process", "request_callback")]


_host_ext, _host_call = _HOST_EXT(lambda h, i: None), _HOST_CALL(lambda h: None)
_HOST = _Host(_Version(1, 2, 0), None, b"performance-converter", b"", b"", b"0", _host_ext, _host_call, _host_call, _host_call)


def _contexts(factory, plugin_id):
    """Whether the plugin offers oscairn.sound-contexts/draft-5 with a capacity, as Oscairn reads it."""
    funcs = ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p))
    if not funcs[2]:
        return False
    plugin = _CREATE(funcs[2])(factory, ctypes.addressof(_HOST), plugin_id)
    if not plugin:
        return False
    # clap_plugin_t: desc, plugin_data, init, destroy, ..., get_extension (10)
    pf = ctypes.cast(plugin, ctypes.POINTER(ctypes.c_void_p))
    try:
        if not _PLUGIN_CALL(pf[2])(plugin):
            return False
        ext = _PLUGIN_EXT(pf[10])(plugin, SOUND_CONTEXTS)
        return bool(ext) and _CAPACITY(ctypes.cast(ext, ctypes.POINTER(ctypes.c_void_p))[0])(plugin) > 0
    finally:
        _HOST_CALL(pf[3])(plugin)


def _binary(build):
    """The loadable file of a build: itself, or a macOS bundle's executable."""
    if os.path.isdir(build):
        macos = os.path.join(build, "Contents", "MacOS")
        names = sorted(os.listdir(macos)) if os.path.isdir(macos) else []
        if not names:
            raise ValueError(f"{build}: no executable in the bundle")
        return os.path.join(macos, names[0])
    return build


def read(build):
    """{plugin ID: {"version", "contexts"}} in this process (it runs the build's code)."""
    lib = ctypes.CDLL(_binary(build), mode=ctypes.RTLD_LOCAL)
    entry = _Entry.in_dll(lib, "clap_entry")
    if not entry.init(os.path.abspath(build).encode()):
        raise ValueError(f"{build}: clap_entry.init failed")
    try:
        factory = entry.get_factory(b"clap.plugin-factory")
        if not factory:
            raise ValueError(f"{build}: no plugin factory")
        funcs = ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p))
        count, get = _COUNT(funcs[0]), _GET(funcs[1])
        out = {}
        for i in range(count(factory)):
            d = get(factory, i)
            if d:
                out[d.contents.id.decode()] = {"version": (d.contents.version_ or b"").decode(),
                                               "contexts": _contexts(factory, d.contents.id)}
        return out
    finally:
        entry.deinit()


MEMORY_LIMIT = 4 << 30  # the child's address space, in bytes


def _limit():
    """Caps the child's address space where the system enforces it (Linux; macOS refuses RLIMIT_AS)."""
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
    except (ImportError, ValueError, OSError):
        pass


def descriptors(build, timeout=20):
    """{plugin ID: {"version", "contexts"}} a build declares, read in a child process; None if it cannot be loaded
    here (another platform's build, a crash, a hang). The reason goes to stderr."""
    try:
        r = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), build], capture_output=True,
                           text=True, timeout=timeout, preexec_fn=_limit if os.name == "posix" else None)
    except subprocess.TimeoutExpired:
        print(f"{build}: reading its descriptors timed out", file=sys.stderr)
        return None
    try:
        if not r.returncode:
            return json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        pass  # the build exited in init, or wrote over the JSON line
    print(f"{build}: cannot read its descriptors: {r.stderr.strip().splitlines()[-1:] or r.returncode}", file=sys.stderr)
    return None


if __name__ == "__main__":
    print()  # the JSON on a line of its own, whatever the build wrote before it
    json.dump(read(sys.argv[1]), sys.stdout)
    print()
