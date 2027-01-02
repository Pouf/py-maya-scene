"""The maths of curves written with other knots, fitted to points and lofted,
as the curve and surface commands of Maya work them out, measured in Maya 2022
and 2025."""

from __future__ import annotations

import math
from itertools import combinations
from typing import NamedTuple, Sequence

from .flags import FAILED
from .nurbs import (
    basis,
    bezier,
    blended,
    projected,
    segment_length,
    slope_basis,
)
from .transforms import between, distance, toward

# Two knots closer than this share of the range are one
_SAME_KNOT = 1e-9
# Consecutive points closer than this are one for `fitBspline`
_SAME_POINT = 1e-6
# Under this sum of squares the samples do not tell how fast a fit starts or
# ends
_LEAST_REACH = 1e-3
# The steps `fitBspline` takes to reach the plane across a curve
_STEPS = 17


class Spline(NamedTuple):
    """A curve, its knots without the first and last of the full vector. Its
    points hold as many numbers as they need, x y z times w and w for a
    rational one."""

    degree: int
    knots: list[float]
    points: list[list[float]]
    # Periodic, its last points are its first ones
    closed: bool = False

    @property
    def start(self) -> float:
        return self.knots[self.degree - 1]

    @property
    def end(self) -> float:
        return self.knots[-self.degree]

    def breaks(self) -> list[float]:
        """The parameters its spans start and end at, those of no length left
        out."""
        return sorted({k for k in self.knots if self.start <= k <= self.end})

    def at(self, value: float) -> list[float]:
        first, shares = basis(self.knots, self.degree, len(self.points), value)
        return blended(self.points, first, shares)

    def slope(self, value: float) -> list[float]:
        first, shares = slope_basis(self.knots, self.degree, len(self.points), value)
        return blended(self.points, first, shares)

    def ranged(self, start: float, end: float) -> Spline:
        """The same curve from a parameter to another."""
        scale = (end - start) / (self.end - self.start)
        knots = []
        for knot in self.knots:
            # The end as it is, whatever the scale rounds to
            place = start + (knot - self.start) * scale
            knots.append(end if knot == self.end else place)
        return self._replace(knots=knots)

    def opened(self) -> Spline:
        """The same curve with knots that end at its ends."""
        if not self.closed:
            return self
        inside = self.knots[self.degree : -self.degree]
        ends = [self.start] * self.degree, [self.end] * self.degree
        knots = [*ends[0], *inside, *ends[1]]
        return Spline(self.degree, knots, rewritten(self, knots, self.degree))

    def turned(self) -> Spline:
        """The curve end for end."""
        ends = self.knots[0] + self.knots[-1]
        knots = [ends - knot for knot in reversed(self.knots)]
        return self._replace(knots=knots, points=self.points[::-1])


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _toward(start: Sequence[float], way: Sequence[float], length: float) -> list[float]:
    return [x + length * y for x, y in zip(start, way)]


def unit(way: Sequence[float]) -> list[float]:
    length = math.sqrt(_dot(way, way))
    if not length:
        raise NotImplementedError("a curve with no direction at an end")
    return [number / length for number in way]


def chords(points: Sequence[Sequence[float]]) -> list[float]:
    """How far each point is from the first along the points."""
    found = [0.0]
    for before, after in zip(points, points[1:]):
        found.append(found[-1] + distance(before, after))
    return found


def solved(
    matrix: list[list[float]], sides: list[list[float]], least: float = 1e-13
) -> list[list[float]]:
    """The rows that `matrix` turns into `sides`, by elimination. A step that
    leads with less than `least` raises `NotImplementedError`."""
    count = len(matrix)
    rows = [list(row) + list(side) for row, side in zip(matrix, sides)]
    for column in range(count):
        pivot = max(range(column, count), key=lambda row: abs(rows[row][column]))
        rows[column], rows[pivot] = rows[pivot], rows[column]
        lead = rows[column][column]
        if abs(lead) < least:
            raise NotImplementedError("a curve fitted to too few points")
        kept = [number / lead for number in rows[column]]
        rows[column] = kept
        for index in range(column + 1, count):
            factor = rows[index][column]
            if factor:
                rows[index] = [a - factor * b for a, b in zip(rows[index], kept)]
    found: list[list[float]] = []
    for index in range(count - 1, -1, -1):
        row = rows[index]
        side = row[count:]
        for factor, given in zip(row[index + 1 : count], reversed(found)):
            if factor:
                side = [a - factor * b for a, b in zip(side, given)]
        found.append(side)
    found.reverse()
    return found


