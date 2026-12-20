"""Commands on nodes, `ls`, `objExists`, `nodeType`, `lockNode` and `listRelatives`."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from ..attribute_paths import parse_path
from ..dag_paths import below, last_name, parent_path
from ..data.node_types import DEFAULT_NODES
from ..resolvers.attribute_names import long_attribute_name, short_attribute_name
from ..resolvers.default_nodes import default_node_names
from ..resolvers.file_attributes import maya_year, type_chain
from ..resolvers.type_details import plugin_attributes
from .flags import check_flags, strings
from .names import parses

if TYPE_CHECKING:
    from typing import Callable

    from ..models.node import Node
    from .connections import Plug, Wiring
    from .names import Named, Names

# `ls` flags that keep the nodes of a type, with that type
_KINDS = {
    "transforms": "transform",
    "shapes": "shape",
    "cameras": "camera",
    "lights": "light",
    "geometry": "geometryShape",
    "sets": "objectSet",
    "partitions": "partition",
    "references": "reference",
}
_LS_FLAGS = (
    "long",
    "showType",
    "dagObjects",
    "assemblies",
    "type",
    "exactType",
    "referencedNodes",
    "defaultNodes",
    "lockedNodes",
    "noIntermediate",
    "allPaths",
    "materials",
    "textures",
    "readOnly",
    "objectsOnly",
    "flatten",
    "uuid",
    "recursive",
    "shortNames",
    *_KINDS,
)
_UUID = re.compile(r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}")
# The names Maya gives the parts of shapes, as in `block.f[0:2]`
_COMPONENTS = frozenset(("vtx", "e", "f", "vtxFace", "map", "cv", "ep", "pt"))
_RANGE = re.compile(r"\[([0-9]+):([0-9]+)\]$")


def is_a(node: Node, node_type: str) -> bool:
    """Whether the node is of `node_type` or of a type that inherits it."""
    if node_type == "transform":
        return node.is_transform
    if node_type == "dagNode":
        return node.is_dag
    return node_type in type_chain(node.type, node.scene.version)


def _children(node: Node, path: str) -> list[Named]:
    return [
        (child, below(path, node._is_shape) + child.name) for child in node.children
    ]


def _hierarchy(roots: list[Named]) -> list[Named]:
    """The nodes and what is under them, each node once, parents first.
    `ls -dagObjects` stops at shapes, it leaves out the nodes under them."""
    found = []
    seen = set()
    # Walk without recursing, rigs nest joints hundreds of levels deep
    stack = list(reversed(roots))
    while stack:
        node, path = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        found.append((node, path))
        if not node._is_shape:
            stack += reversed(_children(node, path))
    return found


def _descendants(node: Node, path: str) -> list[Named]:
    """What is under the node, the deepest first, as `listRelatives
    -allDescendents` lists it. The nodes under a shape are left out, but for
    the shape asked."""
    found = []
    stack = _children(node, path)
    while stack:
        child, child_path = stack.pop()
        found.append((child, child_path))
        if not child._is_shape:
            stack += _children(child, child_path)
    found.reverse()
    return found


def _listed(wiring: Wiring | None, name: str, attribute: str) -> set[int]:
    """The nodes connected to one of Maya's default lists, by `id`. Maya
    takes its materials and textures from these lists, whatever their types."""
    assert wiring is not None  # given with the flags that read the lists
    holder, _ = wiring.names.one(name)
    found = set()
    for _, source, destination in wiring.entries(holder):
        if destination.node is not holder:
            continue
        if destination.attribute.partition("[")[0] == attribute:
            found.add(id(source.node))
    return found


def ls(
    names: Names,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    wiring: Wiring | None = None,
) -> list[str]:
    """`wiring` is needed for the `materials` and `textures` flags only."""
    check_flags("ls", flags, _LS_FLAGS)
    patterns = strings(args)
    if any("." in pattern for pattern in patterns):
        return _ls_parts(names, patterns, flags)
    found: list[Named] = []
    if patterns:
        for pattern in patterns:
            if _UUID.fullmatch(pattern):
                found += _with_uuid(names, pattern)
                continue
            if not parses(pattern):
                raise RuntimeError(f"Syntax error: {pattern}")
            found += names.find(pattern, bool(flags.get("recursive")))
    else:
        for node in names.nodes:
            found.append((node, node.path if node.is_dag else node.name))
    if flags.get("dagObjects"):
        if not patterns:
            found = [(n, p) for n, p in found if n.is_dag and n.parent_name is None]
            # The world lists last what was put under it since the file was read
            found.sort(key=lambda named: names.scene._attachment(named[0]))
        # An instanced node goes by its first path, whichever parent led to it
        found = [(node, node.path) for node, _ in _hierarchy(found)]
    types = []
    for flag in ("type", "exactType"):
        if flag in flags:
            types += strings((flags[flag],))
    for flag, node_type in _KINDS.items():
        if flags.get(flag):
            types.append(node_type)
    if types and flags.get("dagObjects"):
        found = [(n, p) for n, p in found if _of_types(n, types, "exactType" in flags)]
    elif types:
        # Type after type as asked, the nodes of each by name
        kept: list[Named] = []
        for node_type in types:
            of_type = [
                (n, p)
                for n, p in found
                if _of_types(n, [node_type], "exactType" in flags)
            ]
            kept += names.sorted(of_type)
        found = []
        seen = set()
        for node, path in kept:
            if id(node) not in seen:
                seen.add(id(node))
                found.append((node, path))
    if flags.get("assemblies"):
        found = [(n, p) for n, p in found if n.is_dag and n.parent_name is None]
    if flags.get("defaultNodes"):
        defaults = set(default_node_names(names.scene.version))
        found = [(n, p) for n, p in found if n.is_default and n.name in defaults]
    if flags.get("lockedNodes"):
        found = [(n, p) for n, p in found if n.locked]
    if flags.get("materials"):
        listed = _listed(wiring, "defaultShaderList1", "s")
        found = [(n, p) for n, p in found if id(n) in listed]
    if flags.get("textures"):
        listed = _listed(wiring, "defaultTextureList1", "tx")
        found = [(n, p) for n, p in found if id(n) in listed]
    if flags.get("referencedNodes") or flags.get("readOnly"):
        # References are not loaded, the file holds none of their nodes
        found = []
    if flags.get("noIntermediate"):
        found = [(n, p) for n, p in found if not _intermediate(n)]
    listed = []
    for node, path in found:
        if flags.get("uuid"):
            if node.uuid is None:
                # Maya draws one each session for a node the file does not store
                raise NotImplementedError(f"the UUID of {node.name}")
            listed.append(node.uuid)
        else:
            listed.append(path if flags.get("long") else names.name(node, path))
        if flags.get("showType"):
            listed.append(node.type)
    return listed


def _with_uuid(names: Names, uuid: str) -> list[Named]:
    node = names.with_uuid(uuid)
    if node is None:
        # Maya reads a UUID no node has as a name, which it cannot parse
        raise RuntimeError(f"Syntax error: {uuid}")
    return [(node, node.path if node.is_dag else node.name)]


def _ls_parts(names: Names, given: list[str], flags: dict[str, Any]) -> list[str]:
    """`ls` of names with plugs or components, which come back as given,
    the node first by Maya's name for it. `objectsOnly` gives the node of a
    plug and the shape of a component, `flatten` splits component ranges.
    Maya 2025 gives a node `objectsOnly` finds again once, Maya 2022 each
    time. Maya 2023 and 2024 were not measured and go by Maya 2022."""
    if set(flags) - {"long", "objectsOnly", "flatten"}:
        raise NotImplementedError(f"ls of plugs with {sorted(flags)}")
    once = maya_year(names.scene.version) >= 2025
    listed: list[str] = []
    seen = set()
    for text in given:
        node_name, dot, rest = text.partition(".")
        if not parses(node_name) or "*" in node_name or "?" in node_name:
            raise NotImplementedError(f"ls of {text}")
        node, path = names.one(node_name)
        prefix = path if flags.get("long") else names.name(node, path)
        part = rest.partition("[")[0].partition(".")[0]
        if not dot:
            entries = [prefix]
        elif has_attribute(node, part):
            entries = [prefix] if flags.get("objectsOnly") else [f"{prefix}.{rest}"]
        elif part in _COMPONENTS:
            shape = _component_shape(names, node, path)
            if flags.get("objectsOnly"):
                entries = [names.name(*shape) if not flags.get("long") else shape[1]]
            elif flags.get("flatten"):
                entries = [f"{prefix}.{item}" for item in _flattened(rest)]
            else:
                entries = [f"{prefix}.{rest}"]
        else:
            raise NotImplementedError(f"ls of {text}")
        for entry in entries:
            if flags.get("objectsOnly") and entry in seen and once:
                continue
            seen.add(entry)
            listed.append(entry)
    return listed


def _component_shape(names: Names, node: Node, path: str) -> Named:
    """The shape a component named on its node belongs to, the node itself
    for a shape, the one shape of a transform otherwise."""
    if node._is_shape:
        return node, path
    shapes = [(n, p) for n, p in _children(node, path) if n._is_shape]
    if len(shapes) != 1:
        raise NotImplementedError(f"components of {path}, which has no one shape")
    return shapes[0]


def _flattened(component: str) -> list[str]:
    """`f[0:2]` as `f[0]`, `f[1]`, `f[2]`."""
    match = _RANGE.search(component)
    if match is None:
        return [component]
    head = component[: match.start()]
    first, last = int(match.group(1)), int(match.group(2))
    return [f"{head}[{index}]" for index in range(first, last + 1)]


def object_type(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("objectType", flags, ("isType", "isAType"))
    node = _typed(names, args)
    if "isType" in flags:
        return node.type == flags["isType"]
    if "isAType" in flags:
        return is_a(node, flags["isAType"])
    return node.type


def _of_types(node: Node, types: list[str], exact: bool) -> bool:
    if exact:
        return node.type in types
    return any(is_a(node, node_type) for node_type in types)


def _intermediate(node: Node) -> bool:
    return node._is_shape and bool(node.attr("intermediateObject").value)


def absent_attributes(node: Node) -> set[str]:
    """Short names of the attributes plugins add to the type of the node,
    for the plugins the scene does not require. Maya has them once the
    plugin is loaded."""
    required = {plugin.name for plugin in node.scene.plugins}
    absent = set()
    added = plugin_attributes(node.type, node.scene.version)
    for short_name, plugin in added.items():
        if plugin not in required:
            absent.add(short_name)
    return absent


def has_attribute(node: Node, attribute: str) -> bool:
    """Whether the node has the attribute, named by short or long names."""
    specs = node._specs()
    short = short_attribute_name(node.type, attribute, node._added_names)
    try:
        path = parse_path(short)
    except ValueError:
        return False
    absent = absent_attributes(node)
    return all(name in specs and name not in absent for name, _ in path)


def having(names: Names, node_name: str, attribute: str) -> list[Named]:
    """The nodes `node_name` names that have the attribute."""
    found = []
    for named in names.find(node_name):
        if attribute and has_attribute(named[0], attribute):
            found.append(named)
    return found


def owner(names: Names, node_name: str, attribute: str) -> Named:
    """The node a plug names. Of the nodes that share the name, Maya takes
    the one that has the attribute."""
    try:
        return names.one(node_name)
    except ValueError:
        found = having(names, node_name, attribute)
        if len(found) != 1:
            raise
        return found[0]


def long_name(node: Node, attribute: str) -> str:
    """`attribute` of the node by long names."""
    added = {short: long for long, short in node._added_names.items()}
    return long_attribute_name(node.type, attribute, added)


def obj_exists(names: Names, args: tuple[Any, ...]) -> bool:
    (name,) = strings(args)
    node_name, _, attribute = name.partition(".")
    found = names.find(node_name)
    if not attribute:
        return bool(found)
    return any(has_attribute(node, attribute) for node, _ in found)


def _typed(names: Names, args: tuple[Any, ...]) -> Node:
    """The one node `nodeType` and `objectType` name."""
    (name,) = strings(args)
    try:
        return names.one(name)[0]
    except (ValueError, TypeError) as error:
        # Maya raises RuntimeError here, where most commands raise ValueError
        raise RuntimeError(str(error)) from None


def node_type(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("nodeType", flags, ("inherited",))
    node = _typed(names, args)
    if flags.get("inherited"):
        return list(reversed(type_chain(node.type, node.scene.version)))
    return node.type


def lock_node(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> list[bool]:
    check_flags("lockNode", flags, ("lock",))
    found = []
    for name in strings(args):
        for node, _ in names.pick(name):
            found.append(node.locked)
    return found


_RELATIVES_FLAGS = (
    "children",
    "parent",
    "allParents",
    "shapes",
    "allDescendents",
    "fullPath",
    "path",
    "type",
    "noIntermediate",
)


def is_member(plug: Plug) -> bool:
    """Whether a plug connected to the DAG members of a set makes its node a
    member, an object group of the node."""
    first = plug.attribute.partition("[")[0].partition(".")[0]
    node = plug.node
    return short_attribute_name(node.type, first, node._added_names) == "iog"


def is_startup(node: Node) -> bool:
    """Whether the node is one of those Maya makes with every scene, which
    `rename` and `delete` leave."""
    return node.is_default or DEFAULT_NODES.get(node.name) == node.type


def makes_member(source: Plug, destination: Plug) -> bool:
    """Whether a connection makes its source's node a member of the set it
    goes to, from an object group into `dagSetMembers`, or into
    `dnSetMembers`."""
    first = destination.attribute.partition(".")[0].partition("[")[0]
    return first == "dnsm" or (first == "dsm" and is_member(source))


def _members(wiring: Wiring, node: Node) -> tuple[list[Named], list[Named]]:
    """The DAG nodes that are members of a set, then the shapes that are
    members by some of their components."""
    whole, partly = [], []
    for _, source, destination in wiring.entries(node):
        if destination.node is not node or not source.node.is_dag:
            continue
        if destination.attribute.partition("[")[0] != "dsm":
            continue
        if not is_member(source):
            continue
        named = (source.node, source.path)
        (partly if "." in source.attribute else whole).append(named)
    return whole, partly


def list_relatives(
    names: Names,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    wiring: Callable[[], Wiring],
) -> list[str] | None:
    """`wiring` is read for the relatives of a set only."""
    check_flags("listRelatives", flags, _RELATIVES_FLAGS)
    found: list[Named] = []
    asked = []
    for name in strings(args):
        for node, path in names.pick(name):
            if node.is_dag or not is_a(node, "objectSet"):
                asked.append((node, path))
                continue
            # Maya takes a set for its members, and components for their shape
            whole, partly = _members(wiring(), node)
            asked += whole
            if flags.get("parent") or flags.get("allParents"):
                found += partly
    for node, path in asked:
        if flags.get("allParents"):
            for node_path in node.paths if node.is_dag else []:
                found += names.find(parent_path(node_path))
        elif flags.get("parent"):
            found += names.find(parent_path(path))
        elif flags.get("allDescendents"):
            found += _descendants(node, path)
        else:
            found += _children(node, path)
    if flags.get("shapes"):
        found = [(n, p) for n, p in found if n._is_shape]
    if "type" in flags:
        types = strings((flags["type"],))
        found = [(n, p) for n, p in found if any(is_a(n, t) for t in types)]
    if flags.get("noIntermediate"):
        found = [(n, p) for n, p in found if not _intermediate(n)]
    listed = []
    for node, path in found:
        if flags.get("fullPath"):
            listed.append(path)
        elif flags.get("path"):
            listed.append(names.name(node, path))
        else:
            # The name alone, even when other nodes share it
            listed.append(last_name(path))
    return listed or None
