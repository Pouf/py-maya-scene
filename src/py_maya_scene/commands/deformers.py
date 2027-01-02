"""What deformers do to the points they take, as Maya computes them.

Measured in Maya 2022 and 2025. Points and matrices are in centimetres.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Callable, Dict, List, NamedTuple

from ..attribute_paths import parse_path
from ..binary.scene_chunks import angles_quaternion, float32_or_infinity
from .attributes import resolved, value_of
from .component_names import numbers_in
from .connections import instanced
from .delta_mush import Mush, Settings
from .nodes import has_attribute
from .transforms import (
    IDENTITY,
    Placement,
    Quaternion,
    decompose,
    distance,
    euler,
    inverse,
    multiply,
    parent_matrix,
    part_of_turn,
    plug_matrix,
    point,
    product,
    quaternion_matrix,
    scaling,
    shearing,
    toward,
    translation,
)

if TYPE_CHECKING:
    from ..binary import geometry as geo
    from ..models.node import Node
    from .connections import Wiring
    from .transforms import Matrix

Points = List[List[float]]
Moves = Dict[int, List[float]]
# Gives the points of a shape in its own space
Take = Callable[["Node"], Points]
Weights = Dict[int, float]


def matrix_into(wiring: Wiring, node: Node, name: str) -> Matrix:
    """The matrix a deformer reads in one of its plugs."""
    attribute = node.attr(name)
    found = wiring.into(attribute)
    if found is None:
        value = attribute.value
        return list(IDENTITY) if value is None else [float(v) for v in value]
    source = found[1]
    if source.node.is_dag:
        return plug_matrix(wiring, source.node.attr(instanced(source)))
    value = resolved(wiring, attribute)
    if not isinstance(value, (list, tuple)):
        raise NotImplementedError(f"{attribute}, driven by a {source.node.type}")
    return [float(number) for number in value]


def _refuse(wiring: Wiring, node: Node, wanted: dict[str, Any]) -> None:
    """Refuse a deformer whose attributes are not at these values."""
    for name, value in wanted.items():
        if has_attribute(node, name) and value_of(wiring, node, name) != value:
            raise NotImplementedError(f"{node.name} with another {name}")


def _check_shown(wiring: Wiring, node: Node, name: str) -> None:
    """Refuse a blend shape whose targets are turned off by a visibility,
    which files leave out when it is on."""
    plug = node.attr(name)
    try:
        shown = wiring.into(plug) is None and bool(plug.value)
    except (KeyError, NotImplementedError):
        shown = True
    if not shown:
        raise NotImplementedError(f"{node.name} with hidden targets")


def _refuse_driven(wiring: Wiring, node: Node, names: tuple[str, ...]) -> None:
    """Refuse a deformer with something connected into these multis."""
    for _, _, destination in wiring.entries(node):
        if destination.node is node:
            head = parse_path(destination.attribute)[0][0]
            if head in names:
                raise NotImplementedError(f"{node.name} with {head} connected")


def _elements(wiring: Wiring, node: Node, name: str) -> list[int]:
    """The elements of a multi the file stores or a connection reaches."""
    attribute = node.attr(name)
    found = set(attribute._element_indices())
    path = attribute._path
    depth = len(path)
    for _, _, destination in wiring.entries(node):
        if destination.node is not node:
            continue
        reached = parse_path(destination.attribute)
        if len(reached) < depth or reached[: depth - 1] != path[: depth - 1]:
            continue
        head, index = reached[depth - 1]
        if head == path[-1][0] and index is not None:
            found.add(index[0])
    return sorted(found)


def _numbers(node: Node, name: str) -> Weights:
    """The numbers a multi stores, by index."""
    found = {}
    for index, value in node.attr(name)._element_values().items():
        found[index] = float(value)
    return found


def _place(wiring: Wiring, shape: Node) -> Matrix:
    """The world matrix of what holds a shape."""
    return parent_matrix(wiring, shape.paths[0])


def deform(
    wiring: Wiring,
    node: Node,
    index: int,
    points: Points,
    inside: set[int] | None,
    shape: Node,
    sizes: tuple[int, ...],
    take: Take,
    mesh: geo.Mesh | None,
) -> Points:
    """The points a deformer gives in its output `index`. `inside` tells the
    points it moves, None for all, `shape` is the one `points` started from,
    `sizes` how many they are along each side, `mesh` what joins them when
    they are those of a mesh."""
    state = value_of(wiring, node, "nodeState")
    if state == 1:
        return points
    if state:
        raise NotImplementedError(f"{node.name} with another nodeState")
    _refuse_driven(wiring, node, ("wf", "ewl"))
    if "ewl" in node._specs() and node.attr("ewl")._element_indices():
        raise NotImplementedError(f"{node.name} with weights of its envelope")
    envelope = float(value_of(wiring, node, "envelope"))
    if not envelope:
        return points
    if node.type == "blendShape":
        order = value_of(wiring, node, "deformationOrder")
        if order not in (0, 1):
            raise NotImplementedError(f"{node.name} with another deformationOrder")
        rest = Rest(shape, points, sizes, take)
        return _blended(wiring, node, index, points, inside, rest, envelope)
    if node.type == "cluster":
        return _clustered(wiring, node, index, points, inside, envelope)
    if node.type == "ffd":
        return _latticed(wiring, node, index, points, inside, shape, take, envelope)
    if node.type == "tweak":
        moved = _tweaked(wiring, node, index, points)
    elif node.type == "deltaMush":
        if mesh is None or inside is not None:
            raise NotImplementedError(f"{node.name} on part of a shape")
        moved = _mushed(wiring, node, index, points, mesh, take)
    elif node.type == "skinCluster":
        moved = _skinned(wiring, node, points)
    elif _at_rest(wiring, node, index, points, take):
        return points
    else:
        raise NotImplementedError(f"the points {node.type} {node.name} gives")
    result = []
    for number, (start, end) in enumerate(zip(points, moved)):
        held = inside is not None and number not in inside
        result.append(start if held else toward(start, end, envelope))
    return result


# The values that make a non linear deformer move nothing, by handle shape
_STILL = {
    "deformBend": {"cur": 0},
    "deformFlare": {"sfx": 1, "sfz": 1, "efx": 1, "efz": 1, "crv": 0},
    "deformSine": {"amp": 0},
    "deformSquash": {"fac": 0},
    "deformTwist": {"sa": 0, "ea": 0},
    "deformWave": {"amp": 0},
}


def _at_rest(
    wiring: Wiring, node: Node, index: int, points: Points, take: Take
) -> bool:
    """Whether a deformer only Maya computes moves nothing, its handle, its
    values or its curves still those it was made with."""
    if node.type == "softMod":
        moves = ("matrix", "bindPreMatrix")
        return all(matrix_into(wiring, node, name) == IDENTITY for name in moves)
    if node.type == "nonLinear":
        handle = wiring.driver(node, "dd")
        still = _STILL.get(handle.node.type) if handle is not None else None
        if still is None:
            return False
        return all(value_of(wiring, node, name) == v for name, v in still.items())
    if node.type == "wire":
        for number in _elements(wiring, node, "dw"):
            if value_of(wiring, node, f"scale[{number}]") != 1:
                return False
            places = []
            for name in ("bw", "dw"):
                curve = wiring.driver(node, f"{name}[{number}]")
                if curve is None:
                    return False
                matrix = _place(wiring, curve.node)
                places.append([point(place, matrix) for place in take(curve.node)])
            if not _same(*places):
                return False
        return True
    if node.type == "tension":
        original = wiring.driver(node, f"orggeom[{index}]")
        return original is not None and _same(points, take(original.node))
    return False


def _same(points: Points, others: Points) -> bool:
    """Whether points are at the same places but for rounding."""
    if len(points) != len(others):
        return False
    for start, end in zip(points, others):
        if distance(start, end) > 1e-9:
            return False
    return True


def _tweaked(wiring: Wiring, node: Node, index: int, points: Points) -> Points:
    """The points with the moves a `tweak` node holds."""
    _refuse(wiring, node, {"relativeTweak": True})
    linear = node.scene.units.size("linear")
    moved = [list(place) for place in points]
    for name in (f"pl[{index}].cp", f"vl[{index}].vt"):
        for number, value in node.attr(name)._element_values().items():
            move = value[0] if isinstance(value, list) else value
            if number < len(moved):
                for axis in range(3):
                    moved[number][axis] += move[axis] * linear
    return moved


def _mushed(
    wiring: Wiring, node: Node, index: int, points: Points, mesh: geo.Mesh, take: Take
) -> Points:
    """The points a `deltaMush` smooths, by their weights."""
    _refuse(wiring, node, {"smoothingAlgorithm": 0})
    scale = value_of(wiring, node, "scale")
    if len(set(scale)) > 1:
        raise NotImplementedError(f"{node.name} with an uneven scale")
    settings = Settings(
        int(value_of(wiring, node, "smoothingIterations")),
        float(value_of(wiring, node, "smoothingStep")),
        bool(value_of(wiring, node, "pinBorderVertices")),
        float(value_of(wiring, node, "displacement")) * scale[0],
        float(value_of(wiring, node, "distanceWeight")),
        float(value_of(wiring, node, "inwardConstraint")),
        float(value_of(wiring, node, "outwardConstraint")),
    )
    rest = points
    original = wiring.into(node.attr(f"orggeom[{index}]"))
    if original is not None:
        source = original[1]
        if source.node.type != "mesh" or source.attribute != "o":
            raise NotImplementedError(f"{node.name} with the rest shape {source}")
        rest = take(source.node)
    if len(rest) != len(points):
        raise NotImplementedError(f"{node.name} with a rest shape of other points")
    mush = Mush(rest, mesh, settings)
    weights = _numbers(node, f"wl[{index}].w")
    result = []
    for number, (start, end) in enumerate(zip(points, mush.apply(points))):
        result.append(toward(start, end, weights.get(number, 1.0)))
    return result


# Skin clusters


def _skinned(wiring: Wiring, node: Node, points: Points) -> Points:
    """The points moved by the influences of a skin cluster."""
    _refuse(wiring, node, {"useComponents": False, "relativeSpaceMode": 0})
    method = int(value_of(wiring, node, "skinningMethod"))
    if method:
        _refuse(wiring, node, {"dqsScale": (1.0, 1.0, 1.0)})
    spread = int(value_of(wiring, node, "normalizeWeights")) == 2
    lists = node.attr("wl")._sparse_elements()
    if lists is None:
        lists = {}
        for number in node.attr("wl")._element_indices():
            lists[number] = _numbers(node, f"wl[{number}].w")
    place = matrix_into(wiring, node, "geomMatrix")
    back = inverse(place)
    joints: dict[int, _Influence] = {}
    reached = _elements(wiring, node, "ma")
    mixed = _numbers(node, "blendWeights") if method == 2 else {}
    result = []
    for number, start in enumerate(points):
        weights = {}
        for influence, weight in lists.get(number, {}).items():
            if weight and influence in reached:
                weights[influence] = weight
        total = sum(weights.values())
        if not total:
            if method:
                raise NotImplementedError(f"{node.name} with a point of no weight")
            result.append(start)
            continue
        if spread:
            weights = {i: weight / total for i, weight in weights.items()}
        for influence in weights:
            if influence not in joints:
                joints[influence] = _Influence(wiring, node, influence)
        here = point(start, place)
        if method == 0:
            moved = _linear(here, weights, joints)
        elif method == 1:
            moved = _dual(here, weights, joints)
        else:
            moved = _linear(here, weights, joints)
            part = mixed.get(number, 0.0)
            if part:
                moved = toward(moved, _dual(here, weights, joints), part)
        result.append(point(moved, back))
    return result


class _Influence:
    """What one influence of a skin cluster does to a point it holds whole,
    also as a scale, then a rotation and a move as a dual quaternion."""

    def __init__(self, wiring: Wiring, node: Node, index: int) -> None:
        self.bind = matrix_into(wiring, node, f"pm[{index}]")
        self.place = matrix_into(wiring, node, f"ma[{index}]")
        self.matrix = multiply(self.bind, self.place)
        # Whether the influence scales about itself, not about the origin
        self.own = bool(value_of(wiring, node, "dqsSupportNonRigid"))
        self._split: tuple[Matrix, Quaternion, Quaternion] | None = None

    def split(self) -> tuple[Matrix, Quaternion, Quaternion]:
        if self._split is None:
            moved = self.matrix
            if self.own:
                size = multiply(self.place, inverse(_rigid(self.place)))
                moved = multiply(self.bind, _rigid(self.place))
            x, y, z, w = angles_quaternion(euler(decompose(moved)[2], 0), 0)
            a, b, c = moved[12:15]
            dual = (
                0.5 * (a * w + b * z - c * y),
                0.5 * (-a * z + b * w + c * x),
                0.5 * (a * y - b * x + c * w),
                0.5 * (-a * x - b * y - c * z),
            )
            if self.own:
                size = product(self.bind, size, inverse(self.bind))
            else:
                size = multiply(moved, inverse(_rigid(moved)))
            self._split = size, (x, y, z, w), dual
        return self._split


def _rigid(matrix: Matrix) -> Matrix:
    """The rotation and the translation of a matrix."""
    return multiply(decompose(matrix)[2], translation(*matrix[12:15]))


def _linear(
    here: list[float], weights: Weights, joints: dict[int, _Influence]
) -> list[float]:
    x = y = z = 0.0
    for influence, weight in weights.items():
        a, b, c = point(here, joints[influence].matrix)
        x += weight * a
        y += weight * b
        z += weight * c
    return [x, y, z]


def _dual(
    here: list[float], weights: Weights, joints: dict[int, _Influence]
) -> list[float]:
    """A point moved by the sum of dual quaternions, scaled before."""
    turn, shift = [0.0] * 4, [0.0] * 4
    sized = [0.0, 0.0, 0.0]
    for influence in sorted(weights):
        weight = weights[influence]
        size, real, dual = joints[influence].split()
        for axis, value in enumerate(point(here, size)):
            sized[axis] += weight * value
        # Each on the side of the sum of those before it
        if sum(a * b for a, b in zip(turn, real)) < 0:
            weight = -weight
        for axis in range(4):
            turn[axis] += weight * real[axis]
            shift[axis] += weight * dual[axis]
    length = math.sqrt(sum(value * value for value in turn))
    x, y, z, w = [value / length for value in turn]
    a, b, c, d = [value / length for value in shift]
    move = (
        2 * (-d * x + a * w - b * z + c * y),
        2 * (-d * y + a * z + b * w - c * x),
        2 * (-d * z - a * y + b * x + c * w),
    )
    turned = point(sized, quaternion_matrix((x, y, z, w)))
    return [value + part for value, part in zip(turned, move)]


# Blend shapes


class Rest(NamedTuple):
    """The shape a deformed geometry starts from, the points targets are
    compared with, how many there are along each side, and what gives the
    points of a shape."""

    shape: Node
    points: Points
    sizes: tuple[int, ...]
    take: Take


def _blended(
    wiring: Wiring,
    node: Node,
    index: int,
    points: Points,
    inside: set[int] | None,
    rest: Rest,
    envelope: float,
) -> Points:
    """The points with the moves of the targets added."""
    result = [list(place) for place in points]
    shares = _base_weights(node, index)
    if "wl" in node._specs():
        for number, weight in _numbers(node, f"wl[{index}].w").items():
            shares[number] = shares.get(number, 1.0) * weight
    for target in _elements(wiring, node, f"it[{index}].itg"):
        weight = float(value_of(wiring, node, f"w[{target}]"))
        group = f"it[{index}].itg[{target}]"
        if not weight:
            continue
        if points == rest.points and value_of(wiring, node, f"{group}.pdm") == 1:
            # The tangents of a shape nothing deforms before are those at rest
            _check_live(wiring, node, group)
        elif value_of(wiring, node, f"{group}.pdm"):
            raise NotImplementedError(f"{node.name} with targets after deformers")
        _check_target(wiring, node, target, group)
        shapes = {}
        for item in _elements(wiring, node, f"{group}.iti"):
            moves = target_moves(wiring, node, f"{group}.iti[{item}]", rest)
            if item == 5000:
                raise NotImplementedError(f"{node.name} with a target shape at 0")
            shapes[(item - 5000) / 1000] = moves
        painted = _numbers(node, f"{group}.tw")
        for number, move in _between(shapes, weight).items():
            if number >= len(result) or (inside is not None and number not in inside):
                continue
            share = envelope * shares.get(number, 1.0) * painted.get(number, 1.0)
            for axis in range(3):
                result[number][axis] += share * move[axis]
    return result


def _base_weights(node: Node, index: int) -> Weights:
    """The weights every target of a blend shape goes by. Maya 2025 reads
    them and leaves them out."""
    found = {}
    for number, weight in _numbers(node, f"it[{index}].bw").items():
        if weight != 1:
            found[number] = weight
    version = node.scene.version[:4]
    if found and version not in ("2022", "2025"):
        raise NotImplementedError(f"{node.name} with base weights, in Maya {version}")
    return found if version == "2022" else {}


def _check_live(wiring: Wiring, node: Node, group: str) -> None:
    """Refuse a target stored by the tangents of the shape."""
    for item in _elements(wiring, node, f"{group}.iti"):
        if wiring.into(node.attr(f"{group}.iti[{item}].igt")) is None:
            raise NotImplementedError(f"{node.name} with stored tangent targets")


def _check_target(wiring: Wiring, node: Node, target: int, group: str) -> None:
    """Refuse a target with settings that change what its weight does."""
    if _elements(wiring, node, f"{group}.nw"):
        raise NotImplementedError(f"{node.name} with normalized targets")
    for item in _elements(wiring, node, f"ibig[{target}].ibi"):
        info = f"ibig[{target}].ibi[{item}]"
        if not value_of(wiring, node, f"{info}.ibvs"):
            raise NotImplementedError(f"{node.name} with hidden targets")
        if value_of(wiring, node, f"{info}.ibtt"):
            taken = node.attr(f"{group}.iti[{item}].igt")
            if wiring.into(taken) is None:
                raise NotImplementedError(f"{node.name} with stored relative targets")
    if "tgdt" in node._specs():
        for folder in _elements(wiring, node, "tgdt"):
            if value_of(wiring, node, f"tgdt[{folder}].directoryWeight") != 1:
                raise NotImplementedError(f"{node.name} with weights of its groups")
            for shown in ("directoryVisibility", "directoryParentVisibility"):
                _check_shown(wiring, node, f"tgdt[{folder}].{shown}")
        _check_shown(wiring, node, f"targetParentVisibility[{target}]")


def target_moves(wiring: Wiring, node: Node, plug: str, rest: Rest) -> Moves:
    """How far a target is from the shape it was made of, by point."""
    origin = int(value_of(wiring, node, "origin"))
    if origin not in (0, 1):
        raise NotImplementedError(f"{node.name} with another origin")
    found = wiring.into(node.attr(f"{plug}.igt"))
    if found is None:
        texts = node.attr(f"{plug}.ict").value or []
        values = node.attr(f"{plug}.ipt").value or []
        stored = {}
        for number, value in zip(numbers_in(texts, rest.sizes), values):
            stored[number] = list(value)[:3]
        return stored
    target = found[1].node
    if not target._is_shape:
        raise NotImplementedError(f"{node.name} with {target.name} for a target")
    there = rest.take(target)
    if origin == 0:
        across = multiply(_place(wiring, target), inverse(_place(wiring, rest.shape)))
        there = [point(place, across) for place in there]
    moves = {}
    for number, (start, end) in enumerate(zip(rest.points, there)):
        if start != end:
            moves[number] = [b - a for a, b in zip(start, end)]
    return moves


def _between(shapes: dict[float, Moves], weight: float) -> Moves:
    """The moves of a target at `weight`, between its shapes on both sides,
    no move at 0. Past the last shape they go on as before it."""
    if not shapes:
        return {}
    stops = sorted([(0.0, {})] + list(shapes.items()), key=lambda stop: stop[0])
    last = len(stops) - 1
    after = 1
    while after < last and stops[after][0] < weight:
        after += 1
    (low, before), (high, beyond) = stops[after - 1], stops[after]
    part = (weight - low) / (high - low)
    nothing = [0.0, 0.0, 0.0]
    found = {}
    for number in sorted(set(before) | set(beyond)):
        start, end = before.get(number, nothing), beyond.get(number, nothing)
        found[number] = toward(start, end, part)
    return found


# Clusters


def _clustered(
    wiring: Wiring,
    node: Node,
    index: int,
    points: Points,
    inside: set[int] | None,
    envelope: float,
) -> Points:
    """The points moved by a cluster handle, which each takes in part, its
    scale, its rotation and its move apart."""
    place = matrix_into(wiring, node, f"gm[{index}]")
    back = inverse(place)
    painted = _numbers(node, f"wl[{index}].w")
    before = multiply(place, matrix_into(wiring, node, "bindPreMatrix"))
    relative = bool(value_of(wiring, node, "relative"))
    handle = _handle(wiring, node)
    if handle is None:
        # Nothing tells the parts of the matrix
        whole = matrix_into(wiring, node, "matrix")
        handle_parts, after = None, back
    else:
        handle_parts = _HandleParts(wiring, handle)
        above = IDENTITY
        if not relative:
            above = plug_matrix(wiring, handle.attr("parentMatrix[0]"))
        whole = multiply(handle_parts.at(1.0), above)
        after = multiply(above, back)
    if relative and handle is None:
        raise NotImplementedError(f"{node.name}, relative to no handle")
    full = [float32_or_infinity(number) for number in product(before, whole, back)]
    way = int(value_of(wiring, node, "angleInterpolation"))
    result = []
    for number, start in enumerate(points):
        part = envelope * painted.get(number, 1.0)
        if (inside is not None and number not in inside) or (
            not part and handle_parts is None
        ):
            result.append(start)
        elif part == 1:
            result.append(_point_single(start, full))
        elif handle_parts is None:
            raise NotImplementedError(f"{node.name}, with weights and no handle")
        else:
            matrix = product(before, handle_parts.at(part, way), after)
            rounded = [float32_or_infinity(number) for number in matrix]
            result.append(_point_single(start, rounded))
    return result


def _single(place: list[float]) -> list[float]:
    """A point in 32 bit floats."""
    return [float32_or_infinity(number) for number in place]


def _point_single(place: list[float], matrix: Matrix) -> list[float]:
    """A point moved by a matrix of 32 bit floats, each step in them."""
    rounded = float32_or_infinity
    parts = _single(place)
    moved = []
    for axis in range(3):
        total = 0.0
        for row, part in enumerate(parts):
            total = rounded(total + rounded(part * matrix[row * 4 + axis]))
        moved.append(rounded(total + matrix[12 + axis]))
    return moved


def _handle(wiring: Wiring, node: Node) -> Node | None:
    """The transform of the handle that moves a cluster."""
    source = wiring.driver(node, "x")
    if source is None:
        return None
    if source.node.type != "clusterHandle" or source.node.parent is None:
        raise NotImplementedError(f"{node.name}, moved by {source.node.name}")
    return source.node.parent


class _HandleParts:
    """The transform of a cluster handle, which a point takes in part."""

    def __init__(self, wiring: Wiring, handle: Node) -> None:
        placed = Placement(wiring, handle)
        if placed.joint:
            raise NotImplementedError(f"{handle.name}, a joint that moves a cluster")
        self.placed = placed
        self.axis = angles_quaternion(placed.values["rotateAxis"], 0)
        self.turn = angles_quaternion(placed.values["rotate"], placed.order)

    def at(self, part: float, way: int = 3) -> Matrix:
        if part == 1:
            return self.placed.matrix()
        values = self.placed.values
        # Maya takes the moves of the pivots by the square of the part
        turned, sized = [], []
        for turn, size in zip(
            values["rotatePivotTranslate"], values["scalePivotTranslate"]
        ):
            turned.append(part * part * turn)
            sized.append(part * part * size)
        x, y, z = values["scalePivot"]
        a, b, c = values["rotatePivot"]
        return product(
            translation(-x, -y, -z),
            scaling(*[1 + part * (value - 1) for value in values["scale"]]),
            shearing(*[part * value for value in values["shear"]]),
            translation(x - a, y - b, z - c),
            translation(*sized),
            quaternion_matrix(part_of_turn(self.axis, part, way)),
            quaternion_matrix(part_of_turn(self.turn, part, way)),
            translation(a, b, c),
            translation(*turned),
            translation(*[part * value for value in values["translate"]]),
        )


# Lattices


def _latticed(
    wiring: Wiring,
    node: Node,
    index: int,
    points: Points,
    inside: set[int] | None,
    shape: Node,
    take: Take,
    envelope: float,
) -> Points:
    """The points moved by a lattice, by where its base holds them."""
    _refuse(wiring, node, {"usePartialResolution": 0, "freezeGeometry": False})
    source = wiring.driver(node, "dlp")
    if source is None or source.node.type != "lattice":
        raise NotImplementedError(f"the lattice of {node.name}")
    lattice = source.node
    counts = [int(value_of(wiring, lattice, f"{side}Divisions")) for side in "stu"]
    reach = list(counts)
    if value_of(wiring, node, "local"):
        for axis, side in enumerate("STU"):
            influence = int(value_of(wiring, node, f"localInfluence{side}"))
            reach[axis] = min(influence, counts[axis])
    outside = int(value_of(wiring, node, "outsideLattice"))
    falloff = float(value_of(wiring, node, "outsideFalloffDist"))
    corners = take(lattice)
    place = _place(wiring, shape)
    base = matrix_into(wiring, node, "baseLatticeMatrix")
    # The sides a lattice around flat points has nearly no thickness on
    thin = []
    for axis in range(3):
        if all(abs(value) < 1e-6 for value in base[4 * axis : 4 * axis + 3]):
            thin.append(axis)
    into = multiply(place, inverse(base))
    back = multiply(matrix_into(wiring, node, "deformedLatticeMatrix"), inverse(place))
    painted = _numbers(node, f"wl[{index}].w")
    result = []
    for number, start in enumerate(points):
        if inside is not None and number not in inside:
            result.append(start)
            continue
        share = envelope * painted.get(number, 1.0)
        start = _single(start)
        where = [value + 0.5 for value in point(start, into)]
        for axis in thin:
            away = abs(where[axis] - 0.5)
            if 0.001 < away < 1000 or (away >= 1000 and outside):
                # A rounding away, which Maya makes its own
                raise NotImplementedError(f"the points {node.name} moves, flat")
        for value in where:
            beyond = max(-value, value - 1)
            if beyond <= 1e-6 or outside == 1:
                continue
            if outside == 0:
                share = 0.0
            elif falloff:
                # Maya moves every point with a falloff of 0
                share *= max(0.0, 1 - beyond / falloff)
        if not share:
            result.append(start)
            continue
        sides = []
        for value, count, size in zip(where, counts, reach):
            sides.append(_shares(value, count, size))
        moved = [0.0, 0.0, 0.0]
        for i, first in sides[0]:
            for j, second in sides[1]:
                for k, third in sides[2]:
                    corner = corners[i + counts[0] * (j + counts[1] * k)]
                    for axis in range(3):
                        moved[axis] += first * second * third * corner[axis]
        result.append(_single(toward(start, point(moved, back), share)))
    return result


def _shares(place: float, count: int, reach: int) -> list[tuple[int, float]]:
    """What each of the `count` points along one side of a lattice weighs at
    `place`, `reach` points around it taking part."""
    along = place * (count - 1)
    first = max(0, min(count - reach, int(math.floor(along)) - (reach - 1) // 2))
    degree = reach - 1
    part = (along - first) / degree
    found = []
    choices = 1
    for step in range(reach):
        weight = choices * part**step * (1 - part) ** (degree - step)
        found.append((first + step, weight))
        choices = choices * (degree - step) // (step + 1)
    return found
