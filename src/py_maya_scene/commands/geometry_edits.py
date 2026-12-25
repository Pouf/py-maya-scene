"""Edits of the points of curves and surfaces, `curve` and `makeIdentity`,
and of the UV and colour sets of meshes, measured in Maya 2022 and 2025 on
`points`."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any, Callable, Sequence

from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity
from . import primitives
from .attributes import _drivers
from .edits import MEL_WORDS, connect_attr, legal_name, named, next_name, set_attr
from .flags import check_flags, strings
from .geometry import (
    _shape_named,
    component_of,
    faces_of,
    geometry_input,
    has_history,
    keep_tags,
    keep_uvs,
    point_indices,
    points_of,
    stored,
    tweaks,
)
from .names import in_namespace
from .node_edits import _free_name, create_named
from .nodes import _intermediate
from .set_edits import _connect, _member_plug
from .transforms import (
    IDENTITY,
    PLACING,
    Placement,
    _children,
    _rotation_part,
    above_node,
    check_driven,
    decompose,
    inverse,
    maya_angles,
    multiply,
    parent_matrix,
    point,
    product,
    rotation,
    scaling,
    translation,
    write,
)

if TYPE_CHECKING:
    from ..models.node import Node
    from ..storage.base import Geometry
    from .connections import Wiring
    from .names import Names

_CURVE_FLAGS = ("degree", "point", "knot", "name", "periodic")


def curve(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Node:
    """A NURBS curve through the points given, its knots clamped unless
    given, under a transform named `name` or `curve1`, its shape the next
    `curveShape`."""
    check_flags("curve", flags, _CURVE_FLAGS)
    if flags.get("periodic") or strings(args):
        raise NotImplementedError("curve that is periodic or edits a curve")
    degree = int(flags.get("degree", 3))
    given = [tuple(float(n) for n in p) for p in flags.get("point") or []]
    count = len(given)
    if count <= degree:
        raise RuntimeError("Not enough points for the degree.")
    if flags.get("knot") is not None:
        knots = [float(k) for k in flags["knot"]]
        if len(knots) != count + degree - 1:
            raise RuntimeError("Wrong number of knots.")
    else:
        spans = count - degree
        knots = (
            [0.0] * degree
            + [float(k) for k in range(1, spans)]
            + [float(spans)] * degree
        )
    scene = names.scene
    linear = scene.units.size("linear")
    numbers = []
    for position in given:
        numbers += [number * linear for number in position[:3]]
    shape_name = next_name(scene, "curveShape")
    holder_name = named(names, flags, "curve")
    holder = create_named(names, wiring, "transform", holder_name)
    shape = create_named(names, wiring, "nurbsCurve", shape_name, names.name(holder))
    value = geo.NurbsCurve(degree, count - degree, 0, False, 3, knots, numbers)
    scene._set_geometry(shape, value)
    return holder


# `jointOrient` counts as none on a transform and is refused on a joint
_IDENTITY_FLAGS = (
    "apply",
    "translate",
    "rotate",
    "scale",
    "jointOrient",
    "preserveNormals",
    "normal",
)
# The placing values a freeze takes, by the flag of the same name
_FROZEN = ("translate", "rotate", "scale")
# What stores a change worked out before
Change = Callable[[], None]


def make_identity(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """Reset the placing values of transforms, or with `apply` freeze the
    translation, rotation and scale asked, all three when none is. The
    transforms under the node are frozen too. The points of meshes, curves
    and surfaces stay where they are in the world, and so do the pivots. A
    joint keeps its translation, its rotation goes to its joint orient and
    its scale to the translations of the joints under it."""
    check_flags("makeIdentity", flags, _IDENTITY_FLAGS)
    if flags.get("normal"):
        raise NotImplementedError("makeIdentity normal")
    names = wiring.names
    asked = [name for name in _FROZEN if flags.get(name)] or list(_FROZEN)
    nodes = [names.one(word)[0] for word in strings(args)]
    for node in nodes:
        _check_skinned(wiring, node)
    # A node that is refused is refused before one changes
    plans = [_frozen(wiring, node, asked, flags) for node in nodes]
    above: set[str] = set()
    for node in nodes:
        if node.path in above:
            # Maya then moves the points of the child
            raise NotImplementedError(f"makeIdentity of {node.name} after a child")
        parts = node.path.split("|")
        above.update("|".join(parts[:count]) for count in range(2, len(parts)))
    for place, node in enumerate(nodes):
        # What froze before may have changed the values of a later node
        plan = plans[0] if place == 0 else _frozen(wiring, node, asked, flags)
        for change in plan:
            change()


def _frozen(
    wiring: Wiring, node: Node, asked: list[str], flags: dict[str, Any]
) -> list[Change]:
    """What `makeIdentity` does to a node and to those under it, worked out
    before anything changes."""
    if not node.is_transform:
        raise NotImplementedError(f"makeIdentity of {node.name}, no transform")
    if node.type == "joint":
        if not flags.get("apply") or flags.get("jointOrient"):
            raise NotImplementedError(f"makeIdentity of the joint {node.name}")
        return _freeze_joint(wiring, node, asked, [1.0, 1.0, 1.0])
    if flags.get("apply"):
        return _freeze(wiring, node, asked, IDENTITY, IDENTITY)
    return [_written(wiring, node, _at_rest())]


def _written(wiring: Wiring, node: Node, values: dict[str, list[float]]) -> Change:
    """What sets placing values, refused now when they cannot be."""
    check_driven(wiring, node, values)
    return partial(write, wiring, node, values)


def _check_skinned(wiring: Wiring, node: Node) -> None:
    """Refuse a node with a joint of a skin cluster in it, as Maya."""
    for below in node.scene._subtree(node):
        if below.type != "joint":
            continue
        for _, source, destination in wiring.entries(below):
            if source.node is below and destination.node.type == "skinCluster":
                raise RuntimeError(
                    "Freeze Transform or Reset Transform was not applied because "
                    f"node {wiring.names.name(below)} is a joint and has skin attached."
                )


def _check_asked(
    wiring: Wiring, node: Node, placed: Placement, name: str, asked: list[str]
) -> list[str]:
    """Refuse a value to freeze that is locked or connected, as Maya.
    Returns the attributes one connection drives whole, which Maya leaves."""
    held = []
    for attribute in asked:
        for child in _children(attribute):
            plug = node.attr(child)
            if plug.locked:
                raise RuntimeError(
                    f"Freeze Transform was not applied because {name}.{child} is locked."
                )
            for driven, _ in _drivers(wiring, plug):
                if len(driven._path) == len(plug._path):
                    raise RuntimeError(
                        f"Freeze Transform was not applied because {name}.{child} "
                        "has incoming connection."
                    )
                if list(placed.values[attribute]) != list(PLACING[attribute]):
                    # Maya freezes the points through a value that stays
                    raise NotImplementedError(
                        f"makeIdentity with {name}.{attribute} driven"
                    )
                held.append(attribute)
    return held


def _check_free(wiring: Wiring, node: Node, name: str, attribute: str) -> None:
    """Refuse a value a freeze changes on the way that is locked or
    connected, which is not measured."""
    for child in _children(attribute):
        plug = node.attr(child)
        if plug.locked or _drivers(wiring, plug):
            raise NotImplementedError(f"makeIdentity with {name}.{child} held")


def _freeze_joint(
    wiring: Wiring, node: Node, asked: list[str], grown: list[float]
) -> list[Change]:
    """What freezes a joint, then the joints under it. `grown` is the scale
    the joint above lost, which the translation takes. The rotation goes to
    the joint orient, measured in Maya 2022 and 2025."""
    placed = Placement(wiring, node)
    v = placed.values
    name = wiring.names.name(node)
    turned = [a for a in asked if a != "translate"]
    _check_asked(wiring, node, placed, name, turned)
    values: dict[str, list[float]] = {}
    if grown != [1.0, 1.0, 1.0]:
        _check_free(wiring, node, name, "translate")
        values["translate"] = [a * b for a, b in zip(v["translate"], grown)]
    if "rotate" in asked and any(v["rotate"]):
        _check_free(wiring, node, name, "jointOrient")
        whole = multiply(
            rotation(v["rotate"], placed.order), rotation(v["jointOrient"])
        )
        values["rotate"] = [0.0, 0.0, 0.0]
        values["jointOrient"] = maya_angles(whole, 0)
    lost = [1.0, 1.0, 1.0]
    if "scale" in asked and list(v["scale"]) != lost:
        lost = list(v["scale"])
        values["scale"] = [1.0, 1.0, 1.0]
    changes = [_written(wiring, node, values)]
    for child in node.children:
        if child.type != "joint":
            # Not measured with other nodes under a joint
            raise NotImplementedError(f"makeIdentity of {name}, above {child.name}")
        changes += _freeze_joint(wiring, child, asked, lost)
    return changes


def _at_rest() -> dict[str, list[float]]:
    """The placing values `makeIdentity` puts back."""
    return {name: list(v) for name, v in PLACING.items() if name != "rotateAxis"}


def _freeze(
    wiring: Wiring,
    node: Node,
    asked: list[str],
    was_above: Sequence[float],
    above: Sequence[float],
) -> list[Change]:
    """What freezes a transform, then those under it. `was_above` and
    `above` are the matrices of what is above the node before and after,
    from the parent of the first node frozen. The values not asked stay, the
    shear always goes, and the pivots go where they were, the rotate pivot
    through the rotation that stays, the scale pivot through the scale too,
    their translations making up for it."""
    placed = Placement(wiring, node)
    name = wiring.names.name(node)
    if placed.joint or any(placed.values["rotateAxis"]):
        raise NotImplementedError(f"makeIdentity of {name}, a joint or a rotate axis")
    if len(node.paths) > 1:
        raise NotImplementedError(f"makeIdentity of {name}, an instance")
    if not placed.inherits or list(placed.offset) != list(IDENTITY):
        raise NotImplementedError(f"makeIdentity of {name}, placed by more than values")
    held = _check_asked(wiring, node, placed, name, asked)
    was_world = multiply(placed.matrix(), was_above)
    back = inverse(above)
    # Where the pivots are, in the parent as it is now
    turning = point(placed.pivot("rotatePivot", was_above), back)
    scaling_point = point(placed.pivot("scalePivot", was_above), back)
    kept = _at_rest()
    for attribute in _FROZEN:
        if attribute not in asked:
            kept[attribute] = list(placed.values[attribute])
    if not all(kept["scale"]):
        raise NotImplementedError(f"makeIdentity of {name}, of no scale")
    unturn = inverse(rotation(kept["rotate"], placed.order))
    reach = [a - b for a, b in zip(turning, kept["translate"])]
    rotate_pivot = point(reach, unturn)
    between = point([a - b for a, b in zip(scaling_point, turning)], unturn)
    before_turn = [a + b for a, b in zip(between, rotate_pivot)]
    scale_pivot = [a / b for a, b in zip(before_turn, kept["scale"])]
    kept["rotatePivot"] = rotate_pivot
    kept["rotatePivotTranslate"] = [a - b for a, b in zip(reach, rotate_pivot)]
    kept["scalePivot"] = scale_pivot
    kept["scalePivotTranslate"] = [a - b for a, b in zip(before_turn, scale_pivot)]
    placed.values.update({key: (n[0], n[1], n[2]) for key, n in kept.items()})
    world = multiply(placed.matrix(), above)
    through = multiply(was_world, inverse(world))
    changes = []
    below = []
    for child in node.children:
        if not child._is_shape:
            below.append(child)
        elif not _intermediate(child):
            changes.append(_shape_frozen(wiring, child, through))
    # The values that stay may be driven
    given = {}
    for attribute, value in kept.items():
        if attribute not in _FROZEN or (attribute in asked and attribute not in held):
            given[attribute] = value
    changes.append(_written(wiring, node, given))
    for child in below:
        if not child.is_transform:
            raise NotImplementedError(f"makeIdentity above {child.name}, no transform")
        changes += _freeze(wiring, child, asked, was_world, world)
    return changes


def _shape_frozen(wiring: Wiring, shape: Node, through: list[float]) -> Change:
    """What takes the points of a shape through a matrix as its transform
    is frozen."""
    name = f"makeIdentity of {shape.name}"
    if len(shape.paths) > 1:
        raise NotImplementedError(f"{name}, an instance")
    if shape.type == "locator":
        _check_free(wiring, shape, shape.name, "localPosition")
        plug = shape.attr("localPosition")
        linear = shape.scene.units.size("linear")
        place = point([number * linear for number in plug.value], through)
        return partial(plug._write, tuple(number / linear for number in place))
    if has_history(wiring, shape):
        # Maya adds a node to the history
        raise NotImplementedError(f"{name}, which has history")
    geometry = stored(wiring, shape)
    mesh = isinstance(geometry, geo.Mesh)
    if isinstance(geometry, geo.Mesh):
        if geometry.normals:
            raise NotImplementedError(f"{name}, with stored normals")
        # A mirror turns the faces over, which `decompose` refuses
        decompose(through)
    elif isinstance(geometry, geo.Lattice) or geometry.dimension != 3:
        raise NotImplementedError(f"{name}, a {shape.type}")
    moves = {}
    for index, place in enumerate(points_of(shape, geometry, mesh)):
        moves[index] = point(place, through)
    return _points_stored(wiring, shape, geometry, moves, name)


def _points_stored(
    wiring: Wiring,
    shape: Node,
    geometry: Geometry,
    moves: dict[int, list[float]],
    name: str,
    placed: bool = False,
) -> Change:
    """What puts points of a shape at new places in its own space. `name` is
    the edit, for the shapes refused."""
    if isinstance(geometry, geo.Mesh):
        # The tweaks of a mesh go on top of what its history makes
        return partial(_tweak_mesh, wiring, shape, geometry, moves, placed)
    if has_history(wiring, shape):
        raise NotImplementedError(f"{name}, which has history")
    if isinstance(geometry, geo.Lattice):
        raise NotImplementedError(f"{name}, a lattice")
    if shape.attr("cp")._element_indices():
        raise NotImplementedError(f"{name}, which has tweaks")
    if isinstance(geometry, geo.NurbsSurface) and geometry.trim != b"N":
        raise NotImplementedError(f"{name}, which is trimmed")
    moved = _placed_points(geometry, moves)
    return partial(shape.scene._set_geometry, shape, moved)


def _held_tweaks(wiring: Wiring, shape: Node) -> set[int]:
    """The vertices whose tweak is locked or connected, which Maya leaves
    where they are."""
    plug = shape.attr("pt")
    locks = {}
    for record, path in plug._records():
        index = path[0][1]
        # The flags of a record of several tweaks are those of the multi
        if len(path) == 1 and index is not None and index[0] == index[1]:
            if record.flags.locked is not None:
                locks[index[0]] = record.flags.locked
    held = {index for index, locked in locks.items() if locked}
    for driven, _ in _drivers(wiring, plug):
        index = driven._path[0][1]
        if index is not None:
            held.update(range(index[0], index[1] + 1))
    return held


def _tweak_mesh(
    wiring: Wiring,
    shape: Node,
    mesh: geo.Mesh,
    moves: dict[int, list[float]],
    placed: bool = False,
) -> None:
    """Put vertices of a mesh at new places in its own space, in
    centimetres. Maya leaves the vertices as they are and stores the moves
    as tweaks in 32 bit floats, the tweak a vertex had plus the move from
    where it was, or with `placed` the new place minus the vertex. The
    tweaks up to the last one are all written, at zero for a vertex with
    none."""
    plug = shape.attr("pt")
    if plug.locked:
        return
    single = float32_or_infinity
    linear = shape.scene.units.size("linear")
    had = tweaks(shape)
    held = _held_tweaks(wiring, shape)
    moves = {index: place for index, place in moves.items() if index not in held}
    if not moves:
        return
    values = []
    for index in range(max(list(had) + list(moves)) + 1):
        tweak = list(had.get(index, (0.0, 0.0, 0.0)))
        if index in moves:
            for axis in range(3):
                vertex = single(mesh.points[index * 3 + axis])
                new = moves[index][axis]
                if placed:
                    moved = single(single(new) - vertex)
                else:
                    was = single(tweak[axis] * linear)
                    moved = single(was + single(new - single(vertex + was)))
                tweak[axis] = moved / linear
        values.append((tweak[0], tweak[1], tweak[2]))
    plug._replace_elements(values)


_POINT_FLAGS = {
    "move": ("relative", "absolute", "objectSpace", "worldSpace", "localSpace"),
    "rotate": ("relative", "absolute", "objectSpace", "worldSpace", "pivot"),
    "scale": ("relative", "absolute", "objectSpace", "worldSpace", "pivot"),
}


def _about(pivot: Sequence[float], change: list[float]) -> list[float]:
    """The matrix of a change about a point."""
    back = translation(-pivot[0], -pivot[1], -pivot[2])
    return product(back, change, translation(pivot[0], pivot[1], pivot[2]))


def _points_change(
    command: str,
    wiring: Wiring,
    holder: Node,
    world: list[float],
    numbers: list[float],
    flags: dict[str, Any],
) -> list[float]:
    """The matrix the points of a shape go through, in the shape's own
    space. `world` is the world matrix of the transform `holder` above the
    shape. `rotate` and `scale` are about the pivot of the transform along
    its own axes, or those of the world with `worldSpace`, and `pivot` gives
    another point of the world. Measured in Maya 2022 and 2025 with every
    mix of the flags."""
    units = wiring.names.scene.units
    length = units.size("linear")
    in_world = bool(flags.get("worldSpace"))
    back = inverse(world)
    if command == "move":
        offset = [number * length for number in numbers]
        if flags.get("objectSpace") and not in_world:
            return translation(*offset)
        if flags.get("localSpace") and not in_world:
            # By an offset in the space the transform is in
            above = parent_matrix(wiring, holder.path)
            offset = point(offset, _rotation_part(above))
        # By an offset in the world
        return product(world, translation(*offset), back)
    pivot = flags.get("pivot")
    if pivot is None:
        placed = Placement(wiring, holder)
        above = above_node(wiring, placed, holder.path)
        middle = placed.pivot(f"{command}Pivot", above)
    else:
        middle = [float(number) * length for number in pivot]
    if command == "scale":
        change = scaling(*numbers)
        if in_world and not flags.get("objectSpace"):
            # Along the axes of the world
            return product(world, _about(middle, change), back)
        return _about(point(middle, back), change)
    angles = [number * units.size("angle") for number in numbers]
    if in_world and not flags.get("relative"):
        # About the axes of the world
        return product(world, _about(middle, rotation(angles)), back)
    if in_world:
        # Maya reads the angles from the turn as the transform's matrix
        # gives it, scale and shear left in
        frame = _rotation_part(world)
        angles = maya_angles(product(frame, rotation(angles), inverse(frame)), 0)
    # A turn about the axes of the transform that keeps lengths in the world
    turned = decompose(world)[2]
    change = product(inverse(turned), rotation(angles), turned)
    return product(world, _about(middle, change), back)


def transform_points(
    command: str,
    wiring: Wiring,
    numbers: list[float],
    words: list[str],
    flags: dict[str, Any],
) -> list[Change]:
    """What stores a `move`, `rotate` or `scale` of points named as
    components (`rope.cv[1:3]`, `ball.vtx[*]`), worked out for every word
    before anything changes. A point two words name changes once."""
    check_flags(command, flags, _POINT_FLAGS[command])
    if len(numbers) != 3:
        raise NotImplementedError(f"{command} of points with {len(numbers)} numbers")
    asked: dict[int, tuple[Node, str, Geometry, list[int]]] = {}
    for word in words:
        shape, path, kind, brackets = component_of(wiring.names, word)
        if id(shape) not in asked:
            asked[id(shape)] = (shape, path, stored(wiring, shape), [])
        _, _, geometry, order = asked[id(shape)]
        order += point_indices(geometry, kind, brackets, word)
    length = wiring.names.scene.units.size("linear")
    to_place = command == "move" and not flags.get("relative")
    changes = []
    for shape, path, geometry, order in asked.values():
        name = f"{command} of the points of {shape.name}"
        holder = shape.parent
        if holder is None or len(shape.paths) > 1:
            raise NotImplementedError(f"{name}, an instance")
        world = parent_matrix(wiring, path)
        moves = {}
        if to_place:
            place = [number * length for number in numbers]
            own = flags.get("objectSpace") or flags.get("localSpace")
            if flags.get("worldSpace") or not own:
                place = point(place, inverse(world))
            for index in order:
                moves[index] = place
        else:
            change = _points_change(command, wiring, holder, world, numbers, flags)
            found = points_of(shape, geometry, isinstance(geometry, geo.Mesh))
            for index in order:
                moves[index] = point(found[index], change)
        changes.append(_points_stored(wiring, shape, geometry, moves, name, to_place))
    return changes


def scale_under(
    wiring: Wiring,
    numbers: list[float],
    words: list[str],
    flags: dict[str, Any],
    first: list[Change],
) -> None:
    """`scale -worldSpace` of transforms by factors that differ. Maya leaves
    the transforms as they are and scales the points of every mesh, curve
    and surface under them along the axes of the world, about the scale
    pivot of the one named or `pivot`, measured in Maya 2022 and 2025. The
    points named go `first`, then the nodes from the last one named."""
    check_flags("scale", flags, ("relative", "absolute", "worldSpace", "pivot"))
    nodes: list[Node] = []
    for word in words:
        for node, _ in wiring.names.pick(word):
            if node not in nodes:
                nodes.append(node)
    for node in nodes:
        # Refused before a point moves
        _scaled_under(wiring, node, numbers, flags)
    for change in first:
        change()
    for node in reversed(nodes):
        for change in _scaled_under(wiring, node, numbers, flags):
            change()


def _scaled_under(
    wiring: Wiring, node: Node, numbers: list[float], flags: dict[str, Any]
) -> list[Change]:
    scene = node.scene
    placed = Placement(wiring, node)
    if flags.get("pivot") is not None:
        length = scene.units.size("linear")
        middle = [float(number) * length for number in flags["pivot"]]
    else:
        above = above_node(wiring, placed, node.path)
        middle = placed.pivot("scalePivot", above)
    whole = _about(middle, scaling(*numbers))
    changes = []
    for shape in scene._subtree(node):
        # Locators, cameras and lights stay
        if not geometry_input(shape) or _intermediate(shape):
            continue
        name = f"scale of the points of {shape.name}"
        if len(shape.paths) > 1:
            raise NotImplementedError(f"{name}, an instance")
        world = parent_matrix(wiring, shape.path)
        change = product(world, whole, inverse(world))
        geometry = stored(wiring, shape)
        moves = {}
        found = points_of(shape, geometry, isinstance(geometry, geo.Mesh))
        for index, place in enumerate(found):
            moves[index] = point(place, change)
        changes.append(_points_stored(wiring, shape, geometry, moves, name))
    return changes


def _placed_points(
    geometry: geo.NurbsCurve | geo.NurbsSurface, moves: dict[int, list[float]]
) -> geo.NurbsCurve | geo.NurbsSurface:
    """A curve or a surface with control points at new places."""
    size = geometry.dimension + geometry.rational
    values = list(geometry.points)
    for index, moved in moves.items():
        if geometry.dimension == 2 and abs(moved[2]) > 1e-12:
            raise NotImplementedError("a flat curve that leaves its plane")
        for target in _repeats(geometry, index):
            start = target * size
            values[start : start + geometry.dimension] = moved[: geometry.dimension]
    return geometry._replace(points=values)


def _repeats(geometry: geo.NurbsCurve | geo.NurbsSurface, index: int) -> list[int]:
    """A control point with those that follow it, the first points a
    periodic curve or surface repeats at its end."""
    if isinstance(geometry, geo.NurbsCurve):
        if geometry.form == 2 and index < geometry.degree:
            return [index, geometry.spans + index]
        return [index]
    row = geometry.spans_v + geometry.degree_v
    u, v = divmod(index, row)
    along = [u]
    if geometry.form_u == 2 and u < geometry.degree_u:
        along.append(geometry.spans_u + u)
    across = [v]
    if geometry.form_v == 2 and v < geometry.degree_v:
        across.append(geometry.spans_v + v)
    found = []
    for a in along:
        for b in across:
            found.append(a * row + b)
    return found


# Colour set representations by name, as `polyColorSet` takes them
_REPRESENTATIONS = {"A": 1, "RGB": 3, "RGBA": 4}


class _Sets:
    """The UV or colour sets of a mesh shape with no history, by name with
    their index in `uvst` or `clst`."""

    def __init__(self, wiring: Wiring, node: Node, uv: bool) -> None:
        self.wiring = wiring
        self.node = node
        self.uv = uv
        self.multi, self.leaf, self.current = (
            ("uvst", "uvsn", "cuvs") if uv else ("clst", "clsn", "ccls")
        )
        mesh = stored(wiring, node)
        if not isinstance(mesh, geo.Mesh):
            raise NotImplementedError(f"the sets of {node.name}, no mesh")
        self.mesh = mesh
        self.indices: dict[str, int] = {}
        for index in node.attr(self.multi)._element_indices():
            name = node.attr(f"{self.multi}[{index}].{self.leaf}").value
            if name:
                self.indices[name] = index
        listed = [s[0] for s in (mesh.uv_sets if uv else mesh.colour_sets)]
        if sorted(listed) != sorted(self.indices):
            raise NotImplementedError(f"the sets of {node.name}, stored apart")

    def plug(self, text: str) -> str:
        return f"{self.wiring.names.name(self.node)}.{text}"

    def set_text(self, attribute: str, value: str) -> None:
        set_attr(self.wiring, (self.plug(attribute), value), {"type": "string"})

    def drop(self, attribute: str) -> None:
        """Remove the records of a plug."""
        node = self.node
        wanted = node.attr(attribute)._path
        records = []
        for record, path in node.attr(attribute)._records():
            if path == wanted:
                records.append(record)
        node.scene._remove_records(node, records)

    def resize(self) -> None:
        """Give the multi of the sets the size Maya writes."""
        node = self.node
        sizes = []
        for record, path in node.attr(self.multi)._records():
            if len(path) == 1 and path[0][1] is None and record.size() is not None:
                sizes.append(record)
        count = len(node.attr(self.multi)._element_indices())
        node.scene._remove_records(node, sizes)
        node.scene._add_size(node, self.multi, count)

    def current_name(self) -> str | None:
        attribute = self.node.attr(self.current)
        return attribute.value if attribute._exact_records() else None

    def write(self, sets: list[Any], current: int) -> None:
        """Store the sets in the mesh, once their attributes are set."""
        mesh = self.mesh
        if self.uv:
            mesh = mesh._replace(uv_sets=sets, current_uv=current)
        else:
            mesh = mesh._replace(colour_sets=sets, current_colour=current)
        uv_names, colour_names = (
            [s[0] for s in mesh.uv_sets],
            [s[0] for s in mesh.colour_sets],
        )
        uv = _Sets.indices_of(self.node, "uvst", "uvsn", uv_names)
        colour = _Sets.indices_of(self.node, "clst", "clsn", colour_names)
        if not self.uv:
            for kept, index in zip(mesh.colour_sets, colour):
                if kept[2] and kept[2] != self._colours(kept[0]):
                    self._store_colours(index, kept)
        self.node.scene._set_mesh(self.node, mesh, uv, colour)

    def _store_colours(self, index: int, kept: geo.ColourSet) -> None:
        """The colours of a set as the file holds them besides the mesh,
        with as many numbers per colour as the set's representation."""
        _, representation, colours, _ = kept
        elements = []
        for start in range(0, len(colours), 4):
            colour = colours[start : start + 4]
            if representation == 3:
                colour = colour[:3]
            elif representation == 1:
                colour = colour[3:]
            elements.append(tuple(colour))
        self.node.attr(f"clst[{index}].clsp")._replace_elements(elements)

    def _colours(self, name: str) -> list[float]:
        for kept in self.mesh.colour_sets:
            if kept[0] == name:
                return kept[2]
        return []

    @staticmethod
    def indices_of(node: Node, multi: str, leaf: str, names: list[str]) -> list[int]:
        found = {}
        for index in node.attr(multi)._element_indices():
            name = node.attr(f"{multi}[{index}].{leaf}").value
            if name:
                found[name] = index
        return [found[name] for name in names]


