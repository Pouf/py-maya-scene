"""Commands that add, remove and move nodes, `createNode`, `delete` and
`parent`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..attribute_paths import root_name
from ..data.node_types import DEFAULT_NODES
from ..models.rename import edited_nodes
from ..resolvers.attribute_specs import NUMBER_KINDS
from ..resolvers.default_nodes import default_node_names
from ..resolvers.file_attributes import maya_year, type_chain
from ..resolvers.type_details import creation
from .attributes import _drivers
from .connections import CONVERSIONS, instanced
from .curves import curves_of
from .edits import (
    _kept,
    _unwire,
    connect_attr,
    disconnect_attr,
    legal_name,
    next_name,
)
from .flags import check_flags, strings
from .geometry import history, keep_made
from .names import in_namespace
from .nodes import has_attribute, is_a, is_startup, makes_member
from .primitives import Created
from .transforms import (
    Placement,
    above_node,
    joint_holder,
    kept_values,
    world_matrix,
    write,
)

if TYPE_CHECKING:
    from typing import Callable

    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Plug, Wiring
    from .geometry import History
    from .names import Named, Names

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


# Kinds of data a shape is made of, which no file tells while a node gives it
_SHAPE_KINDS = frozenset(("mesh", "nurbsCurve", "nurbsSurface", "lattice", "subd"))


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
    nodes = scene._names().get(name, ())
    if not nodes:
        return name in DEFAULT_NODES
    for other in nodes:
        if not (dag and other.is_dag) or other.parent is parent:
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
    """The node `createNode` makes with a name, under the path of a parent."""
    flags = {"name": name} if parent is None else {"name": name, "parent": parent}
    node = create_node(names.scene, names, wiring, (node_type,), flags)
    assert node is not None  # not a shared node
    return node


def _new_node(
    scene: Scene, names: Names, args: tuple[Any, ...], flags: dict[str, Any]
) -> Node | None:
    check_flags("createNode", flags, ("name", "parent", "shared", "skipSelect"))
    types = strings(args)
    if not types:
        raise RuntimeError("No node type specified.")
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
        name = in_namespace(names, legal_name(str(flags["name"])))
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
    if dag and "transform" not in chain and parent is None and made.parent:
        # A shape gets a transform of its own, named after the shape when
        # its name ends with `Shape`
        if name is not None and name.endswith("Shape") and len(name) > 5:
            holder = _free_name(scene, name[:-5], True, None)
            if ":" not in name:
                # A shape in a namespace keeps its name, measured in Maya 2025
                name = f"{holder}Shape"
        else:
            # The transform takes the namespace of the shape
            namespace = names.namespace if name is None else name.rpartition(":")[0]
            stem = f"{namespace}:{made.parent}" if namespace else made.parent
            holder = next_name(scene, stem)
        parent = scene._create_node("transform", holder, None)
    if name is None:
        name = next_name(scene, in_namespace(names, made.name))
    else:
        name = _free_name(scene, name, dag, parent)
    return scene._create_node(node_type, name, parent, bool(flags.get("shared")))


def _keying(wiring: Wiring, node: Node, flags: dict[str, Any]) -> list[Node]:
    """The animation curves `delete -channels` takes for a node, those the
    key commands mean by its name. `staticChannels` keeps to the curves
    whose keys all hold one value. `timeAnimationCurves` off leaves the
    curves of time, `unitlessAnimationCurves` off the driven keys."""
    found: list[Node] = []
    if is_a(node, "animCurve"):
        # Maya deletes nothing for a curve named itself
        return found
    for curve in curves_of(wiring, [wiring.names.name(node)], ordered=False):
        if curve.timed and flags.get("timeAnimationCurves") is False:
            continue
        if not curve.timed and flags.get("unitlessAnimationCurves") is False:
            continue
        if flags.get("staticChannels"):
            for pair in curve.types:
                if "fixed" in pair:
                    raise NotImplementedError(
                        f"delete -staticChannels with {curve.name}"
                    )
            if len(set(curve.values)) > 1:
                continue
        if curve.node not in found:
            found.append(curve.node)
    return found


def _input_gone(
    wiring: Wiring, plug: Attribute, word: str
) -> tuple[str | None, Node | None]:
    """What `delete -inputConnectionsAndNodes` does for the plug `word`
    names, the plug to disconnect from it and the node to delete, None
    where there is none. The node that drives the plug goes when it is
    outside the DAG and drives nothing else. A conversion on the way goes
    with the connection."""
    found = wiring.into(plug)
    if found is None:
        return None, None
    driver = found[1]
    through = driver.node.type in CONVERSIONS
    if through:
        sources, _ = wiring.ends(driver.node)
        if len(sources) != 1:
            raise NotImplementedError(f"delete of what drives {word}")
        driver = sources[0]
    node = driver.node
    outputs = 0
    for _, source, _ in wiring.entries(node):
        if source.node is node:
            outputs += 1
    if node.is_dag or outputs > 1:
        return wiring.name(driver), None
    for _, source, destination in wiring.entries(node):
        if destination.node is node and not source.node.is_dag:
            # Maya keeps what drives that node, a plain delete may not
            raise NotImplementedError(
                f"delete of what drives {word}, the driven {node.name}"
            )
    return (wiring.name(driver) if through else None), node


def _constraining(wiring: Wiring, node: Node) -> list[Node]:
    """The constraints that drive a node, without those that drive a plug
    of it that is locked, which Maya leaves."""
    found: list[Node] = []
    held: list[Node] = []
    for _, source, destination in wiring.entries(node):
        other = source.node
        if destination.node is node and is_a(other, "constraint"):
            if other not in found:
                found.append(other)
            if node.attr(instanced(destination)).locked:
                held.append(other)
    return [other for other in found if other not in held]


def _named_alone(wiring: Wiring, word: str, flags: dict[str, Any]) -> list[Named]:
    """What `delete` takes for a node named alone, the node or by a flag
    its constraints or its curves."""
    names = wiring.names
    picked = names.picked(word)
    found: list[Named] = []
    if flags.get("constraints"):
        for node, _ in picked:
            for other in _constraining(wiring, node):
                found += names.picked(names.name(other))
    elif flags.get("channels") or flags.get("staticChannels"):
        for node, _ in picked:
            for curve in _keying(wiring, node, flags):
                found += names.picked(names.name(curve))
    elif flags.get("inputConnectionsAndNodes"):
        # Maya leaves a transform and what drives it as they are
        for node, _ in picked:
            if not node.is_transform:
                raise NotImplementedError(f"delete of what drives {word}")
    else:
        found = picked
    return found


def _delete_history(scene: Scene, wiring: Wiring, args: tuple[Any, ...]) -> None:
    """`delete -constructionHistory`. A shape with no history stays as it
    is. A shape one creator node makes keeps the geometry and the component
    tags the creator gives it, and the creator goes unless it makes another
    shape. Other histories are refused, Maya keeps what they compute."""
    names = wiring.names
    found: dict[int, tuple[Node, History]] = {}
    for word in strings(args):
        for node, _ in names.picked(word):
            # Maya deletes the history of every shape under the node
            shapes = [node]
            if node.is_dag:
                shapes = [b for b in scene._subtree(node) if b._is_shape]
            for shape in shapes:
                given = history(wiring, shape)
                if given is not None:
                    found[id(shape)] = (shape, given)
    for shape, given in found.values():
        creator = given.creator
        _unwire(scene, wiring, given.position, given.plug, keep=False)
        keep_made(shape, given.created)
        if not any(source.node is creator for _, source, _ in wiring.entries(creator)):
            delete(scene, wiring, (names.name(creator),), {})


def discard(scene: Scene, wiring: Wiring, node: Node) -> None:
    """Remove a node a refused command made and its connections. What it
    drove has the value it had before."""
    records = []
    for position, _, _ in list(wiring.entries(node)):
        record = wiring.record(position)
        if record is not None:
            records.append(record)
        wiring.drop(position)
    scene._disconnect_all(records)
    scene._remove_nodes([node])


def _protected(scene: Scene, node: Node) -> bool:
    """Whether Maya refuses to delete the node, one every scene has."""
    return is_startup(node) or node.name in default_node_names(scene.version)


def _element(plug: Plug) -> str | None:
    """The object group a plug is in, an element Maya drops with the first
    of its connections that goes."""
    attribute = instanced(plug)
    position = attribute.find(".og[")
    if not attribute.startswith("iog[") or position < 0:
        return None
    return attribute[: attribute.index("]", position) + 1]


class _Removal:
    """The nodes and connections a `delete` takes away."""

    def __init__(self, scene: Scene, wiring: Wiring) -> None:
        self.scene = scene
        self.wiring = wiring
        self.doomed: dict[int, Node] = {}
        # Places of the connections that go, in the wiring
        self.cut: dict[int, tuple[Plug, Plug]] = {}
        # Object groups that go on nodes that stay, by node
        self.dropped: dict[int, tuple[Node, set[str]]] = {}
        # Nodes that stay so far and lost an input, an output
        self._lost: dict[int, list[Any]] = {}

    def doom(self, nodes: list[Node]) -> None:
        """Take the nodes away, and the nodes Maya deletes with them."""
        pending = []
        for node in nodes:
            if id(node) not in self.doomed:
                self.doomed[id(node)] = node
                pending.append(node)
        while pending:
            for node in pending:
                for position, source, destination in self.wiring.entries(node):
                    self._cut(position, source, destination)
            pending = []
            lost, self._lost = self._lost, {}
            for lost_input, lost_output, node in lost.values():
                if id(node) in self.doomed:
                    continue
                if not self._goes(node, lost_input, lost_output):
                    continue
                for below in self.scene._subtree(node):
                    if id(below) not in self.doomed:
                        self.doomed[id(below)] = below
                        pending.append(below)

    def empty(self, asked: set[int]) -> None:
        """Take away the transforms left with nothing under them by the
        constraints that go without being `asked`, and those above them."""
        found: list[Node] = []
        for node in self.doomed.values():
            if id(node) in asked or not is_a(node, "constraint"):
                continue
            above = node.parent
            while above is not None and id(above) not in self.doomed:
                if above.type != "transform" or above.locked:
                    break
                if not all(id(b) in self.doomed or b in found for b in above.children):
                    break
                found.append(above)
                above = above.parent
        if found:
            # Constraints on these may go in turn
            self.doom(found)
            self.empty(asked)

    def _cut(self, position: int, source: Plug, destination: Plug) -> None:
        if position in self.cut:
            return
        self.cut[position] = (source, destination)
        if source.node is destination.node:
            return
        for side, plug in enumerate((destination, source)):
            node = plug.node
            if id(node) in self.doomed:
                continue
            entry = self._lost.setdefault(id(node), [False, False, node])
            entry[side] = True
            element = _element(plug)
            if element is None:
                continue
            # The object group goes, with its other connections
            self.dropped.setdefault(id(node), (node, set()))[1].add(element)
            for other, start, end in self.wiring.entries(node):
                for own in (start, end):
                    if own.node is node and _element(own) == element:
                        self._cut(other, start, end)

    def _goes(self, node: Node, lost_input: bool, lost_output: bool) -> bool:
        """Whether Maya deletes a node that lost connections to deleted nodes."""
        scene = self.scene
        made = creation(node.type, scene.version)
        if made is None or node.locked or _protected(scene, node):
            return False
        if node.type == "reference":
            return False
        inputs = outputs = members = targets = joints = 0
        for position, source, destination in self.wiring.entries(node):
            if position in self.cut or source.node is destination.node:
                continue
            if source.node is node:
                outputs += 1
                continue
            inputs += 1
            if makes_member(source, destination):
                members += 1
            root = root_name(destination.attribute)
            if root == "tg":
                targets += 1
            elif root in ("m", "ma"):
                joints += 1
        chain = type_chain(node.type, scene.version)
        if "animBlendNodeBase" in chain:
            # The blend node of an animation layer goes with the plug it
            # drives, its link to the layer aside, and its curves after it
            for position, source, _ in self.wiring.entries(node):
                if position in self.cut or source.node is not node:
                    continue
                if source.attribute not in ("msg", "message"):
                    return False
            return lost_output
        if "objectSet" in chain:
            # A set goes with its last member
            return made.input_lost != "-" and not members
        if node.type == "dagPose":
            # A bind pose stays while it holds a joint
            return not joints
        if node.type == "skinCluster" and lost_input and not joints:
            return True
        if lost_input and made.input_lost != "-":
            if not inputs or (made.input_lost == "2" and not outputs):
                return True
            if "constraint" in chain and not targets:
                return True
        if lost_output and made.output_lost != "-":
            if not outputs or (made.output_lost == "2" and not inputs):
                return True
        return False


def _plan(
    scene: Scene, wiring: Wiring, targets: list[Named], by_name: bool
) -> tuple[_Removal, list[tuple[Attribute, Any]]] | None:
    """What `delete` takes away and what the plugs that stay keep, after
    every refusal. None when it takes nothing away. `by_name` is off for
    nodes a flag found."""
    names = wiring.names
    removal = _Removal(scene, wiring)
    locked = None
    protected = False
    for node, path in targets:
        if id(node) in removal.doomed:
            continue
        if _protected(scene, node):
            protected = True
            continue
        if node.locked:
            locked = locked or names.name(node, path)
            continue
        subtree = scene._subtree(node)
        held = False
        for below in subtree[1:]:
            held = held or below.locked or _protected(scene, below)
        if held:
            # Maya leaves a node that has locked children, and raises nothing
            continue
        removal.doom(subtree)
    if not removal.doomed:
        # Maya raises for a locked node only when no node it keeps silently came too
        if locked is not None and not protected:
            raise RuntimeError(f"Cannot delete locked node '{locked}'.")
        return None
    removal.empty({id(node) for node, _ in targets} if by_name else set())
    doomed = removal.doomed
    for node in doomed.values():
        if node.type == "reference":
            raise NotImplementedError(f"delete of the reference node {node.name}")
    for record in scene._storage.instances():
        # The child may be a node of a reference, which the file lacks
        for name in (record.child, record.parent):
            found_node = scene._find(name)
            if found_node is not None and id(found_node) in doomed:
                raise NotImplementedError(f"delete of the instanced node {name}")
    gone_names = {node.name for node in doomed.values()}
    for _, edits in scene._edits_mentioning(gone_names):
        for name in edited_nodes(edits):
            try:
                found_node = scene._find(name)
            except ValueError:
                continue
            if found_node is not None and id(found_node) in doomed:
                raise NotImplementedError(
                    f"delete of {name}, which a reference edit names"
                )
    # What the plugs of the nodes that stay keep, read before anything goes
    kept: list[tuple[Attribute, Any]] = []
    for source, destination in removal.cut.values():
        node = destination.node
        if id(node) in doomed or id(source.node) not in doomed:
            continue
        dropped = removal.dropped.get(id(node))
        if dropped is not None and _element(destination) in dropped[1]:
            continue
        element = node.attr(instanced(destination))
        spec = element.spec
        if spec is not None and spec.kind in _SHAPE_KINDS:
            # Maya leaves the shape as its source made it, a mesh without
            # the component tags of a creator
            given = history(wiring, node)
            if given is None:
                raise NotImplementedError(
                    f"delete of {source.node.name}, which gives {element} its {spec.kind}"
                )
            kept.append((element, given.created._replace(tags=[])))
            continue
        value = _kept(wiring, element)
        if value is None:
            continue
        own = len(element._path)
        for level, locked in element._stated_flags()[0].items():
            if locked and (
                level != own or spec is None or spec.kind not in NUMBER_KINDS
            ):
                # The value would come after the record that locks the plug
                raise NotImplementedError(
                    f"delete of {source.node.name}, which drives the locked {element}"
                )
        kept.append((element, value))
    return removal, kept


def delete(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    handled = (
        "constructionHistory",
        "channels",
        "staticChannels",
        "timeAnimationCurves",
        "unitlessAnimationCurves",
        "inputConnectionsAndNodes",
        "constraints",
    )
    check_flags("delete", flags, handled)
    names = wiring.names
    if flags.get("constructionHistory"):
        _delete_history(scene, wiring, args)
        return
    targets: list[Named] = []
    cuts: list[tuple[str, str]] = []
    for word in strings(args):
        node_name, dot, attribute = word.partition(".")
        if not dot:
            targets += _named_alone(wiring, word, flags)
            continue
        if flags.get("inputConnectionsAndNodes"):
            node, _ = names.one(node_name)
            source, gone = _input_gone(wiring, node.attr(attribute), word)
            if source is not None:
                cuts.append((source, word))
            if gone is not None:
                targets += names.picked(names.name(gone))
            continue
        # Maya deletes no plug, and raises nothing for one that exists
        if not any(has_attribute(node, attribute) for node, _ in names.find(node_name)):
            raise ValueError(f"No object matches name: {word}")
    for node, _ in targets:
        if node.type == "animLayer":
            # Maya takes the layers under it, and what they blend, along
            raise NotImplementedError(f"delete of the animation layer {node.name}")
    by_name = not flags.get("constraints")
    plan = _plan(scene, wiring, targets, by_name)
    if cuts:
        # Refused first, then the connections go, which changes the plan
        for cut in cuts:
            disconnect(scene, wiring, cut, {})
        plan = _plan(scene, wiring, targets, by_name)
    if plan is None:
        return
    bypassed = False
    for node, _ in targets:
        if node.type in CONVERSIONS and id(node) in plan[0].doomed:
            # Maya connects the source of a conversion node to its
            # destinations before it deletes it, which changes what the
            # others keep
            bypassed = _bypass(wiring, node) or bypassed
    if bypassed:
        plan = _plan(scene, wiring, targets, by_name)
        assert plan is not None  # the same nodes go
    removal, kept = plan
    doomed = removal.doomed
    for node in doomed.values():
        names.keep(node.name)
    records = []
    for position in sorted(removal.cut):
        record = wiring.record(position)
        if record is not None:
            records.append(record)
        wiring.drop(position)
    scene._disconnect_all(records)
    for element, value in kept:
        if isinstance(value, Created):
            keep_made(element.node, value)
        elif not _drivers(wiring, element):
            # A locked plug keeps its value too
            element._write(value)
    for node, elements in removal.dropped.values():
        if id(node) in doomed:
            continue
        for record in node._record.attributes():
            name = record.name
            for element in elements:
                # Files leave the index off the first instance
                for prefix in (element, element.replace("iog[0]", "iog", 1)):
                    if name == prefix or name.startswith(f"{prefix}."):
                        node._record.remove_records([record])
        node._forget_attributes()
    scene._remove_nodes(list(doomed.values()))


def disconnect(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> str:
    """`disconnectAttr`, which deletes a conversion node the connection went
    through, as Maya does."""
    told, middle = disconnect_attr(scene, wiring, args, flags)
    if middle is not None:
        delete(scene, wiring, (middle.name,), {})
    return told


def _bypass(wiring: Wiring, node: Node) -> bool:
    """Connect the source of a conversion node to its destinations, through
    a new node where the units differ, as Maya does before deleting it.
    Whether it connected any."""
    sources, destinations = wiring.ends(node)
    for source in sources:
        for destination in destinations:
            plugs = (wiring.name(source), wiring.name(destination))
            connect_attr(wiring.names.scene, wiring, plugs, {"force": True})
    return bool(sources and destinations)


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
        driven = scene._driven_plugs(node)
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
        raise NotImplementedError("parent removeObject")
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
            # Maya skips a node that is there already
            continue
        if node.locked:
            raise RuntimeError(
                f"Node '{node.path}' is locked and cannot be reparented."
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
            name = next_name(scene, "transform")
            above = create_named(names, wiring, "transform", name, path)
            write(wiring(), above, holder)
        was = node.parent
        name = _free_name(scene, node.name, True, above)
        if name != node.name:
            node.rename(name, shapes=not node._is_shape)
        scene._reparent(node, above)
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
