"""The nodes Maya makes when a plug gets a second driver. Keys on a plug a
constraint or a connection drives, and a constraint on a plug something
drives, go through a `pairBlend`. The driven keys of several drivers add up
in a `blendWeighted`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, NamedTuple, Sequence

from ..resolvers.attribute_specs import NUMBER_KINDS
from .attributes import _details, _indices, locked, resolved
from .connections import (
    Plug,
    adder,
    curve_or_none,
    first_sides,
    instanced,
    key_plug,
)
from .curves import curve_read
from .edits import (
    _conversion,
    add_attr,
    connect_attr,
    convert_from,
    delete_attr,
    link,
    redrive,
    set_attr,
)
from .node_edits import (
    create_node,
)
from .node_removal import discard
from .nodes import has_attribute, is_a, long_name

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

_CHANNELS = ("tx", "ty", "tz", "rx", "ry", "rz")
# What tells whether a `pairBlend` blends a channel or gives one side of it
_MODES = {"tx": "txm", "ty": "tym", "tz": "tzm", "rx": "rm", "ry": "rm", "rz": "rm"}
_SECOND_SIDE = 2


class Driven(NamedTuple):
    """A channel of a node with what drives it and the place of the
    connection."""

    plug: Attribute
    position: int
    source: Plug

    @property
    def channel(self) -> str:
        return str(self.plug._path[-1][0])


class Blended(NamedTuple):
    """A `pairBlend` made for a constraint, with the channels it took."""

    node: Node
    taken: list[Driven]
    # The plug that drives its weight, None when the node had it already
    weight: str | None


def takes_keys(wiring: Wiring, plug: Attribute, timed: bool) -> bool:
    """Whether Maya keys a plug, over time or with `timed` off by a driver.
    Something else than a curve must drive a translate or a rotate, which
    it blends with the keys. Driven keys do not go through two blends."""
    if plug.spec is not None and plug.spec.kind not in NUMBER_KINDS:
        # Text and data take no key
        return False
    details = _details(plug)
    if not details.connectable or not details.writable:
        return False
    sides = first_sides(wiring, plug)
    if not timed and sides and not curve_or_none(wiring, sides[0]):
        return False
    found = wiring.into(key_plug(wiring, plug))
    if found is None:
        return True
    source = found[1].node
    if is_a(source, "animCurve"):
        # Driven keys take no key over time
        return curve_read(wiring, source).timed or not timed
    if adder(wiring, plug) is not None:
        return not timed
    if is_a(source, "animBlendNodeBase"):
        raise NotImplementedError(f"keys of {plug}, in animation layers")
    if not plug.node.is_transform or plug._path[-1][0] not in _CHANNELS:
        return False
    _grouped(wiring, plug)
    return True


def _taken(wiring: Wiring, node: Node, channels: Sequence[str]) -> list[Driven]:
    """The channels that something else than a curve drives."""
    found = []
    for channel in channels:
        plug = node.attr(channel)
        entry = wiring.into(plug)
        if entry is None or is_a(entry[1].node, "animCurve"):
            continue
        if is_a(entry[1].node, "animBlendNodeBase"):
            raise NotImplementedError(f"keys next to {plug}, in animation layers")
        if adder(wiring, plug) is not None:
            raise NotImplementedError(f"keys next to {plug}, the sum of driven keys")
        found.append(Driven(plug, *entry))
    return found


def _grouped(wiring: Wiring, plug: Attribute) -> list[Driven]:
    """The channels that go in one `pairBlend` with the plug, the translates
    or the rotates, both when a parent constraint drives one of them."""
    letter = plug._path[-1][0][0]
    group = [name for name in _CHANNELS if name[0] == letter]
    taken = _taken(wiring, plug.node, group)
    if any(driven.source.node.type == "parentConstraint" for driven in taken):
        taken = _taken(wiring, plug.node, _CHANNELS)
    for driven in taken:
        if locked(wiring, driven.plug):
            raise RuntimeError(
                f"Connection not made: '{wiring.name(driven.source)}' -> "
                f"'{wiring.names.name(plug.node)}."
                f"{long_name(plug.node, driven.channel)}'.  Destination is locked."
            )
    return taken


def _put(
    names: Names, wiring: Callable[[], Wiring], taken: list[Driven], side: int
) -> Node:
    """A new `pairBlend` in the place of what drives the channels, which
    goes into one of its sides."""
    blend = create_node(names.scene, names, wiring, ("pairBlend",), {})
    assert blend is not None  # not a shared node
    for driven in taken:
        out = Plug(blend, 0, f"o{driven.channel}")
        redrive(names.scene, wiring(), driven.position, out)
    for driven in taken:
        source = driven.source
        given = source.node.attr(instanced(source))
        side_name = f"i{driven.channel}{side}"
        end = wiring().plug(f"{names.name(blend)}.{side_name}")
        # The source was in the units of the channel already
        link(names.scene, wiring(), source, given, end, blend.attr(side_name), None)
    return blend


def _leaf(node: Node) -> str:
    return node.name.rpartition("->")[2].rpartition(":")[2]


def _weigh(
    names: Names,
    wiring: Callable[[], Wiring],
    blend: Node,
    node: Node,
    name: str,
    value: int,
) -> str | None:
    """Drive the weight of a `pairBlend` from a new attribute of the node,
    named after what drives it."""
    for part in (_leaf(node), "Constraint", "_"):
        name = name.replace(part, "")
    name = f"blend{name[:1].upper()}{name[1:]}"
    if has_attribute(node, name):
        # Maya then leaves the weight alone
        return None
    flags = {
        "longName": name,
        "shortName": name,
        "attributeType": "double",
        "cachedInternally": True,
        "keyable": True,
        "defaultValue": 1,
        "softMinValue": 0,
        "softMaxValue": 1,
    }
    add_attr(names.scene, names, {}, (names.name(node),), flags)
    plug = f"{names.name(node)}.{name}"
    if value != 1:
        set_attr(wiring(), (plug, value), {})
    connect_attr(names.scene, wiring(), (plug, f"{names.name(blend)}.weight"), {})
    return plug


def blend_keys(
    names: Names, wiring: Callable[[], Wiring], plug: Attribute
) -> Attribute:
    """Blend the keys a plug is to get with what drives it, and return the
    input that takes them. The weight starts at the side of the keys."""
    node = plug.node
    taken = _grouped(wiring(), plug)
    values = [resolved(wiring(), driven.plug) for driven in taken]
    blend = _put(names, wiring, taken, _SECOND_SIDE)
    for driven, value in zip(taken, values):
        blend.attr(f"i{driven.channel}1")._write(value)
    _weigh(names, wiring, blend, node, _leaf(taken[0].source.node), 0)
    for mode in sorted(set(_MODES.values())):
        blend.attr(mode)._write(_SECOND_SIDE)
    return blend.attr(f"i{plug._path[-1][0]}1")


def open_side(wiring: Wiring, keyed: Attribute) -> None:
    """Have a `pairBlend` blend the channel of an input that gets keys."""
    blend = keyed.node
    if blend.type == "pairBlend":
        mode = blend.attr(_MODES[keyed._path[-1][0][1:3]])
        if mode.value:
            mode._write(0)
            wiring.held.dirtied(blend)


def side_value(wiring: Wiring, plug: Attribute, keyed: Attribute) -> float:
    """The value a key over time takes when it is given none, on the input
    `keyed` of the last `pairBlend` behind the plug. With it the blends give
    the value the plug has. An input with no keys yet takes what its blend
    gives."""
    fresh = wiring.into(keyed) is None
    value = float(resolved(wiring, plug))
    for side in first_sides(wiring, plug):
        blend = side.node
        if blend.attr("ri").value:
            raise NotImplementedError(f"the value of {plug} for a key, by quaternions")
        weight = float(resolved(wiring, blend.attr("w")))
        second = float(resolved(wiring, blend.attr(f"{side._path[-1][0][:3]}2")))
        if fresh and blend is keyed.node:
            return (1.0 - weight) * float(resolved(wiring, keyed)) + weight * second
        if weight != 1.0:
            value = (value - weight * second) / (1.0 - weight)
    return value


def blend_constraint(
    names: Names,
    wiring: Callable[[], Wiring],
    constraint: Node,
    node: Node,
    outputs: list[tuple[str, str]],
    called: str,
) -> Blended:
    """Blend what a constraint gives with what drives the channels of the
    node. `outputs` holds the long names of the plugs of the constraint,
    each with the channel it is for. The weight starts at its side, driven by
    an attribute named after the name `called`."""
    taken = []
    for _, channel in outputs:
        entry = wiring().into(node.attr(channel))
        if entry is not None:
            taken.append(Driven(node.attr(channel), *entry))
    blend = _put(names, wiring, taken, 1)
    blend_name, name = names.name(blend), names.name(node)
    fed = [driven.channel for driven in taken]
    scene = names.scene
    for _, channel in outputs:
        if channel not in fed:
            plugs = (f"{blend_name}.o{channel}", f"{name}.{channel}")
            connect_attr(scene, wiring(), plugs, {})
    weight = _weigh(names, wiring, blend, node, called, 1)
    if any(channel[0] == "r" for _, channel in outputs):
        plugs = (f"{name}.rotateOrder", f"{blend_name}.rotateOrder")
        connect_attr(scene, wiring(), plugs, {})
    for output, channel in outputs:
        side = f"{blend_name}.i{channel}{_SECOND_SIDE}"
        connect_attr(scene, wiring(), (f"{names.name(constraint)}.{output}", side), {})
    blending = {_MODES[channel] for channel in fed}
    for mode in sorted(set(_MODES.values()) - blending):
        blend.attr(mode)._write(_SECOND_SIDE)
    return Blended(blend, taken, weight)


def unblend(names: Names, wiring: Callable[[], Wiring], made: Blended) -> None:
    """Take a `pairBlend` out again, when its constraint cannot be made."""
    for driven in made.taken:
        redrive(names.scene, wiring(), driven.position, driven.source)
    discard(names.scene, wiring(), made.node)
    if made.weight is not None:
        delete_attr(names.scene, wiring(), (made.weight,), {})


def add_up(
    names: Names, wiring: Callable[[], Wiring], plug: Attribute, curve: Node
) -> None:
    """Add what a curve gives to what drives a plug, in the `blendWeighted`
    that drives it or in a new one."""
    scene = names.scene
    summing = adder(wiring(), plug)
    if summing is None:
        entry = wiring().into(plug)
        assert entry is not None  # something drives the plug
        position, source = entry
        summing = create_node(scene, names, wiring, ("blendWeighted",), {})
        assert summing is not None  # not a shared node
        out = Plug(summing, 0, "o")
        conversion = _conversion(scene, summing.attr("o"), plug)
        if conversion is not None:
            out = convert_from(scene, wiring(), out, conversion)
        redrive(scene, wiring(), position, out)
        plugs = (wiring().name(source), f"{names.name(summing)}.input[0]")
        connect_attr(scene, wiring(), plugs, {})
    # Maya leaves the elements of the drivers that went
    index = max(_indices(wiring(), summing.attr("i")), default=-1) + 1
    plugs = (f"{names.name(curve)}.output", f"{names.name(summing)}.input[{index}]")
    connect_attr(scene, wiring(), plugs, {})
    summing.attr("c")._write(-1)
