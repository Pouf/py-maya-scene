"""What scripts ask of rigs: `skinCluster -query`, `skinPercent -query`,
constraint queries, `ikHandle -query`, `joint -query`, `camera -query`,
`blendShape -query` and `transformLimits -query`, read from the nodes'
values and connections, measured in Maya 2022 and 2025 on `rig`."""

from __future__ import annotations

import logging
import math
import re
from functools import partial
from typing import TYPE_CHECKING, Any, Callable, Iterable

from ..models.name_index import joined
from ..models.rename import taken_elsewhere
from ..resolvers.file_attributes import maya_year
from .attributes import get_attr, internal, three
from .components import component_of, is_component, points_named
from .connections import instanced
from .edits import (
    connect_attr,
    legal_name,
    named,
    next_name,
    rename,
    resolved_name,
    set_attr,
    set_free,
)
from .flags import (
    COMMAND_ERROR,
    NOT_ENOUGH,
    check_flags,
    one_string,
    single,
    strings,
)
from .geometry import deformed_shapes
from .history import list_history
from .names import in_namespace
from .node_edits import create_named
from .nodes import check_there, first_shape, is_a, long_name
from .transforms import (
    IDENTITY,
    PIVOT_NAMES,
    Placement,
    cross,
    decompose,
    euler,
    inverse,
    multiply,
    parent_matrix,
    point,
    world_matrix,
    write,
)

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names


def _value(wiring: Wiring, node: Node, attribute: str) -> Any:
    return get_attr(wiring, (f"{wiring.names.name(node)}.{attribute}",), {})


def _sources(wiring: Wiring, node: Node, attribute: str) -> dict[int, Node]:
    """The nodes connected into the elements of a multi, by index, or into
    a plug, at index 0. `attribute` is the short name of the multi and of
    the child the connections reach, `tg.tpm`."""
    multi, _, child = attribute.partition(".")
    found = {}
    for _, source, destination in wiring.entries(node):
        if destination.node is not node:
            continue
        name = instanced(destination)
        head, bracket, rest = name.partition("[")
        if head != multi:
            continue
        if not bracket:
            found[0] = source.node
            continue
        index, _, tail = rest.partition("]")
        if tail.lstrip(".") == child:
            found[int(index)] = source.node
    return found


# The shapes a deformer is named by, a cluster's handle and a lattice
_HANDLES = ("clusterHandle", "lattice", "baseLattice")


def deformer_of(wiring: Wiring, node: Node, kind: str) -> Node | None:
    """The node when it is a deformer of a type, or the first one its handle
    drives or its shape has in its history."""
    names = wiring.names
    if is_a(node, kind):
        return node
    shape = first_shape(node)
    if shape.type in _HANDLES:
        for plug in wiring.ends(shape)[1]:
            if is_a(plug.node, kind):
                return plug.node
    if not shape._is_shape:
        return None
    # A hidden geometry has its deformers too
    for name in list_history(wiring, (names.name(shape),), {}) or []:
        other, _ = names.one(name)
        if is_a(other, kind):
            return other
    return None


def deformer_named(wiring: Wiring, args: tuple[Any, ...], kind: str) -> Node:
    """The one deformer of a type that names stand for."""
    names = wiring.names
    named_nodes: list[Node] = []
    for word in strings(args):
        if is_component(names, word):
            node = component_of(names, word)[0]
        else:
            node, _ = names.one(word)
        if node not in named_nodes:
            named_nodes.append(node)
    if len(named_nodes) != 1:
        raise RuntimeError("A single deformer should be specified in edit/query mode.")
    (node,) = named_nodes
    found = deformer_of(wiring, node, kind)
    if found is not None:
        return found
    if maya_year(names.scene.version) == 2022 and node.is_dag:
        node = first_shape(node)
        if not node._is_shape:
            raise RuntimeError("Item selected is not a deformer.")
    raise RuntimeError(
        f"Expected a {kind} deformer or a deformed shape. "
        f"Found '{names.name(node)}' instead."
    )


def matched(names: Names, word: str) -> Node:
    """The node a rigging command is given by name."""
    found = names.find(word) if word else []
    if not found:
        raise RuntimeError(f"Found 0 matches for '{word}'.")
    return names.one(word)[0]


def influence_of(names: Names, influences: dict[int, Node], word: str) -> int:
    """The index of the influence `skinPercent` names."""
    node = matched(names, word)
    for index, influence in influences.items():
        if influence is node:
            return index
    raise RuntimeError(f"{word} is not an influence object for this skin.")


def percent_skin(wiring: Wiring, word: str, vertices: list[str]) -> Node | None:
    """The skin cluster `skinPercent` names, None when it deforms none of the
    shapes the vertices are of."""
    for vertex in vertices:
        check_there(wiring.names, vertex)
    found = wiring.names.find(word)
    if not found or found[0][0].type != "skinCluster":
        raise RuntimeError("No match for skin cluster.")
    node = found[0][0]
    for vertex in vertices:
        shape = first_shape(wiring.names.one(vertex.partition(".")[0])[0])
        above = list_history(wiring, (wiring.names.name(shape),), {}) or []
        if wiring.names.name(node) not in above:
            return None
    return node


def _shapes_of(wiring: Wiring, node: Node) -> list[str] | None:
    """The shapes a deformer gives their geometry, by name."""
    shapes = deformed_shapes(wiring, node)
    return [wiring.names.name(shape) for _, shape in shapes] or None


# The settings of a skin cluster and the attributes that hold them, the one
# Maya answers of several first
SKIN_SETTINGS = {
    "skinMethod": "skinningMethod",
    "normalizeWeights": "normalizeWeights",
    "maximumInfluences": "maxInfluences",
    "bindMethod": "bindMethod",
}


