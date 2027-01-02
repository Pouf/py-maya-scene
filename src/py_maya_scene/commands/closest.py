"""The point of a mesh or of a curve closest to a place, and the point of a
mesh at some UVs. Measured in Maya 2022 and 2025."""

from __future__ import annotations

import math
from typing import Callable, NamedTuple, Sequence

from ..binary import geometry as geo
from .nurbs import basis, blended, slope_basis, span_ends
from .polygons import _cut
from .transforms import between, cross, distance, dot, face_vector

# How many places of each span of a curve are tried first, and how near two
# places may be as far before Maya's pick of one is not known
_STEPS = 32
_AS_NEAR = 1e-9
# Triangles as thin as this, by the square of their sine, have no area
_FLAT = 1e-12
_SAME_POINT = 1e-6
# How many triangles are tried one by one
_FEW = 8
# How far out of a triangle some UVs still count as on its edge
_ON_EDGE = 1e-6


class OnMesh(NamedTuple):
    """A point of a mesh, the face it is on, the places in that face of the
    three corners around it and the share of each."""

    point: list[float]
    face: int
    corners: tuple[int, int, int]
    shares: Sequence[float]


def vertex_places(mesh: geo.Mesh) -> list[list[float]]:
    points = mesh.points
    return [list(points[at : at + 3]) for at in range(0, len(points), 3)]


def face_vertices(mesh: geo.Mesh) -> list[list[int]]:
    """The vertices of each face, those with holes refused."""
    found = []
    for number, loops in enumerate(geo.faces_of(mesh)):
        if len(loops) > 1:
            raise NotImplementedError(f"the triangles of face {number}, with holes")
        found.append(loops[0])
    return found


def _triangles(
    points: list[list[float]], vertices: list[int], number: int
) -> Sequence[tuple[int, int, int]]:
    """The triangles of a face by the places of its corners."""
    if len(vertices) == 3:
        return ((0, 1, 2),)
    if len(vertices) > 4:
        raise NotImplementedError(f"the triangles of face {number}, no quad")
    return _cut([points[vertex] for vertex in vertices])


def _on_sides(place: Sequence[float], corners: list[list[float]]) -> list[float]:
    """The shares of three corners in the point of their sides closest to a
    place."""
    best = (float("inf"), [1.0, 0.0, 0.0])
    for start, end in ((0, 1), (0, 2), (1, 2)):
        side = between(corners[start], corners[end])
        length = dot(side, side)
        share = 0.0
        if length:
            share = dot(side, between(corners[start], place)) / length
            share = min(max(share, 0.0), 1.0)
        shares = [0.0, 0.0, 0.0]
        shares[start], shares[end] = 1.0 - share, share
        best = min(best, (distance(blended(corners, 0, shares), place), shares))
    return best[1]


def _on_triangle(
    place: Sequence[float], a: list[float], b: list[float], c: list[float]
) -> Sequence[float]:
    """The shares of three corners in the point of their triangle closest to
    a place, by the side of each edge and corner the place is on."""
    along, across = between(a, b), between(a, c)
    area = cross(along, across)
    if dot(area, area) <= _FLAT * dot(along, along) * dot(across, across):
        return _on_sides(place, [a, b, c])
    away = between(a, place)
    d1, d2 = dot(along, away), dot(across, away)
    if d1 <= 0 and d2 <= 0:
        return 1.0, 0.0, 0.0
    away = between(b, place)
    d3, d4 = dot(along, away), dot(across, away)
    if d3 >= 0 and d4 <= d3:
        return 0.0, 1.0, 0.0
    third = d1 * d4 - d3 * d2
    if third <= 0 <= d1 and d3 <= 0:
        share = d1 / (d1 - d3)
        return 1.0 - share, share, 0.0
    away = between(c, place)
    d5, d6 = dot(along, away), dot(across, away)
    if d6 >= 0 and d5 <= d6:
        return 0.0, 0.0, 1.0
    second = d5 * d2 - d1 * d6
    if second <= 0 <= d2 and d6 <= 0:
        share = d2 / (d2 - d6)
        return 1.0 - share, 0.0, share
    first = d3 * d6 - d5 * d4
    if first <= 0 and d4 >= d3 and d5 >= d6:
        share = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return 0.0, 1.0 - share, share
    whole = first + second + third
    return first / whole, second / whole, third / whole


