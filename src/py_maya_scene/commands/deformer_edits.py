"""Blend shapes made on a mesh with no history, their weights changed and
targets added, with the nodes, records and connections Maya makes.
Measured in Maya 2022 and 2025 on `rig`."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any, Callable

from ..binary import geometry as geo
from ..resolvers.file_attributes import maya_year
from .connections import in_component_sets
from .constraint_edits import _leaf
from .edits import ALIAS_FLAGS, add_attr, connect_attr, named, next_name, set_attr
from .flags import check_flags, pairs, strings
from .geometry import _shape_named, points, topology
from .node_edits import create_named
from .nodes import _intermediate
from .transforms import (
    IDENTITY,
    point,
    product,
    rotation,
    scaling,
    split,
    translation,
    world_matrix,
    write,
)

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

_HANDLED = (
    "name",
    "origin",
    "topologyCheck",
    "frontOfChain",
    "automatic",
    "edit",
    "weight",
    "target",
)


def blend_shape(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> list[str] | None:
    """Make a blend shape of the last mesh to the others, or with `edit`
    set weights and add targets."""
    check_flags("blendShape", flags, _HANDLED)
    words = strings(args)
    if flags.get("edit"):
        (word,) = words
        node, _ = names.one(word)
        if node.type != "blendShape":
            raise NotImplementedError(f"blendShape edit of {word}")
        _edit(wiring(), node, flags)
        return None
    if len(words) < 2:
        raise NotImplementedError("blendShape of the selection")
    base = _mesh(wiring(), words[-1])
    targets = [_mesh(wiring(), word) for word in words[:-1]]
    count = _count(wiring(), base)
    if flags.get("topologyCheck", True):
        for target in targets:
            if _count(wiring(), target) != count:
                raise NotImplementedError(
                    f"blendShape of {target.name}, another topology"
                )
    return [_make(names, wiring, base, targets, flags)]


def _mesh(wiring: Wiring, word: str) -> Node:
    node, _ = _shape_named(wiring.names, word)
    if node.type != "mesh":
        raise NotImplementedError(f"blendShape of {word}, no mesh")
    return node


def _count(wiring: Wiring, node: Node) -> int:
    return len(topology(wiring, node).points) // 3


def _alias(node: Node) -> str:
    """The name Maya gives a target's weight, its transform's."""
    holder = node.parent if node._is_shape and node.parent is not None else node
    return _leaf(holder.name)


def _make(
    names: Names,
    wiring: Callable[[], Wiring],
    base: Node,
    targets: list[Node],
    flags: dict[str, Any],
) -> str:
    scene = names.scene
    name = _deformer_name(names, flags, "blendShape")
    front = bool(flags.get("frontOfChain"))
    origin = str(flags.get("origin", "local"))
    if origin not in ("local", "world"):
        raise NotImplementedError(f"blendShape with origin {origin}")
    node, _ = deformed(names, wiring, "blendShape", name, base, front=front)
    name = names.name(node)
    add_attr(scene, names, {}, (name,), ALIAS_FLAGS)
    if flags.get("topologyCheck") is False:
        set_attr(wiring(), (f"{name}.topologyCheck", False), {})
    if origin == "world":
        set_attr(wiring(), (f"{name}.origin", 0), {})
    for index, target in enumerate(targets):
        _add_target(wiring(), node, target, index)
    return name


def _targets(wiring: Wiring, node: Node) -> dict[int, Node]:
    """The target shapes of a blend shape by weight index."""
    found = {}
    for _, source, destination in wiring.entries(node):
        attribute = destination.attribute
        if destination.node is node and attribute.startswith("it[0].itg["):
            index = int(attribute[len("it[0].itg[") :].partition("]")[0])
            found[index] = source.node
    return found


def _add_target(wiring: Wiring, node: Node, target: Node, index: int) -> None:
    """Connect a target at full weight, with its weight at 0, its alias and
    its place in the target directory."""
    names = wiring.names
    name = names.name(node)
    plug = f"{name}.inputTarget[0].inputTargetGroup[{index}].inputTargetItem[6000]"
    source = f"{names.name(target)}.worldMesh[0]"
    connect_attr(names.scene, wiring, (source, f"{plug}.inputGeomTarget"), {})
    set_attr(wiring, (f"{name}.weight[{index}]", 0.0), {})
    set_attr(wiring, (f"{name}.parentDirectory[{index}]", 0), {})
    known = _targets(wiring, node)
    node.attr("tgdt[0].cid")._store_data(sorted(known), "Int32Array")
    pairs = node._record.aliases()
    used = set(pairs[0::2])
    alias = _alias(target)
    number = 0
    while alias in used:
        number += 1
        alias = f"{_alias(target)}{number}"
    pairs += [alias, f"weight[{index}]"]
    names.scene._set_aliases(node, pairs)


def _edit(wiring: Wiring, node: Node, flags: dict[str, Any]) -> None:
    names = wiring.names
    name = names.name(node)
    given = flags.get("target")
    shape = None
    place = 0
    if given is not None:
        # A target is checked before a weight is set
        base, index, target, weight = given
        if float(weight) != 1.0:
            raise NotImplementedError("blendShape in-between targets")
        shape = _mesh(wiring, str(target))
        place = int(index)
        if place in _targets(wiring, node):
            raise NotImplementedError("blendShape target over a target")
        output = _mesh(wiring, str(base))
        if _count(wiring, shape) != _count(wiring, output):
            raise NotImplementedError(f"blendShape of {target}, another topology")
    for index, value in pairs(flags.get("weight")):
        set_attr(wiring, (f"{name}.weight[{int(index)}]", float(value)), {})
    if shape is not None:
        _add_target(wiring, node, shape, place)


def _deformer_name(names: Names, flags: dict[str, Any], default: str) -> str:
    """The name of a deformer, which Maya refuses when it starts with a
    digit or holds a character it would not turn into `_`."""
    given = str(flags.get("name") or "")
    if re.search(r"[^A-Za-z0-9_: -]", given) or given[:1].isdigit():
        raise RuntimeError("Invalid deformer name was specified.")
    return named(names, flags, default)


def deformed(
    names: Names,
    wiring: Callable[[], Wiring],
    kind: str,
    name: str,
    shape: Node,
    between: Callable[[Node], None] | None = None,
    front: bool = False,
) -> tuple[Node, Node]:
    """A deformer made on a mesh with no history, then the original shape
    that takes the mesh's data, connected as Maya connects them. `between`
    makes what Maya makes between the two, a cluster's handle. On a mesh
    other deformers deform, it goes after them, or before them with
    `front`, and takes their original shape."""
    if _intermediate(shape):
        raise RuntimeError("No deformable objects selected.")
    chain = _chain(wiring(), shape)
    if chain is not None:
        return _stacked(names, wiring, kind, name, shape, chain, between, front)
    holder = shape.parent
    if holder is None:
        raise NotImplementedError(f"{kind} of {shape.name}, with no transform")
    if len(shape.paths) > 1:
        # The original shape cannot be made under an instance
        raise NotImplementedError(f"{kind} of {shape.name}, an instance")
    if in_component_sets(wiring(), shape):
        # Maya sorts the components of the original shape in nodes of their own
        raise NotImplementedError(f"{kind} of {shape.name}, with components in a set")
    scene = names.scene
    node = create_named(names, wiring, kind, name)
    stem = f"{shape.name.rpartition('|')[2]}Orig"
    orig_name = stem if not scene._names().get(stem) else next_name(scene, stem)
    orig = create_named(names, wiring, "mesh", orig_name, names.name(holder))
    if between is not None:
        between(node)
    scene._copy_records(orig, shape)
    scene._drop_mesh(shape)
    orig_plug = names.name(orig)
    set_attr(wiring(), (f"{orig_plug}.intermediateObject", True), {})
    node_name = names.name(node)
    for source, destination in (
        (f"{orig_plug}.worldMesh[0]", f"{node_name}.input[0].inputGeometry"),
        (f"{node_name}.outputGeometry[0]", f"{names.name(shape)}.inMesh"),
        (f"{orig_plug}.outMesh", f"{node_name}.originalGeometry[0]"),
    ):
        connect_attr(scene, wiring(), (source, destination), {})
    return node, orig


# Deformers a new one can go after or before
_DEFORMERS = ("skinCluster", "blendShape", "cluster", "deltaMush", "ffd")


def _chain(wiring: Wiring, shape: Node) -> tuple[Node, Node, Node] | None:
    """The original shape, the first and the last deformer of the chain of
    deformers that makes a mesh's geometry, None for a mesh with no history."""
    driver = None
    for _, source, destination in wiring.entries(shape):
        if destination.node is shape and destination.attribute in ("i", "inMesh"):
            driver = source
    if driver is None:
        return None
    last = current = driver.node
    while True:
        if current.type not in _DEFORMERS:
            raise NotImplementedError(
                f"a deformer on {shape.name}, under a {current.type}"
            )
        feeding = None
        for _, source, destination in wiring.entries(current):
            if destination.node is current and destination.attribute.startswith(
                ("ip[0].ig", "input[0].inputGeometry")
            ):
                feeding = source.node
        if feeding is None:
            raise NotImplementedError(f"a deformer on {shape.name}, fed by nothing")
        if feeding.type == "mesh":
            return feeding, current, last
        current = feeding


