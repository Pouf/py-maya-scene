"""How components are named, the numbers in `vtx[0:3]` and the texts Maya
writes for numbers."""

from __future__ import annotations

import re
from typing import Iterable

from ..attribute_paths import index_text
from .nodes import bracket_sides


def places_of(number: int, counts: tuple[int, ...]) -> tuple[int, ...]:
    """The index along each direction of a component by its number."""
    if len(counts) == 3:
        across, up, _ = counts
        return number % across, number // across % up, number // (across * up)
    if len(counts) == 2:
        return divmod(number, counts[1])
    return (number,)


def total_of(counts: tuple[int, ...]) -> int:
    total = 1
    for count in counts:
        total *= count
    return total


def component_texts(
    kind: str, counts: tuple[int, ...], picked: Iterable[int]
) -> list[str]:
    """Components as Maya writes them, consecutive ones as one range. Those
    with several indices keep the order they were picked in."""
    if len(counts) == 1:
        return ranges(kind, list(picked))
    if kind == "vtxFace":
        return corner_texts([divmod(number, counts[1]) for number in picked])
    chosen = [places_of(number, counts) for number in dict.fromkeys(picked)]
    if len(chosen) == total_of(counts):
        return [kind + "".join(index_text(0, n - 1) for n in counts)]
    found = []
    # A surface goes along v first, a lattice along s
    first, then = (0, 1) if len(counts) == 3 else (1, 0)
    start = 0
    while start < len(chosen):
        row = _run(chosen, start, first)
        rows, end = 1, start + row
        while True:
            same = 0
            while same < row and end + same < len(chosen):
                if chosen[end + same] != _beside(chosen[start + same], then, rows):
                    break
                same += 1
            if same < row:
                break
            rows, end = rows + 1, end + row
        if len(counts) == 3 and row == rows == 1:
            end = start + _run(chosen, start, 2)
        found.append((chosen[start], chosen[end - 1]))
        if 0 < same < row:
            # The part of a row that went on the block stands alone
            found.append((chosen[end], chosen[end + same - 1]))
            end += same
        start = end
    texts = []
    for low, high in found:
        texts.append(kind + "".join(index_text(a, b) for a, b in zip(low, high)))
    return texts


def corner_texts(corners: Iterable[tuple[int, int]]) -> list[str]:
    """Corners as Maya writes them, each joined to those before it when the
    vertex or the face alone goes up by one."""
    found: list[tuple[int, int, int, int]] = []
    for vertex, face in corners:
        if found:
            low, high, first, last = found[-1]
            if first == last == face and vertex == high + 1:
                found[-1] = (low, vertex, first, last)
                continue
            if low == high == vertex and face == last + 1:
                found[-1] = (low, high, first, face)
                continue
        found.append((vertex, vertex, face, face))
    return [f"vtxFace{index_text(a, b)}{index_text(c, d)}" for a, b, c, d in found]


def _beside(place: tuple[int, ...], axis: int, step: int) -> tuple[int, ...]:
    return place[:axis] + (place[axis] + step,) + place[axis + 1 :]


def _run(chosen: list[tuple[int, ...]], start: int, axis: int) -> int:
    """How many components go up one by one along a direction."""
    count = 1
    while start + count < len(chosen) and chosen[start + count] == _beside(
        chosen[start], axis, count
    ):
        count += 1
    return count


def bracket_numbers(bracket: str, count: int, text: str) -> range:
    """The indices one bracket of a component name picks among `count`. A
    side left out or `*` is that end, and so is a number past it."""
    sides = bracket_sides(bracket)
    if sides is None:
        raise TypeError(f"Object {text} is invalid")
    ends = []
    for side, end in zip(sides, (0, count - 1)):
        if side in ("", "*"):
            ends.append(end)
        elif re.fullmatch(r"-?\d+", side):
            ends.append(max(0, min(int(side), count - 1)))
        else:
            raise NotImplementedError(f"the component {text}")
    if ends[0] > ends[1] or not count:
        raise ValueError(f"No object matches name: {text}")
    return range(ends[0], ends[1] + 1)


def ranges(kind: str, indices: list[int]) -> list[str]:
    """Indices as Maya writes them, consecutive ones as one range."""
    found = []
    ordered = sorted(set(indices))
    start = None
    previous = None
    for index in ordered + [None]:
        if index is not None and previous is not None and index == previous + 1:
            previous = index
            continue
        if start is not None and previous is not None:
            found.append(kind + index_text(start, previous))
        start = previous = index
    return found


def numbers_in(texts: list[str], sizes: tuple[int, ...]) -> list[int]:
    """The points `vtx[0:3]` or `cv[1][*]` name, by number, in a geometry of
    `sizes` points along each side. A lattice counts along its first side
    first, a surface along its last. Sides left out are taken whole."""
    found = []
    for text in texts:
        numbers = [0]
        brackets = text.split("[")[1:]
        brackets += ["*]"] * (len(sizes) - len(brackets))
        parts = list(zip(brackets, sizes))
        if text.startswith("pt"):
            parts.reverse()
        for part, size in parts:
            start, _, end = part.rstrip("]").partition(":")
            span = range(size)
            if start != "*":
                span = range(int(start), int(end or start) + 1)
            numbers = [number * size + step for number in numbers for step in span]
        found += numbers
    return found