class _Cut(NamedTuple):
    """A triangle of a face, the places in the face of its corners, where
    they are and the box around them."""

    face: int
    corners: tuple[int, int, int]
    places: list[list[float]]
    low: list[float]
    high: list[float]


def _cut_at(
    face: int, corners: tuple[int, int, int], places: list[list[float]]
) -> _Cut:
    ways = list(zip(*places))
    return _Cut(
        face, corners, places, [min(way) for way in ways], [max(way) for way in ways]
    )


class _Box(NamedTuple):
    """The box of some triangles, with them or the boxes they are split in."""

    low: list[float]
    high: list[float]
    cuts: list[_Cut]
    halves: list[_Box]


def _boxed(cuts: list[_Cut]) -> _Box:
    low = [min(way) for way in zip(*[cut.low for cut in cuts])]
    high = [max(way) for way in zip(*[cut.high for cut in cuts])]
    if len(cuts) <= _FEW:
        return _Box(low, high, cuts, [])
    axis = max(range(3), key=lambda axis: high[axis] - low[axis])
    cuts = sorted(cuts, key=lambda cut: cut.low[axis] + cut.high[axis])
    half = len(cuts) // 2
    return _Box(low, high, [], [_boxed(cuts[:half]), _boxed(cuts[half:])])


def _beyond(box: _Box, place: Sequence[float]) -> float:
    """How far a place is from a box."""
    inside = []
    for low, high, along in zip(box.low, box.high, place):
        inside.append(min(max(along, low), high))
    return distance(inside, place)


def _search(
    box: _Box, place: Sequence[float], measure: Callable[[_Cut], float], slack: float
) -> float:
    """The least of what `measure` gives for the triangles of a box, which
    it is asked for all those within `slack` of it."""
    least = float("inf")
    boxes = [(0.0, box)]
    while boxes:
        away, box = boxes.pop()
        if away > least + slack:
            continue
        halves = [(_beyond(half, place), half) for half in box.halves]
        boxes += sorted(halves, key=lambda half: half[0], reverse=True)
        for cut in box.cuts:
            least = min(least, measure(cut))
    return least


def _bulges(places: list[list[float]]) -> bool:
    """Whether a face has no inner corner."""
    whole = face_vector(places)
    for index, place in enumerate(places):
        after = places[(index + 1) % len(places)]
        turn = cross(between(places[index - 1], place), between(place, after))
        if dot(turn, whole) < 0:
            return False
    return True


def _polygon_shares(places: list[list[float]], place: list[float]) -> list[float]:
    """The share each corner of a face has in a point of it, by the angles at
    the corner over the square of its distance."""
    found = []
    for index, corner in enumerate(places):
        toward = between(corner, place)
        away = dot(toward, toward)
        if not away:
            return [float(other == index) for other in range(len(places))]
        angles = 0.0
        for other in (places[index - 1], places[(index + 1) % len(places)]):
            side = between(corner, other)
            turn = cross(toward, side)
            if not any(turn):
                raise NotImplementedError("a point on the line of a side of its face")
            angles += dot(toward, side) / math.sqrt(dot(turn, turn))
        found.append(angles / away)
    total = sum(found)
    return [share / total for share in found]


