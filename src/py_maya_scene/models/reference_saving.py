"""What the scene's own file holds for the references whose file is loaded.
The edits of their nodes, placeholders for the connections to them and a
foster parent for what is under them."""

from __future__ import annotations

import uuid
from collections import Counter
from itertools import count
from typing import TYPE_CHECKING, Any, Iterator, NamedTuple, Tuple

from ..attribute_paths import root_name
from ..binary.scene_chunks import ReferenceEdit, ReferenceEdits
from ..dag_paths import below
from ..storage.base import RecordFlags
from ..storage.ma import addattr_words
from .loaded import Told, inward
from .loading import placeholder
from .reference_values import edit_name, value_edits

if TYPE_CHECKING:
    from ..binary.scene_chunks import EditGroup
    from ..storage.base import (
        AttributeRecord,
        ConnectionRecord,
        NodeRecord,
        SceneStorage,
    )
    from .attribute import Attribute
    from .loaded import Loaded
    from .node import Node
    from .scene import Scene

# The words of an `addAttr` that an edit gives apart
_NAME_FLAGS = ("-sn ", "-ln ")


class Link(NamedTuple):
    """New ends for a connection of the scene's own file."""

    index: int
    source: str
    destination: str
    next_available: bool


class Given(NamedTuple):
    """What a placeholder gives, in centimetres and radians."""

    kind: str
    value: Any


class Plan(NamedTuple):
    """What to write in the scene's own file, whose nodes and connections go
    by their place in it."""

    edits: list[tuple[int, ReferenceEdits]]
    # The name of each new foster parent, with that of its reference node
    fosters: list[tuple[str, str]]
    # The nodes under a referenced one and those under them, parents first,
    # each with its parent
    parents: list[tuple[int, str]]
    # The node and the extra parent of instance records that change
    instances: list[tuple[int, str, str]]
    links: list[Link]
    # By reference node, the source of each placeholder, None for one that
    # something of the scene drives
    held: dict[int, dict[int, str | None]]
    # By reference node, the placeholders of the edits that wait, which keep
    # what they give
    waiting: dict[int, set[int]]


def _named_from(edit: ReferenceEdit, outside: str, climb: bool = True) -> ReferenceEdit:
    """An edit with names relative to the namespace of its reference node.
    A file goes up from it with `climb` in the names of parents."""

    def named(role: str, text: str) -> str:
        if role not in "npd":
            return text
        name, dot, attribute = text.partition(".")
        return inward(name, outside, climb and edit.kind == 0) + dot + attribute

    return edit.mapped(named)


def _addattr_strings(node: Node, long: str) -> list[str]:
    """The names and the arguments of the `addAttr` edit of an attribute."""
    attr = node._record.added_attr(long)
    assert attr is not None  # noted when it was added
    words = []
    for word in addattr_words(attr):
        if not word.startswith(_NAME_FLAGS):
            flag, _, value = word.partition(" ")
            words.append(f"{flag} 1" if value == "true" else word)
    return [attr.long_name, attr.short_name, "".join(f" {word}" for word in words)]


class _Noted(NamedTuple):
    """An edit with the references it names a node of, and what is at the
    other end of a connection to the outside."""

    edit: ReferenceEdit
    about: tuple[Loaded, ...]
    other: _End | None = None
    next_available: bool = False
    # Where a connection goes
    destination: _End | None = None


def _holders(first: Loaded, second: Loaded) -> list[Loaded]:
    """The references whose groups hold an edit about nodes of two of a
    file, the one under the other, or both when neither is."""
    if second.place[: len(first.place)] == first.place:
        return [second]
    if first.place[: len(second.place)] == second.place:
        return [first]
    return [first, second]


class _End:
    """One end of a connection, with the reference its node goes with."""

    def __init__(self, scene: Scene, plug: str) -> None:
        self.name, _, self.attribute = plug.partition(".")
        self.node = scene._named(self.name)
        self.reference: Loaded | None = None
        self.plug = plug
        # The plug once the reference is gone
        self.stored = plug


# The ends of a connection, how its edit tells them, `-nextAvailable`
_Joined = Tuple[_End, _End, int, bool]


