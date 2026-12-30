"""Deformers made on meshes, curves, surfaces and lattices, their weights
changed and targets added, with the nodes, records and connections Maya
makes. Measured in Maya 2022 and 2025 on `rig` and `points`."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any, Callable

from ..binary import geometry as geo
from ..binary.scene_chunks import float32
from ..dag_paths import parent_path
from ..resolvers.file_attributes import maya_year
from ..units import round_half_away
from .boxes import named_corners, shape_corners
from .component_names import component_texts
from .components import (
    component_of,
    components,
    counts_of,
    point_numbers,
    points_named,
)
from .connections import in_component_sets, instanced
from .constraint_edits import _leaf
from .edits import ALIAS_FLAGS, add_attr, connect_attr, named, rename, set_attr
from .flags import check_flags, pairs, single, strings
from .geometry import (
    DEFORMERS,
    POINTS,
    _shape_named,
    add_tag,
    deformed_shapes,
    element,
    geometry_input,
    geometry_into,
    geometry_outputs,
    history,
    shown,
    stored,
    tweaks,
)
from .names import in_namespace
from .node_edits import create_named
from .nodes import _intermediate, is_a
from .transforms import (
    IDENTITY,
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
    from .connections import Plug, Wiring
    from .names import Names
    from .transforms import Matrix

_HANDLED = (
    "name",
    "origin",
    "topologyCheck",
    "frontOfChain",
    "automatic",
    "edit",
    "weight",
    "target",
    "inBetween",
    "inBetweenType",
)


def blend_shape(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> list[str] | None:
    """Make a blend shape of the last shape to the others, or with `edit`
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
    base = _deformable(wiring(), words[-1])
    targets = [_deformable(wiring(), word) for word in words[:-1]]
    if flags.get("topologyCheck", True):
        for target in targets:
            if not _match(wiring(), target, base):
                raise NotImplementedError(
                    f"blendShape of {target.name}, another topology"
                )
    return [_make(names, wiring, base, targets, flags)]


# The plugs a shape gives a deformer its geometry through, the one to deform
# and the one before any deformer, by shape type
_GIVES = {
    "mesh": ("worldMesh[0]", "outMesh"),
    "nurbsCurve": ("worldSpace[0]", "local"),
    "nurbsSurface": ("worldSpace[0]", "local"),
    "lattice": ("worldLattice[0]", "latticeOutput"),
}


def _deformable(wiring: Wiring, word: str) -> Node:
    """The shape with points a word names."""
    node, _ = _shape_named(wiring.names, word)
    if node.type not in _GIVES:
        raise NotImplementedError(f"a deformer on {word}, a {node.type}")
    return node


def _match(wiring: Wiring, target: Node, base: Node) -> bool:
    """Whether a target has as many points as the shape it goes on."""
    if target.type != base.type:
        raise RuntimeError(
            f"Target {target.name} does not match with base {base.name}."
        )
    counts = [counts_of(wiring, node, POINTS[node.type]) for node in (target, base)]
    return counts[0] == counts[1]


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
    feeding = wiring().into(node.attr("ip[0].ig"))
    if feeding is not None and feeding[1].node.type in DEFORMERS:
        set_attr(wiring(), (f"{name}.deformationOrder", 1), {})
    if not flags.get("inBetween"):
        for index, target in enumerate(targets):
            _add_target(wiring(), node, target, index)
        return name
    # One weight goes through the targets, the last one at 1
    relative = _relative(flags)
    _add_target(wiring(), node, targets[-1], 0)
    for index, target in enumerate(targets[:-1]):
        item = _item((index + 1) / len(targets))
        _add_between(wiring(), node, target, (0, item), relative)
    return name


def _relative(flags: dict[str, Any]) -> bool:
    """Whether `inBetweenType` makes a target relative to the next one."""
    kind = str(flags.get("inBetweenType", "absolute"))
    if kind not in ("absolute", "relative"):
        raise RuntimeError("Invalid parameter for -ibt/-inBetweenType flag.")
    return kind == "relative"


