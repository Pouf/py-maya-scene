"""The selection, which `select` makes and commands take when given no node."""

from __future__ import annotations

from collections import OrderedDict
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Collection,
    Iterable,
    NamedTuple,
    Tuple,
)

from ..data.node_types import DEFAULT_NODES
from .component_names import component_texts
from .component_sets import members_of
from .components import (
    as_named,
    component_of,
    components,
    holder_name,
    is_component,
)
from .flags import check_flags, strings
from .held import SelectedKeys
from .nodes import (
    _intermediate,
    is_a,
    is_startup,
    plug_name,
    plug_owners,
    spread,
)
from .transforms import PIVOT_NAMES

if TYPE_CHECKING:
    from ..models.node import Node
    from ..models.scene import Scene
    from .components import Counts
    from .connections import Wiring
    from .names import Names


class Selected(NamedTuple):
    """A node, a plug of it, or components of its shape of one kind."""

    node: Node
    # What follows the node's name, empty for the node itself, the kind for
    # components
    rest: str = ""
    component: bool = False
    # The numbers of the components, of how many along each direction, none
    # for those kept as they were named
    counts: tuple[int, ...] = ()
    picked: Collection[int] = ()
    # The path an instanced node was selected by, empty for another one
    path: str = ""
    # Whether they go by `[*]`, as a polygon command leaves all of a kind
    whole: bool = False
    # Whether each is named alone, as an edge extrusion leaves them
    apart: bool = False

    def place(self) -> str:
        """The path the entry goes by, the first one of a node that lost the
        path it was selected by."""
        return self.path if self.path in self.node.paths else self.node.path

    def texts(self) -> list[str]:
        if self.whole:
            return [f".{self.rest}[*]"]
        if self.apart:
            return [f".{self.rest}[{number}]" for number in self.picked]
        if self.counts:
            return [
                f".{part}"
                for part in component_texts(self.rest, self.counts, self.picked)
            ]
        return [self.rest]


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
    # Only counts for components once symmetric modelling is on
    "symmetry",
)


