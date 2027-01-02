"""Loading the file of a reference. Its nodes join those of the scene, then
the edits the scene's file holds for them are made."""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Collection, Tuple

from ..ascii.document import Document
from ..attribute_paths import root_name
from ..binary.scene_chunks import DEFAULT_NAMESPACE, NAMESPACE, ReferenceEdits
from ..collector import no_collection
from ..convert import in_format
from ..dag_paths import last_name
from ..data.node_types import DEFAULT_NODES
from ..metadata import CODEPAGE
from ..storage import read_storage
from ..storage.base import MAYA_FILE_TYPES
from ..storage.ma import AddAttr, attr_from_addattr
from .loaded import Loaded, Origin, Told, inward, outward
from .name_index import Numbers, joined
from .reference_values import apply_value, edit_name
from .rename import spell_out

if TYPE_CHECKING:
    from typing import Iterable

    from ..binary.scene_chunks import ReferenceChunk, ReferenceEdit
    from ..storage.base import ConnectionRecord, NodeRecord, SceneStorage
    from ..units import Units
    from .loaded import Changes, Cut
    from .name_index import NameIndex
    from .node import Node
    from .reference import Reference
    from .scene import Scene

log = logging.getLogger(__name__)

# Whether to load a reference of a referenced file, from the names of the
# reference nodes that lead to it and what its file says
Choose = Callable[[Tuple[str, ...], bool], bool]
_PLACEHOLDER = re.compile(r"(?:phl|placeHolderList)\[([0-9]+)\]")


class Unreadable(ValueError):
    """The file of a reference is not a scene."""


def placeholder(attribute: str) -> int | None:
    """The index of a placeholder of a reference node, None for the name of
    another attribute."""
    match = _PLACEHOLDER.fullmatch(attribute)
    return None if match is None else int(match[1])


def as_stored(place: tuple[str, ...], loaded: bool) -> bool:
    """Loads what the files load themselves."""
    return loaded


def as_listed(scene: Scene, only: Collection[int] | None = None) -> Choose:
    """Loads what the file of a scene says, of its references and of those
    of the files it references. It does not load one it does not list. With
    `only`, of its own references those at these places."""
    listed: dict[tuple[str, ...], bool] = {}
    # By depth, the place of the last reference and what the names of its
    # nodes start with
    above: list[tuple[tuple[str, ...], str]] = [((), "")]
    count = 0
    for one in scene._all_references:
        del above[one.depth :]
        place, space = above[-1]
        name = one.node
        if name.startswith(space):
            name = name[len(space) :]
        place = (*place, name)
        listed[place] = not one.deferred
        if one.depth == 1:
            if only is not None and count not in only:
                listed[place] = False
            count += 1
        space = joined(one.node.rpartition(":")[0], one.namespace.strip(":"))
        above.append((place, f"{space}:" if space else ""))
    return lambda place, loaded: listed.get(place, False)


def expanded(path: str) -> str:
    """The path with its environment variables replaced and the slashes Maya
    shows, whatever those of the variables are."""
    return os.path.expandvars(path).replace("\\", "/")


def referenced_file(scene: Scene, path: str) -> Path:
    """The file of the path a scene stores, from the folder of the scene when
    it is relative. Maya takes the file of that name next to the scene when
    there is none at the path."""
    found = Path(expanded(path))
    if scene.path is None:
        return found
    folder = Path(os.path.abspath(scene.path)).parent
    found = folder / found
    beside = folder / found.name
    if not found.is_file() and beside.is_file():
        return beside
    return found


def _same_file(first: Path, second: Path | None) -> bool:
    if second is None:
        return False
    names = [os.path.normcase(os.path.abspath(path)) for path in (first, second)]
    return names[0] == names[1]


def _converted(storage: SceneStorage, units: Collection[Units]) -> SceneStorage:
    """The storage of a referenced file with values the scenes above it can
    read. Those of a `.ma` are in the units of its own scene."""
    if storage.internal_units or all(storage.units == other for other in units):
        return storage
    return in_format(storage, ".mb")


def put_under(scene: Scene, nodes: Iterable[Node], group: Node) -> None:
    """Put the nodes under the world, among these, in a group."""
    for node in nodes:
        if node.is_dag and node.parent_name is None:
            scene._reparent(node, group)


