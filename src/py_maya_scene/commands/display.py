"""`group`, `spaceLocator`, `hide`, `showHidden` and display layers."""

from __future__ import annotations

import logging
from collections import deque
from typing import TYPE_CHECKING, Any, Callable

from ..dag_paths import parent_path
from ..models.loading import put_under
from ..resolvers.file_attributes import maya_year
from .attributes import _drivers, holds, resolved
from .boxes import center
from .component_sets import dag_members, dag_objects, without_sets
from .components import component_of, is_component
from .edits import (
    asked_name,
    connect_attr,
    default_name,
    disconnect_attr,
    named,
    set_attr,
    set_plug,
)
from .flags import COMMAND_ERROR, CONFLICTING, NOT_ENOUGH, check_flags, strings
from .names import in_namespace
from .node_edits import (
    create_named,
)
from .node_edits import parent as reparent
from .node_removal import discard
from .nodes import _intermediate, is_a, is_startup, plug_owners
from .transforms import PIVOT_NAMES

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ..models.node import Node
    from .connections import Wiring
    from .names import Named, Names

log = logging.getLogger(__name__)


def _shared_parent(paths: list[str]) -> str | None:
    """The closest node above every path, None for the world."""
    shared = parent_path(paths[0]).split("|")
    for path in paths[1:]:
        other = parent_path(path).split("|")
        count = 0
        while count < min(len(shared), len(other)) and shared[count] == other[count]:
            count += 1
        shared = shared[:count]
    return "|".join(shared) or None


