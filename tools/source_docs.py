#!/usr/bin/env python3
"""Writes docs/sources/<source>.md for every source from the code (perfconv/sourcedocs.py).

    tools/source_docs.py

tests/test_sources.py fails when a page differs from what this would write.
"""
import os
import sys

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, root)
sys.dont_write_bytecode = True

from perfconv import cli, sourcedocs, sources  # noqa: E402

for source in {s.name: s for s in sources.REGISTRY.values()}.values():
    page = sourcedocs.render(source, cli.build_parser(source)[1])
    with open(os.path.join(root, "docs", "sources", source.name + ".md"), "w") as f:
        f.write(page)
    print(f"docs/sources/{source.name}.md")
