"""Animation curves as Maya reads them: their keys, the tangents Maya gives
each tangent type, and their value at a time or an input, evaluated by the
port of AnimX.

Tangents are in seconds and internal units (centimetres, radians), x along
time and y along the value, as `keyTangent -ix -iy -ox -oy` gives them.
Unweighted tangents are one long, weighted ones three times the step to
their control point.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from ..binary.scene_chunks import float32
from ..resolvers.attribute_specs import NUMBER_KINDS
from ..units import frames_per_second
from .animx import Key, auto_tangent, evaluate, flat_tangent
from .flags import check_flags, strings
from .nodes import (
    check_plug,
    has_attribute,
    indexed,
    is_a,
    long_name,
    unaliased,
)

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring

# The tangent types of `kit`, `kot` and `tan`, measured in Maya 2022 and 2025
TANGENT_TYPES = {
    1: "fixed",
    2: "linear",
    3: "flat",
    5: "step",
    9: "spline",
    10: "clamped",
    16: "plateau",
    17: "stepnext",
    18: "auto",
    27: "automix",
    28: "autoease",
}
INFINITY_TYPES = {
    0: "constant",
    1: "linear",
    3: "cycle",
    4: "cycleRelative",
    5: "oscillate",
}
# Kinds of number of a curve's output, by the last letter of its type
_OUTPUTS = {"L": "linear", "A": "angle", "T": "time", "U": None}
# Clamped tangents go flat next to a key this close in value, internal units
_CLAMPED = 0.05


class Curve:
    """The keys of an animation curve node, in seconds for a curve of time
    and in internal units."""

    def __init__(self, node: Node) -> None:
        kind = node.type
        if not kind.startswith("animCurve") or len(kind) != len("animCurve") + 2:
            raise NotImplementedError(f"the keys of {node.name}, a {kind}")
        self.timed = kind[-2] == "T"
        output = kind[-1]
        self.of_time = output == "T"
        if output not in _OUTPUTS:
            raise NotImplementedError(f"the value of {node.name}, a {kind}")
        units = node.scene.units
        size = units.size(_OUTPUTS[output]) if _OUTPUTS[output] else 1.0
        fps = frames_per_second(units.time)
        if output == "A" and node.attr("roti").value not in (1, 2):
            raise NotImplementedError(f"the quaternion rotation of {node.name}")
        self.name = node.name
        self.node = node
        self.size = size
        self.fps = fps
        # Maya writes `wgt` for unweighted curves only
        weighted = node.attr("wgt")
        self.weighted = bool(weighted.value) if weighted._exact_records() else True
        self.pre = INFINITY_TYPES[node.attr("pre").value]
        self.post = INFINITY_TYPES[node.attr("pst").value]
        self.times: list[float] = []
        self.values: list[float] = []
        # Inputs as the file gives them, frames for a curve of time
        self.inputs: list[float] = []
        # Values as the file gives them, in the scene's units
        self.given: list[float] = []
        keys = node.attr("ktv")
        # A curve made a moment ago has no key yet
        pairs = keys.value if keys._element_indices() else []
        for when, value in pairs:
            self.inputs.append(when)
            self.times.append(when / fps if self.timed else when)
            self.values.append(value * size)
            self.given.append(value)
        default = node.attr("tan").value
        stored = {}
        for name in ("kit", "kot", "kix", "kiy", "kox", "koy", "ktl", "kwl", "kbd"):
            stored[name] = _elements(node, name)
        self.types: list[tuple[str, str]] = []
        self._stored: list[tuple[tuple[float, float], tuple[float, float]]] = []
        self._given: list[tuple[bool, bool]] = []
        for index in range(len(self.times)):
            pair = []
            for name in ("kit", "kot"):
                code = int(stored[name].get(index, default))
                if code not in TANGENT_TYPES:
                    raise NotImplementedError(f"the tangent type {code} of {node.name}")
                pair.append(TANGENT_TYPES[code])
            self.types.append((pair[0], pair[1]))
            # A fixed tangent the file leaves out is flat
            tangent_in = (stored["kix"].get(index, 1.0), stored["kiy"].get(index, 0.0))
            tangent_out = (stored["kox"].get(index, 1.0), stored["koy"].get(index, 0.0))
            self._stored.append((tangent_in, tangent_out))
            # Maya keeps the tangents a file stores, of every type
            given_in = index in stored["kix"] and index in stored["kiy"]
            given_out = index in stored["kox"] and index in stored["koy"]
            self._given.append((given_in, given_out))
        self.locks = {index: bool(value) for index, value in stored["ktl"].items()}
        self.weight_locks = {
            index: bool(value) for index, value in stored["kwl"].items()
        }
        self.breakdowns = {index: bool(value) for index, value in stored["kbd"].items()}

    def tangents(self, index: int) -> tuple[float, float, float, float]:
        """The in and out tangents of a key, x and y each."""
        tangent_in = self._tangent(index, True)
        tangent_out = self._tangent(index, False)
        return tangent_in[0], tangent_in[1], tangent_out[0], tangent_out[1]

    def _tangent(self, index: int, inward: bool) -> tuple[float, float]:
        kind = self.types[index][0 if inward else 1]
        time, value = self.times[index], self.values[index]
        count = len(self.times)
        previous = (self.times[index - 1], self.values[index - 1]) if index else None
        following = None
        if index + 1 < count:
            following = (self.times[index + 1], self.values[index + 1])
        side = 0 if inward else 1
        if kind == "fixed" or self._given[index][side]:
            return self._stored[index][side]
        if kind in ("auto", "automix", "autoease"):
            return auto_tangent(
                inward, kind, time, value, previous, following, self.weighted
            )
        if kind == "stepnext" or (kind == "step" and not inward):
            return 0.0, 0.0
        if kind == "linear":
            neighbour = previous if inward else following
            if neighbour is None:
                return 0.0, 0.0
            return self._sloped(
                inward, time, previous, following, _slope(time, value, neighbour)
            )
        if kind in ("flat", "step"):
            return flat_tangent(inward, time, previous, following, self.weighted)
        slope = _spline(time, value, previous, following)
        if kind == "clamped":
            for neighbour in (previous, following):
                if neighbour is not None and abs(value - neighbour[1]) <= _CLAMPED:
                    slope = 0.0
        elif kind == "plateau" and not _inside(time, value, previous, following, slope):
            slope = 0.0
        return self._sloped(inward, time, previous, following, slope)

    def _sloped(
        self,
        inward: bool,
        time: float,
        previous: tuple[float, float] | None,
        following: tuple[float, float] | None,
        slope: float,
    ) -> tuple[float, float]:
        """A tangent of a slope, one long, or for a weighted curve as long
        as the span on its side, the other side at an end."""
        if self.weighted:
            x, _ = flat_tangent(inward, time, previous, following, True)
            return x, slope * x
        length = math.sqrt(1.0 + slope * slope)
        return 1.0 / length, slope / length

    def keys(self) -> list[Key]:
        found = []
        count = len(self.times)
        for index in range(count):
            in_x, in_y, out_x, out_y = self.tangents(index)
            out_type = self.types[index][1]
            span = "curve"
            if out_type in ("step", "stepnext"):
                span = out_type
            elif out_type == "linear" and index + 1 < count:
                if self.types[index + 1][0] == "linear":
                    span = "linear"
            found.append(
                Key(
                    self.times[index],
                    self.values[index],
                    in_x,
                    in_y,
                    out_x,
                    out_y,
                    span,
                )
            )
        return found

    def value(self, given: float) -> float:
        """The value at a time in seconds, or at an input, internal units.
        Maya holds the input of a curve of no time as a 32 bit float."""
        if not self.timed:
            given = float32(given)
        value = evaluate(given, self.keys(), self.pre, self.post, self.weighted)
        if self.of_time:
            # A time comes out in whole ticks
            return float(math.floor(value))
        return value


def _elements(node: Node, name: str) -> dict[int, Any]:
    """The elements a node stores of a multi of numbers, by index. Its
    records are read once for all of them."""
    multi = node.attr(name)
    spec = multi.spec
    kind = spec.kind if spec is not None and spec.storable else None
    leaves = {}
    if kind in NUMBER_KINDS and len(multi._path) == 1:
        leaves = multi._number_leaves()
    internal = node.scene._storage.internal_units
    found = {}
    for index in multi._element_indices():
        element = node.attr(f"{name}[{index}]")
        sources = leaves.get((index,))
        if sources is None:
            # No record holds a number for it
            found[index] = element.value
        else:
            found[index] = element._convert(sources[-1][2], kind, internal)
    return found


def _slope(time: float, value: float, neighbour: tuple[float, float]) -> float:
    return (neighbour[1] - value) / (neighbour[0] - time)


def _spline(
    time: float,
    value: float,
    previous: tuple[float, float] | None,
    following: tuple[float, float] | None,
) -> float:
    """The slope through the neighbours, to the one neighbour at an end."""
    if previous is not None and following is not None:
        return (following[1] - previous[1]) / (following[0] - previous[0])
    neighbour = previous if previous is not None else following
    if neighbour is None:
        return 0.0
    return _slope(time, value, neighbour)


def _inside(
    time: float,
    value: float,
    previous: tuple[float, float] | None,
    following: tuple[float, float] | None,
    slope: float,
) -> bool:
    """Whether a plateau tangent keeps the curve between the key and its
    neighbours: its control points a third of each span away stay within
    the values of the keys. Ends go flat."""
    if previous is None or following is None:
        return False
    for neighbour in (previous, following):
        control = value + slope * (neighbour[0] - time) / 3.0
        if not min(value, neighbour[1]) <= control <= max(value, neighbour[1]):
            return False
    return True


def curves_of(wiring: Wiring, words: list[str], unlocked: bool = False) -> list[Curve]:
    """The curves named, or driving the plugs or the one animated plug of
    the nodes named. `unlocked` leaves out the curves of locked plugs,
    as `keyframe` does."""
    names = wiring.names
    found = []
    for word in words:
        node_name, dot, _ = word.partition(".")
        node, _ = names.one(node_name)
        if not dot and is_a(node, "animCurve"):
            found.append(Curve(node))
            continue
        asked = word.partition(".")[2]
        if dot:
            check_plug(word)
        if dot and not has_attribute(node, asked):
            asked = unaliased(node, asked)
        if dot and not (has_attribute(node, asked) and indexed(node, asked)):
            raise ValueError(f"No object matches name: {word}")
        wanted = set()
        if dot:
            wanted.add(long_name(node, asked))
            spec = node.attr(asked).spec
            # The keys of a compound are those of its children
            for child in spec.children if spec is not None else ():
                wanted.add(long_name(node, child))
        driving = []
        for _, source, destination in wiring.entries(node):
            if destination.node is not node:
                continue
            if dot and long_name(node, destination.attribute) not in wanted:
                continue
            if is_a(source.node, "animBlendNodeBase"):
                # Maya then answers for the curve of one of the layers
                raise NotImplementedError(f"keys of {word}, in animation layers")
            if unlocked and node.attr(destination.attribute).locked:
                continue
            if is_a(source.node, "animCurve"):
                driving.append(source.node)
        if len(driving) > 1:
            raise NotImplementedError(f"keys of {word}, which several curves drive")
        for curve_node in driving:
            found.append(Curve(curve_node))
    return found


def _range(flags: dict[str, Any], name: str) -> tuple[float, float] | None:
    given = flags.get(name)
    if given is None:
        return None
    if isinstance(given, (int, float)):
        return float(given), float(given)
    if isinstance(given, str) or len(given) != 2:
        raise NotImplementedError(f"keyframe -{name} {given}")
    return float(given[0]), float(given[1])


def _picked(curve: Curve, flags: dict[str, Any]) -> list[int]:
    """The keys the `time`, `float` and `index` flags keep."""
    kept = list(range(len(curve.inputs)))
    span = _range(flags, "time") if curve.timed else _range(flags, "float")
    if span is not None and not flags.get("eval"):
        kept = [i for i in kept if span[0] <= curve.inputs[i] <= span[1]]
    index = flags.get("index")
    if index is not None:
        low, high = (index, index) if isinstance(index, int) else index
        kept = [i for i in kept if low <= i <= high]
    return kept


_KEYFRAME_FLAGS = (
    "query",
    "timeChange",
    "floatChange",
    "valueChange",
    "keyframeCount",
    "indexValue",
    "breakdown",
    "eval",
    "time",
    "float",
    "index",
    "absolute",
    "name",
)


def keyframe_query(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """`keyframe -query` of curves, in the scene's units."""
    check_flags("keyframe", flags, _KEYFRAME_FLAGS)
    if not flags.get("query"):
        raise NotImplementedError("keyframe edits")
    curves = curves_of(wiring, strings(args), True)
    if flags.get("keyframeCount"):
        return sum(len(_picked(curve, flags)) for curve in curves)
    if flags.get("name"):
        return [curve.name for curve in curves] or None
    found: list[Any] = []
    for curve in curves:
        if flags.get("eval"):
            span = _range(flags, "time") if curve.timed else _range(flags, "float")
            if span is None and flags.get("time" if not curve.timed else "float"):
                # A time asks nothing of a curve of no time, and the reverse
                continue
            if span is None:
                raise NotImplementedError("keyframe -eval at the current time")
            if span[0] != span[1]:
                raise NotImplementedError("keyframe -eval of a range")
            given = span[0] / curve.fps if curve.timed else span[0]
            found.append(curve.value(given) / curve.size)
            continue
        for index in _picked(curve, flags):
            if flags.get("timeChange") and flags.get("valueChange") and curve.timed:
                # Maya gives the time and the value of each key in turn
                found += [curve.inputs[index], curve.values[index] / curve.size]
            elif flags.get("timeChange") and curve.timed:
                found.append(curve.inputs[index])
            elif flags.get("floatChange") and not curve.timed:
                found.append(curve.inputs[index])
            elif flags.get("valueChange"):
                found.append(curve.values[index] / curve.size)
            elif flags.get("indexValue"):
                found.append(index)
            elif flags.get("breakdown") and curve.breakdowns.get(index):
                found.append(curve.inputs[index])
    return found or None


