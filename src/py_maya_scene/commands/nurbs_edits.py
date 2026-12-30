"""Commands that join, rebuild, fit and loft curves, rebuild surfaces and read
them, `attachCurve`, `rebuildCurve`, `fitBspline`, `loft`, `duplicateCurve`,
`rebuildSurface` and `pointOnSurface`, measured in Maya 2022 and 2025."""

from __future__ import annotations

import re
from itertools import combinations, product
from typing import TYPE_CHECKING, Any, NamedTuple, Sequence, Union

from ..binary import geometry as geo
from .components import components, holder_name, is_component
from .curve_edits import _flat, _one_shape, _rows, check_bare
from .edits import set_attr
from .flags import FAILED, check_flags, check_no_history, strings
from .geometry import _controls, points_of, stored
from .nurbs import basis, blended, homogeneous, projected, slope_basis
from .shape_edits import _transform_and_shape, shade
from .splines import (
    Spline,
    closed_through,
    fitted,
    lofted,
    matched,
    natural,
    rebuilt,
    rebuilt_rows,
    runs_back,
    simplified,
    uniform,
    unit,
)
from .transforms import (
    IDENTITY,
    cross,
    distance,
    inverse,
    multiply,
    parent_matrix,
    point,
    split,
    write,
)

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring

_ISOPARM = re.compile(
    r"(u|v)(n?)\[([-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?)\]"
)
# The degrees a curve or a surface can be rebuilt with
_DEGREES = (1, 2, 3, 5, 7)
_QUANTITIES = (
    "position",
    "normal",
    "normalizedNormal",
    "tangentU",
    "normalizedTangentU",
    "tangentV",
    "normalizedTangentV",
)
_Nurbs = Union[geo.NurbsCurve, geo.NurbsSurface]


class _Shape(NamedTuple):
    """A curve or a surface a command is given."""

    node: Node
    path: str
    geometry: _Nurbs
    # Its control points times their weights, with the tweaks
    points: list[list[float]]
    # Of the transform above it, in the world
    matrix: list[float]

    @property
    def rational(self) -> bool:
        return any(row[3] != 1 for row in self.points)

    def placed(self, matrix: Sequence[float]) -> list[list[float]]:
        """The points through a matrix."""
        found = []
        for x, y, z, w in self.points:
            place = point((x / w, y / w, z / w), matrix)
            found.append([number * w for number in place] + [w])
        return found

    def curve(self) -> geo.NurbsCurve:
        assert isinstance(self.geometry, geo.NurbsCurve)  # told by the type asked for
        return self.geometry

    def surface(self) -> geo.NurbsSurface:
        assert isinstance(self.geometry, geo.NurbsSurface)
        return self.geometry

    def ways(self) -> tuple[Spline, Spline]:
        """The two directions of a surface, u then v, as curves of no point."""
        surface = self.surface()
        return (
            Spline(surface.degree_u, surface.knots_u, [], surface.form_u == 2),
            Spline(surface.degree_v, surface.knots_v, [], surface.form_v == 2),
        )

    def rows(self, points: list[list[float]]) -> list[list[list[float]]]:
        """Points of a surface, a row along v for each u."""
        surface = self.surface()
        return _rows(points, surface.spans_v + surface.degree_v)

    def spline(self, points: list[list[float]] | None = None) -> Spline:
        curve = self.curve()
        degree, knots = curve.degree, curve.knots
        closed = curve.form == 2
        if not closed and not _clamped(knots, degree):
            raise NotImplementedError(f"{self.node.name}, a curve of loose ends")
        return Spline(degree, knots, points or self.points, closed)


def _clamped(knots: list[float], degree: int) -> bool:
    return knots[0] == knots[degree - 1] and knots[-degree] == knots[-1]


def _shape(wiring: Wiring, command: str, word: str, kind: str) -> _Shape:
    node, path = _one_shape(command, wiring, (word,), [], kind)
    found = stored(wiring, node)
    assert isinstance(found, (geo.NurbsCurve, geo.NurbsSurface))  # told by `kind`
    if isinstance(found, geo.NurbsSurface) and found.trim != b"N":
        raise NotImplementedError(f"{command} of {node.name}, which is trimmed")
    points = homogeneous(_controls(node, found))
    return _Shape(node, path, found, points, parent_matrix(wiring, path))


