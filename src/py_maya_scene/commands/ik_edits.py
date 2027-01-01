"""IK handles made on a chain of joints, with the effector, solver and
connections Maya makes. Measured in Maya 2022 and 2025 on `rig`."""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any, Callable, NoReturn

from .edits import connect_attr, default_name, named, rename, set_attr, set_free
from .flags import check_flags, strings
from .names import in_namespace
from .node_edits import create_named
from .nodes import is_a
from .rig import handle_named
from .transforms import point, world_matrix

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names
    from .selection import Selection

log = logging.getLogger(__name__)

_SOLVERS = ("ikRPsolver", "ikSCsolver")
# The other solvers Maya has once its plugins are loaded
_OTHER_SOLVERS = ("ikSplineSolver", "ikMCsolver", "ik2Bsolver", "hikSolver")

# What `ikHandle` flags set on the handle, when it is made and after
_VALUES = {"priority": "priority", "weight": "weight", "positionWeight": "poWeight"}

_NOT_TWO = "Two joints or effectors must be selected."


def _position(wiring: Wiring, node: Node) -> list[float]:
    return point([0.0, 0.0, 0.0], world_matrix(wiring, node, node.paths[0]))


def _named_joint(names: Names, word: Any) -> Node:
    if not names.find(str(word)):
        raise RuntimeError(f"No match for name {word}.")
    return names.one(str(word))[0]


def _is_above(node: Node, other: Node) -> bool:
    above = other.parent
    while above is not None and above is not node:
        above = above.parent
    return above is node


def _fail(selection: Selection, flags: dict[str, Any], text: str) -> NoReturn:
    """Raise Maya's error for a chain it cannot use, which empties the
    selection the chain comes from."""
    if not flags.get("endEffector"):
        selection.take()
    raise RuntimeError(text)


def _ends(
    names: Names, selection: Selection, flags: dict[str, Any]
) -> tuple[Node | None, Node]:
    """The start and end joints of a new handle. The end not given is the
    joint selected. Two selected are both ends, whatever the start given.
    The start is None when nothing tells it."""
    start = None
    if flags.get("startJoint"):
        start = _named_joint(names, flags["startJoint"])
        if start.type != "joint":
            raise RuntimeError(f"{names.name(start)} is not a transform.")
    if flags.get("endEffector"):
        end = _named_joint(names, flags["endEffector"])
        if end.type not in ("joint", "ikEffector"):
            raise RuntimeError(_NOT_TWO)
        return start, end
    picked: list[Node] = []
    for entry in selection.entries():
        node = entry.node
        if node.type in ("joint", "ikEffector") and not entry.rest:
            if node not in picked:
                picked.append(node)
    if not picked:
        _fail(selection, flags, _NOT_TWO)
    if len(picked) > 2:
        _fail(selection, flags, "More than two joints or effectors were selected.")
    if len(picked) == 1:
        return start, picked[0]
    first, second = picked
    if _is_above(second, first):
        return second, first
    if not _is_above(first, second):
        text = "The selected items must be from the same skeletal chain."
        _fail(selection, flags, text)
    return first, second


def _solver(flags: dict[str, Any]) -> str:
    solver = str(flags.get("solver", "ikRPsolver"))
    if solver in _OTHER_SOLVERS:
        raise NotImplementedError(f"ikHandle with the solver {solver}")
    if solver not in _SOLVERS:
        raise RuntimeError("The ikSolver does not exist.")
    return solver


def _set_values(wiring: Wiring, handle: Node, flags: dict[str, Any]) -> None:
    for flag, attribute in _VALUES.items():
        if flags.get(flag) is not None:
            set_free(wiring, handle, attribute, flags[flag], bounded=False)
    if flags.get("sticky") == "sticky":
        set_free(wiring, handle, "stickiness", 1)
    elif "sticky" in flags:
        log.warning("The sticky value supplied was invalid.")


