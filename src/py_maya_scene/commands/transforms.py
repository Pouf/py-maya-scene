"""Where transforms put what is under them, their matrices in their parent
and in the world, as Maya computes them for `getAttr`, `xform` and the
commands that move nodes.

Matrices are 16 numbers by rows, for points as rows, `p' = p M`, in
centimetres, as Maya gives them.
"""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any, Callable, Iterable, List, Sequence, Tuple

from ..binary import scene_chunks as sc
from ..dag_paths import parent_path
from ..units import scene_value
from .attributes import _drivers, holds, resolved, three
from .edits import set_attr
from .flags import check_flags, strings

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

log = logging.getLogger(__name__)

Matrix = List[float]
Quaternion = Tuple[float, float, float, float]
Point = Tuple[float, float, float]

IDENTITY: Matrix = [float(row == column) for row in range(4) for column in range(4)]
# `rotateOrder` > the axes in the order a rotation applies them
ORDERS = ((0, 1, 2), (1, 2, 0), (2, 0, 1), (0, 2, 1), (1, 0, 2), (2, 1, 0))
ORDER_NAMES = sc.ROTATE_ORDERS
_AXES = "XYZ"
# The attributes that place a node in its parent and their values at rest
PLACING = {
    "translate": (0.0, 0.0, 0.0),
    "rotate": (0.0, 0.0, 0.0),
    "scale": (1.0, 1.0, 1.0),
    "shear": (0.0, 0.0, 0.0),
    "rotatePivot": (0.0, 0.0, 0.0),
    "scalePivot": (0.0, 0.0, 0.0),
    "rotatePivotTranslate": (0.0, 0.0, 0.0),
    "scalePivotTranslate": (0.0, 0.0, 0.0),
    "rotateAxis": (0.0, 0.0, 0.0),
}
_SHEARS = ("shearXY", "shearXZ", "shearYZ")
_PIVOTS = ("rotatePivot", "scalePivot", "rotatePivotTranslate", "scalePivotTranslate")
# The unit of the placing values that have one
_KINDS = {
    "translate": "linear",
    "rotate": "angle",
    "jointOrient": "angle",
    "rotatePivot": "linear",
    "scalePivot": "linear",
    "rotatePivotTranslate": "linear",
    "scalePivotTranslate": "linear",
}


def _children(name: str) -> list[str]:
    """The long names of the three numbers of a placing value."""
    return list(_SHEARS) if name == "shear" else [name + axis for axis in _AXES]


def multiply(left: Sequence[float], right: Sequence[float]) -> Matrix:
    found = []
    for row in range(4):
        for column in range(4):
            total = 0.0
            for inner in range(4):
                total += left[row * 4 + inner] * right[inner * 4 + column]
            found.append(total)
    return found


def product(*matrices: Sequence[float]) -> Matrix:
    found = list(IDENTITY)
    for matrix in matrices:
        found = multiply(found, matrix)
    return found


def inverse(matrix: Sequence[float]) -> Matrix:
    """The inverse of a matrix, by Gauss-Jordan elimination."""
    rows = [
        list(matrix[row * 4 : row * 4 + 4]) + IDENTITY[row * 4 : row * 4 + 4]
        for row in range(4)
    ]
    for column in range(4):
        pivot = max(range(column, 4), key=lambda row: abs(rows[row][column]))
        if abs(rows[pivot][column]) < 1e-300:
            raise NotImplementedError("a matrix with no inverse")
        rows[column], rows[pivot] = rows[pivot], rows[column]
        lead = rows[column][column]
        rows[column] = [value / lead for value in rows[column]]
        for row in range(4):
            if row != column:
                factor = rows[row][column]
                rows[row] = [a - factor * b for a, b in zip(rows[row], rows[column])]
    found = []
    for row in rows:
        found += row[4:]
    return found


def translation(x: float, y: float, z: float) -> Matrix:
    found = list(IDENTITY)
    found[12:15] = [x, y, z]
    return found


def scaling(x: float, y: float, z: float) -> Matrix:
    found = list(IDENTITY)
    found[0], found[5], found[10] = x, y, z
    return found


def shearing(xy: float, xz: float, yz: float) -> Matrix:
    found = list(IDENTITY)
    found[4], found[8], found[9] = xy, xz, yz
    return found


def _axis(axis: int, angle: float) -> Matrix:
    cosine, sine = math.cos(angle), math.sin(angle)
    found = list(IDENTITY)
    first, second = [(1, 2), (2, 0), (0, 1)][axis]
    found[first * 4 + first] = cosine
    found[first * 4 + second] = sine
    found[second * 4 + first] = -sine
    found[second * 4 + second] = cosine
    return found


def rotation(angles: Sequence[float], order: int = 0) -> Matrix:
    """The rotation of three angles in radians, applied in `order`."""
    return product(*(_axis(axis, angles[axis]) for axis in ORDERS[order]))


def euler(matrix: Sequence[float], order: int) -> list[float]:
    """The angles of a rotation matrix with orthonormal rows, in `order`."""
    first, second, third = ORDERS[order]
    # Points as columns, `C = R3 R2 R1`, the transpose of `matrix`
    column = [[matrix[col * 4 + row] for col in range(3)] for row in range(3)]
    sign = 1.0 if (second - first) % 3 == 1 else -1.0
    sine = -sign * column[third][first]
    middle = math.asin(max(-1.0, min(1.0, sine)))
    if abs(sine) < 1 - 1e-12:
        start = math.atan2(sign * column[third][second], column[third][third])
        end = math.atan2(sign * column[second][first], column[first][first])
    else:
        # The first and last axes line up, the last angle takes nothing
        start = math.atan2(-sign * column[second][third], column[second][second])
        end = 0.0
    angles = [0.0, 0.0, 0.0]
    angles[first], angles[second], angles[third] = start, middle, end
    return angles


# The least scale along an axis of a matrix to split, by the largest one
_FLAT = 1e-9


def decompose(matrix: Sequence[float]) -> tuple[list[float], list[float], Matrix]:
    """The scale, the shear and the rotation of the upper rows of a matrix,
    as Maya splits them, scale then shear then rotation. Measured in Maya
    2022 and 2025."""
    rows = [list(matrix[row * 4 : row * 4 + 3]) for row in range(3)]

    def length(a: list[float]) -> float:
        return math.sqrt(dot(a, a))

    sx = length(rows[0])
    if not sx:
        raise NotImplementedError("a matrix with no scale along an axis")
    first = [value / sx for value in rows[0]]
    along = dot(rows[1], first)
    second = [a - along * b for a, b in zip(rows[1], first)]
    sy = length(second)
    if not sy:
        raise NotImplementedError("a matrix with no scale along an axis")
    second = [value / sy for value in second]
    xz, yz = dot(rows[2], first), dot(rows[2], second)
    third = [a - xz * b - yz * c for a, b, c in zip(rows[2], first, second)]
    sz = length(third)
    if not sz:
        raise NotImplementedError("a matrix with no scale along an axis")
    if min(sx, sy, sz) < _FLAT * max(sx, sy, sz, 1.0):
        # Maya reads other angles in a matrix this flat, by no rule measured
        raise NotImplementedError("a matrix with no scale along an axis")
    third = [value / sz for value in third]
    turned = (
        first[0] * (second[1] * third[2] - second[2] * third[1])
        - first[1] * (second[0] * third[2] - second[2] * third[0])
        + first[2] * (second[0] * third[1] - second[1] * third[0])
    )
    if turned < 0:
        # A mirror is a negative scale along the third axis
        third, sz = [-value for value in third], -sz
    turn = list(IDENTITY)
    turn[0:3], turn[4:7], turn[8:11] = first, second, third
    return [sx, sy, sz], [along / sy, xz / sz, yz / sz], turn


def opposite_turn(matrix: Sequence[float]) -> Matrix:
    """The rotation constraints and `matchTransform` read in a matrix, that
    of `decompose` but in a mirror, where the three axes point the other
    way and not the third alone."""
    scale, _, turn = decompose(matrix)
    if scale[2] < 0:
        turn[0:3] = [-value for value in turn[0:3]]
        turn[4:7] = [-value for value in turn[4:7]]
    return turn


