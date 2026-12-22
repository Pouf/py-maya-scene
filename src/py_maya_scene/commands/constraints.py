"""What point, orient, parent and scale constraints give the plugs they
drive, computed as Maya does from their inputs. Measured in Maya 2022 and
2025 on `rig`, with targets and driven nodes turned, scaled and parented."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from .attributes import _internal, _resolved
from .transforms import (
    Matrix,
    _composed,
    _matrix,
    _transposed,
    decompose,
    euler,
    inverse,
    maya_angles,
    multiply,
    point,
    quaternion_matrix,
    rotation,
    scaling,
)

if TYPE_CHECKING:
    from typing import Iterator

    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring

KINDS = (
    "pointConstraint",
    "orientConstraint",
    "parentConstraint",
    "scaleConstraint",
    "poleVectorConstraint",
    "aimConstraint",
)
# The outputs of a constraint and the unit of their numbers
_OUTPUTS = {"ct": "linear", "cr": "angle", "cs": None}
_AXES = "xyz"


def computes(attribute: Attribute) -> bool:
    """Whether the plug is an output of a constraint this module computes."""
    spec = attribute.spec
    if spec is None or attribute.node.type not in KINDS:
        return False
    name = spec.short_name
    return name[:2] in _OUTPUTS and name[2:] in ("", "x", "y", "z")


def output(wiring: Wiring, attribute: Attribute) -> Any:
    """An output of a constraint, or one of its numbers, in the scene's units."""
    node = attribute.node
    assert attribute.spec is not None  # computes() said so
    name = attribute.spec.short_name
    compound, axis = name[:2], name[2:]
    values = evaluate(wiring, node).get(compound)
    if values is None:
        raise NotImplementedError(f"{attribute} of a {node.type}")
    kind = _OUTPUTS[compound]
    size = node.scene.units.size(kind) if kind else 1.0
    shown = [value / size for value in values]
    if axis:
        return shown[_AXES.index(axis)]
    return tuple(shown)


def _three(wiring: Wiring, node: Node, name: str) -> list[float]:
    found = []
    for axis in _AXES:
        found.append(_internal(wiring, node.attr(name + axis), frozenset()))
    return found


def _number(wiring: Wiring, node: Node, name: str) -> float:
    return float(_resolved(wiring, node.attr(name), frozenset()))


def _targets(wiring: Wiring, node: Node) -> list[int]:
    """The indices of the targets a constraint has, stored or connected."""
    found = set(node.attr("tg")._element_indices())
    for _, _, destination in wiring.entries(node):
        if destination.node is node and destination.attribute.startswith("tg["):
            found.add(int(destination.attribute[3:].partition("]")[0]))
    return sorted(found)


def _turn(matrix: Matrix) -> Matrix:
    """The rotation of a matrix, its scale and shear taken out."""
    return decompose(matrix)[2]


def _quaternion(matrix: Matrix) -> tuple[float, float, float, float]:
    """The quaternion of a rotation matrix with orthonormal rows, x y z w."""
    m = matrix
    trace = m[0] + m[5] + m[10]
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2
        return ((m[6] - m[9]) / s, (m[8] - m[2]) / s, (m[1] - m[4]) / s, s / 4)
    if m[0] > m[5] and m[0] > m[10]:
        s = math.sqrt(1.0 + m[0] - m[5] - m[10]) * 2
        return (s / 4, (m[4] + m[1]) / s, (m[8] + m[2]) / s, (m[6] - m[9]) / s)
    if m[5] > m[10]:
        s = math.sqrt(1.0 + m[5] - m[0] - m[10]) * 2
        return ((m[4] + m[1]) / s, s / 4, (m[9] + m[6]) / s, (m[8] - m[2]) / s)
    s = math.sqrt(1.0 + m[10] - m[0] - m[5]) * 2
    return ((m[8] + m[2]) / s, (m[9] + m[6]) / s, s / 4, (m[1] - m[4]) / s)


