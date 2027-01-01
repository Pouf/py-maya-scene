"""`listHistory`: the nodes upstream of a node, or downstream with `future`,
through connections, measured in Maya 2022 and 2025."""

from __future__ import annotations

import re
from collections import deque
from typing import TYPE_CHECKING, Any, NamedTuple

from ..attribute_paths import leaf_name, root_name
from ..resolvers.file_attributes import type_chain
from ..resolvers.type_details import affected_by
from .components import is_component
from .connections import connected_plugs, instanced, plug_key
from .flags import check_flags, strings
from .geometry import geometry_input, geometry_output, has_history, shown
from .nodes import has_attribute, is_a, unaliased

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Plug, Wiring

_FLAGS = (
    "future",
    "allFuture",
    "breadthFirst",
    "pruneDagObjects",
    "levels",
    "allConnections",
    "leaf",
    "interestLevel",
    "groupLevels",
    # These two change nothing in the histories measured
    "historyAttr",
    "fastIteration",
)

# The plugs of a DAG node that sets, display layers and render layers drive
_MEMBERSHIPS = ("iog", "do", "rlio")
# The members of a set among the components of a shape
_GROUP = re.compile(r"iog(?:\[\d+\])?\.og\[(\d+)\]")


def _start(wiring: Wiring, node: Node) -> Node:
    """A transform stands for its shape, which holds the history, and for
    itself when the shape is hidden."""
    if node.is_transform:
        for child in node.children:
            if child._is_shape and shown(wiring, child):
                return child
    return node


def _message(node: Node, attribute: str) -> bool:
    spec = node._specs().get(root_name(attribute))
    return spec is not None and spec.kind == "message"


def _affects(node: Node, given: str, other: str) -> bool:
    """Whether attribute `given` affects attribute `other` of a node, as
    Maya tells for common node types, else for any attribute of no message
    nor set membership. Nothing goes through a reference node."""
    if node.type == "reference":
        return False
    given, _, element = given.partition("[")
    other, _, wanted = other.partition("[")
    if element and wanted and element != wanted or {given, other} == {"iog", "og"}:
        return False
    if given == other or _within(node, given, other):
        # A plug passes on its own value, to the compound that holds it too
        return True
    table = affected_by(node.type, node.scene.version)
    if table is not None:
        return given in table.get(other, ())
    if node._added(given) or node._added(other):
        return False
    if given in _MEMBERSHIPS:
        return False
    return not (_message(node, given) or _message(node, other))


def _within(node: Node, child: str, parent: str) -> bool:
    """Whether attribute `child` is a child of attribute `parent`."""
    spec = node._specs().get(child)
    return spec is not None and spec.parent == parent


class _Step(NamedTuple):
    """A node a walk comes to, from which node, how many levels away and
    through which plug, None for the first one. `number` counts the steps."""

    number: int
    came_from: Node | None
    node: Node
    depth: int
    plug: Plug | None


def _reached(plug: Plug) -> str:
    """The attribute of a plug, with the index of the mesh for the geometry a
    deformer takes and gives, each of which goes with one of the other. What
    a set takes among the components of a shape goes together."""
    group = _GROUP.match(plug.attribute)
    if group is not None:
        return f"og[{group.group(1)}]"
    name = leaf_name(plug.attribute)
    if name in ("ig", "og") and is_a(plug.node, "geometryFilter"):
        return f"{name}[{instanced(plug).partition('[')[2].partition(']')[0]}]"
    return name


def _inputs(wiring: Wiring, node: Node, reached: str | None) -> list[Plug]:
    """The plugs that drive a node, attribute by attribute in the order of the
    connections, the elements of a multi by index. Past the first node, those
    that drive an attribute that affects the one it was reached through."""
    found = []
    first: dict[str, int] = {}
    for position, source, destination in wiring.entries(node):
        if destination.node is not node or source.node is node:
            continue
        if source.node.type == "colorManagementGlobals":
            continue
        if reached is not None and not _affects(node, _reached(destination), reached):
            continue
        place = first.setdefault(root_name(destination.attribute), position)
        index = destination.attribute.partition("[")[2].partition("]")[0]
        key = (place, int(index) if index.isdigit() else 0, position)
        found.append((key, source))
    return [source for _, source in sorted(found, key=lambda item: item[0])]


