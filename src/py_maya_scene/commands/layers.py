"""What `animLayer -query` answers of the animation layers of a file, read
from the connections between layers, the plugs they hold and their blend
nodes. Measured in Maya 2022 and 2025 on `layers`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .attributes import get_attr, internal
from .connections import Plug, instanced
from .flags import check_flags, single, strings
from .nodes import long_name

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring

_VALUES = ("mute", "lock", "solo", "weight", "override", "passthrough")
_HANDLED = (
    "query",
    "root",
    "children",
    "attribute",
    "parent",
    "blendNodes",
    "affectedLayers",
    "findCurveForPlug",
    *_VALUES,
)


def _layers(wiring: Wiring) -> list[Node]:
    return [node for node, _ in wiring.names.pick("*") if node.type == "animLayer"]


def _parent(wiring: Wiring, layer: Node) -> Node | None:
    for _, source, destination in wiring.entries(layer):
        if source.node is layer and source.attribute == "play":
            return destination.node
    return None


def _sources(wiring: Wiring, node: Node, attribute: str) -> list[Node]:
    """The nodes connected into the elements of a multi, by index."""
    found = {}
    for _, source, destination in wiring.entries(node):
        name = destination.attribute
        if destination.node is node and name.startswith(attribute + "["):
            found[int(name[len(attribute) + 1 :].partition("]")[0])] = source.node
    return [found[index] for index in sorted(found)]


def _blend(wiring: Wiring, layer: Node, plug: str) -> Node | None:
    """The blend node a layer blends a plug with, the plug named as Maya
    names it, `box.translateX`."""
    for node in _sources(wiring, layer, "bnds"):
        for _, source, destination in wiring.entries(node):
            if source.node is node and _plug_name(wiring, destination) == plug:
                return node
        # A blend node of a layer under another drives the next blend node
        driven = _driven_blend(wiring, node)
        while driven is not None:
            for _, source, destination in wiring.entries(driven):
                if source.node is driven and _plug_name(wiring, destination) == plug:
                    return node
            driven = _driven_blend(wiring, driven)
    return None


def _driven_blend(wiring: Wiring, node: Node) -> Node | None:
    for _, source, destination in wiring.entries(node):
        if source.node is node and destination.node.type.startswith("animBlendNode"):
            return destination.node
    return None


def _plug_name(wiring: Wiring, plug: Any) -> str:
    node = plug.node
    return f"{wiring.names.name(node)}.{long_name(node, instanced(plug))}"


def _plug_of(wiring: Wiring, text: str) -> str:
    node_name, _, attribute = text.partition(".")
    node, _ = wiring.names.one(node_name)
    # Maya names a child of a compound by its own name
    plug = Plug(node, 0, node.attr(attribute).name.rpartition(".")[2])
    return _plug_name(wiring, plug)


def anim_layer(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("animLayer", flags, _HANDLED)
    if not flags.get("query"):
        raise NotImplementedError("animLayer edits")
    names = wiring.names
    if flags.get("root"):
        for layer in _layers(wiring):
            if _parent(wiring, layer) is None:
                return names.name(layer)
        return None
    if flags.get("affectedLayers"):
        words = strings(args)
        if len(words) != 1:
            raise NotImplementedError("animLayer -affectedLayers of several plugs")
        plug = _plug_of(wiring, words[0])
        layers = _layers(wiring)
        found = []
        for layer in layers:
            held = [_plug_name(wiring, member) for member in _members(wiring, layer)]
            if _parent(wiring, layer) is not None and plug in held:
                found.append(layer)
        if not found:
            return None
        root = [layer for layer in layers if _parent(wiring, layer) is None]
        ordered = sorted(found, key=lambda layer: -_depth(wiring, layer))
        return [names.name(layer) for layer in ordered + root]
    word = single("animLayer", args)
    layer, _ = names.one(word)
    if flags.get("children"):
        return [names.name(n) for n in _sources(wiring, layer, "cdly")] or None
    if flags.get("parent"):
        above = _parent(wiring, layer)
        return "" if above is None else names.name(above)
    if flags.get("attribute"):
        return [_plug_name(wiring, m) for m in _members(wiring, layer)] or None
    if flags.get("blendNodes"):
        return [names.name(n) for n in _sources(wiring, layer, "bnds")] or None
    if "findCurveForPlug" in flags:
        plug = _plug_of(wiring, str(flags["findCurveForPlug"]))
        return _curve(wiring, layer, plug)
    for flag in _VALUES:
        if flags.get(flag):
            value = get_attr(wiring, (f"{names.name(layer)}.{flag}",), {})
            return float(value) if flag == "weight" else bool(value)
    raise NotImplementedError(f"animLayer query of {sorted(flags)}")


def _members(wiring: Wiring, layer: Node) -> list[Any]:
    """The plugs a layer holds, in the order they were added."""
    found = []
    for _, source, destination in wiring.entries(layer):
        if destination.node is layer and destination.attribute.startswith("dsm"):
            found.append(source)
    return found


def _depth(wiring: Wiring, layer: Node) -> int:
    depth = 0
    above = _parent(wiring, layer)
    while above is not None:
        depth += 1
        above = _parent(wiring, above)
    return depth


def _curve(wiring: Wiring, layer: Node, plug: str) -> list[str] | None:
    """The curve a layer gives a plug: for the base layer the one under the
    lowest blend node, for another the one on its blend node's second input."""
    names = wiring.names
    if _parent(wiring, layer) is not None:
        blend = _blend(wiring, layer, plug)
        if blend is None:
            return None
        found = _input(wiring, blend, "ib")
        return None if found is None else [names.name(found)]
    layers = _layers(wiring)
    blends = [
        b for b in (_blend(wiring, other, plug) for other in layers) if b is not None
    ]
    if not blends:
        node_name, _, attribute = plug.partition(".")
        target, _ = names.one(node_name)
        for _, source, destination in wiring.entries(target):
            if (
                destination.node is target
                and long_name(target, destination.attribute) == attribute
            ):
                if source.node.type.startswith("animCurve"):
                    return [names.name(source.node)]
        return None
    # The lowest blend node takes no other blend node on its first input
    for blend in blends:
        under = _input(wiring, blend, "ia")
        if under is None or not under.type.startswith("animBlendNode"):
            return None if under is None else [names.name(under)]
    return None


