"""The boxes of nodes and components, and the pivots centred in them."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity
from ..dag_paths import parent_path
from ..models.loading import expanded
from .attributes import resolved
from .component_sets import dag_members, without_sets
from .components import component_of, is_component, positions
from .flags import COMMAND_ERROR, check_flags, one_string, strings
from .geometry import (
    _controls,
    _placed,
    _shape_kind,
    _shape_named,
    points,
    shown,
    stored,
)
from .nodes import _intermediate, is_a, obj_exists
from .nurbs import basis, bezier, blended, homogeneous, projected
from .transforms import (
    IDENTITY,
    Placement,
    Point,
    inverse,
    multiply,
    parent_matrix,
    pivot_named,
    pivot_place,
    scaling,
    shearing,
    world_matrix,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring
    from .names import Named


# The box Maya answers when no point is in it, in centimetres
_EMPTY = 1e20


def _extent(found: list[Point]) -> tuple[list[float], list[float]]:
    """The lowest and the highest corners of the box of the points."""
    low = [min(p[axis] for p in found) for axis in range(3)]
    high = [max(p[axis] for p in found) for axis in range(3)]
    return low, high


def box_corners(found: list[Point], matrix: list[float]) -> list[Point]:
    """The corners of the box of the points, through the matrix."""
    if not found:
        return []
    low, high = _extent(found)
    result = []
    for x in (low[0], high[0]):
        for y in (low[1], high[1]):
            for z in (low[2], high[2]):
                result.append(_placed((x, y, z), matrix))
    return result


def _by_points(matrix: list[float]) -> bool:
    """Whether Maya takes the points of a shape for its exact box, which it
    does when the matrix turns the y axis towards z and not away from it."""
    if matrix[6] > 1e-9:
        return True
    if matrix[6] < 0 and matrix[0] < 0 and matrix[1] < 0 and matrix[5] > 0:
        # Maya does for some of these, by no rule measured
        raise NotImplementedError("exactWorldBoundingBox calculateExactly")
    return False


def _exact(wiring: Wiring, node: Node, matrix: list[float]) -> list[Point]:
    """The points of a shape through a matrix. The box of a turned locator
    keeps its own size about its place, as Maya answers."""
    shape = hull(wiring, node, False)
    if node.type != "locator":
        return [_placed(at, matrix) for at in shape]
    low, high = shape
    middle = ((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, (low[2] + high[2]) / 2)
    x, y, z = _placed(middle, matrix)
    found = []
    for corner in shape:
        found.append(
            (
                x + corner[0] - middle[0],
                y + corner[1] - middle[1],
                z + corner[2] - middle[2],
            )
        )
    return found


def _box(found: list[Point], linear: float) -> list[float]:
    if not found:
        empty = _EMPTY / linear
        return [empty, empty, empty, -empty, -empty, -empty]
    low, high = _extent(found)
    return [value / linear for value in low + high]


def exact_world_bounding_box(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[float]:
    """The world box of the shapes at or under the nodes, each shape's own
    box taken to the world corner by corner, or with `calculateExactly` the
    points of the shapes Maya takes them for. Intermediate objects count unless
    `ignoreInvisible` leaves out what is hidden."""
    check_flags("exactWorldBoundingBox", flags, ("calculateExactly", "ignoreInvisible"))
    names = wiring.names
    visible_only = bool(flags.get("ignoreInvisible"))
    found: list[Point] = []
    for word in strings(without_sets(names, lambda: wiring, args)):
        if is_component(names, word):
            flat = positions(wiring, word, True)
            found += zip(*[iter(flat)] * 3)
            continue
        pivot = pivot_named(names, word)
        if pivot is not None:
            x, y, z = pivot_place(wiring, *pivot, True)
            found.append((x, y, z))
            continue
        if "." in word and obj_exists(names, (word,)):
            # A plug has no place
            continue
        for node, path in _boxed_nodes(wiring, word):
            stack = [(node, path)]
            while stack:
                current, at = stack.pop()
                if not current.is_dag:
                    continue
                if visible_only and not shown(wiring, current):
                    continue
                if current._is_shape:
                    matrix = parent_matrix(wiring, at)
                    if flags.get("calculateExactly") and _by_points(matrix):
                        found += _exact(wiring, current, matrix)
                    else:
                        found += box_corners(hull(wiring, current, True), matrix)
                    continue
                for child in reversed(current.children):
                    stack.append((child, f"{at}|{child.name}"))
    return _box(found, names.scene.units.size("linear"))


def _boxed_nodes(wiring: Wiring, word: str) -> list[Named]:
    """The nodes a word names, the members of a set in its place."""
    found: list[Named] = []
    for node, path in wiring.names.pick(word):
        if is_a(node, "objectSet"):
            found += dag_members(wiring, node)[0]
        else:
            found.append((node, path))
    return found


def object_center(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """The center of the box of a node in the world, the one `xform` gives,
    or one of its coordinates. With `local` that of the box a transform has
    in its parent and a shape in its own space. A component counts as its
    shape and a pivot as its transform."""
    check_flags("objectCenter", flags, ("global", "local", "x", "y", "z"))
    names = wiring.names
    one_string(args)
    members = without_sets(names, lambda: wiring, args)
    if not members:
        raise RuntimeError(COMMAND_ERROR)
    # The first member stands for a set
    word = one_string(members[:1])
    if is_component(names, word):
        word = component_of(names, word)[1]
    elif pivot_named(names, word) is not None:
        word = word.partition(".")[0]
    elif "." in word and not obj_exists(names, (word,)):
        raise ValueError(f"No object matches name: {word}")
    elif "." in word or not names.one(word)[0].is_dag:
        raise RuntimeError(COMMAND_ERROR)
    node, path = names.one(word)
    if flags.get("local"):
        box = _box_of(wiring, node)
    else:
        corners = named_corners(wiring, [word])
        if node.type == "joint":
            # Its own place counts, as in its parent
            corners = _boxed(
                wiring,
                node,
                _inside(wiring, node, path),
                Placement(wiring, node).matrix(),
            )
            corners = box_corners(corners, parent_matrix(wiring, path))
        box = _box(corners, names.scene.units.size("linear"))
    found = [(box[axis] + box[axis + 3]) / 2 for axis in range(3)]
    asked = [axis for axis, flag in enumerate("xyz") if flags.get(flag)]
    return found[asked[0]] if asked else found


def _boxed(
    wiring: Wiring, node: Node, inside: list[Point], matrix: list[float]
) -> list[Point]:
    """The corners of the box of a node through a matrix, `inside` the
    points under it, its origin when there are none. The box of a joint
    also reaches 0.866 of the joint's radius about its center, and holds
    the joint's own place, measured in Maya 2022 and 2025."""
    found = box_corners(inside or [(0.0, 0.0, 0.0)], matrix)
    if node.type != "joint":
        return found
    reach = 0.866 * float(resolved(wiring, node.attr("radius")))
    low, high = _extent(found)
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
    low, high = _extent(inside)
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
    return _box(box_corners(inside, matrix), wiring.names.scene.units.size("linear"))


