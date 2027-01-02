"""Meshes divided and smoothed. Measured in Maya 2022 and 2025."""

from __future__ import annotations

from itertools import chain
from typing import TYPE_CHECKING, NamedTuple

from ..binary.scene_chunks import float32_or_infinity as single
from .polygons import Corner, Draft, Edge, Edited, Face

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ..binary import geometry as geo


class _Net(NamedTuple):
    """Places and how faces join them, those of vertices or of UVs."""

    places: list[list[float]]
    edges: list[tuple[int, int]]
    # The places and the edges around each face
    faces: list[list[int]]
    walks: list[list[int]]

    def divided(self, smoothed: bool) -> list[list[list[float]]]:
        """Where the places go, and the places in the middle of the edges and
        of the faces."""
        middles = [_mean(self.places[item] for item in face) for face in self.faces]
        users: list[list[int]] = [[] for _ in self.edges]
        for number, walk in enumerate(self.walks):
            for edge in walk:
                users[edge].append(number)
        halves = []
        for start, end in self.edges:
            halves.append(_mean([self.places[start], self.places[end]]))
        if not smoothed:
            return [self.places, halves, middles]
        borders = set()
        spokes: list[list[int]] = [[] for _ in self.places]
        for number, (start, end) in enumerate(self.edges):
            spokes[start].append(number)
            spokes[end].append(number)
            if len(users[number]) != 2:
                borders.update((start, end))
        moved = list(self.places)
        around: list[list[int]] = [[] for _ in self.places]
        for number, face in enumerate(self.faces):
            for item in face:
                around[item].append(number)
        for item, place in enumerate(self.places):
            if item in borders or not around[item]:
                continue
            count = len(around[item])
            face_mean = _mean(middles[number] for number in around[item])
            edge_mean = _mean(halves[number] for number in spokes[item])
            total = []
            for axis, value in enumerate(place):
                change = face_mean[axis] + 2 * edge_mean[axis] + (count - 3) * value
                total.append(change / count)
            moved[item] = total
        for number, (start, end) in enumerate(self.edges):
            if len(users[number]) == 2:
                corners = [self.places[start], self.places[end]]
                corners += [middles[face] for face in users[number]]
                halves[number] = _mean(corners)
        return [moved, halves, middles]


def _mean(places: Iterable[list[float]]) -> list[float]:
    listed = list(places)
    return [sum(axis) / len(listed) for axis in zip(*listed)]


def _numbers(places: list[list[float]]) -> list[float]:
    return [single(value) for value in chain(*places)]


def smooth(mesh: geo.Mesh, divisions: int, smooth_uvs: bool) -> Edited:
    """The mesh with each face cut in one face per corner, the places inside
    its borders smoothed."""
    draft = Draft(mesh)
    if mesh.edge_creases or mesh.vertex_creases:
        raise NotImplementedError("a smoothing of creases")
    if any(len(face.loops) > 1 for face in draft.faces):
        raise NotImplementedError("a smoothing of faces with holes")
    if any(len(faces) > 2 for faces in draft.users()):
        raise NotImplementedError("a smoothing of edges of several faces")
    walked = [(corner.edge, corner.back) for corner in draft.corners()]
    if len(set(walked)) < len(walked):
        raise NotImplementedError("a smoothing of faces that look opposite ways")
    layers = []
    for size, sets in ((2, mesh.uv_sets), (4, mesh.colour_sets)):
        for one in sets:
            values, ids = one[-2:]
            places = [values[i : i + size] for i in range(0, len(values), size)]
            layers.append((places, list(ids) or [-1] * len(mesh.faces)))
    count = len(mesh.uv_sets)
    for _ in range(divisions):
        for number, (places, ids) in enumerate(layers):
            if number < count:
                layers[number] = _uvs_divided(draft, places, ids, smooth_uvs)
            else:
                layers[number] = _colours_divided(draft, places, ids)
        _divide(draft)
    uv_sets = []
    for one, (places, ids) in zip(mesh.uv_sets, layers):
        uv_sets.append((one[0], _numbers(places), ids))
    colour_sets = []
    for shown, (places, ids) in zip(mesh.colour_sets, layers[count:]):
        colour_sets.append((*shown[:2], _numbers(places), ids))
    draft.points = [[single(value) for value in place] for place in draft.points]
    draft.mesh = mesh._replace(uv_sets=uv_sets, colour_sets=colour_sets)
    # No normal stays locked
    return draft.edited([])


