"""What constraints give the plugs they drive, computed as Maya does from
their inputs, and `matchTransform`. Measured in Maya 2022 and 2025 on `rig`,
with targets and driven nodes turned, scaled and parented."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from ..binary.scene_chunks import angles_quaternion
from .attributes import _child, internal, resolved, three, value_of
from .flags import check_flags, single, strings
from .nodes import is_a, long_name
from .surface_constraints import FOLLOWED, shapes_of, spots, toward_shapes
from .transforms import (
    _PIVOTS,
    IDENTITY,
    Matrix,
    Placement,
    Quaternion,
    _composed,
    _matrix,
    above_node,
    as_normal,
    cross,
    decompose,
    inverse,
    maya_angles,
    moved_nodes,
    multiply,
    nearest_angles,
    opposite_turn,
    point,
    quaternion_matrix,
    quaternion_product,
    rotation,
    scaling,
    slerp,
    turn_part,
    unit,
    write,
    xform,
)

if TYPE_CHECKING:
    from typing import Iterator

    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring

KINDS = (
    "pointConstraint",
    "orientConstraint",
    "parentConstraint",
    "scaleConstraint",
    "poleVectorConstraint",
    "aimConstraint",
    "normalConstraint",
    "tangentConstraint",
    "pointOnPolyConstraint",
)
# What each kind gives once no target has a weight, where it rests
_RESTS = {
    "pointConstraint": {"ct": "rst"},
    "orientConstraint": {"cr": "rsrr"},
    "parentConstraint": {"ct": "rst", "cr": "rsrr"},
    "aimConstraint": {"cr": "rsrr"},
    "poleVectorConstraint": {"ct": "rst"},
    "normalConstraint": {"cr": "rsrr"},
    "tangentConstraint": {"cr": "rsrr"},
    "pointOnPolyConstraint": {"ct": "rst", "cr": "rsrr"},
}
# The outputs of a constraint and the unit of their numbers
_OUTPUTS = {"ct": "linear", "cr": "angle", "cs": None}
_AXES = "xyz"
# The flags of the constraints that aim, the vectors first
AIM_VALUES = ("aimVector", "upVector", "worldUpVector")
AIM_FLAGS = (*AIM_VALUES, "worldUpType", "worldUpObject")
WORLD_UPS = ("scene", "object", "objectrotation", "vector", "none")


def constraint_targets(wiring: Wiring, node: Node) -> dict[int, Node]:
    """The transforms a constraint follows, by index."""
    if node.type in FOLLOWED:
        shapes = shapes_of(wiring, node)
        return {i: shape.node.parent or shape.node for i, shape in shapes.items()}
    targets = wiring.sources(node, "tg.tpm") or wiring.sources(node, "tg.tt")
    return {index: target.node for index, target in targets.items()}


def constraint_on(wiring: Wiring, node: Node, command: str) -> Node | None:
    """The constraint of a type that drives a node, wherever it is in the
    scene, blended with curves or a layer or not."""
    for _, source, destination in wiring.entries(node):
        if destination.node is not node:
            continue
        giver = source.node
        if giver.type == command:
            return giver
        if giver.type == "pairBlend" or giver.type.startswith("animBlendNode"):
            for _, behind, end in wiring.entries(giver):
                if end.node is giver and behind.node.type == command:
                    return behind.node
    return None


def constraint(
    command: str, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """What the constraint of a node holds, by default its name, None for a
    node with no such constraint."""
    handled = ("query", "targetList", "weightAliasList", "maintainOffset", "offset")
    check_flags(command, flags, (*handled, "weight", "name", *AIM_FLAGS))
    words = strings(args)
    if len(words) > 1 and not flags.get("weight"):
        raise RuntimeError("Cannot specify targets for this query.")
    word = words[-1] if len(words) > 1 else single(command, args)
    names = wiring.names
    name, dot, _ = word.partition(".")
    node, _ = names.one(name)
    if dot or not node.is_dag:
        raise RuntimeError("Invalid Object.")
    if flags.get("weight") and len(words) < 2:
        raise RuntimeError("Target list was empty or contained no valid targets.")
    if node.type != command:
        driven = "ikHandle" if command == "poleVectorConstraint" else "transform"
        if node._is_shape and node.parent is not None:
            node = node.parent
            told = node
        else:
            told = None if is_a(node, driven) else node
        if told is not None:
            raise RuntimeError(
                f"Target {names.name(told)} not valid. Targets must be of type {driven}."
            )
        driver = constraint_on(wiring, node, command)
        if driver is None:
            return None
        node = driver
    targets = constraint_targets(wiring, node)
    # A node of a reference that is not loaded is no target
    targets = {i: target for i, target in targets.items() if target.is_dag}
    if flags.get("weight"):
        weights = []
        for text in words[:-1]:
            wanted, _ = names.one(text)
            for index, target in targets.items():
                if target is wanted:
                    attribute = node.attr(f"tg[{index}].tw")
                    weights.append(float(resolved(wiring, attribute)))
        if len(weights) < 2:
            return weights[0] if weights else None
        return weights
    for flag in AIM_FLAGS:
        if not flags.get(flag):
            continue
        if flag == "worldUpType":
            return WORLD_UPS[int(value_of(wiring, node, "wut"))]
        if flag == "worldUpObject":
            upper = wiring.driver(node, "wum", "worldUpMatrix")
            return [names.name(upper.node) if upper is not None else ""]
        return [float(value) for value in three(wiring, node, flag)]
    if flags.get("targetList"):
        found = []
        for index, target in sorted(targets.items()):
            below = any(is_a(child, "transform") for child in target.children)
            if below and node.type in FOLLOWED:
                # Maya then tells the shape it follows
                target = shapes_of(wiring, node)[index].node
            found.append(names.name(target))
        return found or None
    if flags.get("weightAliasList"):
        # The weights are added attributes `w0`, `w1`, named after the
        # targets, that drive the targets' weights
        weights = wiring.sources(node, "tg.tw")
        found = []
        for index in sorted(targets):
            weight = weights.get(index)
            plug = f"w{index}" if weight is None else weight.attribute
            found.append(long_name(node, plug))
        return found or None
    if flags.get("offset"):
        # In centimetres and radians whatever the units of the scene
        poly = command == "pointOnPolyConstraint"
        return three(wiring, node, "offsetTranslate" if poly else "offset")
    return names.name(node)


def computes(attribute: Attribute) -> bool:
    """Whether the plug is an output of a constraint this module computes."""
    spec = attribute.spec
    if spec is None or attribute.node.type not in KINDS:
        return False
    name = spec.short_name
    return name[:2] in _OUTPUTS and name[2:] in ("", "x", "y", "z")


def output(wiring: Wiring, attribute: Attribute) -> Any:
    """An output of a constraint, or one of its numbers, in the scene's units."""
    node = attribute.node
    assert attribute.spec is not None  # computes() said so
    name = attribute.spec.short_name
    compound, axis = name[:2], name[2:]
    values = evaluate(wiring, node).get(compound)
    if values is None:
        raise NotImplementedError(f"{attribute} of a {node.type}")
    kind = _OUTPUTS[compound]
    size = node.scene.units.size(kind) if kind else 1.0
    shown = [value / size for value in values]
    if axis:
        return shown[_AXES.index(axis)]
    return tuple(shown)


