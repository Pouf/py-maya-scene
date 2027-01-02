"""`filterCurve`, the Euler filter and the one that leaves out keys."""

from __future__ import annotations

import logging
from bisect import bisect_left, bisect_right
from typing import TYPE_CHECKING, Any

from ..resolvers.file_attributes import maya_year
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

log = logging.getLogger(__name__)

_AXES = ("rotateX", "rotateY", "rotateZ")
# What the simplify filter takes, in seconds but the tolerance, a share of the
# values the keys span
_SIMPLIFIED = {
    "tolerance": 0.001,
    "timeTolerance": 0.0,
    "minTimeStep": 0.0,
    "maxTimeStep": 3600.0,
}


def _turned(wiring: Wiring, curve: Curve) -> tuple[Node, int] | None:
    """The node a curve turns and the axis, None for a curve that turns none."""
    _, driven = wiring.ends(curve.node)
    if not curve.timed:
        return None
    if len(driven) > 1:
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


def _simplified(times: list[float], values: list[float], flags: dict[str, Any]) -> Any:
    """The places of the keys a curve keeps its shape with, the first, the
    last and those past which the line from the key kept before leaves the
    tolerance."""
    given = {}
    for flag, default in _SIMPLIFIED.items():
        given[flag] = default if flags.get(flag) is None else float(flags[flag])
    reach = abs((max(values) - min(values)) * given["tolerance"])
    apart = given["timeTolerance"]
    last = len(times) - 1
    kept = [0]
    # The first key passed over as too near the next one
    passed = None
    for place in range(1, last):
        when, after = times[place], times[place + 1]
        if when == after:
            continue
        if apart > after - when:
            if passed is None:
                passed = when
                continue
            if apart > when - passed:
                continue
        passed = None
        start = kept[-1]
        span, whole = when - times[start], after - times[start]
        if span < given["minTimeStep"]:
            continue
        if whole <= given["maxTimeStep"]:
            risen = values[place] - values[start]
            slope = (values[place + 1] - values[start]) / whole
            if (
                (risen - reach) * (1.0 / span)
                <= slope
                <= (risen + reach) * (1.0 / span)
            ):
                continue
        kept.append(place)
    return kept + [last] if last else kept


def _simplify(wiring: Wiring, curve: Curve, flags: dict[str, Any], new: Any) -> None:
    """Leave out the keys in a range that the shape of a curve does without.
    Maya makes the others again with the tangents of new keys."""
    low, high = flags.get("startTime"), flags.get("endTime")
    if low is not None and high is not None:
        if low == high:
            raise NotImplementedError("filterCurve -filter simplify at one time")
        low, high = min(low, high), max(low, high)
    first, end = 0, len(curve.inputs)
    if low is not None:
        first = bisect_left(curve.inputs, curve.on_tick(low))
    if high is not None:
        end = bisect_right(curve.inputs, curve.on_tick(high))
    if first >= end:
        raise RuntimeError("Cannot simplify as no keys were found in the time range")
    times = [given / curve.fps for given in curve.inputs[first:end]]
    kept = [first + i for i in _simplified(times, curve.values[first:end], flags)]
    left = list(range(first, first + len(kept)))
    if curve.node.attr("ktv").locked:
        left = list(range(first, end))
        wiring.selected_keys.set(curve.node, left)
        return
    keys = Keys(curve.node)
    for place in kept:
        keys.codes[place] = list(new)
        keys.locks[place] = True
        keys.weight_locks[place] = keys.breakdowns[place] = False
        keys.fixed[place] = [(1.0, 0.0), (1.0, 0.0)]
        keys.before[place] = -1
    keys.touch(kept)
    keys.remove(sorted(set(range(first, end)) - set(kept)))
    keys.write(wiring)
    wiring.selected_keys.set(curve.node, left)


def _of_time(wiring: Wiring, words: list[str], simple: bool) -> list[Curve]:
    """The curves the words name, those Maya does not filter left out."""
    curves = curves_of(wiring, words, unlocked=True)
    driven = [curve for curve in curves if not curve.timed]
    if not driven:
        return curves
    year = maya_year(wiring.names.scene.version)
    if year < 2025 and (year > 2022 or simple):
        # Maya 2022 crashes on the simplify filter
        raise NotImplementedError(f"filterCurve of {driven[0].name}")
    if year >= 2025:
        for curve in driven:
            log.warning(
                f"Skipping curve {curve.name} because it isn't time-based and the "
                "command only works on time-based curves."
            )
        curves = [curve for curve in curves if curve.timed]
    return curves


def filter_curve(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any], new: tuple[int, int]
) -> int:
    """Take the jumps out of the rotations the curves key, or leave out the
    keys they keep their shape without, with `new` the tangents of a new key.
    Returns how many curves the words name."""
    handled = ("filter", "startTime", "endTime", *_SIMPLIFIED)
    check_flags("filterCurve", flags, handled)
    kind = flags.get("filter", "euler")
    if kind not in ("euler", "simplify"):
        raise NotImplementedError(f"filterCurve -filter {kind}")
    curves = _of_time(wiring, strings(args), kind == "simplify")
    if curves:
        wiring.selected_keys.clear()
    if kind == "simplify":
        for curve in curves:
            if curve.inputs and not curve.node.is_referenced:
                _simplify(wiring, curve, flags, new)
        return len(curves)
    turned: dict[int, tuple[Node, dict[int, Keys]]] = {}
    for curve in curves:
        if curve.node.is_referenced or curve.node.attr("ktv").locked:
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
    for curve in curves:
        if curve.inputs:
            first, last = 0, len(curve.inputs) - 1
            if flags.get("startTime") is not None:
                first = _nearest(curve.inputs, flags["startTime"])
            if flags.get("endTime") is not None:
                last = _nearest(curve.inputs, flags["endTime"])
            wiring.selected_keys.set(curve.node, list(range(first, last + 1)))
    return len(curves)