def rest_shape(wiring: Wiring, shape: Node) -> Node:
    """The shape that holds a mesh's points before its deformers move them."""
    chain = _chain(wiring, shape)
    return shape if chain is None else chain[0]


def _stacked(
    names: Names,
    wiring: Callable[[], Wiring],
    kind: str,
    name: str,
    shape: Node,
    chain: tuple[Node, Node, Node],
    between: Callable[[Node], None] | None,
    front: bool,
) -> tuple[Node, Node]:
    orig, first, last = chain
    scene = names.scene
    taker = first if front else shape
    plug = "input[0].inputGeometry" if front else "inMesh"
    fed = None
    for position, _, destination in wiring().entries(taker):
        if destination.node is taker and destination.attribute in _TAKEN:
            fed = wiring().record(position)
            if fed is None:
                raise NotImplementedError(f"a deformer on {shape.name}, fed by Maya")
            break
    node = create_named(names, wiring, kind, name)
    if between is not None:
        between(node)
    node_name, orig_name = names.name(node), names.name(orig)
    # What fed the mesh, or the first deformer, feeds the new one in its
    # place, which keeps the order Maya lists its neighbour's plugs in
    if fed is not None:
        scene._rewire(fed, fed.source, f"{node_name}.ip[0].ig")
    for plugs in (
        (f"{node_name}.outputGeometry[0]", f"{names.name(taker)}.{plug}"),
        (f"{orig_name}.outMesh", f"{node_name}.originalGeometry[0]"),
    ):
        connect_attr(scene, wiring(), plugs, {})
    return node, orig


