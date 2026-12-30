"""Edits of animation keys: `setKeyframe`, `cutKey`, `keyframe -edit`,
`keyTangent -edit`, `scaleKey`, `setDrivenKeyframe`, `setInfinity` and
`bakeResults`."""

from __future__ import annotations

import math
import re
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

from ..binary.scene_chunks import float32
from ..resolvers.file_attributes import maya_year
from ..units import TICKS_PER_SECOND, round_half_away
from . import tangents
from .attributes import _listed, get_attr, locked, resolved
from .blend_edits import add_up, blend_keys, open_side, side_value, takes_keys
from .components import is_component
from .connections import adder, before_conversion, instanced, key_plug
from .curves import (
    TANGENT_TYPES,
    Curve,
    _plug_name,
    _with_shapes,
    curves_named,
    key_range,
    nodes_named,
    plugs_of,
    stored_time,
)
from .edits import _unwire as unwire
from .edits import connect_attr, next_name, redrive, rename, set_attr
from .flags import check_flags, strings
from .keys import (
    _CODES,
    _CURVE_TYPES,
    _FIXED,
    _HELD,
    _INFINITY_CODES,
    _NEW,
    _STEPPED,
    _STEPS,
    Keys,
    _insert,
    unweighted,
)
from .node_edits import (
    create_node,
)
from .node_removal import delete
from .nodes import is_a, long_name

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names

# What `cutKey -option` takes
_CUT_OPTIONS = ("keys", "curve", "curveCollapse", "curveConnect", "areaCollapse")
# One coordinate of a point
_COORDINATE = re.compile(r"(?<=\])\.\w+$")


def _asked(
    names: Names, words: list[str], flags: dict[str, Any], twice: bool = False
) -> tuple[list[Attribute], list[Attribute]]:
    """The plugs a command that makes keys names, and apart those of the
    nodes named alone with no `attribute`, which stand for their keyable
    plugs and those of the shapes under them."""
    if flags.get("attribute") is not None:
        return plugs_of(names, words, flags, twice), []
    named: list[Attribute] = []
    whole: list[Attribute] = []
    for word in words:
        if is_component(names, _COORDINATE.sub("", word)):
            raise NotImplementedError(f"keys of the points {word}")
        if "." in word:
            named += plugs_of(names, [word], flags)
            continue
        for node in nodes_named(names, word):
            for holder in _with_shapes(node):
                whole += _keyable(holder, word)
    return named, whole


def _keyable(node: Node, word: str) -> list[Attribute]:
    """The keyable plugs of a node, in Maya's order."""
    specs = node._specs()
    found = []
    for _, path in _listed(node):
        attribute = node.attr(path)
        if not attribute.keyable:
            continue
        if attribute.spec is not None and attribute.spec.children:
            # Its children hold the keys
            continue
        for part in path.split("."):
            if specs[part].multi:
                # Maya keys the elements its session holds
                raise NotImplementedError(
                    f"keys of every keyable plug of {word}, with the multi {attribute}"
                )
        found.append(node.attr(path.rpartition(".")[2]))
    return found


def _curve_driving(wiring: Wiring, plug: Attribute) -> Node | None:
    """The curve that drives a plug, None for none and for another kind of
    node."""
    found = wiring.into(plug)
    if found is None or not is_a(found[1].node, "animCurve"):
        return None
    return found[1].node


def _curve_of(wiring: Wiring, plug: Attribute, driver: Attribute) -> Node | None:
    """The curve of a driver among those that drive a plug, alone or added
    up."""
    summing = adder(wiring, plug)
    if summing is None:
        found = wiring.into(key_plug(wiring, plug))
        givers = [] if found is None else [found[1]]
    else:
        givers, _ = wiring.ends(summing)
    for giver in givers:
        curve = before_conversion(wiring, giver).node
        if not is_a(curve, "animCurve") or Curve(curve).timed:
            continue
        given = wiring.driver(curve, "i", "input")
        if given is None:
            raise NotImplementedError(f"keys of {plug}, on a curve nothing drives")
        given = before_conversion(wiring, given)
        if given.node is driver.node and long_name(
            driver.node, given.attribute
        ) == long_name(driver.node, driver.name):
            return curve
    return None


def _curve_name(plug: Attribute) -> str:
    leaf = long_name(plug.node, plug.name)
    # The node's own name, with no namespace and nothing of the shape
    # it is under
    owner = plug.node.name.rpartition("->")[2].rpartition(":")[2]
    for alias, target in plug.node.aliases().items():
        if target == leaf:
            # Maya names the curve after the alias of the plug
            leaf = alias
    return f"{owner}_{leaf}"


def _new_curve(
    names: Names,
    wiring: Callable[[], Wiring],
    plug: Attribute,
    timed: bool,
    connect: bool = True,
    added: bool = False,
) -> Node:
    """A curve of the kind the plug takes, named after it, driving it unless
    `connect` is off. One `added` to what drives the plug is named after its
    type."""
    spec = plug.spec
    kind = spec.kind if spec is not None else None
    node_type = "animCurve" + ("T" if timed else "U") + _CURVE_TYPES.get(kind, "U")
    scene = names.scene
    name = _curve_name(plug)
    if names.find(name):
        name = next_name(scene, name)
    named = {} if added else {"name": name}
    curve = create_node(scene, names, wiring, (node_type,), named)
    assert curve is not None  # not a shared node
    # New keys get auto tangents, as Maya's preferences give them
    set_attr(wiring(), (f"{names.name(curve)}.tangentType", 18), {})
    if added:
        add_up(names, wiring, plug, curve)
    elif connect:
        plugs = (f"{names.name(curve)}.output", _plug_name(names, plug))
        connect_attr(scene, wiring(), plugs, {})
    return curve


