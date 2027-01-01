"""Walks along the edges and faces of a mesh, as `polySelect`, `polySelectSp`
and `polySelectConstraint` pick components. Measured in Maya 2022 and 2025."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, NamedTuple

from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity as single
from ..resolvers.file_attributes import maya_year
from . import polygons
from .component_names import ranges
from .components import component_of, components, holder_name, is_component
from .flags import check_flags, several, strings
from .geometry import shaped, topology
from .mesh_queries import Roots, meshes_of
from .transforms import parent_matrix, point

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable

    from ..models.node import Node
    from .connections import Wiring

# The longest a path can be
_FAR = 3.4028234663852886e38


class Net:
    """The edges of a mesh, with the faces and the vertices they join."""

    def __init__(self, mesh: geo.Mesh) -> None:
        draft = polygons.Draft(mesh)
        self.points = [[single(x) for x in place] for place in draft.points]
        self.ends = [(edge.start, edge.end) for edge in draft.edges]
        # The face that walks each edge from its start, and from its end
        self.sides: list[list[int | None]] = [[None, None] for _ in self.ends]
        # The edges and the vertices of each face
        self.faces: list[list[int]] = []
        self.corners: list[list[int]] = []
        # The edge a face walks before each one, by the side it walks it on
        self._before: dict[tuple[int, bool], int] = {}
        for number, face in enumerate(draft.faces):
            edges = []
            vertices = []
            for loop in face.loops:
                for place, corner in enumerate(loop):
                    if self.sides[corner.edge][corner.back] is not None:
                        raise NotImplementedError(
                            f"walks along edge {corner.edge}, which faces walk twice"
                        )
                    self.sides[corner.edge][corner.back] = number
                    self._before[corner.edge, corner.back] = loop[place - 1].edge
                    edges.append(corner.edge)
                    vertices.append(draft.start(corner))
            self.faces.append(edges)
            self.corners.append(vertices)
        self.touching: list[list[int]] = [[] for _ in self.points]
        for edge, (start, end) in enumerate(self.ends):
            self.touching[start].append(edge)
            self.touching[end].append(edge)
        self._around: dict[int, list[int]] = {}

    def is_border(self, edge: int) -> bool:
        return None in self.sides[edge]

    def other_end(self, edge: int, vertex: int) -> int:
        start, end = self.ends[edge]
        return end if start == vertex else start

    def _leaving(self, edge: int, vertex: int) -> tuple[int, bool]:
        """An edge by the side it leaves a vertex on."""
        return edge, self.ends[edge][0] != vertex

    def edges_around(self, vertex: int) -> list[int]:
        """The edges of a vertex one after the other, from the border one no
        face walks to it, else from the last one. Those of a vertex several
        fans of faces meet at go from the last to the first."""
        found = self._around.get(vertex)
        if found is not None:
            return found
        near = self.touching[vertex]
        brought = {self._before.get(self._leaving(edge, vertex)) for edge in near}
        first = [edge for edge in near if edge not in brought]
        edge = first[0] if first else max(near, default=None)
        found = []
        passed = set()
        while edge is not None and edge not in passed:
            found.append(edge)
            passed.add(edge)
            edge = self._before.get(self._leaving(edge, vertex))
        if len(found) != len(near):
            found = sorted(near, reverse=True)
        self._around[vertex] = found
        return found

    def _across(self, edge: int, vertex: int) -> int | None:
        """The edge a loop goes on with past a vertex, one of four edges
        between faces."""
        near = self.touching[vertex]
        if len(near) != 4 or any(self.is_border(other) for other in near):
            return None
        near = self.edges_around(vertex)
        return near[(near.index(edge) + 2) % 4]

    def loop(self, edge: int) -> list[int]:
        """The edges in line with one, which comes twice in a closed loop."""

        def follow(vertex: int) -> list[int]:
            found = []
            last = edge
            while True:
                after = self._across(last, vertex)
                if after is None:
                    return found
                found.append(after)
                if after == edge:
                    return found
                last = after
                vertex = self.other_end(after, vertex)

        start, end = self.ends[edge]
        found = [edge, *follow(start)]
        if found[-1] == edge and len(found) > 1:
            return found
        return [*reversed(follow(end)), *found]

    def border(self, edge: int) -> list[int]:
        """The border edges joined to one, which comes last too, none for an
        edge between faces."""
        if not self.is_border(edge):
            return []
        found = [edge]
        seen = {edge}
        for near in found:
            start, end = self.ends[near]
            for vertex in (start,) if near == edge else (start, end):
                for other in self.edges_around(vertex):
                    if self.is_border(other) and other not in seen:
                        seen.add(other)
                        found.append(other)
        return [*found, edge]

    def loop_or_border(self, edge: int) -> list[int]:
        return self.border(edge) if self.is_border(edge) else self.loop(edge)

    def ring(self, edge: int) -> list[int]:
        """The edges across the quads next to one another from an edge, which
        comes twice in a closed ring."""
        seen = set()

        def follow(face: int | None) -> list[int]:
            found: list[int] = []
            last = edge
            while face is not None and face not in seen:
                seen.add(face)
                around = self.faces[face]
                if len(around) != 4:
                    break
                last = around[(around.index(last) + 2) % 4]
                found.append(last)
                if last == edge:
                    break
                one, other = self.sides[last]
                face = other if one == face else one
            return found

        first, second = self.sides[edge]
        before = follow(first)
        if edge in before:
            return [edge, *before]
        after = follow(second)
        if not before:
            return [edge, *after]
        return [*reversed(after), edge, *before]

    def shell(self, face: int) -> list[int]:
        """The faces joined to one by a vertex, the nearest first."""
        found = [face]
        seen = {face}
        for near in found:
            for vertex in self.corners[near]:
                for edge in self.edges_around(vertex):
                    _, back = self._leaving(edge, vertex)
                    other = self.sides[edge][back]
                    if other is not None and other not in seen:
                        seen.add(other)
                        found.append(other)
        return found

    def path(self, start: int, end: int) -> list[int]:
        """The edges that lead from a vertex to another close to the straight
        line between them, from the last one, in 32 bit floats."""
        origin = self.points[start]
        x, y, z = [single(b - a) for a, b in zip(origin, self.points[end])]
        long = single(math.sqrt(_squares(x, y, z)))
        scale = single(1 / long) if long else 0.0
        way = [single(x * scale), single(y * scale), single(z * scale)]

        def away(vertex: int) -> float:
            """The square of how far a vertex is from the line."""
            x, y, z = [single(b - a) for a, b in zip(origin, self.points[vertex])]
            along = single(single(way[0] * x) + single(way[1] * y))
            along = single(along + single(way[2] * z))
            x = single(x - single(way[0] * along))
            y = single(y - single(way[1] * along))
            return _squares(x, y, single(z - single(way[2] * along)))

        offsets: dict[int, float] = {}
        lengths = {start: 0.0}
        # The edge each vertex is reached by, and from where
        steps: dict[int, tuple[int, int]] = {}
        shortest = _FAR
        found = [start]
        while found:
            reached: dict[int, None] = {}
            for vertex in found:
                for edge in self.edges_around(vertex):
                    other = self.other_end(edge, vertex)
                    if other not in offsets:
                        offsets[other] = away(other)
                    length = single(offsets[other] + lengths[vertex])
                    if length >= lengths.get(other, _FAR):
                        continue
                    lengths[other] = length
                    steps[other] = edge, vertex
                    if length < shortest:
                        if other == end:
                            shortest = length
                        reached[other] = None
            found = list(reached)
        edges = []
        vertex = end
        while vertex in steps:
            edge, vertex = steps[vertex]
            edges.append(edge)
        return edges


def _squares(x: float, y: float, z: float) -> float:
    return single(single(single(y * y) + single(x * x)) + single(z * z))


def _between(first: int, last: int, row: list[int]) -> list[int]:
    """The part of a row between two of its edges, the shorter way round a
    closed one, none when it lacks one of them."""
    if first not in row or last not in row:
        return []
    if len(row) > 1 and row[0] == row[-1] and row[0] in (first, last):
        place = row.index(last if row[0] == first else first)
        if len(row) - place - 1 < place:
            return row[place:]
        return row[: place + 1]
    start, end = sorted((row.index(first), row.index(last)))
    return row[start : end + 1]


def _limited(row: list[int], named: Collection[int]) -> list[int] | None:
    """The part of a loop or a ring between the items named, the longest gap
    left out of a closed one, None for those next to one another."""
    count = len(row)
    chosen = [place for place, item in enumerate(row) if item in named]
    if count < 2 or not chosen:
        return None
    if count < 4 or row[0] != row[-1]:
        start, end = chosen[0], chosen[-1]
        if end - start + 1 == len(chosen):
            return None
        return row[start : end + 1]
    gap = 1
    around = None
    for start, end in zip(chosen, chosen[1:]):
        if end - start > gap:
            gap = end - start
            around = start, end
    if row[0] not in named:
        start, end = chosen[0], chosen[-1]
        seam = start + count - 2 - end
        if start != end and gap < seam:
            return row[start : end + 1] if seam < count - 2 else None
    else:
        rest = [place for place in range(1, count) if row[place] not in named]
        if rest and rest[-1] <= gap:
            return None
    if around is None or gap >= count - 2:
        return None
    return row[: around[0] + 1] + row[around[1] :]


def _vertices_along(net: Net, row: list[int]) -> list[int]:
    """The vertices of the edges of a loop, in order."""
    if len(row) == 1:
        return list(net.ends[row[0]])
    found = []
    for edge, after in zip(row, row[1:]):
        start, end = net.ends[edge]
        found.append(end if start in net.ends[after] else start)
    if row[0] == row[-1]:
        return [*found, found[0]]
    start, end = net.ends[row[-1]]
    if start in net.ends[row[-2]]:
        return [*found, start, end]
    return [*found, end, start]


def _loops_of_vertices(net: Net, named: set[int], recent: bool) -> set[int]:
    """The vertices of the loops that go through vertices named next to one
    another, then of those between vertices named apart. `recent` for Maya
    2025, which goes along borders and both ways round a closed loop."""
    found: set[int] = set()
    for vertex in sorted(named):
        if vertex in found:
            continue
        for edge in net.edges_around(vertex):
            if net.other_end(edge, vertex) in named:
                for other in net.loop_or_border(edge):
                    found.update(net.ends[other])
                break
    for vertex in sorted(named):
        if vertex in found:
            continue
        met: set[int] = set()
        for edge in net.edges_around(vertex):
            if edge in met:
                continue
            row = net.loop_or_border(edge) if recent else net.loop(edge)
            if not recent:
                met.update(row)
            found.update(_limited(_vertices_along(net, row), named) or ())
    return found


def _rows_of_edges(
    walk: Callable[[int], list[int]], named: Collection[int]
) -> set[int]:
    """The edges of the loops or the rings edges named are on."""
    found: set[int] = set()
    for edge in sorted(named):
        if edge not in found:
            row = walk(edge)
            found.update(_limited(row, named) or row)
    return found


class Walked(NamedTuple):
    """The components a walk gives."""

    # What `polySelect` answers
    answer: list[Any] | None
    # The names of the components
    texts: list[str]


_WALKS = (
    "edgeBorder",
    "edgeBorderPath",
    "edgeRing",
    "edgeRingPath",
    "edgeLoop",
    "edgeLoopOrBorder",
    "edgeLoopPath",
    "extendToShell",
    "shortestEdgePath",
)
CHANGES = ("add", "deselect", "replace", "toggle")


def _numbers(flag: str, value: Any) -> list[int]:
    """The components a flag is given, one or a list of them."""
    found = []
    for number in value if isinstance(value, tuple) else several(value):
        if int(number) < 0:
            raise TypeError(f"Invalid arguments for flag '{flag}'")
        found.append(int(number))
    return found


def _mesh_words(wiring: Wiring, words: list[str]) -> list[tuple[Node, str]]:
    """The meshes words name, by themselves or by their components."""
    names = wiring.names
    found = []
    for word in words:
        if is_component(names, word):
            node, path, _, _ = component_of(names, word)
            meshes = [(node, path)] if node.type == "mesh" else []
        else:
            meshes = meshes_of(names, word)
        found += [named for named in meshes if named not in found]
    return found


def _net(wiring: Wiring, node: Node, placed: bool = False) -> Net:
    """The net of a mesh, `placed` when the places of its points matter."""
    if not placed:
        return wiring.once(node, "net", lambda: Net(topology(wiring, node)))
    mesh = shaped(wiring, node)
    assert isinstance(mesh, geo.Mesh)  # told by the type of the shape
    return wiring.once(node, "net placed", lambda: Net(mesh))


# The flags of `polyInfo` that list components, in the order Maya does
BROKEN = ("nonManifoldEdges", "nonManifoldVertices", "laminaFaces")


def _broken(mesh: geo.Mesh) -> tuple[list[int], list[int], list[int]]:
    """The edges of a mesh of more than two faces or of two that walk them
    the same way, the vertices they end at with those whose faces do not all
    follow each other, and the faces with the edges of a lower one."""
    draft = polygons.Draft(mesh)
    users = draft.users()
    edges = []
    vertices = set()
    around: list[list[int]] = [[] for _ in draft.points]
    for number, edge in enumerate(draft.edges):
        faces = users[number]
        backs = [corner.back for _, corner in faces]
        if len(faces) > 2 or (len(faces) == 2 and backs[0] == backs[1]):
            edges.append(number)
            vertices.update((edge.start, edge.end))
        around[edge.start].append(number)
        around[edge.end].append(number)
    for vertex, held in enumerate(around):
        places: dict[int, int] = {}
        for number in held:
            for face, _ in users[number]:
                places.setdefault(face, len(places))
        joined = Roots(len(places))
        apart = len(places)
        for number in held:
            faces = users[number]
            for face, _ in faces[1:]:
                apart -= joined.join(places[faces[0][0]], places[face])
        if apart > 1:
            vertices.add(vertex)
    lamina = []
    seen = set()
    for number, face in enumerate(draft.faces):
        key = frozenset(corner.edge for loop in face.loops for corner in loop)
        if key in seen:
            lamina.append(number)
        seen.add(key)
    return edges, sorted(vertices), lamina


def broken_parts(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    """The components of meshes `polyInfo` finds wrong, mesh by mesh, None
    with none. Components named stand for their mesh."""
    check_flags("polyInfo", flags, (*BROKEN, "invalidEdges", "invalidVertices"))
    told = []
    for node, path in _mesh_words(wiring, strings(args)):
        name = holder_name(wiring.names, node, path)
        broken = _broken(topology(wiring, node))
        for flag, kind, found in zip(BROKEN, ("e", "vtx", "f"), broken):
            if flags.get(flag):
                told += [f"{name}.{text}" for text in ranges(kind, found)]
    return told or None


def walk(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Walked:
    """`polySelect`, the walks asked on the first mesh named."""
    others = ("query", "noSelection", "asSelectString", *CHANGES)
    check_flags("polySelect", flags, (*_WALKS, *others))
    alone = [flag for flag in ("noSelection", *CHANGES) if flags.get(flag)]
    if flags.get("shortestEdgePath") is not None:
        alone.append("shortestEdgePath")
    if len(alone) > 1:
        raise RuntimeError(f"polySelect takes one of {' and '.join(alone)}")
    meshes = _mesh_words(wiring, strings(args))
    if not meshes:
        raise RuntimeError(
            "This command requires at least 1 argument to be specified or "
            "selected; found 0."
        )
    node, path = meshes[0]
    if flags.get("shortestEdgePath") is None:
        net = _net(wiring, node)
    else:
        net = _net(wiring, node, placed=True)
    edges: list[int] = []
    faces: list[int] = []
    alone_walks = {
        "edgeBorder": net.border,
        "edgeRing": net.ring,
        "edgeLoop": net.loop,
        "edgeLoopOrBorder": net.loop_or_border,
    }
    for flag in _WALKS:
        value = flags.get(flag)
        if value is None:
            continue
        if flag == "extendToShell":
            for face in _numbers(flag, value):
                if face < len(net.faces):
                    faces += net.shell(face)
        elif flag == "shortestEdgePath":
            for pair in several(value):
                start, end = _numbers(flag, pair)
                if max(start, end) < len(net.points):
                    edges += net.path(start, end)
        elif flag in alone_walks:
            for edge in _numbers(flag, value):
                if edge < len(net.ends):
                    edges += alone_walks[flag](edge)
        else:
            follow = alone_walks[flag[: -len("Path")]]
            for pair in several(value):
                start, end = _numbers(flag, pair)
                if max(start, end) < len(net.ends):
                    edges += _between(start, end, follow(start))
    owner = holder_name(wiring.names, node, path)
    texts = []
    for kind, picked in (("e", edges), ("f", faces)):
        texts += [f"{owner}.{text}" for text in ranges(kind, sorted(set(picked)))]
    if flags.get("asSelectString"):
        return Walked(texts or None, texts)
    return Walked(edges or faces or None, texts)


def walk_components(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str]:
    """`polySelectSp`, the loops or the rings of the components of each word
    in a row on a mesh."""
    check_flags("polySelectSp", flags, ("query", "loop", "ring"))
    if not (flags.get("loop") or flags.get("ring")):
        return []
    groups: list[tuple[Node, str, dict[str, set[int]]]] = []
    for word in strings(args):
        if not is_component(wiring.names, word):
            wiring.names.one(word)
            continue
        (asked,) = components(wiring, [word])
        if asked.node.type != "mesh":
            continue
        if not groups or groups[-1][1] != asked.path:
            groups.append((asked.node, asked.path, {}))
        groups[-1][2].setdefault(asked.kind, set()).update(asked.picked)
    texts = []
    for node, path, kinds in groups:
        net = _net(wiring, node)
        picked: dict[str, Iterable[int]] = {}
        if flags.get("loop"):
            if "f" in kinds:
                raise NotImplementedError("polySelectSp of faces")
            picked["e"] = _rows_of_edges(net.loop_or_border, kinds.get("e", ()))
            named = kinds.get("vtx", set())
            year = maya_year(wiring.names.scene.version)
            picked["vtx"] = _loops_of_vertices(net, named, year > 2022)
            if 2022 < year < 2025:
                if picked["vtx"] != _loops_of_vertices(net, named, False):
                    raise NotImplementedError("polySelectSp of vertices in this Maya")
        else:
            picked["e"] = _rows_of_edges(net.ring, kinds.get("e", ()))
        owner = holder_name(wiring.names, node, path)
        for kind, numbers in picked.items():
            texts += [f"{owner}.{text}" for text in ranges(kind, sorted(numbers))]
    return texts


# What `polySelectConstraint` calls each kind of component
_KINDS = {1: "vtx", 8: "f", 0x8000: "e"}
# The flags for components of one kind only
_ONE_KIND = {
    "order": "vtx",
    "orderbound": "vtx",
    "size": "f",
    "length": "e",
    "lengthbound": "e",
}


class Constraint:
    """What `polySelectConstraint` holds for the session. It picks components
    when it is run with `mode` 3, and leaves what `select` picks alone."""

    def __init__(self) -> None:
        self._held: dict[str, Any] = {
            "mode": 0,
            "type": 0,
            "where": 0,
            "size": 0,
            "order": False,
            "orderbound": (0, 0),
            "length": False,
            "lengthbound": (0.0, 0.0),
        }

    def run(
        self, wiring: Wiring, words: list[str], flags: dict[str, Any]
    ) -> list[str] | None:
        """The components of the meshes selected that are as asked, None when
        the selection stays."""
        check_flags("polySelectConstraint", flags, ("disable", *self._held))
        held = dict(self._held)
        if flags.get("disable"):
            # What components of another kind are asked stays
            held.update(mode=0, where=0)
            for flag, only in _ONE_KIND.items():
                if only == _KINDS.get(held["type"]) and not flag.endswith("bound"):
                    held[flag] = 0
        kind = _KINDS.get(flags.get("type", held["type"]))
        for flag, only in _ONE_KIND.items():
            if flags.get(flag) is not None and kind != only:
                raise NotImplementedError(f"polySelectConstraint -{flag} of {kind}")
        for flag in held:
            if flags.get(flag) is not None:
                held[flag] = flags[flag]
        if held["mode"] not in (0, 3):
            raise NotImplementedError(f"polySelectConstraint -mode {held['mode']}")
        if held["mode"] and kind is None:
            raise NotImplementedError(f"polySelectConstraint -type {held['type']}")
        self._held = held
        if kind is None or not held["mode"]:
            return None
        found = []
        for node, path in _mesh_words(wiring, words):
            picked = self._picked(wiring, node, path, kind)
            owner = holder_name(wiring.names, node, path)
            found += [f"{owner}.{text}" for text in ranges(kind, picked)]
        return found

    def _picked(self, wiring: Wiring, node: Node, path: str, kind: str) -> list[int]:
        held = self._held
        measured = kind == "e" and held["length"]
        net = _net(wiring, node, measured)
        if kind == "e":
            borders = {edge for edge in range(len(net.ends)) if net.is_border(edge)}
            chosen = range(len(net.ends))
        elif kind == "f":
            borders = set()
            for number, edges in enumerate(net.faces):
                if any(net.is_border(edge) for edge in edges):
                    borders.add(number)
            chosen = range(len(net.faces))
        else:
            borders = set()
            for edge, ends in enumerate(net.ends):
                if net.is_border(edge):
                    borders.update(ends)
            chosen = range(len(net.points))
        found = list(chosen)
        if held["where"]:
            inside = held["where"] == 2
            found = [number for number in found if (number in borders) != inside]
        if kind == "vtx" and held["order"]:
            low, high = sorted(held["orderbound"])
            found = [n for n in found if low <= len(net.touching[n]) <= high]
        if kind == "f" and held["size"]:
            size = held["size"]
            found = [n for n in found if min(len(net.faces[n]), 5) == size + 2]
        if measured:
            matrix = parent_matrix(wiring, path)
            places = [point(place, matrix) for place in net.points]
            low, high = sorted(held["lengthbound"])
            kept = []
            for edge in found:
                start, end = net.ends[edge]
                long = polygons.length_between(places[start], places[end])
                if low <= long <= high:
                    kept.append(edge)
            found = kept
        return found