def named_corners(
    wiring: Wiring, words: list[str], parented: bool = False
) -> list[Point]:
    """The points whose box in the world holds what words name: the points of
    components, the corners of the box of a shape, and those of the box of
    what is visible under a transform. Among several words, or with
    `parented`, Maya takes the box of a transform in the space of its
    parent."""
    names = wiring.names
    found: list[Point] = []
    for word in words:
        if is_component(names, word):
            flat = positions(wiring, word, True)
            found += zip(*[iter(flat)] * 3)
            continue
        node, path = names.one(word)
        if node._is_shape:
            found += box_corners(hull(wiring, node, False), parent_matrix(wiring, path))
            continue
        inside = _inside(wiring, node, path)
        placed = Placement(wiring, node)
        if (len(set(words)) == 1 and not parented) or not placed.inherits:
            inside = inside or [(0.0, 0.0, 0.0)]
            found += box_corners(inside, world_matrix(wiring, node, path))
        else:
            inside = _boxed(wiring, node, inside, placed.matrix())
            found += box_corners(inside, parent_matrix(wiring, path))
    return found


def shape_corners(
    wiring: Wiring, node: Node, path: str, frame: list[float]
) -> list[Point]:
    """The corners of the boxes of the visible shapes under a transform, in
    the space of a matrix."""
    found: list[Point] = []
    place = world_matrix(wiring, node, path)
    matrix = IDENTITY if place == frame else multiply(place, inverse(frame))
    for child in node.children:
        if not shown(wiring, child):
            continue
        if child._is_shape:
            found += box_corners(hull(wiring, child, False), matrix)
        else:
            found += shape_corners(wiring, child, f"{path}|{child.name}", frame)
    return found


def _box_of(wiring: Wiring, node: Node) -> list[float]:
    """The box of a transform in its parent or of a shape in its own space,
    in the scene's unit."""
    if node.is_transform:
        matrix = Placement(wiring, node).matrix()
        inside = _inside(wiring, node, node.paths[0])
        found = _boxed(wiring, node, inside, matrix)
    else:
        found = hull(wiring, node, False)
    return _box(found, wiring.names.scene.units.size("linear"))


