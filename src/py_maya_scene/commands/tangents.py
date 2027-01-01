"""How Maya turns and grows the tangents of a key, those of a locked key
together. It works with 32 bit floats, which decide what happens to a tangent
taken past upright. Measured in Maya 2025."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, NamedTuple, Tuple

from ..binary.scene_chunks import float32

if TYPE_CHECKING:
    from .curves import Curve

# In seconds and in the internal units of the curve
Tangent = Tuple[float, float]

# The least length in seconds the tangents of a locked key keep
_LEAST = 0.005 - 1.12e-10
# The least weight a tangent is given
_LEAST_WEIGHT = 0.005
_UPRIGHT = math.pi / 2
# What Maya takes for no difference in an angle and in a length
_SAME_ANGLE = 1e-5
_SAME_LENGTH = 1e-10


class Asked(NamedTuple):
    """What `keyTangent` asks of one side of a key, the angle in radians."""

    angle: float | None
    weight: float | None


def _scales(curve: Curve) -> tuple[float, float]:
    """The frames in a second and the scene's units in an internal one."""
    return float32(curve.fps), float32(1.0 / curve.size)


def _angle(tangent: Tangent, ratio: float) -> float:
    x, y = tangent
    if not x:
        return math.copysign(_UPRIGHT, y) if y else _UPRIGHT
    return math.atan((y / ratio) / x)


def _length(tangent: Tangent, ratio: float) -> float:
    return math.hypot(tangent[0], tangent[1] / ratio)


def _set(curve: Curve, x: float, y: float) -> Tangent:
    """A tangent as a curve holds it, one long unless the curve is
    weighted."""
    length = math.hypot(x, y)
    if curve.weighted or not length:
        return x, y
    return x / length, y / length


def given(curve: Curve, now: Tangent, asked: Asked) -> Tangent:
    """A tangent with the angle or the weight asked."""
    across, up = _scales(curve)
    angle, weight = asked
    if angle is None:
        angle = _angle(now, across / up)
    if weight is not None:
        weight = max(float32(weight), _LEAST_WEIGHT)
    elif curve.weighted:
        weight = math.hypot(now[0] * across, now[1] * up) / 3.0
    elif now == (0.0, 0.0):
        # With no length it has no angle
        return now
    else:
        weight = 1.0
    # A tangent never goes back in time, it is cut upright
    x = max(math.cos(angle), 0.0) * weight * 3.0 / across
    y = math.sin(angle) * weight * 3.0 / up
    return _set(curve, x, y)


def _follow(
    curve: Curve, old: Tangent, new: Tangent, other: Tangent
) -> tuple[Tangent, Tangent, bool]:
    """The tangent given and the other one of a locked key, turned and grown
    as much as the first went from `old` to `new`. The last tells whether
    they may, else the first is cut to what the other can follow."""
    across, up = _scales(curve)
    ratio = float32(across / up)
    angle = float32(_angle(new, ratio))
    turned = float32(angle - float32(_angle(old, ratio)))
    turned = float32(turned + float32(_angle(other, ratio)))
    length = _length(new, ratio)
    grown = length - _length(old, ratio) + _length(other, ratio)
    x = float32(math.cos(turned))
    y = float32(float32(math.sin(turned)) * ratio)
    backward = x < 0
    short = curve.weighted and grown <= _LEAST
    grown = abs(grown)
    if backward:
        past = float32(turned - math.copysign(_UPRIGHT, turned))
        if abs(past) > _SAME_ANGLE:
            angle = float32(angle - past)
            new = _aimed(angle, length, ratio)
    if short:
        missing = _LEAST - grown
        if abs(missing) > _SAME_LENGTH:
            new = _aimed(angle, missing + length, ratio)
    return new, (x * grown, y * grown), not (backward or short)


def _aimed(angle: float, length: float, ratio: float) -> Tangent:
    x, y = float32(math.cos(angle)), float32(math.sin(angle))
    return x * length, y * length * ratio


def together(
    curve: Curve, old: Tangent, new: Tangent, other: Tangent
) -> tuple[Tangent, Tangent | None]:
    """The tangents of a locked key once one goes from `old` to `new`, None
    for the other when it stays as it is. Maya cuts the one given to what the
    other can follow, and leaves the other alone when that does not work."""
    cut, followed, fits = _follow(curve, old, new, other)
    if not fits:
        cut = _set(curve, *cut)
        _, followed, fits = _follow(curve, old, cut, other)
        if not fits:
            return new, None
        new = cut
    return new, _set(curve, *followed)