class Selection:
    """What is selected, in the order it was. Maya starts with nothing
    selected once a file is open, and does not save the selection."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene
        self._entries: list[Selected] = []
        # A node selected takes the place of the keys selected
        self.keys = SelectedKeys()

    def entries(self) -> list[Selected]:
        """The entries of the nodes the scene still has. A deleted node
        leaves the selection, a renamed one stays."""
        order = self.scene._order
        self._entries = [entry for entry in self._entries if id(entry.node) in order]
        return self._entries

    def texts(
        self,
        names: Names,
        once: bool = False,
        listed: bool = False,
        full: bool = False,
        in_dag: bool = False,
    ) -> list[str]:
        """The selection as Maya's names, with `once` a single name for the
        components of one shape in a row, and as `ls` gives them with
        `listed`, whole paths with `full`. With `in_dag` the DAG nodes with
        their components and pivots only."""
        found = []
        shape = None
        for entry in self.entries():
            if in_dag:
                part = entry.component or entry.rest[1:] in PIVOT_NAMES
                if not entry.node.is_dag or (entry.rest and not part):
                    continue
            held = entry.node if entry.component else None
            if once and held is not None and held is shape:
                continue
            shape = held
            if held is not None:
                name = holder_name(names, held, entry.place(), full)
                if _intermediate(held) and not listed:
                    # Its transform does not stand for it
                    name = names.name(held)
            elif full:
                name = entry.place()
            elif entry.path:
                name = names.name(entry.node, entry.place())
            else:
                name = names.name(entry.node)
            texts = [name + rest for rest in entry.texts()]
            found += texts[:1] if once else texts
        return found

    def text(self, names: Names, index: int) -> str | None:
        """One entry of the selection as Maya's name, None when nothing is
        selected."""
        found = self.texts(names)
        return found[index] if found else None

    def take(self, *nodes: Node) -> None:
        """Select only `nodes`, as `createNode` does with what it makes."""
        self._entries = [Selected(node) for node in nodes]
        self.keys.clear()

    def drop(self, nodes: list[Node], parts: bool = False) -> None:
        """Take nodes, those under them and their components out of the
        selection, with `parts` every component. Plugs stay, but those of a
        node given that is selected too."""
        gone = set()
        for node in nodes:
            gone.update(id(below) for below in self.scene._subtree(node))
        asked = {id(node) for node in nodes}
        whole = {id(entry.node) for entry in self.entries() if not entry.rest}
        kept = []
        for entry in self.entries():
            part = entry.component or entry.rest[1:] in PIVOT_NAMES
            if part and parts:
                continue
            plug = entry.rest and not part
            if id(entry.node) not in (asked & whole if plug else gone):
                kept.append(entry)
        self._entries = kept

    def put_last(self, node: Node) -> None:
        """Put a node after the rest, where `rename` leaves the one it takes
        from the selection."""
        entries = self.entries()
        moved = [entry for entry in entries if entry.node is node]
        self._entries = [entry for entry in entries if entry.node is not node] + moved

    def drop_parts(self, shape: Node) -> None:
        """Take the components of a shape out of the selection."""
        kept = []
        for entry in self.entries():
            if not entry.component or entry.node is not shape:
                kept.append(entry)
        self._entries = kept

    def take_parts(
        self,
        shape: Node,
        kind: str,
        count: int,
        picked: Collection[int] | None,
        apart: bool = False,
    ) -> None:
        """Select components of a shape after the rest, of how many it had
        when they were named, all of them for None."""
        whole = picked is None
        picked = range(count) if picked is None else picked
        if not picked:
            return
        numbers = sorted(picked)
        entry = Selected(shape, kind, True, (count,), numbers, whole=whole, apart=apart)
        self._entries = [*self.entries(), entry]
        self.keys.clear()

    def follow(self, copies: list[tuple[Node, Node, str]]) -> None:
        """Select the copies of the nodes that were selected, as `duplicate`
        and `instance` do, each a node, its copy and the path the copy is
        selected by when not its first. The selection stays when they copy
        none of it."""
        selected = {id(entry.node) for entry in self.entries() if not entry.rest}
        taken = [copy for copy in copies if id(copy[0]) in selected]
        if not taken:
            return
        self._entries = [Selected(copy, path=path) for _, copy, path in taken]
        self.keys.clear()

    def take_paths(self, *named: tuple[Node, str]) -> None:
        """Select only instances, each node by one of its paths."""
        self._entries = [Selected(node, path=path) for node, path in named]
        self.keys.clear()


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
        """A node Maya hilites leaves the selection, not its components."""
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
        selection._entries = [
            entry
            for entry in selection.entries()
            if entry.rest or id(entry.node) not in hilited
        ]


def _instance(node: Node, path: str) -> str:
    """The path of an instanced node to keep, empty for another node, which
    has one path."""
    return path if len(node.paths) > 1 else ""


def _named(
    names: Names, wiring: Callable[[], Wiring], word: str, known: Counts
) -> Selected:
    """What a name selects, components on their shape."""
    if "." not in word:
        node, path = names.one(word)
        return Selected(node, path=_instance(node, path))
    if is_component(names, word):
        shape, path, kind, _ = component_of(names, word)
        path = _instance(shape, path)
        kept = as_named(kind, word)
        if kept is not None:
            return Selected(shape, f".{kept}", True, path=path)
        (asked,) = components(wiring(), [word], known)
        return Selected(shape, asked.kind, True, asked.counts, asked.picked, path)
    ((node, _), *more), _ = plug_owners(names, word)
    if more:
        raise ValueError(f"More than one object matches name: {word}")
    return Selected(node, f".{plug_name(node, word.partition('.')[2])}")


# A node, its path as an instance, what follows its name, and a number for
# each run of components
_Key = Tuple["Node", str, str, int]


def _key(entry: Selected, run: int = 0) -> _Key:
    return entry.node, entry.path, entry.rest, run


class _Gathering:
    """Entries of the selection while `select` changes them, in order.
    Components of one kind named one after the other make one entry."""

    def __init__(self, entries: Iterable[Selected] = ()) -> None:
        # Each with the numbers of its components, in order as Maya keeps
        # that of points with several indices
        self._found: OrderedDict[_Key, tuple[Selected, dict[int, None]]] = OrderedDict()
        self._serial = 0
        for entry in entries:
            self._put(entry)

    def _put(self, entry: Selected) -> None:
        key = _key(entry)
        if entry.counts:
            self._serial += 1
            key = _key(entry, self._serial)
        self._found[key] = (entry, dict.fromkeys(entry.picked))

    def _groups(self, entry: Selected) -> list[_Key]:
        named = _key(entry)[:3]
        return [key for key in self._found if key[3] and key[:3] == named]

    def entries(self) -> list[Selected]:
        found = []
        for entry, numbers in self._found.values():
            found.append(entry._replace(picked=numbers) if entry.counts else entry)
        return found

    def remove(self, entry: Selected) -> Collection[int] | None:
        """Take an entry out. Gives the components of it that were selected,
        None for a node or a plug that was not."""
        if not entry.counts:
            gone = self._found.pop(_key(entry), None)
            return None if gone is None else ()
        taken: set[int] = set()
        for key in self._groups(entry):
            held, numbers = self._found[key]
            for number in entry.picked:
                if number in numbers:
                    taken.add(number)
                    del numbers[number]
            if not numbers:
                del self._found[key]
            elif len(numbers) < len(held.picked):
                self._found[key] = (held._replace(whole=False), numbers)
        return taken

    def add(self, entry: Selected, along: bool = False) -> None:
        """An entry named goes last, one selected already too, what comes
        `along` with it stays where it is."""
        if not entry.counts:
            if along and _key(entry) in self._found:
                return
            self.remove(entry)
            self._put(entry)
            return
        groups = self._groups(entry)
        if along and groups:
            self._found[groups[0]][1].update(dict.fromkeys(entry.picked))
            return
        self.remove(entry)
        groups = self._groups(entry)
        if groups and next(reversed(self._found)) == groups[-1]:
            self._found[groups[-1]][1].update(dict.fromkeys(entry.picked))
        else:
            self._put(entry)

    def toggle(self, entry: Selected) -> None:
        taken = self.remove(entry)
        if taken is None:
            self._put(entry)
        elif entry.counts and len(taken) < len(entry.picked):
            left = [number for number in entry.picked if number not in taken]
            self.add(entry._replace(picked=left))


def select(
    names: Names,
    wiring: Callable[[], Wiring],
    selection: Selection,
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """`wiring` is read for components and the members of a set only."""
    check_flags("select", flags, _SELECT_FLAGS)
    if flags.get("clear"):
        selection.take()
        return
    # What the names stand for, and whether it comes along with a name
    picked: list[tuple[Selected, bool]] = []
    everything = bool(flags.get("allDagObjects") or flags.get("all"))
    if flags.get("all"):
        # The nodes Maya does not make itself, those outside the DAG first
        for node in names.nodes:
            if not node.is_dag and not is_startup(node):
                picked.append((Selected(node), False))
    if everything:
        top = [
            node
            for node in names.nodes
            if node.is_dag
            and node.parent_name is None
            and DEFAULT_NODES.get(node.name) != node.type
        ]
        top.sort(key=names.scene._attachment)
        picked += [(Selected(node), False) for node in top]
    words = [] if everything else strings(spread(names, args))
    known: Counts = {}
    # The members of sets come after what is named
    members: list[str] = []
    for word in words:
        entry = _named(names, wiring, word, known)
        if is_a(entry.node, "objectSet") and not (entry.rest or flags.get("noExpand")):
            members += members_of(wiring(), entry.node)
            continue
        picked.append((entry, False))
        if flags.get("hierarchy"):
            picked += [(below, True) for below in _under(entry)]
    for word in members:
        entry = _named(names, wiring, word, known)
        picked.append((entry, True))
        if flags.get("hierarchy"):
            picked += [(below, True) for below in _under(entry)]
    # The first of the flags given counts
    change = "replace"
    for flag in ("replace", "toggle", "deselect", "add"):
        if flags.get(flag):
            change = flag
            break
    if not (words or everything):
        # `toggle` and `deselect` with no argument drop what is selected, and
        # so does an empty list that replaces it
        if change == "replace" if args else change in ("toggle", "deselect"):
            selection.take()
        return
    found = _Gathering(() if change == "replace" else selection.entries())
    if change == "toggle":
        # Name by name, one named twice goes back
        for entry, _ in picked:
            found.toggle(entry)
    else:
        named = _Gathering()
        for entry, along in picked:
            named.add(entry, along)
        for entry in named.entries():
            if change == "deselect":
                found.remove(entry)
            else:
                found.add(entry)
    selection._entries = found.entries()
    selection.keys.clear()


def _under(entry: Selected) -> list[Selected]:
    """What is under a node, but intermediate shapes and what is under a
    shape, measured in Maya 2022."""
    if entry.rest or not entry.node.is_dag:
        return []
    found = []
    for below in entry.node.scene._subtree(entry.node)[1:]:
        if "->" not in below.path and not _intermediate(below):
            if len(below.paths) > 1:
                raise NotImplementedError(f"select of the hierarchy of {below.name}")
            found.append(Selected(below))
    return found
