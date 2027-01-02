"""Point, orient, parent and scale constraints made, their weights changed
and their targets removed, with the nodes, attributes, offsets and
connections Maya makes. Measured in Maya 2022 and 2025 on `rig`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Iterable, Sequence

from ..resolvers.file_attributes import maya_year
from .attributes import locked, settable, three
from .blend_edits import Blended, blend_constraint, unblend
from .components import is_component
from .constraints import (
    AIM_FLAGS,
    AIM_VALUES,
    WORLD_UPS,
    _number,
    _Target,
    constraint_on,
    constraint_targets,
    evaluate,
    orientation,
    rests,
    without_orient,
)
from .edits import (
    _new_name,
    add_attr,
    connect_attr,
    delete_attr,
    disconnect_attr,
    named,
    next_name,
    remove_multi_instance,
    rename,
    set_attr,
    set_plug,
)
from .flags import check_flags, several, strings
from .node_edits import (
    create_named,
)
from .node_removal import delete, discard
from .nodes import is_a, shown_shapes
from .surface_constraints import FOLLOWED, component_uv
from .transforms import (
    NO_SCALE,
    Placement,
    _composed,
    _parent_side,
    inverse,
    maya_angles,
    multiply,
    point,
    product,
    rotation,
    scaling,
    translation,
    world_matrix,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

# The plugs that tell where a target is
_PLACE_PLUGS = (
    ("translate", "targetTranslate"),
    ("rotatePivot", "targetRotatePivot"),
    ("rotatePivotTranslate", "targetRotateTranslate"),
    ("parentMatrix", "targetParentMatrix"),
)
# The plugs of a target each kind reads, the target's attribute then the
# constraint's, and those of the driven node
_TARGET_PLUGS = {
    "parentConstraint": (
        ("translate", "targetTranslate"),
        ("rotatePivot", "targetRotatePivot"),
        ("rotatePivotTranslate", "targetRotateTranslate"),
        ("rotate", "targetRotate"),
        ("rotateOrder", "targetRotateOrder"),
        ("scale", "targetScale"),
        ("parentMatrix", "targetParentMatrix"),
    ),
    "pointConstraint": _PLACE_PLUGS,
    "orientConstraint": (
        ("rotate", "targetRotate"),
        ("rotateOrder", "targetRotateOrder"),
        ("parentMatrix", "targetParentMatrix"),
    ),
    "scaleConstraint": (
        ("scale", "targetScale"),
        ("parentMatrix", "targetParentMatrix"),
    ),
    "poleVectorConstraint": _PLACE_PLUGS,
    "aimConstraint": _PLACE_PLUGS,
}
_AIMED_PLUGS = (
    ("parentInverseMatrix", "constraintParentInverseMatrix"),
    ("translate", "constraintTranslate"),
    ("rotatePivot", "constraintRotatePivot"),
    ("rotatePivotTranslate", "constraintRotateTranslate"),
    ("rotateOrder", "constraintRotateOrder"),
)
_DRIVEN_PLUGS = {
    "parentConstraint": (
        ("rotateOrder", "constraintRotateOrder"),
        ("parentInverseMatrix", "constraintParentInverseMatrix"),
        ("rotatePivot", "constraintRotatePivot"),
        ("rotatePivotTranslate", "constraintRotateTranslate"),
    ),
    "pointConstraint": (
        ("parentInverseMatrix", "constraintParentInverseMatrix"),
        ("rotatePivot", "constraintRotatePivot"),
        ("rotatePivotTranslate", "constraintRotateTranslate"),
    ),
    "orientConstraint": (
        ("rotateOrder", "constraintRotateOrder"),
        ("parentInverseMatrix", "constraintParentInverseMatrix"),
    ),
    "scaleConstraint": (("parentInverseMatrix", "constraintParentInverseMatrix"),),
    "poleVectorConstraint": (("parentInverseMatrix", "constraintParentInverseMatrix"),),
    "aimConstraint": _AIMED_PLUGS,
    "normalConstraint": _AIMED_PLUGS,
    "tangentConstraint": _AIMED_PLUGS,
    "pointOnPolyConstraint": (
        ("rotateOrder", "constraintRotateOrder"),
        ("parentInverseMatrix", "constraintParentInverseMatrix"),
        ("rotatePivot", "constraintRotatePivot"),
        ("rotatePivotTranslate", "constraintRotateTranslate"),
    ),
}
# What each kind also reads of a joint, as a target and as the driven node
_JOINT_TARGET_PLUGS = {
    "orientConstraint": (("jointOrient", "targetJointOrient"),),
    "parentConstraint": (
        ("jointOrient", "targetJointOrient"),
        ("segmentScaleCompensate", "targetScaleCompensate"),
        ("inverseScale", "targetInverseScale"),
    ),
}
_JOINT_DRIVEN_PLUGS = {
    "orientConstraint": (
        ("jointOrient", "constraintJointOrient"),
        ("inverseScale", "inverseScale"),
    ),
    "parentConstraint": (("jointOrient", "constraintJointOrient"),),
    "aimConstraint": (
        ("jointOrient", "constraintJointOrient"),
        ("inverseScale", "inverseScale"),
    ),
    "normalConstraint": (("jointOrient", "constraintJointOrient"),),
    "tangentConstraint": (("jointOrient", "constraintJointOrient"),),
}
# The outputs of each kind, the constraint's then the driven node's
_OUTPUTS = {
    "parentConstraint": (
        ("constraintTranslate", "translate"),
        ("constraintRotate", "rotate"),
    ),
    "pointConstraint": (("constraintTranslate", "translate"),),
    "orientConstraint": (("constraintRotate", "rotate"),),
    "scaleConstraint": (("constraintScale", "scale"),),
    "poleVectorConstraint": (("constraintTranslate", "poleVector"),),
    "aimConstraint": (("constraintRotate", "rotate"),),
    "normalConstraint": (("constraintRotate", "rotate"),),
    "tangentConstraint": (("constraintRotate", "rotate"),),
    "pointOnPolyConstraint": (
        ("constraintTranslate", "translate"),
        ("constraintRotate", "rotate"),
    ),
}
_AIMED = ("aimConstraint", "normalConstraint", "tangentConstraint")
# What holds the offset a command is given, then the others it keeps
_OFFSETS = {
    "pointConstraint": ("offset",),
    "orientConstraint": ("offset",),
    "aimConstraint": ("offset",),
    "scaleConstraint": ("offset",),
    "pointOnPolyConstraint": ("offsetTranslate", "offsetRotate"),
}
_HANDLED = (
    "name",
    "weight",
    "maintainOffset",
    "offset",
    "skip",
    "skipTranslate",
    "skipRotate",
    "edit",
    "remove",
    *AIM_FLAGS,
)


def constrain(
    names: Names,
    wiring: Callable[[], Wiring],
    command: str,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    chosen: Sequence[str] = (),
) -> list[str] | None:
    """Make a constraint of the last node to the others, or with `edit`
    change the weights of targets or remove them. A `pointOnPolyConstraint`
    starts at the components of the selection, `chosen`."""
    check_flags(command, flags, _HANDLED)
    for flag in ("skip", "skipTranslate", "skipRotate"):
        if set(several(flags.get(flag))) - {"none", "x", "y", "z"}:
            raise RuntimeError(
                "Invalid argument for the skip flag. Specify x, y, or z."
            )
    kept = command in ("parentConstraint", "pointOnPolyConstraint")
    connected = bool(flags.get("edit")) and kept
    if flags.get("remove"):
        # Maya edits with no `edit`, and passes over a name
        flags = {flag: flags[flag] for flag in flags if flag != "name"}
        flags["edit"] = True
    words = strings(args)
    places: dict[Node, str] = {}
    if words:
        words = _dag_words(names, command, words)
    if command in FOLLOWED:
        words = _shape_words(names, command, words)
    if words:
        _check_last(names, command, words[-1])
    if command == "pointOnPolyConstraint":
        places = _component_places(names, chosen)
    if command not in FOLLOWED and any("." in word for word in words):
        # Selected with a node, they make a constraint of no target
        raise NotImplementedError(f"{command} of components")
    if flags.get("edit") and not words:
        raise RuntimeError("Invalid Object.")
    if command == "poleVectorConstraint" and words and not flags.get("edit"):
        last, _ = names.one(words[-1])
        if last.type not in ("ikHandle", command):
            raise RuntimeError(
                f"Target {names.name(last)} not valid. Targets must be of type ikHandle."
            )
    if not words:
        raise RuntimeError(_NO_TARGET)
    targets: list[Node] = []
    for word in words[:-1]:
        target, _ = names.one(word)
        # A target named twice counts once
        if target not in targets:
            targets.append(target)
    driven, _ = names.one(words[-1])
    # Given a constraint of its type, or a node that has one, the command
    # adds the targets to it
    existing = driven if driven.type == command else None
    if existing is None:
        existing = constraint_on(wiring(), driven, command)
    if flags.get("edit") and existing is None:
        if connected:
            raise RuntimeError("Object is already connected.")
        raise RuntimeError("Cannot edit object with no constraint.")
    if not targets and not flags.get("edit"):
        if existing is None:
            plugs = []
            for _, destination in _OUTPUTS[command]:
                plugs += [f"{destination}{axis}" for axis in "XYZ"]
            _check_free(wiring(), command, driven, plugs)
        if existing is None or "weight" in flags:
            raise RuntimeError(_NO_TARGET)
        # Maya then leaves the node where it is
        flags = {flag: flags[flag] for flag in flags if flag != "maintainOffset"}
    if any(target is driven for target in targets):
        if driven.type == command:
            # Maya takes a constraint named twice for a target of its own
            raise NotImplementedError(f"{command} of {driven.name} onto itself")
        if command in FOLLOWED:
            raise NotImplementedError(f"{command} of {driven.name} to its own shape")
        raise RuntimeError("Object cannot be constrained to itself.")
    if flags.get("edit") and existing is not None:
        edited = _edit(wiring(), command, targets, existing, flags)
        return None if edited is None else [edited]
    if "->" in driven.path:
        raise RuntimeError("Invalid Object.")
    if existing is not None:
        for node in targets:
            if not node.is_transform:
                raise NotImplementedError(f"{command} of {node.name}")
        name = _more_targets(names, wiring, command, existing, targets, flags, places)
        return [name]
    for node in (driven, *targets):
        if not node.is_transform:
            raise NotImplementedError(f"{command} of {node.name}")
    if command != "poleVectorConstraint" and driven.type == "ikHandle":
        raise NotImplementedError(f"{command} of the {driven.type} {driven.name}")
    name = _make(names, wiring, command, targets, driven, flags, places)
    return [name]


def _component_places(names: Names, chosen: Sequence[str]) -> dict[Node, str]:
    """The last component selected on each mesh, by its transform."""
    found = {}
    for word in chosen:
        name, dot, _ = word.partition(".")
        if dot:
            node, _ = names.one(name)
            found[node.parent if node._is_shape and node.parent else node] = word
    return found


def _dag_words(names: Names, command: str, words: list[str]) -> list[str]:
    """The DAG nodes given to a constraint command. Maya passes over the other
    nodes."""
    found = []
    for word in words:
        node, _ = names.one(word.partition(".")[0])
        if is_a(node, "objectSet"):
            raise NotImplementedError(f"{command} of the set {node.name}")
        if node.is_dag:
            found.append(word)
    if not found:
        raise RuntimeError("Invalid Object.")
    return found


def _check_last(names: Names, command: str, word: str) -> None:
    """Raise when what a command is to constrain is no transform."""
    last, _, rest = word.partition(".")
    node, _ = names.one(last)
    if node._is_shape and node.parent is not None:
        node = node.parent
    elif not rest or not is_component(names, word):
        return
    told = "ikHandle" if command == "poleVectorConstraint" else "transform"
    if command in FOLLOWED:
        told = FOLLOWED[command][0]
    raise RuntimeError(
        f"Target {names.name(node)} not valid. Targets must be of type {told}."
    )


def _shape_words(names: Names, command: str, words: list[str]) -> list[str]:
    """The transforms of the shapes and the components given to a constraint
    to shapes, then the node to constrain."""
    told, kind = FOLLOWED[command][:2]
    if not words:
        return []
    found = []
    for word in words[:-1]:
        node, _ = names.one(word.partition(".")[0])
        if node._is_shape and node.parent is not None:
            node = node.parent
        types = [shape.type for shape in shown_shapes(node)]
        if kind not in types:
            if command == "normalConstraint" and "nurbsSurface" in types:
                raise NotImplementedError(f"{command} to a NURBS surface")
            raise RuntimeError(
                f"Target {names.name(node)} not valid. Targets must be of type {told}."
            )
        found.append(names.name(node))
    return [*found, words[-1]]


def _leaf(name: str) -> str:
    return name.rpartition("|")[2].rpartition(":")[2]


def _make(
    names: Names,
    wiring: Callable[[], Wiring],
    command: str,
    targets: list[Node],
    driven: Node,
    flags: dict[str, Any],
    places: dict[Node, str],
) -> str:
    """The constraint made, or none of it when it cannot be finished."""
    blended: list[Blended] = []
    try:
        return _build(names, wiring, command, targets, driven, flags, places, blended)
    except (NotImplementedError, RuntimeError, ValueError, ZeroDivisionError):
        # What only the constraint itself could tell. Every write was on
        # it or a connection to it, so it goes with them
        scene = names.scene
        for child in scene._child_nodes(driven):
            if child.type == command:
                discard(scene, wiring(), child)
        for made in blended:
            unblend(names, wiring, made)
        raise


def _build(
    names: Names,
    wiring: Callable[[], Wiring],
    command: str,
    targets: list[Node],
    driven: Node,
    flags: dict[str, Any],
    places: dict[Node, str],
    blended: list[Blended],
) -> str:
    """The constraint made, to the components in `places` of its targets. The
    node that blends it with what drives the node already goes in
    `blended`."""
    scene = names.scene
    driven_name = names.name(driven)
    placed = Placement(wiring(), driven)
    placed.check_joint()
    if any(placed.values["rotateAxis"]):
        raise NotImplementedError(f"{command} of {driven.name}, with a rotate axis")
    # Everything that can refuse comes before the constraint is made
    weight = float(flags.get("weight", 1.0))
    if not flags.get("maintainOffset") and flags.get("offset") is not None:
        if command == "parentConstraint":
            raise NotImplementedError("parentConstraint with an offset")
        if len(list(flags["offset"])) != 3:
            raise NotImplementedError(f"{command} with an offset of other than 3")
    skipped = _skips(flags)
    outputs = []
    for source, destination in _OUTPUTS[command]:
        for axis in "XYZ":
            if axis.lower() not in skipped[destination]:
                outputs.append((f"{source}{axis}", f"{destination}{axis}"))
    _check_aim(names, command, flags)
    pole: list[float] = []
    if command == "poleVectorConstraint":
        _start_of(wiring(), driven)
        pole = three(wiring(), driven, "pv")
    # Maya gives a constraint its name once it is connected
    default = f"{_leaf(driven_name)}_{command}"
    called = named(names, {}, default, _new_name)
    name = named(names, flags, default, _new_name)
    shared = _check_driven(wiring(), called, command, driven, outputs)
    node = create_named(names, wiring, command, name, driven_name)
    name = names.name(node)
    for attribute in ("visibility", "translate", "rotate", "scale"):
        _hide(wiring(), node, attribute)
    set_attr(wiring(), (f"{name}.nodeState",), {"keyable": True})
    set_attr(wiring(), (f"{name}.enableRestPosition", True), {})
    # Maya connects the outputs, the driven node's plugs, then the targets
    if shared:
        channels = []
        for source, destination in outputs:
            channels.append((source, driven.attr(destination)._path[-1][0]))
        blended.append(blend_constraint(names, wiring, node, driven, channels, called))
    else:
        for source, destination in outputs:
            plugs = (f"{name}.{source}", f"{driven_name}.{destination}")
            connect_attr(scene, wiring(), plugs, {})
    for source, destination in _driven_plugs(wiring(), command, driven):
        connect_attr(
            scene, wiring(), (f"{driven_name}.{source}", f"{name}.{destination}"), {}
        )
    if command == "poleVectorConstraint":
        _start_joint(names, wiring(), node, driven)
    for index, target in enumerate(targets):
        _add_target(names, wiring, command, name, index, target, weight, places)
    _aim_settings(names, wiring(), node, flags)
    _offsets(wiring(), node, driven, placed, command, flags)
    own = {"ct": "translate", "cr": "rotate", "cs": "scale"}
    if weight:
        _rest_now(wiring(), node)
    else:
        # With no weight the node rests where it is
        kept = {output: list(placed.values[own[output]]) for output in own}
        _set_rest(wiring(), node, {"ct": pole} if pole else kept)
    return name


def _driven_plugs(
    wiring: Wiring, command: str, driven: Node
) -> tuple[tuple[str, str], ...]:
    """The plugs of the driven node a constraint reads, more for a joint."""
    plugs = _DRIVEN_PLUGS[command]
    if driven.type != "joint":
        return plugs
    if command == "scaleConstraint":
        if wiring.driver(driven, "is", "inverseScale") is not None:
            # A joint given the scale above it tells whether it follows it
            first = ("segmentScaleCompensate", "constraintScaleCompensate")
            return (first, *plugs)
        return plugs
    return (*plugs, *_JOINT_DRIVEN_PLUGS.get(command, ()))


def _rest_now(wiring: Wiring, node: Node) -> None:
    """Store what a constraint gives now as what it gives with no target."""
    try:
        found = evaluate(wiring, node)
    except NotImplementedError:
        if node.type != "scaleConstraint":
            raise
        # Only told once no target is left
        wiring.held.rest_scales[node] = None
        return
    _set_rest(wiring, node, found)


def _set_rest(wiring: Wiring, node: Node, found: dict[str, list[float]]) -> None:
    """Store values as those a constraint gives with no target."""
    if node.type == "scaleConstraint":
        wiring.held.rest_scales[node] = found["cs"]
        return
    scene = node.scene
    name = wiring.names.name(node)
    linear = scene.units.size("linear")
    angle = scene.units.size("angle")
    if node.type in ("pointConstraint", "parentConstraint", "poleVectorConstraint"):
        rest = [value / linear for value in found["ct"]]
        set_attr(wiring, (f"{name}.restTranslate", *rest), {})
    if node.type in ("orientConstraint", "parentConstraint", *_AIMED):
        rest = [value / angle for value in found["cr"]]
        set_attr(wiring, (f"{name}.restRotate", *rest), {})


def _add_target(
    names: Names,
    wiring: Callable[[], Wiring],
    command: str,
    name: str,
    index: int,
    target: Node,
    weight: float,
    places: dict[Node, str],
) -> None:
    """Give a constraint a target at an index, with the weight attribute
    Maya names after it, and the UVs of the component in `places`."""
    scene = names.scene
    target_name = names.name(target)
    given = {
        "disconnectBehaviour": 0,
        "cachedInternally": True,
        "keyable": True,
        "shortName": f"w{index}",
        "longName": f"{_leaf(target_name)}W{index}",
        "defaultValue": 1,
        "minValue": 0,
        "attributeType": "double",
    }
    if command == "aimConstraint":
        # Its weights take any number
        del given["keyable"], given["minValue"]
    add_attr(scene, names, {}, (name,), given)
    if command == "aimConstraint":
        node, _ = names.one(name)
        node.attr(f"w{index}").keyable = True
    if weight != 1.0:
        set_attr(wiring(), (f"{name}.w{index}", weight), {})
    if command in FOLLOWED:
        _, kind, output, plug = FOLLOWED[command]
        shape = [shape for shape in shown_shapes(target) if shape.type == kind][0]
        source = f"{names.name(shape)}.{output}[0]"
        plug = f"{name}.target[{index}].{plug}"
        connect_attr(scene, wiring(), (source, plug), {})
    plugs = _TARGET_PLUGS.get(command, ())
    if target.type == "joint":
        plugs = (*plugs, *_JOINT_TARGET_PLUGS.get(command, ()))
    for source, destination in plugs:
        plug = f"{name}.target[{index}].{destination}"
        connect_attr(scene, wiring(), (f"{target_name}.{source}", plug), {})
    plug = f"{name}.target[{index}].targetWeight"
    connect_attr(scene, wiring(), (f"{name}.w{index}", plug), {})
    if command == "pointOnPolyConstraint":
        _add_uv(names, wiring, name, index, target, places.get(target))


def _add_uv(
    names: Names,
    wiring: Callable[[], Wiring],
    name: str,
    index: int,
    target: Node,
    component: str | None,
) -> None:
    """Give a `pointOnPolyConstraint` the UVs of a target, those of the
    component selected on it, 0 with none."""
    spot = (0.0, 0.0)
    if component is not None:
        spot = component_uv(wiring(), component)
    for letter, value in zip("UV", spot):
        short = f"{letter.lower()}{index}"
        given = {
            "disconnectBehaviour": 0,
            "cachedInternally": True,
            "shortName": short,
            "longName": f"{_leaf(names.name(target))}{letter}{index}",
            "attributeType": "double",
        }
        add_attr(names.scene, names, {}, (name,), given)
        node, _ = names.one(name)
        node.attr(short).keyable = True
        if value:
            set_attr(wiring(), (f"{name}.{short}", value), {})
        plugs = (f"{name}.{short}", f"{name}.target[{index}].target{letter}")
        connect_attr(names.scene, wiring(), plugs, {})


def _more_targets(
    names: Names,
    wiring: Callable[[], Wiring],
    command: str,
    node: Node,
    targets: list[Node],
    flags: dict[str, Any],
    places: dict[Node, str],
) -> str:
    """Add targets to the constraint a node has already, as Maya does when
    the command is given that node or the constraint itself. The flags then
    change it, and `maintainOffset` keeps the node where it is now."""
    _check_more(names, wiring(), command, node, flags)
    if command != "scaleConstraint":
        for target in targets:
            # Refused before a target is added
            world_matrix(wiring(), target, target.paths[0])
    kept = None
    if flags.get("maintainOffset"):
        kept = Placement(wiring(), _driven_node(wiring(), node))
    had = constraint_targets(wiring(), node)
    first = max(had, default=-1) + 1
    if f"u{first}" in node._specs():
        # Left by a target removed. Maya 2022 gives the node a second one of
        # this name.
        if maya_year(names.scene.version) < 2025:
            raise NotImplementedError(
                f"{command} on {node.name}, with targets left out"
            )
        raise RuntimeError("Could not add constraint or connections.")
    skipped = _skipped_plugs(wiring(), command, node, flags)
    name = names.name(node)
    if "weight" in flags:
        _check_weights(wiring(), node, had, targets)
        for index, target in had.items():
            if target in targets:
                plug = f"{name}.w{index}"
                set_attr(wiring(), (plug, float(flags["weight"])), {})
    weight = float(flags.get("weight", 1.0))
    added = [target for target in targets if target not in had.values()]
    for place, target in enumerate(added):
        index = first + place
        _add_target(names, wiring, command, name, index, target, weight, places)
    _aim_settings(names, wiring(), node, flags)
    if kept is not None:
        for flag in _OFFSETS.get(command, ()):
            set_attr(wiring(), (f"{name}.{flag}", 0, 0, 0), {})
        _offsets(wiring(), node, kept.node, kept, command, flags)
    elif flags.get("offset") is not None:
        _give_offset(wiring(), command, name, flags["offset"])
    # Maya takes the rest values again
    _rest_now(wiring(), node)
    for source, destination in skipped:
        disconnect_attr(names.scene, wiring(), (source, destination), {})
    return _renamed(names, name, flags)


def _renamed(names: Names, name: str, flags: dict[str, Any]) -> str:
    """The name of a constraint, once given the one the flags ask for."""
    if flags.get("name") is None:
        return name
    return names.name(rename(names.scene, names, (name, str(flags["name"])), {}, ()))


def _driven_node(wiring: Wiring, node: Node) -> Node:
    """The node a constraint drives, whose parent it reads."""
    source = wiring.driver(node, "cpim", "constraintParentInverseMatrix")
    if source is None:
        raise NotImplementedError(f"what {node.name} drives, which it does not read")
    return source.node


def _check_more(
    names: Names, wiring: Wiring, command: str, node: Node, flags: dict[str, Any]
) -> None:
    """Refuse the flags a constraint made already does not take here."""
    kept = flags.get("maintainOffset")
    given = flags.get("offset") is not None
    if (kept or given) and command in ("scaleConstraint", "aimConstraint"):
        raise NotImplementedError(
            f"{command} with an offset on {node.name}, constrained already"
        )
    if given and (command == "parentConstraint" or len(list(flags["offset"])) != 3):
        raise NotImplementedError(f"{command} with the offset {flags['offset']}")
    _check_aim(names, command, flags)
    if flags.get("worldUpObject") and wiring.driver(node, "wum") is not None:
        raise NotImplementedError(f"another up object for {node.name}")


def _skipped_plugs(
    wiring: Wiring, command: str, node: Node, flags: dict[str, Any]
) -> list[tuple[str, str]]:
    """The connections of a constraint to the axes the flags skip, which it
    leaves."""
    skipped = _skips(flags)
    if not any(skipped.values()):
        return []
    driven = _driven_node(wiring, node)
    found = []
    for output, destination in _OUTPUTS[command]:
        for axis in "XYZ":
            into = wiring.into(driven.attr(f"{destination}{axis}"))
            if axis.lower() not in skipped[destination] or into is None:
                continue
            if into[1].node is not node:
                raise NotImplementedError(f"{command} skipping a blended axis")
            source = f"{wiring.names.name(node)}.{output}{axis}"
            found.append((source, f"{wiring.names.name(driven)}.{destination}{axis}"))
    return found


def _skips(flags: dict[str, Any]) -> dict[str, set[str]]:
    """The axes left out of what a constraint drives."""
    both = several(flags.get("skip"))
    return {
        "translate": {*several(flags.get("skipTranslate")), *both},
        "rotate": {*several(flags.get("skipRotate")), *both},
        "scale": set(both),
        "poleVector": set(),
    }


def _constrained(wiring: Wiring, plug: Attribute) -> bool:
    """Whether a constraint drives a plug, blended with something else or
    not."""
    found = wiring.into(plug)
    if found is None:
        return False
    source = found[1]
    if source.node.type != "pairBlend":
        return is_a(source.node, "constraint")
    channel = source.node.attr(source.attribute)._path[-1][0][1:]
    sides = [source.node.attr(f"i{channel}{side}") for side in "12"]
    return any(_constrained(wiring, side) for side in sides)


_NOT_ADDED = "Could not add constraint or connections."
_NO_TARGET = "Target list was empty or contained no valid targets."
# The constraints that both move and turn a node
_BLENDED = ("parentConstraint", "pointOnPolyConstraint")


def _check_free(
    wiring: Wiring, command: str, driven: Node, plugs: Iterable[str]
) -> None:
    """Raise when constraints drive the plugs a constraint is to drive."""
    if command in _BLENDED:
        # Maya blends with what moves the node or turns it, not with both
        constrained = []
        for channels in (("tx", "ty", "tz"), ("rx", "ry", "rz")):
            held = [_constrained(wiring, driven.attr(name)) for name in channels]
            constrained.append(any(held))
        refused = all(constrained)
    else:
        refused = any(_constrained(wiring, driven.attr(name)) for name in plugs)
    if refused:
        raise RuntimeError("Object is already connected.")


def _check_driven(
    wiring: Wiring,
    name: str,
    command: str,
    driven: Node,
    outputs: list[tuple[str, str]],
) -> bool:
    """Whether something drives one of the plugs a constraint is to drive.
    Raises as Maya does for those it cannot connect."""
    names = wiring.names
    driven_name = names.name(driven)
    sources = {}
    for _, destination in outputs:
        found = wiring.into(driven.attr(destination))
        if found is not None:
            sources[destination] = wiring.name(found[1])
    if sources and command == "poleVectorConstraint":
        raise NotImplementedError(f"{command} of {driven.name}, which is connected")
    _check_free(wiring, command, driven, sources)
    for output, destination in outputs:
        if command == "scaleConstraint" and destination in sources:
            raise RuntimeError(
                f"Connection not made: '{name}.{output}' -> "
                f"'{driven_name}.{destination}'.  Destination attribute must be "
                f"writable.\n{_NOT_ADDED}"
            )
    # Maya connects what drives a plug anew first
    for output, destination in sorted(outputs, key=lambda pair: pair[1] not in sources):
        if not locked(wiring, driven.attr(destination)):
            continue
        source = f"{name}.{output}"
        if destination in sources:
            source = sources[destination]
        elif sources:
            blend = next_name(names.scene, "pairBlend")
            source = f"{blend}.out{destination[0].upper()}{destination[1:]}"
        failed = (
            f"Connection not made: '{source}' -> '{driven_name}.{destination}'.  "
            f"Destination is locked.\n{_NOT_ADDED}"
        )
        # Maya tells it twice for a blend
        raise RuntimeError(f"{failed}\n{failed}" if sources else failed)
    return bool(sources)


def _check_aim(names: Names, command: str, flags: dict[str, Any]) -> None:
    """Refuse the aim flags of a command that has none, and the world up
    settings `_aim_settings` does not handle."""
    if command not in _AIMED and any(flag in flags for flag in AIM_FLAGS):
        raise TypeError(f"{command} has no aim flags")
    kind = flags.get("worldUpType")
    if kind is not None and kind not in WORLD_UPS:
        raise NotImplementedError(f"aimConstraint with worldUpType {kind}")
    if kind in ("object", "objectrotation"):
        if not flags.get("worldUpObject"):
            raise NotImplementedError(
                f"aimConstraint with worldUpType {kind} and no object"
            )
        names.one(str(flags["worldUpObject"]))


def _start_of(wiring: Wiring, handle: Node) -> Node:
    """The start joint of an IK handle."""
    source = wiring.driver(handle, "hsj")
    if source is None:
        raise NotImplementedError(
            f"poleVectorConstraint of {handle.name}, with no start joint"
        )
    return source.node


def _aim_values(wiring: Wiring, node: Node, flags: dict[str, Any]) -> None:
    """The vectors and the type of world up of an aim constraint."""
    for flag in AIM_VALUES:
        if flags.get(flag) is not None:
            set_plug(wiring, node, flag, *[float(value) for value in flags[flag]])
    if flags.get("worldUpType") is not None:
        kind = WORLD_UPS.index(flags["worldUpType"])
        set_plug(wiring, node, "worldUpType", kind)


def _aim_settings(
    names: Names, wiring: Wiring, node: Node, flags: dict[str, Any]
) -> None:
    """The vectors and the world up of an aim constraint, an up object's
    world matrix connected after the targets."""
    name = names.name(node)
    _aim_values(wiring, node, flags)
    kind = flags.get("worldUpType")
    if kind in ("object", "objectrotation"):
        upper, _ = names.one(str(flags["worldUpObject"]))
        plugs = (f"{names.name(upper)}.worldMatrix[0]", f"{name}.worldUpMatrix")
        connect_attr(names.scene, wiring, plugs, {})


def _start_joint(names: Names, wiring: Wiring, node: Node, handle: Node) -> None:
    """Connect the start joint of a handle, where its pole vector starts."""
    start = _start_of(wiring, handle)
    name, start_name = names.name(node), names.name(start)
    for source, destination in (
        (f"{start_name}.parentMatrix[0]", f"{name}.pivotSpace"),
        (f"{start_name}.translate", f"{name}.constraintRotatePivot"),
    ):
        connect_attr(names.scene, wiring, (source, destination), {})


def _hide(wiring: Wiring, node: Node, attribute: str) -> None:
    """Make a constraint's own channels not keyable, as Maya does."""
    name = wiring.names.name(node)
    children = [""] if attribute == "visibility" else ["X", "Y", "Z"]
    for axis in children:
        set_attr(wiring, (f"{name}.{attribute}{axis}",), {"keyable": False})


