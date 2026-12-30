"""`reverseCurve`, `closeCurve`, `reverseSurface` and `arclen`, on the points
and knots shapes store, measured in Maya 2022 and 2025."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from ..binary import geometry as geo
from .components import holder_name
from .flags import check_flags, strings
from .geometry import (
    _controls,
    _shape_named,
    has_history,
    stored,
)
from .nurbs import bezier, homogeneous
from .transforms import parent_matrix, point

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring

# The steps a span is cut in to measure it
_STEPS = 64


def _one_shape(
    command: str, wiring: Wiring, args: tuple[Any, ...], selected: list[str], kind: str
) -> tuple[Node, str]:
    """The one curve or surface named, or selected with no name given, with
    its path."""
    words = strings(args)
    for word in words:
        wiring.names.one(word)
    if len(words) > 1:
        raise TypeError("Too many objects or values.")
    if not words and len(selected) != 1:
        raise TypeError("Error retrieving default arguments")
    node, path = wiring.names.one((words or selected)[0])
    shapes = {child.type for child in node.children if child._is_shape}
    if node.type != kind and kind not in shapes:
        raise RuntimeError(f"Command {command} failed. Open Script Editor for details.")
    return _shape_named(wiring.names, path)


def _check(command: str, wiring: Wiring, shape: Node, flags: dict[str, Any]) -> None:
    """Refuse what Maya does with more than the points and knots of a shape."""
    check_flags(
        command,
        flags,
        ("constructionHistory", "replaceOriginal", "direction", "preserveShape"),
    )
    name = f"{command} of {shape.name}"
    if flags.get("replaceOriginal") in (False, 0):
        raise NotImplementedError(f"{command} into another shape")
    if has_history(wiring, shape):
        # Maya adds a node to the history
        raise NotImplementedError(f"{name}, which has history")
    if shape.attr("cp")._element_indices():
        raise NotImplementedError(f"{name}, which has tweaks")


def _mirrored(knots: list[float]) -> list[float]:
    ends = knots[0] + knots[-1]
    return [ends - knot for knot in reversed(knots)]


def _rows(points: list[float], size: int) -> list[list[float]]:
    return [points[start : start + size] for start in range(0, len(points), size)]


def _flat(rows: list[list[float]]) -> list[float]:
    numbers = []
    for row in rows:
        numbers += row
    return numbers


def _curve_changed(
    command: str,
    wiring: Wiring,
    args: tuple[Any, ...],
    selected: list[str],
    flags: dict[str, Any],
) -> list[str]:
    shape, path = _one_shape(command, wiring, args, selected, "nurbsCurve")
    _check(command, wiring, shape, flags)
    found = stored(wiring, shape)
    assert isinstance(found, geo.NurbsCurve)  # told by the type of the shape
    if found.sections:
        raise NotImplementedError(f"{command} of {shape.name}, which has tags")
    if command == "reverseCurve":
        rows = _rows(found.points, found.dimension + found.rational)
        rows.reverse()
        changed = found._replace(knots=_mirrored(found.knots), points=_flat(rows))
    elif found.form == 2:
        changed = _opened(found)
    else:
        if found.degree > 1 and flags.get("preserveShape", 1):
            raise NotImplementedError("closeCurve with preserveShape")
        changed = _closed(found)
    shape.scene._set_geometry(shape, changed)
    return [holder_name(wiring.names, shape, path)]


def _closed(curve: geo.NurbsCurve) -> geo.NurbsCurve:
    """A curve made periodic, its first points repeated at the end. The spans
    added are as wide as those beside them, or the narrower of the first and
    the last."""
    degree = curve.degree
    inside = curve.knots[degree - 1 : degree + curve.spans]
    widths = [b - a for a, b in zip(inside, inside[1:])]
    first, last = widths[0], widths[-1]
    if degree > 2:
        widths += [last, *[min(first, last)] * (degree - 2), first]
    else:
        widths += [min(first, last)] * degree
    knots = [inside[0]]
    for width in widths + widths[: degree - 1]:
        knots.append(knots[-1] + width)
    for index in range(1, degree):
        knots.insert(0, knots[0] - widths[-index])
    size = curve.dimension + curve.rational
    points = curve.points + curve.points[: degree * size]
    return curve._replace(spans=len(widths), form=2, knots=knots, points=points)


def _opened(curve: geo.NurbsCurve) -> geo.NurbsCurve:
    """A periodic curve without the spans that close it, its knots clamped."""
    degree = curve.degree
    spans = curve.spans - degree
    if spans < 1:
        raise NotImplementedError("closeCurve of a periodic curve of few spans")
    inside = curve.knots[degree - 1 : degree + spans]
    knots = [inside[0]] * (degree - 1) + inside + [inside[-1]] * (degree - 1)
    size = curve.dimension + curve.rational
    points = curve.points[: curve.spans * size]
    return curve._replace(spans=spans, form=0, knots=knots, points=points)


def reverse_curve(
    wiring: Wiring, args: tuple[Any, ...], selected: list[str], flags: dict[str, Any]
) -> list[str]:
    """Turn a curve end for end in its shape."""
    return _curve_changed("reverseCurve", wiring, args, selected, flags)


def close_curve(
    wiring: Wiring, args: tuple[Any, ...], selected: list[str], flags: dict[str, Any]
) -> list[str]:
    """Close a curve in its shape, or open one that is closed."""
    return _curve_changed("closeCurve", wiring, args, selected, flags)


def reverse_surface(
    wiring: Wiring, args: tuple[Any, ...], selected: list[str], flags: dict[str, Any]
) -> list[str]:
    """Turn a surface around in its shape, along u with `direction` 0, v with
    1 and both with 2, or put u in place of v with 3."""
    shape, path = _one_shape("reverseSurface", wiring, args, selected, "nurbsSurface")
    _check("reverseSurface", wiring, shape, flags)
    direction = int(flags.get("direction", 0))
    if not 0 <= direction <= 3:
        raise NotImplementedError(f"reverseSurface -direction {direction}")
    found = stored(wiring, shape)
    assert isinstance(found, geo.NurbsSurface)  # told by the type of the shape
    if found.sections or found.trim != b"N":
        raise NotImplementedError(
            f"reverseSurface of {shape.name}, which is trimmed or has tags"
        )
    count = found.spans_v + found.degree_v
    points = _rows(found.points, found.dimension + found.rational)
    rows = [points[start : start + count] for start in range(0, len(points), count)]
    if direction == 3:
        rows = [list(column) for column in zip(*rows)]
        found = found._replace(
            degree_u=found.degree_v,
            degree_v=found.degree_u,
            spans_u=found.spans_v,
            spans_v=found.spans_u,
            form_u=found.form_v,
            form_v=found.form_u,
            knots_u=found.knots_v,
            knots_v=found.knots_u,
        )
    if direction in (0, 2):
        rows.reverse()
        found = found._replace(knots_u=_mirrored(found.knots_u))
    if direction in (1, 2):
        for row in rows:
            row.reverse()
        found = found._replace(knots_v=_mirrored(found.knots_v))
    numbers = []
    for row in rows:
        numbers += _flat(row)
    shape.scene._set_geometry(shape, found._replace(points=numbers))
    return [holder_name(wiring.names, shape, path)]


def arclen(
    wiring: Wiring, args: tuple[Any, ...], selected: list[str], flags: dict[str, Any]
) -> float:
    """The length of a curve in the world. Maya's own is within a ten
    thousandth of it."""
    check_flags("arclen", flags, ("constructionHistory",))
    if flags.get("constructionHistory"):
        raise NotImplementedError("arclen with history")
    shape, path = _one_shape("arclen", wiring, args, selected, "nurbsCurve")
    found = stored(wiring, shape)
    assert isinstance(found, geo.NurbsCurve)  # told by the type of the shape
    matrix = parent_matrix(wiring, path)
    controls = []
    for x, y, z, weight in _controls(shape, found):
        place = point((x, y, z), matrix)
        controls.append((place[0], place[1], place[2], weight))
    degree = found.degree
    points = bezier(found.knots, homogeneous(controls), degree)
    length = 0.0
    for start in range(0, len(points) - 1, degree):
        length += _segment_length(points[start : start + degree + 1])
    return length / shape.scene.units.size("linear")


def _segment_length(points: list[list[float]]) -> float:
    """The length of a Bezier segment, by Simpson's rule."""
    total = 0.0
    for step in range(_STEPS + 1):
        weight = 1 if step in (0, _STEPS) else 4 if step % 2 else 2
        total += weight * _speed(points, step / _STEPS)
    return total / (3 * _STEPS)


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
