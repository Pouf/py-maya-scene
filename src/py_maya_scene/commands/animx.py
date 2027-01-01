# A Python port of AnimX (github.com/Autodesk/animx) by Autodesk, Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License"); you may not
# use this file except in compliance with the License. You may obtain a copy
# of the License at http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
# WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
# License for the specific language governing permissions and limitations
# under the License.
"""Animation curve evaluation, ported to Python from AnimX
(github.com/Autodesk/animx), which evaluates curves as Maya does.

Changes from AnimX: keys come as a list instead of a curve accessor, times
are 64 bit, the sine, parabolic and log interpolators and the quaternion
evaluation of rotations are left out, and a span is linear when both of its
tangents are.
"""

from __future__ import annotations

import math
from typing import NamedTuple

_EPSILON = 1e-10
_ONE_THIRD = 1.0 / 3.0
# The smallest double that changes 1.0 when added to it
_MACHINE = 2.0**-52


class Key(NamedTuple):
    """A key with its tangents, times in seconds or in the units of the
    curve's input, tangents as Maya gives them, three times the step to the
    control point."""

    time: float
    value: float
    in_x: float
    in_y: float
    out_x: float
    out_y: float
    # `linear`, `step`, `stepnext` or `curve`, how the span after the key goes
    span: str


def _equivalent(a: float, b: float, epsilon: float = _EPSILON) -> bool:
    return abs(a - b) <= epsilon


def evaluate(
    time: float, keys: list[Key], pre: str, post: str, weighted: bool
) -> float:
    """The curve's value at a time. `pre` and `post` are the infinity types,
    `constant`, `linear`, `cycle`, `cycleRelative` or `oscillate`."""
    if not keys:
        return 0.0
    first, last = keys[0], keys[-1]
    if pre != "constant" and time < first.time:
        return _infinity(time, keys, pre, post, True, weighted)
    if post != "constant" and time > last.time:
        return _infinity(time, keys, pre, post, False, weighted)
    if len(keys) == 1:
        return first.value
    index = 0
    while index < len(keys) - 1 and keys[index].time < time:
        index += 1
    following = keys[index]
    if _equivalent(following.time, time) or (following.time < time and index == 0):
        return following.value
    if time >= last.time and index == len(keys) - 1:
        return last.value
    if index == 0:
        return following.value
    previous = keys[index - 1]
    return segment(
        previous.span,
        weighted,
        time,
        previous.time,
        previous.value,
        previous.time + previous.out_x * _ONE_THIRD,
        previous.value + previous.out_y * _ONE_THIRD,
        following.time - following.in_x * _ONE_THIRD,
        following.value - following.in_y * _ONE_THIRD,
        following.time,
        following.value,
    )


def segment(
    span: str,
    weighted: bool,
    time: float,
    start_x: float,
    start_y: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    end_x: float,
    end_y: float,
) -> float:
    """The value of one span at a time between its keys, from its four
    control points."""
    if span == "linear":
        if start_x == end_x:
            return start_y
        t = (time - start_x) / (end_x - start_x)
        return start_y + t * (end_y - start_y)
    if span == "step":
        return start_y
    if span == "stepnext":
        return end_y
    if weighted:
        return _bezier(start_x, start_y, x1, y1, x2, y2, end_x, end_y, time)
    return _hermite(start_x, start_y, x1, y1, x2, y2, end_x, end_y, time)


def _tangent_angle(x: float, y: float) -> float:
    if not _equivalent(x, 0.0):
        return math.atan(y / x)
    if _equivalent(y, 0.0):
        return 0.0
    return math.copysign(math.pi / 2, y)


