"""The targets of a blend shape turned over or made meshes again. Measured in
Maya 2022 and 2025."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, Collection

from ..binary import geometry as geo
from .attributes import _indices
from .closest import closest_vertices, vertex_places
from .component_names import ranges
from .deformers import target_moves
from .duplicate import _driven, give_unlocked
from .edits import connect_attr, default_name, set_attr
from .flags import check_flags, strings
from .geometry import (
    Target,
    deformed_shapes,
    own_tags,
    target_rest,
)
from .node_edits import _free_name, create_named
from .point_edits import write_tweaks
from .rig import deformer_named
from .shape_edits import dress_mesh, shade
from .transforms import distance

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

log = logging.getLogger(__name__)


def targets_of(wiring: Wiring, node: Node) -> dict[int, Node]:
    """The target shapes of a blend shape by weight index."""
    found = {}
    for _, source, destination in wiring.entries(node):
        attribute = destination.attribute
        if destination.node is not node or not attribute.endswith(".igt"):
            # The weights of its points can be connected too
            continue
        if attribute.startswith("it[0].itg["):
            index = int(attribute[len("it[0].itg[") :].partition("]")[0])
            found[index] = source.node
    return found


_NO_EDGE = (
    "Flip/mirror failed for %s. Activate topological symmetry, then make an edge "
    "selection to use Flip/mirror."
)
# How far from the place across the mirror a point can be
_ACROSS = 0.001


def _across(mesh: geo.Mesh, axis: int, numbers: Collection[int]) -> dict[int, int]:
    """The vertex on the other side of the middle for each vertex."""
    places = vertex_places(mesh)
    goals = []
    for number in numbers:
        goal = list(places[number])
        goal[axis] = -goal[axis]
        goals.append(goal)
    found = {}
    for number, goal, other in zip(numbers, goals, closest_vertices(places, goals)):
        if distance(places[other], goal) > _ACROSS:
            raise NotImplementedError(
                "flipTarget of a shape with two sides that differ"
            )
        found[number] = other
    return found


def check_mirror(flags: dict[str, Any]) -> None:
    """Raise Maya's errors for a space or an axis there is none of."""
    if int(flags.get("symmetrySpace", 0)) not in (0, 1, 2):
        raise RuntimeError("Invalid parameters for -ss/-symmetrySpace flag.")
    if str(flags.get("symmetryAxis", "x")).lower() not in ("x", "y", "z"):
        raise RuntimeError("Invalid parameters for -sa/-symmetryAxis flag.")


def flipped(
    wiring: Wiring, node: Node, index: int, flags: dict[str, Any]
) -> list[tuple[str, Target]]:
    """What a blend shape stores of a target turned over, across the middle of
    the shape in its own space, by plug."""
    space = flags.get("symmetrySpace", 0)
    if space == 0:
        base = deformed_shapes(wiring, node)[0][1]
        log.warning(_NO_EDGE, wiring.names.name(base.parent or base))
        return []
    if space != 1:
        raise NotImplementedError(f"flipTarget in the symmetrySpace {space}")
    axis = "xyz".index(str(flags.get("symmetryAxis", "x")).lower())
    group = f"it[0].itg[{index}]"
    if index not in _indices(wiring, node.attr("it[0].itg")):
        return []
    if node.attr(f"{group}.postDeformersMode").value:
        raise NotImplementedError("flipTarget of a target by the tangents")
    found = []
    for item in _indices(wiring, node.attr(f"{group}.iti")):
        name = f"{group}.iti[{item}].igt"
        mesh, rest = target_rest(wiring, node.attr(name))
        if not isinstance(mesh, geo.Mesh):
            raise NotImplementedError("flipTarget of other shapes than meshes")
        moves = target_moves(wiring, node, f"{group}.iti[{item}]", rest)
        turned = {}
        for number, other in _across(mesh, axis, moves).items():
            move = list(moves[number])
            move[axis] = -move[axis]
            turned[other] = (move[0], move[1], move[2], 1.0)
        numbers = sorted(turned)
        values = [turned[number] for number in numbers]
        found.append((name, Target(ranges("vtx", numbers), values)))
    return found