def _input(wiring: Wiring, node: Node, attribute: str) -> Node | None:
    source = wiring.driver(node, attribute)
    return None if source is None else source.node


# Blend nodes whose output is `inputA * weightA + inputB * weightB`, by the
# kind of number they blend
_ADDITIVE = {
    "animBlendNodeAdditiveDL": "linear",
    "animBlendNodeAdditiveDA": "angle",
    "animBlendNodeAdditive": None,
    "animBlendNodeAdditiveF": None,
    "animBlendNodeAdditiveFL": "linear",
    "animBlendNodeAdditiveFA": "angle",
}
# The outputs of a layer, which Maya computes
_LAYER_OUTPUTS = ("fgwt", "bgwt", "omte", "csol")


def computes(attribute: Attribute) -> bool:
    """Whether the plug is an output of a blend node or of a layer, which
    files hold but Maya computes."""
    spec = attribute.spec
    node = attribute.node
    if spec is None:
        return False
    if node.type.startswith("animBlendNode"):
        return spec.short_name == "o"
    return node.type == "animLayer" and spec.short_name in _LAYER_OUTPUTS


def output(wiring: Wiring, attribute: Attribute) -> Any:
    """An output of a blend node or of a layer, in the scene's units."""
    node = attribute.node
    assert attribute.spec is not None  # computes() said so
    if node.type == "animLayer":
        return _layer_output(wiring, node, attribute.spec.short_name)
    if node.type not in _ADDITIVE:
        raise NotImplementedError(f"{attribute} of a {node.type}, which Maya computes")
    numbers = {}
    for name in ("ia", "ib", "wa", "wb"):
        numbers[name] = internal(wiring, node.attr(name))
    value = numbers["ia"] * numbers["wa"] + numbers["ib"] * numbers["wb"]
    kind = _ADDITIVE[node.type]
    return value / node.scene.units.size(kind) if kind else value


def _layer_output(wiring: Wiring, layer: Node, name: str) -> Any:
    """What a layer gives the blend nodes and the layers under it: its weight
    times its parent's unless it is muted, the background kept whole for an
    additive layer, whether it is muted, whether a child is soloed."""
    plug = wiring.names.name(layer)

    def value(attribute: str) -> Any:
        return get_attr(wiring, (f"{plug}.{attribute}",), {})

    if name == "csol":
        return any(value(f"chsl[{i}]") for i in layer.attr("chsl")._element_indices())
    muted = bool(value("mute") or value("parentMute"))
    if value("siblingSolo") and not value("solo"):
        muted = True
    if name == "omte":
        return muted
    foreground = 0.0 if muted else float(value("weight")) * float(value("parentWeight"))
    if name == "fgwt":
        return foreground
    if value("override"):
        raise NotImplementedError(f"{plug}.backgroundWeight of an override layer")
    return 1.0