def least_squares(
    shares: list[list[float]],
    wanted: list[list[float]],
    kept: dict[int, list[float]],
) -> list[list[float]]:
    """The points whose shares come closest to the points wanted, those
    `kept` given."""
    free = [index for index in range(len(shares[0])) if index not in kept]
    left = []
    for row, point in zip(shares, wanted):
        for index, given in kept.items():
            point = _toward(point, given, -row[index])
        left.append(point)
    normal = []
    sides = []
    for a in free:
        used = [(row, point) for row, point in zip(shares, left) if row[a]]
        normal.append([sum(row[a] * row[b] for row, _ in used) for b in free])
        side = [0.0] * len(wanted[0])
        for row, point in used:
            side = _toward(side, point, row[a])
        sides.append(side)
    found = dict(zip(free, solved(normal, sides)))
    found.update(kept)
    return [found[index] for index in range(len(shares[0]))]


# Knots


def uniform(degree: int, spans: int, closed: bool = False) -> list[float]:
    """Knots a whole number apart, from 0 to the number of spans."""
    if closed:
        return [float(index - degree + 1) for index in range(spans + 2 * degree - 1)]
    inside = [float(index) for index in range(1, spans)]
    return [0.0] * degree + inside + [float(spans)] * degree


def _blossom(spline: Spline, span: int, places: Sequence[float]) -> list[float]:
    """What the piece of a curve that starts at a knot gives for one
    parameter per degree."""
    degree, knots = spline.degree, spline.knots
    first = span - degree + 1
    points = spline.points[first : first + degree + 1]
    for level, place in enumerate(places, 1):
        for index in range(degree, level - 1, -1):
            low = knots[first + index - 1]
            high = knots[first + index + degree - level]
            step = between(points[index - 1], points[index])
            points[index] = _toward(
                points[index - 1], step, (place - low) / (high - low)
            )
    return points[degree]


def rewritten(spline: Spline, knots: list[float], degree: int) -> list[list[float]]:
    """The points of the same curve with finer knots or a higher degree."""
    full = [knots[0], *knots, knots[-1]]
    found = []
    for index in range(len(knots) - degree + 1):
        # A span within the range that the point takes part in
        place = index
        while not (
            full[place + 1] > full[place]
            and full[place] >= spline.start
            and full[place + 1] <= spline.end
        ):
            place += 1
        middle = (full[place] + full[place + 1]) / 2
        span = spline.degree - 1
        while spline.knots[span + 1] <= middle:
            span += 1
        total = [0.0] * len(spline.points[0])
        picks = list(combinations(knots[index : index + degree], spline.degree))
        for pick in picks:
            total = _toward(total, _blossom(spline, span, pick), 1.0)
        found.append([number / len(picks) for number in total])
    return found


def _merged(groups: list[list[float]], width: float) -> list[float]:
    """The knots of several curves in one list, each repeated as in the curve
    that repeats it most."""
    counts: dict[float, int] = {}
    for knots in groups:
        here: dict[float, int] = {}
        for knot in knots:
            for known in (*counts, *here):
                if abs(known - knot) < _SAME_KNOT * width:
                    knot = known
                    break
            here[knot] = here.get(knot, 0) + 1
        for knot, count in here.items():
            counts[knot] = max(counts.get(knot, 0), count)
    found = []
    for knot in sorted(counts):
        found += [knot] * counts[knot]
    return found


def _repeated(knots: list[float], extra: int) -> list[float]:
    """Knots in order, each one more often by `extra`."""
    found = []
    for knot in sorted(set(knots)):
        found += [knot] * (knots.count(knot) + extra)
    return found


# Curves rebuilt


