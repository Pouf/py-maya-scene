"""The points a `deltaMush` gives, measured in Maya 2022 and 2025."""

from __future__ import annotations

import math
from typing import NamedTuple, Sequence

from ..binary.geometry import Mesh, border_edges, edges_of, faces_of
from .transforms import cross, distance, dot, unit

Point = Sequence[float]


class Settings(NamedTuple):
    """The attributes of a `deltaMush`, its scale in `displacement`."""

    iterations: int
    step: float
    pinned: bool
    displacement: float
    distance_weight: float
    inward: float
    outward: float


def _less(a: Point, b: Point) -> list[float]:
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


class Mush:
    """A mesh a `deltaMush` smooths. `corners` holds, by vertex, the vertices
    after and before it in each face it is in."""

    def __init__(
        self,
        rest: Sequence[Point],
        mesh: Mesh,
        settings: Settings,
    ) -> None:
        self.settings = settings
        self.rest = rest
        self.corners: list[list[tuple[int, int]]] = [[] for _ in rest]
        for loops in faces_of(mesh):
            if len(loops) > 1:
                raise NotImplementedError("a deltaMush of faces with holes")
            face = loops[0]
            for place, vertex in enumerate(face):
                after = face[(place + 1) % len(face)]
                self.corners[vertex].append((after, face[place - 1]))
        edges = edges_of(mesh)
        held = set()
        if settings.pinned:
            for edge in border_edges(mesh):
                held.update(edges[edge])
        self.around: list[tuple[list[int], list[float]] | None] = []
        near: list[list[int]] = [[] for _ in rest]
        for first, second in edges:
            near[first].append(second)
            near[second].append(first)
        for vertex, others in enumerate(near):
            if vertex in held or not others:
                self.around.append(None)
                continue
            weights = []
            for other in others:
                length = distance(rest[vertex], rest[other])
                if settings.distance_weight and not length:
                    raise NotImplementedError(
                        "a deltaMush by the length of an edge of 0"
                    )
                try:
                    weights.append(length**-settings.distance_weight)
                except OverflowError:
                    weights.append(math.inf)
            total = sum(weights)
            if not 0 < total < math.inf:
                raise NotImplementedError("a deltaMush with this distanceWeight")
            self.around.append((others, [weight / total for weight in weights]))

    def normal(self, points: Sequence[Point], vertex: int) -> list[float]:
        """The direction the faces around a vertex look at, the wide ones
        more."""
        here = points[vertex]
        x = y = z = 0.0
        for after, before in self.corners[vertex]:
            turn = cross(_less(points[after], here), _less(points[before], here))
            x, y, z = x + turn[0], y + turn[1], z + turn[2]
        return unit([x, y, z])

    def smoothed(self, points: Sequence[Point]) -> Sequence[Point]:
        """The points, each brought toward those an edge away."""
        settings = self.settings
        step = 0.9 * settings.step
        kept = settings.inward or settings.outward
        for _ in range(settings.iterations):
            result: list[Point] = []
            for vertex, around in enumerate(self.around):
                here = points[vertex]
                if around is None:
                    result.append(here)
                    continue
                x = y = z = 0.0
                for other, weight in zip(*around):
                    place = points[other]
                    x += weight * place[0]
                    y += weight * place[1]
                    z += weight * place[2]
                move = [
                    step * (x - here[0]),
                    step * (y - here[1]),
                    step * (z - here[2]),
                ]
                if kept:
                    normal = self.normal(points, vertex)
                    height = dot(move, normal)
                    height *= settings.inward if height < 0 else settings.outward
                    move = [a - height * b for a, b in zip(move, normal)]
                result.append([a + b for a, b in zip(here, move)])
            points = result
        return points

    def frame(self, points: Sequence[Point], vertex: int) -> list[list[float]]:
        """Three directions that follow the mesh at a vertex, the edge to the
        next vertex of its first face, the normal and the one across."""
        normal = self.normal(points, vertex)
        if not self.corners[vertex]:
            return []
        edge = _less(points[self.corners[vertex][0][0]], points[vertex])
        along = dot(edge, normal)
        edge = unit([a - along * b for a, b in zip(edge, normal)])
        return [edge, normal, cross(edge, normal)]

    def apply(self, points: Sequence[Point]) -> list[list[float]]:
        """The points smoothed, with what smoothing takes off the rest shape
        put back the way the mesh is turned."""
        smooth = self.smoothed(points)
        part = self.settings.displacement
        if not part or not self.settings.iterations:
            return [list(place) for place in smooth]
        flat = smooth if points is self.rest else self.smoothed(self.rest)
        result = []
        for vertex, place in enumerate(smooth):
            lost = _less(self.rest[vertex], flat[vertex])
            moved = list(place)
            there = self.frame(flat, vertex)
            for before, after in zip(there, self.frame(smooth, vertex)):
                size = part * dot(lost, before)
                for axis in range(3):
                    moved[axis] += size * after[axis]
            result.append(moved)
        return result