def _infinity(
    time: float,
    keys: list[Key],
    pre: str,
    post: str,
    before: bool,
    weighted: bool,
) -> float:
    first, last = keys[0], keys[-1]
    length = last.time - first.time
    if length == 0:
        # Maya gives the value of a single key at any time
        return first.value
    if time > last.time:
        ratio = (time - last.time) / length
    else:
        ratio = (time - first.time) / length
    fraction, cycles = math.modf(ratio)
    remainder = abs(fraction)
    factored = length * remainder
    cycles = abs(cycles) + 1
    kind = pre if before else post
    if kind == "linear":
        if before:
            angle = _tangent_angle(first.in_x, first.in_y)
            return first.value - (first.time - time) * math.tan(angle)
        angle = _tangent_angle(last.out_x, last.out_y)
        return last.value + (time - last.time) * math.tan(angle)
    odd = math.modf(cycles / 2)[0] != 0.0
    if kind == "oscillate":
        if before:
            factored = first.time + factored if odd else last.time - factored
        else:
            factored = last.time - factored if odd else first.time + factored
    elif before:
        factored = last.time - factored
    else:
        factored = first.time + factored
    value = evaluate(_tick_time(factored), keys, pre, post, weighted)
    if kind == "cycleRelative":
        rise = last.value - first.value
        value += -cycles * rise if before else cycles * rise
    return value


def _tick_time(time: float) -> float:
    """A time rounded to Maya's ticks, as Maya loses precision on times."""
    ticks = 141120000
    return round(time * ticks) / ticks


def _hermite(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    x3: float,
    y3: float,
    x4: float,
    y4: float,
    time: float,
) -> float:
    dx = x4 - x1
    dy = y4 - y1
    tx0 = x2 - x1
    ty0 = y2 - y1
    tx1 = x4 - x3
    ty1 = y4 - y3
    # A span whose tangents point along it is a line
    epsilon = 2e-7
    if _equivalent(dx * ty0, dy * tx0, abs(epsilon * dx * ty0)) and _equivalent(
        dx * ty1, dy * tx1, abs(epsilon * dx * ty1)
    ):
        a, b, c, d = 0.0, 0.0, dy / dx, y1
    else:
        m1 = ty0 / tx0 if tx0 != 0.0 else 0.0
        m2 = ty1 / tx1 if tx1 != 0.0 else 0.0
        length = 1.0 / (dx * dx)
        d1 = dx * m1
        d2 = dx * m2
        a = (d1 + d2 - dy - dy) * length / dx
        b = (dy + dy + dy - d1 - d1 - d2) * length
        c = m1
        d = y1
    t = time - x1
    return t * (t * (t * a + b) + c) + d


def _bezier_to_power(
    a1: float, b1: float, c1: float, d1: float
) -> tuple[float, float, float, float]:
    """A cubic's Bezier control values as the coefficients of t^3 to 1."""
    a = b1 - a1
    b = c1 - b1
    c = d1 - c1
    d = b - a
    return c - b - d, d + d + d, a + a + a, a1


def _constrain_inside(x1: float, x2: float) -> tuple[float, float]:
    four_thirds = 4.0 / 3.0
    if x1 + _EPSILON < four_thirds:
        b = x1 - 2.0
        c = x1 - 1.0
        discriminant = math.sqrt(b * b - 4 * c * c)
        root = (-b + discriminant) * 0.5
        if x2 + _EPSILON > root:
            x2 = root - _EPSILON
        else:
            root = (-b - discriminant) * 0.5
            if x2 < root + _EPSILON:
                x2 = root + _EPSILON
        return x1, x2
    return four_thirds - _EPSILON, _ONE_THIRD - _EPSILON


def _monotonic(x1: float, x2: float) -> tuple[float, float]:
    """Control times that keep time running forward along the span."""
    x2 = 1.0 - x2
    x1 = max(x1, 0.0)
    x2 = max(x2, 0.0)
    if x1 > 1.0 or x2 > 1.0:
        d = x1 * (x1 - 2.0 + x2) + x2 * (x2 - 2.0) + 1.0
        if d + _EPSILON > 0.0:
            x1, x2 = _constrain_inside(x1, x2)
    return x1, 1.0 - x2


