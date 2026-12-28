"""A Maya scene, whatever its format."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, Optional, Tuple, Union

from ..attribute_paths import leaf_name, root_name
from ..binary.scene_chunks import Attr, ReferenceEdit, ReferenceEdits
from ..commands import Commands
from ..convert import to_ma, to_mb
from ..dag_paths import last_name, names_path, path_parts
from ..data.node_types import DEFAULT_NODES
from ..mel import number, string_setattr_arguments, string_setattr_value
from ..metadata import ContentRow, ContentTable
from ..resolvers.default_nodes import default_node_names
from ..resolvers.file_attributes import (
    file_attribute_long_names,
    file_attribute_names,
    file_attribute_short_name,
    type_chain,
)
from ..storage.base import UnstoredNodeRecord, remove_items
from ..storage.ma import MaScene
from ..storage.mb import MbScene
from .attribute import Attribute
from .node import Node
from .reference import Reference
from .rename import check_name, move_node

if TYPE_CHECKING:
    from typing import Callable, Collection, Iterable, Mapping

    from ..binary.geometry import Mesh
    from ..commands.connections import Plug
    from ..storage.base import (
        AttributeRecord,
        ConnectionRecord,
        Geometry,
        InstanceRecord,
        NodeRecord,
        Plugin,
        RelationshipRecord,
        SceneStorage,
    )
    from ..units import Units

    ExtraAttributes = Mapping[str, Iterable[str]]


class Connection(NamedTuple):
    """A `connectAttr` stored in the file."""

    source: str
    destination: str
    next_available: bool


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
        self._storage = _storage
        self._path = path
        # Format of the file at `_path`, the other one after a converted save
        self._format = ".mb" if isinstance(_storage, MbScene) else ".ma"
        self._all_references = [Reference(r, self) for r in _storage.references()]
        self._nodes = [Node(r, self) for r in _storage.nodes()]
        self._by_name: dict[str, list[Node]] | None = None
        # By name, whether the node under each stored parent name is a shape
        self._name_parents: dict[str, dict[str, bool]] = {}
        self._path_cache: dict[int, str] = {}
        self._paths_cache: dict[int, list[str]] = {}
        self._extra_parents: dict[int, list[str]] | None = None
        self._children: dict[int, list[Node]] | None = None
        # By node, when it was put under its parent since the file was read.
        # A parent lists these children last, in that order
        self._attached: dict[int, int] = {}
        self._attachments = 0
        self._maya_nodes: list[Node] | None = None
        # The default nodes the file does not name, by name
        self._unstored: dict[str, Node] = {}
        # By node, its place in Maya's order, which created nodes take next
        self._order: dict[int, int] = {}
        self._next_order = 0
        # Count the edits that change names or paths, and the edits that
        # change every name at once
        self._naming = 0
        self._resets = 0
        # By node, the attributes a connection drives, as the file names them
        self._driven: dict[int, list[str]] | None = None
        # Counts the edits, for what is derived from the scene and kept
        self._edits = 0
        self._commands: Commands | None = None
        self._units: Units | None = None
        self._version: str | None = None
        # externalContentTable rows bound to what they describe, at the first edit
        self._content: tuple[ContentTable, list[_ContentBinding]] | None = None
        # Connection records by the names of the nodes they name, on their
        # own or in a path, read at the first rename and kept in step
        self._link_index: dict[str, list[ConnectionRecord]] | None = None
        # The nodes of type `reference`, which hold the reference edits
        self._reference_nodes: list[Node] | None = None
        # The nodes whose stored parent no node of the file has, a node of a
        # reference most often, and the names of those parents
        self._dangling: list[Node] = []
        self._dangling_names: set[str] = set()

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
                for found in children.values():
                    found.sort(key=self._attachment)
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

    def _links_naming(self, names: Iterable[str]) -> list[ConnectionRecord]:
        """The connection records that name a node by one of `names`, on its
        own or in a path."""
        if self._link_index is None:
            self._link_index = {}
            for record in self._storage.connections():
                self._index_link(record)
        found: dict[int, ConnectionRecord] = {}
        for name in names:
            for record in self._link_index.get(name, ()):
                found[id(record)] = record
        return list(found.values())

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
        if self._link_index is not None:
            for key in self._link_keys(record):
                self._link_index.setdefault(key, []).append(record)

    def _unindex_link(self, record: ConnectionRecord) -> None:
        """Leave out a record, before its names change or it goes."""
        if self._link_index is not None:
            for key in self._link_keys(record):
                records = self._link_index[key]
                records.remove(record)
                if not records:
                    del self._link_index[key]

    def _edit_records(self) -> list[tuple[Node, AttributeRecord]]:
        """The records of reference edits, with the reference node of each."""
        if self._reference_nodes is None:
            self._reference_nodes = [n for n in self._nodes if n.type == "reference"]
        found = []
        for node in self._reference_nodes:
            for record in node._record.attributes():
                if record.type == "REFE":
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
            number = 1
            while f"{name}{number}" in self._names():
                number += 1
            node = self._create_node(node_type, f"{name}{number}", parent, shared)
            node.rename(name, shapes=False)
            return node
        self._before_edit()
        stored = None if parent is None else self._stored_name(parent, parent.path)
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
            self._by_name.setdefault(name, []).append(node)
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
        if self._content is not None:
            table, bindings = self._content
            rows = [row for row, owner, _ in bindings if id(owner) in gone]
            if rows:
                table.remove(rows)
                kept = [b for b in bindings if id(b[1]) not in gone]
                self._content = (table, kept)
                self._storage.set_metadata(table.text)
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
                named = self._by_name.get(node.name, [])
                if node in named:
                    named.remove(node)
                if not named:
                    self._by_name.pop(node.name, None)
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

    def _add_instance(
        self, child: Node, parent: Node, after: Node | None = None
    ) -> None:
        """Make `child` a child of `parent` too, last among its children,
        with no check. The file adds it after the node `after`, or after
        `parent` when it is the newer node."""
        self._before_edit()
        stored = self._stored_name(parent, parent.path)
        anchor = parent if after is None else after
        self._storage.add_instance(child.path, stored, anchor._record)
        self._extra_parents = None
        self._paths_cache.clear()
        if self._children is not None:
            self._children.setdefault(id(parent), []).append(child)
        self._naming += 1

    def _move_instances(self, moved: list[Node]) -> None:
        """Put the instance records that name a moved node as the extra
        parent, or come right after one, after the moved nodes."""
        moved_ids = {id(node) for node in moved}
        record_ids = {id(node._record) for node in moved}
        storage = self._storage
        following = []
        for record, anchor in zip(storage.instances(), storage.instance_anchors()):
            extra = self._find(record.parent)
            if (extra is not None and id(extra) in moved_ids) or id(
                anchor
            ) in record_ids:
                following.append(record)
        if following:
            storage.move_instances_last(following)

    def _reparent(self, node: Node, parent: Node | None) -> None:
        """Put a DAG node under another parent, or under the world, last
        among its children, with no check."""
        subtree = self._own_subtree(node)
        old_parent = node.parent
        move_node(self, node, parent)
        # The externalContentTable rows of the nodes that move, by the name
        # of the record each is bound to
        moved_ids = {id(moved) for moved in subtree}
        bound_names = []
        if self._content is not None:
            for _, owner, record in self._content[1]:
                moving = record is not None and id(owner) in moved_ids
                bound_names.append(record.name if moving else None)
        self._storage.move_last([moved._record for moved in subtree])
        self._move_instances(subtree)
        for moved in subtree:
            # Their records are other statements now
            moved._forget_attributes()
        if self._content is not None:
            table, bindings = self._content
            bound = []
            for (row, owner, record), name in zip(bindings, bound_names):
                if name is not None:
                    assert isinstance(owner, Node)  # an attribute's row
                    for again in owner._record.string_attributes():
                        if again.name == name:
                            record = again
                bound.append((row, owner, record))
            self._content = (table, bound)
        self._attach(node)
        children = self._children
        if children is not None:
            # The children read stay, but for the node that moved
            if old_parent is not None:
                children[id(old_parent)].remove(node)
            if parent is not None:
                children.setdefault(id(parent), []).append(node)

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

    def _store_default(self, name: str) -> NodeRecord:
        """Give a default node the file does not name a record of its own."""
        node = self._unstored.pop(name)
        node._record = self._storage.add_default(name)
        node._forget_records()
        self._nodes.append(node)
        if self._by_name is not None:
            self._by_name.setdefault(name, []).append(node)
        return node._record

    def _before_edit(self) -> None:
        """Bind the externalContentTable rows while names and paths are unchanged."""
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
            short = (
                file_attribute_short_name(node.type, row.attribute) if node else None
            )
            if node is None or short is None:
                continue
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

    def _names(self) -> dict[str, list[Node]]:
        """Nodes by name, built once and kept up to date by renames."""
        if self._by_name is None:
            self._by_name = {}
            for node in self._nodes:
                self._by_name.setdefault(node.name, []).append(node)
        return self._by_name

    def _renamed(self, node: Node, old_name: str, moved: list[Node]) -> None:
        if node.name != old_name and self._maya_nodes is not None:
            # Maya finds a node by name as the newest once renamed
            self._order[id(node)] = self._next_order
            self._next_order += 1
        names = self._names()
        names[old_name].remove(node)
        if not names[old_name]:
            del names[old_name]
        names.setdefault(node.name, []).append(node)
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
        """Required plugins (`requires`), with the node types used from them."""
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
        """Nodes the file creates or edits, in file order."""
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
        """`connectAttr` statements, in file order."""
        return [
            Connection(r.source, r.destination, r.next_available)
            for r in self._storage.connections()
        ]

    def _add_attributes(self, node: Node, attrs: list[Attr]) -> None:
        """Add attributes to a node, a compound with its children, with no check."""
        self._before_edit()
        for attr in attrs:
            node._record.add_attribute(attr)
        node._forget_attributes()

    def _relate(self, kind: str, node: str, plugs: list[str]) -> RelationshipRecord:
        """Add a `relationship`, as a light link, with no check."""
        self._before_edit()
        return self._storage.add_relationship(kind, node, plugs)

    def _edit_attribute(self, node: Node, attr: Attr) -> None:
        """Write the `ATTR` of an attribute the file adds to a node again,
        with no check."""
        self._before_edit()
        node._record.replace_attribute(attr)
        node._forget_attributes()

    def _rename_attribute(self, node: Node, old: Attr, attr: Attr) -> None:
        """Rename an attribute the file adds to a node: its `ATTR`, the
        records of its values and the connections that name it."""
        self._before_edit()
        names = {old.long_name, old.short_name}
        node._record.replace_attribute(attr, old.long_name)
        node._record.rename_records(names, attr.short_name)
        for record in self._links_naming([last_name(node.path)]):
            plugs = []
            for plug in (record.source, record.destination):
                name, dot, path = plug.partition(".")
                root = root_name(path)
                if root in names and self._named(name) is node:
                    plug = f"{name}{dot}{attr.short_name}{path[len(root) :]}"
                plugs.append(plug)
            if plugs != [record.source, record.destination]:
                record.set_plugs(*plugs)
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
        records = [record for record, _ in node._record_paths(spec.short_name)]
        node._record.remove_records(records)
        node._record.remove_attributes(long_names)
        node._forget_attributes()

    def _set_geometry(self, node: Node, geometry: Geometry) -> None:
        """Store the geometry of a curve, a surface or a lattice shape in
        place of the one it stores, with no check."""
        self._before_edit()
        node._record.set_geometry(geometry)
        node._forget_attributes()

    def _set_mesh(
        self, node: Node, mesh: Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        """Store a mesh whose UV and colour sets changed in the mesh shape
        that stores it, with no check."""
        self._before_edit()
        node._record.set_mesh(mesh, uv_indices, colour_indices)
        node._forget_records()

    def _add_mesh(
        self, node: Node, mesh: Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        """Store the mesh of a mesh shape that stores none, with no check."""
        self._before_edit()
        node._record.add_mesh(mesh, uv_indices, colour_indices)
        node._forget_records()

    def _drop_mesh(self, node: Node) -> None:
        """Remove the geometry a mesh shape stores, the names of its sets
        kept, with no check."""
        self._before_edit()
        node._record.drop_mesh()
        node._forget_records()

    def _copy_records(self, node: Node, source: Node) -> None:
        """Give a node a copy of every record of another, added attributes
        included, with no check."""
        self._before_edit()
        node._record.copy_records(source._record)
        node._forget_attributes()

    def _copy_record(self, node: Node, record: AttributeRecord, name: str) -> None:
        """Add a copy of one of a node's records for attribute `name`, with
        no check."""
        self._before_edit()
        node._record.copy_record(record, name)
        node._forget_records()

    def _remove_records(self, node: Node, records: Collection[AttributeRecord]) -> None:
        """Remove records of a node, with no check."""
        self._before_edit()
        node._record.remove_records(records)
        node._forget_records()

    def _add_size(self, node: Node, name: str, count: int) -> None:
        """Add a record of the size of a multi of a node, with no check."""
        self._before_edit()
        node._record.add_size(name, count)
        node._forget_records()

    def _set_aliases(self, node: Node, pairs: list[str]) -> None:
        """Store the `attributeAliasList` of a node, alias then attribute in
        turn, with no check."""
        self._before_edit()
        node._record.set_aliases(pairs)

    def _driven_plugs(self, node: Node) -> list[str]:
        """The attributes of `node` that connections drive. Read once from
        the file, then kept in step with the connections made and removed."""
        if self._driven is None:
            self._driven = {}
            for record in self._storage.connections():
                self._drive(record.destination, True)
        return self._driven.get(id(node), [])

    def _drive(self, destination: str, driven: bool) -> None:
        """Count or forget a connection to the plug `destination` names."""
        if self._driven is None:
            return
        node_name, _, attribute = destination.partition(".")
        node = self._find(node_name.lstrip(":"))
        if node is None:
            return
        plugs = self._driven.setdefault(id(node), [])
        if driven:
            plugs.append(attribute)
        elif attribute in plugs:
            plugs.remove(attribute)

    def _stored_name(self, node: Node, path: str) -> str:
        """The name files give a node in a connection. Its own when no other
        node has it, else its path, which also tells an instance, and the
        root namespace for a default node."""
        if node.is_default:
            return f":{node.name}"
        if node.is_dag and len(self._names().get(node.name, ())) > 1:
            return path
        if node.is_dag and len(node.paths) > 1:
            return path
        return node.name

    def _connect(
        self, source: Plug, destination: Plug, next_available: bool
    ) -> ConnectionRecord:
        """Add a connection after the others, with no check. With
        `next_available` the destination is a multi named with no index."""
        self._before_edit()
        names = []
        for plug in (source, destination):
            names.append(f"{self._stored_name(plug.node, plug.path)}.{plug.attribute}")
        self._drive(names[1], True)
        record = self._storage.add_connection(names[0], names[1], next_available)
        self._index_link(record)
        return record

    def _disconnect_all(self, records: Collection[ConnectionRecord]) -> None:
        self._before_edit()
        for record in records:
            self._drive(record.destination, False)
            self._unindex_link(record)
        if records:
            self._storage.remove_connections(records)

    def _rewire(self, record: ConnectionRecord, source: str, destination: str) -> None:
        """Give a connection other ends, with no check. Its record stays
        where it is in the file."""
        self._before_edit()
        self._drive(record.destination, False)
        self._unindex_link(record)
        record.set_plugs(source, destination)
        self._drive(destination, True)
        self._index_link(record)
        # Plugs name the old ends in the commands' wiring
        self._resets += 1

    def file_attributes(self, extra: ExtraAttributes | None = None) -> list[Attribute]:
        """The stored string attributes that hold file paths, the ones Maya
        flags as file names in its schema or with `addAttr -usedAsFilename`.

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
        """The edits each reference node records, with the attribute holding them."""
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
        attributes, then file attributes set on referenced nodes.

        See `file_attributes` for `extra`; for reference edits its attribute
        names apply to every node type, since the edited node's type is not
        stored in this file.
        """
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
        cannot store is refused before anything is written.
        """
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
        `.ma` file cannot hold.
        """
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
        changed = self._storage.replace_strings(replace)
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
        self._by_name = None
        self._driven = None
        self._name_parents.clear()
        self._path_cache.clear()
        self._paths_cache.clear()
        self._extra_parents = None
        self._children = None
        self._link_index = None
        self._reference_nodes = None
        self._naming += 1
        self._resets += 1
        return changed + rows

    def _convert(self, name: str) -> Scene:
        """This scene in the other format, as a new scene with no file.

        `name` is the file name a `.ma` header gives.
        """
        self._sync_content_table()
        storage = self._storage
        if isinstance(storage, MbScene):
            return Scene(MaScene(to_ma(storage, name)), None)
        assert isinstance(storage, MaScene)
        if self._edits:
            # Read again, so that added and removed statements are in place
            storage = MaScene(storage.to_bytes())
        return Scene(MbScene(to_mb(storage)), None)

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
        self._sync_content_table()
        native = ".mb" if isinstance(self._storage, MbScene) else ".ma"
        if file_format == native:
            data = self._storage.to_bytes()
        else:
            data = self._convert(target.name)._storage.to_bytes()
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
    expanded = os.path.expandvars(path)
    return expanded.replace("\\", "/") if os.path.isfile(expanded) else ""


_ContentBinding = Tuple[ContentRow, Union[Node, Reference], Optional["AttributeRecord"]]