def _words(command: str, args: tuple[Any, ...], fewest: int) -> list[str]:
    words = strings(args)
    if len(words) < fewest:
        raise TypeError(
            f"Not enough objects for this command (expected at least {fewest})."
        )
    if fewest == 1 and len(words) > 1 and command != "rebuildCurve":
        raise TypeError("Too many objects or values.")
    return words


def _replaces(command: str, flags: dict[str, Any], history: bool) -> bool:
    """Whether a command changes the shape given, else it makes another."""
    if not flags.get("object", True):
        raise NotImplementedError(f"{command} without object")
    replaces = bool(flags.get("replaceOriginal", True))
    if flags.get("constructionHistory", history):
        raise NotImplementedError(f"{command} with history")
    return replaces


def _numbers(points: list[list[float]], rational: bool) -> list[float]:
    """The points of a `Spline` as a shape stores them."""
    if len(points[0]) == 3:
        return _flat(points)
    found = []
    for place, (*_, weight) in zip(projected(points), points):
        found += [*place, weight] if rational else place
    return found


def _curve(spline: Spline, rational: bool = False) -> geo.NurbsCurve:
    spans = len(spline.points) - spline.degree
    form = 2 if spline.closed else 0
    points = _numbers(spline.points, rational)
    knots = list(spline.knots)
    return geo.NurbsCurve(spline.degree, spans, form, rational, 3, knots, points)


def _surface(
    rows: list[list[list[float]]],
    u: tuple[int, int, list[float]],
    v: tuple[int, int, list[float]],
) -> geo.NurbsSurface:
    """A surface of rows of points along v, each way by its degree, its form
    and its knots."""
    (degree_u, form_u, knots_u), (degree_v, form_v, knots_v) = u, v
    spans = len(rows) - degree_u, len(rows[0]) - degree_v
    forms = form_u, form_v
    numbers = []
    for row in rows:
        numbers += _flat(row)
    return geo.NurbsSurface(
        degree_u, degree_v, *spans, *forms, False, 3, knots_u, knots_v, numbers, b"N"
    )


# What Maya sets on the shape of a new surface
_SURFACE_VALUES: tuple[tuple[Any, ...], ...] = (
    ("visibleInReflections", True),
    ("visibleInRefractions", True),
    ("collisionOffsetVelocityMultiplier[0]", 0.0, 1.0, 1),
    ("collisionDepthVelocityMultiplier[0]", 0.0, 1.0, 1),
    ("divisionsU", 0),
    ("divisionsV", 0),
    ("curvePrecision", 4),
    ("curvePrecisionShaded", 1),
)


def _made(
    wiring: Wiring,
    flags: dict[str, Any],
    default: str,
    geometry: _Nurbs,
    matrix: Sequence[float] = IDENTITY,
) -> str:
    """The name of a new transform with a shape, named `name` or after
    `default`."""
    names = wiring.names
    placed = {} if list(matrix) == IDENTITY else split(matrix, 0)
    kind = "nurbsCurve" if isinstance(geometry, geo.NurbsCurve) else "nurbsSurface"
    holder, shape = _transform_and_shape(names, lambda: wiring, flags, default, kind)
    name = names.name(shape)
    set_attr(wiring, (f"{name}.visibility",), {"keyable": False})
    if kind == "nurbsSurface":
        for plug, *values in _SURFACE_VALUES:
            set_attr(wiring, (f"{name}.{plug}", *values), {})
    shape.scene._set_geometry(shape, geometry)
    if placed:
        write(wiring, holder, placed)
    if kind == "nurbsSurface":
        shade(wiring, shape)
    return names.name(holder)


def _check_no_tags(command: str, shape: _Shape) -> None:
    if shape.geometry.sections:
        raise NotImplementedError(f"{command} of {shape.node.name}, which has tags")


def _replaced(command: str, wiring: Wiring, shape: _Shape, geometry: _Nurbs) -> None:
    check_bare(command, wiring, shape.node)
    _check_no_tags(command, shape)
    shape.node.scene._set_geometry(shape.node, geometry)


def _holder(wiring: Wiring, shape: _Shape) -> str:
    return holder_name(wiring.names, shape.node, shape.path)


# attachCurve


def _ends(points: list[list[float]]) -> tuple[Sequence[float], Sequence[float]]:
    first, last = projected([points[0], points[-1]])
    return first, last


