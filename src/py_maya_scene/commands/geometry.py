"""The points and topology of shapes.

Points come from what a shape stores, its geometry and its tweaks. Maya
computes the points of a shape fed by another node, which is refused, but
history that keeps the topology (deformers, `groupParts`) leaves counts,
components and UVs to the original shape it starts from.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple, Tuple

from ..attribute_paths import root_name
from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity
from ..resolvers.file_attributes import type_chain
from .attributes import resolved
from .nodes import _intermediate
from .primitives import Created, Tag, created
from .transforms import (
    point,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..storage.base import Geometry
    from .connections import Wiring
    from .names import Names

Point = Tuple[float, float, float]
# The plug that feeds a shape's geometry, by shape type
_INPUTS = {
    "mesh": ("i", "inMesh"),
    "nurbsCurve": ("cr", "create"),
    "nurbsSurface": ("cr", "create"),
    "lattice": ("li", "latticeInput"),
}
# The tweaks a shape adds to the points it stores
_TWEAKS = {"mesh": "pt", "nurbsCurve": "cp", "nurbsSurface": "cp"}
# Nodes that change points but keep the topology, by the plug their input
# geometry comes in, measured on the deformers Maya puts on a mesh
_KEEPING = {
    "groupParts": ("ig", "inputGeometry"),
    "tweak": ("ip", "input"),
    "skinCluster": ("ip", "input"),
    "blendShape": ("ip", "input"),
    "ffd": ("ip", "input"),
    "cluster": ("ip", "input"),
    "deltaMush": ("ip", "input"),
    "softMod": ("ip", "input"),
    "wire": ("ip", "input"),
    "nonLinear": ("ip", "input"),
}


def _input(wiring: Wiring, node: Node, names: tuple[str, ...]) -> Any:
    """The plug that drives one of the node's plugs named `names`, or None."""
    for _, source, destination in wiring.entries(node):
        if destination.node is not node:
            continue
        base = root_name(destination.attribute)
        if base in names:
            return source
    return None


def geometry_input(shape: Node) -> tuple[str, ...]:
    """The short and the long name of the plug a shape takes its geometry
    from, none for another node."""
    kind = _shape_kind(shape)
    return () if kind is None else _INPUTS[kind]


def has_history(wiring: Wiring, shape: Node) -> bool:
    """Whether another node makes the geometry of a shape."""
    return _input(wiring, shape, geometry_input(shape)) is not None


def _shape_type(node: Node) -> str:
    kind = _shape_kind(node)
    if kind is None:
        raise NotImplementedError(f"the geometry of {node.name}, a {node.type}")
    return kind


class History(NamedTuple):
    """The creator node that makes the geometry of a shape, with the place
    of its connection, the plug it goes into and what it makes."""

    position: int
    creator: Node
    plug: Attribute
    created: Created


def history(wiring: Wiring, shape: Node) -> History | None:
    """What makes the geometry of a shape, None for a shape nothing makes,
    whatever drives its other plugs. Refused for a history that is more than
    one creator node this library computes."""
    kind = _shape_kind(shape)
    if kind is None:
        return None
    plug = shape.attr(_INPUTS[kind][0])
    found = wiring.into(plug)
    if found is None:
        return None
    position, source = found
    made = created(wiring, source.node)
    if made is not None:
        if kind == ("mesh" if isinstance(made.geometry, geo.Mesh) else "nurbsCurve"):
            return History(position, source.node, plug, made)
    raise NotImplementedError(f"the geometry of {shape.name}, which Maya computes")


# The mesh of a shape that nothing makes and that stores none
_NO_MESH = geo.Mesh([], [], [], [], 0, 0, [], 0, [], None, None, None, [], b"")


def _held(shape: Node) -> Geometry | None:
    """The geometry in the records of a shape."""
    found = shape._record.geometry()
    return _NO_MESH if found is None and shape.type == "mesh" else found


def stored(wiring: Wiring, node: Node) -> Geometry:
    """The geometry a shape stores, refused for one Maya computes."""
    if _shape_kind(node) is None:
        raise NotImplementedError(f"the geometry of {node.name}, a {node.type}")
    made = history(wiring, node)
    if made is not None:
        return made.created.geometry
    found = _held(node)
    if found is None:
        raise NotImplementedError(f"the geometry of {node.name}, which the file lacks")
    return found


def keep_tags(shape: Node, tags: list[Tag]) -> None:
    """Store the component tags a creator gives its mesh."""
    if not tags:
        return
    shape.scene._add_size(shape, "gtag", len(tags))
    for index, (tag, texts) in enumerate(tags):
        shape.attr(f"gtag[{index}].gtagnm")._write(tag)
        shape.attr(f"gtag[{index}].gtagcmp")._store_data(texts, "componentList")


def keep_uvs(shape: Node, mesh: geo.Mesh) -> None:
    """Store the UVs of the first set of a mesh in its shape."""
    spread = mesh.uv_sets[0][1]
    if spread:
        pairs = [(spread[i], spread[i + 1]) for i in range(0, len(spread), 2)]
        shape.attr("uvst[0].uvsp")._replace_elements(pairs)


