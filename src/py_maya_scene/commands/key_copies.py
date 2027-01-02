"""`selectKey`, `copyKey` and `pasteKey`. Maya keeps the keys selected and the
keys copied for the session, no file holds them."""

from __future__ import annotations

import math
from bisect import bisect_left
from typing import TYPE_CHECKING, Any, Callable, List, NamedTuple, Optional

from ..resolvers.file_attributes import maya_year
from ..units import round_half_away
from .attributes import locked
from .connections import CONVERSIONS, instanced, key_plug
from .curves import (
    Curve,
    _picked,
    curves_named,
    key_range,
    nodes_named,
    plugs_of,
)
from .flags import check_flags, strings
from .key_edits import (
    _keys_only,
    _new_curve,
)
from .keys import _CODES, _FIXED, _INFINITY_CODES, Keys, _insert
from .nodes import has_attribute, is_a, long_name

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring
    from .held import SelectedKeys
    from .names import Names

_PICKING = ("time", "float", "index", "attribute", "animation", "selected")
_PASTE_OPTIONS = (
    "insert",
    "replace",
    "replaceCompletely",
    "merge",
    "scaleInsert",
    "scaleReplace",
    "scaleMerge",
    "fitInsert",
    "fitReplace",
    "fitMerge",
)


class Clip(NamedTuple):
    """The keys copied of one curve."""

    # The plug the curve drives, None when a blend or a conversion comes between
    attribute: Optional[str]  # noqa: UP045
    curve: Curve
    # The range copied, whose low end goes at the time asked
    low: float
    high: float
    # The keys, one row of `Keys.arrays` each
    rows: list


# The curves copied of each node or curve named
Copied = List[List[Clip]]


def select_key(
    wiring: Wiring, selected: SelectedKeys, args: tuple[Any, ...], flags: dict[str, Any]
) -> int:
    """Select keys, or `addTo`, `toggle` or `remove` them. Returns how many
    curves had some of the keys picked, or lost what was selected."""
    handled = ("addTo", "toggle", "remove", "replace", "clear", "keyframe")
    places = ("time", "float", "index", "attribute", "shape")
    check_flags("selectKey", flags, (*handled, *places))
    before = len(selected.curves())
    if flags.get("clear"):
        selected.clear()
        return before
    picked = []
    for curve in curves_named(wiring, args, flags):
        places = _picked(curve, flags)
        if places:
            picked.append((curve.node, places))
    changing = flags.get("addTo") or flags.get("toggle") or flags.get("remove")
    if not changing:
        selected.clear()
    for node, places in picked:
        held = selected.of(node)
        chosen = set(places)
        others = [place for place in held if place not in chosen]
        if flags.get("addTo") or not changing:
            selected.set(node, sorted(others + places))
        elif flags.get("remove"):
            selected.set(node, others)
        else:
            # A curve toggled goes after the others
            selected.set(node, [])
            before_it = set(held)
            missing = [place for place in places if place not in before_it]
            selected.set(node, sorted(others + missing))
    if flags.get("remove") or not (changing or picked):
        return before
    return len(picked)


