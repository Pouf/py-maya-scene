"""Edits of skin weights: `skinPercent` and `skinCluster -edit`, written back
as Maya writes them, one sparse list per vertex of the weights that are not
zero. Measured in Maya 2022 and 2025 on `rig`."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Callable, Dict, Mapping, NamedTuple

from ..binary.scene_chunks import Xform
from ..resolvers.file_attributes import maya_year
from .component_names import ranges
from .components import holder_name, points_named
from .connections import instanced
from .deformer_edits import _deformer_name, deformed, deformers
from .edits import _unwire, add_attr, connect_attr, default_name, set_attr
from .flags import check_flags, pairs, single, strings
from .geometry import POINTS, _shape_named, points
from .ik_edits import _position
from .node_edits import create_named
from .rig import (
    _shapes_of,
    _skin_cluster,
    _sources,
    _value,
    _weights,
    percent_skin,
)
from .transforms import Placement, inverse, point, rotation, world_matrix

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

Weights = Dict[int, float]


def _all_weights(node: Node) -> dict[int, Weights]:
    lists = node.attr("wl")._sparse_elements()
    if lists is not None:
        return lists
    found = {}
    for vertex in node.attr("wl")._element_indices():
        found[vertex] = _weights(node, vertex)
    return found


def _store(node: Node, weights: dict[int, Weights]) -> None:
    lists = {}
    for vertex, by_index in weights.items():
        lists[vertex] = [(i, w) for i, w in sorted(by_index.items()) if w]
    node.attr("wl")._replace_sparse(lists)


def _locked(wiring: Wiring, influences: dict[int, Node]) -> set[int]:
    """The influences whose weights stay as they are."""
    found = set()
    for index, influence in influences.items():
        try:
            locked = _value(wiring, influence, "lockInfluenceWeights")
        except ValueError:
            # An influence that is no joint and was given no lock
            continue
        if locked:
            found.add(index)
    return found


def _normalized(weights: Weights, reciprocal: bool = False) -> Weights:
    total = sum(weights.values())
    if not total:
        return weights
    if reciprocal:
        scale = 1 / total
        return {i: w * scale for i, w in weights.items()}
    return {i: w / total for i, w in weights.items()}


def _transformed(
    weights: Weights,
    given: dict[int, float],
    influences: list[int],
    locked: set[int],
    flags: dict[str, Any],
    mode: int,
    year: int,
    near: Callable[[list[int]], Weights],
) -> Weights:
    """Weights with `given` set, the rest spread over the other unlocked
    influences in proportion to their weights, as Maya does when weights
    are normalized as they change. Others with no weight take it as `near`
    shares it."""
    if flags.get("zeroRemainingInfluences"):
        if flags.get("relative"):
            raise NotImplementedError("skinPercent zeroing with relative weights")
        kept = {index: max(value, 0.0) for index, value in given.items()}
        if flags.get("normalize", True):
            if not sum(kept.values()):
                raise RuntimeError(
                    "The value(s) passed to skinPercent appear to be invalid: at "
                    "least one must be greater than 0."
                )
            return _normalized(kept)
        if mode != 1 or year == 2022:
            return kept
        if year < 2025:
            raise NotImplementedError("skinPercent zeroing with normalize off")
        # Maya 2025 normalizes them all the same
        return _normalized(kept) if sum(kept.values()) else near(influences)
    result = dict(weights)
    target = {}
    for index, value in given.items():
        if flags.get("relative"):
            value += weights.get(index, 0.0)
        target[index] = max(value, 0.0)
    if mode == 0:
        result.update(target)
        return result
    if mode != 1:
        raise NotImplementedError("skinPercent with post normalization")
    held = locked - set(target)
    available = max(0.0, 1.0 - sum(weights.get(i, 0.0) for i in held))
    total = sum(target.values())
    others = [i for i in influences if i not in target and i not in held]
    if not others:
        if year == 2022 and not (locked and total > available):
            # Maya 2022 keeps the weights as given when no influence is free
            result.update(target)
            return result
        if year in (2023, 2024):
            raise NotImplementedError("skinPercent with no influence left free")
        fixed = sum(target[i] for i in locked & set(target))
        if fixed and total <= available:
            if flags.get("relative"):
                raise NotImplementedError("skinPercent with no influence left free")
            # Maya counts the locked ones again as it normalizes the others
            share = available / (1.0 + fixed)
            for index, weight in target.items():
                if index not in locked:
                    weight *= share / (total - fixed)
                result[index] = weight
            return result
    if total > available or (total and not others):
        # Maya shares what the locked ones leave
        target = {i: w * available / total for i, w in target.items()}
        total = available
    remainder = available - total
    spread = sum(weights.get(i, 0.0) for i in others)
    if not spread:
        if remainder > 1e-12 and not others:
            # Maya 2025 shares the weight again
            if held:
                raise NotImplementedError("skinPercent setting every weight to 0")
            return near(influences)
        elif remainder > 1e-12:
            for index, share in near(others).items():
                result[index] = share * remainder
    else:
        for index in others:
            result[index] = weights.get(index, 0.0) * remainder / spread
    result.update(target)
    return result


def _by_nearness(
    wiring: Wiring, node: Node, vertex: int, influences: list[int]
) -> Weights:
    """The shares of influences by the inverse of the distance between the
    bound point and the bones of each joint where they were bound, for the
    nearest ones, as many as the skin cluster takes for a point."""
    original = _original(wiring, node)
    places_bound = wiring.once(
        original, "points", lambda: points(wiring, original, single=True)
    )
    here = point(list(places_bound[vertex]), node.attr("geomMatrix").value)
    joints = _sources(wiring, node, "ma")
    places = {}
    for index, joint in joints.items():
        places[joint] = inverse(node.attr(f"bindPreMatrix[{index}]").value)[12:15]
    indices = {joint: index for index, joint in joints.items()}
    most = int(_value(wiring, node, "maxInfluences"))
    hierarchy = _value(wiring, node, "bindMethod") == 1
    distances = {}
    bones = {}
    for index in joints if hierarchy else influences:
        start = places[joints[index]]
        ends = _bone_ends(joints[index])
        for end in ends:
            if end not in places:
                raise NotImplementedError(
                    f"skinPercent with {joints[index].name}, whose bone goes to "
                    f"{end.name}, no influence"
                )
        distances[index] = min(
            _distance(here, start, places[end] if end else None)
            for end in ends or [None]
        )
        if ends:
            bones[index] = [indices[end] for end in ends]
    near = set(influences)
    if hierarchy and bones:
        near -= bones.keys() - _reached(distances, bones, most)
    if not near:
        raise NotImplementedError("skinPercent with no influence near the point")
    strengths = []
    for index in near:
        if not distances[index]:
            raise NotImplementedError("skinPercent at the place of an influence")
        strengths.append((1.0 / distances[index], index))
    # Of influences as near, Maya takes the last ones
    strengths.sort(reverse=True)
    kept = strengths[:most]
    total = sum(strength for strength, _ in kept)
    return {index: strength / total for strength, index in kept}


def skin_percent(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """Set the weights of vertices for influences with `transformValue`,
    normalize them, or prune those below `pruneWeights`."""
    handled = (
        "transformValue",
        "relative",
        "zeroRemainingInfluences",
        "normalize",
        "pruneWeights",
    )
    check_flags("skinPercent", flags, handled)
    words = strings(args)
    if len(words) < 2:
        raise NotImplementedError("skinPercent of the selection")
    node = percent_skin(wiring, words[0], words[1:])
    if node is None:
        raise RuntimeError("The skinCluster does not deform the selected component(s)")
    names = wiring.names
    influences = _sources(wiring, node, "ma")
    order = sorted(influences)
    locked = _locked(wiring, influences)
    mode = int(_value(wiring, node, "normalizeWeights"))
    given: dict[int, float] = {}
    for name, value in pairs(flags.get("transformValue")):
        joint, _ = names.one(str(name))
        indices = [i for i, influence in influences.items() if influence is joint]
        if not indices:
            raise RuntimeError(f"{name} is not an influence of {node.name}.")
        given[indices[0]] = float(value)
    weights = _all_weights(node)
    for vertex in points_named(wiring, words[1:]):
        current = weights.get(vertex, {})
        if given:
            current = _transformed(
                current,
                given,
                order,
                locked,
                flags,
                mode,
                maya_year(names.scene.version),
                lambda others, at=vertex: _by_nearness(wiring, node, at, others),
            )
        if "pruneWeights" in flags:
            if locked:
                raise NotImplementedError("skinPercent pruning with locked weights")
            limit = float(flags["pruneWeights"])
            current = {i: (w if w >= limit else 0.0) for i, w in current.items()}
            if mode == 1:
                current = _normalized(current)
        if flags.get("normalize") and not given:
            if locked:
                raise NotImplementedError("skinPercent normalizing locked weights")
            current = _normalized(current)
        weights[vertex] = current
    _store(node, weights)


def force_normalize(wiring: Wiring, node: Node) -> None:
    """Weights of every vertex brought to a sum of 1."""
    if _locked(wiring, _sources(wiring, node, "ma")):
        raise NotImplementedError("forceNormalizeWeights with locked weights")
    weights = _all_weights(node)
    for vertex, current in weights.items():
        weights[vertex] = _normalized(current, reciprocal=True)
    _store(node, weights)


def skin_cluster_edit(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    handled = (
        "edit",
        "forceNormalizeWeights",
        "addInfluence",
        "removeInfluence",
        "weight",
        "lockWeights",
        "recacheBindMatrices",
        "selectInfluenceVerts",
        "addToSelection",
    )
    # Maya keeps the bind matrices it reads again as they are in the file
    check_flags("skinCluster", flags, handled)
    word = single("skinCluster", args)
    node = _skin_cluster(wiring, word)
    names = wiring.names
    # What can refuse comes before an influence is removed
    if _listed(flags.get("addInfluence")) and flags.get("weight"):
        raise NotImplementedError("addInfluence with a weight")
    if flags.get("forceNormalizeWeights") and _locked(
        wiring, _sources(wiring, node, "ma")
    ):
        raise NotImplementedError("forceNormalizeWeights with locked weights")
    leaving = [names.one(name)[0] for name in _listed(flags.get("removeInfluence"))]
    influences = _sources(wiring, node, "ma")
    for joint in leaving:
        if joint not in influences.values():
            raise RuntimeError(f"{joint.name} is not an influence of {node.name}.")
    if leaving and _locked(wiring, influences):
        raise NotImplementedError("removeInfluence with locked weights")
    if len(set(leaving)) != len(leaving):
        raise RuntimeError("Connection not made. Source is not connected.")
    for joint in leaving:
        _remove_influence(wiring, node, joint)
    for name in _listed(flags.get("addInfluence")):
        joint, _ = names.one(name)
        _add_influence(wiring, node, joint, bool(flags.get("lockWeights")))
    if flags.get("forceNormalizeWeights"):
        force_normalize(wiring, node)


def influenced(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str]:
    """The vertices the influences of `selectInfluenceVerts` move, by name."""
    if flags.get("selectInfluenceVerts") is None:
        return []
    names = wiring.names
    word = single("skinCluster", args)
    node = _skin_cluster(wiring, word)
    joints = [names.one(name)[0] for name in _listed(flags["selectInfluenceVerts"])]
    asked = set()
    for index, joint in _sources(wiring, node, "ma").items():
        if joint in joints:
            asked.add(index)
    if len(asked) != len(joints):
        raise NotImplementedError("selectInfluenceVerts of what is no influence")
    moved = []
    for vertex, weights in sorted(_all_weights(node).items()):
        if any(weights.get(index) for index in asked):
            moved.append(vertex)
    shapes = _shapes_of(wiring, node) or []
    if len(shapes) != 1:
        raise NotImplementedError("selectInfluenceVerts of several geometries")
    shape, path = names.one(shapes[0])
    if shape.type != "mesh":
        raise NotImplementedError(f"selectInfluenceVerts on a {shape.type}")
    holder = holder_name(names, shape, path)
    return [f"{holder}.{text}" for text in ranges("vtx", moved)]


def _listed(value: Any) -> list[str]:
    if value is None:
        return []
    return [value] if isinstance(value, str) else [str(item) for item in value]


# Multis of a skin cluster with an element per influence, the joint plug
# that drives each, and those Maya keeps when the influence goes
_DRIVEN = (
    ("matrix", "worldMatrix[0]"),
    ("lockWeights", "lockInfluenceWeights"),
    ("influenceColor", "objectColorRGB"),
)


def _pose(wiring: Wiring, node: Node) -> Node | None:
    """The bind pose of a skin cluster."""
    source = wiring.driver(node, "bp")
    return None if source is None else source.node


def _member(wiring: Wiring, pose: Node, joint: Node) -> int | None:
    for _, source, destination in wiring.entries(pose):
        if source.node is joint and destination.node is pose:
            attribute = destination.attribute
            if attribute.startswith("m[") or attribute.startswith("members["):
                return int(attribute.partition("[")[2].rstrip("]"))
    return None


def _quaternion(angles: tuple[float, float, float]) -> tuple[float, ...]:
    """A rotation in x, y, z order as a quaternion, x y z w."""
    m = rotation(angles)
    trace = m[0] + m[5] + m[10]
    if trace <= -0.99:
        raise NotImplementedError("a bind pose orientation near a half turn")
    w = math.sqrt(1.0 + trace) / 2
    return (
        (m[6] - m[9]) / (4 * w),
        (m[8] - m[2]) / (4 * w),
        (m[1] - m[4]) / (4 * w),
        w,
    )


def _xform(wiring: Wiring, joint: Node) -> Xform:
    """What a bind pose keeps of a joint."""
    placed = Placement(wiring, joint)
    v = placed.values
    orient = v.get("jointOrient", (0.0, 0.0, 0.0))
    inverse_scale = v.get("inverseScale", (1.0, 1.0, 1.0))
    compensates = joint.type == "joint" and bool(
        _value(wiring, joint, "segmentScaleCompensate")
    )
    return Xform(
        tuple(v["scale"]),
        tuple(v["rotate"]),
        placed.order,
        tuple(v["translate"]),
        tuple(v["shear"]),
        tuple(v["scalePivot"]),
        tuple(v["scalePivotTranslate"]),
        tuple(v["rotatePivot"]),
        tuple(v["rotatePivotTranslate"]),
        _quaternion(v["rotateAxis"]),
        _quaternion(orient),
        tuple(inverse_scale),
        compensates,
    )


def _add_influence(wiring: Wiring, node: Node, joint: Node, locked: bool) -> None:
    """Connect a joint into the next element of the skin cluster's multis,
    with its bind matrix, and add it to the bind pose."""
    scene = wiring.names.scene
    influences = _sources(wiring, node, "ma")
    if any(influence is joint for influence in influences.values()):
        raise RuntimeError(f"{joint.name} is already an influence of {node.name}.")
    # What can refuse comes before the joint is connected
    pose = _pose(wiring, node)
    above = None
    if pose is not None and joint.parent is not None:
        above = _member(wiring, pose, joint.parent)
        if above is None:
            raise NotImplementedError(
                f"addInfluence of {joint.name}, its parent no member"
            )
    world = world_matrix(wiring, joint, joint.paths[0])
    bind_pre = inverse(world)
    kept = None if pose is None else _xform(wiring, joint)
    index = max(influences, default=-1) + 1
    skin = wiring.names.name(node)
    name = wiring.names.name(joint)
    if joint.attr("lockInfluenceWeights").spec is None:
        _lockable(wiring, joint)
    for multi, plug in _DRIVEN:
        connect_attr(scene, wiring, (f"{name}.{plug}", f"{skin}.{multi}[{index}]"), {})
    node.attr(f"bindPreMatrix[{index}]")._store_data(bind_pre)
    if joint.attr("bindPose").spec is not None:
        joint.attr("bindPose")._store_data(world)
    set_attr(wiring, (f"{skin}.dropoff[{index}]", 4.0), {})
    if locked:
        set_attr(wiring, (f"{name}.lockInfluenceWeights", True), {})
    if pose is None:
        return
    pose_name = wiring.names.name(pose)
    members = list(pose.attr("members")._element_indices())
    for _, _, destination in wiring.entries(pose):
        if destination.node is pose and destination.attribute.startswith("m["):
            members.append(int(destination.attribute[2:].partition("]")[0]))
    member = max(members, default=-1) + 1
    connect_attr(
        scene, wiring, (f"{name}.message", f"{pose_name}.members[{member}]"), {}
    )
    connect_attr(
        scene, wiring, (f"{name}.bindPose", f"{pose_name}.worldMatrix[{member}]"), {}
    )
    holder = f"{pose_name}.world" if above is None else f"{pose_name}.members[{above}]"
    connect_attr(scene, wiring, (holder, f"{pose_name}.parents[{member}]"), {})
    assert kept is not None  # read with the pose
    pose.attr(f"xformMatrix[{member}]")._store_data(kept)


def _lockable(wiring: Wiring, joint: Node) -> None:
    """Give an influence the attribute that locks its weights, as Maya does."""
    flags = {
        "cachedInternally": True,
        "shortName": "liw",
        "longName": "lockInfluenceWeights",
        "minValue": 0,
        "maxValue": 1,
        "attributeType": "bool",
    }
    names = wiring.names
    add_attr(names.scene, names, {}, (names.name(joint),), flags)


def _remove_influence(wiring: Wiring, node: Node, joint: Node) -> None:
    """Disconnect a joint from the skin cluster and its bind pose, its
    weights spread over the other influences. Maya keeps its bind matrix and
    dropoff."""
    influences = _sources(wiring, node, "ma")
    index = next(i for i, influence in influences.items() if influence is joint)
    weights = _all_weights(node)
    # The others change only when the weights are kept normalized
    spread = _value(wiring, node, "normalizeWeights") == 1
    for vertex, current in weights.items():
        current = {i: w for i, w in current.items() if i != index}
        weights[vertex] = _normalized(current) if spread else current
    _store(node, weights)
    for multi, _ in _DRIVEN:
        _cut(wiring, node, f"{multi}[{index}]", joint)
        node.attr(f"{multi}[{index}]")._remove_element()
    pose = _pose(wiring, node)
    member = None if pose is None else _member(wiring, pose, joint)
    if pose is None or member is None:
        return
    _cut(wiring, pose, f"members[{member}]", joint)
    _cut(wiring, pose, f"worldMatrix[{member}]", joint)
    _cut(wiring, pose, f"parents[{member}]", None)
    pose.attr(f"worldMatrix[{member}]")._remove_element()


def _cut(wiring: Wiring, node: Node, attribute: str, source: Node | None) -> None:
    """Remove the connection into a plug of `node`, from `source` if given."""
    scene = wiring.names.scene
    wanted = node.attr(attribute)._path
    for position, driver, driven in wiring.entries(node):
        if driven.node is not node or (
            source is not None and driver.node is not source
        ):
            continue
        element = node.attr(instanced(driven))
        if element._path == wanted:
            _unwire(scene, wiring, position, element, keep=False)
            return


_BIND_FLAGS = (
    "toSelectedBones",
    "name",
    "maximumInfluences",
    "dropoffRate",
    "bindMethod",
    "normalizeWeights",
    "obeyMaxInfluences",
    "weightDistribution",
    "removeUnusedInfluence",
)


def bind(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> tuple[Node, list[str]]:
    """A skin cluster of a shape with no history to joints, its weights by
    closest distance to their bones, with the original shape, the bind
    matrices and the bind pose Maya makes. Returns the joint to select, the
    first one, and the name of the cluster."""
    check_flags("skinCluster", flags, _BIND_FLAGS)
    if int(flags.get("weightDistribution", 0)) != 0 or flags.get(
        "removeUnusedInfluence"
    ):
        raise NotImplementedError(
            "skinCluster by neighbours or removing unused influences"
        )
    method = int(flags.get("bindMethod", 1))
    if method not in (0, 1) or int(flags.get("normalizeWeights", 1)) != 1:
        raise NotImplementedError(
            "skinCluster with another bind method or normalization"
        )
    joints: list[Node] = []
    meshes = []
    for word in strings(args):
        node, _ = names.one(word)
        if node.type == "joint":
            joints.append(node)
        else:
            meshes.append(node)
    if len(meshes) != 1 or not joints:
        raise NotImplementedError("skinCluster of other than joints and one shape")
    if not flags.get("toSelectedBones"):
        found: list[Node] = []
        for joint in joints:
            # Maya takes the whole skeleton, from its first joint
            top = joint
            above = joint.parent
            while above is not None:
                if above.type == "joint":
                    top = above
                above = above.parent
            for below in names.scene._subtree(top):
                if below.type == "joint" and below not in found:
                    found.append(below)
        joints = found
    shape, _ = _shape_named(names, names.name(meshes[0]))
    if shape.type not in POINTS:
        raise NotImplementedError(f"skinCluster of {shape.name}, a {shape.type}")
    if any(node.type == "skinCluster" for node in deformers(wiring(), shape)):
        holder = names.name(shape.parent or shape)
        raise RuntimeError(
            f"Selected geometry `{holder}` is already connected to a skinCluster"
        )
    dropoff = float(flags.get("dropoffRate", 4.0))
    most = int(flags.get("maximumInfluences", 2))
    weights = _bind_weights(wiring(), shape, joints, dropoff, most, method == 1)
    plan = _pose_plan(wiring(), joints)
    bind_pre = []
    for joint in joints:
        bind_pre.append(inverse(world_matrix(wiring(), joint, joint.paths[0])))
    scene = names.scene
    name = _deformer_name(names, flags, "skinCluster")
    node, orig = deformed(names, wiring, "skinCluster", name, shape)
    name = names.name(node)
    node.attr("wl")._replace_sparse(weights)
    for index, matrix in enumerate(bind_pre):
        node.attr(f"bindPreMatrix[{index}]")._store_data(matrix)
    holder = shape.parent
    assert holder is not None  # deformed() refuses a shape with no transform
    node.attr("geomMatrix")._store_data(world_matrix(wiring(), holder, holder.paths[0]))
    for index in range(len(joints)):
        set_attr(wiring(), (f"{name}.dropoff[{index}]", dropoff), {})
    set_attr(wiring(), (f"{name}.bindMethod", method), {})
    set_attr(wiring(), (f"{name}.maxInfluences", most), {})
    if flags.get("obeyMaxInfluences"):
        set_attr(wiring(), (f"{name}.maintainMaxInfluences", True), {})
    set_attr(wiring(), (f"{name}.useComponentsMatrix", True), {})
    pose = _bind_pose(names, wiring, plan)
    for channel in ("translate", "rotate", "scale"):
        for axis in "XYZ":
            plug = f"{names.name(holder)}.{channel}{axis}"
            set_attr(wiring(), (plug,), {"lock": True})
    for joint in joints:
        if joint.attr("lockInfluenceWeights").spec is None:
            _lockable(wiring(), joint)
    # Maya connects each plug of every influence in turn
    for multi, plug in _DRIVEN:
        for index, joint in enumerate(joints):
            plugs = (f"{names.name(joint)}.{plug}", f"{name}.{multi}[{index}]")
            connect_attr(scene, wiring(), plugs, {})
    connect_attr(
        scene, wiring(), (f"{names.name(pose)}.message", f"{name}.bindPose"), {}
    )
    return joints[0], [name]


def _bone_ends(joint: Node) -> list[Node]:
    """The joints a joint's bones go to, its child joints, or with none the
    joints right under the nodes it holds."""
    ends = [child for child in joint.children if child.type == "joint"]
    if not ends:
        for child in joint.children:
            ends += [below for below in child.children if below.type == "joint"]
    return ends


def _reached(
    distances: Mapping[int, float], bones: dict[int, list[int]], most: int
) -> set[int]:
    """The joints with bones Maya weighs for a point when it goes by the
    hierarchy, `most` of them from the closest one on, those a joint's bones
    go to before the one it is under."""
    upper = {}
    for index, ends in bones.items():
        for end in ends:
            upper[end] = index
    found = [min(bones, key=lambda index: distances[index])]
    for index in found:
        found += [end for end in bones.get(index, []) if end not in found]
        if upper.get(index, index) not in found:
            found.append(upper[index])
    return set(found[:most])


def _distance(point: list[float], start: list[float], end: list[float] | None) -> float:
    """The distance from a point to a bone, or to its joint when it has none."""
    if end is None:
        return _length([p - a for a, p in zip(start, point)])
    along = [b - a for a, b in zip(start, end)]
    toward = [p - a for a, p in zip(start, point)]
    length = sum(v * v for v in along)
    ratio = 0.0
    if length:
        ratio = max(0.0, min(1.0, sum(a * b for a, b in zip(along, toward)) / length))
    closest = [a + ratio * v for a, v in zip(start, along)]
    return _length([p - c for c, p in zip(closest, point)])


def _length(vector: list[float]) -> float:
    return math.sqrt(sum(v * v for v in vector))


def _bind_weights(
    wiring: Wiring,
    shape: Node,
    joints: list[Node],
    dropoff: float,
    most: int,
    hierarchy: bool,
) -> dict[int, list[tuple[int, float]]]:
    """Weights by point, each influence the inverse of its distance to the
    point to the power `dropoff`, the strongest `most` kept and normalized.
    With `hierarchy` the joints with bones that are far from the closest one
    in its hierarchy, or in another one, have no part in it."""
    holder = shape.parent
    if holder is None:
        raise NotImplementedError(f"skinCluster of {shape.name}, with no transform")
    place = world_matrix(wiring, holder, holder.paths[0])
    segments = []
    bones = {}
    for index, joint in enumerate(joints):
        ends = _bone_ends(joint)
        start = _position(wiring, joint)
        segments.append((start, [_position(wiring, end) for end in ends]))
        bound = [joints.index(end) for end in ends if end in joints]
        if hierarchy and bound and len(bound) < len(ends):
            raise NotImplementedError(
                f"skinCluster to {joint.name} and to some of the joints under it"
            )
        if ends:
            bones[index] = bound
    found = {}
    places = points(wiring, shape)
    for vertex in points_named(wiring, [wiring.names.name(shape)]):
        here = point(list(places[vertex]), place)
        distances = []
        for start, reached in segments:
            distances.append(
                min(_distance(here, start, end) for end in reached or [None])
            )
        near = set(range(len(joints)))
        if hierarchy and bones:
            near -= bones.keys() - _reached(dict(enumerate(distances)), bones, most)
        strengths = []
        for index, distance in enumerate(distances):
            if index not in near:
                continue
            if not distance:
                strengths = [(index, 1.0)]
                break
            strengths.append((index, (1.0 / distance) ** dropoff))
        # The strongest first, the first influence of those Maya finds as
        # strong, which rounding can leave a hair apart
        ranked: list[tuple[int, float]] = []
        for index, weight in strengths:
            position = len(ranked)
            while position and weight > ranked[position - 1][1] * (1 + 1e-9):
                position -= 1
            ranked.insert(position, (index, weight))
        kept = ranked[:most]
        total = sum(weight for _, weight in kept)
        if total <= 1e-10:
            # Too far to share, the closest one takes all
            kept, total = [(ranked[0][0], 1.0)], 1.0
        found[vertex] = sorted((index, weight / total) for index, weight in kept)
    return found


class _PosePlan(NamedTuple):
    """The bind pose a bind uses, or the members of the one it makes with
    what the pose keeps of each."""

    pose: Node | None
    members: list[Node]
    xforms: list[Xform]


def _pose_plan(wiring: Wiring, joints: list[Node]) -> _PosePlan:
    """The bind pose all the joints are members of, or what a new one
    holds. A new pose takes each joint after the nodes above it, as Maya
    lists them."""
    poses: dict[int, Node] = {}
    missing = False
    for joint in joints:
        found = None
        for _, source, destination in wiring.entries(joint):
            if source.node is joint and destination.node.type == "dagPose":
                if destination.attribute.startswith("m["):
                    found = destination.node
        if found is None:
            missing = True
        else:
            poses[id(found)] = found
    if poses and (missing or len(poses) > 1):
        raise NotImplementedError("skinCluster to joints of several bind poses")
    if poses:
        return _PosePlan(next(iter(poses.values())), [], [])
    members: list[Node] = []
    for joint in joints:
        above = []
        parent = joint.parent
        while parent is not None:
            above.append(parent)
            parent = parent.parent
        for node in [*reversed(above), joint]:
            if node not in members:
                members.append(node)
    return _PosePlan(None, members, [_xform(wiring, node) for node in members])


def _bind_pose(names: Names, wiring: Callable[[], Wiring], plan: _PosePlan) -> Node:
    """The bind pose of the plan, made with its members when it has none."""
    if plan.pose is not None:
        return plan.pose
    scene = names.scene
    made = create_named(names, wiring, "dagPose", default_name(names, "bindPose"))
    made_name = names.name(made)
    members = plan.members
    for member, node in enumerate(members):
        node_name = names.name(node)
        world = world_matrix(wiring(), node, node.paths[0])
        made.attr(f"xformMatrix[{member}]")._store_data(plan.xforms[member])
        connect_attr(
            scene,
            wiring(),
            (f"{node_name}.message", f"{made_name}.members[{member}]"),
            {},
        )
        if node.attr("bindPose").spec is not None:
            node.attr("bindPose")._store_data(world)
            plugs = (f"{node_name}.bindPose", f"{made_name}.worldMatrix[{member}]")
            connect_attr(scene, wiring(), plugs, {})
        else:
            # A transform has no bind pose of its own, the pose holds its matrix
            made.attr(f"worldMatrix[{member}]")._store_data(world)
        above = node.parent
        holder = f"{made_name}.world"
        if above is not None:
            holder = f"{made_name}.members[{members.index(above)}]"
        connect_attr(scene, wiring(), (holder, f"{made_name}.parents[{member}]"), {})
    set_attr(wiring(), (f"{made_name}.bindPose", True), {})
    return made


def copy_skin_weights(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """Copy weights between skin clusters of meshes whose points are in the
    same places, vertex for vertex, influences matched by name."""
    handled = (
        "sourceSkin",
        "destinationSkin",
        "noMirror",
        "surfaceAssociation",
        "influenceAssociation",
        "normalize",
    )
    check_flags("copySkinWeights", flags, handled)
    if not flags.get("noMirror"):
        raise NotImplementedError("copySkinWeights that mirrors")
    if flags.get("surfaceAssociation", "closestPoint") not in (
        "closestPoint",
        "closestComponent",
    ):
        raise NotImplementedError("copySkinWeights by another surface association")
    words = strings(args)
    if flags.get("sourceSkin") and flags.get("destinationSkin"):
        source = _skin_cluster(wiring, str(flags["sourceSkin"]))
        destination = _skin_cluster(wiring, str(flags["destinationSkin"]))
    elif len(words) == 2:
        source = _skin_cluster(wiring, words[0])
        destination = _skin_cluster(wiring, words[1])
    else:
        raise NotImplementedError("copySkinWeights of the selection")
    names = wiring.names
    sources = _sources(wiring, source, "ma")
    targets = _sources(wiring, destination, "ma")
    by_name = {names.name(node): index for index, node in targets.items()}
    mapping = {}
    for index, node in sources.items():
        name = names.name(node)
        if name not in by_name:
            raise NotImplementedError(
                f"copySkinWeights of {name}, no influence of the destination"
            )
        mapping[index] = by_name[name]
    here = _world_points(wiring, source)
    there = _world_points(wiring, destination)
    if len(here) != len(there) or any(
        max(abs(a - b) for a, b in zip(p, q)) > 1e-6 for p, q in zip(here, there)
    ):
        raise NotImplementedError("copySkinWeights between meshes whose points differ")
    weights = _all_weights(source)
    copied = {}
    for vertex in range(len(there)):
        copied[vertex] = {mapping[i]: w for i, w in weights.get(vertex, {}).items()}
    _store(destination, copied)


def _world_points(wiring: Wiring, skin: Node) -> list[list[float]]:
    """The points of the mesh a skin cluster deforms, in the world, from its
    original shape."""
    shape = _original(wiring, skin)
    assert shape.parent is not None  # _original() refuses one with none
    place = world_matrix(wiring, shape.parent, shape.parent.paths[0])
    return [point(list(p), place) for p in points(wiring, shape, single=True)]


def _original(wiring: Wiring, skin: Node) -> Node:
    """The original shape a skin cluster takes its points from."""
    for _, source, destination in wiring.entries(skin):
        if destination.node is skin and destination.attribute.startswith("ip["):
            if source.node._is_shape and source.node.parent is not None:
                return source.node
    raise NotImplementedError(f"the points {skin.name} takes, of no original shape")