def _outputs(wiring: Wiring, node: Node, reached: str | None) -> list[Plug]:
    """The plugs a node drives, in the order `listConnections` gives them.
    Past the first node, those of the attributes the one it was reached
    through affects."""
    places = {key: place for place, key in enumerate(connected_plugs(wiring, node))}
    driven = []
    for _, source, destination in wiring.entries(node):
        if source.node is not node:
            continue
        if reached is not None and not _affects(node, reached, _reached(source)):
            continue
        driven.append((places[plug_key(source)], destination))
    return [plug for _, plug in sorted(driven, key=lambda item: item[0])]


def list_history(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    check_flags("listHistory", flags, _FLAGS)
    found: list[str] = []
    if not args:
        raise RuntimeError("Found no items to list the history for.")
    for word in strings(args):
        # Each object has its history whole, a node two share comes twice
        found += _history_of(wiring, word, flags)
    return found or None


def _history_of(wiring: Wiring, word: str, flags: dict[str, Any]) -> list[str]:
    """The history of the node, plug or component `word`."""
    names = wiring.names
    future = bool(flags.get("future"))
    breadth = bool(flags.get("breadthFirst"))
    levels = int(flags.get("levels") or 0)
    leaf = flags.get("leaf", True)
    interest = int(flags.get("interestLevel") or 0)
    prune = flags.get("pruneDagObjects")
    every = bool(flags.get("allConnections"))
    grouped = flags.get("groupLevels")
    name, dot, rest = word.partition(".")
    node, _ = names.one(name)
    start = _start(wiring, node) if leaf or dot else node
    if dot and has_attribute(node, unaliased(node, rest)):
        # A plug stands for its node, whatever drives it
        start = node
    elif dot and not has_attribute(start, rest) and not is_component(names, word):
        raise ValueError(f"No object matches name: {word}")
    through = None
    if future and not grouped and not flags.get("allFuture"):
        # Only what takes the geometry of a shape, when a node does
        through = geometry_output(wiring, start)
    elif not every and (grouped or not future) and has_history(wiring, start):
        # What else drives a shape that another node makes is left out
        through = geometry_input(start)[0]
    follow = _outputs if future else _inputs
    # With `future` or all the connections, Maya looks at the node after the
    # last level
    beyond = future or every
    found: dict[int, Node] = {}
    walked: set[tuple[int, str | None]] = set()
    # What is next to a node, by what it was reached through
    beside: dict[tuple[int, str | None], list[Plug]] = {}
    waiting = deque([_Step(0, None, start, 0, None)])
    made = 1
    # The steps made from a node before these numbers are left
    dropped: dict[int, int] = {}
    while waiting:
        step = waiting.popleft() if breadth else waiting.pop()
        current = step.node
        if current is not start and step.number < dropped.get(id(step.came_from), 0):
            continue
        attribute = None if step.plug is None else step.plug.attribute
        if (id(current), attribute) in walked:
            continue
        if levels and every and current.type == "animLayer":
            raise NotImplementedError("listHistory levels of an animation layer")
        walked.add((id(current), attribute))
        if levels and beyond and step.depth > levels:
            # That node is left, with what still waits on it but the first
            dropped[id(current)] = made
            continue
        found.setdefault(id(current), current)
        if levels and not beyond and step.depth >= levels:
            continue
        if prune and current is not start and _dag_object(current):
            continue
        reached = through
        if step.plug is not None:
            reached = None if every else _reached(step.plug)
        key = (id(current), reached)
        if key not in beside:
            beside[key] = follow(wiring, current, reached)
        plugs = beside[key]
        for plug in plugs if breadth else reversed(plugs):
            # No level for a transform it comes to, or that it leaves with
            # `future`, unless it goes through all the connections
            passed = current if future else plug.node
            depth = step.depth
            if every or passed is start or passed.type != "transform":
                depth += 1
            waiting.append(_Step(made, current, plug.node, depth, plug))
            made += 1
    listed = []
    for node in found.values():
        if node.type == "colorManagementGlobals":
            continue
        # A plugin node of no known type has the default interest
        held = 2 if node.attr("ihi").spec is None else node.attr("ihi").value
        if held < (1 if grouped else interest):
            continue
        if prune and node.is_dag and (node is start or _dag_object(node)):
            continue
        listed.append(names.name(node))
    return listed


def _dag_object(node: Node) -> bool:
    """A transform or a shape, which `pruneDagObjects` leaves out, a
    constraint left in but as the node asked."""
    return node.is_dag and "constraint" not in type_chain(node.type, node.scene.version)