def _bezier(
    start_x: float,
    start_y: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    end_x: float,
    end_y: float,
    time: float,
) -> float:
    width = end_x - start_x
    if width == 0.0:
        return 0.0
    n1 = (x1 - start_x) / width
    n2 = (x2 - start_x) / width
    linear = _equivalent(n1, _ONE_THIRD, 1e-6) and _equivalent(n2, 2.0 / 3.0, 1e-6)
    old1, old2 = n1, n2
    n1 = max(n1, 0.0)
    n2 = min(n2, 1.0)
    if n1 > 1.0 or n2 < 0.0:
        n1, n2 = _monotonic(n1, n2)
    if n1 != old1 and not _equivalent(old1, 0.0):
        y1 = start_y + (y1 - start_y) * n1 / old1
    if n2 != old2 and not _equivalent(old2, 1.0):
        y2 = end_y - (end_y - y2) * (1.0 - n2) / (1.0 - old2)
    px = _bezier_to_power(0.0, n1, n2, 1.0)
    py = _bezier_to_power(start_y, y1, y2, end_y)
    if _equivalent(time, start_x):
        s = 0.0
    elif _equivalent(time, end_x):
        s = 1.0
    else:
        s = (time - start_x) / width
    if linear:
        t = s
    else:
        # The parameter where the span's time is the time asked
        roots = _zeroes([px[3] - s, px[2], px[1], px[0]], 3, 0.0, True, 1.0, True)
        t = roots[0] if roots is not None and len(roots) == 1 else 0.0
    return t * (t * (t * py[0] + py[1]) + py[2]) + py[3]


def _horner(poly: list[float], degree: int, s: float) -> float:
    h = poly[degree]
    for index in range(degree - 1, -1, -1):
        h = s * h + poly[index]
    return h


def _zeroin(a: float, b: float, poly: list[float], degree: int) -> float:
    """A root between `a` and `b`, Brent's method."""
    fa = _horner(poly, degree, a)
    if abs(fa) < _MACHINE:
        return a
    fb = _horner(poly, degree, b)
    if abs(fb) < _MACHINE:
        return b
    c, fc = a, fa
    d = e = b - a
    while True:
        if abs(fc) < abs(fb):
            a, b, c = b, c, b
            fa, fb, fc = fb, fc, fb
        tolerance = 2.0 * _MACHINE * abs(b)
        m = 0.5 * (c - b)
        if abs(m) <= tolerance or fb == 0.0:
            return b
        if abs(e) < tolerance or abs(fa) <= abs(fb):
            d = e = m
        else:
            s = fb / fa
            if a == c:
                p = 2.0 * m * s
                q = 1.0 - s
            else:
                q = fa / fc
                r = fb / fc
                p = s * (2.0 * m * q * (q - r) - (b - a) * (r - 1.0))
                q = (q - 1.0) * (r - 1.0) * (s - 1.0)
            if p > 0.0:
                q = -q
            else:
                p = -p
            s, e = e, d
            if 2.0 * p < 3.0 * m * q - abs(tolerance * q) and p < abs(0.5 * s * q):
                d = p / q
            else:
                d = e = m
        a, fa = b, fb
        if abs(d) > tolerance:
            b += d
        elif m > 0.0:
            b += tolerance
        else:
            b -= tolerance
        fb = _horner(poly, degree, b)
        if fb * (fc / abs(fc)) > 0.0:
            c, fc = a, fa
            d = e = b - a


