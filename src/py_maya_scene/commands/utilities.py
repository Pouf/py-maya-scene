"""What Maya's utility nodes give, measured in Maya 2022 and 2025. Numbers
come in the units connections pass, centimetres and radians."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Tuple

from ..binary.scene_chunks import angles_quaternion, float32_or_infinity
from ..resolvers.attribute_specs import FLOAT_KINDS
from .attributes import _indices, internal, resolved
from .maths import MATHS, power
from .transforms import (
    IDENTITY,
    _transposed,
    decompose,
    inverse,
    maya_angles,
    point,
    product,
    quaternion_matrix,
    quaternion_product,
    rotation,
    scaling,
    shearing,
    slerp,
    translation,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring
    from .transforms import Matrix, Quaternion

# What a node gives, by the short name of each of its outputs
Given = Dict[str, Any]
Numbers = List[float]
_single = float32_or_infinity
# How far apart two numbers a `condition` takes for equal can be
_SAME = 1e-5


class _Inputs:
    """The values a node computes with, read through its connections."""

    def __init__(self, wiring: Wiring, node: Node, wanted: str) -> None:
        self.wiring = wiring
        self.node = node
        # The short name of the output asked
        self.wanted = wanted

    def number(self, name: str) -> float:
        attribute = self.node.attr(name)
        value = internal(self.wiring, attribute)
        if attribute.spec is not None and attribute.spec.kind in FLOAT_KINDS:
            return _single(value)
        return value

    def numbers(self, name: str) -> Numbers:
        """The numbers of a compound."""
        attribute = self.node.attr(name)
        assert attribute.spec is not None  # an attribute of the node type
        found = []
        for child in attribute.spec.children:
            found.append(self.number(f"{attribute.name}.{child}"))
        return found

    def switch(self, name: str) -> int:
        """The number of an enum, or whether a switch is on."""
        return int(resolved(self.wiring, self.node.attr(name)))

    def matrix(self, name: str) -> Matrix:
        value = resolved(self.wiring, self.node.attr(name))
        return list(IDENTITY) if value is None else list(value)

    def elements(self, name: str) -> list[str]:
        """The elements of a multi, by name."""
        attribute = self.node.attr(name)
        return [f"{name}[{index}]" for index in _indices(self.wiring, attribute)]


def _each(change: Callable[..., float], *lists: Numbers) -> tuple[float, ...]:
    """A change of the numbers of some lists together, in 32 bit floats."""
    return tuple(_single(change(*numbers)) for numbers in zip(*lists))


def _divided(a: float, b: float) -> float:
    return a / b if b else 100000.0


def _multiply_divide(take: _Inputs) -> Given:
    first, second = take.numbers("input1"), take.numbers("input2")
    changes = (lambda a, b: a, lambda a, b: a * b, _divided, power)
    return {"o": _each(changes[take.switch("operation")], first, second)}


def _plus_minus_average(take: _Inputs) -> Given:
    operation = take.switch("operation")
    size = int(take.wanted[1])
    rows = []
    for element in take.elements(f"input{size}D"):
        rows.append([take.number(element)] if size == 1 else take.numbers(element))
    total = rows.pop(0) if rows and operation else [0.0] * size
    if not operation:
        rows = []
    for row in rows:
        for axis, number in enumerate(row):
            total[axis] = _single(total[axis] + (-number if operation == 2 else number))
    if operation == 3:
        total = [_single(number / (len(rows) + 1)) for number in total]
    return {take.wanted: total[0] if size == 1 else tuple(total)}


def _condition(take: _Inputs) -> Given:
    a, b = take.number("firstTerm"), take.number("secondTerm")
    same = abs(a - b) <= _SAME
    chosen = (same, not same, a > b, a >= b, a < b, a <= b)[take.switch("operation")]
    return {"oc": tuple(take.numbers("colorIfTrue" if chosen else "colorIfFalse"))}


def _reverse(take: _Inputs) -> Given:
    return {"o": _each(lambda a: 1.0 - a, take.numbers("input"))}


def _blend_colors(take: _Inputs) -> Given:
    share = take.number("blender")
    rest = _single(1 - share)
    first, second = take.numbers("color1"), take.numbers("color2")
    return {
        "op": _each(lambda a, b: _single(a * share) + _single(b * rest), first, second)
    }


def _blend_two(take: _Inputs) -> Given:
    share = take.number("attributesBlender")
    sides = [0.0, 0.0]
    elements = take.elements("input")
    for index in (0, 1):
        if f"input[{index}]" in elements:
            sides[index] = take.number(f"input[{index}]")
    return {"o": sides[0] * (1 - share) + sides[1] * share}


def _clamp(take: _Inputs) -> Given:
    bounds = take.numbers("min"), take.numbers("max")
    return {
        "op": _each(lambda a, b, c: min(max(a, b), c), take.numbers("input"), *bounds)
    }


def _set_range(take: _Inputs) -> Given:
    def change(
        value: float, low: float, high: float, start: float, end: float
    ) -> float:
        if start == end:
            return high
        along = _single(min(max(value, start), end) - start)
        return low + _single(
            _single(along * _single(high - low)) / _single(end - start)
        )

    names = ("value", "min", "max", "oldMin", "oldMax")
    return {"o": _each(change, *(take.numbers(name) for name in names))}


def _gamma_correct(take: _Inputs) -> Given:
    changed = _each(
        lambda a, b: power(a, 1 / b), take.numbers("value"), take.numbers("gamma")
    )
    return {"o": changed}


def _luminance(take: _Inputs) -> Given:
    red, green, blue = take.numbers("value")
    return {"o": _single(0.3 * red + 0.59 * green + 0.11 * blue)}


def _contrast(take: _Inputs) -> Given:
    def change(value: float, contrast: float, bias: float) -> float:
        # The power that takes the bias to one half
        exponent = 0.0 if bias <= 0 else -math.inf
        if bias > 0 and bias != 1:
            exponent = _single(_single(math.log(0.5)) / _single(math.log(bias)))
        level = _single(power(value, exponent))
        if level < 0.5:
            return 0.5 * _single(power(2 * level, contrast))
        return 1 - 0.5 * _single(power(_single(2 * (1 - level)), contrast))

    names = ("value", "contrast", "bias")
    return {"o": _each(change, *(take.numbers(name) for name in names))}


def _rgb_to_hsv(take: _Inputs) -> Given:
    colour = take.numbers("inRgb")
    high, low = max(colour), min(colour)
    if high <= 0 and low < 0:
        raise NotImplementedError(f"{take.node.name} of a colour below 0")
    if high == low:
        return {"o": (0.0, 0.0, high)}
    first = colour.index(high)
    size = _single(high - low)
    away = [_single(_single(high - part) / size) for part in colour]
    turn = _single(2 * first + away[(first + 2) % 3] - away[(first + 1) % 3])
    hue = _single(60 * turn)
    return {"o": (_single(hue % 360), _single((high - low) / high), high)}


def _hsv_to_rgb(take: _Inputs) -> Given:
    hue, saturation, value = take.numbers("inHsv")
    if not 0 <= hue <= 360:
        return {"o": (0.0, 0.0, 0.0)}
    sector = _single(hue % 360 / 60)
    part = _single(sector - int(sector))
    low = value * _single(1 - saturation)
    down = value * _single(1 - _single(saturation * part))
    up = value * _single(1 - _single(saturation * _single(1 - part)))
    red, green, blue = [
        (value, up, low),
        (down, value, low),
        (low, value, up),
        (low, down, value),
        (up, low, value),
        (value, low, down),
    ][int(sector)]
    return {"o": (_single(red), _single(green), _single(blue))}


# A key of a ramp, its position, its value and how it goes to the next one
_Key = Tuple[float, float, int]


def _keys(take: _Inputs, ramp: str, position: str, value: str, way: str) -> list[_Key]:
    """The keys of a ramp by position, the first of those at one position."""
    found: dict[float, _Key] = {}
    for key in take.elements(ramp):
        at = take.number(f"{key}.{position}")
        ends = take.number(f"{key}.{value}"), take.switch(f"{key}.{way}")
        found.setdefault(at, (at, *ends))
    return [found[at] for at in sorted(found)]


def _along(keys: list[_Key], at: float) -> float:
    """The value of a ramp at a position."""
    if not keys:
        raise NotImplementedError("a ramp with no key")
    if at <= keys[0][0]:
        return keys[0][1]
    if at > keys[-1][0]:
        return keys[-1][1]
    number = 1
    while keys[number][0] < at:
        number += 1
    start, first, way = keys[number - 1]
    end, second, _ = keys[number]
    width = end - start
    part = (at - start) / width
    if way == 0:
        return first
    if way == 1:
        return first + (second - first) * part
    if way == 2:
        return first + (second - first) * (1 - math.cos(math.pi * part)) / 2
    # A spline through the keys, the ends as if one more key as far had
    # their value
    before, after = (start - width, first), (end + width, second)
    if number > 1:
        before = keys[number - 2][:2]
    if number + 1 < len(keys):
        after = keys[number + 1][:2]
    leaves = (second - before[1]) / (end - before[0]) * width
    enters = (after[1] - first) / (after[0] - start) * width
    square, cube = part * part, part * part * part
    return (
        first * (2 * cube - 3 * square + 1)
        + leaves * (cube - 2 * square + part)
        + second * (3 * square - 2 * cube)
        + enters * (cube - square)
    )


def _remap(take: _Inputs) -> Given:
    start, end = take.number("inputMin"), take.number("inputMax")
    if start == end:
        raise NotImplementedError(f"{take.node.name} from equal inputs")
    at = min(max((take.number("inputValue") - start) / (end - start), 0.0), 1.0)
    low, high = take.number("outputMin"), take.number("outputMax")
    if take.wanted == "ov":
        ramps = [_keys(take, "vl", "vlp", "vlfv", "vli")]
    else:
        ramps = [_keys(take, "cl", "clp", f"clc{axis}", "cli") for axis in "rgb"]
    found = [_single(low + _along(ramp, at) * (high - low)) for ramp in ramps]
    return {take.wanted: found[0] if take.wanted == "ov" else tuple(found)}


def _multiply_two(take: _Inputs) -> Given:
    return {"o": take.number("input1") * take.number("input2")}


def _add_two(take: _Inputs) -> Given:
    return {"o": take.number("input1") + take.number("input2")}


def _distance(take: _Inputs) -> Given:
    ends = []
    for side in "12":
        ends.append(point(take.numbers(f"point{side}"), take.matrix(f"inMatrix{side}")))
    return {"d": math.sqrt(sum((b - a) ** 2 for a, b in zip(*ends)))}


def _point_matrix(take: _Inputs) -> Given:
    matrix = take.matrix("inMatrix")
    if take.switch("vectorMultiply"):
        matrix[12:15] = 0.0, 0.0, 0.0
    return {"o": tuple(point(take.numbers("inPoint"), matrix))}


def _dot(a: Numbers, b: Numbers) -> float:
    """The dot product of two vectors, each step in 32 bit floats."""
    x, y, z = [_single(p * q) for p, q in zip(a, b)]
    return _single(_single(x + y) + z)


def _vector_product(take: _Inputs) -> Given:
    """The product of two vectors, or of one and a matrix, each step in
    32 bit floats."""
    operation = take.switch("operation")
    normal = take.switch("normalizeOutput")

    def straight(vector: Numbers) -> Numbers:
        length = _single(math.sqrt(_dot(vector, vector)))
        if not length:
            # Maya warns that the result cannot be told
            raise NotImplementedError(f"{take.node.name} with a vector of no length")
        return [_single(number / length) for number in vector]

    a, b = take.numbers("input1"), take.numbers("input2")
    if operation == 1:
        return {"o": (_dot(straight(a), straight(b)) if normal else _dot(a, b),) * 3}
    found = a
    if operation == 2:
        found = list(_each(lambda p, q: _single(p) - _single(q), *_cross_parts(a, b)))
    elif operation in (3, 4):
        matrix = take.matrix("matrix")
        found = [_dot(a, matrix[column:12:4]) for column in range(3)]
        if operation == 4:
            # Maya leaves a point as it is, whatever `normalizeOutput` says
            return {"o": _each(lambda p, q: p + q, found, matrix[12:15])}
    return {"o": tuple(straight(found) if normal else found)}


def _cross_parts(a: Numbers, b: Numbers) -> tuple[Numbers, Numbers]:
    """What a cross product subtracts from what, along each axis."""
    return (
        [a[1] * b[2], a[2] * b[0], a[0] * b[1]],
        [a[2] * b[1], a[0] * b[2], a[1] * b[0]],
    )


def _multiply_matrices(take: _Inputs) -> Given:
    return {"o": product(*(take.matrix(name) for name in take.elements("matrixIn")))}


def _add_matrices(take: _Inputs) -> Given:
    total = [0.0] * 16
    weighted = take.node.type == "wtAddMatrix"
    for name in take.elements("wtMatrix" if weighted else "matrixIn"):
        weight = take.number(f"{name}.weightIn") if weighted else 1.0
        matrix = take.matrix(f"{name}.matrixIn" if weighted else name)
        total = [a + weight * b for a, b in zip(total, matrix)]
    return {"o": total}


def _turn_of(matrix: Matrix) -> Quaternion:
    """The quaternion of a rotation, x y z w, w positive."""
    x, y, z, w = angles_quaternion(maya_angles(matrix, 0), 0)
    return (-x, -y, -z, -w) if w < 0 else (x, y, z, w)


def _decompose(take: _Inputs) -> Given:
    matrix = take.matrix("inputMatrix")
    scale, shear, turn = decompose(matrix)
    return {
        "ot": tuple(matrix[12:15]),
        "or": tuple(maya_angles(turn, take.switch("inputRotateOrder"))),
        "os": tuple(scale),
        "osh": tuple(shear),
        "oq": _turn_of(turn),
    }


def _compose(take: _Inputs) -> Given:
    if take.switch("useEulerRotation"):
        turn = rotation(take.numbers("inputRotate"), take.switch("inputRotateOrder"))
    else:
        turn = quaternion_matrix(_unit(take.numbers("inputQuat")))
    return {
        "omat": product(
            scaling(*take.numbers("inputScale")),
            shearing(*take.numbers("inputShear")),
            turn,
            translation(*take.numbers("inputTranslate")),
        )
    }


def _blend_matrix(take: _Inputs) -> Given:
    """The input blended with each target one after the other, its place, its
    scale, its shear and its rotation each by their own weight."""
    for name in ("premat", "pstmat"):
        # Maya 2022 has neither
        if name in take.node._specs() and take.matrix(name) != list(IDENTITY):
            raise NotImplementedError(f"{take.node.name} with {name}")
    matrix = take.matrix("inputMatrix")
    envelope = take.number("envelope")
    for name in take.elements("target"):
        if not take.switch(f"{name}.umt"):
            continue
        target = take.matrix(f"{name}.tmat")
        weight = take.number(f"{name}.wgt") * envelope
        parts = []
        for share, start, end in zip(
            ("tra", "sca", "she"),
            (matrix[12:15], *decompose(matrix)[:2]),
            (target[12:15], *decompose(target)[:2]),
        ):
            part = weight * take.number(f"{name}.{share}")
            parts.append([a + (b - a) * part for a, b in zip(start, end)])
        turned = slerp(
            _turn_of(decompose(matrix)[2]),
            _turn_of(decompose(target)[2]),
            weight * take.number(f"{name}.rot"),
            0,
        )
        place, scale, shear = parts
        matrix = product(
            scaling(*scale),
            shearing(*shear),
            quaternion_matrix(_unit(list(turned))),
            translation(*place),
        )
    return {"omat": matrix}


def _inverse_matrix(take: _Inputs) -> Given:
    return {"omat": inverse(take.matrix("inputMatrix"))}


def _transpose(take: _Inputs) -> Given:
    return {"omat": _transposed(take.matrix("inputMatrix"))}


def _four_by_four(take: _Inputs) -> Given:
    found = []
    for row in range(4):
        for column in range(4):
            found.append(take.number(f"in{row}{column}"))
    return {"o": found}


def _pick(take: _Inputs) -> Given:
    matrix = take.matrix("inputMatrix")
    scale, shear, turn = decompose(matrix)
    parts = []
    if take.switch("useScale"):
        parts.append(scaling(*scale))
    if take.switch("useShear"):
        parts.append(shearing(*shear))
    if take.switch("useRotate"):
        parts.append(turn)
    if take.switch("useTranslate"):
        parts.append(translation(*matrix[12:15]))
    return {"tmat": product(*parts)}


def _length(numbers: Numbers) -> float:
    return math.sqrt(sum(x * x for x in numbers))


def _unit(quaternion: Numbers) -> Numbers:
    """A quaternion made of length one, no turn for one of no length."""
    length = _length(quaternion)
    return [x / length for x in quaternion] if length else [0.0, 0.0, 0.0, 1.0]


def _quat_to_euler(take: _Inputs) -> Given:
    turn = quaternion_matrix(_unit(take.numbers("inputQuat")))
    return {"ort": tuple(maya_angles(turn, take.switch("inputRotateOrder")))}


def _euler_to_quat(take: _Inputs) -> Given:
    order = take.switch("inputRotateOrder")
    return {"oq": angles_quaternion(take.numbers("inputRotate"), order)}


def _quat_pair(take: _Inputs) -> Given:
    a, b = take.numbers("input1Quat"), take.numbers("input2Quat")
    if take.node.type == "quatProd":
        first, then = (a[0], a[1], a[2], a[3]), (b[0], b[1], b[2], b[3])
        return {"oq": quaternion_product(first, then)}
    way = 1 if take.node.type == "quatAdd" else -1
    return {"oq": tuple(x + way * y for x, y in zip(a, b))}


def _quat_slerp(take: _Inputs) -> Given:
    turns = []
    for name in ("input1Quat", "input2Quat"):
        x, y, z, w = quaternion = take.numbers(name)
        if abs(_length(quaternion) - 1) > 1e-6:
            raise NotImplementedError(f"{take.node.name} with {name} not of length 1")
        turns.append((x, y, z, w))
    # Shortest, positive or negative, the last two by the signs as they are
    way = take.switch("angleInterpolation")
    apart = sum(p * q for p, q in zip(*turns)) < 0
    long_way = way == 1 and apart or way == 2 and not apart
    return {"oq": slerp(*turns, take.number("inputT"), -1 if long_way else 0)}


def _quat_change(take: _Inputs) -> Given:
    x, y, z, w = quaternion = take.numbers("inputQuat")
    kind = take.node.type
    if kind == "quatNormalize":
        return {"oq": tuple(_unit(quaternion))}
    if kind == "quatNegate":
        return {"oq": (-x, -y, -z, -w)}
    size = _length(quaternion) ** 2 if kind == "quatInvert" else 1.0
    if not size:
        return {"oq": (math.nan,) * 4}
    return {"oq": (-x / size, -y / size, -z / size, w / size)}


def _axis_angle(quaternion: Numbers) -> tuple[tuple[float, ...], float]:
    """The axis and the angle of a quaternion."""
    x, y, z, w = _unit(quaternion)
    reach = _length([x, y, z])
    if not reach:
        return (0.0, 0.0, 1.0), 0.0
    return (x / reach, y / reach, z / reach), 2 * math.acos(max(-1.0, min(1.0, w)))


def _quat_to_axis(take: _Inputs) -> Given:
    axis, angle = _axis_angle(take.numbers("inputQuat"))
    return {"oa": axis, "oang": angle}


def _axis_to_quat(take: _Inputs) -> Given:
    axis = take.numbers("inputAxis")
    length = _length(axis)
    if not length:
        return {"oq": (0.0, 0.0, 0.0, 1.0)}
    half = take.number("inputAngle") / 2
    share = math.sin(half) / length
    return {"oq": (axis[0] * share, axis[1] * share, axis[2] * share, math.cos(half))}


def _angle_between(take: _Inputs) -> Given:
    a, b = take.numbers("vector1"), take.numbers("vector2")
    sizes = _length(a) * _length(b)
    axis, angle = (0.0, 0.0, 1.0), 0.0
    if sizes:
        across = [p - q for p, q in zip(*_cross_parts(a, b))]
        reach = _length(across)
        along = sum(x * y for x, y in zip(a, b))
        if reach > 1e-10 * sizes:
            axis = (across[0] / reach, across[1] / reach, across[2] / reach)
            angle = math.atan2(reach, along)
        elif along < 0:
            raise NotImplementedError(f"{take.node.name} between opposite vectors")
    share = math.sin(angle / 2)
    turned = (axis[0] * share, axis[1] * share, axis[2] * share, math.cos(angle / 2))
    return {
        "eu": tuple(maya_angles(quaternion_matrix(turned), 0)),
        "ax": axis,
        "a": angle,
    }


def _held_matrix(take: _Inputs) -> Given:
    size = take.number("inScale")
    return {"o": [size * number for number in take.matrix("inMatrix")]}


# What computes each type of node, with the short names of its outputs
_NODES: dict[str, tuple[Callable[[_Inputs], Given], str]] = {
    "addDoubleLinear": (_add_two, "o"),
    "addMatrix": (_add_matrices, "o"),
    "angleBetween": (_angle_between, "eu ax a"),
    "axisAngleToQuat": (_axis_to_quat, "oq"),
    "blendMatrix": (_blend_matrix, "omat"),
    "blendColors": (_blend_colors, "op"),
    "blendTwoAttr": (_blend_two, "o"),
    "clamp": (_clamp, "op"),
    "composeMatrix": (_compose, "omat"),
    "condition": (_condition, "oc"),
    "contrast": (_contrast, "o"),
    "decomposeMatrix": (_decompose, "ot or os osh oq"),
    "distanceBetween": (_distance, "d"),
    "eulerToQuat": (_euler_to_quat, "oq"),
    "gammaCorrect": (_gamma_correct, "o"),
    "fourByFourMatrix": (_four_by_four, "o"),
    "hsvToRgb": (_hsv_to_rgb, "o"),
    "inverseMatrix": (_inverse_matrix, "omat"),
    "luminance": (_luminance, "o"),
    "multDoubleLinear": (_multiply_two, "o"),
    "multMatrix": (_multiply_matrices, "o"),
    "multiplyDivide": (_multiply_divide, "o"),
    "passMatrix": (_held_matrix, "o"),
    "pickMatrix": (_pick, "tmat"),
    "plusMinusAverage": (_plus_minus_average, "o1 o2 o3"),
    "pointMatrixMult": (_point_matrix, "o"),
    "quatAdd": (_quat_pair, "oq"),
    "quatConjugate": (_quat_change, "oq"),
    "quatInvert": (_quat_change, "oq"),
    "quatNegate": (_quat_change, "oq"),
    "quatNormalize": (_quat_change, "oq"),
    "quatProd": (_quat_pair, "oq"),
    "quatSlerp": (_quat_slerp, "oq"),
    "quatSub": (_quat_pair, "oq"),
    "quatToAxisAngle": (_quat_to_axis, "oa oang"),
    "quatToEuler": (_quat_to_euler, "ort"),
    "remapValue": (_remap, "ov oc"),
    "reverse": (_reverse, "o"),
    "rgbToHsv": (_rgb_to_hsv, "o"),
    "setRange": (_set_range, "o"),
    "transposeMatrix": (_transpose, "omat"),
    "vectorProduct": (_vector_product, "o"),
    "wtAddMatrix": (_add_matrices, "o"),
}


def _mathematics(work: Callable[[_Inputs], Any]) -> Callable[[_Inputs], Given]:
    return lambda take: {"o": work(take)}


for _name, _work in MATHS.items():
    _NODES[_name] = _mathematics(_work), "o"


def _written(attribute: Attribute) -> str:
    """The short name of the output a plug is, or is a child of."""
    name = attribute._path[0][0]
    if name == "axa" and len(attribute._path) > 1:
        # `angleBetween` holds two outputs in one compound
        name = attribute._path[1][0]
    return name


def chosen(wiring: Wiring, node: Node) -> Attribute:
    """The input a `choice` node gives, the last one up to its selector."""
    selector = resolved(wiring, node.attr("selector"))
    numbers = [n for n in _indices(wiring, node.attr("input")) if n <= selector]
    if not numbers:
        raise NotImplementedError(f"{node.name} with no input up to its selector")
    return node.attr(f"input[{max(numbers)}]")


def computes(attribute: Attribute) -> bool:
    """Whether the plug is an output of a node this module computes."""
    known = _NODES.get(attribute.node.type)
    return known is not None and _written(attribute) in known[1].split()


def output(wiring: Wiring, attribute: Attribute) -> Any:
    """What a utility node gives, or one of its numbers, in the scene's
    units."""
    node = attribute.node
    wanted = _written(attribute)
    work = _NODES[node.type][0]
    given = wiring.once(node, wanted, lambda: work(_Inputs(wiring, node, wanted)))
    found = given[wanted]
    spec = attribute.spec
    assert spec is not None  # computes() said so
    if isinstance(found, list):
        # The caller may change it
        return list(found)
    if not isinstance(found, tuple):
        return attribute._convert(found, spec.kind, True)
    if spec.children:
        values = []
        for name, number in zip(spec.children, found):
            child = node.attr(f"{attribute.name}.{name}")
            assert child.spec is not None  # an attribute of the node type
            values.append(child._convert(number, child.spec.kind, True))
        return tuple(values)
    children = node._specs()[wanted].children
    number = found[children.index(spec.short_name)]
    return attribute._convert(number, spec.kind, True)