def _item(weight: float) -> int:
    """The element a target at a weight has among those of its group."""
    return 5000 + round_half_away(weight * 1000)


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
    source = f"{names.name(target)}.{_GIVES[target.type][0]}"
    connect_attr(names.scene, wiring, (source, f"{plug}.inputGeomTarget"), {})
    set_attr(wiring, (f"{name}.weight[{index}]", 0.0), {})
    set_attr(wiring, (f"{name}.parentDirectory[{index}]", 0), {})
    # A target whose mesh is gone keeps its place
    listed = list(node.attr("tgdt[0].cid").value or [])
    if index not in listed:
        node.attr("tgdt[0].cid")._store_data([*listed, index], "Int32Array")
    pairs = node._record.aliases()
    if f"weight[{index}]" in pairs:
        at = pairs.index(f"weight[{index}]")
        del pairs[at - 1 : at + 1]
    else:
        at = len(pairs) + 1
    used = set(pairs[0::2])
    alias = _alias(target)
    number = 0
    while alias in used:
        number += 1
        alias = f"{_alias(target)}{number}"
    pairs[at - 1 : at - 1] = [alias, f"weight[{index}]"]
    names.scene._set_aliases(node, pairs)


def _add_between(
    wiring: Wiring, node: Node, target: Node, place: tuple[int, int], relative: bool
) -> None:
    """Connect a target the weight goes through, named after the target at
    full weight and its own weight."""
    names = wiring.names
    name = names.name(node)
    index, item = place
    group = f"{name}.inputTarget[0].inputTargetGroup[{index}]"
    source = f"{names.name(target)}.{_GIVES[target.type][0]}"
    plug = f"{group}.inputTargetItem[{item}].inputGeomTarget"
    connect_attr(names.scene, wiring, (source, plug), {})
    info = f"{name}.inbetweenInfoGroup[{index}].inbetweenInfo[{item}]"
    if relative:
        set_attr(wiring, (f"{info}.inbetweenTargetType", 1), {})
    pairs = node._record.aliases()
    alias = pairs[pairs.index(f"weight[{index}]") - 1]
    text = f"{alias}_{(item - 5000) / 1000:g}"
    set_attr(wiring, (f"{info}.inbetweenTargetName", text), {"type": "string"})
    for number, value in enumerate((0.0, 0.2, 0.5, 1.0)):
        point = f"{info}.interpolationCurve[{number}]"
        set_attr(wiring, (point, value, value), {"type": "float2"})


def _between_place(
    wiring: Wiring, node: Node, index: int, weight: float
) -> tuple[int, int]:
    """Where a target goes that is not at full weight."""
    item = _item(weight)
    if abs(weight * 1000 + 5000 - item) > 1e-4:
        raise RuntimeError("Blend shape weights can have only three decimal places.")
    if f"weight[{index}]" not in node._record.aliases():
        raise NotImplementedError(f"an in-between of no target {index} of {node.name}")
    if item in node.attr(f"it[0].itg[{index}].iti")._element_indices():
        raise NotImplementedError(f"two targets of {node.name} at {weight:g}")
    return index, item


def _edit(wiring: Wiring, node: Node, flags: dict[str, Any]) -> None:
    names = wiring.names
    name = names.name(node)
    given = flags.get("target")
    relative = _relative(flags)
    shape = None
    place = 0
    between = None
    if given is not None:
        # A target is checked before a weight is set
        base, index, target, weight = given
        shape = _deformable(wiring, str(target))
        place = int(index)
        if flags.get("inBetween") or float(weight) != 1.0:
            between = _between_place(wiring, node, place, float(weight))
        elif place in _targets(wiring, node):
            raise NotImplementedError("blendShape target over a target")
        output = _deformable(wiring, str(base))
        if not _match(wiring, shape, output):
            raise NotImplementedError(f"blendShape of {target}, another topology")
    for index, value in pairs(flags.get("weight")):
        set_attr(wiring, (f"{name}.weight[{int(index)}]", float(value)), {})
    if shape is not None and between is not None:
        _add_between(wiring, node, shape, between, relative)
    elif shape is not None:
        _add_target(wiring, node, shape, place)


def _deformer_name(names: Names, flags: dict[str, Any], default: str) -> str:
    """The name of a deformer, which Maya refuses when it starts with a
    digit or holds a character it would not turn into `_`."""
    given = str(flags.get("name") or "")
    if re.search(r"[^A-Za-z0-9_: -]", given) or given[:1].isdigit():
        raise RuntimeError("Invalid deformer name was specified.")
    return named(names, flags, default)