_TANGENT_FLAGS = (
    "query",
    "inTangentType",
    "outTangentType",
    "ix",
    "iy",
    "ox",
    "oy",
    "inAngle",
    "outAngle",
    "inWeight",
    "outWeight",
    "lock",
    "weightLock",
    "weightedTangents",
    "time",
    "float",
    "index",
    "absolute",
)


def key_tangent_query(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """`keyTangent -query` of curves: the tangents as Maya gives them, x in
    seconds and y in internal units, angles in degrees and weights in the
    scene's units."""
    check_flags("keyTangent", flags, _TANGENT_FLAGS)
    asked = [
        flag
        for flag in flags
        if flag not in ("query", "time", "float", "index", "absolute")
    ]
    both = sorted(asked) == ["inTangentType", "outTangentType"]
    if len(asked) != 1 and not both:
        raise NotImplementedError(f"keyTangent query of {sorted(flags)}")
    # Maya gives the in and the out tangent type of each key in turn
    asked = ["inTangentType", "outTangentType"] if both else asked
    found: list[Any] = []
    for curve in curves_of(wiring, strings(args)):
        if asked == ["weightedTangents"]:
            found.append(curve.weighted)
            continue
        for index in _picked(curve, flags):
            for flag in asked:
                found.append(_tangent_answer(curve, index, flag))
    return found or None


def _tangent_answer(curve: Curve, index: int, flag: str) -> Any:
    if flag in ("inTangentType", "outTangentType"):
        return curve.types[index][0 if flag == "inTangentType" else 1]
    if flag == "lock":
        return curve.locks.get(index, True)
    if flag == "weightLock":
        return curve.weight_locks.get(index, False)
    in_x, in_y, out_x, out_y = curve.tangents(index)
    if flag in ("ix", "iy", "ox", "oy"):
        return {"ix": in_x, "iy": in_y, "ox": out_x, "oy": out_y}[flag]
    x, y = (in_x, in_y) if flag in ("inAngle", "inWeight") else (out_x, out_y)
    # In the scene's units, frames along time
    frames = x * curve.fps if curve.timed else x
    value = y / curve.size
    if flag in ("inAngle", "outAngle"):
        if frames == 0.0:
            return 0.0 if value == 0.0 else math.copysign(90.0, value)
        return math.degrees(math.atan(value / frames))
    if not curve.weighted:
        # One for a tangent, zero for none
        return math.sqrt(x * x + y * y)
    return math.sqrt(frames * frames + value * value) / 3.0


def find_keyframe(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> float:
    """The time of the first, last, next or previous key, next and previous
    from the current time. Curves of no time answer 0."""
    check_flags("findKeyframe", flags, ("which",))
    which = flags.get("which")
    if which not in ("first", "last", "next", "previous"):
        raise NotImplementedError(f"findKeyframe -which {which}")
    curves = curves_of(wiring, strings(args))
    if len(curves) != 1:
        raise NotImplementedError("findKeyframe of several curves")
    curve = curves[0]
    if not curve.timed or not curve.inputs:
        return 0.0
    if which == "first":
        return curve.inputs[0]
    if which == "last":
        return curve.inputs[-1]
    time = wiring.names.one("time1")[0].attr("o")
    if not time._exact_records():
        raise NotImplementedError("findKeyframe at a time the file does not store")
    now = time.value
    # Past the last key or before the first, Maya stops at the end
    if which == "next":
        later = [value for value in curve.inputs if value > now]
        return later[0] if later else curve.inputs[-1]
    earlier = [value for value in curve.inputs if value < now]
    return earlier[-1] if earlier else curve.inputs[0]
