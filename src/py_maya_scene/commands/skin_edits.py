"""Edits of skin weights: `skinPercent` and `skinCluster -edit`, written back
as Maya writes them, one sparse list per vertex of the weights that are not
zero. Measured in Maya 2022 and 2025 on `rig`."""

from __future__ import annotations

import logging
import math
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    Iterable,
    Mapping,
    NamedTuple,
    Sequence,
)

from ..binary.scene_chunks import Xform
from ..resolvers.file_attributes import maya_year
from .attributes import settable
from .component_names import ranges
from .components import holder_name, points_named
from .connections import instanced
from .deformer_edits import _deformer_name, deformed, deformers
from .edits import (
    _unwire,
    add_attr,
    connect_attr,
    default_name,
    set_attr,
    set_free,
)
from .flags import COMMAND_ERROR, check_flags, several, strings
from .geometry import POINTS, points, tweaks
from .ik_edits import _position
from .node_edits import create_named
from .node_removal import delete
from .nodes import first_shape
from .rig import (
    SKIN_SETTINGS,
    _all_weights,
    _shapes_of,
    _sources,
    _value,
    _weighted,
    deformer_named,
    deformer_of,
    influence_of,
    matched,
    percent_skin,
)
from .transforms import (
    IDENTITY,
    Placement,
    inverse,
    multiply,
    point,
    rotation,
    world_matrix,
)

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

log = logging.getLogger(__name__)

Weights = Dict[int, float]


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


# What Maya warns of when it gives other weights than those asked
_OVER = "Specified weights required modification for normalization."
_OVER_2022 = (
    "Some weights could not be set to the specified value. The weight total "
    "would have exceeded 1.0."
)
_NOT_FREE_2022 = "Weights could not be normalized due to locked influences."


