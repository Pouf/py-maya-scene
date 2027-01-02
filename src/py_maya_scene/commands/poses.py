"""The poses that hold where nodes of the DAG stand, those skin clusters bind
to and `dagPose`. Measured in Maya 2022 and 2025."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Callable, Collection, NamedTuple, Sequence

from ..binary.scene_chunks import Xform
from .edits import default_name, named, set_attr
from .flags import check_flags, strings
from .node_edits import create_named
from .node_removal import check_delete, delete
from .nodes import is_a
from .rig import _value
from .transforms import Placement, rotation, world_matrix

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names


_NO_NODE = "Hierarchy must be specified or selected."


def pose_of(wiring: Wiring, node: Node) -> Node | None:
    """The bind pose of a skin cluster."""
    source = wiring.driver(node, "bp")
    return None if source is None else source.node


def _indices(wiring: Wiring, pose: Node) -> dict[Node, int]:
    """The members of a pose, each with its index."""
    return {source.node: i for i, source in wiring.sources(pose, "m").items()}


def member_of(wiring: Wiring, pose: Node, joint: Node) -> int | None:
    """The index of a member of a pose."""
    return _indices(wiring, pose).get(joint)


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


def xform_of(wiring: Wiring, joint: Node) -> Xform:
    """What a bind pose keeps of a joint."""
    placed = Placement(wiring, joint)
    v = placed.values
    orient = v.get("jointOrient", (0.0, 0.0, 0.0))
    inverse_scale = v.get("inverseScale", (1.0, 1.0, 1.0))
    compensates = joint.type != "joint" or bool(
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


def joining(wiring: Wiring, pose: Node | None, joints: list[Node]) -> list[Node]:
    """The nodes a bind pose takes for joints, each after the nodes above
    it, without those it has."""
    held = {} if pose is None else _indices(wiring, pose)
    members: dict[Node, None] = {}
    for joint in joints:
        above = [joint]
        while above[-1].parent is not None:
            above.append(above[-1].parent)
        for node in reversed(above):
            if node not in held:
                members[node] = None
    return list(members)


def posed(wiring: Wiring, node: Node) -> bool:
    """Whether a bind pose takes the matrix of a joint."""
    for _, source, _ in wiring.entries(node):
        if source.node is node and source.attribute == "bps":
            return True
    return False


def _bound(wiring: Wiring, node: Node) -> bool:
    """Whether a node is a member of a bind pose."""
    return any(pose.attr("bindPose").value for pose in poses_of(wiring, node))


def join(
    wiring: Wiring,
    pose: Node,
    members: list[Node],
    xforms: list[Xform],
    asked: Collection[Node],
    influence: bool = False,
    bind: bool = True,
) -> None:
    """Add nodes to a pose, with what it keeps of each. Those above the nodes
    `asked` are held without being posed. Only a `bind` pose takes the
    `bindPose` of joints. For a new `influence` Maya connects the bind pose of
    a joint that another pose takes too, and the message of a parent that
    joins with it."""
    names = wiring.names
    pose_name = names.name(pose)
    held = _indices(wiring, pose)
    if bind and not influence:
        # One member of another bind pose is enough for Maya to connect none
        bind = not any(_bound(wiring, node) for node in members)
    taken = {*pose.attr("members")._element_indices(), *held.values()}
    first = max(taken, default=-1) + 1

    def connect(source: str, plug: str) -> None:
        # The plugs of a new member are free
        wiring.connect(wiring.plug(source), wiring.plug(f"{pose_name}.{plug}"))

    for member, (node, xform) in enumerate(zip(members, xforms), first):
        held[node] = member
        name = names.name(node)
        world = world_matrix(wiring, node, node.paths[0])
        pose.attr(f"xformMatrix[{member}]")._store_data(xform)
        connect(f"{name}.message", f"members[{member}]")
        holder = f"{pose_name}.world"
        if node.parent is not None:
            holder = f"{pose_name}.members[{held[node.parent]}]"
            if influence and node.parent in members:
                holder = f"{names.name(node.parent)}.message"
        connect(holder, f"parents[{member}]")
        if node.attr("bindPose").spec is None or not bind:
            # The pose holds the matrix of a node with no bind pose of its own,
            # or whose own is that of another pose
            pose.attr(f"worldMatrix[{member}]")._store_data(world)
        else:
            node.attr("bindPose")._store_data(world)
            connect(f"{name}.bindPose", f"worldMatrix[{member}]")
    only_held = pose.attr("global")._element_values()
    for member, node in enumerate(members, first):
        only_held[member] = node not in asked
    told = [only_held.get(index, False) for index in range(first + len(members))]
    pose.attr("global")._replace_elements(told)


class _PosePlan(NamedTuple):
    """The bind pose a bind of joints uses, None for a new one, and the
    members it takes with what the pose keeps of each. A new one takes the
    place of those no skin cluster is bound to."""

    joints: list[Node]
    pose: Node | None
    members: list[Node]
    xforms: list[Xform]
    unused: list[Node]


def pose_plan(wiring: Wiring, joints: list[Node]) -> _PosePlan:
    """The bind pose of a skin cluster the joints are members of while they
    stand as it holds them, and what it or a new one takes. A pose takes each
    joint after the nodes above it, as Maya lists them."""
    poses: dict[Node, None] = {}
    for joint in joints:
        for pose in poses_of(wiring, joint):
            if wiring.taker(pose, "skinCluster") and _in_pose(wiring, pose, joints):
                poses[pose] = None
    if len(poses) > 1:
        raise NotImplementedError("skinCluster to joints of several bind poses")
    used = next(iter(poses), None)
    members = joining(wiring, used, joints)
    unused: dict[Node, None] = {}
    for node in members if used is None else joints:
        if node.attr("bindPose").spec is None:
            # A pose of what is above the joints alone stays
            continue
        for pose in poses_of(wiring, node):
            bind = pose.attr("bindPose").value
            if bind and not wiring.taker(pose, "skinCluster"):
                unused[pose] = None
    if len(unused) > (used is None):
        # Maya takes one or the other
        raise NotImplementedError("skinCluster to joints of several bind poses")
    if any(pose.locked or pose.is_referenced for pose in unused):
        raise NotImplementedError("skinCluster to joints of a locked bind pose")
    if unused:
        check_delete(wiring, list(unused))
    xforms = [xform_of(wiring, node) for node in members]
    return _PosePlan(joints, used, members, xforms, list(unused))


def _in_pose(wiring: Wiring, pose: Node, joints: list[Node]) -> bool:
    """Whether the joints a pose holds stand where it has them."""
    for joint in joints:
        member = member_of(wiring, pose, joint)
        if member is None:
            continue
        if not stands(wiring, joint, _value(wiring, pose, f"worldMatrix[{member}]")):
            return False
    return True


def stands(wiring: Wiring, joint: Node, held: list[float]) -> bool:
    """Whether a joint stands where a matrix has it."""
    world = world_matrix(wiring, joint, joint.paths[0])
    return max(abs(a - b) for a, b in zip(held, world)) < 1e-6


def bind_pose(names: Names, wiring: Callable[[], Wiring], plan: _PosePlan) -> Node:
    """The bind pose of the plan, with its members, made when it has none."""
    pose = plan.pose
    if pose is None:
        name = default_name(names, "bindPose")
        if plan.unused:
            told = tuple(names.name(unused) for unused in plan.unused)
            delete(names.scene, wiring(), told, {})
        pose = create_named(names, wiring, "dagPose", name)
    join(wiring(), pose, plan.members, plan.xforms, plan.joints)
    if plan.pose is None:
        set_attr(wiring(), (f"{names.name(pose)}.bindPose", True), {})
    return pose


def _under(node: Node) -> list[Node]:
    """A transform with the transforms under it, each before its own."""
    found = [node]
    for child in node.children:
        if is_a(child, "transform"):
            found += _under(child)
    return found


def poses_of(wiring: Wiring, node: Node) -> list[Node]:
    """The poses a node is a member of."""
    found = []
    for _, source, destination in wiring.entries(node):
        if source.node is node and destination.node.type == "dagPose":
            if destination.attribute.startswith("m["):
                found.append(destination.node)
    return found


def _ask(wiring: Wiring, node: Node, flags: dict[str, Any]) -> Any:
    check_flags("dagPose", flags, ("query", "bindPose", "members"))
    names = wiring.names
    if flags.get("bindPose") and not flags.get("members"):
        if node.type == "dagPose":
            raise RuntimeError(_NO_NODE)
        bound: list[str] = []
        above: Node | None = node
        while above is not None:
            for pose in poses_of(wiring, above):
                if pose.attr("bindPose").value and names.name(pose) not in bound:
                    bound.append(names.name(pose))
            above = above.parent
        return bound or None
    if node.type != "dagPose" or set(flags) != {"query", "members"}:
        raise NotImplementedError(f"dagPose -query of {node.name} with {sorted(flags)}")
    members = []
    for index, source in sorted(wiring.sources(node, "m").items()):
        if not _value(wiring, node, f"global[{index}]"):
            members.append(names.name(source.node))
    return members or None


def dag_pose(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Any:
    """Saves where the nodes of a hierarchy stand in a new pose, or with
    `selection` only those named, what is above them held. With `query`, the
    bind poses of a node and of those above it, or the members of a pose."""
    words = strings(args)
    if not words:
        raise RuntimeError(_NO_NODE)
    found = [names.one(word)[0] for word in words]
    if flags.get("query"):
        if len(found) > 1:
            raise NotImplementedError("dagPose -query of several nodes")
        return _ask(wiring(), found[0], flags)
    check_flags("dagPose", flags, ("save", "selection", "bindPose", "name"))
    if not flags.get("save"):
        raise NotImplementedError("dagPose without save or query")
    for node in found:
        if not is_a(node, "transform"):
            raise NotImplementedError(f"dagPose of {node.name}")
    asked = found
    if not flags.get("selection"):
        asked = []
        for node in found:
            while node.parent is not None:
                node = node.parent
            asked += _under(node)
    members = joining(wiring(), None, asked)
    xforms = [xform_of(wiring(), node) for node in members]
    default = "bindPose" if flags.get("bindPose") else "dagPose"
    name = named(names, flags, default)
    pose = create_named(names, wiring, "dagPose", name)
    join(wiring(), pose, members, xforms, asked, bind=bool(flags.get("bindPose")))
    if flags.get("bindPose"):
        set_attr(wiring(), (f"{names.name(pose)}.bindPose", True), {})
    return names.name(pose)
