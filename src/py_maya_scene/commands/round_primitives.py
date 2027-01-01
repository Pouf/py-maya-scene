"""Cylinders and cones as Maya builds them, rings of points around y."""

from __future__ import annotations

import math
from typing import NamedTuple

from ..ascii.values import face_words
from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity as single
from .component_names import ranges
from .primitives import Tag, _Direction, _side, _steps, _turned, plain_mesh


class _Layout(NamedTuple):
    """Where `createUVs` puts the UVs of the caps and those of the side."""

    middle: float
    wide: float
    tall: float
    bottom: float
    top: float
    left: float
    width: float
    low: float
    height: float
    # Where the middles of the caps stand, with the caps when not given
    centers: tuple[float, float] | None = None


# Maya moves the caps of one layout right by a quarter of a pixel in 133
_ASIDE = single(0.5 + 0.25 / 133)
_CYLINDER_UVS = {
    1: _Layout(0.5, 0.5, 0.5, -0.5, 1.5, 0.0, 1.0, 0.0, 1.0),
    2: _Layout(_ASIDE, 0.5, 0.125, 0.125, 0.875, 0.0, 1.0, 0.25, 0.5),
    3: _Layout(0.5, 0.15625, 0.15625, 0.15625, 0.84375, 0.375, 0.25, 0.3125, 0.375),
}
# What `createUVs` 3 gave a cylinder up to Maya 2022, its side a little over
# its top cap
_OLD_UVS = _CYLINDER_UVS[3]._replace(height=50 / 133, centers=(0.15, 0.8375))
_CONE_UVS = {
    1: _Layout(0.5, 0.5, 0.5, -0.5, 0.0, 0.0, 1.0, 0.0, 1.0),
    2: _Layout(_ASIDE, 0.5, 0.25, 0.25, 0.0, 0.0, 1.0, 0.5, 0.5),
    3: _Layout(0.5, 0.25, 0.25, 0.25, 0.0, 0.25, 0.5, 0.5, 0.5),
}


def _check(
    command: str, radius: float, height: float, counts: tuple[int, int, int], uvs: int
) -> None:
    around, high, caps = counts
    if radius <= 0 or height <= 0 or around < 3 or high < 1 or caps < 0:
        raise NotImplementedError(f"{command} of no size or too few subdivisions")
    if uvs not in (0, 1, 2, 3):
        raise NotImplementedError(f"{command} with createUVs {uvs}")


def _ring(radius: float, y: float, around: int) -> list[_Direction]:
    """The points of a ring of the side, the last one along x. Maya turns
    step by step in 32 bit floats."""
    step = single(single(2 * math.pi) / around)
    across, along = single(math.cos(step)), single(math.sin(step))
    x, z = 1.0, 0.0
    ring = []
    for _ in range(around):
        ring.append((single(radius * x), y, single(radius * z)))
        x, z = (
            single(single(x * across) - single(z * along)),
            single(single(z * across) + single(x * along)),
        )
    return ring[::-1]


def _cap(
    radius: float, y: float, around: int, count: int, rounded: float
) -> list[list[_Direction]]:
    """The rings inside a cap from its middle out. A round one stands out by
    its radius, up or down as `rounded` is 1 or -1."""
    rings = []
    sizes = _steps(0.0, radius / max(count, 1), count)
    for index in range(1, count):
        if not rounded:
            rings.append(_ring(sizes[index], y, around))
            continue
        angle = math.pi / 2 * index / count
        size = single(math.sin(angle))
        out = single(y + rounded * radius * math.cos(angle))
        ring = []
        for k in reversed(range(around)):
            turn = 2 * math.pi * k / around
            x = single(radius * single(math.cos(turn)))
            z = single(radius * single(math.sin(turn)))
            ring.append((single(x * size), out, single(z * size)))
        rings.append(ring)
    return rings


def cylinder(
    radius: float,
    height: float,
    counts: tuple[int, int, int],
    rounded: bool,
    uvs: int,
    axis: _Direction,
    year: int,
) -> tuple[geo.Mesh, list[Tag]]:
    """The mesh of `polyCylinder`, sizes in centimetres, and its tags, as the
    Maya of `year` makes them."""
    _check("polyCylinder", radius, height, counts, uvs)
    around, high, caps = counts
    radius, height = single(radius), single(height)
    half = single(height / 2)
    out = 1.0 if rounded else 0.0
    rings = _cap(radius, -half, around, caps, -out)
    first = len(rings)
    rings += [_ring(radius, y, around) for y in _side(height, high)]
    last = len(rings) - 1
    rings += reversed(_cap(radius, half, around, caps, out))
    peak = half + (radius if rounded else 0.0)
    poles = [-peak, peak] if caps else []
    layout = _CYLINDER_UVS.get(uvs)
    if layout is not None and uvs == 3 and year < 2025:
        if year > 2022:
            raise NotImplementedError("polyCylinder with createUVs 3 in this Maya")
        layout = _OLD_UVS
    return _revolved(rings, poles, (first, last), rounded, layout, axis, False)