def _transformed(
    weights: Weights,
    given: dict[int, float],
    influences: list[int],
    locked: set[int],
    flags: dict[str, Any],
    mode: int,
    year: int,
    near: Callable[[list[int]], Weights],
    told: set[str],
) -> Weights:
    """Weights with `given` set, the rest spread over the other unlocked
    influences in proportion to their weights, as Maya does when weights
    are normalized as they change. Others with no weight take it as `near`
    shares it. What Maya warns of goes in `told`."""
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
    if total > available + 1e-12:
        told.add(_OVER_2022 if year == 2022 else _OVER)
    elif not others and total < available - 1e-12:
        told.add(_NOT_FREE_2022 if year == 2022 else _OVER)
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
    move them to the last of `transformMoveWeights`, normalize them, prune
    those below `pruneWeights` or give those of the bind with
    `resetToDefault`."""
    handled = (
        "transformValue",
        "relative",
        "zeroRemainingInfluences",
        "normalize",
        "pruneWeights",
        "transformMoveWeights",
        "resetToDefault",
    )
    check_flags("skinPercent", flags, handled)
    words = strings(args)
    node = percent_skin(wiring, words[0], words[1:])
    if node is None:
        raise RuntimeError("The skinCluster does not deform the selected component(s)")
    names = wiring.names
    influences = _sources(wiring, node, "ma")
    order = sorted(influences)
    locked = _locked(wiring, influences)
    mode = int(_value(wiring, node, "normalizeWeights"))
    given: dict[int, float] = {}
    for name, value in several(flags.get("transformValue")):
        given[influence_of(names, influences, str(name))] = float(value)
    moved = []
    for name in _listed(flags.get("transformMoveWeights")):
        moved.append(influence_of(names, influences, name))
    if moved and (locked or given):
        raise NotImplementedError("skinPercent moving weights with others set")
    if not flags:
        return
    weights = _all_weights(node)
    vertices = points_named(wiring, words[1:])
    bound: dict[int, Weights] = {}
    if flags.get("resetToDefault"):
        bound = _bind_again(wiring, node, {}, None, vertices)
    told: set[str] = set()
    for vertex in vertices:
        current = bound.get(vertex) or weights.get(vertex, {})
        if moved:
            current = dict(current)
            total = sum(current.pop(index, 0.0) for index in set(moved))
            current[moved[-1]] = total
            if maya_year(names.scene.version) != 2022:
                told.add(_OVER)
        if given and not bound:
            current = _transformed(
                current,
                given,
                order,
                locked,
                flags,
                mode,
                maya_year(names.scene.version),
                lambda others, at=vertex: _by_nearness(wiring, node, at, others),
                told,
            )
        if "pruneWeights" in flags:
            if locked:
                raise NotImplementedError("skinPercent pruning with locked weights")
            limit = float(flags["pruneWeights"])
            left = {i: (w if w >= limit else 0.0) for i, w in current.items()}
            if not any(left.values()):
                told.add(
                    "Prune was skipped for some or all components. All weights "
                    "would have been pruned."
                )
            else:
                current = _normalized(left) if mode == 1 else left
        if flags.get("normalize") and not given:
            if locked:
                raise NotImplementedError("skinPercent normalizing locked weights")
            current = _normalized(current)
        weights[vertex] = current
    _store(node, weights)
    for text in sorted(told):
        log.warning(text)


def _bind_again(
    wiring: Wiring,
    node: Node,
    dropoffs: dict[int, float],
    most: int | None,
    vertices: list[int] | None = None,
) -> dict[int, Weights]:
    """The weights a bind gives with the settings of a skin cluster, with
    other dropoff rates for some influences and another count of them, for
    the vertices given or all of them."""
    influences = _sources(wiring, node, "ma")
    if _locked(wiring, influences):
        raise NotImplementedError("the weights of a bind with locked weights")
    order = sorted(influences)
    joints = []
    rates = []
    for index in order:
        joint = influences[index]
        world = world_matrix(wiring, joint, joint.paths[0])
        moved = multiply(node.attr(f"bindPreMatrix[{index}]").value, world)
        if max(abs(a - b) for a, b in zip(moved, IDENTITY)) > 1e-9:
            raise NotImplementedError("the weights of a bind out of the bind pose")
        joints.append(joint)
        rates.append(dropoffs.get(index, _value(wiring, node, f"dropoff[{index}]")))
    if most is None:
        most = int(_value(wiring, node, "maxInfluences"))
    method = _value(wiring, node, "bindMethod")
    if method not in (0, 1):
        raise NotImplementedError("the weights of a bind by another method")
    original = _original(wiring, node)
    found = _bind_weights(wiring, original, joints, rates, most, method == 1, vertices)
    weights = {}
    for vertex, shares in found.items():
        weights[vertex] = {order[place]: weight for place, weight in shares}
    return weights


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
        "removeUnusedInfluence",
        "influence",
        "dropoffRate",
        "obeyMaxInfluences",
        "smoothWeights",
        "smoothWeightsMaxIterations",
        "ignoreHierarchy",
        *SKIN_SETTINGS,
    )
    # Maya keeps the bind matrices it reads again as they are in the file
    check_flags("skinCluster", flags, handled)
    node = deformer_named(wiring, args, "skinCluster")
    names = wiring.names
    added = _listed(flags.get("addInfluence"))
    removed = _listed(flags.get("removeInfluence"))
    for flag in ("bindMethod", "ignoreHierarchy"):
        if flag in flags:
            raise RuntimeError(f"The {flag} flag cannot be used in Edit mode.")
    if flags.get("removeUnusedInfluence") and (added or removed):
        raise RuntimeError(
            "The removeUnusedInfluence flag cannot be combined with the "
            "add/remove influence flags."
        )
    if "smoothWeights" in flags:
        raise NotImplementedError("skinCluster smoothing weights")
    influences = _sources(wiring, node, "ma")
    asked = None
    if "influence" in flags and not added:
        if "lockWeights" in flags or "dropoffRate" in flags:
            asked = _influence_edited(names, influences, str(flags["influence"]))
    elif "dropoffRate" in flags and not added:
        raise RuntimeError(
            "The dropoff flag can be used in Edit mode only when adding an "
            "influence or in conjunction with the influence flag."
        )
    # What can refuse comes before an influence is removed
    settings: dict[str, float] = {}
    for flag, attribute in SKIN_SETTINGS.items():
        if flag in flags:
            settings[attribute] = int(flags[flag])
    if "obeyMaxInfluences" in flags:
        settings["maintainMaxInfluences"] = bool(flags["obeyMaxInfluences"])
    rates = {}
    if asked is not None and "dropoffRate" in flags:
        rates[asked] = _rate(flags["dropoffRate"])
        settings[f"dropoff[{asked}]"] = rates[asked]
    _check_settable(wiring, node, settings)
    if asked is not None and "lockWeights" in flags:
        for flag in (
            "removeInfluence",
            "removeUnusedInfluence",
            "forceNormalizeWeights",
            "maximumInfluences",
            "dropoffRate",
        ):
            if flags.get(flag) is not None:
                raise NotImplementedError(f"skinCluster lockWeights with {flag}")
        locks = bool(flags["lockWeights"])
        set_free(wiring, influences[asked], "lockInfluenceWeights", locks)
    locked = _locked(wiring, influences)
    if flags.get("forceNormalizeWeights") and locked:
        raise NotImplementedError("forceNormalizeWeights with locked weights")
    joining = []
    for name in added:
        joint = matched(names, name)
        if not joint.is_dag:
            raise RuntimeError(f"'{names.name(joint)}' not a DAG item.")
        if joint in influences.values():
            shown = names.name(joint)
            raise RuntimeError(f"Influence object `{shown}` is already attached.")
        joining.append(joint)
    leaving = [matched(names, name) for name in removed]
    for joint in leaving:
        if joint not in influences.values():
            raise RuntimeError(COMMAND_ERROR)
    if flags.get("removeUnusedInfluence"):
        held = _weighted(node)
        leaving = [influences[index] for index in influences if index not in held]
    if leaving and locked:
        raise NotImplementedError("removeInfluence with locked weights")
    if joining and leaving:
        # Maya keeps the index of the one that leaves free
        raise NotImplementedError("addInfluence and removeInfluence together")
    if len(set(leaving)) != len(leaving):
        raise RuntimeError("Connection not made. Source is not connected.")
    most = flags.get("maximumInfluences")
    if rates or most is not None:
        if joining or leaving:
            raise NotImplementedError("skinCluster changing influences and weights")
        weights = _bind_again(wiring, node, rates, None if most is None else int(most))
        _store(node, weights)
    for joint in leaving:
        _remove_influence(wiring, node, joint)
    weight = float(flags.get("weight", 0.0)) if joining else 0.0
    if weight and locked:
        raise NotImplementedError("addInfluence with a weight and locked weights")
    for joint in joining:
        _add_influence(wiring, node, joint, flags)
    for attribute, value in settings.items():
        # Maya takes a number past the last mode
        set_free(wiring, node, attribute, value, bounded=False)
    if flags.get("forceNormalizeWeights"):
        force_normalize(wiring, node)


def _check_settable(wiring: Wiring, node: Node, attributes: Iterable[str]) -> None:
    for attribute in attributes:
        if not settable(wiring, node.attr(attribute)):
            raise RuntimeError("Problems occurred with dependency graph setup.")


def _influence_edited(names: Names, influences: dict[int, Node], word: str) -> int:
    """The index of the one influence `skinCluster -edit -influence` names."""
    text = "The specified object was not found or is not an influence transform."
    if not names.find(word):
        raise RuntimeError(f"Found 0 matches for '{word}'.\n{text}")
    asked = matched(names, word)
    for index, influence in influences.items():
        if influence is asked:
            return index
    raise RuntimeError(text)


def _rate(given: Any) -> float:
    """A dropoff rate as Maya bounds it."""
    return min(max(float(given), 0.1), 100.0)


def unbind(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """Take a skin cluster away with its bind pose, or with
    `unbindKeepHistory` turn it off, and unlock the transforms it locked."""
    check_flags("skinCluster", flags, ("edit", "unbind", "unbindKeepHistory"))
    node = deformer_named(wiring(), args, "skinCluster")
    if not flags.get("unbind"):
        _check_settable(wiring(), node, ("nodeState",))
    pose = _pose(wiring(), node)
    if pose is not None:
        for plug in wiring().ends(pose)[1]:
            if plug.node.type == "skinCluster" and plug.node is not node:
                raise NotImplementedError("skinCluster unbinding of a shared pose")
    holders = []
    for name in _shapes_of(wiring(), node) or []:
        shape, _ = names.one(name)
        if deformers(wiring(), shape) != [node]:
            raise NotImplementedError("skinCluster unbinding among other deformers")
        if shape.parent is not None:
            holders.append(shape.parent)
    if flags.get("unbind"):
        delete(names.scene, wiring(), (names.name(node),), {})
    else:
        set_attr(wiring(), (f"{names.name(node)}.nodeState", 1), {})
    if pose is not None and names.find(pose.path):
        delete(names.scene, wiring(), (names.name(pose),), {})
    for holder in holders:
        for channel in ("translate", "rotate", "scale"):
            for axis in "XYZ":
                plug_name = f"{names.name(holder)}.{channel}{axis}"
                set_attr(wiring(), (plug_name,), {"lock": False})


def influenced(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str]:
    """The vertices the influences of `selectInfluenceVerts` move, by name."""
    if flags.get("selectInfluenceVerts") is None:
        return []
    names = wiring.names
    node = deformer_named(wiring, args, "skinCluster")
    joints = [matched(names, name) for name in _listed(flags["selectInfluenceVerts"])]
    asked = set()
    for index, joint in _sources(wiring, node, "ma").items():
        if joint in joints:
            asked.add(index)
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
    return [str(item) for item in several(value)]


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


def _quaternion(angles: Sequence[float]) -> tuple[float, ...]:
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


def _add_influence(
    wiring: Wiring, node: Node, joint: Node, flags: dict[str, Any]
) -> None:
    """Connect a node into the next element of the skin cluster's multis,
    with its bind matrix and its `weight`, and add it to the bind pose."""
    scene = wiring.names.scene
    influences = _sources(wiring, node, "ma")
    # What can refuse comes before the joint is connected
    pose = _pose(wiring, node)
    joining = [] if pose is None else _joining(wiring, pose, [joint])
    kept = [_xform(wiring, member) for member in joining]
    for member in joining:
        if _posed(wiring, member) and not _stands(
            wiring, member, _value(wiring, member, "bindPose")
        ):
            raise NotImplementedError(f"addInfluence of {member.name} out of its pose")
    world = world_matrix(wiring, joint, joint.paths[0])
    bind_pre = inverse(world)
    index = max(influences, default=-1) + 1
    weight = float(flags.get("weight", 0.0))
    if weight:
        weights = _all_weights(node)
        locked = flags.get("lockWeights")
        share = 1.0
        own = weight
        if _value(wiring, node, "normalizeWeights") == 1:
            # A locked weight stays as given, the others share what is left
            share = 1.0 - weight if locked else 1.0 / (1.0 + weight)
            own = weight if locked else weight * share
        for vertex, current in weights.items():
            current = {i: w * share for i, w in current.items()}
            current[index] = own
            weights[vertex] = current
        _store(node, weights)
    skin = wiring.names.name(node)
    name = wiring.names.name(joint)
    if pose is not None:
        _join(wiring, pose, joining, kept, influence=True)
    if joint.attr("lockInfluenceWeights").spec is None:
        _lockable(wiring, joint)
    for multi, plug in _DRIVEN:
        connect_attr(scene, wiring, (f"{name}.{plug}", f"{skin}.{multi}[{index}]"), {})
    node.attr(f"bindPreMatrix[{index}]")._store_data(bind_pre)
    rate = _rate(flags.get("dropoffRate", 4.0))
    set_attr(wiring, (f"{skin}.dropoff[{index}]", rate), {})
    if flags.get("lockWeights"):
        set_attr(wiring, (f"{name}.lockInfluenceWeights", True), {})


def _joining(wiring: Wiring, pose: Node | None, joints: list[Node]) -> list[Node]:
    """The nodes a bind pose takes for joints, each after the nodes above
    it, without those it has."""
    members: list[Node] = []
    for joint in joints:
        above = [joint]
        while above[-1].parent is not None:
            above.append(above[-1].parent)
        for node in reversed(above):
            if node in members:
                continue
            if pose is None or _member(wiring, pose, node) is None:
                members.append(node)
    return members


def _posed(wiring: Wiring, node: Node) -> bool:
    """Whether a bind pose takes the matrix of a joint."""
    for _, source, _ in wiring.entries(node):
        if source.node is node and source.attribute == "bps":
            return True
    return False


def _join(
    wiring: Wiring,
    pose: Node,
    members: list[Node],
    xforms: list[Xform],
    influence: bool = False,
) -> None:
    """Add nodes to a bind pose, with what it keeps of each. For a new
    `influence` Maya connects the bind pose of a joint that another pose
    takes too, and the message of a parent that joins with it."""
    names = wiring.names
    scene = names.scene
    pose_name = names.name(pose)
    taken = list(pose.attr("members")._element_indices())
    for _, _, destination in wiring.entries(pose):
        if destination.node is pose and destination.attribute.startswith("m["):
            taken.append(int(destination.attribute[2:].partition("]")[0]))
    first = max(taken, default=-1) + 1
    for member, (node, xform) in enumerate(zip(members, xforms), first):
        name = names.name(node)
        world = world_matrix(wiring, node, node.paths[0])
        pose.attr(f"xformMatrix[{member}]")._store_data(xform)
        plugs = (f"{name}.message", f"{pose_name}.members[{member}]")
        connect_attr(scene, wiring, plugs, {})
        posed = _posed(wiring, node) and not influence
        if node.attr("bindPose").spec is None or posed:
            # The pose holds the matrix of a node with no bind pose of its own,
            # or whose own is that of another pose
            pose.attr(f"worldMatrix[{member}]")._store_data(world)
        else:
            node.attr("bindPose")._store_data(world)
            plugs = (f"{name}.bindPose", f"{pose_name}.worldMatrix[{member}]")
            connect_attr(scene, wiring, plugs, {})
        holder = f"{pose_name}.world"
        if node.parent is not None:
            holder = f"{pose_name}.members[{_member(wiring, pose, node.parent)}]"
            if influence and node.parent in members:
                holder = f"{names.name(node.parent)}.message"
        connect_attr(scene, wiring, (holder, f"{pose_name}.parents[{member}]"), {})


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
    for _, source, _ in wiring.entries(pose):
        # The pose keeps a member that another one is under
        if source.node is pose and source.attribute == f"m[{member}]":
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
    "skinMethod",
    "ignoreBindPose",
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
    if flags.get("unbind") or flags.get("unbindKeepHistory"):
        raise RuntimeError("Cannot use the unbind flag when creating a skinCluster.")
    if "addInfluence" in flags or "removeInfluence" in flags:
        raise RuntimeError(
            "Cannot use the add/remove influence flags when creating a skinCluster."
        )
    if flags.get("toSelectedBones") and flags.get("toSkeletonAndTransforms"):
        raise RuntimeError(
            "The -toSelectedBones flag and the -toSkeletonAndTransforms flag "
            "cannot be used together."
        )
    check_flags("skinCluster", flags, _BIND_FLAGS)
    if int(flags.get("weightDistribution", 0)) != 0 or flags.get(
        "removeUnusedInfluence"
    ):
        raise NotImplementedError(
            "skinCluster by neighbours or removing unused influences"
        )
    method = int(flags.get("bindMethod", 1))
    if method < 0:
        raise RuntimeError(COMMAND_ERROR)
    if method > 3:
        raise RuntimeError("Invalid bind method option.")
    if method > 1:
        raise NotImplementedError("skinCluster with another bind method")
    joints: list[Node] = []
    meshes: list[Node] = []
    for word in strings(args):
        if "." in word:
            raise NotImplementedError("skinCluster of components")
        node, _ = names.one(word)
        if node.type == "joint":
            if node not in joints:
                joints.append(node)
        elif first_shape(node)._is_shape and first_shape(node) not in meshes:
            meshes.append(first_shape(node))
    if len(meshes) != 1:
        raise RuntimeError(
            "No suitable object or more than one objects were selected for the "
            "skin cluster."
        )
    if not joints:
        raise RuntimeError("Select skeleton(s) and object(s) to bind.")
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
    shape = meshes[0]
    if shape.type not in POINTS:
        raise NotImplementedError(f"skinCluster of {shape.name}, a {shape.type}")
    for deformer in deformers(wiring(), shape):
        if deformer.type == "skinCluster" and _value(wiring(), deformer, "nodeState"):
            raise NotImplementedError("skinCluster of a shape unbound with its history")
    if any(node.type == "skinCluster" for node in deformers(wiring(), shape)):
        holder = names.name(shape.parent or shape)
        raise RuntimeError(
            f"Selected geometry `{holder}` is already connected to a skinCluster"
        )
    dropoff = _rate(flags.get("dropoffRate", 4.0))
    most = int(flags.get("maximumInfluences", 2))
    if most < 1:
        raise NotImplementedError("skinCluster with no influence")
    rates = [dropoff] * len(joints)
    weights = _bind_weights(wiring(), shape, joints, rates, most, method == 1)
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
    for flag in ("skinMethod", "normalizeWeights"):
        if flag in flags:
            # Maya takes a number past the last mode
            node.attr(SKIN_SETTINGS[flag])._write(int(flags[flag]), bounded=False)
    set_attr(wiring(), (f"{name}.useComponentsMatrix", True), {})
    pose = _bind_pose(names, wiring, plan)
    for channel in ("translate", "rotate", "scale"):
        for axis in "XYZ":
            plug = f"{names.name(holder)}.{channel}{axis}"
            set_attr(wiring(), (plug,), {"lock": True})
    for joint in joints:
        if joint.attr("lockInfluenceWeights").spec is None:
            _lockable(wiring(), joint)
    posed = (f"{names.name(pose)}.message", f"{name}.bindPose")
    if plan.pose is None:
        # Maya connects a pose it makes first, one the joints had last
        connect_attr(scene, wiring(), posed, {})
    # Maya connects each plug of every influence in turn
    for multi, plug in _DRIVEN:
        for index, joint in enumerate(joints):
            plugs = (f"{names.name(joint)}.{plug}", f"{name}.{multi}[{index}]")
            connect_attr(scene, wiring(), plugs, {})
    if plan.pose is not None:
        connect_attr(scene, wiring(), posed, {})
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
    rates: list[float],
    most: int,
    hierarchy: bool,
    vertices: list[int] | None = None,
) -> dict[int, list[tuple[int, float]]]:
    """Weights by point, each influence the inverse of its distance to the
    point to the power of its dropoff rate, the strongest `most` kept and normalized.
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
    if vertices is None:
        vertices = points_named(wiring, [wiring.names.name(shape)])
    for vertex in vertices:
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
            strengths.append((index, (1.0 / distance) ** rates[index]))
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
    """The bind pose a bind uses, None for a new one, and the members it
    takes with what the pose keeps of each."""

    pose: Node | None
    members: list[Node]
    xforms: list[Xform]