def _check_deformed(
    wiring: Wiring, kind: str, shape: Node
) -> tuple[Node, list[Plug]] | None:
    """What `_chain` tells of a shape, refused for one no deformer goes on."""
    if _intermediate(shape):
        raise RuntimeError("No deformable objects selected.")
    chain = _chain(wiring, shape)
    if chain is not None:
        if shape.type != "mesh" and tweaks(shape):
            # Maya makes a node of the tweaks
            raise NotImplementedError(
                f"{kind} of {shape.name}, whose points were moved"
            )
        return chain
    if shape.parent is None:
        raise NotImplementedError(f"{kind} of {shape.name}, with no transform")
    if len(shape.paths) > 1:
        # The original shape cannot be made under an instance
        raise NotImplementedError(f"{kind} of {shape.name}, an instance")
    if in_component_sets(wiring, shape):
        # Maya sorts the components of the original shape in nodes of their own
        raise NotImplementedError(f"{kind} of {shape.name}, with components in a set")
    return None


def deformed(
    names: Names,
    wiring: Callable[[], Wiring],
    kind: str,
    name: str,
    shape: Node,
    between: Callable[[Node], None] | None = None,
    front: bool = False,
    into: tuple[Node, int] | None = None,
) -> tuple[Node, Node]:
    """A deformer made on a shape, then the original shape that takes its
    geometry or what makes it, connected as Maya connects them. `between`
    makes what Maya makes between the two, a cluster's handle. On a shape
    other deformers deform, it goes after them, or before them with
    `front`, and takes their original shape. `into` is a deformer that takes
    the shape too, at that index, in place of a new one."""
    chain = _check_deformed(wiring(), kind, shape)
    if chain is not None:
        return _stacked(names, wiring, kind, name, shape, chain, between, front, into)
    holder = shape.parent
    assert holder is not None  # checked with the others
    scene = names.scene
    node, index = into or (create_named(names, wiring, kind, name), 0)
    stem = f"{shape.name.rpartition('|')[2]}Orig"
    orig_name = in_namespace(names, scene._names().free(stem))
    orig = create_named(names, wiring, shape.type, orig_name, names.name(holder))
    if between is not None:
        between(node)
    scene._copy_records(orig, scene._own_form(shape))
    scene._drop_geometry(shape)
    if shape.type != "mesh":
        # Only the shape deformers move tweaks its points
        shape.attr("tweak")._write(True)
        orig.attr("tweak")._write(False)
    taken = geometry_input(shape)
    # The component tags go with the points
    scene._drop_attributes(shape, ("gtag",))
    orig_plug = names.name(orig)
    set_attr(wiring(), (f"{orig_plug}.intermediateObject", True), {})
    fed = _fed(wiring(), shape, taken[0])
    if fed is not None:
        scene._rewire(fed, fed.source, f"{orig_plug}.{taken[0]}")
    node_name = names.name(node)
    given, before = _GIVES[shape.type]
    for source, destination in (
        (f"{orig_plug}.{given}", f"{node_name}.input[{index}].inputGeometry"),
        (f"{node_name}.outputGeometry[{index}]", f"{names.name(shape)}.{taken[1]}"),
        (f"{orig_plug}.{before}", f"{node_name}.originalGeometry[{index}]"),
    ):
        connect_attr(scene, wiring(), (source, destination), {})
    return node, orig


def _fed(wiring: Wiring, node: Node, plug: str) -> Any:
    """The record of the connection into a plug, None for none."""
    found = wiring.into(node.attr(plug))
    if found is None:
        return None
    record = wiring.record(found[0])
    if record is None:
        raise NotImplementedError(f"a deformer on {node.name}, fed by Maya")
    return record


def _chain(wiring: Wiring, shape: Node) -> tuple[Node, list[Plug]] | None:
    """The original shape and the outputs of the deformers that make a
    shape's geometry, from the first to the last, None for a shape with no
    history or that a creator node makes."""
    found = wiring.into(shape.attr(geometry_input(shape)[0]))
    if found is None:
        return None
    _, driver = found
    if driver.node.type not in DEFORMERS and not driver.node._is_shape:
        given = history(wiring, shape)
        if given is None or given.original is not None or tweaks(shape):
            raise NotImplementedError(
                f"a deformer on {shape.name}, under a {driver.node.type}"
            )
        return None
    if driver.node.parent is shape.parent and _intermediate(driver.node):
        # Its last deformer gave the mesh back
        return driver.node, []
    outputs = [driver]
    while True:
        node = outputs[0].node
        if node.type not in DEFORMERS:
            raise NotImplementedError(
                f"a deformer on {shape.name}, under a {node.type}"
            )
        feeding = geometry_into(wiring, outputs[0])
        if feeding is None:
            raise NotImplementedError(f"a deformer on {shape.name}, fed by nothing")
        if feeding[1].node._is_shape:
            return feeding[1].node, outputs
        outputs.insert(0, feeding[1])