def _number(wiring: Wiring, node: Node, name: str) -> float:
    return float(resolved(wiring, node.attr(name)))


def _targets(wiring: Wiring, node: Node) -> list[int]:
    """The indices of the targets a constraint has, stored or connected."""
    found = set(node.attr("tg")._element_indices())
    for _, _, destination in wiring.entries(node):
        if destination.node is node and destination.attribute.startswith("tg["):
            found.add(int(destination.attribute[3:].partition("]")[0]))
    return sorted(found)


def _walked(turns: list[tuple[float, Quaternion]], spin: int) -> Quaternion:
    """Rotations blended one after the other, each by its share of the
    weights."""
    total = sum(weight for weight, _ in turns)
    found = turns[0][1]
    for weight, quaternion in turns[1:]:
        found = slerp(found, quaternion, weight / total, spin)
    return found


def _averaged(turns: list[tuple[float, Quaternion]]) -> Quaternion:
    """The weighted sum of quaternions. Maya leaves each the sign its
    angles give it, so a target a whole turn further pulls the other way."""
    total = [0.0, 0.0, 0.0, 0.0]
    for weight, quaternion in turns:
        for axis in range(4):
            total[axis] += weight * quaternion[axis]
    return (total[0], total[1], total[2], total[3])


def _pointing(quaternion: Quaternion) -> list[float]:
    """Where a rotation sends the diagonal, which tells two rotations apart."""
    return point([1.0, 1.0, 1.0], quaternion_matrix(_unit(list(quaternion))))