def _pose_plan(wiring: Wiring, joints: list[Node]) -> _PosePlan:
    """The bind pose the joints are members of while they stand as it holds
    them, and what it or a new one takes. A pose takes each joint after the
    nodes above it, as Maya lists them."""
    poses: list[Node] = []
    for joint in joints:
        for _, source, destination in wiring.entries(joint):
            if source.node is joint and destination.node.type == "dagPose":
                if destination.attribute.startswith("m["):
                    if destination.node not in poses:
                        poses.append(destination.node)
    if len(poses) > 1:
        raise NotImplementedError("skinCluster to joints of several bind poses")
    pose = poses[0] if poses else None
    if pose is not None and not _in_pose(wiring, pose, joints):
        pose = None
    members = _joining(wiring, pose, joints)
    return _PosePlan(pose, members, [_xform(wiring, node) for node in members])


def _in_pose(wiring: Wiring, pose: Node, joints: list[Node]) -> bool:
    """Whether the joints a pose holds stand where it has them."""
    for joint in joints:
        member = _member(wiring, pose, joint)
        if member is None:
            continue
        if not _stands(wiring, joint, _value(wiring, pose, f"worldMatrix[{member}]")):
            return False
    return True


def _stands(wiring: Wiring, joint: Node, held: list[float]) -> bool:
    """Whether a joint stands where a matrix has it."""
    world = world_matrix(wiring, joint, joint.paths[0])
    return max(abs(a - b) for a, b in zip(held, world)) < 1e-6


