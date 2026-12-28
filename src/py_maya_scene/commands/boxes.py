"""The boxes of nodes and components, and the pivots centred in them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..binary.scene_chunks import float32_or_infinity
from ..dag_paths import parent_path
from .attributes import resolved
from .components import is_component, positions
from .flags import check_flags, one_string, strings
from .geometry import Point, _placed, _shape_named, hull, points, shown
from .nodes import _intermediate, obj_exists
from .transforms import (
    Placement,
    inverse,
    multiply,
    parent_matrix,
    pivot_named,
    pivot_place,
    scaling,
    shearing,
    world_matrix,
)

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Named


# The box Maya answers when no point is in it, in centimetres
_EMPTY = 1e20


def _extent(found: list[Point]) -> tuple[list[float], list[float]]:
    """The lowest and the highest corners of the box of the points."""
    low = [min(p[axis] for p in found) for axis in range(3)]
    high = [max(p[axis] for p in found) for axis in range(3)]
    return low, high


def _corners(found: list[Point], matrix: list[float]) -> list[Point]:
    """The corners of the box of the points, through the matrix."""
    if not found:
        return []
    low, high = _extent(found)
    result = []
    for x in (low[0], high[0]):
        for y in (low[1], high[1]):
            for z in (low[2], high[2]):
                result.append(_placed((x, y, z), matrix))
    return result


def _by_points(matrix: list[float]) -> bool:
    """Whether Maya takes the points of a shape for its exact box, which it
    does when the matrix turns the y axis towards z and not away from it."""
    if matrix[6] > 1e-9:
        return True
    if matrix[6] < 0 and matrix[0] < 0 and matrix[1] < 0 and matrix[5] > 0:
        # Maya does for some of these, by no rule measured
        raise NotImplementedError("exactWorldBoundingBox calculateExactly")
    return False


def _exact(wiring: Wiring, node: Node, matrix: list[float]) -> list[Point]:
    """The points of a shape through a matrix. The box of a turned locator
    keeps its own size about its place, as Maya answers."""
    shape = hull(wiring, node, False)
    if node.type != "locator":
        return [_placed(at, matrix) for at in shape]
    low, high = shape
    middle = ((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, (low[2] + high[2]) / 2)
    x, y, z = _placed(middle, matrix)
    found = []
    for corner in shape:
        found.append(
            (
                x + corner[0] - middle[0],
                y + corner[1] - middle[1],
                z + corner[2] - middle[2],
            )
        )
    return found


def _box(found: list[Point], linear: float) -> list[float]:
    if not found:
        empty = _EMPTY / linear
        return [empty, empty, empty, -empty, -empty, -empty]
    low, high = _extent(found)
    return [value / linear for value in low + high]


def exact_world_bounding_box(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[float]:
    """The world box of the shapes at or under the nodes, each shape's own
    box taken to the world corner by corner, or with `calculateExactly` the
    points of the shapes Maya takes them for. Intermediate objects count unless
    `ignoreInvisible` leaves out what is hidden."""
    check_flags("exactWorldBoundingBox", flags, ("calculateExactly", "ignoreInvisible"))
    names = wiring.names
    visible_only = bool(flags.get("ignoreInvisible"))
    found: list[Point] = []
    for word in strings(args):
        if is_component(names, word):
            flat = positions(wiring, word, True)
            found += zip(*[iter(flat)] * 3)
            continue
        pivot = pivot_named(names, word)
        if pivot is not None:
            x, y, z = pivot_place(wiring, *pivot, True)
            found.append((x, y, z))
            continue
        if "." in word and obj_exists(names, (word,)):
            # A plug has no place
            continue
        for node, path in names.pick(word):
            stack = [(node, path)]
            while stack:
                current, at = stack.pop()
                if visible_only and not shown(wiring, current):
                    continue
                if current._is_shape:
                    matrix = parent_matrix(wiring, at)
                    if flags.get("calculateExactly") and _by_points(matrix):
                        found += _exact(wiring, current, matrix)
                    else:
                        found += _corners(hull(wiring, current, True), matrix)
                    continue
                for child in reversed(current.children):
                    stack.append((child, f"{at}|{child.name}"))
    return _box(found, names.scene.units.size("linear"))


def object_center(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """The center of the world box of a node, or one of its coordinates."""
    check_flags("objectCenter", flags, ("global", "x", "y", "z"))
    word = one_string(args)
    box = exact_world_bounding_box(wiring, (word,), {})
    found = [(box[axis] + box[axis + 3]) / 2 for axis in range(3)]
    asked = [axis for axis, flag in enumerate("xyz") if flags.get(flag)]
    if len(asked) > 1:
        raise NotImplementedError(f"objectCenter with {sorted(flags)}")
    return found[asked[0]] if asked else found


def _boxed(
    wiring: Wiring, node: Node, inside: list[Point], matrix: list[float]
) -> list[Point]:
    """The corners of the box of a node through a matrix, `inside` the
    points under it, its origin when there are none. The box of a joint
    also reaches 0.866 of the joint's radius about its center, and holds
    the joint's own place, measured in Maya 2022 and 2025."""
    found = _corners(inside or [(0.0, 0.0, 0.0)], matrix)
    if node.type != "joint":
        return found
    reach = 0.866 * float(resolved(wiring, node.attr("radius")))
    low, high = _extent(found)
    middle = [(a + b) / 2 for a, b in zip(low, high)]
    found.append((middle[0] - reach, middle[1] - reach, middle[2] - reach))
    found.append((middle[0] + reach, middle[1] + reach, middle[2] + reach))
    found.append(_placed((0.0, 0.0, 0.0), matrix))
    return found


