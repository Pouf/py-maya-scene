"""Commands on connections, `listConnections`, `connectionInfo` and `isConnected`."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, Callable, NamedTuple

from ..attribute_paths import leaf_name, path_name
from ..dag_paths import parent_path
from ..resolvers.default_nodes import default_connections
from ..resolvers.type_details import attribute_details
from ..storage.base import RelationshipRecord
from .flags import check_flags, one_string, strings
from .held import (
    HeldValues,
    SelectedKeys,
)
from .nodes import (
    check_plug,
    has_attribute,
    indexed,
    is_a,
    long_name,
    owner,
    per_instance,
    spread,
    unaliased,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..storage.base import ConnectionRecord
    from .names import Named, Names


log = logging.getLogger(__name__)


class Plug(NamedTuple):
    """An end of a connection, with the node, the instance the file names it
    by and the attribute as stored, short names and indices."""

    node: Node
    instance: int
    attribute: str

    @property
    def path(self) -> str:
        """The path the file names the node by, its name outside the DAG."""
        node = self.node
        if not node.is_dag:
            return node.name
        return node.path if self.instance == 0 else node.paths[self.instance]


def plug_at(node: Node, path: str, attribute: str) -> Plug:
    """The plug of the node named by `path`, one of its paths."""
    instance = 0
    if node.is_dag and path != node.path:
        paths = node.paths
        # A plug all the paths share goes by the first one
        if path in paths and _by_path(node, attribute):
            instance = paths.index(path)
    return Plug(node, instance, attribute)


def _by_path(node: Node, attribute: str) -> bool:
    """Whether a plug is in a multi with an element per instance."""
    for part in attribute.split("."):
        if per_instance(node, part.partition("[")[0]):
            return True
    return False


def instanced(plug: Plug) -> str:
    """The attribute of the plug, with the index files leave off a multi
    that has an element per instance of the node, as `worldMatrix` and
    `instObjGroups`. The path naming the node tells the instance."""
    node = plug.node
    parts = plug.attribute.split(".")
    for position, part in enumerate(parts):
        if "[" not in part and per_instance(node, part):
            parts[position] = f"{part}[{plug.instance}]"
    return ".".join(parts)


def plug_key(plug: Plug) -> str:
    """The attribute of the plug with the index of the instance, also on a
    multi of a node type whose multis are not known."""
    attribute = instanced(plug)
    if attribute.endswith("]"):
        return attribute
    node = plug.node
    spec = node._specs().get(leaf_name(attribute))
    if spec is None or not spec.multi:
        return attribute
    if attribute_details(node.type, node.scene.version):
        # A multi of a known type that has no element per instance
        return attribute
    return f"{attribute}[{plug.instance}]"


# The attributes of a light linker a `relationship` connects, the lights
# then the objects, by kind of relationship
_LINKS = {
    "link": ("lnk", "llnk", "olnk"),
    "shadowLink": ("slnk", "sllk", "solk"),
    "ignore": ("ign", "lign", "oign"),
    "shadowIgnore": ("sign", "slig", "soig"),
}

# An object group of a shape (`iog.og[2]`), or that of its faces in no
# shading group (`ciog.cog[0]`)
_GROUP = re.compile(r"c?iog(?:\[\d+\])?\.(c?og)\[(\d+)\]")

_LINK_MULTIS = frozenset(multi for multi, _, _ in _LINKS.values())


class Wiring:
    """The connections of a scene, each end bound to its node. Maya's own
    between its default nodes come first, then those of the file in order."""

    def __init__(self, names: Names, before: Wiring | None = None) -> None:
        """`before` is the wiring to read again, whose elements of multis
        keep their numbers."""
        self.names = names
        # The time `getAttr -time` asks at, in the scene's unit
        self.time: float | None = None
        # What is being worked out, to tell a cycle
        self._working: set[tuple[Any, ...]] = set()
        self.held = HeldValues()
        self.selected_keys = SelectedKeys()
        # What was worked out since the last change, by what it is
        self._worked: dict[tuple[Any, ...], Any] = {}
        self._worked_at: tuple[int, int, int, float | None] = (0, 0, 0, None)
        self._changes = 0
        # What was read of the records of nodes since the last edit
        self._kept: dict[tuple[int, str], Any] = {}
        self._kept_at = 0
        self.links: list[tuple[Plug, Plug]] = []
        # The places in `links` of the connections of each node and of each
        # plug, those of one plug in Maya's order
        self._by_node: dict[int, list[int]] = {}
        self._by_plug: dict[tuple[int, int, str], list[int]] = {}
        # The records of the connections the file stores, by place in `links`
        self._records: dict[int, ConnectionRecord] = {}
        # Elements taken in each multi and the highest one, for the next one
        self._used: dict[tuple[int, str], set[int]] = {}
        self._highest: dict[tuple[int, str], int] = {}
        # The number `-nextAvailable` gave each connection before, by record
        numbers: dict[int, str] = {}
        if before is not None:
            self.held = before.held
            self.selected_keys = before.selected_keys
            for position, record in before._records.items():
                if record.next_available:
                    numbers[id(record)] = before.links[position][1].attribute
        # The highest object group each shape has had in `og` and in `cog`,
        # by the shape's id
        self.groups: dict[tuple[int, str], int] = {}
        scene = names.scene
        # Files name the same nodes connection after connection
        named: dict[str, Named | None] = {}
        records = []
        stored = set()
        links = scene._storage.links()
        for record in links:
            if isinstance(record, RelationshipRecord):
                continue
            source_name, destination_name = record.source, record.destination
            records.append((record, source_name, destination_name))
            stored.add((source_name.lstrip(":"), destination_name.lstrip(":")))
        for source_name, destination_name in default_connections(scene.version):
            source = self.plug(source_name)
            destination = self.plug(destination_name)
            stored_names = (
                f"{source.node.name}.{source.attribute}",
                f"{destination.node.name}.{destination.attribute}",
            )
            if stored_names not in stored:
                self._add(source, destination, False)
        found: dict[int, tuple[Plug, Plug, bool]] = {}
        for record, source_name, destination_name in records:
            source = self._plug(source_name, named)
            destination = self._plug(destination_name, named)
            if source is not None and destination is not None:
                next_available = record.next_available
                number = numbers.get(id(record), "") if next_available else ""
                if number.rpartition("[")[0] == destination.attribute:
                    self._take_named(destination.node, number)
                    destination = destination._replace(attribute=number)
                    next_available = False
                found[id(record)] = (source, destination, next_available)
        for record in links:
            if isinstance(record, RelationshipRecord):
                self.relate(record, named)
            elif id(record) in found:
                self._records[self._add(*found[id(record)])] = record
        self.held.check(self)

    def relate(
        self, relationship: RelationshipRecord, named: dict[str, Named | None]
    ) -> None:
        """Take in a light link as the connections Maya shows for it."""
        attributes = _LINKS.get(relationship.kind)
        linker = self._plug(relationship.node, named)
        if attributes is None or linker is None or len(relationship.plugs) != 2:
            return
        multi, light, linked = attributes
        # The first free element, one a deleted light link left included
        taken = self._used.get((id(linker.node), multi), set())
        index = 0
        while index in taken:
            index += 1
        self._take(linker.node, multi, index)
        # `relationship` names the object then the light
        for name, attribute in zip(relationship.plugs, (linked, light)):
            try:
                source = self.plug(name)
            except ValueError:
                # A node outside the file
                continue
            end = linker._replace(attribute=f"{multi}[{index}].{attribute}")
            self._add(source, end, False)

    def _take(self, node: Node, attribute: str, index: int) -> None:
        """Take an element of a multi."""
        key = (id(node), attribute)
        self._used.setdefault(key, set()).add(index)
        self._highest[key] = max(index, self._highest.get(key, index))

    def _take_named(self, node: Node, attribute: str) -> None:
        """Take the element of a multi a plug is, if it is one."""
        if attribute.endswith("]"):
            base, _, index_text = attribute[:-1].rpartition("[")
            if index_text.isdigit():
                self._take(node, base, int(index_text))

    def free_element(self, node: Node, attribute: str) -> int:
        """The element after the highest one connected in a multi."""
        return self._highest.get((id(node), attribute), -1) + 1

    def _free(self, node: Node, attribute: str, index: int) -> None:
        """Free an element of a multi."""
        key = (id(node), attribute)
        taken = self._used.get(key, set())
        taken.discard(index)
        if index == self._highest.get(key):
            self._highest[key] = max(taken, default=-1)

    def _add(self, source: Plug, destination: Plug, next_available: bool) -> int:
        attribute = destination.attribute
        if next_available:
            # The one after the highest element taken
            index = self.free_element(destination.node, attribute)
            destination = destination._replace(attribute=f"{attribute}[{index}]")
        self._take_named(destination.node, destination.attribute)
        if "og[" in source.attribute:
            group = _GROUP.fullmatch(source.attribute)
            if group is not None:
                key = (id(source.node), group.group(1))
                number = int(group.group(2))
                self.groups[key] = max(number, self.groups.get(key, number))
        position = len(self.links)
        self.links.append((source, destination))
        self._list(source, position)
        self._list(destination, position, source.node is destination.node)
        return position

    def _list(self, plug: Plug, position: int, there: bool = False) -> None:
        """List a connection among those of a plug, and of its node unless it
        is there. Maya lists the second one of a plug before the first,
        whichever way they go, the next ones after both."""
        key = (id(plug.node), plug.instance, plug.attribute)
        others = self._by_plug.setdefault(key, [])
        listed = self._by_node.setdefault(id(plug.node), [])
        if len(others) == 1:
            if not there:
                listed.insert(listed.index(others[0]), position)
            others.insert(0, position)
        else:
            if not there:
                listed.append(position)
            others.append(position)

    def _unlist(self, plug: Plug, position: int, there: bool = False) -> None:
        """Take a connection out of those of a plug, and of its node unless it
        stays there."""
        key = (id(plug.node), plug.instance, plug.attribute)
        self._by_plug[key].remove(position)
        if not there:
            self._by_node[id(plug.node)].remove(position)

    def connect(
        self, source: Plug, destination: Plug, next_available: bool = False
    ) -> None:
        """Connect two plugs in the file, with no check."""
        record = self.names.scene._connect(source, destination, next_available)
        self._records[self._add(source, destination, next_available)] = record
        self._changed(destination)

    def drop(self, position: int) -> None:
        """Leave out the connection at `position`, which the file lost."""
        source, destination = self.links[position]
        self._unlist(source, position)
        self._unlist(destination, position, source.node is destination.node)
        self._records.pop(position, None)
        element = destination.attribute
        if element.partition("[")[0] in _LINK_MULTIS:
            # A light link goes with its element, which a new one takes again
            element = element.partition(".")[0]
        base, _, index = element[:-1].rpartition("[")
        if element.endswith("]") and index.isdigit():
            self._free(destination.node, base, int(index))
        self._changed(destination)

    def cut(self, positions: list[int]) -> None:
        """Remove the connections at some positions, from the file too."""
        records = []
        for position in positions:
            record = self.record(position)
            if record is not None:
                records.append(record)
        for position in positions:
            self.drop(position)
        self.names.scene._disconnect_all(records)

    def redrive(self, position: int, source: Plug) -> None:
        """Take in the source of the connection at `position`, connected again
        or another one."""
        old, destination = self.links[position]
        self.links[position] = (source, destination)
        self._unlist(old, position, old.node is destination.node)
        self._list(source, position, source.node is destination.node)
        self._changed(destination)

    def _changed(self, destination: Plug) -> None:
        """Forget what was worked out through a plug driven otherwise."""
        self._changes += 1
        self.held.rewired(destination.node, destination.attribute)

    def entries(self, node: Node) -> list[tuple[int, Plug, Plug]]:
        """The connections from or to `node` with their place, in file order
        but for those of one plug, which come in Maya's."""
        found = []
        for position in self._by_node.get(id(node), []):
            source, destination = self.links[position]
            found.append((position, source, destination))
        return found

    def kept(self, node: Node, part: str, work: Callable[[], Any]) -> Any:
        """What `work` reads of the records of a node alone, kept until the
        next edit whatever the time asked."""
        edits = self.names.scene._edits
        if edits != self._kept_at:
            self._kept.clear()
            self._kept_at = edits
        key = (id(node), part)
        if key not in self._kept:
            self._kept[key] = work()
        return self._kept[key]

    def once(self, node: Node, part: str, work: Callable[[], Any]) -> Any:
        """What `work` gives for a part of a node, worked out once until
        something changes."""
        key = (id(node), part)
        edits = self.names.scene._edits
        now = (edits, self._changes, self.held.changes, self.time)
        if now != self._worked_at:
            self._worked.clear()
            self._worked_at = now
        if key in self._worked:
            found = self._worked[key]
            if isinstance(found, NotImplementedError):
                raise NotImplementedError(*found.args)
            return found
        if key in self._working:
            # Maya then gives what it computed last
            raise NotImplementedError(f"{node.name}, which drives what it reads")
        self._working.add(key)
        try:
            found = work()
        except NotImplementedError as problem:
            # The error with no traceback, which would keep every frame alive
            self._worked[key] = NotImplementedError(*problem.args)
            raise
        finally:
            self._working.discard(key)
        self._worked[key] = found
        return found

    def ends(self, node: Node) -> tuple[list[Plug], list[Plug]]:
        """The plugs of other nodes that drive `node`, and those it drives."""
        sources = []
        destinations = []
        for _, source, destination in self.entries(node):
            if destination.node is node and source.node is not node:
                sources.append(source)
            elif source.node is node and destination.node is not node:
                destinations.append(destination)
        return sources, destinations

    def driver(self, node: Node, *attributes: str) -> Plug | None:
        """The first plug connected into a plug of `node` stored by one of
        the names `attributes`."""
        for _, source, destination in self.entries(node):
            if destination.node is node and destination.attribute in attributes:
                return source
        return None

    def into(self, attribute: Attribute) -> tuple[int, Plug] | None:
        """The connection into exactly this plug, its place and the plug
        that drives it."""
        node = attribute.node
        for position, source, destination in self.entries(node):
            if destination.node is not node:
                continue
            try:
                path = node._plug_path(instanced(destination))
            except ValueError:  # a name no attribute can have
                continue
            if path == attribute._path:
                return position, source
        return None

    def sources(self, node: Node, attribute: str) -> dict[int, Plug]:
        """The plugs connected into the elements of a multi, by index, or into
        a plug, at index 0. `attribute` is the short name of the multi, then
        of the child of each that is connected, `tg.tpm`."""
        multi, _, child = attribute.partition(".")
        found = {}
        for _, source, destination in self.entries(node):
            if destination.node is not node:
                continue
            head, bracket, rest = instanced(destination).partition("[")
            if head != multi:
                continue
            index, _, tail = rest.partition("]")
            if not bracket:
                found[0] = source
            elif tail.lstrip(".") == child:
                found[int(index)] = source
        return found

    def taker(self, node: Node, kind: str) -> Node | None:
        """The first node of a type that a plug of `node` is connected into."""
        for _, source, destination in self.entries(node):
            if source.node is node and destination.node.type == kind:
                return destination.node
        return None

    def record(self, position: int) -> ConnectionRecord | None:
        """The record of the connection at `position`, None for one Maya
        makes itself and for a relationship."""
        return self._records.get(position)

    def _plug(self, text: str, named: dict[str, Named | None]) -> Plug | None:
        """The plug a file names, `named` holding the nodes found by name."""
        node_name, _, attribute = text.partition(".")
        if node_name not in named:
            found = self.names.find(node_name)
            named[node_name] = found[0] if found else None
        found_node = named[node_name]
        if found_node is None:
            return None
        return plug_at(found_node[0], found_node[1], attribute)

    def plug(self, text: str) -> Plug:
        """The plug a command names, attributes by short or long name."""
        node_name, _, attribute = text.partition(".")
        check_plug(text)
        node, path = owner(self.names, node_name, attribute)
        if attribute and node._specs() and not has_attribute(node, attribute):
            attribute = unaliased(node, attribute)
        # A node of a type with no known attribute may have any
        if attribute and node._specs():
            if not (has_attribute(node, attribute) and indexed(node, attribute)):
                raise ValueError(f"No object matches name: {text}")
        short = node._short_name(attribute)
        *parents, leaf = short.split(".")
        if parents:
            # Connections go by the path files write (`t.tx` > `tx`)
            specs = node._specs()
            kept = [p for p in parents if "[" in p or specs[p].multi]
            short = ".".join((*kept, leaf))
        return plug_at(node, path, short)

    def name(self, plug: Plug, indexed: bool = False, full: bool = False) -> str:
        """The name Maya gives a plug, the node then long attribute names.
        With `full` a DAG node goes by its path."""
        node = plug.node
        attribute = plug_key(plug) if indexed else plug.attribute
        attribute = long_name(node, attribute)
        # With the instance in the index, the node goes by its first path
        path = None if indexed else plug.path
        name = _node_name(self.names, node, path, full)
        return f"{name}.{attribute}"

    def same(self, plug: Plug, other: Plug) -> bool:
        return plug.node is other.node and plug_key(plug) == plug_key(other)


