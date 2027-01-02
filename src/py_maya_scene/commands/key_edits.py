"""Edits of animation keys: `setKeyframe`, `cutKey`, `keyframe -edit`,
`keyTangent -edit`, `scaleKey`, `setDrivenKeyframe`, `setInfinity` and
`bakeResults`."""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

from ..attribute_paths import path_name
from ..binary.scene_chunks import float32
from ..resolvers.attribute_specs import NUMBER_KINDS
from ..resolvers.file_attributes import maya_year
from ..units import TICKS_PER_SECOND, round_half_away
from . import tangents
from .attributes import _details, _listed, get_attr, locked, resolved
from .blend_edits import add_up, blend_keys, open_side, side_value, takes_keys
from .components import is_component
from .connections import adder, before_conversion, instanced, key_plug
from .curves import (
    TANGENT_TYPES,
    _plug_name,
    _with_shapes,
    curve_read,
    curves_named,
    key_range,
    nodes_named,
    plugs_of,
    stored_time,
)
from .edits import _unwire as unwire
from .edits import connect_attr, next_name, redrive, rename, set_attr
from .flags import check_flags, several, strings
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
from .nodes import has_attribute, is_a, long_name, unaliased

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Wiring
    from .curves import Curve
    from .names import Names

log = logging.getLogger(__name__)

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
    for word in words:
        if is_component(names, _COORDINATE.sub("", word)):
            raise NotImplementedError(f"keys of the points {word}")
    if flags.get("attribute") is not None:
        # A node named twice counts once, but not a plug
        words = [w for i, w in enumerate(words) if "." in w or w not in words[:i]]
        return plugs_of(names, words, flags, twice), []
    named: list[Attribute] = []
    whole: list[Attribute] = []
    shapes = bool(flags.get("shape", True))
    for word in words:
        if "." in word:
            named += plugs_of(names, [word], flags)
            continue
        for node in nodes_named(names, word):
            if node._is_shape and not shapes:
                continue
            for holder in _with_shapes(node, shapes):
                whole += _keyable(holder, word)
    return named, whole


def _curves_apart(names: Names, args: tuple[Any, ...]) -> tuple[list[str], list[Node]]:
    """The plugs and nodes a command that makes keys is given, a node once,
    and apart the curves it is given."""
    words: list[str] = []
    curves = []
    for word in strings(args):
        if "." in word:
            words.append(word)
            continue
        for node in nodes_named(names, word):
            name = names.name(node)
            if is_a(node, "animCurve"):
                curves.append(node)
            elif name not in words:
                words.append(name)
    return words, curves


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
        parts = path.split(".")
        if specs[parts[0]].short_name in ("cp", "pt"):
            # The points of a shape, which `controlPoints` asks for
            continue
        for part in parts:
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
        if not is_a(curve, "animCurve") or curve_read(wiring, curve).timed:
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
    leaf = long_name(plug.node, path_name(plug._path))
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


def _check_tangents(flags: dict[str, Any]) -> None:
    for flag, known in (
        ("inTangentType", "fast, flat, linear, plateau, slow, spline, or stepnext"),
        ("outTangentType", "flat, linear, spline, or step"),
    ):
        if flags.get(flag) is not None and flags[flag] not in _CODES:
            raise RuntimeError(f"Unrecognized tangent type.  Use clamped, {known}.")


def _codes(
    plug: Attribute,
    flags: dict[str, Any],
    new: tuple[int, int],
    choice: bool = True,
) -> tuple[int, int]:
    """The tangent types of a new key. `choice` off is for the driven keys
    and the bakes, which Maya does not step on a plug that holds a choice."""
    _check_tangents(flags)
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
    "shape",
    "controlPoints",
    "edit",
    "query",
)


def _keyed(wiring: Wiring, plug: Attribute, keys: Keys) -> None:
    """Store the keys set on a plug, which keeps the value it holds."""
    keys.store(wiring)
    wiring.held.changed(plug.node, plug._path[-1][0])


