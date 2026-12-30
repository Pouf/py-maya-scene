"""`listHistory`: the nodes upstream of a node, or downstream with `future`,
through connections, measured in Maya 2022 and 2025."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Any, FrozenSet, Optional

from ..attribute_paths import leaf_name, root_name
from ..resolvers.file_attributes import type_chain
from ..resolvers.type_details import affected_by
from .components import is_component
from .connections import connected_plugs, instanced, plug_key
from .flags import check_flags, strings
from .geometry import geometry_input, has_history, shown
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
    # These two change nothing in the histories measured
    "historyAttr",
    "fastIteration",
)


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
    if element and wanted and element != wanted:
        return False
    if given == other or _within(node, given, other) or _within(node, other, given):
        # A plug passes on its own value
        return True
    table = affected_by(node.type, node.scene.version)
    if table is not None:
        return given in table.get(other, ())
    return not (_message(node, given) or given in ("iog", "instObjGroups"))


def _within(node: Node, child: str, parent: str) -> bool:
    """Whether attribute `child` is a child of attribute `parent`."""
    spec = node._specs().get(child)
    return spec is not None and spec.parent == parent


Reach = Optional[FrozenSet[str]]


def _reached(plug: Plug) -> str:
    """The attribute of a plug, with the index of the mesh for the geometry a
    deformer takes and gives, each of which goes with one of the other."""
    name = leaf_name(plug.attribute)
    if name in ("ig", "og") and is_a(plug.node, "geometryFilter"):
        return f"{name}[{instanced(plug).partition('[')[2].partition(']')[0]}]"
    return name


def _inputs(wiring: Wiring, node: Node, reached: Reach) -> list[tuple[Node, Reach]]:
    """The nodes that drive a node, plug by plug in the order of the
    connections, the elements of a multi by index, each with the attributes
    the connections leave from. The first node, reached through no
    attribute, takes all of them, the others those that affect an attribute
    they were reached through."""
    found: dict[int, tuple[tuple[int, int, int], Node, set[str]]] = {}
    first: dict[str, int] = {}
    for position, source, destination in wiring.entries(node):
        if destination.node is not node or source.node is node:
            continue
        name = _reached(destination)
        if reached is not None and not any(_affects(node, name, r) for r in reached):
            continue
        place = first.setdefault(root_name(destination.attribute), position)
        index = destination.attribute.partition("[")[2].partition("]")[0]
        key = (place, int(index) if index.isdigit() else 0, position)
        entry = found.get(id(source.node))
        if entry is None or key < entry[0]:
            names = set() if entry is None else entry[2]
            entry = found[id(source.node)] = (key, source.node, names)
        entry[2].add(_reached(source))
    ordered = sorted(found.values(), key=lambda item: item[0])
    return [(source, frozenset(names)) for _, source, names in ordered]


def _outputs(wiring: Wiring, node: Node, reached: Reach) -> list[tuple[Node, Reach]]:
    """The nodes a node drives, in the order `listConnections` gives them,
    each with the attributes the connections reach. Past the first node,
    those an attribute it was reached through affects."""
    places = {key: place for place, key in enumerate(connected_plugs(wiring, node))}
    driven = []
    for position, source, destination in wiring.entries(node):
        if source.node is not node or destination.node is node:
            continue
        name = _reached(source)
        if reached is not None and not any(_affects(node, r, name) for r in reached):
            continue
        driven.append((places[plug_key(source)], position, destination))
    found: dict[int, tuple[Node, set[str]]] = {}
    for _, _, destination in sorted(driven, key=lambda item: item[:2]):
        entry = found.setdefault(id(destination.node), (destination.node, set()))
        entry[1].add(_reached(destination))
    return [(other, frozenset(names)) for other, names in found.values()]


def list_history(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    check_flags("listHistory", flags, _FLAGS)
    found: list[str] = []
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
    if every and levels:
        raise NotImplementedError("listHistory allConnections with levels")
    name, dot, rest = word.partition(".")
    node, _ = names.one(name)
    start = _start(wiring, node) if leaf or future or dot else node
    if dot and has_attribute(node, unaliased(node, rest)):
        # A plug stands for its node, whatever drives it
        start = node
    elif dot and not has_attribute(start, rest) and not is_component(names, word):
        raise ValueError(f"No object matches name: {word}")
    through: Reach = None
    if not future and not every and has_history(wiring, start):
        # What else drives a shape that another node makes is left out
        through = frozenset(geometry_input(start))
    found: dict[int, Node] = {}
    # Each node with what it was reached through. A node reached another way
    # leads to what drives that.
    walked: set[tuple[int, Reach]] = set()
    queue: deque[tuple[Node, int, Reach]] = deque([(start, 0, through)])
    while queue:
        current, depth, reached = queue.popleft() if breadth else queue.pop()
        if (id(current), reached) in walked:
            continue
        walked.add((id(current), reached))
        found.setdefault(id(current), current)
        if levels and depth >= levels:
            continue
        if prune and current is not start and _dag_object(current):
            continue
        if future:
            following = _outputs(wiring, current, reached)
        else:
            following = _inputs(wiring, current, reached)
        for other, attribute in following if breadth else list(reversed(following)):
            # Levels count the nodes but transforms and shapes
            deeper = depth if _dag_object(other) else depth + 1
            queue.append((other, deeper, None if every else attribute))
    listed = []
    for node in found.values():
        if node.attr("ihi").value < interest:
            continue
        if prune and node.is_dag and (node is start or _dag_object(node)):
            continue
        listed.append(names.name(node))
    return listed


def _dag_object(node: Node) -> bool:
    """A transform or a shape, which `pruneDagObjects` leaves out, a
    constraint left in but as the node asked."""
    return node.is_dag and "constraint" not in type_chain(node.type, node.scene.version)
