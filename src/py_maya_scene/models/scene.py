"""A Maya scene, whatever its format."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Optional, Tuple, Union

from ..attribute_paths import (
    leaf_name,
    renamed_path,
    root_name,
)
from ..binary.scene_chunks import Attr, ReferenceEdit, ReferenceEdits
from ..collector import no_collection
from ..commands import Commands
from ..convert import in_format, node_in_format
from ..dag_paths import last_name, names_path, path_parts
from ..data.node_types import DEFAULT_NODES
from ..mel import number, string_setattr_arguments, string_setattr_value
from ..metadata import ContentRow, ContentTable
from ..models.name_index import joined
from ..resolvers.default_nodes import default_node_names
from ..resolvers.file_attributes import (
    file_attribute_long_names,
    file_attribute_names,
    file_attribute_short_name,
    type_chain,
)
from ..storage import read_storage
from ..storage.assembly import Assembly
from ..storage.base import UnstoredNodeRecord, remove_items
from .attribute import Attribute, in_first_order
from .loaded import Cut, Origin
from .loading import as_listed, expanded, load_all, placeholder
from .name_index import MAYA_SPACES, NameIndex
from .node import Node
from .reference import Reference
from .reference_saving import own_nodes, plan, told_by, write
from .reference_values import touch_numbers
from .rename import check_name, move_node

if TYPE_CHECKING:
    from typing import Callable, Collection, Iterable, Mapping

    from ..binary.geometry import Mesh
    from ..binary.scene_chunks import ReferenceChunk
    from ..commands.connections import Plug
    from ..storage.base import (
        AttributeRecord,
        ConnectionRecord,
        Geometry,
        InstanceRecord,
        NodeRecord,
        Plugin,
        ReferenceRecord,
        RelationshipRecord,
        SceneStorage,
    )
    from ..units import Units
    from .loaded import Loaded

    ExtraAttributes = Mapping[str, Iterable[str]]


class Connection(NamedTuple):
    """A `connectAttr` stored in the file."""

    source: str
    destination: str
    next_available: bool
    locked: bool = False


class Dependency(NamedTuple):
    """A file path stored in the scene.

    `kind` is `"reference"` (the file of a reference, `attribute` None),
    `"attribute"` (a value stored on a node of this file; `attribute` as
    stored, e.g. `ftn`) or `"reference edit"` (a value set on a referenced
    node; `node` and `attribute` as the edit names them, long attribute name).
    `node` is a long name; for a reference, the reference node.
    `sequence` is True when `path` is one frame of an image sequence: the
    node has `useFrameExtension` on, in this file or by a reference edit.
    """

    path: str
    node: str
    attribute: str | None
    kind: str
    sequence: bool = False


class Scene:
    """A Maya scene file (`.mb` or `.ma`)."""

    def __init__(self, _storage: SceneStorage, path: Path | None) -> None:
        self._path = path
        # Format of the file at `_path`, the other one after a converted save
        self._format = _storage.extension
        self._commands: Commands | None = None
        # The nodes that stay the same objects once the file is read again,
        # by UUID and name
        self._held: dict[tuple[str | None, str], Node] = {}
        self._held_references: list[Reference] = []
        # The namespaces the session keeps with no node in them
        self._kept_spaces = set(MAYA_SPACES)
        # The default nodes the file does not name, by name
        self._unstored: dict[str, Node] = {}
        # Count the edits that change names or paths, and the edits that
        # change every name at once
        self._naming = 0
        self._resets = 0
        # Counts the edits, for what is derived from the scene and kept, and
        # what it was once the scene was open
        self._edits = 0
        self._opened = 0
        # Whether the scene loads the references its file loads, and those
        # that were not loaded once it was open
        self._loads = False
        self._late: list[Reference] = []
        # A copy whose edits would go nowhere
        self._is_copy = False
        self._read(_storage)

    def _node_of(self, record: NodeRecord) -> Node:
        """The node of a record that was just read."""
        node = None
        if self._held:
            node = self._held.pop((record.uuid, record.name), None)
        if node is None:
            return Node(record, self)
        node._read(record)
        return node

    def _read(self, storage: SceneStorage) -> None:
        """Read the scene from the storage of its file, with nothing loaded."""
        self._storage = storage
        self._all_references = [Reference(r, self) for r in storage.references()]
        if self._held_references:
            for one, fresh in zip(self._held_references, self._all_references):
                one._record = fresh._record
            self._all_references = list(self._held_references)
        self._nodes = [self._node_of(r) for r in storage.nodes()]
        self._by_name: NameIndex | None = None
        # By name, whether the node under each stored parent name is a shape
        self._name_parents: dict[str, dict[str, bool]] = {}
        self._path_cache: dict[int, str] = {}
        self._paths_cache: dict[int, list[str]] = {}
        self._extra_parents: dict[int, list[str]] | None = None
        self._children: dict[int, list[Node]] | None = None
        # By node, when it was put under its parent since the file was read.
        # A parent lists these children last, in that order
        # An instance goes by its id and that of its extra parent
        self._attached: dict[int | tuple[int, int], int] = {}
        self._attachments = 0
        self._maya_nodes: list[Node] | None = None
        # By node, its place in Maya's order, which created nodes take next
        self._order: dict[int, int] = {}
        self._next_order = 0
        # By node, the attributes a connection drives, as the file names them
        self._driven: dict[int, list[tuple[str, ConnectionRecord]]] | None = None
        self._units: Units | None = None
        self._version: str | None = None
        # externalContentTable rows bound to what they describe, at the first edit
        self._content: tuple[ContentTable, list[_ContentBinding]] | None = None
        # By the storage that has them, connection records by the names of
        # the nodes they name, on their own or in a path. Read when they are
        # asked for and kept in step
        self._link_index: dict[int, dict[str, list[ConnectionRecord]]] = {}
        # The nodes of type `reference`, which hold the reference edits
        self._reference_nodes: list[Node] | None = None
        # The nodes whose stored parent no node of the file has, a node of a
        # reference most often, and the names of those parents
        self._dangling: list[Node] = []
        self._dangling_names: set[str] = set()
        # The references of the file that are loaded, in turn
        self._loaded: list[Loaded] = []
        # The file before they were, None once one of them was edited
        self._unloaded: Origin | None = None
        # What its storage held then, while the scene opens
        self._mark: Any = None
        self._naming += 1
        self._resets += 1

    def _open(self, data: bytes, load: bool) -> None:
        """Open the scene once its file is read, with its references loaded
        or not. The bytes of the file are `data`."""
        self._loads = load
        if load:
            self._open_references(data)
        for one in self.references:
            if one.deferred or not load:
                self._late.append(one)
        self._opened = self._edits

    def _open_references(self, data: bytes, only: list[int] | None = None) -> None:
        """Load the references the scene's file loads, as Maya does when it
        opens it, those at the places `only` when given. That is no edit of
        the file, whose bytes are `data`."""
        choose = as_listed(self, only)
        left: set[str] = set()
        while not load_all(self, left, choose):
            self._read(read_storage(data))
        if self._loaded:
            changes = self._own_storage().changes_since(self._mark)
            self._unloaded = Origin(data, self._edits, changes)
        self._mark = None

    def _note_file(self) -> None:
        """Note what the file holds, before its first reference joins it."""
        if self._mark is None:
            self._mark = self._own_storage().mark()

    def _change_file(self, change: Callable[[Scene], int]) -> int:
        """Make a change of the scene as its file holds it, which returns how
        many things it changed, then load the references again."""
        saved = self._saved()
        if saved is self:
            saved = Scene(read_storage(self._own_storage().to_bytes()), None)
        held = {(node.uuid, node.name): node for node in self._nodes}
        own = [held.get((node.uuid, node.name)) for node in saved._nodes]
        changed = change(saved)
        if not changed:
            return 0
        saved._sync_content_table()
        data = saved._own_storage().to_bytes()
        for node, there in zip(own, saved._nodes):
            if node is not None:
                held[there.uuid, there.name] = node
        only = None
        if not self._loads:
            loaded = [self._reference_of(one.node) for one in self._loaded]
            only = [i for i, one in enumerate(self.references) if one in loaded]
        listed, order = self._maya_nodes, self._order
        self._held = held
        if len(self._all_references) == len(saved._all_references):
            self._held_references = self._all_references
        self._read(read_storage(data))
        self._open_references(data, only)
        self._held = {}
        self._held_references = []
        self._edits += 1
        if listed is not None:
            # In place, for what holds the list and the places
            listed[:] = self._all_nodes()
            order.clear()
            order.update(self._order)
            self._maya_nodes, self._order = listed, order
        if self._unloaded is not None:
            self._unloaded = self._unloaded._replace(edits=self._edits)
        return changed

    def _opens_references(self) -> bool:
        """Whether references are loaded, or would be once read again."""
        if self._loaded:
            return True
        return self._loads and any(not one.deferred for one in self.references)

    def _own_storage(self) -> SceneStorage:
        """The storage of the scene's own file."""
        return self._storage.own()

    def _storages(self) -> list[SceneStorage]:
        """The storage of the scene's own file, then those of the files its
        references load."""
        return [self._storage.own(), *self._storage.parts]

    def _set_parts(self, gone: list[SceneStorage], added: list[SceneStorage]) -> None:
        """Take out the files of references, or put some in, and read the
        nodes of the scene again. Those that stay keep their place."""
        listed = self._all_nodes()
        if not isinstance(self._storage, Assembly):
            self._storage = Assembly(self._storage)
        self._storage.remove_parts(gone)
        self._storage.add_parts(added)
        held = {id(node._record): node for node in self._nodes}
        self._nodes = []
        for record in self._storage.nodes():
            node = held.get(id(record))
            self._nodes.append(self._node_of(record) if node is None else node)
        there = {id(node) for node in self._nodes}
        there.update(id(node) for node in self._unstored.values())
        # In place, for what holds the list
        listed[:] = [node for node in listed if id(node) in there]
        there.difference_update([id(node) for node in listed])
        fresh = [node for node in self._nodes if id(node) in there]
        listed += fresh
        for node in fresh:
            if node.is_dag and node.parent_name is None:
                self._attach(node)
        self._number(listed)
        for node in self._nodes:
            node._forget_attributes()
        links = self._link_index
        self._forget_names()
        for one in self._storages():
            if id(one) in links:
                self._link_index[id(one)] = links[id(one)]

    def _number(self, listed: list[Node]) -> None:
        """Put the nodes in the order of `listed`, in place, for what holds
        the list and the places."""
        self._all_nodes()[:] = listed
        self._order.clear()
        self._order.update((id(node), index) for index, node in enumerate(listed))
        self._next_order = len(listed)
        self._naming += 1

    def _forget_names(self) -> None:
        """Read everything that goes by a name or a path again."""
        self._by_name = None
        self._driven = None
        self._name_parents.clear()
        self._path_cache.clear()
        self._paths_cache.clear()
        self._extra_parents = None
        self._children = None
        self._link_index = {}
        self._reference_nodes = None
        self._naming += 1
        self._resets += 1

    def _read_references(self) -> None:
        """Read the references the file lists again."""
        held = {id(one._record): one for one in self._all_references}
        self._all_references = []
        for record in self._storage.references():
            one = held.get(id(record))
            self._all_references.append(Reference(record, self) if one is None else one)

    def _add_reference(self, value: ReferenceChunk) -> Reference:
        """Add a reference after those of the file, whose node is there."""
        self._before_edit()
        storage = self._own_storage()
        records = storage.references()
        record = storage.add_reference(value, records[-1] if records else None)
        self._read_references()
        reference = Reference(record, self)
        for one in self._all_references:
            if one._record is record:
                reference = one
        assert self._content is not None  # bound by _before_edit
        table, bindings = self._content
        row = table.add_reference(
            value.node, value.path, _resolved(value.path), self._storage.codepage
        )
        if row is not None:
            bindings.append((row, reference, None))
            storage.set_metadata(table.text)
        return reference

    def _lines_under(self, record: ReferenceRecord) -> list[ReferenceRecord]:
        """The references of files under one the scene's own file makes."""
        records = self._own_storage().references()
        found = []
        for one in records[records.index(record) + 1 :]:
            if one.depth == 1:
                break
            found.append(one)
        return found

    def _remove_reference(self, node: Node, leave: bool = False) -> None:
        """Remove a reference the file makes with those under it, and its
        node unless told to `leave` it. Its file is not loaded."""
        self._before_edit()
        reference = self._reference_of(node)
        storage = self._own_storage()
        gone = [reference._record, *self._lines_under(reference._record)]
        assert self._content is not None  # bound by _before_edit
        table, bindings = self._content
        rows = [row for row, owner, _ in bindings if owner is reference]
        if rows:
            table.remove(rows)
            kept = [b for b in bindings if b[1] is not reference]
            self._content = (table, kept)
            storage.set_metadata(table.text)
        storage.remove_references(gone)
        self._read_references()
        if not leave:
            self._disconnect_all(self._links_naming([node.name]))
            self._remove_nodes([node])
        self._resets += 1

    def _rename_space(self, old: str, new: str) -> None:
        """Move every node of a namespace and those under it to another,
        those of loaded references too. `new` is empty for the root."""

        def renamed(name: str) -> str:
            if not name.startswith(old + ":"):
                return name
            return joined(new, name[len(old) + 1 :])

        self._rename_all(renamed)

    def _rename_reference(self, node: Node, new_name: str) -> None:
        """Rename a reference node wherever the file names it."""
        node._own()
        old_name = node.name

        def renamed(name: str) -> str:
            return new_name if name == old_name else name

        loaded = self._loaded_of(node)
        self._rename_all(renamed)
        if loaded is not None:
            loaded.own_name = new_name
            loaded.value = self._reference_of(node)._record.value()

    def _rename_all(self, rename: Callable[[str], str]) -> None:
        """Give every node the name `rename` makes of its own."""

        def renamed(name: str) -> str:
            # Some names are stored from the root
            return ":" + rename(name[1:]) if name.startswith(":") else rename(name)

        self._before_edit()
        for storage in self._storages():
            storage.rename_nodes(renamed, in_edits=storage is self._own_storage())
        for record in self._own_storage().references():
            value = record.value()
            if renamed(value.node) != value.node:
                record.store(value._replace(node=renamed(value.node)))
        for node in self._nodes:
            node._forget_records()
        self._forget_names()

    def _reference_of(self, node: Node) -> Reference:
        """The reference the file makes of a reference node."""
        for reference in self.references:
            if reference.node.lstrip(":") == node.name:
                return reference
        raise KeyError(f"no reference of {node.name}")

    def _loaded_of(self, node: Node) -> Loaded | None:
        """The loaded reference of a reference node, at any depth."""
        for top in self._loaded:
            for one in top.family():
                if one.node is node:
                    return one
        return None

    def _driver_of(self, node: Node, wanted: str) -> Node | None:
        """The node connected to an attribute of a reference node."""
        for record in self._links_naming([node.name], not node.is_referenced):
            name, _, attribute = record.destination.partition(".")
            if attribute == wanted and self._named(name) is node:
                return self._named(record.source.partition(".")[0])
        return None

    def _foster_parent(self, node: Node) -> Node | None:
        """The node that holds what is under the nodes of a reference while
        it is not loaded."""
        return self._driver_of(node, "fp")

    def _group_of(self, node: Node) -> Node | None:
        """The node made with a reference to group its nodes."""
        return self._driver_of(node, "asn[0]")

    def _known(self, name: str) -> Node | None:
        """The node a connection or an edit names, one of Maya's default
        nodes the file does not name too."""
        node = self._named(name)
        if node is None and name.lstrip(":") in DEFAULT_NODES:
            self._all_nodes()
            node = self._unstored.get(name.lstrip(":"))
        return node

    def _unedited(self) -> bytes | None:
        """The bytes of the scene's own file, None when it was edited since
        its references were loaded."""
        if not self._loaded:
            self._sync_content_table()
            return self._own_storage().to_bytes()
        if self._unloaded is None or self._unloaded.edits != self._edits:
            return None
        return self._unloaded.data

    def _apart(self) -> bytes | None:
        """The bytes of the file with the edits made since its references
        were loaded, None when one of them is about these."""
        unedited = self._unedited()
        if unedited is not None:
            return unedited
        origin = self._unloaded
        if origin is None or origin.told is None or told_by(self) != origin.told:
            return None
        self._sync_content_table()
        return self._own_storage().bytes_without(origin.changes)

    def _saved(self) -> Scene:
        """The scene as its file holds it, itself when no reference is
        loaded."""
        if not self._loaded:
            self._sync_content_table()
            return self
        data = self._apart()
        if data is not None:
            return Scene(read_storage(data), None)
        return self._copy()[0]

    @no_collection()
    def _copy(self) -> tuple[Scene, dict[int, Node]]:
        """The scene as its file holds it in a new scene, and there the node
        of each node of the file, by id."""
        self._sync_content_table()
        own = own_nodes(self)
        wanted = plan(self, self._loaded, True) if self._loaded else None
        storage = read_storage(self._own_storage().to_bytes())
        records = list(storage.nodes())
        if wanted is not None:
            write(storage, wanted)
        scene = Scene(storage, None)
        # Its statements are not those of a file any more
        scene._edits = 1
        by_record = {id(node._record): node for node in scene._nodes}
        copies = {}
        for node, record in zip(own, records):
            copies[id(node)] = by_record[id(record)]
        return scene, copies

    def _instance_parents(self) -> dict[int, list[str]]:
        """Extra parent names of instanced nodes (`parent -add`), by node."""
        if self._extra_parents is None:
            self._extra_parents = {}
            for record in self._storage.instances():
                child = self._find(record.child, primary=True)
                if child is not None:
                    self._extra_parents.setdefault(id(child), []).append(record.parent)
        return self._extra_parents

    def _child_nodes(self, node: Node) -> list[Node]:
        """The children of `node` in file order, those instancing adds where
        the file adds them."""
        if self._children is None:
            children: dict[int, list[Node]] = {}
            self._dangling = []
            self._dangling_names = set()
            # Instance records by the node the file creates before them
            anchored: dict[int, list[InstanceRecord]] = {}
            storage = self._storage
            for record, anchor in zip(storage.instances(), storage.instance_anchors()):
                anchored.setdefault(id(anchor), []).append(record)
            self._add_instances(children, anchored.pop(id(None), []))
            for child in self._nodes:
                if child.parent_name is not None:
                    parent = self._find(child.parent_name)
                    if parent is not None:
                        children.setdefault(id(parent), []).append(child)
                    else:
                        self._dangling.append(child)
                        self._dangling_names.add(last_name(child.parent_name))
                self._add_instances(children, anchored.pop(id(child._record), []))
            for records in anchored.values():
                self._add_instances(children, records)
            if self._attached:
                for above, found in children.items():
                    places = {}
                    for child in found:
                        place = self._attached.get((id(child), above))
                        places[id(child)] = place or self._attachment(child)
                    found.sort(key=lambda child: places[id(child)])
            self._children = children
        return list(self._children.get(id(node), []))

    def _add_instances(
        self, children: dict[int, list[Node]], records: list[InstanceRecord]
    ) -> None:
        """Add the children instance records give their parents."""
        for record in records:
            child_node = self._find(record.child, primary=True)
            parent = self._find(record.parent)
            if child_node is not None and parent is not None:
                children.setdefault(id(parent), []).append(child_node)

    def _attachment(self, node: Node) -> int:
        return self._attached.get(id(node), 0)

    def _attach(self, node: Node) -> None:
        """Count the node as the last one put under its parent."""
        self._attachments += 1
        self._attached[id(node)] = self._attachments

    def _roots(self) -> list[Node]:
        """The DAG nodes under the world, in the order it lists them."""
        roots = [n for n in self._nodes if n.is_dag and n.parent_name is None]
        roots.sort(key=self._attachment)
        return roots

    def _subtree(self, node: Node) -> list[Node]:
        """The node then what is under it, parents first."""
        found = []
        seen = set()
        stack = [node]
        while stack:
            current = stack.pop()
            if id(current) in seen:
                # An instance, under two parents of the subtree
                continue
            seen.add(id(current))
            found.append(current)
            stack += reversed(self._child_nodes(current))
        return found

    def _own_subtree(self, node: Node) -> list[Node]:
        """The node then what is under it through stored parents, parents
        first, without the nodes instancing puts there."""
        found = []
        stack = [node]
        while stack:
            current = stack.pop()
            found.append(current)
            own = [c for c in self._child_nodes(current) if c.parent is current]
            stack += reversed(own)
        return found

    def _dangling_children(self) -> list[Node]:
        """The nodes whose stored parent no node of the file has."""
        if self._children is None:
            self._child_nodes(self._nodes[0])
        return self._dangling

    def _links_naming(
        self, names: Iterable[str], own: bool = False
    ) -> list[ConnectionRecord]:
        """The connection records that name a node by one of `names`, on its
        own or in a path, those of the scene's own file only with `own`."""
        main, *parts = self._storages()
        indexes = []
        for storage in [main] if own else [*parts, main]:
            index = self._link_index.get(id(storage))
            if index is None:
                index = self._link_index[id(storage)] = {}
                for record in storage.connections():
                    for key in self._link_keys(record):
                        index.setdefault(key, []).append(record)
            indexes.append(index)
        found: dict[int, ConnectionRecord] = {}
        for name in names:
            for index in indexes:
                for record in index.get(name, ()):
                    found[id(record)] = record
        return list(found.values())

    def _placeholder_links(
        self, node: Node, own: bool = False
    ) -> list[tuple[int, ConnectionRecord, str]]:
        """The connections of the placeholders of a reference node, each
        with the number of the placeholder and the plug at the other end,
        those of the scene's own file only with `own`."""
        found = []
        for record in self._links_naming([node.name], own=own):
            ends = (record.source, record.destination)
            for end, other in (ends, ends[::-1]):
                name, _, attribute = end.partition(".")
                index = placeholder(attribute)
                if index is not None and self._named(name) is node:
                    found.append((index, record, other))
        return found

    def _links_beside(
        self, record: ConnectionRecord
    ) -> dict[str, list[ConnectionRecord]] | None:
        """The index of the storage that has a record, None when it was not
        read."""
        storage = self._storage.part_of(record) or self._own_storage()
        return self._link_index.get(id(storage))

    @staticmethod
    def _link_keys(record: ConnectionRecord) -> list[str]:
        """The names a connection record names its nodes by, on their own or
        in a path."""
        keys = []
        for plug in (record.source, record.destination):
            for part in path_parts(plug.partition(".")[0].lstrip(":"))[::2]:
                if part and part not in keys:
                    keys.append(part)
        return keys

    def _index_link(self, record: ConnectionRecord) -> None:
        index = self._links_beside(record)
        if index is not None:
            for key in self._link_keys(record):
                index.setdefault(key, []).append(record)

    def _unindex_link(self, record: ConnectionRecord) -> None:
        """Leave out a record, before its names change or it goes."""
        index = self._links_beside(record)
        if index is not None:
            for key in self._link_keys(record):
                records = index[key]
                records.remove(record)
                if not records:
                    del index[key]

    def _edit_records(self) -> list[tuple[Node, AttributeRecord]]:
        """The records of reference edits, with the reference node of each."""
        if self._reference_nodes is None:
            self._reference_nodes = []
            for node in self._nodes:
                # The edits of a referenced file are its own
                if node.type == "reference" and not node.is_referenced:
                    self._reference_nodes.append(node)
        found = []
        for node in self._reference_nodes:
            for record in node._record.edit_attributes():
                found.append((node, record))
        return found

    def _edits_mentioning(
        self, names: Collection[str]
    ) -> list[tuple[Attribute, ReferenceEdits]]:
        """The reference edits of the records whose text holds one of `names`."""
        found = []
        for node, record in self._edit_records():
            if any(record.mentions(name) for name in names):
                value = record.get_value()
                if isinstance(value, ReferenceEdits):
                    found.append((Attribute(node, record.name), value))
        return found

    def _create_node(
        self, node_type: str, name: str, parent: Node | None, shared: bool = False
    ) -> Node:
        """Add a node after the nodes the file creates, a DAG node under
        `parent` or the world, with no check."""
        if len(self._names().get(name, ())) == 1:
            # The node that has the name goes by its path from now on, as
            # after a rename
            held = self._names().numbered(name)
            node = self._create_node(node_type, held, parent, shared)
            node.rename(name, shapes=False)
            return node
        self._before_edit()
        stored = None
        if parent is not None:
            stored = self._parent_name(parent)
        transform = "transform" in type_chain(node_type, self.version)
        uid = str(uuid.uuid4()).upper()
        record = self._storage.add_node(node_type, name, stored, uid, transform, shared)
        node = Node(record, self)
        if self._reference_nodes is not None and node_type == "reference":
            self._reference_nodes.append(node)
        position = len(self._nodes)
        while position and self._nodes[position - 1].is_default:
            position -= 1
        self._nodes.insert(position, node)
        self._attach(node)
        if self._by_name is not None:
            self._by_name.add(node)
        self._name_parents.pop(name, None)
        if name in self._dangling_names:
            # A stored parent no node had names this one now
            self._children = None
        elif self._children is not None and parent is not None:
            self._children.setdefault(id(parent), []).append(node)
        if self._maya_nodes is not None:
            self._order[id(node)] = self._next_order
            self._next_order += 1
            self._maya_nodes.append(node)
        self._naming += 1
        return node

    def _remove_nodes(self, nodes: Collection[Node]) -> None:
        """Remove nodes, with the relationships and the externalContentTable
        rows that name them. Their connections are removed before."""
        for node in nodes:
            node._own()
        self._before_edit()
        gone = {id(node) for node in nodes}
        gone_names = {node.name for node in nodes}
        for relationship in list(self._storage.relationships()):
            names = [relationship.node]
            for plug in relationship.plugs:
                names.append(plug.partition(".")[0])
            for name in names:
                if last_name(name).lstrip(":") not in gone_names:
                    continue
                found = self._find(name)
                if found is not None and id(found) in gone:
                    self._storage.remove_relationship(relationship)
                    break
        self._drop_rows(lambda owner, _: id(owner) in gone)
        if self._children is not None:
            for node in nodes:
                above = node.parent
                if above is not None and id(above) not in gone:
                    self._children[id(above)].remove(node)
                self._children.pop(id(node), None)
        self._storage.remove_nodes([node._record for node in nodes])
        remove_items(self._nodes, nodes)
        if self._reference_nodes is not None:
            self._reference_nodes = [
                n for n in self._reference_nodes if id(n) not in gone
            ]
        self._dangling = [n for n in self._dangling if id(n) not in gone]
        if self._by_name is not None:
            for node in nodes:
                self._by_name.discard(node.name, node)
        for node in nodes:
            self._path_cache.pop(id(node), None)
            self._paths_cache.pop(id(node), None)
            self._attached.pop(id(node), None)
            if self._driven is not None:
                self._driven.pop(id(node), None)
        self._name_parents.clear()
        self._extra_parents = None
        if self._maya_nodes is not None:
            # In place, for what holds the list
            remove_items(self._maya_nodes, nodes)
            for node in nodes:
                self._order.pop(id(node), None)
        self._naming += 1

    def _drop_rows(self, goes: Callable[[Any, Any], bool]) -> None:
        """Remove the rows of the externalContentTable whose owner and record
        `goes` tells to."""
        if self._content is None:
            return
        table, bindings = self._content
        rows, kept = [], []
        for row, owner, record in bindings:
            if goes(owner, record):
                rows.append(row)
            else:
                kept.append((row, owner, record))
        if rows:
            table.remove(rows)
            self._content = (table, kept)
            self._storage.set_metadata(table.text)

    def _add_instance(
        self, child: Node, parent: Node, after: Node | None = None
    ) -> None:
        """Make `child` a child of `parent` too, last among its children,
        with no check. The file adds it after the node `after`, or after
        `parent` when it is the newer node."""
        child._own()
        parent._own()
        self._before_edit()
        stored = self._parent_name(parent)
        anchor = parent if after is None else after
        self._storage.add_instance(child.path, stored, anchor._record)
        self._extra_parents = None
        self._paths_cache.clear()
        if self._children is not None:
            self._children.setdefault(id(parent), []).append(child)
        self._naming += 1

    def _remove_instances(self, nodes: Collection[Node]) -> None:
        """Remove the records of the extra parents of nodes to remove."""
        gone = {id(node) for node in nodes}
        records = []
        for record in self._storage.instances():
            child = self._find(record.child, primary=True)
            if child is not None and id(child) in gone:
                records.append(record)
        if not records:
            return
        self._before_edit()
        self._storage.remove_instances(records)
        self._extra_parents = None
        self._paths_cache.clear()
        self._children = None

    def _drop_instance(self, child: Node, parent: Node | None) -> None:
        """Take a node with two parents from under one of them, None for the
        world."""
        extra = None
        for record in self._storage.instances():
            if self._find(record.child, primary=True) is child:
                extra = self._find(record.parent)
        self._remove_instances([child])
        if child.parent is parent:
            self._reparent(child, extra)
        self._naming += 1
        # The paths left have other numbers
        self._resets += 1

    def _order_children(
        self, parent: Node | None, children: list[Node], order: list[Node]
    ) -> None:
        """Put the children of a node, or the nodes under the world, in an
        order. Those from the first out of place go last, one after the
        other."""
        start = 0
        while start < len(order) and children[start] is order[start]:
            start += 1
        for node in order[start:]:
            if node.parent is parent:
                self._reparent(node, parent)
            else:
                assert parent is not None  # an added parent is a node
                self._move_instance(node, parent, parent)

    def _move_instance(self, child: Node, old: Node, new: Node) -> None:
        """Give an instance another extra parent, last among its children."""
        self._before_edit()
        storage = self._own_storage()
        for record in list(storage.instances()):
            if self._find(record.child, primary=True) is not child:
                continue
            if self._find(record.parent) is old:
                record.set_names(record.child, self._parent_name(new))
                storage.move_instances_last([record])
        self._attachments += 1
        self._attached[id(child), id(new)] = self._attachments
        self._extra_parents = None
        self._paths_cache.clear()
        if self._children is not None:
            self._children[id(old)].remove(child)
            self._children.setdefault(id(new), []).append(child)
        self._naming += 1

    def _move_instances(self, moved: list[Node]) -> None:
        """Put the instance records that name a moved node as the extra
        parent, or come right after one, after the moved nodes."""
        moved_ids = {id(node) for node in moved}
        record_ids = {id(node._record) for node in moved}
        storage = self._own_storage()
        following = []
        for record, anchor in zip(storage.instances(), storage.instance_anchors()):
            extra = self._find(record.parent)
            if (extra is not None and id(extra) in moved_ids) or id(
                anchor
            ) in record_ids:
                following.append(record)
        if following:
            storage.move_instances_last(following)
            # The paths of the instanced nodes may have changed places
            self._resets += 1

    def _reparent(self, node: Node, parent: Node | None) -> None:
        """Put a DAG node under another parent, or under the world, last
        among its children, with no check."""
        subtree = self._own_subtree(node)
        old_parent = node.parent
        move_node(self, node, parent)
        bound = self._bound_names(subtree)
        self._storage.move_last([moved._record for moved in subtree])
        self._move_instances(subtree)
        for moved in subtree:
            # Their records are other statements now
            moved._forget_attributes()
        self._bind_again(bound)
        self._attach(node)
        children = self._children
        if children is not None:
            # The children read stay, but for the node that moved
            if old_parent is not None:
                children[id(old_parent)].remove(node)
            if parent is not None:
                children.setdefault(id(parent), []).append(node)

    def _bound_names(self, nodes: list[Node]) -> list[str | None]:
        """By row of the externalContentTable, the name of the record it is
        bound to when that is one of `nodes`, whose records are to move."""
        ids = {id(node) for node in nodes}
        found = []
        assert self._content is not None  # bound by _before_edit
        for _, owner, record in self._content[1]:
            moving = record is not None and id(owner) in ids
            found.append(record.name if moving else None)
        return found

    def _bind_again(self, names: list[str | None]) -> None:
        """Bind the rows of the records that moved, by their names."""
        assert self._content is not None  # bound by _before_edit
        table, bindings = self._content
        bound = []
        for (row, owner, record), name in zip(bindings, names):
            if name is not None:
                assert isinstance(owner, Node)  # an attribute's row
                for again in owner._record.string_attributes():
                    if again.name == name:
                        record = again
            bound.append((row, owner, record))
        self._content = (table, bound)

    def _all_nodes(self) -> list[Node]:
        """Every node Maya has for this file, in the order `ls` lists them.
        Maya's default nodes come first, those the file does not name too,
        then the nodes of the file."""
        if self._maya_nodes is None:
            stored = {n.name: n for n in self._nodes if n.is_default}
            nodes = []
            for name in default_node_names(self.version):
                node = stored.pop(name, None)
                if node is None:
                    node = self._unstored.get(name)
                if node is None:
                    record = UnstoredNodeRecord(
                        name, self._store_default, self._storage.internal_units
                    )
                    node = self._unstored[name] = Node(record, self)
                nodes.append(node)
            first = {id(node) for node in nodes}
            nodes += [node for node in self._nodes if id(node) not in first]
            self._maya_nodes = nodes
            self._order = {id(node): index for index, node in enumerate(nodes)}
            self._next_order = len(nodes)
        return self._maya_nodes

    def _list_in_turn(self, nodes: list[Node]) -> None:
        """List nodes in the order given, in the places they have."""
        listed = self._all_nodes()
        known = {id(node) for node in nodes}
        places = [at for at, node in enumerate(listed) if id(node) in known]
        ranks = sorted(self._order[id(node)] for node in nodes)
        for node, place, rank in zip(nodes, places, ranks):
            listed[place] = node
            self._order[id(node)] = rank

    def _type_node(self, type_name: str) -> Node:
        """A node of a type, in no list of the scene, to ask its attributes."""
        internal_units = self._storage.internal_units
        record = UnstoredNodeRecord("", self._store_default, internal_units, type_name)
        return Node(record, self)

    def _store_default(self, name: str) -> NodeRecord:
        """Give a default node the file does not name a record of its own."""
        node = self._unstored.pop(name)
        node._record = self._storage.add_default(name)
        node._forget_records()
        self._nodes.append(node)
        if self._by_name is not None:
            self._by_name.add(node)
        return node._record

    def _before_edit(self) -> None:
        """Bind the externalContentTable rows while names and paths are
        unchanged, and note what the file holds for its references."""
        if self._is_copy:
            raise NotImplementedError("changing the edits of loaded references")
        origin = self._unloaded
        if origin is not None and origin.edits == self._edits:
            told = None if origin.changes is None else told_by(self)
            self._unloaded = origin._replace(data=None, told=told)
        self._edits += 1
        if self._content is not None:
            return
        text = self._storage.metadata()
        table = ContentTable(text or "")
        bindings: list[_ContentBinding] = []
        references = {r.node: r for r in self.references}
        for row in table.rows:
            if not row.attribute:
                if row.node in references:
                    bindings.append((row, references[row.node], None))
                continue
            node = self._find(row.node)
            if node is not None and node.is_referenced:
                continue
            if node is None:
                continue
            short = file_attribute_short_name(node.type, row.attribute)
            short = short or node._added_names.get(row.attribute)
            for record in node._record.string_attributes():
                if record.name == short:
                    bindings.append((row, node, record))
        self._content = (table, bindings)

    def _sync_content_table(self) -> None:
        if self._content is None:
            return
        table, bindings = self._content
        changed = False
        for row, owner, record in bindings:
            if record is None:
                assert isinstance(owner, Reference)  # a reference's own row
                node_name, path = owner.node, owner.path
            else:
                value = record.get_value()
                if not isinstance(value, str):
                    continue
                node_name, path = owner.path, value
            changed |= row.update(
                node_name, path, _resolved(path), self._storage.codepage
            )
        if changed:
            self._storage.set_metadata(table.text)

    def _names(self) -> NameIndex:
        """Nodes by name, built once and kept up to date by renames."""
        if self._by_name is None:
            self._by_name = NameIndex(self._nodes, self._kept_spaces)
        return self._by_name

    def _renamed(self, node: Node, old_name: str, moved: list[Node]) -> None:
        if node.name != old_name and self._maya_nodes is not None:
            # Maya finds a node by name as the newest once renamed
            self._order[id(node)] = self._next_order
            self._next_order += 1
        names = self._names()
        names.discard(old_name, node)
        names.add(node)
        # A rename rewrites the stored parent names of other nodes
        self._name_parents.clear()
        for stale in moved:
            self._path_cache.pop(id(stale), None)
            self._paths_cache.pop(id(stale), None)
        # Instance records name parents: resolve them again
        self._extra_parents = None
        if node.name in self._dangling_names:
            # A stored parent no node had names this one now
            self._children = None
        self._naming += 1

    @property
    def cmds(self) -> Commands:
        """`maya.cmds` commands on the file, as in
        `scene.cmds.ls(type="mesh")`."""
        if self._commands is None:
            self._commands = Commands(self)
        return self._commands

    @property
    def path(self) -> Path | None:
        """File the scene was parsed from or last saved to."""
        return self._path

    @property
    def version(self) -> str:
        """Maya version that saved the file, `2022`, or `2018ff09` for Maya 2019."""
        if self._version is None:
            self._version = self._storage.version
        return self._version

    @property
    def units(self) -> Units:
        """Linear, angle and time units (`currentUnit`), by short name."""
        if self._units is None:
            self._units = self._storage.units
        return self._units

    @property
    def file_info(self) -> dict[str, str]:
        """`fileInfo` entries, values as stored. Maya stores them with
        quotes, backslashes and line ends escaped."""
        return self._storage.file_info

    def set_file_info(self, key: str, value: str) -> None:
        """Store a `fileInfo` entry, after the others when the key is new."""
        if self.file_info.get(key) != value:
            self._before_edit()
            self._storage.set_file_info(key, value)

    def remove_file_info(self, key: str) -> None:
        """Remove a `fileInfo` entry, if the file has it."""
        if key in self.file_info:
            self._before_edit()
            self._storage.remove_file_info(key)

    @property
    def plugins(self) -> list[Plugin]:
        """Required plugins (`requires`), with the node types used from them,
        those of loaded references after the scene's own."""
        return self._storage.plugins

    @property
    def references(self) -> list[Reference]:
        """References made by this file (depth 1)."""
        return [r for r in self._all_references if r.depth == 1]

    @property
    def nested_references(self) -> list[Reference]:
        """References made by referenced files, as recorded in this file."""
        return [r for r in self._all_references if r.depth > 1]

    @property
    def nodes(self) -> list[Node]:
        """Nodes the file creates or edits, in file order, then those of the
        loaded references."""
        return list(self._nodes)

    def node(self, name: str) -> Node:
        """The node named `name`: a unique short name, or a DAG path. The
        nodes under a shape come after `->`, as in `|plane|planeShape->|curve1`."""
        node = self._find(name)
        if node is None:
            raise KeyError(f"no node named {name!r}")
        return node

    def _find(self, name: str, primary: bool = False) -> Node | None:
        """The node named `name` (short name or DAG path, any of an instanced
        node's paths unless `primary`)."""
        short = last_name(name).lstrip(":")
        candidates = self._names().get(short, [])
        if name.startswith("|"):
            # A full path names one node: primary paths first, they are cheap
            exact = [n for n in candidates if n.path == name]
            if not exact and not primary:
                exact = [n for n in candidates if name in n.paths]
            candidates = exact
        elif "|" in name or "->" in name:
            found = []
            for node in candidates:
                for path in [node.path] if primary else node.paths:
                    if names_path(name, path):
                        found.append(node)
                        break
            candidates = found
        if len(candidates) > 1:
            raise ValueError(f"{name!r} matches several nodes")
        return candidates[0] if candidates else None

    def _names_shape(self, path: str) -> bool:
        """Whether the DAG path `path` names a shape: the node of that name
        whose stored parent is the path's parent, else the kind all nodes of
        that name share. No path is computed, a node's own path asks this of
        its parent."""
        short = last_name(path).lstrip(":")
        parents = self._name_parents.get(short)
        if parents is None:
            # Stored parent name, "" at the root, and whether the node is a shape
            parents = {}
            for node in self._names().get(short, []):
                parents[node.parent_name or ""] = node._is_shape
            self._name_parents[short] = parents
        parent_path = path[: path.rindex("|")]
        if parent_path.endswith("->"):
            parent_path = parent_path[:-2]
        shape = parents.get(parent_path)
        if shape is None:
            # Files give a parent by its short name only when it is unique
            shape = parents.get(last_name(parent_path))
        if shape is None:
            shape = set(parents.values()) == {True}
        return shape

    @property
    def connections(self) -> list[Connection]:
        """`connectAttr` statements, in file order, then those of the loaded
        references."""
        return [
            Connection(r.source, r.destination, r.next_available, r.locked)
            for r in self._storage.connections()
        ]

    def _add_attributes(self, node: Node, attrs: list[Attr]) -> None:
        """Add attributes to a node, a compound with its children, with no check."""
        self._before_edit()
        changes = node._changed()
        for attr in attrs:
            node._record.add_attribute(attr)
            if changes is not None:
                changes.added[attr.long_name] = None
        node._forget_attributes()
        if changes is not None:
            # Maya keeps the value of a new number with it
            touch_numbers(node, [attr.long_name for attr in attrs])

    def _relate(self, kind: str, node: str, plugs: list[str]) -> RelationshipRecord:
        """Add a `relationship`, as a light link, with no check."""
        self._before_edit()
        return self._storage.add_relationship(kind, node, plugs)

    def _edit_attribute(self, node: Node, attr: Attr) -> None:
        """Write the `ATTR` of an attribute the file adds to a node again,
        with no check."""
        self._before_edit()
        node._record.replace_attribute(attr)
        changes = node._changed()
        if changes is not None and attr.long_name not in changes.added:
            changes.edited[attr.long_name] = None
        node._forget_attributes()

    def _rename_attribute(self, node: Node, old: Attr, attr: Attr) -> None:
        """Rename an attribute the file adds to a node: its `ATTR`, the
        records of its values and the connections that name it."""
        node._own()
        self._before_edit()
        names = {old.long_name, old.short_name}
        node._record.replace_attribute(attr, old.long_name)
        for long_name in node._added_names:
            child = node._record.added_attr(long_name)
            if child is not None and child.parent in names:
                child = child._replace(parent=attr.long_name)
                node._record.replace_attribute(child)
        node._record.rename_records(names, attr.short_name)
        for record in self._links_naming([last_name(node.path)]):
            plugs = []
            for plug in (record.source, record.destination):
                name, dot, path = plug.partition(".")
                renamed = renamed_path(path, names, attr.short_name)
                if renamed != path and self._named(name) is node:
                    plug = f"{name}{dot}{renamed}"
                plugs.append(plug)
            if plugs != [record.source, record.destination]:
                self._drive(record, False)
                record.set_plugs(*plugs)
                self._drive(record, True)
        node._forget_attributes()
        # Plugs name the attribute by its old name in the commands' wiring
        self._resets += 1

    def _named(self, name: str) -> Node | None:
        """The node a connection names, None for one the file does not hold."""
        try:
            return self.node(name.lstrip(":"))
        except (KeyError, ValueError):
            return None

    def _remove_attribute(self, node: Node, attribute: Attribute) -> None:
        """Remove an attribute the file added to a node, with its children
        and the values the node holds for them. Connections stay."""
        spec = attribute.spec
        assert spec is not None  # an added attribute has one
        self._before_edit()
        specs = node._specs()
        short_names = [spec.short_name]
        position = 0
        while position < len(short_names):
            short_names += specs[short_names[position]].children
            position += 1
        long_names = []
        for long_name, short_name in node._added_names.items():
            if short_name in short_names:
                long_names.append(long_name)
        self._drop_rows(
            lambda owner, record: (
                owner is node
                and record is not None
                and leaf_name(record.name) in short_names
            )
        )
        records = [record for record, _ in node._record_paths(spec.short_name)]
        node._record.remove_records(records)
        node._record.remove_attributes(long_names)
        node._forget_attributes()
        changes = node._changed()
        if changes is not None:
            for name in [*changes.values, *changes.locks]:
                if root_name(name) in short_names:
                    changes.values.pop(name, None)
                    changes.locks.pop(name, None)
            for name in long_names:
                changes.edited.pop(name, None)
                if name in changes.added:
                    del changes.added[name]
                else:
                    changes.removed[name] = None

    def _set_geometry(self, node: Node, geometry: Geometry) -> None:
        """Store the geometry of a curve, a surface or a lattice shape in
        place of the one it stores, with no check."""
        node._own()
        self._before_edit()
        node._record.set_geometry(geometry)
        node._forget_attributes()

    def _set_mesh(
        self, node: Node, mesh: Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        """Store a mesh whose UV and colour sets changed in the mesh shape
        that stores it, with no check."""
        node._own()
        self._before_edit()
        node._record.set_mesh(mesh, uv_indices, colour_indices)
        node._forget_records()

    def _add_mesh(
        self, node: Node, mesh: Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        """Store the mesh of a mesh shape that stores none, with no check."""
        node._own()
        self._before_edit()
        node._record.add_mesh(mesh, uv_indices, colour_indices)
        node._forget_records()

    def _drop_geometry(self, node: Node) -> None:
        """Remove the geometry a shape stores with its tweaks, the names of
        the sets of a mesh kept, with no check."""
        node._own()
        self._before_edit()
        node._record.drop_geometry()
        node._forget_records()

    def _own_form(self, node: Node) -> NodeRecord:
        """The record of a node in the format of the scene's own file, that
        of a referenced one may be the other."""
        return node_in_format(node._record, self._own_storage())

    def _copy_records(self, node: Node, record: NodeRecord) -> None:
        """Give a node a copy of every record of another, as `_own_form`
        gives it, added attributes included, with no check."""
        node._own()
        self._before_edit()
        node._record.copy_records(record)
        node._forget_attributes()

    def _copy_record(self, node: Node, record: AttributeRecord, name: str) -> None:
        """Add a copy of one of a node's records for attribute `name`, with
        no check."""
        node._own()
        self._before_edit()
        node._record.copy_record(record, name)
        node._forget_records()

    def _remove_records(self, node: Node, records: Collection[AttributeRecord]) -> None:
        """Remove records of a node, with no check."""
        node._own()
        self._drop_records(node, records)

    def _drop_attributes(self, node: Node, names: Collection[str]) -> None:
        """Remove every record of some attributes of a node, with no check."""
        gone = []
        for record in node._record.attributes():
            if root_name(record.name) in names:
                gone.append(record)
        if gone:
            self._remove_records(node, gone)

    def _drop_records(self, node: Node, records: Collection[AttributeRecord]) -> None:
        """Remove records of a node, a referenced one too."""
        self._before_edit()
        node._record.remove_records(records)
        node._forget_records()

    def _add_size(self, node: Node, name: str, count: int) -> None:
        """Add a record of the size of a multi of a node, with no check."""
        node._own()
        self._before_edit()
        node._record.add_size(name, count)
        node._forget_records()

    def _set_aliases(self, node: Node, pairs: list[str]) -> None:
        """Store the `attributeAliasList` of a node, alias then attribute in
        turn, with no check."""
        self._before_edit()
        changes = node._changed()
        if changes is not None:
            changes.aliased = True
            if "attributeAliasList" not in node._added_names:
                changes.added["attributeAliasList"] = None
        node._record.set_aliases(pairs)
        node._forget_attributes()

    def _driven_plugs(self, node: Node) -> list[tuple[str, ConnectionRecord]]:
        """The attributes of `node` that connections drive, with them. Read
        once from the file, then kept in step with the connections made and
        removed."""
        if self._driven is None:
            self._driven = {}
            for record in self._storage.connections():
                self._drive(record, True)
        return self._driven.get(id(node), [])

    def _drive(self, record: ConnectionRecord, driven: bool) -> None:
        """Count or forget a connection by its destination."""
        if self._driven is None:
            return
        node_name, _, attribute = record.destination.partition(".")
        node = self._find(node_name.lstrip(":"))
        if node is None:
            return
        plugs = self._driven.setdefault(id(node), [])
        if driven:
            plugs.append((attribute, record))
        elif (attribute, record) in plugs:
            plugs.remove((attribute, record))

    def _stored_name(self, node: Node, path: str) -> str:
        """The name files give a node in a connection. Its own when no other
        node has it, else its path, which also tells an instance, and the
        root namespace for a node Maya has in every scene."""
        if node.is_default or node._record.shared:
            return f":{node.name}"
        if node.is_dag and len(self._names().get(node.name, ())) > 1:
            return path
        if node.is_dag and len(node.paths) > 1:
            return path
        return node.name

    def _parent_name(self, node: Node) -> str:
        """The name files give a node above another, with no root namespace for
        one Maya has in every scene."""
        if len(self._names().get(node.name, ())) > 1:
            return node.path
        return self._stored_name(node, node.path).lstrip(":")

    def _connect(
        self, source: Plug, destination: Plug, next_available: bool
    ) -> ConnectionRecord:
        """Add a connection after the others, with no check. With
        `next_available` the destination is a multi named with no index."""
        self._before_edit()
        names = []
        for plug in (source, destination):
            names.append(f"{self._stored_name(plug.node, plug.path)}.{plug.attribute}")
        record = self._storage.add_connection(names[0], names[1], next_available)
        self._drive(record, True)
        self._index_link(record)
        return record

    def _connect_names(self, source: str, destination: str) -> None:
        """Add a connection between plugs named as files name them."""
        self._before_edit()
        record = self._storage.add_connection(source, destination, False)
        self._drive(record, True)
        self._index_link(record)
        # The commands read the connections again
        self._resets += 1

    def _check_own(self, record: ConnectionRecord) -> None:
        if self._is_filed(record):
            raise NotImplementedError("rewiring a connection of a referenced file")

    def _note_cut(self, record: ConnectionRecord) -> None:
        """Keep what a connection of a referenced file was, before it goes."""
        part = self._storage.part_of(record)
        if part is None:
            return
        source, _, source_attribute = record.source.partition(".")
        destination, _, attribute = record.destination.partition(".")
        first, second = self._known(source), self._known(destination)
        if first is None or second is None:
            return
        for top in self._loaded:
            for one in top.family():
                if one.storage is part:
                    place = one.place_of(record)
                    del one.places[id(record)]
                    going = record.next_available
                    cut = Cut(first, source_attribute, second, attribute, going, place)
                    one.cuts.append(cut)

    def _plugs_in_turn(
        self, node: Node, connected: list[tuple[ConnectionRecord | None, str]]
    ) -> list[str]:
        """The connected plugs of a node in the order Maya lists them, given
        with their connections. Those with a state of their own come first. A
        plug keeps the place of the connections of a referenced file it
        lost."""
        found = [attribute for _, attribute in connected]
        there = set(found)
        stated = node._stated_plugs() if len(there) > 1 else []
        cuts = []
        family = [] if node._reference is None else list(node._reference.top.family())
        for rank, one in enumerate(family):
            for cut in one.every_cut():
                if cut.source is node:
                    cuts.append(((0, rank, cut.place), cut.source_attribute))
                if cut.destination is node:
                    cuts.append(((0, rank, cut.place), cut.destination_attribute))
        if cuts:
            ranks = {id(one.storage): rank for rank, one in enumerate(family)}
            placed = []
            for position, (record, attribute) in enumerate(connected):
                place = (1, 0, position)
                part = None if record is None else self._storage.part_of(record)
                if record is not None and id(part) in ranks:
                    rank = ranks[id(part)]
                    place = (0, rank, family[rank].place_of(record))
                placed.append((place, attribute))
            placed = sorted(placed + cuts, key=lambda one: one[0])
            found = [attribute for _, attribute in placed]
        listed = in_first_order([*stated, *found], node._specs())
        return [attribute for attribute in listed if attribute in there]

    def _is_filed(self, record: ConnectionRecord) -> bool:
        """Whether a connection is one of a referenced file."""
        return self._storage.part_of(record) is not None

    def _join_again(self, loaded: Loaded, cut: Cut) -> None:
        """Make a connection of a referenced file that was removed again."""
        assert isinstance(self._storage, Assembly)  # it has a reference loaded
        self._before_edit()
        plugs = []
        for node, attribute in (cut[:2], cut[2:4]):
            plugs.append(f"{self._stored_name(node, node.path)}.{attribute}")
        loaded.cuts.remove(cut)
        record = self._storage.join_part(loaded.storage, *plugs)
        loaded.places[id(record)] = cut.place
        self._drive(record, True)
        self._index_link(record)
        # The commands read the connections again
        self._resets += 1

    def _disconnect_all(self, records: Collection[ConnectionRecord]) -> None:
        self._before_edit()
        held = []
        for record in records:
            if record.locked:
                # The plug stays locked with nothing into it
                name, _, attribute = record.destination.partition(".")
                node = self._find(name.lstrip(":"))
                if node is not None and not node.is_referenced:
                    held.append(node.attr(attribute))
            self._note_cut(record)
            self._drive(record, False)
            self._unindex_link(record)
        if records:
            self._storage.remove_connections(records)
        for plug in held:
            if plug.spec is not None:
                plug.locked = True

    def _redrive(self, record: ConnectionRecord, source: Plug) -> None:
        """Drive the destination of a connection from another plug, with no
        check. Its record stays where it is in the file."""
        self._check_own(record)
        self._before_edit()
        self._unindex_link(record)
        name = self._stored_name(source.node, source.path)
        record.set_plugs(f"{name}.{source.attribute}", record.destination)
        self._index_link(record)

    def _rewire(self, record: ConnectionRecord, source: str, destination: str) -> None:
        """Give a connection other ends, with no check. Its record stays
        where it is in the file."""
        self._check_own(record)
        self._before_edit()
        self._drive(record, False)
        self._unindex_link(record)
        record.set_plugs(source, destination)
        self._drive(record, True)
        self._index_link(record)
        # Plugs name the old ends in the commands' wiring
        self._resets += 1

    def file_attributes(self, extra: ExtraAttributes | None = None) -> list[Attribute]:
        """The stored string attributes that hold file paths, the ones Maya
        flags as file names in its schema or with `addAttr -usedAsFilename`.
        Those of the nodes of loaded references are listed too.

        `extra` adds attributes per node type, as stored short names (for
        example `{"transform": ["icon_path"]}`); subtypes inherit them.
        """
        found: list[Attribute] = []
        for node in self._nodes:
            strings = node._record.string_attributes()
            if not strings:
                continue
            names = set(file_attribute_names(node.type))
            if extra:
                for node_type in type_chain(node.type):
                    names.update(extra.get(node_type, ()))
            for added in node._record.added_attributes():
                if added.used_as_filename:
                    names.add(added.short_name)
            stored: dict[str, None] = {}
            for record in strings:
                if leaf_name(record.name) in names:
                    stored[record.name] = None
            for name in stored:
                found.append(Attribute(node, name))
        return found

    def reference_edits(self) -> list[tuple[Attribute, ReferenceEdits]]:
        """The edits each reference node records, with the attribute holding
        them. With loaded references they are those a save writes, on the
        nodes of a copy of the scene that cannot be changed."""
        if self._loaded:
            saved = self._saved()
            saved._is_copy = True
            return saved.reference_edits()
        found = []
        for node, record in self._edit_records():
            value = record.get_value()
            if isinstance(value, ReferenceEdits):
                found.append((Attribute(node, record.name), value))
        return found

    def _file_edits(
        self, extra: ExtraAttributes | None
    ) -> list[tuple[Attribute, ReferenceEdits, ReferenceEdit, str]]:
        # String setAttr edits on a file path attribute, matched by name only
        names = set(file_attribute_long_names())
        for attributes in (extra or {}).values():
            names.update(attributes)
        found = []
        for attribute, edits in self.reference_edits():
            for _, edit in edits.all_edits():
                if edit.kind != 2 or leaf_name(edit.strings[1]) not in names:
                    continue
                value = string_setattr_value(edit.strings[2])
                if value:
                    found.append((attribute, edits, edit, value))
        return found

    def dependencies(self, extra: ExtraAttributes | None = None) -> list[Dependency]:
        """Every file path the scene stores: references at every depth, file
        attributes, then file attributes set on referenced nodes. The paths
        that referenced files store are not listed.

        See `file_attributes` for `extra`; for reference edits its attribute
        names apply to every node type, since the edited node's type is not
        stored in this file.
        """
        if self._loaded:
            return self._saved().dependencies(extra)
        dependencies = [
            Dependency(r.path, r.node, None, "reference") for r in self._all_references
        ]
        frames: dict[int, bool] = {}
        for attribute in self.file_attributes(extra):
            node = attribute.node
            if id(node) not in frames:
                frames[id(node)] = _uses_frames(node)
            value = attribute.value
            for path in value if isinstance(value, list) else [value]:
                if isinstance(path, str) and path:
                    dependencies.append(
                        Dependency(
                            path,
                            node.path,
                            attribute.name,
                            "attribute",
                            frames[id(node)],
                        )
                    )
        edited_frames = self._frame_edits()
        for _, _, edit, path in self._file_edits(extra):
            node_name, attribute_name = edit.strings[0], edit.strings[1]
            dependencies.append(
                Dependency(
                    path,
                    node_name,
                    attribute_name,
                    "reference edit",
                    node_name in edited_frames,
                )
            )
        return dependencies

    def _frame_edits(self) -> set[str]:
        """Referenced nodes whose `useFrameExtension` this file's edits turn on."""
        nodes = set()
        for _, edits in self.reference_edits():
            for _, edit in edits.all_edits():
                if edit.kind != 2 or leaf_name(edit.strings[1]) not in _FRAMES:
                    continue
                values = edit.strings[2].split()
                try:
                    if len(values) == 1 and number(values[0]):
                        nodes.add(edit.strings[0])
                except ValueError:
                    pass
        return nodes

    def remap_paths(
        self,
        remap: Callable[[str], str | None],
        extra: ExtraAttributes | None = None,
    ) -> int:
        """Replace every stored file path `p` with `remap(p)`; return how many changed.

        Covers everything `dependencies` lists. `remap` returns the new path,
        or None (or `p`) to keep it; it sees paths exactly as stored, with no
        normalisation. See `dependencies` for `extra`. A new path the file
        cannot store is refused before anything is written. References are
        loaded again from their new paths.
        """
        if self._opens_references():
            return self._change_file(lambda saved: saved.remap_paths(remap, extra))
        changed = 0
        references = []
        for reference in self._all_references:
            new = _remapped(remap, reference.path)
            if new != reference.path:
                reference._check_path(new)
                references.append((reference, new))
                changed += 1
        values: list[tuple[Attribute, str | list[str]]] = []
        for attribute in self.file_attributes(extra):
            value = attribute.value
            new_value: str | list[str]
            if isinstance(value, list):
                new_value = [_remapped(remap, v) for v in value]
                count = sum(a != b for a, b in zip(value, new_value))
            elif isinstance(value, str) and value:
                new_value = _remapped(remap, value)
                count = int(new_value != value)
            else:
                continue
            if count:
                attribute._check_text(new_value)
                values.append((attribute, new_value))
                changed += count
        edited: dict[Attribute, ReferenceEdits] = {}
        for attribute, edits, edit, path in self._file_edits(extra):
            new_path = _remapped(remap, path)
            if new_path != path:
                edit.strings[2] = string_setattr_arguments(new_path)
                edited[attribute] = edits
                changed += 1
        for attribute, edits in edited.items():
            attribute._check_text(edits)
        for reference, new in references:
            reference.path = new
        for attribute, new_value in values:
            # Locked or connected, the stored path is replaced all the same
            attribute._store(new_value)
        for attribute, edits in edited.items():
            attribute._store(edits)
        return changed

    def replace_strings(self, replace: Callable[[str], str]) -> int:
        """Put the names and strings the file stores through `replace`, like a
        text replace over the whole file; return how many changed.

        Covered: node names and parents, the nodes named by connections,
        relationships, instances and reference edits, the values set by
        reference edits, string attribute values (paths, notes, expression
        and script MEL), references (path, namespace, reference node, cached
        options), `fileInfo`, and the externalContentTable (CRCs recomputed).
        Attribute names, node types, plugins and default nodes are left
        alone, everywhere: a match in an attribute name changes nothing.

        Names stay consistent when `replace` changes a name the same way
        wherever it appears: on its own, in a DAG path (`|grp|name`), after
        a namespace (`ns:name`). A node name `rename` would refuse is refused
        before anything is written, and so is a string the code page of a
        `.ma` file cannot hold. Referenced files stay as they are, their
        references are loaded again.
        """
        if self._opens_references():
            return self._change_file(lambda saved: saved.replace_strings(replace))
        defaults = set(DEFAULT_NODES)
        for node in self._nodes:
            if node.is_default:
                defaults.add(node.name)
        seen = set()
        for node in self._nodes:
            names = [] if node.is_default else [node.name]
            if node.parent_name is not None:
                names.extend(path_parts(node.parent_name)[::2])
            for name in names:
                if not name or name in seen or name.lstrip(":") in defaults:
                    continue
                seen.add(name)
                new = replace(name)
                # A name in the root namespace may start with `:`
                check_name(new.lstrip(":") if isinstance(new, str) else new)
        self._before_edit()
        changed = self._own_storage().replace_strings(replace)
        assert self._content is not None  # bound by _before_edit
        table, bindings = self._content
        # Bound rows follow their node, attribute or reference on save; the
        # others (plugin attributes the schema lacks) get the text replace
        bound = {id(row) for row, _, _ in bindings}
        rows = 0
        for row in table.rows:
            if id(row) in bound:
                continue
            path = replace(row.path)
            resolved = row.resolved_path if path == row.path else _resolved(path)
            rows += row.update(
                replace(row.node), path, resolved, self._storage.codepage
            )
        if rows:
            self._storage.set_metadata(table.text)
        # Names changed under the caches
        self._forget_names()
        return changed + rows

    @no_collection()
    def _convert(self, name: str) -> Scene:
        """This scene in the other format, as a new scene with no file.

        `name` is the file name a `.ma` header gives.
        """
        storage = self._saved()._own_storage()
        other = ".ma" if storage.extension == ".mb" else ".mb"
        return Scene(in_format(storage, other, name=name), None)

    def save_as(self, path: str | Path) -> None:
        """Save to a new file; refuses to overwrite one (`FileExistsError`).

        The write is atomic: bytes go to a temporary sibling file which then
        replaces the target. The last `.ma` or `.mb` extension of the name
        picks the format, so `temp.mb.bak` and `temp.ma.mb` save a `.mb` file.
        A name with neither keeps the format of the scene's file.

        Saving in the other format converts the scene. Conversion keeps
        records in order and moves values between the formats' units. It
        raises `NotImplementedError` on what it does not handle yet, such as
        plugin node types with no known type id or plugin data, and
        `ValueError` on what it cannot place exactly, before writing anything.
        """
        target = Path(path)
        if target.exists():
            raise FileExistsError(f"refusing to overwrite {target}")
        file_format = self._format
        for suffix in target.suffixes:
            if suffix.lower() in (".ma", ".mb"):
                file_format = suffix.lower()
        self._write(target, file_format)

    def _write(self, target: Path, file_format: str) -> None:
        if file_format == self._storage.extension:
            if self._edits:
                self._keep_driven_tweaks()
            data = self._apart()
            if data is None:
                data = self._copy()[0]._storage.to_bytes()
        else:
            scene = self._convert(target.name)
            scene._keep_driven_tweaks()
            data = scene._storage.to_bytes()
        temporary = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("xb") as f:
                f.write(data)
            os.replace(temporary, target)
        finally:
            if temporary.exists():  # missing_ok needs Python 3.8
                temporary.unlink()
        self._path = target
        self._format = file_format

    def _keep_driven_tweaks(self) -> None:
        """Have a `.mb` keep what connections give the tweaks of meshes."""
        if self._storage.extension != ".mb":
            return
        for record in self._storage.connections():
            if record.mentions(".pt["):
                name, _, attribute = record.destination.partition(".")
                node = self._known(name)
                if node is not None and attribute.startswith("pt["):
                    node._record.keep_tweaks()

    def __repr__(self) -> str:
        return f"Scene({self._path}, Maya {self.version}, {len(self._nodes)} nodes)"


def _remapped(remap: Callable[[str], str | None], path: str) -> str:
    new = remap(path)
    return path if new is None else new


# `useFrameExtension`: the file name is one frame of a sequence (file, imagePlane)
_FRAMES = ("useFrameExtension", "ufe")


def _uses_frames(node: Node) -> bool:
    for record in node._record.attributes():
        if record.name == "ufe":
            try:
                return record.get_number() != 0
            except (NotImplementedError, ValueError):
                return False
    return False


def _resolved(path: str) -> str:
    # Maya stores the resolved path of an existing file, "" otherwise; only
    # environment variables are resolved here (no workspace or dirmap rules)
    found = expanded(path)
    return found if os.path.isfile(found) else ""


_ContentBinding = Tuple[ContentRow, Union[Node, Reference], Optional["AttributeRecord"]]