# The plugs a deformer's output geometry goes into, on a mesh and on a deformer
_TAKEN = ("i", "inMesh", "ip[0].ig", "input[0].inputGeometry")


def cluster(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> tuple[Node, list[str]]:
    """A cluster of a mesh with no history, or of some of its vertices, with
    its handle at the middle of their box, and the node it selects."""
    check_flags("cluster", flags, ("name", "relative", "envelope"))
    words = strings(args)
    if len(words) != 1:
        raise NotImplementedError("cluster of several objects or of the selection")
    base, _, component = words[0].partition(".")
    shape = _mesh(wiring(), base)
    count = _count(wiring(), shape)
    vertices = list(range(count))
    if component:
        if not (component.startswith("vtx[") and component.endswith("]")):
            raise NotImplementedError(f"cluster of {words[0]}")
        low, _, high = component[4:-1].partition(":")
        vertices = list(range(int(low), int(high or low) + 1))
        if vertices[-1] >= count:
            raise ValueError(f"No object matches name: {words[0]}")
    holder = shape.parent
    if holder is None:
        raise NotImplementedError(f"cluster of {shape.name}, with no transform")
    place = world_matrix(wiring(), holder, holder.paths[0])
    # Maya holds the points of meshes as 32 bit floats, `.ma` with fewer digits
    local = points(wiring(), rest_shape(wiring(), shape), single=True)
    found = [point(list(local[vertex]), place) for vertex in vertices]
    middle = [
        (min(p[a] for p in found) + max(p[a] for p in found)) / 2 for a in range(3)
    ]
    scene = names.scene
    linear = scene.units.size("linear")
    shown = [v / linear for v in middle]
    name = _deformer_name(names, flags, "cluster")
    made: dict[str, Node] = {}

    def handle(node: Node) -> None:
        transform = create_named(
            names, wiring, "transform", f"{names.name(node)}Handle"
        )
        made["transform"] = transform
        transform_name = names.name(transform)
        set_attr(wiring(), (f"{transform_name}.rotatePivot", *shown), {})
        set_attr(wiring(), (f"{transform_name}.scalePivot", *shown), {})
        handle_shape = create_named(
            names,
            wiring,
            "clusterHandle",
            f"{names.name(node)}HandleShape",
            transform_name,
        )
        made["shape"] = handle_shape
        shape_name = names.name(handle_shape)
        set_attr(wiring(), (f"{shape_name}.isHistoricallyInteresting", 0), {})
        set_attr(wiring(), (f"{shape_name}.visibility",), {"keyable": False})
        set_attr(wiring(), (f"{shape_name}.origin", *shown), {})

    node, orig = deformed(names, wiring, "cluster", name, shape, handle)
    name = names.name(node)
    if component:
        tag = name
        set_attr(
            wiring(),
            (f"{name}.input[0].componentTagExpression", tag),
            {"type": "string"},
        )
        index = max(orig.attr("gtag")._element_indices(), default=-1) + 1
        orig_name = names.name(orig)
        set_attr(
            wiring(), (f"{orig_name}.gtag[{index}].gtagnm", tag), {"type": "string"}
        )
        orig.attr(f"gtag[{index}].gtagcmp")._store_data([component], "componentList")
    node.attr("geomMatrix[0]")._store_data(place)
    if flags.get("relative"):
        set_attr(wiring(), (f"{name}.relative", True), {})
    if flags.get("envelope") is not None:
        set_attr(wiring(), (f"{name}.envelope", float(flags["envelope"])), {})
    transform, handle_shape = made["transform"], made["shape"]
    for source, destination in (
        (f"{names.name(transform)}.worldMatrix[0]", f"{name}.matrix"),
        (f"{names.name(handle_shape)}.clusterTransforms[0]", f"{name}.clusterXforms"),
    ):
        connect_attr(scene, wiring(), (source, destination), {})
    return transform, [name, names.name(transform)]


# Deformers `deformer -type` makes and the flags of their own command
_MUSH_VALUES = ("smoothingIterations", "smoothingStep", "pinBorderVertices")


def delta_mush(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    command: str = "deltaMush",
) -> list[str]:
    """A delta mush on a mesh with no history, its values those given."""
    handled = (
        ("name", "type", *_MUSH_VALUES)
        if command == "deformer"
        else ("name", *_MUSH_VALUES)
    )
    check_flags(command, flags, handled)
    if command == "deformer" and flags.get("type") != "deltaMush":
        raise NotImplementedError(f"deformer of the type {flags.get('type')}")
    words = strings(args)
    if len(words) != 1:
        raise NotImplementedError(f"{command} of several objects or of the selection")
    shape = _mesh(wiring(), words[0])
    name = _deformer_name(names, flags, "deltaMush")
    node, _ = deformed(names, wiring, "deltaMush", name, shape)
    name = names.name(node)
    for flag in _MUSH_VALUES:
        if flags.get(flag) is not None:
            set_attr(wiring(), (f"{name}.{flag}", flags[flag]), {})
    return [name]


def deformer_query(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """With `geometry`, the shapes a deformer gives their geometry."""
    check_flags("deformer", flags, ("query", "geometry"))
    if not flags.get("geometry"):
        raise NotImplementedError(f"deformer query of {sorted(flags)}")
    (word,) = strings(args)
    node, _ = wiring.names.one(word)
    shapes = []
    for _, source, destination in wiring.entries(node):
        if source.node is node and source.attribute.startswith(
            ("og[", "outputGeometry[")
        ):
            shapes.append(wiring.names.name(_deformed_shape(wiring, destination.node)))
    return shapes or None


def _deformed_shape(wiring: Wiring, node: Node) -> Node:
    """The shape a deformer's output reaches, down the deformers after it."""
    while node.type in _DEFORMERS:
        following = None
        for _, source, destination in wiring.entries(node):
            if source.node is node and source.attribute.startswith(
                ("og[", "outputGeometry[")
            ):
                following = destination.node
        if following is None:
            break
        node = following
    return node


_LATTICE_FLAGS = (
    "name",
    "divisions",
    "ldivisions",
    "objectCentered",
    "outsideLattice",
    "ignoreSelected",
    "scale",
    "rotation",
)


def lattice(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> tuple[Node, list[str]]:
    """A lattice and its base deforming a mesh with no history, or nothing,
    around the mesh's box with `objectCentered`, at the origin otherwise.
    Returns the lattice to select and the nodes Maya names."""
    check_flags("lattice", flags, _LATTICE_FLAGS)
    words = strings(args)
    if len(words) > 1:
        raise NotImplementedError("lattice of several objects")
    divisions = [int(v) for v in flags.get("divisions", (2, 5, 2))]
    reach = [int(v) for v in flags.get("ldivisions", (2, 2, 2))]
    if min(divisions) < 2:
        raise NotImplementedError("lattice with fewer than 2 divisions")
    shape = _mesh(wiring(), words[0]) if words else None
    box = list(IDENTITY)
    if shape is not None and flags.get("objectCentered"):
        holder = shape.parent
        if holder is None:
            raise NotImplementedError(f"lattice of {shape.name}, with no transform")
        local = points(wiring(), rest_shape(wiring(), shape), single=True)
        low = [min(p[a] for p in local) for a in range(3)]
        high = [max(p[a] for p in local) for a in range(3)]
        middle = [(a + b) / 2 for a, b in zip(low, high)]
        size = [b - a for a, b in zip(low, high)]
        place = world_matrix(wiring(), holder, holder.paths[0])
        box = product(scaling(*size), translation(*middle), place)
    shaping = list(IDENTITY)
    if flags.get("scale") is not None or flags.get("rotation") is not None:
        if flags.get("objectCentered"):
            raise NotImplementedError(
                "lattice around an object with a scale or rotation"
            )
        scale = [float(v) for v in flags.get("scale", (1, 1, 1))]
        turn = [math.radians(float(v)) for v in flags.get("rotation", (0, 0, 0))]
        shaping = product(scaling(*scale), rotation(turn))
    scene = names.scene
    name = _deformer_name(names, flags, "ffd")
    made: dict[str, Node] = {}

    def frames(node: Node) -> None:
        stem = names.name(node)
        for kind, part, matrix in (
            ("lattice", "Lattice", product(box, shaping)),
            ("baseLattice", "Base", box),
        ):
            transform = create_named(names, wiring, "transform", f"{stem}{part}")
            if matrix != IDENTITY:
                write(wiring(), transform, split(matrix, 0))
            made[part] = create_named(
                names, wiring, kind, f"{stem}{part}Shape", names.name(transform)
            )
            made[part + "Transform"] = transform
        lattice_name = names.name(made["Lattice"])
        set_attr(wiring(), (f"{lattice_name}.visibility",), {"keyable": False})
        for axis, count in zip("stu", divisions):
            set_attr(wiring(), (f"{lattice_name}.{axis}Divisions", count), {})
        grid = []
        s, t, u = divisions
        for k in range(u):
            for j in range(t):
                for i in range(s):
                    grid += [
                        i / (s - 1) - 0.5,
                        j / (t - 1) - 0.5,
                        k / (u - 1) - 0.5,
                        1.0,
                    ]
        scene._set_geometry(made["Lattice"], geo.Lattice((s, t, u), grid))
        base_name = names.name(made["Base"])
        set_attr(wiring(), (f"{base_name}.isHistoricallyInteresting", 0), {})
        set_attr(wiring(), (f"{base_name}.visibility",), {"keyable": False})

    if shape is None:
        node = create_named(names, wiring, "ffd", name)
        frames(node)
    else:
        node, _ = deformed(names, wiring, "ffd", name, shape, frames)
    name = names.name(node)
    set_attr(wiring(), (f"{name}.local", True), {})
    if flags.get("outsideLattice"):
        set_attr(wiring(), (f"{name}.outsideLattice", int(flags["outsideLattice"])), {})
    for axis, count in zip("STU", reach):
        if count != 2:
            set_attr(wiring(), (f"{name}.localInfluence{axis}", count), {})
    for source, destination in (
        (
            f"{names.name(made['Lattice'])}.worldMatrix[0]",
            f"{name}.deformedLatticeMatrix",
        ),
        (
            f"{names.name(made['Lattice'])}.latticeOutput",
            f"{name}.deformedLatticePoints",
        ),
        (f"{names.name(made['Base'])}.worldMatrix[0]", f"{name}.baseLatticeMatrix"),
    ):
        connect_attr(scene, wiring(), (source, destination), {})
    lattice_transform = made["LatticeTransform"]
    base_transform = made["BaseTransform"]
    return lattice_transform, [
        name,
        names.name(lattice_transform),
        names.name(base_transform),
    ]


def _deformers(wiring: Wiring, shape: Node) -> tuple[Node, list[Node]]:
    """The original shape of a mesh's chain of deformers and the deformers
    from the first to the last."""
    chain = _chain(wiring, shape)
    if chain is None:
        raise RuntimeError(f"{shape.name} has no deformers.")
    orig, first, last = chain
    found = [last]
    while found[-1] is not first:
        for _, source, destination in wiring.entries(found[-1]):
            if destination.node is found[-1] and destination.attribute in _TAKEN:
                found.append(source.node)
                break
    return orig, found[::-1]


def reorder_deformers(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """Put the second deformer just before the first in the chain of the
    mesh given, the plugs between them rewritten in place."""
    check_flags("reorderDeformers", flags, ())
    words = strings(args)
    if len(words) != 3:
        raise NotImplementedError(
            "reorderDeformers of other than two deformers and a mesh"
        )
    shape = _mesh(wiring(), words[2])
    orig, order = _deformers(wiring(), shape)
    picked = [names.one(word)[0] for word in words[:2]]
    if any(node not in order for node in picked):
        raise RuntimeError("The deformers are not on the same geometry.")
    if order.index(picked[1]) < order.index(picked[0]):
        # A deformer before the other already stays, Maya 2022 says so
        if maya_year(names.scene.version) <= 2022:
            raise RuntimeError("Maya command error")
        return
    # Maya puts the second deformer just before the first
    order.remove(picked[1])
    order.insert(order.index(picked[0]), picked[1])
    scene = names.scene
    feeds = [f"{scene._stored_name(orig, orig.path)}.w"]
    for node in order:
        feeds.append(f"{names.name(node)}.og[0]")
    for taker, source in zip([*order, shape], feeds):
        for position, _, destination in wiring().entries(taker):
            if destination.node is taker and destination.attribute in _TAKEN:
                record = wiring().record(position)
                if record is None:
                    raise NotImplementedError(
                        f"reorderDeformers on {shape.name}, fed by Maya"
                    )
                scene._rewire(record, source, record.destination)
                break