def slerp(start: Quaternion, end: Quaternion, share: float, spin: int) -> Quaternion:
    """Maya's interpolation between two rotations, `spin` 0 the short way
    and -1 the long way round."""
    dot = sum(a * b for a, b in zip(start, end))
    if dot < 0:
        dot = -dot
        end = (-end[0], -end[1], -end[2], -end[3])
    if 1.0 - dot <= 1e-05:
        to_start, to_end = 1.0 - share, share
    else:
        angle = math.acos(min(1.0, dot))
        sine = math.sin(angle)
        turned = (spin * math.pi + angle) * share
        to_start = math.sin(angle - turned) / sine
        to_end = math.sin(turned) / sine
    return (
        to_start * start[0] + to_end * end[0],
        to_start * start[1] + to_end * end[1],
        to_start * start[2] + to_end * end[2],
        to_start * start[3] + to_end * end[3],
    )


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def between(start: Sequence[float], end: Sequence[float]) -> list[float]:
    return [b - a for a, b in zip(start, end)]


def distance(start: Sequence[float], end: Sequence[float]) -> float:
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(start, end)))


def toward(start: Sequence[float], end: Sequence[float], part: float) -> list[float]:
    return [a + part * (b - a) for a, b in zip(start, end)]


def unit(vector: list[float]) -> list[float]:
    """The vector with a length of 1, unless it has none."""
    size = math.sqrt(dot(vector, vector))
    return [number / size for number in vector] if size else vector


def cross(a: list[float], b: list[float]) -> list[float]:
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def quaternion_product(first: Quaternion, then: Quaternion) -> Quaternion:
    """One rotation then another as quaternions, x y z w, signs kept."""
    ax, ay, az, aw = then
    bx, by, bz, bw = first
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def part_of_turn(turn: Quaternion, part: float, way: int) -> Quaternion:
    """Part of a rotation, by `angleInterpolation` (0 closest, 1 positive, 2
    negative, 3 shortest)."""
    x, y, z, w = turn
    side = math.sqrt(x * x + y * y + z * z)
    if not side:
        return 0.0, 0.0, 0.0, 1.0
    angle = math.atan2(side, w)
    if way == 0 and w < 0:
        raise NotImplementedError("part of a large rotation, the closest way")
    if way == 2 or (way == 3 and w < 0):
        angle -= math.pi
    half = part * angle
    share = math.sin(half) / side
    return x * share, y * share, z * share, math.cos(half)


def quaternion_matrix(quaternion: Sequence[float]) -> Matrix:
    """The rotation of a quaternion, x y z w."""
    x, y, z, w = quaternion
    return [
        1 - 2 * (y * y + z * z), 2 * (x * y + z * w), 2 * (x * z - y * w), 0.0,
        2 * (x * y - z * w), 1 - 2 * (x * x + z * z), 2 * (y * z + x * w), 0.0,
        2 * (x * z + y * w), 2 * (y * z - x * w), 1 - 2 * (x * x + y * y), 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]  # fmt: skip


def xform_matrix(xform: sc.Xform) -> Matrix:
    """The matrix of an `xform`, as `getAttr` shows it."""
    x = xform
    sp, rp = x.scale_pivot, x.rotate_pivot
    unscale = [
        1.0 / value if x.segment_scale_compensate else 1.0 for value in x.inverse_scale
    ]
    return product(
        translation(-sp[0], -sp[1], -sp[2]),
        scaling(*x.scale),
        shearing(*x.shear),
        translation(*sp),
        translation(*x.scale_pivot_translate),
        translation(-rp[0], -rp[1], -rp[2]),
        quaternion_matrix(x.rotate_axis),
        rotation(x.rotate, x.rotate_order),
        translation(*rp),
        translation(*x.rotate_pivot_translate),
        quaternion_matrix(x.joint_orient),
        scaling(*unscale),
        translation(*x.translate),
    )


def point(values: Sequence[float], matrix: Sequence[float]) -> list[float]:
    x, y, z = values
    return [
        x * matrix[c] + y * matrix[4 + c] + z * matrix[8 + c] + matrix[12 + c]
        for c in range(3)
    ]


# The scale Maya computes with in place of one nearer none, in its sign too
NO_SCALE = 1e-12


def _sized(scale: Sequence[float]) -> tuple[float, float, float]:
    """The scale of a node as Maya computes with it, never none."""
    x, y, z = [v if abs(v) > NO_SCALE else NO_SCALE for v in scale]
    return x, y, z


def _matrix(wiring: Wiring, node: Node, name: str) -> Matrix:
    """The matrix of a plug, the identity for a plug that holds none."""
    value = resolved(wiring, node.attr(name))
    if isinstance(value, float):
        raise NotImplementedError(f"{node.name}.{name}, given a number")
    return list(IDENTITY) if value is None else [float(n) for n in value]


class Placement:
    """What places one node in its parent, read through `getAttr`'s rules,
    lengths in centimetres and angles in radians."""

    def __init__(self, wiring: Wiring, node: Node) -> None:
        if not node.is_transform:
            raise NotImplementedError(f"the matrix of {node.name}, no transform")
        self.node = node
        self.wiring = wiring
        self.joint = node.type == "joint"
        self.values = {}
        for name in PLACING:
            self.values[name] = three(wiring, node, name)
        self.values["scale"] = _sized(self.values["scale"])
        self.order = int(resolved(wiring, node.attr("rotateOrder")))
        # What undoes the scale of a joint's parent
        self.unscale = [1.0, 1.0, 1.0]
        if self.joint:
            self.values["jointOrient"] = three(wiring, node, "jointOrient")
            compensates = resolved(wiring, node.attr("segmentScaleCompensate"))
            inverse_scale = (1.0, 1.0, 1.0)
            if compensates:
                inverse_scale = _sized(three(wiring, node, "inverseScale"))
            self.values["inverseScale"] = inverse_scale
            self.unscale = [1.0 / value for value in inverse_scale]
        self.inherits = bool(resolved(wiring, node.attr("inheritsTransform")))
        self.offset = list(IDENTITY)
        if "opm" in node._specs():
            self.offset = _matrix(wiring, node, "offsetParentMatrix")

    def check_joint(self) -> None:
        """Refuse to place again a joint that has shear."""
        if self.joint and any(self.values["shear"]):
            raise NotImplementedError(f"a change of the joint {self.node.name}, shear")

    def pivot(self, name: str, above: Sequence[float]) -> list[float]:
        """Where the `rotatePivot` or the `scalePivot` goes through `above`,
        the matrix of what is above the node. The rotate pivot of a joint is
        its origin for Maya, which leaves its attribute out."""
        v = self.values
        if name == "scalePivot":
            return point(v["scalePivot"], multiply(self.matrix(), above))
        if self.joint:
            return point(self.matrix()[12:15], above)
        moved = [0.0, 0.0, 0.0]
        for part in ("rotatePivot", "rotatePivotTranslate", "translate"):
            moved = [a + b for a, b in zip(moved, v[part])]
        return point(moved, above)

    def matrix(self) -> Matrix:
        """The node's own matrix, its `matrix` attribute, without the
        offset parent matrix."""
        v = self.values
        sizing = [scaling(*v["scale"]), shearing(*v["shear"])]
        turning = [rotation(v["rotateAxis"]), rotation(v["rotate"], self.order)]
        if self.joint:
            turning.append(rotation(v["jointOrient"]))
        if any(any(v[name]) for name in _PIVOTS):
            rp, sp = v["rotatePivot"], v["scalePivot"]
            sizing = [
                translation(-sp[0], -sp[1], -sp[2]),
                *sizing,
                translation(*sp),
                translation(*v["scalePivotTranslate"]),
            ]
            turning = [
                translation(-rp[0], -rp[1], -rp[2]),
                *turning,
                translation(*rp),
                translation(*v["rotatePivotTranslate"]),
            ]
        if self.joint:
            turning.append(scaling(*self.unscale))
        return product(*sizing, *turning, translation(*v["translate"]))


