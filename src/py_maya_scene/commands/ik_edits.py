"""IK handles made on a chain of joints, with the effector, solver and
connections Maya makes. Measured in Maya 2022 and 2025 on `rig`."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Callable

from .edits import connect_attr, default_name, named, set_attr
from .flags import check_flags, strings
from .names import in_namespace
from .node_edits import create_named
from .transforms import point, world_matrix

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

_SOLVERS = ("ikRPsolver", "ikSCsolver")


def _position(wiring: Wiring, node: Node) -> list[float]:
    return point([0.0, 0.0, 0.0], world_matrix(wiring, node, node.paths[0]))


def ik_handle(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """An IK handle from `startJoint` to `endEffector`, at the end joint,
    with an effector under the joint before it, and the node it selects."""
    check_flags("ikHandle", flags, ("startJoint", "endEffector", "name", "solver"))
    if not flags.get("startJoint") or not flags.get("endEffector"):
        raise NotImplementedError("ikHandle of the selection")
    start, _ = names.one(str(flags["startJoint"]))
    end, _ = names.one(str(flags["endEffector"]))
    solver = str(flags.get("solver", "ikRPsolver"))
    if solver not in _SOLVERS:
        raise NotImplementedError(f"ikHandle with the solver {solver}")
    chain = [end]
    while chain[-1] is not start:
        above = chain[-1].parent
        if above is None or above.type != "joint":
            raise RuntimeError(f"{end.name} is not below {start.name}.")
        chain.append(above)
    chain.reverse()
    if len(chain) < 2:
        raise RuntimeError("ikHandle needs two joints.")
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
    holder = chain[-2]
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
    return handle, [name, effector_name]


def edit_handle(
    names: Names, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """Turn IK handles off with `disableHandles` or on again."""
    check_flags("ikHandle", flags, ("edit", "disableHandles", "enableHandles"))
    off, on = bool(flags.get("disableHandles")), bool(flags.get("enableHandles"))
    if off == on:
        raise NotImplementedError(f"ikHandle edit with {sorted(flags)}")
    for word in strings(args):
        node, _ = names.one(word)
        if node.type != "ikHandle":
            raise NotImplementedError(f"ikHandle edit of {word}, a {node.type}")
        set_attr(wiring, (f"{names.name(node)}.ikBlend", float(on)), {})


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