def _values_at(given: Any, size: int) -> list[float]:
    """The value of the key at each of `size` times, one given for all or one
    for each."""
    values = [float(value) for value in several(given)]
    if len(values) == 1:
        return values * size
    if len(values) != size:
        raise RuntimeError(
            "Number of values provided doesn't match the number of times."
        )
    return values


def _set_keys(
    keys: Keys,
    inputs: list[float],
    values: list[Any],
    codes: tuple[int, int],
    flags: dict[str, Any],
) -> int:
    """Set keys at inputs, one with no value keeping the shape of the curve.
    How many there are."""
    count = 0
    for given, value in zip(inputs, values):
        if count:
            # The next key comes on the curve with this one
            keys.renew()
            keys.lone = False
        if value is not None:
            keys.set(given, value, codes)
        elif not _insert(keys, given):
            continue
        keys.mark(given, flags)
        count += 1
    return count


def _key_curve(
    wiring: Wiring,
    node: Node,
    inputs: list[float],
    values: list[Any],
    flags: dict[str, Any],
    new: tuple[int, int],
) -> int:
    """Key a curve itself at inputs of its kind, with no value keeping its
    shape whatever tangents are asked. How many keys it got."""
    keys = Keys(node)
    values = values or [None] * len(inputs)
    count = _set_keys(keys, inputs, values, _codes(node.attr("o"), flags, new), flags)
    if count:
        keys.write(wiring)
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
    _check_tangents(flags)
    if flags.get("controlPoints"):
        raise NotImplementedError("setKeyframe with controlPoints")
    if flags.get("time") is None:
        times = [stored_time(names)]
    else:
        times = [float(time) for time in several(flags["time"])]
    drivers = [float(number) for number in several(flags.get("float"))]
    asked: list[float] = []
    if flags.get("value") is not None:
        asked = _values_at(flags["value"], len(times))
        if len(set(asked)) > 1 and drivers:
            raise NotImplementedError("setKeyframe of several values with float")
    for number in (*times, *drivers, *asked):
        if not math.isfinite(number):
            raise ValueError(f"setKeyframe at {number}")
    if flags.get("insert"):
        # The keys take the values of the curve
        asked = []
    words, curves = _curves_apart(names, args)
    curves = [curve for curve in curves if not curve.is_referenced]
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
            if not curve_read(wiring(), driving).timed:
                driven.append((plug, driving))
            continue
        if drivers and flags.get("time") is None:
            if not takes_keys(wiring(), plug, False):
                continue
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
    values: list[list[Any]] = []
    for plug in plugs:
        _codes(plug, flags, new)
        keyed = key_plug(wiring(), plug)
        driving = _curve_driving(wiring(), keyed)
        value = 0.0
        if driving is not None and keyed is plug:
            # Its value is read again before its last key
            value = _value(names, wiring, plug)
        if flags.get("insert"):
            if driving is not None:
                for time in times:
                    _insert(Keys(driving), time)
            values.append([None] * len(times))
            continue
        elif asked:
            values.append(asked)
            continue
        elif keyed is not plug:
            value = side_value(wiring(), plug, keyed)
        elif driving is None:
            value = _value(names, wiring, plug)
        values.append([value] * len(times))
    driven_values: list[list[Any]] = []
    for plug, _ in driven:
        value = asked[0] if asked else _value(names, wiring, plug)
        driven_values.append([] if flags.get("insert") else [value] * len(drivers))
    if not asked:
        for node in curves:
            for given in times if curve_read(wiring(), node).timed else drivers:
                _insert(Keys(node), given)
    count = 0
    for (plug, driving), at_drivers in zip(driven, driven_values):
        if driving is None:
            driving = _new_curve(names, wiring, plug, False)
        count += _key_curve(wiring(), driving, drivers, at_drivers, flags, new)
    for plug, at_times in zip(plugs, values):
        keyed = key_plug(wiring(), plug)
        curve = _curve_driving(wiring(), keyed)
        made = curve is None
        if curve is None:
            if flags.get("insert"):
                # There is no curve to keep the shape of
                continue
            if wiring().into(keyed) is not None:
                keyed = blend_keys(names, wiring, plug)
            curve = _new_curve(names, wiring, keyed, True)
            open_side(wiring(), keyed)
        codes = _codes(plug, flags, new)
        for part in (slice(0, -1), slice(-1, None)):
            if keyed is plug and part.stop is None and not (made and len(times) == 1):
                # The value read before the last key is the one that counts
                wiring().held.read(plug, _value(names, wiring, plug))
            keys = Keys(curve)
            added = _set_keys(keys, times[part], at_times[part], codes, flags)
            if added and flags.get("insert"):
                keys.write(wiring())
            elif added:
                _keyed(wiring(), keyed, keys)
            count += added
    for node in curves:
        if curve_read(wiring(), node).timed:
            count += _key_curve(wiring(), node, times, asked, flags, new)
        else:
            one = asked[:1] * len(drivers)
            count += _key_curve(wiring(), node, drivers, one, flags, new)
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
    command: str, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[Curve]:
    """The curves a command changes, without those of referenced files,
    which Maya leaves as they are."""
    curves = curves_named(wiring, args, flags, True)
    own = [curve for curve in curves if not curve.node.is_referenced]
    if len(own) < len(curves):
        start = "" if command == "setInfinity" else f"{command}: "
        log.warning(
            "%sOne or more attributes have referenced, procedural or assembly-based "
            "animation, and were not modified.",
            start,
        )
    return own


