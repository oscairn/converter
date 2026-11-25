#!/usr/bin/env python3
"""Copies the parameters of the Oscairn effects plugins into perfconv/effect_params.json.

Read from a build of the effects (its CLAP params extension, in this process: it runs the build's code), for each plugin
every parameter's ID, name, range and whether it is stepped. The converter needs them for the controller boxes on an
insertion's parameters: a target's start and end are fractions of the parameter's range, its base the stored value's.
Run against the published build and name its version:

    tools/import_effect_params.py path/to/oscairn-effects.clap VERSION
"""
import ctypes
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from perfconv import clapinfo as ci  # noqa: E402

STEPPED = 1  # CLAP_PARAM_IS_STEPPED


class _ParamInfo(ctypes.Structure):  # clap_param_info_t
    _fields_ = [("id", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("cookie", ctypes.c_void_p),
                ("name", ctypes.c_char * 256), ("module", ctypes.c_char * 1024),
                ("min", ctypes.c_double), ("max", ctypes.c_double), ("default", ctypes.c_double)]


_GET_INFO = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_ParamInfo))


def params(factory, plugin_id):
    funcs = ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p))
    plugin = ci._CREATE(funcs[2])(factory, ctypes.addressof(ci._HOST), plugin_id)
    pf = ctypes.cast(plugin, ctypes.POINTER(ctypes.c_void_p))
    try:
        assert ci._PLUGIN_CALL(pf[2])(plugin), "init failed"
        ext = ctypes.cast(ci._PLUGIN_EXT(pf[10])(plugin, b"clap.params"), ctypes.POINTER(ctypes.c_void_p))
        out = []
        for i in range(ci._COUNT(ext[0])(plugin)):
            p = _ParamInfo()
            assert _GET_INFO(ext[1])(plugin, i, ctypes.byref(p))
            out.append([p.id, p.module.decode(), p.name.decode(), p.min, p.max, bool(p.flags & STEPPED)])
        return out
    finally:
        ci._HOST_CALL(pf[3])(plugin)


build, version = sys.argv[1:3]
binary = ci._binary(build)
lib = ctypes.CDLL(binary, mode=ctypes.RTLD_LOCAL)
entry = ci._Entry.in_dll(lib, "clap_entry")
assert entry.init(os.path.abspath(build).encode())
try:
    factory = entry.get_factory(b"clap.plugin-factory")
    get = ci._GET(ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p))[1])
    ids = [get(factory, i).contents.id for i in range(ci._COUNT(ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p))[0])(factory))]
    rows = {i.decode(): params(factory, i) for i in ids}
finally:
    entry.deinit()
dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "perfconv", "effect_params.json")
head = {"source": "oscairn-effects (the CLAP params extension: id, module, name, min, max, stepped)", "version": version,
        "sha256": hashlib.sha256(open(binary, "rb").read()).hexdigest()}
with open(dest, "w") as f:
    f.write(json.dumps(head)[:-1] + ', "plugins": {\n' +
            ",\n".join(f"{json.dumps(k)}: [\n" + ",\n".join(json.dumps(r) for r in v) + "]" for k, v in rows.items()) + "\n}}\n")
