"""What every deformer a command makes needs, the shapes it takes, its name and
the nodes and connections Maya makes with it. Measured in Maya 2022 and 2025
on `rig` and `points`."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, Callable

from ..attribute_paths import root_name
from ..resolvers.file_attributes import maya_year
from .attributes import _drivers
from .component_names import component_texts
from .components import components, counts_of, point_numbers
from .connections import in_component_sets
from .edits import connect_attr, named, rename, set_attr
from .flags import strings
from .geometry import (
    DEFORMERS,
    TWEAKS,
    add_tag,
    element,
    geometry_input,
    geometry_into,
    history,
    shown,
    stored,
    tweaks,
)
from .names import in_namespace
from .node_edits import create_named
from .nodes import _intermediate, is_a
from .transforms import world_matrix

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Plug, Wiring
    from .names import Names

log = logging.getLogger(__name__)

NOTHING = "No deformable objects selected."

# Where a new deformer goes, one of them at most
_ORDERS = ("after", "frontOfChain", "before", "parallel", "afterReference", "split")

# The plugs a shape gives a deformer its geometry through, the one to deform
# and the one before any deformer, by shape type
GIVES = {
    "mesh": ("worldMesh[0]", "outMesh"),
    "nurbsCurve": ("worldSpace[0]", "local"),
    "nurbsSurface": ("worldSpace[0]", "local"),
    "lattice": ("worldLattice[0]", "latticeOutput"),
}


def check_made(flags: dict[str, Any]) -> None:
    """Refuse the flags that make no sense for a new deformer."""
    if flags.get("remove"):
        raise RuntimeError("Remove flag not allowed in creation mode.")
    if flags.get("geometryIndices"):
        raise RuntimeError("GeometryIndices flag not allowed in creation mode.")
    if len([flag for flag in _ORDERS if flags.get(flag)]) > 1:
        raise RuntimeError(
            "The after, frontOfChain, before, parallel, afterReference and split "
            "flags are mutually exclusive."
        )


def check_name(flags: dict[str, Any]) -> None:
    """Refuse the name of a deformer that starts with a digit or holds a
    character Maya would not turn into `_`."""
    given = str(flags.get("name") or "")
    if re.search(r"[^A-Za-z0-9_: -]", given) or given[:1].isdigit():
        raise RuntimeError("Invalid deformer name was specified.")


def deformer_name(names: Names, flags: dict[str, Any], default: str) -> str:
    check_name(flags)
    return named(names, flags, default)


def _check_deformed(
    wiring: Wiring, kind: str, shape: Node
) -> tuple[Node, list[Plug]] | None:
    """What `chain_of` tells of a shape, refused for one no deformer goes on."""
    if _intermediate(shape):
        raise RuntimeError(NOTHING)
    chain = chain_of(wiring, shape)
    if chain is not None:
        moved = shape.type != "mesh" and (
            tweaks(shape) or _drivers(wiring, shape.attr("cp"))
        )
        if moved:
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
    for position, _, destination in list(wiring().entries(shape)):
        if destination.node is not shape:
            continue
        if root_name(destination.attribute) not in TWEAKS.values():
            continue
        # So do the connections that place them
        record = wiring().record(position)
        if record is None:
            raise NotImplementedError(f"a deformer on {shape.name}, moved by Maya")
        scene._rewire(record, record.source, f"{orig_plug}.{destination.attribute}")
    set_attr(wiring(), (f"{orig_plug}.intermediateObject", True), {})
    fed = _fed(wiring(), shape, taken[0])
    if fed is not None:
        scene._rewire(fed, fed.source, f"{orig_plug}.{taken[0]}")
    node_name = names.name(node)
    given, before = GIVES[shape.type]
    plugs = [
        (f"{orig_plug}.{given}", f"{node_name}.input[{index}].inputGeometry"),
        (f"{node_name}.outputGeometry[{index}]", f"{names.name(shape)}.{taken[1]}"),
    ]
    given = f"{orig_plug}.{before}"
    plugs += _original_plugs(
        names, kind, given, f"{node_name}.originalGeometry[{index}]"
    )
    for pair in plugs:
        connect_attr(scene, wiring(), pair, {})
    return node, orig


def _original_plugs(
    names: Names, kind: str, given: str, taken: str
) -> list[tuple[str, str]]:
    """The connection of the original shape to a new deformer of a kind, which
    Maya 2022 does not make for a soft modification."""
    if kind == "softMod" and maya_year(names.scene.version) <= 2022:
        return []
    return [(given, taken)]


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
    plugs = [(f"{node_name}.outputGeometry[{index}]", f"{names.name(taker)}.{plug}")]
    given = f"{orig_name}.{GIVES[shape.type][1]}"
    plugs += _original_plugs(
        names, kind, given, f"{node_name}.originalGeometry[{index}]"
    )
    for pair in plugs:
        connect_attr(scene, wiring(), pair, {})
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


def chain_of(wiring: Wiring, shape: Node) -> tuple[Node, list[Plug]] | None:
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


def deformers_of(wiring: Wiring, shape: Node) -> list[Node]:
    """The deformers that make a shape's geometry, from the first one."""
    chain = chain_of(wiring, shape)
    return [] if chain is None else [output.node for output in chain[1]]


