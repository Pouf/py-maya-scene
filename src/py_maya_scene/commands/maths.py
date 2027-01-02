"""What the mathematics nodes Maya has since 2024 give, measured in Maya
2025. Each function takes the inputs of a node."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Callable

from .transforms import decompose, maya_angles, point

if TYPE_CHECKING:
    from .utilities import _Inputs

Work = Callable[["_Inputs"], Any]


def _of(change: Callable[..., float], *names: str) -> Work:
    """A change of the numbers of a node named so."""
    return lambda take: change(*(take.number(name) for name in names))


def _over(change: Callable[[list[float]], float]) -> Work:
    """A change of all the elements of `input`, 0 for none."""

    def work(take: _Inputs) -> float:
        numbers = [take.number(element) for element in take.elements("input")]
        return change(numbers) if numbers else 0.0

    return work


def _guarded(change: Callable[..., float]) -> Callable[..., float]:
    """A change that gives 0 where it has no result."""

    def work(*numbers: float) -> float:
        try:
            return change(*numbers)
        except (ValueError, ZeroDivisionError):
            return 0.0

    return work


def _whole(change: Callable[[float], float]) -> Callable[[float], float]:
    """A change to a whole number, which leaves infinity as it is."""
    return lambda a: math.copysign(change(a), a) if math.isfinite(a) else a


def _round(value: float) -> float:
    return math.floor(abs(value) + 0.5)


def power(value: float, exponent: float) -> float:
    """A power as Maya computes it, no number or infinity in place of an
    error."""
    try:
        return math.pow(value, exponent)
    except ValueError:
        return math.nan if value else math.inf
    except OverflowError:
        return math.inf


def _product(numbers: list[float]) -> float:
    found = 1.0
    for number in numbers:
        found *= number
    return found


def _between(first: float, second: float, value: float) -> float:
    if first == second:
        raise NotImplementedError("inverseLerp between equal numbers")
    return (value - first) / (second - first)


def _smooth(value: float, left: float, right: float) -> float:
    if left >= right:
        raise NotImplementedError("smoothStep with edges in no order")
    part = min(max((value - left) / (right - left), 0.0), 1.0)
    return part * part * (3 - 2 * part)


def _equal(take: _Inputs) -> float:
    gap = abs(take.number("input1") - take.number("input2"))
    return float(gap <= take.number("epsilon"))


def _cross(take: _Inputs) -> tuple[float, ...]:
    a, b = take.numbers("input1"), take.numbers("input2")
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(take: _Inputs) -> float:
    return sum(x * y for x, y in zip(take.numbers("input1"), take.numbers("input2")))


def _length(take: _Inputs) -> float:
    return math.sqrt(sum(x * x for x in take.numbers("input")))


def _normalize(take: _Inputs) -> tuple[float, ...]:
    length = _length(take)
    return tuple(x / length if length else 0.0 for x in take.numbers("input"))


def _determinant(take: _Inputs) -> float:
    m = take.matrix("input")
    if [m[3], m[7], m[11], m[15]] != [0.0, 0.0, 0.0, 1.0]:
        raise NotImplementedError("the determinant of a matrix of no transform")
    return (
        m[0] * (m[5] * m[10] - m[6] * m[9])
        - m[1] * (m[4] * m[10] - m[6] * m[8])
        + m[2] * (m[4] * m[9] - m[5] * m[8])
    )


def _angles(take: _Inputs) -> tuple[float, ...]:
    return tuple(maya_angles(decompose(take.matrix("input"))[2], 0))


def _row(take: _Inputs) -> tuple[float, ...]:
    start = min(max(take.switch("input"), 0), 3) * 4
    return tuple(take.matrix("matrix")[start : start + 4])


def _column(take: _Inputs) -> tuple[float, ...]:
    start = min(max(take.switch("input"), 0), 3)
    return tuple(take.matrix("matrix")[start::4])


# What each node gives in its `output`
MATHS: dict[str, Work] = {
    "absolute": _of(abs, "input"),
    "acos": _of(lambda a: math.pi / 2 - _guarded(math.asin)(a), "input"),
    "and": _of(lambda a, b: float(bool(a and b)), "input1", "input2"),
    "asin": _of(_guarded(math.asin), "input"),
    "atan": _of(math.atan, "input"),
    "atan2": _of(math.atan2, "input1", "input2"),
    "average": _over(lambda numbers: sum(numbers) / len(numbers)),
    "ceil": _of(_whole(math.ceil), "input"),
    "clampRange": _of(
        lambda a, low, high: min(max(a, low), high), "input", "minimum", "maximum"
    ),
    "columnFromMatrix": _column,
    "cos": _of(math.cos, "input"),
    "crossProduct": _cross,
    "determinant": _determinant,
    "divide": _of(_guarded(lambda a, b: a / b), "input1", "input2"),
    "dotProduct": _dot,
    "equal": _equal,
    "floor": _of(_whole(math.floor), "input"),
    "greaterThan": _of(lambda a, b: float(a > b), "input1", "input2"),
    "inverseLerp": _of(_between, "input1", "input2", "interpolation"),
    "length": _length,
    "lerp": _of(lambda a, b, part: a + (b - a) * part, "input1", "input2", "weight"),
    "lessThan": _of(lambda a, b: float(a < b), "input1", "input2"),
    "log": _of(_guarded(lambda a, b: math.log(a) / math.log(b)), "input", "base"),
    "max": _over(max),
    "min": _over(min),
    "modulo": _of(_guarded(math.fmod), "input", "modulus"),
    "multiply": _over(_product),
    "multiplyPointByMatrix": lambda take: tuple(
        point(take.numbers("input"), take.matrix("matrix"))
    ),
    "negate": _of(lambda a: -a, "input"),
    "normalize": _normalize,
    "not": _of(lambda a: float(not a), "input"),
    "or": _of(lambda a, b: float(bool(a or b)), "input1", "input2"),
    "power": _of(power, "input", "exponent"),
    "rotationFromMatrix": _angles,
    "round": _of(_whole(_round), "input"),
    "rowFromMatrix": _row,
    "scaleFromMatrix": lambda take: tuple(decompose(take.matrix("input"))[0]),
    "sin": _of(math.sin, "input"),
    "smoothStep": _of(_smooth, "input", "leftEdge", "rightEdge"),
    "subtract": _of(lambda a, b: a - b, "input1", "input2"),
    "sum": _over(sum),
    "tan": _of(math.tan, "input"),
    "translationFromMatrix": lambda take: tuple(take.matrix("input")[12:15]),
    "truncate": _of(_whole(math.trunc), "input"),
}
