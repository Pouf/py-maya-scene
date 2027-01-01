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
from copy import copy
from typing import TYPE_CHECKING, Any

from ..binary.scene_chunks import float32
from ..resolvers.attribute_specs import NUMBER_KINDS
from ..resolvers.file_attributes import maya_year
from ..resolvers.type_details import attribute_order
from ..units import frames_per_second, round_half_away, scene_value
from .animx import Key, auto_tangent, evaluate, flat_tangent
from .connections import key_plug
from .flags import check_flags, several, strings
from .nodes import (
    check_plug,
    has_attribute,
    having,
    indexed,
    is_a,
    long_name,
    owner,
    unaliased,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

# The tangent types of `kit`, `kot` and `tan`, measured in Maya 2022 and 2025
TANGENT_TYPES = {
    1: "fixed",
    2: "linear",
    3: "flat",
    5: "step",
    6: "slow",
    7: "fast",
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
# The slope of the tangent types that have one of their own, in internal units
# a second
_SLOPES = {"slow": 0.5772, "fast": 1.732}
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
        self.ticks = units.size("time")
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
        for stored_input, value in pairs:
            when = self.on_tick(stored_input)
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

    def on_tick(self, given: float) -> float:
        """An input as Maya holds it, the time of a key in whole ticks."""
        if not self.timed or math.isinf(given):
            return given
        return scene_value(
            float(round_half_away(given * self.ticks)), "time", self.ticks
        )

    def span(self, flags: dict[str, Any]) -> tuple[float, float] | None:
        """The range of inputs the `time` or the `float` flag gives, open with
        neither, None for a range of the kind the curve does not have."""
        own, other = ("time", "float") if self.timed else ("float", "time")
        if flags.get(own) is not None:
            low, high = key_range(flags[own])
            return self.on_tick(low), self.on_tick(high)
        if flags.get(other) is not None:
            return None
        return -math.inf, math.inf

    def remade(
        self,
        inputs: list[float],
        values: list[float],
        types: list[tuple[str, str]],
        tangents: list[tuple[tuple[float, float], tuple[float, float]]],
        given: bool = False,
    ) -> Curve:
        """The curve with other keys, nothing stored. The tangents of the
        other types than fixed come of the types unless they are `given`."""
        curve = copy(self)
        curve.inputs = inputs
        curve.times = [when / self.fps if self.timed else when for when in inputs]
        curve.given = values
        curve.values = [value * self.size for value in values]
        curve.types = types
        curve._stored = tangents
        curve._given = [(given, given)] * len(inputs)
        return curve

    def tangents(self, index: int) -> tuple[float, float, float, float]:
        """The in and out tangents of a key, x and y each."""
        tangent_in = self._tangent(index, True)
        tangent_out = self._tangent(index, False)
        return tangent_in[0], tangent_in[1], tangent_out[0], tangent_out[1]

    def _tangent(self, index: int, inward: bool) -> tuple[float, float]:
        kind = self.types[index][0 if inward else 1]
        time, value = self.times[index], self.values[index]
        previous, following = self._neighbours(index)
        side = 0 if inward else 1
        if kind == "fixed" or self._given[index][side]:
            return self._stored[index][side]
        if kind in ("auto", "automix", "autoease"):
            return auto_tangent(
                inward, kind, time, value, previous, following, self.weighted
            )
        if kind in ("step", "stepnext"):
            return 0.0, 0.0
        if kind == "linear":
            neighbour = previous if inward else following
            if neighbour is None:
                return 0.0, 0.0
            return self._sloped(
                inward, time, previous, following, _slope(time, value, neighbour)
            )
        if kind == "flat":
            return flat_tangent(inward, time, previous, following, self.weighted)
        if kind in _SLOPES:
            if previous is None and following is None:
                return 0.0, 0.0
            return self._sloped(inward, time, previous, following, _SLOPES[kind])
        slope = _spline(time, value, previous, following)
        if kind == "clamped":
            for neighbour in (previous, following):
                if neighbour is not None and abs(value - neighbour[1]) <= _CLAMPED:
                    slope = 0.0
        elif kind == "plateau" and not (
            _inside(time, value, previous, following, slope)
            and self._faced(index - 1, index)
            and self._faced(index + 1, index)
        ):
            slope = 0.0
        return self._sloped(inward, time, previous, following, slope)

    def _faced(self, index: int, other: int) -> bool:
        """Whether the tangent of a key that faces another one keeps the curve
        within the values of the two, a third of the way to it."""
        inward = other < index
        if self.types[index][0 if inward else 1] == "plateau":
            return True
        x, y = self._tangent(index, inward)
        if not x:
            return not y
        value, end = self.values[index], self.values[other]
        control = value + y / x * (self.times[other] - self.times[index]) / 3.0
        return min(value, end) <= control <= max(value, end)

    def _neighbours(
        self, index: int
    ) -> tuple[tuple[float, float] | None, tuple[float, float] | None]:
        """The keys before and after a key, None at an end of the curve."""
        previous = (self.times[index - 1], self.values[index - 1]) if index else None
        following = None
        if index + 1 < len(self.times):
            following = (self.times[index + 1], self.values[index + 1])
        return previous, following

    def flat(self, index: int, inward: bool) -> tuple[float, float]:
        """A flat tangent of a key, as long as its type makes it."""
        previous, following = self._neighbours(index)
        return flat_tangent(
            inward, self.times[index], previous, following, self.weighted
        )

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
            # That of a lone key spans a second
            x = x or 1.0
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
    internal = node._record.internal_units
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


def _with_shapes(node: Node, shapes: bool = True) -> list[Node]:
    """A node, and under a transform with `shapes` those right below it, the
    intermediate ones too, whose plugs the key commands take with its own."""
    found = [node]
    if shapes and node.is_transform:
        for child in node.children:
            if child._is_shape:
                found.append(child)
    return found


def _leaves(attribute: Attribute) -> list[Attribute]:
    """A plug, or the children of a compound, which hold its keys."""
    spec = attribute.spec
    if spec is None or not spec.children:
        return [attribute]
    node = attribute.node
    if any(index is not None for _, index in attribute._path):
        return [node.attr(f"{attribute.name}.{child}") for child in spec.children]
    # Curves drive the children by their own names
    return [node.attr(child) for child in spec.children]


def _has(node: Node, attribute: str) -> bool:
    return has_attribute(node, attribute) and indexed(node, attribute)


def nodes_named(names: Names, word: str) -> list[Node]:
    """The nodes a word of a key command names, several for a pattern, from
    the last one when it names a plug (`ctrl*.tx`), those that have it, all
    those of one name included. A shape goes with its transform when the
    pattern names both."""
    name, dot, attribute = word.partition(".")
    # Of the nodes that share a name, those that have the plug
    holders = having(names, name, attribute) if dot else []
    found = [node for node, _ in holders or names.pick(name)]
    if len(found) == 1:
        return found
    ids = {id(node) for node in found}
    kept = []
    for node in found:
        if not (node._is_shape and id(node.parent) in ids):
            kept.append(node)
    if dot:
        kept = [node for node in reversed(kept) if _has(node, attribute)]
    return kept


def plugs_of(
    names: Names, words: list[str], flags: dict[str, Any], twice: bool = False
) -> list[Attribute]:
    """The plugs a key command names. With `attribute`, the plugs of those
    names on each node and on the shapes right under it, a name none of
    them has left out as Maya does. With `shape` off the shapes only answer
    for a name the node does not have. `twice` gives a plug only a shape has
    two times, as `setKeyframe` counts it."""
    shapes = bool(flags.get("shape", True))
    attributes = several(flags.get("attribute"))
    found: list[Attribute] = []
    for word in words:
        node_name, dot, attribute = word.partition(".")
        nodes = nodes_named(names, word)
        if dot:
            if len(nodes) == 1:
                nodes = [owner(names, node_name, attribute)[0]]
            for node in nodes:
                found += _leaves(node.attr(attribute))
            continue
        if not attributes:
            raise NotImplementedError(f"keys of every keyable plug of {word}")
        for node in nodes:
            for name in attributes:
                own = has_attribute(node, str(name))
                for holder in _with_shapes(node, shapes or not own):
                    if not has_attribute(holder, str(name)):
                        continue
                    plugs = _leaves(holder.attr(str(name)))
                    found += plugs
                    if twice and shapes and not own:
                        found += plugs
    return found


def curves_named(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any], unlocked: bool = False
) -> list[Curve]:
    """The curves the words of a key command name, with `attribute` those
    of the plugs of that name."""
    words = strings(args)
    if flags.get("attribute") is not None:
        names = wiring.names
        words = []
        for plug in plugs_of(names, strings(args), flags):
            words.append(_plug_name(names, plug))
    shapes = bool(flags.get("shape", True))
    found = curves_of(wiring, words, unlocked, shapes=shapes)
    if flags.get("float") is not None or flags.get("index") is not None:
        return found
    kept = []
    for curve in found:
        # Maya passes over a driven key curve of one key above 0 unless a
        # range names its key
        lone = not curve.timed and len(curve.inputs) == 1 and curve.inputs[0] > 0
        if not lone:
            kept.append(curve)
    return kept


def _plug_name(names: Names, plug: Attribute) -> str:
    return f"{names.name(plug.node)}.{plug.name}"


def curves_of(
    wiring: Wiring,
    words: list[str],
    unlocked: bool = False,
    ordered: bool = True,
    shapes: bool = True,
) -> list[Curve]:
    """The curves named, or driving the plugs named. A node named alone
    means its keyable plugs, and under a transform with `shapes` those of
    its shapes after them. `unlocked` leaves out the curves of locked plugs,
    as `keyframe` does. Without `ordered` the curves of a node come in any
    order."""
    names = wiring.names
    found = []
    for word in words:
        node_name, dot, asked = word.partition(".")
        nodes = nodes_named(names, word)
        if len(nodes) != 1:
            each = [f"{names.name(node)}{word[len(node_name) :]}" for node in nodes]
            found += curves_of(wiring, each, unlocked, ordered, shapes)
            continue
        node = nodes[0]
        if dot:
            node = owner(names, node_name, asked)[0]
        elif is_a(node, "animCurve"):
            found.append(Curve(node))
            continue
        wanted = set()
        if dot:
            check_plug(word)
            if not has_attribute(node, asked):
                asked = unaliased(node, asked)
            if not (has_attribute(node, asked) and indexed(node, asked)):
                raise ValueError(f"No object matches name: {word}")
            wanted.add(long_name(node, asked))
            spec = node.attr(asked).spec
            # The keys of a compound are those of its children
            for child in spec.children if spec is not None else ():
                wanted.add(long_name(node, child))
        if not (dot or shapes) and node._is_shape:
            continue
        holders = [node] if dot else _with_shapes(node, shapes)
        for holder in holders:
            driving = _driving(wiring, holder, word, wanted if dot else None, unlocked)
            if len(driving) > 1 and ordered:
                year = maya_year(holder.scene.version)
                if 2022 < year < 2025:
                    raise NotImplementedError(
                        f"keys of {word}, which several curves drive"
                    )
                if year >= 2025:
                    # Maya 2025 lists the curves in the order of the attributes
                    order = _places(holder)
                    driving.sort(key=lambda pair: _place(order, pair[0]))
                else:
                    driving = _by_compound(wiring, holder, driving)
            for _, curve_node in driving:
                found.append(Curve(curve_node))
    # A curve named twice, or with the node it drives, counts once
    once: dict[int, Curve] = {}
    for curve in found:
        once.setdefault(id(curve.node), curve)
    return list(once.values())


def _by_compound(
    wiring: Wiring, node: Node, driving: list[tuple[str, Node]]
) -> list[tuple[str, Node]]:
    """Curves in the order Maya 2022 lists them, the order they were
    connected in, those of the children of one compound together where its
    first connection came, from the node or to it."""
    first: dict[str, int] = {}
    for place, source, destination in wiring.entries(node):
        for plug in (source, destination):
            if plug.node is not node:
                continue
            try:
                path = node.attr(plug.attribute)._path
            except ValueError:  # a name no attribute can have
                continue
            first.setdefault(path[0][0], place)
            first.setdefault(str(path), place)
    places = []
    for attribute, _ in driving:
        path = node.attr(attribute)._path
        places.append((first[path[0][0]], first[str(path)]))
    order = sorted(range(len(driving)), key=lambda index: places[index])
    return [driving[index] for index in order]


def _driving(
    wiring: Wiring, node: Node, word: str, wanted: set[str] | None, unlocked: bool
) -> list[tuple[str, Node]]:
    """The curves into a node with the plugs they drive, those of the
    plugs `wanted`, or with None of its keyable plugs."""
    driving = []
    for _, source, destination in wiring.entries(node):
        if destination.node is not node:
            continue
        curve = source.node
        if curve.type == "pairBlend":
            # The keys of a blended plug are on what goes into the blend
            behind = wiring.into(key_plug(wiring, node.attr(destination.attribute)))
            if behind is None:
                continue
            curve = behind[1].node
        blended = is_a(curve, "animBlendNodeBase")
        if not blended and not is_a(curve, "animCurve"):
            continue
        if wanted is not None:
            if long_name(node, destination.attribute) not in wanted:
                continue
        plug = node.attr(destination.attribute)
        if wanted is None:
            if plug.spec is None:
                # A plug of a plugin, whether it is keyable is not known
                raise NotImplementedError(f"keys of {word}, with {plug}")
            if not plug.keyable:
                continue
        if blended:
            # Maya then answers for the curve of one of the layers
            raise NotImplementedError(f"keys of {word}, in animation layers")
        if unlocked and plug.locked:
            continue
        driving.append((destination.attribute, curve))
    return driving


def _places(node: Node) -> dict[str, int]:
    """The place of each attribute of a node in Maya's order by short
    name, the attributes added to the node last, in the order added."""
    names = list(attribute_order(node.type, node.scene.version))
    names += list(node._added_names.values())
    places: dict[str, int] = {}
    for place, name in enumerate(names):
        places.setdefault(name, place)
    return places


def _place(places: dict[str, int], attribute: str) -> tuple[int, str]:
    leaf = attribute.rpartition(".")[2].partition("[")[0]
    return places.get(leaf, len(places)), attribute


def key_range(given: Any) -> tuple[float, float]:
    """A range of keys, one number or two, open on a side that is None. Maya
    takes the ends in any order."""
    if isinstance(given, list):
        if len(given) > 1:
            raise NotImplementedError(f"keys picked by {given!r}")
        given = given[0]
    low = -math.inf if given[0] is None else float(given[0])
    high = math.inf if given[-1] is None else float(given[-1])
    return min(low, high), max(low, high)


def in_ranges(places: list[int], given: Any) -> list[int]:
    """The places of keys that an `index` flag keeps."""
    ranges = [key_range(one) for one in several(given)]
    return [i for i in places if any(low <= i <= high for low, high in ranges)]


def check_ranges(command: str, flags: dict[str, Any]) -> None:
    """Refuse the ranges of keys Maya refuses. It takes several indices of
    one key each but one range only."""
    if flags.get("index") is not None:
        if flags.get("time") is not None or flags.get("float") is not None:
            raise RuntimeError(f"{command}Cannot specify both an index and a time")
        ranges = [key_range(one) for one in several(flags["index"])]
        if len(ranges) > 1 and any(low != high for low, high in ranges):
            raise RuntimeError(f"{command}Invalid argument for flag '-index'")
    if flags.get("time") is not None and not flags.get("eval"):
        ranges = [key_range(one) for one in several(flags["time"])]
        if len(ranges) > 1 and any(low != high for low, high in ranges):
            raise RuntimeError(
                f"{command}Cannot specify more than one range with flag '-time'"
            )


def _range(flags: dict[str, Any], name: str) -> tuple[float, float] | None:
    given = flags.get(name)
    return None if given is None else key_range(given)


def _picked(curve: Curve, flags: dict[str, Any]) -> list[int]:
    """The keys the `time`, `float`, `index` and `selected` flags keep."""
    kept = list(range(len(curve.inputs)))
    if not flags.get("eval"):
        span = curve.span(flags)
        if span is None:
            # A range of the other kind picks no key of the curve
            return []
        kept = [i for i in kept if span[0] <= curve.inputs[i] <= span[1]]
    index = flags.get("index")
    if index is not None:
        kept = in_ranges(kept, index)
    if flags.get("selected"):
        # In the order they were selected
        picked = set(kept)
        kept = [i for i in flags["selected"].of(curve.node) if i in picked]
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
    "selected",
    "attribute",
    "shape",
    "tickDrawSpecial",
)