class _Walk:
    """The order Maya comes to the connections of references in, node by node
    and plug by plug. It takes one between two nodes it goes through at the
    node it goes into."""

    def __init__(self, scene: Scene, tops: list[Loaded], together: bool) -> None:
        self.scene = scene
        self.together = together
        self.nodes: dict[int, int] = {}
        for top in tops:
            for reference in top.family():
                for node in reference.nodes:
                    self.nodes[id(node)] = len(self.nodes)
        self.plugs: dict[int, dict[str, int]] = {}

    def place(self, joined: _Joined) -> tuple[int, int]:
        source, destination, side, _ = joined
        end = source if side in (1, 3) else destination
        if side == 1 and self.together and id(destination.node) in self.nodes:
            end = destination
        node = end.node
        assert node is not None  # a node of a reference
        plugs = self.plugs.get(id(node))
        if plugs is None:
            listed = self.scene._plugs_in_turn(node, self._connected(node))
            plugs = {plug: place for place, plug in enumerate(listed)}
            self.plugs[id(node)] = plugs
        return self.nodes[id(node)], plugs[end.attribute]

    def _connected(self, node: Node) -> list[tuple[ConnectionRecord | None, str]]:
        """The plugs of a node, by the connections of the file and in it."""
        found: list[tuple[ConnectionRecord | None, str]] = []
        for record in self.scene._links_naming([node.name]):
            for plug in (record.source, record.destination):
                name, _, attribute = plug.partition(".")
                if self.scene._named(name) is node:
                    found.append((record, attribute))
        return found


