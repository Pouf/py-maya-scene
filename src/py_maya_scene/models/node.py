"""Nodes and their attributes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..attribute_paths import parse_path, path_name, root_name
from ..dag_paths import below
from ..resolvers.attribute_names import short_attribute_name
from ..resolvers.attribute_specs import added_attribute_specs, attribute_specs
from .attribute import Attribute, attribute_path, full_path
from .rename import rename_node

if TYPE_CHECKING:
    from ..attribute_paths import Component
    from ..binary.scene_chunks import AddedAttribute, Attr
    from ..resolvers.attribute_specs import AttributeSpec
    from ..storage.base import AttributeRecord, NodeRecord
    from .scene import Scene


class Node:
    """A node the file creates, or a default node whose attributes it edits."""

    def __init__(self, _record: NodeRecord, scene: Scene) -> None:
        self._record = _record
        self.scene = scene
        self._spec_cache: dict[str, AttributeSpec] | None = None
        # The attributes the file adds to the node, by short name, and their
        # short names by long name, read with the specs
        self._added_cache: dict[str, AddedAttribute] = {}
        self._added_name_cache: dict[str, str] = {}
        self._paths_cache: dict[str, list[tuple[AttributeRecord, list[Component]]]]
        self._paths_cache = {}
        # The sparse lists of records by record, None for a record of none
        self._sparse_cache: dict[int, list[list[tuple[int, float]]] | None] = {}
        self._paths_read = False

    @property
    def is_default(self) -> bool:
        """True for a node the file does not create (a `select -ne` block)."""
        return self._record.is_default

    @property
    def name(self) -> str:
        """Name, with its namespace (`ns:target`).

        Setting it is `rename(value)` with its defaults.
        """
        return self._record.name

    @name.setter
    def name(self, value: str) -> None:
        rename_node(self.scene, self, value)

    def rename(
        self, new_name: str, *, shapes: bool = True, in_strings: bool = False
    ) -> None:
        """Rename the node and rewrite every stored reference to it.

        Rewritten: parents, connections, relationships, reference edits and the
        externalContentTable (on save). Like `maya.cmds.rename`, renaming a
        transform also renames its shapes whose name starts with the old name
        (`boxShape` > `crateShape`), unless `shapes` is False.

        `in_strings` also rewrites node names inside string attribute values
        that name a node (`"box"`, `"|grp|box.tx"`) and inside the MEL of
        expressions and script nodes (`getAttr box.ty`). Maya does not, and
        a string that only looks like a node name (`box.exr`) is rewritten too.
        """
        rename_node(self.scene, self, new_name, shapes=shapes, in_strings=in_strings)

    @property
    def type_id(self) -> int | None:
        """Type id, or None when unknown (default nodes, plugin types in `.ma`)."""
        return self._record.type_id

    @property
    def type(self) -> str:
        """Type name, `0x...` for an unknown `.mb` type id, `""` for an unknown default node."""
        return self._record.type_name

    @property
    def uuid(self) -> str | None:
        return self._record.uuid

    @property
    def parent_name(self) -> str | None:
        """Parent as stored: a short name, or a DAG path when the name is ambiguous."""
        return self._record.parent_name

    @property
    def parent(self) -> Node | None:
        """The parent node, or None for a root node or a parent outside this file."""
        parent_name = self.parent_name
        if parent_name is None:
            return None
        return self.scene._find(parent_name)

    @property
    def children(self) -> list[Node]:
        """The nodes parented under this one, in file order. An instanced
        node is a child of each of its parents."""
        return self.scene._child_nodes(self)

    @property
    def locked(self) -> bool:
        """Whether `lockNode` locked the node. Maya does not store the
        lock of a default node, setting it raises `NotImplementedError`."""
        return self._record.locked

    @locked.setter
    def locked(self, value: bool) -> None:
        if bool(value) != self.locked:
            self.scene._before_edit()
            self._record.set_locked(bool(value))

    @property
    def is_dag(self) -> bool:
        return self._record.is_dag

    @property
    def is_transform(self) -> bool:
        return self._record.is_transform

    @property
    def _is_shape(self) -> bool:
        """A DAG node that is not a transform, whose children come after `->`."""
        return self.is_dag and not self.is_transform

    @property
    def path(self) -> str:
        """Long name: the full DAG path for DAG nodes, the name otherwise."""
        cache = self.scene._path_cache
        cached = cache.get(id(self))
        if cached is not None:
            return cached
        # Walk up, not recurse: rigs nest joints hundreds of levels deep
        chain: list[Node] = []
        node = self
        # The parent's path and the separator before its children
        prefix: str | None = None
        while True:
            chain.append(node)
            parent_name = node.parent_name
            if parent_name is None:
                break
            if parent_name.startswith("|"):
                # An absolute path is the parent's path already
                prefix = below(parent_name, self.scene._names_shape(parent_name))
                break
            parent = self.scene._find(parent_name, primary=True)
            if parent is None:
                # Parent outside this file (a referenced node): the best known path
                prefix = f"|{parent_name}|"
                break
            if "|" in parent_name or id(parent) in cache:
                prefix = below(parent.path, parent._is_shape)
                break
            if len(chain) > len(self.scene._nodes):
                raise ValueError(f"the parents of {self.name} form a loop")
            node = parent
        for node in reversed(chain):
            if prefix is None:
                path = f"|{node.name}" if node.is_dag else node.name
            else:
                path = prefix + node.name
            cache[id(node)] = path
            if node is not self:
                prefix = below(path, node._is_shape)
        return cache[id(self)]

    @property
    def paths(self) -> list[str]:
        """Every DAG path of the node, `path` first: one per parent (instancing
        adds parents), times the paths of each parent."""
        if not self.scene._instance_parents():
            return [self.path]
        cache = self.scene._paths_cache
        # Parents first, without recursing (see `path`); a node met again
        # while its parents are pending is its own ancestor
        stack = [self]
        expanded: set[int] = set()
        while stack:
            node = stack[-1]
            if id(node) in cache:
                stack.pop()
                continue
            parents = node._parents()
            pending = [p for _, p in parents if p is not None and id(p) not in cache]
            if pending:
                if id(node) in expanded:
                    raise ValueError(f"the parents of {node.name} form a loop")
                expanded.add(id(node))
                stack += pending
                continue
            stack.pop()
            paths = []
            for parent_name, parent in parents:
                if parent is None:
                    absolute = parent_name.startswith("|")
                    prefix = parent_name if absolute else f"|{parent_name}"
                    shape = absolute and self.scene._names_shape(parent_name)
                    paths.append(below(prefix, shape) + node.name)
                else:
                    for parent_path in cache[id(parent)]:
                        paths.append(below(parent_path, parent._is_shape) + node.name)
            cache[id(node)] = paths or [node.path]
        return cache[id(self)]

    def _parents(self) -> list[tuple[str, Node | None]]:
        """Parent names, the primary one first, with the nodes they name."""
        names = [] if self.parent_name is None else [self.parent_name]
        names += self.scene._instance_parents().get(id(self), [])
        return [(name, self.scene._find(name)) for name in names]

    @property
    def attributes(self) -> list[Attribute]:
        """The attributes the file stores a value or flags for, in file order.
        A multi and a numeric compound come once, whichever elements or
        children the file stores."""
        specs = self._specs()
        names: dict[str, None] = {}
        for record in self._record.attributes():
            name = record.name
            try:
                path = full_path(parse_path(name), specs)
            except ValueError:  # a name no attribute can have
                continue
            names[path_name(attribute_path(path, specs))] = None
        return [Attribute(self, name) for name in names]

    def _record_paths(
        self, attribute: str
    ) -> list[tuple[AttributeRecord, list[Component]]]:
        """The records whose full path starts with `attribute`, with that path,
        in file order. Parsed once, since attributes read them for every value."""
        if not self._paths_read:
            specs = self._specs()
            for record in self._record.attributes():
                name = record.name
                try:
                    path = full_path(parse_path(name), specs)
                except ValueError:  # a name no attribute can have
                    continue
                self._paths_cache.setdefault(path[0][0], []).append((record, path))
            self._paths_read = True
        return self._paths_cache.get(attribute, [])

    def _forget_records(self) -> None:
        """Read the records again after one was added."""
        self._paths_cache = {}
        self._sparse_cache = {}
        self._paths_read = False

    def _forget_attributes(self) -> None:
        """Read the attributes again after one was added or removed."""
        self._spec_cache = None
        self._forget_records()

    def _specs(self) -> dict[str, AttributeSpec]:
        """Specs of the node's attributes by short name, added ones included."""
        if self._spec_cache is None:
            added = self._record.added_attributes()
            specs = dict(attribute_specs(self.type, self.scene.version))
            specs.update(added_attribute_specs(added))
            self._spec_cache = specs
            self._added_cache = {a.short_name: a for a in added}
            self._added_name_cache = {a.long_name: a.short_name for a in added}
        return self._spec_cache

    @property
    def _added_names(self) -> dict[str, str]:
        """Short names of the attributes the file adds, by long name."""
        self._specs()
        return self._added_name_cache

    def _added(self, short_name: str) -> AddedAttribute | None:
        """The `addAttr` record of an attribute the file adds to the node."""
        self._specs()
        return self._added_cache.get(short_name)

    def _added_attr(self, short_name: str) -> Attr | None:
        """The whole `ATTR` of an attribute the file adds to the node."""
        added = self._added(short_name)
        return None if added is None else self._record.added_attr(added.long_name)

    def attr(self, name: str) -> Attribute:
        """The attribute named `name`, by short or long names with indices
        (`tx`, `translate`, `pnts[3]`, `uvSet[0].uvSetName`), with the value
        and flags the file gives it.

        Long names come from Maya's schema and from the node's `addAttr`
        records. Attributes of node types the schema misses go by their
        stored name only.
        """
        short = short_attribute_name(self.type, name, self._added_names)
        head = root_name(short)
        if head not in self._specs() and "aal" in self._added_names.values():
            # An alias a blend shape or a constraint gives one of its plugs
            aliases = self.aliases()
            if head in aliases:
                return self.attr(aliases[head] + short[len(head) :])
        return Attribute(self, short)

    def aliases(self) -> dict[str, str]:
        """The aliases of the node's plugs, `attributeAliasList`, alias then
        attribute by long names."""
        pairs = self._record.aliases()
        return dict(zip(pairs[0::2], pairs[1::2]))

    def __repr__(self) -> str:
        return f"Node({self.path!r}, {self.type!r})"