class Rebuild(NamedTuple):
    """What rebuilds curves of the same knots with even spans, by the points
    they have once the knots of both are put together."""

    degree: int
    # Those of the curves rebuilt
    knots: list[float]
    # Those of both, and what the points of the curves rebuilt are in them
    fine: list[float]
    shares: list[list[float]]

    def points(
        self, spline: Spline, ends: tuple[list[float], list[float]] | None
    ) -> list[list[float]]:
        """The points of a curve rebuilt, the first and last ones given or
        free."""
        wanted = rewritten(spline, self.fine, max(spline.degree, self.degree))
        if spline.points and len(spline.points[0]) == 4:
            wanted = [list(point) for point in projected(wanted)]
        kept = {}
        if ends is not None:
            kept = {0: ends[0], len(self.shares[0]) - 1: ends[1]}
        return least_squares(self.shares, wanted, kept)


def rebuild(spline: Spline, degree: int, spans: int) -> Rebuild:
    """How to rebuild a curve and those with the same knots."""
    start, width = spline.start, spline.end - spline.start
    inside = [start + width * index / spans for index in range(1, spans)]
    knots = [start] * degree + inside + [spline.end] * degree
    fine = max(degree, spline.degree)
    own = [knot for knot in spline.knots if start < knot < spline.end]
    own = _repeated(own, fine - spline.degree)
    if degree < fine:
        # The curve can turn at the knots of a lower degree
        inside = _repeated(inside, fine - 1)
    together = [start] * fine + _merged([own, inside], width) + [spline.end] * fine
    count = degree + spans
    units = [[float(a == b) for b in range(count)] for a in range(count)]
    shares = rewritten(Spline(degree, knots, units), together, fine)
    return Rebuild(degree, knots, together, shares)


def rebuilt_rows(
    rows: list[list[list[float]]],
    degree: int,
    knots: list[float],
    wanted: tuple[int, int],
    corners: list[list[list[float]]] | None = None,
) -> tuple[list[float], list[list[list[float]]]]:
    """The knots and rows of a surface rebuilt across its rows, of a degree
    and a number of spans. Its first and last columns keep the `corners`
    given."""
    size = len(rows[0][0])
    wide = []
    for row in rows:
        numbers = []
        for point in row:
            numbers += point
        wide.append(numbers)
    whole = Spline(degree, knots, wide)
    made = rebuild(whole, *wanted)
    found = []
    for numbers in made.points(whole, None):
        found.append([numbers[i : i + size] for i in range(0, len(numbers), size)])
    if corners is not None:
        for side in (0, -1):
            column = Spline(degree, knots, [row[side] for row in rows])
            ends = corners[0][side], corners[-1][side]
            for row, point in zip(found, made.points(column, ends)):
                row[side] = point
    return made.knots, found


def rebuilt(spline: Spline, degree: int, spans: int) -> Spline:
    """A curve with even spans, close to a curve by their points, through its
    ends. A closed one is opened."""
    made = rebuild(spline, degree, spans)
    ends = spline.at(spline.start), spline.at(spline.end)
    if len(ends[0]) == 4:
        first, last = projected(list(ends))
        ends = list(first), list(last)
    return Spline(degree, made.knots, made.points(spline, ends))


def _sampled(spline: Spline) -> tuple[list[list[float]], list[float]]:
    """Points along a curve, more on a long span, with how far along the
    curve each is, from 0 to 1."""
    fewest = 2 * spline.degree if spline.degree >= 3 else 6
    pieces = bezier(spline.knots, spline.points, spline.degree)
    values = spline.breaks()
    found = [spline.at(spline.start)]
    for index, (start, end) in enumerate(zip(values, values[1:])):
        first = index * spline.degree
        length = segment_length(pieces[first : first + spline.degree + 1], 0.1)
        count = max(fewest, min(10 * fewest, int(length * 5)))
        for step in range(1, count):
            found.append(spline.at(start + (end - start) * step / count))
        found.append(spline.at(end))
    points = [list(point) for point in projected(found)]
    places = chords(points)
    if places[-1] < 1e-3:
        raise NotImplementedError("the rebuild of a curve of no length")
    return points, [place / places[-1] for place in places]


def _ways(spline: Spline) -> tuple[list[float], list[float]]:
    """The directions a curve starts and ends with."""
    found = []
    for value in (spline.start, spline.end):
        *slope, turn = spline.slope(value)
        *place, weight = spline.at(value)
        found.append(unit(_toward(slope, place, -turn / weight)))
    return found[0], found[1]


