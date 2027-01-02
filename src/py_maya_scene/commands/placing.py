"""What `xform`, `move`, `rotate` and `scale` do with the nodes, the pivots and
the components they are given."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import geometry_edits, transforms
from .boxes import centered_pivots, transform_box
from .component_sets import members_for
from .components import is_component, positions
from .flags import strings

if TYPE_CHECKING:
    from .connections import Wiring
    from .selection import Selection


def _named(wiring: Wiring, selection: Selection, words: list[str]) -> list[str]:
    """The nodes and components words stand for. A set stands for its
    members, one that is selected for nothing, and an empty set for the
    selection."""
    return members_for(wiring, words) or selection.texts(wiring.names)


def xform(
    wiring: Wiring, selection: Selection, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    names = wiring.names
    flags = _spaces(flags)
    words = _named(wiring, selection, strings(args))
    world = bool(flags.get("worldSpace"))
    pivots = [transforms.pivot_named(names, word) for word in words]
    points = [word for word in words if is_component(names, word)]
    if points or any(pivots):
        asked = set(flags) - {"query", "worldSpace", "objectSpace", "absolute"}
        if not flags.get("query") and asked <= {"translation", "relative"}:
            if any(pivots) or len(points) != len(words) or "translation" not in flags:
                raise NotImplementedError(f"xform of the component {words}")
            spaces = {"worldSpace" if world else "objectSpace": True}
            spaces["relative"] = bool(flags.get("relative"))
            numbers = [float(number) for number in flags["translation"]]
            for change in geometry_edits.transform_points(
                "move", wiring, numbers, points, spaces
            ):
                change()
            return None
        if len(words) > 1 or not flags.get("query") or asked != {"translation"}:
            raise NotImplementedError(f"xform of the component {words}")
        if pivots[0] is not None:
            found = transforms.pivot_place(wiring, *pivots[0], world)
        else:
            found = positions(wiring, points[0], world)
        linear = names.scene.units.size("linear")
        return [number / linear for number in found]
    words = transforms.transforms_of(wiring, words)
    if flags.get("query"):
        if not words:
            raise RuntimeError("No valid objects supplied to 'xform' command.")
        if len(words) > 1:
            raise RuntimeError("Only one object allowed for a query.")
        if flags.get("boundingBox"):
            node, path = names.one(words[0])
            return transform_box(wiring, node, path, world)
        return transforms.xform(wiring, (words[0],), flags)
    on_points = bool(flags.get("centerPivotsOnComponents"))
    centered = bool(flags.get("centerPivots")) or on_points
    if centered and len(flags) > 1:
        raise NotImplementedError("xform centerPivots with other flags")
    transforms.check_xform(wiring, words, flags)
    for word in words:
        given = flags
        if centered:
            node, path = names.one(word)
            given = centered_pivots(wiring, node, path, on_points)
        transforms.xform(wiring, (word,), given)
    return None


def _spaces(flags: dict[str, Any]) -> dict[str, Any]:
    """The flags with no `relative` when `absolute` is asked too."""
    if not flags.get("absolute") or flags.get("query"):
        return flags
    return {flag: value for flag, value in flags.items() if flag != "relative"}


def _filled(command: str, numbers: list[float], flags: dict[str, Any]) -> list[float]:
    """The three numbers, the first ones given at the axes asked in order.
    The others get the number that changes nothing in a relative edit."""
    axes = [axis for axis, letter in enumerate("XYZ") if flags.get(command + letter)]
    found = [1.0 if command == "scale" else 0.0] * 3
    for axis, number in zip(axes or range(3), numbers):
        found[axis] = number
    return found


def _points_last(command: str, words: list[str], points: list[str]) -> bool:
    """Whether a command changes points once the nodes are changed. `move`
    takes the points from where the nodes have put them, `rotate` goes by
    the last place each word has."""
    if command != "rotate" or len(points) == len(words):
        return command == "move"
    ordered = [word in points for word in reversed(words)]
    after = ordered[0]
    turns = [on_points == after for on_points in ordered]
    if turns != sorted(turns, reverse=True):
        raise NotImplementedError("rotate of points before and after a node")
    return after


def change(
    command: str,
    wiring: Wiring,
    selection: Selection,
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """Move, turn or scale transforms and the points named as components."""
    names = wiring.names
    flags = _spaces(flags)
    numbers = [arg for arg in args if isinstance(arg, float)]
    words = _named(wiring, selection, strings(args[len(numbers) :]))
    numbers = _filled(command, numbers, flags)
    points, others, pivots = [], [], []
    for word in words:
        pivot = transforms.pivot_named(names, word)
        if pivot is not None:
            pivots.append(pivot)
        elif is_component(names, word):
            points.append(word)
        else:
            others.append(word)
    if pivots and command != "move":
        raise NotImplementedError(f"{command} of a pivot")
    after = bool(points) and _points_last(command, words, points)
    changes = []
    if points:
        # Points that are refused are refused before a transform changes
        changes = geometry_edits.transform_points(
            command, wiring, numbers, points, flags
        )
    world = command == "scale" and flags.get("worldSpace")
    if others and world and len(set(numbers)) > 1:
        geometry_edits.scale_under(wiring, numbers, others, flags, changes)
        return
    if others or not words:
        # With no node left, the flags are still checked
        if command == "move":
            transforms.move(wiring, numbers, others, flags)
        else:
            transforms.turn_or_scale(command, wiring, numbers, others, flags)
    if others and after:
        changes = geometry_edits.transform_points(
            command, wiring, numbers, points, flags
        )
    for apply in changes:
        apply()
    if pivots:
        transforms.move_pivots(wiring, numbers, pivots, flags)
