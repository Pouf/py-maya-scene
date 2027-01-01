"""Values set on plugs that a curve or a constraint drives. Maya shows them
until something above the plug changes, and saves none of them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple, Optional, Tuple

from ..attribute_paths import leaf_name
from ..resolvers.type_details import affected_by

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring

# A node by its id with the short name of an attribute, None for all of them
Place = Tuple[int, Optional[str]]
Key = Tuple[int, Tuple[Any, ...]]


class Held(NamedTuple):
    node: Node
    value: Any
    # Everything the plug is computed from
    above: set[Place]


class HeldValues:
    """The values held in the session, each with what drops it."""

    def __init__(self) -> None:
        self._values: dict[Key, Held] = {}
        # How many times the values changed
        self.changes = 0
        self._below: dict[Place, set[Key]] = {}
        # The last values read of plugs a curve over time drives
        self._read: dict[Key, tuple[Node, float]] = {}
        # What the scale constraints made in the session give with no target,
        # which no file keeps, None when it cannot be worked out
        self.rest_scales: dict[Node, list[float] | None] = {}

    def read(self, attribute: Attribute, value: float) -> None:
        """Remember the value read of a plug a curve drives, which Maya
        leaves in it when the curve loses its keys."""
        self._read[_key(attribute)] = (attribute.node, value)

    def last_read(self, attribute: Attribute) -> float | None:
        found = self._read.get(_key(attribute))
        return None if found is None else found[1]

    def get(self, attribute: Attribute) -> Any:
        """The value a plug holds, None for none."""
        if not self._values:
            return None
        held = self._values.get(_key(attribute))
        return None if held is None else held.value

    def among(self, attribute: Attribute) -> bool:
        """Whether a child of the compound holds a value."""
        if not self._values or attribute.spec is None:
            return False
        node, path = _key(attribute)
        for name in attribute.spec.children:
            if (node, (*path, (name, None))) in self._values:
                return True
        return False

    def hold(self, wiring: Wiring, attribute: Attribute, value: Any) -> None:
        key = _key(attribute)
        self._drop(key)
        above = _above(wiring, attribute.node, attribute._path[-1][0])
        self._values[key] = Held(attribute.node, value, above)
        self.changes += 1
        for place in above:
            self._below.setdefault(place, set()).add(key)

    def check(self, wiring: Wiring) -> None:
        """Drop the values of the plugs a wiring read again computes from
        other nodes, as once a reference is loaded."""
        for key, held in list(self._values.items()):
            if _above(wiring, held.node, key[1][-1][0]) != held.above:
                self._drop(key)

    def changed(self, node: Node, name: str) -> None:
        """Drop the values of the plugs computed from an attribute that was
        set, by its short name."""
        if not self._values:
            return
        for place in ((id(node), name), (id(node), None)):
            for key in list(self._below.get(place, ())):
                self._drop(key)

    def rewired(self, node: Node, attribute: str) -> None:
        """Drop the value of a plug whose connection changed, and of those
        computed from it."""
        if not self._values:
            return
        name = leaf_name(attribute)
        for key in list(self._values):
            if key[0] == id(node) and key[1][-1][0] == name:
                self._drop(key)
        self.changed(node, name)

    def moved(self, node: Node) -> None:
        """Drop the values computed from where a node is, once it has
        another parent."""
        for name in ("pm", "pim"):
            self.changed(node, name)

    def dirtied(self, node: Node) -> None:
        """Drop the values computed from any attribute of a node."""
        for name in {place[1] for place in self._below if place[0] == id(node)}:
            if name is not None:
                self.changed(node, name)

    def clear(self) -> None:
        self._values.clear()
        self.changes += 1
        self._below.clear()
        self._read.clear()

    def __len__(self) -> int:
        return len(self._values)

    def _drop(self, key: Key) -> None:
        held = self._values.pop(key, None)
        if held is not None:
            self.changes += 1
            for place in held.above:
                self._below[place].discard(key)


def _key(attribute: Attribute) -> Key:
    return id(attribute.node), tuple(attribute._path)


def _above(wiring: Wiring, start_node: Node, start_name: str) -> set[Place]:
    """What a plug is computed from, through the connections, the nodes and
    the transforms above them."""
    start = (start_node, start_name)
    found: set[Place] = set()
    waiting = [start]
    while waiting:
        node, name = waiting.pop()
        if (id(node), name) in found:
            continue
        found.add((id(node), name))
        waiting += _givers(wiring, node, name, found)
    found.discard((id(start[0]), start[1]))
    return found


def _givers(
    wiring: Wiring, node: Node, name: str, found: set[Place]
) -> list[tuple[Node, str]]:
    """The attributes one step above an attribute."""
    if node.type == "reference":
        # A placeholder, which nothing else on the node changes
        return []
    specs = node._specs()
    spec = specs.get(name)
    parent = spec.parent if spec is not None else None
    givers = [(node, child) for child in (spec.children if spec is not None else ())]
    table = affected_by(node.type, node.scene.version)
    if table is None:
        found.add((id(node), None))
    else:
        givers += [(node, other) for other in table.get(name, ())]
    timed = node.type.startswith("animCurveT")
    for _, source, destination in wiring.entries(node):
        if destination.node is not node:
            continue
        given = leaf_name(destination.attribute)
        if given == "i":
            timed = False
        other = specs.get(given)
        if given in (name, parent) or (
            # Any attribute of a type not measured may be read
            table is None and not (other is not None and other.kind == "message")
        ):
            givers.append((source.node, leaf_name(source.attribute)))
    if name in ("wm", "wim"):
        givers += [(node, "m"), (node, "pm")]
    if name in ("pm", "pim"):
        givers += [(above, "wm") for _, above in node._parents() if above is not None]
    if timed:
        # A curve over time with nothing into it reads the scene's time
        givers += [(time, "o") for time, _ in wiring.names.find("time1")]
    return givers


class SelectedKeys:
    """The keys `selectKey` selects, by their places in each curve, the curves
    in the order they were selected."""

    def __init__(self) -> None:
        self._curves: dict[int, tuple[Node, list[int]]] = {}

    def curves(self) -> list[Node]:
        """The curves with selected keys, without those the scene lost."""
        for key, (node, _) in list(self._curves.items()):
            if id(node) not in node.scene._order:
                del self._curves[key]
        return [node for node, _ in self._curves.values()]

    def of(self, node: Node) -> list[int]:
        return self._curves.get(id(node), (node, []))[1]

    def set(self, node: Node, places: list[int]) -> None:
        """Select only these keys of a curve, none takes the curve out."""
        if places:
            self._curves[id(node)] = (node, places)
        else:
            self._curves.pop(id(node), None)

    def clear(self) -> None:
        self._curves.clear()

    def follow(self, node: Node, before: list[int]) -> None:
        """Keep the same keys selected once a curve is edited, `before` the
        place each of its keys had, -1 for a new one."""
        places = {place: index for index, place in enumerate(before)}
        self.set(node, [places[old] for old in self.of(node) if old in places])
