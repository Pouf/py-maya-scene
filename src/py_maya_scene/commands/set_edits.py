"""`sets` that makes sets and changes their members, and `shadingNode`."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Tuple, Union

from ..resolvers.default_nodes import default_connections
from ..resolvers.file_attributes import type_chain
from ..resolvers.type_details import creation
from .attributes import get_attr
from .component_sets import (
    Components,
    add,
    connect,
    drop,
    force,
    groups_of,
    held_by,
    leave,
    leave_shading,
    picked_components,
    remove,
    shared_with,
    split,
)
from .component_sets import sets as set_members
from .components import is_component
from .connections import instanced
from .edits import named, set_attr
from .flags import COMMAND_ERROR, CONFLICTING, check_flags, no_more, single, strings
from .names import in_namespace
from .node_edits import create_named, create_node
from .nodes import (
    _intermediate,
    first_shape,
    has_attribute,
    is_a,
    long_name,
    makes_member,
    obj_exists,
    spread,
)

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from ..models.node import Node
    from .components import Counts
    from .connections import Plug, Wiring
    from .names import Names

# Makes a node as `createNode` does, from its arguments and flags
Create = Callable[[Tuple[Any, ...], Dict[str, Any]], Optional["Node"]]
# What a set takes, a whole node or components of a shape
Member = Union["Node", Components]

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


def _members(wiring: Wiring, words: list[str], shading: bool) -> list[Member]:
    """The nodes and the components `words` name as members of a set, each
    once. A shading group takes the surfaces under a transform, and faces
    only."""
    names = wiring.names
    found: list[Member] = []
    components: dict[int, Components] = {}
    known: Counts = {}
    for word in words:
        if "." in word:
            shape, kind, picked = picked_components(wiring, word, known)
            if shading and kind != "f":
                continue
            if id(shape) not in components:
                components[id(shape)] = Components(shape, {})
                found.append(components[id(shape)])
            components[id(shape)].picked.setdefault(kind, set()).update(picked)
            continue
        node, _ = names.one(word)
        if node.is_dag and len(node.paths) > 1:
            raise NotImplementedError(f"sets of the instanced node {word}")
        if not shading:
            if node not in found:
                found.append(node)
            continue
        for below in names.scene._subtree(node):
            if below._is_shape and not _intermediate(below) and _shaded(below):
                if len(below.paths) > 1:
                    raise NotImplementedError(
                        f"sets of the instanced node {below.name}"
                    )
                if below not in found:
                    found.append(below)
    return found


def _check_exclusive(
    wiring: Wiring, holder: Node, members: list[Member], others: list[Node]
) -> None:
    """Refuse members that other sets of the partition have, the last named
    first in the message."""
    shared = []
    held = {id(other) for other in others}
    for member in reversed(members):
        if isinstance(member, Components):
            shared += shared_with(wiring, member, holder, others)
        elif _memberships(wiring, member, held):
            shared.append(wiring.names.name(member))
    if shared:
        raise RuntimeError(_EXCLUSIVE + " ".join(shared))


def _check_once(wiring: Wiring, holder: Node, members: list[Member]) -> None:
    """Refuse an object given to a shading group after its own faces, both
    of which Maya then makes members."""
    faces = set()
    for member in members:
        if isinstance(member, Components):
            faces.add(id(member.shape))
        elif id(member) in faces:
            if not _memberships(wiring, member, {id(holder)}, whole=True):
                raise NotImplementedError(f"sets of {member.name} after its own faces")


def _free(wiring: Wiring, holder: Node, members: list[Member]) -> list[Member]:
    """The members `include` adds, those that no other set of the partition
    has. It leaves out a node another set has in whole or in part and the
    components others have, but those of a shape another has as a whole."""
    held = {id(other) for other in _partition_sets(wiring, holder)}
    found: list[Member] = []
    for member in members:
        if not isinstance(member, Components):
            if not _memberships(wiring, member, held):
                found.append(member)
            continue
        picked = {kind: set(indices) for kind, indices in member.picked.items()}
        for group in groups_of(wiring, member.shape):
            if id(group.holder) in held and group.kind in picked:
                picked[group.kind] -= group.picked
        picked = {kind: indices for kind, indices in picked.items() if indices}
        if picked:
            found.append(Components(member.shape, picked))
    return found


def _tell_unfit(wiring: Wiring, words: list[str], some: bool) -> None:
    """Warn of the nodes a shading group does not take, those with nothing
    under them that have no surface."""
    names = wiring.names
    unfit = []
    for word in words:
        if "." in word:
            continue
        for below in names.scene._subtree(names.one(word)[0]):
            if names.scene._child_nodes(below) or below._is_shape and _shaded(below):
                continue
            unfit.append(names.name(below))
    if unfit:
        log.warning(
            "Cannot add the following items to the set since the set has "
            "restrictions on membership: %s",
            " ".join(unfit),
        )
        if not some:
            log.warning("None of the items can be added to the set")


_CYCLE = 'Cannot add set "{}" to set "{}" as it would cause a cycle'


def _check_cycle(wiring: Wiring, holder: Node, member: Node) -> None:
    """Refuse a set that is the set it goes to, or that has it below."""
    pending = [member]
    seen = set()
    while pending:
        node = pending.pop()
        if node is holder:
            names = wiring.names
            raise RuntimeError(_CYCLE.format(names.name(member), names.name(holder)))
        if id(node) in seen:
            continue
        seen.add(id(node))
        for _, source, destination in wiring.entries(node):
            if destination.node is node and is_a(source.node, "objectSet"):
                if makes_member(source, destination):
                    pending.append(source.node)


def _add(
    wiring: Wiring,
    holder: Node,
    members: list[Member],
    forced: bool = False,
    given_order: bool = False,
) -> None:
    """Add members to a set, the last named first as `addElement` and
    `forceElement` do, in the given order as a new set takes them."""
    others = _partition_sets(wiring, holder)
    shading = is_a(holder, "shadingEngine")
    if shading:
        _check_once(wiring, holder, members)
    if others and not shading:
        for member in members:
            if isinstance(member, Components):
                raise NotImplementedError("sets of components in a partition")
    if not forced:
        _check_exclusive(wiring, holder, members, others)
    held = {id(other) for other in others}
    own = {id(holder)}
    whole: list[Node] = []
    partial: list[Components] = []
    ordered: list[Member] = []
    # Those the set has some faces of, which go last
    known: list[Member] = []
    for member in members if given_order else reversed(members):
        if isinstance(member, Components):
            partial.append(member)
        elif _memberships(wiring, member, own, True):
            continue
        else:
            whole.append(member)
            if shading and _memberships(wiring, member, own):
                known.append(member)
                continue
        ordered.append(member)
    if shading:
        # A shape named with some of its faces goes as a whole
        partial = [found for found in partial if found.shape not in whole]
        ordered = [m for m in ordered if not isinstance(m, Components) or m in partial]
    for found in partial:
        for position in _memberships(wiring, found.shape, held, True):
            # The other set keeps the faces that are not moved
            split(wiring, found.shape, wiring.links[position][1].node, position)
    for node in whole:
        for position in _memberships(wiring, node, held, True):
            drop(wiring, position)
        if shading:
            leave_shading(wiring, node)
    for member in ordered + known:
        if isinstance(member, Components):
            if not shading:
                add(wiring, holder, member)
            elif not _memberships(wiring, member.shape, own, True):
                force(wiring, holder, member.shape, member.picked["f"])
            continue
        attribute = "dagSetMembers" if member.is_dag else "dnSetMembers"
        target = f"{wiring.names.name(holder)}.{attribute}"
        connect(wiring, _member_plug(wiring, member), target, True)


def _remove(wiring: Wiring, holder: Node, members: list[Member]) -> None:
    """Take members out of a set. The components of a whole node stay in a
    set that is no shading group."""
    shading = is_a(holder, "shadingEngine")
    if shading:
        for member in reversed(members):
            if isinstance(member, Components):
                for position in _memberships(wiring, member.shape, {id(holder)}, True):
                    split(wiring, member.shape, holder, position)
    for member in members:
        if isinstance(member, Components):
            remove(wiring, holder, member)
            continue
        for position in _memberships(wiring, member, {id(holder)}, True):
            drop(wiring, position)
        if shading:
            leave(wiring, member, holder)


def _clear(wiring: Wiring, holder: Node) -> None:
    """Take every member out of a set."""
    for position, source, destination in wiring.entries(holder):
        if destination.node is holder and makes_member(source, destination):
            if ".og[" in instanced(source):
                leave(wiring, source.node, holder)
            else:
                drop(wiring, position)


def _create(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Node:
    names = wiring.names
    node = create_node(names.scene, names, lambda: wiring, args, flags)
    assert node is not None  # not a shared node
    return node


def material_info(wiring: Wiring) -> Node:
    """The node that comes with a new shading group."""
    return _create(wiring, ("materialInfo",), {})


def light_group(wiring: Wiring, holder: Node, info: Node) -> None:
    """Connect a new shading group to its `materialInfo` and light it."""
    name = wiring.names.name(holder)
    # In Maya's order, which `listConnections` shows
    links = [f"{name}.message", ":defaultLightSet.message"]
    relate = wiring.names.scene._relate
    wiring.relate(relate("link", ":lightLinker1", links), {})
    connect(wiring, f"{name}.message", f"{info.name}.shadingGroup", False)
    wiring.relate(relate("shadowLink", ":lightLinker1", links), {})


def _make(wiring: Wiring, words: list[str], flags: dict[str, Any]) -> str:
    scene = wiring.names.scene
    renderable = bool(flags.get("renderable"))
    members = [] if flags.get("empty") else _members(wiring, words, renderable)
    name = named(wiring.names, flags, in_namespace(wiring.names, "set"))
    if renderable and members:
        partition, _ = wiring.names.one("renderPartition")
        shading = [plug.node for plug in wiring.ends(partition)[0]]
        _check_exclusive(wiring, partition, members, shading)
    node_type = "shadingEngine" if renderable else "objectSet"
    holder = create_named(wiring.names, lambda: wiring, node_type, name)
    holder.attr("ihi")._write(0)
    name = wiring.names.name(holder)
    if renderable:
        light_group(wiring, holder, material_info(wiring))
        connect(wiring, f"{name}.partition", "renderPartition.sets", True)
        if not flags.get("noSurfaceShader"):
            # The surface shader of a new scene
            for source, destination in default_connections(scene.version):
                if destination == "initialShadingGroup.surfaceShader":
                    connect(wiring, source, f"{name}.surfaceShader", False)
    _add(wiring, holder, members, given_order=True)
    return name


def _holder(wiring: Wiring, name: Any) -> Node:
    """The set a flag names."""
    if not isinstance(name, str):
        raise TypeError(f"Invalid object name: {name}")
    if not wiring.names.find(str(name)):
        raise TypeError(f"No object matches name: {name}")
    node, _ = wiring.names.one(str(name))
    if not is_a(node, "objectSet"):
        raise RuntimeError("The argument provided is NOT a set")
    return node


# What `sets` does to a set it is given, one at a time
_SETS_ACTIONS = frozenset(
    """addElement include forceElement remove clear isMember
    renderable""".split()
)


def sets(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("sets", flags, _SETS_FLAGS)
    names = wiring.names
    if flags.get("query"):
        return set_members(wiring, args, flags)
    if len(_SETS_ACTIONS.intersection(flags)) > 1:
        raise RuntimeError(CONFLICTING)
    words = strings(args)
    if "isMember" in flags:
        holder = _holder(wiring, flags["isMember"])
        for member in _members(wiring, words, False):
            if not isinstance(member, Components):
                if not _memberships(wiring, member, {id(holder)}, True):
                    return False
                continue
            for kind, picked in member.picked.items():
                if picked - held_by(wiring, member.shape, kind, holder):
                    return False
        return True
    if "clear" in flags:
        holder = _holder(wiring, flags["clear"])
        _clear(wiring, holder)
        return wiring.names.name(holder)
    for flag, forced in (
        ("addElement", False),
        ("include", False),
        ("forceElement", True),
    ):
        if flag in flags:
            holder = _holder(wiring, flags[flag])
            shading = is_a(holder, "shadingEngine")
            members = _members(wiring, words, shading)
            if shading:
                _tell_unfit(wiring, words, bool(members))
            for member in list(members):
                if isinstance(member, Components) or not is_a(member, "objectSet"):
                    continue
                if member is holder and flag == "include":
                    log.warning(_CYCLE.format(names.name(member), names.name(holder)))
                    members.remove(member)
                    continue
                _check_cycle(wiring, holder, member)
            if flag == "include":
                members = _free(wiring, holder, members)
            _add(wiring, holder, members, forced)
            return wiring.names.name(holder)
    if "remove" in flags:
        holder = _holder(wiring, flags["remove"])
        shading = is_a(holder, "shadingEngine")
        _remove(wiring, holder, _members(wiring, words, shading))
        return wiring.names.name(holder)
    if flags.get("edit"):
        raise NotImplementedError("sets edit with none of its handled flags")
    return _make(wiring, words, flags)


# The sets of Maya's session that `ls` hides, by the default set made
# right before them
_HIDDEN_SETS = {
    "defaultObjectSet": (
        "defaultLastHiddenSet",
        "defaultHideFaceDataSet",
        "defaultCreaseDataSet",
    ),
    "initialParticleSE": ("internal_standInSE", "internal_soloSE"),
}


def _all_sets(names: Names) -> list[str]:
    """Every set, type by type. Maya gives them all whatever `type` asks."""
    found = _sets_by_type(names)
    return found["objectSet"] + found["animLayer"] + found["shadingEngine"]


def _sets_by_type(names: Names) -> dict[str, list[str]]:
    """The sets of each type, the last made first, with the sets of Maya's
    session that `ls` hides."""
    found: dict[str, list[str]] = {
        "objectSet": [],
        "animLayer": [],
        "shadingEngine": [],
    }
    for node in reversed(names.nodes):
        if not is_a(node, "objectSet"):
            continue
        if node.type not in found:
            raise NotImplementedError(f"listSets with the {node.type} {node.name}")
        found[node.type] += [*_HIDDEN_SETS.get(node.name, ()), names.name(node)]
    return found


def list_sets(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> list[str] | None:
    """`wiring` is read for the sets of an object only."""
    check_flags("listSets", flags, ("object", "type", "allSets", "extendToShape"))
    no_more([arg for arg in args if arg is not None])
    if flags.get("allSets"):
        if "object" in flags and not obj_exists(names, (flags["object"],)):
            raise TypeError(f"No object matches name: {flags['object']}")
        return _all_sets(names)
    kind = flags.get("type")
    if kind not in (None, 1, 2):
        raise NotImplementedError(f"listSets of type {kind}")
    if "object" not in flags:
        if kind is None:
            raise RuntimeError(COMMAND_ERROR)
        if kind == 1:
            return _sets_by_type(names)["shadingEngine"] or None
        for node in names.nodes:
            if is_a(node, "objectSet"):
                _check_no_deformer(wiring(), node)
        return None
    word = str(flags["object"])
    name, dot, attribute = word.partition(".")
    if len(spread(names, (word,))) > 1:
        raise RuntimeError("The object flag requires 1 object.")
    if dot and not names.find(name):
        raise TypeError(f"No object matches name: {word}")
    if is_component(names, word):
        shape, kind_of, picked = picked_components(wiring(), word)
        return _sets_of(wiring(), shape, kind, (kind_of, picked)) or None
    if dot and has_attribute(names.one(name)[0], attribute):
        # Only a node or its components are members
        return None
    try:
        node, path = names.one(word)
    except TypeError:
        what = "No object matches name" if dot else "Invalid object name"
        raise TypeError(f"{what}: {word}") from None
    except ValueError as error:
        # Maya raises a type error for a name that finds no one node
        raise TypeError(str(error)) from None
    if "->" in path:
        # A node under a shape is in the sets of that shape
        node, _ = names.one(path.partition("->")[0])
    found = _sets_of(wiring(), node, kind)
    if flags.get("extendToShape"):
        if not node.is_transform:
            raise NotImplementedError(f"listSets -extendToShape of {node.name}")
        # Then the sets of its shape, of the node again when it has none
        found += _sets_of(wiring(), first_shape(node), kind)
    return found or None


def _blended_in(source: Plug, destination: Plug) -> bool:
    """Whether a connection makes its source's node a member of an
    animation layer, the message of a blend node into `blendNodes`."""
    layer = destination.node
    if layer.type != "animLayer" or source.attribute not in ("msg", "message"):
        return False
    return long_name(layer, destination.attribute.partition("[")[0]) == "blendNodes"


def _check_no_deformer(wiring: Wiring, holder: Node) -> None:
    """Refuse a set a deformer uses, the kind `listSets -type 2` lists."""
    for _, _, destination in wiring.entries(holder):
        if destination.node is holder and destination.attribute.startswith(
            ("ub[", "usedBy")
        ):
            raise NotImplementedError(f"listSets with the deformer set {holder.name}")


def _sets_of(
    wiring: Wiring, node: Node, kind: Any, part: tuple[str, set[int]] | None = None
) -> list[str]:
    """The sets a node is in, of every kind, the shading groups with 1, the
    sets of deformers with 2. Those the whole node is in come first, then
    those its components are in, once for each object group. With `part`,
    components of a kind, only the sets that have some of them."""
    names = wiring.names
    found: list[str] = []
    members = []
    for position, source, destination in wiring.entries(node):
        if source.node is not node:
            continue
        if makes_member(source, destination) or _blended_in(source, destination):
            index = source.attribute.rpartition(".og[")[2].rstrip("]")
            # The number of the object group, 0 for the whole node
            group = int(index) + 1 if index.isdigit() else 0
            members.append((group, position, destination))
    for group, _, destination in sorted(members, key=lambda member: member[:2]):
        holder = destination.node
        if kind == 1 and not is_a(holder, "shadingEngine"):
            continue
        if kind == 2:
            _check_no_deformer(wiring, holder)
            continue
        if part is not None and group:
            if not part[1] & held_by(wiring, node, part[0], holder):
                continue
        name = names.name(holder)
        if group or name not in found:
            found.append(name)
    return found


# The attribute of a light each flag of the light commands sets
_LIGHT_FLAGS = {
    "intensity": "intensity",
    "rgb": "color",
    "ambientShade": "ambientShade",
    "coneAngle": "coneAngle",
}


def _light_flags(command: str, flags: dict[str, Any]) -> list[str]:
    """The flags of a light command that name a value, checked."""
    check_flags(command, flags, ("name", "query", "edit", *_LIGHT_FLAGS))
    return [flag for flag in _LIGHT_FLAGS if flags.get(flag) is not None]


def make_light(
    command: str, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[Node, Node]:
    """`directionalLight` and the like, named after their node type, make
    a light as `shadingNode -asLight` does. Returns its shape and its
    transform, which takes the name given."""
    given = _light_flags(command, flags)
    if strings(args):
        raise NotImplementedError(f"{command} of {strings(args)}")
    holder, shape = shading_node(wiring, (command,), {"asLight": True})
    _set_light(wiring, shape, given, flags)
    return shape, holder


def light_values(
    command: str, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """A light command with `query` or `edit`, which reads or sets the
    values of a light. An edit answers an empty string."""
    given = _light_flags(command, flags)
    names = wiring.names
    word = single(command, args)
    node, _ = names.one(word)
    shape = node
    if node.type != command:
        shapes = [child for child in node.children if child.type == command]
        if len(shapes) != 1:
            raise NotImplementedError(f"{command} of {word}")
        shape = shapes[0]
    if flags.get("edit"):
        _set_light(wiring, shape, given, flags)
        return ""
    if len(given) != 1:
        raise NotImplementedError(f"{command} query of {sorted(flags)}")
    value = get_attr(wiring, (f"{names.name(shape)}.{_LIGHT_FLAGS[given[0]]}",), {})
    return list(value[0]) if given[0] == "rgb" else value


def _set_light(
    wiring: Wiring, shape: Node, given: list[str], flags: dict[str, Any]
) -> None:
    name = wiring.names.name(shape)
    for flag in given:
        plug = f"{name}.{_LIGHT_FLAGS[flag]}"
        if flag == "rgb":
            set_attr(wiring, (plug, *flags[flag]), {})
        else:
            set_attr(wiring, (plug, flags[flag]), {})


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
        connect(wiring, f"{name}.message", _LISTS[kinds[0]], True)
        return node, node
    holder = node.parent if node._is_shape and node.parent is not None else node
    target = "defaultLightSet.dagSetMembers"
    connect(wiring, _member_plug(wiring, holder), target, True)
    connect(wiring, f"{name}.lightData", "lightList1.lights", True)
    return holder, node