def plug_box(wiring: Wiring, attribute: Attribute) -> Any:
    """A `boundingBox` or `center` plug of a DAG node, or one of its axes.
    The box of a transform is the one around what is visible under it,
    through its matrix, the box of a shape is in the shape's own space."""
    box = wiring.once(attribute.node, "box", lambda: _box_of(wiring, attribute.node))
    low, high = box[:3], box[3:]
    assert attribute.spec is not None  # the caller read its name
    name = attribute.spec.short_name
    if name.startswith("bbs"):
        values = [b - a for a, b in zip(low, high)]
    elif name.startswith(("c", "bc")):
        values = [(a + b) / 2 for a, b in zip(low, high)]
    else:
        values = low if name.startswith(("bbmn", "bbn")) else high
    if attribute.spec.children:
        return tuple(values)
    return values["xyz".index(name[-1])]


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


def _steps(knots: Sequence[float], degree: int, spans: int) -> list[float]:
    """The parameters Maya looks for the box of a surface at."""
    inside = knots[degree - 1 : degree + spans]
    found = [inside[0]]
    for start, end in zip(inside, inside[1:]):
        if end > start:
            width = end - start
            found += [start + width * step / _STEPS for step in range(1, _STEPS + 1)]
    return found


# The steps Maya cuts each span of a surface in to find its box
_STEPS = 11


# The box of the camera Maya draws, and how far it reaches from an inch of film
_CAMERA_LOW = (-0.215364, -0.34009, -2.0)


_CAMERA_HIGH = (0.360849, 1.105777, 1.886017)


_FILM = 0.03937


def _camera_box(wiring: Wiring, node: Node) -> list[Point]:
    """The corners of the box of a camera, which holds what its film sees one
    centimetre away. That of an orthographic one is as wide as its view."""

    def value(name: str) -> float:
        return float(resolved(wiring, node.attr(name)))

    low = list(_CAMERA_LOW)
    high = list(_CAMERA_HIGH)
    if value("orthographic"):
        reach = value("orthographicWidth") * node.scene.units.size("linear") / 2
        low = [-reach, -reach, -reach]
        high = [reach, reach, 0.0]
    else:
        scale = value("cameraScale") / (_FILM * value("focalLength"))
        for axis, side in enumerate(("horizontal", "vertical")):
            if side == "horizontal":
                across = scale * value("lensSqueezeRatio")
            else:
                across = scale
            half = value(f"{side}FilmAperture") * across
            offset = 2 * value(f"{side}FilmOffset") * across
            low[axis] = min(low[axis], offset - half)
            high[axis] = max(high[axis], offset + half)
    size = value("locatorScale")
    corners = []
    for corner in (low, high):
        point = []
        for axis in range(3):
            middle = (low[axis] + high[axis]) / 2
            point.append(middle + (corner[axis] - middle) * size)
        corners.append((point[0], point[1], point[2]))
    return corners


def hull(wiring: Wiring, node: Node, spans: bool) -> list[Point]:
    """The points whose box holds a shape, in its own space: the points of a
    mesh or a lattice, the control points of a curve or a surface, or with
    `spans` those of its Bezier segments."""
    if node.type == "baseLattice":
        return [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
    if node.type == "camera":
        return _camera_box(wiring, node)
    if node.type == "clusterHandle":
        linear = node.scene.units.size("linear")
        x, y, z = resolved(wiring, node.attr("origin"))
        low = (x * linear, y * linear, z * linear)
        return [low, (low[0] + 0.5, low[1] + 0.5, low[2] + 0.5)]
    if node.type == "gpuCache":
        place = node.attr("cacheFileName").value
        if place and Path(expanded(place)).is_file():
            raise NotImplementedError(f"the bounding box of {node.name}, a {node.type}")
        # A cache that is not there has no box
        return []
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
    controls = _controls(wiring, node, found)
    if isinstance(found, geo.NurbsCurve) and spans:
        return projected(bezier(found.knots, homogeneous(controls), found.degree))
    if isinstance(found, geo.NurbsSurface) and spans:
        degrees = found.degree_u, found.degree_v
        count_u = found.spans_u + degrees[0]
        count_v = found.spans_v + degrees[1]
        across = []
        for value in _steps(found.knots_u, degrees[0], found.spans_u):
            across.append(basis(found.knots_u, degrees[0], count_u, value))
        points = homogeneous(controls)
        rows = [points[u * count_v : (u + 1) * count_v] for u in range(count_u)]
        result = []
        for value in _steps(found.knots_v, degrees[1], found.spans_v):
            shares = basis(found.knots_v, degrees[1], count_v, value)
            column = [blended(row, *shares) for row in rows]
            result += projected([blended(column, *shares) for shares in across])
        return result
    result = []
    for x, y, z, _ in controls:
        result.append((x, y, z))
    return result