# Gaps between the ends of curves taken as one
_SAME_GAP = 1e-10
# How far apart the points of a curve given twice may be, and the ends of one
# that closes
_SAME_CURVE = 1e-3
_SAME_END = 1e-6


def _near(a: list[list[float]], b: list[list[float]], limit: float) -> bool:
    """Whether two rows of points are the same within a distance."""
    if len(a) != len(b):
        return False
    pairs = zip(projected(a), projected(b))
    return all(distance(here, there) <= limit for here, there in pairs)


def _chained(ends: list[tuple[Sequence[float], Sequence[float]]]) -> list[int]:
    """The order curves are joined in, their numbers from 1, below 0 for one
    that runs backwards. Maya adds the closest to either end each time."""
    chain = [1]
    start, end = ends[0]
    left = list(range(1, len(ends)))
    while left:
        gaps = {}
        for index in left:
            pairs = product((start, end), ends[index])
            gaps[index] = [distance(here, there) for here, there in pairs]
        index = min(left, key=lambda index: min(gaps[index]))
        left.remove(index)
        closest = min(gaps[index])
        nearest = [gap - closest < _SAME_GAP for gap in gaps[index]]
        # Curves that are as close both ways are not turned
        alone = nearest.count(True) == 1
        if alone and (nearest[0] or nearest[1]):
            chain = [-number for number in reversed(chain)]
            start, end = end, start
        turned = alone and (nearest[1] or nearest[3])
        chain.append(-(index + 1) if turned else index + 1)
        end = ends[index][0 if turned else 1]
    if len(ends) > 2 and -1 in chain:
        chain = [-number for number in reversed(chain)]
    return chain


def _joined(splines: list[Spline]) -> Spline:
    """Curves of one degree in one, each from the end of the one before."""
    whole = splines[0]
    for spline in splines[1:]:
        # Its weights are scaled to meet the last one
        scale = whole.points[-1][3] / spline.points[0][3]
        points = [[number * scale for number in row] for row in spline.points]
        offset = whole.end - spline.start
        knots = [knot + offset for knot in spline.knots[spline.degree :]]
        whole = whole._replace(
            knots=whole.knots + knots, points=whole.points + points[1:]
        )
    return whole