def ik_handle(
    names: Names,
    wiring: Callable[[], Wiring],
    selection: Selection,
    flags: dict[str, Any],
) -> tuple[Node, list[str]]:
    """An IK handle from `startJoint` or the topmost joint to `endEffector`,
    at the end joint, with an effector beside it, and the node it selects."""
    # `setupForRPsolver`, `createCurve` and `snapHandleToEffector` change
    # nothing of a new handle at rest
    check_flags(
        "ikHandle",
        flags,
        (
            "startJoint",
            "endEffector",
            "name",
            "solver",
            "sticky",
            "setupForRPsolver",
            "snapHandleToEffector",
            "createCurve",
            "freezeJoints",
            *_VALUES,
        ),
    )
    if "freezeJoints" in flags:
        raise RuntimeError("The -freezeJoints option can only be used with -curve.")
    start, end = _ends(names, selection, flags)
    solver = _solver(flags)
    if end.type == "ikEffector":
        for destination in wiring().ends(end)[1]:
            if destination.node.type == "ikHandle":
                held = names.name(destination.node)
                raise RuntimeError(f"{names.name(end)} has {held} attached.")
        raise NotImplementedError("ikHandle to an effector")
    holder = end.parent
    if start is end:
        if holder is None or holder.type != "joint":
            raise RuntimeError("Parent of end effector must be a joint.")
        # Maya looks from the effector it has made
        effector_name = default_name(names, "effector")
        raise RuntimeError(f"{names.name(end)} is not an ancestor of {effector_name}.")
    # The joints down to the end, with the transforms between them left out
    chain = [end]
    above = holder
    while above is not None and chain[-1] is not start:
        if above.type == "joint":
            chain.append(above)
        above = above.parent
    chain.reverse()
    if start is None:
        start = chain[0]
        if holder is None or start is end:
            _fail(selection, flags, "End joint must have a parent.")
    if chain[0] is not start or holder is None:
        ends = [names.name(start), names.name(end)]
        _fail(selection, flags, f"{ends[0]} is not an ancestor of {ends[1]}.")
    scene = names.scene
    linear = scene.units.size("linear")
    here = _position(wiring(), end)
    name = named(names, flags, "ikHandle")
    handle = create_named(names, wiring, "ikHandle", name)
    name = names.name(handle)
    set_attr(wiring(), (f"{name}.translate", *[v / linear for v in here]), {})
    if solver == "ikRPsolver":
        set_attr(wiring(), (f"{name}.poleVector", *_pole(wiring(), chain)), {})
    set_attr(wiring(), (f"{name}.rootOnCurve", True), {})
    effector = create_named(
        names, wiring, "ikEffector", default_name(names, "effector"), names.name(holder)
    )
    effector_name = names.name(effector)
    set_attr(wiring(), (f"{effector_name}.visibility", False), {})
    set_attr(wiring(), (f"{effector_name}.hideDisplay", True), {})
    end_name = names.name(end)
    # In the order Maya connects them, which `listConnections` keeps
    plugs = [
        (f"{names.name(start)}.message", f"{name}.startJoint"),
        (f"{effector_name}.handlePath", f"{name}.endEffector"),
    ]
    for axis in "XYZ":
        plugs.append(
            (f"{end_name}.translate{axis}", f"{effector_name}.translate{axis}")
        )
    plugs.append(
        (f"{end_name}.offsetParentMatrix", f"{effector_name}.offsetParentMatrix")
    )
    for source, destination in plugs:
        connect_attr(scene, wiring(), (source, destination), {})
    found = names.find(solver)
    if not found:
        made = create_named(names, wiring, solver, in_namespace(names, solver))
        connect_attr(
            scene,
            wiring(),
            (f"{names.name(made)}.message", "ikSystem.ikSolver"),
            {"nextAvailable": True},
        )
        solver_name = names.name(made)
    else:
        solver_name = names.name(found[0][0])
    connect_attr(scene, wiring(), (f"{solver_name}.message", f"{name}.ikSolver"), {})
    _set_values(wiring(), handle, flags)
    return handle, [name, effector_name]


def edit_handle(
    names: Names, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """Turn IK handles off with `disableHandles` or on again, or change the
    values of one."""
    off, on = bool(flags.get("disableHandles")), bool(flags.get("enableHandles"))
    if off == on:
        node = handle_named(names, args)
        _edit_one(names, wiring, node, flags)
        return
    check_flags("ikHandle", flags, ("edit", "disableHandles", "enableHandles"))
    words = strings(args)
    if not words:
        raise RuntimeError("No handle selected.")
    for word in words:
        node, _ = names.one(word)
        if node.type != "ikHandle":
            raise NotImplementedError(f"ikHandle edit of {word}, a {node.type}")
        set_free(wiring, node, "ikBlend", float(on))


def _edit_one(names: Names, wiring: Wiring, node: Node, flags: dict[str, Any]) -> None:
    if flags.get("startJoint"):
        start = _named_joint(names, flags["startJoint"])
        effector = wiring.driver(node, "hee")
        if effector is not None and is_a(start, "joint"):
            above = effector.node.parent
            while above is not None and above is not start:
                above = above.parent
            if above is None:
                ends = [names.name(start), names.name(effector.node)]
                raise RuntimeError(f"{ends[0]} is not an ancestor of {ends[1]}.")
    if "solver" in flags:
        solver = _solver(flags)
        held = wiring.driver(node, "hsv")
        if held is None or held.node.name != solver:
            # The joints are then solved again
            raise NotImplementedError("ikHandle -edit -solver")
    handled = ("edit", "name", "sticky", "solver", *_VALUES)
    # These change nothing of a handle at rest
    handled += ("autoPriority", "setupForRPsolver", "snapHandleToEffector")
    check_flags("ikHandle", flags, handled)
    _set_values(wiring, node, flags)
    if flags.get("name"):
        rename(names.scene, names, (names.name(node), str(flags["name"])), {}, ())


def _pole(wiring: Wiring, chain: list[Node]) -> list[float]:
    """Twice the unit vector from the line of the chain's ends to its second
    joint, in the world, as Maya gives a rotate plane handle."""
    start = _position(wiring, chain[0])
    second = _position(wiring, chain[1])
    end = _position(wiring, chain[-1])
    line = [b - a for a, b in zip(start, end)]
    toward = [b - a for a, b in zip(start, second)]
    along = sum(a * b for a, b in zip(line, toward)) / sum(a * a for a in line)
    away = [b - along * a for a, b in zip(line, toward)]
    length = math.sqrt(sum(v * v for v in away))
    if not length:
        raise NotImplementedError("ikHandle of a straight chain")
    return [2 * v / length for v in away]