def _rebuilt(names: Names, wiring: Callable[[], Wiring], node: Node, index: int) -> str:
    """A mesh of what a blend shape stores of a target, connected as the
    target and named after its weight."""
    plug = node.attr(f"it[0].itg[{index}].iti[6000].igt")
    mesh, rest = target_rest(wiring(), plug)
    if not isinstance(mesh, geo.Mesh):
        raise NotImplementedError("sculptTarget of other shapes than meshes")
    aliases = {plug: alias for alias, plug in node.aliases().items()}
    alias = aliases.get(f"weight[{index}]")
    group = f"it[0].itg[{index}]"
    known = node.attr("it[0].itg")._element_indices()
    if alias is None or index not in known or node.attr(f"{group}.pdm").value:
        raise NotImplementedError(f"sculptTarget of the target {index} of {node.name}")
    base = rest.shape.parent
    if base is not None and base.type != "transform":
        raise NotImplementedError(f"sculptTarget of a mesh under {base.name}")
    moves = target_moves(wiring(), node, f"{group}.iti[6000]", rest)
    holder = create_named(
        names, wiring, "transform", _free_name(names.scene, alias, True, None)
    )
    # It is placed as the shape it deforms is under its parent
    if base is not None:
        form = names.scene._own_form(base)
        give_unlocked(holder, form, _driven(wiring(), base), shown=False)
    shape_name = default_name(names, "polySurfaceShape")
    shape = create_named(names, wiring, "mesh", shape_name, names.name(holder))
    dress_mesh(wiring(), shape, mesh, own_tags(rest.shape))
    if moves:
        last = len(mesh.points) // 3 - 1
        places = {last: (0.0, 0.0, 0.0)}
        for number, (x, y, z) in moves.items():
            places[number] = (x, y, z)
        write_tweaks(shape.attr("pnts"), places)
    shade(wiring(), shape)
    plugs = (f"{names.name(shape)}.worldMesh[0]", f"{names.name(node)}.{plug.name}")
    connect_attr(names.scene, wiring(), plugs, {})
    return names.name(holder)


def sculpt_target(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> list[str] | None:
    """Tells a blend shape which target its moved points go to, or with
    `regenerate` makes the mesh of a target again."""
    handled = ("edit", "query", "target", "regenerate", "inbetweenWeight")
    check_flags("sculptTarget", flags, handled)
    words = strings(args)
    if len(words) != 1:
        raise RuntimeError("A single deformer should be specified in edit/query mode.")
    node = deformer_named(wiring(), args, "blendShape")
    if flags.get("query"):
        return None
    if "target" not in flags:
        if flags.get("regenerate"):
            raise RuntimeError("An unknown error occurred regenerating the target.")
        return None
    index = int(flags["target"])
    if index < 0 and flags.get("regenerate"):
        raise RuntimeError("An unknown error occurred regenerating the target.")
    live = index in targets_of(wiring(), node)
    if flags.get("regenerate"):
        if "inbetweenWeight" in flags:
            raise NotImplementedError("sculptTarget -regenerate of an in-between")
        return None if live else [_rebuilt(names, wiring, node, index)]
    if live:
        # Maya gives the target a tweak node
        raise NotImplementedError(f"sculptTarget of the mesh of the target {index}")
    name = names.name(node)
    set_attr(wiring(), (f"{name}.inputTarget[0].sculptTargetIndex", index), {})
    if "inbetweenWeight" in flags:
        weight = float(flags["inbetweenWeight"])
        plug = f"{name}.inputTarget[0].sculptInbetweenWeight"
        set_attr(wiring(), (plug, weight), {})
    return None
