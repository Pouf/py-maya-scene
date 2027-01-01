"""The maths of curves and surfaces, points at a place along them and their
knots."""

from __future__ import annotations

import math
from typing import Sequence

from ..binary import geometry as geo
from .transforms import Point, distance

# The estimates of the length of a span Maya stops at
_MOST_LEVELS = 20


def with_knot(
    knots: list[float], points: list[list[float]], degree: int, value: float
) -> tuple[list[float], list[list[float]]]:
    """The knots and points once `value` is inserted one more time."""
    # The span the value ends when it ends the range
    span = len(points) - 1
    while knots[span] > value:
        span -= 1
    found = []
    for index in range(len(points) + 1):
        if index <= span - degree:
            found.append(points[index])
        elif index > span:
            found.append(points[index - 1])
        else:
            alpha = (value - knots[index]) / (knots[index + degree] - knots[index])
            mixed = []
            for a, b in zip(points[index], points[index - 1]):
                mixed.append(alpha * a + (1 - alpha) * b)
            found.append(mixed)
    return knots[: span + 1] + [value] + knots[span + 1 :], found


def bezier(
    knots: list[float], points: list[list[float]], degree: int
) -> list[list[float]]:
    """The control points of the curve's spans as Bezier segments, each
    knot inside the range raised to the degree."""
    # Maya leaves out the first and last knot of the full vector
    full = [knots[0]] + list(knots) + [knots[-1]]
    start, end = full[degree], full[len(points)]
    values = []
    for value in full:
        if start <= value <= end and value not in values:
            values.append(value)
    for value in values:
        while full.count(value) < degree:
            full, points = with_knot(full, points, degree, value)
    first = max(i for i, v in enumerate(full) if v == start) - degree
    last = max(i for i, v in enumerate(full) if v == end) - degree
    return points[first : last + 1]


def homogeneous(
    controls: list[tuple[float, float, float, float]],
) -> list[list[float]]:
    found = []
    for x, y, z, w in controls:
        found.append([x * w, y * w, z * w, w])
    return found


def projected(found: list[list[float]]) -> list[Point]:
    result = []
    for x, y, z, w in found:
        result.append((x / w, y / w, z / w))
    return result


def span_ends(knots: Sequence[float], degree: int, spans: int) -> list[float]:
    """The parameters the spans of a curve end at, its start first."""
    inside = knots[degree - 1 : degree + spans]
    found = list(dict.fromkeys(inside))
    if len(found) != spans + 1:
        raise NotImplementedError("the edit points of a shape, knots repeated")
    return found


def basis(
    knots: Sequence[float], degree: int, count: int, value: float
) -> tuple[int, list[float]]:
    """The first of `count` points a curve is made of at a parameter, brought
    within its range, and the share of that point and of the next ones."""
    # Maya leaves out the first and last knot of the full vector
    full = [knots[0], *knots, knots[-1]]
    if full[degree] == full[count]:
        # A curve of no length
        return 0, [1.0, *[0.0] * degree]
    value = max(full[degree], min(value, full[count]))
    span = count - 1
    while full[span] > value or full[span] == full[span + 1]:
        span -= 1
    shares = [1.0]
    for level in range(1, degree + 1):
        found = []
        kept = 0.0
        for place, share in enumerate(shares):
            after = full[span + place + 1]
            before = full[span + place + 1 - level]
            part = share / (after - before)
            found.append(kept + (after - value) * part)
            kept = (value - before) * part
        shares = [*found, kept]
    return span - degree, shares


def slope_basis(
    knots: Sequence[float], degree: int, count: int, value: float
) -> tuple[int, list[float]]:
    """As `basis`, for how fast the curve runs there."""
    if degree == 1:
        first, lower = basis(knots, 1, count, value)[0], [1.0]
    else:
        first, lower = basis(knots[1:-1], degree - 1, count - 1, value)
    full = [knots[0], *knots, knots[-1]]
    found = [0.0] * (degree + 1)
    for place, share in enumerate(lower):
        at = first + place
        part = share * degree / (full[at + degree + 1] - full[at + 1])
        found[place] -= part
        found[place + 1] += part
    return first, found


def blended(
    rows: Sequence[Sequence[float]], first: int, shares: Sequence[float]
) -> list[float]:
    """The sum of rows from the first on, each times its share."""
    found = [0.0] * len(rows[first])
    for row, share in zip(rows[first:], shares):
        for axis, number in enumerate(row):
            found[axis] += number * share
    return found


def repeats(geometry: geo.NurbsCurve | geo.NurbsSurface, index: int) -> list[int]:
    """A control point with those that follow it, a periodic curve or
    surface repeats its first points at its end."""
    if isinstance(geometry, geo.NurbsCurve):
        return _along(index, geometry.spans, geometry.degree, geometry.form)
    row = geometry.spans_v + geometry.degree_v
    u, v = divmod(index, row)
    along = _along(u, geometry.spans_u, geometry.degree_u, geometry.form_u)
    across = _along(v, geometry.spans_v, geometry.degree_v, geometry.form_v)
    found = []
    for a in along:
        for b in across:
            found.append(a * row + b)
    return found


def _along(index: int, spans: int, degree: int, form: int) -> list[int]:
    """The places a point has along one direction."""
    if form != 2:
        return [index]
    first = index % spans
    return [first, spans + first] if first < degree else [first]


def segment_length(points: list[list[float]], tolerance: float) -> float:
    """The length of a Bezier segment by Romberg's method as Maya works it
    out, up to where the last two estimates are nearer than a tolerance."""
    if len(points) == 2:
        start, end = projected(points)
        return distance(start, end)
    row = [(_speed(points, 0.0) + _speed(points, 1.0)) / 2]
    steps = 1
    while True:
        between = 0.0
        for step in range(steps):
            between += _speed(points, (step + 0.5) / steps)
        steps *= 2
        finer = [row[0] / 2 + between / steps]
        for level, coarse in enumerate(row, 1):
            finer.append((4**level * finer[-1] - coarse) / (4**level - 1))
        row = finer
        if len(row) > 2 and abs(row[-1] - row[-2]) < tolerance:
            return row[-1]
        if len(row) == _MOST_LEVELS:
            raise NotImplementedError("the length of a curve that turns sharply")


def _speed(points: list[list[float]], at: float) -> float:
    """How fast a Bezier segment runs at a place from 0 to 1."""
    degree = len(points) - 1
    while len(points) > 2:
        points = _halfway(points, at)
    place = _halfway(points, at)[0]
    squared = 0.0
    for axis in range(3):
        # The slope of a quotient, by the weight
        slope = points[1][axis] - points[0][axis]
        turn = points[1][3] - points[0][3]
        squared += ((slope - place[axis] / place[3] * turn) / place[3]) ** 2
    return degree * math.sqrt(squared)


def _halfway(points: list[list[float]], at: float) -> list[list[float]]:
    found = []
    for before, after in zip(points, points[1:]):
        found.append([a + (b - a) * at for a, b in zip(before, after)])
    return found
