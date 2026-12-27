#!/usr/bin/env python3
"""Copies the controller box curves measured on the reference (preset bank 0) from the sample engine
(org.oscairn.sampler) into perfconv/box_curves.json.

The table is the engine's crates/sample-voice/src/curves.rs: one row a curve, `Curve { kind, p1, p2, y: [128 values] }`, the curve's
value (0-1024, negative for the falling types) at the mod wheel's 128 values. The linear curve (type 0, parameter 5) is
not in it. Run against a checkout or export of the engine and name the commit it is:

    tools/import_box_curves.py path/to/sampler COMMIT PLUGIN_VERSION
"""
import hashlib
import json
import os
import re
import sys

root, commit, version = sys.argv[1:4]
data = open(os.path.join(root, "crates", "sample-voice", "src", "curves.rs"), "rb").read()
rows = [[int(m.group(1)), int(m.group(2)), int(m.group(3)), [int(v) for v in m.group(4).split(b",")]]
        for m in re.finditer(rb"^\s*Curve \{ kind: (\d+), p1: (\d+), p2: (\d+), y: \[([-\d, ]+)\] \},?[ \t]*$", data, re.M)]
assert rows and all(len(r[3]) == 128 for r in rows), "unexpected curves.rs layout"
head = {"source": "oscairn/sampler crates/sample-voice/src/curves.rs (AGPL-3.0-or-later)", "commit": commit, "plugin": version,
        "sha256": hashlib.sha256(data).hexdigest()}
dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "perfconv", "sources", "yamaha", "box_curves.json")
with open(dest, "w") as f:
    f.write(json.dumps(head)[:-1] + ', "curves": [\n' + ",\n".join(json.dumps(r) for r in rows) + "\n]}\n")
print(len(rows), "curves")
