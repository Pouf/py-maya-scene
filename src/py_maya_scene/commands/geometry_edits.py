"""`makeIdentity`, and components and shapes moved, turned and scaled in place,
measured in Maya 2022 and 2025."""

from __future__ import annotations

import logging
from functools import partial
from typing import TYPE_CHECKING, Any, Sequence

from ..binary import geometry as geo
from . import polygons
from .attributes import _drivers, resolved, within_limits
from .components import components, point_numbers
from .edits import (
    connect_attr,
    default_name,
    set_attr,
)
from .flags import check_flags, strings
from .geometry import (
    geometry_input,
    has_history,
    points_of,
    shaped,
    stored,
    tweaks,
)
from .node_edits import create_named
from .nodes import _intermediate
from .point_edits import Change, points_stored, write_tweaks
from .polygon_edits import reverse, store_tweaked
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
    world_matrix,
    write,
)

if TYPE_CHECKING:
    from ..models.node import Node
    from ..storage.base import Geometry
    from .connections import Wiring
    from .transforms import Point

log = logging.getLogger(__name__)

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


def make_identity(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """Reset the placing values of transforms, or with `apply` freeze the
    translation, rotation and scale asked, all three with no flag. The
    transforms under the node are frozen too. The points of meshes, curves
    and surfaces stay where they are in the world, and so do the pivots. The
    rotation of a joint goes to its joint orient, or both go with
    `jointOrient`, and joints stay where they are. A mesh that is mirrored
    is set to show its other side, or with `preserveNormals` has its faces
    turned over."""
    check_flags("makeIdentity", flags, _IDENTITY_FLAGS)
    names = wiring.names
    asked = [name for name in _FROZEN if flags.get(name)]
    if not any(name in flags for name in _FROZEN):
        asked = list(_FROZEN)
    nodes = []
    for word in strings(args):
        # Plugs, components and what is no transform are passed over
        found = [] if "." in word else [names.one(word)[0]]
        nodes += [node for node in found if node.is_transform]
    for node in nodes:
        _check_skinned(wiring, node)
        _check_limits(wiring, node)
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
    if not flags.get("apply"):
        return _reset(wiring, node, asked)
    if node.type == "joint":
        return _freeze_joint(wiring, node, asked, flags, False)
    return _freeze(wiring, node, asked, flags, IDENTITY, IDENTITY)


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


def _check_limits(wiring: Wiring, node: Node) -> None:
    """Refuse a node whose limits, or those of a node in it, leave out the
    values at rest, as Maya."""
    for below in node.scene._subtree(node):
        if not below.is_transform:
            continue
        for attribute in _FROZEN:
            rest = PLACING[attribute]
            if within_limits(below.attr(attribute), rest) != rest:
                raise RuntimeError(
                    "Freeze Transform or Reset Transform was not applied because "
                    f"node {wiring.names.name(below)} has limits which do not "
                    "encompass the identity transformation values."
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


def _reset(wiring: Wiring, node: Node, asked: list[str]) -> list[Change]:
    """What resets a transform and those under it. The pivots, the shear and
    the rotate axis go whatever is asked. Of a joint only the rotation goes."""
    changes = []
    for below in node.scene._subtree(node):
        if below._is_shape:
            continue
        if not below.is_transform:
            raise NotImplementedError(f"makeIdentity above {below.name}, no transform")
        rest = {name: list(value) for name, value in PLACING.items()}
        for attribute in _FROZEN:
            if attribute not in asked:
                del rest[attribute]
        if below.type == "joint":
            rest = {name: rest[name] for name in ("rotate",) if name in rest}
        changes.append(_written(wiring, below, rest))
    return changes


def _put_back(wiring: Wiring, node: Node, place: Sequence[float]) -> None:
    """Translate a node to a place in the world."""
    back = inverse(parent_matrix(wiring, node.path))
    write(wiring, node, {"translate": point(place, back)})


def _freeze_joint(
    wiring: Wiring, node: Node, asked: list[str], flags: dict[str, Any], moved: bool
) -> list[Change]:
    """What freezes a joint, then what is under it. The rotation goes to the
    joint orient, or both go with `jointOrient`. The joint then compensates for
    the scale above it. A joint stays where it is in the world, `moved`
    tells whether what is above it changes."""
    placed = Placement(wiring, node)
    placed.check_joint()
    v = placed.values
    name = wiring.names.name(node)
    turned = [a for a in asked if a != "translate"]
    _check_asked(wiring, node, placed, name, turned)
    values: dict[str, list[float]] = {}
    orients = bool(flags.get("jointOrient"))
    if orients:
        _check_free(wiring, node, name, "jointOrient")
        values["jointOrient"] = [0.0, 0.0, 0.0]
        values["rotateAxis"] = [0.0, 0.0, 0.0]
        if "rotate" in asked:
            values["rotate"] = [0.0, 0.0, 0.0]
    elif "rotate" in asked and any(v["rotate"]):
        _check_free(wiring, node, name, "jointOrient")
        whole = multiply(
            rotation(v["rotate"], placed.order), rotation(v["jointOrient"])
        )
        values["rotate"] = [0.0, 0.0, 0.0]
        values["jointOrient"] = maya_angles(whole, 0)
    if "scale" in asked and list(v["scale"]) != [1.0, 1.0, 1.0]:
        values["scale"] = [1.0, 1.0, 1.0]
    changes = [_written(wiring, node, values)]
    compensates = node.attr("segmentScaleCompensate")
    if not resolved(wiring, compensates):
        if compensates.locked or _drivers(wiring, compensates):
            raise NotImplementedError(f"makeIdentity with {compensates} held")
        plug = f"{name}.segmentScaleCompensate"
        changes.append(partial(set_attr, wiring, (plug, True), {}))
    if moved:
        _check_free(wiring, node, name, "translate")
        place = world_matrix(wiring, node, node.path)[12:15]
        changes.append(partial(_put_back, wiring, node, place))
    moved = moved or orients or "scale" in values or len(changes) > 1
    for child in node.children:
        if child.type == "joint":
            changes += _freeze_joint(wiring, child, asked, flags, moved)
            continue
        if not child.is_transform:
            raise NotImplementedError(f"makeIdentity of {name}, above {child.name}")
        above = parent_matrix(wiring, child.path)
        # What cannot be frozen is refused before the joint changes
        _freeze(wiring, child, asked, flags, above, above)
        changes.append(partial(_freeze_under, wiring, child, asked, flags, above))
    return changes


def _freeze_under(
    wiring: Wiring,
    node: Node,
    asked: list[str],
    flags: dict[str, Any],
    was_above: Sequence[float],
) -> None:
    """Freeze a transform under a joint that was frozen just before."""
    above = parent_matrix(wiring, node.path)
    for change in _freeze(wiring, node, asked, flags, was_above, above):
        change()


def _freeze(
    wiring: Wiring,
    node: Node,
    asked: list[str],
    flags: dict[str, Any],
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
    if len(node.paths) > 1:
        raise NotImplementedError(f"makeIdentity of {name}, an instance")
    if not placed.inherits:
        was_above = above = IDENTITY
    # The offset parent matrix stays
    was_above = multiply(placed.offset, was_above)
    above = multiply(placed.offset, above)
    held = _check_asked(wiring, node, placed, name, asked)
    was_world = multiply(placed.matrix(), was_above)
    back = inverse(above)
    # Where the pivots are, in the parent as it is now
    turning = point(placed.pivot("rotatePivot", was_above), back)
    scaling_point = point(placed.pivot("scalePivot", was_above), back)
    kept = {name: list(values) for name, values in PLACING.items()}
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
    keeps = bool(flags.get("preserveNormals")) and _mirrors(through)
    changes = []
    below = []
    for child in node.children:
        if not child._is_shape:
            below.append(child)
        elif not _intermediate(child):
            changes.append(_shape_frozen(wiring, child, through, keeps, flags))
    # The values that stay may be driven
    given = {}
    for attribute, value in kept.items():
        if attribute not in _FROZEN or (attribute in asked and attribute not in held):
            given[attribute] = value
    changes.append(_written(wiring, node, given))
    for child in below:
        if not child.is_transform:
            raise NotImplementedError(f"makeIdentity above {child.name}, no transform")
        if child.type == "joint":
            changes += _freeze_joint(wiring, child, asked, flags, True)
        else:
            changes += _freeze(wiring, child, asked, flags, was_world, world)
    return changes


def _shape_frozen(
    wiring: Wiring,
    shape: Node,
    through: list[float],
    keeps: bool,
    flags: dict[str, Any],
) -> Change:
    """What takes the points of a shape through a matrix as its transform
    is frozen. The faces of a mesh are turned over when it `keeps` the way
    they look through a mirror."""
    normal = int(flags.get("normal") or 0)
    if not 0 <= normal <= 3:
        raise NotImplementedError(f"makeIdentity normal {normal}")
    if _at_rest(through):
        normal = 0
    name = f"makeIdentity of {shape.name}"
    if len(shape.paths) > 1:
        raise NotImplementedError(f"{name}, an instance")
    if shape.type == "locator":
        _check_free(wiring, shape, shape.name, "localPosition")
        plug = shape.attr("localPosition")
        linear = shape.scene.units.size("linear")
        place = point([number * linear for number in plug.value], through)
        return partial(plug._write, tuple(number / linear for number in place))
    if keeps and (shape.type != "mesh" or has_history(wiring, shape)):
        raise NotImplementedError(f"{name}, mirrored with its normals kept")
    if has_history(wiring, shape):
        return partial(_history_frozen, wiring, shape, through, normal)
    geometry = stored(wiring, shape)
    normals: list[float] = []
    mesh = isinstance(geometry, geo.Mesh)
    if isinstance(geometry, geo.Mesh):
        tweaked = shaped(wiring, shape)
        assert isinstance(tweaked, geo.Mesh)  # told by the type of the shape
        normals = polygons.frozen_normals(tweaked, through, normal)
        if normals and keeps:
            raise NotImplementedError(f"{name}, mirrored with its normals frozen")
    elif not isinstance(geometry, geo.Lattice) and geometry.dimension != 3:
        raise NotImplementedError(f"{name}, a {shape.type}")
    moves = {}
    for index, place in enumerate(points_of(shape, geometry, mesh)):
        moves[index] = point(place, through)
    put = points_stored(wiring, shape, geometry, moves, name)

    def change() -> None:
        put()
        if normals and isinstance(geometry, geo.Mesh):
            store_tweaked(shape, geometry._replace(normals=normals))
        if keeps:
            reverse(wiring, (wiring.names.name(shape),), {"constructionHistory": False})
        else:
            _turn_over(shape, through)

    return change


def _turn_over(shape: Node, through: list[float]) -> None:
    """Turn over the faces of a mesh or a surface that was mirrored."""
    if shape.type in ("mesh", "nurbsSurface") and _mirrors(through):
        opposite = shape.attr("opposite")
        opposite._write(not opposite.value)
        log.warning(
            "Freeze transform with negative scale will set the 'opposite' attribute "
            "for these nodes: %s",
            shape.name,
        )


def _mirrors(matrix: list[float]) -> bool:
    x, y, z = matrix[:3], matrix[4:7], matrix[8:11]
    across = [
        y[1] * z[2] - y[2] * z[1],
        y[2] * z[0] - y[0] * z[2],
        y[0] * z[1] - y[1] * z[0],
    ]
    return sum(a * b for a, b in zip(x, across)) < 0


def _tweaks_out(wiring: Wiring, shape: Node, moved: dict[int, Point]) -> str:
    """Put the tweaks of a mesh in a new `polyTweak`. Returns its name."""
    names = wiring.names
    name = default_name(names, "polyTweak")
    made = create_named(names, lambda: wiring, "polyTweak", name)
    made.attr("uopa")._write(True)
    linear = shape.scene.units.size("linear")
    found = {}
    for index, (x, y, z) in moved.items():
        found[index] = (x * linear, y * linear, z * linear)
    write_tweaks(made.attr("tk"), found)
    names.scene._drop_attributes(shape, ("pt",))
    return name


def _at_rest(matrix: Sequence[float]) -> bool:
    return all(abs(a - b) < 1e-12 for a, b in zip(matrix, IDENTITY))


def _history_frozen(
    wiring: Wiring, shape: Node, through: list[float], normal: int
) -> None:
    """Add to the history of a shape a node that takes its points through a
    matrix, none when they stay where they are."""
    if _at_rest(through):
        return
    names = wiring.names
    kind = "transformGeometry"
    name = default_name(names, kind)
    made = create_named(names, lambda: wiring, kind, name)
    made.attr("transform")._store_data(through)
    if normal:
        made.attr("freezeNormals")._write(normal)
    _turn_over(shape, through)
    taker = shape.attr(geometry_input(shape)[0])
    fed = wiring.into(taker)
    assert fed is not None  # the shape has history
    plug = f"{names.name(shape)}.{taker.name}"
    given = wiring.name(fed[1])
    links = [(given, f"{name}.inputGeometry"), (f"{name}.outputGeometry", plug)]
    moved = tweaks(shape)
    if moved and shape.type == "mesh":
        tweak = _tweaks_out(wiring, shape, moved)
        links[:1] = [
            (f"{tweak}.output", f"{name}.inputGeometry"),
            (given, f"{tweak}.inputPolymesh"),
        ]
    elif moved:
        origin = point((0.0, 0.0, 0.0), through)
        for index, tweak in moved.items():
            x, y, z = [a - b for a, b in zip(point(tweak, through), origin)]
            moved[index] = (x, y, z)
        write_tweaks(shape.attr("cp"), moved)
    for ends in links:
        connect_attr(names.scene, wiring, ends, {"force": True})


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
    for part in components(wiring, words):
        shape = part.node
        if id(shape) not in asked:
            asked[id(shape)] = (shape, part.path, stored(wiring, shape), [])
        _, _, geometry, order = asked[id(shape)]
        order += point_numbers(geometry, part)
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
        changes.append(points_stored(wiring, shape, geometry, moves, name, to_place))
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
    handled = ("relative", "absolute", "worldSpace", "pivot")
    check_flags("scale", flags, (*handled, "scaleX", "scaleY", "scaleZ"))
    log.warning("Non object-space scale baked onto components.")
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
        changes.append(points_stored(wiring, shape, geometry, moves, name))
    return changes
