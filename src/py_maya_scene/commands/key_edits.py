"""Edits of animation keys: `setKeyframe`, `cutKey`, `keyframe -edit`,
`keyTangent -edit`, `setDrivenKeyframe`, `setInfinity`, and the scene's
time and playback range, `currentTime` and `playbackOptions`.

A curve's keys are written back whole, every array of them as one record,
as Maya writes them. Tangents Maya computes are written as flat
placeholders, Maya computes them again when it reads the file.
"""

from __future__ import annotations

import math
import re
from bisect import bisect_left
from typing import TYPE_CHECKING, Any, Callable

from .attributes import _drivers, get_attr, locked
from .connections import instanced
from .curves import (
    INFINITY_TYPES,
    TANGENT_TYPES,
    Curve,
    _plug_name,
    curves_named,
    plugs_of,
    stored_time,
)
from .edits import _unwire as unwire
from .edits import connect_attr, next_name, set_attr
from .flags import check_flags, strings
from .node_edits import create_node, delete
from .nodes import is_a, long_name

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names

_CODES = {name: code for code, name in TANGENT_TYPES.items()}
_INFINITY_CODES = {name: code for code, name in INFINITY_TYPES.items()}
# The tangent types Maya's preferences give new keys, and those of plugs that
# hold a choice, spline in and step out
_NEW = (18, 18)
_LINEAR = _CODES["linear"]
_STEPPED = (9, 5)
# The curve that holds keys of a plug of each kind, by `animCurveT` or `U`
_CURVE_TYPES = {"linear": "L", "angle": "A", "time": "T"}


