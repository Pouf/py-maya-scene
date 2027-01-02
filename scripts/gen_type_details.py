"""Generate `src/py_maya_scene/data/type_details.py` from mayapy type details dumps.

    uv run python scripts/gen_type_details.py build/schema/maya2022 build/schema/maya2025

Pass the versions oldest first, each as the path its dumps start with:
`<path>_details.json` (`dump_type_details.py`), `<path>.json`
(`dump_schema.py`), which gives the parent of each type,
`<path>_nodes.jsonl` (`dump_node_creation.py`) and `<path>_settable.jsonl`
(`dump_settable.py`).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

OUT = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "py_maya_scene"
    / "data"
    / "type_details.py"
)
# Attribute types the kind of value of the specs tells
PLAIN_TYPES = frozenset(
    (
        "typed compound bool long short byte char enum float double time "
        "doubleAngle doubleLinear floatAngle floatLinear "
        "double2 double3 double4 float2 float3 long2 long3 short2 short3"
    ).split()
)


def own_names(names: list[str], parent_names: list[str] | None) -> list[str]:
    """The names a type lists that its parent does not, in the type's order."""
    inherited = set(parent_names or ())
    return [name for name in names if name not in inherited]


def details_text(attributes: dict[str, dict[str, Any]]) -> str:
    """The attributes of a type that have a detail the specs do not tell, as
    JSON, each as [type, flags, enum names, soft minimum, soft maximum]."""
    kept = {}
    for short_name in sorted(attributes):
        found = attributes[short_name]
        type_name = found.get("t")
        entry = [
            None if type_name in PLAIN_TYPES else type_name,
            found.get("f", ""),
            found.get("e"),
            found.get("smn"),
            found.get("smx"),
        ]
        if entry != [None, "", None, None, None]:
            while entry[-1] is None:
                entry.pop()
            kept[short_name] = entry
    return json.dumps(kept, separators=(",", ":")) if kept else ""


def mark(
    details: dict[str, dict[str, dict[str, Any]]],
    parents: dict[str, str],
    lines: list[str],
    key: str,
    flag: str,
) -> None:
    """Add a flag to the attributes listed under `key`, on the type that
    declares each. Every node type lists the attributes it inherits, so a
    type says the same of them as its parents."""
    for line in lines:
        entry = json.loads(line)
        for listed in entry.get(key, ()):
            # An attribute under a multi is listed after its multis
            short_name = listed.rpartition(".")[2]
            current: str | None = entry["type"]
            while current is not None and short_name not in details.get(current, {}):
                current = parents.get(current)
            if current is None:
                continue
            found = details[current][short_name]
            if flag not in found.get("f", ""):
                found["f"] = found.get("f", "") + flag


def base_name(name: str) -> str:
    """A name Maya gave, without its path and its number."""
    return re.sub(r"\d+$", "", name.rsplit("|", 1)[-1])


# What a node does when it loses a connection, from whether it is deleted
# with none left on either side, with one left on the same side, and with
# one left on the other side
MODES = {
    (False, False, False): "-",
    (True, False, True): "1",
    (True, True, True): "2",
}


def created_text(entry: dict[str, Any]) -> tuple[str, str] | None:
    """What `createNode` makes of a type, as `<name> <parent> <modes>`, and
    the connections Maya makes along, None for a type that makes no plain
    node. `parent` is the transform a shape gets, `-` for none."""
    plain = entry.get("plain", {})
    nodes = plain.get("nodes")
    node_type = entry["type"]
    if not nodes or nodes[-1][1] != node_type:
        return None
    parent = "-"
    if len(nodes) == 2 and nodes[0][1] == "transform":
        if not nodes[1][0].startswith(nodes[0][0] + "|"):
            return None
        parent = base_name(nodes[0][0])
    elif len(nodes) != 1:
        return None
    modes = ""
    for keys in (
        ("without_in", "two_sources", "source_gone"),
        ("without_out", "two_destinations", "destination_gone"),
    ):
        left = tuple(entry.get(key) for key in keys)
        if any(not isinstance(kept, bool) for kept in left):
            # Not measured, such a node is taken to stay
            modes += "-"
            continue
        modes += MODES.get(tuple(not kept for kept in left), "-")
    made = nodes[-1][0].rsplit("|", 1)[-1]
    wires = []
    for source, destination in plain.get("wires", ()):
        node, _, attribute = destination.partition(".")
        if node != made or "|" in source:
            return None
        wires += [source, attribute]
    return f"{base_name(made)} {parent} {modes}", " ".join(wires)


