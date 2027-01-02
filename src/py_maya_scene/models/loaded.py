"""The references whose file is loaded, and what is done to the nodes they
bring, which the scene's own file keeps as reference edits."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from ..binary.scene_chunks import NAMESPACE
from ..dag_paths import path_parts
from .name_index import joined

if TYPE_CHECKING:
    from typing import Iterator

    from ..binary.scene_chunks import ReferenceChunk, ReferenceEdit
    from ..storage.base import ConnectionRecord, SceneStorage
    from .node import Node


def inward(name: str, outside: str, climb: bool = False) -> str:
    """A node name or a DAG path as the edits of a reference in the namespace
    `outside` give it. A name out of there starts with a colon, or with
    `climb` goes up from it with `..`."""
    if not outside:
        return name
    parts = path_parts(name)
    for index in range(0, len(parts), 2):
        part = parts[index]
        if not part or part.startswith(":"):
            continue
        if part.startswith(outside + ":"):
            parts[index] = part[len(outside) + 1 :]
        elif climb:
            held = part.split(":")
            spaces = outside.split(":")
            while len(held) > 1 and spaces and held[0] == spaces[0]:
                del held[0], spaces[0]
            parts[index] = ":".join([".."] * len(spaces) + held)
        else:
            parts[index] = f":{part}"
    return "".join(parts)


def outward(name: str, outside: str) -> str:
    """The name the scene gives to what an edit of a reference in the
    namespace `outside` names."""
    if not outside:
        return name
    parts = path_parts(name)
    for index in range(0, len(parts), 2):
        part = parts[index]
        if not part:
            continue
        if part.startswith(":"):
            parts[index] = part[1:]
            continue
        spaces = outside.split(":")
        while part.startswith("..:"):
            part = part[3:]
            del spaces[-1:]
        parts[index] = ":".join([*spaces, part])
    return "".join(parts)


class Cut(NamedTuple):
    """A connection of a referenced file that was removed. The attributes
    are named as files name them, and `place` is where the file has it among
    its connections."""

    source: Node
    source_attribute: str
    destination: Node
    destination_attribute: str
    next_available: bool
    place: int


class Told(NamedTuple):
    """An edit of a reference, with the plug a connection to a node of the
    file joins, None when nothing is known of it, and whether a connection
    goes to the next free plug of a multi. One that a referenced file made
    has the node of that plug and the namespace its names are relative to in
    the file. `named` is the strings of the edit of such a file before the
    nodes are told where they are, and `locked` is for a connection the scene
    makes into a locked plug. `holder` is the reference node that holds the
    edit."""

    edit: ReferenceEdit
    other: str | None
    next_available: bool = False
    joined: Node | None = None
    outside: str | None = None
    named: list[str] | None = None
    locked: bool = False
    holder: Node | None = None


class Changes:
    """What was done to a referenced node since its file was read."""

    def __init__(self) -> None:
        # The plugs whose value was set, in turn, with whether it was set
        # over a curve or a constraint
        self.values: dict[str, bool] = {}
        # Long names of the plugs an edit sets to a value that is not read
        self.unread: set[str] = set()
        self.locks: dict[str, bool] = {}
        # Long names of attributes, those added, those of the referenced
        # file that changed and those of it removed
        self.added: dict[str, None] = {}
        self.edited: dict[str, None] = {}
        self.removed: dict[str, None] = {}
        self.aliased = False


class Origin(NamedTuple):
    """The scene's own file as it was before its references were loaded."""

    # None once the scene was edited
    data: bytes | None
    # The count of edits once they were
    edits: int
    # What loading them changed in the storage, None when that is not known
    changes: Any = None
    # What the file held for them at the first edit made since
    told: Any = None


class Loaded:
    """A reference whose file is loaded. `node` is the reference node,
    `own_name` its name in the file that makes the reference, `value` what
    that file says of it. `made` holds the references its own file makes,
    loaded or not, each with its reference node."""

    def __init__(
        self,
        node: Node,
        own_name: str,
        value: ReferenceChunk,
        storage: SceneStorage,
        made: list[tuple[ReferenceChunk, Node]],
    ) -> None:
        self.node = node
        self.own_name = own_name
        self.value = value
        self.storage = storage
        # In the format of the scene, once its nodes can be the scene's own
        self.converted: SceneStorage | None = None
        self.made = made
        self.file = Path()
        # The reference nodes, as its file names them, of those of its file
        # that could not be loaded, and of those that were not to load
        self.left: set[str] = set()
        self.late: set[str] = set()
        self.parent: Loaded | None = None
        self.children: list[Loaded] = []
        self.nodes: list[Node] = []
        self.cuts: list[Cut] = []
        # By connection, its place in the file, read at the first cut
        self.places: dict[int, int] = {}
        # What the referenced files that lead here change of the nodes and
        # of their connections, the file that makes the reference first
        self.given: list[tuple[dict[int, Changes], list[Cut]]] = []
        # The edits about the nodes that each file that leads here holds, with
        # the names it gives them, and those of the file that makes the
        # reference about its own nodes
        self.told: list[list[Told]] = []
        self.told_above: list[Told] = []

    @property
    def outside(self) -> str:
        """The namespace its own reference node is in, which the names the
        edits of the file give are relative to."""
        return self.own_name.rpartition(":")[0]

    @property
    def space(self) -> str:
        """The namespace of the nodes, empty for the root one."""
        above = "" if self.parent is None else self.parent.space
        own = self.value.namespace.strip(":") if self.value.flag == NAMESPACE else ""
        return joined(above, self.outside, own)

    @property
    def top(self) -> Loaded:
        """The reference the scene's own file makes."""
        found = self
        while found.parent is not None:
            found = found.parent
        return found

    @property
    def place(self) -> tuple[str, ...]:
        """The own names of the references that lead to this one, but for
        the one of the scene's own file."""
        names = []
        found = self
        while found.parent is not None:
            names.append(found.own_name)
            found = found.parent
        return tuple(reversed(names))

    def place_of(self, record: ConnectionRecord) -> int:
        """The place of a connection among those of the file."""
        if not self.places:
            for place, one in enumerate(self.storage.connections()):
                self.places[id(one)] = place
        return self.places[id(record)]

    def every_cut(self) -> Iterator[Cut]:
        """The connections of the file the scene removed, and those the
        files that lead to it did."""
        for _, cuts in self.given:
            yield from cuts
        yield from self.cuts

    def family(self) -> Iterator[Loaded]:
        """This reference then those its file makes, at every depth."""
        yield self
        for child in self.children:
            yield from child.family()

    def child(self, node: Node) -> Loaded | None:
        """The loaded reference of a reference node of the file."""
        for child in self.children:
            if child.node is node:
                return child
        return None

    def lines(self, depth: int = 2) -> list[ReferenceChunk]:
        """The references under this one, as the scene's own file lists them.
        One that could not be loaded is to load the next time."""
        found = []
        for value, node in self.made:
            child = self.child(node)
            deferred = child is None and value.node not in self.left
            found.append(value._replace(depth=depth, node=node.name, deferred=deferred))
            if child is not None:
                found += child.lines(depth + 1)
        return found