class Keys:
    """The keys of a curve node to edit, values in the scene's units."""

    def __init__(self, node: Node) -> None:
        curve = Curve(node)
        self.node = node
        self.curve = curve
        self.inputs = list(curve.inputs)
        self.values = list(curve.given)
        self.codes = [[_CODES[a], _CODES[b]] for a, b in curve.types]
        self.fixed = []
        for index in range(len(self.inputs)):
            in_x, in_y, out_x, out_y = curve.tangents(index)
            self.fixed.append([(in_x, in_y), (out_x, out_y)])
        count = len(self.inputs)
        # The keys whose tangents an edit works out again, the keys changed
        # and their neighbours
        self.touched: set[int] = set()
        self.locks = [curve.locks.get(index, True) for index in range(count)]
        self.weight_locks = [curve.weight_locks.get(i, False) for i in range(count)]
        self.breakdowns = [curve.breakdowns.get(i, False) for i in range(count)]

    def picked(self, flags: dict[str, Any]) -> list[int]:
        """The keys the `time`, `float` and `index` flags pick, all of them
        when none is given."""
        kept = list(range(len(self.inputs)))
        own, other = ("time", "float") if self.curve.timed else ("float", "time")
        given = flags.get(own)
        if given is None and flags.get(other) is not None:
            # A range of the other kind picks no key of the curve
            return []
        if given is not None:
            low, high = _span(given)
            kept = [i for i in kept if low <= self.inputs[i] <= high]
        index = flags.get("index")
        if index is not None:
            low, high = _span(index)
            kept = [i for i in kept if low <= i <= high]
        return kept

    def set(self, given: float, value: float, codes: tuple[int, int]) -> None:
        """A key at an input, its value changed when there is one there."""
        index = bisect_left(self.inputs, given)
        if index < len(self.inputs) and self.inputs[index] == given:
            self.values[index] = value
            self.touch([index])
            return
        if index < len(self.inputs):
            self.touched = {i + 1 if i >= index else i for i in self.touched}
        self.touch([index])
        self.inputs.insert(index, given)
        self.values.insert(index, value)
        self.codes.insert(index, list(codes))
        self.fixed.insert(index, [(1.0, 0.0), (1.0, 0.0)])
        self.locks.insert(index, True)
        self.weight_locks.insert(index, False)
        self.breakdowns.insert(index, False)

    def touch(self, indices: list[int]) -> None:
        for index in indices:
            self.touched.update((index - 1, index, index + 1))

    def _arrays(self) -> tuple[list[Any], ...]:
        return (
            self.inputs,
            self.values,
            self.codes,
            self.fixed,
            self.locks,
            self.weight_locks,
            self.breakdowns,
        )

    def sort(self) -> None:
        """Put the keys back in the order of their inputs. Maya then works
        out every tangent of the curve again."""
        order = sorted(range(len(self.inputs)), key=lambda index: self.inputs[index])
        for array in self._arrays():
            array[:] = [array[index] for index in order]
        self.touched = set(range(len(self.inputs)))

    def in_order(self) -> bool:
        return all(a < b for a, b in zip(self.inputs, self.inputs[1:]))

    def remove(self, indices: list[int]) -> None:
        for index in sorted(indices, reverse=True):
            for array in self._arrays():
                del array[index]
        # Maya then works out every tangent of the curve again
        self.touched = set(range(len(self.inputs)))

    def write(self) -> None:
        node = self.node
        node.attr("ktv")._replace_elements(list(zip(self.inputs, self.values)))
        node.attr("kit")._replace_elements([codes[0] for codes in self.codes])
        node.attr("kot")._replace_elements([codes[1] for codes in self.codes])
        for name in ("kix", "kiy", "kox", "koy"):
            node.attr(name)._replace_elements([])
        # The tangents of the other types as they come of the keys now
        computed = Curve(node)
        tangents: dict[str, list[float]] = {"kix": [], "kiy": [], "kox": [], "koy": []}
        last = len(self.codes) - 1
        for index, (codes, fixed) in enumerate(zip(self.codes, self.fixed)):
            in_x, in_y, out_x, out_y = computed.tangents(index)
            # Maya reads the tangents a file stores, of every type
            tangent_in = fixed[0] if codes[0] == 1 else (in_x, in_y)
            tangent_out = fixed[1] if codes[1] == 1 else (out_x, out_y)
            # A linear tangent with no key on its side lies flat once Maya
            # works it out again, and stays as it was otherwise
            again = index in self.touched
            if codes[0] == _LINEAR and index == 0:
                tangent_in = computed.flat(index, True) if again else fixed[0]
            if codes[1] == _LINEAR and index == last:
                tangent_out = computed.flat(index, False) if again else fixed[1]
            tangents["kix"].append(tangent_in[0])
            tangents["kiy"].append(tangent_in[1])
            tangents["kox"].append(tangent_out[0])
            tangents["koy"].append(tangent_out[1])
        for name, numbers in tangents.items():
            node.attr(name)._replace_elements(numbers)
        node.attr("ktl")._replace_elements([float(lock) for lock in self.locks])
        node.attr("kwl")._replace_elements([float(lock) for lock in self.weight_locks])
        node.attr("kbd")._replace_elements([float(key) for key in self.breakdowns])


def _span(given: Any) -> tuple[float, float]:
    """A range of keys, as one number, two, or Maya's text with a colon,
    open on a side that names no number."""
    if isinstance(given, (list, tuple)) and len(given) == 1:
        given = given[0]
    if isinstance(given, (int, float)):
        return float(given), float(given)
    if isinstance(given, str):
        low, colon, high = given.partition(":")
        if not colon:
            return float(low), float(low)
        return (float(low) if low else -math.inf, float(high) if high else math.inf)
    if len(given) != 2:
        raise NotImplementedError(f"keys picked by {given!r}")
    return float(given[0]), float(given[1])


def _curve_driving(wiring: Wiring, plug: Attribute) -> Node | None:
    """The curve that drives a plug, None for none, refused for another
    kind of node."""
    for _, source, destination in wiring.entries(plug.node):
        if destination.node is not plug.node:
            continue
        if long_name(plug.node, destination.attribute) != long_name(
            plug.node, plug.name
        ):
            continue
        if is_a(source.node, "animCurve"):
            return source.node
        raise NotImplementedError(f"keys of {plug}, which {source.node.name} drives")
    return None


