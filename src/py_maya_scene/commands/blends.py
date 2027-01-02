"""What the nodes Maya puts between two drivers of a plug give, `pairBlend`
between keys and a constraint, `blendWeighted` which adds up driven keys."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..binary.scene_chunks import angles_quaternion
from .attributes import _indices, internal, resolved
from .transforms import maya_angles, quaternion_matrix, slerp

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .attributes import Seen
    from .connections import Wiring

_AXES = "xyz"
_OUTPUTS = frozenset(("ot", "otx", "oty", "otz", "or", "orx", "ory", "orz"))


def computes(attribute: Attribute) -> bool:
    """Whether a plug is what a blend gives."""
    name = attribute._path[-1][0]
    if attribute.node.type == "pairBlend":
        return name in _OUTPUTS
    return attribute.node.type == "blendWeighted" and name == "o"


def output(wiring: Wiring, attribute: Attribute, seen: Seen) -> Any:
    """What a blend gives a plug it computes, in the scene's units."""
    node = attribute.node
    spec = attribute.spec
    assert spec is not None  # an attribute of the node type
    if node.type == "blendWeighted":
        return _added(wiring, node, seen)
    if spec.children:
        return tuple(output(wiring, node.attr(name), seen) for name in spec.children)
    letter, axis = spec.short_name[1:]
    number = _blended(wiring, node, letter, axis, seen)
    return attribute._convert(number, spec.kind, True)


def _added(wiring: Wiring, node: Node, seen: Seen) -> float:
    """The inputs of a `blendWeighted` added up, each by its weight."""
    total = 0.0
    for index in _indices(wiring, node.attr("i")):
        weight = float(resolved(wiring, node.attr(f"w[{index}]"), seen))
        total += weight * internal(wiring, node.attr(f"i[{index}]"), seen)
    return total


def _blended(wiring: Wiring, node: Node, letter: str, axis: str, seen: Seen) -> float:
    """One number a `pairBlend` gives, a translate or a rotate by `letter`,
    in centimetres or radians."""
    mode = resolved(wiring, node.attr("rm" if letter == "r" else f"t{axis}m"), seen)
    if mode in (1, 2):
        # It gives one of its sides as it is
        return internal(wiring, node.attr(f"i{letter}{axis}{mode}"), seen)
    weight = float(resolved(wiring, node.attr("w"), seen))
    if letter == "t" or not resolved(wiring, node.attr("ri"), seen):
        first = internal(wiring, node.attr(f"i{letter}{axis}1"), seen)
        second = internal(wiring, node.attr(f"i{letter}{axis}2"), seen)
        return (1.0 - weight) * first + weight * second
    order = resolved(wiring, node.attr("ro"), seen)
    turns = []
    for side in "12":
        angles = [internal(wiring, node.attr(f"ir{a}{side}"), seen) for a in _AXES]
        turns.append(angles_quaternion(angles, order))
    turned = slerp(turns[0], turns[1], weight, 0)
    return maya_angles(quaternion_matrix(turned), order)[_AXES.index(axis)]