def _placed(wiring: Wiring, node: Node) -> Placement:
    """How a node is placed, for reading only."""
    return wiring.once(node, "placement", lambda: Placement(wiring, node))


def _in_parent(wiring: Wiring, node: Node) -> Matrix:
    """The matrix of a node in its parent, offset parent matrix included."""

    def work() -> Matrix:
        placed = _placed(wiring, node)
        return multiply(placed.matrix(), placed.offset)

    return wiring.once(node, "in parent", work)


def _parent(wiring: Wiring, path: str) -> tuple[Node, str] | None:
    """The parent of the node at `path` with its path, None at the top."""
    if "->" in path:
        raise NotImplementedError(f"the matrix of {path}, under a shape")
    parent = parent_path(path)
    if not parent:
        return None
    found = wiring.names.find(parent)
    if len(found) != 1:
        raise NotImplementedError(f"the parent of {path}")
    return found[0]


def parent_matrix(wiring: Wiring, path: str) -> Matrix:
    """The world matrix of the parent of the node at `path`."""
    above = _parent(wiring, path)
    if above is None:
        return list(IDENTITY)
    return world_matrix(wiring, *above)


def world_matrix(wiring: Wiring, node: Node, path: str) -> Matrix:
    """The matrix of the node at `path` in the world. Walks up with no
    recursion, rigs nest joints hundreds of levels deep."""
    found = list(IDENTITY)
    current: tuple[Node, str] | None = (node, path)
    while current is not None:
        found = multiply(found, _in_parent(wiring, current[0]))
        if not _placed(wiring, current[0]).inherits:
            break
        current = _parent(wiring, current[1])
    return found


_INVERSES = frozenset(("im", "wim", "pim"))


def plug_matrix(wiring: Wiring, attribute: Attribute) -> Matrix:
    """What `getAttr` gives for a matrix output of a DAG node."""
    node = attribute.node
    spec = attribute.spec
    assert spec is not None  # the caller found the plug by its spec
    short = spec.short_name
    if short in ("m", "im", "xm"):
        found = _placed(wiring, node).matrix()
    else:
        index = attribute._path[-1][1]
        if index is None or index[0] >= len(node.paths):
            raise NotImplementedError(f"{attribute} with no instance")
        path = node.paths[index[0]]
        if not node.is_transform:
            # A shape is where its parent is
            found = parent_matrix(wiring, path)
        elif short in ("pm", "pim"):
            # Read apart from the node's own values, which a constraint may
            # compute from this very matrix
            found = _parent_side(wiring, node, path)
        else:
            found = world_matrix(wiring, node, path)
    return inverse(found) if short in _INVERSES else found


def plug_world_position(wiring: Wiring, attribute: Attribute) -> Any:
    """The `worldPosition` of a locator for one of its instances, or one of its
    axes, in the scene's unit."""
    node = attribute.node
    index = attribute._path[0][1]
    if index is None or index[0] >= len(node.paths):
        raise NotImplementedError(f"{attribute} with no instance")
    above = parent_matrix(wiring, node.paths[index[0]])
    size = node.scene.units.size("linear")
    place = point(three(wiring, node, "localPosition"), above)
    values = tuple(number / size for number in place)
    if len(attribute._path) == 1:
        return values
    return values["xyz".index(attribute._path[1][0][-1])]


def _parent_side(wiring: Wiring, node: Node, path: str) -> Matrix:
    """The parent matrix of a transform, its offset parent matrix and its
    parent's world matrix, unless it inherits no transform."""
    offset = list(IDENTITY)
    if "opm" in node._specs():
        offset = _matrix(wiring, node, "offsetParentMatrix")
    if not resolved(wiring, node.attr("inheritsTransform")):
        return offset
    return multiply(offset, parent_matrix(wiring, path))


def above_node(wiring: Wiring, placed: Placement, path: str) -> Matrix:
    """What takes the node's place in its parent to the world, its offset
    parent matrix and its parent's world matrix."""
    if not placed.inherits:
        return placed.offset
    return multiply(placed.offset, parent_matrix(wiring, path))


# Angles a hair under a half turn, where Maya's two sets of angles part
_HALF = math.pi - 1e-10


def _beyond(angle: float) -> float:
    """An outer angle of the other set of angles, a half turn away."""
    return angle + (-math.pi if angle > _HALF else math.pi)


def _across(angle: float) -> float:
    """The middle angle of the other set of angles."""
    return (-math.pi if angle < -_HALF else math.pi) - angle


# By rotate order, the axes in turn, then -1 when they go the other way round
_TURNS = (
    (0, 1, 2, 1),
    (1, 2, 0, 1),
    (2, 0, 1, 1),
    (0, 2, 1, -1),
    (1, 0, 2, -1),
    (2, 1, 0, -1),
)


def _angle_sets(m: Matrix, order: int) -> tuple[list[float], list[float] | None]:
    """The two sets of angles in a rotate order that give a rotation, the
    second None where the first and last axes line up."""
    i, j, k, way = _TURNS[order]
    along, across, out = m[4 * i + i], m[4 * i + j], m[4 * i + k]
    reach = along * along + across * across
    first = [0.0, 0.0, 0.0]
    first[j] = math.atan2(-way * out, math.sqrt(reach))
    if reach <= 1e-10:
        first[i] = math.atan2(-way * m[4 * k + j], m[4 * j + j])
        return first, None
    first[i] = math.atan2(way * m[4 * j + k], m[4 * k + k])
    first[k] = math.atan2(way * across, along)
    other = [_beyond(angle) for angle in first]
    other[j] = _across(first[j])
    return first, other


def maya_angles(matrix: Matrix, order: int) -> list[float]:
    """The angles Maya gives a rotation, of its two sets the one whose
    angles add up to less, the first when they add up the same."""
    first, other = _angle_sets(matrix, order)
    if other is not None and sum(map(abs, other)) < sum(map(abs, first)):
        return other
    return first


def _composed(before: list[float], after: list[float], order: int) -> list[float]:
    """The angles of one rotation then another, of the two sets the one
    nearer the sum of their angles, each angle moved by whole turns to
    within a half turn of it."""
    near = [a + b for a, b in zip(before, after)]
    turn = multiply(rotation(before, order), rotation(after, order))
    return nearest_angles(turn, near, order)


def nearest_angles(turn: Matrix, near: Sequence[float], order: int) -> list[float]:
    """The angles of a rotation, of the two sets that give it the one
    nearer the angles `near`, each angle moved by whole turns to within a
    half turn of them."""

    def moved(angle: float, aim: float) -> float:
        whole = math.floor((aim - angle + math.pi) / (2 * math.pi))
        return whole * 2 * math.pi + angle

    return _nearest(*_angle_sets(turn, order), near, moved)


def closest_angles(
    angles: list[float], near: Sequence[float], order: int
) -> list[float]:
    """Angles that give the same rotation, as `nearest_angles` picks them,
    but one a half turn away stays."""
    other = [angle + math.pi for angle in angles]
    middle = _TURNS[order][1]
    other[middle] = math.pi - angles[middle]

    def moved(angle: float, aim: float) -> float:
        return angle - 2 * math.pi * round((angle - aim) / (2 * math.pi))

    return _nearest(angles, other, near, moved)


def _nearest(
    first: list[float],
    other: list[float] | None,
    near: Sequence[float],
    moved: Callable[[float, float], float],
) -> list[float]:
    """Of two sets of angles, the one nearer the angles `near`, each angle
    `moved` by whole turns toward them."""
    first = [moved(angle, aim) for angle, aim in zip(first, near)]
    if other is None:
        return first
    other = [moved(angle, aim) for angle, aim in zip(other, near)]
    distance = sum(abs(a - b) for a, b in zip(other, near))
    if distance < sum(abs(a - b) for a, b in zip(first, near)):
        return other
    return first