def _new_curve(
    names: Names,
    wiring: Callable[[], Wiring],
    plug: Attribute,
    timed: bool,
    connect: bool = True,
) -> Node:
    """A curve of the kind the plug takes, named after it, driving it unless
    `connect` is off."""
    spec = plug.spec
    kind = spec.kind if spec is not None else None
    node_type = "animCurve" + ("T" if timed else "U") + _CURVE_TYPES.get(kind, "U")
    scene = names.scene
    leaf = long_name(plug.node, plug.name)
    # The node's own name, with no namespace and nothing of the shape
    # it is under
    owner = plug.node.name.rpartition("->")[2].rpartition(":")[2]
    for alias, target in plug.node.aliases().items():
        if target == leaf:
            # Maya names the curve after the alias of the plug
            leaf = alias
    name = f"{owner}_{leaf}"
    if names.find(name):
        name = next_name(scene, name)
    curve = create_node(scene, names, wiring, (node_type,), {"name": name})
    assert curve is not None  # not a shared node
    # New keys get auto tangents, as Maya's preferences give them
    set_attr(wiring(), (f"{names.name(curve)}.tangentType", 18), {})
    _unweighted(curve)
    if connect:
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


def _unweighted(node: Node) -> None:
    """Mark a curve unweighted, which a file says in a record of its own,
    a curve with none being weighted."""
    weighted = node.attr("wgt")
    if weighted._exact_records():
        weighted._write(False)
    else:
        weighted._add_record([0.0])


class NewTangents:
    """The tangent types new keys take, `keyTangent -global`, which Maya
    keeps in its preferences."""

    def __init__(self) -> None:
        self.codes = _NEW

    def run(self, flags: dict[str, Any]) -> Any:
        handled = ("global", "query", "inTangentType", "outTangentType")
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
        given = [flags.get("inTangentType"), flags.get("outTangentType")]
        if None in given or flags.get("weightedTangents") is not None:
            raise NotImplementedError(f"keyTangent -global with {sorted(flags)}")
        for name in given:
            if name not in _CODES or name == "fixed" or name == given[0] == "step":
                raise NotImplementedError(f"{name} tangents for new keys")
        self.codes = (_CODES[str(given[0])], _CODES[str(given[1])])
        return given


def _codes(
    plug: Attribute,
    flags: dict[str, Any],
    new: tuple[int, int],
    choice: bool = True,
) -> tuple[int, int]:
    """The tangent types of a new key. `choice` off is for the driven keys
    and the bakes, which Maya does not step on a plug that holds a choice."""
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
            if flags[flag] not in _CODES:
                raise NotImplementedError(f"{flags[flag]} tangents")
            if position == 0 and flags[flag] == "step":
                # No tangent steps into a key, Maya keeps its default
                continue
            pair[position] = _CODES[str(flags[flag])]
    return pair[0], pair[1]


_SET_FLAGS = ("attribute", "time", "value", "inTangentType", "outTangentType", "insert")


def set_keyframe(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    new: tuple[int, int],
) -> int:
    """Keys plugs at a time, the current one by default, with a value, the
    one they have then by default. A plug no curve drives gets one. Locked
    plugs are left alone."""
    check_flags("setKeyframe", flags, _SET_FLAGS)
    given = flags.get("time")
    if given is None:
        times = [stored_time(names)]
    elif isinstance(given, (int, float)):
        times = [float(given)]
    elif isinstance(given, str):
        raise NotImplementedError(f"setKeyframe at the time {given!r}")
    else:
        # Maya takes several times, a key at each
        times = [float(number) for number in given]
    plugs = []
    for plug in plugs_of(names, strings(args), flags, True):
        if not locked(wiring(), plug):
            plugs.append(plug)
    for plug in plugs:
        # Refused before a key is set
        _codes(plug, flags, new)
        driving = _curve_driving(wiring(), plug)
        if driving is not None and not Curve(driving).timed:
            raise NotImplementedError(f"setKeyframe of {plug}, a driven key")
        if wiring().into(plug) is None and _drivers(wiring(), plug):
            raise NotImplementedError(
                f"setKeyframe of {plug}, driven through a compound"
            )
    count = 0
    for plug in plugs:
        for time in times:
            if flags.get("value") is not None:
                value = float(flags["value"])
            else:
                # The value the plug has now, whatever the time of the key
                value = _value(names, wiring, plug)
            curve = _curve_driving(wiring(), plug)
            if curve is None:
                curve = _new_curve(names, wiring, plug, True)
            keys = Keys(curve)
            if flags.get("insert"):
                if _insert(keys, time):
                    keys.write()
                    count += 1
                continue
            keys.set(time, value, _codes(plug, flags, new))
            keys.write()
            count += 1
    return count