def shared_names(scene: Scene) -> set[str]:
    """The nodes a file shares with a scene it joins, which keep their
    names. Maya's default nodes, and the ones every scene has one of."""
    kept = set()
    created = set()
    for storage in scene._storages():
        for record in storage.nodes():
            shared = record.is_default or record.shared
            (kept if shared else created).add(record.name)
    return kept | (set(DEFAULT_NODES) - created)


def clashing(names: NameIndex, node: Node, name: str) -> list[Node]:
    """The nodes that keep a node of a file from taking a name. DAG nodes of
    one name live under different parents."""
    others = names.get(name, [])
    if not node.is_dag:
        return others
    top = node.parent_name is None
    taken = []
    for other in others:
        if not other.is_dag or (top and other.parent_name is None):
            taken.append(other)
    return taken


def _number_clashes(
    scene: Scene, inner: Scene, kept: set[str], named: Callable[[str], str]
) -> None:
    """Give another name to the nodes of a file whose name is taken once
    they join the scene. DAG nodes of one name under different parents then
    go by their paths."""
    names = scene._names()
    within = inner._names()
    own: Numbers | None = None
    shared = set()
    for node in inner.nodes:
        if node.name in kept:
            continue
        name = named(node.name)
        taken = clashing(names, node, name)
        if len(taken) < len(names.get(name, [])):
            shared.add(node.name)
        if not taken:
            continue
        if own is None:
            own = Numbers(named(other) for other in within)
        new = names.numbered(name, besides=own)
        start = len(name) - len(node.name)
        if start < 0 or name[start:] != node.name:
            raise NotImplementedError(f"{name} is taken")
        old = node.name
        node.rename(new[start:], shapes=False)
        own.add(new)
        if old not in within:
            own.discard(name)
    if shared:
        spell_out(inner, shared)
        spell_out(scene, {named(name) for name in shared})


def load_all(
    scene: Scene,
    left: set[str],
    choose: Choose = as_stored,
    above: tuple[Scene, ...] = (),
    place: tuple[str, ...] = (),
    strict: bool = False,
) -> bool:
    """Load the references of a scene that was just read, those that `choose`
    takes. As in Maya one whose file is missing stays unloaded, and one that
    is not handled too unless `strict`. Their reference nodes go in `left`.
    False when one was given up halfway, the scene has to be read again."""
    for one in scene.references:
        inside = (*place, one.node)
        if one.node in left or not choose(inside, not one.deferred):
            continue
        before = (scene._edits, scene._naming)
        node = scene._find(one.node.lstrip(":"))
        if node is None:
            log.warning("%s is not loaded. The file has no such node.", one.node)
            left.add(one.node)
            continue
        try:
            load(scene, node, choose, above, inside, strict)
        except (OSError, ValueError, NotImplementedError) as problem:
            if strict and not isinstance(problem, FileNotFoundError):
                raise
            log.warning("%s is not loaded. %s", one.node, problem)
            left.add(one.node)
            if (scene._edits, scene._naming) != before:
                return False
    return True


@no_collection()
def load(
    scene: Scene,
    node: Node,
    choose: Choose = as_stored,
    above: tuple[Scene, ...] = (),
    place: tuple[str, ...] = (),
    strict: bool = True,
    prepare: Callable[[Scene], None] | None = None,
) -> Loaded:
    """Load the reference of a reference node of the scene's own file, with
    those of its file that `choose` takes. `above` are the scenes that lead
    to this one, see `load_all` for `strict`. `prepare` changes the scene of
    the file before its nodes join this one."""
    reference = scene._reference_of(node)
    if reference.file_type not in ("", *MAYA_FILE_TYPES.values()):
        raise NotImplementedError(f"references of type {reference.file_type}")
    value = reference._record.value()
    if value.shared or value.shared_file:
        raise NotImplementedError("references that share nodes")
    alone = strict and not above
    opening = not strict and not above
    unedited = scene._unedited() if alone else None
    above = (*above, scene)
    file = referenced_file(scene, reference.path)
    # An imported file can be the scene's own
    if prepare is None and any(_same_file(file, one.path) for one in above):
        raise NotImplementedError(f"{file} references itself")
    try:
        data = file.read_bytes()
    except FileNotFoundError:
        raise FileNotFoundError(f"no file at {reference.path}") from None
    units = [one.units for one in above]
    try:
        inner = type(scene)(_converted(read_storage(data), units), file)
    except ValueError as problem:
        raise Unreadable(f"{file} cannot be read. {problem}") from None
    if inner.references and reference.prefixed and prepare is None:
        raise NotImplementedError("references of a file with a renaming prefix")
    left: set[str] = set()
    while not load_all(inner, left, choose, above, place, strict):
        inner = type(scene)(_converted(read_storage(data), units), file)
    if prepare is not None:
        prepare(inner)
    if opening:
        scene._note_file()
    loaded = _joined(scene, inner, node)
    loaded.file = file
    loaded.left = left
    there = {one.own_name for one in loaded.children}
    for value, _ in loaded.made:
        if value.node not in there and value.node not in left:
            loaded.late.add(value.node)
    group = scene._group_of(node)
    if group is not None:
        put_under(scene, loaded.nodes, group)
    if _store_lines(scene, loaded.node, loaded):
        unedited = None
    _Edits(scene, loaded, len(above) > 1).apply()
    _free_placeholders(scene, node)
    if alone:
        scene._unloaded = None
        if unedited is not None:
            scene._unloaded = Origin(unedited, scene._edits)
    return loaded


