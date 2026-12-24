"""Where transforms put what is under them, their matrices in their parent
and in the world, as Maya computes them for `getAttr`, `xform` and the
commands that move nodes.

Matrices are 16 numbers by rows, for points as rows, `p' = p M`, in
centimetres, as Maya gives them.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, List, Sequence, Tuple

from ..binary import scene_chunks as sc
from ..dag_paths import parent_path
from ..resolvers.file_attributes import type_chain
from ..units import scene_value
from .attributes import _drivers, _internal, _resolved
from .edits import set_attr
from .flags import check_flags, numbers_and_names, strings
from .nodes import is_a

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring

Matrix = List[float]
Quaternion = Tuple[float, float, float, float]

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


def decompose(matrix: Sequence[float]) -> tuple[list[float], list[float], Matrix]:
    """The scale, the shear and the rotation of the upper rows of a matrix,
    as Maya splits them, scale then shear then rotation."""
    rows = [list(matrix[row * 4 : row * 4 + 3]) for row in range(3)]

    def dot(a: list[float], b: list[float]) -> float:
        return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]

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
    third = [value / sz for value in third]
    determinant = (
        first[0] * (second[1] * third[2] - second[2] * third[1])
        - first[1] * (second[0] * third[2] - second[2] * third[0])
        + first[2] * (second[0] * third[1] - second[1] * third[0])
    )
    if determinant < 0:
        raise NotImplementedError("a matrix that mirrors")
    turn = list(IDENTITY)
    turn[0:3], turn[4:7], turn[8:11] = first, second, third
    return [sx, sy, sz], [along / sy, xz / sz, yz / sz], turn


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


def _matrix(wiring: Wiring, node: Node, name: str) -> Matrix:
    """The matrix of a plug, the identity for a plug that holds none."""
    value = _resolved(wiring, node.attr(name), frozenset())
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
            self.values[name] = self._three(name)
        self.order = int(_resolved(wiring, node.attr("rotateOrder"), frozenset()))
        # What undoes the scale of a joint's parent
        self.unscale = [1.0, 1.0, 1.0]
        if self.joint:
            self.values["jointOrient"] = self._three("jointOrient")
            compensates = _resolved(
                wiring, node.attr("segmentScaleCompensate"), frozenset()
            )
            inverse_scale = (
                self._three("inverseScale") if compensates else (1.0, 1.0, 1.0)
            )
            self.values["inverseScale"] = inverse_scale
            self.unscale = [1.0 / value for value in inverse_scale]
            for name in ("shear", *_PIVOTS):
                if any(self.values[name]):
                    raise NotImplementedError(
                        f"the matrix of the joint {node.name} with {name}"
                    )
        self.inherits = bool(
            _resolved(wiring, node.attr("inheritsTransform"), frozenset())
        )
        self.offset = list(IDENTITY)
        if "opm" in node._specs():
            self.offset = _matrix(wiring, node, "offsetParentMatrix")

    def _three(self, name: str) -> tuple[float, float, float]:
        found = []
        for child in _children(name):
            found.append(_internal(self.wiring, self.node.attr(child), frozenset()))
        return found[0], found[1], found[2]

    def matrix(self) -> Matrix:
        """The node's own matrix, its `matrix` attribute, without the
        offset parent matrix."""
        v = self.values
        if self.joint:
            return product(
                scaling(*v["scale"]),
                rotation(v["rotateAxis"]),
                rotation(v["rotate"], self.order),
                rotation(v["jointOrient"]),
                scaling(*self.unscale),
                translation(*v["translate"]),
            )
        rp, sp = v["rotatePivot"], v["scalePivot"]
        return product(
            translation(-sp[0], -sp[1], -sp[2]),
            scaling(*v["scale"]),
            shearing(*v["shear"]),
            translation(*sp),
            translation(*v["scalePivotTranslate"]),
            translation(-rp[0], -rp[1], -rp[2]),
            rotation(v["rotateAxis"]),
            rotation(v["rotate"], self.order),
            translation(*rp),
            translation(*v["rotatePivotTranslate"]),
            translation(*v["translate"]),
        )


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
        placed = Placement(wiring, current[0])
        found = multiply(found, multiply(placed.matrix(), placed.offset))
        if not placed.inherits:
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
        found = Placement(wiring, node).matrix()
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
            placed = Placement(wiring, node)
            # The parent matrix holds the offset parent matrix
            found = multiply(placed.matrix(), _above(wiring, placed, path))
    return inverse(found) if short in _INVERSES else found


def _parent_side(wiring: Wiring, node: Node, path: str) -> Matrix:
    """The parent matrix of a transform, its offset parent matrix and its
    parent's world matrix, unless it inherits no transform."""
    offset = list(IDENTITY)
    if "opm" in node._specs():
        offset = _matrix(wiring, node, "offsetParentMatrix")
    if not _resolved(wiring, node.attr("inheritsTransform"), frozenset()):
        return offset
    return multiply(offset, parent_matrix(wiring, path))