def fitted(spline: Spline, degree: int, spans: int) -> Spline:
    """A curve with even spans from 0 to 1, close to points along a rational
    curve. An open one keeps the ends and the directions there, a closed one
    the start and its direction."""
    points, places = _sampled(spline)
    ways = _ways(spline)
    if spline.closed:
        if spans < degree:
            raise RuntimeError(FAILED.format("rebuildCurve"))
        if spans == degree == 2:
            raise NotImplementedError("rebuildCurve of a closed curve to 2 spans")
        return _fitted_closed(points, places, ways[0], degree, spans)
    if degree + spans < 4:
        spans *= 2 if degree == 2 else 4 // spans
    return _fitted_open(points, places, ways, degree, spans)


def _fitted_open(
    points: list[list[float]],
    places: list[float],
    ways: tuple[list[float], list[float]],
    degree: int,
    spans: int,
) -> Spline:
    knots = [knot / spans for knot in uniform(degree, spans)]
    count = degree + spans
    first, last = points[0], points[-1]
    # The second point and the one before the last are as far as need be
    # from the ends in their directions, the others follow those lengths
    rows = []
    normal = [[0.0] * (count - 4) for _ in range(count - 4)]
    sides = [[0.0] * 5 for _ in range(count - 4)]
    for point, place in zip(points, places):
        start, shares = basis(knots, degree, count, place)
        row = [0.0] * count
        row[start : start + degree + 1] = shares
        left = _toward(point, first, -row[0] - row[1])
        left = _toward(left, last, -row[-1] - row[-2])
        rows.append((row, left))
        used = range(max(start, 2), min(start + degree + 1, count - 2))
        for a in used:
            for b in used:
                normal[a - 2][b - 2] += row[a] * row[b]
            side = [*left, -row[1], row[-2]]
            sides[a - 2] = _toward(sides[a - 2], side, row[a])
    inside = solved(normal, sides)
    # The two lengths, by what is left once the others follow
    lengths = [[0.0, 0.0], [0.0, 0.0]]
    gaps = [[0.0], [0.0]]
    for row, left in rows:
        reach = [row[1], -row[-2]]
        for share, (x, y, z, before, after) in zip(row[2:-2], inside):
            left = _toward(left, (x, y, z), -share)
            reach = [reach[0] + share * before, reach[1] + share * after]
        moves = [[reach[side] * n for n in ways[side]] for side in (0, 1)]
        for a in (0, 1):
            gaps[a][0] += _dot(moves[a], left)
            for b in (0, 1):
                lengths[a][b] += _dot(moves[a], moves[b])
    (before,), (after,) = solved(lengths, gaps, _LEAST_REACH)
    found = [first, _toward(first, ways[0], before)]
    for *place, start_share, end_share in inside:
        place = _toward(place, ways[0], before * start_share)
        found.append(_toward(place, ways[1], after * end_share))
    found += [_toward(last, ways[1], -after), last]
    return Spline(degree, knots, found)


def _around(first: int, shares: list[float], count: int) -> list[float]:
    """The share of each point of a closed curve, `shares` from the `first`
    on."""
    row = [0.0] * count
    for index, share in enumerate(shares, first):
        row[index % count] += share
    return row


def _fitted_closed(
    points: list[list[float]],
    places: list[float],
    way: list[float],
    degree: int,
    spans: int,
) -> Spline:
    knots = [knot / spans for knot in uniform(degree, spans, True)]
    count = degree + spans
    rows = [_around(*basis(knots, degree, count, place), spans) for place in places]
    slope = _around(*slope_basis(knots, degree, count, 0.0), spans)
    # The first point and the direction there are kept with a multiplier each
    matrix = [[0.0] * (spans + 2) for _ in range(spans + 2)]
    sides = [[0.0] * 4 for _ in range(spans + 2)]
    for row, point in zip(rows, points):
        used = [index for index, share in enumerate(row) if share]
        for a in used:
            for b in used:
                matrix[a][b] += row[a] * row[b]
            sides[a] = _toward(sides[a], [*point, 0.0], row[a])
    for index in range(spans):
        matrix[index][spans] = matrix[spans][index] = rows[0][index]
        matrix[index][spans + 1] = matrix[spans + 1][index] = slope[index]
    sides[spans] = [*points[0], 0.0]
    sides[spans + 1] = [0.0, 0.0, 0.0, 1.0]
    inside = solved(matrix, sides)[:spans]
    # How fast the curve starts, by what is left
    above = below = 0.0
    for row, point in zip(rows, points):
        reach = 0.0
        for share, (x, y, z, move) in zip(row, inside):
            point = _toward(point, (x, y, z), -share)
            reach += share * move
        above += reach * _dot(way, point)
        below += reach * reach
    ((speed,),) = solved([[below]], [[above]], _LEAST_REACH)
    found = [_toward(row[:3], way, speed * row[3]) for row in inside]
    return Spline(degree, knots, found + found[:degree], True)


