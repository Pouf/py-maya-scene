"""The plugs Maya computes that are worked out here, each by the module that
knows its node."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any, Callable

from ..resolvers.attribute_specs import NUMBER_KINDS
from ..units import frames_per_second
from . import blends, constraints, expressions, image_planes, layers, utilities
from .attributes import _drivers, resolved
from .boxes import plug_box
from .curves import curve_read
from .transforms import plug_matrix, plug_world_position

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from .attributes import Seen
    from .connections import Wiring

# The matrices a DAG node computes, by short name
_MATRICES = frozenset(("m", "im", "xm", "wm", "wim", "pm", "pim"))
# Where a locator is, by short name
_PLACES = frozenset(("wp", "wpx", "wpy", "wpz"))
# What a DAG node tells of its box, by short name
_BOXES = frozenset(
    "bbmn bbnx bbny bbnz bbmx bbxx bbxy bbxz bbsi bbsx bbsy bbsz c bcx bcy bcz".split()
)


def worker(
    attribute: Attribute, seen: Seen
) -> Callable[[Wiring, Attribute], Any] | None:
    """What works out the value of a plug, in the scene's units, None for a
    plug the file stores or one that only Maya computes."""
    node = attribute.node
    if node.type.startswith("animCurve"):
        return partial(_curve_value, seen=seen) if attribute.name == "o" else None
    if blends.computes(attribute):
        return partial(blends.output, seen=seen)
    for module in (layers, constraints, expressions, image_planes, utilities):
        if module.computes(attribute):
            return module.output
    spec = attribute.spec
    if spec is None or not node.is_dag:
        return None
    if spec.short_name in _MATRICES:
        return plug_matrix
    if node.type == "locator" and spec.short_name in _PLACES:
        return plug_world_position
    return plug_box if spec.short_name in _BOXES else None


def _curve_value(wiring: Wiring, output: Attribute, seen: Seen) -> Any:
    """The output of an animation curve, at the time `getAttr -time` asks,
    else at the time the file was saved at, or for a curve of no time at
    the value its input gets."""
    node = output.node
    curve = curve_read(wiring, node)
    given = node.attr("i")
    if curve.timed:
        if _drivers(wiring, given):
            raise NotImplementedError(f"{output} is not stored, Maya computes it")
        frames = wiring.time
        if frames is None:
            time = wiring.names.one("time1")[0].attr("o")
            if not time._exact_records():
                raise NotImplementedError(f"{output} is not stored, Maya computes it")
            frames = time.value
        number = frames / frames_per_second(node.scene.units.time)
    else:
        number = float(resolved(wiring, given, seen))
    spec = output.spec
    kind = spec.kind if spec is not None and spec.kind in NUMBER_KINDS else None
    return output._convert(curve.value(number), kind, True)
