"""`animLayer` making and changing animation layers, and what Maya leaves
when it deletes one. Measured in Maya 2022 and 2025."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable

from ..attribute_paths import leaf_name
from .attributes import locked, resolved
from .connections import Plug, instanced
from .curves import _leaves
from .edits import (
    _unwire,
    connect_attr,
    named,
    next_name,
    redrive,
    resolved_name,
    set_attr,
)
from .flags import check_flags, strings
from .key_edits import _keyable
from .layers import (
    VALUES,
    Blend,
    anim_layer,
    blend_in,
    blends_of,
    holds,
    layer_of,
    layers_of,
    members,
    one_layer,
    parent_layer,
    root_layer,
    sources,
)
from .names import in_namespace
from .node_edits import (
    create_named,
)
from .node_removal import asked as named_to_go
from .node_removal import discard
from .nodes import has_attribute, long_name

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

log = logging.getLogger(__name__)

_FLAGS = ("edit", "parent", "attribute", "removeAttribute", "addSelectedObjects")
# The blend node Maya makes for each kind of number
_TYPES = {
    "bool": "animBlendNodeBoolean",
    "enum": "animBlendNodeEnum",
    "short": "animBlendNodeAdditiveI16",
    "long": "animBlendNodeAdditiveI32",
    "float": "animBlendNodeAdditiveF",
    "double": "animBlendNodeAdditive",
    "linear": "animBlendNodeAdditiveDL",
    "angle": "animBlendNodeAdditiveDA",
    "time": "animBlendNodeTime",
}
_SCALE = "animBlendNodeAdditiveScale"
_ROTATION = "animBlendNodeAdditiveRotation"
# What a layer and the layer it is in give each other, in the order Maya
# connects them
_LINKS = (
    ("sl", "chsl"),
    ("sslo", "csol"),
    ("play", "cdly"),
    ("pwth", "fgwt"),
    ("pmte", "omte"),
)
_BASE = "BaseAnimation"


def edit_layers(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    selected: Callable[[], list[Node]],
) -> Any:
    """`animLayer`, which asks with `query`, changes a layer with `edit` and
    makes one otherwise. Giving a layer plugs tells how many it took."""
    if flags.get("query"):
        return anim_layer(wiring(), args, flags)
    check_flags("animLayer", flags, (*_FLAGS, *VALUES))
    if flags.get("edit"):
        if "parent" in flags:
            raise NotImplementedError("animLayer edits of the parent")
        layer = one_layer(wiring(), args)
    removed = _plugs(names, flags.get("removeAttribute"))
    asked = _plugs(names, flags.get("attribute"))
    if flags.get("addSelectedObjects"):
        for node in selected():
            # Not those of its shapes
            asked += _keyable(node, node.name)
    for plug in asked:
        # Refused before the layer is made
        _blend_type(plug)
        if not locked(wiring(), plug) and not blends_of(wiring(), plug):
            resolved(wiring(), plug)
    if not flags.get("edit"):
        layer = _make(names, wiring, args, flags)
    for flag in VALUES:
        if flag in flags and not locked(wiring(), layer.attr(flag)):
            value = flags[flag]
            value = float(value) if flag == "weight" else bool(value)
            if flag == "weight" and not 0 <= value <= 1:
                # Maya takes a weight past the limits of the plug
                layer.attr(flag)._write(value, bounded=False)
                continue
            set_attr(wiring(), (f"{names.name(layer)}.{flag}", value), {})
    for plug in removed:
        _take_out(names, wiring, layer, plug, None)
    added = 0
    for plug in asked:
        added += _put_in(names, wiring, layer, plug)
    if not flags.get("edit"):
        return names.name(layer)
    if "attribute" in flags or flags.get("addSelectedObjects"):
        return added
    return None


def _plugs(names: Names, given: Any) -> list[Attribute]:
    """The plugs named, the children in the place of a compound. Maya passes
    over a plug that is not there."""
    found = []
    for word in strings((given,)) if given else []:
        node_name, _, attribute = word.partition(".")
        nodes = names.find(node_name)
        if not nodes:
            continue
        node, _ = names.one(node_name)
        if has_attribute(node, attribute):
            found += _leaves(node.attr(attribute))
    return found


def _make(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Node:
    """A new layer in the layer `parent` names, the base layer by default,
    which is made along with the first layer of a scene."""
    words = strings(args)
    if len(words) > 1:
        raise NotImplementedError("animLayer making several layers")
    above = root_layer(wiring())
    if flags.get("parent"):
        above = one_layer(wiring(), (flags["parent"],))
    if above is None:
        if names.find(_BASE):
            raise NotImplementedError(f"animLayer next to a node named {_BASE}")
        above = create_named(names, wiring, "animLayer", in_namespace(names, _BASE))
        above.attr("ovrd")._write(True)
    given = {"name": words[0]} if words else {}
    name = named(names, given, "animLayer")
    layer = create_named(names, wiring, "animLayer", name)
    own, other = names.name(layer), names.name(above)
    place = wiring().free_element(above, "cdly")
    for mine, its in _LINKS:
        if its in ("chsl", "cdly"):
            plugs = (f"{own}.{mine}", f"{other}.{its}[{place}]")
        else:
            plugs = (f"{other}.{its}", f"{own}.{mine}")
        connect_attr(names.scene, wiring(), plugs, {})
    return layer


def _ordered(wiring: Wiring) -> list[Node]:
    """The layers from the lowest one up, each before those it holds."""
    found = []
    waiting = [layer for layer in layers_of(wiring) if not parent_layer(wiring, layer)]
    while waiting:
        layer = waiting.pop(0)
        found.append(layer)
        waiting = sources(wiring, layer, "cdly") + waiting
    return found


def _blend_type(plug: Attribute) -> str:
    kind = plug.spec.kind if plug.spec is not None else None
    if kind not in _TYPES:
        raise NotImplementedError(f"{plug} in an animation layer")
    if plug.node.is_transform and plug._path[-1][0] in ("sx", "sy", "sz"):
        return _SCALE
    return _TYPES[kind]


def _blend_name(
    plug: Attribute, layer: Node, turn: bool = False, spaces: bool = True
) -> str:
    """The name of a blend node, made with `spaces` of whole names, where the
    namespace of the layer hides what comes before it."""

    def own(node: Node) -> str:
        name = node.name.rpartition("->")[2]
        return name if spaces else name.rpartition(":")[2]

    name = "rotate"
    if not turn:
        # An element goes by the name of its multi
        name = leaf_name(long_name(plug.node, plug.name))
    return f"{own(plug.node)}_{name}_{own(layer)}"


def follow_name(wiring: Wiring, layer: Node) -> None:
    """Name the blend nodes of a layer that was renamed as those of a new
    layer, in the current namespace."""
    names = wiring.names
    for _, plug in members(wiring, layer):
        channel = plug.node.attr(instanced(plug))
        blend = blend_in(wiring, layer, channel)
        if blend is None:
            continue
        turn = blend.node.type == _ROTATION
        name = in_namespace(names, _blend_name(channel, layer, turn, False))
        if blend.node.name != name:
            blend.node.rename(names.scene._names().free(name))


def _put_in(
    names: Names, wiring: Callable[[], Wiring], layer: Node, plug: Attribute
) -> bool:
    """Give a layer a plug, with a blend node under those of the layers over
    it. Returns whether the layer took it."""
    now = wiring()
    if layer is root_layer(now):
        return False
    if locked(now, plug):
        log.warning(
            "Could not add the following locked attribute to the layer: %s.%s",
            names.name(plug.node),
            long_name(plug.node, plug.name),
        )
        return False
    if holds(now, layer, plug) is not None:
        return False
    node_type = _blend_type(plug)
    order = _ordered(now)
    end = plug
    for blend in blends_of(now, plug):
        holder = layer_of(now, blend.node)
        if holder is None or order.index(holder) < order.index(layer):
            break
        end = blend.node.attr(f"ia{blend.axis}")
    value = resolved(now, end)
    member = f"{names.name(plug.node)}.{plug.name}"
    own = names.name(layer)
    flags = {"nextAvailable": True}
    connect_attr(names.scene, wiring(), (member, f"{own}.dagSetMembers"), flags)
    blend_node = _new_blend(names, wiring, layer, node_type, _blend_name(plug, layer))
    _splice(names, wiring, end, blend_node)
    if resolved(wiring(), layer.attr("ovrd")) or node_type in (
        "animBlendNodeBoolean",
        "animBlendNodeEnum",
    ):
        # What goes over the rest starts as what was there
        blend_node.attr("ib")._write(value)
    elif node_type == _SCALE:
        multiplied = resolved(wiring(), layer.attr("sam")) == 1
        blend_node.attr("ib")._write(1.0 if multiplied else 0.0)
    if node_type == "animBlendNodeAdditiveDA" and _is_rotate(plug):
        _join_turns(names, wiring, layer, plug.node)
    return True


def _new_blend(
    names: Names, wiring: Callable[[], Wiring], layer: Node, node_type: str, name: str
) -> Node:
    """A blend node of a layer, with the weights the layer gives."""
    scene = names.scene
    name = resolved_name(names, name)
    if names.find(name):
        name = next_name(scene, name)
    blend = create_named(names, wiring, node_type, name)
    own, blended = names.name(layer), names.name(blend)
    place = wiring().free_element(layer, "bnds")
    plugs = [(f"{blended}.message", f"{own}.blendNodes[{place}]")]
    if node_type == _ROTATION:
        plugs.append((f"{own}.oram", f"{blended}.accumulationMode"))
    elif node_type == _SCALE:
        plugs.append((f"{own}.sam", f"{blended}.accumulationMode"))
    plugs.append((f"{own}.backgroundWeight", f"{blended}.weightA"))
    plugs.append((f"{own}.foregroundWeight", f"{blended}.weightB"))
    for pair in plugs:
        connect_attr(scene, wiring(), pair, {})
    return blend


def _splice(
    names: Names, wiring: Callable[[], Wiring], end: Attribute, blend: Node
) -> None:
    """Put a blend node between a plug and what gives it its value."""
    out = Plug(blend, 0, "o")
    under = blend.attr("ia")
    entry = wiring().into(end)
    if entry is None:
        under._write(resolved(wiring(), end))
        plugs = (wiring().name(out), f"{names.name(end.node)}.{end.name}")
        connect_attr(names.scene, wiring(), plugs, {})
        return
    position, source = entry
    redrive(names.scene, wiring(), position, out)
    _connect(names, wiring(), source, under)


def _connect(names: Names, wiring: Wiring, source: Plug, end: Attribute) -> None:
    """Connect a plug to one it goes to with no conversion."""
    given = Plug(end.node, 0, end.name)
    wiring.connect(source, given)


def _is_rotate(plug: Attribute) -> bool:
    """Whether a plug is one axis of the rotate of a transform."""
    return plug.node.is_transform and plug._path[-1][0] in ("rx", "ry", "rz")


def _join_turns(
    names: Names, wiring: Callable[[], Wiring], layer: Node, node: Node
) -> None:
    """Blend the three rotates of a node together once a layer has them."""
    parts = {}
    for axis in "xyz":
        blend = blend_in(wiring(), layer, node.attr(f"r{axis}"))
        if blend is None or blend.axis:
            return
        parts[axis] = blend.node
    name = _blend_name(node.attr("rx"), layer, True)
    joined = _new_blend(names, wiring, layer, _ROTATION, name)
    order = (f"{names.name(node)}.rotateOrder", f"{names.name(joined)}.rotateOrder")
    connect_attr(names.scene, wiring(), order, {})
    for axis, part in parts.items():
        _hand_over(names, wiring(), Blend(part, ""), Blend(joined, axis))
        discard(names.scene, wiring(), part)


def _hand_over(names: Names, wiring: Wiring, old: Blend, new: Blend) -> None:
    """Give a blend node what drives and what follows another for a channel."""
    for side in ("ia", "ib"):
        given = old.node.attr(side + old.axis)
        taking = new.node.attr(side + new.axis)
        entry = wiring.into(given)
        if entry is None:
            taking._write(resolved(wiring, given))
        else:
            _connect(names, wiring, entry[1], taking)
    for position, source, _ in list(wiring.entries(old.node)):
        if source.node is old.node and source.attribute == f"o{old.axis}":
            redrive(names.scene, wiring, position, Plug(new.node, 0, f"o{new.axis}"))


def _split_turns(
    names: Names,
    wiring: Callable[[], Wiring],
    layer: Node,
    plug: Attribute,
    joined: Node,
) -> None:
    """Blend each rotate of a node apart again."""
    for axis in "xyz":
        turn = plug.node.attr(f"r{axis}")
        kind = "animBlendNodeAdditiveDA"
        part = _new_blend(names, wiring, layer, kind, _blend_name(turn, layer))
        _hand_over(names, wiring(), Blend(joined, axis), Blend(part, ""))
    discard(names.scene, wiring(), joined)


def _take_out(
    names: Names,
    wiring: Callable[[], Wiring],
    layer: Node,
    plug: Attribute,
    kept: Any,
) -> None:
    """Take a plug out of a layer. What is under its blend node goes in its
    place, or `kept` when nothing drives the plug there."""
    position = holds(wiring(), layer, plug)
    if position is None:
        return
    blend = blend_in(wiring(), layer, plug)
    if blend is None:
        raise NotImplementedError(f"{plug} in {layer.name} with no blend node")
    if blend.axis:
        _split_turns(names, wiring, layer, plug, blend.node)
        blend = blend_in(wiring(), layer, plug)
        assert blend is not None  # one was made for each axis
    now = wiring()
    _unwire(names.scene, now, position, layer.attr("dsm"), keep=False)
    under = now.into(blend.node.attr("ia"))
    value = resolved(now, blend.node.attr("ia")) if kept is None else kept
    ends = []
    for place, source, destination in list(now.entries(blend.node)):
        if source.node is blend.node and source.attribute == "o":
            ends.append((place, destination))
    for place, destination in ends:
        if under is not None:
            redrive(names.scene, now, place, under[1])
            continue
        end = destination.node.attr(instanced(destination))
        _unwire(names.scene, now, place, end, keep=False)
        end._write(value)
    over = now.into(blend.node.attr("ib"))
    discard(names.scene, now, blend.node)
    if over is not None and over[1].node.type.startswith("animCurve"):
        curve = over[1].node
        if not now.ends(curve)[1]:
            discard(names.scene, now, curve)


def _names_layer(names: Names, word: str) -> bool:
    return any(node.type == "animLayer" for node, _ in names.find(word))


def emptied(
    names: Names, wiring: Callable[[], Wiring], args: tuple[Any, ...]
) -> tuple[Any, ...]:
    """What `delete` is to delete, with the layers under those it is given.
    Each plug is taken out of them first, and keeps the value it has when
    nothing else drives it."""
    if not any("." not in w and _names_layer(names, w) for w in strings(args)):
        return args
    targets, _ = named_to_go(wiring(), args, {})
    asked = [node for node, _ in targets if node.type == "animLayer"]
    layers: list[Node] = []
    for layer in _ordered(wiring()):
        if layer in asked or parent_layer(wiring(), layer) in layers:
            layers.append(layer)
    for layer in layers:
        if layer.locked and len(targets) == 1 and layer in asked:
            raise RuntimeError(f"Cannot delete locked node '{names.name(layer)}'.")
        if layer.locked:
            raise NotImplementedError(f"delete of the locked layer {layer.name}")
    held: dict[tuple[int, str], int] = {}
    plans = []
    for layer in layers:
        for _, member in members(wiring(), layer):
            plug = member.node.attr(instanced(member))
            key = (id(plug.node), plug.name)
            held[key] = held.get(key, 0) + 1
            blend = blend_in(wiring(), layer, plug)
            if blend is None:
                raise NotImplementedError(f"{plug} in {layer.name} with no blend node")
            kept = None
            if wiring().into(blend.node.attr(f"ia{blend.axis}")) is None:
                if blend.node.type == _SCALE:
                    # Maya adds what it multiplied once the layer goes
                    raise NotImplementedError(f"delete of {layer.name}, which scales")
                name = f"o{blend.axis}"
                kept = resolved(wiring(), blend.node.attr(name))
            plans.append((layer, plug, kept, key))
    for _, plug, kept, key in plans:
        if kept is not None and held[key] > 1:
            raise NotImplementedError(f"delete of the layers that blend {plug}")
    for layer, plug, kept, _ in plans:
        _take_out(names, wiring, layer, plug, kept)
    # A blend node named too went with its plug
    index = names.scene._names()
    left = [node for node, _ in targets if node in index.get(node.name, ())]
    left += [layer for layer in layers if layer not in asked]
    return tuple(names.name(node) for node in left)