# Curves through points


def _through(
    places: list[float],
    points: list[list[float]],
    second: list[float],
    before_last: list[float],
) -> Spline:
    """The cubic curve through points at parameters, its second point and the
    one before the last given."""
    knots = [places[0]] * 3 + places[1:-1] + [places[-1]] * 3
    count = len(points) + 2
    ends = {0: points[0], 1: second, count - 2: before_last, count - 1: points[-1]}
    matrix = []
    sides = []
    for place, point in zip(places[1:-1], points[1:-1]):
        row = [0.0] * (count - 4)
        first, shares = basis(knots, 3, count, place)
        for index, share in enumerate(shares, first):
            if index in ends:
                point = _toward(point, ends[index], -share)
            else:
                row[index - 2] = share
        matrix.append(row)
        sides.append(point)
    inside = solved(matrix, sides)
    return Spline(3, knots, [points[0], second, *inside, before_last, points[-1]])


def natural(places: list[float], points: list[list[float]]) -> Spline:
    """The cubic curve through points at parameters that does not bend at its
    ends."""
    knots = [places[0]] * 3 + places[1:-1] + [places[-1]] * 3
    if len(points) == 2:
        step = between(points[0], points[1])
        thirds = [_toward(points[0], step, share) for share in (1 / 3, 2 / 3)]
        return Spline(3, knots, [points[0], *thirds, points[1]])
    count = len(points) + 2
    matrix = []
    for place in places:
        row = [0.0] * count
        first, shares = basis(knots, 3, count, place)
        row[first : first + 4] = shares
        matrix.append(row)
    flat = [0.0] * len(points[0])
    bend = [0.0] * count
    one, two = places[1] - places[0], places[2] - places[0]
    bend[:3] = [1 / one, -1 / one - 1 / two, 1 / two]
    matrix.insert(1, bend)
    bend = [0.0] * count
    one, two = places[-1] - places[-2], places[-1] - places[-3]
    bend[-3:] = [1 / two, -1 / one - 1 / two, 1 / one]
    matrix.insert(-1, bend)
    sides = [points[0], flat, *points[1:-1], flat, points[-1]]
    return Spline(3, knots, solved(matrix, sides))


def _reaches(piece: Spline, whole: Spline, value: float, tolerance: float) -> bool:
    """Whether a curve of one span passes close to a point of another curve,
    where it crosses the plane across that curve there."""
    point = whole.at(value)
    way = unit(whole.slope(value))
    start, end = piece.start, piece.end
    before = 0.0
    for step in range(1, _STEPS + 1):
        if step == 15:
            value = end
        elif step == 16:
            value = start
        place = piece.at(value)
        gap = _dot(between(place, point), way)
        if abs(gap) < tolerance:
            return distance(place, point) < tolerance
        slope = _dot(piece.slope(value), way)
        if abs(slope) < 1.5e-8:
            return False
        if step > 5 and before * gap < 0:
            raise NotImplementedError("fitBspline of a curve that turns too much")
        before = gap
        half = value + gap / slope / 2
        after = value + gap / slope
        if after < start:
            after = max(half, start) if value > start else end
        elif after > end:
            after = min(half, end) if value < end else min(start, end)
        value = after
    return False