def _inside(wiring: Wiring, node: Node, path: str) -> list[Point]:
    """The points whose box holds what is under a transform, in its own
    space: its visible shapes, and the corners of its visible children's
    boxes through their matrices, which leave out the offset parent matrix.
    A child with nothing under it counts as its origin."""
    found: list[Point] = []
    if not shown(wiring, node):
        return found
    for child in node.children:
        if not shown(wiring, child):
            continue
        if child._is_shape:
            found += hull(wiring, child, False)
            continue
        inside = _inside(wiring, child, f"{path}|{child.name}")
        placed = Placement(wiring, child)
        matrix = placed.matrix()
        if not placed.inherits:
            # Where it is in the world, taken into this node's space
            matrix = multiply(matrix, inverse(world_matrix(wiring, node, path)))
        found += _boxed(wiring, child, inside, matrix)
    return found


def center(
    wiring: Wiring, members: list[Named], parent: str | None
) -> tuple[float, float, float]:
    """The center of the box of nodes in the space of the parent path, the
    world for None, in the scene's unit. Hidden nodes have no part in it,
    and the center of no box is the origin."""
    names = wiring.names
    found: list[Point] = []
    back = inverse(world_matrix(wiring, *names.one(parent))) if parent else None
    for node, path in members:
        if not shown(wiring, node):
            continue
        inside = _inside(wiring, node, path)
        placed = Placement(wiring, node)
        if placed.inherits and (parent_path(path) or None) == parent:
            matrix = placed.matrix()
        else:
            matrix = world_matrix(wiring, node, path)
            if back is not None:
                matrix = multiply(matrix, back)
        found += _boxed(wiring, node, inside, matrix)
    box = _box(found, names.scene.units.size("linear"))
    return (box[0] + box[3]) / 2, (box[1] + box[4]) / 2, (box[2] + box[5]) / 2


def centered_pivots(
    wiring: Wiring, node: Node, path: str, components: bool = False
) -> dict[str, list[float]]:
    """The pivots `xform -centerPivots` gives: the scale pivot at the center
    of the node's box in its own space, the rotate pivot where its scale and
    shear take that point. With `components`, for
    `-centerPivotsOnComponents`, the box of the points of its shapes."""
    linear = wiring.names.scene.units.size("linear")
    if components:
        inside = []
        for child in node.children:
            if not child._is_shape:
                raise NotImplementedError(
                    f"xform centerPivotsOnComponents of {node.name}, a group"
                )
            if not _intermediate(child):
                inside += points(wiring, child)
    else:
        inside = _inside(wiring, node, path)
    inside = inside or [(0.0, 0.0, 0.0)]
    low, high = _extent(inside)
    middle = [(a + b) / 2 for a, b in zip(low, high)]
    values = Placement(wiring, node).values
    sizing = multiply(scaling(*values["scale"]), shearing(*values["shear"]))
    turned = _placed((middle[0], middle[1], middle[2]), sizing)
    return {
        "scalePivot": [number / linear for number in middle],
        "rotatePivot": [number / linear for number in turned],
    }


def transform_box(wiring: Wiring, node: Node, path: str, world: bool) -> list[float]:
    """`xform -query -boundingBox`, the box of what is under the node through
    its matrix, or with `world` its world matrix, corner by corner. A node
    with nothing visible under it gives its origin."""
    inside = _inside(wiring, node, path) or [(0.0, 0.0, 0.0)]
    if world:
        matrix = world_matrix(wiring, node, path)
    else:
        matrix = Placement(wiring, node).matrix()
    return _box(_corners(inside, matrix), wiring.names.scene.units.size("linear"))


def _exact_box(wiring: Wiring, words: list[str]) -> list[list[float]]:
    """The world box of the points of meshes, each point taken to the world
    and rounded to a 32 bit float as Maya does, for `-accurateEvaluation`."""
    names = wiring.names
    placed: list[Point] = []
    for word in words:
        node, path = _shape_named(names, word)
        matrix = parent_matrix(wiring, path)
        for found in points(wiring, node, True):
            x, y, z = _placed(found, matrix)
            placed.append(
                (float32_or_infinity(x), float32_or_infinity(y), float32_or_infinity(z))
            )
    if not placed:
        return [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]
    box = _box(placed, names.scene.units.size("linear"))
    return [[box[axis], box[axis + 3]] for axis in range(3)]
