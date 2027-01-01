"""What `animLayer -query` answers of the animation layers of a file, read
from the connections between layers, the plugs they hold and their blend
nodes, and what the blend nodes give. Measured in Maya 2022 and 2025."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

from ..attribute_paths import leaf_name
from ..binary.scene_chunks import angles_quaternion
from .attributes import get_attr, internal, resolved
from .connections import Plug, instanced
from .flags import check_flags, single, strings
from .nodes import long_name
from .transforms import (
    euler,
    part_of_turn,
    quaternion_matrix,
    quaternion_product,
    slerp,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring

VALUES = (
    "mute",
    "lock",
    "solo",
    "weight",
    "override",
    "passthrough",
    "selected",
    "preferred",
)
_HANDLED = (
    "query",
    "root",
    "children",
    "attribute",
    "parent",
    "blendNodes",
    "affectedLayers",
    "findCurveForPlug",
    "animCurves",
    *VALUES,
)


class Blend(NamedTuple):
    """A blend node on the way to a plug, with what it calls the channel of
    the plug, an axis for a node that blends three and nothing for others."""

    node: Node
    axis: str


def layers_of(wiring: Wiring) -> list[Node]:
    return [node for node in wiring.names.nodes if node.type == "animLayer"]


def parent_layer(wiring: Wiring, layer: Node) -> Node | None:
    for _, source, destination in wiring.entries(layer):
        if source.node is layer and source.attribute == "play":
            return destination.node
    return None


def sources(wiring: Wiring, node: Node, attribute: str) -> list[Node]:
    """The nodes connected into the elements of a multi, by index."""
    found = {}
    for _, source, destination in wiring.entries(node):
        name = destination.attribute
        if destination.node is node and name.startswith(attribute + "["):
            found[int(name[len(attribute) + 1 :].partition("]")[0])] = source.node
    return [found[index] for index in sorted(found)]


def blends_of(wiring: Wiring, plug: Attribute) -> list[Blend]:
    """The blend nodes a plug goes through, the last one first. Each takes
    what is under it on its first input."""
    found = []
    entry = wiring.into(plug)
    while entry is not None and entry[1].node.type.startswith("animBlendNode"):
        node = entry[1].node
        axis = leaf_name(entry[1].attribute)[1:]
        found.append(Blend(node, axis))
        entry = wiring.into(node.attr(f"ia{axis}"))
    return found


def layer_of(wiring: Wiring, blend: Node) -> Node | None:
    """The layer a blend node is of."""
    for _, source, destination in wiring.entries(blend):
        if source.node is blend and destination.attribute.startswith("bnds["):
            return destination.node
    return None


def blend_in(wiring: Wiring, layer: Node, plug: Attribute) -> Blend | None:
    """The blend node a layer blends a plug with."""
    for blend in blends_of(wiring, plug):
        if layer_of(wiring, blend.node) is layer:
            return blend
    return None


def _plug_name(wiring: Wiring, plug: Any) -> str:
    node = plug.node
    return f"{wiring.names.name(node)}.{long_name(node, instanced(plug))}"


def _plug_of(wiring: Wiring, text: str) -> Attribute:
    node_name, _, attribute = text.partition(".")
    node, _ = wiring.names.one(node_name)
    # Maya names a child of a compound by its own name
    return node.attr(node.attr(attribute).name)


def one_layer(wiring: Wiring, args: tuple[Any, ...]) -> Node:
    """The layer named, Maya's error for none."""
    found = wiring.names.find(single("animLayer", args)) if args else []
    if len(found) != 1 or found[0][0].type != "animLayer":
        raise RuntimeError("A single anim layer node must be specified.")
    return found[0][0]