def keep_made(shape: Node, made: Created) -> None:
    """Store in a shape the geometry a creator node made of it, as Maya
    writes a primitive made with no history. With no tags a mesh loses those
    it came with."""
    geometry, tags = made
    scene = shape.scene
    if isinstance(geometry, geo.NurbsCurve):
        scene._set_geometry(shape, geometry)
        # A curve with no history tweaks no point
        shape.attr("tweak")._write(False)
        return
    if not tags:
        geometry = geometry._replace(sections=b"")
    keep_tags(shape, tags)
    keep_uvs(shape, geometry)
    scene._add_mesh(shape, geometry, [0], [])


def topology(wiring: Wiring, node: Node) -> geo.Mesh:
    """The mesh a mesh shape's topology comes from: its own, or the one of
    the original shape history that keeps the topology starts from."""
    if _shape_type(node) != "mesh":
        raise NotImplementedError(f"the topology of {node.name}, no mesh")
    current = node
    plug = _input(wiring, current, _INPUTS["mesh"])
    while plug is not None:
        source = plug.node
        if source.type == "mesh":
            current = source
            plug = _input(wiring, current, _INPUTS["mesh"])
            continue
        if source.type not in _KEEPING:
            made = created(wiring, source)
            if made is not None and isinstance(made.geometry, geo.Mesh):
                return made.geometry
            raise NotImplementedError(
                f"the topology of {node.name}, which {source.type} {source.name} makes"
            )
        plug = _input(wiring, source, _KEEPING[source.type])
    found = _held(current)
    if not isinstance(found, geo.Mesh):
        raise NotImplementedError(f"the topology of {node.name}, which the file lacks")
    return found


def faces_of(mesh: geo.Mesh) -> list[list[list[int]]]:
    """The vertices of each loop of each face, in the face's order."""
    edges = mesh.edges
    faces: list[list[list[int]]] = []
    face: list[list[int]] = []
    loop: list[int] = []
    for word in mesh.faces:
        edge = word & geo.EDGE_INDEX
        first, second = edges[edge * 2] & ~geo.HARD & 0xFFFFFFFF, edges[edge * 2 + 1]
        loop.append(second if word & geo.REVERSED else first)
        if word & geo.LOOP_END:
            face.append(loop)
            loop = []
        if word & geo.FACE_END:
            faces.append(face)
            face = []
    return faces


def _edge_vertices(mesh: geo.Mesh, edge: int) -> tuple[int, int]:
    return mesh.edges[edge * 2] & 0x7FFFFFFF, mesh.edges[edge * 2 + 1]


def tweaks(node: Node) -> dict[int, Point]:
    """What a shape adds to its points, by index, in the scene's unit."""
    found = {}
    for index, moved in node.attr(_TWEAKS[_shape_type(node)])._element_values().items():
        x, y, z = moved[0] if isinstance(moved, list) else moved
        found[index] = (x, y, z)
    return found


def _controls(
    node: Node, found: Geometry, single: bool = False
) -> list[tuple[float, float, float, float]]:
    """The points of a shape in its own space with their weights, in
    centimetres, tweaks added, with `single` as Maya adds them, in 32 bit
    floats."""
    rounded = float32_or_infinity if single else float
    if isinstance(found, geo.Mesh):
        dimension, size = 3, 3
    elif isinstance(found, geo.Lattice):
        dimension, size = 3, 4
    else:
        dimension, size = found.dimension, found.dimension + found.rational
    numbers = found.points
    result = []
    for start in range(0, len(numbers), size):
        x, y = numbers[start], numbers[start + 1]
        z = numbers[start + 2] if dimension == 3 else 0.0
        weight = numbers[start + dimension] if size > dimension else 1.0
        result.append((x, y, z, weight))
    if _shape_type(node) not in _TWEAKS:
        return result
    linear = node.scene.units.size("linear")
    for index, (x, y, z) in tweaks(node).items():
        if index >= len(result):
            continue
        px, py, pz, weight = result[index]
        result[index] = (
            rounded(rounded(px) + rounded(x * linear)),
            rounded(rounded(py) + rounded(y * linear)),
            rounded(rounded(pz) + rounded(z * linear)),
            weight,
        )
    if single:
        return [(rounded(x), rounded(y), rounded(z), w) for x, y, z, w in result]
    return result


def points(wiring: Wiring, node: Node, single: bool = False) -> list[Point]:
    """The points of a shape in its own space, in centimetres, tweaks added,
    with `single` in 32 bit floats as Maya holds them."""
    return points_of(node, stored(wiring, node), single)


def points_of(node: Node, found: Geometry, single: bool = False) -> list[Point]:
    """`points` of a shape whose geometry was read before."""
    return [(x, y, z) for x, y, z, _ in _controls(node, found, single)]