def _insert(keys: Keys, time: float) -> bool:
    """A key that keeps the shape of the curve, False when there is one at
    that time. The keys around it get fixed tangents."""
    curve = keys.curve
    if time in keys.inputs:
        return False
    if curve.weighted:
        raise NotImplementedError("setKeyframe -insert on a weighted curve")
    for codes in keys.codes:
        if codes[0] in (5, 17) or codes[1] in (5, 17):
            raise NotImplementedError("setKeyframe -insert on a stepped curve")
    fps = curve.fps
    value = curve.value(time / fps) / curve.size
    after = 0
    while after < len(keys.inputs) and keys.inputs[after] < time:
        after += 1
    if after == 0 or after == len(keys.inputs):
        keys.set(time, value, _NEW)
        # The key at the end keeps the segment it starts as it was
        if after == 0:
            keys.codes[1][1] = 1
        else:
            keys.codes[-2][0] = 1
        return True
    before = after - 1
    start, end = keys.inputs[before], keys.inputs[after]
    _, _, out_x, out_y = curve.tangents(before)
    in_x, in_y, _, _ = curve.tangents(after)
    if out_x == 0 or in_x == 0:
        raise NotImplementedError("setKeyframe -insert next to an upright tangent")
    span = (end - start) / fps
    s = (time - start) / (end - start)
    # The slope of the segment there, which is cubic in time
    slope = (
        (6 * s * s - 6 * s) * (curve.values[before] - curve.values[after]) / span
        + (3 * s * s - 4 * s + 1) * out_y / out_x
        + (3 * s * s - 2 * s) * in_y / in_x
    )
    keys.set(time, value, (1, 1))
    left = (time - start) / fps
    right = (end - time) / fps
    keys.fixed[after] = [(left, slope * left), (right, slope * right)]
    keys.codes[before] = [1, 1]
    keys.codes[after + 1] = [1, 1]
    return True


def _cut_flags(flags: dict[str, Any]) -> None:
    handled = ("time", "float", "index", "clear", "attribute", "option")
    check_flags("cutKey", flags, handled)
    if flags.get("option") not in (None, "keys"):
        raise NotImplementedError(f"cutKey -option {flags['option']}")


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
    names = wiring().names
    emptied = []
    cutting = []
    for curve in curves_named(wiring(), args, flags):
        keys = Keys(curve.node)
        picked = keys.picked(flags)
        if not picked:
            continue
        cutting.append((curve, keys, picked))
    for curve, keys, picked in cutting:
        keys.remove(picked)
        if keys.inputs:
            keys.write()
            continue
        # The plugs it drove go back to the values they hold
        links = wiring()
        for position, source, destination in list(links.entries(curve.node)):
            if source.node is curve.node:
                element = destination.node.attr(instanced(destination))
                unwire(scene, links, position, element, keep=False)
        emptied.append(names.name(curve.node))
    if emptied:
        delete(scene, wiring(), tuple(emptied), {})
    return 0 if flags.get("clear") else len(cutting)


_KEYFRAME_EDITS = (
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
)
# What `-animation` takes the keys of
_ANIMATION = (None, "objects", "keysOrObjects", "keys")


def _keys_only(command: str, flags: dict[str, Any]) -> bool:
    """Whether `-animation` asks for the selected keys only. No key is ever
    selected here."""
    if flags.get("animation") not in _ANIMATION:
        raise NotImplementedError(f"{command} -animation {flags['animation']}")
    return flags.get("animation") == "keys"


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
    changed = 0
    for curve in curves_named(wiring, args, flags):
        keys = Keys(curve.node)
        picked = keys.picked(flags)
        if not picked:
            continue
        keys.touch(picked)
        for index in picked:
            if flags.get("timeChange") is not None:
                moved = float(flags["timeChange"])
                keys.inputs[index] = keys.inputs[index] + moved if relative else moved
            if flags.get("valueChange") is not None:
                change = float(flags["valueChange"])
                keys.values[index] = keys.values[index] + change if relative else change
        if flags.get("option") == "over":
            keys.sort()
        if not keys.in_order():
            raise NotImplementedError("keyframe moving keys past others")
        keys.write()
        changed += 1
    return changed