def cone(
    radius: float,
    height: float,
    counts: tuple[int, int, int],
    rounded: bool,
    uvs: int,
    axis: _Direction,
    year: int,
) -> tuple[geo.Mesh, list[Tag]]:
    """The mesh of `polyCone`, sizes in centimetres, and its tags, the same in
    every Maya."""
    _check("polyCone", radius, height, counts, uvs)
    around, high, caps = counts
    radius, height = single(radius), single(height)
    half = single(height / 2)
    rings = _cap(radius, -half, around, caps, -1.0 if rounded else 0.0)
    first = len(rings)
    sizes = _steps(radius, -radius / high, high - 1)
    for size, y in zip(sizes, _steps(-half, height / high, high - 1)):
        rings.append(_ring(size, y, around))
    low = -half - (radius if rounded else 0.0)
    poles = [low, half] if caps else [half]
    layout = _CONE_UVS.get(uvs)
    return _revolved(rings, poles, (first, len(rings) - 1), rounded, layout, axis, True)


def _revolved(
    rings: list[list[_Direction]],
    poles: list[float],
    sides: tuple[int, int],
    rounded: bool,
    layout: _Layout | None,
    axis: _Direction,
    pointed: bool,
) -> tuple[geo.Mesh, list[Tag]]:
    """A mesh of rings of points from the bottom up, then the points at its
    poles. `sides` are the first and last rings of its side, which ends in a
    point when `pointed`."""
    around = len(rings[0])
    places = [place for ring in rings for place in ring]
    places += [(0.0, single(y), 0.0) for y in poles]
    first, last = sides
    edges: list[int] = []

    def edge(start: int, end: int, smooth: bool) -> int:
        edges.extend((start if smooth else start | geo.HARD, end))
        return len(edges) // 2 - 1

    # Edges are smooth where the faces they part turn by less than 30 degrees
    flat = around > 12
    rims = {first} if pointed else {first, last}
    circles = []
    for ring in range(len(rings)):
        start = ring * around
        smooth = ring not in rims or (rounded and not pointed)
        circles.append(
            [edge(start + k, start + (k + 1) % around, smooth) for k in range(around)]
        )
    upright = []
    for ring in range(len(rings) - 1):
        start = ring * around
        # Maya leaves those of a cone with no ring in its cap smooth
        bare = pointed and not first
        smooth = flat or bare or not first <= ring < last
        upright.append(
            [edge(start + k, start + around + k, smooth) for k in range(around)]
        )
    below = len(rings) * around
    capped = len(poles) == 2
    lower = [edge(below, k, True) for k in range(around)] if capped else []
    above, top = below + len(poles) - 1, (len(rings) - 1) * around
    upper = []
    if capped or pointed:
        upper = [edge(top + k, above, flat or not pointed) for k in range(around)]
    faces: list[int] = []
    for ring in range(len(rings) - 1):
        for k in range(around):
            following = (k + 1) % around
            loop = [
                circles[ring][k],
                upright[ring][following],
                -1 - circles[ring + 1][k],
                -1 - upright[ring][k],
            ]
            faces += face_words([loop])
    if capped:
        for k in range(around):
            loop = [-1 - circles[0][k], -1 - lower[k], lower[(k + 1) % around]]
            faces += face_words([loop])
    else:
        faces += face_words([[-1 - circles[0][k] for k in reversed(range(around))]])
    if upper:
        for k in range(around):
            loop = [circles[-1][k], upper[(k + 1) % around], -1 - upper[k]]
            faces += face_words([loop])
    else:
        faces += face_words([list(circles[-1])])
    spread: list[float] = []
    ids = [-1] * len(faces)
    if layout is not None:
        caps = first + 1 if capped else 0
        spread, ids = _uvs(layout, around, caps, last - first, pointed)
    tags = _tags(around, sides, len(rings), capped, pointed)
    points = _turned(places, axis)
    return plain_mesh(points, edges, faces, spread, ids, tags), tags