def _input(output: Plug) -> str:
    """The input of a deformer that goes with one of its outputs."""
    return f"ip[{element(output)}].ig"


def deformers(wiring: Wiring, shape: Node) -> list[Node]:
    """The deformers that make a shape's geometry, from the first one."""
    chain = _chain(wiring, shape)
    return [] if chain is None else [output.node for output in chain[1]]


def _members(wiring: Wiring, words: list[str]) -> list[tuple[Node, list[str]]]:
    """The shapes to deform that words name or hold, each with the words that
    name it. What holds no shape with points is passed over."""
    names = wiring.names
    members: dict[int, tuple[Node, list[str]]] = {}
    for word in words:
        owner, _ = names.one(word.partition(".")[0])
        for shape in names.scene._subtree(owner):
            if shape is not owner and shape.children and not shown(wiring, shape):
                if any(child.is_transform for child in shape.children):
                    # Maya then deforms nothing, not even what is visible
                    raise NotImplementedError(f"a deformer on {word}, part hidden")
            if not is_a(shape, "deformableShape") or _intermediate(shape):
                continue
            if "." not in word and not shown(wiring, shape):
                continue
            if shape.type not in _GIVES:
                raise NotImplementedError(f"a deformer on {word}, a {shape.type}")
            _, given = members.setdefault(id(shape), (shape, []))
            if owner.is_transform and "." not in word and set(given) - {word}:
                # Maya deforms its original shape too
                raise NotImplementedError(f"a deformer on {given[0]} and {word}")
            given.append(word)
    return list(members.values())


def _span(found: list[Any]) -> tuple[list[float], list[float]]:
    """The middle and the size of the box of points."""
    middle, size = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    for axis in range(3):
        reached = [place[axis] for place in found]
        low, high = min(reached, default=0.0), max(reached, default=0.0)
        middle[axis], size[axis] = (low + high) / 2, high - low
    return middle, size


def _check_tag(names: Names, flags: dict[str, Any], words: list[str]) -> None:
    """Refuse a deformer of components with a name too short for the
    component tag that takes it."""
    given = str(flags.get("name") or "")
    year = maya_year(names.scene.version)
    if len(given) == 1 and any("." in word for word in words) and year != 2022:
        if year < 2025:
            raise NotImplementedError(f"a deformer of points named {given}")
        raise RuntimeError("Problems occurred with dependency graph setup.")


def _deform(
    names: Names,
    wiring: Callable[[], Wiring],
    kind: str,
    name: str,
    members: list[tuple[Node, list[str]]],
    between: Callable[[Node], None],
) -> Node:
    """A deformer of shapes, or of nothing, `between` as for `deformed`. The
    points it takes of a shape go in a component tag of its name."""
    texts = []
    for shape, given in members:
        # Refused before the first shape is deformed
        _check_deformed(wiring(), kind, shape)
        # A shape named whole needs no component tag
        parts = all("." in word for word in given)
        texts.append(_part_texts(wiring(), given) if parts else [])
    node = None
    for number, (shape, _) in enumerate(members):
        if node is None:
            node, orig = deformed(names, wiring, kind, name, shape, between)
            name = names.name(node)
        else:
            into = (node, number)
            _, orig = deformed(names, wiring, kind, name, shape, into=into)
        if texts[number]:
            expression = f"{name}.input[{number}].componentTagExpression"
            set_attr(wiring(), (expression, name), {"type": "string"})
            index = max(orig.attr("gtag")._element_indices(), default=-1) + 1
            tag = f"{names.name(orig)}.gtag[{index}]"
            set_attr(wiring(), (f"{tag}.gtagnm", name), {"type": "string"})
            add_tag(orig, index, texts[number], name)
    if node is None:
        node = create_named(names, wiring, kind, name)
        between(node)
    return node


