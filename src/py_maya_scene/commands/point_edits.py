"""The points shapes store, read by `getAttr` and put at new places by the
commands that edit them, measured in Maya 2022 and 2025."""

from __future__ import annotations

import re
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity
from . import attributes, edits
from .attributes import _drivers, _plug, elements_named, locked
from .components import point_indices, point_values
from .flags import check_flags
from .geometry import (
    TWEAKS,
    has_history,
    points_of,
    stored,
    tweaks,
)
from .nodes import having
from .nurbs import repeats
from .transforms import Point

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..storage.base import Geometry
    from .connections import Wiring

# What stores a change worked out before
Change = Callable[[], None]


def points_stored(
    wiring: Wiring,
    shape: Node,
    geometry: Geometry,
    moves: dict[int, list[float]],
    name: str,
    placed: bool = False,
) -> Change:
    """What puts points of a shape at new places in its own space. `name` is
    the edit, for the shapes refused."""
    if isinstance(geometry, geo.Mesh):
        # The tweaks of a mesh go on top of what its history makes
        return partial(_tweak_mesh, wiring, shape, geometry, moves, placed)
    if has_history(wiring, shape):
        return partial(_tweak_points, wiring, shape, geometry, moves)
    kept = shape.attr("cp")
    if kept._element_indices() or _drivers(wiring, kept):
        raise NotImplementedError(f"{name}, which has tweaks")
    if isinstance(geometry, geo.NurbsSurface) and geometry.trim != b"N":
        raise NotImplementedError(f"{name}, which is trimmed")
    moved = _placed_points(geometry, moves)
    return partial(shape.scene._set_geometry, shape, moved)


def _locked_elements(plug: Attribute) -> set[int]:
    """The elements of a multi that are locked on their own."""
    locks = {}
    for record, path in plug._records():
        index = path[0][1]
        # The flags of a record of several elements are those of the multi
        if len(path) == 1 and index is not None and index[0] == index[1]:
            if record.flags.locked is not None:
                locks[index[0]] = record.flags.locked
    return {index for index, locked in locks.items() if locked}


def _held_tweaks(wiring: Wiring, shape: Node) -> set[int]:
    """The vertices whose tweak is locked or connected, which Maya leaves
    where they are."""
    plug = shape.attr("pt")
    held = _locked_elements(plug)
    for driven, _ in _drivers(wiring, plug):
        index = driven._path[0][1]
        if index is not None:
            held.update(range(index[0], index[1] + 1))
    return held


def _tweak_mesh(
    wiring: Wiring,
    shape: Node,
    mesh: geo.Mesh,
    moves: dict[int, list[float]],
    placed: bool = False,
) -> None:
    """Put vertices of a mesh at new places in its own space, in
    centimetres. Maya leaves the vertices as they are and stores the moves
    as tweaks in 32 bit floats, the tweak a vertex had plus the move from
    where it was, or with `placed` the new place minus the vertex."""
    plug = shape.attr("pt")
    if plug.locked:
        return
    single = float32_or_infinity
    linear = shape.scene.units.size("linear")
    had = tweaks(shape)
    held = _held_tweaks(wiring, shape)
    moves = {index: place for index, place in moves.items() if index not in held}
    if not moves:
        return
    for index, place in moves.items():
        tweak = list(had.get(index, (0.0, 0.0, 0.0)))
        for axis, new in enumerate(place):
            vertex = single(mesh.points[index * 3 + axis])
            if placed:
                moved = single(single(new) - vertex)
            else:
                was = single(tweak[axis] * linear)
                moved = single(was + single(new - single(vertex + was)))
            tweak[axis] = moved / linear
        had[index] = (tweak[0], tweak[1], tweak[2])
    if shape.is_referenced:
        # An edit for each tweak
        for index in sorted(had):
            shape.attr(f"pt[{index}]")._write(had[index], kept=True)
        return
    write_tweaks(plug, had)


def write_tweaks(plug: Attribute, found: dict[int, Point]) -> None:
    """Write the tweaks of a shape up to the last one, at zero for a point
    with none. Those locked stay so."""
    at_rest = (0.0, 0.0, 0.0)
    held = _locked_elements(plug)
    plug._replace_elements(
        [found.get(index, at_rest) for index in range(max(found) + 1)]
    )
    for index in sorted(held):
        plug.node.attr(f"{plug.name}[{index}]").locked = True


def _tweak_points(
    wiring: Wiring, shape: Node, geometry: Geometry, moves: dict[int, list[float]]
) -> None:
    """Put points of a curve, a surface or a lattice with history at new
    places in its own space, in centimetres, as tweaks on top of what the
    history makes."""
    linear = shape.scene.units.size("linear")
    places = points_of(wiring, shape, geometry)
    had = tweaks(shape)
    for index, new in moves.items():
        tweak = list(had.get(index, (0.0, 0.0, 0.0)))
        for axis in range(3):
            tweak[axis] += (new[axis] - places[index][axis]) / linear
        had[index] = (tweak[0], tweak[1], tweak[2])
    write_tweaks(shape.attr("cp"), had)


def _placed_points(
    geometry: geo.NurbsCurve | geo.NurbsSurface | geo.Lattice,
    moves: dict[int, list[float]],
) -> Geometry:
    """A curve, a surface or a lattice with points at new places."""
    values = list(geometry.points)
    if isinstance(geometry, geo.Lattice):
        for index, moved in moves.items():
            values[index * 4 : index * 4 + 3] = moved
        return geometry._replace(points=values)
    size = geometry.dimension + geometry.rational
    for index, moved in moves.items():
        if geometry.dimension == 2 and abs(moved[2]) > 1e-12:
            raise NotImplementedError("a flat curve that leaves its plane")
        for target in repeats(geometry, index):
            start = target * size
            values[start : start + geometry.dimension] = moved[: geometry.dimension]
    return geometry._replace(points=values)