def _shape_named(names: Names, word: str) -> tuple[Node, str]:
    """The shape a name or a component names, the one shape of a transform
    that is no intermediate object."""
    node, path = names.one(word)
    if node._is_shape:
        return node, path
    shapes = []
    for child in node.children:
        if child._is_shape and not _intermediate(child):
            shapes.append((child, f"{path}|{child.name}"))
    if len(shapes) != 1:
        raise NotImplementedError(f"the shape of {word}, which has none or several")
    return shapes[0]


def _shape_kind(node: Node) -> str | None:
    chain = type_chain(node.type, node.scene.version)
    for kind in _INPUTS:
        if kind in chain:
            return kind
    return None


def _placed(position: Point, matrix: list[float]) -> Point:
    x, y, z = point(position, matrix)
    return x, y, z


def _inserted(
    knots: list[float], points: list[list[float]], degree: int, value: float
) -> tuple[list[float], list[list[float]]]:
    """The knots and points once `value` is inserted one more time."""
    # The span the value ends when it ends the range
    span = len(points) - 1
    while knots[span] > value:
        span -= 1
    found = []
    for index in range(len(points) + 1):
        if index <= span - degree:
            found.append(points[index])
        elif index > span:
            found.append(points[index - 1])
        else:
            alpha = (value - knots[index]) / (knots[index + degree] - knots[index])
            mixed = []
            for a, b in zip(points[index], points[index - 1]):
                mixed.append(alpha * a + (1 - alpha) * b)
            found.append(mixed)
    return knots[: span + 1] + [value] + knots[span + 1 :], found


def _bezier(
    knots: list[float], points: list[list[float]], degree: int
) -> list[list[float]]:
    """The control points of the curve's spans as Bezier segments, each
    knot inside the range raised to the degree."""
    # Maya leaves out the first and last knot of the full vector
    full = [knots[0]] + list(knots) + [knots[-1]]
    start, end = full[degree], full[len(points)]
    values = []
    for value in full:
        if start <= value <= end and value not in values:
            values.append(value)
    for value in values:
        while full.count(value) < degree:
            full, points = _inserted(full, points, degree, value)
    first = max(i for i, v in enumerate(full) if v == start) - degree
    last = max(i for i, v in enumerate(full) if v == end) - degree
    return points[first : last + 1]


def _homogeneous(
    controls: list[tuple[float, float, float, float]],
) -> list[list[float]]:
    found = []
    for x, y, z, w in controls:
        found.append([x * w, y * w, z * w, w])
    return found


def _projected(found: list[list[float]]) -> list[Point]:
    result = []
    for x, y, z, w in found:
        result.append((x / w, y / w, z / w))
    return result


def hull(wiring: Wiring, node: Node, spans: bool) -> list[Point]:
    """The points whose box holds a shape, in its own space: the points of a
    mesh or a lattice, the control points of a curve, or with `spans` those
    of its Bezier segments, which a surface always gives."""
    if node.type == "baseLattice":
        return [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
    if node.type == "locator":
        linear = node.scene.units.size("linear")
        middle = node.attr("localPosition").value
        size = node.attr("localScale").value
        result = []
        for sign in (-1, 1):
            corner = []
            for axis in range(3):
                # Maya takes the scale in centimetres for one in the scene's unit
                reach = size[axis] * linear * linear
                corner.append(middle[axis] * linear + sign * reach)
            result.append((corner[0], corner[1], corner[2]))
        return result
    if _shape_kind(node) is None:
        raise NotImplementedError(f"the bounding box of {node.name}, a {node.type}")
    found = stored(wiring, node)
    controls = _controls(node, found)
    if isinstance(found, geo.NurbsCurve) and spans:
        return _projected(_bezier(found.knots, _homogeneous(controls), found.degree))
    if isinstance(found, geo.NurbsSurface):
        count_u = found.spans_u + found.degree_u
        count_v = found.spans_v + found.degree_v
        rows = []
        for u in range(count_u):
            row = _homogeneous(controls[u * count_v : (u + 1) * count_v])
            rows.append(_bezier(found.knots_v, row, found.degree_v))
        result = []
        for v in range(len(rows[0])):
            column = [row[v] for row in rows]
            result += _projected(_bezier(found.knots_u, column, found.degree_u))
        return result
    result = []
    for x, y, z, _ in controls:
        result.append((x, y, z))
    return result


def shown(wiring: Wiring, node: Node) -> bool:
    """Whether a node is visible by itself and no intermediate object,
    whatever hides what is above it."""
    if not resolved(wiring, node.attr("visibility")):
        return False
    return not (node._is_shape and _intermediate(node))


def _uv_set(mesh: geo.Mesh, name: str | None) -> tuple[list[float], list[int]]:
    if not mesh.uv_sets:
        return [], []
    if name is None:
        _, uvs, ids = mesh.uv_sets[mesh.current_uv]
        return uvs, ids
    for set_name, uvs, ids in mesh.uv_sets:
        if set_name == name:
            return uvs, ids
    raise RuntimeError(f"UV set {name} does not exist")