def _free_placeholders(scene: Scene, node: Node) -> None:
    """Drop the values of the placeholders of a reference node that nothing
    is connected to any more."""
    kept: set[int | None] = set()
    for index, _, _ in scene._placeholder_links(node, own=True):
        # The record of their size, which has no index, stays with them
        kept.update((index, None))
    free = []
    for record in node._record.attributes():
        if root_name(record.name) == "phl" and placeholder(record.name) not in kept:
            free.append(record)
    scene._remove_records(node, free)


def file_nodes(scene: Scene, loaded: Loaded) -> dict[str, Node]:
    """The nodes the file of a loaded reference has, by UUID, as that file
    has them."""
    storage = read_storage(loaded.file.read_bytes())
    inner = type(scene)(_converted(storage, (scene.units,)), None)
    if inner.units != scene.units:
        raise NotImplementedError("the values of a file in other units")
    return {node.uuid: node for node in inner.nodes if node.uuid is not None}


def _prefix(reference: Reference, outside: str) -> str:
    """What comes before the names of a loaded file, `outside` the namespace
    of its reference node."""
    flag = reference._record.value().flag
    prefix = ""
    if flag != DEFAULT_NAMESPACE:
        prefix = reference.namespace.strip(":")
        if prefix:
            prefix += "_" if reference.prefixed else ":"
    if not outside:
        return prefix
    if flag != NAMESPACE or not prefix:
        raise NotImplementedError(f"a file with no namespace in {outside}")
    return f"{outside}:{prefix}"


def _drop_shared(storage: SceneStorage, kept: set[str]) -> None:
    """Take out of a referenced file the nodes it shares with the scene, and
    the relationships between those of `kept`."""
    storage.remove_nodes([r for r in storage.nodes() if r.is_default or r.shared])
    for relationship in list(storage.relationships()):
        names = [relationship.node]
        names += [plug.partition(".")[0] for plug in relationship.plugs]
        if all(last_name(name).lstrip(":") in kept for name in names):
            storage.remove_relationship(relationship)


def _again(
    one: Loaded,
    node: Node,
    made: list[tuple[ReferenceChunk, Node]],
    joined: Callable[[Node], Node],
) -> Loaded:
    """A reference a loaded file has loaded, as the scene has it. `joined`
    gives the node of the scene for one of the file."""

    def moved(cuts: Iterable[Cut]) -> list[Cut]:
        found = []
        for cut in cuts:
            source, destination = joined(cut.source), joined(cut.destination)
            found.append(cut._replace(source=source, destination=destination))
        return found

    def told_again(edits: Iterable[Told]) -> list[Told]:
        found = []
        for told in edits:
            other = None if told.joined is None else joined(told.joined)
            holder = None if told.holder is None else joined(told.holder)
            found.append(told._replace(joined=other, holder=holder))
        return found

    fresh = Loaded(node, one.own_name, one.value, one.storage, made)
    fresh.places = one.places
    fresh.file = one.file
    fresh.left = one.left
    fresh.late = one.late
    changes: dict[int, Changes] = {}
    for changed in one.nodes:
        if changed._changes is not None:
            changes[id(changed._record)] = changed._changes
    fresh.given = [(given, moved(cuts)) for given, cuts in one.given]
    fresh.given.append((changes, moved(one.cuts)))
    fresh.told = [told_again(edits) for edits in one.told]
    fresh.told_above = told_again(one.told_above)
    return fresh


