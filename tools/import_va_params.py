#!/usr/bin/env python3
"""Copies the parameter list of Oscairn VA into perfconv/va_params.json.

The list is the engine's core/params.inc: X(id, "name", min, max, default) for every raw parameter of the
reference analog model. The converter needs the ids (the patch text names parameters by them), the ranges and
the defaults (the text names only values away from the default, as the engine writes it). Run against a
checkout or export of the engine and name the commit it is:

    tools/import_va_params.py path/to/va COMMIT PLUGIN_VERSION

tests/test_va.py fails when the file no longer matches the engine's params.inc (VA_SOURCE=path/to/va).
"""
import hashlib
import json
import os
import re
import sys

root, commit, version = sys.argv[1:4]
data = open(os.path.join(root, "core", "params.inc"), "rb").read()
rows = [[m.group(1), m.group(2), int(m.group(3)), int(m.group(4)), int(m.group(5))]
        for m in re.finditer(rb'^X\((\w+), "([^"]*)", (-?\d+), (-?\d+), (-?\d+)\)$', data, re.M)]
rows = [[r[0].decode(), r[1].decode(), *r[2:]] for r in rows]
dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "perfconv", "va_params.json")
head = {"source": "oscairn/va core/params.inc (AGPL-3.0-or-later)", "commit": commit, "plugin": version,
        "params_sha256": hashlib.sha256(data).hexdigest()}
with open(dest, "w") as f:
    f.write(json.dumps(head)[:-1] + ', "params": [\n' + ",\n".join(json.dumps(r) for r in rows) + "\n]}\n")