class _Planner:
    def __init__(self, scene: Scene, tops: list[Loaded]) -> None:
        self.scene = scene
        self.tops = tops
        self.ids = {id(top) for top in tops}
        # By node and by the reference the edit is about
        self.paths: dict[tuple[int, int], str] = {}
        self.fosters: dict[int, str] = {}
        self.new_fosters: list[tuple[str, str]] = []
        self.groups: dict[int, list[_Noted]] = {}
        # By reference node, the source of each placeholder
        self.held: dict[int, dict[int, str | None]] = {id(top): {} for top in tops}
        self.waiting: dict[int, set[int]] = {}
        # How many nodes of each name the file has once the others are gone
        self.counts: Counter[str] | None = None
        # By the name a connection gives a node, whether it goes or moves
        self.changed: dict[str, bool] = {}

    def going(self, node: Node | None) -> Loaded | None:
        """The reference a node goes with, None for a node that stays."""
        reference = None if node is None else node._reference
        if reference is None or id(reference.top) not in self.ids:
            return None
        return reference

    def foster(self, top: Loaded) -> str:
        """The name of the foster parent of a reference."""
        held = self.fosters.get(id(top))
        if held is None:
            node = self.scene._foster_parent(top.node)
            if node is not None:
                held = node.name
            else:
                held = self.scene._names().free(f"{top.node.name}fosterParent1")
                self.new_fosters.append((held, top.node.name))
            self.fosters[id(top)] = held
        return held

    def path(self, node: Node, about: Loaded | None = None) -> str:
        """The name edits give a node, a full path in the DAG. A node under one
        of another file is under a foster parent, but in the edits `about` a
        reference that file does not come with, when both are of one family.
        For them it is where it is."""
        if not node.is_dag:
            return f":{node.name}" if node.is_default else node.name
        key = id(about)
        chain = []
        current = node
        prefix = None
        while True:
            held = self.paths.get((id(current), key))
            if held is not None:
                prefix = below(held, current._is_shape)
                break
            chain.append(current)
            above = current.parent
            if above is None:
                break
            reference = self.going(above)
            own = self.going(current)
            away = reference is not None and (
                about is None
                or reference.top is not about.top
                or reference.place[: len(about.place)] == about.place
            )
            if reference is not None and reference is not own and away:
                if own is None:
                    prefix = f"|{self.foster(reference.top)}|"
                    break
                while own is not None and reference is not None:
                    if reference.parent is own:
                        # Where the file that has the node keeps it
                        prefix = f"|{reference.node.name}fosterParent1|"
                    reference = reference.parent
                if prefix is not None:
                    break
            current = above
        for current in reversed(chain):
            # A parent no file has keeps its place in the path
            path = current.path if prefix is None else prefix + current.name
            self.paths[id(current), key] = path
            prefix = below(path, current._is_shape)
        return self.paths[id(node), key]

    def stored(self, node: Node) -> str:
        """The name the file gives a node that stays."""
        if node.is_default:
            return f":{node.name}"
        if self.counts is None:
            nodes = [one.name for one in self.scene._nodes if self.going(one) is None]
            self.counts = Counter(nodes)
        if node.is_dag and (self.counts[node.name] > 1 or len(node.paths) > 1):
            return self.path(node)
        return node.name

    def add(
        self, reference: Loaded, kind: int, strings: list[str], *about: Loaded
    ) -> None:
        noted = _Noted(ReferenceEdit(kind, None, strings), about or (reference,))
        self.groups.setdefault(id(reference), []).append(noted)

    def adopt(self, own: list[Node]) -> list[tuple[int, str]]:
        """The new parents of the nodes under a referenced one and of those
        under them. Notes the edits that put them where they are, in the
        order of the DAG. Maya puts each node before the last under a foster
        parent."""
        index = {id(node): place for place, node in enumerate(own)}
        under_one = []
        for node in own:
            above = None if node.parent_name is None else node.parent
            reference = self.going(above)
            if above is not None and reference is not None:
                under_one.append((node, above, reference))
        if len(under_one) > 1:
            roots = self.scene._roots()
            under_one.sort(key=lambda held: _dag_place(self.scene, held[0], roots))
        for node, above, reference in under_one:
            path = self.path(above, reference)
            self.add(reference, 0, [self.path(node, reference), path, "-s -r "])
        found = []
        moved = set()
        for node, _, reference in reversed(under_one):
            for under in self.scene._own_subtree(node):
                if id(under) not in index or id(under) in moved:
                    # Of another reference, or under a node of one
                    continue
                moved.add(id(under))
                parent = self.foster(reference.top)
                if under is not node:
                    held = under.parent
                    assert held is not None  # the walk came through it
                    parent = self.stored(held)
                found.append((index[id(under)], parent))
        return found

    def instance(self) -> list[tuple[int, str, str]]:
        """New names for the instance records about nodes under a referenced
        one. Notes the edits that put an instance there."""
        found = []
        for index, record in enumerate(self.scene._own_storage().instances()):
            child = self.scene._find(record.child, primary=True)
            parent = self.scene._find(record.parent)
            if child is None or parent is None:
                continue
            path = self.path(child)
            reference = self.going(parent)
            if reference is not None:
                name = self.foster(reference.top)
                strings = [f"|{name}|{child.name}", self.path(parent, reference)]
                self.add(reference, 0, [*strings, "-s -r "])
            elif path == child.path and self.path(parent) == parent.path:
                continue
            else:
                name = self.stored(parent)
            found.append((index, path, name))
        return found

    def note_changes(self, reference: Loaded, whole: bool) -> None:
        """Note the edits of what was done to the nodes of a reference, or
        only which nodes unless `whole`. Those its group holds need none."""
        group = self.scene._group_of(reference.node)
        for node in reference.nodes:
            above = None if node.parent_name is None else node.parent
            if above is not None and above is not group:
                held = above._reference
                if held is None or held.top is not reference.top:
                    strings = [f"|{node.name}", self.path(above, reference), "-s -r "]
                    self.add(reference, 0, strings)
            changes = node._changes
            if changes is None:
                continue
            path = self.path(node, reference)
            if not whole:
                self.add(reference, 2, [path])
                continue
            for long in changes.added:
                self.add(reference, 1, [path, *_addattr_strings(node, long)])
            for long in changes.edited:
                long, short, arguments = _addattr_strings(node, long)
                self.add(reference, 1, [path, long, short, f" -e{arguments}"])
            for long in changes.removed:
                self.add(reference, 4, [path, long, ""])
            for name, arguments in value_edits(node, changes.values):
                self.add(reference, 2, [path, name, arguments])
            if changes.aliased and node._record.aliases():
                pairs = node._record.aliases()
                words = " ".join(f'"{name}"' for name in pairs)
                arguments = f' -type "attributeAlias" {len(pairs)} {words}'
                self.add(reference, 2, [path, "attributeAliasList", arguments])
            for name, locked in changes.locks.items():
                strings = [path, edit_name(node.attr(name))]
                self.add(reference, 8 if locked else 9, strings)
        for cut in reference.cuts:
            source = cut.source.attr(cut.source_attribute)
            destination = cut.destination.attr(cut.destination_attribute)
            strings = [self.plug(source, reference), self.plug(destination, reference)]
            strings.append("-na" if cut.next_available else "")
            first, second = cut.source._reference, cut.destination._reference
            if first is None or second is None:
                # Maya shares the other node, a default one, between files
                self.add(reference, 3, strings)
                continue
            holders = _holders(first, second)
            if len(holders) == 1:
                self.add(holders[0], 3, strings, first, second)
                continue
            for holder in holders:
                self.add(holder, 3, strings)

    def plug(self, attribute: Attribute, about: Loaded) -> str:
        """A plug as the edits about a reference name it."""
        return f"{self.path(attribute.node, about)}.{edit_name(attribute)}"

    def replaced(self) -> dict[tuple[int, str], str]:
        """By source plug, the plug that a connection of a referenced file
        that was cut came into."""
        found = {}
        for top in self.tops:
            for reference in top.family():
                for cut in reference.cuts:
                    node = cut.destination
                    name = self.scene._stored_name(node, node.path)
                    plug = f"{name}.{cut.destination_attribute}"
                    found[id(cut.source), cut.source_attribute] = plug
        return found

    def join(self, moved: set[int], together: bool) -> list[Link]:
        """New ends for the connections to nodes that go and to those of
        `moved`. Notes the edits that connect the referenced ends, of all
        references `together` as a save does or of each on its own."""
        links = []
        joined: dict[int, list[_Joined]] = {}
        for index, record in enumerate(self.scene._own_storage().connections()):
            ends = self._ends(record, moved)
            if ends is None:
                continue
            links.append((index, ends, record.next_available))
            source, destination = ends
            first, second = source.reference, destination.reference
            if first is not None and second is not None and first.top is second.top:
                holders = _holders(first, second)
                if len(holders) == 1:
                    # One edit tells both ends
                    held = joined.setdefault(id(holders[0]), [])
                    held.append((source, destination, 0, record.next_available))
                    continue
            for position, end in enumerate(ends):
                if end.reference is not None:
                    side = self._side(position, ends[1 - position])
                    held = joined.setdefault(id(end.reference), [])
                    held.append((source, destination, side, record.next_available))
        replaced = self.replaced()
        walk = _Walk(self.scene, self.tops, together)
        for top in self.tops:
            sources = self.held[id(top)]
            self.waiting[id(top)] = self._used(top)
            waiting = self.waiting[id(top)]
            free = (number for number in count(1) if number not in waiting)
            for reference in top.family():
                held = joined.get(id(reference), [])
                held.sort(key=walk.place)
                for one in held:
                    noted = self._connected(reference, one, sources, free, replaced)
                    self.groups.setdefault(id(reference), []).append(noted)
        found = []
        for index, (source, destination), next_available in links:
            kept = next_available and destination.reference is None
            found.append(Link(index, source.stored, destination.stored, kept))
        return found

    def _connected(
        self,
        reference: Loaded,
        joined: _Joined,
        sources: dict[int, str | None],
        free: Iterator[int],
        replaced: dict[tuple[int, str], str],
    ) -> _Noted:
        """The edit that joins the ends in a reference to the next `free`
        placeholders. Notes what drives each in `sources`."""
        source, destination, side, next_available = joined
        ends = [source, destination]
        if side:
            ends = [source] if side in (1, 3) else [destination]
        holder = reference.top.node.name
        strings = [holder]
        numbers = []
        for end in ends:
            assert end.node is not None  # a node of the reference
            strings.append(self.plug(end.node.attr(end.attribute), reference))
            number = next(free)
            sources[number] = source.plug if end is source else None
            end.stored = f"{holder}.phl[{number}]"
            numbers.append(f"{holder}.placeHolderList[{number}]")
        extra = ""
        if ends[0] is source:
            extra = replaced.get((id(source.node), source.attribute), "")
        edit = ReferenceEdit(5, side, [*strings, *numbers, extra])
        about = tuple(end.reference for end in ends if end.reference is not None)
        other = None
        if side:
            other = destination if ends[0] is source else source
        return _Noted(edit, about, other, next_available, destination)

    def _ends(self, record: ConnectionRecord, moved: set[int]) -> list[_End] | None:
        """The ends of a connection, None when both stay as they are."""
        plugs = (record.source, record.destination)
        changed = False
        for plug in plugs:
            name = plug.partition(".")[0]
            known = self.changed.get(name)
            if known is None:
                node = self.scene._named(name)
                known = self.going(node) is not None or id(node) in moved
                self.changed[name] = known
            changed = changed or known
        if not changed:
            return None
        ends = [_End(self.scene, plug) for plug in plugs]
        for end in ends:
            end.reference = self.going(end.node)
            if end.reference is None and end.node is not None:
                end.stored = f"{self.stored(end.node)}.{end.attribute}"
        return ends

    def _used(self, top: Loaded) -> set[int]:
        """The placeholders of the edits that could not be made."""
        return {index for index, _, _ in self.scene._placeholder_links(top.node)}

    @staticmethod
    def _side(position: int, other: _End) -> int:
        """How an edit tells which end of a connection it is about, and
        whether the other one is in another reference."""
        node = other.node
        if node is not None:
            if node._reference is not None or placeholder(other.attribute) is not None:
                return 2 if position else 1
        return 4 if position else 3