class Triangles:
    """A mesh cut in triangles. Its corners can be elsewhere than its points,
    in the world or in UVs, each at the one of `points` that `faces` tell."""

    def __init__(
        self,
        mesh: geo.Mesh,
        points: list[list[float]] | None = None,
        faces: list[list[int]] | None = None,
    ) -> None:
        own = vertex_places(mesh)
        self.faces = face_vertices(mesh)
        placed, numbers = points or own, faces or self.faces
        self.places = [[placed[number] for number in face] for face in numbers]
        cuts = []
        for face, vertices in enumerate(self.faces):
            for corners in _triangles(own, vertices, face):
                places = [self.places[face][corner] for corner in corners]
                cuts.append(_cut_at(face, corners, places))
        if not cuts:
            raise NotImplementedError("the closest point of a mesh with no face")
        self.box = _boxed(cuts)

    def nearest(self, place: Sequence[float]) -> list[OnMesh]:
        """The point closest to a place, on each of the faces that share
        it."""
        near: list[tuple[float, OnMesh]] = []

        def measure(cut: _Cut) -> float:
            a, b, c = cut.places
            shares = _on_triangle(place, a, b, c)
            found = blended(cut.places, 0, shares)
            away = distance(found, place)
            near.append((away, OnMesh(found, cut.face, cut.corners, shares)))
            return away

        least = _search(self.box, place, measure, _AS_NEAR)
        near = [entry for entry in near if entry[0] < least + _AS_NEAR]
        near.sort(key=lambda entry: (entry[1].face, entry[1].corners))
        best = [near[0][1]]
        for away, spot in near[1:]:
            if distance(spot.point, best[0].point) <= _SAME_POINT:
                best.append(spot)
            elif away != near[0][0]:
                # Maya's pick then follows its rounding
                raise NotImplementedError("a mesh as near a place at several points")
        return best

    def spread(self, spot: OnMesh) -> list[tuple[int, float]]:
        """The vertices of the face a point found is on, each with the share
        it has in the point. One with an inner corner only has those of the
        triangle."""
        vertices = self.faces[spot.face]
        places = self.places[spot.face]
        size = len(vertices)
        for corner, share in zip(spot.corners, spot.shares):
            others = [other for other in spot.corners if other != corner]
            if share < _AS_NEAR and (others[1] - others[0]) % size in (1, size - 1):
                # On a side of the face
                break
        else:
            if size > 3 and _bulges(places):
                return list(zip(vertices, _polygon_shares(places, spot.point)))
        return list(zip(self.around(spot), spot.shares))

    def around(self, spot: OnMesh) -> list[int]:
        """The vertices of the triangle a point found is on."""
        return [self.faces[spot.face][corner] for corner in spot.corners]


def closest_vertices(
    points: Sequence[list[float]], places: Sequence[Sequence[float]]
) -> list[int]:
    """The point closest to each place, the first of several as near."""
    box = _boxed([_cut_at(n, (0, 0, 0), [point]) for n, point in enumerate(points)])
    return [_closest(box, place) for place in places]


def _closest(box: _Box, place: Sequence[float]) -> int:
    lengths: dict[int, float] = {}

    def measure(cut: _Cut) -> float:
        lengths[cut.face] = distance(cut.places[0], place)
        return lengths[cut.face]

    least = _search(box, place, measure, 0.0)
    return min(number for number, length in lengths.items() if length == least)


def flat(mesh: geo.Mesh, position: int) -> tuple[list[list[int]], list[list[float]]]:
    """The UVs around each face of a mesh in one of its sets, and the UVs of
    the set as places."""
    name, uvs, ids = mesh.uv_sets[position]
    if not ids or min(ids) < 0:
        raise NotImplementedError(f"the UV set {name} of a mesh, which lacks some")
    found = [[ids[corner] for corner in corners] for corners in geo.corners_of(mesh)]
    return found, [[*uvs[at : at + 2], 0.0] for at in range(0, len(uvs), 2)]


