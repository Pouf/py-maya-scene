"""Scene units, their names in each format and their size in Maya's internal
units, centimetres, radians and ticks."""

from __future__ import annotations

import math
import re
from typing import NamedTuple

TICKS_PER_SECOND = 141120000

# Short name, as `.mb` and `currentUnit -q` give it > long name, as `.ma` writes it
LINEAR_NAMES = {
    "mm": "millimeter",
    "cm": "centimeter",
    "m": "meter",
    "km": "kilometer",
    "in": "inch",
    "ft": "foot",
    "yd": "yard",
    "mi": "mile",
}
ANGLE_NAMES = {"deg": "degree", "rad": "radian"}

_CENTIMETRES = {
    "mm": 0.1,
    "cm": 1.0,
    "m": 100.0,
    "km": 100000.0,
    "in": 2.54,
    "ft": 30.48,
    "yd": 91.44,
    "mi": 160934.4,
}
_RADIANS = {"deg": math.pi / 180, "rad": 1.0}
# Number kinds held in centimetres and in radians
_LINEAR_KINDS = frozenset(("linear", "flinear"))
_ANGLE_KINDS = frozenset(("angle", "fangle"))
# Frames per second of the named time units, other ones are `<N>fps`
_FPS = {
    "game": 15.0,
    "film": 24.0,
    "pal": 25.0,
    "ntsc": 30.0,
    "show": 48.0,
    "palf": 50.0,
    "ntscf": 60.0,
    "sec": 1.0,
    "millisec": 1000.0,
    "min": 1 / 60,
    "hour": 1 / 3600,
    "29.97df": 30000 / 1001,
}
# Rates Maya names `<N>fps`, `2fps` to `48000fps`, `23.976fps`
_RATE = re.compile(r"([0-9]+(?:\.[0-9]+)?)fps")


# The parts of a degree `convertUnit` knows, minutes and seconds of arc
_ARCS = {"min": math.pi / 10800, "sec": math.pi / 648000}


def unit_size(name: str) -> tuple[str, float] | None:
    """The kind of a unit of length or angle, `linear` or `angle`, and its
    size in centimetres or radians, None for another word."""
    short = short_unit_name(name)
    if short in _CENTIMETRES:
        return "linear", _CENTIMETRES[short]
    for table in (_RADIANS, _ARCS):
        if short in table:
            return "angle", table[short]
    return None


def short_unit_name(name: str) -> str:
    """The short name of a linear or angle unit given by either name (`meter` > `m`)."""
    for names in (LINEAR_NAMES, ANGLE_NAMES):
        for short, long in names.items():
            if name == long:
                return short
    return name


# A number with the unit it carries, as flags take it
_MEASURED = re.compile(r"([-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[-+]?[0-9]+)?)([a-z]*)")


def measured(units: Units, text: str, kind: str) -> float | None:
    """`text` (`5cm`, `1sec` or a plain number) in scene units, `kind` being
    `linear`, `angle` or `time`, None when it is no such measure."""
    match = _MEASURED.fullmatch(text)
    if match is None:
        return None
    number, unit = float(match.group(1)), match.group(2)
    if not unit:
        return number
    if kind == "time":
        if unit not in _FPS:
            return None
        return number / _FPS[unit] * frames_per_second(units.time)
    size = unit_size(unit)
    if size is None or size[0] != kind:
        return None
    return number * size[1] / units.size(kind)


def scene_value(value: float, kind: str | None, size: float) -> float:
    """`value` from internal units to the scene's, `size` being `Units.size(kind)`.
    Maya multiplies lengths and angles by the inverse of their unit, which can
    differ from a division in the last bit, and divides times."""
    if kind == "time":
        return value / size
    return value * (1 / size)


# Conversion nodes count time in these ticks a second
CONVERSION_TICKS = 6000


def round_half_away(number: float) -> int:
    """`number` rounded as Maya rounds it to a whole number, a half away
    from zero."""
    return int(math.copysign(math.floor(abs(number) + 0.5), number))


def frames_per_second(time_unit: str) -> float:
    """Frames per second of a time unit (`film`, `23.976fps`)."""
    if time_unit in _FPS:
        return _FPS[time_unit]
    match = _RATE.fullmatch(time_unit)
    rate = float(match.group(1)) if match else 0.0
    if not 0 < rate < math.inf:
        raise ValueError(f"unknown time unit {time_unit!r}")
    # Fractional rates are the NTSC ones, a whole rate times 1000/1001
    whole = round(rate * 1.001)
    if rate != whole and abs(whole * 1000 / 1001 - rate) < 0.001:
        return whole * 1000 / 1001
    return rate


class Units(NamedTuple):
    """The units of a scene, by short name (`cm`, `deg`, `film`)."""

    linear: str = "cm"
    angle: str = "deg"
    time: str = "film"

    @property
    def centimetres(self) -> float:
        """Centimetres per linear unit."""
        if self.linear not in _CENTIMETRES:
            raise ValueError(f"unknown linear unit {self.linear!r}")
        return _CENTIMETRES[self.linear]

    @property
    def radians(self) -> float:
        """Radians per angle unit."""
        if self.angle not in _RADIANS:
            raise ValueError(f"unknown angle unit {self.angle!r}")
        return _RADIANS[self.angle]

    @property
    def ticks_per_frame(self) -> float:
        return TICKS_PER_SECOND / frames_per_second(self.time)

    def check(self) -> None:
        """`ValueError` for a unit Maya does not have."""
        for kind in ("linear", "angle", "time"):
            self.size(kind)

    def size(self, kind: str | None) -> float:
        """Internal units (centimetres, radians, ticks) per scene unit of a
        number of `kind`, 1 for kinds with no unit."""
        if kind in _LINEAR_KINDS:
            return self.centimetres
        if kind in _ANGLE_KINDS:
            return self.radians
        if kind == "time":
            return self.ticks_per_frame
        return 1.0

    def conversion_size(self, kind: str | None) -> float:
        """`size` as conversion nodes count it, a time in `CONVERSION_TICKS`."""
        size = self.size(kind)
        if kind == "time":
            size *= CONVERSION_TICKS / TICKS_PER_SECOND
        return size