def copied(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Copied:
    """The keys picked of the curves named. With `option` `curve` a key goes
    in at each end of the range, which keeps the shape of the curve."""
    found: dict[int, list[Clip]] = {}
    old = maya_year(wiring.names.scene.version) <= 2022
    for word in strings(args):
        rest = word.partition(".")[2]
        for node in nodes_named(wiring.names, word):
            name = wiring.names.name(node)
            single = f"{name}.{rest}" if rest else name
            curves = curves_named(wiring, (single,), flags, True)
            if not curves and old:
                # Maya 2022 passes over the nodes with no curve to copy
                continue
            own = found.setdefault(id(node), [])
            for curve in curves:
                clip = _clip(wiring, curve, flags)
                if clip is not None:
                    own.append(clip)
    return list(found.values())


def _clip(wiring: Wiring, curve: Curve, flags: dict[str, Any]) -> Clip | None:
    keys = Keys(curve.node)
    span = keys.curve.span(flags)
    if span is None or not keys.inputs:
        return None
    if flags.get("option") == "curve":
        low, high = _slice(keys, span, flags)
        picked = [i for i, given in enumerate(keys.inputs) if low <= given <= high]
        if not picked and high < keys.inputs[0]:
            return None
    else:
        picked = keys.picked(flags)
        if not picked:
            return None
        low, high = keys.inputs[picked[0]], keys.inputs[picked[-1]]
        if len(picked) < len(keys.inputs):
            # Maya fixes the tangents at the ends of the part copied
            _fix_start(keys, picked[0])
            keys.codes[picked[-1]][0] = _FIXED
        if not (flags.get("index") is not None or math.isinf(span[0])):
            low = span[0]
        if not (flags.get("index") is not None or math.isinf(span[1])):
            high = span[1]
    rows = list(zip(*keys.arrays()))
    kept = [rows[index] for index in picked]
    return Clip(_driven(wiring, curve.node), curve, low, high, kept)


def _slice(
    keys: Keys, span: tuple[float, float], flags: dict[str, Any]
) -> tuple[float, float]:
    """Put a key at each end of the range to copy, an open end is the first
    or the last key."""
    low, high = span
    if flags.get("index") is not None or flags.get("selected"):
        picked = keys.picked(flags)
        low, high = keys.inputs[picked[0]], keys.inputs[picked[-1]]
    whole = keys.curve
    if high < keys.inputs[0] or (low == high and low not in keys.inputs):
        return low, high
    if not math.isinf(low):
        after = bisect_left(keys.inputs, low)
        last = len(keys.inputs) - 1
        if low in keys.inputs:
            stepnext = keys.codes[after][1] == _CODES["stepnext"]
            if stepnext and after == last and high > low:
                raise NotImplementedError(f"copyKey from {low}, the last key")
            _fix_start(keys, after)
            if high == low or after == last:
                keys.codes[after][0] = _FIXED
            # The part copied starts there before a key goes in at its end
            keys.remove(list(range(after)))
        elif after and after <= last:
            _fix_start(keys, after - 1)
        keys.renew()
        if _insert(keys, low, whole):
            keys.renew()
    if high in keys.inputs:
        keys.codes[keys.inputs.index(high)][0] = _FIXED
    elif not math.isinf(high):
        _insert(keys, high, whole)
        keys.renew()
    return max(low, keys.inputs[0]), min(high, keys.inputs[-1])


def _fix_start(keys: Keys, index: int) -> None:
    """Fix the tangent out of the key a copy starts at, or starts after. A
    step stays."""
    if keys.codes[index][1] != _CODES["step"]:
        keys.codes[index][1] = _FIXED


def _driven(wiring: Wiring, curve: Node) -> str | None:
    """The plug a curve drives, None when no plug of a node is known to."""
    for destination in wiring.ends(curve)[1]:
        node = destination.node
        between = (*CONVERSIONS, "pairBlend", "blendWeighted")
        if node.type in between or is_a(node, "animBlendNodeBase"):
            return None
        return long_name(node, instanced(destination))
    return None


def copy_key(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Copied:
    """What `copyKey` puts in the clipboard."""
    check_flags(
        "copyKey", flags, (*_PICKING, "option", "controlPoints", "shape", "hierarchy")
    )
    if flags.get("hierarchy") not in (None, "none"):
        raise NotImplementedError(f"copyKey -hierarchy {flags['hierarchy']}")
    if flags.get("option") not in (None, "keys", "curve"):
        raise RuntimeError("Not a recognized option")
    if _keys_only("copyKey", flags):
        return []
    return copied(wiring, args, flags)


class _Target(NamedTuple):
    """A node to paste on, with the plugs named, or none to take the names of
    the plugs copied."""

    node: Any
    plugs: Any


def paste_key(
    names: Names,
    wiring: Callable[[], Wiring],
    copied: Copied,
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> int:
    """Paste what was copied on curves, plugs and nodes. Plugs with no curve
    get one. Returns how many plugs were pasted on."""
    check_flags(
        "pasteKey",
        flags,
        (
            "option",
            "time",
            "attribute",
            "timeOffset",
            "valueOffset",
            "copies",
            "connect",
        ),
    )
    targets = _targets(names, strings(args), flags)
    option = flags.get("option") or "insert"
    if option not in _PASTE_OPTIONS:
        raise RuntimeError("Not a recognized option")
    span = None if flags.get("time") is None else key_range(flags["time"])
    ranged = option in ("replace", "scaleInsert")
    if span is not None and ranged and span[0] == span[1]:
        raise RuntimeError("time range required by given option")
    connected = ("insert", "replace", "replaceCompletely")
    if flags.get("connect") and option not in connected:
        raise RuntimeError("'connect' not valid for given option")
    if option not in ("insert", "merge", "replace", "replaceCompletely"):
        raise NotImplementedError(f"pasteKey -option {option}")
    if span is not None and option != "replace" and span[0] != span[1]:
        raise RuntimeError("time ranges not valid with given option")
    if not any(copied):
        raise RuntimeError("Nothing to paste from")
    if span is not None:
        # The curves copied keep their places from one another
        clips = [clip for own in copied for clip in own]
        low = min(clip.low for clip in clips)
        high = max(clip.high for clip in clips)
        copied = [[clip._replace(low=low, high=high) for clip in own] for own in copied]
    pasting = []
    skipped = []
    for plug, clip in _pairs(names, targets, copied):
        if isinstance(plug, Curve):
            curve = plug
        else:
            if locked(wiring(), plug):
                skipped.append(plug)
                continue
            keyed = key_plug(wiring(), plug)
            if keyed is not plug:
                raise NotImplementedError(f"pasteKey on {plug}, which is blended")
            found = wiring().into(plug)
            if found is None:
                pasting.append((plug, None, clip))
                continue
            if not is_a(found[1].node, "animCurve"):
                # Maya leaves a plug that something else drives
                skipped.append(plug)
                continue
            curve = Curve(found[1].node)
        pasting.append((None, curve, clip))
    if skipped and not pasting:
        raise RuntimeError("Nothing to paste to")
    # A copy between two keys holds none, Maya then pastes nothing
    pasting = [row for row in pasting if row[2].rows]
    for plug, curve, clip in pasting:
        # Refused before a curve changes
        _check(wiring(), plug, curve, clip)
    for plug, curve, clip in pasting:
        found = None if plug is None else wiring().into(plug)
        if curve is not None:
            node = curve.node
        elif found is not None:
            # A plug named twice has a curve by then
            node = found[1].node
        else:
            assert plug is not None  # one of the two is given
            node = _new_curve(names, wiring, plug, True)
            if clip.curve.weighted:
                node.attr("wgt")._write(True)
            for name, kind in (("pre", clip.curve.pre), ("pst", clip.curve.post)):
                if kind != "constant":
                    node.attr(name).value = _INFINITY_CODES[kind]
        keys = Keys(node)
        _paste(keys, clip, option, span, flags)
        keys.write(wiring())
    return len(pasting)


def _targets(names: Names, words: list[str], flags: dict[str, Any]) -> list[_Target]:
    found = []
    bare: dict[int, bool] = {}
    for word in words:
        attribute = word.partition(".")[2]
        for node in nodes_named(names, word):
            plugs = None
            if is_a(node, "animCurve") and not attribute:
                plugs = [Curve(node)]
            elif attribute or flags.get("attribute") is not None:
                name = names.name(node)
                single = f"{name}.{attribute}" if attribute else name
                plugs = plugs_of(names, [single], flags)
            if id(node) in bare and (plugs is None or bare[id(node)]):
                raise NotImplementedError(f"pasteKey on {word}, named twice")
            bare[id(node)] = plugs is None
            found.append(_Target(node, plugs))
    if len(set(bare.values())) > 1:
        raise NotImplementedError("pasteKey on nodes and plugs at once")
    if flags.get("attribute") is not None and not any(one.plugs for one in found):
        raise RuntimeError("Nothing to paste to")
    return found


def _pairs(
    names: Names, targets: list[_Target], copied: Copied
) -> list[tuple[Any, Clip]]:
    """What to paste on, with the keys each takes. The nodes copied go to the
    nodes named in order, a single one to all of them. Plugs named take the
    curves copied one after the other, those of a single node over again, but
    for Maya 2025 a plug takes the only one of its name."""
    year = maya_year(names.scene.version)
    line: list[Clip | None] = []
    for own in copied:
        line += own or [None]
    several = len(line) > 1
    named: dict[str | None, Clip] = {}
    if several and year >= 2025:
        attributes = [clip.attribute for clip in line if clip is not None]
        for clip in line:
            if clip is not None and attributes.count(clip.attribute) == 1:
                named[clip.attribute] = clip
    found: list[tuple[Any, Clip]] = []
    placed = 0
    for place, target in enumerate(targets):
        if target.plugs is None:
            if len(copied) > 1 and place >= len(copied):
                continue
            for clip in copied[0] if len(copied) == 1 else copied[place]:
                if clip.attribute is None:
                    raise NotImplementedError(
                        f"pasteKey of {clip.curve.name}, which no plug names"
                    )
                if has_attribute(target.node, clip.attribute):
                    found.append((target.node.attr(clip.attribute), clip))
            continue
        if several and any(isinstance(plug, Curve) for plug in target.plugs):
            raise NotImplementedError("pasteKey of several curves on one")
        if several and 2022 < year < 2025:
            raise NotImplementedError("pasteKey of several curves on plugs")
        for plug in target.plugs:
            if placed == len(line) and len(copied) > 1:
                return found
            taken = named.get(long_name(plug.node, plug.name)) if named else None
            if taken is None:
                taken = line[placed % len(line)]
                placed += 1
            if taken is not None:
                found.append((plug, taken))
    return found


def _check(
    wiring: Wiring, plug: Attribute | None, curve: Curve | None, clip: Clip
) -> None:
    """Refuse the pastes whose tangents Maya changes in a way not known."""
    if not clip.curve.timed or not (curve is None or curve.timed):
        raise NotImplementedError("pasteKey of driven keys")
    if curve is not None and curve.node.is_referenced:
        raise NotImplementedError(f"pasteKey on {curve.name}, a referenced curve")
    if curve is not None and wiring.selected_keys.of(curve.node):
        raise NotImplementedError(f"pasteKey on {curve.name}, with keys selected")
    if curve is None:
        assert plug is not None  # a curve or a plug
        spec = plug.spec
        kind = spec.kind if spec is not None else None
        size = plug.node.scene.units.size(kind) if kind in ("linear", "angle") else 1.0
        weighted = clip.curve.weighted
    else:
        size, weighted = curve.size, curve.weighted
        if curve.of_time or clip.curve.of_time:
            raise NotImplementedError("pasteKey of keys that give a time")
    fixed = any(_FIXED in codes for _, _, codes, *_ in clip.rows)
    if fixed and (size != clip.curve.size or weighted != clip.curve.weighted):
        raise NotImplementedError("pasteKey of fixed tangents on another kind of curve")


def _paste(
    keys: Keys,
    clip: Clip,
    option: str,
    span: tuple[float, float] | None,
    flags: dict[str, Any],
) -> None:
    """Put the keys copied among those of a curve, the start of the range
    copied at the time asked, or where it was."""
    # Pasted where they were, the keys count and not the range
    low, high = clip.rows[0][0], clip.rows[-1][0]
    if span is not None:
        low, high = clip.low, clip.high
    start = low if span is None else span[0]
    offset = float(flags.get("timeOffset") or 0.0)
    lift = float(flags.get("valueOffset") or 0.0)
    copies = int(flags.get("copies", 1))
    # A copy starts where the one before ends
    step = high - low + offset
    # With `connect` the first value pasted is the one the curve has there,
    # and a copy goes on from the one before
    rise = 0.0
    if flags.get("connect"):
        if keys.inputs and option != "replaceCompletely":
            curve = keys.curve
            first = start + clip.rows[0][0] - low
            lift += curve.value(first / curve.fps) / curve.size - clip.rows[0][1]
        rise = clip.rows[-1][1] - clip.rows[0][1]
    size = keys.node.scene.units.size("time")
    # By the tick each key lands on, one pasted takes the place of another
    placed = {}
    begin = round_half_away((start + offset) * size)
    for row in zip(*keys.arrays()):
        time = row[0]
        if option == "replaceCompletely":
            continue
        if option == "replace":
            first, last = span or (low, high)
            if first + offset <= time <= last + offset:
                continue
        if option == "insert" and round_half_away(time * size) >= begin:
            if round_half_away(time * size) == begin:
                # The part copied takes the place of a key at its start
                continue
            time += step * copies
        placed[round_half_away(time * size)] = (time, *row[1:])
    pasted = {}
    for number in range(copies):
        for time, value, codes, *others in clip.rows:
            time += start - low + offset + step * number
            # A key pasted is a new one
            others[-1] = -1
            row = (time, value + lift + rise * number, list(codes), *others)
            tick = round_half_away(time * size)
            if option != "insert" or tick not in pasted:
                pasted[tick] = row
    placed.update(pasted)
    rows = [placed[tick] for tick in sorted(placed)]
    for array, column in zip(keys.arrays(), zip(*rows)):
        array[:] = column
    # Maya works out every tangent again
    keys.touch(list(range(len(rows))))