def uv_places(mesh: geo.Mesh, position: int) -> list[list[float]]:
    """Where each vertex of a mesh is in the UVs of a set, those on a seam
    refused."""
    corners, uvs = flat(mesh, position)
    found: list[list[float]] = [[]] * (len(mesh.points) // 3)
    for vertices, numbers in zip(face_vertices(mesh), corners):
        for vertex, number in zip(vertices, numbers):
            if found[vertex] and found[vertex] != uvs[number]:
                raise NotImplementedError("the UV of a vertex on a seam")
            found[vertex] = uvs[number]
    if not all(found):
        raise NotImplementedError("the UV of a vertex of no face")
    return found


def _out_of(numbers: list[float], wanted: float) -> bool:
    """Whether a number is too far from others to be between them."""
    low, high = min(numbers), max(numbers)
    margin = 2 * _ON_EDGE * (high - low)
    return not low - margin <= wanted <= high + margin


def mesh_at(mesh: geo.Mesh, u: float, v: float) -> tuple[OnMesh, list[float]] | None:
    """The point of a mesh at some UVs, on the last face that has them, with
    the way U grows along that face. None where no face has them."""
    if len(mesh.uv_sets) > 1:
        raise NotImplementedError("the point at some UVs of a mesh with several sets")
    points = vertex_places(mesh)
    _, uvs, ids = mesh.uv_sets[0] if mesh.uv_sets else ("", [], [])
    first = 0
    found = None
    for number, vertices in enumerate(face_vertices(mesh)):
        places = ids[first : first + len(vertices)]
        first += len(vertices)
        if len(places) < len(vertices) or min(places) < 0:
            continue
        across = [uvs[2 * place] for place in places]
        up = [uvs[2 * place + 1] for place in places]
        if _out_of(across, u) or _out_of(up, v):
            continue
        for corners in _triangles(points, vertices, number):
            a, b, c = [uvs[2 * places[k] : 2 * places[k] + 2] for k in corners]
            size = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
            if not size:
                continue
            second = ((u - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (v - a[1])) / size
            third = ((b[0] - a[0]) * (v - a[1]) - (u - a[0]) * (b[1] - a[1])) / size
            shares = (1.0 - second - third, second, third)
            if min(shares) < -_ON_EDGE:
                continue
            around = [points[vertices[corner]] for corner in corners]
            along, across = between(around[0], around[1]), between(around[0], around[2])
            way = []
            for x, y in zip(along, across):
                way.append((x * (c[1] - a[1]) - y * (b[1] - a[1])) / size)
            found = OnMesh(blended(around, 0, shares), number, corners, shares), way
            break
    return found


def nearest_on_curve(
    curve: geo.NurbsCurve, points: list[list[float]], place: Sequence[float]
) -> float:
    """The parameter of a curve through control points `points` closest to a
    place, the last of a corner."""
    knots, degree, count = curve.knots, curve.degree, len(points)

    def away(value: float) -> float:
        first, shares = basis(knots, degree, count, value)
        return distance(blended(points, first, shares), place)

    def turning(value: float) -> float:
        """Below zero where the curve comes nearer, above where it leaves."""
        first, shares = basis(knots, degree, count, value)
        here = blended(points, first, shares)
        first, shares = slope_basis(knots, degree, count, value)
        return dot(blended(points, first, shares), between(place, here))

    tried = []
    ends = span_ends(knots, degree, curve.spans)
    for start, end in zip(ends, ends[1:]):
        for step in range(_STEPS):
            tried.append(start + (end - start) * step / _STEPS)
    tried.append(ends[-1])
    lengths = [away(value) for value in tried]
    found = []
    for at, length in enumerate(lengths):
        low, high = max(at - 1, 0), min(at + 1, len(tried) - 1)
        if length > lengths[low] or length > lengths[high]:
            continue
        before, after = tried[low], tried[high]
        # A corner or an end is nearest as it is, a place between is searched
        for _ in range(100):
            middle = (before + after) / 2
            if turning(middle) < 0:
                before = middle
            else:
                after = middle
        best = min((after, tried[at]), key=away)
        found.append((away(best), best))
    found.sort()
    least, best = found[0]
    for length, value in found[1:]:
        if length - least < _AS_NEAR and abs(value - best) > _AS_NEAR:
            raise NotImplementedError("a curve as near a place at several points")
    return best


def heading(
    curve: geo.NurbsCurve, points: list[list[float]], value: float
) -> list[float]:
    """The way a curve through control points runs at a parameter."""
    first, shares = slope_basis(curve.knots, curve.degree, len(points), value)
    return blended(points, first, shares)