def _stacked(
    names: Names,
    wiring: Callable[[], Wiring],
    kind: str,
    name: str,
    shape: Node,
    chain: tuple[Node, list[Plug]],
    between: Callable[[Node], None] | None,
    front: bool,
    into: tuple[Node, int] | None,
) -> tuple[Node, Node]:
    orig, outputs = chain
    front = front and bool(outputs)
    scene = names.scene
    taker = outputs[0].node if front else shape
    plug = _input(outputs[0]) if front else geometry_input(shape)[0]
    fed = _fed(wiring(), taker, plug)
    node, index = into or (create_named(names, wiring, kind, name), 0)
    if between is not None:
        between(node)
    node_name, orig_name = names.name(node), names.name(orig)
    # What fed the mesh, or the first deformer, feeds the new one in its
    # place, which keeps the order Maya lists its neighbour's plugs in
    if fed is not None:
        scene._rewire(fed, fed.source, f"{node_name}.ip[{index}].ig")
    for plugs in (
        (f"{node_name}.outputGeometry[{index}]", f"{names.name(taker)}.{plug}"),
        (
            f"{orig_name}.{_GIVES[shape.type][1]}",
            f"{node_name}.originalGeometry[{index}]",
        ),
    ):
        connect_attr(scene, wiring(), plugs, {})
    return node, orig


def cluster(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    selected: tuple[Any, ...],
    flags: dict[str, Any],
) -> tuple[Node, list[str]]:
    """A cluster of shapes or of some of their points, with its handle at the
    middle of their box, and the node it selects. With no `args`, or with
    `ignoreSelected`, it takes no shape and its handle goes to the middle of
    what is selected."""
    check_flags("cluster", flags, ("name", "relative", "envelope", "ignoreSelected"))
    words = strings(args or selected)
    _check_tag(names, flags, words)
    free = bool(flags.get("ignoreSelected"))
    members = _members(wiring(), words)
    if words and not members and not free:
        raise RuntimeError("No deformable objects selected.")
    middle, _ = _span(named_corners(wiring(), words))
    places = [_place(wiring(), shape) for shape, _ in members]
    scene = names.scene
    linear = scene.units.size("linear")
    shown = [v / linear for v in middle]
    name = _deformer_name(names, flags, "cluster")
    made: dict[str, Node] = {}

    def handle(node: Node) -> None:
        above = names.name(node)
        if names.namespace:
            above = in_namespace(names, above.rpartition(":")[2])
        transform = create_named(names, wiring, "transform", f"{above}Handle")
        made["transform"] = transform
        transform_name = names.name(transform)
        set_attr(wiring(), (f"{transform_name}.rotatePivot", *shown), {})
        set_attr(wiring(), (f"{transform_name}.scalePivot", *shown), {})
        handle_shape = create_named(
            names,
            wiring,
            "clusterHandle",
            f"{transform.name}Shape",
            transform_name,
        )
        made["shape"] = handle_shape
        shape_name = names.name(handle_shape)
        set_attr(wiring(), (f"{shape_name}.isHistoricallyInteresting", 0), {})
        set_attr(wiring(), (f"{shape_name}.visibility",), {"keyable": False})
        set_attr(wiring(), (f"{shape_name}.origin", *shown), {})

    node = _deform(names, wiring, "cluster", name, [] if free else members, handle)
    name = names.name(node)
    if not free:
        for number, place in enumerate(places):
            node.attr(f"geomMatrix[{number}]")._store_data(place)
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
    if "clusterHandleShape".startswith(name):
        # Maya names these after their handle and still answers the name asked
        rename(scene, names, (name, f"{transform.name}Cluster"), {}, ())
    return transform, [name, names.name(transform)]


def _part_texts(wiring: Wiring, words: list[str]) -> list[str]:
    """The components words name, as a tag holds them, UVs and corners as
    their vertices."""
    kinds: dict[str, list[int]] = {}
    counts: dict[str, tuple[int, ...]] = {}
    for asked in components(wiring, words):
        kind, picked = asked.kind, asked.picked
        counts[kind] = asked.counts
        if kind in ("map", "vtxFace"):
            picked = point_numbers(stored(wiring, asked.node), asked)
            kind, counts["vtx"] = "vtx", counts_of(wiring, asked.node, "vtx")
        kinds.setdefault(kind, []).extend(picked)
    if len(kinds) > 1 and ("map" in counts or "vtxFace" in counts):
        # Maya leaves some of them out
        raise NotImplementedError(f"a component tag of {words}")
    texts = []
    for kind, numbers in kinds.items():
        if len(counts[kind]) == 1:
            numbers = sorted(set(numbers))
        texts += component_texts(kind, counts[kind], numbers)
    return texts