def _apart(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    lengths = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return math.acos(max(-1.0, min(1.0, dot / lengths)))


def _blend(wiring: Wiring, node: Node, turns: list[tuple[float, Quaternion]]) -> Matrix:
    """The rotations of targets blended by weight as `interpType` tells."""
    how = int(_number(wiring, node, "int"))
    if how in (0, 4) and len(_targets(wiring, node)) < 2:
        how = 1
    elif how == 4:
        # The way a no flip blend took last
        how = int(_number(wiring, node, "inc"))
        if how > 3:
            how = 0
    if how == 2:
        found = _walked(turns, 0)
    elif how == 3:
        found = _walked(turns, -1)
    elif how == 0:
        # No flip takes the way nearer the rotation the constraint gave last
        last = _pointing(angles_quaternion(three(wiring, node, "lr"), 0))
        found = _walked(turns, -1)
        short = _walked(turns, 0)
        if _apart(_pointing(short), last) < _apart(_pointing(found), last):
            found = short
    else:
        found = _averaged(turns)
    length = math.sqrt(sum(value * value for value in found))
    if length < 1e-10:
        # The targets cancel out, as one rotation given by two opposite
        # quaternions does
        return list(IDENTITY)
    return quaternion_matrix([value / length for value in found])


class _Target:
    """What a constraint reads of one target, in centimetres and radians."""

    def __init__(self, wiring: Wiring, node: Node, index: int) -> None:
        name = f"tg[{index}]"
        self.weight = _number(wiring, node, f"{name}.tw")
        given = resolved(wiring, node.attr(f"{name}.tpm"))
        # Without the matrix Maya reads no rotation above the target, not
        # even that of the driven node's parent
        self.bare = not isinstance(given, list)
        self.frame = list(IDENTITY) if self.bare else [float(n) for n in given]
        self.node = node
        self.name = name
        self.wiring = wiring
        # What was read of the target, kept for the evaluation
        self._read: dict[str, list[float]] = {}

    def three(self, attribute: str) -> list[float]:
        if attribute not in self._read:
            plug = f"{self.name}.{attribute}"
            self._read[attribute] = three(self.wiring, self.node, plug)
        return self._read[attribute]

    def position(self) -> list[float]:
        """The rotate pivot of the target in the world."""
        parts = [self.three("tt"), self.three("trp"), self.three("trt")]
        return point([sum(values) for values in zip(*parts)], self.frame)

    def order(self) -> int:
        return int(_number(self.wiring, self.node, f"{self.name}.tro"))

    def unscaled(self) -> Matrix | None:
        """What takes out the scale a target joint of a parent constraint
        does not follow, the inverse of its inverse scale without its sign,
        None for another target."""
        if self.node.type != "parentConstraint":
            return None
        if not _number(self.wiring, self.node, f"{self.name}.tsc"):
            return None
        values = self.three("tis")
        if not all(values):
            raise NotImplementedError(
                f"{self.node.name} with a target under a joint of no scale"
            )
        return scaling(*[abs(1.0 / value) for value in values])

    def above(self, inward: Matrix) -> Matrix:
        """What takes the target's own rotation to the space of the driven
        node, the target's parent matrix times `inward`, the inverse parent
        matrix of that node. An orient constraint scales it by the inverse
        scale of a driven joint that follows no parent scale."""
        found = list(IDENTITY) if self.bare else multiply(self.frame, inward)
        unscaled = self.unscaled()
        if unscaled is not None:
            found = multiply(unscaled, found)
        node = self.node
        if node.type == "orientConstraint" and _number(self.wiring, node, "ssc"):
            found = multiply(found, scaling(*three(self.wiring, node, "is")))
        return found

    def oriented(self) -> bool:
        """Whether the constraint reads the joint orient of its target."""
        return "tjo" in self.node._specs()

    def own_turn(self) -> Matrix:
        """The rotation of the target in its parent, with its joint orient."""
        turn = rotation(self.three("tr"), self.order())
        if self.oriented():
            turn = multiply(turn, rotation(self.three("tjo")))
        return turn

    def turn_into(self, inward: Matrix) -> Matrix:
        """The rotation of the target where the driven node is, `inward` the
        inverse parent matrix of that node. Maya takes the rotation of the
        target's parent matrix times that matrix, which under a sheared
        parent is not the rotations of the two in turn."""
        return multiply(self.own_turn(), opposite_turn(self.above(inward)))

    def quaternion_into(self, inward: Matrix) -> Quaternion:
        """The rotation of `turn_into` as the quaternion Maya blends, made
        of the angles of the target, of its joint orient and of the angles
        Maya gives the matrix above it."""
        found = angles_quaternion(self.three("tr"), self.order())
        if self.oriented():
            joint = angles_quaternion(self.three("tjo"), 0)
            found = quaternion_product(found, joint)
        above = maya_angles(opposite_turn(self.above(inward)), 0)
        return quaternion_product(found, angles_quaternion(above, 0))

    def frame_turn(self) -> Matrix:
        """The scale and rotation of the target in the world, the frame a
        parent constraint keeps its offset in."""
        own = multiply(scaling(*self.three("ts")), self.own_turn())
        unscaled = self.unscaled()
        if unscaled is not None:
            # Maya takes that scale out twice here, measured in Maya 2025
            own = multiply(multiply(own, unscaled), unscaled)
        return turn_part(multiply(own, self.frame))

    def scale(self) -> list[float]:
        """The scale of the target in the world, axis by axis, its own
        times the scale Maya splits its parent matrix into."""
        above = decompose(self.frame)[0]
        return [a * b for a, b in zip(self.three("ts"), above)]


class _Followed(_Target):
    """A transform read as the one target of a constraint, with none made.
    `driven` is the node that would be constrained."""

    def __init__(
        self, wiring: Wiring, node: Node, path: str, driven: Placement
    ) -> None:
        self.weight = 1.0
        self.node = node
        self.placed = Placement(wiring, node)
        self.driven = driven
        self.placed.check_joint()
        driven.check_joint()
        self.frame = above_node(wiring, self.placed, path)
        self._read = {}
        for short, name in _READ.items():
            if name in self.placed.values:
                self._read[short] = list(self.placed.values[name])
        if self.placed.joint:
            # `matchTransform` leaves out the rotate pivot of a joint, which
            # constraints read
            self._read["trp"] = [0.0, 0.0, 0.0]

    def order(self) -> int:
        return self.placed.order

    def oriented(self) -> bool:
        return self.placed.joint

    def above(self, inward: Matrix) -> Matrix:
        found = multiply(self.frame, inward)
        if self.driven.joint:
            # Followed with `segmentScaleCompensate` or not
            joint = self.driven
            shrunk = three(joint.wiring, joint.node, "is")
            if not all(shrunk):
                raise NotImplementedError(f"the rotation of {joint.node.name}")
            found = multiply(found, scaling(*[1.0 / value for value in shrunk]))
        return found


# What a constraint reads of its target, by the attribute of the target
_READ = {
    "tt": "translate",
    "trp": "rotatePivot",
    "trt": "rotatePivotTranslate",
    "tr": "rotate",
    "ts": "scale",
    "tjo": "jointOrient",
}

# What the flags of `matchTransform` set
_MATCHED = {"position": "translate", "rotation": "rotate", "scale": "scale"}


def match_transform(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """Put nodes where the last node is in the world, as a point, an orient
    and a scale constraint would. The flags pick the numbers or the pivots."""
    allowed = ["pivots", "rotatePivot", "scalePivot"]
    only = set()
    for flag, attribute in _MATCHED.items():
        allowed.append(flag)
        for axis in "XYZ":
            allowed.append(flag + axis)
            if flags.get(flag) or flags.get(flag + axis):
                only.add(attribute + axis)
    check_flags("matchTransform", flags, tuple(allowed))
    pivots = []
    for name in ("rotatePivot", "scalePivot"):
        if flags.get(name) or flags.get("pivots"):
            pivots.append(name)
    moving = moved_nodes(wiring, strings(args))
    if len(moving) < 2:
        raise RuntimeError(
            "At least one source and one target object is needed to match "
            f"transforms. Found {len(moving)}."
        )
    target, target_path = moving.pop()
    # The target is read once, though a node moved may take it along
    goals = []
    for node, _ in moving:
        driven = Placement(wiring, node)
        goals.append(_Followed(wiring, target, target_path, driven))
    for (node, path), goal in zip(moving, goals):
        placed = goal.driven
        if only or not pivots:
            values = _matched(goal, inverse(above_node(wiring, placed, path)))
            write(wiring, node, values, only or None)
        if placed.joint:
            continue
        name = wiring.names.name(node, path)
        size = wiring.names.scene.units.size("linear")
        for pivot in pivots:
            _check_pivot(goal.placed)
            there = goal.placed.pivot(pivot, goal.frame)
            asked = {"worldSpace": True, pivot: [value / size for value in there]}
            xform(wiring, (name,), asked)


def _check_pivot(placed: Placement) -> None:
    """Refuse to match the pivots of a joint that has some."""
    for name in _PIVOTS:
        if placed.joint and any(placed.values[name]):
            raise NotImplementedError(
                f"matchTransform to the pivots of the joint {placed.node.name}"
            )


def _matched(goal: _Followed, inward: Matrix) -> dict[str, list[float]]:
    """The values that put the driven node of `goal` where the target is,
    `inward` the inverse of the matrix above that node."""
    values = goal.driven.values
    local = point(goal.position(), inward)
    pivot, shift = values["rotatePivot"], values["rotatePivotTranslate"]
    turn = quaternion_matrix(_unit(list(goal.quaternion_into(inward))))
    if goal.driven.joint:
        pivot = (0.0, 0.0, 0.0)
        turn = multiply(turn, inverse(rotation(values["jointOrient"])))
    order = goal.driven.order
    if goal.order() == order:
        angles = nearest_angles(turn, goal.three("tr"), order)
    else:
        angles = maya_angles(turn, order)
    shrink = decompose(inward)[0]
    return {
        "translate": [a - b - c for a, b, c in zip(local, pivot, shift)],
        "rotate": angles,
        "scale": [a * b for a, b in zip(goal.scale(), shrink)],
    }


def _weighted(wiring: Wiring, node: Node) -> Iterator[_Target]:
    """The targets of a constraint whose weight is above zero."""
    for index in _targets(wiring, node):
        target = _Target(wiring, node, index)
        if target.weight > 0:
            yield target


def _mean(
    targets: list[_Target], positions: list[list[float]], total: float
) -> list[float]:
    """The positions of targets averaged by their weights, `total` their
    sum. Maya multiplies the weighted sum by one over the total."""
    share = 1.0 / total
    found = []
    for axis in range(3):
        added = 0.0
        for target, position in zip(targets, positions):
            added += target.weight * position[axis]
        found.append(added * share)
    return found


def _mean_scale(node: Node, targets: list[_Target], total: float) -> list[float]:
    """The scales of targets averaged by their weights, as powers."""
    logs = [0.0, 0.0, 0.0]
    for target in targets:
        for axis, value in enumerate(target.scale()):
            if value <= 0:
                raise NotImplementedError(
                    f"{node.name} with a target scaled to {value}"
                )
            logs[axis] += target.weight * math.log(value)
    return [math.exp(value / total) for value in logs]


def evaluate(wiring: Wiring, node: Node) -> dict[str, list[float]]:
    """The outputs of a constraint by short name, in centimetres and radians."""
    return wiring.once(node, "constraint", lambda: _evaluate(wiring, node))


def rests(wiring: Wiring, node: Node) -> dict[str, list[float]]:
    """What a constraint gives with no target weighted."""
    if not _number(wiring, node, "erp"):
        # Maya then gives what it computed last
        raise NotImplementedError(f"{node.name} with no target weighted")
    if node.type == "scaleConstraint":
        kept = wiring.held.rest_scales.get(node, [1.0, 1.0, 1.0])
        if kept is None:
            raise NotImplementedError(f"{node.name} with no target weighted")
        return {"cs": kept}
    found = {}
    for given, rest in _RESTS[node.type].items():
        compound = node.attr(rest)
        assert compound.spec is not None  # of the node type
        children = [_child(compound, name) for name in compound.spec.children]
        found[given] = [internal(wiring, child) for child in children]
    return found


def _evaluate(wiring: Wiring, node: Node) -> dict[str, list[float]]:
    if node.type == "pointOnPolyConstraint":
        return _on_mesh(wiring, node)
    if node.type in ("normalConstraint", "tangentConstraint"):
        return _along_shapes(wiring, node)
    targets = list(_weighted(wiring, node))
    if not targets:
        return rests(wiring, node)
    total = sum(target.weight for target in targets)
    # From the world into the space of the driven node's parent
    inward = _matrix(wiring, node, "cpim")
    found: dict[str, list[float]] = {}
    kind = node.type
    if kind == "poleVectorConstraint":
        positions = [target.position() for target in targets]
        world = _mean(targets, positions, total)
        # From the start joint of the handle, in the handle's parent's axes
        start = point(three(wiring, node, "crp"), _matrix(wiring, node, "ps"))
        away = point([a - b for a, b in zip(world, start)], turn_part(inward))
        found["ct"] = [a + b for a, b in zip(away, three(wiring, node, "o"))]
    if kind in ("pointConstraint", "parentConstraint"):
        positions = []
        for target in targets:
            positions.append(target.position())
            if kind == "parentConstraint":
                positions[-1] = _offset_position(target, positions[-1])
        world = _mean(targets, positions, total)
        local = point(world, inward)
        if kind == "pointConstraint":
            local = [a + b for a, b in zip(local, three(wiring, node, "o"))]
        pivot = three(wiring, node, "crp")
        moved = three(wiring, node, "crt")
        found["ct"] = [local[axis] - pivot[axis] - moved[axis] for axis in range(3)]
    if kind in ("orientConstraint", "parentConstraint"):
        found["cr"] = _rotation(wiring, node, targets, inward)
    if kind == "aimConstraint":
        found["cr"] = aim_angles(wiring, node, targets, inward)
    if kind == "scaleConstraint":
        offset = three(wiring, node, "o")
        if len(_targets(wiring, node)) > 1 and offset != [1.0, 1.0, 1.0]:
            # Maya then keeps an offset per target that the node does not show
            raise NotImplementedError(f"{node.name} with an offset and several targets")
        mean = targets[0].scale()
        if len(targets) > 1:
            mean = _mean_scale(node, targets, total)
        # The scale of the inverse parent matrix, left out for a joint
        # that follows no parent scale
        shrink = [1.0, 1.0, 1.0]
        if not ("tsc" in node._specs() and _number(wiring, node, "tsc")):
            shrink = decompose(inward)[0]
        found["cs"] = []
        for axis in range(3):
            value = offset[axis] * mean[axis]
            if abs(shrink[axis]) > 1e-10:
                value *= shrink[axis]
            found["cs"].append(value)
    return found


def _along_shapes(wiring: Wiring, node: Node) -> dict[str, list[float]]:
    """What a constraint to the normals of meshes or the tangents of curves
    gives, its aim vector turned to them."""
    inward = _matrix(wiring, node, "cpim")
    place = point(_driven_point(wiring, node), inverse(inward))
    way = toward_shapes(wiring, node, place)
    if way is None:
        return rests(wiring, node)
    toward = _unit(as_normal(way, inward))
    return {"cr": _facing(wiring, node, toward, place, inward)}


def _on_mesh(wiring: Wiring, node: Node) -> dict[str, list[float]]:
    """What a constraint to the UVs of meshes gives, the place, the normal
    and the way U grows on each by its weight. Nothing where a mesh has no
    such UVs."""
    found = spots(wiring, node)
    if found is None:
        return {"ct": [0.0, 0.0, 0.0], "cr": [0.0, 0.0, 0.0]}
    if not found:
        return rests(wiring, node)
    inward = _matrix(wiring, node, "cpim")
    total = sum(spot.weight for spot in found)
    axes = turn_part(inward)
    place, up, side = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    for spot in found:
        place = [a + b * spot.weight for a, b in zip(place, spot.point)]
        up = [a + b * spot.weight for a, b in zip(up, spot.up)]
        side = [a + b * spot.weight for a, b in zip(side, spot.side)]
    # Into the parent y goes as a normal and z as a direction, still square
    front = unit(point(unit(cross(side, up)), axes))
    up = unit(as_normal(unit(up), axes))
    turn = [*cross(up, front), 0.0, *up, 0.0, *front, 0.0, 0.0, 0.0, 0.0, 1.0]
    local = point([value / total for value in place], inward)
    moved = []
    for axis, offset in enumerate(three(wiring, node, "ot")):
        pivot = three(wiring, node, "crp")[axis] + three(wiring, node, "crt")[axis]
        moved.append(local[axis] - pivot + offset)
    order = int(_number(wiring, node, "cro"))
    angles = maya_angles(turn, order)
    offsets = three(wiring, node, "or")
    if any(offsets):
        angles = _composed(offsets, angles, order)
    return {"ct": moved, "cr": angles}


def _rotation(
    wiring: Wiring, node: Node, targets: list[_Target], inward: Matrix
) -> list[float]:
    """The rotation an orient or a parent constraint gives, `inward` the
    inverse parent matrix of the driven node."""
    parent = node.type == "parentConstraint"
    order = int(_number(wiring, node, "cro"))
    turns = []
    for target in targets:
        quaternion = target.quaternion_into(inward)
        if parent:
            # An offset turns in the rotate order of the driven node
            before = angles_quaternion(target.three("tor"), order)
            quaternion = quaternion_product(before, quaternion)
        turns.append((target.weight, quaternion))
    local = without_orient(wiring, node, _blend(wiring, node, turns))
    if parent and "udt" in node._specs() and _number(wiring, node, "udt"):
        raise NotImplementedError(f"{node.name} with a decomposition target")
    # One target in the rotate order of the driven node gives the angles
    # nearest its own, so a target turned 400 degrees gives 400
    single = len(targets) == 1 and targets[0].order() == order
    if single and (parent or _drives_rotation(wiring, node)):
        angles = nearest_angles(local, targets[0].three("tr"), order)
    else:
        angles = maya_angles(local, order)
    if not parent:
        offset = three(wiring, node, "o")
        if _number(wiring, node, "uooc"):
            angles = [a + b for a, b in zip(angles, offset)]
        elif any(offset):
            angles = _composed(offset, angles, order)
    return angles


def _drives_rotation(wiring: Wiring, node: Node) -> bool:
    """Whether the rotation an orient constraint gives is connected, whole
    or its three angles."""
    driving = set()
    for _, source, _ in wiring.entries(node):
        if source.node is node:
            driving.add(source.attribute)
    return "cr" in driving or {"crx", "cry", "crz"} <= driving


def _offset_position(target: _Target, position: list[float]) -> list[float]:
    """Where the driven node goes for one target of a parent constraint, its
    offset turned and scaled with the target."""
    offset = target.three("tot")
    if not any(offset):
        return position
    moved = point(offset, target.frame_turn())
    return [a + b for a, b in zip(position, moved)]


def orientation(wiring: Wiring, node: Node, inward: Matrix) -> Matrix:
    """The rotation the targets of an orient constraint give where the
    driven node is, its offset left out. `inward` is the inverse parent
    matrix of the driven node."""
    targets = list(_weighted(wiring, node))
    if not targets:
        raise NotImplementedError(f"{node.name} with no target weighted")
    turns = [(target.weight, target.quaternion_into(inward)) for target in targets]
    return _blend(wiring, node, turns)


def without_orient(wiring: Wiring, node: Node, turn: Matrix) -> Matrix:
    """The rotation a constraint gives the rotate of a driven joint for the
    rotation `turn` of its targets, the joint orient taken out."""
    if "cjo" not in node._specs():
        return turn
    return multiply(turn, inverse(rotation(three(wiring, node, "cjo"))))


def _unit(vector: list[float]) -> list[float]:
    """A vector made one long, unless it is about that long or nothing."""
    square = sum(v * v for v in vector)
    if square <= 1e-20 or abs(square - 1.0) <= 2e-10:
        return vector
    length = math.sqrt(square)
    return [v / length for v in vector]


def _dominant(vector: list[float]) -> int:
    sizes = [abs(v) for v in vector]
    return sizes.index(max(sizes))


def _arc(start: list[float], end: list[float]) -> tuple[float, float, float, float]:
    """The quaternion of the shortest turn from one direction to another."""
    product = math.sqrt(sum(v * v for v in start)) * math.sqrt(sum(v * v for v in end))
    if product <= 9.999999747378752e-06:
        return (0.0, 0.0, 0.0, 1.0)
    cosine = sum(a * b for a, b in zip(start, end)) / product
    angle = math.acos(max(-1.0, min(1.0, cosine)))
    axis = cross(start, end)
    if cosine < 0 and math.sqrt(sum(v * v for v in axis)) < 9.999999747378752e-06:
        # Opposite directions turn about an axis square to the start
        big = _dominant(start)
        next_axis = (big + 1) % 3
        axis = [0.0, 0.0, 0.0]
        axis[big] = -start[next_axis]
        axis[next_axis] = start[big]
    length = math.sqrt(sum(v * v for v in axis))
    if not length:
        return (0.0, 0.0, 0.0, 1.0)
    half = math.sin(angle / 2) / length
    return (axis[0] * half, axis[1] * half, axis[2] * half, math.cos(angle / 2))


def _quaternion_turn(quaternion: tuple[float, float, float, float]) -> Matrix:
    """The rotation of a quaternion of any length."""
    x, y, z, w = quaternion
    scale = 2.0 / (w * w + x * x + y * y + z * z)
    return [
        1 - (y * y + z * z) * scale, (x * y + w * z) * scale, (x * z - w * y) * scale, 0.0,
        (x * y - w * z) * scale, 1 - (x * x + z * z) * scale, (y * z + w * x) * scale, 0.0,
        (x * z + w * y) * scale, (y * z - w * x) * scale, 1 - (x * x + y * y) * scale, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]  # fmt: skip


def _world_up(wiring: Wiring, node: Node, place: list[float]) -> list[float] | None:
    """The direction the second axis turns to, in the world, by
    `worldUpType`, None for none."""
    kind = int(_number(wiring, node, "wut"))
    if kind == 4:
        return None
    if kind == 0:
        up = [0.0, 1.0, 0.0]
    elif kind == 1:
        frame = _matrix(wiring, node, "wum")
        up = [a - b for a, b in zip(frame[12:15], place)]
    elif kind == 2:
        frame = turn_part(_matrix(wiring, node, "wum"))
        up = point(three(wiring, node, "wu"), frame)
    elif kind == 3:
        up = three(wiring, node, "wu")
    else:
        raise NotImplementedError(f"{node.name} with world up type {kind}")
    return _unit(up)


def aim_angles(
    wiring: Wiring, node: Node, targets: list[_Target], inward: Matrix
) -> list[float]:
    """The angles an aim constraint gives, its aim vector turned to the
    targets, then about them so its up vector leans to the world up.
    `inward` is its parent inverse matrix."""
    total = sum(target.weight for target in targets)
    positions = [target.position() for target in targets]
    world = _mean(targets, positions, total)
    sums = _driven_point(wiring, node)
    local = point(world, inward)
    toward = [a - b for a, b in zip(local, sums)]
    if _number(wiring, node, "ssc"):
        toward = [a * b for a, b in zip(toward, three(wiring, node, "is"))]
    place = point(sums, inverse(inward))
    return _facing(wiring, node, _unit(toward), place, inward)


def _driven_point(wiring: Wiring, node: Node) -> list[float]:
    """The rotate pivot of the node a constraint turns, in its parent."""
    parts = [three(wiring, node, name) for name in ("ct", "crp", "crt")]
    return [a + b + c for a, b, c in zip(*parts)]


def _facing(
    wiring: Wiring, node: Node, toward: list[float], place: list[float], inward: Matrix
) -> list[float]:
    """The angles that turn the aim vector of a constraint to a direction of
    the parent's space, then its up vector to the world up. `place` is where
    the driven node is in the world."""
    aim = _unit(three(wiring, node, "a"))
    up = _unit(three(wiring, node, "u"))
    world_up = _world_up(wiring, node, place)
    whole = _quaternion_turn(_arc(aim, toward))
    if world_up is not None:
        # With no world up the aim vector takes the shortest turn, and
        # nothing turns the node about it
        leaning = as_normal(world_up, inward)
        turned_up = point(up, whole)
        target_up = cross(cross(toward, leaning), toward)
        own_up = cross(cross(toward, turned_up), toward)
        twist = _arc(own_up, target_up)
        if abs(twist[3]) <= 9.999999747378752e-06:
            # A half turn about the direction of the targets
            twist = (toward[0], toward[1], toward[2], twist[3])
        whole = multiply(whole, _quaternion_turn(twist))
    whole = without_orient(wiring, node, whole)
    order = int(_number(wiring, node, "cro"))
    angles = maya_angles(whole, order)
    if "o" not in node._specs():
        return angles
    offset = three(wiring, node, "o")
    if any(offset):
        if _number(wiring, node, "uooc"):
            return [a + b for a, b in zip(angles, offset)]
        return _composed(offset, angles, order)
    return angles