def _kept_rotation(
    own: Sequence[float], turn: list[float], order: int, angle: float
) -> list[float]:
    """The offset that keeps the rotation `own` of a node when a constraint
    gives `turn`, its rotation then `turn` undone, composed as Maya
    composes rotations, in the scene's unit."""
    back = maya_angles(inverse(turn), order)
    return [v / angle for v in _composed(list(own), back, order)]


def _check_weights(
    wiring: Wiring, node: Node, known: dict[int, Node], targets: list[Node]
) -> None:
    """Refuse to set the weights of targets when one is locked or connected."""
    for index, target in known.items():
        if target in targets and not settable(wiring, node.attr(f"w{index}")):
            raise RuntimeError("Could not add constraint or connections.")


def _give_offset(wiring: Wiring, command: str, name: str, offset: Any) -> None:
    """Set the offset given to a constraint, distances in centimetres."""
    values = [float(value) for value in offset]
    if command in ("pointConstraint", "pointOnPolyConstraint"):
        linear = wiring.names.scene.units.size("linear")
        values = [value / linear for value in values]
    set_attr(wiring, (f"{name}.{_OFFSETS[command][0]}", *values), {})


def _offsets(
    wiring: Wiring,
    node: Node,
    driven: Node,
    placed: Placement,
    command: str,
    flags: dict[str, Any],
) -> None:
    """The offsets that keep the driven node where it is with
    `maintainOffset`, else the `offset` given."""
    name = wiring.names.name(node)
    values = placed.values
    scene = node.scene
    angle = scene.units.size("angle")
    linear = scene.units.size("linear")
    if not flags.get("maintainOffset"):
        if flags.get("offset") is not None:
            _give_offset(wiring, command, name, flags["offset"])
        return
    # The parent matrix the constraint reads, offset parent matrix included
    above = _parent_side(wiring, driven, driven.paths[0])
    order = placed.order
    inward = inverse(above)
    if command == "parentConstraint":
        # The rotate pivot, that of a joint by its attribute through the
        # inverse scale
        position = [0.0, 0.0, 0.0]
        for part in ("rotatePivot", "rotatePivotTranslate"):
            position = [a + b for a, b in zip(position, values[part])]
        out = multiply(scaling(*placed.unscale), translation(*values["translate"]))
        position = point(position, multiply(out, above))
        # The rotation of the node, with the joint orient and the inverse
        # scale of a joint, which Maya leaves in
        whole = rotation(values["rotate"], order)
        if placed.joint:
            orient = rotation(values["jointOrient"])
            whole = product(whole, orient, scaling(*placed.unscale))
        for index in wiring.sources(node, "tg.tpm"):
            target = _Target(wiring, node, index)
            kept = multiply(whole, inverse(target.turn_into(inward)))
            offset = [v / angle for v in maya_angles(kept, order)]
            plug = f"{name}.target[{index}].targetOffsetRotate"
            set_attr(wiring, (plug, *offset), {})
            frame = target.frame_turn()
            moved = [a - b for a, b in zip(position, target.position())]
            local = point(moved, inverse(frame))
            plug = f"{name}.target[{index}].targetOffsetTranslate"
            set_attr(wiring, (plug, *[v / linear for v in local]), {})
        return
    found = evaluate(wiring, node)
    if command == "aimConstraint":
        aimed = rotation(found["cr"], order)
        offset = _kept_rotation(values["rotate"], aimed, order, angle)
        set_attr(wiring, (f"{name}.offset", *offset), {})
        return
    if command == "pointOnPolyConstraint":
        # The translate and the rotate are kept, whatever the pivots
        moved = [(a - b) / linear for a, b in zip(values["translate"], found["ct"])]
        set_attr(wiring, (f"{name}.offsetTranslate", *moved), {})
        given = rotation(found["cr"], order)
        offset = _kept_rotation(values["rotate"], given, order, angle)
        set_attr(wiring, (f"{name}.offsetRotate", *offset), {})
        return
    if command == "pointConstraint":
        offset = [(a - b) / linear for a, b in zip(values["translate"], found["ct"])]
    elif command == "orientConstraint":
        turned = without_orient(wiring, node, orientation(wiring, node, inward))
        offset = _kept_rotation(values["rotate"], turned, order, angle)
    else:
        if not all(found["cs"]):
            raise NotImplementedError(f"{command} to a target of no scale, offset")
        # None as it is set, where the matrix has a scale that is never none
        own = [0.0 if abs(v) <= NO_SCALE else v for v in values["scale"]]
        offset = [a / b for a, b in zip(own, found["cs"])]
    set_attr(wiring, (f"{name}.offset", *offset), {})