def _turning(placed: Placement, above: Matrix) -> Matrix:
    """The rotation that takes the node's own rotation to the world, that
    of what is above it, after the joint orient of a joint and the inverse
    of its parent's scale. Maya leaves the rotate axis out of it."""
    if not placed.joint:
        return decompose(above)[2]
    below = multiply(rotation(placed.values["jointOrient"]), scaling(*placed.unscale))
    return decompose(multiply(below, above))[2]


def _reordered(angles: list[float], order: int, wanted: int) -> list[float]:
    """Angles of one rotate order as those of another."""
    if order == wanted:
        return angles
    return maya_angles(rotation(angles, order), wanted)


def _world_turn(
    wiring: Wiring, placed: Placement, path: str, given: list[float], order: int
) -> list[float]:
    """The angles a turn about the axes of the world has in the parent of a
    node. Maya reads them from the turn between the parent's world matrix
    and its inverse, scale and shear left in, after the joint orient of a
    joint."""
    frame = above_node(wiring, placed, path)
    if placed.joint:
        frame = multiply(rotation(placed.values["jointOrient"]), frame)
    turn = product(frame, rotation(given, order), inverse(frame))
    return maya_angles(turn_part(turn), order)


def _plain(placed: Placement, node: Node) -> None:
    """Refuse a node whose values a matrix cannot be split into."""
    if placed.joint:
        raise NotImplementedError(f"the values of the joint {node.name} for a matrix")
    for name in (*_PIVOTS, "rotateAxis"):
        if any(placed.values[name]):
            raise NotImplementedError(
                f"the values of {node.name} for a matrix, with {name}"
            )


def split(matrix: Sequence[float], order: int) -> dict[str, list[float]]:
    """The translate, rotate, scale and shear of a node with no pivots that
    give it `matrix`, in centimetres and radians."""
    scale, shear, turn = decompose(matrix)
    return {
        "translate": list(matrix[12:15]),
        "rotate": maya_angles(turn, order),
        "scale": scale,
        "shear": shear,
    }


def _own_angles(placed: Placement, turn: Matrix) -> list[float]:
    """The rotate of a node whose rotation is `turn` with its rotate axis and
    the joint orient of a joint. Maya takes those out as xyz angles one after
    the other, the joint orient first, and keeps the angles nearest the sum
    each time, measured in Maya 2022 and 2025."""
    found = maya_angles(turn, 0)
    if placed.joint:
        back = maya_angles(inverse(rotation(placed.values["jointOrient"])), 0)
        found = _composed(found, back, 0)
    back = maya_angles(inverse(rotation(placed.values["rotateAxis"])), 0)
    return _reordered(_composed(back, found, 0), 0, placed.order)


def local_values(
    placed: Placement, matrix: Sequence[float], given: bool = False
) -> dict[str, list[float]]:
    """The values that give a node `matrix` in its parent, as Maya sets them
    for a node it moves and keeps in place, in centimetres and radians. The
    pivots stay at the same points of the node, the pivot translations make
    up for them and the scale pivot stays as it is. A matrix `given` to the
    node leaves the rotate pivot as it is too. A joint takes no shear, so it
    moves where one is needed."""
    placed.check_joint()
    scale, shear, turn = decompose(matrix)
    angles = _own_angles(placed, turn)
    found = {"translate": list(matrix[12:15]), "rotate": angles, "scale": scale}
    if placed.joint:
        # Maya multiplies the scale by the inverse scale the joint is given
        inverse_scale = placed.values["inverseScale"]
        found["scale"] = [a * b for a, b in zip(scale, inverse_scale)]
        return found
    found["shear"] = shear
    values = placed.values
    if not any(any(values[name]) for name in _PIVOTS):
        return found
    sizing = multiply(scaling(*scale), shearing(*shear))
    pivot = values["scalePivot"]
    rotate_pivot = list(values["rotatePivot"])
    if not given:
        before = multiply(scaling(*values["scale"]), shearing(*values["shear"]))
        # The point of the node the rotate pivot is at
        held = []
        for at, moved, middle in zip(
            rotate_pivot, values["scalePivotTranslate"], pivot
        ):
            held.append(at - moved - middle)
        held = [a + b for a, b in zip(point(held, inverse(before)), pivot)]
        rotate_pivot = point(held, sizing)
    turned = multiply(rotation(values["rotateAxis"]), rotation(angles, placed.order))
    found["scalePivotTranslate"] = [a - b for a, b in zip(point(pivot, sizing), pivot)]
    found["rotatePivot"] = rotate_pivot
    found["rotatePivotTranslate"] = [
        a - b for a, b in zip(point(rotate_pivot, turned), rotate_pivot)
    ]
    return found


# How far from none the scale and shear between two parents may be for a
# joint to keep its place by itself
_RIGID = 1e-10


def joint_holder(
    placed: Placement, before: Matrix, target: Matrix | None
) -> dict[str, list[float]] | None:
    """The values of the transform Maya puts between a joint and its new
    parent, whose world matrix is `target`, to keep the joint in place.
    `before` is the matrix of what is above it now. None for another node,
    and for a joint that keeps its place by its translate and joint orient,
    when what is above it changes by no scale or shear."""
    if not placed.joint or not placed.inherits:
        return None
    placed.check_joint()
    if placed.offset != IDENTITY:
        raise NotImplementedError(f"parent of the joint {placed.node.name}, offset")
    change = multiply(before, inverse(target or IDENTITY))
    scale, shear, _ = decompose(change)
    if all(abs(number - 1) <= _RIGID for number in scale):
        if all(abs(number) <= _RIGID for number in shear):
            return None
    return split(change, 0)


def shape_holder(
    wiring: Wiring, holder: Node, target: Matrix | None
) -> dict[str, list[float]]:
    """The values of the transform Maya puts above a shape it moves from
    `holder` to a parent whose world matrix is `target`, to keep the shape
    in place."""
    world = world_matrix(wiring, holder, holder.path)
    return split(multiply(world, inverse(target or IDENTITY)), 0)


def _joint_values(placed: Placement, change: Matrix) -> dict[str, list[float]]:
    """The translate and joint orient that keep a joint in place when what
    is above it turns and moves by `change`."""
    orient = multiply(rotation(placed.values["jointOrient"]), turn_part(change))
    return {
        "translate": point(placed.values["translate"], change),
        "jointOrient": maya_angles(orient, 0),
    }


def kept_values(
    placed: Placement, before: Matrix, target: Matrix | None, grouped: bool = False
) -> dict[str, list[float]]:
    """The values that keep a node where it is in the world once it is under
    a node whose world matrix is `target`, the world for None, `before` the
    matrix of what is above it now. Maya leaves the locked ones as they are.
    `grouped` is for `group`, which gives a node that does not inherit the
    values of one that does, and so moves it."""
    node, wiring = placed.node, placed.wiring
    above = placed.offset
    if (placed.inherits or grouped) and target is not None:
        above = multiply(above, target)
    same_place = list(above) == list(before)
    if same_place and not (placed.joint and grouped):
        # What is above it is at the same place, the values stay
        return {}
    if placed.joint and not grouped:
        values = _joint_values(placed, multiply(before, inverse(above)))
    else:
        if grouped and not placed.inherits:
            # Not measured with pivots, a rotate axis or a joint
            _plain(placed, node)
        world = multiply(placed.matrix(), before)
        values = local_values(placed, multiply(world, inverse(above)))
    if same_place:
        # `group` sets the values of a joint again, which moves one whose
        # inverse scale is not 1
        values = changed_values(placed, values)
    found = {}
    for name, numbers in values.items():
        top = node.attr(name)
        if top.locked:
            continue
        for child in _children(name):
            if node.attr(child).locked:
                raise NotImplementedError(
                    f"parent of {node.path} with {name} partly locked"
                )
        found[name] = numbers
    check_driven(wiring, node, found)
    return found


