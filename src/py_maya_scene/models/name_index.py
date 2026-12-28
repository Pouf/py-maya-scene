"""The nodes of a scene by name, its namespaces, and the numbers the names of
both end with, since Maya gives no node the name of a namespace."""

from __future__ import annotations

from bisect import bisect_left, insort
from typing import TYPE_CHECKING, Collection, Dict, List

from ..data.node_types import DEFAULT_NODES

if TYPE_CHECKING:
    from .node import Node

_DIGITS = "0123456789"
# Every scene has these two namespaces
MAYA_SPACES = ("UI", "shared")


def spaces_of(name: str) -> list[str]:
    """The namespaces a name is in, the outermost first."""
    parts = name.split(":")[:-1]
    return [":".join(parts[:count]) for count in range(1, len(parts) + 1)]


def joined(*spaces: str) -> str:
    """The namespace of each in the one before, the empty ones left out."""
    return ":".join(space for space in spaces if space)


class _Numbers:
    """The numbers in use after one stem, those written with zeros in front
    apart, each with its width."""

    def __init__(self) -> None:
        self.plain: list[int] = []
        self.padded: list[tuple[int, int]] = []

    def add(self, digits: str) -> None:
        if _is_padded(digits):
            insort(self.padded, (int(digits), len(digits)))
        else:
            insort(self.plain, int(digits))

    def discard(self, digits: str) -> None:
        if _is_padded(digits):
            del self.padded[bisect_left(self.padded, (int(digits), len(digits)))]
        else:
            del self.plain[bisect_left(self.plain, int(digits))]


class NameIndex(Dict[str, List["Node"]]):
    """The nodes of each name. `kept` are the namespaces that stay for the
    session with no node in them, which no file holds. The numbers and the
    namespaces of the nodes are read once a name needs them."""

    def __init__(self, nodes: Collection[Node], kept: set[str]) -> None:
        super().__init__()
        self.kept = kept
        self._numbers: dict[str, _Numbers] | None = None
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
        self, name: str, without: Node | None = None, besides: Collection[str] = ()
    ) -> str:
        """The name Maya makes of one that is taken, with the number after
        the highest one that ends such a name, whatever numbers are free
        below. Names with zeros in front of their number count when there
        are no others. Namespaces count as nodes do. `without` leaves out
        the name of a node, `besides` counts more names."""
        if self._numbers is None:
            held = self._held()
            self._numbers = {}
            for used in [*{*self, *DEFAULT_NODES}, *held, *self.kept]:
                self._count(used, True)
        stem = name.rstrip(_DIGITS)
        numbers = self._numbers.get(stem) or _Numbers()
        plain, padded = numbers.plain, numbers.padded
        extra = _Numbers()
        for other in besides:
            if other.rstrip(_DIGITS) == stem != other:
                extra.add(other[len(stem) :])
        own = None if without is None else without.name
        if own is not None and own.rstrip(_DIGITS) == stem != own:
            if len(self.get(own, ())) == 1:
                kept = _Numbers()
                kept.plain, kept.padded = list(plain), list(padded)
                kept.discard(own[len(stem) :])
                plain, padded = kept.plain, kept.padded
        highest = max(plain[-1:] + extra.plain[-1:], default=None)
        if highest is not None:
            return f"{stem}{highest + 1}"
        widest = max(padded[-1:] + extra.padded[-1:], default=None)
        if widest is not None:
            return f"{stem}{widest[0] + 1:0{widest[1]}d}"
        return f"{stem}1"

    def _count(self, name: str, used: bool) -> None:
        stem = name.rstrip(_DIGITS)
        if self._numbers is None or stem == name:
            return
        numbers = self._numbers.setdefault(stem, _Numbers())
        if used:
            numbers.add(name[len(stem) :])
        else:
            numbers.discard(name[len(stem) :])


def _is_padded(digits: str) -> bool:
    return len(digits) > 1 and digits.startswith("0")