def attach_curve(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[list[str], bool]:
    """One curve of several, each joined by its closest end. Returns the
    names Maya returns and whether the first curve was changed."""
    check_flags(
        "attachCurve",
        flags,
        (
            "constructionHistory",
            "replaceOriginal",
            "object",
            "name",
            "method",
            "keepMultipleKnots",
        ),
    )
    replaces = _replaces("attachCurve", flags, False)
    if flags.get("method") or not flags.get("keepMultipleKnots", True):
        raise NotImplementedError("attachCurve that blends or drops knots")
    words = _words("attachCurve", args, 2)
    given = [_shape(wiring, "attachCurve", word, "nurbsCurve") for word in words]
    # A curve named twice counts once
    shapes = list({shape.path: shape for shape in given}.values())
    first = shapes[0]
    periodic = any(shape.curve().form == 2 for shape in shapes)
    if len(shapes) < 2 or periodic:
        raise RuntimeError(FAILED.format("attachCurve"))
    if len({shape.spline().degree for shape in shapes}) > 1:
        raise NotImplementedError("attachCurve of curves of several degrees")
    placed = [shape.placed(shape.matrix) for shape in shapes]
    twice = any(_near(a, b, _SAME_CURVE) for a, b in combinations(placed, 2))
    if len(shapes) > 2 and len(given) > len(shapes):
        raise NotImplementedError("attachCurve of several curves, one named twice")
    if len(shapes) > 2 and twice:
        raise NotImplementedError("attachCurve of several curves, two of them alike")
    if twice:
        raise RuntimeError(
            "attachCurve1 (Attach Curve): cannot attach a curve to itself.\n"
            + FAILED.format("attachCurve")
        )
    loops = any(_near(points[:1], points[-1:], _SAME_GAP) for points in placed)
    if len(shapes) > 2 and loops:
        raise NotImplementedError(
            "attachCurve of several curves, one of which ends where it starts"
        )
    ends = [_ends(points) for points in placed]
    back = inverse(first.matrix)
    splines = []
    for number in _chained(ends):
        shape = shapes[abs(number) - 1]
        points = shape.points
        if shape is not first:
            points = shape.placed(multiply(shape.matrix, back))
        spline = shape.spline(points)
        splines.append(spline.turned() if number < 0 else spline)
    whole = _joined(splines)
    curve = _curve(whole, any(shape.rational for shape in shapes))
    if _near(whole.points[:1], whole.points[-1:], _SAME_END):
        curve = curve._replace(form=2 if whole.degree == 1 else 1)
    if replaces:
        _replaced("attachCurve", wiring, first, curve)
        return [_holder(wiring, shape) for shape in shapes], True
    default = f"{_holder(wiring, first).rpartition('|')[2]}attachedCurve"
    return [_made(wiring, flags, default, curve, first.matrix)], False


# rebuildCurve and rebuildSurface

_REBUILD_FLAGS = (
    "constructionHistory",
    "replaceOriginal",
    "object",
    "name",
    "rebuildType",
    "endKnots",
    "keepRange",
    "keepControlPoints",
    "keepTangents",
    "fitRebuild",
    "tolerance",
)


def _ranged(
    knots: list[float], degree: int, flags: dict[str, Any], own: Spline
) -> list[float]:
    """Knots on the range `keepRange` asks for, from 0 to 1, that of the
    shape rebuilt or from 0 to the number of spans."""
    kept = int(flags.get("keepRange", 1))
    spans = len(knots) - 2 * degree + 1
    ranges = {0: (0.0, 1.0), 1: (own.start, own.end), 2: (0.0, float(spans))}
    if kept not in ranges:
        raise NotImplementedError(f"a rebuild with keepRange {kept}")
    return Spline(degree, knots, []).ranged(*ranges[kept]).knots


def _count(flags: dict[str, Any], name: str, default: int, least: int) -> int:
    value = int(flags.get(name, default))
    if value < least:
        raise NotImplementedError(f"a rebuild with {name} {value}")
    return value


def _degree(flags: dict[str, Any], name: str) -> int:
    """The degree asked, 3 in place of one Maya does not make."""
    degree = int(flags.get(name, 3))
    return degree if degree in _DEGREES else 3


def _rebuild_replaces(command: str, flags: dict[str, Any]) -> bool:
    """`_replaces` for a rebuild, which has no history for a shape it
    changes."""
    if flags.get("rebuildType"):
        raise NotImplementedError(f"{command} with rebuildType {flags['rebuildType']}")
    if flags.get("replaceOriginal", True):
        flags = dict(flags, constructionHistory=False)
    return _replaces(command, flags, True)


def _kept_points(
    command: str, count: int, closed: bool, degree: int, flags: dict[str, Any]
) -> list[float]:
    """The knots of a shape that keeps its points in a direction and gets
    another degree. Its own range is not kept."""
    spans = count - degree
    if spans < 1:
        raise RuntimeError(FAILED.format(command))
    knots = uniform(degree, spans, closed)
    if flags.get("keepRange", 1):
        return knots
    return Spline(degree, knots, []).ranged(0.0, 1.0).knots


def _rebuilt_curve(shape: _Shape, flags: dict[str, Any]) -> geo.NurbsCurve:
    spline = shape.spline()
    degree = _degree(flags, "degree")
    if flags.get("keepControlPoints"):
        size = len(spline.points)
        # Maya drops the weights
        points = [list(place) for place in projected(spline.points)]
        knots = _kept_points("rebuildCurve", size, spline.closed, degree, flags)
        return _curve(Spline(degree, knots, points, spline.closed))
    # A knot the curve repeats inside starts one span
    spans = _count(flags, "spans", 4, 0) or len(spline.breaks()) - 1
    ends = _ends([spline.at(spline.start), spline.at(spline.end)])
    if degree == 1 and spans == 1:
        length = distance(*ends)
        if not length:
            raise NotImplementedError("rebuildCurve to a line of no length")
        line = [list(end) for end in ends]
        return _curve(Spline(1, [0.0, length], line))
    if flags.get("fitRebuild", True):
        made = fitted(spline, degree, spans)
    else:
        made = rebuilt(spline, degree, spans)
    knots = _ranged(made.knots, degree, flags, spline)
    return _curve(made._replace(knots=knots))


def rebuild_curve(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[list[str], bool]:
    """A curve with even spans, close to the one given, or with its points
    and another degree. Returns the names Maya returns and whether the curve
    given was changed."""
    handled = (*_REBUILD_FLAGS, "degree", "spans", "keepEndPoints")
    check_flags("rebuildCurve", flags, handled)
    replaces = _rebuild_replaces("rebuildCurve", flags)
    words = _words("rebuildCurve", args, 1)
    if not replaces and len(words) > 1:
        raise NotImplementedError("rebuildCurve of several curves into others")
    shapes = [_shape(wiring, "rebuildCurve", word, "nurbsCurve") for word in words]
    # Maya names every curve and changes the first alone
    made = _rebuilt_curve(shapes[0], flags)
    if not replaces:
        default = f"{_holder(wiring, shapes[0]).rpartition('|')[2]}rebuiltCurve"
        return [_made(wiring, flags, default, made, shapes[0].matrix)], False
    _replaced("rebuildCurve", wiring, shapes[0], made)
    return [_holder(wiring, shape) for shape in shapes], True


def _transposed(rows: list[list[list[float]]]) -> list[list[list[float]]]:
    return [list(column) for column in zip(*rows)]


def _rebuilt_surface(shape: _Shape, flags: dict[str, Any]) -> geo.NurbsSurface:
    surface = shape.surface()
    degrees = [_degree(flags, f"degree{way}") for way in "UV"]
    forms = surface.form_u, surface.form_v
    name = f"rebuildSurface of {shape.node.name}"
    knots = [surface.knots_u, surface.knots_v]
    if flags.get("keepControlPoints"):
        if any(forms):
            raise NotImplementedError(f"{name}, which is closed")
        count_u = surface.spans_u + surface.degree_u
        count_v = surface.spans_v + surface.degree_v
        degree_u, degree_v = degrees
        return surface._replace(
            knots_u=_kept_points("rebuildSurface", count_u, False, degree_u, flags),
            knots_v=_kept_points("rebuildSurface", count_v, False, degree_v, flags),
            degree_u=degree_u,
            degree_v=degree_v,
            spans_u=count_u - degree_u,
            spans_v=count_v - degree_v,
            points=_numbers(shape.points, surface.rational),
        )
    if flags.get("fitRebuild"):
        raise NotImplementedError("rebuildSurface with fitRebuild")
    if any(forms) or shape.rational:
        raise NotImplementedError(f"{name}, which is closed or rational")
    direction = int(flags.get("direction", 2))
    if not 0 <= direction <= 2:
        raise NotImplementedError(f"rebuildSurface -direction {direction}")
    before = surface.degree_u, surface.degree_v
    spans = [surface.spans_u, surface.spans_v]
    for way, (own, degree) in enumerate(zip(knots, before)):
        inside = own[degree - 1 : len(own) - degree + 1]
        if not _clamped(own, degree) or len(set(inside)) != len(inside):
            raise NotImplementedError(f"{name}, whose knots are repeated")
        if direction in (way, 2):
            spans[way] = _count(flags, f"spans{'UV'[way]}", 4, 0) or spans[way]
        else:
            degrees[way] = degree
    rows = shape.rows([list(place) for place in projected(shape.points)])
    corners = None
    if flags.get("keepCorners", True):
        corners = [[rows[0][0], rows[0][-1]], [rows[-1][0], rows[-1][-1]]]
    u, v = shape.ways()
    if direction != 0:
        wanted = degrees[1], spans[1]
        made_v, rows = rebuilt_rows(_transposed(rows), before[1], knots[1], wanted)
        rows = _transposed(rows)
        knots[1] = _ranged(made_v, degrees[1], flags, v)
    if direction != 1:
        wanted = degrees[0], spans[0]
        made_u, rows = rebuilt_rows(rows, before[0], knots[0], wanted, corners)
        knots[0] = _ranged(made_u, degrees[0], flags, u)
    elif corners is not None:
        for row, ends in zip((rows[0], rows[-1]), corners):
            row[0], row[-1] = ends
    return _surface(rows, (degrees[0], 0, knots[0]), (degrees[1], 0, knots[1]))


def rebuild_surface(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[list[str], bool]:
    """A surface with even spans close to the one given, along `direction`,
    or with its points and other degrees. Returns the name Maya returns and
    whether the surface given was changed."""
    handled = (
        *_REBUILD_FLAGS,
        "degreeU",
        "degreeV",
        "spansU",
        "spansV",
        "direction",
        "keepCorners",
    )
    check_flags("rebuildSurface", flags, handled)
    replaces = _rebuild_replaces("rebuildSurface", flags)
    (word,) = _words("rebuildSurface", args, 1)
    shape = _shape(wiring, "rebuildSurface", word, "nurbsSurface")
    # A new surface keeps them, a new curve does not
    _check_no_tags("rebuildSurface", shape)
    made = _rebuilt_surface(shape, flags)
    if replaces:
        _replaced("rebuildSurface", wiring, shape, made)
        return [_holder(wiring, shape)], True
    default = f"{_holder(wiring, shape).rpartition('|')[2]}rebuiltSurface"
    return [_made(wiring, flags, default, made, shape.matrix)], False


# fitBspline


def fit_bspline(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str]:
    """The name of a new cubic curve through the control points of a curve,
    with fewer spans when `tolerance` allows."""
    handled = ("name", "tolerance", "object", "replaceOriginal")
    check_no_history("fitBspline", flags, handled)
    if flags.get("replaceOriginal"):
        raise NotImplementedError("fitBspline in place of a curve")
    (word,) = _words("fitBspline", args, 1)
    shape = _shape(wiring, "fitBspline", word, "nurbsCurve")
    points = [list(place) for place in projected(shape.placed(shape.matrix))]
    own = shape.spline()
    tolerance = 0.1
    if "tolerance" in flags:
        units = shape.node.scene.units
        tolerance = float(flags["tolerance"]) * units.size("linear")
    made = simplified(points, tolerance)
    made = made.ranged(own.start, own.end)
    return [_made(wiring, flags, "fitBsplineCurve", _curve(made))]


# loft


def _end_form(first: list[list[float]], last: list[list[float]]) -> int:
    """The form of a surface that ends in one way with these points, closed
    when they are the same."""
    return int(all(distance(a, b) < 1e-9 for a, b in zip(first, last)))


def loft(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> list[str]:
    """The name of a new surface through curves."""
    handled = (
        "name",
        "object",
        "uniform",
        "close",
        "degree",
        "sectionSpans",
        "range",
        "polygon",
        "autoReverse",
        "reverseSurfaceNormals",
    )
    check_no_history("loft", flags, handled)
    if flags.get("polygon"):
        raise NotImplementedError("loft that makes a mesh")
    words = strings(args)
    if len(words) < 2:
        raise RuntimeError(
            "loft command needs at least 2 curves.\n" + FAILED.format("loft")
        )
    shapes = [_shape(wiring, "loft", word, "nurbsCurve") for word in words]
    if any(shape.rational for shape in shapes):
        raise NotImplementedError("loft of rational curves")
    splines = [shape.spline(shape.placed(shape.matrix)) for shape in shapes]
    if len({(spline.degree, spline.closed) for spline in splines}) > 1:
        # Maya opens the closed ones when they are of several kinds
        splines = [spline.opened() for spline in splines]
    closed = splines[0].closed
    if flags.get("autoReverse", True):
        for index in range(1, len(splines)):
            if runs_back(splines[index - 1], splines[index]):
                splines[index] = splines[index].turned()
    splines = matched(splines)
    along = splines[0]
    rows = []
    for spline in splines:
        rows.append([list(place) for place in projected(spline.points)])
    degree = int(flags.get("degree", 3))
    if degree not in (1, 2, 3):
        raise NotImplementedError(f"loft of degree {degree}")
    # Maya goes straight between the curves with degree 2 too
    degree = 3 if degree == 3 else 1
    # The points a closed curve repeats count for a loft of degree 1 only
    repeated = along.degree if closed and degree > 1 else 0
    if repeated:
        rows = [row[:-repeated] for row in rows]
    knots, rows = lofted(
        rows,
        degree,
        max(1, int(flags.get("sectionSpans", 1))),
        bool(flags.get("uniform")),
        bool(flags.get("close")),
    )
    rows = [row + row[:repeated] for row in rows]
    if not _clamped(knots, degree):
        form = 2
    else:
        # Closed too when it ends where it starts
        form = _end_form(rows[0], rows[-1])
    form_along = 2 if closed else 0
    if not closed and (degree == 1 or len(splines) > 2):
        form_along = _end_form([row[0] for row in rows], [row[-1] for row in rows])
    u, v = (degree, form, knots), (along.degree, form_along, along.knots)
    if flags.get("reverseSurfaceNormals"):
        u, v = v, u
        rows = _transposed(rows)
    return [_made(wiring, flags, "loftedSurface", _surface(rows, u, v))]


# polyToCurve


def _edges_given(
    wiring: Wiring, args: tuple[Any, ...], selected: bool
) -> tuple[Node, str, list[int]]:
    """The edges of the one mesh `polyToCurve` is given or finds selected."""
    words = strings(args)
    if len(words) > 1 and not selected:
        raise TypeError("Too many objects or values.")
    whole = [word for word in words if not is_component(wiring.names, word)]
    asked = list(components(wiring, [word for word in words if word not in whole]))
    if not words or (whole and asked) or len({part.path for part in asked}) > 1:
        raise TypeError("Error retrieving default arguments")
    for word in whole:
        wiring.names.one(word)
    edges: set[int] = set()
    for part in asked:
        if part.kind == "e" and part.node.type == "mesh":
            edges.update(part.picked)
    if not edges:
        raise RuntimeError("No polygon edges selected.")
    return asked[0].node, asked[0].path, sorted(edges)


def _row_of(edges: list[tuple[int, int]]) -> list[int]:
    """The vertices of the edges in a row with the first one. The first
    vertex comes last too when they close."""
    left = list(edges)
    row = sorted(left.pop(0))
    turned = False
    while row[0] != row[-1]:
        near = [ends for ends in left if row[-1] in ends]
        if near:
            left.remove(near[0])
            start, end = near[0]
            row.append(end if start == row[-1] else start)
        elif turned:
            break
        else:
            turned = True
            row.reverse()
    return row


def poly_to_curve(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any], selected: bool
) -> str:
    """The name of a new curve through the vertices of edges in a row, in the
    world."""
    handled = ("conformToSmoothMeshPreview", "degree", "form", "name")
    check_no_history("polyToCurve", flags, handled)
    degree = flags.get("degree", 3)
    form = flags.get("form", 2)
    if degree not in (1, 3) or form not in (0, 1, 2):
        raise NotImplementedError(f"polyToCurve of degree {degree} and form {form}")
    if flags.get("name") == "":
        raise NotImplementedError("polyToCurve with an empty name")
    node, path, edges = _edges_given(wiring, args, selected)
    if flags.get("conformToSmoothMeshPreview", True):
        if node.attr("displaySmoothMesh").value == 2:
            raise NotImplementedError(f"polyToCurve of {node.name}, which shows smooth")
    mesh = stored(wiring, node)
    assert isinstance(mesh, geo.Mesh)  # told by the type of the shape
    ends = []
    for edge in edges:
        start, end = mesh.edges[edge * 2 : edge * 2 + 2]
        ends.append((start & ~geo.HARD, end))
    row = _row_of(ends)
    places = points_of(node, mesh, True)
    matrix = parent_matrix(wiring, path)
    points = [point(places[vertex], matrix) for vertex in row]
    spans = len(points) - 1
    closed = form == 1 or (form == 2 and row[0] == row[-1])
    knots = [float(place) for place in range(spans + 1)]
    if closed:
        # The first and the last points meet halfway
        points[0] = [(a + b) / 2 for a, b in zip(points[0], points[-1])]
        points[-1] = points[0]
    if degree == 1:
        spline = Spline(1, knots, points, closed)
    elif closed:
        knots = [-2.0, -1.0, *knots, spans + 1.0, spans + 2.0]
        (spline,) = closed_through([points[:-1]], knots)
    else:
        spline = natural(knots, points)
    return _made(wiring, flags, "polyToCurve", _curve(spline))


# Points and curves on a surface


def _check_there(wiring: Wiring, word: str) -> None:
    """Refuse a component of a node that is not there, by its whole word."""
    owner, _, component = word.partition(".")
    if component and not wiring.names.find(owner):
        raise ValueError(f"No object matches name: {word}")


def duplicate_curve(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str]:
    """The name of a new curve along an isoparm of a surface, `srf.u[0.5]`,
    in the world, or of a copy of a curve, in its own space."""
    check_no_history("duplicateCurve", flags, ("name", "object", "range", "local"))
    if flags.get("local"):
        raise NotImplementedError("duplicateCurve under the surface")
    (word,) = _words("duplicateCurve", args, 1)
    owner, _, component = word.partition(".")
    _check_there(wiring, word)
    if not component:
        shape = _shape(wiring, "duplicateCurve", word, "nurbsCurve")
        points = _numbers(shape.points, shape.curve().rational)
        curve = shape.curve()._replace(points=points, sections=b"")
        return [_made(wiring, flags, "duplicatedCurve", curve)]
    match = _ISOPARM.fullmatch(component)
    if match is None:
        if re.fullmatch(r"[uv]n?\[[^\[\]*:]*\]", component):
            raise TypeError(f"Object {word} is invalid")
        raise RuntimeError(FAILED.format("duplicateCurve"))
    node, _ = wiring.names.one(owner)
    kinds = [node.type, *(child.type for child in node.children)]
    if "nurbsSurface" not in kinds and not (
        "nurbsCurve" in kinds and match.group(1) == "u"
    ):
        raise ValueError(f"No object matches name: {word}")
    shape = _shape(wiring, "duplicateCurve", owner, "nurbsSurface")
    surface = shape.surface()
    rows = shape.rows(shape.placed(shape.matrix))
    u, v = shape.ways()
    across, along = (u, v) if match.group(1) == "u" else (v, u)
    if across is v:
        rows = _transposed(rows)
    value = float(match.group(3))
    if match.group(2):
        # A share of the range
        value = across.start + (across.end - across.start) * value
    if across.start == across.end:
        raise NotImplementedError(f"duplicateCurve of {word}, on no range")
    first, shares = basis(across.knots, across.degree, len(rows), value)
    points = [blended(list(column), first, shares) for column in zip(*rows)]
    curve = _curve(along._replace(points=points), surface.rational)
    form = surface.form_v if across is u else surface.form_u
    return [_made(wiring, flags, "duplicatedCurve", curve._replace(form=form))]


def point_on_surface(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[float]:
    """Where a surface is in the world at `parameterU` and `parameterV`, or
    its normal or a tangent there."""
    handled = ("parameterU", "parameterV", "turnOnPercentage", *_QUANTITIES)
    check_no_history("pointOnSurface", flags, handled, usual=False)
    asked = [name for name in _QUANTITIES if flags.get(name)] or ["position"]
    if len(asked) > 1:
        raise NotImplementedError("pointOnSurface of several values")
    (word,) = _words("pointOnSurface", args, 1)
    _check_there(wiring, word)
    if is_component(wiring.names, word):
        raise NotImplementedError(f"pointOnSurface of {word}")
    shape = _shape(wiring, "pointOnSurface", word, "nurbsSurface")
    if shape.rational:
        raise NotImplementedError("pointOnSurface of a rational surface")
    u, v = shape.ways()
    places = []
    for way, name in ((u, "parameterU"), (v, "parameterV")):
        value = float(flags.get(name, 0.0))
        width = way.end - way.start
        if flags.get("turnOnPercentage"):
            value = way.start + width * value
        elif not way.start <= value <= way.end:
            if not way.closed:
                return [0.0, 0.0, 0.0]
            value = way.start + (value - way.start) % width
        places.append(value)
    rows = shape.rows(shape.placed(shape.matrix))

    def shared(way: Spline, slope: bool, count: int, place: float) -> Any:
        if way.start == way.end:
            if slope:
                raise NotImplementedError("a tangent along a surface of no length")
            return 0, [1.0]
        return (slope_basis if slope else basis)(way.knots, way.degree, count, place)

    def there(slope_u: bool, slope_v: bool) -> list[float]:
        first, shares = shared(v, slope_v, len(rows[0]), places[1])
        column = [blended(row, first, shares) for row in rows]
        first, shares = shared(u, slope_u, len(rows), places[0])
        return blended(column, first, shares)[:3]

    # Maya gives unit vectors in the scene's unit too
    linear = shape.node.scene.units.size("linear")
    if asked[0] == "position":
        found = there(False, False)
    elif asked[0].endswith("ormal"):
        way = cross(there(True, False), there(False, True))
        if distance(way, (0.0, 0.0, 0.0)) < 1e-12:
            raise NotImplementedError("the normal at a pole of a surface")
        found = unit(way)
    else:
        found = there(asked[0].endswith("U"), asked[0].endswith("V"))
        if asked[0].startswith("normalized"):
            found = unit(found)
    return [number / linear for number in found]