_SCALE_FLAGS = (
    "time",
    "index",
    "attribute",
    "animation",
    "newStartTime",
    "newEndTime",
    "timeScale",
    "timePivot",
    "valueScale",
    "valuePivot",
    "floatScale",
    "floatPivot",
    "includeUpperBound",
)


def scale_key(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> int:
    """Scale the keys picked in value about `valuePivot`, mirror them in
    time about `timePivot`, or fit those of the `time` range between
    `newStartTime` and `newEndTime`. Returns how many curves changed."""
    check_flags("scaleKey", flags, _SCALE_FLAGS)
    _named(args)
    if _keys_only("scaleKey", flags):
        return 0
    turn = float(flags.get("timeScale", 1.0))
    if turn not in (1.0, -1.0) or float(flags.get("floatScale", 1.0)) != 1.0:
        # Maya then lands the keys a tick aside
        raise NotImplementedError(f"scaleKey with {sorted(flags)}")
    if flags.get("includeUpperBound") is False:
        raise NotImplementedError("scaleKey with no upper bound")
    fitted = "newStartTime" in flags or "newEndTime" in flags
    if fitted and not {"newStartTime", "newEndTime", "time"} <= set(flags):
        raise NotImplementedError(f"scaleKey with {sorted(flags)}")
    pivot = float(flags.get("timePivot", 0.0))
    scale = float(flags.get("valueScale", 1.0))
    middle = float(flags.get("valuePivot", 0.0))
    low = start = stretch = 0.0
    if fitted:
        low, high = _span(flags["time"])
        if math.isinf(low) or math.isinf(high):
            # Maya then ends the range at a key
            raise NotImplementedError(f"scaleKey of the open range {flags['time']}")
        start, end = float(flags["newStartTime"]), float(flags["newEndTime"])
        # The keys of a range of one time go to the start
        stretch = (end - start) / (high - low) if high != low else 0.0
    changed = 0
    for curve in curves_named(wiring, args, flags):
        keys = Keys(curve.node)
        picked = keys.picked(flags)
        if not picked:
            continue
        moves = fitted or turn == -1.0
        fixed = any(1 in pair for pair in keys.codes)
        if moves and (not curve.timed or curve.weighted or fixed):
            # Tangents with a slope of their own turn with the keys
            raise NotImplementedError(f"scaleKey of {curve.name} in time")
        if turn == -1.0 and any(a != b for a, b in keys.codes):
            raise NotImplementedError(f"scaleKey of {curve.name}, mirrored")
        keys.touch(picked)
        for index in picked:
            if fitted:
                keys.inputs[index] = start + (keys.inputs[index] - low) * stretch
            elif turn == -1.0:
                keys.inputs[index] = pivot - (keys.inputs[index] - pivot)
            keys.values[index] = middle + (keys.values[index] - middle) * scale
        if moves:
            keys.sort()
        if not keys.in_order():
            raise NotImplementedError("scaleKey moving keys onto others")
        keys.write()
        changed += 1
    return changed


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
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> int:
    """Change the tangent types, angles, weights and locks of the keys
    picked, or whether a curve is weighted. A tangent given an angle or a
    weight turns fixed, and so does the other one of a locked key. Without
    `stepAttributes` the curves of plugs that hold a choice are left."""
    check_flags("keyTangent", flags, _TANGENT_EDITS)
    if _keys_only("keyTangent", flags):
        return 0
    changed = 0
    for curve in curves_named(wiring, args, flags):
        node = curve.node
        if flags.get("stepAttributes") is False and _steps(wiring, node):
            continue
        if flags.get("weightedTangents") is not None:
            _weigh(node, bool(flags["weightedTangents"]))
            changed += 1
            continue
        keys = Keys(node)
        picked = keys.picked(flags)
        keys.touch(picked)
        before = repr((keys.codes, keys.fixed, keys.locks, keys.weight_locks))
        for index in picked:
            for position, flag in enumerate(("inTangentType", "outTangentType")):
                if flags.get(flag) is not None:
                    if flags[flag] not in _CODES:
                        raise NotImplementedError(f"{flags[flag]} tangents")
                    keys.codes[index][position] = _CODES[str(flags[flag])]
            if flags.get("lock") is not None:
                keys.locks[index] = bool(flags["lock"])
            if flags.get("weightLock") is not None:
                keys.weight_locks[index] = bool(flags["weightLock"])
            _angle_weight(keys, index, flags)
        if repr((keys.codes, keys.fixed, keys.locks, keys.weight_locks)) == before:
            # Maya counts the curves it changed
            continue
        keys.write()
        changed += 1
    return changed


def _angle_weight(keys: Keys, index: int, flags: dict[str, Any]) -> None:
    """Fix the tangents of a key given an angle or a weight."""
    curve = keys.curve
    sides = []
    for position, prefix in enumerate(("in", "out")):
        angle = flags.get(prefix + "Angle")
        weight = flags.get(prefix + "Weight")
        if angle is None and weight is None:
            continue
        sides.append(position)
        if keys.locks[index]:
            sides.append(1 - position)
    if not sides:
        return
    if curve.weighted:
        # Maya changes the weight of the other tangent of a locked key its
        # own way
        raise NotImplementedError("keyTangent angles and weights of a weighted curve")
    for position in set(sides):
        x, y = keys.fixed[index][position]
        frames = x * curve.fps
        value = y / curve.size
        angle_now = math.atan2(value, frames)
        prefix = ("in", "out")[position]
        own = flags.get(prefix + "Angle")
        other = flags.get(("out", "in")[position] + "Angle")
        angle = own if own is not None else other
        turn = math.radians(float(angle)) if angle is not None else angle_now
        if flags.get(prefix + "Weight") is not None:
            raise NotImplementedError("keyTangent weights of an unweighted curve")
        slope = math.tan(turn) * curve.size * curve.fps
        length = math.sqrt(1.0 + slope * slope)
        keys.fixed[index][position] = (1.0 / length, slope / length)
        keys.codes[index][position] = 1


def _weigh(node: Node, weighted: bool) -> None:
    keys = Keys(node)
    if keys.curve.weighted == weighted:
        return
    if weighted and any(1 in codes for codes in keys.codes):
        raise NotImplementedError(f"weighting the fixed tangents of {node.name}")
    for fixed in keys.fixed:
        for position, (x, y) in enumerate(fixed):
            # An unweighted tangent is one long
            length = math.sqrt(x * x + y * y)
            if length:
                fixed[position] = (x / length, y / length)
    if weighted:
        node.attr("wgt")._write(True)
    else:
        _unweighted(node)
    keys.write()


def set_driven_keyframe(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    new: tuple[int, int],
) -> int:
    """A key on a curve of `currentDriver` driving each plug named, at the
    driver's value or `driverValue`, with the plug's value or `value`."""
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
    for plug in plugs_of(names, strings(args), flags):
        given = flags.get("driverValue")
        number = float(given) if given is not None else _value(names, wiring, driver)
        if flags.get("value") is not None:
            value = float(flags["value"])
        else:
            value = _value(names, wiring, plug)
        curve = _curve_driving(wiring(), plug)
        if curve is None:
            curve = _new_curve(names, wiring, plug, False)
            connect_attr(
                names.scene,
                wiring(),
                (_plug_name(names, driver), f"{names.name(curve)}.input"),
                {},
            )
        keys = Keys(curve)
        if keys.curve.timed:
            raise NotImplementedError(f"setDrivenKeyframe of {plug}, keyed over time")
        keys.set(number, value, _codes(plug, flags, new, False))
        keys.write()
        count += 1
    return count


def set_infinity(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """The infinity types of curves, or with `query` the first one's."""
    check_flags(
        "setInfinity", flags, ("query", "preInfinite", "postInfinite", "attribute")
    )
    curves = curves_named(wiring, args, flags)
    if flags.get("query"):
        found = []
        for curve in curves:
            found.append(curve.pre if flags.get("preInfinite") else curve.post)
        return found or None
    for curve in curves:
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


def current_time(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> float:
    """Set the scene's time, `time1.outTime`, in the scene's unit."""
    check_flags("currentTime", flags, ("edit", "update"))
    if len(args) != 1:
        raise NotImplementedError("currentTime of no time")
    time = float(args[0])
    set_attr(wiring, ("time1.outTime", time), {})
    # Maya reads the time a file opens at from the unwarped time
    set_attr(wiring, ("time1.unwarpedTime", time), {})
    return time


# The playback flags the scene configuration script node sets, short names
_PLAYBACK = {
    "minTime": "min",
    "maxTime": "max",
    "animationStartTime": "ast",
    "animationEndTime": "aet",
}
# What Maya answers for the playback options files do not hold
_PLAYBACK_DEFAULTS = {"by": 1.0, "playbackSpeed": 0.0}
_PLAYBACK_WORD = re.compile(r"-(\w+) (-?[0-9.]+(?:e-?[0-9]+)?)")


def _configuration(names: Names) -> Attribute:
    found = names.find("sceneConfigurationScriptNode")
    if len(found) != 1:
        raise NotImplementedError(
            "playback options of a file with no sceneConfigurationScriptNode"
        )
    return found[0][0].attr("before")


def playback_options(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """The playback range the scene configuration script node sets, which
    Maya runs when it opens the file, or with `query` one of its values."""
    check_flags(
        "playbackOptions", flags, ("query", "edit", *_PLAYBACK, *_PLAYBACK_DEFAULTS)
    )
    script = _configuration(names)
    text = str(script.value or "")
    values = {}
    for word, number in _PLAYBACK_WORD.findall(text):
        values[word] = float(number)
    if flags.get("query"):
        asked = [flag for flag in flags if flag not in ("query", "edit")]
        if len(asked) != 1:
            raise NotImplementedError(f"playbackOptions query of {asked}")
        (flag,) = asked
        if flag in _PLAYBACK_DEFAULTS:
            return _PLAYBACK_DEFAULTS[flag]
        if _PLAYBACK[flag] not in values:
            raise NotImplementedError(
                f"playbackOptions {flag}, which the file does not set"
            )
        return values[_PLAYBACK[flag]]
    for flag, short in _PLAYBACK.items():
        if flags.get(flag) is not None:
            values[short] = float(flags[flag])
    if any(flags.get(flag) is not None for flag in _PLAYBACK_DEFAULTS):
        raise NotImplementedError("playbackOptions edits Maya does not save")
    words = ["playbackOptions"]
    for short in _PLAYBACK.values():
        if short in values:
            words.append(f"-{short} {values[short]:g}")
    script._write(" ".join(words) + " ")
    return values.get("min", 0.0)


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
    on a curve that replaces what drove them. Returns how many plugs."""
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
    start, end = float(times[0]), float(times[-1])
    step = float(flags.get("sampleBy", 1.0))
    if step <= 0:
        raise ValueError("bakeResults samples by a step above zero")
    samples = []
    time = start
    while time <= end + 1e-9:
        samples.append(time)
        time += step
    plugs = plugs_of(names, strings(args), flags)
    baked = []
    for plug in plugs:
        driver = wiring().into(plug)
        if driver is None:
            # Maya bakes only the plugs something drives, and passes over a
            # plug driven through its compound
            continue
        values = [_value(names, wiring, plug, sample) for sample in samples]
        if driver[1].node.type.startswith("animCurve"):
            raise NotImplementedError(f"bakeResults of {plug}, which a curve drives")
        if driver[1].node.type.startswith("animBlendNode"):
            raise NotImplementedError(f"bakeResults of {plug}, in a layer")
        record = wiring().record(driver[0])
        if record is None:
            raise NotImplementedError(f"bakeResults of {plug}, driven by Maya")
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
        baked.append((plug, values, record))
    for plug, values, record in baked:
        curve = _new_curve(names, wiring, plug, True, connect=False)
        # The curve takes the place of the connection, as Maya lists it
        names.scene._rewire(record, f"{names.name(curve)}.o", record.destination)
        keys = Keys(curve)
        for sample, value in zip(samples, values):
            keys.set(sample, value, new)
        keys.write()
    return len(baked)