_NAMES_POINTS = re.compile(r"\.(pnts|pt|controlPoints|cp)\[[^.]*(\.\w+)?$")


def _of_each_node(wiring: Wiring, word: str, flags: dict[str, Any]) -> list[Any] | None:
    """What `getAttr` gives of the elements a word names in several nodes, the
    last node first, as Maya takes a pattern. None for those of one node."""
    node_name, _, rest = word.partition(".")
    multi, bracket, _ = rest.partition("[")
    counted = flags.get("size") or flags.get("multiIndices")
    points = multi in ("cp", "controlPoints", "vt", "vrts")
    if not bracket and not (points and counted):
        return None
    nodes = having(wiring.names, node_name, multi)
    if len(nodes) < 2:
        return None
    if bracket and flags.get("multiIndices"):
        return []
    found: list[Any] = []
    for _, path in reversed(nodes):
        try:
            value = get_attr(wiring, (f"{path}.{rest}",), flags)
        except (RuntimeError, ValueError):
            # A node without these elements is passed over
            continue
        found += value if isinstance(value, list) else [value]
    if not found:
        raise ValueError(f"No object matches name: {word}")
    return found


def get_attr(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """`getAttr`, of the points of a shape and how many it has too."""
    if len(args) == 1 and isinstance(args[0], str):
        several = _of_each_node(wiring, args[0], flags)
        if several is not None:
            return several or None
        found = None
        if not flags:
            found = point_values(wiring, args[0])
        elif len(flags) == 1 and (flags.get("size") or flags.get("multiIndices")):
            found = point_indices(wiring, args[0], bool(flags.get("size")))
        if found is not None:
            return found
        if flags and not flags.get("multiIndices") and args[0].endswith("[*]"):
            word = args[0][: -len("[*]")]
            indices = point_indices(wiring, word, False)
            if isinstance(indices, list):
                words = [f"{word}[{index}]" for index in indices]
                return [get_attr(wiring, (word,), flags) for word in words]
    return attributes.get_attr(wiring, args, flags)


def set_attr(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """`setAttr`, of the points of a shape or of their coordinates too. A
    curve, a surface or a lattice that stores its points moves them, a mesh
    and a shape with history keep tweaks."""
    points = None
    if len(args) > 1 and isinstance(args[0], str) and _NAMES_POINTS.search(args[0]):
        try:
            words = elements_named(wiring, args[0]) or [args[0]]
            points = [_plug(wiring.names, word) for word in words]
        except (TypeError, ValueError):
            # `edits.set_attr` raises Maya's error for the name
            points = []
        for plug in points:
            if TWEAKS.get(plug.node.type) != plug._path[0][0]:
                points = None
                break
    if not points:
        edits.set_attr(wiring, args, flags)
        return
    check_flags("setAttr", flags, ("edit", "size", "type"))
    values = args[1:]
    size = 3 if len(points[0]._path) == 1 else 1
    if len(values) != size * len(points):
        raise NotImplementedError(f"setAttr on {args[0]} with {len(values)} numbers")
    # The numbers given each shape, by point then by axis
    moved: dict[int, tuple[Attribute, dict[int, dict[int, float]]]] = {}
    for place, plug in enumerate(points):
        given = values[place * size : (place + 1) * size]
        value = edits._numbers(plug, args[0], given, False)
        index = plug._path[0][1]
        if plug.node.is_referenced or index is None or index[0] != index[1]:
            raise NotImplementedError(f"setAttr on {plug}")
        if locked(wiring, plug) or _drivers(wiring, plug):
            raise NotImplementedError(
                f"setAttr on {plug}, which is locked or connected"
            )
        multi = plug.node.attr(plug._path[0][0])
        _, numbers = moved.setdefault(id(plug.node), (multi, {}))
        axes = numbers.setdefault(index[0], {})
        if size == 3:
            axes.update(enumerate(value))
        elif multi.spec is not None:
            axes[multi.spec.children.index(plug._path[1][0])] = value
    for multi, numbers in moved.values():
        _set_points(wiring, multi, numbers)


def _set_points(
    wiring: Wiring, multi: Attribute, numbers: dict[int, dict[int, float]]
) -> None:
    """Give points of a shape coordinates in the scene's unit, the others
    kept."""
    shape = multi.node
    if shape.type != "mesh" and not has_history(wiring, shape):
        geometry = stored(wiring, shape)
        found = points_of(wiring, shape, geometry)
        name = f"setAttr on {multi}"
        if max(numbers) >= len(found):
            raise NotImplementedError(f"{name}, past its points")
        linear = shape.scene.units.size("linear")
        places = {}
        for index, axes in numbers.items():
            places[index] = list(found[index])
            for axis, number in axes.items():
                places[index][axis] = number * linear
        points_stored(wiring, shape, geometry, places, name)()
        return
    had = tweaks(shape)
    for index, axes in numbers.items():
        tweak = list(had.get(index, (0.0, 0.0, 0.0)))
        for axis, number in axes.items():
            tweak[axis] = number
        had[index] = (tweak[0], tweak[1], tweak[2])
    write_tweaks(multi, had)
