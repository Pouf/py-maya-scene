"""The points and topology of shapes: `pointPosition`, bounding boxes,
`polyEvaluate`, `polyListComponentConversion`, and the UV and colour sets
`polyUVSet` and `polyColorSet` query.

Points come from what a shape stores, its geometry and its tweaks. Maya
computes the points of a shape fed by another node, which is refused, but
history that keeps the topology (deformers, `groupParts`) leaves counts,
components and UVs to the original shape it starts from.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any, NamedTuple, Tuple

from ..attribute_paths import root_name
from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity
from ..dag_paths import parent_path
from ..resolvers.file_attributes import type_chain
from .attributes import resolved
from .flags import check_flags, strings
from .nodes import _intermediate
from .primitives import Created, Tag, created, ranges
from .transforms import (
    Placement,
    inverse,
    multiply,
    parent_matrix,
    point,
    scaling,
    shearing,
    world_matrix,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..storage.base import Geometry
    from .connections import Wiring
    from .names import Named, Names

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
_COMPONENT = re.compile(r"(\w+)((?:\[[^\]]*\])+)$")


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


def stored(wiring: Wiring, node: Node) -> Geometry:
    """The geometry a shape stores, refused for one Maya computes."""
    if _shape_kind(node) is None:
        raise NotImplementedError(f"the geometry of {node.name}, a {node.type}")
    made = history(wiring, node)
    if made is not None:
        return made.created.geometry
    found = node._record.geometry()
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
    found = current._record.geometry()
    if not isinstance(found, geo.Mesh):
        raise NotImplementedError(f"the topology of {node.name}, which the file lacks")
    return found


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


def _component(names: Names, text: str) -> tuple[Node, str, str, list[list[int]]]:
    """`component_of` with the indices between each pair of brackets."""
    node, path, kind, brackets = component_of(names, text)
    indices = []
    for bracket in brackets:
        first, colon, last = bracket.partition(":")
        if first == "*":
            raise NotImplementedError(f"the component {text}")
        start = int(first)
        indices.append(list(range(start, int(last) + 1)) if colon else [start])
    return node, path, kind, indices


def _picked(bracket: str, count: int, text: str) -> list[int]:
    """The indices one bracket of a component name picks, `*` for all."""
    if bracket == "*":
        return list(range(count))
    first, colon, last = bracket.partition(":")
    picked = list(range(int(first), int(last) + 1)) if colon else [int(first)]
    if not picked or picked[-1] >= count:
        raise NotImplementedError(f"the component {text}, past the last point")
    return picked


def is_component(names: Names, text: str) -> bool:
    """Whether a word names points of a shape (`rope.cv[*]`)."""
    name, dot, part = text.partition(".")
    if not dot or _COMPONENT.fullmatch(part) is None:
        return False
    return bool(names.pick(name))


def component_of(names: Names, text: str) -> tuple[Node, str, str, list[str]]:
    """The shape a component name is of, its path, the kind of component and
    what is between each pair of brackets (`box.vtx[0:2]`, `sheet.cv[1][2]`)."""
    name, dot, part = text.partition(".")
    match = _COMPONENT.fullmatch(part) if dot else None
    if match is None:
        raise ValueError(f"No object matches name: {text}")
    node, path = _shape_named(names, name)
    brackets = re.findall(r"\[([^\]]*)\]", match.group(2))
    return node, path, match.group(1), brackets


def point_indices(
    found: Geometry, kind: str, brackets: list[str], text: str
) -> list[int]:
    """The indices of the points a component name picks in the geometry of
    its shape. Control points (`cp`) are the vertices of a mesh and the CVs
    of a curve. The CVs of a surface go by u then v (`sheet.cv[0:1][2]`). A
    periodic curve or direction names its first points only."""
    if isinstance(found, geo.Lattice) and kind == "pt" and len(brackets) == 3:
        s, t, u = found.divisions
        across, up, deep = (_picked(b, n, text) for b, n in zip(brackets, (s, t, u)))
        # Maya goes along s first, then t, then u
        return [i + s * (j + t * k) for k in deep for j in up for i in across]
    if isinstance(found, geo.Mesh) and kind in ("vtx", "pt", "cp"):
        if len(brackets) == 1:
            return _picked(brackets[0], len(found.points) // 3, text)
    if isinstance(found, geo.NurbsCurve) and kind in ("cv", "cp"):
        if len(brackets) == 1:
            count = found.spans + (0 if found.form == 2 else found.degree)
            return _picked(brackets[0], count, text)
    if isinstance(found, geo.NurbsSurface) and kind == "cv" and len(brackets) == 2:
        row = found.spans_v + found.degree_v
        along = found.spans_u + (0 if found.form_u == 2 else found.degree_u)
        across_count = found.spans_v + (0 if found.form_v == 2 else found.degree_v)
        order = []
        for u in _picked(brackets[0], along, text):
            for v in _picked(brackets[1], across_count, text):
                order.append(u * row + v)
        return order
    raise NotImplementedError(f"the component {text}")


def positions(wiring: Wiring, text: str, world: bool) -> list[float]:
    """The points of components of a mesh, a curve, a surface or a lattice,
    in the world or in the shape's own space, in centimetres one after the
    other."""
    node, path, kind, brackets = component_of(wiring.names, text)
    geometry = stored(wiring, node)
    order = point_indices(geometry, kind, brackets, text)
    # Maya holds the points of meshes as 32 bit floats
    found = points_of(node, geometry, isinstance(geometry, geo.Mesh))
    matrix = parent_matrix(wiring, path) if world else None
    flat = []
    for index in order:
        position = found[index]
        if matrix is not None:
            position = _placed(position, matrix)
        flat += list(position)
    return flat


def _counts(mesh: geo.Mesh) -> dict[str, int]:
    """How many components of each kind a mesh has."""
    return {
        "vtx": len(mesh.points) // 3,
        "e": len(mesh.edges) // 2,
        "f": len(faces_of(mesh)),
        "map": len(_uv_set(mesh, None)[0]) // 2,
    }


def _check_range(
    counts: dict[str, int], kind: str, indices: list[int], text: str
) -> None:
    """Refuse indices past the mesh's components, as Maya finds no object."""
    if kind in counts and indices and max(indices) >= counts[kind]:
        raise ValueError(f"No object matches name: {text}")