def _value(
    names: Names,
    wiring: Callable[[], Wiring],
    plug: Attribute,
    time: float | None = None,
) -> float:
    """The value of a plug, at a time when one is given."""
    name = _plug_name(names, plug)
    flags: dict[str, Any] = {} if time is None else {"time": time}
    return float(get_attr(wiring(), (name,), flags))


class NewTangents:
    """The tangent types new keys take, `keyTangent -global`, which Maya
    keeps in its preferences."""

    def __init__(self) -> None:
        self.codes = _NEW

    def run(self, flags: dict[str, Any]) -> Any:
        handled = ("global", "edit", "query", "inTangentType", "outTangentType")
        check_flags("keyTangent", flags, (*handled, "weightedTangents"))
        if flags.get("query"):
            if flags.get("weightedTangents"):
                return False
            found = []
            if flags.get("inTangentType"):
                found.append(TANGENT_TYPES[self.codes[0]])
            if flags.get("outTangentType"):
                found.append(TANGENT_TYPES[self.codes[1]])
            if not found:
                raise NotImplementedError(f"keyTangent query of {sorted(flags)}")
            return found
        codes = list(self.codes)
        given = []
        for side, flag in enumerate(("inTangentType", "outTangentType")):
            name = flags.get(flag)
            if name is None:
                continue
            if name not in _CODES or name == "fixed" or side == 0 and name == "step":
                raise NotImplementedError(f"{name} tangents for new keys")
            codes[side] = _CODES[str(name)]
            given.append(name)
        if not given or flags.get("weightedTangents") is not None:
            raise NotImplementedError(f"keyTangent -global with {sorted(flags)}")
        self.codes = (codes[0], codes[1])
        return given


def _codes(
    plug: Attribute,
    flags: dict[str, Any],
    new: tuple[int, int],
    choice: bool = True,
) -> tuple[int, int]:
    """The tangent types of a new key. `choice` off is for the driven keys
    and the bakes, which Maya does not step on a plug that holds a choice."""
    for flag, known in (
        ("inTangentType", "fast, flat, linear, plateau, slow, spline, or stepnext"),
        ("outTangentType", "flat, linear, spline, or step"),
    ):
        if flags.get(flag) is not None and flags[flag] not in _CODES:
            raise RuntimeError(f"Unrecognized tangent type.  Use clamped, {known}.")
    for flag, side, more in (
        ("inTangentType", "in", ""),
        ("outTangentType", "out", " step,"),
    ):
        if flags.get(flag) == "fixed":
            raise RuntimeError(
                f"Cannot set {side}-tangents to fixed.  Use auto, clamped, fast, flat, "
                f"linear, plateau, slow, spline,{more} or stepnext."
            )
    spec = plug.spec
    if choice and spec is not None and spec.kind in ("bool", "enum"):
        # `setKeyframe` steps the keys of these whatever tangents it is given
        return _STEPPED
    pair = list(new)
    for position, flag in enumerate(("inTangentType", "outTangentType")):
        if flags.get(flag) is not None:
            if position == 0 and flags[flag] == "step":
                # No tangent steps into a key, Maya keeps its default
                continue
            pair[position] = _CODES[str(flags[flag])]
    return pair[0], pair[1]


_SET_FLAGS = (
    "attribute",
    "time",
    "float",
    "value",
    "inTangentType",
    "outTangentType",
    "insert",
    "breakdown",
)


def _keyed(wiring: Wiring, plug: Attribute, keys: Keys) -> None:
    """Store the keys set on a plug, which keeps the value it holds."""
    keys.store(wiring)
    wiring.held.changed(plug.node, plug._path[-1][0])


def _numbers(given: Any) -> list[float]:
    """The inputs of keys, one or several, a key at each."""
    if isinstance(given, (int, float)):
        return [float(given)]
    if isinstance(given, str):
        raise NotImplementedError(f"setKeyframe at {given!r}")
    return [float(number) for number in given]


def _key_curve(
    wiring: Wiring, node: Node, inputs: list[float], flags: dict[str, Any], new: Any
) -> int:
    """Key a curve itself at inputs of its kind, with a value, or with none
    keeping its shape whatever tangents are asked. How many keys it got."""
    codes = _codes(node.attr("o"), flags, new)
    count = 0
    for given in inputs:
        keys = Keys(node)
        if flags.get("insert") or flags.get("value") is None:
            if not _insert(keys, given):
                continue
        else:
            keys.set(given, float(flags["value"]), codes)
        keys.mark(given, flags)
        keys.write(wiring)
        count += 1
    return count


