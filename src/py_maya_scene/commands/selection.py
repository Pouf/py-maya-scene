"""The selection, which `select` makes and commands take when given no node."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Tuple

from ..data.node_types import DEFAULT_NODES
from .connections import members_of
from .flags import check_flags, strings
from .nodes import _intermediate, is_a, is_startup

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
    "all",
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

    def drop(self, nodes: list[Node]) -> None:
        """Take nodes and those under them out of the selection. Their plugs
        stay."""
        gone = set()
        for node in nodes:
            gone.update(id(below) for below in self.scene._subtree(node))
        kept = [
            entry for entry in self.entries() if entry[1] or id(entry[0]) not in gone
        ]
        self._entries = kept

    def follow(self, copies: list[tuple[Node, Node, str]]) -> None:
        """Select the copies of the nodes that were selected, as `duplicate`
        and `instance` do, each a node, its copy and the path the copy is
        selected by when not its first. The selection stays when they copy
        none of it."""
        selected = {id(node) for node, component in self.entries() if not component}
        taken = [copy for copy in copies if id(copy[0]) in selected]
        if not taken:
            return
        self.take(*[copy for _, copy, _ in taken])
        for _, copy, path in taken:
            if path:
                self._paths[id(copy)] = path

    def take_paths(self, *named: tuple[Node, str]) -> None:
        """Select only instances, each node by one of its paths."""
        self._entries = [(node, "") for node, _ in named]
        self._paths = {id(node): path for node, path in named}


def pick_walk(
    names: Names, selection: Selection, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    """Select the parent of a node with `up`, its first child with `down`,
    the next or the previous of its siblings with `right` and `left`, which
    go round. A node with no parent or no child stays. Given no node, the
    first node of the world Maya did not make, whatever the direction."""
    check_flags("pickWalk", flags, ("direction",))
    direction = flags.get("direction", "right")
    if direction not in ("up", "down", "left", "right"):
        raise NotImplementedError(f"pickWalk {direction}")
    if not strings(args):
        for node in _world(names):
            if DEFAULT_NODES.get(node.name) != node.type:
                selection.take(node)
                return [names.name(node)]
        return None
    walked = []
    world: list[Node] | None = None
    for word in strings(args):
        node, path = names.one(word)
        if not node.is_dag or "." in word or "->" in path:
            raise NotImplementedError(f"pickWalk from {word}")
        found = (node, path)
        under = path.rpartition("|")[0]
        # The parent on the path given, an instance has several
        above = names.one(under)[0] if under else None
        if direction == "up":
            if above is not None:
                found = (above, under)
        elif direction == "down":
            if node.children:
                found = (node.children[0], f"{path}|{node.children[0].name}")
        else:
            # The nodes of the world go round too, Maya's cameras first
            if above is not None:
                beside = above.children
            else:
                if world is None:
                    world = _world(names)
                beside = world
            place = [index for index, child in enumerate(beside) if child is node][0]
            step = 1 if direction == "right" else -1
            other = beside[(place + step) % len(beside)]
            found = (other, f"{under}|{other.name}")
        if found not in walked:
            walked.append(found)
    selection.take_paths(*walked)
    return [names.name(node, path) for node, path in walked]


def _world(names: Names) -> list[Node]:
    return [node for node in names.nodes if node.is_dag and node.parent is None]


class Hilited:
    """The nodes `hilite` marks, in the order they were, none once a file
    opens. Maya does not save them."""

    def __init__(self) -> None:
        self._nodes: list[tuple[Node, str]] = []

    def texts(self, names: Names) -> list[str]:
        self._nodes = [named for named in self._nodes if id(named[0]) in names.order]
        return [names.name(node, path) for node, path in self._nodes]

    def run(
        self,
        names: Names,
        args: tuple[Any, ...],
        flags: dict[str, Any],
        selection: Selection,
    ) -> None:
        """A node Maya hilites leaves the selection."""
        check_flags("hilite", flags, ("replace", "toggle", "unHilite"))
        picked = []
        for word in strings(args):
            picked += names.pick(word)
        if flags.get("replace"):
            self._nodes = []
        for named in picked:
            known = [other for other in self._nodes if other[0] is named[0]]
            if known and (flags.get("unHilite") or flags.get("toggle")):
                self._nodes.remove(known[0])
            elif not known and not flags.get("unHilite"):
                self._nodes.append(named)
        hilited = {id(node) for node, _ in self._nodes}
        selection._entries = [e for e in selection.entries() if id(e[0]) not in hilited]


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
    found = dict.fromkeys(entries)
    for number, entry in enumerate(picked):
        if entry in found:
            if number in along:
                continue
            del found[entry]
        found[entry] = None
    return list(found)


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
    if flags.get("all"):
        # The nodes Maya does not make itself, those outside the DAG first
        loose = [n for n in names.nodes if not n.is_dag and not is_startup(n)]
        picked += [(node, "") for node in loose]
    if flags.get("allDagObjects") or flags.get("all"):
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
    elif words or flags.get("allDagObjects") or flags.get("all"):
        selection._entries = _gathered([], picked, along)