def _blend(turns: list[tuple[float, Matrix]]) -> Matrix:
    """Rotations averaged by weight as Maya does, the weighted sum of their
    quaternions, each on the side of the first, normalized."""
    first = _quaternion(turns[0][1])
    total = [0.0, 0.0, 0.0, 0.0]
    for weight, turn in turns:
        quaternion = _quaternion(turn)
        if sum(a * b for a, b in zip(quaternion, first)) < 0:
            quaternion = tuple(-value for value in quaternion)
        for axis in range(4):
            total[axis] += weight * quaternion[axis]
    length = math.sqrt(sum(value * value for value in total))
    if not length:
        raise NotImplementedError("constraint targets that turn opposite ways")
    return quaternion_matrix([value / length for value in total])


class _Target:
    """What a constraint reads of one target, in centimetres and radians."""

    def __init__(self, wiring: Wiring, node: Node, index: int) -> None:
        name = f"tg[{index}]"
        self.weight = _number(wiring, node, f"{name}.tw")
        self.frame = _matrix(wiring, node, f"{name}.tpm")
        self.node = node
        self.name = name
        self.wiring = wiring

    def three(self, attribute: str) -> list[float]:
        return _three(self.wiring, self.node, f"{self.name}.{attribute}")

    def position(self) -> list[float]:
        """The rotate pivot of the target in the world."""
        parts = [self.three("tt"), self.three("trp"), self.three("trt")]
        return point([sum(values) for values in zip(*parts)], self.frame)

    def turn(self) -> Matrix:
        """The rotation of the target in the world."""
        order = int(_number(self.wiring, self.node, f"{self.name}.tro"))
        own = rotation(self.three("tr"), order)
        if "tjo" in self.node._specs():
            own = multiply(own, rotation(self.three("tjo")))
        return multiply(own, _turn(self.frame))

    def frame_turn(self) -> Matrix:
        """The scale and rotation of the target in the world, the frame a
        parent constraint keeps its offset in."""
        order = int(_number(self.wiring, self.node, f"{self.name}.tro"))
        own = multiply(scaling(*self.three("ts")), rotation(self.three("tr"), order))
        frame = multiply(own, self.frame)
        frame[12:15] = [0.0, 0.0, 0.0]
        return frame

    def scale(self) -> list[float]:
        """The scale of the target in the world, axis by axis."""
        lengths = _lengths(self.frame)
        return [a * b for a, b in zip(self.three("ts"), lengths)]


def offset_angles(matrix: Matrix) -> list[float]:
    """The angles of an offset rotation in x, y, z order, of the two sets
    that give it the one nearer no rotation, as Maya stores offsets."""
    first = euler(matrix, 0)
    other = [first[0] + math.pi, math.pi - first[1], first[2] + math.pi]
    other = [math.remainder(angle, 2 * math.pi) for angle in other]
    if sum(a * a for a in other) < sum(a * a for a in first):
        return other
    return first


def _lengths(matrix: Matrix) -> list[float]:
    found = []
    for row in range(3):
        found.append(math.sqrt(sum(matrix[row * 4 + k] ** 2 for k in range(3))))
    return found


def _weighted(wiring: Wiring, node: Node) -> Iterator[_Target]:
    """The targets of a constraint whose weight is above zero."""
    for index in _targets(wiring, node):
        target = _Target(wiring, node, index)
        if target.weight > 0:
            yield target


def _mean(
    targets: list[_Target], positions: list[list[float]], total: float
) -> list[float]:
    """The positions of targets averaged by their weights, `total` their sum."""
    return [
        sum(t.weight * p[axis] for t, p in zip(targets, positions)) / total
        for axis in range(3)
    ]


def evaluate(wiring: Wiring, node: Node) -> dict[str, list[float]]:
    """The outputs of a constraint by short name, in centimetres and radians."""
    if id(node) in wiring.computing:
        # Maya then gives what it computed last
        raise NotImplementedError(f"{node.name}, which drives what it reads")
    wiring.computing.add(id(node))
    try:
        return _evaluate(wiring, node)
    finally:
        wiring.computing.discard(id(node))


