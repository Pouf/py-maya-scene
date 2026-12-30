"""The nodes of a scene by name, its namespaces, and the numbers in the names
of both, since Maya gives no node the name of a namespace."""

from __future__ import annotations

import re
from bisect import bisect_left, insort
from typing import TYPE_CHECKING, Collection, Dict, Iterable, List, Match, Tuple

from ..data.node_types import DEFAULT_NODES

if TYPE_CHECKING:
    from .node import Node

_DIGITS = "0123456789"
_RUNS = re.compile("[0-9]+")
# Every scene has these two namespaces
MAYA_SPACES = ("UI", "shared")


def spaces_of(name: str) -> list[str]:
    """The namespaces a name is in, the outermost first."""
    parts = name.split(":")[:-1]
    return [":".join(parts[:count]) for count in range(1, len(parts) + 1)]


def joined(*spaces: str) -> str:
    """The namespace of each in the one before, the empty ones left out."""
    return ":".join(space for space in spaces if space)


# How a number in a name ranks for the next one, and its value and digits.
# One written with fewer zeros in front comes before a higher one, and zeros
# alone at the end of a name come last, the most zeros first.
_Rank = Tuple[bool, int, int, int]


def _rank_of(run: Match[str]) -> _Rank:
    digits = run.group()
    number = int(digits)
    zeros = len(digits) - len(str(number))
    if not number and run.end() == len(run.string):
        return False, zeros, number, len(digits)
    return True, -zeros, number, len(digits)


class Numbers:
    """The numbers in names, by what comes before them."""

    def __init__(self, names: Iterable[str]) -> None:
        self._ranks: dict[str, list[_Rank]] = {}
        for name in names:
            for run in _RUNS.finditer(name):
                self._ranks.setdefault(name[: run.start()], []).append(_rank_of(run))
        for ranks in self._ranks.values():
            ranks.sort()

    def add(self, name: str) -> None:
        for run in _RUNS.finditer(name):
            insort(self._ranks.setdefault(name[: run.start()], []), _rank_of(run))

    def discard(self, name: str) -> None:
        for run in _RUNS.finditer(name):
            ranks = self._ranks[name[: run.start()]]
            del ranks[bisect_left(ranks, _rank_of(run))]

    def highest(self, stem: str, without: str | None = None) -> _Rank | None:
        """The last rank after a stem, that of the name `without` left out."""
        ranks = self._ranks.get(stem, [])[-2:]
        if without is not None and without.startswith(stem):
            run = _RUNS.match(without, len(stem))
            if run is not None and _rank_of(run) in ranks:
                ranks.remove(_rank_of(run))
        return ranks[-1] if ranks else None


class NameIndex(Dict[str, List["Node"]]):
    """The nodes of each name. `kept` are the namespaces that stay for the
    session with no node in them, which no file holds. The numbers and the
    namespaces of the nodes are read once a name needs them."""

    def __init__(self, nodes: Collection[Node], kept: set[str]) -> None:
        super().__init__()
        self.kept = kept
        self._numbers: Numbers | None = None
        # How many names are in each namespace and those under it
        self._spaces: dict[str, int] | None = None
        for node in nodes:
            self.setdefault(node.name, []).append(node)

    def add(self, node: Node) -> None:
        if node.name not in self:
            if node.name not in DEFAULT_NODES:
                self._count(node.name, True)
            if self._spaces is not None:
                self._enter(self._spaces, node.name)
        self.setdefault(node.name, []).append(node)

    def discard(self, name: str, node: Node) -> None:
        named = self.get(name, [])
        if node in named:
            named.remove(node)
            if not named:
                del self[name]
                if name not in DEFAULT_NODES:
                    self._count(name, False)
                self._leave(name)

    def spaces(self) -> set[str]:
        """Every namespace, those the nodes are in and those kept."""
        return self.kept.union(self._held())

    def is_space(self, name: str) -> bool:
        return name in self.kept or name in self._held()

    def used(self, name: str) -> bool:
        """Whether a node, one of Maya's default nodes or a namespace has
        the name."""
        return name in self or name in DEFAULT_NODES or self.is_space(name)

    def free(self, name: str) -> str:
        """The name, with the number Maya gives it when it is used."""
        return self.numbered(name) if self.used(name) else name

    def keep(self, space: str) -> None:
        if space not in self.kept:
            self.kept.add(space)
            self._count(space, True)

    def forget(self, space: str) -> None:
        if space in self.kept:
            self.kept.discard(space)
            self._count(space, False)

    def _held(self) -> dict[str, int]:
        if self._spaces is None:
            spaces: dict[str, int] = {}
            for name in self:
                self._enter(spaces, name)
            self._spaces = spaces
        return self._spaces

    def _enter(self, spaces: dict[str, int], name: str) -> None:
        if ":" not in name:
            return
        for space in spaces_of(name):
            spaces[space] = spaces.get(space, 0) + 1
            if spaces[space] == 1:
                self._count(space, True)

    def _leave(self, name: str) -> None:
        if self._spaces is None or ":" not in name:
            return
        for space in spaces_of(name):
            self._spaces[space] -= 1
            if not self._spaces[space]:
                del self._spaces[space]
                self._count(space, False)

    def numbered(
        self,
        name: str,
        without: Node | None = None,
        besides: Iterable[str] | Numbers = (),
    ) -> str:
        """The name Maya makes of one that is taken, with the number after
        the highest one that follows it in a name, whatever comes after that
        one and whatever numbers are free below. Names with zeros in front of
        their number count when there are no others. Namespaces count as nodes
        do. `without` leaves out the name of a node, `besides` counts more
        names."""
        if self._numbers is None:
            held = self._held()
            self._numbers = Numbers([*{*self, *DEFAULT_NODES}, *held, *self.kept])
        if not isinstance(besides, Numbers):
            besides = Numbers(besides)
        stem = name.rstrip(_DIGITS)
        own = None
        if without is not None and len(self.get(without.name, ())) == 1:
            own = without.name
        ranks = [self._numbers.highest(stem, own), besides.highest(stem)]
        found = [rank for rank in ranks if rank is not None]
        if not found:
            return f"{stem}1"
        _, _, highest, width = max(found)
        return f"{stem}{highest + 1:0{width}d}"

    def _count(self, name: str, used: bool) -> None:
        if self._numbers is None:
            return
        if used:
            self._numbers.add(name)
        else:
            self._numbers.discard(name)