def changed_values(
    placed: Placement, values: dict[str, list[float]]
) -> dict[str, list[float]]:
    """The values that are not those a node has."""
    found = {}
    for name, numbers in values.items():
        gaps = [abs(a - b) for a, b in zip(numbers, placed.values[name])]
        if max(gaps) >= 1e-9:
            found[name] = numbers
    return found


def check_driven(wiring: Wiring, node: Node, attributes: Iterable[str]) -> None:
    """Refuse to set placing values a constraint drives as a compound,
    which these commands set and `setAttr` does not."""
    name = wiring.names.name(node)
    for attribute in attributes:
        plug = node.attr(attribute)
        for driven, source in _drivers(wiring, plug):
            if driven._path == plug._path and holds(wiring, source):
                raise NotImplementedError(f"{name}.{attribute}, which is constrained")


def write(
    wiring: Wiring,
    node: Node,
    values: dict[str, list[float]],
    only: set[str] | None = None,
) -> None:
    """Set placing values given in centimetres and radians, as `setAttr`
    does, but the locked or connected numbers, which Maya leaves as they are,
    and values that change none of their numbers. `only` are the numbers to
    set, all of them when None."""
    check_driven(wiring, node, values)
    names = wiring.names
    units = names.scene.units
    name = names.name(node)
    for attribute, numbers in values.items():
        kind = _KINDS.get(attribute)
        size = units.size(kind)
        shown = [scene_value(number, kind, size) for number in numbers]
        locked = node.attr(attribute).locked
        free = []
        changed = []
        for child, number in zip(_children(attribute), shown):
            plug = node.attr(child)
            if locked or plug.locked or (only is not None and child not in only):
                continue
            if not all(holds(wiring, source) for _, source in _drivers(wiring, plug)):
                continue
            free.append(child)
            if number != resolved(wiring, plug):
                changed.append((child, number))
        if changed and len(free) == 3:
            set_attr(wiring, (f"{name}.{attribute}", *shown), {})
            continue
        for child, number in changed:
            set_attr(wiring, (f"{name}.{child}", number), {})


# The attributes the flags of `xform` set
_XFORM_SETS = {
    "translation": "translate",
    "rotation": "rotate",
    "scale": "scale",
    "shear": "shear",
}

# The flags of an `xform` query that tell a space, and those that only edit
_QUERY_SPACES = (
    "query",
    "worldSpace",
    "objectSpace",
    "absolute",
    "relative",
    "worldSpaceDistance",
)
_NEVER_ASKED = ("centerPivots", "zeroTransformPivots", "preserve")

_XFORM_FLAGS = (
    "query",
    "worldSpaceDistance",
    "centerPivots",
    "zeroTransformPivots",
    "worldSpace",
    "objectSpace",
    "matrix",
    "translation",
    "rotation",
    "scale",
    "shear",
    "rotatePivot",
    "scalePivot",
    "rotateOrder",
    "boundingBox",
    "preserve",
    "absolute",
    "relative",
    "pivots",
    "zeroTransformPivots",
)


def _check_query(flags: dict[str, Any]) -> None:
    """Maya's errors and warnings for the flags of an `xform` query."""
    for flag in _NEVER_ASKED:
        if flag in flags:
            raise RuntimeError(
                f"'xform' command flag '-{flag}' cannot be used for queries."
            )
    asked = [flag for flag in flags if flag not in _QUERY_SPACES]
    if not asked:
        raise RuntimeError("No flag specified for query.")
    if len(asked) > 1:
        raise RuntimeError("Only one flag allowed on a query.")
    if asked == ["shear"] and flags.get("worldSpace"):
        log.warning("Cannot query shear in worldspace.  Defaulting to local space.")
    elif asked in (["scale"], ["shear"]) and not flags.get("worldSpace"):
        if not flags.get("relative"):
            log.warning("Cannot query absolute %s.  Defaulting to relative.", asked[0])


