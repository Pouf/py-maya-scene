"""Commands on connections, `listConnections`, `connectionInfo` and `isConnected`."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, NamedTuple

from ..attribute_paths import leaf_name, root_name
from ..dag_paths import parent_path
from ..models.attribute import full_path
from ..resolvers.attribute_names import short_attribute_name
from ..resolvers.default_nodes import default_connections
from ..resolvers.type_details import attribute_details
from .flags import check_flags, strings
from .nodes import (
    _intermediate,
    check_plug,
    has_attribute,
    indexed,
    is_a,
    long_name,
    makes_member,
    owner,
    per_instance,
    unaliased,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..storage.base import ConnectionRecord, RelationshipRecord
    from .names import Named, Names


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
        instance = paths.index(path) if path in paths else 0
    return Plug(node, instance, attribute)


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


def _indexed(plug: Plug) -> str:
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

_LINK_MULTIS = frozenset(multi for multi, _, _ in _LINKS.values())


class Wiring:
    """The connections of a scene, each end bound to its node. Maya's own
    between its default nodes come first, then those of the file in order."""

    def __init__(self, names: Names) -> None:
        self.names = names
        # The time `getAttr -time` asks at, in the scene's unit
        self.time: float | None = None
        # The constraints being computed, to tell a cycle
        self.computing: set[int] = set()
        self.links: list[tuple[Plug, Plug]] = []
        self._by_node: dict[int, list[int]] = {}
        # The records of the connections the file stores, by place in `links`
        self._records: dict[int, ConnectionRecord] = {}
        # Elements taken in each multi, for `-nextAvailable`
        self._used: dict[tuple[int, str], set[int]] = {}
        scene = names.scene
        # Files name the same nodes connection after connection
        named: dict[str, Named | None] = {}
        records = []
        stored = set()
        for record in scene._storage.connections():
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
        for record, source_name, destination_name in records:
            source = self._plug(source_name, named)
            destination = self._plug(destination_name, named)
            if source is not None and destination is not None:
                position = self._add(source, destination, record.next_available)
                self._records[position] = record
        for relationship in scene._storage.relationships():
            self.relate(relationship, named)

    def relate(
        self, relationship: RelationshipRecord, named: dict[str, Named | None]
    ) -> None:
        """Take in a light link as the connections Maya shows for it."""
        attributes = _LINKS.get(relationship.kind)
        linker = self._plug(relationship.node, named)
        if attributes is None or linker is None or len(relationship.plugs) != 2:
            return
        multi, light, linked = attributes
        index = self._next(linker.node, multi)
        # `relationship` names the object then the light
        for name, attribute in zip(relationship.plugs, (linked, light)):
            try:
                source = self.plug(name)
            except ValueError:
                # A node outside the file
                continue
            end = linker._replace(attribute=f"{multi}[{index}].{attribute}")
            self._add(source, end, False)

    def _next(self, node: Node, attribute: str) -> int:
        """Take the first free element of a multi."""
        taken = self._used.setdefault((id(node), attribute), set())
        index = 0
        while index in taken:
            index += 1
        taken.add(index)
        return index

    def _add(self, source: Plug, destination: Plug, next_available: bool) -> int:
        attribute = destination.attribute
        if next_available:
            index = self._next(destination.node, attribute)
            destination = destination._replace(attribute=f"{attribute}[{index}]")
        elif attribute.endswith("]"):
            base, _, index_text = attribute[:-1].rpartition("[")
            if index_text.isdigit():
                key = (id(destination.node), base)
                self._used.setdefault(key, set()).add(int(index_text))
        position = len(self.links)
        self.links.append((source, destination))
        self._by_node.setdefault(id(source.node), []).append(position)
        if destination.node is not source.node:
            self._by_node.setdefault(id(destination.node), []).append(position)
        return position

    def add(
        self,
        source: Plug,
        destination: Plug,
        next_available: bool,
        record: ConnectionRecord,
    ) -> None:
        """Take in a connection the file just gained."""
        self._records[self._add(source, destination, next_available)] = record

    def drop(self, position: int) -> None:
        """Leave out the connection at `position`, which the file lost."""
        source, destination = self.links[position]
        self._by_node[id(source.node)].remove(position)
        if destination.node is not source.node:
            self._by_node[id(destination.node)].remove(position)
        self._records.pop(position, None)
        element = destination.attribute
        if element.partition("[")[0] in _LINK_MULTIS:
            # A light link goes with its element, which a new one takes again
            element = element.partition(".")[0]
        base, _, index = element[:-1].rpartition("[")
        if element.endswith("]") and index.isdigit():
            self._used.get((id(destination.node), base), set()).discard(int(index))

    def entries(self, node: Node) -> list[tuple[int, Plug, Plug]]:
        """The connections from or to `node` with their place, in file order."""
        found = []
        for position in self._by_node.get(id(node), []):
            source, destination = self.links[position]
            found.append((position, source, destination))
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
                driven = node.attr(instanced(destination))
            except ValueError:  # a name no attribute can have
                continue
            if driven._path == attribute._path:
                return position, source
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
        short = short_attribute_name(node.type, attribute, node._added_names)
        return plug_at(node, path, short)

    def name(self, plug: Plug, indexed: bool = False) -> str:
        """The name Maya gives a plug, the node then long attribute names."""
        node = plug.node
        attribute = _indexed(plug) if indexed else plug.attribute
        attribute = long_name(node, attribute)
        # With the instance in the index, the node goes by its first path
        path = None if indexed else plug.path
        return f"{self.names.name(node, path)}.{attribute}"

    def same(self, plug: Plug, other: Plug) -> bool:
        return plug.node is other.node and _indexed(plug) == _indexed(other)


def _within(plug: Plug, asked: Plug) -> bool:
    """Whether `plug` is the plug asked. A node answers for all its plugs
    and a multi for its elements and what is under them, but a compound not
    for its children."""
    if not asked.attribute:
        return True
    held = _indexed(plug)
    wanted = instanced(asked)
    if len(asked.node.paths if asked.node.is_dag else []) > 1:
        # An instanced node, the path asked tells the element
        wanted = _indexed(asked)
    return held == wanted or held.startswith(f"{wanted}[")


# The node types Maya puts between plugs of different units
CONVERSIONS = frozenset(
    ("unitConversion", "timeToUnitConversion", "unitToTimeConversion")
)
_CONNECTIONS_FLAGS = (
    "source",
    "destination",
    "plugs",
    "connections",
    "shapes",
    "type",
    "exactType",
    "skipConversionNodes",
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
    asked_plugs = []
    for name in strings(args):
        node_name, dot, attribute = name.partition(".")
        if "*" not in node_name and "?" not in node_name:
            asked_plugs.append(wiring.plug(name))
            continue
        # A pattern stands for each node it matches
        for _, path in names.pick(node_name):
            asked_plugs.append(wiring.plug(f"{path}{dot}{attribute}"))
    for asked in asked_plugs:
        # Maya lists the connections plug by plug, in the order the plugs
        # were first connected, those from a plug before the one into it
        by_plug: dict[str, list[tuple[Plug, Plug, bool]]] = {}
        # Every connected plug of the node has its place, listed or not
        connected = []
        for _, source, destination in wiring.entries(asked.node):
            if source.node is asked.node:
                key = _indexed(source)
                connected.append(key)
                if _within(source, asked) and flags.get("destination", True):
                    by_plug.setdefault(key, []).append((source, destination, False))
            if destination.node is asked.node:
                key = _indexed(destination)
                connected.append(key)
                if _within(destination, asked) and flags.get("source", True):
                    by_plug.setdefault(key, []).append((destination, source, True))
        for key in _plug_order(asked.node, list(dict.fromkeys(connected))):
            pairs += sorted(by_plug.get(key, []), key=lambda pair: pair[2])
    types = []
    for flag in ("type", "exactType"):
        if flag in flags:
            types += strings((flags[flag],))
    if flags.get("skipConversionNodes"):
        skipped = []
        for plug, other, is_source in pairs:
            for beyond in _beyond(wiring, other, is_source):
                skipped.append((plug, beyond, is_source))
        pairs = skipped
    listed = []
    for plug, other, _ in pairs:
        node = other.node
        if "exactType" in flags and node.type not in types:
            continue
        if "type" in flags and not any(is_a(node, node_type) for node_type in types):
            continue
        if flags.get("connections"):
            listed.append(_listed(wiring, plug))
        if flags.get("plugs"):
            listed.append(_listed(wiring, other))
        elif node._is_shape and not flags.get("shapes"):
            # A shape goes by its transform, unless `shapes` asks for it
            parents = names.find(parent_path(other.path))
            listed.append(names.name(*parents[0]) if parents else names.name(node))
        else:
            listed.append(names.name(node, other.path))
    return listed or None


def _by_alias(node: Node, name: str) -> str:
    """The name of a plug with its alias in place of the attribute, when it
    has one."""
    node_name, _, attribute = name.partition(".")
    for alias, target in node.aliases().items():
        if target == attribute:
            return f"{node_name}.{alias}"
    return name


def _listed(wiring: Wiring, plug: Plug) -> str:
    """The name `listConnections` gives a plug, by its alias on a node that
    is not in the DAG."""
    name = wiring.name(plug)
    return name if plug.node.is_dag else _by_alias(plug.node, name)


def _plug_order(node: Node, keys: list[str]) -> list[str]:
    """The plugs of a node in the order Maya lists their connections, given
    in the order they were first connected. The plugs of one attribute come
    together where the first of them came, the elements of a multi by
    index."""
    specs = node._specs()
    tops: dict[str, list[str]] = {}
    for key in keys:
        top, _ = full_path([(root_name(key), None)], specs)[0]
        tops.setdefault(top, []).append(key)
    found = []
    for together in tops.values():
        found += sorted(together, key=_indices)
    return found


def _indices(key: str) -> list[int]:
    return [int(number) for number in re.findall(r"\[(\d+)\]", key)]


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
    "sourceFromDestination",
    "destinationFromSource",
)


def connection_info(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    check_flags("connectionInfo", flags, _INFO_FLAGS)
    (name,) = strings(args)
    asked = wiring.plug(name)
    sources = []
    destinations = []
    for _, source, destination in wiring.entries(asked.node):
        if wiring.same(destination, asked):
            sources.append(source)
        if wiring.same(source, asked):
            destinations.append(destination)
    if flags.get("isSource"):
        return bool(destinations)
    if flags.get("isDestination"):
        return bool(sources)
    if flags.get("sourceFromDestination"):
        if sources:
            name = wiring.name(sources[0], indexed=True)
            spec = (
                sources[0].node._specs().get(instanced(sources[0]).rpartition(".")[2])
            )
            if spec is not None and spec.multi and not name.endswith("]"):
                # Maya names the element a multi connected whole gives
                name += "[0]"
            return _by_alias(sources[0].node, name)
        # A child of a connected compound answers with the source of its parent
        path = asked.node.attr(instanced(asked))._path
        nearest: tuple[int, Plug] | None = None
        for _, source, destination in wiring.entries(asked.node):
            if destination.node is not asked.node:
                continue
            try:
                driven = asked.node.attr(instanced(destination))._path
            except ValueError:  # a name no attribute can have
                continue
            if len(driven) < len(path) and path[: len(driven)] == driven:
                if nearest is None or len(driven) > nearest[0]:
                    nearest = (len(driven), source)
        if nearest is None:
            return ""
        return _by_alias(nearest[1].node, wiring.name(nearest[1], indexed=True))
    if flags.get("destinationFromSource"):
        found = []
        for plug in destinations:
            found.append(_by_alias(plug.node, wiring.name(plug, indexed=True)))
        return found
    raise NotImplementedError("connectionInfo with none of its query flags")


def is_connected(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> bool:
    check_flags("isConnected", flags, ())
    source_name, destination_name = strings(args)
    asked_source = wiring.plug(source_name)
    asked_destination = wiring.plug(destination_name)
    for _, source, destination in wiring.entries(asked_source.node):
        if wiring.same(source, asked_source):
            if wiring.same(destination, asked_destination):
                return True
    return False


def sets(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | int | None:
    check_flags("sets", flags, ("query", "size", "nodesOnly"))
    if not flags.get("query"):
        raise NotImplementedError("sets without query")
    (name,) = strings(args)
    if "*" in name or "?" in name:
        raise NotImplementedError(f"sets query of the pattern {name}")
    node, _ = wiring.names.picked(name)[0]
    members = members_of(wiring, node, bool(flags.get("nodesOnly")))
    if flags.get("size"):
        return len(members)
    return members or None


def members_of(wiring: Wiring, node: Node, nodes_only: bool = False) -> list[str]:
    """The members of a set as Maya names them, components on their
    transform, or with `nodes_only` that transform once."""
    names = wiring.names
    members = []
    for _, source, destination in wiring.entries(node):
        if destination.node is not node:
            continue
        if not makes_member(source, destination):
            continue
        member = source.node
        if member.type == "reference":
            # A node of a reference, which Maya has once it is loaded
            continue
        path = None
        groups, _, group = source.attribute.partition(".")
        if member.is_dag:
            # The element of `instObjGroups` tells the instance
            groups = _indexed(source._replace(attribute=groups))
            index = groups.rpartition("[")[2].rstrip("]")
            path = member.paths[int(index)] if index.isdigit() else source.path
        if not group:
            members.append(names.name(member, path))
            continue
        # An object group of a shape, whose components go by the transform
        # when it has no other child but intermediate shapes
        parents = names.find(parent_path(path or ""))
        if not parents:
            raise NotImplementedError("components of a node with no transform")
        holder = names.name(*parents[0])
        others = 0
        for child in names.scene._child_nodes(parents[0][0]):
            if child is not member and not _intermediate(child):
                others += 1
        owner_name = names.name(member, path) if others else holder
        components = None
        for record in member.attr(f"{groups}.{group}.gcl")._exact_records():
            components = record.components()
        if components is None:
            raise NotImplementedError(f"{source.attribute} holds no component list")
        if nodes_only:
            members.append(holder)
            continue
        for component in components:
            members.append(f"{owner_name}.{component}")
    if nodes_only:
        members = list(dict.fromkeys(members))
    return members