def _cut_curves(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> int:
    """`cutKey -option curve`. A key goes in at each end of the range, which
    keeps the curve around it, and the keys between the two go. The first
    and the last key of a curve stay."""
    count = 0
    curves = _own_curves("cutKey", wiring, args, flags)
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
    handled = ("time", "float", "index", "clear", "attribute", "option", "shape")
    check_flags("cutKey", flags, (*handled, "animation", "selected"))
    option = flags.get("option")
    if option is not None and option not in _CUT_OPTIONS:
        raise RuntimeError("Not a recognized option")
    if option not in (None, "keys", "curve"):
        # The keys after the range then move
        raise NotImplementedError(f"cutKey -option {option}")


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
    if _keys_only("cutKey", flags):
        return 0
    if flags.get("option") == "curve":
        return _cut_curves(wiring(), args, flags)
    names = wiring().names
    emptied = []
    cutting = []
    for curve in _own_curves("cutKey", wiring(), args, flags):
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
    "shape",
    "tickDrawSpecial",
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
    if flags.get("tickDrawSpecial"):
        # How the time slider draws a key, which no file keeps
        return 0
    only = _keys_only("keyframe", flags)
    to_start = not {"timeChange", "valueChange", "breakdown"} & set(flags)
    if to_start and not only:
        # Maya moves the keys to the time 0
        flags = dict(flags, timeChange=0.0)
    if not strings(args):
        return 0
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
    for curve in _own_curves("keyframe", wiring, args, flags):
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
            if to_start:
                raise NotImplementedError("keyframe with no change, of later keys")
            raise RuntimeError("Cannot move keys")
        keys.follow(picked, before)
        if flags.get("option") == "over":
            keys.sort()
        if not keys.in_order():
            if flags.get("option") == "over":
                raise NotImplementedError("keyframe moving keys past others")
            raise RuntimeError("Cannot move keys")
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
    "shape",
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
    if _keys_only("scaleKey", flags):
        return 0
    # Maya holds the scale in 32 bits
    scale = float32(flags.get("valueScale", 1.0))
    middle = float(flags.get("valuePivot", 0.0))
    scaled = []
    for curve in _own_curves("scaleKey", wiring, args, flags):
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


_SNAP_FLAGS = (
    "time",
    "float",
    "index",
    "attribute",
    "timeMultiple",
    "valueMultiple",
    "selected",
    "shape",
)
_SKIPPED = (
    "Had to skip snapping on some keys since multiple keys existed between the "
    "snap multiple. Command result indicates number of skipped keys."
)


def snap_key(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> int:
    """Move the keys picked to the nearest multiple of `timeMultiple`, 1 by
    default, or their values to one of `valueMultiple`. Keys that would meet
    stay where they are. Returns how many were in the way."""
    check_flags("snapKey", flags, _SNAP_FLAGS)
    times = flags.get("timeMultiple", None if "valueMultiple" in flags else 1.0)
    values = flags.get("valueMultiple")
    if times == 0 or values == 0:
        raise RuntimeError("Snap multiple cannot be 0.0.")
    skipped = 0
    snapped = []
    for curve in _own_curves("snapKey", wiring, args, flags):
        keys = Keys(curve.node)
        picked = keys.picked(flags)
        if not picked:
            continue
        keys.touch(picked)
        before = list(keys.inputs)
        if values is not None:
            for index in picked:
                keys.values[index] = (
                    round_half_away(keys.values[index] / values) * values
                )
        if times is not None:
            goals = list(keys.inputs)
            for index in picked:
                goals[index] = round_half_away(goals[index] / times) * times
            uses = Counter(goals)
            for index in picked:
                if uses[goals[index]] == 1:
                    keys.inputs[index] = goals[index]
            skipped += len(goals) - len(uses)
            keys.follow(picked, before)
            keys.sort()
        snapped.append(keys)
    for keys in snapped:
        keys.write(wiring)
    if skipped:
        log.warning(_SKIPPED)
    return skipped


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
    "shape",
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
    for curve in _own_curves("keyTangent", wiring, args, flags):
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
    unit = keys.node.scene.units.size("angle")
    sides = {}
    for position, prefix in enumerate(("in", "out")):
        angle, weight = flags.get(prefix + "Angle"), flags.get(prefix + "Weight")
        if angle is None and weight is None:
            continue
        sides[position] = tangents.Asked(
            None if angle is None else float(angle) * unit,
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
        first = next(iter(_added_up(wiring, summing).values()))
        size = curve_read(wiring, first).size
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
        elif curve is not None and not curve_read(wiring, curve).timed:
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


def _driver_named(names: Names, text: str) -> Attribute:
    """The plug `currentDriver` names, the first one of a pattern."""
    node_name, dot, attribute = text.partition(".")
    found = names.pick(node_name) if node_name and names.find(node_name) else []
    if found and not dot:
        raise RuntimeError("")
    for node, _ in found:
        asked = unaliased(node, attribute)
        if not has_attribute(node, asked):
            continue
        driver = node.attr(asked)
        kind = driver.spec.kind if driver.spec is not None else ""
        if kind == "message":
            raise NotImplementedError(f"setDrivenKeyframe driven by {text}")
        if kind not in NUMBER_KINDS:
            raise RuntimeError(f"Attribute is not numeric: {text}")
        return driver
    raise RuntimeError(f"No match found to driver: {text}")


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
    driver = _driver_named(names, str(driver_name))
    count = 0
    named, whole = _asked(names, strings(args), flags)
    plugs = []
    for plug in [*named, *whole]:
        if not _details(plug).writable:
            # Maya computes it
            continue
        if not locked(wiring(), plug) and takes_keys(wiring(), plug, False):
            plugs.append(plug)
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
    handled = ("query", "preInfinite", "postInfinite", "attribute", "shape")
    check_flags("setInfinity", flags, handled)
    words = []
    for word in strings(args):
        named = nodes_named(wiring.names, word)
        # Maya passes over a curve named itself
        if "." in word or not all(is_a(node, "animCurve") for node in named):
            words.append(word)
    args = tuple(words)
    if flags.get("query"):
        found = []
        if not (flags.get("preInfinite") or flags.get("postInfinite")):
            return None
        for curve in curves_named(wiring, args, flags):
            found.append(curve.pre if flags.get("preInfinite") else curve.post)
        return found or None
    for curve in _own_curves("setInfinity", wiring, args, flags):
        for flag, attribute in (
            ("preInfinite", "preInfinity"),
            ("postInfinite", "postInfinity"),
        ):
            if flags.get(flag) is None:
                continue
            if flags[flag] not in _INFINITY_CODES:
                # Maya takes no notice of a word it does not know
                continue
            plug = f"{wiring.names.name(curve.node)}.{attribute}"
            set_attr(wiring, (plug, _INFINITY_CODES[str(flags[flag])]), {})
    return ""


_NO_RANGE = "Both start time AND end time need to be specified"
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
    "animation",
    "oversamplingRate",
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
    if flags.get("animation") not in (None, "objects", "keysOrObjects"):
        if flags["animation"] != "keys":
            raise RuntimeError("bakeResults: Invalid argument for flag '-animation'")
        if given is not None:
            raise RuntimeError(
                "bakeResults: Cannot use -time, -index, or -float flags with "
                "'-animation keys'"
            )
        raise NotImplementedError("bakeResults of the keys selected")
    step = float(flags.get("sampleBy", 1.0))
    if step <= 0:
        raise RuntimeError("Invalid sampleBy value entered")
    step /= max(int(flags.get("oversamplingRate", 1)), 1)
    ranges = several(given) or [(None,)]
    if len(ranges) > 1:
        raise RuntimeError(
            "bakeResults: Cannot specify more than one range with flag '-time'"
        )
    times = list(ranges[0])
    simulated = bool(flags.get("simulation"))
    if simulated and None in times:
        raise RuntimeError(_NO_RANGE)
    words, curves = _curves_apart(names, args)
    if flags.get("attribute") is not None:
        # A curve has no plug of that name
        curves = []
    named, whole = _asked(names, words, flags)
    baked = []
    for curve in curves:
        if curve.is_referenced or not curve_read(wiring(), curve).timed:
            raise NotImplementedError(f"bakeResults of the curve {curve.name}")
        samples, end = _sampled(times, step, curve)
        output = curve.attr("o")
        values = [_value(names, wiring, output, sample) for sample in samples]
        baked.append((output, samples, end, values, None))
    for plug in named + whole:
        driver = wiring().into(plug)
        if locked(wiring(), plug):
            continue
        if driver is None:
            # Maya bakes only the plugs something drives without `simulation`,
            # and passes over a plug driven through its compound
            if simulated and takes_keys(wiring(), plug, True):
                samples, end = _sampled(times, step, None)
                value = _value(names, wiring, plug)
                baked.append((plug, samples, end, [value] * len(samples), None))
            continue
        read = plug
        curve = _curve_driving(wiring(), plug)
        timed = curve is not None and curve_read(wiring(), curve).timed
        if curve is not None and timed:
            output = curve.attr("o")
            kinds = [one.spec.kind for one in (output, plug) if one.spec is not None]
            if kinds[0] == kinds[-1] or kinds[-1] not in ("linear", "angle", "time"):
                # What the curve gives, which the plug may round or bound
                read = output
        if None in times and not timed:
            raise RuntimeError(
                "Can only bake animation curves when no time range is specified"
            )
        samples, end = _sampled(times, step, curve)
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
        baked.append((plug, samples, end, values, driver[0]))
    for plug, samples, end, values, position in baked:
        curve = _curve_driving(wiring(), plug)
        if is_a(plug.node, "animCurve"):
            curve = plug.node
        elif position is None:
            curve = _new_curve(names, wiring, plug, True)
        elif (
            curve is None
            or curve.is_referenced
            or not curve_read(wiring(), curve).timed
        ):
            curve = _replaced(names, wiring, plug, position)
        keys = Keys(curve)
        gone = []
        for index, time in enumerate(keys.inputs):
            inside = samples[0] <= time <= end
            if inside or not flags.get("preserveOutsideKeys"):
                gone.append(index)
        keys.remove(gone)
        for sample, value in zip(samples, values):
            keys.set(sample, value, new)
        keys.write(wiring())
    return len(baked)


def _sampled(
    times: list[Any], step: float, curve: Node | None
) -> tuple[list[float], float]:
    """The times `bakeResults` takes a value at, and the end of the range,
    which may be past the last. An end left out is the first or the last key
    of the curve."""
    ends = [times[0], times[-1]]
    if None in ends:
        if curve is None:
            raise RuntimeError(_NO_RANGE)
        inputs = Keys(curve).inputs
        ends = [inputs[0] if ends[0] is None else ends[0], ends[1]]
        ends = [ends[0], inputs[-1] if ends[1] is None else ends[1]]
    start, end = sorted(float(number) for number in ends)
    samples = []
    while start + len(samples) * step <= end + 1e-9:
        samples.append(start + len(samples) * step)
    return samples, end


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