def _tags(
    around: int, sides: tuple[int, int], rings: int, capped: bool, pointed: bool
) -> list[Tag]:
    """The component tags of a cylinder or a cone."""
    first, last = (ring * around for ring in sides)
    quads = (rings - 1) * around
    fan = around if capped else 1
    low = [*range(first), *range(quads, quads + fan)]
    high = [*range(last, quads), *range(quads + fan, quads + 2 * fan)]
    side = list(range(first, last))
    if pointed:
        side += range(quads + fan, quads + fan + around)
        return [("bottom", ranges("f", low)), ("sides", ranges("f", side))]
    points = rings * around
    poles = ([points], [points + 1]) if capped else ([], [])
    below, above = range(first, first + around), range(last, last + around)
    return [
        ("bottom", ranges("f", low)),
        ("bottomRing", ranges("e", list(below))),
        ("cylBottomCap", ranges("vtx", [*range(first + around), *poles[0]])),
        ("cylBottomRing", ranges("vtx", list(below))),
        ("cylSides", ranges("vtx", list(range(first, last + around)))),
        ("cylTopCap", ranges("vtx", [*range(last, points), *poles[1]])),
        ("cylTopRing", ranges("vtx", list(above))),
        ("sides", ranges("f", side)),
        ("top", ranges("f", high)),
        ("topRing", ranges("e", list(above))),
    ]


def _disk(layout: _Layout, center: float, share: float, around: int) -> list[float]:
    """The UVs of a ring of a cap."""
    found: list[float] = []
    for x, _, z in _ring(1.0, 0.0, around):
        u = single(layout.middle + single(single(layout.wide * share) * x))
        v = single(center + single(single(layout.tall * share) * z))
        found += [u, v]
    return found


def _uvs(
    layout: _Layout, around: int, caps: int, high: int, pointed: bool
) -> tuple[list[float], list[int]]:
    """The UVs of a cylinder or a cone and which one each corner of its faces
    takes, its points having `caps` rings in each cap and `high` rows of quads
    on its side."""
    inner = max(caps - 1, 0)
    rows = high + 1
    spread: list[float] = []
    shares = [(index + 1) / max(caps, 1) for index in range(inner)]
    for share in [*shares, 1.0]:
        spread += _disk(layout, layout.bottom, share, around)
    steps = high + 1 if pointed else high
    for row, v in enumerate(_steps(layout.low, layout.height / steps, high)):
        narrow = 1 - row / steps if pointed else 1.0
        left = layout.left + layout.width * (1 - narrow) / 2
        for u in _steps(left, layout.width * narrow / around, around):
            spread += [u, v]
    if not pointed:
        for share in [1.0, *reversed(shares)]:
            spread += _disk(layout, layout.top, share, around)
    side = (inner + 1) * around
    above = side + rows * (around + 1)
    ids: list[int] = []
    for ring in range(inner):
        for k in range(around):
            start, following = ring * around, (k + 1) % around
            ids += [start + k, start + following]
            ids += [start + around + following, start + around + k]
    for row in range(high):
        for k in range(around):
            start = side + row * (around + 1) + k
            ids += [start, start + 1, start + around + 2, start + around + 1]

    def over(ring: int, k: int) -> int:
        """The UV of a point of the top cap, which faces the other way."""
        return above + ring * around + (around - 2 - k) % around

    if not pointed:
        for ring in range(inner):
            for k in range(around):
                following = (k + 1) % around
                ids += [over(ring, k), over(ring, following)]
                ids += [over(ring + 1, following), over(ring + 1, k)]
    poles = len(spread) // 2
    below, over_top = layout.centers or (layout.bottom, layout.top)
    if caps:
        middle = 0.5 if pointed else layout.middle
        spread += [middle, below]
        for k in range(around):
            ids += [(k + 1) % around, k, poles]
    else:
        ids += [0, *reversed(range(1, around))]
    if pointed:
        spread += [0.5, layout.low + layout.height]
        top = side + high * (around + 1)
        for k in range(around):
            ids += [top + k, top + k + 1, poles + (1 if caps else 0)]
    elif caps:
        spread += [layout.middle, over_top]
        for k in range(around):
            ids += [over(inner, k), over(inner, (k + 1) % around), poles + 1]
    else:
        ids += [over(0, k) for k in range(around)]
    return spread, ids


SHAPES = {"polyCylinder": cylinder, "polyCone": cone}