_KEYFRAME_ANSWERS = (
    "timeChange",
    "floatChange",
    "valueChange",
    "indexValue",
    "breakdown",
)


def keyframe_query(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """`keyframe -query` of curves, in the scene's units."""
    check_flags("keyframe", flags, _KEYFRAME_FLAGS)
    if flags.get("selected") is True:
        flags = dict(flags, selected=wiring.selected_keys)
    asked = [flag for flag in _KEYFRAME_ANSWERS if flags.get(flag)]
    changes = {"timeChange", "floatChange", "valueChange"}.intersection(asked)
    if flags.get("keyframeCount") and (changes or flags.get("name")):
        raise RuntimeError("Invalid flag combination")
    if flags.get("name") and changes:
        raise RuntimeError("Invalid flag combination")
    curves = curves_named(wiring, args, flags, True)
    if flags.get("selected"):
        curves = [curve for curve in curves if flags["selected"].of(curve.node)]
    if flags.get("keyframeCount"):
        if flags.get("eval"):
            return 0
        return sum(len(_picked(curve, flags)) for curve in curves)
    if flags.get("name"):
        return [curve.name for curve in curves] or None
    found: list[Any] = []
    for curve in curves:
        if flags.get("eval"):
            span = curve.span(flags)
            if span is None:
                # A time asks nothing of a curve of no time, and the reverse
                continue
            if flags.get("time" if curve.timed else "float") is None:
                if not curve.timed:
                    # Nothing says what its driver gives
                    continue
                span = stored_time(wiring.names), stored_time(wiring.names)
            if span[0] != span[1]:
                raise NotImplementedError("keyframe -eval of a range")
            given = span[0] / curve.fps if curve.timed else span[0]
            found.append(curve.value(given) / curve.size)
            continue
        inputs = flags.get("timeChange" if curve.timed else "floatChange")
        if asked == ["breakdown"] or (curve.timed and not asked):
            # Maya gives the times when it is asked for nothing
            inputs = True
        for index in _picked(curve, flags):
            if flags.get("breakdown") and not curve.breakdowns.get(index):
                continue
            # What is asked of each key comes in turn
            if flags.get("indexValue"):
                found.append(index)
            if inputs:
                found.append(curve.inputs[index])
            if flags.get("valueChange"):
                found.append(curve.values[index] / curve.size)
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
    "selected",
    "shape",
)