def group(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Node:
    """The group `group` makes, under `parent`, the world, or the closest
    node above all the nodes, the world when there is none. The nodes keep
    their place unless `relative`, and the pivots of the group go to the
    center of the box they have once under it."""
    check_flags(
        "group", flags, ("empty", "name", "parent", "world", "relative", "absolute")
    )
    if "name" in flags and flags["name"] is None:
        raise RuntimeError(COMMAND_ERROR)
    if flags.get("parent") is not None and flags.get("world"):
        if not names.find(str(flags["parent"])):
            raise RuntimeError(f"No object matches name: {flags['parent']}")
        raise RuntimeError(CONFLICTING)
    members: list[Named] = []
    if not flags.get("empty"):
        for node, path in dag_objects(names, wiring, strings(args))[0]:
            if node._is_shape:
                # Maya groups the transform of a shape
                node, path = names.one(parent_path(path))
            if (node, path) not in members:
                members.append((node, path))
        if not members:
            raise RuntimeError(NOT_ENOUGH)
        for node, _ in members:
            if node.parent is not None and node.parent.is_referenced:
                raise RuntimeError("Objects with Read Only parents may not be grouped")
        for node, path in members:
            if node.locked:
                raise RuntimeError(f"Node '{path}' is locked and cannot be grouped.")
    parent = None
    if flags.get("parent") is not None:
        parent = _group_parent(names, str(flags["parent"]), members)
    elif members and not flags.get("world"):
        parent = _shared_parent([path for _, path in members])
    if not members:
        # An empty group is a null
        name = named(names, flags, "null", asked_name)
        return create_named(names, wiring, "transform", name, parent)
    # A box that cannot be worked out is refused before a node moves
    center(wiring(), members, parent)
    name = named(names, flags, "group", asked_name)
    group_node = create_named(names, wiring, "transform", name, parent)
    moved = [names.name(node) for node, _ in members]
    keep = {"relative": True} if flags.get("relative") else {}
    try:
        words = (*moved, names.name(group_node))
        reparent(names.scene, names, words, keep, wiring, grouped=True)
    except (NotImplementedError, RuntimeError):
        # `parent` checks every node before it moves one, the group goes
        if not names.scene._child_nodes(group_node):
            names.scene._remove_nodes([group_node])
        raise
    _center_pivots(names, wiring, group_node, [node for node, _ in members])
    return group_node


def _group_parent(names: Names, word: str, members: list[Named]) -> str:
    """The path of the transform a group goes under."""
    found = names.find(word.partition(".")[0]) if word else []
    if not found:
        raise RuntimeError(f"No object matches name: {word}")
    if "." in word or len(found) > 1 or not found[0][0].is_transform:
        raise RuntimeError("Transform node required for -parent flag")
    path = found[0][1]
    for _, inside in members:
        if path == inside:
            raise RuntimeError("Can't group object under itself")
        if path.startswith(f"{inside}|"):
            raise RuntimeError("Parent must not be a child of grouped object(s)")
    return path


def _center_pivots(
    names: Names, wiring: Callable[[], Wiring], group_node: Node, inside: list[Node]
) -> None:
    middle = center(wiring(), [(node, node.path) for node in inside], group_node.path)
    for attribute in ("rotatePivot", "scalePivot"):
        set_attr(wiring(), (f"{names.name(group_node)}.{attribute}", *middle), {})


def group_of_file(
    names: Names, wiring: Callable[[], Wiring], nodes: Iterable[Node], name: str
) -> Node:
    """The group `file -groupReference` makes of the nodes of a file that are
    under the world, its pivots where `group` puts them."""
    group_node = create_named(names, wiring, "transform", name)
    put_under(names.scene, nodes, group_node)
    inside = names.scene._child_nodes(group_node)
    if inside:
        try:
            _center_pivots(names, wiring, group_node, inside)
        except NotImplementedError as problem:
            log.warning("The pivots of %s stay at the origin. %s", name, problem)
    return group_node


def space_locator(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Node:
    """The transform of the locator `spaceLocator` makes, `position` set on
    the shape."""
    check_flags("spaceLocator", flags, ("name", "position"))
    if strings(args):
        raise NotImplementedError("spaceLocator of names")
    given = flags.get("name")
    name = named(names, flags, "locator", asked_name)
    holder = create_named(names, wiring, "transform", name)
    if not given:
        shape_name = default_name(names, "locatorShape")
    elif names.namespace or str(given).startswith(":"):
        # Without the number the transform got
        shape_name = f"{name}Shape"
    else:
        shape_name = f"{holder.name}Shape"
    shape = create_named(names, wiring, "locator", shape_name, holder.path)
    if flags.get("position") is not None:
        plug = f"{names.name(shape)}.localPosition"
        set_attr(wiring(), (plug, *[float(number) for number in flags["position"]]), {})
    return holder


def _show(wiring: Wiring, nodes: list[Node], shown: bool) -> None:
    """Set the visibility of nodes, but where it is locked or connected, or
    what is asked already. One a curve drives is set over it."""
    for node in nodes:
        plug = node.attr("visibility")
        drivers = [source for _, source in _drivers(wiring, plug)]
        if plug.locked or not all(holds(wiring, source) for source in drivers):
            continue
        if bool(resolved(wiring, plug)) != shown:
            set_attr(wiring, (f"{wiring.names.name(node)}.visibility", shown), {})


def _meshes_under(node: Node) -> list[Node]:
    """The meshes at or under a node that Maya smooths for display, the
    intermediate ones left out."""
    if not node._is_shape:
        found = []
        for child in node.children:
            found += _meshes_under(child)
        return found
    if node.type in ("nurbsCurve", "nurbsSurface"):
        raise NotImplementedError(f"displaySmoothness of the {node.type} {node.name}")
    if node.type != "mesh" or _intermediate(node):
        return []
    return [node]


def display_smoothness(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    levels: dict[Node, int],
) -> Any:
    """`polygonObject` 1 to 3 shows meshes rough to fine, through their
    `displaySmoothMesh`. The other flags are for surfaces. `levels` keeps
    the level each mesh was given, which Maya answers a query with."""
    surfaces = ("divisionsU", "divisionsV", "pointsWire", "pointsShaded")
    check_flags("displaySmoothness", flags, ("query", "polygonObject", *surfaces))
    meshes: list[Node] = []
    for word in strings(args):
        for node, _ in names.pick(word):
            meshes += _meshes_under(node)
    if flags.get("query"):
        if not flags.get("polygonObject") or len(flags) != 2:
            raise NotImplementedError(f"displaySmoothness query of {sorted(flags)}")
        # Maya answers 0 for a mesh given no level since the file opened,
        # whatever the file holds
        return [levels.get(mesh, 0) for mesh in meshes]
    if flags.get("polygonObject") is None:
        return None
    level = max(0, min(3, int(flags["polygonObject"])))
    for mesh in meshes:
        plug = f"{names.name(mesh)}.displaySmoothMesh"
        set_attr(wiring(), (plug, max(level - 1, 0)), {})
        levels[mesh] = level
    return None


def reorder(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """Move DAG nodes among their siblings, to the `front`, the `back`, or
    by `relative` places, which go round past the ends."""
    places = ("front", "back", "relative")
    check_flags("reorder", flags, places)
    asked = [name for name in ("front", "back") if flags.get(name)]
    if flags.get("relative") is not None:
        asked.append("relative")
    if len(asked) > 1:
        raise RuntimeError(CONFLICTING)
    if not asked:
        raise RuntimeError("Not enough flags for command.")
    found, _ = dag_objects(names, wiring, strings(args))
    if not found:
        raise RuntimeError(NOT_ENOUGH)
    # The nodes of each parent keep their order
    groups: list[tuple[Node | None, list[Node]]] = []
    for node, _ in found:
        for parent, moving in groups:
            if parent is node.parent:
                if node not in moving:
                    moving.append(node)
                break
        else:
            groups.append((node.parent, [node]))
    changes = []
    for parent, moving in groups:
        changes.append(_reordered(names, parent, moving, flags))
    for parent, siblings, order in changes:
        names.scene._order_children(parent, siblings, order)


def _reordered(
    names: Names, parent: Node | None, moving: list[Node], flags: dict[str, Any]
) -> tuple[Node | None, list[Node], list[Node]]:
    """The children of a parent, before and after `reorder`."""
    for node in moving:
        for below in names.scene._subtree(node):
            if len(below.paths) > 1:
                # Maya lists the paths of an instanced node in the DAG's order
                raise NotImplementedError(f"reorder of {node.name}, above an instance")
    siblings = list(parent.children) if parent is not None else _top_nodes(names)
    if any(node.locked for node in siblings):
        path = "" if parent is None else parent.path
        raise RuntimeError(
            f"Node '{path}' has locked children and cannot be reordered."
        )
    order = [node for node in siblings if node not in moving]
    if flags.get("front"):
        order = moving + order
    elif flags.get("back"):
        order = order + moving
    else:
        order = list(siblings)
        count = int(flags["relative"])
        # Each in turn, first the one that has the least to go round
        for node in sorted(moving, key=siblings.index, reverse=count >= 0):
            position = (order.index(node) + count) % len(order)
            order.remove(node)
            order.insert(position, node)
    start = 0
    while start < len(order) and order[start] is siblings[start]:
        start += 1
    scene = names.scene
    for node in order[start:]:
        if node.parent is not parent:
            # A child an instance record puts here, stored under another node
            raise NotImplementedError(f"reorder next to the instance {node.name}")
        for below in scene._subtree(node):
            if len(below.paths) > 1:
                raise NotImplementedError(
                    f"reorder past {node.name}, above an instance"
                )
    return parent, siblings, order


# What `toggle` shows or hides, on the curves and surfaces of a transform or
# on the transform itself
_SHOWN_OF_SHAPES = {
    "controlVertex": "dispCV",
    "editPoint": "dispEP",
    "hull": "dispHull",
}
_SHOWN_OF_NODES = {"localAxis": "displayLocalAxis", "template": "template"}


def _showing(node: Node, flag: str) -> list[Node]:
    """The nodes that hold what a flag of `toggle` shows."""
    if flag not in _SHOWN_OF_SHAPES:
        return [node]
    shapes = (node, *node.children)
    return [it for it in shapes if it.type in ("nurbsCurve", "nurbsSurface")]


def toggle(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> bool | None:
    """Turns what nodes show on or off, to what it was not or to `state`, or
    with `query` tells whether one shows it. Maya passes over what it does
    not find."""
    shown = {**_SHOWN_OF_SHAPES, **_SHOWN_OF_NODES}
    check_flags("toggle", flags, ("query", "state", *shown))
    names = wiring.names
    words = strings(args)
    asked = [flag for flag in flags if flag in shown]
    if flags.get("query"):
        if len(words) > 1:
            raise RuntimeError("Can not query on more than one object.")
        if not words or not asked:
            raise RuntimeError("No flag specified with toggle query command.")
        if len(asked) > 1:
            raise NotImplementedError(f"toggle -query of {sorted(asked)}")
    plugs = []
    for word in words:
        for node, _ in names.find(word)[:1]:
            for flag in asked:
                plugs += [it.attr(shown[flag]) for it in _showing(node, flag)]
    if flags.get("query"):
        return bool(plugs) and bool(resolved(wiring, plugs[0]))
    for plug in plugs:
        state = flags.get("state", not resolved(wiring, plug))
        set_plug(wiring, plug.node, plug.name, state)
    return None


# The words of `polyOptions` and what a mesh holds for them
_CHANNELS = {
    "none": "None",
    "ambient": "Ambient",
    "ambientDiffuse": "Ambient+Diffuse",
    "diffuse": "Diffuse",
    "specular": "Specular",
    "emission": "Emission",
}
_BLENDS = {
    "overwrite": 0,
    "add": 1,
    "subtract": 2,
    "multiply": 3,
    "divide": 4,
    "modulate2x": 6,
}


def poly_options(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[Any] | None:
    """Sets how meshes show their colours, or with `query` tells it, one
    answer for each mesh. Maya passes over a word it does not know."""
    handled = ("query", "colorShadedDisplay", "colorMaterialChannel", "materialBlend")
    check_flags("polyOptions", flags, handled)
    names = wiring.names
    meshes = []
    for word in strings(args):
        node, _ = names.one(word.partition(".")[0])
        for shape in (node, *node.children):
            if shape.type == "mesh" and not _intermediate(shape):
                meshes.append(shape)
    if flags.get("query"):
        asked = [flag for flag in flags if flag != "query"]
        if len(asked) != 1:
            raise NotImplementedError(f"polyOptions -query of {sorted(asked)}")
        answers: list[Any] = []
        for mesh in meshes:
            if asked == ["colorShadedDisplay"]:
                answers.append(bool(mesh.attr("displayColors").value))
            elif asked == ["materialBlend"]:
                value = mesh.attr("materialBlend").value
                answers += [word for word, held in _BLENDS.items() if held == value]
            else:
                channel = mesh.attr("displayColorChannel").value
                answers += [word for word, held in _CHANNELS.items() if held == channel]
        return answers or None
    for mesh in meshes:
        name = names.name(mesh)
        if "colorShadedDisplay" in flags:
            shown = flags["colorShadedDisplay"]
            set_attr(wiring, (f"{name}.displayColors", shown), {})
        blend = _BLENDS.get(flags.get("materialBlend", ""))
        if blend is not None:
            set_attr(wiring, (f"{name}.materialBlend", blend), {})
        held = _CHANNELS.get(flags.get("colorMaterialChannel", ""))
        if held is not None:
            plug = f"{name}.displayColorChannel"
            set_attr(wiring, (plug, held), {"type": "string"})
    return None


def _top_nodes(names: Names) -> list[Node]:
    found = []
    for node in names.nodes:
        if node.is_dag and node.parent_name is None:
            found.append(node)
    return found


def _dag_nodes(names: Names, wiring: Wiring, words: list[str]) -> list[Node]:
    """The DAG nodes names lead to, a set standing for its members and a
    pivot for its transform. Plugs, components and other nodes are passed
    over."""
    found = []
    for word in words:
        if word.partition(".")[2] in PIVOT_NAMES:
            found.append(names.one(word.partition(".")[0])[0])
        elif "." in word:
            plug_owners(names, word)
        else:
            for node, _ in names.pick(word):
                if node.is_dag:
                    found.append(node)
                elif is_a(node, "objectSet"):
                    found += [member for member, _ in dag_members(wiring, node)[0]]
    return found


def hide(
    names: Names, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[Node]:
    """`allObjects` hides every node under the world, the default cameras
    too. Returns the nodes."""
    check_flags("hide", flags, ("allObjects",))
    if flags.get("allObjects"):
        nodes = _top_nodes(names)
    else:
        nodes = _dag_nodes(names, wiring, strings(args))
    _show(wiring, nodes, False)
    return nodes


def check_no_faces(
    names: Names, wiring: Callable[[], Wiring], args: tuple[Any, ...]
) -> None:
    """Refuse the components of a mesh given to `hide`. Maya puts the faces
    they are of in a set that hides them."""
    for word in strings(without_sets(names, wiring, args)):
        if is_component(names, word) and component_of(names, word)[0].type == "mesh":
            raise NotImplementedError(f"hide of the components {word}")


def show_hidden(
    names: Names, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """`above` also shows the parents, `allObjects` every DAG node."""
    check_flags("showHidden", flags, ("allObjects", "above"))
    if flags.get("allObjects"):
        nodes = [node for node in names.nodes if node.is_dag]
    else:
        nodes = []
        for node in _dag_nodes(names, wiring, strings(args)):
            nodes.append(node)
            above = node.parent
            while flags.get("above") and above is not None:
                nodes.append(above)
                above = above.parent
    _show(wiring, nodes, True)


def _layers(names: Names) -> tuple[Node, list[Node]]:
    """The layer manager and the display layers but the default one."""
    managers = []
    layers = []
    for node in names.nodes:
        if node.type == "displayLayerManager" and not node.is_referenced:
            managers.append(node)
        elif node.type == "displayLayer" and node.name != "defaultLayer":
            layers.append(node)
    if len(managers) != 1:
        raise NotImplementedError("display layers with no one layer manager")
    return managers[0], layers


def _recursed(node: Node) -> list[Node]:
    """A node with what is under it, in the order Maya adds them to a layer,
    the children before the node, their own children after it."""
    found = list(node.children) + [node]
    stack = deque(node.children)
    while stack:
        children = stack.popleft().children
        found += children
        stack += children
    return found


def _members(names: Names, words: list[str], recurse: bool) -> list[Node]:
    """The nodes a layer takes for the words, with what is under them when
    `recurse` is asked. Maya leaves out components and nodes outside the DAG."""
    found: list[Node] = []
    seen = set()
    for word in words:
        if is_component(names, word):
            log.warning(
                "Only DAG nodes can be in a display layer.  Rejecting components %s",
                word,
            )
            continue
        node, _ = names.one(word)
        if not node.is_dag:
            log.warning(
                "Only DAG nodes can be in a display layer.  '%s' rejected.", word
            )
            continue
        for member in _recursed(node) if recurse else [node]:
            if id(member) not in seen:
                seen.add(id(member))
                found.append(member)
    return found


def _layer_of(wiring: Wiring, node: Node) -> tuple[int, Node] | None:
    """The connection that puts a node in a layer, and the layer."""
    for position, source, destination in wiring.entries(node):
        if destination.node is node and destination.attribute in ("do", "drawOverride"):
            if source.node.type == "displayLayer":
                return position, source.node
    return None


def _put(wiring: Wiring, layer: Node, members: list[Node]) -> int:
    """Put nodes in a layer, out of the one they were in, and give how many
    moved. The default layer holds the nodes no other layer holds."""
    names = wiring.names
    for member in members:
        # Before a node changes layer
        if member.attr("drawOverride").locked:
            raise NotImplementedError(
                f"a display layer for {member.name}, whose drawOverride is locked"
            )
    moved = 0
    default = layer.name == "defaultLayer"
    for member in members:
        current = _layer_of(wiring, member)
        if current is not None and current[1] is layer:
            continue
        if current is None and default:
            # Maya counts a node the default layer already holds
            moved += 1
            continue
        plug = f"{names.name(member)}.drawOverride"
        if default:
            assert current is not None  # left out above
            source = f"{names.name(current[1])}.drawInfo"
            disconnect_attr(names.scene, wiring, (source, plug), {})
        else:
            connect_attr(
                names.scene,
                wiring,
                (f"{names.name(layer)}.drawInfo", plug),
                {"force": True},
            )
        moved += 1
    return moved


def create_display_layer(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Node:
    """The layer `createDisplayLayer` makes, of the nodes given unless `empty`."""
    check_flags("createDisplayLayer", flags, ("name", "empty", "number", "noRecurse"))
    scene = names.scene
    manager, layers = _layers(names)
    # The first layer goes by the type's name, the others are numbered
    name = in_namespace(names, "displayLayer")
    if "name" in flags or "displayLayer" in scene._names():
        name = named(names, flags, "displayLayer")
    members: list[Node] = []
    if not flags.get("empty"):
        # Before the layer is made, a name no node has makes none
        members = _members(names, strings(args), not flags.get("noRecurse"))
    layer = create_named(names, wiring, "displayLayer", name)
    links = wiring()
    _join_layer(links, manager, layer, flags.get("number"))
    order = 0
    for node in layers:
        order = max(order, int(node.attr("displayOrder").value))
    layer.attr("displayOrder").value = order + 1
    if members:
        _put(links, layer, members)
    return layer


def _join_layer(
    wiring: Wiring, manager: Node, layer: Node, number: int | None = None
) -> None:
    """Connect a layer to the next free number of the layer manager."""
    names = wiring.names
    taken = set(manager.attr("dli")._element_indices())
    taken.update(_layer_numbers(wiring, manager))
    index = 1
    while index in taken:
        index += 1
    number = index if number is None else int(number)
    manager.attr(f"dli[{index}]")._write(number, kept=True)
    plug = f"{names.name(manager)}.displayLayerId[{index}]"
    connect_attr(names.scene, wiring, (plug, f"{names.name(layer)}.identification"), {})


def _layer_numbers(wiring: Wiring, manager: Node) -> dict[int, Node]:
    """The layers of a layer manager by number."""
    found = {}
    for _, source, destination in wiring.entries(manager):
        if source.node is manager and source.attribute.startswith(
            ("dli[", "displayLayerId[")
        ):
            index = int(source.attribute.partition("[")[2].partition("]")[0])
            found[index] = destination.node
    return found


def join_layers(names: Names, wiring: Wiring, nodes: list[Node]) -> None:
    """Give the layers of an imported file to the layer manager of the
    scene. Maya drops the manager and the default layer they had."""
    managers = [node for node in nodes if node.type == "displayLayerManager"]
    for manager in managers:
        own = names.find("layerManager")
        if not own:
            continue
        layers = _layer_numbers(wiring, manager)
        discard(names.scene, wiring, manager)
        for index, layer in sorted(layers.items()):
            if index:
                _join_layer(wiring, own[0][0], layer)
            else:
                discard(names.scene, wiring, layer)


def edit_display_layer_members(
    names: Names, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """Put nodes in a layer and give how many moved, or with `query` the
    members of a layer."""
    check_flags("editDisplayLayerMembers", flags, ("noRecurse", "query", "fullNames"))
    words = strings(args)
    if not words:
        raise RuntimeError("Error retrieving default arguments")
    layer, _ = names.one(words[0])
    if layer.type != "displayLayer":
        told = words[0]
        if is_a(layer, "objectSet") and layer.type != "animLayer":
            # A set stands for its members
            given, partly = dag_members(wiring, layer)
            given += partly + names.picked(words[1]) if words[1:] else partly
            if not given:
                raise RuntimeError("First argument must be a display layer.")
            told = names.name(*given[0])
        raise RuntimeError(f"'{told}' is not a display layer.")
    if flags.get("query"):
        found = []
        if layer.name == "defaultLayer":
            for node in names.nodes:
                # Maya leaves out the default cameras
                if (
                    node.is_dag
                    and not is_startup(node)
                    and _layer_of(wiring, node) is None
                ):
                    found.append(node)
        else:
            for _, source, destination in wiring.entries(layer):
                if source.node is layer and destination.attribute in (
                    "do",
                    "drawOverride",
                ):
                    found.append(destination.node)
        # Maya names the members by their names alone, which nodes may share
        if flags.get("fullNames"):
            return [node.path for node in found] or None
        return [node.name for node in found] or None
    given = []
    components = 0
    for word in words[1:]:
        if is_component(names, word):
            # Counted, though no layer holds a component
            components += 1
            continue
        node, _ = names.one(word)
        if not node.is_dag and maya_year(names.scene.version) > 2022:
            raise RuntimeError(
                f"Only DAG objects can be in a display layer.  '{word}' ignored."
            )
        if node.is_dag:
            given.append(word)
    members = _members(names, given, not flags.get("noRecurse"))
    return _put(wiring, layer, members) + components
