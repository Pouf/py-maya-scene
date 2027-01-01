"""What edits of polygons make of a mesh, faces removed, turned over or cut
in triangles, vertices and UVs merged, meshes joined. Measured in Maya 2022
and 2025."""

from __future__ import annotations

import copy
import math
from itertools import chain
from typing import TYPE_CHECKING, Any, NamedTuple

from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity as single
from .mesh_queries import Roots, vertices_joined
from .primitives import plain_mesh
from .transforms import between, cross, dot, face_vector, inverse, unit

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Sequence

    # The values of a set and the id each corner has, below 0 for none
    Items = tuple[list[float], list[int]]

# What stands for a normal Maya computes in the list of those a mesh keeps
_COMPUTED = 1e20
# How much longer the square of a diagonal can be and still pass for the shorter
_SAME = 1 / 0.999
# The least square of the area of one half of a quad over that of the other
_THIN = 0.02
# How close to an angle two faces turn by it, by its cosine
_TURN = 1e-5
# How far from the plane of a flat face its points can be
_OFF_PLANE = 1e-5
# Two directions apart by less than this in each number are one
_SAME_WAY = 1e-5


class Corner(NamedTuple):
    """A corner of a face, by the edge that starts at it, walked from its end
    when `back`."""

    edge: int
    back: bool
    # Its number in the mesh it comes from, -1 for a new one
    source: int


class Edge(NamedTuple):
    start: int
    end: int
    hard: bool
    source: int


class Face(NamedTuple):
    # The outline, then the holes
    loops: list[list[Corner]]
    source: int


class Edited(NamedTuple):
    """A mesh an edit made."""

    mesh: geo.Mesh
    # The number every vertex, edge and face had, by kind of component
    origins: dict[str, list[int]]

    def now(self, kind: str, picked: Collection[int]) -> set[int]:
        """The numbers components have now, those that went left out."""
        return {new for new, old in enumerate(self.origins[kind]) if old in picked}