def simplified(points: list[list[float]], tolerance: float) -> Spline:
    """The curve `fitBspline` makes, through the points or with fewer spans
    when those stay within the tolerance of it."""
    kept = [points[0]]
    for point in points[1:]:
        if distance(point, kept[-1]) > _SAME_POINT:
            kept.append(point)
    if len(kept) < 2:
        raise NotImplementedError("fitBspline of a curve of no length")
    places = chords(kept)
    whole = natural(places, kept)
    spans = len(kept) - 1
    if spans < 3:
        return whole
    cuts = 1 if spans < 10 else 3 if spans < 100 else 7 if spans < 1000 else 15
    values = [places[-1] * index / (cuts + 1) for index in range(cuts + 2)]
    ways = (
        unit(between(whole.points[0], whole.points[1])),
        unit(between(whole.points[-2], whole.points[-1])),
    )
    while True:
        there = [whole.at(value) for value in values]
        second = _toward(kept[0], ways[0], (values[1] - values[0]) / 3)
        last = _toward(kept[-1], ways[1], (values[-2] - values[-1]) / 3)
        found = _through(values, there, second, last)
        pieces = bezier(found.knots, found.points, 3)
        finer = [values[0]]
        for index, (start, end) in enumerate(zip(values, values[1:])):
            knots = [start] * 3 + [end] * 3
            piece = Spline(3, knots, pieces[index * 3 : index * 3 + 4])
            inside = [place for place in places if start < place < end]
            if not all(_reaches(piece, whole, p, tolerance) for p in inside):
                finer.append((start + end) / 2)
            finer.append(end)
            if len(finer) + len(values) - index - 3 >= spans:
                return whole
        if len(finer) == len(values):
            return found
        values = finer


# Lofts


def matched(splines: list[Spline]) -> list[Spline]:
    """Curves written with the same knots and degree, on the range of the
    first."""
    first = splines[0]
    degree = max(spline.degree for spline in splines)
    closed = first.closed
    start, end = first.start, first.end
    ranged = [spline.ranged(start, end) for spline in splines]
    groups = []
    for spline in ranged:
        own = spline.knots[spline.degree - closed : -spline.degree]
        if not closed and not all(start < knot < end for knot in own):
            raise NotImplementedError("a loft of a curve with an end of no length")
        groups.append(_repeated(own, degree - spline.degree))
    knots = _merged(groups, 10 * (end - start))
    if closed:
        width = end - start
        before = [knot - width for knot in knots]
        after = [knot + width for knot in knots]
        lead = (before * degree)[-(degree - 1) :] if degree > 1 else []
        knots = lead + knots + after[:degree]
    else:
        knots = [start] * degree + knots + [end] * degree
    found = []
    for spline in ranged:
        points = rewritten(spline, knots, degree)
        found.append(Spline(degree, knots, points, closed))
    return found


def runs_back(before: Spline, after: Spline) -> bool:
    """Whether `loft` turns a curve to have it run as the one before it."""
    corners = list(zip(*projected(before.points)))
    size = [max(axis) - min(axis) for axis in corners]
    if math.sqrt(_dot(size, size)) < 1e-3:
        return False
    ones, others = [], []
    value, other = before.start, after.start
    step = (before.end - before.start) / 10
    stride = (after.end - after.start) / 10
    for _ in range(11):
        # The steps add up past the end of some curves
        if value <= before.end and other <= after.end:
            ones.append(before.at(value))
            others.append(after.at(other))
        value += step
        other += stride
    here, there = projected(ones), projected(others)
    along = sum(distance(a, b) for a, b in zip(here, there))
    against = sum(distance(a, b) for a, b in zip(here, reversed(there)))
    return against <= along + 1e-10


def _start_way(points: list[list[float]]) -> list[float]:
    """The direction a curve through points starts with, that of the cubic
    through the first four, or of the circle through three."""
    if len(points) == 2:
        return unit(between(points[0], points[1]))
    if len(points) == 3:
        one, two = between(points[0], points[1]), between(points[0], points[2])
        near, far = _dot(one, one), _dot(two, two)
        if not near or not far:
            raise NotImplementedError("a loft through curves that meet")
        return unit([a / near - b / far for a, b in zip(one, two)])
    places = chords(points[:4])
    if not places[1] or places[1] == places[2] or places[2] == places[3]:
        raise NotImplementedError("a loft through curves that meet")
    rows = []
    sides = []
    for index in (1, 2):
        at = places[index] / places[3]
        back = 1 - at
        rows.append([3 * at * back * back, 3 * at * at * back])
        side = _toward(points[index], points[0], -(back**3))
        sides.append(_toward(side, points[3], -(at**3)))
    second = solved(rows, sides)[0]
    return unit(between(points[0], second))