def _joined(scene: Scene, inner: Scene, node: Node) -> Loaded:
    """Put the nodes of a loaded file in the scene, under the namespace or
    the prefix of the reference."""
    reference = scene._reference_of(node)
    value = reference._record.value()
    storages = inner._storages()
    kept = shared_names(inner)
    prefix = _prefix(reference, node.name.rpartition(":")[0])
    prefixed = reference.prefixed

    def named(name: str) -> str:
        name = name.lstrip(":")
        if prefixed:
            space, colon, short = name.rpartition(":")
            return f"{space}{colon}{prefix}{short}"
        return prefix + name

    _number_clashes(scene, inner, kept, named)
    # The references the file makes, by the record of their node
    made: list[tuple[ReferenceChunk, NodeRecord]] = []
    for one in inner.references:
        made.append((one._record.value(), inner.node(one.node)._record))
    inside = [one for top in inner._loaded for one in top.family()]
    if prefix:
        for storage in storages:
            storage.rename_nodes(named, kept)
    # The names of those that go, by record
    shared = {}
    for storage in storages:
        for record in storage.nodes():
            if record.name in kept:
                shared[id(record)] = record.name
        _drop_shared(storage, kept)
    scene._set_parts([], storages)
    by_record = {id(one._record): one for one in scene._nodes}
    _keep_order(scene, inner, by_record)
    inner_references = [(v, by_record[id(record)]) for v, record in made]
    loaded = Loaded(node, node.name, value, storages[0], inner_references)

    def joined_node(held: Node) -> Node:
        """The node of the scene for one of the file, a node it shares with
        the scene too."""
        key = id(held._record)
        found = by_record.get(key) or scene._known(shared.get(key, held.name))
        if found is None:
            raise KeyError(held.name)
        return found

    again = {}
    for one in inside:
        references = [(v, by_record[id(n._record)]) for v, n in one.made]
        fresh = _again(one, by_record[id(one.node._record)], references, joined_node)
        maker = loaded if one.parent is None else again[id(one.parent)]
        fresh.parent = maker
        maker.children.append(fresh)
        again[id(one)] = fresh
    for one in loaded.family():
        for record in one.storage.nodes():
            joined = by_record[id(record)]
            joined._reference = one
            one.nodes.append(joined)
        one.nodes.sort(key=lambda joined: scene._order[id(joined)])
    scene._loaded.append(loaded)
    return loaded


def _keep_order(scene: Scene, inner: Scene, by_record: dict[int, Node]) -> None:
    """List the nodes of a loaded file, and the children of each, as its own
    scene does. Those its edits moved are last in it."""
    joined = []
    for node in inner._all_nodes():
        found = by_record.get(id(node._record))
        if found is not None:
            joined.append((inner._attachment(node), found))
    fresh = {id(node) for _, node in joined}
    listed = [node for node in scene._all_nodes() if id(node) not in fresh]
    scene._number(listed + [node for _, node in joined])
    for place, node in sorted(joined, key=lambda one: one[0]):
        if place or (node.is_dag and node.parent_name is None):
            scene._attach(node)


def _store_lines(scene: Scene, node: Node, loaded: Loaded | None) -> bool:
    """Write whether a reference of the scene's own file is loaded, with the
    references under it. False when the file says so already."""
    storage = scene._own_storage()
    top = scene._reference_of(node)._record
    nested = scene._lines_under(top)
    value = top.value()
    wanted: list[ReferenceChunk] = [] if loaded is None else loaded.lines()
    lines = [record.value() for record in nested]
    if value.deferred == (loaded is None) and lines == wanted:
        return False
    storage.remove_references(nested)
    top.store(value._replace(deferred=loaded is None))
    after = top
    for line in wanted:
        after = storage.add_reference(line, after)
    scene._read_references()
    return True