def _above(wiring: Wiring, placed: Placement, path: str) -> Matrix:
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


def _angle_sets(m: Matrix, order: int) -> tuple[list[float], list[float] | None]:
    """The two sets of angles in a rotate order that give a rotation, the
    second None where the first and last axes line up."""
    first: list[float]
    if order == 0:
        reach = m[0] * m[0] + m[1] * m[1]
        side = math.sqrt(reach)
        if reach <= 1e-10:
            return [math.atan2(-m[9], m[5]), math.atan2(-m[2], side), 0.0], None
        first = [
            math.atan2(m[6], m[10]),
            math.atan2(-m[2], side),
            math.atan2(m[1], m[0]),
        ]
        return first, [_beyond(first[0]), _across(first[1]), _beyond(first[2])]
    if order == 1:
        reach = m[5] * m[5] + m[6] * m[6]
        side = math.sqrt(reach)
        if reach <= 1e-10:
            return [0.0, math.atan2(-m[2], m[10]), math.atan2(-m[4], side)], None
        first = [
            math.atan2(m[6], m[5]),
            math.atan2(m[8], m[0]),
            math.atan2(-m[4], side),
        ]
        return first, [_beyond(first[0]), _beyond(first[1]), _across(first[2])]
    if order == 2:
        reach = m[10] * m[10] + m[8] * m[8]
        side = math.sqrt(reach)
        if reach <= 1e-10:
            return [math.atan2(-m[9], side), 0.0, math.atan2(-m[4], m[0])], None
        first = [
            math.atan2(-m[9], side),
            math.atan2(m[8], m[10]),
            math.atan2(m[1], m[5]),
        ]
        return first, [_across(first[0]), _beyond(first[1]), _beyond(first[2])]
    if order == 3:
        reach = m[0] * m[0] + m[2] * m[2]
        side = math.sqrt(reach)
        if reach <= 1e-10:
            return [math.atan2(m[6], m[10]), 0.0, math.atan2(m[1], side)], None
        first = [
            math.atan2(-m[9], m[5]),
            math.atan2(-m[2], m[0]),
            math.atan2(m[1], side),
        ]
        return first, [_beyond(first[0]), _beyond(first[1]), _across(first[2])]
    if order == 4:
        reach = m[5] * m[5] + m[4] * m[4]
        side = math.sqrt(reach)
        if reach <= 1e-10:
            return [math.atan2(m[6], side), math.atan2(m[8], m[0]), 0.0], None
        first = [
            math.atan2(m[6], side),
            math.atan2(-m[2], m[10]),
            math.atan2(-m[4], m[5]),
        ]
        return first, [_across(first[0]), _beyond(first[1]), _beyond(first[2])]
    reach = m[9] * m[9] + m[10] * m[10]
    side = math.sqrt(reach)
    if reach <= 1e-10:
        return [0.0, math.atan2(m[8], side), math.atan2(m[1], m[5])], None
    first = [math.atan2(-m[9], m[10]), math.atan2(m[8], side), math.atan2(-m[4], m[0])]
    return first, [_beyond(first[0]), _across(first[1]), _beyond(first[2])]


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
    first, other = _angle_sets(turn, order)

    def moved(angles: list[float]) -> list[float]:
        found = []
        for angle, aim in zip(angles, near):
            whole = math.floor((aim - angle + math.pi) / (2 * math.pi))
            found.append(whole * 2 * math.pi + angle)
        return found

    first = moved(first)
    if other is None:
        return first
    other = moved(other)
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


