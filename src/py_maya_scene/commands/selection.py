"""The selection, which `select` makes and commands take when given no node."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Tuple

from ..data.node_types import DEFAULT_NODES
from .connections import members_of
from .flags import check_flags, strings
from .nodes import _intermediate, is_a

if TYPE_CHECKING:
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names

# A node, and the plug or component after its name, empty for the node
Selected = Tuple["Node", str]

_SELECT_FLAGS = (
    "add",
    "deselect",
    "toggle",
    "clear",
    "replace",
    "hierarchy",
    "noExpand",
    "allDagObjects",
)


class Selection:
    """What is selected, in the order it was. Maya starts with nothing
    selected once a file is open, and does not save the selection."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene
        self._entries: list[Selected] = []
        # The path an instanced node was selected by, when not its first
        self._paths: dict[int, str] = {}

    def entries(self) -> list[Selected]:
        """The entries of the nodes the scene still has. A deleted node
        leaves the selection, a renamed one stays."""
        order = self.scene._order
        self._entries = [entry for entry in self._entries if id(entry[0]) in order]
        return self._entries

    def texts(self, names: Names) -> list[str]:
        """The selection as Maya's names."""
        found = []
        for node, rest in self.entries():
            found.append(names.name(node, self._path(node)) + rest)
        return found

    def _path(self, node: Node) -> str | None:
        path = self._paths.get(id(node))
        return path if path in node.paths else None

    def text(self, names: Names, index: int) -> str | None:
        """One entry of the selection as Maya's name, None when nothing is
        selected."""
        entries = self.entries()
        if not entries:
            return None
        node, rest = entries[index]
        return names.name(node, self._path(node)) + rest

    def take(self, *nodes: Node) -> None:
        """Select only `nodes`, as `createNode` does with what it makes."""
        self._entries = [(node, "") for node in nodes]
        self._paths = {}

    def take_paths(self, *named: tuple[Node, str]) -> None:
        """Select only instances, each node by one of its paths."""
        self._entries = [(node, "") for node, _ in named]
        self._paths = {id(node): path for node, path in named}


def _members(names: Names, wiring: Wiring, node: Node) -> list[Selected]:
    """The members `select` takes a set for, components on their transform."""
    found = []
    for member in members_of(wiring, node):
        name, dot, rest = member.partition(".")
        found.append((names.one(name)[0], dot + rest))
    return found


def _gathered(
    entries: list[Selected], picked: list[Selected], along: set[int]
) -> list[Selected]:
    """`entries` with `picked` added in turn. A node named goes last, one
    selected already too, what comes along with it stays where it is."""
    found = list(entries)
    for number, entry in enumerate(picked):
        if entry in found:
            if number in along:
                continue
            found.remove(entry)
        found.append(entry)
    return found


def select(
    names: Names,
    wiring: Callable[[], Wiring],
    selection: Selection,
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """`wiring` is read for the members of a set only."""
    check_flags("select", flags, _SELECT_FLAGS)
    # Nodes are then selected by their first paths
    selection._paths = {}
    if flags.get("clear"):
        selection._entries = []
        return
    picked: list[Selected] = []
    # The places in `picked` of what comes along with a name, under it or
    # in the set it names
    along: set[int] = set()
    if flags.get("allDagObjects"):
        top = [
            node
            for node in names.nodes
            if node.is_dag
            and node.parent_name is None
            and DEFAULT_NODES.get(node.name) != node.type
        ]
        top.sort(key=names.scene._attachment)
        picked += [(node, "") for node in top]
    words = strings(args)
    for word in words:
        if "*" in word or "?" in word:
            # A pattern also finds the nodes Maya hides, which no file holds
            raise NotImplementedError(f"select of {word}")
        name, dot, rest = word.partition(".")
        node, _ = names.one(name)
        if dot:
            # A plug or a component stays as given
            picked.append((node, dot + rest))
        elif is_a(node, "objectSet") and not flags.get("noExpand"):
            for member in _members(names, wiring(), node):
                along.add(len(picked))
                picked.append(member)
        else:
            picked.append((node, ""))
            if not (flags.get("hierarchy") and node.is_dag):
                continue
            # What is under the node, but intermediate shapes and what is
            # under a shape, measured in Maya 2022
            for below in names.scene._subtree(node)[1:]:
                if "->" not in below.path and not _intermediate(below):
                    along.add(len(picked))
                    picked.append((below, ""))
    for node, _ in picked:
        if node.is_dag and len(node.paths) > 1:
            # Maya selects it by its path, which the selection does not keep
            raise NotImplementedError(f"select of the instanced node {node.name}")
    # Nodes compare by identity, an entry stands for itself
    entries = selection.entries()
    chosen = set(picked)
    if flags.get("add"):
        selection._entries = _gathered(entries, picked, along)
    elif flags.get("deselect"):
        selection._entries = [entry for entry in entries if entry not in chosen]
    elif flags.get("toggle"):
        toggled = dict.fromkeys(entries)
        for entry in picked:
            if entry in toggled:
                del toggled[entry]
            else:
                toggled[entry] = None
        selection._entries = list(toggled)
    elif words or flags.get("allDagObjects"):
        selection._entries = _gathered([], picked, along)