def _zeroes(
    poly: list[float], degree: int, a: float, a_closed: bool, b: float, b_closed: bool
) -> list[float] | None:
    """The roots of a polynomial, coefficients from 1 up, between `a` and
    `b`, each end included when closed. None for a polynomial that is zero."""
    total = 0.0
    for coefficient in poly[: degree + 1]:
        total += abs(coefficient)
    tolerance = (abs(a) + abs(b)) * (degree + 1) * _MACHINE
    if total <= tolerance:
        return None
    scale = 1.0 / total
    p = [scale * coefficient for coefficient in poly[: degree + 1]]
    while abs(p[degree]) < tolerance:
        degree -= 1
    roots: list[float] = []
    if degree == 0:
        return roots
    if degree == 1:
        root = -p[0] / p[1]
        left = a < root + tolerance if a_closed else a < root - tolerance
        right = b > root - tolerance if b_closed else b > root + tolerance
        if left and right:
            if a_closed and root < a:
                root = a
            elif b_closed and root > b:
                root = b
            roots.append(root)
        return roots
    derivative = [index * p[index] for index in range(1, degree + 1)]
    turns = _zeroes(derivative, degree - 1, a, False, b, False)
    if turns is None:
        return roots
    skip = False
    end = previous_value = 0.0
    for index in range(len(turns) + 1):
        if len(roots) > degree:
            return roots
        if index == 0:
            start = a
            start_value = _horner(p, degree, start)
            if abs(start_value) <= tolerance and a_closed:
                roots.append(a)
        else:
            start, start_value = end, previous_value
        if index == len(turns):
            end = b
            skip = False
        else:
            end = turns[index]
        previous_value = _horner(p, degree, end)
        if skip:
            skip = False
        elif abs(previous_value) < tolerance:
            if index != len(turns) or b_closed:
                roots.append(end)
                skip = True
        elif (start_value < 0 < previous_value) or (start_value > 0 > previous_value):
            roots.append(_zeroin(start, end, p, degree))
            if len(roots) > 1 and roots[-2] >= roots[-1] - tolerance:
                roots[-2] = (roots[-2] + roots[-1]) * 0.5
                roots.pop()
    return roots


def auto_tangent(
    inward: bool,
    kind: str,
    time: float,
    value: float,
    previous: tuple[float, float] | None,
    following: tuple[float, float] | None,
    weighted: bool,
) -> tuple[float, float]:
    """The tangent of a key whose tangent type is `auto`, `automix` or
    `autoease`, from its neighbours (time and value), None at the ends."""
    if previous is None or following is None:
        return flat_tangent(inward, time, previous, following, weighted)
    px, py = previous
    nx, ny = following
    previous_slope = 3.0 * (value - py) / (time - px)
    next_slope = 3.0 * (ny - value) / (nx - time)
    if kind == "auto":
        target = (ny - py) / (nx - px)
    else:
        before = (value - py) / (time - px)
        after = (ny - value) / (nx - time)
        f = (time - px) / (nx - px)
        if kind == "automix":
            target = (1 - f) * before + f * after
        else:
            # A cubic ease that leans the most to the nearest neighbour
            c = -0.5
            half = f - 0.5
            g = 0.5 + half * (1 - c + 4 * c * half * half)
            target = (1 - g) * before + g * after
    if _sign(previous_slope) != _sign(next_slope) or _sign(target) != _sign(next_slope):
        target = 0.0
    elif next_slope >= 0:
        target = min(target, next_slope, previous_slope)
    else:
        target = max(target, next_slope, previous_slope)
    x = time - px if inward else nx - time
    return _validated(x, target * x, weighted)


def flat_tangent(
    inward: bool,
    time: float,
    previous: tuple[float, float] | None,
    following: tuple[float, float] | None,
    weighted: bool,
) -> tuple[float, float]:
    """A flat tangent as long as the span on its side, or on the other side
    at an end."""
    before = time - previous[0] if previous is not None else 0.0
    after = following[0] - time if following is not None else 0.0
    if previous is None:
        before = after
    if following is None:
        after = before
    return _validated(before if inward else after, 0.0, weighted)


def _sign(value: float) -> int:
    return -1 if value < 0.0 else 1


def _validated(x: float, y: float, weighted: bool) -> tuple[float, float]:
    """Tangents of unweighted curves are unit long, weighted ones never go
    back in time."""
    if not weighted:
        length = math.sqrt(x * x + y * y)
        if length > 0:
            return x / length, y / length
        return x, y
    return max(x, 0.0), y