def _dag_place(scene: Scene, node: Node, roots: list[Node]) -> list[int]:
    """Where a node comes in the DAG, by its place under each node above and
    among the `roots`."""
    places = []
    current = node
    while True:
        above = current.parent
        siblings = roots if above is None else scene._child_nodes(above)
        places.append(siblings.index(current))
        if above is None:
            return places[::-1]
        current = above


def own_nodes(scene: Scene) -> list[Node]:
    """The nodes of the scene's own file, in its order."""
    by_record = {id(node._record): node for node in scene._nodes}
    return [by_record[id(record)] for record in scene._own_storage().nodes()]


def _planned(
    scene: Scene,
    tops: list[Loaded],
    own: list[Node],
    together: bool,
    whole: bool = True,
) -> tuple[_Planner, list[tuple[int, str]], list[tuple[int, str, str]], list[Link]]:
    """The edits of references noted, with the new parents of nodes, the new
    names of instances and the new ends of connections."""
    planner = _Planner(scene, tops)
    parents = planner.adopt(own)
    instances = planner.instance()
    adopted = {key: len(group) for key, group in planner.groups.items()}
    for top in tops:
        for reference in top.family():
            planner.note_changes(reference, whole)
    for key, first in adopted.items():
        # What goes under a referenced node is named by where that node goes
        group = planner.groups[key]
        planner.groups[key] = group[first:] + group[:first]
    moved = {id(own[place]) for place, _ in parents}
    return planner, parents, instances, planner.join(moved, together)