def _mesh_with_sets(wiring: Wiring, word: str, command: str) -> Node:
    node, _ = _shape_named(wiring.names, word)
    if node.type != "mesh":
        raise NotImplementedError(f"{command} of {word}, no mesh")
    if wiring.driver(node, "i", "inMesh") is not None:
        # Maya adds a node to the history of the mesh
        raise NotImplementedError(f"{command} of {word}, a mesh with history")
    return node


def color_set_edit(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """Make, copy, rename or delete a colour set of a mesh with no history,
    or make one current."""
    handled = (
        "create",
        "delete",
        "rename",
        "copy",
        "colorSet",
        "newColorSet",
        "currentColorSet",
        "representation",
        "edit",
    )
    check_flags("polyColorSet", flags, handled)
    (word,) = strings(args)
    node = _mesh_with_sets(wiring, word, "polyColorSet")
    sets = _Sets(wiring, node, False)
    listed = list(sets.mesh.colour_sets)
    names = [s[0] for s in listed]
    name = str(flags.get("colorSet") or "")
    current = sets.current_name()
    if flags.get("create"):
        if not name or name in names:
            raise NotImplementedError(f"polyColorSet -create of {name!r}")
        representation = _REPRESENTATIONS[str(flags.get("representation", "RGBA"))]
        index = max(sets.indices.values(), default=-1) + 1
        sets.set_text(f"clst[{index}].clsn", name)
        if representation != 4:
            set_attr(wiring, (sets.plug(f"clst[{index}].rprt"), representation), {})
        sets.resize()
        sets.set_text("ccls", name)
        listed.append((name, representation, [], []))
        sets.write(listed, len(listed) - 1)
        return [name]
    if name not in names:
        raise RuntimeError(f"Color set {name} does not exist.")
    position = names.index(name)
    index = sets.indices[name]
    if flags.get("rename"):
        new = str(flags["newColorSet"])
        sets.set_text(f"clst[{index}].clsn", new)
        if current == name:
            sets.set_text("ccls", new)
        listed[position] = (new, *listed[position][1:])
        sets.write(listed, sets.mesh.current_colour)
        return None
    if flags.get("copy"):
        new = str(flags["newColorSet"])
        _, representation, colours, ids = listed[position]
        if colours:
            raise NotImplementedError("polyColorSet -copy of a set with colours")
        target = max(sets.indices.values()) + 1
        sets.set_text(f"clst[{target}].clsn", new)
        if representation != 4:
            set_attr(wiring, (sets.plug(f"clst[{target}].rprt"), representation), {})
        sets.resize()
        listed.append((new, representation, [], list(ids)))
        sets.write(listed, sets.mesh.current_colour)
        return [new]
    if flags.get("delete"):
        if listed[position][2]:
            raise NotImplementedError("polyColorSet -delete of a set with colours")
        if current == name and len(listed) > 1:
            raise NotImplementedError("polyColorSet -delete of the current set")
        # Maya keeps the representation of the set and drops its name
        sets.drop(f"clst[{index}].clsn")
        if current == name:
            sets.drop("ccls")
        del listed[position]
        sets.write(listed, 0)
        return None
    if flags.get("currentColorSet"):
        sets.set_text("ccls", name)
        sets.write(listed, position)
        return None
    raise NotImplementedError(f"polyColorSet with {sorted(flags)}")


def uv_set_edit(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """Make, copy, rename or delete a UV set of a mesh with no history, or
    make one current."""
    handled = (
        "create",
        "delete",
        "rename",
        "copy",
        "uvSet",
        "newUVSet",
        "currentUVSet",
        "edit",
    )
    check_flags("polyUVSet", flags, handled)
    (word,) = strings(args)
    node = _mesh_with_sets(wiring, word, "polyUVSet")
    sets = _Sets(wiring, node, True)
    listed = list(sets.mesh.uv_sets)
    names = [s[0] for s in listed]
    name = str(flags.get("uvSet") or "")
    current = sets.current_name()
    corners = len(listed[0][2]) if listed else 0
    if flags.get("create"):
        if not name or name in names:
            raise NotImplementedError(f"polyUVSet -create of {name!r}")
        index = max(sets.indices.values(), default=-1) + 1
        sets.set_text(f"uvst[{index}].uvsn", name)
        sets.resize()
        listed.append((name, [], [-1] * corners))
        sets.write(listed, sets.mesh.current_uv)
        return [name]
    if name not in names:
        raise RuntimeError(f"UV set {name} does not exist.")
    position = names.index(name)
    index = sets.indices[name]
    if flags.get("rename"):
        new = str(flags["newUVSet"])
        sets.set_text(f"uvst[{index}].uvsn", new)
        if current == name:
            sets.set_text("cuvs", new)
        listed[position] = (new, *listed[position][1:])
        sets.write(listed, sets.mesh.current_uv)
        return None
    if flags.get("copy"):
        new = str(flags["newUVSet"])
        target = max(sets.indices.values()) + 1
        sets.set_text(f"uvst[{target}].uvsn", new)
        prefix = f"uvst[{index}].uvsp"
        for record, _ in list(node.attr(f"uvst[{index}]")._records()):
            if record.name.startswith(prefix):
                renamed = f"uvst[{target}].uvsp" + record.name[len(prefix) :]
                node.scene._copy_record(node, record, renamed)
        sets.resize()
        _, uvs, ids = listed[position]
        listed.append((new, list(uvs), list(ids)))
        sets.write(listed, sets.mesh.current_uv)
        return [new]
    if flags.get("delete"):
        if index == min(sets.indices.values()):
            raise RuntimeError("The default uv set cannot be deleted.")
        if current == name:
            raise NotImplementedError("polyUVSet -delete of the current set")
        # Maya keeps the size of the multi it wrote
        node.attr(f"uvst[{index}]")._remove_element_records()
        del listed[position]
        current_name = names[sets.mesh.current_uv]
        sets.write(listed, [s[0] for s in listed].index(current_name))
        return None
    if flags.get("currentUVSet"):
        sets.set_text("cuvs", name)
        sets.write(listed, position)
        return None
    raise NotImplementedError(f"polyUVSet with {sorted(flags)}")


def _corners(mesh: geo.Mesh, word: str) -> list[int]:
    """The vertex of each face corner, in the order colours are given."""
    corners = []
    for face in faces_of(mesh):
        if len(face) != 1:
            raise NotImplementedError(
                f"polyColorPerVertex of {word}, a mesh with holes"
            )
        corners += face[0]
    return corners


def _vertices(part: str, count: int, word: str) -> list[int] | None:
    """The vertices a component names, None for the whole mesh."""
    if not part:
        return None
    if not (part.startswith("vtx[") and part.endswith("]")):
        raise NotImplementedError(f"polyColorPerVertex of {word}")
    bracket = part[4:-1]
    if bracket in (":", "*"):
        return None
    first, colon, last = bracket.partition(":")
    chosen = list(range(int(first), int(last) + 1)) if colon else [int(first)]
    if not chosen or chosen[-1] >= count:
        raise ValueError(f"No object matches name: {word}")
    return chosen


def color_per_vertex(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """Colour the vertices of a mesh with no history in its current colour
    set, made when there is none, or with `query` the colour of a vertex."""
    check_flags(
        "polyColorPerVertex", flags, ("query", "colorRGB", "alpha", "notUndoable")
    )
    (word,) = strings(args)
    base, _, part = word.partition(".")
    node = _mesh_with_sets(wiring, base, "polyColorPerVertex")
    sets = _Sets(wiring, node, False)
    mesh = sets.mesh
    corners = _corners(mesh, word)
    chosen = _vertices(part, len(mesh.points) // 3, word)
    listed = list(mesh.colour_sets)
    if flags.get("query"):
        if chosen is None or len(chosen) != 1:
            raise NotImplementedError(f"polyColorPerVertex query of {word}")
        if not listed:
            raise RuntimeError("No components were found to query.")
        _, _, colours, ids = listed[mesh.current_colour]
        found = []
        for position, vertex in enumerate(corners):
            if vertex == chosen[0] and ids and ids[position] >= 0:
                start = ids[position] * 4
                found.append(
                    [float32_or_infinity(v) for v in colours[start : start + 4]]
                )
        colour = [0.0, 0.0, 0.0, 0.0]
        if found:
            if any(other != found[0] for other in found):
                raise NotImplementedError(
                    f"polyColorPerVertex query of {word}, its corners differ"
                )
            # Maya sums the corners and divides as 32 bit floats
            for axis in range(4):
                total = 0.0
                for other in found:
                    total = float32_or_infinity(total + other[axis])
                colour[axis] = float32_or_infinity(total / len(found))
        if flags.get("colorRGB"):
            return colour[:3]
        if flags.get("alpha"):
            return [colour[3]]
        raise NotImplementedError(f"polyColorPerVertex query of {sorted(flags)}")
    if flags.get("colorRGB") is None:
        raise NotImplementedError("polyColorPerVertex with no colorRGB")
    given = [float(v) for v in flags["colorRGB"]]
    alpha = float(flags["alpha"]) if flags.get("alpha") is not None else None
    if not listed:
        name = "colorSet1"
        index = max(sets.indices.values(), default=-1) + 1
        sets.set_text(f"clst[{index}].clsn", name)
        sets.resize()
        sets.set_text("ccls", name)
        listed.append((name, 4, [], []))
        current = 0
    else:
        current = mesh.current_colour
    name, representation, colours, ids = listed[current]
    if representation != 4:
        raise NotImplementedError("polyColorPerVertex of a set that is not RGBA")
    colours = list(colours)
    ids = list(ids)
    if chosen is None:
        if ids and ids != list(range(len(corners))):
            raise NotImplementedError(
                "polyColorPerVertex of a mesh whose corners share colours"
            )
        if not ids:
            colours = [0.0, 0.0, 0.0, 1.0] * len(corners)
            ids = list(range(len(corners)))
        picked = set(corners)
    else:
        picked = set(chosen)
        if not ids:
            ids = [-1] * len(corners)
        users: dict[int, int] = {}
        for position, vertex in enumerate(corners):
            if ids[position] >= 0 and vertex not in picked:
                users[ids[position]] = vertex
        for position, vertex in enumerate(corners):
            if vertex in picked and ids[position] in users:
                raise NotImplementedError(
                    "polyColorPerVertex of corners that share colours"
                )
    for position, vertex in enumerate(corners):
        if vertex not in picked:
            continue
        if ids[position] < 0:
            ids[position] = len(colours) // 4
            colours += [0.0, 0.0, 0.0, 1.0]
        start = ids[position] * 4
        kept = colours[start + 3] if alpha is None else alpha
        colours[start : start + 4] = [*given, kept]
    listed[current] = (name, representation, colours, ids)
    sets.write(listed, current)
    return None


# `polyPlane` flags and the plugs of the creator node they set
_PLANE_VALUES = {
    "width": "width",
    "height": "height",
    "subdivisionsX": "subdivisionsWidth",
    "subdivisionsY": "subdivisionsHeight",
    "axis": "axis",
    "createUVs": "createUVs",
}


def _size(flags: dict[str, Any], name: str, linear: float) -> float:
    """A size flag in centimetres. Maya makes a size that is not given a
    centimetre, whatever the scene's unit."""
    if flags.get(name) is None:
        return 1.0
    return float(flags[name]) * linear


def poly_plane(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A plane mesh as `polyPlane` makes it, made by a `polyPlane` node with
    `constructionHistory`, Maya's default, stored in the mesh without, in
    the initial shading group. Returns the transform to select and what
    Maya returns."""
    check_flags("polyPlane", flags, ("name", "constructionHistory", *_PLANE_VALUES))
    linear = names.scene.units.size("linear")
    axis = [float(v) for v in flags.get("axis", (0, 1, 0))]
    mesh, tags = primitives.plane(
        _size(flags, "width", linear),
        _size(flags, "height", linear),
        int(flags.get("subdivisionsX", 10)),
        int(flags.get("subdivisionsY", 10)),
        (axis[0], axis[1], axis[2]),
        int(flags.get("createUVs", 1)),
    )
    return _primitive(names, wiring, flags, "polyPlane", "pPlane", mesh, tags)


# `polyCube` flags and the plugs of the creator node they set
_CUBE_VALUES = {
    "width": "width",
    "height": "height",
    "depth": "depth",
    "subdivisionsX": "subdivisionsWidth",
    "subdivisionsY": "subdivisionsHeight",
    "subdivisionsZ": "subdivisionsDepth",
    "axis": "axis",
    "createUVs": "createUVs",
}
# `polySphere` flags and the plugs of the creator node they set
_SPHERE_VALUES = {
    "radius": "radius",
    "subdivisionsX": "subdivisionsAxis",
    "subdivisionsY": "subdivisionsHeight",
    "subdivisionsAxis": "subdivisionsAxis",
    "subdivisionsHeight": "subdivisionsHeight",
    "axis": "axis",
    "createUVs": "createUVs",
}
_VALUES = {
    "polyPlane": _PLANE_VALUES,
    "polyCube": _CUBE_VALUES,
    "polySphere": _SPHERE_VALUES,
}


def _check_axis(command: str, flags: dict[str, Any]) -> None:
    """Refuse a primitive along another axis than y."""
    if [float(v) for v in flags.get("axis", (0, 1, 0))] != [0.0, 1.0, 0.0]:
        raise NotImplementedError(f"{command} along another axis")


def poly_sphere(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A sphere mesh as `polySphere` makes it, as `polyPlane` makes a plane."""
    check_flags("polySphere", flags, ("name", "constructionHistory", *_SPHERE_VALUES))
    _check_axis("polySphere", flags)
    around = flags.get("subdivisionsAxis", flags.get("subdivisionsX", 20))
    high = flags.get("subdivisionsHeight", flags.get("subdivisionsY", 20))
    linear = names.scene.units.size("linear")
    mesh = primitives.sphere(
        _size(flags, "radius", linear),
        int(around),
        int(high),
        int(flags.get("createUVs", 2)),
    )
    return _primitive(names, wiring, flags, "polySphere", "pSphere", mesh, [])


def poly_cube(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A cube mesh of one subdivision as `polyCube` makes it, as `polyPlane`
    makes a plane."""
    check_flags("polyCube", flags, ("name", "constructionHistory", *_CUBE_VALUES))
    for flag in ("subdivisionsX", "subdivisionsY", "subdivisionsZ"):
        if int(flags.get(flag, 1)) != 1:
            raise NotImplementedError("polyCube of several subdivisions")
    _check_axis("polyCube", flags)
    linear = names.scene.units.size("linear")
    mesh, tags = primitives.cube(
        _size(flags, "width", linear),
        _size(flags, "height", linear),
        _size(flags, "depth", linear),
        int(flags.get("createUVs", 3)),
    )
    return _primitive(names, wiring, flags, "polyCube", "pCube", mesh, tags)


def _primitive(
    names: Names,
    wiring: Callable[[], Wiring],
    flags: dict[str, Any],
    kind: str,
    default: str,
    mesh: geo.Mesh,
    tags: list[primitives.Tag],
) -> tuple[Node, list[str]]:
    """The transform and mesh shape a polygon primitive command makes, the
    creator node of `kind` with history. Returns the transform to select and
    what Maya returns."""
    scene = names.scene
    history = flags.get("constructionHistory", True)
    creator = None
    if history:
        _check_name(flags)
        # Maya makes the creator node first
        creator = create_named(names, wiring, kind, next_name(scene, kind))
    holder, shape = _transform_and_shape(names, wiring, flags, default, "mesh")
    name = names.name(shape)
    set_attr(wiring(), (f"{name}.visibility",), {"keyable": False})
    set_attr(wiring(), (f"{name}.visibleInReflections", True), {})
    set_attr(wiring(), (f"{name}.visibleInRefractions", True), {})
    if not history:
        keep_tags(shape, tags)
    set_attr(wiring(), (f"{name}.uvSet[0].uvSetName", "map1"), {"type": "string"})
    if not history:
        keep_uvs(shape, mesh)
    set_attr(wiring(), (f"{name}.currentUVSet", "map1"), {"type": "string"})
    set_attr(wiring(), (f"{name}.displayColorChannel", "Diffuse"), {"type": "string"})
    for multiplier in (
        "collisionOffsetVelocityMultiplier",
        "collisionDepthVelocityMultiplier",
    ):
        set_attr(wiring(), (f"{name}.{multiplier}[0]", 0.0, 1.0, 1), {})
    if not history:
        scene._add_mesh(shape, mesh, [0], [])
    # Maya writes a normal type below the limits `setAttr` keeps
    shape.attr("normalType")._write(0)
    target = "initialShadingGroup.dagSetMembers"
    _connect(wiring(), _member_plug(wiring(), shape), target, True)
    made = [names.name(holder)]
    if creator is not None:
        creator_name = names.name(creator)
        _set_given(wiring(), creator_name, flags, _VALUES[kind])
        plugs = (f"{creator_name}.output", f"{name}.inMesh")
        connect_attr(scene, wiring(), plugs, {})
        made.append(creator_name)
    return holder, made


# `circle` flags and the plugs of the creator node they set
_CIRCLE_VALUES = {
    "radius": "radius",
    "normal": "normal",
    "normalX": "normalX",
    "normalY": "normalY",
    "normalZ": "normalZ",
    "center": "center",
    "centerX": "centerX",
    "centerY": "centerY",
    "centerZ": "centerZ",
    "sections": "sections",
    "degree": "degree",
}


def make_circle(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A circle curve as `circle` makes it, made by a `makeNurbCircle` node
    with `constructionHistory`, Maya's default, stored without. Returns the
    transform to select and what Maya returns."""
    check_flags("circle", flags, ("name", "constructionHistory", *_CIRCLE_VALUES))
    scene = names.scene
    linear = scene.units.size("linear")
    normal = [float(v) for v in flags.get("normal", (0, 0, 1))]
    center = [float(v) * linear for v in flags.get("center", (0, 0, 0))]
    for index, axis in enumerate("XYZ"):
        if flags.get(f"normal{axis}") is not None:
            normal[index] = float(flags[f"normal{axis}"])
        if flags.get(f"center{axis}") is not None:
            center[index] = float(flags[f"center{axis}"]) * linear
    curve = primitives.circle(
        _size(flags, "radius", linear),
        (normal[0], normal[1], normal[2]),
        (center[0], center[1], center[2]),
        int(flags.get("sections", 8)),
        int(flags.get("degree", 3)),
    )
    creator = None
    if flags.get("constructionHistory", True):
        _check_name(flags)
        # Maya makes the creator node first
        creator = create_named(
            names, wiring, "makeNurbCircle", next_name(scene, "makeNurbCircle")
        )
    holder, shape = _transform_and_shape(
        names, wiring, flags, "nurbsCircle", "nurbsCurve"
    )
    name = names.name(shape)
    set_attr(wiring(), (f"{name}.visibility",), {"keyable": False})
    made = [names.name(holder)]
    if not flags.get("constructionHistory", True):
        scene._set_geometry(shape, curve)
        return holder, made
    set_attr(wiring(), (f"{name}.tweak", True), {})
    assert creator is not None  # made above with history
    creator_name = names.name(creator)
    _set_given(wiring(), creator_name, flags, _CIRCLE_VALUES)
    connect_attr(scene, wiring(), (f"{creator_name}.outputCurve", f"{name}.create"), {})
    made.append(creator_name)
    return holder, made


def _check_name(flags: dict[str, Any]) -> None:
    """Refuse a name no node can have, before a node is made."""
    if flags.get("name"):
        legal_name(str(flags["name"]))


def _transform_and_shape(
    names: Names,
    wiring: Callable[[], Wiring],
    flags: dict[str, Any],
    default: str,
    shape_type: str,
) -> tuple[Node, Node]:
    """A transform named after `name` or `default` with a number, and its
    shape named as Maya names it, `Shape` before the number."""
    scene = names.scene
    if flags.get("name") in MEL_WORDS:
        # Maya names the shape after the word
        raise NotImplementedError(f"the name {flags['name']}, a word of MEL")
    if flags.get("name"):
        # A name only a node under another parent has is kept
        base = in_namespace(names, legal_name(str(flags["name"])))
        transform = _free_name(scene, base, True, None)
    else:
        transform = next_name(scene, in_namespace(names, default))
    stem = transform.rstrip("0123456789")
    holder = create_named(names, wiring, "transform", transform)
    shape_name = f"{stem}Shape{transform[len(stem) :]}"
    if flags.get("name"):
        # A name given goes whole before `Shape`, with the number it got
        shape_name = f"{transform}Shape"
    return holder, create_named(
        names, wiring, shape_type, shape_name, names.name(holder)
    )


def _set_given(
    wiring: Wiring, node: str, flags: dict[str, Any], values: dict[str, str]
) -> None:
    """Set the plugs of a creator node the flags given name."""
    for flag, plug in values.items():
        if flags.get(flag) is None:
            continue
        value = flags[flag]
        given = tuple(value) if isinstance(value, (list, tuple)) else (value,)
        set_attr(wiring, (f"{node}.{plug}", *given), {})
