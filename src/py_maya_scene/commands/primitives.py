"""Polygon primitives as Maya builds them, their points in 32 bit floats."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, List, NamedTuple, Tuple

from ..ascii.values import face_words
from ..binary import geometry as geo
from ..binary import scene_chunks as sc
from ..binary.scene_chunks import float32_or_infinity as single
from .component_names import ranges

if TYPE_CHECKING:
    from ..models.node import Node
    from ..storage.base import Geometry
    from .connections import Wiring

# A component tag, its name, then the components as `.ma` writes them
Tag = Tuple[str, List[str]]
_Direction = Tuple[float, float, float]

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


def plain_mesh(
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
    frame = _FRAMES.get((axis[0], axis[1], axis[2]))
    if frame is None:
        side, up = _plane_sides(axis)
        ahead = (-up[0], -up[1], -up[2])
    else:
        side, _, ahead = frame
    if width <= 0 or height <= 0 or across < 1 or down < 1:
        raise NotImplementedError("polyPlane of no size or no subdivision")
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
    sections = geo.encode_tags(
        [(name, sc.encode_components(texts, True)) for name, texts in listed]
    )
    return plain_mesh(points, edges, faces, spread, ids, sections), listed


def direction(vector: tuple[float, ...]) -> tuple[float, float, float]:
    """An axis of a creator node, which Maya counts as a length, 10 along y
    in a scene in millimetres, as a direction."""
    length = math.sqrt(sum(number * number for number in vector))
    if not length:
        return vector[0], vector[1], vector[2]
    return vector[0] / length, vector[1] / length, vector[2] / length


class Created(NamedTuple):
    """The geometry nodes give a shape, and the component tags of a mesh."""

    geometry: Geometry
    tags: list[Tag]


def surface_plane(
    width: float,
    height: float,
    patches: tuple[int, int],
    degree: int,
    sides: tuple[_Direction, _Direction],
    pivot: _Direction,
) -> geo.NurbsSurface:
    """The surface of `nurbsPlane`, `sides` the directions of u and v."""
    knots = []
    places = []
    for count, length in zip(patches, (width, height)):
        inner = [index / count for index in range(1, count)]
        line = [0.0] * degree + inner + [1.0] * degree
        knots.append(line)
        places.append(
            [
                length * (sum(line[start : start + degree]) / degree - 0.5)
                for start in range(count + degree)
            ]
        )
    points: list[float] = []
    for across in places[0]:
        for along in places[1]:
            for axis in range(3):
                move = across * sides[0][axis] + along * sides[1][axis]
                points.append(pivot[axis] + move)
    u, v = patches
    return geo.NurbsSurface(
        degree, degree, u, v, 0, 0, False, 3, knots[0], knots[1], points, b"N"
    )


def _plane_sides(axis: tuple[float, ...]) -> tuple[_Direction, _Direction]:
    """The directions of u and v of a `nurbsPlane`, x and y through the
    shortest rotation from z to its axis."""
    x, y, z = direction(axis)
    if z < -1 + 1e-9:
        return (1.0, 0.0, 0.0), (0.0, -1.0, 0.0)
    share = 1 / (1 + z)
    return (1 - x * x * share, -x * y * share, -x), (
        -x * y * share,
        1 - y * y * share,
        -y,
    )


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
            direction(normal),
            (center[0] * linear, center[1] * linear, center[2] * linear),
            node.attr("sections").value,
            node.attr("degree").value,
        )
        return Created(curve, [])
    if node.type == "makeNurbPlane":
        width = node.attr("width").value * linear
        x, y, z = node.attr("pivot").value
        flat_surface = surface_plane(
            width,
            width * node.attr("lengthRatio").value,
            (node.attr("patchesU").value, node.attr("patchesV").value),
            node.attr("degree").value,
            _plane_sides(node.attr("axis").value),
            (x * linear, y * linear, z * linear),
        )
        return Created(flat_surface, [])
    if node.type not in ("polyCube", "polyPlane", "polySphere"):
        return None
    axis = direction(node.attr("axis").value)
    if node.type == "polySphere":
        if node.attr("createUVs").value not in (0, 1, 2):
            return None
        ball = sphere(
            node.attr("radius").value * linear,
            node.attr("subdivisionsAxis").value,
            node.attr("subdivisionsHeight").value,
            axis,
            node.attr("createUVs").value,
        )
        return Created(ball, [])
    if node.type == "polyCube":
        box = cube(
            node.attr("width").value * linear,
            node.attr("height").value * linear,
            node.attr("depth").value * linear,
            (
                node.attr("subdivisionsWidth").value,
                node.attr("subdivisionsHeight").value,
                node.attr("subdivisionsDepth").value,
            ),
            axis,
            node.attr("createUVs").value,
        )
        return Created(*box)
    flat = plane(
        node.attr("width").value * linear,
        node.attr("height").value * linear,
        node.attr("subdivisionsWidth").value,
        node.attr("subdivisionsHeight").value,
        axis,
        node.attr("createUVs").value,
    )
    return Created(*flat)


# Where the UVs of a cube start and end across it, where those of its right and
# left sides start at the back, and where they end up, by `createUVs`
_CUBE_SPANS = {
    1: (0.0, 1.0, 2.0, -1.0, 4.0),
    3: (0.33, 0.66333333, 1.0, 0.0, 1.0),
    4: (0.375, 0.625, 0.875, 0.125, 1.0),
}


def cube(
    width: float,
    height: float,
    depth: float,
    counts: tuple[int, int, int],
    axis: _Direction,
    uvs: int,
) -> tuple[geo.Mesh, list[Tag]]:
    """The mesh of `polyCube`, sizes in centimetres, and its tags. Rows of
    points go around the front, top, back and bottom, then come those inside
    the right side and the left side, from the bottom up."""
    if uvs not in (0, 1, 2, 3, 4):
        raise NotImplementedError(f"polyCube with createUVs {uvs}")
    if min(width, height, depth) <= 0 or min(counts) < 1:
        raise NotImplementedError("polyCube of no size or no subdivision")
    across, high, deep = counts
    columns = _side(width, across)
    levels = _side(height, high)
    # From the back to the front
    slices = _side(depth, deep)
    around = [(y, slices[-1]) for y in levels[:-1]]
    around += [(levels[-1], -z) for z in slices[:-1]]
    around += [(-y, slices[0]) for y in levels[:-1]]
    around += [(levels[0], z) for z in slices[:-1]]
    rows = len(around)
    places = [(x, y, z) for y, z in around for x in columns]
    inside: list[list[list[int]]] = []
    for x in (columns[-1], columns[0]):
        side = []
        for y in levels[1:-1]:
            first = len(places)
            places += [(x, y, z) for z in slices[1:-1]]
            side.append(list(range(first, len(places))))
        inside.append(side)
    points = _turned(places, axis)

    edges: list[int] = []
    known: dict[tuple[int, int], int] = {}

    def edge(first: int, second: int, hard: bool) -> None:
        known[first, second] = len(edges) // 2
        known[second, first] = -1 - len(edges) // 2
        edges.extend((first | geo.HARD if hard else first, second))

    def rim(row: int, column: int) -> int:
        return row % rows * (across + 1) + column

    corners = (0, high, high + deep, 2 * high + deep)
    for row in range(rows):
        for column in range(across):
            edge(rim(row, column), rim(row, column + 1), row in corners)
    for row in range(rows):
        for column in range(across + 1):
            edge(rim(row, column), rim(row + 1, column), column in (0, across))
    # The points of the right and left sides by level, from the back to the front
    sides: list[list[list[int]]] = []
    for column, side in zip((across, 0), inside):
        grid = [[rim(2 * high + deep + index, column) for index in range(deep + 1)]]
        for level, middle in enumerate(side, 1):
            back = rim(2 * high + deep - level, column)
            grid.append([back, *middle, rim(level, column)])
        grid.append([rim(high + deep - index, column) for index in range(deep + 1)])
        sides.append(grid)
        for line in grid[1:-1]:
            for first, second in zip(line, line[1:]):
                edge(first, second, False)
        for lower, upper in zip(grid, grid[1:]):
            for first, second in zip(lower[1:-1], upper[1:-1]):
                edge(first, second, False)

    loops = []
    for row in range(rows):
        for column in range(across):
            loops.append(
                [
                    rim(row, column),
                    rim(row, column + 1),
                    rim(row + 1, column + 1),
                    rim(row + 1, column),
                ]
            )
    right, left = sides
    loops += [
        [low[i + 1], low[i], up[i], up[i + 1]]
        for low, up in zip(right, right[1:])
        for i in range(deep)
    ]
    loops += [
        [low[i], low[i + 1], up[i + 1], up[i]]
        for low, up in zip(left, left[1:])
        for i in range(deep)
    ]
    faces: list[int] = []
    for loop in loops:
        faces += face_words([[known[pair] for pair in zip(loop, loop[1:] + loop[:1])]])
    spread, ids = _cube_uvs(counts, uvs)
    listed = []
    first = 0
    lengths = (high, deep, high, deep)
    for name, length in zip(("front", "top", "back", "bottom"), lengths):
        listed.append((name, ranges("f", list(range(first, first + length * across)))))
        first += length * across
    for name in ("right", "left"):
        listed.append((name, ranges("f", list(range(first, first + high * deep)))))
        first += high * deep
    listed.sort()
    sections = geo.encode_tags(
        [(name, sc.encode_components(texts, True)) for name, texts in listed]
    )
    return plain_mesh(points, edges, faces, spread, ids, sections), listed


def _cube_uvs(counts: tuple[int, int, int], uvs: int) -> tuple[list[float], list[int]]:
    """The UVs of a cube and the UV of each corner of its faces. `createUVs`
    2 gives each side a square of its own, the others keep the sides in one
    piece."""
    across, high, deep = counts
    lengths = (high, deep, high, deep)
    corners = 4 * across * 2 * (high + deep) + 8 * high * deep
    if not uvs:
        return [], [-1] * corners
    spread: list[float] = []
    ids: list[int] = []

    def grid(wide: int, tall: int, flip: bool) -> None:
        """A square of UVs, the faces of a row from its end with `flip`."""
        first = len(spread) // 2
        for v in _steps(0.0, 1.0 / tall, tall):
            for u in _steps(0.0, 1.0 / wide, wide):
                spread.extend((u, v))
        for row in range(tall):
            for column in range(wide):
                place = wide - 1 - column if flip else column
                corner = first + row * (wide + 1) + place
                ids.extend((corner, corner + 1, corner + wide + 2, corner + wide + 1))

    if uvs == 2:
        for tall in lengths:
            grid(across, tall, False)
        grid(deep, high, True)
        grid(deep, high, False)
        return spread, ids
    start, stop, outer, inner, top = _CUBE_SPANS[uvs]
    quarter = top / 4
    heights = [0.0]
    for tall in lengths:
        heights += _steps(heights[-1], quarter / tall, tall)[1:]
    for v in heights:
        for u in _steps(start, (stop - start) / across, across):
            spread += [u, v]
    for row in range(sum(lengths)):
        for column in range(across):
            corner = row * (across + 1) + column
            ids += [corner, corner + 1, corner + across + 2, corner + across + 1]
    for far, step, column in ((outer, -quarter, across), (inner, quarter, 0)):
        lines = []
        for level in range(high + 1):
            first = len(spread) // 2
            for u in _steps(far, step / deep, deep - 1):
                spread += [u, heights[level]]
            line = list(range(first, first + deep))
            lines.append([*line, level * (across + 1) + column])
        for low, up in zip(lines, lines[1:]):
            for index in range(deep):
                face = [low[index], low[index + 1], up[index + 1], up[index]]
                if column:
                    face = [face[1], face[0], face[3], face[2]]
                ids += face
    return spread, ids


def _steps(start: float, step: float, count: int) -> list[float]:
    """Numbers a step apart, which Maya adds up in 32 bit floats."""
    found = [single(start)]
    for _ in range(count):
        found.append(single(found[-1] + single(step)))
    return found


def _side(size: float, count: int) -> list[float]:
    """The coordinates along a side of a cube cut in `count`."""
    half = single(single(size) / 2)
    return [*_steps(-half, single(size) / count, count - 1), half]


def _turned(places: list[_Direction], axis: _Direction) -> list[float]:
    """The points of a primitive that stands along y, turned the shortest way
    to its axis, half a turn around z to face down. It stays along y with no
    axis."""
    x, y, z = axis
    if (x, y, z) == (0.0, 1.0, 0.0) or not (x or y or z):
        return [value for place in places for value in place]
    if y < -1 + 1e-9:
        frame = ((-1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, 1.0))
    else:
        share = 1 / (1 + y)
        frame = (
            (1 - x * x * share, -x, -x * z * share),
            (x, y, z),
            (-x * z * share, -z, 1 - z * z * share),
        )
    points: list[float] = []
    for place in places:
        for column in range(3):
            points.append(single(sum(v * row[column] for v, row in zip(place, frame))))
    return points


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
    distances along one of radius 1."""
    side, up = _plane_sides(normal)
    if degree not in (1, 3) or sections < 3:
        raise NotImplementedError(f"circle of degree {degree} with {sections} sections")
    step = 2 * math.pi / sections
    corners = []
    if degree == 3:
        radius *= 3 / (2 + math.cos(step))
        for index in range(sections + 3):
            angle = math.pi / 2 + (index - 1) * step
            corners.append((math.cos(angle), math.sin(angle)))
    else:
        # Turned step by step, a fit goes by the last digits of the sides
        first, second = math.cos(math.pi / 2), math.sin(math.pi / 2)
        across, along = 1.0, 0.0
        for _ in range(sections + 1):
            corners.append(
                (first * across - second * along, first * along + second * across)
            )
            across, along = (
                across * math.cos(step) - along * math.sin(step),
                along * math.cos(step) + across * math.sin(step),
            )
    points: list[float] = []
    for x, y in corners:
        x, y = radius * x, radius * y
        for axis in range(3):
            points.append(center[axis] + x * side[axis] + y * up[axis])
    if degree == 3:
        knots = [float(index) for index in range(-2, sections + 3)]
        return geo.NurbsCurve(3, sections, 2, False, 3, knots, points)
    knots = [0.0]
    for start, end in zip(corners, corners[1:]):
        across, along = end[0] - start[0], end[1] - start[1]
        knots.append(knots[-1] + math.sqrt(across * across + along * along))
    return geo.NurbsCurve(1, sections, 0, False, 3, knots, points)


def sphere(
    radius: float, around: int, high: int, axis: _Direction, uvs: int
) -> geo.Mesh:
    """The mesh of `polySphere`, its radius in centimetres: rings of points
    from the bottom up and a point at each pole, quads between the rings and
    triangles to the poles."""
    if uvs not in (0, 1, 2) or around < 3 or high < 3 or radius <= 0:
        raise NotImplementedError(
            f"polySphere of {around} by {high} with createUVs {uvs}"
        )
    rings = high - 1
    places: list[_Direction] = []
    for ring in range(rings):
        latitude = -math.pi / 2 + (ring + 1) * math.pi / high
        across = radius * math.cos(latitude)
        for index in range(around):
            angle = -(index + 1) * 2 * math.pi / around
            places.append(
                (
                    single(across * math.cos(angle)),
                    single(radius * math.sin(latitude)),
                    single(across * math.sin(angle)),
                )
            )
    bottom, top = rings * around, rings * around + 1
    places += [(0.0, single(-radius), 0.0), (0.0, single(radius), 0.0)]
    points = _turned(places, axis)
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
    return plain_mesh(points, edges, faces, spread, ids)