def edit_path(scene: Scene, node: Node, about: Loaded) -> str:
    """The name the edits about a loaded reference give a node."""
    return _Planner(scene, [about.top]).path(node, about)


def live_edits(scene: Scene, loaded: Loaded) -> list[Told]:
    """The edits the scene makes now that name a node of a loaded reference,
    sorted by kind."""
    top = loaded.top
    planner, _, _, _ = _planned(scene, [top], own_nodes(scene), False)
    found = []
    for reference in top.family():
        for noted in planner.groups.get(id(reference), []):
            if all(one is not loaded for one in noted.about):
                continue
            other = None
            end = noted.other
            if end is not None and end.node is not None:
                plug = planner.plug(end.node.attr(end.attribute), reference)
                other = inward(plug.partition(".")[0], top.outside)
                other += "." + plug.partition(".")[2]
            named = _named_from(noted.edit, top.outside, climb=False)
            goes = noted.destination
            locked = False
            if goes is not None and goes.node is not None:
                locked = goes.node.attr(goes.attribute).locked
            stored = None
            if named.kind == 0:
                # Its nodes are listed as the file names them
                stored = _named_from(noted.edit, top.outside).strings
            told = Told(named, other, noted.next_available, locked=locked)
            found.append(told._replace(named=stored, holder=top.node))
    found.sort(key=lambda told: told.edit.kind)
    return found


def told_by(scene: Scene) -> tuple[Any, ...]:
    """What the file holds for the loaded references that an edit of the
    scene's own nodes can change, by the nodes and the connections it has."""
    own = own_nodes(scene)
    planned = _planned(scene, scene._loaded, own, True, whole=False)
    planner, parents, instances, links = planned
    storage = scene._own_storage()
    connections, records = storage.connections(), storage.instances()
    edits = {}
    for key, group in planner.groups.items():
        edits[key] = [noted.edit for noted in group]
    return (
        [top.node.attr("ed").value for top in scene._loaded],
        edits,
        planner.new_fosters,
        planner.held,
        planner.waiting,
        [(own[place], parent) for place, parent in parents],
        [(records[i].child, records[i].parent, *names) for i, *names in instances],
        [(connections[link.index], link[1:]) for link in links],
    )