def _divide(draft: Draft) -> None:
    """Divide the faces of a mesh once."""
    users = draft.users()
    faces = [[draft.start(c) for c in face.loops[0]] for face in draft.faces]
    walks = [[corner.edge for corner in face.loops[0]] for face in draft.faces]
    ends = [(edge.start, edge.end) for edge in draft.edges]
    moved, halves, middles = _Net(draft.points, ends, faces, walks).divided(True)
    first_half = len(moved)
    first_middle = first_half + len(halves)
    draft.points = [*moved, *halves, *middles]
    draft.vertices += [-1] * (len(halves) + len(middles))
    edges = []
    for number, (start, end, _, source) in enumerate(draft.edges):
        half = first_half + number
        for a, b in ((start, half), (half, end)):
            edges.append(Edge(a, b, len(users[number]) < 2, source))
    made = []
    count = 0
    for number, face in enumerate(draft.faces):
        loop = face.loops[0]
        spokes = len(edges)
        for corner in loop:
            middle = first_middle + number
            edges.append(Edge(middle, first_half + corner.edge, False, -1))
        for place in _corners(len(loop)):
            before, corner = loop[place - 1], loop[place]
            walked = [
                (2 * before.edge + (not before.back), before.back),
                (2 * corner.edge + corner.back, corner.back),
                (spokes + place, True),
                (spokes + (place - 1) % len(loop), False),
            ]
            corners = []
            for edge, back in walked:
                corners.append(Corner(edge, back, count))
                count += 1
            made.append(Face([corners], face.source))
    draft.edges = edges
    draft.faces = made


def _corners(count: int) -> list[int]:
    """The corners of a face in the order its new faces come."""
    return [*range(1, count), 0]


def _uvs_divided(
    draft: Draft, places: list[list[float]], ids: list[int], smoothed: bool
) -> tuple[list[list[float]], list[int]]:
    """The UVs of a mesh divided once, and those of its corners."""
    faces = []
    walks = []
    edges: dict[tuple[int, tuple[int, int]], int] = {}
    ends: list[tuple[int, int]] = []
    for face in draft.faces:
        around = [ids[corner.source] for corner in face.loops[0]]
        if -1 in around:
            around = []
        walk = []
        for place, item in enumerate(around):
            other = around[(place + 1) % len(around)]
            corner = face.loops[0][place]
            pair = (other, item) if corner.back else (item, other)
            # Two faces share it when each end of their edge has one UV
            key = (corner.edge, pair)
            if key not in edges:
                edges[key] = len(ends)
                ends.append(pair)
            walk.append(edges[key])
        faces.append(around)
        walks.append(walk)
    mapped = [face for face in faces if face]
    net = _Net(places, ends, mapped, [walk for walk in walks if walk])
    moved, halves, middles = net.divided(smoothed)
    first_half = len(moved) + len(middles)
    found: list[int] = []
    middle = len(moved)
    for face, around, walk in zip(draft.faces, faces, walks):
        for place in _corners(len(face.loops[0])):
            if not around:
                found += [-1] * 4
                continue
            before, after = walk[place - 1], walk[place]
            found += [first_half + before, around[place], first_half + after, middle]
        middle += bool(around)
    return [*moved, *middles, *halves], found


def _colours_divided(
    draft: Draft, places: list[list[float]], ids: list[int]
) -> tuple[list[list[float]], list[int]]:
    """The colours of a mesh divided once, each face with its own."""
    made: list[list[float]] = []
    found: list[int] = []
    for face in draft.faces:
        around = [ids[corner.source] for corner in face.loops[0]]
        count = len(around)
        if -1 in around:
            found += [-1] * 4 * count
            continue
        first = len(made)
        colours = [places[item] for item in around]
        made += colours
        made += [_mean(colours)] * count
        halves = []
        for place in range(count):
            half = _mean([colours[place], colours[(place + 1) % count]])
            halves += [half, half]
        made += halves
        for order, place in enumerate(_corners(count)):
            before = first + 2 * count + 2 * ((place - 1) % count) + 1
            after = first + 2 * count + 2 * place
            found += [before, first + place, after, first + count + order]
    return made, found