def versioned(
    by_version: dict[str, dict[str, str]], versions: list[str]
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """The newest version's text of each type, then for each older version
    the types whose text differs."""
    newest = by_version[versions[-1]]
    base = dict(newest)
    changes: dict[str, dict[str, str]] = {}
    for version in versions[:-1]:
        for name, text in by_version[version].items():
            if name not in newest:
                base.setdefault(name, text)
            if base[name] != text:
                changes.setdefault(version, {})[name] = text
    return base, changes


def table(name: str, entries: dict[str, str]) -> list[str]:
    lines = [f"{name}: dict[str, str] = {{"]
    for key in sorted(entries):
        if entries[key]:
            lines.append(f"    {key!r}: {entries[key]!r},")
    return [*lines, "}", ""]


def nested_table(name: str, entries: dict[str, dict[str, str]]) -> list[str]:
    lines = [f"{name}: dict[str, dict[str, str]] = {{"]
    for outer in sorted(entries):
        lines.append(f"    {outer!r}: {{")
        for key in sorted(entries[outer]):
            lines.append(f"        {key!r}: {entries[outer][key]!r},")
        lines.append("    },")
    return [*lines, "}", ""]


def main(paths: list[str]) -> None:
    versions = []
    order_by_version: dict[str, dict[str, str]] = {}
    details_by_version: dict[str, dict[str, str]] = {}
    plugins: dict[str, dict[str, str]] = {}
    created_by_version: dict[str, dict[str, str]] = {}
    wires_by_version: dict[str, dict[str, str]] = {}
    for path in paths:
        dump = json.loads(Path(f"{path}_details.json").read_text(encoding="ascii"))
        schema = json.loads(Path(f"{path}.json").read_text(encoding="ascii"))
        version = dump["maya"].split()[0]
        versions.append(version)
        types = dump["types"]
        # The nearest parent type with a class, a few abstract ones have none
        parents = {}
        for name, info in schema["types"].items():
            for parent in reversed(info["inherited"]):
                if parent in types:
                    parents[name] = parent
                    break
        order = {}
        for name, names in types.items():
            listed = own_names(names, types.get(parents.get(name, "")))
            order[name] = " ".join(listed)
        order_by_version[version] = order
        settable = Path(f"{path}_settable.jsonl")
        if settable.exists():
            lines = settable.read_text(encoding="ascii").splitlines()
            mark(dump["details"], parents, lines, "unsettable", "n")
            mark(dump["details"], parents, lines, "arrays", "a")
        details = {}
        for name, attributes in dump["details"].items():
            details[name] = details_text(attributes)
        details_by_version[version] = details
        created = {}
        wires = {}
        lines = Path(f"{path}_nodes.jsonl").read_text(encoding="ascii").splitlines()
        for line in lines:
            found = created_text(json.loads(line))
            if found is not None:
                created[json.loads(line)["type"]], wired = found
                wires[json.loads(line)["type"]] = wired
        created_by_version[version] = created
        wires_by_version[version] = wires
        for plugin, changed in dump["plugins"].items():
            added = plugins.setdefault(plugin, {})
            for name, names in changed.items():
                # A type also lists what the plugin adds to its parent
                listed = own_names(names, changed.get(parents.get(name, "")))
                if listed:
                    added[name] = " ".join(listed)

    order, order_changes = versioned(order_by_version, versions)
    details, details_changes = versioned(details_by_version, versions)
    created, created_changes = versioned(created_by_version, versions)
    for version in versions[:-1]:
        # Types the older version lacks
        for name in set(created) - set(created_by_version[version]):
            created_changes.setdefault(version, {})[name] = ""
    wires, wires_changes = versioned(wires_by_version, versions)
    lines = [
        '"""What Maya node types hold that their schema dumps do not.',
        "",
        "Generated by `scripts/gen_type_details.py` from the node classes of "
        f"Maya {', '.join(versions)}",
        "(`scripts/mayapy/dump_type_details.py`). Do not edit by hand.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "# Type name > short names of the attributes it declares, in the order",
        "# `listAttr` lists them, space separated. A node lists the attributes of",
        "# its parent types first",
        *table("ATTRIBUTE_ORDER", order),
        "# Older Maya version > type name > its attributes there, where they differ",
        f"# from Maya {versions[-1]}'s",
        *nested_table("ATTRIBUTE_ORDER_CHANGES", order_changes),
        "# Plugin > type name > short names of the attributes the plugin adds to a",
        "# node type Maya has without it",
        *nested_table("PLUGIN_ATTRIBUTES", plugins),
        "# Type name > JSON object of the attributes it declares that have a detail",
        "# their spec does not tell, by short name, as [attribute type, flags, enum",
        "# names, soft minimum, soft maximum]. The attribute type is given when the",
        "# kind of value does not tell it (`message`, `matrix`). Flags are `h`",
        "# hidden, `r` not readable, `w` not writable, `c` not connectable, `u`",
        "# used as color and `s` one element per instance of the node. Trailing",
        "# nulls are left out",
        *table("ATTRIBUTE_DETAILS", details),
        "# Older Maya version > type name > its details there, where they differ",
        f"# from Maya {versions[-1]}'s",
        *nested_table("ATTRIBUTE_DETAILS_CHANGES", details_changes),
        "# Type name > what `createNode` makes of it, as `<name> <parent> <modes>`.",
        "# A new node is named `<name>` then a number. A shape created with no",
        "# parent gets a transform named `<parent>` then a number, `-` for the",
        "# other types. The modes tell when Maya deletes a node of the type with",
        "# a neighbour, first when it loses an input then when it loses an",
        "# output. `-` never, `1` once it has no connection left on that side,",
        "# `2` once it has none left on either side. A type that is not listed",
        "# was not measured",
        *table("CREATED_NODES", created),
        "# Older Maya version > type name > the same there, where it differs from",
        f"# Maya {versions[-1]}'s, empty for a type it lacks",
        *nested_table("CREATED_NODES_CHANGES", created_changes),
        "# Type name > the connections Maya makes to a new node of the type, as",
        "# the plug of a default node then the attribute of the new node, space",
        "# separated",
        *table("CREATED_CONNECTIONS", wires),
        "# Older Maya version > type name > the same there, where it differs",
        *nested_table("CREATED_CONNECTIONS_CHANGES", wires_changes),
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    changed = sum(len(types) for types in order_changes.values())
    print(f"wrote {OUT} ({len(order)} types, {changed} changed in older versions)")


if __name__ == "__main__":
    main(sys.argv[1:])