def plan(scene: Scene, tops: list[Loaded], applied: bool) -> Plan:
    """What the scene's own file holds for references whose nodes it does
    not have. Their edits are `applied` while the references are loaded,
    those of unloaded ones are all in the first section."""
    own = own_nodes(scene)
    planner, parents, instances, links = _planned(scene, tops, own, True)
    index = {id(node): place for place, node in enumerate(own)}
    edits = []
    for top in tops:
        value = top.node.attr("ed").value
        failed: dict[str, list[ReferenceEdit]] = {}
        if isinstance(value, ReferenceEdits):
            failed = value.groups()
        made: list[EditGroup] = []
        for reference in top.family():
            group = [noted.edit for noted in planner.groups.get(id(reference), [])]
            if top.outside:
                group = [_named_from(edit, top.outside) for edit in group]
            # The sort keeps the order of the edits of one kind
            group.sort(key=lambda edit: edit.kind)
            owner = inward(reference.node.name, top.outside)
            held = failed.setdefault(owner, [])
            if not applied:
                held += group
            elif group:
                made.append((owner, group))
        sections = [list(failed.items()), made]
        edits.append((index[id(top.node)], ReferenceEdits(top.node.name, sections)))
    held = {index[id(top.node)]: planner.held[id(top)] for top in tops}
    waiting = {index[id(top.node)]: planner.waiting[id(top)] for top in tops}
    fosters = planner.new_fosters
    return Plan(edits, fosters, parents, instances, links, held, waiting)


def placeholder_value(records: list[AttributeRecord]) -> Given | None:
    """The value the file stores for a placeholder of a reference node."""
    for record in records:
        if record.type == "STR":
            return Given("string", record.get_value())
        matrix = record.data()
        if matrix is not None:
            return Given("matrix", matrix)
        found = record.numbers([None])
        if found is not None:
            values = found[0]
            kind = "double" if len(values) == 1 else f"double{len(values)}"
            return Given(kind, values)
    return None


def write_placeholder(node: NodeRecord, number: int, value: Given) -> None:
    """Write what a placeholder of a reference node gives."""
    name = f"phl[{number}]"
    if value.kind == "matrix":
        node.add_typed(name, "matrix", value.value)
        return
    unsaid = RecordFlags(None, None, None)
    if value.kind == "string":
        node.add_record(name, "string", [None], value.value, unsaid, unsaid)
    else:
        kinds = [None] * len(value.value)
        node.add_record(name, value.kind, kinds, value.value, unsaid, unsaid)


def _write_placeholders(node: NodeRecord, given: dict[int, Given | None]) -> None:
    """Write what the placeholders of a reference node give, none for one
    that something of the scene drives or whose value is not known."""
    if len(given) > 1:
        node.add_size("phl", len(given))
    for number, value in sorted(given.items()):
        if value is not None:
            write_placeholder(node, number, value)


def write(
    storage: SceneStorage,
    wanted: Plan,
    given: dict[int, dict[int, Given | None]] | None = None,
) -> None:
    """Write a plan in the storage of the file it is about. `given` is what
    the placeholders give by reference node, zero while they give nothing."""
    nodes = list(storage.nodes())
    connections = list(storage.connections())
    for name, _ in wanted.fosters:
        uid = str(uuid.uuid4()).upper()
        foster = storage.add_node("fosterParent", name, None, uid, True, False)
        unsaid = RecordFlags(None, None, None)
        foster.add_record("g", "bool", [None], [1.0], unsaid, unsaid)
    if wanted.parents:
        storage.move_last([nodes[place] for place, _ in wanted.parents])
        for place, parent in wanted.parents:
            nodes[place].set_parent_name(parent)
    if wanted.instances:
        records = list(storage.instances())
        moved = []
        for index, child, parent in wanted.instances:
            records[index].set_names(child, parent)
            moved.append(records[index])
        storage.move_instances_last(moved)
    for link in wanted.links:
        record = connections[link.index]
        if (record.source, record.destination) != (link.source, link.destination):
            record.set_plugs(link.source, link.destination)
        if record.next_available != link.next_available:
            record.set_next_available(link.next_available)
    for name, reference in wanted.fosters:
        storage.add_connection(f"{name}.msg", f"{reference}.fp", False)
    for place, edits in wanted.edits:
        node = nodes[place]
        held = [r for r in node.attributes() if root_name(r.name) in ("ed", "phl")]
        gives: dict[int, Given | None] = {}
        for number in wanted.held[place]:
            gives[number] = Given("double", [0.0])
        if given is not None:
            gives = dict(given[place])
        for number in wanted.waiting[place]:
            records = [r for r in held if placeholder(r.name) == number]
            gives[number] = placeholder_value(records)
        node.remove_records(held)
        _write_placeholders(node, gives)
        node.add_typed("ed", "dataReferenceEdits", edits)
