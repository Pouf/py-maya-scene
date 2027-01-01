"""Faces and edges of a mesh extruded. Measured in Maya 2022 and 2025."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from ..binary.scene_chunks import float32_or_infinity as single
from .mesh_queries import Roots
from .polygons import (
    Corner,
    Draft,
    Edge,
    Edited,
    Face,
    length_between,
    locked_normals,
    look,
    looks,
    point_placed,
    soften,
    soften_draft,
    turned,
    vertex_normals,
    with_sets,
)
from .transforms import IDENTITY, between, cross, dot, inverse, unit

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from ..binary import geometry as geo
    from .polygons import Items


class Extrusion(NamedTuple):
    """What is asked of an extrusion."""

    push: float
    offset: float
    divisions: int
    angle: float
    together: bool


class _Layer(NamedTuple):
    """The UVs or the colours of a set."""

    values: list[float]
    size: int
    # The number of the one each corner has, -1 for none
    ids: list[int]

    def copy(self, number: int) -> int:
        """Add a copy of an item, and give its number."""
        first = self.size * number
        self.values.extend(self.values[first : first + self.size])
        return len(self.values) // self.size - 1


class _Grown:
    """A mesh that gets vertices, edges and faces after its own, worked out in
    the world."""

    def __init__(self, mesh: geo.Mesh, matrix: Sequence[float]) -> None:
        draft = Draft(mesh)
        self.draft = draft
        self._matrix = matrix
        if matrix != IDENTITY:
            draft.points = [point_placed(place, matrix) for place in draft.points]
        self.normals = locked_normals(mesh, draft)
        # How many corners there are
        self.count = len(mesh.faces)
        self.layers: list[_Layer] = []
        # The mesh follows the layers
        draft.mesh = with_sets(mesh, self._layered)

    def _layered(self, values: list[float], size: int, ids: list[int]) -> Items:
        layer = _Layer(list(values), size, list(ids) or [-1] * self.count)
        self.layers.append(layer)
        return layer.values, layer.ids

    def vertex(self, like: int) -> int:
        """Add a vertex where another is."""
        self.draft.points.append(list(self.draft.points[like]))
        self.draft.vertices.append(-1)
        return len(self.draft.points) - 1

    def edge(self, start: int, end: int, hard: bool, source: int = -1) -> int:
        self.draft.edges.append(Edge(start, end, hard, source))
        return len(self.draft.edges) - 1

    def face(self, walked: list[tuple[int, bool]], source: int) -> list[Corner]:
        """Add a face like another, with no UVs or colours yet."""
        loop = []
        for edge, back in walked:
            loop.append(Corner(edge, back, self.count))
            self.count += 1
            self.normals.append(None)
        self.draft.faces.append(Face([loop], source))
        return loop

    def edited(self, first: int, angle: float) -> Edited:
        """The mesh once its faces from `first` on have their edges soft or
        hard by an angle."""
        for layer in self.layers:
            layer.ids.extend([-1] * (self.count - len(layer.ids)))
        chosen = set()
        for face in self.draft.faces[first:]:
            for corner in face.loops[0]:
                chosen.add(corner.edge)
        for number, users in enumerate(self.draft.users()):
            if len(users) < 2:
                chosen.add(number)
        # Past half a turn the angle comes back
        angle = abs((angle + 180.0) % 360.0 - 180.0)
        if any(self.normals):
            # Corners share those the mesh keeps by its edges before the angle
            made = self.draft.edited(self.normals)
            made = made._replace(mesh=soften(made.mesh, chosen, angle).mesh)
        else:
            soften_draft(self.draft, chosen, angle)
            made = self.draft.edited(self.normals)
        if self._matrix == IDENTITY:
            return made
        back = inverse(self._matrix)
        points: list[float] = []
        for place in self.draft.points:
            points += point_placed(place, back)
        return made._replace(mesh=made.mesh._replace(points=points))


def _moved(place: list[float], by: Sequence[float]) -> None:
    for axis in range(3):
        place[axis] = single(place[axis] + by[axis])


def _is_open(users: list[tuple[int, Corner]]) -> bool:
    """Whether Maya takes an edge as one of a single face, which it does with
    one its two faces walk the same way."""
    if len(users) == 2:
        return users[0][1].back == users[1][1].back
    return len(users) < 2


def _shared(draft: Draft) -> list[list[int]]:
    """The faces of each edge, none for an open edge of two faces."""
    found = []
    for users in draft.users():
        open_faces = len(users) == 2 and _is_open(users)
        found.append([] if open_faces else [face for face, _ in users])
    return found


def _patches(draft: Draft, chosen: list[int]) -> list[list[int]]:
    """Faces in groups that share edges, by their lowest face."""
    joined = Roots(len(draft.faces))
    firsts: dict[int, int] = {}
    for number in chosen:
        for corner in draft.faces[number].loops[0]:
            joined.join(firsts.setdefault(corner.edge, number), number)
    groups = joined.groups()
    return [groups[number] for number in chosen if number in groups]


def _turned_copy(grown: _Grown, number: int, held: list[dict[int, int]]) -> None:
    """Add a copy of a face that looks the other way. `held` gives the copy of
    each UV and colour already made, by layer."""
    loop = turned(grown.draft.faces[number].loops[0])
    first = grown.count
    grown.face([(corner.edge, corner.back) for corner in loop], number)
    for place, corner in enumerate(loop):
        normal = grown.normals[corner.source]
        if normal is not None:
            grown.normals[first + place] = [-axis for axis in normal]
    for layer, copies in zip(grown.layers, held):
        items = []
        for source in sorted(corner.source for corner in loop):
            item = layer.ids[source]
            if item >= 0 and item not in copies:
                copies[item] = layer.copy(item)
            items.append(copies[item] if item >= 0 else -1)
        # Maya turns those of the first copy only, the UVs of the faces before
        # the others come later
        if len(layer.ids) == first:
            items[1:] = reversed(items[1:])
        layer.ids.extend(items)


class _Rows:
    """The vertices a patch of faces or of edges grows, by the one they start
    from."""

    def __init__(self, grown: _Grown, divisions: int) -> None:
        self._grown = grown
        self._divisions = divisions
        self.vertices: dict[int, list[int]] = {}
        self._risers: dict[int, list[int]] = {}

    def grow(self, vertex: int) -> None:
        if vertex in self.vertices:
            return
        row = [self._grown.vertex(vertex) for _ in range(self._divisions)]
        risers = []
        before = vertex
        for number in row:
            risers.append(self._grown.edge(before, number, True))
            before = number
        self.vertices[vertex] = row
        self._risers[vertex] = risers

    def faces(self, corner: Corner, source: int) -> int:
        """Add the faces that grow from an edge, walked as in a corner, and
        give the last edge."""
        edge = self._grown.draft.edges[corner.edge]
        lower = corner.edge
        for row in range(self._divisions):
            upper = self._grown.edge(
                self.vertices[edge.start][row], self.vertices[edge.end][row], False
            )
            starts = self._risers[edge.start][row]
            ends = self._risers[edge.end][row]
            if corner.back:
                walked = [(lower, True), (starts, False), (upper, False), (ends, True)]
            else:
                walked = [(lower, False), (ends, False), (upper, True), (starts, True)]
            self._grown.face(walked, source)
            lower = upper
        return lower


def extrude_faces(
    mesh: geo.Mesh,
    chosen: Collection[int] | None,
    asked: Extrusion,
    matrix: Sequence[float],
) -> Edited:
    """The mesh with faces pushed along their normals in the world, their
    borders followed by new faces. Faces side by side stay joined when they go
    together."""
    push, _, divisions, angle, together = asked
    grown = _Grown(mesh, matrix)
    draft = grown.draft
    before = len(draft.faces)
    faces = list(range(before)) if chosen is None else sorted(chosen)
    for number in faces:
        if len(draft.faces[number].loops) > 1:
            raise NotImplementedError("an extrusion of a face with holes")
    vectors = looks(draft)
    users = _shared(draft)
    picked = set(faces)
    sides = set()
    for number in faces:
        for corner in draft.faces[number].loops[0]:
            around = users[corner.edge]
            if len(around) > 2:
                raise NotImplementedError("an extrusion at an edge of several faces")
            alone = len(around) < 2 or not set(around) <= picked
            if alone or not together:
                sides.add(corner.source)
    whole = together and len(faces) == before
    if whole:
        held: list[dict[int, int]] = [{} for _ in grown.layers]
        for number in faces:
            _turned_copy(grown, number, held)
    patches = _patches(draft, faces) if together else [[number] for number in faces]
    normals = {}
    if together:
        inner = set()
        for number in faces:
            inner.update(draft.start(corner) for corner in draft.faces[number].loops[0])
        for vertex, total in vertex_normals(draft, vectors, inner).items():
            normals[vertex] = look(total)
    for patch in patches:
        rows = _Rows(grown, divisions)
        inside: dict[int, int] = {}
        shares: dict[int, list[list[float]]] = {}
        for number in patch:
            loop = draft.faces[number].loops[0]
            if not whole and all(len(users[corner.edge]) < 2 for corner in loop):
                _turned_copy(grown, number, [{} for _ in grown.layers])
            for place, corner in enumerate(loop):
                edge = draft.edges[corner.edge]
                rows.grow(edge.start)
                rows.grow(edge.end)
                if corner.source in sides:
                    last = rows.faces(corner, number)
                    for vertex in (edge.start, edge.end):
                        shares.setdefault(vertex, []).append(vectors[number])
                else:
                    if corner.edge not in inside:
                        inside[corner.edge] = grown.edge(
                            rows.vertices[edge.start][-1],
                            rows.vertices[edge.end][-1],
                            edge.hard,
                            corner.edge,
                        )
                    last = inside[corner.edge]
                loop[place] = corner._replace(edge=last)
        for vertex, row in rows.vertices.items():
            if vertex not in shares:
                _moved(draft.points[row[-1]], [n * push for n in normals[vertex]])
                continue
            for place, new in enumerate(row):
                size = push * (place + 1) / divisions / len(shares[vertex])
                for vector in shares[vertex]:
                    _moved(draft.points[new], [axis * size for axis in vector])
    for layer in grown.layers:
        copied: dict[int, list[int]] = {}
        for number in faces:
            if not together:
                copied = {}
            _follow(layer, copied, draft.faces[number].loops[0], sides, divisions)
        # The faces take the last copies, those of the last one of them when
        # they were pushed apart
        for number in faces:
            for corner in draft.faces[number].loops[0]:
                item = layer.ids[corner.source]
                if item in copied:
                    layer.ids[corner.source] = copied[item][-1]
    # With every face extruded, Maya passes over as many new faces as there
    # were
    kept = {corner.edge for corner in draft.corners() if corner.edge < len(users)}
    draft.trim()
    made = grown.edited(before + (before if len(faces) == before else 0), angle)
    # New edges have the crease of the one they follow and join none of its
    # sets
    origins = made.origins["e"]
    origins[len(kept) :] = [-1] * (len(origins) - len(kept))
    return made


def _follow(
    layer: _Layer,
    copied: dict[int, list[int]],
    loop: list[Corner],
    sides: Collection[int],
    divisions: int,
) -> None:
    """Give UVs or colours to the faces that grow from the sides of a face."""
    ids = [layer.ids[corner.source] for corner in loop]
    if -1 in ids:
        return
    for place, corner in enumerate(loop):
        if corner.source not in sides:
            continue
        ends = (ids[place], ids[(place + 1) % len(ids)])
        for item in ends:
            if item not in copied:
                copied[item] = [layer.copy(item) for _ in range(divisions)]
        for start, end in zip(copied[ends[0]], copied[ends[1]]):
            layer.ids.extend([*ends, end, start])
            ends = (start, end)


def extrude_edges(
    mesh: geo.Mesh,
    chosen: Collection[int] | None,
    asked: Extrusion,
    year: int,
    matrix: Sequence[float],
) -> tuple[Edited, list[int]]:
    """The mesh with new faces along edges, pushed along the normals of the
    edges in the world and away from their faces by the offset, and the last
    new edge of each. Edges that share a vertex stay joined when they go
    together."""
    push, offset, divisions, angle, together = asked
    grown = _Grown(mesh, matrix)
    draft = grown.draft
    before = len(draft.faces)
    vectors = looks(draft)
    users = draft.users()
    after = {}
    for face in draft.faces:
        for loop in face.loops:
            for place, corner in enumerate(loop):
                after[corner.source] = loop[(place + 1) % len(loop)].source
    edges = list(range(len(draft.edges))) if chosen is None else sorted(chosen)
    counts: dict[int, int] = {}
    for number in edges:
        if not 0 < len(users[number]) < 3:
            raise NotImplementedError("an extrusion of an edge of no or many faces")
        for vertex in (draft.edges[number].start, draft.edges[number].end):
            counts[vertex] = counts.get(vertex, 0) + 1
    rows = _Rows(grown, divisions)
    outward = _outward(draft, edges, users, vectors) if together else {}
    lasts = []
    for number in edges:
        if not together:
            rows = _Rows(grown, divisions)
        edge = draft.edges[number]
        rows.grow(edge.start)
        rows.grow(edge.end)
        along = between(draft.points[edge.start], draft.points[edge.end])
        if offset and not any(along):
            raise NotImplementedError("an offset of an edge of no length")
        along = look(along)
        total = _look_of(users[number], vectors)
        if dot(total, total) < 1e-12:
            raise NotImplementedError(
                "an extrusion of an edge whose faces look opposite ways"
            )
        # The face that walks the edge from its start gives its material and
        # its UVs
        first, corner = min(users[number], key=lambda user: user[1].back)
        back = _is_open(users[number]) and not corner.back
        side = unit(cross(along, unit(total)))
        up = cross(side, along)
        for vertex in (edge.start, edge.end):
            for place, new in enumerate(rows.vertices[vertex]):
                size = push * (place + 1) / divisions
                if together:
                    size /= counts[vertex]
                move = [axis * size for axis in up]
                # Edges pushed apart are not offset too
                if not together and not push:
                    size = offset * (place + 1) / divisions
                    move = [axis * (size if back else -size) for axis in side]
                _moved(draft.points[new], move)
        lasts.append(rows.faces(corner._replace(back=back), first))
        _edge_uvs(grown, rows, users[number], corner, after, divisions, year)
    for vertex, away in outward.items():
        for place, new in enumerate(rows.vertices[vertex]):
            size = offset * (place + 1) / divisions
            _moved(draft.points[new], [axis * size for axis in away])
    _check_borders(draft)
    return grown.edited(before, angle), lasts


def _check_borders(draft: Draft) -> None:
    """Refuse a soft border edge that starts where no other border edge is or
    where another one starts, which Maya hardens or not."""
    users = draft.users()
    touching: dict[int, int] = {}
    starting: dict[int, int] = {}
    for edge, faces in zip(draft.edges, users):
        if len(faces) == 1:
            for vertex in (edge.start, edge.end):
                touching[vertex] = touching.get(vertex, 0) + 1
    for corner in draft.corners():
        if len(users[corner.edge]) == 1:
            vertex = draft.start(corner)
            starting[vertex] = starting.get(vertex, 0) + 1
    for face in draft.faces:
        for corner in face.loops[0]:
            edge = draft.edges[corner.edge]
            if edge.source < 0 or edge.hard or len(users[corner.edge]) != 1:
                continue
            vertex = draft.start(corner)
            if touching[vertex] == 1 or starting[vertex] > 1:
                raise NotImplementedError("an extrusion that leaves an open border")


def _look_of(
    users: list[tuple[int, Corner]], vectors: list[list[float]]
) -> list[float]:
    """Where the faces of an edge look, their directions added."""
    total = [0.0, 0.0, 0.0]
    for face, _ in users:
        for axis in range(3):
            total[axis] += vectors[face][axis]
    return total


def _outward(
    draft: Draft,
    edges: list[int],
    users: list[list[tuple[int, Corner]]],
    vectors: list[list[float]],
) -> dict[int, list[float]]:
    """Where an offset of 1 takes the vertices of border edges, away from the
    faces."""
    sides: dict[int, list[list[float]]] = {}
    for number in edges:
        if not _is_open(users[number]):
            continue
        edge = draft.edges[number]
        along = unit(between(draft.points[edge.start], draft.points[edge.end]))
        away = unit(cross(along, _look_of(users[number], vectors)))
        if users[number][0][1].back:
            away = [-axis for axis in away]
        for vertex in (edge.start, edge.end):
            sides.setdefault(vertex, []).append(away)
    found = {}
    for vertex, ways in sides.items():
        if len(ways) == 1:
            found[vertex] = ways[0]
        elif len(ways) == 2:
            total = unit([one + other for one, other in zip(*ways)])
            half = dot(total, ways[0])
            size = 1 / half if half >= 1e-5 else 1.0
            found[vertex] = [axis * size for axis in total]
        else:
            raise NotImplementedError("an offset where several border edges meet")
    return found


def _edge_uvs(
    grown: _Grown,
    rows: _Rows,
    users: list[tuple[int, Corner]],
    corner: Corner,
    after: dict[int, int],
    divisions: int,
    year: int,
) -> None:
    """Give UVs to the faces that grow from an edge, those at the corner of
    the face that walks it from its start."""
    edge = grown.draft.edges[corner.edge]
    for layer in grown.layers:
        if layer.size != 2:
            continue
        mapped = [layer.ids[user.source] >= 0 for _, user in users]
        if year < 2025 or not any(mapped):
            for _ in range(divisions):
                first = len(layer.values) // 2
                layer.values.extend([0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0])
                layer.ids.extend(range(first, first + 4))
            continue
        if not all(mapped):
            raise NotImplementedError("an extrusion of an edge half with UVs")
        ends = (layer.ids[corner.source], layer.ids[after[corner.source]])
        if corner.back:
            ends = (ends[1], ends[0])
        u, v = layer.values[2 * ends[0] : 2 * ends[0] + 2]
        u2, v2 = layer.values[2 * ends[1] : 2 * ends[1] + 2]
        points = grown.draft.points
        length = length_between(points[edge.start], points[edge.end])
        for new in rows.vertices[edge.start]:
            ratio = 1e-6
            if length >= 1e-6:
                ratio = length_between(points[edge.start], points[new]) / length
            move = ((v2 - v) * ratio, (u - u2) * ratio)
            first = len(layer.values) // 2
            layer.values.extend(single(value) for value in (u + move[0], v + move[1]))
            layer.values.extend(single(value) for value in (u2 + move[0], v2 + move[1]))
            layer.ids.extend(_clockwise(layer, [*ends, first, first + 1]))


def _clockwise(layer: _Layer, ids: list[int]) -> list[int]:
    """UVs in turn about their middle, as Maya sorts them."""
    places = {item: layer.values[2 * item : 2 * item + 2] for item in ids}
    middle = [sum(places[item][axis] for item in ids) / len(ids) for axis in (0, 1)]

    def comes_first(one: int, other: int) -> bool:
        x, y = (place - center for place, center in zip(places[one], middle))
        x2, y2 = (place - center for place, center in zip(places[other], middle))
        if x >= 0 and x2 < 0:
            return True
        if x < 0 and x2 >= 0:
            return False
        if x == 0 and x2 == 0:
            if y >= 0 or y2 >= 0:
                return y > y2
            return y2 > y
        turn = x * y2 - x2 * y
        if turn != 0:
            return turn < 0
        return x * x + y * y > x2 * x2 + y2 * y2

    found: list[int] = []
    for item in ids:
        place = len(found)
        while place and comes_first(item, found[place - 1]):
            place -= 1
        found.insert(place, item)
    return found
