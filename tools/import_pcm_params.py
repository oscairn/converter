#!/usr/bin/env python3
"""Copies the parameter lists of the sample engine (org.oscairn.sampler) into perfconv/pcm_params.json.

The lists are the engine's core/params.inc (element parameters) and core/partparams.inc (part parameters):
X(enum, "id", min, max, default). The converter needs the ids (the sound's text form names parameters by them),
their order (the blob indexes element parameters by their place and stores every part parameter in order), the
ranges and the defaults. Run against a checkout or export of the engine and name the commit it is:

    tools/import_pcm_params.py path/to/pcm COMMIT PLUGIN_VERSION

tests/test_pcm.py fails when the file no longer matches the engine's lists (PCM_SOURCE=path/to/pcm).
"""
import hashlib
import json
import os
import re
import sys

root, commit, version = sys.argv[1:4]
head = {"source": "oscairn/sampler core/params.inc, core/partparams.inc (AGPL-3.0-or-later)", "commit": commit, "plugin": version}
lists = {}
for key, name in (("element", "params.inc"), ("part", "partparams.inc")):
    data = open(os.path.join(root, "core", name), "rb").read()
    lists[key] = [[m.group(1).decode(), int(m.group(2)), int(m.group(3)), int(m.group(4))]
                  for m in re.finditer(rb'^X\(\w+, "([^"]*)", (-?\d+), (-?\d+), (-?\d+)\)[ \t]*(?://.*)?$', data, re.M)]
    head[key + "_sha256"] = hashlib.sha256(data).hexdigest()
dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "perfconv", "pcm_params.json")
with open(dest, "w") as f:
    f.write(json.dumps(head)[:-1] + "".join(f', "{k}": [\n' + ",\n".join(json.dumps(r) for r in rows) + "\n]" for k, rows in lists.items())
            + "}\n")