def _node_name(names: Names, node: Node, path: str | None, full: bool) -> str:
    """The shortest unique name of a node, or with `full` its path."""
    if full and node.is_dag:
        return path or node.path
    return names.name(node, path)


def _within(plug: Plug, asked: Plug) -> bool:
    """Whether `plug` is the plug asked. A node answers for all its plugs
    and a multi for its elements and what is under them, but a compound not
    for its children."""
    if not asked.attribute:
        return True
    held = plug_key(plug)
    wanted = instanced(asked)
    if len(asked.node.paths if asked.node.is_dag else []) > 1:
        # An instanced node, the path asked tells the element
        wanted = plug_key(asked)
    return held == wanted or held.startswith(f"{wanted}[")


# The node types Maya puts between plugs of different units
CONVERSIONS = frozenset(
    ("unitConversion", "timeToUnitConversion", "unitToTimeConversion")
)


def first_sides(wiring: Wiring, plug: Attribute) -> list[Attribute]:
    """The first input of each `pairBlend` behind a plug, from the one that
    drives it."""
    sides = []
    found = wiring.into(plug)
    while found is not None and found[1].node.type == "pairBlend":
        output = leaf_name(found[1].attribute)
        sides.append(found[1].node.attr(f"i{output[1:]}1"))
        found = wiring.into(sides[-1])
    return sides