def _place(wiring: Wiring, shape: Node) -> list[float]:
    """The world matrix of the transform of a shape a cluster takes."""
    holder = shape.parent
    if holder is None:
        raise NotImplementedError(f"a deformer on {shape.name}, with no transform")
    return world_matrix(wiring, holder, holder.paths[0])


def add_to_cluster(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """`cluster -edit -geometry`, more meshes for a cluster named by its node
    or its handle, whole ones."""
    check_flags("cluster", flags, ("edit", "geometry"))
    node, _ = names.one(single("cluster", args))
    for child in node.children if node.is_transform else ():
        for destination in wiring().ends(child)[1]:
            if destination.node.type == "cluster":
                node = destination.node
    if node.type != "cluster":
        raise NotImplementedError(f"cluster -edit of {args[0]}, no cluster")
    for shape in _given(names, wiring(), "cluster", flags):
        place = _place(wiring(), shape)
        index = _add(names, wiring, node, shape)
        if index is not None:
            node.attr(f"geomMatrix[{index}]")._store_data(place)


def _given(
    names: Names, wiring: Wiring, command: str, flags: dict[str, Any]
) -> list[Node]:
    """The meshes the `geometry` flag of an edit names, whole ones."""
    words = strings((flags.get("geometry") or [],))
    for word in words:
        if not names.find(word.partition(".")[0]):
            raise RuntimeError(f"Found 0 matches for '{word}'.")
        if "." in word:
            raise NotImplementedError(f"{command} -geometry {word}, a component")
    return [_deformable(wiring, word) for word in words]


def _add(
    names: Names, wiring: Callable[[], Wiring], node: Node, shape: Node
) -> int | None:
    """Give a deformer one more mesh. The index it takes, None for a mesh the
    deformer has."""
    taken = {index for index, _ in geometry_outputs(wiring(), node)}
    for name in ("ip", "gm", "wl"):
        # What a mesh taken off held keeps its index
        if name in node._specs():
            taken.update(node.attr(name)._element_indices())
    if _output_of(wiring(), node, shape) is not None:
        return None
    index = max(taken, default=-1) + 1
    deformed(names, wiring, node.type, "", shape, into=(node, index))
    return index


def _output_of(wiring: Wiring, node: Node, shape: Node) -> tuple[Node, Plug] | None:
    """The original shape of a mesh and the output a deformer gives its
    geometry, None when the deformer is not among those of the mesh."""
    chain = _chain(wiring, shape)
    if chain is None:
        return None
    orig, outputs = chain
    for output in outputs:
        if output.node is node:
            return orig, output
    return None


def _take_off(wiring: Callable[[], Wiring], node: Node, shape: Node) -> None:
    """Take a mesh from a deformer. What fed the deformer feeds what it fed,
    the original shape stays."""
    found = _output_of(wiring(), node, shape)
    if found is None:
        return
    orig, output = found
    index = element(output)
    feeding = geometry_into(wiring(), output)
    assert feeding is not None  # _chain() refuses a deformer fed by nothing
    cut = [feeding[0]]
    fed = []
    for position, source, destination in wiring().entries(node):
        if source.node is node and source.attribute == output.attribute:
            cut.append(position)
            fed.append(wiring().name(destination))
        elif source.node is orig and instanced(destination) == f"orggeom[{index}]":
            cut.append(position)
    source_name = wiring().name(feeding[1])
    wiring().cut(sorted(cut))
    tag = node.attr(f"ip[{index}].componentTagExpression")
    if tag._exact_records():
        node.scene._remove_records(node, tag._exact_records())
    for taker in fed:
        connect_attr(node.scene, wiring(), (source_name, taker), {})


def deformer_edit(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """`deformer -edit -geometry`, more meshes for a deformer, or with
    `remove` meshes taken from it."""
    check_flags("deformer", flags, ("edit", "geometry", "remove"))
    node, _ = names.one(single("deformer", args))
    if node.type not in DEFORMERS:
        raise NotImplementedError(f"deformer -edit of {args[0]}, no deformer")
    remove = bool(flags.get("remove"))
    if node.type == "skinCluster" and not remove:
        raise NotImplementedError(f"a mesh added to {node.name}, a skinCluster")
    shapes = _given(names, wiring(), "deformer", flags)
    if not remove:
        for shape in shapes:
            # Refused before the first shape is deformed
            _check_deformed(wiring(), node.type, shape)
    for shape in shapes:
        if remove:
            _take_off(wiring, node, shape)
        else:
            _add(names, wiring, node, shape)


def percent(
    names: Names, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[float] | None:
    """Set the weights a cluster or a delta mush gives vertices, 1 with no
    `value`, add to them or multiply them, or query them."""
    handled = ("query", "value", "addPercent", "multiplyPercent")
    check_flags("percent", flags, handled)
    words = strings(args)
    if len(words) < 2:
        raise NotImplementedError("percent of nothing")
    found = names.find(words[0])
    if len(found) != 1 or not is_a(found[0][0], "weightGeometryFilter"):
        raise RuntimeError("No match to deformer name.")
    node = found[0][0]
    if node.type not in ("cluster", "deltaMush"):
        raise NotImplementedError(f"percent of {node.name}, a {node.type}")
    shapes: dict[int, tuple[Node, list[str]]] = {}
    for word in words[1:]:
        base, dot, _ = word.partition(".")
        shape, _ = _shape_named(names, base)
        if shape.type in ("clusterHandle", "locator", "camera"):
            raise RuntimeError(
                "The selected object was not found connected to the deformer."
            )
        if shape.type not in _GIVES:
            raise NotImplementedError(f"percent of {word}, a {shape.type}")
        if dot and component_of(names, word)[2] != POINTS[shape.type]:
            raise RuntimeError("Weights can only be modified on vertex components.")
        shapes.setdefault(id(shape), (shape, []))[1].append(word)
    picked: dict[int, list[int]] = {}
    for shape, named_words in shapes.values():
        output = _output_of(wiring, node, shape)
        if output is not None:
            picked[element(output[1])] = points_named(wiring, named_words)
    lists = node.attr("wl")._sparse_elements()
    if lists is None:
        raise NotImplementedError(f"percent of {node.name}, whose weights are listed")
    if flags.get("query"):
        if not flags.get("value"):
            raise NotImplementedError("percent query of nothing")
        answer = []
        for index, vertices in picked.items():
            weights = lists.get(index, {})
            for vertex in sorted(set(vertices)):
                answer.append(weights.get(vertex, 1.0))
        return answer or None
    if not picked:
        return None
    add, scale = flags.get("addPercent"), flags.get("multiplyPercent")
    if add and scale:
        raise NotImplementedError("percent -addPercent -multiplyPercent")
    given = float(flags["value"]) if flags.get("value") is not None else 1.0
    for index, vertices in picked.items():
        weights = lists.setdefault(index, {})
        for vertex in dict.fromkeys(vertices):
            weight = given
            if add:
                weight += weights.get(vertex, 1.0)
            elif scale:
                weight *= weights.get(vertex, 1.0)
            weights[vertex] = float32(weight)
    kept = {index: sorted(weights.items()) for index, weights in lists.items()}
    node.attr("wl")._replace_sparse(kept)
    return None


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
    shape = _deformable(wiring(), words[0])
    if shape.type != "mesh":
        raise NotImplementedError(f"{command} of {words[0]}, no mesh")
    name = _deformer_name(names, flags, "deltaMush")
    node, _ = deformed(names, wiring, "deltaMush", name, shape)
    name = names.name(node)
    for flag in _MUSH_VALUES:
        if flags.get(flag) is not None:
            set_attr(wiring(), (f"{name}.{flag}", flags[flag]), {})
    return [name]


def deformer_query(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """With `geometry`, the shapes a deformer gives their geometry, with
    `geometryIndices` the indices they have in it."""
    check_flags("deformer", flags, ("query", "geometry", "geometryIndices"))
    if not flags.get("geometry") and not flags.get("geometryIndices"):
        raise NotImplementedError(f"deformer query of {sorted(flags)}")
    word = single("deformer", args)
    node, _ = wiring.names.one(word)
    shapes = deformed_shapes(wiring, node)
    if flags.get("geometryIndices"):
        return sorted(index for index, _ in shapes) or None
    return [wiring.names.name(shape) for _, shape in shapes] or None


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


def _around(wiring: Wiring, words: list[str]) -> tuple[Matrix, list[float]]:
    """Where a lattice goes around what words name, and its size there, in
    the space of an object named alone. Maya gives a flat box some
    thickness."""
    space = list(IDENTITY)
    if len(set(words)) == 1 and "." not in words[0]:
        owner, path = wiring.names.one(words[0])
        if owner._is_shape:
            path = parent_path(path)
            owner, _ = wiring.names.one(path)
        space = world_matrix(wiring, owner, path)
        found = shape_corners(wiring, owner, path, space)
    else:
        found = named_corners(wiring, words)
    if not found:
        raise NotImplementedError(f"lattice around {words}, with nothing visible")
    middle, size = _span(found)
    year = maya_year(wiring.names.scene.version)
    if min(size) < 0.001 and 2022 < year < 2025:
        raise NotImplementedError(f"lattice around {words}, flat")
    least = 1e-12 if year == 2022 else 0.001
    frame = product(translation(*middle), space)
    return frame, [max(length, least) for length in size]


def lattice(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> tuple[Node, list[str]]:
    """A lattice and its base deforming shapes, some of their points, or
    nothing. With `objectCentered` they are around the box of an object, or
    the box in the world of several and of points, at the origin otherwise.
    Returns the lattice to select and the nodes Maya names."""
    check_flags("lattice", flags, _LATTICE_FLAGS)
    words = strings(args)
    _check_tag(names, flags, words)
    divisions = [int(v) for v in flags.get("divisions", (2, 5, 2))]
    reach = [int(v) for v in flags.get("ldivisions", (2, 2, 2))]
    if min(divisions) < 2:
        raise NotImplementedError("lattice with fewer than 2 divisions")
    members = _members(wiring(), words)
    if words and not members:
        raise RuntimeError("No deformable objects selected.")
    frame, size = list(IDENTITY), [1.0, 1.0, 1.0]
    if members and flags.get("objectCentered"):
        frame, size = _around(wiring(), words)
    shaping = frame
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
        stem = in_namespace(names, names.name(node))
        for kind, part, matrix in (
            ("lattice", "Lattice", shaping),
            ("baseLattice", "Base", frame),
        ):
            transform = create_named(names, wiring, "transform", f"{stem}{part}")
            values = split(matrix, 0)
            values["scale"] = [a * b for a, b in zip(values["scale"], size)]
            write(wiring(), transform, values)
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

    node = _deform(names, wiring, "ffd", name, members, frames)
    name = names.name(node)
    if "ldivisions" in flags:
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
    # Maya lists the shapes first
    nodes = [made["Lattice"], made["Base"], lattice_transform, base_transform]
    places = sorted(scene._order[id(made_node)] for made_node in nodes)
    for made_node, place in zip(nodes, places):
        scene._order[id(made_node)] = place
    return lattice_transform, [
        name,
        names.name(lattice_transform),
        names.name(base_transform),
    ]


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
    shape = _deformable(wiring(), words[2])
    picked = []
    for word in words[:2]:
        found = names.find(word)
        node = found[0][0] if found else None
        if node is not None and node.type == "transform":
            # Maya takes the deformer of a handle
            raise NotImplementedError(f"reorderDeformers of {word}, a transform")
        if node is None or node.type not in DEFORMERS:
            raise RuntimeError(f"{word} is not a deformer.")
        picked.append(node)
    if picked[0] is picked[1]:
        raise RuntimeError("Specified deformers should not be the same.")
    chain = _chain(wiring(), shape)
    orig, outputs = (shape, []) if chain is None else chain
    order = [output.node for output in outputs]
    if any(node not in order for node in picked):
        raise RuntimeError("Maya command error")
    if order.index(picked[1]) == order.index(picked[0]) - 1:
        # A deformer just before the other stays, Maya 2022 says so
        if maya_year(names.scene.version) <= 2022:
            raise RuntimeError("Maya command error")
        return
    # Maya puts the second deformer just before the first
    moved = outputs.pop(order.index(picked[1]))
    order.remove(picked[1])
    outputs.insert(order.index(picked[0]), moved)
    scene = names.scene
    given = "w" if orig.type == "mesh" else "wl" if orig.type == "lattice" else "ws"
    feeds = [f"{scene._stored_name(orig, orig.path)}.{given}"]
    takers = []
    for output in outputs:
        feeds.append(f"{names.name(output.node)}.{output.attribute}")
        takers.append((output.node, _input(output)))
    takers.append((shape, geometry_input(shape)[0]))
    for (taker, plug), source in zip(takers, feeds):
        record = _fed(wiring(), taker, plug)
        if record is not None:
            scene._rewire(record, source, record.destination)