def _evaluate(wiring: Wiring, node: Node) -> dict[str, list[float]]:
    targets = list(_weighted(wiring, node))
    if not targets:
        raise NotImplementedError(f"{node.name} with no target weighted")
    total = sum(target.weight for target in targets)
    # From the world into the space of the driven node's parent
    inward = _matrix(wiring, node, "cpim")
    parent = inverse(inward)
    found: dict[str, list[float]] = {}
    kind = node.type
    if kind == "poleVectorConstraint":
        positions = [target.position() for target in targets]
        world = _mean(targets, positions, total)
        # From the start joint of the handle, in the handle's parent's axes
        start = point(_three(wiring, node, "crp"), _matrix(wiring, node, "ps"))
        axes = list(inward)
        axes[12:15] = [0.0, 0.0, 0.0]
        away = point([a - b for a, b in zip(world, start)], axes)
        found["ct"] = [a + b for a, b in zip(away, _three(wiring, node, "o"))]
    if kind in ("pointConstraint", "parentConstraint"):
        positions = []
        for target in targets:
            positions.append(target.position())
            if kind == "parentConstraint":
                positions[-1] = _offset_position(target, positions[-1])
        world = _mean(targets, positions, total)
        local = point(world, inward)
        if kind == "pointConstraint":
            local = [a + b for a, b in zip(local, _three(wiring, node, "o"))]
        pivot = _three(wiring, node, "crp")
        moved = _three(wiring, node, "crt")
        found["ct"] = [local[axis] - pivot[axis] - moved[axis] for axis in range(3)]
    if kind in ("orientConstraint", "parentConstraint"):
        turns = []
        for target in targets:
            turn = target.turn()
            if kind == "parentConstraint":
                turn = multiply(rotation(target.three("tor")), turn)
            turns.append((target.weight, turn))
        world = _blend(turns)
        if kind == "orientConstraint":
            world = multiply(rotation(_three(wiring, node, "o")), world)
        local = multiply(world, inverse(_turn(parent)))
        if "cjo" in node._specs():
            local = multiply(local, inverse(rotation(_three(wiring, node, "cjo"))))
        order = int(_number(wiring, node, "cro"))
        found["cr"] = euler(local, order)
    if kind == "aimConstraint":
        found["cr"] = aim_angles(wiring, node, targets, inward)
    if kind == "scaleConstraint":
        offset = _three(wiring, node, "o")
        if len(targets) > 1 and offset != [1.0, 1.0, 1.0]:
            # Maya then keeps an offset per target that the node does not show
            raise NotImplementedError(f"{node.name} with an offset and several targets")
        logs = [0.0, 0.0, 0.0]
        for target in targets:
            for axis, value in enumerate(target.scale()):
                if value <= 0:
                    raise NotImplementedError(
                        f"{node.name} with a target scaled to {value}"
                    )
                logs[axis] += target.weight * math.log(value)
        lengths = _lengths(parent)
        found["cs"] = [
            offset[axis] * math.exp(logs[axis] / total) / lengths[axis]
            for axis in range(3)
        ]
    return found


def _offset_position(target: _Target, position: list[float]) -> list[float]:
    """Where the driven node goes for one target of a parent constraint, its
    offset turned and scaled with the target."""
    offset = target.three("tot")
    if not any(offset):
        return position
    moved = point(offset, target.frame_turn())
    return [a + b for a, b in zip(position, moved)]


def orientation(wiring: Wiring, node: Node) -> Matrix:
    """The rotation in the world the targets of an orient constraint give,
    its offset left out."""
    turns = []
    for target in _weighted(wiring, node):
        turns.append((target.weight, target.turn()))
    if not turns:
        raise NotImplementedError(f"{node.name} with no target weighted")
    return _blend(turns)


def _cross(a: list[float], b: list[float]) -> list[float]:
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def _unit(vector: list[float]) -> list[float]:
    """A vector made one long, unless it is about that long or nothing."""
    square = sum(v * v for v in vector)
    if square <= 1e-20 or abs(square - 1.0) <= 2e-10:
        return vector
    length = math.sqrt(square)
    return [v / length for v in vector]


def _dominant(vector: list[float]) -> int:
    sizes = [abs(v) for v in vector]
    return sizes.index(max(sizes))


