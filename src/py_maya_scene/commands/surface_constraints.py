"""What the constraints to the shape of a mesh or of a curve give, where the
shape is nearest the driven node or at some of its UVs. Measured in Maya 2022
and 2025."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, NamedTuple

from ..binary import geometry as geo
from .attributes import value_of
from .closest import (
    OnMesh,
    Triangles,
    face_vertices,
    heading,
    mesh_at,
    nearest_on_curve,
)
from .components import components
from .geometry import _controls, has_history, shaped, stored
from .mesh_walks import Net
from .nurbs import blended
from .polygons import corner_normals
from .transforms import (
    Matrix,
    as_normal,
    distance,
    inverse,
    parent_matrix,
    point,
    unit,
)

if TYPE_CHECKING:
    from typing import Iterator

    from ..models.node import Node
    from .connections import Plug, Wiring

# Normals of faces as far from each other as their rounding
_SAME_WAY = 1e-6
# The type of shape a kind follows as Maya's message names it, that shape,
# its output and the plug of a target that takes it
FOLLOWED = {
    "normalConstraint": ("surfaceShape", "mesh", "worldMesh", "targetGeometry"),
    "tangentConstraint": ("nurbsCurve", "nurbsCurve", "worldSpace", "targetGeometry"),
    "pointOnPolyConstraint": ("mesh", "mesh", "worldMesh", "targetMesh"),
}


def shapes_of(wiring: Wiring, node: Node) -> dict[int, Plug]:
    """The plugs of the shapes a constraint follows, by index."""
    plug = node._short_name(FOLLOWED[node.type][3])
    return wiring.sources(node, f"tg.{plug}")


def _weighted(wiring: Wiring, node: Node) -> Iterator[tuple[int, float, Node, Matrix]]:
    """The targets of a constraint that have a weight, each with its index,
    its weight, its shape and the matrix of it in the world."""
    for index, source in shapes_of(wiring, node).items():
        shape = source.node
        if not shape.is_dag:
            raise NotImplementedError(f"{node.name} to {shape.name}, a {shape.type}")
        weight = float(value_of(wiring, node, f"tg[{index}].tw"))
        if weight > 0:
            matrix = parent_matrix(wiring, shape.paths[source.instance])
            yield index, weight, shape, matrix


def _worked_out(wiring: Wiring, shape: Node, part: str, work: Callable[[], Any]) -> Any:
    """What `work` gives for the mesh of a shape, kept at every time when no
    other node makes the mesh."""
    keep = wiring.once if has_history(wiring, shape) else wiring.kept
    return keep(shape, part, work)


def _normal_at(
    wiring: Wiring, shape: Node, mesh: geo.Mesh, spot: OnMesh
) -> list[float]:
    """The normal of a mesh at one of its points, between those of the
    corners around it."""
    corners, normals = _worked_out(
        wiring, shape, "normals", lambda: (geo.corners_of(mesh), corner_normals(mesh))
    )
    around = [normals[corners[spot.face][corner]] for corner in spot.corners]
    return blended(around, 0, spot.shares)


def _mesh(wiring: Wiring, node: Node, shape: Node) -> geo.Mesh:
    found = shaped(wiring, shape)
    if not isinstance(found, geo.Mesh):
        raise NotImplementedError(f"{node.name} to {shape.name}, a {shape.type}")
    return found


def _direction(
    wiring: Wiring, node: Node, shape: Node, matrix: Matrix, place: list[float]
) -> list[float]:
    """The normal or the tangent of a shape where it is nearest a place of
    the world. A mesh is measured in its own space, a curve in the world."""
    if node.type == "normalConstraint":
        mesh = _mesh(wiring, node, shape)
        cut = _worked_out(wiring, shape, "triangles", lambda: Triangles(mesh))
        normals = []
        for spot in cut.nearest(point(place, inverse(matrix))):
            normals.append(unit(_normal_at(wiring, shape, mesh, spot)))
            if max(spot.shares) > 1.0 - _SAME_WAY:
                # At a vertex Maya takes the first face
                break
        if any(distance(normal, normals[0]) > _SAME_WAY for normal in normals):
            # Maya takes one of both faces by its rounding
            raise NotImplementedError(f"{node.name} on a hard edge of {shape.name}")
        return as_normal(normals[0], matrix)
    curve = stored(wiring, shape)
    if not isinstance(curve, geo.NurbsCurve) or curve.rational:
        raise NotImplementedError(f"{node.name} to {shape.name}, a {shape.type}")
    points = []
    for x, y, z, _ in _controls(wiring, shape, curve):
        points.append(point((x, y, z), matrix))
    return heading(curve, points, nearest_on_curve(curve, points, place))


def toward_shapes(wiring: Wiring, node: Node, place: list[float]) -> list[float] | None:
    """The direction in the world a normal or a tangent constraint aims at
    from a place, that of each target by its weight. None with no weight."""
    found = [0.0, 0.0, 0.0]
    weighted = False
    for _, weight, shape, matrix in _weighted(wiring, node):
        weighted = True
        way = _direction(wiring, node, shape, matrix, place)
        found = [a + b * weight for a, b in zip(found, way)]
    return found if weighted else None


class Spot(NamedTuple):
    """Where a target of a `pointOnPolyConstraint` puts the driven node in
    the world, with the normal there and the way U grows."""

    weight: float
    point: list[float]
    up: list[float]
    side: list[float]


def component_uv(wiring: Wiring, word: str) -> tuple[float, float]:
    """The UVs of a vertex, or the middle of those of an edge or a face, the
    first one the word names."""
    picked = next(components(wiring, [word]))
    mesh = shaped(wiring, picked.node)
    if picked.kind not in ("vtx", "e", "f") or not isinstance(mesh, geo.Mesh):
        raise NotImplementedError(f"the UVs of {word}")
    number = picked.picked[0]
    _, uvs, ids = mesh.uv_sets[0] if mesh.uv_sets else ("", [], [])
    corners = geo.corners_of(mesh)
    found = []
    if picked.kind == "f":
        found = [ids[corner] for corner in corners[number] if ids]
    elif ids:
        net = Net(mesh)
        faces = face_vertices(mesh)
        for vertex in [number] if picked.kind == "vtx" else net.ends[number]:
            # Maya takes the face between the first two edges around it
            first = net.edges_around(vertex)[:2]
            for face, edges in enumerate(net.faces):
                if set(first) <= set(edges):
                    found.append(ids[corners[face][faces[face].index(vertex)]])
                    break
    if not found or min(found) < 0:
        raise NotImplementedError(f"the UVs of {word}, which has none")
    middle = [sum(uvs[2 * place + axis] for place in found) for axis in range(2)]
    return middle[0] / len(found), middle[1] / len(found)


def spots(wiring: Wiring, node: Node) -> list[Spot] | None:
    """What the weighted targets of a `pointOnPolyConstraint` give, none for
    no weight. A mesh with nothing at the UVs ends the list, and None stands
    for the first one to be so."""
    found = []
    for index, weight, shape, matrix in _weighted(wiring, node):
        u = float(value_of(wiring, node, f"tg[{index}].tu"))
        v = float(value_of(wiring, node, f"tg[{index}].tv"))
        mesh = _mesh(wiring, node, shape)
        there = mesh_at(mesh, u, v)
        if there is None:
            return found or None
        spot, way = there
        up = unit(as_normal(unit(_normal_at(wiring, shape, mesh, spot)), matrix))
        # Maya takes the way U grows to the world as it does a normal
        side = unit(as_normal(unit(way), matrix))
        found.append(Spot(weight, point(spot.point, matrix), up, side))
    return found
