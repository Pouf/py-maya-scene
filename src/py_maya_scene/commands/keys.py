"""The keys of a curve as the commands that edit them hold them, read from its
node, changed, then written back at once."""

from __future__ import annotations

import math
from bisect import bisect_left
from typing import TYPE_CHECKING, Any

from .curves import INFINITY_TYPES, TANGENT_TYPES, Curve, in_ranges

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring


_CODES = {name: code for code, name in TANGENT_TYPES.items()}


_INFINITY_CODES = {name: code for code, name in INFINITY_TYPES.items()}


# The tangent types Maya's preferences give new keys, and those of plugs that
# hold a choice, spline in and step out
_NEW = (18, 18)


_FIXED = _CODES["fixed"]


_LINEAR = _CODES["linear"]


_CLAMPED = _CODES["clamped"]


_HELD = (_CLAMPED, _CODES["plateau"])


# The types of a first key whose tangent in always goes on from the one out
_FOLLOWING = (
    [_CLAMPED, _CODES["spline"]],
    [_CLAMPED, _CODES["plateau"]],
    [_CODES["plateau"], _CODES["spline"]],
    [_CODES["plateau"], _CODES["flat"]],
)
_STEPPED = (9, 5)


# The tangent types that hold a value until the next key
_STEPS = (_CODES["step"], _CODES["stepnext"])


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
        self.changed: set[int] = set()
        # Whether the only key was just made, which has no tangents yet
        self.lone = False
        # Whether the first key keeps the tangents it had after a key
        self.first_kept = False
        self.locks = [curve.locks.get(index, True) for index in range(count)]
        self.weight_locks = [curve.weight_locks.get(i, False) for i in range(count)]
        self.breakdowns = [curve.breakdowns.get(i, False) for i in range(count)]
        # The place each key had in the curve stored, -1 for a new one
        self.before = list(range(count))

    def picked(self, flags: dict[str, Any]) -> list[int]:
        """The keys the `time`, `float` and `index` flags pick, all of them
        when none is given, or those selected with `selected`."""
        if flags.get("selected"):
            return sorted(flags["selected"].of(self.node))
        span = self.curve.span(flags)
        if span is None:
            return []
        low, high = span
        kept = []
        for place, given in enumerate(self.inputs):
            if low <= given <= high:
                kept.append(place)
        index = flags.get("index")
        if index is not None:
            kept = in_ranges(kept, index)
        return kept

    def set(self, given: float, value: float, codes: tuple[int, int]) -> None:
        """A key at an input, its value changed when there is one there."""
        given = self.curve.on_tick(given)
        index = bisect_left(self.inputs, given)
        if index < len(self.inputs) and self.inputs[index] == given:
            self.values[index] = value
            self.touch([index])
            return
        if index < len(self.inputs):
            self.touched = {i + 1 if i >= index else i for i in self.touched}
            self.changed = {i + 1 if i >= index else i for i in self.changed}
        self.touch([index])
        self.lone = not self.inputs
        self.inputs.insert(index, given)
        self.values.insert(index, value)
        self.codes.insert(index, list(codes))
        self.fixed.insert(index, [(1.0, 0.0), (1.0, 0.0)])
        self.locks.insert(index, True)
        self.weight_locks.insert(index, False)
        self.breakdowns.insert(index, False)
        self.before.insert(index, -1)

    def mark(self, given: float, flags: dict[str, Any]) -> None:
        """Make the key just set at an input a breakdown or not."""
        index = self.inputs.index(self.curve.on_tick(given))
        self.breakdowns[index] = bool(flags.get("breakdown"))

    def follow(self, picked: list[int], before: list[float]) -> None:
        """Put the breakdowns that were not picked at the place they had
        between the keys around them, which moved from the inputs `before`.
        Past the last key they move as much as it does."""
        anchors = [i for i, broken in enumerate(self.breakdowns) if not broken]
        for index, broken in enumerate(self.breakdowns):
            if not broken or index in picked or not anchors:
                continue
            after = bisect_left(anchors, index)
            low = anchors[max(after - 1, 0)]
            high = anchors[min(after, len(anchors) - 1)]
            place = before[index] - before[low]
            if low != high:
                place *= self.inputs[high] - self.inputs[low]
                place /= before[high] - before[low]
            if self.inputs[low] != before[low] or self.inputs[high] != before[high]:
                self.inputs[index] = self.inputs[low] + place
                self.touch([index])

    def touch(self, indices: list[int]) -> None:
        self.changed.update(indices)
        for index in indices:
            self.touched.update((index - 1, index, index + 1))

    def arrays(self) -> tuple[list[Any], ...]:
        return (
            self.inputs,
            self.values,
            self.codes,
            self.fixed,
            self.locks,
            self.weight_locks,
            self.breakdowns,
            self.before,
        )

    def sort(self) -> None:
        """Put the keys back in the order of their inputs. Maya then works
        out every tangent of the curve again."""
        order = sorted(range(len(self.inputs)), key=lambda index: self.inputs[index])
        for array in self.arrays():
            array[:] = [array[index] for index in order]
        self.touch(order)

    def in_order(self) -> bool:
        inputs = [self.curve.on_tick(given) for given in self.inputs]
        return all(a < b for a, b in zip(inputs, inputs[1:]))

    def remove(self, indices: list[int]) -> None:
        left = set(range(len(self.inputs))) - set(indices)
        if len(indices) > 1 and len(left) == 1:
            self._leave(left.pop(), max(indices))
        for index in sorted(indices, reverse=True):
            for array in self.arrays():
                del array[index]
        # Maya then works out every tangent of the curve again
        self.touch(list(range(len(self.inputs))))

    def _leave(self, index: int, last: int) -> None:
        """Give the clamped tangents of the only key left what they keep, that
        of the curve with only the last key to go beside it. With one key
        removed they stay."""
        pair = sorted((index, last))
        types = []
        for place in pair:
            codes = self.codes[place]
            types.append((TANGENT_TYPES[codes[0]], TANGENT_TYPES[codes[1]]))
        curve = self.curve.remade(
            [self.inputs[place] for place in pair],
            [self.values[place] for place in pair],
            types,
            [_pair(self.fixed[place]) for place in pair],
        )
        in_x, in_y, out_x, out_y = curve.tangents(pair.index(index))
        codes = self.codes[index]
        first = index < last
        if codes[0] == _CLAMPED:
            follows = first and codes[1] == _CODES["plateau"]
            self.fixed[index][0] = (out_x, out_y) if follows else (in_x, in_y)
        if codes[1] == _CLAMPED:
            follows = not first and codes[0] == _CODES["plateau"]
            self.fixed[index][1] = (in_x, in_y) if follows else (out_x, out_y)

    def write(self, wiring: Wiring) -> None:
        wiring.held.changed(self.node, "o")
        self.store(wiring)

    def plateaus(self, index: int) -> None:
        """Work out the plateau tangents of a key between two others again,
        whose neighbour has other tangents."""
        if _CODES["plateau"] not in self.codes[index]:
            return
        if index in (0, len(self.codes) - 1):
            return
        # The tangents of the neighbours come of the keys next to them
        first = max(index - 2, 0)
        around = slice(first, index + 3)
        curve = self.curve.remade(
            self.inputs[around],
            self.values[around],
            [(TANGENT_TYPES[a], TANGENT_TYPES[b]) for a, b in self.codes[around]],
            [_pair(fixed) for fixed in self.fixed[around]],
        )
        in_x, in_y, out_x, out_y = curve.tangents(index - first)
        for side, tangent in enumerate(((in_x, in_y), (out_x, out_y))):
            if self.codes[index][side] == _CODES["plateau"]:
                self.fixed[index][side] = tangent

    def _tangents(
        self, inputs: list[float]
    ) -> list[tuple[tuple[float, float], tuple[float, float]]]:
        """The tangents of the keys, in and out, those of the other types than
        fixed as they come of the keys now."""
        types = [(TANGENT_TYPES[a], TANGENT_TYPES[b]) for a, b in self.codes]
        stored = [_pair(fixed) for fixed in self.fixed]
        computed = self.curve.remade(inputs, self.values, types, stored)
        found = []
        last = len(self.codes) - 1
        for index, (codes, fixed) in enumerate(zip(self.codes, self.fixed)):
            in_x, in_y, out_x, out_y = computed.tangents(index)
            tangent_in = fixed[0] if codes[0] == _FIXED else (in_x, in_y)
            tangent_out = fixed[1] if codes[1] == _FIXED else (out_x, out_y)
            # A linear tangent with no key on its side lies flat once Maya
            # works it out again, and stays as it was otherwise
            again = index in self.touched
            if codes[0] == _LINEAR and index == 0:
                tangent_in = (1.0, 0.0) if again else fixed[0]
            if codes[1] == _LINEAR and index == last:
                tangent_out = (1.0, 0.0) if again else fixed[1]
            if index == 0 == last:
                # The clamped ones of a lone key stay, plateau ones have no
                # length
                if codes[0] in _HELD:
                    tangent_in = fixed[0] if codes[0] == _CLAMPED else (0.0, 0.0)
                if codes[1] in _HELD:
                    tangent_out = fixed[1] if codes[1] == _CLAMPED else (0.0, 0.0)
                if self.lone:
                    tangent_in = fixed[0] if codes[0] == _FIXED else (0.0, 0.0)
                    tangent_out = fixed[1] if codes[1] == _FIXED else (0.0, 0.0)
            # A clamped or a plateau one there goes on from the other side
            if index == 0 and codes[0] in _HELD and codes[1] != codes[0]:
                if index == last and codes[0] == _CLAMPED and codes[1] in _HELD:
                    tangent_out = tangent_in
                elif index in self.changed or index == last or codes in _FOLLOWING:
                    tangent_in = tangent_out
                else:
                    # When only the key after it changes, it takes what the
                    # other side was
                    tangent_in = fixed[1] if again else fixed[0]
            elif index == last and codes[1] in _HELD and codes[0] != codes[1]:
                tangent_out = tangent_in
            if index == 0 and self.first_kept:
                tangent_in, tangent_out = fixed
            found.append((tangent_in, tangent_out))
        return found

    def renew(self) -> None:
        """Read the curve again from the keys as they are, with nothing
        stored."""
        types = [(TANGENT_TYPES[a], TANGENT_TYPES[b]) for a, b in self.codes]
        tangents = self._tangents(self.inputs)
        self.fixed = [list(pair) for pair in tangents]
        self.curve = self.curve.remade(
            list(self.inputs), list(self.values), types, tangents, given=True
        )
        self.touched = set()
        self.changed = set()

    def store(self, wiring: Wiring) -> None:
        """Give the node the keys. A key set on a plug leaves the value the
        plug holds, which `write` drops."""
        node = self.node
        inputs = [self.curve.on_tick(given) for given in self.inputs]
        # What can refuse comes before the first write
        pairs = self._tangents(inputs)
        node.attr("ktv")._replace_elements(list(zip(inputs, self.values)))
        node.attr("kit")._replace_elements([codes[0] for codes in self.codes])
        node.attr("kot")._replace_elements([codes[1] for codes in self.codes])
        # Maya reads the tangents a file stores, of every type
        tangents: dict[str, list[float]] = {"kix": [], "kiy": [], "kox": [], "koy": []}
        for tangent_in, tangent_out in pairs:
            tangents["kix"].append(tangent_in[0])
            tangents["kiy"].append(tangent_in[1])
            tangents["kox"].append(tangent_out[0])
            tangents["koy"].append(tangent_out[1])
        for name, numbers in tangents.items():
            node.attr(name)._replace_elements(numbers)
        node.attr("ktl")._replace_elements([float(lock) for lock in self.locks])
        node.attr("kwl")._replace_elements([float(lock) for lock in self.weight_locks])
        node.attr("kbd")._replace_elements([float(key) for key in self.breakdowns])
        wiring.selected_keys.follow(node, self.before)
        self.before = list(range(len(self.inputs)))


