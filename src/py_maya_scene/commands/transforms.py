"""Where transforms put what is under them, their matrices in their parent
and in the world, as Maya computes them for `getAttr`, `xform` and the
commands that move nodes.

Matrices are 16 numbers by rows, for points as rows, `p' = p M`, in
centimetres, as Maya gives them.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, List, Sequence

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
_KINDS = {"translate": "linear", "rotate": "angle"}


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


def point(values: Sequence[float], matrix: Sequence[float]) -> list[float]:
    x, y, z = values
    return [
        x * matrix[c] + y * matrix[4 + c] + z * matrix[8 + c] + matrix[12 + c]
        for c in range(3)
    ]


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
            value = _resolved(wiring, node.attr("offsetParentMatrix"), frozenset())
            if value is not None:
                self.offset = [float(number) for number in value]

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
        else:
            placed = Placement(wiring, node)
            # The parent matrix holds the offset parent matrix
            found = _above(wiring, placed, path)
            if short not in ("pm", "pim"):
                found = multiply(placed.matrix(), found)
    return inverse(found) if short in _INVERSES else found


def _above(wiring: Wiring, placed: Placement, path: str) -> Matrix:
    """What takes the node's place in its parent to the world, its offset
    parent matrix and its parent's world matrix."""
    if not placed.inherits:
        return placed.offset
    return multiply(placed.offset, parent_matrix(wiring, path))


def _near(angles: list[float], close: Sequence[float]) -> list[float]:
    """The angles, each a whole turn off or not, the closest to `close`.
    Maya gives a rotation in the world near the node's own one."""
    found = []
    for angle, other in zip(angles, close):
        turns = round((other - angle) / (2 * math.pi))
        found.append(angle + turns * 2 * math.pi)
    return found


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
        "rotate": euler(turn, order),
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
        return _query(wiring, placed, path, flags, world, length, angle)
    for flag in ("boundingBox", "shear", "rotatePivot", "scalePivot"):
        if flag in flags:
            raise NotImplementedError(f"xform edit of {flag}")
    if "rotateOrder" in flags:
        order = ORDER_NAMES.index(str(flags["rotateOrder"]))
        # The node keeps its orientation, with `preserve` or not
        turn = rotation(placed.values["rotate"], placed.order)
        write(wiring, node, {"rotate": euler(turn, order)})
        set_attr(wiring, (f"{names.name(node)}.rotateOrder", order), {})
        placed = Placement(wiring, node)
    above = _above(wiring, placed, path) if world else list(IDENTITY)
    if "matrix" in flags:
        _plain(placed, node)
        given = [float(number) for number in flags["matrix"]]
        write(wiring, node, split(multiply(given, inverse(above)), placed.order))
        return None
    if "translation" in flags:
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
        turn = rotation(given, placed.order)
        if world:
            turn = multiply(turn, inverse(_turning(placed, above)))
        write(wiring, node, {"rotate": euler(turn, placed.order)})
    if "scale" in flags:
        if world:
            raise NotImplementedError("xform edit of the scale in world space")
        write(wiring, node, {"scale": [float(number) for number in flags["scale"]]})
    return None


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
    if flags.get("scalePivot"):
        found = list(v["scalePivot"])
        if world:
            found = point(found, multiply(placed.matrix(), above))
        return [scene_value(number, "linear", length) for number in found]
    if flags.get("rotation"):
        found = v["rotate"]
        if world:
            # The node's own rotation then what turns it, not the rotation
            # left once the world matrix loses its scale and shear
            turn = multiply(rotation(found, placed.order), _turning(placed, above))
            found = _near(euler(turn, placed.order), found)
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
        for named in wiring.names.pick(word):
            if named not in found:
                found.append(named)
    return found


def _rest(placed: Placement, names: tuple[str, ...]) -> bool:
    return all(tuple(placed.values[name]) == PLACING[name] for name in names)


def move(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    check_flags(
        "move",
        flags,
        (
            "relative",
            "absolute",
            "objectSpace",
            "worldSpace",
            "moveX",
            "moveY",
            "moveZ",
        ),
    )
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
    for node, path in _moved(wiring, words):
        placed = Placement(wiring, node)
        current = list(placed.values["translate"])
        if flags.get("objectSpace"):
            if not flags.get("relative") or not _rest(
                placed, ("rotate", "scale", "shear", "rotateAxis")
            ):
                raise NotImplementedError("move in object space but by a plain offset")
            for axis, number in zip(axes, numbers):
                current[axis] += number * length
            write(wiring, node, {"translate": current})
            continue
        above = _above(wiring, placed, path)
        target = point(current, above)
        for axis, number in zip(axes, numbers):
            target[axis] = (
                target[axis] + number * length
                if flags.get("relative")
                else number * length
            )
        write(wiring, node, {"translate": point(target, inverse(above))})


def turn_or_scale(
    command: str, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """`rotate` or `scale`, the `command`."""
    check_flags(command, flags, ("relative", "absolute"))
    numbers, words = numbers_and_names(args)
    if len(numbers) != 3:
        raise NotImplementedError(f"{command} with {len(numbers)} numbers")
    factor = wiring.names.scene.units.size("angle") if command == "rotate" else 1.0
    for node, path in _moved(wiring, words):
        placed = Placement(wiring, node)
        given = [number * factor for number in numbers]
        current = placed.values[command]
        if command == "rotate" and flags.get("relative"):
            # A relative rotation turns about the axes of the parent, its
            # angles in the node's rotate order
            turn = multiply(
                rotation(current, placed.order), rotation(given, placed.order)
            )
            write(wiring, node, {"rotate": euler(turn, placed.order)})
            continue
        scale_part, _, turn = decompose(_above(wiring, placed, path))
        turned = any(abs(a - b) > 1e-12 for a, b in zip(turn, IDENTITY))
        scaled = any(abs(number - 1) > 1e-12 for number in scale_part)
        if turned or (command == "scale" and scaled):
            raise NotImplementedError(
                f"{command} of {node.name}, under a parent that turns or scales it"
            )
        if flags.get("relative"):
            given = [a * b for a, b in zip(current, given)]
        write(wiring, node, {command: given})