_TANGENT_ANSWERS = (
    "inAngle",
    "outAngle",
    "inWeight",
    "outWeight",
    "inTangentType",
    "outTangentType",
)


def key_tangent_query(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """`keyTangent -query` of curves, the tangents as Maya gives them, x in
    seconds and y in internal units, angles in degrees and weights in the
    scene's units."""
    check_flags("keyTangent", flags, _TANGENT_FLAGS)
    places = ("time", "float", "index", "absolute", "attribute", "selected", "shape")
    picking = ("query", *places)
    asked = [flag for flag in flags if flag not in picking]
    if len(asked) != 1:
        # Maya gives these of each key in turn, in this order
        for several in (_TANGENT_ANSWERS, ("ix", "ox", "iy", "oy")):
            if asked and set(asked) <= set(several):
                asked = [flag for flag in several if flag in asked]
                break
        else:
            raise NotImplementedError(f"keyTangent query of {sorted(flags)}")
    found: list[Any] = []
    for curve in curves_named(wiring, args, flags):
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
    # In the scene's units, frames along the input, whatever it is
    frames = x * curve.fps
    value = y / curve.size
    if flag in ("inAngle", "outAngle"):
        if frames == 0.0:
            return 0.0 if value == 0.0 else math.copysign(90.0, value)
        return math.degrees(math.atan(value / frames))
    if not curve.weighted:
        # One for a tangent, zero for none
        return math.sqrt(x * x + y * y)
    return math.sqrt(frames * frames + value * value) / 3.0


def stored_time(names: Names) -> float:
    """The current time, the one the file was saved at."""
    time = names.one("time1")[0].attr("o")
    if not time._exact_records():
        raise NotImplementedError("the current time, which the file does not store")
    return float(time.value)


def find_keyframe(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """The time of the first, last, next or previous key, next and previous
    from `time` or the current time, which is the answer for no curve. Curves of no time answer 0. With
    `curve`, the names of the curves instead."""
    check_flags("findKeyframe", flags, ("which", "time", "curve", "attribute", "shape"))
    curves = curves_named(wiring, args, flags)
    if flags.get("curve"):
        return [curve.name for curve in curves] or None
    which = flags.get("which", "next")
    if which not in ("first", "last", "next", "previous"):
        raise NotImplementedError(f"findKeyframe -which {which}")
    span = _range(flags, "time")
    now = span[0] if span is not None else stored_time(wiring.names)
    if not curves:
        return now
    # The keys of every curve named count as one list of times
    times = set()
    for curve in curves:
        if curve.timed:
            times.update(curve.inputs)
    inputs = sorted(times)
    if not inputs:
        return 0.0
    if which == "first":
        return inputs[0]
    if which == "last":
        return inputs[-1]
    # Past the last key or before the first, Maya stops at the end
    if which == "next":
        later = [value for value in inputs if value > now]
        return later[0] if later else inputs[-1]
    earlier = [value for value in inputs if value < now]
    return earlier[-1] if earlier else inputs[0]
