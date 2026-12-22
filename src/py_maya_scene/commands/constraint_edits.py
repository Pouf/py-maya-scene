"""Point, orient, parent and scale constraints made, their weights changed
and their targets removed, with the nodes, attributes, offsets and
connections Maya makes. Measured in Maya 2022 and 2025 on `rig`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from .connections import instanced
from .constraints import (
    _Target,
    _turn,
    evaluate,
    offset_angles,
    orientation,
)
from .display import _create
from .edits import (
    add_attr,
    connect_attr,
    delete_attr,
    named,
    remove_multi_instance,
    set_attr,
)
from .flags import check_flags, strings
from .node_edits import delete
from .rig import _constraint_under, _sources
from .transforms import (
    IDENTITY,
    Placement,
    _composed,
    _matrix,
    _parent_side,
    inverse,
    maya_angles,
    multiply,
    point,
    rotation,
)

if TYPE_CHECKING:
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
    "aimConstraint": (
        ("parentInverseMatrix", "constraintParentInverseMatrix"),
        ("translate", "constraintTranslate"),
        ("rotatePivot", "constraintRotatePivot"),
        ("rotatePivotTranslate", "constraintRotateTranslate"),
        ("rotateOrder", "constraintRotateOrder"),
    ),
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
}
# `aimConstraint` flags that set the plug of their name
_AIM_VALUES = ("aimVector", "upVector", "worldUpVector")
_WORLD_UP_TYPES = ("scene", "object", "objectrotation", "vector", "none")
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
    "aimVector",
    "upVector",
    "worldUpVector",
    "worldUpType",
    "worldUpObject",
)


def constrain(
    names: Names,
    wiring: Callable[[], Wiring],
    command: str,
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> list[str]:
    """Make a constraint of the last node to the others, or with `edit`
    change the weights of targets or remove them."""
    check_flags(command, flags, _HANDLED)
    words = strings(args)
    if len(words) < 2:
        raise NotImplementedError(f"{command} of the selection")
    targets: list[Node] = []
    for word in words[:-1]:
        target, _ = names.one(word)
        # A target named twice counts once
        if target not in targets:
            targets.append(target)
    driven, _ = names.one(words[-1])
    if any(target is driven for target in targets):
        raise RuntimeError("Object cannot be constrained to itself.")
    if flags.get("edit"):
        return [_edit(wiring(), command, targets, driven, flags)]
    if "->" in driven.path:
        raise RuntimeError("Invalid Object.")
    if flags.get("maintainOffset") and "opm" in driven._specs():
        if _matrix(wiring(), driven, "offsetParentMatrix") != list(IDENTITY):
            # Maya takes the offset from the rotation of that matrix and of
            # the parent apart, which a sheared parent tells from their product
            raise NotImplementedError(
                f"{command} keeping the offset of {driven.name}, which has an "
                "offset parent matrix"
            )
    if driven.type == command:
        # Maya then adds the targets to that constraint
        raise NotImplementedError(f"{command} onto the constraint {driven.name}")
    for node in (driven, *targets):
        if not node.is_transform or node.type == "joint":
            raise NotImplementedError(f"{command} of {node.name}")
    if (command == "poleVectorConstraint") != (driven.type == "ikHandle"):
        raise NotImplementedError(f"{command} of the {driven.type} {driven.name}")
    if any(child.type == command for child in names.scene._child_nodes(driven)):
        raise NotImplementedError(f"{command} of {driven.name}, constrained already")
    return [_make(names, wiring, command, targets, driven, flags)]


def _leaf(name: str) -> str:
    return name.rpartition("|")[2].rpartition(":")[2]


def _axes(value: Any) -> set[str]:
    if value is None:
        return set()
    return {value} if isinstance(value, str) else set(value)


def _make(
    names: Names,
    wiring: Callable[[], Wiring],
    command: str,
    targets: list[Node],
    driven: Node,
    flags: dict[str, Any],
) -> str:
    """The constraint made, or none of it when it cannot be finished."""
    try:
        return _build(names, wiring, command, targets, driven, flags)
    except (NotImplementedError, RuntimeError, ValueError, ZeroDivisionError):
        # What only the constraint itself could tell. Every write was on
        # it or a connection to it, so it goes with them
        scene = names.scene
        for child in scene._child_nodes(driven):
            if child.type == command:
                delete(scene, wiring(), (names.name(child),), {})
        raise


def _build(
    names: Names,
    wiring: Callable[[], Wiring],
    command: str,
    targets: list[Node],
    driven: Node,
    flags: dict[str, Any],
) -> str:
    scene = names.scene
    driven_name = names.name(driven)
    placed = Placement(wiring(), driven)
    if any(placed.values["rotateAxis"]):
        raise NotImplementedError(f"{command} of {driven.name}, with a rotate axis")
    # Everything that can refuse comes before the constraint is made
    weight = float(flags.get("weight", 1.0))
    if not flags.get("maintainOffset") and flags.get("offset") is not None:
        if command == "parentConstraint":
            raise NotImplementedError("parentConstraint with an offset")
        if len(list(flags["offset"])) != 3:
            raise NotImplementedError(f"{command} with an offset of other than 3")
    skipped = {
        "translate": _axes(flags.get("skipTranslate")) | _axes(flags.get("skip")),
        "rotate": _axes(flags.get("skipRotate")) | _axes(flags.get("skip")),
        "scale": _axes(flags.get("skip")),
        "poleVector": set(),
    }
    _check_driven(wiring(), command, driven, skipped)
    if command == "aimConstraint":
        _check_aim(names, flags)
    elif any(flag in flags for flag in (*_AIM_VALUES, "worldUpType", "worldUpObject")):
        raise TypeError(f"{command} has no aim flags")
    if command == "poleVectorConstraint":
        _start_of(wiring(), driven)
    name = named(names, flags, f"{_leaf(driven_name)}_{command}")
    node = _create(names, wiring, command, name, driven_name)
    name = names.name(node)
    for attribute in ("visibility", "translate", "rotate", "scale"):
        _hide(wiring(), node, attribute)
    set_attr(wiring(), (f"{name}.nodeState",), {"keyable": True})
    set_attr(wiring(), (f"{name}.enableRestPosition", True), {})
    # Maya connects the outputs, the driven node's plugs, then the targets
    for source, destination in _OUTPUTS[command]:
        for axis in "XYZ":
            if axis.lower() in skipped[destination]:
                continue
            plugs = (f"{name}.{source}{axis}", f"{driven_name}.{destination}{axis}")
            connect_attr(scene, wiring(), plugs, {})
    for source, destination in _DRIVEN_PLUGS[command]:
        connect_attr(
            scene, wiring(), (f"{driven_name}.{source}", f"{name}.{destination}"), {}
        )
    if command == "poleVectorConstraint":
        _start_joint(names, wiring(), node, driven)
    for index, target in enumerate(targets):
        target_name = names.name(target)
        long_name = f"{_leaf(target_name)}W{index}"
        add_attr(
            scene,
            names,
            {},
            (name,),
            {
                "disconnectBehaviour": 0,
                "cachedInternally": True,
                "keyable": True,
                "shortName": f"w{index}",
                "longName": long_name,
                "defaultValue": 1,
                "minValue": 0,
                "attributeType": "double",
            },
        )
        if weight != 1.0:
            set_attr(wiring(), (f"{name}.w{index}", weight), {})
        for source, destination in _TARGET_PLUGS[command]:
            plug = f"{name}.target[{index}].{destination}"
            connect_attr(scene, wiring(), (f"{target_name}.{source}", plug), {})
        plug = f"{name}.target[{index}].targetWeight"
        connect_attr(scene, wiring(), (f"{name}.w{index}", plug), {})
    if command == "aimConstraint":
        _aim_settings(names, wiring(), node, flags)
    _offsets(wiring(), node, driven, placed, command, flags)
    # A scale constraint keeps no rest values
    found = {} if command == "scaleConstraint" else evaluate(wiring(), node)
    linear = scene.units.size("linear")
    angle = scene.units.size("angle")
    if "ct" in found:
        rest = [value / linear for value in found["ct"]]
        set_attr(wiring(), (f"{name}.restTranslate", *rest), {})
    if "cr" in found:
        rest = [value / angle for value in found["cr"]]
        set_attr(wiring(), (f"{name}.restRotate", *rest), {})
    return name


def _check_driven(
    wiring: Wiring, command: str, driven: Node, skipped: dict[str, set[str]]
) -> None:
    """Refuse a constraint on plugs that are locked or connected, where
    Maya fails or blends the constraint with what drives them."""
    wanted = []
    for _, destination in _OUTPUTS[command]:
        for axis in "XYZ":
            if axis.lower() not in skipped[destination]:
                wanted.append(driven.attr(f"{destination}{axis}"))
    for plug in wanted:
        if plug.locked:
            raise NotImplementedError(f"{command} of {plug}, which is locked")
    for _, _, end in wiring.entries(driven):
        if end.node is not driven:
            continue
        path = driven.attr(instanced(end))._path
        for plug in wanted:
            if plug._path[: len(path)] == path:
                raise NotImplementedError(f"{command} of {plug}, which is connected")


def _check_aim(names: Names, flags: dict[str, Any]) -> None:
    """Refuse the world up settings `_aim_settings` does not handle."""
    kind = flags.get("worldUpType")
    if kind is not None and (kind not in _WORLD_UP_TYPES or kind == "none"):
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


def _aim_settings(
    names: Names, wiring: Wiring, node: Node, flags: dict[str, Any]
) -> None:
    """The vectors and the world up of an aim constraint, an up object's
    world matrix connected after the targets."""
    name = names.name(node)
    for flag in _AIM_VALUES:
        if flags.get(flag) is not None:
            set_attr(wiring, (f"{name}.{flag}", *[float(v) for v in flags[flag]]), {})
    kind = flags.get("worldUpType")
    if kind is not None:
        set_attr(wiring, (f"{name}.worldUpType", _WORLD_UP_TYPES.index(kind)), {})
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
            set_attr(wiring, (f"{name}.offset", *flags["offset"]), {})
        return
    # The parent matrix the constraint reads, offset parent matrix included
    above = _parent_side(wiring, driven, driven.paths[0])
    turn = multiply(rotation(values["rotate"], placed.order), _turn(above))
    if command == "parentConstraint":
        sums = [
            a + b + c
            for a, b, c in zip(
                values["rotatePivot"],
                values["rotatePivotTranslate"],
                values["translate"],
            )
        ]
        position = point(sums, above)
        for index in _sources(wiring, node, "tg.tpm"):
            target = _Target(wiring, node, index)
            offset = offset_angles(multiply(turn, inverse(target.turn())))
            plug = f"{name}.target[{index}].targetOffsetRotate"
            set_attr(wiring, (plug, *[v / angle for v in offset]), {})
            frame = target.frame_turn()
            moved = [a - b for a, b in zip(position, target.position())]
            local = point(moved, inverse(frame))
            plug = f"{name}.target[{index}].targetOffsetTranslate"
            set_attr(wiring, (plug, *[v / linear for v in local]), {})
        return
    found = evaluate(wiring, node)
    if command == "aimConstraint":
        # The rotation from the aim to where the node is, composed as Maya
        # composes rotations
        order = placed.order
        back = maya_angles(inverse(rotation(found["cr"], order)), order)
        offset = [v / angle for v in _composed(list(values["rotate"]), back, order)]
        set_attr(wiring, (f"{name}.offset", *offset), {})
        return
    if command == "pointConstraint":
        offset = [(a - b) / linear for a, b in zip(values["translate"], found["ct"])]
    elif command == "orientConstraint":
        world = orientation(wiring, node)
        offset = [v / angle for v in offset_angles(multiply(turn, inverse(world)))]
    else:
        offset = [a / b for a, b in zip(values["scale"], found["cs"])]
    set_attr(wiring, (f"{name}.offset", *offset), {})


def _edit(
    wiring: Wiring,
    command: str,
    targets: list[Node],
    driven: Node,
    flags: dict[str, Any],
) -> str:
    """Change the weights of targets, or remove them."""
    names = wiring.names
    node = driven if driven.type == command else _constraint_under(driven, command)
    name = names.name(node)
    known = _sources(wiring, node, "tg.tpm") or _sources(wiring, node, "tg.tt")
    for target in targets:
        indices = [index for index, source in known.items() if source is target]
        if not indices:
            raise RuntimeError(f"{target.name} is not a target of {node.name}.")
        index = indices[0]
        if flags.get("remove"):
            scene = names.scene
            remove_multi_instance(
                scene, wiring, (f"{name}.target[{index}]",), {"break": True}
            )
            delete_attr(scene, wiring, (f"{name}.w{index}",), {})
        elif "weight" in flags:
            set_attr(wiring, (f"{name}.w{index}", float(flags["weight"])), {})
    return name
