"""Generate `src/py_maya_scene/data/node_types.py` and `attribute_specs.py` from mayapy schema dumps.

    uv run python scripts/gen_node_types.py build/schema/maya2018.json build/schema/maya2022.json build/schema/maya2022_gui.json build/schema/maya2024.json build/schema/maya2025.json

Pass the dumps oldest first: a newer version wins when two disagree. Specs
come from the dumps that hold attribute details (Maya 2022 and later dumps).
A GUI Maya dump adds its types to the mayapy dump of its version.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

OUT = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "py_maya_scene"
    / "data"
    / "node_types.py"
)
SPECS_OUT = OUT.with_name("attribute_specs.py")


def load_schema_dump() -> Any:
    """`resolvers/schema_dump.py`, loaded by path. Importing it from the
    package would import the tables this script writes, maybe out of date."""
    path = OUT.parent.parent / "resolvers" / "schema_dump.py"
    spec = importlib.util.spec_from_file_location("schema_dump", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


schema_dump = load_schema_dump()
read_types = schema_dump.read_types
spec_text = schema_dump.spec_text


def own_entry(
    specs: dict[str, dict[str, list[Any]]],
    parents: dict[str, str],
    name: str,
    short_name: str,
) -> list[Any] | None:
    """The entry of type `name` for `short_name`, a copy of the inherited one
    the first time, None when no type of the chain declares it."""
    current: str | None = name
    while current is not None and short_name not in specs.get(current, {}):
        current = parents.get(current)
    if current is None:
        return None
    if current != name:
        specs.setdefault(name, {})[short_name] = list(specs[current][short_name])
    return specs[name][short_name]


def add_creation_values(
    specs: dict[str, dict[str, list[Any]]], parents: dict[str, str], dump: Path
) -> None:
    """Give a type whose new nodes start off an inherited default, keyable or
    channel box state an entry of its own with the state they start with
    (`<dump>_creation.jsonl`, `dump_schema.py`)."""
    creation_path = dump.with_name(dump.stem + "_creation.jsonl")
    if not creation_path.exists():
        return
    for line in creation_path.read_text(encoding="ascii").splitlines():
        entry = json.loads(line)
        name = entry["type"]
        for short_name, value in entry.get("values", {}).items():
            spec = own_entry(specs, parents, name, short_name)
            if spec is not None:
                spec[4] = value
        for short_name, (keyable, channel_box) in entry.get("flags", {}).items():
            spec = own_entry(specs, parents, name, short_name)
            if spec is not None:
                # Flags as `read_types` orders them, array first
                rest = spec[5].replace("a", "").replace("k", "").replace("c", "")
                spec[5] = (
                    ("a" if "a" in spec[5] else "")
                    + ("k" if keyable else "")
                    + ("c" if channel_box else "")
                    + rest
                )


def main(paths: list[str]) -> None:
    names: dict[int, str] = {}
    parents: dict[str, str] = {}
    # Maya version > type name > parent type name
    parents_by_version: dict[str, dict[str, str]] = {}
    file_attributes: dict[str, set[tuple[str, str]]] = {}
    # Type name > (short name, long name) > the Maya versions with both
    short_names: dict[str, dict[tuple[str, str], list[str]]] = {}
    default_nodes: dict[str, str] = {}
    # Maya version > type name > short name > spec entry
    specs_by_version: dict[str, dict[str, dict[str, list[Any]]]] = {}
    versions = []
    for path in paths:
        dump = json.loads(Path(path).read_text(encoding="ascii"))
        version = dump["maya"].split()[0]
        if version not in versions:
            versions.append(version)
        found = read_types(dump["types"])
        names.update(found.ids)
        parents.update(found.parents)
        parents_by_version.setdefault(version, {}).update(found.parents)
        for name, pairs in found.file_attributes.items():
            file_attributes.setdefault(name, set()).update(pairs)
        for name, pairs in found.names.items():
            for long, short in pairs:
                known = short_names.setdefault(name, {})
                known.setdefault((short, long), []).append(version)
        specs = found.specs
        if specs:
            add_creation_values(specs, parents, Path(path))
            specs_by_version.setdefault(version, {}).update(specs)
        default_nodes.update(dump["default_nodes"])

    # The newest version's specs, then for each older one what differs
    specs = {}
    for version_specs in specs_by_version.values():
        for name, attributes in version_specs.items():
            specs.setdefault(name, {}).update(attributes)
    spec_versions = list(specs_by_version)
    changes: dict[str, dict[str, dict[str, list[Any]]]] = {}
    # Older version > type name > the attributes of the type it does not have
    absent: dict[str, dict[str, list[str]]] = {}
    for version in spec_versions[:-1]:
        for name, attributes in specs_by_version[version].items():
            for short_name, entry in attributes.items():
                if specs[name][short_name] != entry:
                    changed = changes.setdefault(version, {}).setdefault(name, {})
                    changed[short_name] = entry
            missing = sorted(set(specs[name]) - set(attributes))
            if missing:
                absent.setdefault(version, {})[name] = missing

    # Older version > type name > its parent there, where a newer Maya moved it
    parent_changes: dict[str, dict[str, str]] = {}
    for version in versions[:-1]:
        for name, parent in sorted(parents_by_version[version].items()):
            if parents[name] != parent:
                parent_changes.setdefault(version, {})[name] = parent

    attribute_names = []
    # Older version > type name > the names of the attributes a newer Maya renamed
    renamed: dict[str, dict[str, list[str]]] = {}
    for name, pairs in sorted(short_names.items()):
        # A short name a version gives to two attributes would be a guess
        counts = Counter(
            (short, version)
            for (short, _), found_in in pairs.items()
            for version in set(found_in)
        )
        doubled = {short for (short, _), count in counts.items() if count > 1}
        # The newest long name last, the one the others are changes from
        ordered = sorted(
            pairs.items(), key=lambda pair: (versions.index(pair[1][-1]), pair[0][1])
        )
        longs = {short: long for (short, long), _ in ordered}
        kept = []
        for (short, long), found_in in sorted(ordered, key=lambda pair: pair[0][::-1]):
            if long == short or short in doubled:
                continue
            if longs[short] == long:
                kept.append(f"{short} {long}")
            else:
                older = renamed.setdefault(found_in[-1], {})
                older.setdefault(name, []).append(f"{short} {long}")
        if kept:
            text = " ".join(kept)
            attribute_names.append(f"    {name!r}: {text!r},")

    lines = [
        '"""Maya node types: type ids, parent types, file path attributes, attribute names, default nodes.',
        "",
        f"Generated by `scripts/gen_node_types.py` from the node schemas of Maya {', '.join(versions)}",
        "(`scripts/mayapy/dump_schema.py`). Do not edit by hand.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "# Type id (the form type of a node's `.mb` group) > type name",
        "TYPE_NAMES: dict[int, str] = {",
        *(f"    0x{type_id:08X}: {name!r}," for type_id, name in sorted(names.items())),
        "}",
        "",
        "# Type name > parent type name",
        "PARENT_TYPES: dict[str, str] = {",
        *(f"    {name!r}: {parent!r}," for name, parent in sorted(parents.items())),
        "}",
        "",
        "# Older Maya version > type name > its parent type in that version, for the",
        "# types a newer Maya gave another parent",
        "PARENT_TYPE_CHANGES: dict[str, dict[str, str]] = {",
        *(
            f"    {version!r}: {changed!r},"
            for version, changed in parent_changes.items()
        ),
        "}",
        "",
        "# Type name > (short name, long name) of the attributes it declares with",
        "# `usedAsFilename`; subtypes inherit them",
        "FILE_ATTRIBUTES: dict[str, tuple[tuple[str, str], ...]] = {",
        *(
            f"    {name!r}: {tuple(sorted(attrs))!r},"
            for name, attrs in sorted(file_attributes.items())
        ),
        "}",
        "",
        "# Type name > `short long` name pairs of the attributes it declares whose two",
        "# names differ, one string per type because strings import faster than tuples.",
        "# Short names a version gives to two attributes are left out.",
        "# A plugin may give an attribute the long name of another one of the type",
        "ATTRIBUTE_NAMES: dict[str, str] = {",
        *attribute_names,
        "}",
        "",
        "# Older Maya version > type name > the same for the attributes a newer Maya",
        "# gave another long name",
        "ATTRIBUTE_NAME_CHANGES: dict[str, dict[str, str]] = {",
        *(
            f"    {version!r}: { {n: ' '.join(p) for n, p in sorted(types.items())}!r},"
            for version, types in sorted(renamed.items())
        ),
        "}",
        "",
        "# Name > type of the nodes every new scene starts with",
        "DEFAULT_NODES: dict[str, str] = {",
        *(
            f"    {name!r}: {node_type!r},"
            for name, node_type in sorted(default_nodes.items())
        ),
        "}",
        "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(
        f"wrote {OUT} ({len(names)} types, {len(file_attributes)} with file attributes)"
    )

    spec_lines = [
        '"""Maya attribute specs: kind of value, parent, children, default and flags.',
        "",
        f"Generated by `scripts/gen_node_types.py` from the node schemas of Maya {', '.join(spec_versions)}",
        "(`scripts/mayapy/dump_schema.py`). Do not edit by hand.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "# Type name > JSON list of the attributes it declares, as [short name, kind,",
        "# parent, children, default in internal units, flags], flags being `a`",
        "# array, `k` keyable, `c` channel box, `s` storable and `i` internal (the",
        "# node keeps the value), then the hard minimum, maximum and enum fields when",
        "# the attribute has them. Inherited attributes whose value, keyable or",
        "# channel box state a new node of the type starts with differs from the",
        "# attribute's are listed again with that state. One string per type, parsed",
        "# on first use",
        "ATTRIBUTE_SPECS: dict[str, str] = {",
    ]
    count = 0
    for name, attributes in sorted(specs.items()):
        count += len(attributes)
        spec_lines.append(f"    {name!r}: {spec_text(attributes)!r},")
    spec_lines += [
        "}",
        "",
        f"# Older Maya version > type name > the entries whose spec differs from Maya {spec_versions[-1]}'s",
        "ATTRIBUTE_SPEC_CHANGES: dict[str, dict[str, str]] = {",
    ]
    changed = 0
    for version, types in sorted(changes.items()):
        spec_lines.append(f"    {version!r}: {{")
        for name, attributes in sorted(types.items()):
            changed += len(attributes)
            spec_lines.append(f"        {name!r}: {spec_text(attributes)!r},")
        spec_lines.append("    },")
    spec_lines += [
        "}",
        "",
        "# Older Maya version > type name > short names of the attributes the type",
        "# does not have in that version, space separated",
        "ATTRIBUTE_SPECS_ABSENT: dict[str, dict[str, str]] = {",
    ]
    missing_count = 0
    for version, types in sorted(absent.items()):
        spec_lines.append(f"    {version!r}: {{")
        for name, short_names in sorted(types.items()):
            missing_count += len(short_names)
            spec_lines.append(f"        {name!r}: {' '.join(short_names)!r},")
        spec_lines.append("    },")
    spec_lines += ["}", ""]
    SPECS_OUT.write_text("\n".join(spec_lines), encoding="utf-8")
    print(
        f"wrote {SPECS_OUT} ({len(specs)} types, {count} attributes, {changed} changed,"
        f" {missing_count} absent from older versions)"
    )


if __name__ == "__main__":
    main(sys.argv[1:])
