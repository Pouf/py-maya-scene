"""What scripts ask of rigs: `skinCluster -query`, `skinPercent -query`,
constraint queries, `ikHandle -query`, `joint -query`, `camera -query`,
`blendShape -query` and `transformLimits -query`, read from the nodes'
values and connections, measured in Maya 2022 and 2025 on `rig`."""

from __future__ import annotations

import logging
import math
import re
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

from ..models.name_index import joined
from ..models.rename import taken_elsewhere
from .attributes import get_attr, internal
from .components import points_named
from .connections import instanced
from .edits import connect_attr, legal_name, named, next_name, resolved_name, set_attr
from .flags import check_flags, one_string, single, strings
from .geometry import deformed_shapes
from .history import list_history
from .names import in_namespace
from .node_edits import create_named
from .nodes import first_shape, is_a, long_name
from .transforms import (
    IDENTITY,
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


def _skin_cluster(wiring: Wiring, word: str) -> Node:
    """The skin cluster named, or the one in the history of a geometry."""
    names = wiring.names
    node, _ = names.one(word)
    if node.type == "skinCluster":
        return node
    found = []
    # A hidden geometry has its skin too
    shape = names.name(first_shape(node))
    for name in list_history(wiring, (shape,), {}) or []:
        other, _ = names.one(name)
        if other.type == "skinCluster":
            found.append(other)
    if not found:
        raise RuntimeError(f"No skinCluster found on {word}.")
    return found[0]


def percent_skin(wiring: Wiring, word: str, vertices: list[str]) -> Node | None:
    """The skin cluster `skinPercent` names, None when it deforms none of the
    shapes the vertices are of."""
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


def skin_cluster(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    handled = (
        "query",
        "influence",
        "weightedInfluence",
        "geometry",
        "maximumInfluences",
        "normalizeWeights",
        "dropoffRate",
        "skinMethod",
    )
    check_flags("skinCluster", flags, handled)
    word = single("skinCluster", args)
    node = _skin_cluster(wiring, word)
    names = wiring.names
    influences = _sources(wiring, node, "ma")
    if flags.get("influence") or flags.get("weightedInfluence"):
        found = [names.name(influences[index]) for index in sorted(influences)]
        if flags.get("weightedInfluence"):
            weighted = _weighted(node)
            found = [
                names.name(influences[i]) for i in sorted(influences) if i in weighted
            ]
        return found or None
    if flags.get("geometry"):
        return _shapes_of(wiring, node)
    if flags.get("maximumInfluences"):
        return int(_value(wiring, node, "maxInfluences"))
    if flags.get("normalizeWeights"):
        return int(_value(wiring, node, "normalizeWeights"))
    if flags.get("skinMethod"):
        return int(_value(wiring, node, "skinningMethod"))
    if flags.get("dropoffRate"):
        # Maya answers nothing for a skin cluster's dropoff rate
        return None
    raise NotImplementedError(f"skinCluster query of {sorted(flags)}")


def _weights(node: Node, vertex: int) -> dict[int, float]:
    """The weights of a vertex by influence index, those the node stores."""
    found = {}
    element = node.attr(f"wl[{vertex}].w")
    for index in element._element_indices():
        found[index] = float(node.attr(f"wl[{vertex}].w[{index}]").value)
    return found


def _weighted(node: Node) -> set[int]:
    found = set()
    for vertex in node.attr("wl")._element_indices():
        for index, weight in _weights(node, vertex).items():
            if weight:
                found.add(index)
    return found


def skin_percent(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """With `query`, the weights of a vertex for every influence or for one
    `transform`, or the influences with `transform` given nothing."""
    check_flags("skinPercent", flags, ("query", "value", "transform"))
    words = strings(args)
    if len(words) != 2:
        raise NotImplementedError("skinPercent of several components")
    node = percent_skin(wiring, words[0], words[1:])
    if node is None:
        return None
    names = wiring.names
    vertices = points_named(wiring, words[1:])
    if len(vertices) != 1:
        if flags.get("value"):
            raise RuntimeError("Query point weights only for a single point.")
        raise NotImplementedError(f"skinPercent of {words[1]}")
    vertex = vertices[0]
    influences = _sources(wiring, node, "ma")
    weights = _weights(node, vertex)
    if flags.get("value"):
        return [weights.get(index, 0.0) for index in sorted(influences)]
    if "transform" in flags:
        given = flags["transform"]
        if given is None:
            return [names.name(influences[index]) for index in sorted(influences)]
        joint, _ = names.one(str(given))
        for index, influence in influences.items():
            if influence is joint:
                return weights.get(index, 0.0)
        raise RuntimeError(f"{given} is not an influence of {node.name}.")
    raise NotImplementedError(f"skinPercent query of {sorted(flags)}")


def constraint(
    command: str, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    handled = ("query", "targetList", "weightAliasList", "maintainOffset", "offset")
    check_flags(command, flags, handled)
    word = single(command, args)
    names = wiring.names
    node, _ = names.one(word)
    if node.type != command:
        node = _constraint_under(node, command)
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
    if flags.get("offset") and command in ("pointConstraint", "orientConstraint"):
        # In centimetres and radians whatever the units of the scene
        return [internal(wiring, node.attr(f"offset{axis}")) for axis in "XYZ"]
    if flags.get("maintainOffset"):
        # Maya answers the constraint's name
        return names.name(node)
    raise NotImplementedError(f"{command} query of {sorted(flags)}")


def _constraint_under(node: Node, command: str) -> Node:
    for child in node.children:
        if child.type == command:
            return child
    raise RuntimeError(f"No {command} found on {node.name}.")


def ik_handle(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    handled = ("query", "startJoint", "endEffector", "solver", "jointList", "sticky")
    check_flags("ikHandle", flags, handled)
    if not flags.get("query"):
        raise NotImplementedError("ikHandle edits")
    word = single("ikHandle", args)
    names = wiring.names
    node, _ = names.one(word)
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
            chain.append(current)
            current = current.parent
        if current is None:
            raise NotImplementedError(f"ikHandle jointList of {word}")
        return [names.name(joint) for joint in [start, *reversed(chain)]]
    if flags.get("sticky"):
        return "sticky" if _value(wiring, node, "stickiness") else "off"
    raise NotImplementedError(f"ikHandle query of {sorted(flags)}")


def make_joint(
    names: Names,
    wiring: Callable[[], Wiring],
    selected: list[Node],
    flags: dict[str, Any],
) -> Node:
    """A joint under the transform of the DAG node selected, or the world,
    at a `position` in the world, or in its parent with `relative`. The
    scale of a parent joint drives its inverse scale."""
    check_flags(
        "joint",
        flags,
        (
            "name",
            "position",
            "absolute",
            "relative",
            "radius",
            "orientation",
            "scaleCompensate",
            "degreeOfFreedom",
        ),
    )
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
    if flags.get("radius") is not None:
        set_attr(wiring(), (f"{names.name(made)}.radius", float(flags["radius"])), {})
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
    """Scale compensation, degrees of freedom and preferred angles."""
    name = wiring.names.name(node)
    if flags.get("scaleCompensate") is not None:
        plug = f"{name}.segmentScaleCompensate"
        set_attr(wiring, (plug, bool(flags["scaleCompensate"])), {})
    if flags.get("degreeOfFreedom") is not None:
        free = str(flags["degreeOfFreedom"])
        for axis in "XYZ":
            set_attr(wiring, (f"{name}.jointType{axis}", axis.lower() in free), {})
    if flags.get("setPreferredAngles"):
        turned = get_attr(wiring, (f"{name}.rotate",), {})[0]
        set_attr(wiring, (f"{name}.preferredAngle", *turned), {})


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
    if flags["orientJoint"] != "xyz" or flags.get("secondaryAxisOrient") not in _UP:
        raise NotImplementedError("joint -orientJoint but xyz with y or z up or down")
    up = _UP[str(flags["secondaryAxisOrient"])]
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
        if not _turned(wiring, joint):
            turns[id(joint)] = _aimed(wiring, joint, up)

    def change() -> None:
        for joint in joints:
            if id(joint) in turns:
                _turn_joint(wiring, joint, turns[id(joint)])
            else:
                text = f"{names.name(joint)}: It has non-zero rotations."
                log.warning(f"Skipping {text}")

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
    handled = (
        "edit",
        "radius",
        "scaleCompensate",
        "degreeOfFreedom",
        "setPreferredAngles",
        "orientJoint",
        "secondaryAxisOrient",
        "zeroScaleOrient",
        "children",
    )
    check_flags("joint", flags, handled)
    word = single("joint", args)
    node, _ = wiring.names.one(word)
    # Refused before a value is set
    turn = None
    if flags.get("orientJoint") is not None:
        turn = _oriented(wiring, node, flags)
    if flags.get("radius") is not None:
        set_attr(
            wiring, (f"{wiring.names.name(node)}.radius", float(flags["radius"])), {}
        )
    _joint_settings(wiring, node, flags)
    if turn is not None:
        turn()


def joint(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    handled = (
        "query",
        "position",
        "absolute",
        "relative",
        "orientation",
        "radius",
        "scaleCompensate",
        "degreeOfFreedom",
    )
    check_flags("joint", flags, handled)
    word = single("joint", args)
    names = wiring.names
    node, path = names.one(word)
    if node.type != "joint":
        raise RuntimeError(f"{word} is not a joint.")
    if flags.get("relative"):
        return list(_value(wiring, node, "translate")[0])
    if flags.get("position") or flags.get("absolute"):
        placed = Placement(wiring, node)
        where = point((0.0, 0.0, 0.0), placed.matrix())
        world = point(where, parent_matrix(wiring, path))
        linear = names.scene.units.size("linear")
        return [number / linear for number in world]
    if flags.get("orientation"):
        return list(_value(wiring, node, "jointOrient")[0])
    if flags.get("radius"):
        return [float(_value(wiring, node, "radius"))]
    if flags.get("scaleCompensate"):
        return bool(_value(wiring, node, "segmentScaleCompensate"))
    if flags.get("degreeOfFreedom"):
        return _value(wiring, node, "jointType")
    raise NotImplementedError(f"joint query of {sorted(flags)}")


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
)
_CAMERA_STATES = ("orthographic", "motionBlur", "panZoomEnabled")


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
    _check_film_fit(flags)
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


def _edit_camera(wiring: Wiring, node: Node, flags: dict[str, Any]) -> None:
    name = wiring.names.name(node)
    for flag, value in flags.items():
        if flag == "edit":
            continue
        if flag == "lockTransform":
            for plug in _locks(wiring, node):
                set_attr(wiring, (plug,), {"lock": bool(value)})
        elif flag == "filmFit":
            set_attr(wiring, (f"{name}.filmFit", _FILM_FITS.index(str(value))), {})
        elif flag in _CAMERA_VALUES:
            set_attr(wiring, (f"{name}.{flag}", value), {})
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
    check_flags("camera", flags, handled)
    word = single("camera", args)
    names = wiring.names
    node, _ = names.one(word)
    if not is_a(node, "camera"):
        shapes = [child for child in node.children if is_a(child, "camera")]
        if len(shapes) != 1:
            raise RuntimeError(f"{word} is not a camera.")
        node = shapes[0]
    if not flags.get("query"):
        _check_film_fit(flags)
        _edit_camera(wiring, node, flags)
        return None
    asked = [flag for flag in flags if flag != "query"]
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
    return math.degrees(2.0 * math.atan(aperture / (2.0 * focal * 0.03937)))


def blend_shape(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    handled = ("query", "target", "weight", "weightCount", "envelope", "geometry")
    check_flags("blendShape", flags, handled)
    word = single("blendShape", args)
    names = wiring.names
    node, _ = names.one(word)
    if flags.get("geometry"):
        return _shapes_of(wiring, node)
    if flags.get("envelope"):
        return float(_value(wiring, node, "envelope"))
    weights = node.attr("w")._element_indices()
    if flags.get("weightCount"):
        return len(weights)
    if flags.get("weight"):
        return [float(_value(wiring, node, f"w[{index}]")) for index in weights] or None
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
        return [shown for _, shown in sorted(placed)] or None
    raise NotImplementedError(f"blendShape query of {sorted(flags)}")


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
    """Set limits and their switches, which brings the values within them."""
    name = wiring.names.name(node)
    for flag, values in flags.items():
        if flag not in _LIMITS:
            continue
        low, high = values
        for attribute, value in zip(_LIMITS[flag], (low, high)):
            given = bool(value) if flag.startswith("enable") else float(value)
            set_attr(wiring, (f"{name}.{attribute}", given), {})


def transform_limits(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    check_flags("transformLimits", flags, ("query", "edit", *_LIMITS))
    word = one_string(args)
    node, _ = wiring.names.one(word)
    if not flags.get("query"):
        _limit(wiring, node, flags)
        return None
    asked = [flag for flag in flags if flag != "query"]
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