def kept_values(
    wiring: Wiring, node: Node, target: Matrix | None
) -> dict[str, list[float]]:
    """The values that keep a node where it is in the world once it is under
    a node whose world matrix is `target`, the world for None. Maya leaves
    the locked ones as they are."""
    placed = Placement(wiring, node)
    _plain(placed, node)
    world = multiply(placed.matrix(), _above(wiring, placed, node.path))
    above = placed.offset
    if placed.inherits and target is not None:
        above = multiply(above, target)
    found = {}
    for name, numbers in split(multiply(world, inverse(above)), placed.order).items():
        top = node.attr(name)
        if _drivers(wiring, top):
            raise NotImplementedError(
                f"parent of {node.path} that keeps its place, with {name} connected"
            )
        if top.locked:
            continue
        for child in _children(name):
            if node.attr(child).locked:
                raise NotImplementedError(
                    f"parent of {node.path} with {name} partly locked"
                )
        found[name] = numbers
    return found


def write(wiring: Wiring, node: Node, values: dict[str, list[float]]) -> None:
    """Set placing values given in centimetres and radians, as `setAttr`
    does, but the locked or connected numbers, which Maya leaves as they are."""
    names = wiring.names
    units = names.scene.units
    name = names.name(node)
    for attribute in values:
        for child in _children(attribute):
            for _, source in _drivers(wiring, node.attr(child)):
                if is_a(source.node, "animCurve"):
                    # Maya keeps the value until it reads the curve again
                    raise NotImplementedError(f"{name}.{child}, which is animated")
                if is_a(source.node, "constraint"):
                    # Maya keeps the value until the constraint computes again
                    raise NotImplementedError(f"{name}.{child}, which is constrained")
    for attribute, numbers in values.items():
        kind = _KINDS.get(attribute)
        size = units.size(kind)
        shown = [scene_value(number, kind, size) for number in numbers]
        locked = node.attr(attribute).locked
        free = []
        for child, number in zip(_children(attribute), shown):
            plug = node.attr(child)
            if not (locked or plug.locked or _drivers(wiring, plug)):
                free.append((child, number))
        if len(free) == 3:
            set_attr(wiring, (f"{name}.{attribute}", *shown), {})
            continue
        for child, number in free:
            set_attr(wiring, (f"{name}.{child}", number), {})