def _pair(
    fixed: list[tuple[float, float]],
) -> tuple[tuple[float, float], tuple[float, float]]:
    return fixed[0], fixed[1]


def unweighted(node: Node) -> None:
    """Mark a curve unweighted, which a file says in a record of its own,
    a curve with none being weighted."""
    weighted = node.attr("wgt")
    if weighted._exact_records():
        weighted._write(False)
    else:
        weighted._add_record([0.0])


def _unit(tangent: tuple[float, float]) -> tuple[float, float]:
    length = math.hypot(tangent[0], tangent[1])
    if length == 0:
        # A stepnext tangent, which has no length, comes flat
        return 1.0, 0.0
    return tangent[0] / length, tangent[1] / length


def _insert(keys: Keys, time: float, whole: Curve | None = None) -> bool:
    """A key that keeps the shape of the curve, with the value `whole` has
    there when given, False when there is one at that time. The keys around it
    get fixed tangents, but a stepped tangent out of the key after it, which
    stays. Nothing is stored before `Keys.write`."""
    curve = keys.curve
    time = curve.on_tick(time)
    if time in keys.inputs:
        return False
    if not keys.inputs:
        keys.set(time, 0.0, _NEW)
        return True
    if curve.weighted:
        raise NotImplementedError("setKeyframe -insert on a weighted curve")
    # The inputs of a curve of no time are not counted in frames
    fps = curve.fps if curve.timed else 1.0
    value = (whole or curve).value(time / fps) / curve.size
    after = bisect_left(keys.inputs, time)
    if after == 0 or after == len(keys.inputs):
        keys.set(time, value, _NEW)
        # The key at the end keeps the segment it starts as it was
        if after == 0:
            keys.codes[1][1] = 1
        else:
            keys.codes[-2][0] = 1
        return True
    before = after - 1
    following = keys.codes[after]
    if keys.codes[before][1] in _STEPS:
        # The key holds the value of the step, a spline tangent comes into
        # it, and only the tangent into the key before gets fixed
        keys.set(time, value, (_CODES["spline"], keys.codes[before][1]))
        keys.codes[before][0] = 1
        if following[1] not in _STEPS:
            following[1] = 1
        return True
    start, end = keys.inputs[before], keys.inputs[after]
    _, _, out_x, out_y = curve.tangents(before)
    in_x, in_y, _, _ = curve.tangents(after)
    if out_x == 0 and out_y == 0:
        # A stepnext tangent that is now fixed lies flat
        out_x = 1.0
    if out_x == 0 or (in_x == 0 and in_y != 0):
        raise NotImplementedError("setKeyframe -insert next to an upright tangent")
    # A stepnext tangent into the key after comes flat
    in_slope = in_y / in_x if in_x else 0.0
    span = (end - start) / fps
    s = (time - start) / (end - start)
    # The slope of the segment there, which is cubic in time
    slope = (
        (6 * s * s - 6 * s) * (curve.values[before] - curve.values[after]) / span
        + (3 * s * s - 4 * s + 1) * out_y / out_x
        + (3 * s * s - 2 * s) * in_slope
    )
    keys.set(time, value, (1, 1))
    left = (time - start) / fps
    right = (end - time) / fps
    keys.fixed[after] = [(left, slope * left), (right, slope * right)]
    # Maya gives the two tangents of the segment the length of one
    keys.fixed[before][1] = _unit((out_x, out_y))
    keys.fixed[after + 1][0] = _unit((in_x, in_y))
    keys.codes[before] = [1, 1]
    following[0] = 1
    if following[1] not in _STEPS:
        following[1] = 1
    return True