class _Edits:
    """Makes the edits a file holds for a reference on its loaded nodes.
    Those of a referenced file are also noted with `keep`, for the commands
    to tell."""

    def __init__(self, scene: Scene, loaded: Loaded, keep: bool) -> None:
        self.scene = scene
        self.loaded = loaded
        self.keep = keep
        self.placeholders: dict[int, ConnectionRecord] = {}
        for index, record, _ in scene._placeholder_links(loaded.node, own=True):
            self.placeholders[index] = record

    def apply(self) -> None:
        """Make the edits. Those that cannot be made stay in the first
        section, where Maya keeps them."""
        if self.keep:
            for one in self.loaded.family():
                one.told.append([])
        attribute = self.loaded.node.attr("ed")
        edits = attribute.value
        if not isinstance(edits, ReferenceEdits):
            return
        failed: dict[str, list[ReferenceEdit]] = {}
        for owner in edits.groups():
            failed[owner] = []
        listed = list(edits.all_edits())
        # Paths are those the nodes have once every one of them has moved,
        # and a node may go under one that moves later
        waiting = [held for held in listed if held[1].kind == 0]
        count = -1
        while len(waiting) != count:
            count = len(waiting)
            waiting = [held for held in waiting if not self._made(held[1])]
        changes = [held for held in listed if held[1].kind != 0]
        waiting += [held for held in changes if not self._made(held[1])]
        if self.keep:
            left = {id(edit) for _, edit in waiting}
            for owner, edit in listed:
                if id(edit) not in left:
                    self._note(owner, edit)
        for owner, edit in waiting:
            failed[owner].append(edit)
        attribute._store(ReferenceEdits(edits.owner, [list(failed.items()), []]))
        self._drop_foster(failed)

    def _note(self, owner: str, edit: ReferenceEdit) -> None:
        """Note an edit on the reference whose group holds it, and one that
        connects or disconnects on the references above that one whose file
        brings the other node."""
        other = joined = None
        next_available = False
        holder = self.scene._known(outward(owner, self.loaded.outside))
        held_by = None if holder is None else self.scene._loaded_of(holder)
        if held_by is None:
            return
        about: list[Loaded | None] = []
        if edit.kind == 0:
            for path in edit.strings[:2]:
                name = outward(last_name(path), self.loaded.outside)
                node = self.scene._known(name)
                if node is not None:
                    about.append(node._reference)
        if edit.kind in (3, 5):
            about = [self._node(p.partition(".")[0])._reference for p in edit.plugs]
            if edit.side:
                index = placeholder(edit.placeholders[0].partition(".")[2])
                record = None if index is None else self.placeholders.get(index)
                if record is None:
                    return
                from_reference = edit.side in (1, 3)
                plug = record.destination if from_reference else record.source
                name, _, attribute = plug.partition(".")
                node = self.scene._known(name)
                if node is None:
                    return
                path = inward(node.path, self.loaded.outside)
                other = f"{path}.{edit_name(node.attr(attribute))}"
                next_available = record.next_available
                joined = node
                about.append(node._reference)
        outside, held_in = self.loaded.outside, self.loaded.node
        told_edit = Told(edit, other, next_available, joined, outside, holder=held_in)
        held_by.told[-1].append(told_edit)
        if any(reference is None for reference in about):
            self.loaded.told_above.append(told_edit)
        above = held_by.parent
        while above is not None:
            if any(reference is above for reference in about):
                above.told[-1].append(told_edit)
            above = above.parent

    def _drop_foster(self, failed: dict[str, list[ReferenceEdit]]) -> None:
        """Remove the foster parent, but for what an edit that could not be
        made would put under a referenced node. Maya deletes the others."""
        scene = self.scene
        foster = scene._foster_parent(self.loaded.node)
        if foster is None:
            return
        waiting = set()
        for group in failed.values():
            for edit in group:
                if edit.kind == 0:
                    waiting.add(outward(edit.strings[0], self.loaded.outside))
        gone = []
        instanced = False
        for child in scene._child_nodes(foster):
            if child.parent is not foster:
                instanced = True
            elif child.path not in waiting:
                gone += scene._own_subtree(child)
        if not instanced and len(gone) == len(scene._own_subtree(foster)) - 1:
            gone.insert(0, foster)
        if gone:
            links = scene._links_naming([node.name for node in gone], own=True)
            scene._disconnect_all(links)
            scene._remove_nodes(gone)

    def _made(self, edit: ReferenceEdit) -> bool:
        """Make an edit. False when it is about a node or a plug the file
        does not have, or not one the model makes."""
        try:
            if edit.kind == 5:
                self._connect(edit)
            elif edit.kind == 3:
                self._cut(edit.strings)
            elif edit.kind == 0:
                self._move(edit.strings)
            else:
                self._change(self._node(edit.strings[0]), edit)
        except (KeyError, ValueError, NotImplementedError):
            return False
        return True

    def _node(self, name: str) -> Node:
        path = outward(name, self.loaded.outside)
        node = self.scene._known(path)
        if node is None and "|" in path:
            # A node above it may have moved since, or not be there
            node = self.scene._known(last_name(path))
        if node is None:
            raise KeyError(name)
        return node

    def _change(self, node: Node, edit: ReferenceEdit) -> None:
        name = edit.strings[1]
        if edit.kind == 1:
            self._add(node, *edit.strings[1:])
            return
        attribute = node.attr(name)
        if attribute.spec is None:
            raise KeyError(name)
        if edit.kind == 2:
            try:
                apply_value(attribute, edit.strings[2])
            except NotImplementedError:
                changes = node._changed()
                if changes is not None:
                    changes.unread.add(edit_name(attribute))
                raise
        elif edit.kind == 4:
            if node._added(attribute.spec.short_name) is None:
                raise KeyError(name)
            self.scene._remove_attribute(node, attribute)
        else:
            attribute.locked = edit.kind == 8

    def _add(self, node: Node, long: str, short: str, arguments: str) -> None:
        text = f'addAttr -sn "{short}" -ln "{long}"{arguments};'
        document = Document(text.encode(CODEPAGE, "surrogateescape"))
        tokens = document.tokens(0)
        kept = [t for t in tokens if t not in ("-e", "-edit")]
        attr = attr_from_addattr(AddAttr(document, kept))
        if len(kept) < len(tokens):
            self.scene._edit_attribute(node, attr)
        elif long not in node._added_names:
            self.scene._add_attributes(node, [attr])

    def _move(self, strings: list[str]) -> None:
        if "-add" in strings[2]:
            raise NotImplementedError("an instance of a referenced node")
        node, parent = self._node(strings[0]), self._node(strings[1])
        if node.type == "fosterParent":
            # It held the place of a sibling, Maya deletes it
            return
        path = outward(strings[0], self.loaded.outside)
        foster = self.scene._foster_parent(self.loaded.node)
        if foster is not None and node.path != path == f"|{foster.name}|{node.name}":
            self.scene._move_instance(node, foster, parent)
        else:
            self.scene._reparent(node, parent)

    def _names_plug(self, plug: str, wanted: tuple[Node, str]) -> bool:
        """Whether a connection of the scene names a plug at one end."""
        name, _, attribute = plug.partition(".")
        node = self.scene._known(name)
        return node is wanted[0] and edit_name(node.attr(attribute)) == wanted[1]

    def _cut(self, strings: list[str]) -> None:
        wanted = []
        for plug in strings[:2]:
            name, _, attribute = plug.partition(".")
            node = self._node(name)
            wanted.append((node, edit_name(node.attr(attribute))))
        for record in self.scene._links_naming([wanted[0][0].name]):
            if self._names_plug(record.source, wanted[0]):
                if self._names_plug(record.destination, wanted[1]):
                    self.scene._disconnect_all([record])
                    return
        for one in self.loaded.family():
            for cut in one.cuts:
                source = cut.source.attr(cut.source_attribute)
                destination = cut.destination.attr(cut.destination_attribute)
                ends = [(end.node, edit_name(end)) for end in (source, destination)]
                if ends == wanted:
                    # Two references hold the edit
                    return
        raise KeyError(strings[1])

    def _connect(self, edit: ReferenceEdit) -> None:
        found = []
        for plug in edit.plugs:
            name, _, attribute = plug.partition(".")
            node = self._node(name)
            spec = node.attr(attribute).spec
            if spec is None:
                raise KeyError(plug)
            path = node.path
            if name.startswith("|"):
                path = outward(name, self.loaded.outside)
            found.append((self.scene._stored_name(node, path), node.attr(attribute)))
        for text, (name, attribute) in zip(edit.placeholders, found):
            index = placeholder(text.partition(".")[2])
            record = None if index is None else self.placeholders.get(index)
            if record is None:
                # The file connects nothing to the placeholder
                continue
            source, destination = record.source, record.destination
            plug = f"{name}.{attribute.name}"
            if source.lstrip(":") == f"{self.loaded.node.name}.phl[{index}]":
                source = plug
            else:
                destination = plug
                spec = attribute.spec
                assert spec is not None  # checked above
                if spec.multi and attribute._path[-1][1] is None:
                    record.set_next_available(True)
            self.scene._rewire(record, source, destination)
