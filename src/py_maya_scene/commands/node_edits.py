"""Commands that add and move nodes, `createNode` and `parent`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..data.node_types import DEFAULT_NODES
from ..models.rename import taken_elsewhere
from ..resolvers.file_attributes import maya_year, type_chain
from ..resolvers.type_details import creation
from .edits import (
    asked_name,
    connect_attr,
    default_name,
    disconnect_attr,
    next_name,
)
from .flags import check_flags, strings
from .keys import unweighted
from .names import in_namespace
from .node_removal import remove_parent
from .transforms import (
    Placement,
    above_node,
    changed_values,
    joint_holder,
    kept_values,
    world_matrix,
    write,
)

if TYPE_CHECKING:
    from typing import Callable

    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names

# The attributes of a transform that place what is under it, with what they
# hold when they do not
_PLACING = {
    "t": 0.0,
    "r": 0.0,
    "s": 1.0,
    "sh": 0.0,
    "rp": 0.0,
    "rpt": 0.0,
    "sp": 0.0,
    "spt": 0.0,
    "ra": 0.0,
    "jo": 0.0,
}


def _shared(scene: Scene, name: str, dag: bool) -> bool:
    """Whether `createNode -shared` finds a node that has the name. A node of
    the DAG does not find a node outside it."""
    others = scene._names().get(name, ())
    if not others:
        return name in DEFAULT_NODES and not dag
    if not dag:
        return True
    for other in others:
        if other.is_dag:
            return True
    return False


def _taken(scene: Scene, name: str, dag: bool, parent: Node | None) -> bool:
    """Whether a new node cannot have the name. Nodes of the DAG share a
    name under different parents, the other nodes share none."""
    if taken_elsewhere(scene._names(), name):
        return True
    for other in scene._names().get(name, ()):
        if not dag or other.parent is parent:
            return True
    return False


def _free_name(scene: Scene, name: str, dag: bool, parent: Node | None) -> str:
    if _taken(scene, name, dag, parent):
        return next_name(scene, name)
    return name


def create_node(
    scene: Scene,
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Node | None:
    """The node `createNode` makes, with the connections Maya makes along,
    None for a shared node that exists."""
    node = _new_node(scene, names, args, flags)
    if node is None:
        return None
    if node.type.startswith("animCurve"):
        unweighted(node)
    made = creation(node.type, scene.version)
    assert made is not None  # a type `_new_node` knows
    for source, attribute in made.connections:
        connect_attr(scene, wiring(), (source, f"{node.path}.{attribute}"), {})
    return node


def create_named(
    names: Names,
    wiring: Callable[[], Wiring],
    node_type: str,
    name: str,
    parent: str | None = None,
) -> Node:
    """The node `createNode` makes with a name, given with its namespace,
    under the path of a parent."""
    flags = {"name": f":{name}"}
    if parent is not None:
        flags["parent"] = parent
    node = create_node(names.scene, names, wiring, (node_type,), flags)
    assert node is not None  # not a shared node
    return node


def _own_transform(scene: Scene, default: str, name: str) -> tuple[str, str]:
    """The names of the transform a shape gets of its own and of the shape.
    The transform is named as the shape without `Shape`, or `default`, in
    the namespace of the shape."""
    namespace, colon, short = name.rpartition(":")
    before, _, after = short.rpartition("Shape")
    if not before:
        return next_name(scene, f"{namespace}{colon}{default}"), name
    holder = f"{namespace}{colon}{before}{after}"
    if not _taken(scene, holder, True, None):
        return holder, name
    holder = next_name(scene, holder)
    # The shape follows the number of the transform, but in a namespace
    if colon or (after and not after.isdigit()):
        return holder, name
    if not after:
        return holder, f"{holder}Shape"
    number = holder[len(holder.rstrip("0123456789")) :]
    return holder, f"{before}Shape{number}"


def _new_node(
    scene: Scene, names: Names, args: tuple[Any, ...], flags: dict[str, Any]
) -> Node | None:
    check_flags("createNode", flags, ("name", "parent", "shared", "skipSelect"))
    types = strings(args)
    if not types:
        raise RuntimeError("No node type specified.")
    if len(types) > 1:
        raise TypeError(f"Object {types[1]} is invalid")
    node_type = types[0]
    made = creation(node_type, scene.version)
    if made is None:
        raise NotImplementedError(f"createNode of a {node_type} node")
    chain = type_chain(node_type, scene.version)
    dag = "dagNode" in chain
    name = None
    if flags.get("name") is not None:
        if str(flags["name"]).startswith("|") and flags.get("parent") is not None:
            # Maya then numbers the name, `|a` under a parent gives `a1`
            raise NotImplementedError("createNode with a path for a name and a parent")
        name = asked_name(names, str(flags["name"]))
        if flags.get("shared") and _shared(scene, name, dag):
            return None
    parent = None
    if dag and flags.get("parent") is not None:
        found = names.find(str(flags["parent"]))
        if len(found) > 1:
            raise ValueError(f"More than one object matches name: {flags['parent']}")
        # Maya makes the node under the world when it finds no parent
        if found:
            parent = found[0][0]
            if not parent.is_transform or len(parent.paths) > 1:
                raise NotImplementedError(f"createNode under {parent.path}")
    if name is not None:
        name = names.settle(name)
    if dag and "transform" not in chain and parent is None and made.parent:
        if name is None:
            holder = next_name(scene, in_namespace(names, made.parent))
        else:
            holder, name = _own_transform(scene, made.parent, name)
        parent = scene._create_node("transform", holder, None)
    if name is None:
        name = next_name(scene, in_namespace(names, made.name))
    else:
        name = _free_name(scene, name, dag, parent)
    return scene._create_node(node_type, name, parent, bool(flags.get("shared")))


def dag_place(scene: Scene, path: str, without: Node | None = None) -> list[int]:
    """Where a DAG path comes as Maya walks the DAG, the place of each of its
    nodes among the children of the one above, `without` left out. Maya
    lists the paths of an instanced node in that order."""
    roots = scene._roots()
    place = []
    above = None
    prefix = ""
    for name in path.strip("|").split("|"):
        prefix += f"|{name}"
        node = scene._find(prefix)
        assert node is not None  # a path of a node of the scene
        siblings = roots if above is None else scene._child_nodes(above)
        siblings = [sibling for sibling in siblings if sibling is not without]
        place.append(siblings.index(node))
        above = node
    return place


def last_in_dag(
    scene: Scene, node: Node, place: list[int], through: Node, without: Node | None
) -> bool:
    """Whether a new path of `node` at `place` comes after its paths that do
    not go through `through`, as the model lists it, `without` left out of
    the DAG."""
    for path in node.paths:
        if f"{path}|".startswith(f"{through.path}|"):
            continue
        if dag_place(scene, path, without) > place:
            return False
    return True


def _plain(scene: Scene, node: Node | None) -> bool:
    """Whether a node and its parents leave what is under them where it is."""
    while node is not None:
        if node.type not in ("transform", "joint"):
            return False
        driven = [plug for plug, _ in scene._driven_plugs(node)]
        for name, rest in _PLACING.items():
            if name == "jo" and node.type != "joint":
                continue
            if any(
                plug.partition(".")[0].partition("[")[0][: len(name)] == name
                for plug in driven
            ):
                return False
            value = node.attr(name).value
            if any(number != rest for number in value):
                return False
        if driven and any(plug.startswith(("opm", "it")) for plug in driven):
            return False
        for name in ("it", "opm"):
            if node._record_paths(name):
                return False
        node = node.parent
    return True


def _check_order(scene: Scene, node: Node, target: Node | None, child: Node) -> None:
    """Refuse a move after which Maya lists the paths of an instanced node,
    in the order of the DAG, in another order than the model."""
    if target is None:
        place = [len([n for n in scene._roots() if n is not node])]
    else:
        siblings = [c for c in scene._child_nodes(target) if c is not node]
        place = [*dag_place(scene, target.path, node), len(siblings)]
    inside = next(p for p in child.paths if f"{p}|".startswith(f"{node.path}|"))
    place += dag_place(scene, inside)[len(dag_place(scene, node.path)) :]
    if not last_in_dag(scene, child, place, node, node):
        raise NotImplementedError(
            f"parent of {node.name}, after which Maya lists {child.name} by "
            "another of its paths"
        )


def _check_unlocked(node: Node) -> None:
    if node.locked:
        raise RuntimeError(f"Node '{node.path}' is locked and cannot be reparented.")


def parent(
    scene: Scene,
    names: Names,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    wiring: Callable[[], Wiring],
    grouped: bool = False,
) -> list[Node] | None:
    """The nodes `parent` moved, None when it moved none. `wiring` is read
    for the values that keep a node in its place only. `grouped` is for the
    nodes `group` moves under the group it made."""
    # `noInvScale` leaves the inverse scale of joints connected as it is
    handled = ("relative", "world", "shape", "absolute", "noInvScale", "removeObject")
    check_flags("parent", flags, handled)
    if flags.get("removeObject"):
        for other in ("world", "relative", "absolute", "noInvScale"):
            if flags.get(other):
                raise NotImplementedError(f"parent removeObject with {other}")
        for check in (True, False):
            for word in strings(args):
                remove_parent(scene, wiring(), word, check)
        return None
    found: list[Node] = []
    for word in strings(args):
        for node, _ in names.picked(word):
            if node not in found:
                found.append(node)
    target = None
    if not flags.get("world"):
        if len(found) < 2:
            raise RuntimeError("Not enough objects or values.")
        target = found.pop()
    children = []
    for node in [*found, *([] if target is None else [target])]:
        if not node.is_dag:
            raise NotImplementedError(f"parent of {node.name}, a node outside the DAG")
        if len(node.paths) > 1:
            raise NotImplementedError(f"parent of the instanced node {node.name}")
        if "->" in node.path:
            raise NotImplementedError(f"parent of {node.path}, a node under a shape")
    if flags.get("world") and flags.get("shape"):
        raise RuntimeError("Cannot parent shapes to the world.")
    if target is not None and target._is_shape:
        # Maya takes the transform of a shape
        target = target.parent
    for node in found:
        if node._is_shape and not flags.get("shape"):
            # Maya moves the transform of a shape
            holder = node.parent
            if holder is None:
                raise NotImplementedError(f"parent of the shape {node.path}")
            node = holder
        elif flags.get("shape") and not node._is_shape:
            _check_unlocked(node)
            raise NotImplementedError("parent of the shapes of a transform")
        if node is target:
            # Maya then moves the target under another of the nodes given
            raise NotImplementedError(f"parent of {node.name} under itself")
        if node not in children:
            children.append(node)
    if target is not None:
        above: Node | None = target
        while above is not None:
            if above in children:
                raise RuntimeError(
                    f"Cannot parent an object to one of its children, '{target.name}'."
                )
            above = above.parent
    # The nodes to move, the values of a transform to put above a joint and
    # the values that keep the node in its place
    moves = []
    target_world = None
    for node in children:
        if node.parent is target:
            if target is not None and node.is_referenced and target.is_referenced:
                raise RuntimeError(
                    "Cannot parent a referenced object to another referenced object."
                    " Use the 'group' command."
                )
            # Maya skips a node that is there already
            continue
        _check_unlocked(node)
        if node.is_referenced:
            if node.parent is not None and node.parent.is_referenced:
                raise RuntimeError(
                    "Referenced objects parented to referenced objects may not be"
                    " reparented."
                )
            if target is not None and target.is_referenced:
                raise RuntimeError(
                    "Cannot parent a referenced object to another referenced object."
                    " Use the 'group' command."
                )
        own = {id(below) for below in scene._own_subtree(node)}
        for record in scene._storage.instances():
            child = scene._find(record.child, primary=True)
            extra = scene._find(record.parent)
            if child is None or extra is None:
                continue
            if id(child) in own and id(extra) not in own:
                # Maya then lists the instance by another of its paths
                raise NotImplementedError(f"parent of {node.name}, above an instance")
            if id(extra) in own and id(child) not in own:
                _check_order(scene, node, target, child)
        holder, values = None, {}
        if not flags.get("relative"):
            if not (_plain(scene, node.parent) and _plain(scene, target)):
                # Maya changes the values of the node to keep its place
                if target_world is None and target is not None:
                    target_world = world_matrix(wiring(), target, target.path)
                placed = Placement(wiring(), node)
                before = above_node(wiring(), placed, node.path)
                if not grouped:
                    holder = joint_holder(placed, before, target_world)
                if holder is None:
                    values = kept_values(placed, before, target_world, grouped)
                if node.is_referenced:
                    # Every value set is an edit
                    values = changed_values(placed, values)
        moves.append((node, holder, values))
    if not moves:
        if maya_year(scene.version) < 2025:
            # Maya 2022 fails when it moves nothing, Maya 2025 does not
            raise RuntimeError("Maya command error")
        return None
    for node, holder, values in moves:
        above = target
        if holder is not None:
            # A transform between the joint and its parent holds the scale
            # and shear the joint cannot
            path = None if target is None else target.path
            name = default_name(names, "transform")
            above = create_named(names, wiring, "transform", name, path)
            write(wiring(), above, holder)
        was = node.parent
        name = _free_name(scene, node.name, True, above)
        if name != node.name:
            node.rename(name, shapes=not node._is_shape)
        scene._reparent(node, above)
        wiring().held.moved(node)
        if values:
            write(wiring(), node, values)
        if node.type == "joint" and not grouped and not flags.get("relative"):
            _inverse_scale(scene, wiring(), node, was, above, flags)
    return [node for node, _, _ in moves]


def _inverse_scale(
    scene: Scene,
    wiring: Wiring,
    node: Node,
    was: Node | None,
    above: Node | None,
    flags: dict[str, Any],
) -> None:
    """The inverse scale of a joint that changed parent keeping its place.
    The scale of the old parent joint no longer drives it, that of the new
    parent joint does unless `noInvScale` or something else drives it."""
    names = wiring.names
    plug = f"{names.name(node)}.inverseScale"
    source = wiring.driver(node, "is", "inverseScale")
    if was is not None and was.type == "joint" and source is not None:
        if source.node is was and source.attribute in ("s", "scale"):
            disconnect_attr(scene, wiring, (f"{names.name(was)}.scale", plug), {})
            source = None
    if above is None or above.type != "joint" or flags.get("noInvScale"):
        return
    if source is None:
        connect_attr(scene, wiring, (f"{names.name(above)}.scale", plug), {})
