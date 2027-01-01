"""The geometry that nodes which make a shape give."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Callable, NamedTuple

from ..resolvers.file_attributes import maya_year
from . import primitives, round_primitives
from .nodes import has_attribute

if TYPE_CHECKING:
    from ..models.node import Node
    from ..storage.base import Geometry
    from .connections import Wiring


class Created(NamedTuple):
    """The geometry nodes give a shape, and the component tags of a mesh."""

    geometry: Geometry
    tags: list[primitives.Tag]


def created(wiring: Wiring, node: Node) -> Created | None:
    """What a creator node with nothing connected into it gives, None for
    one this library cannot make."""
    return wiring.once(node, "created", lambda: _created(wiring, node))


def _created(wiring: Wiring, node: Node) -> Created | None:
    work = _CREATORS.get(node.type)
    if work is None or any(d.node is node for _, _, d in wiring.entries(node)):
        return None
    return work(_Values(node))


class _Values:
    """The values of a creator node, in centimetres and radians."""

    def __init__(self, node: Node) -> None:
        self.node = node
        self.linear = node.scene.units.size("linear")

    def read(self, name: str) -> Any:
        return self.node.attr(name).value

    def size(self, name: str) -> float:
        return self.read(name) * self.linear

    def place(self, name: str) -> tuple[float, float, float]:
        x, y, z = self.read(name)
        return x * self.linear, y * self.linear, z * self.linear

    def turns(self, sweep: str) -> bool:
        """Whether a shape goes all around, fitted to no tolerance."""
        angle = self.read(sweep) * self.node.scene.units.size("angle")
        return abs(angle - 2 * math.pi) <= 1e-9 and not self.read("useTolerance")


def _circle(values: _Values) -> Created | None:
    if not values.turns("sweep"):
        return None
    curve = primitives.circle(
        values.size("radius"),
        primitives.direction(values.read("normal")),
        values.place("center"),
        values.read("sections"),
        values.read("degree"),
    )
    return Created(curve, [])


def _surface_plane(values: _Values) -> Created:
    width = values.size("width")
    surface = primitives.surface_plane(
        width,
        width * values.read("lengthRatio"),
        (values.read("patchesU"), values.read("patchesV")),
        values.read("degree"),
        values.read("axis"),
        values.place("pivot"),
    )
    return Created(surface, [])


def _surface_cylinder(values: _Values) -> Created | None:
    if not values.turns("endSweep") or values.read("startSweep"):
        return None
    surface = primitives.surface_cylinder(
        values.size("radius"),
        values.read("heightRatio"),
        (values.read("sections"), values.read("spans")),
        values.read("degree"),
        values.read("axis"),
        values.place("pivot"),
    )
    return Created(surface, [])


def _round(values: _Values) -> Created | None:
    kind = values.node.type
    year = maya_year(values.node.scene.version)
    if kind == "polyCylinder":
        # Maya 2022 has no such attribute
        round_cap = "roundCapHeightCompensation"
        if has_attribute(values.node, round_cap) and values.read(round_cap):
            return None
        if values.read("createUVs") == 3 and year in (2023, 2024):
            return None
    counts = [values.read(f"subdivisions{way}") for way in ("Axis", "Height")]
    made = round_primitives.SHAPES[kind](
        values.size("radius"),
        values.size("height"),
        (counts[0], counts[1], values.read("sc")),
        values.read("roundCap"),
        values.read("createUVs"),
        primitives.direction(values.read("axis")),
        year,
    )
    return Created(*made)


def _sphere(values: _Values) -> Created | None:
    if values.read("createUVs") not in (0, 1, 2):
        return None
    mesh = primitives.sphere(
        values.size("radius"),
        values.read("subdivisionsAxis"),
        values.read("subdivisionsHeight"),
        primitives.direction(values.read("axis")),
        values.read("createUVs"),
    )
    return Created(mesh, [])


def _cube(values: _Values) -> Created:
    ways = ("Width", "Height", "Depth")
    counts = [values.read(f"subdivisions{way}") for way in ways]
    made = primitives.cube(
        values.size("width"),
        values.size("height"),
        values.size("depth"),
        (counts[0], counts[1], counts[2]),
        primitives.direction(values.read("axis")),
        values.read("createUVs"),
    )
    return Created(*made)


def _plane(values: _Values) -> Created:
    made = primitives.plane(
        values.size("width"),
        values.size("height"),
        values.read("subdivisionsWidth"),
        values.read("subdivisionsHeight"),
        primitives.direction(values.read("axis")),
        values.read("createUVs"),
    )
    return Created(*made)


_CREATORS: dict[str, Callable[[_Values], Created | None]] = {
    "makeNurbCircle": _circle,
    "makeNurbPlane": _surface_plane,
    "makeNurbCylinder": _surface_cylinder,
    "polyCone": _round,
    "polyCube": _cube,
    "polyCylinder": _round,
    "polyPlane": _plane,
    "polySphere": _sphere,
}