def point_position(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[float]:
    """In the world, or in the shape's own space with `local`."""
    check_flags("pointPosition", flags, ("world", "local"))
    (text,) = strings(args)
    names = wiring.names
    node, path, kind, indices = _component(names, text)
    shape = _shape_type(node)
    found = points(wiring, node)
    geometry = stored(wiring, node)
    if isinstance(geometry, geo.NurbsCurve) and geometry.form == 2:
        # A periodic curve repeats its first points
        found = found[: geometry.spans]
    if shape == "mesh" and kind in ("vtx", "pt") and len(indices) == 1:
        index = indices[0][0]
    elif shape == "nurbsCurve" and kind == "cv" and len(indices) == 1:
        index = indices[0][0]
    elif shape == "nurbsSurface" and kind == "cv" and len(indices) == 2:
        assert isinstance(geometry, geo.NurbsSurface)
        if geometry.form_u == 2 or geometry.form_v == 2:
            raise NotImplementedError(f"pointPosition of {text}, on a periodic surface")
        index = indices[0][0] * (geometry.spans_v + geometry.degree_v) + indices[1][0]
    else:
        raise NotImplementedError(f"pointPosition of {text}")
    if index >= len(found):
        raise NotImplementedError(f"pointPosition of {text}, past the last point")
    position = found[index]
    if not flags.get("local"):
        position = _placed(position, parent_matrix(wiring, path))
    linear = names.scene.units.size("linear")
    return [number / linear for number in position]


# The box Maya answers when no point is in it, in centimetres
_EMPTY = 1e20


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


def _corners(found: list[Point], matrix: list[float]) -> list[Point]:
    """The corners of the box of the points, through the matrix."""
    low = [min(p[axis] for p in found) for axis in range(3)]
    high = [max(p[axis] for p in found) for axis in range(3)]
    result = []
    for x in (low[0], high[0]):
        for y in (low[1], high[1]):
            for z in (low[2], high[2]):
                result.append(_placed((x, y, z), matrix))
    return result


def _box(found: list[Point], linear: float) -> list[float]:
    if not found:
        empty = _EMPTY / linear
        return [empty, empty, empty, -empty, -empty, -empty]
    low = [min(p[axis] for p in found) / linear for axis in range(3)]
    high = [max(p[axis] for p in found) / linear for axis in range(3)]
    return low + high


def exact_world_bounding_box(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[float]:
    """The world box of the shapes at or under the nodes, each shape's own
    box taken to the world corner by corner, `calculateExactly` included.
    Intermediate objects count unless `ignoreInvisible` leaves out what is
    hidden."""
    check_flags("exactWorldBoundingBox", flags, ("calculateExactly", "ignoreInvisible"))
    names = wiring.names
    visible_only = bool(flags.get("ignoreInvisible"))
    found: list[Point] = []
    for word in strings(args):
        for node, path in names.pick(word):
            stack = [(node, path)]
            while stack:
                current, at = stack.pop()
                if visible_only and not shown(wiring, current):
                    continue
                if current._is_shape:
                    shape = hull(wiring, current, True)
                    found += _corners(shape, parent_matrix(wiring, at))
                    continue
                for child in reversed(current.children):
                    stack.append((child, f"{at}|{child.name}"))
    return _box(found, names.scene.units.size("linear"))


def object_center(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """The center of the world box of a node, or one of its coordinates."""
    check_flags("objectCenter", flags, ("global", "x", "y", "z"))
    (word,) = strings(args)
    box = exact_world_bounding_box(wiring, (word,), {})
    found = [(box[axis] + box[axis + 3]) / 2 for axis in range(3)]
    asked = [axis for axis, flag in enumerate("xyz") if flags.get(flag)]
    if len(asked) > 1:
        raise NotImplementedError(f"objectCenter with {sorted(flags)}")
    return found[asked[0]] if asked else found


def _boxed(
    wiring: Wiring, node: Node, inside: list[Point], matrix: list[float]
) -> list[Point]:
    """The corners of the box of a node through a matrix, `inside` the
    points under it, its origin when there are none. The box of a joint
    also reaches 0.866 of the joint's radius about its center, and holds
    the joint's own place, measured in Maya 2022 and 2025."""
    found = _corners(inside or [(0.0, 0.0, 0.0)], matrix)
    if node.type != "joint":
        return found
    reach = 0.866 * float(resolved(wiring, node.attr("radius")))
    low = [min(p[axis] for p in found) for axis in range(3)]
    high = [max(p[axis] for p in found) for axis in range(3)]
    middle = [(a + b) / 2 for a, b in zip(low, high)]
    found.append((middle[0] - reach, middle[1] - reach, middle[2] - reach))
    found.append((middle[0] + reach, middle[1] + reach, middle[2] + reach))
    found.append(_placed((0.0, 0.0, 0.0), matrix))
    return found


def _inside(wiring: Wiring, node: Node, path: str) -> list[Point]:
    """The points whose box holds what is under a transform, in its own
    space: its visible shapes, and the corners of its visible children's
    boxes through their matrices, which leave out the offset parent matrix.
    A child with nothing under it counts as its origin."""
    found: list[Point] = []
    if not shown(wiring, node):
        return found
    for child in node.children:
        if not shown(wiring, child):
            continue
        if child._is_shape:
            found += hull(wiring, child, False)
            continue
        inside = _inside(wiring, child, f"{path}|{child.name}")
        placed = Placement(wiring, child)
        matrix = placed.matrix()
        if not placed.inherits:
            # Where it is in the world, taken into this node's space
            matrix = multiply(matrix, inverse(world_matrix(wiring, node, path)))
        found += _boxed(wiring, child, inside, matrix)
    return found


def center(
    wiring: Wiring, members: list[Named], parent: str | None
) -> tuple[float, float, float]:
    """The center of the box of nodes in the space of the parent path, the
    world for None, in the scene's unit. Hidden nodes have no part in it,
    and the center of no box is the origin."""
    names = wiring.names
    found: list[Point] = []
    back = inverse(world_matrix(wiring, *names.one(parent))) if parent else None
    for node, path in members:
        if not shown(wiring, node):
            continue
        inside = _inside(wiring, node, path)
        placed = Placement(wiring, node)
        if placed.inherits and (parent_path(path) or None) == parent:
            matrix = placed.matrix()
        else:
            matrix = world_matrix(wiring, node, path)
            if back is not None:
                matrix = multiply(matrix, back)
        found += _boxed(wiring, node, inside, matrix)
    box = _box(found, names.scene.units.size("linear"))
    return (box[0] + box[3]) / 2, (box[1] + box[4]) / 2, (box[2] + box[5]) / 2


def centered_pivots(
    wiring: Wiring, node: Node, path: str, components: bool = False
) -> dict[str, list[float]]:
    """The pivots `xform -centerPivots` gives: the scale pivot at the center
    of the node's box in its own space, the rotate pivot where its scale and
    shear take that point. With `components`, for
    `-centerPivotsOnComponents`, the box of the points of its shapes."""
    linear = wiring.names.scene.units.size("linear")
    if components:
        inside = []
        for child in node.children:
            if not child._is_shape:
                raise NotImplementedError(
                    f"xform centerPivotsOnComponents of {node.name}, a group"
                )
            if not _intermediate(child):
                inside += points(wiring, child)
    else:
        inside = _inside(wiring, node, path)
    inside = inside or [(0.0, 0.0, 0.0)]
    low = [min(p[axis] for p in inside) for axis in range(3)]
    high = [max(p[axis] for p in inside) for axis in range(3)]
    middle = [(a + b) / 2 for a, b in zip(low, high)]
    values = Placement(wiring, node).values
    sizing = multiply(scaling(*values["scale"]), shearing(*values["shear"]))
    turned = _placed((middle[0], middle[1], middle[2]), sizing)
    return {
        "scalePivot": [number / linear for number in middle],
        "rotatePivot": [number / linear for number in turned],
    }


def transform_box(wiring: Wiring, node: Node, path: str, world: bool) -> list[float]:
    """`xform -query -boundingBox`, the box of what is under the node through
    its matrix, or with `world` its world matrix, corner by corner. A node
    with nothing visible under it gives its origin."""
    inside = _inside(wiring, node, path) or [(0.0, 0.0, 0.0)]
    if world:
        matrix = world_matrix(wiring, node, path)
    else:
        matrix = Placement(wiring, node).matrix()
    return _box(_corners(inside, matrix), wiring.names.scene.units.size("linear"))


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


def face_edges(mesh: geo.Mesh) -> list[list[int]]:
    """The edges of each face, all its loops."""
    found: list[list[int]] = []
    face: list[int] = []
    for word in mesh.faces:
        face.append(word & geo.EDGE_INDEX)
        if word & geo.FACE_END:
            found.append(face)
            face = []
    return found


def _edge_vertices(mesh: geo.Mesh, edge: int) -> tuple[int, int]:
    return mesh.edges[edge * 2] & 0x7FFFFFFF, mesh.edges[edge * 2 + 1]


def _shells(count: int, links: list[tuple[int, int]]) -> int:
    """How many groups of items the links join."""
    roots = list(range(count))

    def root(item: int) -> int:
        while roots[item] != item:
            roots[item] = roots[roots[item]]
            item = roots[item]
        return item

    for a, b in links:
        ra, rb = root(a), root(b)
        if ra != rb:
            roots[ra] = rb
    return len({root(item) for item in range(count)})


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


def _area(found: list[Point], loops: list[list[int]]) -> float:
    """The area of a face, from its vector area, holes winding the other way."""
    normal = [0.0, 0.0, 0.0]
    for loop in loops:
        for index, current in enumerate(loop):
            a, b = found[current], found[loop[(index + 1) % len(loop)]]
            normal[0] += (a[1] - b[1]) * (a[2] + b[2])
            normal[1] += (a[2] - b[2]) * (a[0] + b[0])
            normal[2] += (a[0] - b[0]) * (a[1] + b[1])
    return math.sqrt(sum(x * x for x in normal)) / 2


def poly_evaluate(
    wiring: Wiring, selected: list[str], args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    handled = (
        "vertex",
        "edge",
        "face",
        "uvcoord",
        "triangle",
        "shell",
        "boundingBox",
        "boundingBox2d",
        "area",
        "worldArea",
        "uvShell",
        "boundingBoxComponent2d",
        "faceComponent",
        "vertexComponent",
        "edgeComponent",
        "uvComponent",
        "uvSetName",
        "accurateEvaluation",
    )
    check_flags("polyEvaluate", flags, handled)
    asked = [f for f in flags if f not in ("uvSetName", "accurateEvaluation")]
    exact = bool(flags.get("accurateEvaluation"))
    if exact and asked not in (["boundingBox"], ["area"], ["worldArea"]):
        raise NotImplementedError(f"polyEvaluate of {sorted(flags)}")
    counts = ("vertex", "edge", "face", "uvcoord", "triangle", "shell")
    if len(asked) > 1 and all(flag in counts for flag in asked):
        # Maya answers several counts by flag
        found = {}
        for flag in asked:
            alone = {flag: True}
            if flags.get("uvSetName") is not None:
                alone["uvSetName"] = flags["uvSetName"]
            found[flag] = poly_evaluate(wiring, selected, args, alone)
        return found
    if len(asked) != 1:
        raise NotImplementedError(f"polyEvaluate of {sorted(flags)}")
    (flag,) = asked
    words = strings(args)
    if flag in ("faceComponent", "vertexComponent", "edgeComponent", "uvComponent"):
        # The components of that kind that are selected
        kind = {
            "faceComponent": "f",
            "vertexComponent": "vtx",
            "edgeComponent": "e",
            "uvComponent": "map",
        }[flag]
        for text in words:
            # The components named must exist, whatever is counted
            node, _, given, indices = _component(wiring.names, text)
            for numbers in indices:
                _check_range(_counts(topology(wiring, node)), given, numbers, text)
        count = 0
        for text in selected:
            part = text.partition(".")[2]
            match = _COMPONENT.fullmatch(part)
            if match is not None and match.group(1) == kind:
                for bracket in re.findall(r"\[([^\]]*)\]", match.group(2)):
                    first, colon, last = bracket.partition(":")
                    count += int(last) - int(first) + 1 if colon else 1
        return count
    names = wiring.names
    if exact and flag == "boundingBox":
        return _exact_box(wiring, words)
    if len(words) != 1:
        raise NotImplementedError("polyEvaluate of several meshes")
    if flag == "boundingBoxComponent2d":
        node, _, kind, indices = _component(names, words[0])
        if kind != "f" or len(indices) != 1:
            raise NotImplementedError(
                f"polyEvaluate boundingBoxComponent2d of {words[0]}"
            )
        mesh = topology(wiring, node)
        _check_range(_counts(mesh), kind, indices[0], words[0])
        uvs, ids = _uv_set(mesh, flags.get("uvSetName"))
        corners = _face_corners(mesh)
        chosen = []
        for face in indices[0]:
            for corner in corners[face]:
                if ids and ids[corner] >= 0:
                    chosen.append(ids[corner])
        return _uv_box([uvs[i * 2 : i * 2 + 2] for i in chosen])
    node, path = _shape_named(names, words[0])
    mesh = topology(wiring, node)
    if flag == "vertex":
        return len(mesh.points) // 3
    if flag == "edge":
        return len(mesh.edges) // 2
    faces = faces_of(mesh)
    if flag == "face":
        return len(faces)
    if flag == "uvcoord":
        return len(_uv_set(mesh, flags.get("uvSetName"))[0]) // 2
    if flag == "triangle":
        count = 0
        for loops in faces:
            count += sum(len(loop) for loop in loops) - 2 + 2 * (len(loops) - 1)
        return count
    if flag == "shell":
        links = []
        for edge in range(len(mesh.edges) // 2):
            links.append(_edge_vertices(mesh, edge))
        return _shells(len(mesh.points) // 3, links)
    if flag == "uvShell":
        uvs, ids = _uv_set(mesh, flags.get("uvSetName"))
        links = []
        for corners in _face_corners(mesh):
            chosen = [ids[c] for c in corners if ids and ids[c] >= 0]
            for a, b in zip(chosen, chosen[1:]):
                links.append((a, b))
        return _shells(len(uvs) // 2, links)
    if flag == "boundingBox2d":
        uvs, _ = _uv_set(mesh, flags.get("uvSetName"))
        return _uv_box([uvs[i : i + 2] for i in range(0, len(uvs), 2)])
    found = points(wiring, node)
    linear = names.scene.units.size("linear")
    if flag == "boundingBox":
        if not found:
            return [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]
        # The mesh's own box taken to the world corner by corner
        box = _box(_corners(found, parent_matrix(wiring, path)), linear)
        return [[box[axis], box[axis + 3]] for axis in range(3)]
    if flag == "worldArea":
        matrix = parent_matrix(wiring, path)
        found = [_placed(p, matrix) for p in found]
    # Areas in square centimetres, as Maya gives them
    return sum(_area(found, loops) for loops in faces)


def _exact_box(wiring: Wiring, words: list[str]) -> list[list[float]]:
    """The world box of the points of meshes, each point taken to the world
    and rounded to a 32 bit float as Maya does, for `-accurateEvaluation`."""
    names = wiring.names
    placed: list[Point] = []
    for word in words:
        node, path = _shape_named(names, word)
        matrix = parent_matrix(wiring, path)
        for found in points(wiring, node, True):
            x, y, z = _placed(found, matrix)
            placed.append(
                (float32_or_infinity(x), float32_or_infinity(y), float32_or_infinity(z))
            )
    if not placed:
        return [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]
    box = _box(placed, names.scene.units.size("linear"))
    return [[box[axis], box[axis + 3]] for axis in range(3)]


def _face_corners(mesh: geo.Mesh) -> list[list[int]]:
    """The face-vertex indices of each face, which UV and colour ids follow."""
    found = []
    corner = 0
    for loops in faces_of(mesh):
        size = sum(len(loop) for loop in loops)
        found.append(list(range(corner, corner + size)))
        corner += size
    return found


def _uv_box(found: list[list[float]]) -> list[list[float]]:
    if not found:
        return [[0.0, 0.0], [0.0, 0.0]]
    return [
        [min(p[0] for p in found), max(p[0] for p in found)],
        [min(p[1] for p in found), max(p[1] for p in found)],
    ]


_CONVERT_FLAGS = (
    "toVertex",
    "toEdge",
    "toFace",
    "toUV",
    "toVertexFace",
    "fromVertex",
    "fromEdge",
    "fromFace",
    "fromUV",
    "fromVertexFace",
    "internal",
    "border",
)


def component_conversion(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str]:
    """`polyListComponentConversion` of mesh components, the results named
    on the transform as Maya names them."""
    check_flags("polyListComponentConversion", flags, _CONVERT_FLAGS)
    targets = [
        flag
        for flag in ("toVertex", "toEdge", "toFace", "toUV", "toVertexFace")
        if flags.get(flag)
    ]
    if len(targets) != 1:
        raise NotImplementedError(f"polyListComponentConversion with {sorted(flags)}")
    target = targets[0]
    names = wiring.names
    by_shape: dict[int, tuple[Node, str, dict[str, list[int]]]] = {}
    counts: dict[int, dict[str, int]] = {}
    for text in strings(args):
        node, path, kind, indices = _component(names, text)
        if len(indices) != 1:
            raise NotImplementedError(f"polyListComponentConversion of {text}")
        mesh = topology(wiring, node)
        if id(node) not in counts:
            counts[id(node)] = _counts(mesh)
        _check_range(counts[id(node)], kind, indices[0], text)
        entry = by_shape.setdefault(id(node), (node, path, {}))
        entry[2].setdefault(kind, []).extend(indices[0])
    found: list[str] = []
    for node, path, kinds in by_shape.values():
        if _intermediate(node):
            # Maya converts nothing on an intermediate object
            continue
        mesh = topology(wiring, node)
        result = _convert(
            mesh, kinds, target, bool(flags.get("internal")), bool(flags.get("border"))
        )
        holder = (
            names.name(*names.one(parent_path(path)))
            if node.parent is not None
            else names.name(node)
        )
        found += [f"{holder}.{text}" for text in result]
    return found


def _convert(
    mesh: geo.Mesh,
    kinds: dict[str, list[int]],
    target: str,
    internal: bool,
    border: bool,
) -> list[str]:
    faces = faces_of(mesh)
    edges_of_face = face_edges(mesh)
    edge_count = len(mesh.edges) // 2
    vertices_of_edge = [_edge_vertices(mesh, e) for e in range(edge_count)]
    corners = _face_corners(mesh)
    _, uv_ids = _uv_set(mesh, None)
    # What the given components touch, as faces, edges and vertices
    chosen_faces: set[int] = set(kinds.get("f", []))
    chosen_edges: set[int] = set(kinds.get("e", []))
    chosen_vertices: set[int] = set(kinds.get("vtx", []))
    chosen_uvs = set(kinds.get("map", []))
    if chosen_uvs and uv_ids:
        for face, face_corners in enumerate(corners):
            flat = [v for loop in faces[face] for v in loop]
            for position, corner in enumerate(face_corners):
                if uv_ids[corner] in chosen_uvs:
                    chosen_vertices.add(flat[position])
    if set(kinds) - {"f", "e", "vtx", "map"}:
        raise NotImplementedError(f"polyListComponentConversion of {sorted(kinds)}")
    if target == "toVertex":
        found = set(chosen_vertices)
        for edge in chosen_edges:
            found.update(vertices_of_edge[edge])
        for face in chosen_faces:
            found.update(v for loop in faces[face] for v in loop)
        if internal and chosen_faces:
            # The vertices of the other faces go
            for face, loops in enumerate(faces):
                if face not in chosen_faces:
                    for loop in loops:
                        found.difference_update(loop)
        return ranges("vtx", list(found))
    if target == "toEdge":
        found = set(chosen_edges)
        for face in chosen_faces:
            found.update(edges_of_face[face])
        if chosen_vertices:
            for edge, (a, b) in enumerate(vertices_of_edge):
                both = a in chosen_vertices and b in chosen_vertices
                if both or (
                    not internal and (a in chosen_vertices or b in chosen_vertices)
                ):
                    found.add(edge)
        if chosen_faces and (internal or border):
            counts: dict[int, int] = {}
            for face in chosen_faces:
                for edge in edges_of_face[face]:
                    counts[edge] = counts.get(edge, 0) + 1
            if internal:
                found = {edge for edge in found if counts.get(edge, 0) > 1}
            else:
                found = {edge for edge in found if counts.get(edge, 0) == 1}
        return ranges("e", list(found))
    if target == "toFace":
        found = set(chosen_faces)
        for face, loops in enumerate(faces):
            flat = [v for loop in loops for v in loop]
            if chosen_vertices and (set(flat) & chosen_vertices):
                found.add(face)
            if chosen_edges and (set(edges_of_face[face]) & chosen_edges):
                found.add(face)
        return ranges("f", list(found))
    if target == "toUV":
        found = set()
        for face in chosen_faces:
            for corner in corners[face]:
                if uv_ids and uv_ids[corner] >= 0:
                    found.add(uv_ids[corner])
        return ranges("map", list(found))
    if target == "toVertexFace" and set(kinds) == {"f"}:
        # Each face's corners in the face's order, runs of vertices as ranges
        result = []
        for face in sorted(chosen_faces):
            loop = [vertex for loop in faces[face] for vertex in loop]
            start = previous = loop[0]
            for vertex in loop[1:] + [None]:
                if vertex is not None and vertex == previous + 1:
                    previous = vertex
                    continue
                if start == previous:
                    result.append(f"vtxFace[{start}][{face}]")
                else:
                    result.append(f"vtxFace[{start}:{previous}][{face}]")
                if vertex is not None:
                    start = previous = vertex
        return result
    raise NotImplementedError(f"polyListComponentConversion {target}")


def color_set(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags(
        "polyColorSet",
        flags,
        ("query", "allColorSets", "currentColorSet", "representation"),
    )
    (word,) = strings(args)
    node, _ = _shape_named(wiring.names, word)
    mesh = topology(wiring, node)
    sets = mesh.colour_sets
    if flags.get("allColorSets"):
        return [name for name, _, _, _ in sets] or None
    if flags.get("currentColorSet"):
        if not sets:
            return None
        name, representation, _, _ = sets[mesh.current_colour]
        if flags.get("representation"):
            return {1: "A", 3: "RGB", 4: "RGBA"}[representation]
        return [name]
    raise NotImplementedError(f"polyColorSet query of {sorted(flags)}")


def uv_set(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags(
        "polyUVSet", flags, ("query", "allUVSets", "currentUVSet", "allUVSetsIndices")
    )
    (word,) = strings(args)
    node, _ = _shape_named(wiring.names, word)
    mesh = topology(wiring, node)
    sets = mesh.uv_sets
    if flags.get("allUVSets"):
        return [name for name, _, _ in sets] or None
    if flags.get("currentUVSet"):
        return [sets[mesh.current_uv][0]] if sets else None
    if flags.get("allUVSetsIndices"):
        # The `uvst` element of each set, which `.ma` names
        indices = node.attr("uvst")._element_indices()
        return indices or list(range(len(sets)))
    raise NotImplementedError(f"polyUVSet query of {sorted(flags)}")


# `filterExpand` masks: the component kind they keep and the shape it is on,
# no kind for whole objects
_MASKS = {
    9: (None, "nurbsCurve"),
    12: (None, "mesh"),
    28: ("cv", "nurbsCurve"),
    31: ("vtx", "mesh"),
    32: ("e", "mesh"),
    34: ("f", "mesh"),
}


def filter_expand(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    """The objects and components of kinds the masks name, each component
    on its own unless `expand` is off."""
    check_flags("filterExpand", flags, ("selectionMask", "expand", "fullPath"))
    given = flags.get("selectionMask")
    masks = [given] if isinstance(given, int) else list(given or [])
    for mask in masks:
        if mask not in _MASKS:
            raise NotImplementedError(f"filterExpand of the mask {mask}")
    expand = flags.get("expand", True)
    names = wiring.names
    found: list[str] = []
    for word in strings(args):
        base, dot, part = word.partition(".")
        node, path = _shape_named(names, base)
        holder = node.parent if node._is_shape and node.parent is not None else node
        place = parent_path(path) if node._is_shape else path
        shown = place if flags.get("fullPath") else names.name(holder, place)
        match = _COMPONENT.fullmatch(part) if dot else None
        kind = match.group(1) if match is not None else None
        for mask in masks:
            wanted, shape = _MASKS[mask]
            if node.type != shape or wanted != kind:
                continue
            if kind is None:
                found.append(shown)
                continue
            # A full path names components by their shape
            owner = path if flags.get("fullPath") else shown
            if expand:
                for indices in _component(names, word)[3]:
                    found += [f"{owner}.{kind}[{index}]" for index in indices]
            else:
                found.append(f"{owner}.{part}")
    return found or None