def set_keyframe(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    new: tuple[int, int],
) -> int:
    """Keys plugs at a time, the current one by default, with a value, the
    one they have then by default. A plug no curve drives gets one, blended
    with what drives it. Locked plugs are left alone."""
    check_flags("setKeyframe", flags, _SET_FLAGS)
    if flags.get("time") is None:
        times = [stored_time(names)]
    else:
        times = _numbers(flags["time"])
    drivers = [] if flags.get("float") is None else _numbers(flags["float"])
    words = []
    curves: list[Node] = []
    for word in strings(args):
        found = [] if "." in word else nodes_named(names, word)
        if len(found) == 1 and is_a(found[0], "animCurve"):
            if not found[0].is_referenced:
                curves += found
        else:
            words.append(word)
    if flags.get("attribute") is not None:
        # A curve has no such plug
        curves = []
    named, whole = _asked(names, words, flags, True)
    plugs = []
    # Those keyed at a value of what drives them, with their curves
    driven: list[tuple[Attribute, Node | None]] = []
    for plug in named + whole:
        if locked(wiring(), plug):
            continue
        driving = _curve_driving(wiring(), key_plug(wiring(), plug))
        if driving is not None and driving.is_referenced:
            # Maya leaves the curve of a referenced file as it is
            continue
        if drivers and driving is not None:
            if not Curve(driving).timed:
                driven.append((plug, driving))
            continue
        if drivers and flags.get("time") is None:
            if adder(wiring(), plug) is not None:
                # Maya keys none of the curves a sum adds up
                continue
            if wiring().into(plug) is not None:
                raise NotImplementedError(f"setKeyframe of {plug} with float")
            driven.append((plug, None))
            continue
        if takes_keys(wiring(), plug, True):
            plugs.append(plug)
    # What can refuse comes before a key is set. The value of every key is the
    # one the plug has now, whatever the time of the key
    values = []
    for plug in plugs:
        _codes(plug, flags, new)
        keyed = key_plug(wiring(), plug)
        driving = _curve_driving(wiring(), keyed)
        value = 0.0
        if flags.get("insert"):
            if driving is not None:
                for time in times:
                    _insert(Keys(driving), time)
        elif flags.get("value") is not None:
            value = float(flags["value"])
        elif keyed is not plug:
            value = side_value(wiring(), plug, keyed)
        else:
            value = _value(names, wiring, plug)
        values.append(value)
    driven_values = []
    for plug, _ in driven:
        given = flags.get("value")
        driven_values.append(_value(names, wiring, plug) if given is None else given)
    if flags.get("insert") or flags.get("value") is None:
        for node in curves:
            for given in times if Curve(node).timed else drivers:
                _insert(Keys(node), given)
    count = 0
    for (plug, driving), value in zip(driven, driven_values):
        given = dict(flags, value=value)
        if driving is None:
            driving = _new_curve(names, wiring, plug, False)
        count += _key_curve(wiring(), driving, drivers, given, new)
    for plug, value in zip(plugs, values):
        for time in times:
            keyed = key_plug(wiring(), plug)
            curve = _curve_driving(wiring(), keyed)
            if curve is None and flags.get("insert"):
                # There is no curve to keep the shape of
                continue
            if curve is None:
                if wiring().into(keyed) is not None:
                    keyed = blend_keys(names, wiring, plug)
                curve = _new_curve(names, wiring, keyed, True)
                open_side(wiring(), keyed)
            elif keyed is plug:
                wiring().held.read(plug, _value(names, wiring, plug))
            keys = Keys(curve)
            if flags.get("insert"):
                if _insert(keys, time):
                    keys.mark(time, flags)
                    keys.write(wiring())
                    count += 1
                continue
            keys.set(time, value, _codes(plug, flags, new))
            keys.mark(time, flags)
            _keyed(wiring(), keyed, keys)
            count += 1
    for node in curves:
        inputs = times if Curve(node).timed else drivers
        count += _key_curve(wiring(), node, inputs, flags, new)
    return count


def _cut_span(keys: Keys, flags: dict[str, Any]) -> tuple[float, float] | None:
    """The part of a curve `cutKey -option curve` cuts, the range given
    brought within the keys of the curve, None when it is before them or
    the curve has none."""
    span = keys.curve.span(flags)
    if span is None or not keys.inputs:
        return None
    low, high = span
    if flags.get("index") is not None:
        picked = keys.picked(flags)
        if not picked:
            return None
        low, high = keys.inputs[picked[0]], keys.inputs[picked[-1]]
    first, last = keys.inputs[0], keys.inputs[-1]
    low = min(max(low, first), last)
    high = min(high, last)
    return None if high < low else (low, high)