def xform(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("xform", flags, _XFORM_FLAGS)
    names = wiring.names
    units = names.scene.units
    length, angle = units.size("linear"), units.size("angle")
    (name,) = strings(args)
    node, path = names.one(name)
    placed = Placement(wiring, node)
    world = bool(flags.get("worldSpace"))
    if flags.get("query"):
        _check_query(flags)
        # Maya answers the same with `absolute` and `relative`
        return _query(wiring, placed, path, flags, world, length, angle)
    if "boundingBox" in flags:
        raise NotImplementedError("xform edit of boundingBox")
    relative = bool(flags.get("relative"))
    free = not node.attr("rotateOrder").locked
    if wiring.driver(node, "ro", "rotateOrder") is not None:
        free = False
    # Maya leaves a rotate order that is locked or connected
    asked = str(flags.get("rotateOrder", "xyz"))
    if asked not in ORDER_NAMES:
        raise RuntimeError(f"Invalid argument '{asked}' for flag '-rotateOrder'.")
    order = ORDER_NAMES.index(asked)
    # The order it has already changes nothing, angles past a turn stay
    if "rotateOrder" in flags and free and order != placed.order:
        if flags.get("preserve", True):
            # The node keeps its orientation
            turn = rotation(placed.values["rotate"], placed.order)
            write(wiring, node, {"rotate": maya_angles(turn, order)})
        set_attr(wiring, (f"{names.name(node)}.rotateOrder", order), {})
        placed = Placement(wiring, node)
    above = above_node(wiring, placed, path) if world else list(IDENTITY)
    placed = _edit_pivot("scalePivot", wiring, placed, path, flags)
    if "matrix" in flags:
        placed = _edit_pivot("rotatePivot", wiring, placed, path, flags)
        given = [float(number) for number in flags["matrix"]]
        if relative:
            # In world space too Maya starts from the matrix in the parent
            given = multiply(placed.matrix(), given)
        values = local_values(placed, multiply(given, inverse(above)), True)
        write(wiring, node, values)
        if flags.get("zeroTransformPivots"):
            _drop_pivots(wiring, node)
        return None
    if "scale" in flags:
        # Maya scales in the parent, in world space too
        given = [float(number) for number in flags["scale"]]
        if relative:
            given = [a * b for a, b in zip(placed.values["scale"], given)]
        write(wiring, node, {"scale": list(_sized(given))})
    # Maya leaves the shear of a joint, with no error
    if "shear" in flags and not placed.joint:
        given = [float(number) for number in flags["shear"]]
        if relative:
            # Maya multiplies the shear as it does the scale
            given = [a * b for a, b in zip(placed.values["shear"], given)]
        write(wiring, node, {"shear": given})
    if "scale" in flags or "shear" in flags:
        placed = Placement(wiring, node)
    placed = _edit_pivot("rotatePivot", wiring, placed, path, flags)
    if "rotation" in flags:
        given = [float(number) * angle for number in flags["rotation"]]
        angles = given
        if relative and world:
            # Turned about the axes of the world, in the node's rotate order
            over = _turning(placed, above)
            turn = rotation(placed.values["rotate"], placed.order)
            for then in (over, rotation(given, placed.order), inverse(over)):
                turn = multiply(turn, then)
            angles = maya_angles(turn, placed.order)
        elif relative and flags.get("objectSpace"):
            angles = _turned(wiring, placed, path, given, flags)
        elif relative:
            # As a relative `rotate`, the angles in the node's rotate order,
            # and of those that give the rotation the ones nearest the sum
            angles = _composed(list(placed.values["rotate"]), given, placed.order)
        elif world:
            turn = rotation(given, placed.order)
            turn = multiply(turn, inverse(_turning(placed, above)))
            angles = maya_angles(turn, placed.order)
        write(wiring, node, {"rotate": angles})
    if "translation" in flags:
        if "rotation" in flags:
            # The translation follows the axes the node now has
            placed = Placement(wiring, node)
        translate = _translated(wiring, placed, path, above, flags)
        write(wiring, node, {"translate": translate})
    if flags.get("zeroTransformPivots"):
        _drop_pivots(wiring, node)
    return None


def _translated(
    wiring: Wiring, placed: Placement, path: str, above: Matrix, flags: dict[str, Any]
) -> list[float]:
    """The translate `xform -translation` gives a node."""
    world = bool(flags.get("worldSpace"))
    given = [float(number) for number in flags["translation"]]
    if flags.get("worldSpaceDistance") and not world:
        over = above_node(wiring, placed, path)
        if flags.get("objectSpace"):
            over = multiply(placed.matrix(), over)
        given = [float(number) for number in _unsized(given, over)]
    length = wiring.names.scene.units.size("linear")
    given = [number * length for number in given]
    current = placed.values["translate"]
    if flags.get("relative"):
        if world:
            given = _direction(given, inverse(above))
        elif flags.get("objectSpace"):
            given = _direction(given, placed.matrix())
        return [a + b for a, b in zip(current, given)]
    if flags.get("objectSpace") and not world:
        # What the matrix moves by along the node's axes, the pivots kept
        axes = placed.matrix()
        moved, axes[12:15] = axes[12:15], [0.0, 0.0, 0.0]
        pivots = [a - b for a, b in zip(moved, current)]
        return [a - b for a, b in zip(point(given, axes), pivots)]
    return list(point(given, inverse(above)))


def _direction(values: Sequence[float], matrix: Sequence[float]) -> list[float]:
    """A direction through the upper rows of a matrix, its translation left out."""
    x, y, z = values
    return [x * matrix[c] + y * matrix[4 + c] + z * matrix[8 + c] for c in range(3)]


def _drop_pivots(wiring: Wiring, node: Node) -> None:
    """Put the pivots at rest, the translation takes where the matrix puts
    the node. Maya leaves the pivots of a joint, which then moves."""
    placed = Placement(wiring, node)
    values = {"translate": placed.matrix()[12:15]}
    if not placed.joint:
        for attribute in _PIVOTS:
            values[attribute] = [0.0, 0.0, 0.0]
    write(wiring, node, values)


def _edit_pivot(
    attribute: str,
    wiring: Wiring,
    placed: Placement,
    path: str,
    flags: dict[str, Any],
) -> Placement:
    """`xform` edit of a pivot. The node keeps its place, the translation of
    the pivot makes up for the move, as in Maya. Gives where the node is
    then."""
    asked = flags.get(attribute, flags.get("pivots"))
    # Maya leaves the pivots of a joint, with no error
    if asked is None or flags.get("zeroTransformPivots") or placed.joint:
        return placed
    v = placed.values
    world = bool(flags.get("worldSpace"))
    length = wiring.names.scene.units.size("linear")
    given = [float(number) * length for number in asked]
    above = above_node(wiring, placed, path)
    turn = multiply(rotation(v["rotateAxis"]), rotation(v["rotate"], placed.order))
    sizing = multiply(scaling(*v["scale"]), shearing(*v["shear"]))
    turned = multiply(turn, above)
    rotates = attribute == "rotatePivot"
    old = list(v[attribute])
    if not world:
        given = _pivot_given(attribute, given, sizing, turned, flags)
    if flags.get("relative"):
        if world:
            whole = turned if rotates else multiply(sizing, turned)
            given = _direction(given, inverse(whole))
        new = [a + b for a, b in zip(old, given)]
    elif world and rotates:
        # Where the world pivot lands, `rotatePivot -worldSpace` gives it
        local = point(given, inverse(above))
        moved = zip(v["translate"], v["rotatePivotTranslate"], old)
        offset = [a - b - c - d for a, (b, c, d) in zip(local, moved)]
        new = [a + b for a, b in zip(old, _direction(offset, _transposed(turn)))]
    elif world:
        new = point(given, inverse(multiply(placed.matrix(), above)))
    elif rotates and flags.get("objectSpace"):
        # The scale is about the scale pivot
        scaled = _direction(v["scalePivot"], sizing)
        kept = zip(given, scaled, v["scalePivot"], v["scalePivotTranslate"])
        new = [a - b + c + d for a, b, c, d in kept]
    else:
        new = given
    shift = [a - b for a, b in zip(new, old)]
    # The rotation moves the rotate pivot, the scale and shear the scale pivot
    moved = zip(_direction(shift, turn if rotates else sizing), shift)
    translate = f"{attribute}Translate"
    makes_up = [a + b - c for a, (b, c) in zip(v[translate], moved)]
    write(wiring, placed.node, {attribute: new, translate: makes_up})
    return Placement(wiring, placed.node)


def _pivot_given(
    attribute: str,
    given: list[float],
    sizing: Matrix,
    turned: Matrix,
    flags: dict[str, Any],
) -> list[float]:
    """A pivot as the node holds it. The scale pivot is before the scale of
    the node, `sizing`, the rotate pivot after it, so one given in object space
    goes through it. `turned` is the rest up to the world."""
    owned = bool(flags.get("objectSpace"))
    if flags.get("worldSpaceDistance") and (owned or attribute == "rotatePivot"):
        given = _unsized(given, multiply(sizing, turned) if owned else turned)
    if owned and attribute == "rotatePivot":
        given = _direction(given, sizing)
    return given


# A length in the world Maya does not divide by
_NO_LENGTH = 1.0001e-11


def _unsized(vector: Sequence[float], above: Matrix) -> list[float]:
    """A vector measured in the world, as long as it is under `above`."""
    size = _world_size(vector, above)
    if math.sqrt(sum(number * number for number in vector)) * size <= _NO_LENGTH:
        return list(vector)
    return [number / size for number in vector]


def _world_size(vector: Sequence[float], above: Matrix) -> float:
    """How many times longer a vector is in the world than under `above`."""
    own = math.sqrt(sum(number * number for number in vector))
    there = _direction(list(vector), above)
    if own == 0:
        return 1.0
    return math.sqrt(sum(number * number for number in there)) / own


def _transposed(matrix: Sequence[float]) -> Matrix:
    found = []
    for row in range(4):
        for column in range(4):
            found.append(matrix[column * 4 + row])
    return found


def as_normal(vector: Sequence[float], matrix: Matrix) -> list[float]:
    """A direction square to something, through a matrix."""
    return point(vector, _transposed(inverse(matrix)))


def _query(
    wiring: Wiring,
    placed: Placement,
    path: str,
    flags: dict[str, Any],
    world: bool,
    length: float,
    angle: float,
) -> Any:
    v = placed.values
    above = above_node(wiring, placed, path) if world else list(IDENTITY)
    if flags.get("matrix"):
        return multiply(placed.matrix(), above) if world else placed.matrix()
    if flags.get("rotateOrder"):
        return ORDER_NAMES[placed.order]
    if flags.get("shear"):
        return list(v["shear"])
    if flags.get("translation"):
        found = v["translate"]
        if flags.get("worldSpaceDistance") and not world:
            over = above_node(wiring, placed, path)
            if flags.get("objectSpace"):
                axes = placed.matrix()
                over = multiply(axes, over)
                found = _direction(axes[12:15], inverse(axes))
            size = _world_size(found, over)
            return [scene_value(number * size, "linear", length) for number in found]
        if world:
            found = point(found, above)
        elif flags.get("objectSpace"):
            # What the node's matrix moves by, pivots included, along the
            # node's own axes, measured in Maya 2022 and 2025
            axes = placed.matrix()
            moved, axes[12:15] = axes[12:15], [0.0, 0.0, 0.0]
            found = point(moved, inverse(axes))
        return [scene_value(number, "linear", length) for number in found]
    if flags.get("rotatePivot"):
        found = [0.0, 0.0, 0.0] if placed.joint else list(v["rotatePivot"])
        if world:
            found = placed.pivot("rotatePivot", above)
        elif not placed.joint and (
            flags.get("objectSpace") or flags.get("worldSpaceDistance")
        ):
            over = multiply(placed.matrix(), above_node(wiring, placed, path))
            unsized = inverse(multiply(scaling(*v["scale"]), shearing(*v["shear"])))
            if flags.get("objectSpace"):
                kept = zip(found, v["scalePivot"], v["scalePivotTranslate"])
                found = _direction([a - b - c for a, b, c in kept], unsized)
                found = [a + b for a, b in zip(found, v["scalePivot"])]
            else:
                over = multiply(unsized, over)
            if flags.get("worldSpaceDistance"):
                size = _world_size(found, over)
                found = [number * size for number in found]
        return [scene_value(number, "linear", length) for number in found]
    if flags.get("scalePivot") or flags.get("pivots"):
        found = list(v["scalePivot"])
        if world:
            found = placed.pivot("scalePivot", above)
        elif flags.get("worldSpaceDistance") and flags.get("objectSpace"):
            over = multiply(placed.matrix(), above_node(wiring, placed, path))
            size = _world_size(found, over)
            found = [number * size for number in found]
        found = [scene_value(number, "linear", length) for number in found]
        if flags.get("pivots"):
            # The scale pivot then the rotate pivot, measured in Maya 2025
            asked = dict(flags, rotatePivot=True, pivots=False, scalePivot=False)
            rotate_pivot = _query(wiring, placed, path, asked, world, length, angle)
            return found + rotate_pivot
        return found
    if flags.get("rotation"):
        found = v["rotate"]
        if world:
            found = _world_angles(placed, above)
        return [scene_value(number, "angle", angle) for number in found]
    if flags.get("scale"):
        if world:
            return list(decompose(multiply(placed.matrix(), above))[0])
        return list(v["scale"])
    if flags.get("boundingBox"):
        raise NotImplementedError("xform boundingBox, which needs the points of shapes")
    raise NotImplementedError("xform query with none of its handled flags")


# Twice the area under which a face looks nowhere
_NO_AREA = 1e-10


def face_vector(places: Sequence[Sequence[float]]) -> list[float]:
    """A vector along the normal of a loop, twice as long as its area, of no
    length for a loop of no area."""
    total = [0.0, 0.0, 0.0]
    for index, place in enumerate(places):
        turn = cross(list(places[index - 1]), list(place))
        total = [a + b for a, b in zip(total, turn)]
    return total if dot(total, total) >= _NO_AREA**2 else [0.0, 0.0, 0.0]


PIVOT_NAMES = {
    "rp": "rotatePivot",
    "sp": "scalePivot",
    "rotatePivot": "rotatePivot",
    "scalePivot": "scalePivot",
}


def pivot_named(names: Names, word: str) -> tuple[Node, str, str] | None:
    """The transform a word names a pivot of (`box.rotatePivot`), its path
    and the pivot."""
    name, _, rest = word.partition(".")
    pivot = PIVOT_NAMES.get(rest)
    if pivot is None:
        return None
    node, path = names.one(name)
    if not node.is_transform:
        return None
    if node.type == "joint":
        raise NotImplementedError(f"the pivot {word} of a joint")
    return node, path, pivot


def pivot_place(
    wiring: Wiring, node: Node, path: str, pivot: str, world: bool
) -> list[float]:
    """Where a pivot is, in the world or in the node's own space, in
    centimetres."""
    placed = Placement(wiring, node)
    above = above_node(wiring, placed, path)
    found = placed.pivot(pivot, above)
    if world:
        return found
    return point(found, inverse(multiply(placed.matrix(), above)))


def move_pivots(
    wiring: Wiring,
    numbers: list[float],
    pivots: list[tuple[Node, str, str]],
    flags: dict[str, Any],
) -> None:
    """`move` of pivots given by name, which leaves the nodes in place."""
    known = ("relative", "absolute", "objectSpace", "worldSpace")
    if set(flags) - set(known) - {"moveX", "moveY", "moveZ"}:
        raise NotImplementedError(f"move of a pivot with {sorted(flags)}")
    length = wiring.names.scene.units.size("linear")
    axes = _axes(flags)
    own = bool(flags.get("objectSpace"))
    for node, _, pivot in pivots:
        check_driven(wiring, node, (pivot, f"{pivot}Translate"))
    for node, path, pivot in pivots:
        place = pivot_place(wiring, node, path, pivot, not own)
        for axis in axes:
            number = numbers[axis]
            start = place[axis] if flags.get("relative") else 0.0
            place[axis] = start + number * length
        if own:
            place = point(place, world_matrix(wiring, node, path))
        there = [number / length for number in place]
        xform(wiring, (path,), {"worldSpace": True, pivot: there})


def transforms_of(wiring: Wiring, words: list[str]) -> list[str]:
    """The transforms among the names, which `xform` takes alone."""
    found = []
    for word in words:
        if "." not in word and wiring.names.one(word)[0].is_transform:
            found.append(word)
    return found


def check_xform(wiring: Wiring, words: list[str], flags: dict[str, Any]) -> None:
    """Refuse the nodes `xform` cannot edit before one changes."""
    attributes = [name for flag, name in _XFORM_SETS.items() if flag in flags]
    for word in words:
        node, _ = wiring.names.one(word)
        if "matrix" in flags:
            check_driven(wiring, node, split(IDENTITY, 0))
        check_driven(wiring, node, attributes)


def moved_nodes(wiring: Wiring, words: list[str]) -> list[tuple[Node, str]]:
    """The transforms the names stand for, that of a shape for the shape. A
    transform named with its shape comes twice and moves twice, as in Maya.
    Maya moves nothing and raises nothing for any other node."""
    found = []
    for word in words:
        if "." in word:
            # A plug, points are moved apart
            continue
        node, path = wiring.names.one(word)
        if node.is_transform:
            found.append((node, path))
        elif node._is_shape and node.parent is not None:
            found.append((node.parent, parent_path(path)))
    return found


_MOVE_FLAGS = (
    "relative",
    "absolute",
    "objectSpace",
    "worldSpace",
    "moveX",
    "moveY",
    "moveZ",
    "worldSpaceDistance",
    "rotatePivotRelative",
    "preserveChildPosition",
)


def _children_kept(
    wiring: Wiring, node: Node, flags: dict[str, Any]
) -> list[tuple[Node, Matrix]]:
    """The transforms under a node with their world matrices, which
    `preserveChildPosition` keeps."""
    if not flags.get("preserveChildPosition"):
        return []
    found = []
    for child in node.children:
        if child.is_transform:
            found.append((child, world_matrix(wiring, child, child.path)))
    return found


def _put_back(wiring: Wiring, kept: list[tuple[Node, Matrix]]) -> None:
    """Set the values that bring children back where they were."""
    for child, world in kept:
        placed = Placement(wiring, child)
        _plain(placed, child)
        local = multiply(world, inverse(above_node(wiring, placed, child.path)))
        write(wiring, child, split(local, placed.order))


def _movable(
    wiring: Wiring, words: list[str], attribute: str, flags: dict[str, Any]
) -> list[tuple[Node, str]]:
    """The nodes a command changes, refused before one changes when one of
    them or a child to put back cannot be set."""
    nodes = moved_nodes(wiring, words)
    for node, _ in nodes:
        check_driven(wiring, node, (attribute,))
        for child, world in _children_kept(wiring, node, flags):
            _plain(Placement(wiring, child), child)
            check_driven(wiring, child, split(world, 0))
    return nodes


def _axes(flags: dict[str, Any]) -> list[int]:
    """The axes `move` takes its numbers for."""
    axes = [
        axis for axis, flag in enumerate(("moveX", "moveY", "moveZ")) if flags.get(flag)
    ]
    if not axes:
        axes = [0, 1, 2]
    return axes


def move(
    wiring: Wiring, numbers: list[float], words: list[str], flags: dict[str, Any]
) -> None:
    check_flags("move", flags, _MOVE_FLAGS)
    length = wiring.names.scene.units.size("linear")
    given = {axis: numbers[axis] * length for axis in _axes(flags)}
    for node, path in _movable(wiring, words, "translate", flags):
        placed = Placement(wiring, node)
        kept = _children_kept(wiring, node, flags)
        above = above_node(wiring, placed, path)
        if flags.get("objectSpace"):
            moved = _moved_along(placed, above, given, flags)
        else:
            moved = _moved_in_world(placed, above, given, flags)
        write(wiring, node, {"translate": moved})
        _put_back(wiring, kept)


def _moved_along(
    placed: Placement, above: Matrix, given: dict[int, float], flags: dict[str, Any]
) -> list[float]:
    """The translate of a node moved along its own axes, by the distances
    `given` along some, or to a place along the three."""
    distances = [given.get(axis, 0.0) for axis in range(3)]
    current = placed.values["translate"]
    own = turn_part(placed.matrix())
    relative = bool(flags.get("relative"))
    if not relative and len(given) < 3:
        raise NotImplementedError("move of some axes in object space")
    # Its scale included, unless the distances are measured in the world
    step = _direction(distances, own)
    if flags.get("worldSpaceDistance"):
        world = multiply(own, turn_part(above))
        step = [0.0, 0.0, 0.0]
        for axis in range(3):
            row = world[axis * 4 : axis * 4 + 3]
            size = math.sqrt(row[0] ** 2 + row[1] ** 2 + row[2] ** 2)
            if abs(distances[axis]) * size <= _NO_LENGTH:
                size = 1.0
            for column in range(3):
                step[column] += distances[axis] * row[column] / size
        step = _direction(step, inverse(turn_part(above)))
    if not relative:
        pivots = [a - b for a, b in zip(placed.matrix()[12:15], current)]
        return [a - b for a, b in zip(step, pivots)]
    return [a + b for a, b in zip(current, step)]


def _moved_in_world(
    placed: Placement, above: Matrix, given: dict[int, float], flags: dict[str, Any]
) -> list[float]:
    """The translate of a node moved by the distances `given` along the
    world's axes, or to a place along them."""
    v = placed.values
    offset = [0.0, 0.0, 0.0]
    if flags.get("rotatePivotRelative"):
        if placed.joint and any(any(v[name]) for name in _PIVOTS):
            raise NotImplementedError(
                f"move of the pivot of the joint {placed.node.name}"
            )
        # The rotate pivot goes to the point
        offset = [a + b for a, b in zip(v["rotatePivot"], v["rotatePivotTranslate"])]
    target = point([a + b for a, b in zip(v["translate"], offset)], above)
    for axis, number in given.items():
        target[axis] = target[axis] + number if flags.get("relative") else number
    return [a - b for a, b in zip(point(target, inverse(above)), offset)]


def turn_part(matrix: Sequence[float]) -> Matrix:
    """The upper rows of a matrix, its translation left out."""
    found = list(matrix)
    found[12:15] = [0.0, 0.0, 0.0]
    return found


_TURN_FLAGS = {
    # `rotateXYZ` says the three angles are given, as they are with no flag
    "rotate": ("rotateX", "rotateY", "rotateZ", "forceOrderXYZ", "rotateXYZ"),
    "scale": ("scaleX", "scaleY", "scaleZ"),
}


def _turned(
    wiring: Wiring,
    placed: Placement,
    path: str,
    given: list[float],
    flags: dict[str, Any],
) -> list[float]:
    """The rotate `rotate` gives a node, the angles given in its rotate
    order, or in xyz order with `forceOrderXYZ`."""
    world = bool(flags.get("worldSpace"))
    current = list(placed.values["rotate"])
    order = 0 if flags.get("forceOrderXYZ") else placed.order
    if not flags.get("relative"):
        if not world:
            return _reordered(given, order, placed.order)
        above = above_node(wiring, placed, path)
        turn = multiply(rotation(given, order), inverse(_turning(placed, above)))
        return maya_angles(turn, placed.order)
    own = rotation(current, placed.order)
    if flags.get("objectSpace") and not world:
        # About the node's own axes, worked out in the order given
        near = _reordered(current, placed.order, order)
        near = [a + b for a, b in zip(given, near)]
        turn = multiply(rotation(given, order), own)
        return _reordered(nearest_angles(turn, near, order), order, placed.order)
    if world:
        # About the axes of the world, the angles read from the turn as what
        # is above the node gives it
        given = _world_turn(wiring, placed, path, given, order)
    # About the axes of the parent. Of the angles that give the rotation,
    # those nearest the sum
    near = _reordered(given, order, placed.order)
    near = [a + b for a, b in zip(current, near)]
    turn = multiply(own, rotation(given, order))
    return nearest_angles(turn, near, placed.order)


def turn_or_scale(
    command: str,
    wiring: Wiring,
    numbers: list[float],
    words: list[str],
    flags: dict[str, Any],
) -> None:
    """`rotate` or `scale`, the `command`. Absolute values are the node's
    own, whatever its parents, measured in Maya 2022 and 2025."""
    handled = (
        "relative",
        "absolute",
        "objectSpace",
        "worldSpace",
        "preserveChildPosition",
        "pivot",
    )
    check_flags(command, flags, (*handled, *_TURN_FLAGS[command]))
    axes = [axis for axis, letter in enumerate("XYZ") if flags.get(command + letter)]
    relative = bool(flags.get("relative"))
    if command == "scale" and flags.get("preserveChildPosition") and 0 in numbers:
        raise NotImplementedError("scale by 0 with preserveChildPosition")
    factor = wiring.names.scene.units.size("angle") if command == "rotate" else 1.0
    length = wiring.names.scene.units.size("linear")
    for node, path in _movable(wiring, words, command, flags):
        placed = Placement(wiring, node)
        kept = _children_kept(wiring, node, flags)
        pinned = None
        if flags.get("pivot") is not None and not placed.joint:
            # The point stays where it is, the pivot translations make up for
            # it. A joint turns or scales in place
            above = above_node(wiring, placed, path)
            given_point = [float(number) * length for number in flags["pivot"]]
            pinned = point(given_point, inverse(above))
            pinned = (pinned, point(pinned, inverse(placed.matrix())))
        given = [number * factor for number in numbers]
        if axes and not relative:
            given = _some_axes(wiring, placed, path, command, axes, given, flags)
        if command == "rotate":
            given = _turned(wiring, placed, path, given, flags)
        elif relative:
            given = [a * b for a, b in zip(placed.values["scale"], given)]
        if command == "scale":
            given = list(_sized(given))
        write(wiring, node, {command: given})
        if pinned is not None:
            _pin(wiring, node, command, *pinned)
        _put_back(wiring, kept)


def _some_axes(
    wiring: Wiring,
    placed: Placement,
    path: str,
    command: str,
    axes: list[int],
    given: list[float],
    flags: dict[str, Any],
) -> list[float]:
    """The three values `rotate` or `scale` sets, those of the axes named
    given and the others as they are, in the space and order asked."""
    found = list(placed.values[command])
    if command == "rotate" and flags.get("worldSpace"):
        if flags.get("forceOrderXYZ") and placed.order:
            raise NotImplementedError("rotate of some axes of the world, in xyz order")
        found = _world_angles(placed, above_node(wiring, placed, path))
    for axis in axes:
        found[axis] = given[axis]
    return found


def _world_angles(placed: Placement, above: Matrix) -> list[float]:
    """The angles of a node in the world, its own rotation then what turns
    it, not the rotation left once the world matrix loses its scale and
    shear."""
    turn = maya_angles(_turning(placed, above), placed.order)
    return list(_composed(list(placed.values["rotate"]), turn, placed.order))


def _pin(
    wiring: Wiring, node: Node, command: str, target: list[float], local: list[float]
) -> None:
    """Bring the point `local` of a node back to `target` in its parent, through
    the rotate pivot translation after a rotation, the scale pivot
    translation after a scale."""
    placed = Placement(wiring, node)
    matrix = placed.matrix()
    landed = point(local, matrix)
    delta = [a - b for a, b in zip(target, landed)]
    v = placed.values
    if command == "rotate":
        values = {
            "rotatePivotTranslate": [
                a + b for a, b in zip(v["rotatePivotTranslate"], delta)
            ]
        }
    else:
        turn = multiply(rotation(v["rotateAxis"]), rotation(v["rotate"], placed.order))
        step = _direction(delta, inverse(turn))
        values = {
            "scalePivotTranslate": [
                a + b for a, b in zip(v["scalePivotTranslate"], step)
            ]
        }
    write(wiring, node, values)