def curve_or_none(wiring: Wiring, plug: Attribute) -> bool:
    """Whether nothing else than a curve drives a plug."""
    found = wiring.into(plug)
    return found is None or is_a(found[1].node, "animCurve")


def key_plug(wiring: Wiring, plug: Attribute) -> Attribute:
    """The plug that takes the keys of a plug, the first input of the last
    `pairBlend` behind it unless something else than a curve drives it."""
    sides = first_sides(wiring, plug)
    return sides[-1] if sides and curve_or_none(wiring, sides[-1]) else plug


def before_conversion(wiring: Wiring, source: Plug) -> Plug:
    """The plug a conversion node converts, else the plug itself."""
    if source.node.type in CONVERSIONS:
        return wiring.driver(source.node, "i", "input") or source
    return source


def adder(wiring: Wiring, plug: Attribute) -> Node | None:
    """The `blendWeighted` that drives a plug."""
    found = wiring.into(plug)
    if found is None:
        return None
    node = before_conversion(wiring, found[1]).node
    return node if node.type == "blendWeighted" else None


_CONNECTIONS_FLAGS = (
    "source",
    "destination",
    "plugs",
    "connections",
    "shapes",
    "type",
    "exactType",
    "skipConversionNodes",
    "fullNodeName",
)


def in_component_sets(wiring: Wiring, node: Node) -> bool:
    """Whether components of the shape are members of sets."""
    for _, source, _ in wiring.entries(node):
        if source.node is node and ".og[" in instanced(source):
            return True
    return False