def _bind_pose(names: Names, wiring: Callable[[], Wiring], plan: _PosePlan) -> Node:
    """The bind pose of the plan, with its members, made when it has none."""
    pose = plan.pose
    if pose is None:
        pose = create_named(names, wiring, "dagPose", default_name(names, "bindPose"))
        _join(wiring(), pose, plan.members, plan.xforms)
        set_attr(wiring(), (f"{names.name(pose)}.bindPose", True), {})
    else:
        _join(wiring(), pose, plan.members, plan.xforms)
    return pose


# The axis across each mirror plane
_MIRRORS = {"XY": 2, "YZ": 0, "XZ": 1}

_BY = "influenceAssociation"
_ASSOCIATIONS = ("closestJoint", "oneToOne", "label", "name")


def _skins_named(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[Node, Node]:
    """The skin clusters `copySkinWeights` reads and writes."""
    names = wiring.names
    if "sourceSkin" in flags and "destinationSkin" in flags:
        skins = []
        for flag, side in (
            ("sourceSkin", "source"),
            ("destinationSkin", "destination"),
        ):
            word = str(flags[flag])
            if not names.find(word):
                raise RuntimeError(f"No matches to {side} skin value.")
            skins.append(names.one(word)[0])
        for skin, flag in zip(skins, ("-sourceSkin/-ss", "-destinationSkin/-ds")):
            if skin.type != "skinCluster":
                raise RuntimeError(
                    f"A skinCluster node should be specified with the {flag} flag."
                )
        return skins[0], skins[1]
    words = strings(args)
    if any("." in word for word in words):
        raise NotImplementedError("copySkinWeights of components")
    shapes = []
    for word in words:
        shape = first_shape(names.one(word)[0])
        if shape._is_shape:
            shapes.append(shape)
    if not shapes or "sourceSkin" in flags or "destinationSkin" in flags:
        raise RuntimeError(
            "A skinCluster node should be specified with the -destinationSkin/-ds flag."
        )
    if len(shapes) == 1 and flags.get("noMirror"):
        raise RuntimeError(
            "Must select a source and a destination skin, or components on a "
            "source and destination skin."
        )
    if len(shapes) > 2:
        raise NotImplementedError("copySkinWeights of several shapes")
    skins = []
    for shape in shapes:
        skin = deformer_of(wiring, shape, "skinCluster")
        if skin is None:
            shown = names.name(shape)
            raise RuntimeError(f"Skipping '{shown}' since it is not a skinned object.")
        skins.append(skin)
    return skins[0], skins[-1]


def _mirror_weights(wiring: Wiring, skin: Node, flags: dict[str, Any]) -> None:
    """Give the vertices on one side of a skin the weights of those across
    `mirrorMode`, from the positive side but with `mirrorInverse`. Each has
    one across, and so has each influence, by its label or its place."""
    axis = _MIRRORS[flags["mirrorMode"]]
    influences = _sources(wiring, skin, "ma")
    places = {}
    for index, joint in influences.items():
        world = world_matrix(wiring, joint, joint.paths[0])
        moved = multiply(skin.attr(f"bindPreMatrix[{index}]").value, world)
        if max(abs(a - b) for a, b in zip(moved, IDENTITY)) > 1e-9:
            raise NotImplementedError("copySkinWeights mirroring out of the bind pose")
        places[index] = list(world[12:15])
    kinds = _listed(flags.get(_BY, "closestJoint"))
    labels = {}
    if "label" in kinds:
        for index, joint in influences.items():
            labels[index] = _label(wiring, joint)
    across = {}
    for index in influences:
        for kind in kinds:
            found = _influence_across(places, labels, index, kind, axis)
            if found is not None:
                across[index] = found
                break
        else:
            log.warning(
                "Not all influences could be matched up using the selected "
                "association options. Weight transfer may be problematic near the "
                "unmatched influences."
            )
            raise RuntimeError("Error in remapping influence connections.")
    if len(set(across.values())) != len(across):
        raise NotImplementedError("copySkinWeights of influences with one across")
    for name in _shapes_of(wiring, skin) or []:
        if any(any(moved) for moved in tweaks(wiring.names.one(name)[0]).values()):
            raise NotImplementedError("copySkinWeights mirroring a tweaked mesh")
    spots = _world_points(wiring, skin)
    by_place = {}
    for vertex, spot in enumerate(spots):
        # The first of several vertices at one place gives its weights
        by_place.setdefault(tuple(round(value, 4) + 0.0 for value in spot), vertex)
    weights = _all_weights(skin)
    result = dict(weights)
    for vertex, spot in enumerate(spots):
        side = -spot[axis] if flags.get("mirrorInverse") else spot[axis]
        if side > -1e-6:
            continue
        mirrored = [-v if i == axis else v for i, v in enumerate(spot)]
        key = tuple(round(value, 4) + 0.0 for value in mirrored)
        if key not in by_place:
            raise NotImplementedError("copySkinWeights mirroring uneven sides")
        given = weights.get(by_place[key], {})
        result[vertex] = {across[index]: weight for index, weight in given.items()}
    _store(skin, result)


def _influence_across(
    places: dict[int, list[float]],
    labels: dict[int, tuple[int, int, str]],
    index: int,
    kind: str,
    axis: int,
) -> int | None:
    """The influence across a mirror plane from another, None with none."""
    if kind == "name":
        return index
    if kind == "label":
        side, label, other = labels[index]
        if not label:
            return None
        wanted = ({1: 2, 2: 1}.get(side, side), label, other)
        for found, told in labels.items():
            if told == wanted:
                return found
        return None
    mirrored = [-v if i == axis else v for i, v in enumerate(places[index])]
    reach = {}
    for found, place in places.items():
        reach[found] = _length([a - b for a, b in zip(place, mirrored)])
    nearest = min(reach, key=lambda found: reach[found])
    if reach[nearest] > 1e-3:
        raise NotImplementedError("copySkinWeights mirroring uneven influences")
    return nearest


def _label(wiring: Wiring, joint: Node) -> tuple[int, int, str]:
    """The side, type and own text of a joint's label, type 0 for none."""
    if joint.type != "joint":
        return 0, 0, ""
    label = int(_value(wiring, joint, "type"))
    # The text counts for the label of another type only
    other = str(_value(wiring, joint, "otherType")) if label == 18 else ""
    return int(_value(wiring, joint, "side")), label, other


def copy_skin_weights(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """Copy weights between skin clusters of meshes whose points are in the
    same places, vertex for vertex, influences matched by name, or from one
    side of a skin to the other."""
    handled = (
        "sourceSkin",
        "destinationSkin",
        "noMirror",
        "mirrorMode",
        "mirrorInverse",
        "surfaceAssociation",
        "influenceAssociation",
        "normalize",
    )
    check_flags("copySkinWeights", flags, handled)
    source, destination = _skins_named(wiring, args, flags)
    surface = flags.get("surfaceAssociation", "closestPoint")
    if surface not in ("closestPoint", "rayCast", "closestComponent"):
        raise RuntimeError(
            "Invalid surface association mode. Valid modes are closestPoint, "
            "rayCast and closestComponent."
        )
    if any(kind not in _ASSOCIATIONS for kind in _listed(flags.get(_BY))):
        raise RuntimeError(
            "Invalid influence association mode. Valid modes are closestJoint, "
            "oneToOne, label and name."
        )
    if flags.get("noMirror"):
        for flag in ("mirrorMode", "mirrorInverse"):
            if flags.get(flag):
                raise RuntimeError(
                    f"The {flag} flag can't be used with the noMirror flag."
                )
        if source is destination:
            raise RuntimeError(
                "The noMirror flag cannot be used when the source and destination "
                "skins are the same."
            )
    elif flags.get("mirrorMode", "XY") not in _MIRRORS:
        raise RuntimeError("Invalid mode. Valid modes are XY, YZ and XZ.")
    if surface == "rayCast":
        raise NotImplementedError("copySkinWeights by another surface association")
    if not flags.get("noMirror"):
        if source is not destination or "mirrorMode" not in flags:
            raise NotImplementedError("copySkinWeights mirroring to another skin")
        _mirror_weights(wiring, destination, flags)
        return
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