def skin_cluster(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    handled = (
        "query",
        "influence",
        "weightedInfluence",
        "geometry",
        "deformerTools",
        "obeyMaxInfluences",
        "dropoffRate",
        "lockWeights",
        *SKIN_SETTINGS,
    )
    check_flags("skinCluster", flags, handled)
    node = deformer_named(wiring, args, "skinCluster")
    names = wiring.names
    influences = _sources(wiring, node, "ma")
    for flag, attribute in SKIN_SETTINGS.items():
        if flags.get(flag):
            return int(_value(wiring, node, attribute))
    if flags.get("obeyMaxInfluences"):
        return bool(_value(wiring, node, "maintainMaxInfluences"))
    asked = flags.get("influence")
    if flags.get("lockWeights"):
        if not isinstance(asked, str):
            raise NotImplementedError("skinCluster query of lockWeights alone")
        return bool(_value(wiring, matched(names, asked), "lockInfluenceWeights"))
    if flags.get("dropoffRate"):
        # Maya answers the rate of one influence only
        found = names.find(asked) if isinstance(asked, str) else []
        for index, influence in influences.items():
            if found and influence is found[0][0]:
                return float(_value(wiring, node, f"dropoff[{index}]"))
        return None
    if flags.get("deformerTools"):
        return [influences[index].path for index in sorted(influences)] or None
    found = []
    if flags.get("geometry"):
        found += _shapes_of(wiring, node) or []
    if flags.get("influence") or flags.get("weightedInfluence"):
        weighted = influences if flags.get("influence") else _weighted(node)
        for index in sorted(influences):
            if index in weighted:
                found.append(names.name(influences[index]))
    return found or None


def _weights(node: Node, vertex: int) -> dict[int, float]:
    """The weights of a vertex by influence index, those the node stores."""
    found = {}
    element = node.attr(f"wl[{vertex}].w")
    for index in element._element_indices():
        found[index] = float(node.attr(f"wl[{vertex}].w[{index}]").value)
    return found


def _all_weights(node: Node) -> dict[int, dict[int, float]]:
    lists = node.attr("wl")._sparse_elements()
    if lists is not None:
        return lists
    found = {}
    for vertex in node.attr("wl")._element_indices():
        found[vertex] = _weights(node, vertex)
    return found


def _weighted(node: Node) -> set[int]:
    found = set()
    for vertex in node.attr("wl")._element_indices():
        for index, weight in _weights(node, vertex).items():
            if weight:
                found.add(index)
    return found


def skin_percent(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """With `query`, the weights of a vertex for every influence, the mean
    weight of vertices for one `transform`, or the influences with
    `transform` given nothing, those that reach `ignoreBelow`."""
    check_flags("skinPercent", flags, ("query", "value", "transform", "ignoreBelow"))
    words = strings(args)
    points = [word for word in words[1:] if is_component(wiring.names, word)]
    node = percent_skin(wiring, words[0], points)
    if "transform" not in flags and not flags.get("value"):
        raise RuntimeError("Use either value or transform flags in query mode.")
    if not points:
        raise RuntimeError("No components were selected for the query.")
    if node is None:
        return None
    names = wiring.names
    influences = _sources(wiring, node, "ma")
    asked = flags.get("transform")
    index = None
    if asked is not None:
        index = influence_of(names, influences, str(asked))
    vertices = points_named(wiring, points)
    if len(vertices) == 1:
        weights = [_weights(node, vertices[0])]
    else:
        stored = _all_weights(node)
        weights = [stored.get(vertex, {}) for vertex in vertices]
    if index is not None:
        return sum(held.get(index, 0.0) for held in weights) / len(weights)
    if flags.get("value") and len(vertices) != 1:
        raise RuntimeError("Query point weights only for a single point.")
    least = flags.get("ignoreBelow")
    found: list[Any] = []
    for number in sorted(influences):
        reached = max(held.get(number, 0.0) for held in weights)
        if least is None or reached >= float(least):
            name = names.name(influences[number])
            found.append(reached if flags.get("value") else name)
    return found or None


def constraint(
    command: str, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """What the constraint of a node holds, by default its name, None for a
    node with no such constraint."""
    handled = ("query", "targetList", "weightAliasList", "maintainOffset", "offset")
    check_flags(command, flags, (*handled, "weight", "name"))
    if len(strings(args)) > 1:
        raise RuntimeError("Cannot specify targets for this query.")
    word = single(command, args)
    names = wiring.names
    name, dot, _ = word.partition(".")
    node, _ = names.one(name)
    if dot or not node.is_dag:
        raise RuntimeError("Invalid Object.")
    if flags.get("weight"):
        # Maya wants the targets, which it does not take in a query
        raise RuntimeError("Target list was empty or contained no valid targets.")
    if node.type != command:
        driven = "ikHandle" if command == "poleVectorConstraint" else "transform"
        if node._is_shape and node.parent is not None:
            node = node.parent
            told = node
        else:
            told = None if is_a(node, driven) else node
        if told is not None:
            raise RuntimeError(
                f"Target {names.name(told)} not valid. Targets must be of type {driven}."
            )
        under = [child for child in node.children if child.type == command]
        if not under:
            return None
        node = under[0]
    targets = _sources(wiring, node, "tg.tpm")
    if not targets:
        targets = _sources(wiring, node, "tg.tt")
    # A node of a reference that is not loaded is no target
    targets = {i: target for i, target in targets.items() if target.is_dag}
    if flags.get("targetList"):
        return [names.name(targets[index]) for index in sorted(targets)] or None
    if flags.get("weightAliasList"):
        # The weights are added attributes `w0`, `w1`, named after the
        # targets, that drive the targets' weights
        weights = {}
        for _, source, destination in wiring.entries(node):
            attribute = destination.attribute
            if destination.node is node and attribute.endswith(".tw"):
                index = int(attribute[3:].partition("]")[0])
                weights[index] = long_name(node, source.attribute)
        found = [weights.get(i, long_name(node, f"w{i}")) for i in sorted(targets)]
        return found or None
    if flags.get("offset"):
        # In centimetres and radians whatever the units of the scene
        return three(wiring, node, "offset")
    return names.name(node)


# What `ikHandle` answers when several flags are asked, the first of these
_IK_ORDER = ("solver", "endEffector", "startJoint", "jointList")
_IK_ORDER += ("weight", "sticky", "priority", "positionWeight", "name")


def handle_named(names: Names, args: tuple[Any, ...]) -> Node:
    """The one IK handle that names stand for."""
    found: list[Node] = []
    for word in strings(args):
        node, _ = names.one(word)
        if node not in found:
            found.append(node)
    if not found or found[0].type != "ikHandle":
        raise RuntimeError("No handle selected.")
    if len(found) > 1:
        raise NotImplementedError("ikHandle of several objects")
    return found[0]


def ik_handle(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("ikHandle", flags, ("query", *_IK_ORDER, "snapHandleToEffector"))
    names = wiring.names
    node = handle_named(names, args)
    asked = [flag for flag in _IK_ORDER if flags.get(flag)]
    if not asked:
        return None
    chain = len([flag for flag in asked if flag in _IK_ORDER[:4]])
    if chain not in (0, len(asked)) or {"weight", "sticky"} <= set(asked):
        raise NotImplementedError(f"ikHandle query of {asked}")
    # Maya answers one flag
    flags = {asked[0]: True}
    if flags.get("name"):
        return names.name(node)
    if flags.get("weight"):
        return float(_value(wiring, node, "weight"))
    if flags.get("positionWeight"):
        return float(_value(wiring, node, "poWeight"))
    if flags.get("priority"):
        return int(_value(wiring, node, "priority"))
    start = _sources(wiring, node, "hsj").get(0)
    effector = _sources(wiring, node, "hee").get(0)
    if flags.get("startJoint"):
        return names.name(start) if start is not None else None
    if flags.get("endEffector"):
        return names.name(effector) if effector is not None else None
    if flags.get("solver"):
        solver = _sources(wiring, node, "hsv").get(0)
        return names.name(solver) if solver is not None else None
    if flags.get("jointList"):
        if start is None or effector is None:
            return None
        # The joints from the start one down to the effector's parent
        chain = []
        current = effector.parent
        while current is not None and current is not start:
            if current.type == "joint":
                chain.append(current)
            current = current.parent
        if current is None:
            raise NotImplementedError(f"ikHandle jointList of {node.name}")
        return [names.name(joint) for joint in [start, *reversed(chain)]]
    return "sticky" if _value(wiring, node, "stickiness") else "off"


# The plugs `joint` flags set, both when a joint is made and edited
_JOINT_PLUGS = {
    "radius": ("radius",),
    "scaleOrientation": ("rotateAxis",),
    "scale": ("scale",),
}
for _axis in "XYZ":
    _JOINT_PLUGS[f"angle{_axis}"] = (f"rotate{_axis}",)
    _JOINT_PLUGS[f"limit{_axis}"] = (f"minRot{_axis}Limit", f"maxRot{_axis}Limit")
    _JOINT_PLUGS[f"stiffness{_axis}"] = (f"stiffness{_axis}",)
    _JOINT_PLUGS[f"limitSwitch{_axis}"] = (
        f"minRot{_axis}LimitEnable",
        f"maxRot{_axis}LimitEnable",
    )
_JOINT_FLAGS = (
    "name",
    "position",
    "absolute",
    "relative",
    "orientation",
    "scaleCompensate",
    "degreeOfFreedom",
    "rotationOrder",
    "setPreferredAngles",
    "assumePreferredAngles",
    "orientJoint",
    "secondaryAxisOrient",
    "children",
    *_JOINT_PLUGS,
)
_ORDERS = ("xyz", "yzx", "zxy", "xzy", "yxz", "zyx")


def joint_words(words: list[str]) -> list[str]:
    """What the words of `joint` stand for, a pivot for its node. Maya passes
    over the other plugs."""
    kept = []
    for word in words:
        name, _, plug = word.partition(".")
        if not plug or plug in PIVOT_NAMES:
            kept.append(name)
    return kept


def _check_unlocked(
    wiring: Wiring, node: Node, plugs: Iterable[str], connected: bool = False
) -> None:
    """Refuse the plugs Maya sets though they are locked, or `connected`."""
    for plug in plugs:
        attribute = node.attr(plug)
        driven = wiring.into(attribute) is not None
        if driven and connected or attribute.locked and not driven:
            raise NotImplementedError(f"{node.name}.{plug}, locked or connected")


def _check_joint_plugs(wiring: Wiring, node: Node, flags: dict[str, Any]) -> None:
    for flag, plugs in _JOINT_PLUGS.items():
        if flags.get(flag) is None:
            continue
        if flag == "radius" or flag in ("limitX", "limitY", "limitZ"):
            _check_unlocked(wiring, node, plugs)
        elif flag.startswith("stiffness"):
            _check_unlocked(wiring, node, plugs, connected=True)
    if flags.get("degreeOfFreedom") is not None:
        kinds = ("jointTypeX", "jointTypeY", "jointTypeZ")
        _check_unlocked(wiring, node, kinds, connected=True)


def _check_joint(flags: dict[str, Any]) -> None:
    """Refuse what Maya finds wrong in the flags of a joint."""
    if flags.get("rotationOrder", "xyz") not in _ORDERS:
        raise RuntimeError(COMMAND_ERROR)
    if set(str(flags.get("degreeOfFreedom") or "")) - set("xyz"):
        raise RuntimeError(COMMAND_ERROR)
    if flags.get("setPreferredAngles") and flags.get("assumePreferredAngles"):
        raise RuntimeError(
            "Flags setPreferred and assumePreferred are mutually exclusive; the "
            "flags are ignored."
        )


def make_joint(
    names: Names,
    wiring: Callable[[], Wiring],
    selected: list[Node],
    flags: dict[str, Any],
) -> Node:
    """A joint under the transform of the DAG node selected, or the world,
    at a `position` in the world, or in its parent with `relative`. The
    scale of a parent joint drives its inverse scale."""
    check_flags("joint", flags, _JOINT_FLAGS)
    _check_joint(flags)
    if flags.get("children"):
        text = "The -children flag was ignored."
        log.warning(f"{text} It cannot be used in the creation mode.")
    held = [node for node in selected if node.is_dag]
    if len(held) > 1 and len(held) == len(selected):
        raise RuntimeError("Only one transform or joint can be selected for creation")
    if len(selected) > 1:
        raise NotImplementedError("joint with several nodes selected")
    parent = held[0] if held else None
    if parent is not None and parent._is_shape:
        # Under the transform of a shape
        parent = parent.parent
    scene = names.scene
    resolve = partial(resolved_name, dag=True, parent=parent)
    name = named(names, flags, in_namespace(names, "joint"), resolve)
    made = create_named(
        names, wiring, "joint", name, names.name(parent) if parent else None
    )
    # Maya's joint takes rotation limits of a whole turn either way
    turn = 2 * math.pi / scene.units.size("angle")
    set_attr(wiring(), (f"{names.name(made)}.minRotLimit", -turn, -turn, -turn), {})
    set_attr(wiring(), (f"{names.name(made)}.maxRotLimit", turn, turn, turn), {})
    linear = scene.units.size("linear")
    position = flags.get("position")
    given = [float(n) * linear for n in position or (0, 0, 0)]
    if flags.get("relative") or parent is None or position is None:
        # With no position it is where its parent is
        local = given
    else:
        world = world_matrix(wiring(), parent, parent.path)
        local = list(point(given, inverse(world)))
    values = {"translate": local}
    if flags.get("orientation") is not None:
        angle = scene.units.size("angle")
        values["jointOrient"] = [float(n) * angle for n in flags["orientation"]]
    write(wiring(), made, values)
    if parent is not None and parent.type == "joint":
        connect_attr(
            scene,
            wiring(),
            (f"{names.name(parent)}.scale", f"{names.name(made)}.inverseScale"),
            {},
        )
    _joint_settings(wiring(), made, flags)
    return made


def _joint_settings(wiring: Wiring, node: Node, flags: dict[str, Any]) -> None:
    """What the flags set on a joint besides its place, but for what is locked
    or connected. A rotation left out of the degrees of freedom is locked, the
    others are not."""
    name = wiring.names.name(node)
    for flag, plugs in _JOINT_PLUGS.items():
        value: Any = flags.get(flag)
        if value is None:
            continue
        if flag == "radius" and wiring.into(node.attr("radius")) is not None:
            # Not even held over a curve
            continue
        if flag.startswith("limitSwitch"):
            value = (bool(value), bool(value))
        elif flag.startswith("stiffness"):
            value = min(max(float(value), 0.0), 100.0)
        if len(plugs) == 1:
            given = value if isinstance(value, (list, tuple)) else (value,)
            set_free(wiring, node, plugs[0], *given)
            continue
        for plug, number in zip(plugs, value):
            set_free(wiring, node, plug, number)
            if flag.startswith("limit") and "Enable" not in plug:
                set_free(wiring, node, f"{plug}Enable", True)
    if flags.get("rotationOrder") is not None:
        order = _ORDERS.index(str(flags["rotationOrder"]))
        set_free(wiring, node, "rotateOrder", order)
    if flags.get("scaleCompensate") is not None:
        compensates = bool(flags["scaleCompensate"])
        set_free(wiring, node, "segmentScaleCompensate", compensates)
    if flags.get("degreeOfFreedom") is not None:
        free = str(flags["degreeOfFreedom"])
        for axis in "XYZ":
            turns = axis.lower() in free
            set_attr(wiring, (f"{name}.jointType{axis}", turns), {})
            set_attr(wiring, (f"{name}.rotate{axis}",), {"lock": not turns})
    if flags.get("setPreferredAngles"):
        turned = get_attr(wiring, (f"{name}.rotate",), {})[0]
        set_free(wiring, node, "preferredAngle", *turned)
    if flags.get("assumePreferredAngles"):
        turned = get_attr(wiring, (f"{name}.preferredAngle",), {})[0]
        set_free(wiring, node, "rotate", *turned)


# The world axis a joint's second axis leans to, by `secondaryAxisOrient`
_UP = {"yup": (0.0, 1.0, 0.0), "ydown": (0.0, -1.0, 0.0), "zup": (0.0, 0.0, 1.0)}
_UP["zdown"] = (0.0, 0.0, -1.0)


def _turned(wiring: Wiring, node: Node) -> bool:
    return any(abs(v) > 1e-12 for v in Placement(wiring, node).values["rotate"])


def _oriented(wiring: Wiring, node: Node, flags: dict[str, Any]) -> Callable[[], None]:
    """What turns joints so x aims at their child joint and y leans to a world
    axis, or an end joint to the world's axes, by their joint orient, their
    children kept in place. Maya skips a joint that is turned and does
    nothing when a child joint is."""
    way = str(flags["orientJoint"])
    second = flags.get("secondaryAxisOrient")
    if way != "none" and sorted(way) != ["x", "y", "z"]:
        raise RuntimeError(
            "The argument of orientJoint flag should be a string of combination of "
            "x, y, and z."
        )
    if second is not None and not re.match(r"[xyz](up|down)$", str(second)):
        raise RuntimeError("Invalid secondary axis. Valid arguments are: x, y, or z.")
    if way not in ("xyz", "none") or way == "xyz" and second not in _UP:
        raise NotImplementedError("joint -orientJoint but xyz with y or z up or down")
    up = None if way == "none" else _UP[str(second)]
    names = wiring.names
    joints = [node]
    # How each joint turned by the command goes, its axes in the world
    turns: dict[int, list[float]] = {}
    if flags.get("children"):
        position = 0
        while position < len(joints):
            joints += [c for c in joints[position].children if c.type == "joint"]
            position += 1
    for joint in joints:
        if len(joint.paths) != 1:
            raise NotImplementedError(
                f"joint -orientJoint of {joint.name}, an instance"
            )
        for child in joint.children:
            if child.type != "joint":
                raise NotImplementedError(
                    f"joint -orientJoint of {joint.name}, not over joints"
                )
            if _turned(wiring, child):
                text = f"Transform {names.name(child)} has non-zero rotations."
                log.warning(f"Cannot perform joint orientation. {text}")
                return lambda: None
        placed = Placement(wiring, joint)
        if any(abs(v) > 1e-12 for v in placed.values["rotateAxis"]):
            raise NotImplementedError(
                f"joint -orientJoint of {joint.name}, a rotate axis"
            )
        if any(abs(v - 1) > 1e-12 for v in placed.values["scale"]):
            raise NotImplementedError(f"joint -orientJoint of {joint.name}, scaled")
        if up is None:
            _, _, turns[id(joint)] = decompose(parent_matrix(wiring, joint.paths[0]))
        elif not _turned(wiring, joint):
            turns[id(joint)] = _aimed(wiring, joint, up)

    def change() -> None:
        if id(node) not in turns:
            # Only the joint named can be turned here, and Maya then leaves
            # those under it, telling it a second time
            text = f"Skipping {names.name(node)}: It has non-zero rotations."
            log.warning(text)
            if not (flags.get("children") or flags.get("zeroScaleOrient")):
                raise RuntimeError(COMMAND_ERROR)
            log.warning(text)
            return
        for joint in joints:
            _turn_joint(wiring, joint, turns[id(joint)])

    return change


def _aimed(wiring: Wiring, joint: Node, up: tuple[float, ...]) -> list[float]:
    """The axes a joint gets, x at its child and y to `up`, or those of the
    world for an end joint."""
    scale, _, _ = decompose(parent_matrix(wiring, joint.paths[0]))
    name = f"joint -orientJoint of {joint.name}"
    if any(abs(v - 1) > 1e-9 for v in scale):
        raise NotImplementedError(f"{name}, under a scale")
    turn = list(IDENTITY)
    if not joint.children:
        return turn
    if len(joint.children) > 1:
        raise NotImplementedError(f"{name}, several children")
    child = joint.children[0]
    here = world_matrix(wiring, joint, joint.paths[0])[12:15]
    there = world_matrix(wiring, child, child.paths[0])[12:15]
    aim = [b - a for a, b in zip(here, there)]
    length = math.sqrt(sum(v * v for v in aim))
    if length < 1e-12:
        raise NotImplementedError(f"{name}, on its child")
    x = [v / length for v in aim]
    along = sum(a * b for a, b in zip(up, x))
    y = [a - along * b for a, b in zip(up, x)]
    size = math.sqrt(sum(v * v for v in y))
    if size < 1e-9:
        raise NotImplementedError(f"{name}, aimed up")
    y = [v / size for v in y]
    turn[0:3], turn[4:7], turn[8:11] = x, y, cross(x, y)
    return turn


def _turn_joint(wiring: Wiring, joint: Node, turn: list[float]) -> None:
    """Give a joint axes in the world by its joint orient, its child kept
    where it is."""
    path = joint.paths[0]
    _, _, above_turn = decompose(parent_matrix(wiring, path))
    here = world_matrix(wiring, joint, path)
    kids = [
        (child, world_matrix(wiring, child, child.paths[0])) for child in joint.children
    ]
    write(
        wiring,
        joint,
        {"jointOrient": euler(multiply(turn, inverse(above_turn)), 0)},
    )
    # The children keep their place and their turn in the world
    placed_turn = list(turn)
    placed_turn[12:15] = here[12:15]
    back = inverse(placed_turn)
    for child, world in kids:
        moved = point(world[12:15], back)
        kept = list(world)
        kept[12:15] = [0.0, 0.0, 0.0]
        orient = euler(multiply(kept, inverse(turn)), 0)
        write(wiring, child, {"translate": moved, "jointOrient": orient})


def edit_joint(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """Change the first joint named, the others are left as they are."""
    words = joint_words(strings(args))
    for word in words:
        wiring.names.one(word)
    node = wiring.names.one(words[0])[0] if words else None
    if len(flags) == 1 or node is None or node.type != "joint":
        raise RuntimeError(COMMAND_ERROR)
    _check_joint(flags)
    if "secondaryAxisOrient" in flags and "orientJoint" not in flags:
        raise RuntimeError(
            "Flag secondaryAxisOrient can only be used in conjunction with the "
            "orientJoint flag."
        )
    check_flags("joint", flags, ("edit", "zeroScaleOrient", "component", *_JOINT_FLAGS))
    if flags.get("children") and "orientJoint" not in flags:
        raise NotImplementedError("joint -edit -children")
    if flags.get("rotationOrder") is not None and _turned(wiring, node):
        raise NotImplementedError(f"joint -rotationOrder of {node.name}, turned")
    # Refused before a value is set
    turn = None
    if flags.get("orientJoint") is not None:
        turn = _oriented(wiring, node, flags)
    place = _moved_joint(wiring, node, flags)
    _check_joint_plugs(wiring, node, flags)
    _joint_settings(wiring, node, flags)
    if turn is not None:
        turn()
    place()
    if flags.get("name"):
        names = wiring.names
        rename(names.scene, names, (names.name(node), str(flags["name"])), {}, ())


def _moved_joint(
    wiring: Wiring, node: Node, flags: dict[str, Any]
) -> Callable[[], None]:
    """What gives a joint the place and the orientation of the flags. Its
    children go along but with `component`."""
    names = wiring.names
    values: dict[str, list[float]] = {}
    path = node.paths[0]
    above = parent_matrix(wiring, path)
    position = flags.get("position")
    relative = bool(flags.get("relative"))
    if position is None and (
        relative or flags.get("absolute") or flags.get("component")
    ):
        # Maya reads no position as the origin
        position = (0.0, 0.0, 0.0)
        relative = relative and not flags.get("absolute")
    if position is not None:
        linear = names.scene.units.size("linear")
        given = [float(n) * linear for n in position]
        if not relative:
            given = list(point(given, inverse(above)))
        values["translate"] = given
    if flags.get("orientation") is not None:
        _, _, turned = decompose(above)
        if max(abs(a - b) for a, b in zip(turned, IDENTITY)) > 1e-12:
            raise NotImplementedError("joint -edit -orientation under a turned node")
        angle = names.scene.units.size("angle")
        values["jointOrient"] = [float(n) * angle for n in flags["orientation"]]
    apart = bool(flags.get("component"))
    if apart and set(flags) - {"edit", "component", "position", "relative", "absolute"}:
        raise NotImplementedError("joint -edit -component but with position")
    if len(node.paths) > 1:
        raise NotImplementedError(f"joint -edit of {node.name}, an instance")
    held = []
    if apart:
        for child in node.children:
            world = world_matrix(wiring, child, child.paths[0])
            held.append((child, list(world[12:15])))

    def change() -> None:
        if values:
            write(wiring, node, values)
        for child, place in held:
            back = inverse(world_matrix(wiring, node, path))
            write(wiring, child, {"translate": list(point(place, back))})

    return change


def joint(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    words = joint_words(strings(args))
    if len(words) > 1:
        raise RuntimeError("No multiple selection for query.")
    names = wiring.names
    if not words or names.one(words[0])[0].type != "joint":
        raise RuntimeError(COMMAND_ERROR)
    node, path = names.one(words[0])
    if flags.get("secondaryAxisOrient"):
        raise RuntimeError("Invalid secondary axis. Valid arguments are: x, y, or z.")
    if flags.get("children") and any(c.type == "joint" for c in node.children):
        raise RuntimeError("No multiple selection for query.")
    check_flags("joint", flags, ("query", "exists", *_JOINT_FLAGS))
    if flags.get("exists"):
        return False
    # A text or a state goes before any number
    if flags.get("name"):
        return names.name(node)
    texts = ("scaleCompensate", "degreeOfFreedom", "rotationOrder")
    asked = [flag for flag in texts if flags.get(flag)]
    if len(asked) > 1:
        raise NotImplementedError(f"joint query of {sorted(flags)}")
    if flags.get("scaleCompensate"):
        return bool(_value(wiring, node, "segmentScaleCompensate"))
    if flags.get("degreeOfFreedom"):
        return _value(wiring, node, "jointType")
    if flags.get("rotationOrder"):
        return _ORDERS[int(_value(wiring, node, "rotateOrder"))]
    numbers = [flag for flag in _JOINT_PLUGS if flags.get(flag) and flag != "radius"]
    placed = [f for f in ("position", "orientation", "radius") if flags.get(f)]
    if len(numbers) + bool(placed) > 1:
        raise NotImplementedError(f"joint query of {sorted(flags)}")
    found: list[Any] = []
    if flags.get("relative"):
        found += _value(wiring, node, "translate")[0]
    elif flags.get("position") or flags.get("absolute"):
        where = point((0.0, 0.0, 0.0), Placement(wiring, node).matrix())
        world = point(where, parent_matrix(wiring, path))
        linear = names.scene.units.size("linear")
        found += [number / linear for number in world]
    if flags.get("orientation"):
        found += _value(wiring, node, "jointOrient")[0]
    for flag in (*numbers, "radius"):
        if not flags.get(flag):
            continue
        for plug in _JOINT_PLUGS[flag]:
            value = _value(wiring, node, plug)
            found += value[0] if isinstance(value, list) else [value]
    return found or None


# `camera` flags answered by the attribute of their name of the camera shape
_CAMERA_VALUES = (
    "horizontalFilmAperture",
    "verticalFilmAperture",
    "orthographic",
    "nearClipPlane",
    "farClipPlane",
    "centerOfInterest",
    "focalLength",
    "lensSqueezeRatio",
    "orthographicWidth",
    "overscan",
    "horizontalFilmOffset",
    "verticalFilmOffset",
    "cameraScale",
    "motionBlur",
    "shutterAngle",
    "panZoomEnabled",
    "horizontalPan",
    "verticalPan",
    "zoom",
    "horizontalShake",
    "verticalShake",
    "filmRollValue",
    "filmTranslateH",
    "filmTranslateV",
    "displayFilmGate",
    "displayResolution",
    "displayGateMask",
    "displaySafeAction",
)
_CAMERA_STATES = (
    "orthographic",
    "motionBlur",
    "panZoomEnabled",
    "displayFilmGate",
    "displayResolution",
    "displayGateMask",
    "displaySafeAction",
)


def list_cameras(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str]:
    """The transforms of the cameras by name, those of a kind with
    `perspective` or `orthographic`."""
    check_flags("listCameras", flags, ("perspective", "orthographic"))
    names = wiring.names
    found = []
    for node in names.nodes:
        if not is_a(node, "camera") or node.parent is None:
            continue
        flat = bool(_value(wiring, node, "orthographic"))
        if flags.get("perspective") and flat or flags.get("orthographic") and not flat:
            continue
        found.append(names.name(node.parent))
    return sorted(found)


_FILM_FITS = ("fill", "horizontal", "vertical", "overscan")


def make_camera(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> list[str]:
    """A camera transform and its shape, named `camera1` and `cameraShape1`
    or after `name`, with a number Maya always adds, then the flags given."""
    for flag in flags:
        if flag not in ("name", "lockTransform", "filmFit", *_CAMERA_VALUES):
            raise NotImplementedError(f"camera with {flag}")
    _check_film_fit(flags)
    _check_camera(wiring(), None, flags)
    base = str(flags.get("name") or "camera")
    stem = legal_name(base[:-1] if base.endswith("#") else base)
    scene = names.scene
    # The transform takes the name without its digits and a number, the shape
    # the whole name, `Shape` and a number of its own
    short = stem.rstrip("0123456789")
    if base.startswith(":"):
        transform = scene._names().free(f"{short}1")
        shape = legal_name(f"{base}Shape1")
    else:
        transform = next_name(scene, joined(names.namespace, short))
        number = int(transform[len(transform.rstrip("0123456789")) :])
        followed = joined(names.namespace, f"{short}Shape{number}")
        shape = joined(names.namespace, legal_name(f"{base}Shape"))
        free = not taken_elsewhere(scene._names(), followed)
        if free and base == joined(names.namespace, short):
            shape = followed
        else:
            # Next to the name the shape had from its transform
            besides = [followed if free else scene._names().free(followed)]
            shape = scene._names().numbered(shape, besides=besides)
    holder = create_named(names, wiring, "transform", transform)
    made = create_named(names, wiring, "camera", shape, names.name(holder))
    values = {k: v for k, v in flags.items() if k != "name"}
    _edit_camera(wiring(), made, values)
    # Maya gives the shape with no path, even when others share its name
    return [names.name(holder), names.name(made).rpartition("|")[2]]


def _locks(wiring: Wiring, node: Node) -> list[str]:
    """The plugs `lockTransform` locks, the translation and rotation of the
    camera's transform and its center of interest and orthographic width."""
    plugs = []
    if node.parent is not None:
        parent = wiring.names.name(node.parent)
        for attribute in ("translate", "rotate"):
            plugs += [f"{parent}.{attribute}{axis}" for axis in "XYZ"]
    name = wiring.names.name(node)
    return plugs + [f"{name}.centerOfInterest", f"{name}.orthographicWidth"]


def _check_film_fit(flags: dict[str, Any]) -> None:
    if flags.get("filmFit", _FILM_FITS[0]) not in _FILM_FITS:
        raise RuntimeError("Invalid value for filmFit.")


# What Maya calls the camera values it finds out of bounds
_CAMERA_WORDS = {
    "horizontalFilmAperture": "vFilmAperture",
    "verticalFilmAperture": "hFilmAperture",
    "orthographicWidth": "orthoWidth",
}


def _check_camera(wiring: Wiring, node: Node | None, flags: dict[str, Any]) -> None:
    """Refuse camera values out of Maya's bounds. A focal length and an
    aperture give a field of view from 0.01 radians to a half turn less
    0.055, a clip plane is on its side of the other."""

    def held(flag: str, default: float) -> float:
        if flags.get(flag) is not None:
            return float(flags[flag])
        return default if node is None else float(_value(wiring, node, flag))

    def seen(aperture: str, default: float) -> bool:
        focal = held("focalLength", 35.0)
        width = held(aperture, default)
        if focal <= 0 or width <= 0:
            return False
        half = math.atan(width / (2.0 * focal / 25.4))
        return 0.005 <= half <= (math.pi - 0.055) / 2.0

    for flag, value in flags.items():
        fits = True
        if flag in ("focalLength", "horizontalFilmAperture"):
            fits = seen("horizontalFilmAperture", 1.41732)
        elif flag == "verticalFilmAperture":
            fits = seen(flag, 0.94488)
        elif flag in _ABOVE_ZERO:
            fits = float(value) > 0
        elif flag == "shutterAngle":
            fits = 1.0 <= float(value) <= 359.0
        elif flag in ("nearClipPlane", "farClipPlane"):
            fits = held("nearClipPlane", 0.1) <= held("farClipPlane", 10000.0)
            # With both the far one is out of place
            fits = fits or flag == "nearClipPlane" and "farClipPlane" in flags
        if not fits:
            word = _CAMERA_WORDS.get(flag, flag)
            raise RuntimeError(f"Out of bound value for {word}.")


_ABOVE_ZERO = ("centerOfInterest", "lensSqueezeRatio", "orthographicWidth")
_ABOVE_ZERO += ("cameraScale",)


def _edit_camera(wiring: Wiring, node: Node, flags: dict[str, Any]) -> None:
    # The lock comes first whatever the order of the flags
    if flags.get("lockTransform") is not None:
        for plug in _locks(wiring, node):
            set_attr(wiring, (plug,), {"lock": bool(flags["lockTransform"])})
    for flag, value in flags.items():
        if flag in ("edit", "lockTransform"):
            continue
        if flag == "filmFit":
            set_free(wiring, node, "filmFit", _FILM_FITS.index(str(value)))
        elif flag in _CAMERA_VALUES:
            # Maya goes past the bounds `setAttr` keeps to
            set_free(wiring, node, flag, value, bounded=False)
        else:
            raise NotImplementedError(f"camera with {flag}")


def camera(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    handled = (
        "query",
        "aspectRatio",
        "horizontalFieldOfView",
        "verticalFieldOfView",
        "edit",
        "filmFit",
        "lockTransform",
        "startupCamera",
        *_CAMERA_VALUES,
    )
    words = strings(args)
    if not flags.get("query") and not flags.get("edit"):
        raise RuntimeError("Too many objects or values.")
    if len(words) > 1:
        raise TypeError("Too many objects or values.")
    if not words:
        raise RuntimeError(NOT_ENOUGH)
    if "." in words[0]:
        raise RuntimeError("Non camera object in the list.")
    names = wiring.names
    node, _ = names.one(words[0])
    if not is_a(node, "camera"):
        shapes = [child for child in node.children if is_a(child, "camera")]
        if len(shapes) != 1:
            raise RuntimeError("Non camera object in the list.")
        node = shapes[0]
    check_flags("camera", flags, handled)
    if not flags.get("query"):
        _check_film_fit(flags)
        _check_camera(wiring, node, flags)
        _edit_camera(wiring, node, flags)
        return None
    asked = [flag for flag in flags if flag != "query"]
    if not asked:
        return None
    if len(asked) != 1:
        raise NotImplementedError(f"camera query of {asked}")
    (flag,) = asked
    if flag == "filmFit":
        return _FILM_FITS[int(_value(wiring, node, "filmFit"))]
    if flag == "lockTransform":
        found = []
        for plug in _locks(wiring, node):
            found.append(get_attr(wiring, (plug,), {"lock": True}))
        return all(found)
    if flag == "startupCamera":
        # Maya's default cameras, which files make as shared nodes
        return node._record.shared
    if flag in _CAMERA_VALUES:
        value = _value(wiring, node, flag)
        return bool(value) if flag in _CAMERA_STATES else float(value)
    width = float(_value(wiring, node, "horizontalFilmAperture"))
    height = float(_value(wiring, node, "verticalFilmAperture"))
    if flag == "aspectRatio":
        return width / height
    focal = float(_value(wiring, node, "focalLength"))
    # Apertures are in inches, the focal length in millimetres, which Maya
    # takes as 0.03937 inches
    aperture = width if flag == "horizontalFieldOfView" else height
    angle = 2.0 * math.atan(aperture / (2.0 * focal * 0.03937))
    return angle / node.scene.units.size("angle")


def blend_shape(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    handled = ("query", "target", "weight", "weightCount", "envelope", "geometry")
    if "origin" in flags:
        raise RuntimeError("Invalid parameter for -o/-origin flag.")
    node = deformer_named(wiring, args, "blendShape")
    check_flags("blendShape", flags, handled)
    names = wiring.names
    if len(flags) == 1:
        return None
    if flags.get("envelope"):
        return float(_value(wiring, node, "envelope"))
    weights = node.attr("w")._element_indices()
    if flags.get("weightCount"):
        return len(weights)
    # Maya answers what is asked in this order
    found: list[Any] = []
    if flags.get("geometry"):
        found += _shapes_of(wiring, node) or []
    if flags.get("weight"):
        aliases = node._record.aliases()
        for index in weights:
            # The weight of no target is left out
            if f"weight[{index}]" in aliases:
                found.append(float(_value(wiring, node, f"w[{index}]")))
    if flags.get("target"):
        placed = []
        for _, source, destination in wiring.entries(node):
            name = instanced(destination)
            if (
                destination.node is node
                and name.endswith(".igt")
                and name.startswith("it[0]")
            ):
                shape = source.node
                # Maya names a target by its transform
                holder = shape.parent if shape._is_shape else None
                shown = names.name(holder if holder is not None else shape)
                indices = [int(number) for number in re.findall(r"\[(\d+)\]", name)]
                placed.append((indices, shown))
        found += [shown for _, shown in sorted(placed)]
        if not found and weights:
            # The targets are gone, their weights stay
            return []
    return found or None


# The limit attributes of each `transformLimits` flag, low then high
_LIMITS = {}
for _axis in "XYZ":
    _lower = _axis.lower()
    _LIMITS[f"translation{_axis}"] = (f"mt{_lower}l", f"xt{_lower}l")
    _LIMITS[f"rotation{_axis}"] = (f"mr{_lower}l", f"xr{_lower}l")
    _LIMITS[f"scale{_axis}"] = (f"ms{_lower}l", f"xs{_lower}l")
    _LIMITS[f"enableTranslation{_axis}"] = (f"mt{_lower}e", f"xt{_lower}e")
    _LIMITS[f"enableRotation{_axis}"] = (f"mr{_lower}e", f"xr{_lower}e")
    _LIMITS[f"enableScale{_axis}"] = (f"ms{_lower}e", f"xs{_lower}e")


def _limit(wiring: Wiring, node: Node, flags: dict[str, Any]) -> None:
    """Set limits and their switches, which brings the values within them, but
    for those locked or connected."""
    for flag in flags:
        if flag not in _LIMITS or flag.startswith("enable"):
            continue
        _check_unlocked(wiring, node, _LIMITS[flag])
    for flag, values in flags.items():
        if flag not in _LIMITS:
            continue
        low, high = values
        for attribute, value in zip(_LIMITS[flag], (low, high)):
            given = bool(value) if flag.startswith("enable") else float(value)
            set_free(wiring, node, attribute, given)


def transform_limits(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    check_flags("transformLimits", flags, ("query", "edit", *_LIMITS))
    if flags.get("query") and not args:
        return None
    word = one_string(args)
    # A plug or a component stands for its node
    node, _ = wiring.names.one(word.partition(".")[0])
    if not flags.get("query"):
        given = [flag for flag in flags if flag in _LIMITS]
        if not given:
            raise RuntimeError("No flags specified")
        for flag in given:
            low, high = flags[flag]
            if not flag.startswith("enable") and high < low:
                raise RuntimeError("Upper limit is smaller than the lower limit")
        if not node.is_transform:
            return None
        _limit(wiring, node, flags)
        return None
    asked = [flag for flag in flags if flag != "query"]
    if not asked:
        return None
    if not node.is_transform:
        if node.is_dag or is_a(node, "objectSet"):
            raise NotImplementedError(f"transformLimits query of {word}")
        return None
    if "." in word and word.partition(".")[2] not in PIVOT_NAMES:
        if not is_component(wiring.names, word):
            # Nor does Maya tell the limits for a plug
            return None
    if len(asked) != 1:
        raise NotImplementedError(f"transformLimits query of {asked}")
    (flag,) = asked
    if flag.startswith("translation"):
        # Maya answers in centimetres whatever the unit of the scene
        return [internal(wiring, node.attr(name)) for name in _LIMITS[flag]]
    values = [_value(wiring, node, name) for name in _LIMITS[flag]]
    if flag.startswith("enable"):
        return [bool(value) for value in values]
    return [float(value) for value in values]