def list_connections(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    check_flags("listConnections", flags, _CONNECTIONS_FLAGS)
    names = wiring.names
    # Each asked plug, the plug at the other end, and whether it is the source
    pairs: list[tuple[Plug, Plug, bool]] = []
    asked_plugs = [wiring.plug(name) for name in strings(args)]
    for asked in asked_plugs:
        # Maya lists the connections plug by plug, in the order the plugs
        # were first connected, those from a plug before the one into it
        by_plug: dict[str, list[tuple[Plug, Plug, bool]]] = {}
        for _, source, destination in wiring.entries(asked.node):
            if source.node is asked.node:
                if _within(source, asked) and flags.get("destination", True):
                    pair = (source, destination, False)
                    by_plug.setdefault(plug_key(source), []).append(pair)
            if destination.node is asked.node:
                if _within(destination, asked) and flags.get("source", True):
                    pair = (destination, source, True)
                    by_plug.setdefault(plug_key(destination), []).append(pair)
        for key in connected_plugs(wiring, asked.node):
            pairs += sorted(by_plug.get(key, []), key=lambda pair: pair[2])
    if not asked_plugs:
        log.warning("No objects specified that can have connections.")
    types = strings((flags["type"],)) if "type" in flags else []
    if flags.get("skipConversionNodes"):
        skipped = []
        for plug, other, is_source in pairs:
            for beyond in _beyond(wiring, other, is_source):
                skipped.append((plug, beyond, is_source))
        pairs = skipped
    full = bool(flags.get("fullNodeName"))
    listed = []
    for plug, other, _ in pairs:
        node = other.node
        if types and flags.get("exactType") and node.type not in types:
            continue
        if types and not any(is_a(node, node_type) for node_type in types):
            continue
        if flags.get("connections"):
            listed.append(_listed(wiring, plug, full))
        if flags.get("plugs"):
            listed.append(_listed(wiring, other, full))
        elif node._is_shape and not flags.get("shapes"):
            # A shape goes by its transform, unless `shapes` asks for it
            parents = names.find(parent_path(other.path))
            holder, path = parents[0] if parents else (node, None)
            listed.append(_node_name(names, holder, path, full))
        else:
            listed.append(_node_name(names, node, other.path, full))
    return listed or None


def _by_alias(node: Node, name: str) -> str:
    """The name of a plug with its alias in place of the attribute, when it
    has one."""
    node_name, _, attribute = name.partition(".")
    for alias, target in node.aliases().items():
        if target == attribute:
            return f"{node_name}.{alias}"
    return name


def _listed(wiring: Wiring, plug: Plug, full: bool = False) -> str:
    """The name `listConnections` gives a plug, by its alias on a node that
    is not in the DAG."""
    name = wiring.name(plug, full=full)
    return name if plug.node.is_dag else _by_alias(plug.node, name)


def connected_plugs(wiring: Wiring, node: Node) -> list[str]:
    """The connected plugs of a node in the order Maya lists them."""
    found: list[str] = wiring.once(node, "plugs", lambda: _in_turn(wiring, node))
    return found


def _in_turn(wiring: Wiring, node: Node) -> list[str]:
    found = []
    for position, source, destination in sorted(wiring.entries(node)):
        record = wiring.record(position)
        if source.node is node:
            found.append((record, plug_key(source)))
        if destination.node is node:
            found.append((record, plug_key(destination)))
    return node.scene._plugs_in_turn(node, found)


def _beyond(wiring: Wiring, plug: Plug, is_source: bool) -> list[Plug]:
    """The plugs a conversion node passes the connection of `plug` on to,
    from its input when `plug` is a source, else to its outputs."""
    if plug.node.type not in CONVERSIONS:
        return [plug]
    if plug.attribute not in (("o", "output") if is_source else ("i", "input")):
        # Maya lists none of the other connections of a conversion node
        return []
    sources, destinations = wiring.ends(plug.node)
    return sources if is_source else destinations


_INFO_FLAGS = (
    "isSource",
    "isDestination",
    "isExactSource",
    "isExactDestination",
    "getExactSource",
    "getExactDestination",
    "sourceFromDestination",
    "destinationFromSource",
    "isLocked",
    "getLockedAncestor",
)


def _connected_above(
    wiring: Wiring, asked: Plug
) -> tuple[list[Plug], list[Plug], Plug | None, Plug | None]:
    """The plugs that drive the plug or the nearest compound it is in that
    is driven, those driven the same way, and the plug at this end of
    each."""
    sources: list[Plug] = []
    destinations: list[Plug] = []
    driven = source_end = None
    into: dict[str, list[Plug]] = {}
    out: dict[str, list[Plug]] = {}
    for _, source, destination in wiring.entries(asked.node):
        if destination.node is asked.node:
            into.setdefault(plug_key(destination), []).append(source)
        if source.node is asked.node:
            out.setdefault(plug_key(source), []).append(destination)
    path = asked.node.attr(instanced(asked))._path
    for size in range(len(path), 0, -1):
        level = asked.node.attr(path_name(path[:size]))
        plug = Plug(asked.node, asked.instance, level.name)
        key = plug_key(plug)
        if key in into and driven is None:
            sources, driven = into[key], plug
        if key in out and source_end is None:
            destinations, source_end = out[key], plug
    return sources, destinations, driven, source_end


def connection_info(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    check_flags("connectionInfo", flags, _INFO_FLAGS)
    word = one_string(spread(wiring.names, args))
    if "." not in word:
        wiring.names.one(word)
        raise RuntimeError("The specified plug could not be found.")
    if len(flags) > 1:
        raise RuntimeError("You cannot specify more than one flag.")
    if not flags:
        raise RuntimeError("You must specify exactly one flag.")
    (flag,) = flags
    asked = wiring.plug(word)
    if flag in ("isLocked", "getLockedAncestor"):
        attribute = asked.node.attr(instanced(asked))
        level = attribute._lock_level()
        if flag == "isLocked":
            return level > 0
        if not level:
            return ""
        holder = path_name(attribute._path[:level])
        return _shown(wiring, Plug(asked.node, asked.instance, holder))
    sources, destinations, driven, source_end = _connected_above(wiring, asked)
    if flag == "isSource":
        return source_end is not None
    if flag == "isDestination":
        return driven is not None
    if flag == "isExactSource":
        return source_end is not None and wiring.same(source_end, asked)
    if flag == "isExactDestination":
        return driven is not None and wiring.same(driven, asked)
    if flag == "getExactSource":
        return "" if source_end is None else _shown(wiring, source_end)
    if flag == "getExactDestination":
        return "" if driven is None else _shown(wiring, driven)
    if flag == "sourceFromDestination":
        if driven is None:
            return ""
        source = sources[0]
        name = wiring.name(source, indexed=True)
        spec = source.node._specs().get(instanced(source).rpartition(".")[2])
        if spec is not None and spec.multi and not name.endswith("]"):
            # Maya names the element a multi connected whole gives
            name += "[0]"
        return _by_alias(source.node, name)
    if source_end is None or not wiring.same(source_end, asked):
        return []
    return [_shown(wiring, plug) for plug in destinations]


def _shown(wiring: Wiring, plug: Plug) -> str:
    return _by_alias(plug.node, wiring.name(plug, indexed=True))


def is_connected(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> bool:
    check_flags("isConnected", flags, ())
    words = strings(spread(wiring.names, args))
    if len(words) > 2:
        raise TypeError("Too many objects or values.")
    if len(words) < 2:
        raise TypeError("Not enough objects for this command (expected at least 2).")
    source_name, destination_name = words
    asked_source = wiring.plug(source_name)
    asked_destination = wiring.plug(destination_name)
    for _, source, destination in wiring.entries(asked_source.node):
        if wiring.same(source, asked_source):
            if wiring.same(destination, asked_destination):
                return True
    return False
