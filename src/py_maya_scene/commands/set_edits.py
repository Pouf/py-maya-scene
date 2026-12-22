"""`sets` that makes sets and changes their members, and `shadingNode`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Tuple

from ..resolvers.default_nodes import default_connections
from ..resolvers.file_attributes import type_chain
from ..resolvers.type_details import creation
from .connections import instanced
from .connections import sets as set_members
from .edits import _new_name, _unwire, connect_attr
from .flags import check_flags, strings
from .node_edits import create_node
from .nodes import _intermediate, is_a, makes_member

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring

# Makes a node as `createNode` does, from its arguments and flags
Create = Callable[[Tuple[Any, ...], Dict[str, Any]], Optional["Node"]]

_SETS_FLAGS = (
    "query",
    "name",
    "empty",
    "renderable",
    "noSurfaceShader",
    "addElement",
    "remove",
    "forceElement",
    "include",
    "isMember",
    "clear",
    "size",
    "nodesOnly",
    "edit",
)
# The lists of Maya's default nodes `shadingNode` puts a node in, by flag
_LISTS = {
    "asShader": "defaultShaderList1.shaders",
    "asTexture": "defaultTextureList1.textures",
    "asUtility": "defaultRenderUtilityList1.utilities",
}
_EXCLUSIVE = (
    "Cannot add the following items to the set since they would break the "
    "exclusivity constraint: "
)


def _connect(wiring: Wiring, source: str, destination: str, loose: bool) -> None:
    flags = {"nextAvailable": True} if loose else {}
    connect_attr(wiring.names.scene, wiring, (source, destination), flags)


def _member_plug(wiring: Wiring, node: Node) -> str:
    """The plug that makes the node a member of a set."""
    name = wiring.names.name(node)
    return f"{name}.instObjGroups[0]" if node.is_dag else f"{name}.message"


def _memberships(
    wiring: Wiring, member: Node, holders: set[int], whole: bool = False
) -> list[int]:
    """The place of the first connection that makes `member` a member of
    each set whose id is in `holders`, as a whole object only with `whole`."""
    found: dict[int, int] = {}
    for position, source, destination in wiring.entries(member):
        if source.node is not member or id(destination.node) not in holders:
            continue
        if whole and ".og[" in instanced(source):
            continue
        if makes_member(source, destination):
            found.setdefault(id(destination.node), position)
    return list(found.values())


def _partition_sets(wiring: Wiring, holder: Node) -> list[Node]:
    """The other sets of the partition the set is in, which share no member."""
    partitions = []
    for _, source, destination in wiring.entries(holder):
        if source.node is holder and source.attribute == "pa":
            partitions.append(destination.node)
    found = []
    for partition in partitions:
        for _, source, destination in wiring.entries(partition):
            if destination.node is partition and source.node is not holder:
                found.append(source.node)
    return found


def _shaded(node: Node) -> bool:
    """Whether a shading group takes a shape, a surface or particles.
    Maya leaves out the others, measured in Maya 2025."""
    version = node.scene.version
    chain = type_chain(node.type, version)
    if "surfaceShape" in chain or "particle" in chain:
        return True
    if creation(node.type, version) is None:
        raise NotImplementedError(f"sets of a {node.type} in a shading group")
    return False


def _members(wiring: Wiring, holder: Node, words: list[str]) -> list[Node]:
    """The nodes `words` name as members of a set. A shading group takes the
    surfaces under a transform."""
    names = wiring.names
    found = []
    for word in words:
        if "." in word:
            raise NotImplementedError(f"sets of the component or plug {word}")
        node, _ = names.one(word)
        if node.is_dag and len(node.paths) > 1:
            raise NotImplementedError(f"sets of the instanced node {word}")
        if not is_a(holder, "shadingEngine"):
            found.append(node)
            continue
        for below in names.scene._subtree(node):
            if below._is_shape and not _intermediate(below) and _shaded(below):
                if len(below.paths) > 1:
                    raise NotImplementedError(
                        f"sets of the instanced node {below.name}"
                    )
                found.append(below)
    return found


def _add(
    wiring: Wiring,
    holder: Node,
    words: list[str],
    force: bool = False,
    given_order: bool = False,
) -> None:
    """Add members to a set, the last named first as `addElement` and
    `forceElement` do, in the given order as a new set takes them."""
    others = set()
    for other in _partition_sets(wiring, holder):
        others.add(id(other))
    members = _members(wiring, holder, words)
    for member in members:
        positions = _memberships(wiring, member, others)
        if positions and not force:
            raise RuntimeError(_EXCLUSIVE + wiring.names.name(member))
        for position in positions:
            _drop(wiring, position)
    for member in members if given_order else reversed(members):
        if member is holder or _memberships(wiring, member, {id(holder)}, True):
            # Maya adds a set to itself no more than a member it has
            continue
        attribute = "dagSetMembers" if member.is_dag else "dnSetMembers"
        target = f"{wiring.names.name(holder)}.{attribute}"
        _connect(wiring, _member_plug(wiring, member), target, True)


def _held(wiring: Wiring, holder: Node) -> list[int]:
    """The places of the connections that make members of a set."""
    found = []
    for position, source, destination in wiring.entries(holder):
        if destination.node is holder and makes_member(source, destination):
            found.append(position)
    return found


def _drop(wiring: Wiring, position: int) -> None:
    """Remove the connection that makes a node a member of a set."""
    destination = wiring.links[position][1]
    element = destination.node.attr(destination.attribute)
    _unwire(wiring.names.scene, wiring, position, element, keep=False)


def _create(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Node:
    names = wiring.names
    node = create_node(names.scene, names, lambda: wiring, args, flags)
    assert node is not None  # not a shared node
    return node


def _make(wiring: Wiring, words: list[str], flags: dict[str, Any]) -> str:
    if flags.get("name") is None:
        raise NotImplementedError("sets with no name")
    scene = wiring.names.scene
    # Maya leaves out a namespace the scene lacks, as `rename` does
    name = _new_name(wiring.names, str(flags["name"]))
    renderable = bool(flags.get("renderable"))
    node_type = "shadingEngine" if renderable else "objectSet"
    holder = _create(wiring, (node_type,), {"name": name})
    name = wiring.names.name(holder)
    if renderable:
        info = _create(wiring, ("materialInfo",), {})
        # In Maya's order, which `listConnections` shows
        links = [f"{name}.message", ":defaultLightSet.message"]
        wiring.relate(scene._relate("link", ":lightLinker1", links), {})
        _connect(wiring, f"{name}.message", f"{info.name}.shadingGroup", False)
        wiring.relate(scene._relate("shadowLink", ":lightLinker1", links), {})
        _connect(wiring, f"{name}.partition", "renderPartition.sets", True)
        if not flags.get("noSurfaceShader"):
            # The surface shader of a new scene
            for source, destination in default_connections(scene.version):
                if destination == "initialShadingGroup.surfaceShader":
                    _connect(wiring, source, f"{name}.surfaceShader", False)
    if not flags.get("empty"):
        if renderable and words:
            # Maya then takes the members out of their shading groups or not
            raise NotImplementedError("sets -renderable of members")
        _add(wiring, holder, words, given_order=True)
    return name


def sets(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("sets", flags, _SETS_FLAGS)
    if flags.get("query"):
        return set_members(wiring, args, flags)
    words = strings(args)
    if "isMember" in flags:
        holder, _ = wiring.names.one(str(flags["isMember"]))
        for member in _members(wiring, holder, words):
            if not _memberships(wiring, member, {id(holder)}, False):
                return False
        return True
    if "clear" in flags:
        holder, _ = wiring.names.one(str(flags["clear"]))
        for position in _held(wiring, holder):
            _drop(wiring, position)
        return wiring.names.name(holder)
    for flag, force in (
        ("addElement", False),
        ("include", False),
        ("forceElement", True),
    ):
        if flag in flags:
            holder, _ = wiring.names.one(str(flags[flag]))
            _add(wiring, holder, words, force)
            return wiring.names.name(holder)
    if "remove" in flags:
        holder, _ = wiring.names.one(str(flags["remove"]))
        for member in _members(wiring, holder, words):
            # The components of the member stay in the set
            for position in _memberships(wiring, member, {id(holder)}, True):
                _drop(wiring, position)
        return wiring.names.name(holder)
    if flags.get("edit"):
        raise NotImplementedError("sets edit with none of its handled flags")
    return _make(wiring, words, flags)


def list_sets(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    check_flags("listSets", flags, ("object", "type", "allSets"))
    if flags.get("allSets") or "object" not in flags:
        # Maya also lists the sets of its session that files do not name
        raise NotImplementedError("listSets with no object")
    kind = flags.get("type")
    if kind not in (None, 1):
        raise NotImplementedError(f"listSets of type {kind}")
    names = wiring.names
    node, _ = names.one(str(flags["object"]))
    found = []
    for _, source, destination in wiring.entries(node):
        if source.node is not node or not makes_member(source, destination):
            continue
        holder = destination.node
        if kind == 1 and not is_a(holder, "shadingEngine"):
            continue
        name = names.name(holder)
        if name not in found:
            found.append(name)
    return found or None


def shading_node(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[Node, Node]:
    """The node `shadingNode` gives, the transform of a light, and the node
    it selects, the light itself."""
    check_flags("shadingNode", flags, (*_LISTS, "asLight", "name"))
    kinds = [flag for flag in (*_LISTS, "asLight") if flags.get(flag)]
    if len(kinds) != 1:
        raise NotImplementedError(f"shadingNode with {kinds}")
    made_flags = {"name": flags["name"]} if flags.get("name") is not None else {}
    node = _create(wiring, args, made_flags)
    name = wiring.names.name(node)
    if kinds[0] in _LISTS:
        _connect(wiring, f"{name}.message", _LISTS[kinds[0]], True)
        return node, node
    holder = node.parent if node._is_shape and node.parent is not None else node
    target = "defaultLightSet.dagSetMembers"
    _connect(wiring, _member_plug(wiring, holder), target, True)
    _connect(wiring, f"{name}.lightData", "lightList1.lights", True)
    return holder, node
