"""`listHistory`: the nodes upstream of a node, or downstream with `future`,
through connections, measured in Maya 2022 and 2025."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Any, FrozenSet, Optional

from ..attribute_paths import leaf_name, root_name
from ..resolvers.file_attributes import type_chain
from ..resolvers.type_details import affected_by
from .flags import check_flags, strings
from .geometry import geometry_input, has_history, shown

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring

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


def _check_layer(node: Node) -> None:
    """Refuse the history of animation layers, which Maya walks with rules
    of its own for each flag."""
    if node.type == "animLayer":
        raise NotImplementedError(f"listHistory through the layer {node.name}")


def _affects(node: Node, given: str, other: str) -> bool:
    """Whether attribute `given` affects attribute `other` of a node, as
    Maya tells for common node types, else for any attribute of no message
    nor set membership."""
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


def _inputs(wiring: Wiring, node: Node, reached: Reach) -> list[tuple[Node, Reach]]:
    """The nodes that drive a node, by element index then in the order of
    the connections, each with the attributes the connections leave from.
    The first node, reached through no attribute, takes all of them, the
    others those that affect an attribute they were reached through."""
    _check_layer(node)
    found: dict[int, tuple[tuple[int, int], Node, set[str]]] = {}
    for position, source, destination in wiring.entries(node):
        if destination.node is not node or source.node is node:
            continue
        name = leaf_name(destination.attribute)
        if reached is not None and not any(_affects(node, name, r) for r in reached):
            continue
        index = destination.attribute.partition("[")[2].partition("]")[0]
        key = (int(index) if index.isdigit() else 0, position)
        entry = found.setdefault(id(source.node), (key, source.node, set()))
        entry[2].add(leaf_name(source.attribute))
    ordered = sorted(found.values(), key=lambda item: item[0])
    return [(source, frozenset(names)) for _, source, names in ordered]


def _outputs(wiring: Wiring, node: Node, reached: Reach) -> list[tuple[Node, Reach]]:
    """The nodes a node drives, each with the attributes the connections
    reach. Past the first node, those an attribute it was reached through
    affects."""
    _check_layer(node)
    found: dict[int, tuple[Node, set[str]]] = {}
    for _, source, destination in wiring.entries(node):
        if source.node is not node or destination.node is node:
            continue
        name = leaf_name(source.attribute)
        if reached is not None and not any(_affects(node, r, name) for r in reached):
            continue
        entry = found.setdefault(id(destination.node), (destination.node, set()))
        entry[1].add(leaf_name(destination.attribute))
    return [(other, frozenset(names)) for other, names in found.values()]


def list_history(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    check_flags("listHistory", flags, _FLAGS)
    if flags.get("allConnections"):
        # Maya lists them in an order of its own
        raise NotImplementedError("listHistory allConnections")
    names = wiring.names
    future = bool(flags.get("future"))
    breadth = bool(flags.get("breadthFirst"))
    levels = int(flags.get("levels") or 0)
    leaf = flags.get("leaf", True)
    interest = int(flags.get("interestLevel") or 0)
    found: list[Node] = []
    seen: set[int] = set()
    for word in strings(args):
        node, _ = names.one(word)
        start = _start(wiring, node) if leaf or future else node
        through: Reach = None
        if not future and has_history(wiring, start):
            # What else drives a shape that another node makes is left out
            through = frozenset(geometry_input(start))
        queue: deque[tuple[Node, int, Reach]] = deque([(start, 0, through)])
        while queue:
            current, depth, reached = queue.popleft() if breadth else queue.pop()
            if id(current) in seen:
                continue
            seen.add(id(current))
            if current.attr("ihi").value >= interest:
                found.append(current)
            if levels and depth >= levels:
                continue
            if future:
                following = _outputs(wiring, current, reached)
            else:
                following = _inputs(wiring, current, reached)
            for other, attribute in following if breadth else list(reversed(following)):
                # Levels count the nodes but transforms and shapes
                deeper = depth if _dag_object(other) else depth + 1
                queue.append((other, deeper, attribute))
        if flags.get("pruneDagObjects"):
            found = [
                n
                for n in found
                if not n.is_dag or (n is not start and not _dag_object(n))
            ]
    return [names.name(node) for node in found] or None


def _dag_object(node: Node) -> bool:
    """A transform or a shape, which `pruneDagObjects` leaves out, a
    constraint left in but as the node asked."""
    return node.is_dag and "constraint" not in type_chain(node.type, node.scene.version)