def anim_layer(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("animLayer", flags, _HANDLED)
    names = wiring.names
    if list(flags) == ["query"]:
        raise RuntimeError("No valid query flags were specified.")
    if flags.get("root"):
        root = root_layer(wiring)
        return None if root is None else names.name(root)
    if flags.get("affectedLayers"):
        words = strings(args)
        if any(isinstance(arg, str) for arg in args):
            # Maya takes a list only
            raise RuntimeError("No valid query flags were specified.")
        if len(words) != 1:
            raise NotImplementedError("animLayer -affectedLayers of several plugs")
        plug = _plug_of(wiring, words[0])
        if not plug.keyable:
            return None
        found = []
        for layer in layers_of(wiring):
            held = [_same(member, plug) for _, member in members(wiring, layer)]
            if parent_layer(wiring, layer) is not None and any(held):
                found.append(layer)
        if not found:
            return None
        root = root_layer(wiring)
        ordered = sorted(found, key=lambda layer: -_depth(wiring, layer))
        return [names.name(n) for n in (*ordered, root) if n is not None]
    layer = one_layer(wiring, args)
    if flags.get("children"):
        return [names.name(n) for n in sources(wiring, layer, "cdly")] or None
    if flags.get("parent"):
        above = parent_layer(wiring, layer)
        return "" if above is None else names.name(above)
    if flags.get("attribute"):
        return [_plug_name(wiring, m) for _, m in members(wiring, layer)] or None
    if flags.get("blendNodes"):
        return [names.name(n) for n in sources(wiring, layer, "bnds")] or None
    if flags.get("animCurves"):
        curves = []
        for blend in sources(wiring, layer, "bnds"):
            for _, source, destination in wiring.entries(blend):
                if destination.node is blend and destination.attribute[:2] == "ib":
                    if source.node.type.startswith("animCurve"):
                        curves.append(names.name(source.node))
        return curves or None
    if "findCurveForPlug" in flags:
        plug = _plug_of(wiring, str(flags["findCurveForPlug"]))
        return _curve(wiring, layer, plug)
    for flag in VALUES:
        if flags.get(flag):
            value = get_attr(wiring, (f"{names.name(layer)}.{flag}",), {})
            return float(value) if flag == "weight" else bool(value)
    raise NotImplementedError(f"animLayer query of {sorted(flags)}")


def root_layer(wiring: Wiring) -> Node | None:
    """The base layer, None in a file with no layer."""
    for layer in layers_of(wiring):
        if parent_layer(wiring, layer) is None:
            return layer
    return None


def members(wiring: Wiring, layer: Node) -> list[tuple[int, Plug]]:
    """The plugs a layer holds, in the order they were added, each with the
    place of its connection."""
    found = []
    for position, source, destination in wiring.entries(layer):
        if destination.node is layer and destination.attribute.startswith("dsm"):
            found.append((position, source))
    return found


def _same(member: Plug, plug: Attribute) -> bool:
    if member.node is not plug.node:
        return False
    return member.node.attr(instanced(member)).name == plug.name


def holds(wiring: Wiring, layer: Node, plug: Attribute) -> int | None:
    """The place of the connection that puts a plug in a layer."""
    for position, member in members(wiring, layer):
        if _same(member, plug):
            return position
    return None


def _depth(wiring: Wiring, layer: Node) -> int:
    depth = 0
    above = parent_layer(wiring, layer)
    while above is not None:
        depth += 1
        above = parent_layer(wiring, above)
    return depth


def _curve(wiring: Wiring, layer: Node, plug: Attribute) -> list[str] | None:
    """The curve a layer gives a plug: for the base layer the one under the
    lowest blend node, for another the one on its blend node's second input."""
    if parent_layer(wiring, layer) is not None:
        blend = blend_in(wiring, layer, plug)
        if blend is None:
            return None
        entry = wiring.into(blend.node.attr(f"ib{blend.axis}"))
    else:
        blends = blends_of(wiring, plug)
        if blends:
            plug = blends[-1].node.attr(f"ia{blends[-1].axis}")
        entry = wiring.into(plug)
        if entry is not None and not entry[1].node.type.startswith("animCurve"):
            entry = None
    return None if entry is None else [wiring.names.name(entry[1].node)]


# Blend nodes whose output is `inputA * weightA + inputB * weightB`, by the
# kind of number they blend
_ADDITIVE = {
    "animBlendNodeAdditiveDL": "linear",
    "animBlendNodeAdditiveDA": "angle",
    "animBlendNodeAdditive": None,
    "animBlendNodeAdditiveF": None,
    "animBlendNodeAdditiveFL": "linear",
    "animBlendNodeAdditiveFA": "angle",
    "animBlendNodeTime": "time",
}
# Those of whole numbers, which drop what is past the point
_WHOLE = ("animBlendNodeAdditiveI16", "animBlendNodeAdditiveI32")
# Those that give one of their inputs
_CHOOSING = ("animBlendNodeBoolean", "animBlendNodeEnum")
# How the rotations and the scales of a layer add up, `accumulationMode`
_ROTATIONS_APART = 0
_ROTATIONS_OVER = 2
_SCALES_MULTIPLIED = 1
# The outputs of a layer, which Maya computes
_LAYER_OUTPUTS = ("fgwt", "bgwt", "omte", "csol", "oram")


def computes(attribute: Attribute) -> bool:
    """Whether the plug is an output of a blend node or of a layer, which
    files hold but Maya computes."""
    spec = attribute.spec
    node = attribute.node
    if spec is None:
        return False
    if node.type.startswith("animBlendNode"):
        return spec.short_name in ("o", "ox", "oy", "oz")
    return node.type == "animLayer" and spec.short_name in _LAYER_OUTPUTS


def output(wiring: Wiring, attribute: Attribute) -> Any:
    """An output of a blend node or of a layer, in the scene's units."""
    node = attribute.node
    assert attribute.spec is not None  # computes() said so
    if node.type == "animLayer":
        return _layer_output(wiring, node, attribute.spec.short_name)
    first = float(internal(wiring, node.attr("wa")))
    second = float(internal(wiring, node.attr("wb")))
    if node.type == "animBlendNodeAdditiveRotation":
        angles = _turned(wiring, node, first, second)
        size = node.scene.units.size("angle")
        if attribute.spec.short_name == "o":
            return tuple(angle / size for angle in angles)
        return angles["xyz".index(attribute.spec.short_name[1])] / size
    if node.type in _CHOOSING:
        if not first and not second:
            return attribute._default(attribute.spec.short_name)
        return resolved(wiring, node.attr("ib" if second else "ia"))
    under = internal(wiring, node.attr("ia"))
    over = internal(wiring, node.attr("ib"))
    if node.type in _WHOLE:
        return int(under * first + over * second)
    if node.type == "animBlendNodeAdditiveScale":
        if resolved(wiring, node.attr("acm")) == _SCALES_MULTIPLIED:
            if under <= 0 or over <= 0:
                raise NotImplementedError(f"{attribute} of a mirror")
            return float(under**first * over**second)
        return under * first + over * second
    if node.type not in _ADDITIVE:
        raise NotImplementedError(f"{attribute} of a {node.type}, which Maya computes")
    kind = _ADDITIVE[node.type]
    value = under * first + over * second
    return value / node.scene.units.size(kind) if kind else value


def _turned(wiring: Wiring, node: Node, first: float, second: float) -> list[float]:
    """The angles of a blend of rotations in radians, axis by axis, one
    whole turn after the other, or from one turn to the other in an override
    layer."""
    sides = []
    for name in ("ia", "ib"):
        sides.append([internal(wiring, node.attr(name + axis)) for axis in "xyz"])
    mode = resolved(wiring, node.attr("acm"))
    if mode == _ROTATIONS_APART:
        return [a * first + b * second for a, b in zip(*sides)]
    order = int(resolved(wiring, node.attr("ro")))
    under, over = (angles_quaternion(side, order) for side in sides)
    if mode == _ROTATIONS_OVER and first and second:
        if abs(first + second - 1.0) > 1e-9:
            raise NotImplementedError(f"{node.name}, whose weights do not add up to 1")
        turn = slerp(under, over, second, 0)
    else:
        under = part_of_turn(under, first, 1)
        over = part_of_turn(over, second, 1)
        turn = quaternion_product(over, under)
    return euler(quaternion_matrix(turn), order)


def _layer_output(wiring: Wiring, layer: Node, name: str) -> Any:
    """What a layer gives the blend nodes and the layers under it: its weight
    times its parent's unless it is muted, the background kept whole for an
    additive layer, whether it is muted, whether a child is soloed."""
    plug = wiring.names.name(layer)

    def value(attribute: str) -> Any:
        spec = layer.attr(attribute).spec
        if spec is not None and not spec.storable:
            if wiring.driver(layer, spec.short_name) is None:
                # What the layer above gives, which the base layer lacks
                return spec.default
        return get_attr(wiring, (f"{plug}.{attribute}",), {})

    if name == "csol":
        for _, source, destination in wiring.entries(layer):
            if destination.node is layer and destination.attribute.startswith("chsl["):
                if resolved(wiring, source.node.attr(source.attribute)):
                    return True
        return False
    if name == "oram":
        mode = int(value("rotationAccumulationMode"))
        return _ROTATIONS_OVER if mode and value("override") else mode
    muted = bool(value("mute") or value("parentMute"))
    if value("siblingSolo") and not value("solo"):
        muted = True
    if name == "omte":
        return muted
    foreground = 0.0 if muted else float(value("weight")) * float(value("parentWeight"))
    if name == "fgwt":
        return foreground
    if value("override") and not muted:
        # What is under an override layer shows through it as asked
        return 1.0 - float(value("weight")) if value("passthrough") else 0.0
    return 1.0
