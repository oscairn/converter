#!/usr/bin/env python3
"""Writes docs/supported-sources.md and docs/sources/<source>.md from perfconv/sources.json and the code.

    python3 tools/source_docs.py

tests/test_sources.py fails when any generated page differs from what this would write.
"""
import argparse
import os
import sys

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, root)
sys.dont_write_bytecode = True

from perfconv import cli, sourcedocs, sources  # noqa: E402


def subparsers_of(parser):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    return {}


def main():
    catalog = sources.catalog()
    master_path = os.path.join(root, "docs", "supported-sources.md")
    with open(master_path, "w") as f:
        f.write(sourcedocs.render_supported_sources(catalog))
    print("docs/supported-sources.md")

    ap, _ = cli.build_parser(sources.get(cli.DEFAULT_SOURCE))
    subs = subparsers_of(ap)
    for entry in catalog:
        if entry["status"] == "planned":
            continue
        sid = entry["id"]
        if sid in sources.REGISTRY:
            source = sources.REGISTRY[sid]
            page = sourcedocs.render(source, cli.build_parser(source)[1], entry=entry)
        else:
            subcmd = entry["command"].split()[1]
            page = sourcedocs.render_catalog_source(entry, subs[subcmd])
        out_path = os.path.join(root, "docs", "sources", sid + ".md")
        with open(out_path, "w") as f:
            f.write(page)
        print(f"docs/sources/{sid}.md")


if __name__ == "__main__":
    main()