_XFORM_FLAGS = (
    "query",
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


def xform(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("xform", flags, _XFORM_FLAGS)
    names = wiring.names
    units = names.scene.units
    length, angle = units.size("linear"), units.size("angle")
    (name,) = strings(args)
    if "*" in name or "?" in name:
        raise NotImplementedError(f"xform of the pattern {name}")
    node, path = names.one(name)
    if flags.get("query") and not node.is_transform:
        if "objectSet" in type_chain(node.type, node.scene.version):
            # Maya takes the members of a set
            raise NotImplementedError(f"xform query of the set {name}")
        raise RuntimeError("No valid objects supplied to 'xform' command.")
    placed = Placement(wiring, node)
    world = bool(flags.get("worldSpace"))
    if flags.get("query"):
        # Maya answers the same with `absolute` and `relative`
        return _query(wiring, placed, path, flags, world, length, angle)
    if "boundingBox" in flags:
        raise NotImplementedError("xform edit of boundingBox")
    relative = bool(flags.get("relative"))
    if relative and world and set(flags) & {"rotation", "scale", "shear", "matrix"}:
        raise NotImplementedError("xform relative edit in world space")
    _edit_pivots(wiring, placed, path, flags, world, relative)
    placed = Placement(wiring, node)
    free = not node.attr("rotateOrder").locked
    if wiring.driver(node, "ro", "rotateOrder") is not None:
        free = False
    # Maya leaves a rotate order that is locked or connected
    order = ORDER_NAMES.index(str(flags.get("rotateOrder", "xyz")))
    # The order it has already changes nothing, angles past a turn stay
    if "rotateOrder" in flags and free and order != placed.order:
        # The node keeps its orientation, with `preserve` or not
        turn = rotation(placed.values["rotate"], placed.order)
        write(wiring, node, {"rotate": maya_angles(turn, order)})
        set_attr(wiring, (f"{names.name(node)}.rotateOrder", order), {})
        placed = Placement(wiring, node)
    above = _above(wiring, placed, path) if world else list(IDENTITY)
    if "matrix" in flags:
        _plain(placed, node)
        given = [float(number) for number in flags["matrix"]]
        write(wiring, node, split(multiply(given, inverse(above)), placed.order))
        return None
    if "translation" in flags and relative:
        given = [float(number) * length for number in flags["translation"]]
        if world:
            given = _direction(given, inverse(above))
        current = placed.values["translate"]
        write(wiring, node, {"translate": [a + b for a, b in zip(current, given)]})
    elif "translation" in flags:
        given = [float(number) * length for number in flags["translation"]]
        if flags.get("objectSpace") and not world:
            # What the matrix moves by along the node's axes, the pivots kept
            axes = placed.matrix()
            moved, axes[12:15] = axes[12:15], [0.0, 0.0, 0.0]
            shifted = point(given, axes)
            pivots = [a - b for a, b in zip(moved, placed.values["translate"])]
            write(wiring, node, {"translate": [a - b for a, b in zip(shifted, pivots)]})
        else:
            write(wiring, node, {"translate": point(given, inverse(above))})
    if "rotation" in flags:
        given = [float(number) * angle for number in flags["rotation"]]
        angles = given
        if relative:
            # As a relative `rotate`, the angles in the node's rotate order,
            # and of those that give the rotation the ones nearest the sum
            angles = _composed(list(placed.values["rotate"]), given, placed.order)
        elif world:
            turn = rotation(given, placed.order)
            turn = multiply(turn, inverse(_turning(placed, above)))
            angles = maya_angles(turn, placed.order)
        write(wiring, node, {"rotate": angles})
    if "scale" in flags:
        if world:
            raise NotImplementedError("xform edit of the scale in world space")
        given = [float(number) for number in flags["scale"]]
        if relative:
            given = [a * b for a, b in zip(placed.values["scale"], given)]
        write(wiring, node, {"scale": given})
    if "shear" in flags:
        given = [float(number) for number in flags["shear"]]
        if relative:
            # Maya multiplies the shear as it does the scale
            given = [a * b for a, b in zip(placed.values["shear"], given)]
        write(wiring, node, {"shear": given})
    return None


def _direction(values: Sequence[float], matrix: Sequence[float]) -> list[float]:
    """A direction through the upper rows of a matrix, its translation left out."""
    x, y, z = values
    return [x * matrix[c] + y * matrix[4 + c] + z * matrix[8 + c] for c in range(3)]


def _edit_pivots(
    wiring: Wiring,
    placed: Placement,
    path: str,
    flags: dict[str, Any],
    world: bool,
    relative: bool,
) -> None:
    """`xform` edits of the pivots. A node keeps its place, the pivot
    translations or the translation make up for the move, as in Maya."""
    node = placed.node
    v = placed.values
    length = wiring.names.scene.units.size("linear")
    wanted = {}
    for flag in ("pivots", "rotatePivot", "scalePivot"):
        if flag in flags:
            given = [float(number) * length for number in flags[flag]]
            for attribute in ("rotatePivot", "scalePivot"):
                if flag in ("pivots", attribute):
                    wanted[attribute] = given
    if flags.get("zeroTransformPivots"):
        if placed.joint:
            raise NotImplementedError(
                f"xform zeroTransformPivots of the joint {node.name}"
            )
        # The translation takes where the matrix puts the node
        moved = placed.matrix()[12:15]
        zero = [0.0, 0.0, 0.0]
        write(
            wiring,
            node,
            {
                "rotatePivot": zero,
                "scalePivot": zero,
                "rotatePivotTranslate": zero,
                "scalePivotTranslate": zero,
                "translate": moved,
            },
        )
        return
    if not wanted:
        return
    if placed.joint:
        raise NotImplementedError(f"xform edit of the pivots of the joint {node.name}")
    above = _above(wiring, placed, path)
    matrix = placed.matrix()
    turn = multiply(rotation(v["rotateAxis"]), rotation(v["rotate"], placed.order))
    sizing = multiply(scaling(*v["scale"]), shearing(*v["shear"]))
    values: dict[str, list[float]] = {}
    for attribute, given in wanted.items():
        old = list(v[attribute])
        if relative:
            new = [a + b for a, b in zip(old, given)]
        elif world and attribute == "rotatePivot":
            # Where the world pivot lands, `rotatePivot -worldSpace` gives it
            local = point(given, inverse(above))
            base = [
                a + b + c
                for a, b, c in zip(v["translate"], v["rotatePivotTranslate"], old)
            ]
            offset = [a - b for a, b in zip(local, base)]
            new = [a + b for a, b in zip(old, _direction(offset, _transposed(turn)))]
        elif world:
            new = point(given, inverse(multiply(matrix, above)))
        else:
            new = given
        shift = [a - b for a, b in zip(new, old)]
        # The rotation moves the rotate pivot, the scale and shear the scale pivot
        through = turn if attribute == "rotatePivot" else sizing
        moved = [a - b for a, b in zip(_direction(shift, through), shift)]
        values[attribute] = new
        translate = f"{attribute}Translate"
        values[translate] = [a + b for a, b in zip(v[translate], moved)]
    write(wiring, node, values)


def _transposed(matrix: Sequence[float]) -> Matrix:
    found = []
    for row in range(4):
        for column in range(4):
            found.append(matrix[column * 4 + row])
    return found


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
    above = _above(wiring, placed, path) if world else list(IDENTITY)
    if flags.get("matrix"):
        return multiply(placed.matrix(), above) if world else placed.matrix()
    if flags.get("rotateOrder"):
        return ORDER_NAMES[placed.order]
    if flags.get("shear"):
        return list(v["shear"])
    if flags.get("translation"):
        found = v["translate"]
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
        found = list(v["rotatePivot"])
        if world:
            moved = [
                a + b + c
                for a, b, c in zip(found, v["rotatePivotTranslate"], v["translate"])
            ]
            found = point(moved, above)
        return [scene_value(number, "linear", length) for number in found]
    if flags.get("scalePivot") or flags.get("pivots"):
        found = list(v["scalePivot"])
        if world:
            found = point(found, multiply(placed.matrix(), above))
        found = [scene_value(number, "linear", length) for number in found]
        if flags.get("pivots"):
            # The scale pivot then the rotate pivot, measured in Maya 2025
            rotate_pivot = _query(
                wiring, placed, path, {"rotatePivot": True}, world, length, angle
            )
            return found + rotate_pivot
        return found
    if flags.get("rotation"):
        found = v["rotate"]
        if world:
            # The node's own rotation then what turns it, not the rotation
            # left once the world matrix loses its scale and shear
            turn = maya_angles(_turning(placed, above), placed.order)
            found = _composed(list(found), turn, placed.order)
        return [scene_value(number, "angle", angle) for number in found]
    if flags.get("scale"):
        if world:
            return list(decompose(multiply(placed.matrix(), above))[0])
        return list(v["scale"])
    if flags.get("boundingBox"):
        raise NotImplementedError("xform boundingBox, which needs the points of shapes")
    raise NotImplementedError("xform query with none of its handled flags")


def _moved(wiring: Wiring, words: list[str]) -> list[tuple[Node, str]]:
    """The nodes named, each once. Maya moves nothing and raises nothing
    for no node."""
    found = []
    for word in words:
        if "." in word and wiring.names.pick(word.partition(".")[0]):
            raise NotImplementedError(f"{word}, points to move")
        for named in wiring.names.pick(word):
            if named not in found:
                found.append(named)
    return found


def _rest(placed: Placement, names: tuple[str, ...]) -> bool:
    return all(tuple(placed.values[name]) == PLACING[name] for name in names)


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
        local = multiply(world, inverse(_above(wiring, placed, child.path)))
        write(wiring, child, split(local, placed.order))


def move(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    check_flags("move", flags, _MOVE_FLAGS)
    length = wiring.names.scene.units.size("linear")
    numbers, words = numbers_and_names(args)
    axes = [
        axis for axis, flag in enumerate(("moveX", "moveY", "moveZ")) if flags.get(flag)
    ]
    if not axes:
        axes = [0, 1, 2]
    if len(numbers) != len(axes):
        raise NotImplementedError(
            f"move with {len(numbers)} numbers for {len(axes)} axes"
        )
    relative = bool(flags.get("relative"))
    for node, path in _moved(wiring, words):
        placed = Placement(wiring, node)
        kept = _children_kept(wiring, node, flags)
        current = list(placed.values["translate"])
        above = _above(wiring, placed, path)
        if flags.get("objectSpace"):
            given = [0.0, 0.0, 0.0]
            for axis, number in zip(axes, numbers):
                given[axis] = number * length
            own = _rotation_part(placed.matrix())
            if relative and flags.get("worldSpaceDistance"):
                # Distances along the node's own axes measured in the world
                world = multiply(own, _rotation_part(above))
                step = [0.0, 0.0, 0.0]
                for axis in range(3):
                    row = world[axis * 4 : axis * 4 + 3]
                    size = math.sqrt(row[0] ** 2 + row[1] ** 2 + row[2] ** 2)
                    for column in range(3):
                        step[column] += given[axis] * row[column] / size
                delta = _direction(step, inverse(_rotation_part(above)))
                current = [a + b for a, b in zip(current, delta)]
            elif relative:
                # Along the node's own axes, its scale included
                current = [a + b for a, b in zip(current, _direction(given, own))]
            elif len(axes) == 3:
                moved = placed.matrix()[12:15]
                pivots = [a - b for a, b in zip(moved, current)]
                current = [a - b for a, b in zip(_direction(given, own), pivots)]
            else:
                raise NotImplementedError("move of some axes in object space")
            write(wiring, node, {"translate": current})
            _put_back(wiring, kept)
            continue
        if flags.get("worldSpaceDistance"):
            raise NotImplementedError("move worldSpaceDistance but in object space")
        v = placed.values
        offset = [0.0, 0.0, 0.0]
        if flags.get("rotatePivotRelative"):
            # The rotate pivot goes to the point
            offset = [
                a + b for a, b in zip(v["rotatePivot"], v["rotatePivotTranslate"])
            ]
        start = [a + b for a, b in zip(current, offset)]
        target = point(start, above)
        for axis, number in zip(axes, numbers):
            target[axis] = (
                target[axis] + number * length if relative else number * length
            )
        moved = [a - b for a, b in zip(point(target, inverse(above)), offset)]
        write(wiring, node, {"translate": moved})
        _put_back(wiring, kept)


def _rotation_part(matrix: Sequence[float]) -> Matrix:
    """The upper rows of a matrix, its translation left out."""
    found = list(matrix)
    found[12:15] = [0.0, 0.0, 0.0]
    return found


_TURN_FLAGS = {
    # `rotateXYZ` says the three angles are given, as they are with no flag
    "rotate": ("rotateX", "rotateY", "rotateZ", "forceOrderXYZ", "rotateXYZ"),
    "scale": ("scaleX", "scaleY", "scaleZ"),
}


def turn_or_scale(
    command: str, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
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
    numbers, words = numbers_and_names(args)
    axes = [axis for axis, letter in enumerate("XYZ") if flags.get(command + letter)]
    relative = bool(flags.get("relative"))
    world = bool(flags.get("worldSpace"))
    if axes and (len(axes) > 1 or relative or world or not numbers):
        raise NotImplementedError(f"{command} of some axes with {sorted(flags)}")
    if not axes and len(numbers) != 3:
        raise NotImplementedError(f"{command} with {len(numbers)} numbers")
    even = command == "scale" and relative and len(set(numbers)) == 1
    if world and (relative or command == "scale") and not even:
        # Maya leaves a node as it is when the factors differ
        raise NotImplementedError(f"{command} in world space with {sorted(flags)}")
    factor = wiring.names.scene.units.size("angle") if command == "rotate" else 1.0
    length = wiring.names.scene.units.size("linear")
    for node, path in _moved(wiring, words):
        placed = Placement(wiring, node)
        kept = _children_kept(wiring, node, flags)
        pinned = None
        if flags.get("pivot") is not None:
            # The point stays where it is, the pivot translations make up for it
            above = _above(wiring, placed, path)
            given_point = [float(number) * length for number in flags["pivot"]]
            pinned = point(given_point, inverse(above))
            pinned = (pinned, point(pinned, inverse(placed.matrix())))
        current = list(placed.values[command])
        given = [number * factor for number in numbers]
        if axes:
            # Maya takes the first number for the one axis named
            current[axes[0]] = given[0]
            write(wiring, node, {command: current})
        elif command == "scale":
            if relative:
                given = [a * b for a, b in zip(current, given)]
            write(wiring, node, {"scale": given})
        else:
            own = rotation(current, placed.order)
            if relative and flags.get("objectSpace"):
                # About the node's own axes
                turn = multiply(rotation(given, placed.order), own)
            elif relative:
                # About the axes of the parent, the angles in the node's rotate
                # order, or in xyz order with `forceOrderXYZ`
                order = 0 if flags.get("forceOrderXYZ") else placed.order
                turn = multiply(own, rotation(given, order))
            elif flags.get("forceOrderXYZ"):
                raise NotImplementedError("rotate forceOrderXYZ but relative")
            elif world:
                above = _above(wiring, placed, path)
                turn = multiply(
                    rotation(given, placed.order), inverse(_turning(placed, above))
                )
            else:
                write(wiring, node, {"rotate": given})
                _put_back(wiring, kept)
                continue
            if relative:
                # Of the angles that give the rotation, those nearest the sum
                near = [a + b for a, b in zip(placed.values["rotate"], given)]
                angles = nearest_angles(turn, near, placed.order)
            else:
                angles = maya_angles(turn, placed.order)
            write(wiring, node, {"rotate": angles})
        if pinned is not None:
            _pin(wiring, node, command, *pinned)
        _put_back(wiring, kept)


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


_MATCHED = {"position": "translate", "rotation": "rotate", "scale": "scale"}


def match_transform(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """Put nodes where the last node is in the world: its translation,
    rotation and scale, those flags pick, or with `pivots` its pivots alone."""
    check_flags("matchTransform", flags, (*_MATCHED, "pivots"))
    names = wiring.names
    words = strings(args)
    if len(words) < 2:
        raise NotImplementedError("matchTransform of the selection")
    target, target_path = names.one(words[-1])
    placed_target = Placement(wiring, target)
    world = world_matrix(wiring, target, target_path)
    units = names.scene.units
    for word in words[:-1]:
        node, path = names.one(word)
        placed = Placement(wiring, node)
        name = names.name(node, path)
        if flags.get("pivots"):
            own = inverse(world_matrix(wiring, node, path))
            size = units.size("linear")
            for pivot in ("rotatePivot", "scalePivot"):
                there = point(list(placed_target.values[pivot]), world)
                local = point(there, own)
                set_attr(wiring, (f"{name}.{pivot}", *[v / size for v in local]), {})
            continue
        _plain(placed, node)
        _plain(placed_target, target)
        local = multiply(world, inverse(_above(wiring, placed, path)))
        values = split(local, placed.order)
        if any(abs(value) > 1e-12 for value in values["shear"]):
            raise NotImplementedError(f"matchTransform of {word} to a sheared node")
        picked = [flag for flag in _MATCHED if flags.get(flag)] or list(_MATCHED)
        write(wiring, node, {_MATCHED[flag]: values[_MATCHED[flag]] for flag in picked})