def _smooth(column: list[list[float]], places: list[float]) -> Spline:
    first, second = column[0], column[1]
    last, before = column[-1], column[-2]
    ahead = _toward(first, _start_way(column), distance(first, second) / 3)
    behind = _toward(last, _start_way(column[::-1]), distance(last, before) / 3)
    return _through(places, column, ahead, behind)


def _ring(columns: list[list[list[float]]], places: list[float]) -> list[Spline]:
    """The closed cubic curves through columns of points, the last of
    `places` that of the first point again."""
    steps = [after - before for before, after in zip(places, places[1:])]
    start = steps[-1] + steps[-2]
    end = start + places[-1]
    knots = [0.0, steps[-2], *(start + place for place in places)]
    knots += [end + steps[0], end + steps[0] + steps[1]]
    return closed_through(columns, knots)


def closed_through(
    columns: list[list[list[float]]], knots: list[float]
) -> list[Spline]:
    """The closed cubic curves through columns of points, each at a knot from
    the third one on."""
    count = len(knots) - 5
    matrix = []
    for place in knots[2 : count + 2]:
        matrix.append(_around(*basis(knots, 3, count + 3, place), count))
    sides = []
    for index in range(count):
        side = []
        for column in columns:
            side += column[index]
        sides.append(side)
    found = solved(matrix, sides)
    curves = []
    for index in range(len(columns)):
        points = [row[index * 3 : index * 3 + 3] for row in found]
        again = [points[place % count] for place in range(3)]
        curves.append(Spline(3, knots, points + again, True))
    return curves


def _sectioned(spline: Spline, sections: int) -> Spline:
    """The same cubic curve with each span cut evenly."""
    if sections == 1:
        return spline
    values = spline.knots[2:-2]
    inside = []
    for start, end in zip(values, values[1:]):
        for step in range(sections):
            inside.append(start + (end - start) * step / sections)
    start, end = spline.start, spline.end
    if spline.closed:
        width = end - start
        before = [knot - width for knot in inside[-2:]]
        knots = before + inside + [knot + width for knot in inside[:3]]
    else:
        knots = [start] * 3 + inside[1:] + [end] * 3
    points = rewritten(spline, knots, 3)
    return Spline(3, knots, points, spline.closed)


def lofted(
    rows: list[list[list[float]]],
    degree: int,
    sections: int,
    uniform_places: bool,
    closed: bool,
) -> tuple[list[float], list[list[list[float]]]]:
    """The knots across the curves of a surface through rows of points, and
    its rows. A closed one goes back to the first row."""
    if closed:
        rows = [*rows, rows[0]]
    columns = [list(column) for column in zip(*rows)]
    # How far each row is on the whole
    along = [chords(column) for column in columns]
    places = [sum(row) / len(columns) for row in zip(*along)]
    if degree == 1:
        return _ruled(rows, places, sections)
    if uniform_places:
        places = [float(index) for index in range(len(rows))]
    if places[-1] == 0:
        raise NotImplementedError("a loft through curves that meet")
    if closed and len(rows) > 3:
        curves = _ring([column[:-1] for column in columns], places)
    elif closed:
        raise NotImplementedError("a smooth closed loft of two curves")
    else:
        if len(rows) == 2:
            places = [0.0, 1.0]
        curves = [_smooth(column, places) for column in columns]
    curves = [_sectioned(curve, sections) for curve in curves]
    found = [list(row) for row in zip(*(curve.points for curve in curves))]
    return curves[0].knots, found


def _ruled(
    rows: list[list[list[float]]], places: list[float], sections: int
) -> tuple[list[float], list[list[list[float]]]]:
    """A loft of degree 1, its knots how far the rows are. Rows in one place
    have a single span between them."""
    knots = [places[0]]
    found = [rows[0]]
    for index, (before, after) in enumerate(zip(rows, rows[1:])):
        width = places[index + 1] - places[index]
        spans = sections if width > 0 else 1
        for step in range(1, spans + 1):
            share = step / spans
            knots.append(places[index] + width * share)
            row = []
            for a, b in zip(before, after):
                row.append(toward(a, b, share))
            found.append(row)
    return knots, found