def _own_curves(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[Curve]:
    """The curves a command changes, without those of referenced files,
    which Maya leaves as they are."""
    curves = curves_named(wiring, args, flags, True)
    return [curve for curve in curves if not curve.node.is_referenced]


def _cut_curves(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> int:
    """`cutKey -option curve`. A key goes in at each end of the range, which
    keeps the curve around it, and the keys between the two go. The first
    and the last key of a curve stay."""
    count = 0
    curves = _own_curves(wiring, args, flags)
    for curve in curves:
        # Refused before a curve changes
        for time in _cut_span(Keys(curve.node), flags) or ():
            _insert(Keys(curve.node), time)
    for curve in curves:
        keys = Keys(curve.node)
        span = _cut_span(keys, flags)
        if span is None:
            continue
        low, high = span
        if low == high:
            # Nothing is between, and Maya counts the curve for a key there
            if low in keys.inputs:
                count += 1
            continue
        for time in span:
            if _insert(keys, time):
                keys.write(wiring)
                keys = Keys(curve.node)
        inside = []
        for index, time in enumerate(keys.inputs):
            if low < time < high:
                inside.append(index)
        if inside:
            keys.remove(inside)
            keys.write(wiring)
        count += 1
    return 0 if flags.get("clear") else count


def _cut_flags(flags: dict[str, Any]) -> None:
    handled = ("time", "float", "index", "clear", "attribute", "option")
    check_flags("cutKey", flags, (*handled, "animation", "selected"))
    option = flags.get("option")
    if option is not None and option not in _CUT_OPTIONS:
        raise RuntimeError("Not a recognized option")
    if option not in (None, "keys", "curve"):
        # The keys after the range then move
        raise NotImplementedError(f"cutKey -option {option}")


def _named(args: tuple[Any, ...]) -> None:
    """Refuse a key command given no node with nothing selected, as Maya."""
    if not strings(args):
        raise TypeError("Error retrieving default arguments")


def cut_key(
    scene: Scene,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> int:
    """Remove the keys picked, and a curve left with none. Without
    `clear` Maya keeps the keys in its clipboard, which is not kept here,
    and returns how many curves lost keys."""
    _cut_flags(flags)
    _named(args)
    if _keys_only("cutKey", flags):
        return 0
    if flags.get("option") == "curve":
        return _cut_curves(wiring(), args, flags)
    names = wiring().names
    emptied = []
    cutting = []
    for curve in _own_curves(wiring(), args, flags):
        keys = Keys(curve.node)
        picked = keys.picked(flags)
        if not picked:
            continue
        cutting.append((curve, keys, picked))
    older = maya_year(names.scene.version) <= 2022
    for curve, keys, picked in cutting:
        keys.remove(picked)
        # Maya 2022 does not work out the tangents of a new first key
        keys.first_kept = older and 0 in picked
        if keys.inputs:
            keys.write(wiring())
            continue
        # The plugs it drove go back to the values the file holds, but one
        # that was set since
        links = wiring()
        for position, source, destination in list(links.entries(curve.node)):
            if destination.node.type in ("pairBlend", "blendWeighted"):
                # `delete` tells what is left of the blend
                continue
            if source.node is curve.node:
                element = destination.node.attr(instanced(destination))
                keep = links.held.get(element) is not None
                last = links.held.last_read(element)
                unwire(scene, links, position, element, keep=keep)
                if last is not None and not keep:
                    element._write(last)
        emptied.append(names.name(curve.node))
    if emptied:
        delete(scene, wiring(), tuple(emptied), {})
    return 0 if flags.get("clear") else len(cutting)


_KEYFRAME_EDITS = (
    "breakdown",
    "edit",
    "time",
    "float",
    "index",
    "timeChange",
    "valueChange",
    "absolute",
    "relative",
    "attribute",
    "animation",
    "option",
    "selected",
)
# What `-animation` takes the keys of
_ANIMATION = (None, "objects", "keysOrObjects", "keys")


def _keys_only(command: str, flags: dict[str, Any]) -> bool:
    """Whether `-animation` asks for the selected keys of the nodes named,
    which Maya then leaves alone."""
    if flags.get("animation") not in _ANIMATION:
        raise NotImplementedError(f"{command} -animation {flags['animation']}")
    return flags.get("animation") == "keys" and not flags.get("selected")


def keyframe_edit(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> int:
    """Move the keys picked in time or change their values, by an offset
    with `relative`, to a time or a value otherwise. With `option` `over`
    a key may pass others."""
    check_flags("keyframe", flags, _KEYFRAME_EDITS)
    _named(args)
    only = _keys_only("keyframe", flags)
    if flags.get("option") not in (None, "over"):
        raise NotImplementedError(f"keyframe -option {flags['option']}")
    if only:
        return 0
    relative = bool(flags.get("relative"))
    if (
        relative
        and flags.get("timeChange") == 0
        and not {"valueChange", "breakdown"} & set(flags)
    ):
        return 0
    changed = []
    for curve in _own_curves(wiring, args, flags):
        keys = Keys(curve.node)
        picked = keys.picked(flags)
        if not picked:
            continue
        if "timeChange" in flags or "valueChange" in flags:
            keys.touch(picked)
        before = list(keys.inputs)
        for index in picked:
            if flags.get("breakdown") is not None:
                keys.breakdowns[index] = bool(flags["breakdown"])
            if flags.get("timeChange") is not None:
                moved = float(flags["timeChange"])
                keys.inputs[index] = keys.inputs[index] + moved if relative else moved
            if flags.get("valueChange") is not None:
                change = float(flags["valueChange"])
                keys.values[index] = keys.values[index] + change if relative else change
        if flags.get("option") != "over" and _passed_back(keys, picked, before):
            raise RuntimeError("Cannot move keys")
        keys.follow(picked, before)
        if flags.get("option") == "over":
            keys.sort()
        if not keys.in_order():
            raise NotImplementedError("keyframe moving keys past others")
        changed.append(keys)
    # Every curve is worked out before one changes
    for keys in changed:
        keys.write(wiring)
    return len(changed)


def _passed_back(keys: Keys, picked: list[int], before: list[float]) -> bool:
    """Whether a key moved back past one that was not picked."""
    chosen = set(picked)
    last = None
    for index, place in enumerate(before):
        if index not in chosen:
            last = place
        elif last is not None and keys.inputs[index] < last:
            return True
    return False


_SCALE_FLAGS = (
    "time",
    "float",
    "index",
    "attribute",
    "animation",
    "newStartTime",
    "newEndTime",
    "newStartFloat",
    "newEndFloat",
    "timeScale",
    "timePivot",
    "valueScale",
    "valuePivot",
    "floatScale",
    "floatPivot",
    "includeUpperBound",
    "selected",
)


def _scaled_time(ticks: int, factor: float, pivot: float, size: float) -> int:
    """Where `timeScale` takes a time in ticks. Maya holds the pivot in
    seconds and the factor as 32 bit floats, so the pivot is the tick
    nearest that float, a tick aside of frame 5 at 24 frames a second."""
    seconds = float32(round_half_away(pivot * size) / TICKS_PER_SECOND)
    about = round_half_away(seconds * TICKS_PER_SECOND)
    away = float32(factor) * ((ticks - about) / TICKS_PER_SECOND)
    return about + round_half_away(away * TICKS_PER_SECOND)


def _scaled_times(
    times: list[float], factor: float, pivot: float, size: float
) -> list[float]:
    """Where `timeScale` takes the times of keys, `size` the ticks of a
    frame. The first and the last are scaled, those between keep their share
    of the way."""
    ticks = [round_half_away(time * size) for time in times]
    start = _scaled_time(ticks[0], factor, pivot, size)
    end = _scaled_time(ticks[-1], factor, pivot, size)
    reach = ticks[-1] - ticks[0]
    ratio = (end - start) / reach if reach else 0.0
    found = []
    for tick in ticks:
        found.append(round_half_away(start + (tick - ticks[0]) * ratio) / size)
    return found


def _fit(keys: Keys, picked: list[int], flags: dict[str, Any]) -> bool:
    """Put the keys picked between the new start and end, those of a range
    keep their share of it. Returns whether the flags ask for that."""
    asked = {"newStartTime", "newEndTime", "newStartFloat", "newEndFloat"} & set(flags)
    if not asked:
        return False
    kind = "Time" if keys.curve.timed else "Float"
    if asked != {f"newStart{kind}", f"newEnd{kind}"}:
        raise NotImplementedError(f"scaleKey with {sorted(flags)}")
    if any(1 in pair for pair in keys.codes):
        raise NotImplementedError("scaleKey fitting the keys of fixed tangents")
    start, end = float(flags[f"newStart{kind}"]), float(flags[f"newEnd{kind}"])
    low, high = keys.curve.span(flags) or (-math.inf, math.inf)
    # An open end of the range is the first or the last key of the curve
    first = keys.inputs[0] if math.isinf(low) else low
    last = keys.inputs[-1] if math.isinf(high) else high
    # The keys of a range of one time go to the start
    stretch = (end - start) / (last - first) if last != first else 0.0
    for index in picked:
        keys.inputs[index] = start + (keys.inputs[index] - first) * stretch
    return True


def _stretch_tangents(
    keys: Keys, picked: list[int], factor: float, scale: float
) -> None:
    """Scale the fixed tangents of keys as the keys are, in time and in
    value. A mirror in time turns what goes in into what goes out."""
    for index in picked:
        for position, (x, y) in enumerate(keys.fixed[index]):
            x, y = x * abs(factor), y * scale
            if factor < 0:
                y = -y
            length = math.sqrt(x * x + y * y)
            if not keys.curve.weighted and length:
                x, y = x / length, y / length
            keys.fixed[index][position] = (x, y)
        if factor < 0:
            keys.fixed[index].reverse()
            keys.codes[index].reverse()


def scale_key(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> int:
    """Scale the keys picked in value about `valuePivot` and in time about
    `timePivot`, or fit those of the `time` range between `newStartTime`
    and `newEndTime`. Driven keys take `floatScale`, `floatPivot` and the
    `float` flags instead. Returns how many curves changed."""
    check_flags("scaleKey", flags, _SCALE_FLAGS)
    _named(args)
    if _keys_only("scaleKey", flags):
        return 0
    # Maya holds the scale in 32 bits
    scale = float32(flags.get("valueScale", 1.0))
    middle = float(flags.get("valuePivot", 0.0))
    scaled = []
    for curve in _own_curves(wiring, args, flags):
        keys = Keys(curve.node)
        picked = keys.picked(flags)
        if flags.get("includeUpperBound") is False:
            for flag in ("time", "float"):
                if flags.get(flag) is not None:
                    last = curve.on_tick(key_range(flags[flag])[1])
                    picked = [index for index in picked if keys.inputs[index] != last]
        if not picked:
            continue
        kind = "time" if curve.timed else "float"
        turn = float(flags.get(f"{kind}Scale", 1.0))
        pivot = float(flags.get(f"{kind}Pivot", 0.0))
        before = list(keys.inputs)
        moves = _fit(keys, picked, flags)
        if moves or turn != 1.0 or scale != 1.0:
            keys.touch(picked)
        # Maya leaves the values alone with a new range
        if not moves:
            moves = turn != 1.0
            _stretch_tangents(keys, picked, turn, scale)
            for index in picked:
                keys.values[index] = middle + (keys.values[index] - middle) * scale
            inputs = [keys.inputs[index] for index in picked]
            if curve.timed and moves:
                size = curve.node.scene.units.size("time")
                inputs = _scaled_times(inputs, turn, pivot, size)
            elif moves:
                inputs = [pivot + (given - pivot) * turn for given in inputs]
            for index, given in zip(picked, inputs):
                keys.inputs[index] = given
        if moves:
            keys.follow(picked, before)
            keys.sort()
        if not keys.in_order():
            raise NotImplementedError("scaleKey moving keys onto others")
        scaled.append(keys)
    # Every curve is worked out before one changes
    for keys in scaled:
        keys.write(wiring)
    return len(scaled)


_TANGENT_EDITS = (
    "edit",
    "time",
    "float",
    "index",
    "inTangentType",
    "outTangentType",
    "inAngle",
    "outAngle",
    "inWeight",
    "outWeight",
    "lock",
    "weightLock",
    "weightedTangents",
    "absolute",
    "attribute",
    "animation",
    "stepAttributes",
    "selected",
)


def _steps(wiring: Wiring, node: Node) -> bool:
    """Whether a curve drives a plug that holds a choice, whose keys step."""
    for _, source, destination in wiring.entries(node):
        if source.node is node:
            spec = destination.node.attr(instanced(destination)).spec
            if spec is not None and spec.kind in ("bool", "enum"):
                return True
    return False


def key_tangent_edit(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any], new: tuple[int, int]
) -> int:
    """Change the tangent types, angles, weights and locks of the keys
    picked, or whether a curve is weighted. A tangent given an angle or a
    weight turns fixed, and so does the other one of a locked key. Without
    `stepAttributes` the curves of plugs that hold a choice are left. `new`
    are the tangent types of new keys."""
    check_flags("keyTangent", flags, _TANGENT_EDITS)
    if _keys_only("keyTangent", flags):
        return 0
    for flag in ("inTangentType", "outTangentType"):
        if flags.get(flag) is not None and flags[flag] not in _CODES:
            raise RuntimeError(
                "Unrecognized tangent type.  Use auto, clamped, fixed, flat, linear, "
                "plateau, spline, step, or stepnext."
            )
    # Maya counts the curves given these even when they change nothing
    given = ("lock", "inAngle", "outAngle", "inWeight", "outWeight")
    counted = any(flags.get(flag) is not None for flag in given)
    weight_lock = flags.get("weightLock")
    weighted = []
    changed: list[Callable[[], None]] = []
    for curve in _own_curves(wiring, args, flags):
        node = curve.node
        if flags.get("stepAttributes") is False and _steps(wiring, node):
            continue
        keys = Keys(node)
        picked = keys.picked(flags)
        weighing = flags.get("weightedTangents") is not None
        if not picked and (keys.inputs or not weighing):
            continue
        if weighing:
            if curve.weighted != bool(flags["weightedTangents"]):
                changed.append(_weighed(wiring, node, not curve.weighted))
            continue
        weighted.append(curve.weighted)
        locking = weight_lock is not None and curve.weighted
        keys.touch(picked)
        before = repr((keys.codes, keys.fixed, keys.locks, keys.weight_locks))
        typed = flags.get("inTangentType") or flags.get("outTangentType")
        for index in picked:
            if index - 1 in picked and not typed:
                keys.plateaus(index)
            for position, flag in enumerate(("inTangentType", "outTangentType")):
                if flags.get(flag) is not None:
                    code = _CODES[str(flags[flag])]
                    if position == 0 and flags[flag] == "step":
                        # No tangent steps into a key
                        code = new[0]
                    keys.codes[index][position] = code
            if flags.get("lock") is not None:
                keys.locks[index] = bool(flags["lock"])
            if locking:
                keys.weight_locks[index] = bool(weight_lock)
            _angle_weight(keys, index, flags)
        after = repr((keys.codes, keys.fixed, keys.locks, keys.weight_locks))
        if after == before and not locking and not counted:
            continue
        changed.append(partial(keys.write, wiring))
    # Every curve is worked out before one changes
    for change in changed:
        change()
    if weight_lock is not None and weighted and not any(weighted):
        raise RuntimeError(
            "All of the animation curves are non-weighted.  Unable to change the "
            "weight locked state."
        )
    return len(changed)


def _angle_weight(keys: Keys, index: int, flags: dict[str, Any]) -> None:
    """Fix the tangents of a key given an angle or a weight. With one side
    given, the other one of a locked key turns and grows as much."""
    curve = keys.curve
    sides = {}
    for position, prefix in enumerate(("in", "out")):
        angle, weight = flags.get(prefix + "Angle"), flags.get(prefix + "Weight")
        if angle is None and weight is None:
            continue
        sides[position] = tangents.Asked(
            None if angle is None else math.radians(float(angle)),
            None if weight is None else float(weight),
        )
    fixed, codes = keys.fixed[index], keys.codes[index]
    kinds = list(codes)
    for position, asked in sides.items():
        old, other = fixed[position], fixed[1 - position]
        fixed[position] = tangents.given(curve, old, asked)
        codes[position] = _FIXED
        at_end = index == (0 if position else len(keys.inputs) - 1)
        if at_end and codes[1 - position] in _HELD and kinds[position] != _FIXED:
            # It goes on from the one given
            other = fixed[position]
        if len(sides) > 1 or not keys.locks[index]:
            continue
        if codes[0] in _STEPS or codes[1] in _STEPS:
            continue
        new, followed = tangents.together(curve, old, fixed[position], other)
        fixed[position] = new
        if followed is not None:
            fixed[1 - position] = followed
            codes[1 - position] = _FIXED


def _weighed(wiring: Wiring, node: Node, weighted: bool) -> Callable[[], None]:
    """What makes a curve weighted or not, its tangents kept."""
    keys = Keys(node)
    keys.touch(list(range(len(keys.inputs))))
    keys.curve.weighted = weighted
    for index, fixed in enumerate(keys.fixed):
        for position, (x, y) in enumerate(fixed):
            # An unweighted tangent is one long, a weighted one spans a third
            # of the way to the next key
            length = math.sqrt(x * x + y * y)
            if weighted and x:
                length = x / (keys.curve.flat(index, position == 0)[0] or 1.0)
            if length:
                fixed[position] = (x / length, y / length)

    def change() -> None:
        if weighted:
            node.attr("wgt")._write(True)
        else:
            unweighted(node)
        keys.write(wiring)

    return change


def _added_up(wiring: Wiring, summing: Node) -> dict[int, Node]:
    """The nodes a `blendWeighted` adds up, by index."""
    found = {}
    for _, source, destination in wiring.entries(summing):
        if destination.node is not summing or source.node is summing:
            continue
        name, index = summing.attr(instanced(destination))._path[0]
        if name == "i" and index is not None:
            found[index[0]] = before_conversion(wiring, source).node
    return found


def _summed(wiring: Wiring, plug: Attribute) -> float:
    """What the drivers of a plug give it, a value set on it since or not."""
    summing = adder(wiring, plug)
    driving = _curve_driving(wiring, plug) if summing is None else summing
    if driving is None:
        raise NotImplementedError(f"the value the drivers of {plug} give")
    given = float(resolved(wiring, driving.attr("o")))
    if summing is not None:
        size = Curve(next(iter(_added_up(wiring, summing).values()))).size
        given = given / size
    return given


def _place_of(wiring: Wiring, summing: Node, curve: Node) -> int:
    for index, node in _added_up(wiring, summing).items():
        if node is curve:
            return index
    raise ValueError(f"{summing.name} does not add {curve.name}")


def _driver_name(wiring: Wiring, curve: Node) -> str:
    """The plug that drives a curve, and for one over time its output."""
    if not is_a(curve, "animCurve"):
        raise NotImplementedError(f"the driver of the {curve.type} {curve.name}")
    given = wiring.driver(curve, "i", "input")
    if given is None:
        return f"{wiring.names.name(curve)}.output"
    return wiring.name(before_conversion(wiring, given))


def driven_keyframe_query(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """`setDrivenKeyframe -query` of the drivers of plugs, of those keyed
    last, or of the plugs that have driven keys. The values asked are how
    many these are."""
    handled = ("driver", "currentDriver", "driven", "driverValue", "value")
    check_flags("setDrivenKeyframe", flags, ("query", "attribute", *handled))
    if flags.get("attribute") is not None:
        raise TypeError(
            "Flag 'attribute' must be passed a boolean argument when query flag is set"
        )
    asked = [flag for flag in handled if flags.get(flag)]
    if len(asked) != 1:
        raise NotImplementedError(f"setDrivenKeyframe query of {sorted(flags)}")
    names = wiring.names
    named, whole = _asked(names, strings(args), {})
    drivers = []
    current = []
    driven = []
    for plug in named + whole:
        summing = adder(wiring, plug)
        curve = _curve_driving(wiring, plug)
        if summing is not None:
            added = _added_up(wiring, summing)
            place = summing.attr("c").value
            for index in sorted(added):
                drivers.append(_driver_name(wiring, added[index]))
            if place in added:
                current.append(_driver_name(wiring, added[place]))
            elif place < 0:
                current.append("")
        elif curve is not None and not Curve(curve).timed:
            drivers.append(_driver_name(wiring, curve))
            current.append(_driver_name(wiring, curve))
        else:
            continue
        driven.append(f"{names.name(plug.node)}.{long_name(plug.node, plug.name)}")
    if asked[0] in ("driverValue", "value"):
        return len(driven)
    answers = {"driver": drivers, "currentDriver": current, "driven": driven}
    if answers[asked[0]] or maya_year(names.scene.version) >= 2025:
        return answers[asked[0]] or None
    if asked[0] == "driven":
        return ["No driven attributes found on the selected item."]
    return ["No drivers."]


def set_driven_keyframe(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    new: tuple[int, int],
) -> int:
    """A key on a curve of `currentDriver` driving each plug named, at the
    driver's value or `driverValue`, with the plug's value or `value`. The
    curves of several drivers add up, and then a key with no `value` keeps
    what its curve gives."""
    check_flags(
        "setDrivenKeyframe",
        flags,
        (
            "currentDriver",
            "driverValue",
            "value",
            "inTangentType",
            "outTangentType",
            "attribute",
        ),
    )
    driver_name = flags.get("currentDriver")
    if driver_name is None:
        raise NotImplementedError("setDrivenKeyframe with no currentDriver")
    driver_node, _ = names.one(str(driver_name).partition(".")[0])
    driver = driver_node.attr(str(driver_name).partition(".")[2])
    count = 0
    named, whole = _asked(names, strings(args), flags)
    for plug in whole:
        if not locked(wiring(), plug):
            named.append(plug)
    plugs = [plug for plug in named if takes_keys(wiring(), plug, False)]
    if flags.get("value") is None:
        for plug in plugs:
            # Refused before a key is set
            _value(names, wiring, plug)
    for plug in plugs:
        given = flags.get("driverValue")
        number = float(given) if given is not None else _value(names, wiring, driver)
        codes = _codes(plug, flags, new, False)
        curve = _curve_of(wiring(), plug, driver)
        if curve is not None and curve.is_referenced:
            # Maya leaves the curves of referenced files as they are
            continue
        keyed = key_plug(wiring(), plug)
        found = wiring().into(keyed)
        if found is not None and found[1].node.is_referenced:
            raise NotImplementedError(
                f"setDrivenKeyframe of {plug}, which a referenced file drives"
            )
        summing = adder(wiring(), plug)
        added = curve is None and (
            summing is not None or _curve_driving(wiring(), keyed) is not None
        )
        if flags.get("value") is not None:
            value = float(flags["value"])
        elif added or summing is not None:
            # Its part of the value, what the other drivers give left out
            own = 0.0 if curve is None else float(resolved(wiring(), curve.attr("o")))
            value = own
            if wiring().held.get(plug) is not None:
                value = _value(names, wiring, plug) - (_summed(wiring(), plug) - own)
        else:
            value = _value(names, wiring, plug)
        if curve is None:
            if found is not None and not added:
                keyed = blend_keys(names, wiring, plug)
            target = plug if added else keyed
            curve = _new_curve(names, wiring, target, False, added=added)
            open_side(wiring(), target)
            connect_attr(
                names.scene,
                wiring(),
                (_plug_name(names, driver), f"{names.name(curve)}.input"),
                {},
            )
        elif summing is not None:
            # The driver keyed last
            summing.attr("c")._write(_place_of(wiring(), summing, curve))
        keys = Keys(curve)
        keys.set(number, value, codes)
        _keyed(wiring(), keyed, keys)
        count += 1
    return count


def set_infinity(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """The infinity types of curves, or with `query` the first one's."""
    check_flags(
        "setInfinity", flags, ("query", "preInfinite", "postInfinite", "attribute")
    )
    words = []
    for word in strings(args):
        named = nodes_named(wiring.names, word)
        # Maya passes over a curve named itself
        if "." in word or not all(is_a(node, "animCurve") for node in named):
            words.append(word)
    args = tuple(words)
    if flags.get("query"):
        found = []
        for curve in curves_named(wiring, args, flags):
            found.append(curve.pre if flags.get("preInfinite") else curve.post)
        return found or None
    for curve in _own_curves(wiring, args, flags):
        for flag, attribute in (
            ("preInfinite", "preInfinity"),
            ("postInfinite", "postInfinity"),
        ):
            if flags.get(flag) is None:
                continue
            if flags[flag] not in _INFINITY_CODES:
                raise NotImplementedError(f"{flags[flag]} infinity")
            plug = f"{wiring.names.name(curve.node)}.{attribute}"
            set_attr(wiring, (plug, _INFINITY_CODES[str(flags[flag])]), {})
    return ""


_BAKE_FLAGS = (
    "attribute",
    "time",
    "sampleBy",
    "simulation",
    "preserveOutsideKeys",
    "sparseAnimCurveBake",
    "disableImplicitControl",
    "shape",
    "minimizeRotation",
    "removeBakedAttributeFromLayer",
    "removeBakedAnimFromLayer",
    "bakeOnOverrideLayer",
    "controlPoints",
    "smart",
)


def bake_results(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    new: tuple[int, int],
) -> int:
    """Key plugs at every sample of a range with the values they get then,
    on the curve over time that drives them or on one that replaces what
    drove them. Returns how many plugs."""
    check_flags("bakeResults", flags, _BAKE_FLAGS)
    for flag in ("bakeOnOverrideLayer", "controlPoints", "smart"):
        if flags.get(flag):
            raise NotImplementedError(f"bakeResults with {flag}")
    given = flags.get("time")
    if given is None:
        raise NotImplementedError("bakeResults with no time range")
    if isinstance(given, str):
        raise TypeError(
            "Invalid arguments for flag 'time'.  Expected (time, [time]), got str"
        )
    times = [given] if isinstance(given, (int, float)) else list(given)
    start, end = sorted((float(times[0]), float(times[-1])))
    step = float(flags.get("sampleBy", 1.0))
    if step <= 0:
        raise ValueError("bakeResults samples by a step above zero")
    samples = []
    time = start
    while time <= end + 1e-9:
        samples.append(time)
        time += step
    named, whole = _asked(names, strings(args), flags)
    plugs = named + whole
    baked = []
    for plug in plugs:
        driver = wiring().into(plug)
        if driver is None or locked(wiring(), plug):
            # Maya bakes only the plugs something drives, and passes over a
            # locked plug and one driven through its compound
            continue
        read = plug
        curve = _curve_driving(wiring(), plug)
        if curve is not None and Curve(curve).timed:
            output = curve.attr("o")
            kinds = [one.spec.kind for one in (output, plug) if one.spec is not None]
            if kinds[0] == kinds[-1] or kinds[-1] not in ("linear", "angle", "time"):
                # What the curve gives, which the plug may round or bound
                read = output
        values = [_value(names, wiring, read, sample) for sample in samples]
        if flags.get("sparseAnimCurveBake") and is_a(driver[1].node, "animCurve"):
            raise NotImplementedError(f"sparse bakeResults of {plug}, on a curve")
        if driver[1].node.type.startswith("animBlendNode"):
            raise NotImplementedError(f"bakeResults of {plug}, in a layer")
        summing = adder(wiring(), plug)
        if summing is not None and len(set(values)) > 1:
            for source in wiring().ends(summing)[0]:
                curve = before_conversion(wiring(), source).node.attr("o")
                given = {_value(names, wiring, curve, sample) for sample in samples}
                if len(given) == 1 and given != {0.0}:
                    # Maya bakes without what such a curve gives
                    raise NotImplementedError(
                        f"bakeResults of {plug}, some driven keys of which are static"
                    )
        if wiring().record(driver[0]) is None:
            raise NotImplementedError(f"bakeResults of {plug}, driven by Maya")
        if flags.get("preserveOutsideKeys") and driver[1].node.is_referenced:
            # Maya copies the keys of the curve and bakes none
            raise NotImplementedError(
                f"bakeResults of {plug} with preserveOutsideKeys, on a curve of a"
                " referenced file"
            )
        if flags.get("sparseAnimCurveBake") and any(
            a == b for a, b in zip(values, values[1:])
        ):
            raise NotImplementedError("bakeResults leaving out samples that repeat")
        spec = plug.spec
        if (
            spec is not None
            and spec.kind == "angle"
            and any(abs(a - b) > 180 for a, b in zip(values, values[1:]))
        ):
            raise NotImplementedError(
                f"bakeResults of {plug}, turning past a half turn"
            )
        baked.append((plug, values, driver[0]))
    for plug, values, position in baked:
        curve = _curve_driving(wiring(), plug)
        if curve is None or curve.is_referenced or not Curve(curve).timed:
            curve = _replaced(names, wiring, plug, position)
        keys = Keys(curve)
        gone = []
        for index, time in enumerate(keys.inputs):
            if start <= time <= end or not flags.get("preserveOutsideKeys"):
                gone.append(index)
        keys.remove(gone)
        for sample, value in zip(samples, values):
            keys.set(sample, value, new)
        keys.write(wiring())
    return len(baked)


def _replaced(
    names: Names, wiring: Callable[[], Wiring], plug: Attribute, position: int
) -> Node:
    """A new curve over time in the place of what drives a plug. Driven keys
    go, with the node that adds them up, but not those of a referenced file."""
    old = None
    source, driven = wiring().links[position]
    if _curve_driving(wiring(), plug) is not None or adder(wiring(), plug) is not None:
        old = None if source.node.is_referenced else source.node
    curve = _new_curve(names, wiring, plug, True, connect=False)
    output = f"{names.name(curve)}.output"
    record = wiring().record(position)
    if record is not None and names.scene._is_filed(record):
        ends = (output, wiring().name(driven))
        connect_attr(names.scene, wiring(), ends, {"force": True})
    else:
        # The curve takes the place of the connection, as Maya lists it
        redrive(names.scene, wiring(), position, wiring().plug(output))
    if old is not None:
        delete(names.scene, wiring(), (names.name(old),), {})
        name = _curve_name(plug)
        if names.name(curve) != name and not names.find(name):
            # The curve that went had the name
            rename(names.scene, names, (names.name(curve), name), {}, ())
    return curve
