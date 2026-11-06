"""The plugin IDs and versions a CLAP build declares, read from its plugin factory.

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
    """{plugin ID: version} in this process (it runs the build's code)."""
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
                out[d.contents.id.decode()] = (d.contents.version_ or b"").decode()
        return out
    finally:
        entry.deinit()


def descriptors(build, timeout=20):
    """{plugin ID: version} a build declares, read in a child process; None if it cannot be loaded
    here (another platform's build, a crash, a hang). The reason goes to stderr."""
    try:
        r = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), build], capture_output=True,
                           text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        print(f"{build}: reading its descriptors timed out", file=sys.stderr)
        return None
    if r.returncode:
        print(f"{build}: cannot read its descriptors: {r.stderr.strip().splitlines()[-1:] or r.returncode}", file=sys.stderr)
        return None
    return json.loads(r.stdout.strip().splitlines()[-1])


if __name__ == "__main__":
    json.dump(read(sys.argv[1]), sys.stdout)
    print()