def members_of(wiring: Wiring, words: list[str]) -> list[tuple[Node, list[str]]]:
    """The shapes to deform that words name or hold, each with the words that
    name it. What holds no shape with points is passed over."""
    names = wiring.names
    members: dict[int, tuple[Node, list[str]]] = {}
    for word in words:
        owner, _ = names.one(word.partition(".")[0])
        if not owner.is_dag:
            log.warning(f"Skipped {names.name(owner)} since it was not deformable.")
            continue
        for shape in names.scene._subtree(owner):
            if shape is not owner and shape.children and not shown(wiring, shape):
                if any(child.is_transform for child in shape.children):
                    # Maya then deforms nothing, not even what is visible
                    raise NotImplementedError(f"a deformer on {word}, part hidden")
            if not is_a(shape, "deformableShape") or _intermediate(shape):
                continue
            if "." not in word and not shown(wiring, shape):
                continue
            if shape.type not in GIVES:
                raise NotImplementedError(f"a deformer on {word}, a {shape.type}")
            _, given = members.setdefault(id(shape), (shape, []))
            if owner.is_transform and "." not in word and set(given) - {word}:
                # Maya deforms its original shape too
                raise NotImplementedError(f"a deformer on {given[0]} and {word}")
            given.append(word)
    return list(members.values())


def span(found: list[Any]) -> tuple[list[float], list[float]]:
    """The middle and the size of the box of points."""
    middle, size = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    for axis in range(3):
        reached = [place[axis] for place in found]
        low, high = min(reached, default=0.0), max(reached, default=0.0)
        middle[axis], size[axis] = (low + high) / 2, high - low
    return middle, size


def check_tag(names: Names, flags: dict[str, Any], words: list[str]) -> None:
    """Refuse a deformer of components with a name too short for the
    component tag that takes it."""
    given = str(flags.get("name") or "")
    year = maya_year(names.scene.version)
    if len(given) == 1 and any("." in word for word in words) and year != 2022:
        if year < 2025:
            raise NotImplementedError(f"a deformer of points named {given}")
        raise RuntimeError("Problems occurred with dependency graph setup.")


def deform_shapes(
    names: Names,
    wiring: Callable[[], Wiring],
    kind: str,
    name: str,
    members: list[tuple[Node, list[str]]],
    between: Callable[[Node], None] | None = None,
    front: bool = False,
    before: Callable[[], None] | None = None,
) -> Node:
    """A deformer of shapes, or of nothing, the others as for `deformed`. The
    points it takes of a shape go in a component tag of its name. `before`
    makes what Maya makes before the deformer."""
    texts = []
    for shape, given in members:
        # Refused before the first shape is deformed
        _check_deformed(wiring(), kind, shape)
        # A shape named whole needs no component tag
        parts = all("." in word for word in given)
        texts.append(_part_texts(wiring(), given) if parts else [])
    if before is not None:
        before()
    node = None
    for number, (shape, _) in enumerate(members):
        # Maya makes a handle after every original shape
        after = between if number == len(members) - 1 else None
        into = None if node is None else (node, number)
        node, orig = deformed(names, wiring, kind, name, shape, after, front, into)
        name = names.name(node)
        if texts[number]:
            expression = f"{name}.input[{number}].componentTagExpression"
            set_attr(wiring(), (expression, name), {"type": "string"})
            index = max(orig.attr("gtag")._element_indices(), default=-1) + 1
            tag = f"{names.name(orig)}.gtag[{index}]"
            set_attr(wiring(), (f"{tag}.gtagnm", name), {"type": "string"})
            add_tag(orig, index, texts[number], name)
    if node is None:
        node = create_named(names, wiring, kind, name)
        if between is not None:
            between(node)
    return node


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


def holder_matrix(wiring: Wiring, shape: Node) -> list[float]:
    """The world matrix of the transform of a shape a cluster takes."""
    holder = shape.parent
    if holder is None:
        raise NotImplementedError(f"a deformer on {shape.name}, with no transform")
    return world_matrix(wiring, holder, holder.paths[0])


def make_deformer(
    names: Names,
    wiring: Callable[[], Wiring],
    kind: str,
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> list[str]:
    """The name of a new deformer of a kind, on the shapes named if any."""
    words = [] if flags.get("ignoreSelected") else strings(args)
    check_tag(names, flags, words)
    members = members_of(wiring(), words)
    name = deformer_name(names, flags, kind)
    if words and not members:
        raise RuntimeError(NOTHING)
    return [names.name(deform_shapes(names, wiring, kind, name, members))]


def name_after_handle(names: Names, node: Node, handle: Node) -> None:
    """Rename a deformer given a name that starts the one of its handle's
    shape by default. Maya names it after the handle and answers the name
    asked."""
    kind = node.type
    own = node.name
    if names.namespace and own.startswith(f"{names.namespace}:"):
        own = own[len(names.namespace) + 1 :]
    if f"{kind}HandleShape".startswith(own):
        called = f"{handle.name}{kind[0].upper()}{kind[1:]}"
        rename(names.scene, names, (names.name(node), called), {}, ())