class Draft:
    """A mesh taken apart to be edited."""

    def __init__(self, mesh: geo.Mesh) -> None:
        self.mesh = mesh
        numbers = mesh.points
        self.points = [numbers[i : i + 3] for i in range(0, len(numbers), 3)]
        # The number each vertex had
        self.vertices = list(range(len(self.points)))
        self.edges: list[Edge] = []
        for index in range(0, len(mesh.edges), 2):
            word = mesh.edges[index]
            hard = bool(word & geo.HARD)
            start = word & ~geo.HARD
            self.edges.append(Edge(start, mesh.edges[index + 1], hard, index // 2))
        self.faces: list[Face] = []
        loops: list[list[Corner]] = []
        loop: list[Corner] = []
        for corner, word in enumerate(mesh.faces):
            back = bool(word & geo.REVERSED)
            loop.append(Corner(word & geo.EDGE_INDEX, back, corner))
            if word & geo.LOOP_END:
                loops.append(loop)
                loop = []
            if word & geo.FACE_END:
                self.faces.append(Face(loops, len(self.faces)))
                loops = []

    def start(self, corner: Corner) -> int:
        """The vertex of a corner."""
        edge = self.edges[corner.edge]
        return edge.end if corner.back else edge.start

    def corners(self) -> list[Corner]:
        found = []
        for face in self.faces:
            for loop in face.loops:
                found += loop
        return found

    def users(self) -> list[list[tuple[int, Corner]]]:
        """The faces of each edge, with the corner that walks it."""
        found: list[list[tuple[int, Corner]]] = [[] for _ in self.edges]
        for number, face in enumerate(self.faces):
            for loop in face.loops:
                for corner in loop:
                    found[corner.edge].append((number, corner))
        return found

    def normal_ids(self) -> list[int]:
        """The number of the normal of each corner, first come first. The
        corners of a vertex share one through soft edges."""
        count = len(self.corners())
        joined = Roots(count)
        held: dict[tuple[int, int], int] = {}
        first = 0
        for face in self.faces:
            for loop in face.loops:
                for place, corner in enumerate(loop):
                    if self.edges[corner.edge].hard:
                        continue
                    for at in (place, (place + 1) % len(loop)):
                        key = (corner.edge, self.start(loop[at]))
                        joined.join(held.setdefault(key, first + at), first + at)
                first += len(loop)
        numbers: dict[int, int] = {}
        found = []
        for number in range(count):
            found.append(numbers.setdefault(joined.of(number), len(numbers)))
        return found

    def trim(self) -> None:
        """Drop the edges and vertices no face uses."""
        edges = sorted({corner.edge for corner in self.corners()})
        vertices = set()
        for number in edges:
            vertices.update((self.edges[number].start, self.edges[number].end))
        kept = sorted(vertices)
        places = {old: new for new, old in enumerate(kept)}
        numbers = {old: new for new, old in enumerate(edges)}
        self.points = [self.points[old] for old in kept]
        self.vertices = [self.vertices[old] for old in kept]
        renamed = []
        for number in edges:
            start, end, hard, source = self.edges[number]
            renamed.append(Edge(places[start], places[end], hard, source))
        self.edges = renamed
        for number, (loops, source) in enumerate(self.faces):
            moved = []
            for loop in loops:
                moved.append([c._replace(edge=numbers[c.edge]) for c in loop])
            self.faces[number] = Face(moved, source)

    def edited(
        self, normals: list[list[float] | None] | None = None, drop: bool = False
    ) -> Edited:
        """The mesh put together again, its normals numbered anew. `normals`
        are those the corners of the mesh it comes from keep, when they
        changed. The UVs and colours no corner uses go with `drop`."""
        points: list[float] = []
        for place in self.points:
            points += place
        edges = []
        for edge in self.edges:
            edges += [edge.start | (geo.HARD if edge.hard else 0), edge.end]
        words: list[int] = []
        for face in self.faces:
            for loop in face.loops:
                for corner in loop:
                    words.append(corner.edge | (geo.REVERSED if corner.back else 0))
                words[-1] |= geo.LOOP_END
            words[-1] |= geo.FACE_END
        sources = [corner.source for corner in self.corners()]

        def follow(values: list[float], size: int, ids: list[int]) -> Items:
            ids = _picked(ids, sources)
            if drop:
                values, ids = _renumbered(values, size, ids)
            # A colour set of nothing has no ids
            return values, ids if values or size == 2 else []

        mesh = with_sets(self.mesh, follow)
        locked = locked_normals(mesh) if normals is None else normals
        listed: list[float] = []
        if any(locked):
            left = [locked[source] if source >= 0 else None for source in sources]
            listed = _numbered(self.normal_ids(), left)
        origins = {
            "vtx": self.vertices,
            "e": [edge.source for edge in self.edges],
            "f": [face.source for face in self.faces],
        }
        made = mesh._replace(
            points=points,
            edges=edges,
            faces=words,
            normals=listed,
            edge_creases=_moved(mesh.edge_creases, origins["e"]),
            vertex_creases=_moved(mesh.vertex_creases, origins["vtx"]),
            invisible_faces=_moved(mesh.invisible_faces, origins["f"]),
        )
        return Edited(made, origins)


def _picked(ids: list[int], sources: list[int]) -> list[int]:
    """The ids of the corners of a mesh made of those of another."""
    if not ids:
        return [-1] * len(sources)
    return [ids[source] if source >= 0 else -1 for source in sources]


def with_sets(
    mesh: geo.Mesh, change: Callable[[list[float], int, list[int]], Items]
) -> geo.Mesh:
    """The mesh with the UVs and the colours of its sets changed. `change`
    takes the values, how many numbers each has and the ids of corners."""
    uv_sets = []
    for name, uvs, ids in mesh.uv_sets:
        uv_sets.append((name, *change(uvs, 2, ids)))
    colour_sets = []
    for name, representation, colours, ids in mesh.colour_sets:
        colour_sets.append((name, representation, *change(colours, 4, ids)))
    return mesh._replace(uv_sets=uv_sets, colour_sets=colour_sets)


def _renumbered(
    values: list[float], size: int, ids: list[int], by_use: bool = False
) -> Items:
    """The UVs or colours corners use, in the order they had or by first use,
    and their new ids."""
    places: dict[int, int] = {}
    kept: list[float] = []
    for number in ids if by_use else sorted(set(ids)):
        if number >= 0 and number not in places:
            places[number] = len(places)
            kept += values[size * number : size * number + size]
    return kept, [places.get(number, -1) for number in ids]


def _moved(
    block: geo.ComponentData | None, origins: list[int]
) -> geo.ComponentData | None:
    """Data of components for those left of them."""
    if block is None:
        return None
    places = {old: place for place, old in enumerate(block.indices)}
    indices = []
    values = []
    for new, old in enumerate(origins):
        if old in places:
            indices.append(new)
            if block.values is not None:
                values.append(block.values[places[old]])
    if not indices:
        return None
    return block._replace(
        indices=indices, values=None if block.values is None else values
    )


def _numbered(ids: list[int], normals: Sequence[Sequence[float] | None]) -> list[float]:
    """The normals of corners as a mesh lists them, up to the last one kept."""
    found: dict[int, Sequence[float]] = {}
    for number, normal in zip(ids, normals):
        if normal is not None:
            found.setdefault(number, normal)
    listed: list[float] = []
    for number in range(max(found, default=-1) + 1):
        listed += found.get(number, (_COMPUTED,) * 3)
    return listed


def locked_normals(
    mesh: geo.Mesh, draft: Draft | None = None
) -> list[list[float] | None]:
    """The normal the mesh keeps for each face corner, None for one Maya
    computes. `draft` is the mesh taken apart, its edges and faces as they
    were."""
    if not mesh.normals:
        return [None] * len(mesh.faces)
    return _locked(mesh, (draft or Draft(mesh)).normal_ids())


def _locked(mesh: geo.Mesh, ids: list[int]) -> list[list[float] | None]:
    found: list[list[float] | None] = []
    for number in ids:
        normal = mesh.normals[3 * number : 3 * number + 3]
        found.append(normal if normal and normal[0] < 1e19 else None)
    return found


def unchanged(mesh: geo.Mesh) -> Edited:
    """A mesh whose vertices, edges and faces stay."""
    faces = sum(1 for word in mesh.faces if word & geo.FACE_END)
    counts = {"vtx": len(mesh.points) // 3, "e": len(mesh.edges) // 2, "f": faces}
    return Edited(mesh, {kind: list(range(count)) for kind, count in counts.items()})


def keep_faces(mesh: geo.Mesh, kept: Iterable[int]) -> Edited:
    """The mesh of some of the faces, in this order."""
    (made,) = split(mesh, [kept])
    return made


def split(mesh: geo.Mesh, pieces: Iterable[Iterable[int]]) -> Iterator[Edited]:
    """The mesh of the faces of each piece, in their order."""
    whole = Draft(mesh)
    normals = locked_normals(mesh, whole)
    for piece in pieces:
        draft = copy.copy(whole)
        draft.faces = [whole.faces[face] for face in piece]
        draft.trim()
        yield draft.edited(normals, drop=True)


def turned(loop: list[Corner]) -> list[Corner]:
    """A loop walked the other way from the same vertex."""
    found = []
    for place in range(len(loop)):
        before = loop[-place - 1]
        found.append(Corner(before.edge, not before.back, loop[-place].source))
    return found


def turn_over(mesh: geo.Mesh, chosen: Collection[int] | None) -> Edited:
    """The mesh with faces, all of them for None, facing the other way."""
    draft = Draft(mesh)
    normals = locked_normals(mesh, draft)
    for number, (loops, source) in enumerate(draft.faces):
        if chosen is not None and number not in chosen:
            continue
        for loop in loops:
            for corner in loop:
                normal = normals[corner.source]
                if normal is not None:
                    normals[corner.source] = [-value for value in normal]
        draft.faces[number] = Face([turned(loop) for loop in loops], source)
    if chosen is not None and len(chosen) < len(draft.faces):
        for number, users in enumerate(draft.users()):
            if len(users) == 1 or len({face in chosen for face, _ in users}) > 1:
                draft.edges[number] = draft.edges[number]._replace(hard=True)
    return draft.edited(normals)


def face_vectors(draft: Draft) -> list[list[float]]:
    """The normals of the faces, as long as twice their areas. One with holes
    looks as its outline does, and is as long as if its loops were one."""
    found = []
    for face in draft.faces:
        loops = [[draft.points[draft.start(c)] for c in loop] for loop in face.loops]
        vector = face_vector(loops[0])
        if len(loops) > 1:
            whole = face_vector(list(chain.from_iterable(loops)))
            size = math.sqrt(dot(whole, whole))
            vector = [size * axis for axis in unit(vector)]
        found.append(vector)
    return found


def look(vector: list[float]) -> list[float]:
    """The direction of a vector, up the z axis for one of no length."""
    return unit(vector) if any(vector) else [0.0, 0.0, 1.0]


def looks(draft: Draft) -> list[list[float]]:
    """Where the faces look, up the z axis for one of no area."""
    return [look(vector) for vector in face_vectors(draft)]


def vertex_normals(
    draft: Draft, vectors: list[list[float]], vertices: Collection[int]
) -> dict[int, list[float]]:
    """The normals of vertices, each face around one by its angle there. Short
    where the faces look opposite ways."""
    totals = {vertex: [0.0, 0.0, 0.0] for vertex in vertices}
    for vector, face in zip(vectors, draft.faces):
        for loop in face.loops:
            starts = [draft.start(corner) for corner in loop]
            for place, vertex in enumerate(starts):
                if vertex not in totals:
                    continue
                here = draft.points[vertex]
                before = between(here, draft.points[starts[place - 1]])
                after = between(here, draft.points[starts[(place + 1) % len(loop)]])
                weight = angle_between(before, after)
                for axis in range(3):
                    totals[vertex][axis] += vector[axis] * weight
    return totals


def angle_between(a: list[float], b: list[float]) -> float:
    """The angle between two directions, in degrees, none for one of no
    length."""
    if not any(a) or not any(b):
        return 0.0
    return math.degrees(math.acos(max(-1.0, min(1.0, dot(unit(a), unit(b))))))


def _corner_angle(a: list[float], b: list[float]) -> float:
    """The angle a corner weighs by in the normal of its vertex, the cosine
    held as a 32 bit float, which tells little of a thin corner."""
    size = single(math.sqrt(single(dot(a, a) * dot(b, b))))
    if not size:
        return 0.0
    return math.acos(max(-1.0, min(1.0, single(single(dot(a, b)) / size))))


def soften(mesh: geo.Mesh, chosen: Collection[int] | None, angle: float) -> Edited:
    """The mesh with edges, all of them for None, soft where their faces turn
    by less than `angle` in degrees, hard elsewhere and where the two faces do
    not look the same way. An angle past a half turn counts as one. Every edge
    of a single face ends hard, chosen or not."""
    draft = Draft(mesh)
    soften_draft(draft, chosen, angle)
    return draft.edited()


def soften_draft(draft: Draft, chosen: Collection[int] | None, angle: float) -> None:
    """What `soften` does to the edges."""
    vectors = [unit(vector) for vector in face_vectors(draft)]
    least = math.cos(math.radians(min(angle, 180.0)))
    for number, users in enumerate(draft.users()):
        if chosen is not None and number not in chosen and len(users) > 1:
            continue
        hard = True
        if len(users) == 2:
            (first, corner), (second, other) = users
            turn = dot(vectors[first], vectors[second])
            hard = corner.back == other.back or turn <= least + _TURN
        draft.edges[number] = draft.edges[number]._replace(hard=hard)


def length_between(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(sum(way * way for way in between(a, b)))


def _around(cell: tuple[int, ...]) -> list[tuple[int, ...]]:
    """A cell of a grid with those next to it."""
    found: list[tuple[int, ...]] = [()]
    for value in cell:
        spread = []
        for start in found:
            for step in (-1, 0, 1):
                spread.append((*start, value + step))
        found = spread
    return found


def _join_near(
    joined: Roots, places: list[list[float]], numbers: Iterable[int], distance: float
) -> list[tuple[int, int]]:
    """Join the places no further than `distance` from one another. Places
    exactly that far stay apart when nothing is further. Returns the pairs
    that joined two groups, in the order Maya joins them."""
    pairs = []
    if not distance:
        same: dict[tuple[float, ...], int] = {}
        for number in numbers:
            # Adding 0 makes both zeros one
            key = tuple(value + 0.0 for value in places[number])
            first = same.setdefault(key, number)
            if joined.join(first, number):
                pairs.append((first, number))
        return pairs
    sides = [max(column) - min(column) for column in zip(*places)]
    strict = distance >= max(sides, default=0.0)
    numbers = list(numbers)
    spread = [places[number] for number in numbers]
    if spread:
        low = [min(column) for column in zip(*spread)]
        high = [max(column) for column in zip(*spread)]
        if length_between(low, high) < distance:
            for number in numbers[1:]:
                joined.join(numbers[0], number)
                pairs.append((numbers[0], number))
            return pairs
    cells: dict[tuple[int, ...], list[int]] = {}
    for number in numbers:
        place = places[number]
        cell = tuple(math.floor(value / distance) for value in place)
        others = []
        for near in _around(cell):
            for other in cells.get(near, []):
                apart = length_between(places[other], place)
                if apart < distance or (apart == distance and not strict):
                    others.append(other)
        for other in sorted(others):
            if joined.join(other, number):
                pairs.append((other, number))
        cells.setdefault(cell, []).append(number)
    return pairs


def _total(rows: Sequence[Sequence[float]]) -> list[float]:
    """The sum of some rows in 32 bit floats, as Maya adds them."""
    totals = [0.0] * len(rows[0])
    for row in rows:
        totals = [single(t + single(value)) for t, value in zip(totals, row)]
    return totals


def _mean(rows: Sequence[Sequence[float]]) -> list[float]:
    """The mean of some rows, divided in 32 bit floats as Maya does."""
    return [single(total / len(rows)) for total in _total(rows)]


class _Meeting(NamedTuple):
    """Corners of a face that are one vertex now."""

    corners: list[int]
    # Whether the face stays once only these are one
    kept: bool


def _stays(loop: list[Corner], corners: list[int]) -> bool:
    """Whether a face is still one once some of its corners meet. They have to
    follow each other and leave three."""
    among = [corner.source in corners for corner in loop]
    runs = [place for place, here in enumerate(among) if here > among[place - 1]]
    return len(loop) - len(corners) > 1 and len(runs) == 1


def _joined_items(
    values: list[float],
    size: int,
    ids: list[int],
    meetings: list[_Meeting],
    starts: dict[int, int],
) -> Items:
    """Items with those of the corners that meet joined at their mean, face by
    face. `starts` gives the vertex each corner had."""
    if not ids:
        return values, ids
    joined = Roots(len(values) // size)
    vertices = Roots(max(starts.values()) + 1)
    ids = list(ids)
    # The items a face went through
    met: set[int] = set()
    for corners, kept in meetings:
        corners = [corner for corner in corners if ids[corner] >= 0]
        if not corners:
            continue
        first, at = ids[corners[0]], starts[corners[0]]
        joins = []
        for corner in corners[1:]:
            free = kept or vertices.of(at) == vertices.of(starts[corner])
            if ids[corner] not in met or (first not in met and free):
                joins.append(corner)
        for corner in joins:
            joined.join(first, ids[corner])
            vertices.join(at, starts[corner])
        met.update(ids[corner] for corner in corners)
        if kept:
            for corner in corners:
                ids[corner] = first
    return _gathered(values, size, ids, joined)


def _gathered(values: list[float], size: int, ids: list[int], joined: Roots) -> Items:
    """Items with each group of them at its mean, by the first of the group."""
    found = list(values)
    for root, items in joined.groups().items():
        if len(items) > 1:
            rows = [values[size * item : size * item + size] for item in items]
            found[size * root : size * root + size] = _mean(rows)
    return found, [joined.of(number) if number >= 0 else -1 for number in ids]


def _merged_edges(
    draft: Draft, pairs: list[tuple[int, int]], touched: set[int]
) -> list[tuple[int, bool] | None]:
    """Give the edges of a mesh the vertices merged, pair by pair. Returns
    what stands for each edge, None for one that is a point now, with whether
    it goes the other way."""
    # The edge from each vertex that merges to each of its neighbours
    ways: dict[int, dict[int, int]] = {vertex: {} for vertex in touched}
    into: dict[int, int] = {}
    for number, edge in enumerate(draft.edges):
        for vertex, other in (edge[:2], edge[1::-1]):
            if vertex in ways:
                held = ways[vertex].setdefault(other, number)
                if held != number:
                    into[number] = held
    joined = Roots(len(draft.points))
    for pair in pairs:
        low, high = sorted(joined.of(vertex) for vertex in pair)
        joined.join(low, high)
        # An edge that comes with a vertex goes where the lower one has one
        for other, number in ways.pop(high).items():
            if other in ways:
                del ways[other][high]
            if other == low:
                continue
            held = ways[low].setdefault(other, number)
            if held != number:
                into[number] = held
            elif other in ways:
                ways[other][low] = number
    stands: list[tuple[int, bool] | None] = []
    for number, edge in enumerate(list(draft.edges)):
        start, end = joined.of(edge.start), joined.of(edge.end)
        if start == end:
            stands.append(None)
            continue
        kept = number
        while kept in into:
            kept = into[kept]
        stands.append((kept, joined.of(draft.edges[kept].start) != start))
        draft.edges[number] = edge._replace(start=start, end=end)
    return stands


def merge_vertices(
    mesh: geo.Mesh, chosen: Collection[int] | None, distance: float, both: bool
) -> Edited:
    """The mesh with the vertices, all of them for None, no further than
    `distance` centimetres apart merged at their mean, or two of them whatever
    their distance with `both`. It stays as it was when no face would be
    left."""
    draft = Draft(mesh)
    numbers = range(len(draft.points)) if chosen is None else sorted(chosen)
    joined = Roots(len(draft.points))
    if both and len(numbers) == 2:
        pairs = [(numbers[0], numbers[1])]
        joined.join(*pairs[0])
    else:
        pairs = _join_near(joined, draft.points, numbers, distance)
    # The vertices that merge
    touched: set[int] = set()
    for root, vertices in joined.groups().items():
        if len(vertices) > 1:
            touched.update(vertices)
            # Maya divides UVs by their count and takes a part of points
            part = single(1 / len(vertices))
            total = _total([draft.points[v] for v in vertices])
            draft.points[root] = [single(value * part) for value in total]
    if not touched:
        return draft.edited(drop=True)
    normals = locked_normals(mesh, draft)
    starts = {corner.source: draft.start(corner) for corner in draft.corners()}
    stands = _merged_edges(draft, pairs, touched)
    faces = []
    meetings: list[_Meeting] = []
    for loops, source in draft.faces:
        kept = []
        together: dict[int, list[int]] = {}
        for loop in loops:
            left = []
            for corner in loop:
                vertex = starts[corner.source]
                if vertex in touched:
                    if len(loops) > 1:
                        raise NotImplementedError(
                            f"merging vertices of face {source}, which has holes"
                        )
                    together.setdefault(joined.of(vertex), []).append(corner.source)
                stand = stands[corner.edge]
                if stand is not None:
                    back = corner.back != stand[1]
                    left.append(Corner(stand[0], back, corner.source))
            kept.append(left)
        outline = kept[0]
        stays = len(outline) > 2
        if stays and len({draft.start(corner) for corner in outline}) < len(outline):
            if len(outline) > 4:
                raise NotImplementedError(
                    f"merging vertices of face {source}, which has many sides"
                )
            stays = False
        for corners in together.values():
            if len(corners) > 1:
                meetings.append(_Meeting(corners, _stays(loops[0], corners)))
        if stays:
            faces.append(Face(kept, source))
    if not faces:
        return unchanged(mesh)
    draft.faces = faces
    draft.mesh = with_sets(
        mesh,
        lambda values, size, ids: _joined_items(values, size, ids, meetings, starts),
    )
    draft.trim()
    return draft.edited(normals, drop=True)


def _cut(places: list[list[float]]) -> tuple[tuple[int, int, int], ...]:
    """The two triangles of a quad, each by the places of its corners. Maya
    cuts along the short diagonal, unless the halves face opposite ways or one
    is thin next to the other."""
    a, b, c, d = places
    across = length_between(b, d) ** 2 <= length_between(a, c) ** 2 * _SAME
    halves = ([a, b, d], [b, c, d]) if across else ([a, b, c], [a, c, d])
    first, second = [face_vector(half) for half in halves]
    if dot(first, second) <= 0:
        raise NotImplementedError("the triangles of a quad folded on itself")
    small, large = sorted((dot(first, first), dot(second, second)))
    if small < large * _THIN:
        raise NotImplementedError("the triangles of a quad with a thin half")
    if across:
        return (0, 1, 3), (3, 1, 2)
    return (1, 2, 0), (0, 2, 3)


def triangulate(mesh: geo.Mesh, chosen: Collection[int] | None) -> Edited:
    """The mesh with its quads, all of them for None, cut in triangles."""
    draft = Draft(mesh)
    faces = []
    for number, face in enumerate(draft.faces):
        loop = face.loops[0]
        whole = len(face.loops) == 1 and len(loop) == 3
        if whole or (chosen is not None and number not in chosen):
            faces.append(face)
            continue
        if len(face.loops) > 1 or len(loop) > 4:
            raise NotImplementedError(f"the triangles of face {number}, no quad")
        vertices = [draft.start(corner) for corner in loop]
        diagonal = len(draft.edges)
        for triangle in _cut([draft.points[vertex] for vertex in vertices]):
            corners = []
            for index, place in enumerate(triangle):
                following = triangle[(index + 1) % 3]
                if following == (place + 1) % 4:
                    corners.append(loop[place])
                    continue
                if len(draft.edges) == diagonal:
                    start, end = vertices[place], vertices[following]
                    draft.edges.append(Edge(start, end, False, -1))
                back = draft.edges[diagonal].start != vertices[place]
                corners.append(Corner(diagonal, back, loop[place].source))
            faces.append(Face([corners], face.source))
    draft.faces = faces
    return draft.edited()


def shells(mesh: geo.Mesh) -> list[list[int]]:
    """The faces of each piece of a mesh, the piece of the first face first."""
    faces = geo.faces_of(mesh)
    joined = vertices_joined(mesh, faces)
    found: dict[int, list[int]] = {}
    for number, loops in enumerate(faces):
        found.setdefault(joined.of(loops[0][0]), []).append(number)
    return list(found.values())


def by_first_use(mesh: geo.Mesh) -> geo.Mesh:
    """The mesh with the UVs and the colours of each set in the order its
    corners use them."""
    return with_sets(
        mesh, lambda values, size, ids: _renumbered(values, size, ids, by_use=True)
    )


def point_placed(place: Sequence[float], matrix: Sequence[float]) -> list[float]:
    """A point moved by a matrix as Maya moves those of a mesh, in 32 bit
    floats."""
    m = [single(value) for value in matrix]
    x, y, z = place
    found = []
    for axis in range(3):
        total = single(single(x * m[axis]) + single(y * m[4 + axis]))
        total = single(total + single(z * m[8 + axis]))
        found.append(single(total + m[12 + axis]))
    return found


def placed(mesh: geo.Mesh, matrix: Sequence[float]) -> geo.Mesh:
    """The mesh with its points moved by a matrix. One that mirrors turns its
    faces over."""
    points = []
    for index in range(0, len(mesh.points), 3):
        points += point_placed(mesh.points[index : index + 3], matrix)
    draft = Draft(mesh._replace(points=points))
    normals = locked_normals(mesh, draft)
    if any(normals):
        back = inverse(matrix)
        for corner, normal in enumerate(normals):
            if normal is not None:
                way = [dot(normal, back[4 * axis : 4 * axis + 3]) for axis in range(3)]
                normals[corner] = [single(value) for value in way]
    rows = [list(matrix[row : row + 3]) for row in (0, 4, 8)]
    if dot(cross(rows[0], rows[1]), rows[2]) < 0:
        for number, (loops, source) in enumerate(draft.faces):
            draft.faces[number] = Face([turned(loop) for loop in loops], source)
    return draft.edited(normals).mesh


def _appended(
    held: geo.ComponentData | None, block: geo.ComponentData | None, count: int
) -> geo.ComponentData | None:
    """Data of components with that of a mesh joined after `count` of them."""
    if block is None:
        return held
    indices = [index + count for index in block.indices]
    if held is None:
        return block._replace(indices=indices)
    values = held.values
    if values is not None and block.values is not None:
        values = values + block.values
    return held._replace(indices=held.indices + indices, values=values)


def _numbered_name(name: str, taken: Collection[str]) -> str:
    number = 1
    while f"{name}{number}" in taken:
        number += 1
    return f"{name}{number}"


def _joined_sets(
    given: list[tuple[list[Any], int]], size: int, by_name: bool
) -> list[list[Any]]:
    """The UV or colour sets of meshes joined, with how many corners each
    mesh has, those of one name together with `by_name`, else numbered."""
    joined: dict[str, list[Any]] = {}
    corners = 0
    for sets, count in given:
        for one in sets:
            values, ids = one[-2], one[-1] or [-1] * count
            name = one[0]
            if name in joined and not by_name:
                name = _numbered_name(name, joined)
            if name not in joined:
                joined[name] = [name, *one[1:-2], [], [-1] * corners]
            into = joined[name]
            before = len(into[-2]) // size
            into[-2] = into[-2] + values
            into[-1] = into[-1] + [n + before if n >= 0 else -1 for n in ids]
        corners += count
        for held in joined.values():
            held[-1] += [-1] * (corners - len(held[-1]))
    return list(joined.values())


def join(meshes: list[geo.Mesh], by_name: bool) -> geo.Mesh:
    """One mesh of several, their UV sets of one name joined with `by_name`,
    their colour sets always."""
    points: list[float] = []
    edges: list[int] = []
    faces: list[int] = []
    edge_creases = vertex_creases = invisible = None
    face_count = 0
    normals: list[list[float] | None] = []
    for mesh in meshes:
        vertices, sides = len(points) // 3, len(edges) // 2
        edge_creases = _appended(edge_creases, mesh.edge_creases, sides)
        vertex_creases = _appended(vertex_creases, mesh.vertex_creases, vertices)
        invisible = _appended(invisible, mesh.invisible_faces, face_count)
        points += mesh.points
        for index in range(0, len(mesh.edges), 2):
            word = mesh.edges[index]
            start = (word & ~geo.HARD) + vertices
            edges += [start | (word & geo.HARD), mesh.edges[index + 1] + vertices]
        for word in mesh.faces:
            ends = word & ~geo.EDGE_INDEX
            faces.append(ends | ((word & geo.EDGE_INDEX) + sides))
            if word & geo.FACE_END:
                face_count += 1
        normals += locked_normals(mesh)
    corners = [len(mesh.faces) for mesh in meshes]
    uvs = [mesh.uv_sets for mesh in meshes]
    colours = [mesh.colour_sets for mesh in meshes]
    uv_sets = []
    for name, values, ids in _joined_sets(list(zip(uvs, corners)), 2, by_name):
        uv_sets.append((name, values, ids))
    colour_sets = []
    for name, kept, values, ids in _joined_sets(list(zip(colours, corners)), 4, True):
        colour_sets.append((name, kept, values, ids if values else []))
    made = meshes[0]._replace(
        points=points,
        edges=edges,
        faces=faces,
        normals=[],
        uv_sets=uv_sets,
        colour_sets=colour_sets,
        edge_creases=edge_creases,
        vertex_creases=vertex_creases,
        invisible_faces=invisible,
        sections=b"",
    )
    if not any(normals):
        return made
    return made._replace(normals=_numbered(Draft(made).normal_ids(), normals))


def _clusters(places: dict[int, list[float]], distance: float) -> dict[int, set[int]]:
    """The places nearer than `distance` to each other, with the first."""
    found: dict[int, set[int]] = {}
    for number, place in places.items():
        near = [n for n in places if length_between(places[n], place) < distance]
        first = near[0] if near else number
        if first == number:
            found[number] = set()
        elif first not in found or found[first] != set(near[1 : near.index(number)]):
            raise NotImplementedError(
                f"merging UV {number}, near some of the UVs of its vertex only"
            )
        else:
            found[first].add(number)
    return found


def merge_uvs(
    mesh: geo.Mesh, position: int, chosen: Collection[int], distance: float
) -> geo.Mesh:
    """The mesh with the chosen UVs of a set that are at one vertex and
    nearer than `distance` merged at their mean."""
    draft = Draft(mesh)
    name, uvs, ids = mesh.uv_sets[position]
    corners = []
    at: dict[int, dict[int, list[float]]] = {}
    for corner in draft.corners():
        number = ids[corner.source] if ids else -1
        if number in chosen:
            vertex = draft.start(corner)
            corners.append((vertex, corner.source, number))
            place = uvs[2 * number : 2 * number + 2]
            at.setdefault(vertex, {})[number] = place
    # The UV each one becomes at a vertex. It stays at the others
    firsts: dict[tuple[int, int], int] = {}
    for vertex, places in at.items():
        for first, near in _clusters(places, distance).items():
            for number in (first, *near):
                firsts[vertex, number] = first
    ids = list(ids)
    # What each UV is the mean of, a UV of several corners once for each. It
    # starts again at every vertex it is the first of
    joined: dict[int, list[list[float]]] = {}
    begun = set()
    for vertex, source, number in corners:
        first = firsts[vertex, number]
        if number != first:
            joined[first].append(at[vertex][number])
            ids[source] = first
        elif (vertex, first) not in begun:
            begun.add((vertex, first))
            joined[first] = [at[vertex][first]]
    made = list(uvs)
    for first, rows in joined.items():
        made[2 * first : 2 * first + 2] = _mean(rows)
    made, ids = _renumbered(made, 2, ids)
    uv_sets = list(mesh.uv_sets)
    uv_sets[position] = (name, made, ids)
    return mesh._replace(uv_sets=uv_sets)


def hard_borders(mesh: geo.Mesh) -> geo.Mesh:
    """The mesh with every edge of a single face hard."""
    edges = list(mesh.edges)
    for number in geo.border_edges(mesh):
        edges[2 * number] |= geo.HARD
    return mesh._replace(edges=edges)


def free_normals(mesh: geo.Mesh, corners: Collection[int] | None) -> geo.Mesh:
    """The mesh with the normals of some corners, all of them for None, left
    for Maya to compute."""
    if corners is None:
        return hard_borders(mesh._replace(normals=[]))
    draft = Draft(mesh)
    normals = locked_normals(mesh, draft)
    for corner in corners:
        normals[corner] = None
    # The corners each edge joins at a vertex
    joined: dict[tuple[int, int], list[int]] = {}
    for loops, _ in draft.faces:
        for loop in loops:
            for place, corner in enumerate(loop):
                vertex = draft.start(corner)
                for edge in (corner.edge, loop[place - 1].edge):
                    joined.setdefault((edge, vertex), []).append(corner.source)
    for (edge, _), sources in joined.items():
        # Two corners cannot share a normal only one keeps
        if len({normals[source] is None for source in sources}) > 1:
            draft.edges[edge] = draft.edges[edge]._replace(hard=True)
    return hard_borders(draft.edited(normals).mesh)


class Fans:
    """The corners of a mesh by vertex."""

    def __init__(self, mesh: geo.Mesh) -> None:
        draft = Draft(mesh)
        # The corner each edge leads to, its face and the edge after it
        self._corners: list[dict[int, tuple[int, int, int]]]
        self._corners = [{} for _ in draft.points]
        self._counts = [0] * len(draft.points)
        for number, face in enumerate(draft.faces):
            for loop in face.loops:
                for place, corner in enumerate(loop):
                    vertex = draft.start(corner)
                    self._counts[vertex] += 1
                    into = loop[place - 1].edge
                    here = (corner.source, number, corner.edge)
                    self._corners[vertex][into] = here

    def around(self, vertex: int) -> list[tuple[int, int]]:
        """The corners of a vertex with their faces, walked from face to face
        as Maya lists them. The walk starts at the border, or at the last edge
        of the vertex when faces are all around."""
        corners = self._corners[vertex]
        left = {edge for _, _, edge in corners.values()}
        borders = [edge for edge in corners if edge not in left]
        edge = borders[0] if borders else max(corners, default=-1)
        walked: list[tuple[int, int]] = []
        while edge in corners and len(walked) < len(corners):
            source, number, edge = corners[edge]
            walked.append((source, number))
        if len(set(walked)) != self._counts[vertex]:
            raise NotImplementedError(
                f"the faces around vertex {vertex}, which are not one after the other"
            )
        return walked


def corner_normals(mesh: geo.Mesh) -> list[list[float]]:
    """The normal of each corner, the one it keeps or the mean of the faces
    around it up to hard edges, each by its area and its angle there."""
    draft = Draft(mesh)
    ids = draft.normal_ids()
    totals = _weighed(draft, ids)
    found = []
    for number, normal in zip(ids, _locked(mesh, ids)):
        found.append([single(axis) for axis in unit(normal or totals[number])])
    return found


def _weighed(draft: Draft, ids: list[int]) -> list[list[float]]:
    """The sum of the faces around each normal, each as long as twice its area
    times its angle there."""
    totals = [[0.0, 0.0, 0.0] for _ in range(max(ids, default=-1) + 1)]
    for vector, face in zip(face_vectors(draft), draft.faces):
        for loop in face.loops:
            places = [draft.points[draft.start(corner)] for corner in loop]
            for place, corner in enumerate(loop):
                here = places[place]
                before = between(here, places[place - 1])
                after = between(here, places[(place + 1) % len(loop)])
                weight = _corner_angle(before, after)
                total = totals[ids[corner.source]]
                for axis in range(3):
                    total[axis] += vector[axis] * weight
    return totals


def frozen_normals(
    mesh: geo.Mesh, through: Sequence[float], normal: int
) -> list[float]:
    """The normals a mesh keeps once its points go through a matrix, those it
    had turned with them. With a `normal` of 1 those Maya computes are kept
    too, with 2 and 3 only when the matrix scales the axes unevenly."""
    rows = [through[0:3], through[4:7], through[8:11]]
    sizes = [dot(row, row) for row in rows]
    sides = [dot(rows[0], rows[1]), dot(rows[1], rows[2]), dot(rows[2], rows[0])]
    least = _SAME_WAY * max(sizes)
    uneven = max(sizes) - min(sizes) > least or max(map(abs, sides)) > least
    keeps = normal == 1 or normal > 1 and uneven
    if not keeps and not mesh.normals:
        return []
    draft = Draft(mesh)
    ids = draft.normal_ids()
    locked = _locked(mesh, ids)
    totals = _weighed(draft, ids) if keeps else []
    back = inverse(through)
    found: list[list[float] | None] = []
    for number, kept in zip(ids, locked):
        if kept is None and keeps:
            kept = [axis / 2 for axis in totals[number]]
        if kept is not None:
            kept = [single(dot(kept, back[at : at + 3])) for at in (0, 4, 8)]
        found.append(kept)
    return _numbered(ids, found)


def facet(loops: list[list[list[float]]], texture: int) -> geo.Mesh:
    """A mesh of one face, its outline then its holes, with UVs of its shape
    for a `texture` of 1, of the unit square for 2, none for 0."""
    points: list[float] = []
    edges: list[int] = []
    faces: list[int] = []
    for loop in loops:
        first = len(points) // 3
        for place, spot in enumerate(loop):
            faces.append(len(edges) // 2)
            edges += [(first + place) | geo.HARD, first + (place + 1) % len(loop)]
            points += [single(number) for number in spot]
        faces[-1] |= geo.LOOP_END
    faces[-1] |= geo.FACE_END
    uvs: list[float] = []
    if texture == 1:
        uvs = _flat_uvs(loops)
    elif texture == 2:
        if len(faces) != 4:
            raise NotImplementedError("the unit square on a face not of 4 sides")
        uvs = [0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0]
    ids = list(range(len(faces))) if uvs else [-1] * len(faces)
    return plain_mesh(points, edges, faces, uvs, ids)


def _runs_back(normal: Sequence[float], side: Sequence[float]) -> bool:
    """Whether a side of a face points along -x once the shortest turn has
    brought the normal of the face to z."""
    (nx, ny, nz), (x, y, z) = normal, side
    if nz < 0 and abs(nx) < _SAME_WAY and abs(ny) < _SAME_WAY:
        # Half a turn about x
        return x < 0 and abs(y) < _SAME_WAY
    share = z / (1 + nz)
    return x - nx * share < 0 and abs(y - ny * share) < _SAME_WAY


def _flat_uvs(loops: list[list[list[float]]]) -> list[float]:
    """The places of the points on the plane of a face, u along its first
    side, in the unit square."""
    outline = loops[0]
    normal = unit(face_vector(outline))
    for loop in loops:
        for spot in loop:
            if abs(dot(between(outline[0], spot), normal)) > _OFF_PLANE:
                raise NotImplementedError("the UVs of a face that is not flat")
    across = unit(between(outline[0], outline[1]))
    up = cross(normal, across)
    if _runs_back(normal, across):
        up = [-number for number in up]
    flat = []
    for loop in loops:
        for spot in loop:
            way = between(outline[0], spot)
            flat.append((dot(way, across), dot(way, up)))
    low = [min(place[axis] for place in flat) for axis in (0, 1)]
    high = [max(place[axis] for place in flat) for axis in (0, 1)]
    size = max(high[0] - low[0], high[1] - low[1])
    if not size:
        raise NotImplementedError("the UVs of a face whose points are at one place")
    uvs = []
    for place in flat:
        uvs += [single((place[axis] - low[axis]) / size) for axis in (0, 1)]
    return uvs