def _arc(start: list[float], end: list[float]) -> tuple[float, float, float, float]:
    """The quaternion of the shortest turn from one direction to another."""
    product = math.sqrt(sum(v * v for v in start)) * math.sqrt(sum(v * v for v in end))
    if product <= 9.999999747378752e-06:
        return (0.0, 0.0, 0.0, 1.0)
    cosine = sum(a * b for a, b in zip(start, end)) / product
    angle = math.acos(max(-1.0, min(1.0, cosine)))
    axis = _cross(start, end)
    if cosine < 0 and math.sqrt(sum(v * v for v in axis)) < 9.999999747378752e-06:
        # Opposite directions turn about an axis square to the start
        big = _dominant(start)
        next_axis = (big + 1) % 3
        axis = [0.0, 0.0, 0.0]
        axis[big] = -start[next_axis]
        axis[next_axis] = start[big]
    length = math.sqrt(sum(v * v for v in axis))
    if not length:
        return (0.0, 0.0, 0.0, 1.0)
    half = math.sin(angle / 2) / length
    return (axis[0] * half, axis[1] * half, axis[2] * half, math.cos(angle / 2))


def _quaternion_turn(quaternion: tuple[float, float, float, float]) -> Matrix:
    """The rotation of a quaternion of any length."""
    x, y, z, w = quaternion
    scale = 2.0 / (w * w + x * x + y * y + z * z)
    return [
        1 - (y * y + z * z) * scale, (x * y + w * z) * scale, (x * z - w * y) * scale, 0.0,
        (x * y - w * z) * scale, 1 - (x * x + z * z) * scale, (y * z + w * x) * scale, 0.0,
        (x * z + w * y) * scale, (y * z - w * x) * scale, 1 - (x * x + y * y) * scale, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]  # fmt: skip


def _world_up(wiring: Wiring, node: Node, place: list[float]) -> list[float]:
    """The direction the second axis turns to, in the world, by
    `worldUpType`."""
    kind = int(_number(wiring, node, "wut"))
    if kind == 0:
        up = [0.0, 1.0, 0.0]
    elif kind == 1:
        frame = _matrix(wiring, node, "wum")
        up = [a - b for a, b in zip(frame[12:15], place)]
    elif kind == 2:
        frame = _matrix(wiring, node, "wum")
        frame[12:15] = [0.0, 0.0, 0.0]
        up = point(_three(wiring, node, "wu"), frame)
    elif kind == 3:
        up = _three(wiring, node, "wu")
    else:
        raise NotImplementedError(f"{node.name} with no world up")
    return _unit(up)


def aim_angles(
    wiring: Wiring, node: Node, targets: list[_Target], inward: Matrix
) -> list[float]:
    """The angles an aim constraint gives, its aim vector turned to the
    targets, then about them so its up vector leans to the world up.
    `inward` is its parent inverse matrix."""
    total = sum(target.weight for target in targets)
    positions = [target.position() for target in targets]
    world = _mean(targets, positions, total)
    sums = [
        a + b + c
        for a, b, c in zip(
            _three(wiring, node, "ct"),
            _three(wiring, node, "crp"),
            _three(wiring, node, "crt"),
        )
    ]
    local = point(world, inward)
    toward = [a - b for a, b in zip(local, sums)]
    if _number(wiring, node, "ssc"):
        toward = [a * b for a, b in zip(toward, _three(wiring, node, "is"))]
    toward = _unit(toward)
    aim = _unit(_three(wiring, node, "a"))
    up = _unit(_three(wiring, node, "u"))
    place = point(sums, inverse(inward))
    # The world up comes into the parent's space as a normal does
    normals = inverse(inward)
    normals[12:15] = [0.0, 0.0, 0.0]
    leaning = point(_world_up(wiring, node, place), _transposed(normals))
    turned = _quaternion_turn(_arc(aim, toward))
    turned_up = point(up, turned)
    target_up = _cross(_cross(toward, leaning), toward)
    own_up = _cross(_cross(toward, turned_up), toward)
    twist = _arc(own_up, target_up)
    if abs(twist[3]) <= 9.999999747378752e-06:
        # A half turn about the direction of the targets
        twist = (toward[0], toward[1], toward[2], twist[3])
    whole = multiply(turned, _quaternion_turn(twist))
    if "cjo" in node._specs():
        whole = multiply(whole, inverse(rotation(_three(wiring, node, "cjo"))))
    order = int(_number(wiring, node, "cro"))
    angles = maya_angles(whole, order)
    offset = _three(wiring, node, "o")
    if any(offset):
        if _number(wiring, node, "uooc"):
            return [a + b for a, b in zip(angles, offset)]
        return _composed(offset, angles, order)
    return angles
