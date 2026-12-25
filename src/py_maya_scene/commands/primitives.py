"""Polygon primitives as Maya builds them, their points in 32 bit floats."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, List, NamedTuple, Tuple

from ..ascii.values import face_words
from ..binary import geometry as geo
from ..binary import scene_chunks as sc
from ..binary.scene_chunks import float32_or_infinity as single

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring

# A component tag, its name, then the components as `.ma` writes them
Tag = Tuple[str, List[str]]

# Where a plane's own x, y and z axes go for each axis it can face
_FRAMES = {
    (0, 1, 0): ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    (0, -1, 0): ((1, 0, 0), (0, -1, 0), (0, 0, -1)),
    (0, 0, 1): ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
    # Maya turns this one by a half turn, which leaves a sine of pi
    (0, 0, -1): ((1, 0, 0), (0, 0, -1), (0, 1, -single(math.sin(math.pi)))),
    (1, 0, 0): ((0, 0, -1), (1, 0, 0), (0, -1, 0)),
    (-1, 0, 0): ((0, 0, 1), (-1, 0, 0), (0, -1, 0)),
}


def _spaced(size: float, count: int, index: int) -> float:
    """A coordinate along a side of `size` cut in `count`, from its middle."""
    whole = single(size)
    return single(-single(whole / 2) + single(index * single(whole / count)))


def _mesh(
    points: list[float],
    edges: list[int],
    faces: list[int],
    spread: list[float],
    ids: list[int],
    sections: bytes = b"",
) -> geo.Mesh:
    """A mesh with one UV set, `map1`."""
    return geo.Mesh(
        points,
        edges,
        faces,
        [],
        0,
        0,
        [("map1", spread, ids)],
        0,
        [],
        None,
        None,
        None,
        [],
        sections,
    )


def plane(
    width: float,
    height: float,
    across: int,
    down: int,
    axis: tuple[float, float, float],
    uvs: int,
) -> tuple[geo.Mesh, list[Tag]]:
    """The mesh of `polyPlane`, sizes in centimetres, and its tags."""
    frame = _FRAMES.get((int(axis[0]), int(axis[1]), int(axis[2])))
    if frame is None or [float(v) for v in axis] != [int(v) for v in axis]:
        raise NotImplementedError("polyPlane but along an axis of the world")
    if width <= 0 or height <= 0 or across < 1 or down < 1:
        raise NotImplementedError("polyPlane of no size or no subdivision")
    side, _, ahead = frame
    points: list[float] = []
    for row in range(down + 1):
        z = -_spaced(height, down, row)
        for column in range(across + 1):
            x = _spaced(width, across, column)
            points += [single(x * a + z * b) for a, b in zip(side, ahead)]
    edges: list[int] = []
    right: dict[int, int] = {}
    below: dict[int, int] = {}
    tags: dict[str, list[int]] = {"back": [], "front": [], "left": [], "right": []}
    for row in range(down + 1):
        for column in range(across + 1):
            vertex = row * (across + 1) + column
            if column < across:
                right[vertex] = len(edges) // 2
                rim = row in (0, down)
                if rim:
                    tags["front" if row == 0 else "back"].append(right[vertex])
                edges += [vertex | geo.HARD if rim else vertex, vertex + 1]
            if row < down:
                below[vertex] = len(edges) // 2
                rim = column in (0, across)
                if rim:
                    tags["left" if column == 0 else "right"].append(below[vertex])
                edges += [vertex | geo.HARD if rim else vertex, vertex + across + 1]
    faces: list[int] = []
    ids: list[int] = []
    for row in range(down):
        for column in range(across):
            vertex = row * (across + 1) + column
            loop = [
                right[vertex],
                below[vertex + 1],
                -1 - right[vertex + across + 1],
                -1 - below[vertex],
            ]
            faces += face_words([loop])
            ids += [vertex, vertex + 1, vertex + across + 2, vertex + across + 1]
    spread: list[float] = []
    if uvs:
        if uvs not in (1, 2):
            raise NotImplementedError(f"polyPlane with createUVs {uvs}")
        wide, tall = 1.0, 1.0
        # With createUVs 2 the UVs keep the plane's proportions
        sizes = single(width), single(height)
        if uvs == 2 and sizes[0] > sizes[1]:
            tall = single(sizes[1] / sizes[0])
        elif uvs == 2:
            wide = single(sizes[0] / sizes[1])
        for row in range(down + 1):
            for column in range(across + 1):
                spread += [
                    single(column * single(wide / across)),
                    single(row * single(tall / down)),
                ]
    else:
        ids = [-1] * len(ids)
    named = sorted(tags.items())
    rim_edges = sorted(index for _, found in named for index in found)
    named.append(("rim", rim_edges))
    listed = [(name, ranges("e", found)) for name, found in sorted(named)]
    sections = geo.encode_mesh_tags(
        [(name, sc.encode_components(texts, True)) for name, texts in listed]
    )
    return _mesh(points, edges, faces, spread, ids, sections), listed


def ranges(kind: str, indices: list[int]) -> list[str]:
    """Indices as Maya writes them, consecutive ones as one range."""
    found = []
    ordered = sorted(set(indices))
    start = None
    previous = None
    for index in ordered + [None]:
        if index is not None and previous is not None and index == previous + 1:
            previous = index
            continue
        if start is not None:
            found.append(
                f"{kind}[{start}]"
                if start == previous
                else f"{kind}[{start}:{previous}]"
            )
        start = previous = index
    return found


def _direction(vector: tuple[float, ...]) -> tuple[float, float, float]:
    """An axis of a creator node, which Maya counts as a length, 10 along y
    in a scene in millimetres, as a direction."""
    length = math.sqrt(sum(number * number for number in vector))
    if not length:
        return vector[0], vector[1], vector[2]
    return vector[0] / length, vector[1] / length, vector[2] / length


class Created(NamedTuple):
    """The geometry a creator node gives, and the component tags of a mesh."""

    geometry: geo.Mesh | geo.NurbsCurve
    tags: list[Tag]


def created(wiring: Wiring, node: Node) -> Created | None:
    """What a creator node with nothing connected into it gives, None for
    one this library cannot make."""
    if any(d.node is node for _, _, d in wiring.entries(node)):
        return None
    linear = node.scene.units.size("linear")
    if node.type == "makeNurbCircle":
        sweep = node.attr("sweep").value * node.scene.units.size("angle")
        if abs(sweep - 2 * math.pi) > 1e-9 or node.attr("useTolerance").value:
            return None
        normal = node.attr("normal").value
        center = node.attr("center").value
        curve = circle(
            node.attr("radius").value * linear,
            _direction(normal),
            (center[0] * linear, center[1] * linear, center[2] * linear),
            node.attr("sections").value,
            node.attr("degree").value,
        )
        return Created(curve, [])
    if node.type not in ("polyCube", "polyPlane", "polySphere"):
        return None
    axis = node.attr("axis").value
    upright = _direction(axis) == (0.0, 1.0, 0.0)
    if node.type == "polySphere":
        if not upright or node.attr("createUVs").value not in (0, 1, 2):
            return None
        ball = sphere(
            node.attr("radius").value * linear,
            node.attr("subdivisionsAxis").value,
            node.attr("subdivisionsHeight").value,
            node.attr("createUVs").value,
        )
        return Created(ball, [])
    if node.type == "polyCube":
        counts = [
            node.attr(f"subdivisions{side}").value
            for side in ("Width", "Height", "Depth")
        ]
        if counts != [1, 1, 1] or not upright:
            return None
        if node.attr("createUVs").value not in (0, 3, 4):
            return None
        box = cube(
            node.attr("width").value * linear,
            node.attr("height").value * linear,
            node.attr("depth").value * linear,
            node.attr("createUVs").value,
        )
        return Created(*box)
    flat = plane(
        node.attr("width").value * linear,
        node.attr("height").value * linear,
        node.attr("subdivisionsWidth").value,
        node.attr("subdivisionsHeight").value,
        _direction(axis),
        node.attr("createUVs").value,
    )
    return Created(*flat)


# A cube's corners as halves of its sizes, its edges, faces and tags
_CORNERS = (
    (-1, -1, 1),
    (1, -1, 1),
    (-1, 1, 1),
    (1, 1, 1),
    (-1, 1, -1),
    (1, 1, -1),
    (-1, -1, -1),
    (1, -1, -1),
)
_CUBE_EDGES = (0, 1, 2, 3, 4, 5, 6, 7, 0, 2, 1, 3, 2, 4, 3, 5, 4, 6, 5, 7, 6, 0, 7, 1)
_CUBE_FACES = (
    (0, 5, -2, -5),
    (1, 7, -3, -7),
    (2, 9, -4, -9),
    (3, 11, -1, -11),
    (-12, -10, -8, -6),
    (10, 4, 6, 8),
)
_CUBE_TAGS = (
    ("back", 2),
    ("bottom", 3),
    ("front", 0),
    ("left", 5),
    ("right", 4),
    ("top", 1),
)
# The UVs of each `createUVs` layout and the UV of each face corner
_CUBE_IDS = (0, 1, 3, 2, 2, 3, 5, 4, 4, 5, 7, 6, 6, 7, 9, 8, 1, 10, 11, 3, 12, 0, 2, 13)
_CUBE_UVS = {
    3: ((0.33, 0.66333333), (1.0, 0.0)),
    4: ((0.375, 0.625), (0.875, 0.125)),
}


def cube(
    width: float, height: float, depth: float, uvs: int
) -> tuple[geo.Mesh, list[Tag]]:
    """The mesh of `polyCube` with one subdivision, sizes in centimetres,
    and its tags."""
    if uvs not in (0, 3, 4):
        raise NotImplementedError(f"polyCube with createUVs {uvs}")
    if min(width, height, depth) <= 0:
        raise NotImplementedError("polyCube of no size")
    halves = [single(single(size) / 2) for size in (width, height, depth)]
    points: list[float] = []
    for corner in _CORNERS:
        points += [sign * half for sign, half in zip(corner, halves)]
    edges = []
    for index in range(0, len(_CUBE_EDGES), 2):
        edges += [_CUBE_EDGES[index] | geo.HARD, _CUBE_EDGES[index + 1]]
    faces: list[int] = []
    for loop in _CUBE_FACES:
        faces += face_words([list(loop)])
    spread: list[float] = []
    ids = [-1] * len(_CUBE_IDS)
    if uvs:
        (left, right), (outer, inner) = _CUBE_UVS[uvs]
        for row in range(5):
            spread += [single(left), single(row / 4), single(right), single(row / 4)]
        for column in (outer, inner):
            spread += [single(column), 0.0, single(column), 0.25]
        ids = list(_CUBE_IDS)
    listed = [(name, [f"f[{face}]"]) for name, face in _CUBE_TAGS]
    sections = geo.encode_mesh_tags(
        [(name, sc.encode_components(texts, True)) for name, texts in listed]
    )
    return _mesh(points, edges, faces, spread, ids, sections), listed


# Where a circle's own x, y and z axes go for each normal it can have
_CIRCLE_FRAMES = {
    (0, 0, 1): ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    (0, 0, -1): ((1, 0, 0), (0, -1, 0), (0, 0, -1)),
    (0, 1, 0): ((1, 0, 0), (0, 0, -1), (0, 1, 0)),
    (0, -1, 0): ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
    (1, 0, 0): ((0, 0, -1), (0, 1, 0), (1, 0, 0)),
    (-1, 0, 0): ((0, 0, 1), (0, 1, 0), (-1, 0, 0)),
}


def circle(
    radius: float,
    normal: tuple[float, float, float],
    center: tuple[float, float, float],
    sections: int,
    degree: int,
) -> geo.NurbsCurve:
    """The curve of `circle`, sizes in centimetres. Of degree 3 it is
    periodic, its control points out of the circle so the curve runs near
    it, of degree 1 an open polygon on it with knots at its corners'
    distances along it."""
    frame = _CIRCLE_FRAMES.get((int(normal[0]), int(normal[1]), int(normal[2])))
    if frame is None or [float(v) for v in normal] != [int(v) for v in normal]:
        raise NotImplementedError("circle but with a normal along an axis of the world")
    if degree not in (1, 3) or sections < 3:
        raise NotImplementedError(f"circle of degree {degree} with {sections} sections")
    side, up, _ = frame
    step = 2 * math.pi / sections
    corners = []
    if degree == 3:
        reach = radius * 3 / (2 + math.cos(step))
        for index in range(sections + 3):
            corners.append((reach, math.pi / 2 + (index - 1) * step))
    else:
        for index in range(sections + 1):
            corners.append((radius, math.pi / 2 + index * step))
    points: list[float] = []
    for reach, angle in corners:
        x, y = reach * math.cos(angle), reach * math.sin(angle)
        for axis in range(3):
            points.append(center[axis] + x * side[axis] + y * up[axis])
    if degree == 3:
        knots = [float(index) for index in range(-2, sections + 3)]
        return geo.NurbsCurve(3, sections, 2, False, 3, knots, points)
    knots = [0.0]
    for index in range(sections):
        here, there = (
            points[index * 3 : index * 3 + 3],
            points[index * 3 + 3 : index * 3 + 6],
        )
        knots.append(
            knots[-1] + math.sqrt(sum((a - b) ** 2 for a, b in zip(here, there)))
        )
    return geo.NurbsCurve(1, sections, 0, False, 3, knots, points)


def sphere(radius: float, around: int, high: int, uvs: int) -> geo.Mesh:
    """The mesh of `polySphere`, its radius in centimetres: rings of points
    from the bottom up and a point at each pole, quads between the rings and
    triangles to the poles."""
    if uvs not in (0, 1, 2) or around < 3 or high < 3 or radius <= 0:
        raise NotImplementedError(
            f"polySphere of {around} by {high} with createUVs {uvs}"
        )
    rings = high - 1
    points: list[float] = []
    for ring in range(rings):
        latitude = -math.pi / 2 + (ring + 1) * math.pi / high
        across = radius * math.cos(latitude)
        for index in range(around):
            angle = -(index + 1) * 2 * math.pi / around
            points += [
                single(across * math.cos(angle)),
                single(radius * math.sin(latitude)),
                single(across * math.sin(angle)),
            ]
    bottom, top = rings * around, rings * around + 1
    points += [0.0, single(-radius), 0.0, 0.0, single(radius), 0.0]
    edges: list[int] = []

    def edge(first: int, second: int, smooth: bool) -> int:
        edges.extend((first if smooth else first | geo.HARD, second))
        return len(edges) // 2 - 1

    # Edges are smooth where the faces they part turn by less than 30 degrees
    flat_rings, flat_columns = high > 12, around > 12
    circle_edges = [
        [
            edge(ring * around + k, ring * around + (k + 1) % around, flat_rings)
            for k in range(around)
        ]
        for ring in range(rings)
    ]
    upright = [
        [
            edge(ring * around + k, (ring + 1) * around + k, flat_columns)
            for k in range(around)
        ]
        for ring in range(rings - 1)
    ]
    lower = [edge(bottom, k, flat_columns) for k in range(around)]
    upper = [edge((rings - 1) * around + k, top, flat_columns) for k in range(around)]
    faces: list[int] = []
    ids: list[int] = []
    row = around + 1
    for ring in range(rings - 1):
        for k in range(around):
            following = (k + 1) % around
            loop = [
                circle_edges[ring][k],
                upright[ring][following],
                -1 - circle_edges[ring + 1][k],
                -1 - upright[ring][k],
            ]
            faces += face_words([loop])
            start = ring * row + k
            ids += [start, start + 1, start + row + 1, start + row]
    poles = rings * row
    for k in range(around):
        loop = [-1 - circle_edges[0][k], -1 - lower[k], lower[(k + 1) % around]]
        faces += face_words([loop])
        ids += [k + 1, k, poles + (k if uvs == 2 else 0)]
    for k in range(around):
        loop = [circle_edges[rings - 1][k], upper[(k + 1) % around], -1 - upper[k]]
        faces += face_words([loop])
        start = (rings - 1) * row + k
        ids += [start, start + 1, poles + (around + k if uvs == 2 else 1)]
    spread: list[float] = []
    if uvs:
        # Maya adds up the steps between UVs in 32 bit floats
        step_u, step_v = single(1.0 / around), single(1.0 / high)
        columns = [0.0]
        for _ in range(around):
            columns.append(single(columns[-1] + step_u))
        v = 0.0
        for _ in range(rings):
            v = single(v + step_v)
            for u in columns:
                spread += [u, v]
        if uvs == 2:
            half = single(step_u / 2)
            for v in (0.0, 1.0):
                for k in range(around):
                    spread += [single(single(k * step_u) + half), v]
        else:
            spread += [0.5, 0.0, 0.5, 1.0]
    else:
        ids = [-1] * len(ids)
    return _mesh(points, edges, faces, spread, ids)
