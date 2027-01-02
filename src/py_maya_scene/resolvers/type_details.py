"""What Maya node types hold that their specs do not: the order Maya lists
attributes in, the attributes plugins add to the node types Maya has without
them, attribute flags, enum names and soft limits."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import NamedTuple

from ..data.affects import AFFECTS, AFFECTS_CHANGES
from ..data.type_details import (
    ATTRIBUTE_DETAILS,
    ATTRIBUTE_DETAILS_CHANGES,
    ATTRIBUTE_ORDER,
    ATTRIBUTE_ORDER_CHANGES,
    CREATED_CONNECTIONS,
    CREATED_CONNECTIONS_CHANGES,
    CREATED_NODES,
    CREATED_NODES_CHANGES,
    PLUGIN_ATTRIBUTES,
)
from .file_attributes import changes_for, type_chain


class AttributeDetails(NamedTuple):
    """What `attributeQuery` answers for an attribute that its spec does not
    tell. `type_name` is None when the kind of value tells the type. A
    `per_instance` multi, as `worldMatrix` or `instObjGroups`, has one
    element per instance of its node. The indices of an `indexless` multi
    do not matter, a connection takes its next free element.
    `disconnect_behaviour` tells what a plug does once disconnected, 0 to
    drop its element, 1 to go back to its default, 2 to keep its value.
    `settable` and `array` are what `listAttr` goes by for the flags of these
    names, which nothing else tells."""

    type_name: str | None = None
    hidden: bool = False
    readable: bool = True
    writable: bool = True
    connectable: bool = True
    used_as_color: bool = False
    enum_names: str | None = None
    soft_minimum: float | None = None
    soft_maximum: float | None = None
    per_instance: bool = False
    indexless: bool = False
    disconnect_behaviour: int = 2
    settable: bool = True
    array: bool = False


class Creation(NamedTuple):
    """What `createNode` makes of a node type and when Maya deletes a node
    of the type with a neighbour. A new node is named `name` then a number.
    A shape created with no parent gets a transform named `parent` then a
    number. `input_lost` and `output_lost` tell what the node does once it
    loses a connection on that side, `-` it stays, `1` it goes when none is
    left on that side, `2` when none is left on either side. `connections`
    are those Maya makes to the new node, each the plug of a default node
    and the attribute it drives."""

    name: str
    parent: str | None
    input_lost: str
    output_lost: str
    connections: tuple[tuple[str, str], ...]


def _changes(tables: dict[str, dict[str, str]], version: str) -> dict[str, str]:
    """What differs in the older Maya version a file saved by `version` goes
    by, the first at or after it."""
    older = changes_for(tables, version)
    return {} if older is None else tables[older]


@lru_cache(maxsize=None)
def attribute_order(node_type: str, version: str = "") -> tuple[str, ...]:
    """Short names of the attributes of `node_type`, those of its parent
    types first, in the order the Maya `version` that saved a file lists
    them, the newest when none is given."""
    changes = _changes(ATTRIBUTE_ORDER_CHANGES, version)
    names: list[str] = []
    for current in reversed(type_chain(node_type, version)):
        text = changes.get(current)
        if text is None:
            text = ATTRIBUTE_ORDER.get(current, "")
        names += text.split()
    return tuple(names)


@lru_cache(maxsize=None)
def affected_by(node_type: str, version: str = "") -> dict[str, frozenset[str]] | None:
    """Short name > short names of the attributes that affect it, for the
    common node types `scripts/mayapy/dump_affects.py` measures, None for
    the others."""
    changes = _changes(AFFECTS_CHANGES, version)
    text = changes.get(node_type)
    if text is None:
        text = AFFECTS.get(node_type)
    if text is None:
        return None
    found = {}
    for part in text.split(";"):
        attribute, _, by = part.partition(":")
        found[attribute] = frozenset(by.split())
    return found


@lru_cache(maxsize=None)
def plugin_attributes(node_type: str, version: str = "") -> dict[str, str]:
    """Short name > plugin of the attributes plugins add to `node_type`. Maya
    has them once the plugin is loaded."""
    found = {}
    for plugin, types in PLUGIN_ATTRIBUTES.items():
        for current in type_chain(node_type, version):
            for short_name in types.get(current, "").split():
                found[short_name] = plugin
    return found


@lru_cache(maxsize=None)
def attribute_details(node_type: str, version: str = "") -> dict[str, AttributeDetails]:
    """Details of the attributes of `node_type` that have any, by short name,
    inherited ones included."""
    changes = _changes(ATTRIBUTE_DETAILS_CHANGES, version)
    found = {}
    for current in reversed(type_chain(node_type, version)):
        text = changes.get(current)
        if text is None:
            text = ATTRIBUTE_DETAILS.get(current, "")
        if not text:
            continue
        for short_name, entry in json.loads(text).items():
            type_name, flags, enum_names, soft_minimum, soft_maximum = (
                entry + [None, None, None]
            )[:5]
            found[short_name] = AttributeDetails(
                type_name,
                "h" in flags,
                "r" not in flags,
                "w" not in flags,
                "c" not in flags,
                "u" in flags,
                enum_names,
                soft_minimum,
                soft_maximum,
                "s" in flags,
                "i" in flags,
                0 if "d" in flags else 1 if "z" in flags else 2,
                "n" not in flags,
                "a" in flags,
            )
    return found


@lru_cache(maxsize=None)
def creation(node_type: str, version: str = "") -> Creation | None:
    """What `createNode` makes of `node_type` in the Maya `version` that
    saved a file, None for a type that version lacks or that was not
    measured."""
    text = _changes(CREATED_NODES_CHANGES, version).get(node_type)
    if text is None:
        text = CREATED_NODES.get(node_type)
    if not text:
        return None
    name, parent, modes = text.split()
    wires = _changes(CREATED_CONNECTIONS_CHANGES, version).get(node_type)
    if wires is None:
        wires = CREATED_CONNECTIONS.get(node_type, "")
    words = wires.split()
    pairs = []
    for position in range(0, len(words), 2):
        pairs.append((words[position], words[position + 1]))
    return Creation(
        name, None if parent == "-" else parent, modes[0], modes[1], tuple(pairs)
    )