def _edit(
    wiring: Wiring,
    command: str,
    targets: list[Node],
    node: Node,
    flags: dict[str, Any],
) -> str | None:
    """Change the weights of targets, or remove them, and change the offset,
    the vectors and the name of the constraint. It goes with its last target,
    and Maya then answers nothing."""
    names = wiring.names
    name = names.name(node)
    handled = {"edit", "weight", "remove", "offset", "name"}
    if command in _AIMED:
        handled.update((*AIM_VALUES, "worldUpType"))
    if set(flags) - handled:
        raise NotImplementedError(f"{command} edit of {sorted(set(flags) - handled)}")
    known = constraint_targets(wiring, node)
    if "weight" in flags and not targets:
        raise RuntimeError("Target list was empty or contained no valid targets.")
    if "weight" in flags and not flags.get("remove"):
        _check_weights(wiring, node, known, targets)
    if "offset" in flags:
        if command not in _OFFSETS or command == "scaleConstraint":
            raise NotImplementedError(f"{command} edit of the offset of {name}")
        _give_offset(wiring, command, name, flags["offset"])
    if command in _AIMED:
        if flags.get("worldUpType") not in (None, *WORLD_UPS):
            _check_aim(names, command, flags)
        _aim_values(wiring, node, flags)
        if command == "aimConstraint" and set(flags) - {"edit", "remove"}:
            _rest_now(wiring, node)
    if flags.get("remove") and set(known.values()) == set(targets):
        if _number(wiring, node, "erp"):
            rests(wiring, node)  # refused before anything is removed
            for index in known:
                # The node goes back to the rest values
                plug = f"{name}.target[{index}]"
                remove_multi_instance(names.scene, wiring, (plug,), {"break": True})
        delete(names.scene, wiring, (name,), {})
        return None
    for target in targets:
        indices = [index for index, source in known.items() if source is target]
        if not indices:
            continue
        index = indices[0]
        if flags.get("remove"):
            scene = names.scene
            remove_multi_instance(
                scene, wiring, (f"{name}.target[{index}]",), {"break": True}
            )
            delete_attr(scene, wiring, (f"{name}.w{index}",), {})
        elif "weight" in flags:
            set_attr(wiring, (f"{name}.w{index}", float(flags["weight"])), {})
    return _renamed(names, name, flags)
