"""`filterCurve`, the Euler filter."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..units import round_half_away, scene_value
from .animx import evaluate
from .attributes import resolved
from .curves import Curve, curves_of
from .flags import check_flags, strings
from .keys import Keys
from .nodes import is_a, long_name
from .transforms import closest_angles

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring

_AXES = ("rotateX", "rotateY", "rotateZ")


def _turned(wiring: Wiring, curve: Curve) -> tuple[Node, int] | None:
    """The node a curve turns and the axis, None for a curve that turns none."""
    _, driven = wiring.ends(curve.node)
    if not curve.timed or len(driven) > 1:
        raise NotImplementedError(f"filterCurve of {curve.name}")
    if not driven or not curve.node.type.endswith("A"):
        return None
    node = driven[0].node
    if is_a(node, "animBlendNodeBase"):
        # Maya leaves the curves of animation layers alone
        return None
    name = long_name(node, driven[0].attribute)
    if not node.is_transform or name.startswith("rotateAxis"):
        raise NotImplementedError(f"filterCurve of {curve.name}, which drives {name}")
    if name not in _AXES:
        return None
    if node.attr(name).locked:
        raise NotImplementedError(f"filterCurve of {curve.name}, locked")
    return node, _AXES.index(name)


def _unwind(axes: dict[int, Keys], order: int, flags: dict[str, Any]) -> None:
    """Give the keys of the curves of one rotation the angles nearest those
    of the key before, of the two sets that give the same rotation. An axis
    with no curve, or past its last key, counts as 0."""
    size = next(iter(axes.values())).node.scene.units.size("time")
    ticks = {}
    keyed: dict[int, dict[int, int]] = {}
    for axis, keys in axes.items():
        ticks[axis] = [round_half_away(when * size) for when in keys.inputs]
        keyed[axis] = {}
        for place, when in enumerate(ticks[axis]):
            keyed[axis].setdefault(when, place)
    asked = [flags.get(name) for name in ("startTime", "endTime")]
    if asked != [None, None] and len({tuple(times) for times in ticks.values()}) > 1:
        raise NotImplementedError("filterCurve of a range of keys at different times")
    low, high = asked
    shapes = {axis: keys.curve.keys() for axis, keys in axes.items()}
    before = None
    for when in sorted({time for times in ticks.values() for time in times}):
        if low is not None and when < round_half_away(low * size):
            continue
        if high is not None and when > round_half_away(high * size):
            break
        angles = [0.0, 0.0, 0.0]
        places = {}
        for axis, times in ticks.items():
            curve = axes[axis].curve
            if when in keyed[axis]:
                places[axis] = keyed[axis][when]
                angles[axis] = curve.values[places[axis]]
            elif when < times[-1]:
                seconds = when / (size * curve.fps)
                angles[axis] = evaluate(
                    seconds, shapes[axis], curve.pre, curve.post, curve.weighted
                )
        if before is not None:
            angles = closest_angles(angles, before, order)
        before = angles
        for axis, place in places.items():
            keys = axes[axis]
            if angles[axis] != keys.curve.values[place]:
                keys.values[place] = scene_value(angles[axis], "angle", keys.curve.size)
                keys.touch([place])


def _nearest(times: list[float], when: float) -> int:
    """The key nearest a time, the later of two as near."""
    return min(range(len(times)), key=lambda index: (abs(times[index] - when), -index))


def filter_curve(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> int:
    """Take the jumps out of the rotations the curves key. Returns how many
    curves the words name."""
    check_flags("filterCurve", flags, ("filter", "startTime", "endTime"))
    if flags.get("filter", "euler") != "euler":
        raise NotImplementedError(f"filterCurve -filter {flags['filter']}")
    curves = curves_of(wiring, strings(args), unlocked=True)
    turned: dict[int, tuple[Node, dict[int, Keys]]] = {}
    for curve in curves:
        if curve.node.is_referenced:
            # Maya leaves the curves of referenced files as they are
            continue
        found = _turned(wiring, curve)
        if found is not None and curve.inputs:
            node, axis = found
            _, axes = turned.setdefault(id(node), (node, {}))
            axes[axis] = Keys(curve.node)
    for node, axes in turned.values():
        _unwind(axes, int(resolved(wiring, node.attr("rotateOrder"))), flags)
    for _, axes in turned.values():
        for keys in axes.values():
            if keys.touched:
                keys.write(wiring)
    # Maya leaves the keys selected from the one nearest each end of the range
    wiring.selected_keys.clear()
    for curve in curves:
        if curve.inputs:
            first, last = 0, len(curve.inputs) - 1
            if flags.get("startTime") is not None:
                first = _nearest(curve.inputs, flags["startTime"])
            if flags.get("endTime") is not None:
                last = _nearest(curve.inputs, flags["endTime"])
            wiring.selected_keys.set(curve.node, list(range(first, last + 1)))
    return len(curves)
