"""What the scene model needs from a file format.

`.mb` (chunks) and `.ma` (MEL statements) store the same scene; each format
implements these records over its own storage, and the models in
`py_maya_scene.models` (renaming, remapping, dependencies) work on records only.
Setters write through to the storage; untouched records are never re-encoded.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from itertools import filterfalse
from typing import (
    Any,
    Callable,
    Collection,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
    Union,
)

from ..binary import geometry as geo
from ..binary.scene_chunks import (
    AddedAttribute,
    Attr,
    DataValue,
    ReferenceEdit,
    ReferenceEdits,
)
from ..dag_paths import path_parts
from ..data.node_types import DEFAULT_NODES
from ..metadata import path_crc
from ..units import Units

AttributeValue = Union[str, List[str], ReferenceEdits]
Numbers = Optional[Tuple[List[float], List[Optional[str]]]]


class RecordFlags(NamedTuple):
    """Flags a record states for its plug, None for those it leaves unsaid."""

    locked: bool | None
    keyable: bool | None
    channel_box: bool | None


MAYA_FILE_TYPES = {".ma": "mayaAscii", ".mb": "mayaBinary"}
_DATA_TYPE = re.compile(r'-(?:dataType|dt) "([^"]*)"')


def remove_items(items: list[Any], gone: Collection[Any]) -> None:
    """Remove objects from a list in place, a few one by one, many in one
    pass. Records, chunks and nodes compare by identity."""
    if len(gone) > 16:
        leaving = set(gone)
        items[:] = filterfalse(leaving.__contains__, items)
        return
    for item in gone:
        # Added and moved items sit at the end of the list
        for position in range(len(items) - 1, max(len(items) - 64, 0) - 1, -1):
            if items[position] is item:
                del items[position]
                break
        else:
            items.remove(item)


def file_type_for(path: str, current: str) -> str:
    """The file type a reference to `path` needs: Maya's own types follow the
    extension; another translator's type is kept."""
    if current not in MAYA_FILE_TYPES.values():
        return current
    extension = path[path.rfind(".") :].lower() if "." in path else ""
    return MAYA_FILE_TYPES.get(extension, current)


def data_type_names(requires: str) -> list[str]:
    """The plugin data types a `requires` text names with `-dataType`."""
    return _DATA_TYPE.findall(requires)


class Plugin(NamedTuple):
    """A required plugin (`requires`) and the node types the file uses from it.
    `requires` holds the MEL flags between `requires` and the plugin name as
    the file stores them, each after a space (` -nodeType "aiOptions"`)."""

    name: str
    version: str
    node_types: list[str]
    requires: str


# What a shape stores of its own geometry
Geometry = Union[geo.Mesh, geo.NurbsCurve, geo.NurbsSurface, geo.Lattice]


class AttributeRecord(ABC):
    """A stored attribute value."""

    def sparse(self) -> list[list[tuple[int, float]]]:
        """The sparse lists of a record over a range of elements whose child
        multi has no index, `wl[0:99].w`: for each element, index and number
        of the child elements it holds, in the file's units."""
        raise NotImplementedError(f"{self.name} holds no sparse lists")

    def size(self) -> int | None:
        """The size of a multi a record gives alone (`setAttr -s 3 ".tg"`),
        None for a record of values."""
        return None

    @property
    @abstractmethod
    def name(self) -> str:
        """Name as stored: short name with indices and parents (`uvst[0].uvsn`)."""

    @property
    @abstractmethod
    def type(self) -> str:
        """`STR`, `STR#`, `REFE` for the decoded types, else a format-specific name."""

    @abstractmethod
    def get_value(self) -> AttributeValue:
        """The value; raises `NotImplementedError` for types not decoded yet."""

    @abstractmethod
    def set_value(self, value: AttributeValue) -> None: ...

    @abstractmethod
    def get_number(self) -> float:
        """The value of an attribute the caller knows holds one double,
        boolean, integer or enum (`.mb` stores times as integer ticks under
        the same tag); `NotImplementedError` for any other storage."""

    @property
    @abstractmethod
    def flags(self) -> RecordFlags: ...

    @abstractmethod
    def set_flags(self, flags: RecordFlags) -> None:
        """State the flags of `flags` that are not None, keep the others."""

    @abstractmethod
    def numbers(self, kinds: Sequence[str | None]) -> Numbers:
        """The numbers the record holds in the file's units and the kind of
        each, or None when it holds no numbers. `kinds` gives the kind of each
        number of an element, in turn."""

    @abstractmethod
    def set_number(self, position: int, kind: str | None, value: float) -> None:
        """Store number `position` of `numbers()`, in the file's units."""

    @abstractmethod
    def data(self) -> DataValue | None:
        """A matrix or array value (`xform` matrices as `Xform`), else None."""

    @abstractmethod
    def components(self) -> list[str] | None:
        """The components of a component list as `.ma` writes them
        (`f[0:2]`), None for another value."""

    @abstractmethod
    def mentions(self, text: str) -> bool:
        """Quick test: could the stored value contain `text`."""


class NodeRecord(ABC):
    """A node the file creates, or a default node whose attributes it edits."""

    @property
    @abstractmethod
    def is_default(self) -> bool: ...

    @property
    @abstractmethod
    def shared(self) -> bool:
        """Whether Maya has the node in every scene and the file creates it
        all the same (`createNode -shared`), as the startup cameras."""

    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    def set_name(self, value: str) -> None: ...

    @property
    @abstractmethod
    def parent_name(self) -> str | None: ...

    @abstractmethod
    def set_parent_name(self, value: str | None) -> None: ...

    @property
    @abstractmethod
    def type_name(self) -> str: ...

    @property
    @abstractmethod
    def type_id(self) -> int | None: ...

    @property
    @abstractmethod
    def uuid(self) -> str | None: ...

    @property
    @abstractmethod
    def is_dag(self) -> bool: ...

    @property
    @abstractmethod
    def is_transform(self) -> bool: ...

    @property
    @abstractmethod
    def locked(self) -> bool:
        """Whether the node is locked (`lockNode`)."""

    @abstractmethod
    def set_locked(self, value: bool) -> None: ...

    @abstractmethod
    def attributes(self) -> list[AttributeRecord]: ...

    @abstractmethod
    def string_attributes(self) -> list[AttributeRecord]:
        """The `STR`/`STR#` attributes only, found without decoding the others."""

    @abstractmethod
    def added_attributes(self) -> list[AddedAttribute]:
        """The attributes the file adds to the node with `addAttr`, in file order."""

    @abstractmethod
    def add_attribute(self, attr: Attr) -> None:
        """Add an attribute to the node, after the others it was added."""

    @abstractmethod
    def remove_attributes(self, long_names: Collection[str]) -> None:
        """Remove the `addAttr` records of attributes the file added."""

    @abstractmethod
    def set_mesh(
        self, mesh: geo.Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        """Store a mesh whose UV and colour sets changed, once the attributes
        of the sets hold their new names: the whole `MESH` chunk of a `.mb`,
        the faces of a `.ma`, each set by its `uvst` or `clst` index."""

    @abstractmethod
    def copy_record(self, record: AttributeRecord, name: str) -> None:
        """Add a copy of one of the node's records for attribute `name`."""

    @abstractmethod
    def add_typed(self, name: str, value_type: str, value: Any) -> None:
        """Add a record of a typed value: a `matrix` (16 numbers or an
        `xform`, in centimetres and radians in both formats), an
        `Int32Array` or a `componentList`."""

    @abstractmethod
    def rename_records(self, names: Collection[str], new: str) -> None:
        """Give the records of the attribute named one of `names` the name
        `new`, the indices and children after it kept."""

    @abstractmethod
    def aliases(self) -> list[str]:
        """The node's `attributeAliasList`, alias then attribute in turn,
        which files hold apart from values."""

    @abstractmethod
    def set_aliases(self, pairs: list[str]) -> None:
        """Store the `attributeAliasList`, alias then attribute in turn."""

    @abstractmethod
    def drop_mesh(self) -> None:
        """Remove the records a mesh's geometry is made of, its points,
        edges, faces, UVs, tweaks and component data, the names of its sets
        kept, as Maya leaves a shape a deformer computes."""

    @abstractmethod
    def add_sparse(self, name: str, elements: list[list[tuple[int, float]]]) -> None:
        """Add a record of sparse lists over a range of elements (`wl[0:99].w`),
        per element the index and number of each element of its child multi."""

    @abstractmethod
    def add_size(self, name: str, count: int) -> None:
        """Add a record of the size of a multi, `setAttr -s`, which Maya needs
        to read the elements of some multis a node keeps."""

    @abstractmethod
    def set_geometry(self, geometry: Geometry) -> None:
        """Store the geometry of a curve, a surface with no trim or a lattice
        shape, `cc`, in place of the one it stores. Points in centimetres."""

    @abstractmethod
    def add_mesh(
        self, mesh: geo.Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        """Store the mesh of a mesh shape that stores none, after its other
        records: a `MESH` chunk in a `.mb`, the geometry statements in a
        `.ma`. The indices are those of its sets in `uvst` and `clst`."""

    @abstractmethod
    def copy_records(self, source: NodeRecord) -> None:
        """Give the node a copy of every attribute record, added attributes
        included, of another node of the same storage."""

    @abstractmethod
    def geometry(self) -> Geometry | None:
        """The geometry the node stores of its own, a mesh, a curve, a
        surface or a lattice, None for none. Points in centimetres."""

    @abstractmethod
    def added_attr(self, long_name: str) -> Attr | None:
        """The `ATTR` of an attribute the file adds to the node, None when
        it adds none of that long name."""

    @abstractmethod
    def replace_attribute(self, attr: Attr, old_long: str | None = None) -> None:
        """Write `attr` in place of the `addAttr` record of the attribute of
        its long name, or of `old_long`, the file added."""

    @abstractmethod
    def remove_records(self, records: Collection[AttributeRecord]) -> None: ...

    @abstractmethod
    def add_record(
        self,
        name: str,
        kind: str,
        kinds: Sequence[str | None],
        value: Sequence[float] | str | None,
        flags: RecordFlags,
        defaults: RecordFlags,
    ) -> AttributeRecord:
        """Add a record for attribute `name` after the node's others.

        `value` is numbers in the file's units (`kinds` gives the kind of each
        number of an element), a string, or None for flags alone. `kind` is
        the attribute's kind of value. `flags` is the plug's whole flag state,
        `defaults` the attribute's.
        """


class UnstoredNodeRecord(NodeRecord):
    """A default node every Maya scene has, which the file does not name.
    `store` gives the node a record in the file, which takes the place of
    this one, when an edit has something to keep."""

    def __init__(self, name: str, store: Callable[[str], NodeRecord]) -> None:
        self._name = name
        self._store = store

    @property
    def is_default(self) -> bool:
        return True

    @property
    def shared(self) -> bool:
        return False

    @property
    def name(self) -> str:
        return self._name

    def set_name(self, value: str) -> None:
        raise ValueError(f"cannot rename the default node {self._name}")

    @property
    def parent_name(self) -> str | None:
        return None

    def set_parent_name(self, value: str | None) -> None:
        raise ValueError(f"the default node {self._name} has no parent")

    @property
    def type_name(self) -> str:
        return DEFAULT_NODES.get(self._name, "")

    @property
    def type_id(self) -> int | None:
        return None

    @property
    def uuid(self) -> str | None:
        return None

    @property
    def is_dag(self) -> bool:
        return False

    @property
    def is_transform(self) -> bool:
        return False

    @property
    def locked(self) -> bool:
        return False

    def set_locked(self, value: bool) -> None:
        raise NotImplementedError("Maya does not store the lock of a default node")

    def attributes(self) -> list[AttributeRecord]:
        return []

    def string_attributes(self) -> list[AttributeRecord]:
        return []

    def added_attributes(self) -> list[AddedAttribute]:
        return []

    def add_attribute(self, attr: Attr) -> None:
        self._store(self._name).add_attribute(attr)

    def remove_attributes(self, long_names: Collection[str]) -> None:
        raise NotImplementedError(f"the file does not name {self.name}")

    def added_attr(self, long_name: str) -> Attr | None:
        return None

    def geometry(self) -> Geometry | None:
        return None

    def copy_records(self, source: NodeRecord) -> None:
        raise NotImplementedError(f"the file does not name {self._name}")

    def set_geometry(self, geometry: Geometry) -> None:
        raise NotImplementedError(f"the file does not name {self._name}")

    def add_size(self, name: str, count: int) -> None:
        self._store(self._name).add_size(name, count)

    def add_sparse(self, name: str, elements: list[list[tuple[int, float]]]) -> None:
        self._store(self._name).add_sparse(name, elements)

    def add_typed(self, name: str, value_type: str, value: Any) -> None:
        self._store(self._name).add_typed(name, value_type, value)

    def drop_mesh(self) -> None:
        raise NotImplementedError(f"the file does not name {self._name}")

    def aliases(self) -> list[str]:
        return []

    def rename_records(self, names: Collection[str], new: str) -> None:
        raise NotImplementedError(f"the file does not name {self._name}")

    def set_aliases(self, pairs: list[str]) -> None:
        self._store(self._name).set_aliases(pairs)

    def set_mesh(
        self, mesh: geo.Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        raise NotImplementedError(f"the file does not name {self._name}")

    def add_mesh(
        self, mesh: geo.Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        raise NotImplementedError(f"the file does not name {self._name}")

    def copy_record(self, record: AttributeRecord, name: str) -> None:
        raise NotImplementedError(f"the file does not name {self._name}")

    def replace_attribute(self, attr: Attr, old_long: str | None = None) -> None:
        raise NotImplementedError(f"the file does not name {self.name}")

    def remove_records(self, records: Collection[AttributeRecord]) -> None:
        assert not records  # it has none

    def add_record(
        self,
        name: str,
        kind: str,
        kinds: Sequence[str | None],
        value: Sequence[float] | str | None,
        flags: RecordFlags,
        defaults: RecordFlags,
    ) -> AttributeRecord:
        record = self._store(self._name)
        return record.add_record(name, kind, kinds, value, flags, defaults)


class ReferenceRecord(ABC):
    """A reference at any depth."""

    @property
    @abstractmethod
    def path(self) -> str: ...

    @abstractmethod
    def set_path(self, value: str) -> None:
        """Store a new path everywhere the format keeps it for this reference,
        and switch the file type between `mayaBinary` and `mayaAscii` when the
        extension says so."""

    @property
    @abstractmethod
    def file_type(self) -> str:
        """`mayaBinary`, `mayaAscii`, or another translator's name."""

    @property
    @abstractmethod
    def namespace(self) -> str: ...

    @property
    @abstractmethod
    def prefixed(self) -> bool:
        """Whether `namespace` is the renaming prefix of a reference made
        with no namespace."""

    @property
    @abstractmethod
    def node(self) -> str: ...

    @property
    @abstractmethod
    def depth(self) -> int: ...

    @property
    @abstractmethod
    def deferred(self) -> bool: ...


class ConnectionRecord(ABC):
    """A `connectAttr`."""

    @property
    @abstractmethod
    def source(self) -> str: ...

    @property
    @abstractmethod
    def destination(self) -> str: ...

    @property
    @abstractmethod
    def next_available(self) -> bool: ...

    @abstractmethod
    def set_plugs(self, source: str, destination: str) -> None: ...

    @abstractmethod
    def mentions(self, text: str) -> bool: ...


class InstanceRecord(ABC):
    """`parent -add`: an extra parent for an existing DAG node (instancing)."""

    @property
    @abstractmethod
    def child(self) -> str:
        """The instanced node, as stored (a DAG path)."""

    @property
    @abstractmethod
    def parent(self) -> str:
        """The extra parent, as stored."""

    @abstractmethod
    def set_names(self, child: str, parent: str) -> None: ...

    @abstractmethod
    def mentions(self, text: str) -> bool: ...


class RelationshipRecord(ABC):
    """A `relationship` (light linking and the like)."""

    @property
    @abstractmethod
    def kind(self) -> str: ...

    @property
    @abstractmethod
    def node(self) -> str: ...

    @property
    @abstractmethod
    def plugs(self) -> list[str]: ...

    @abstractmethod
    def set_names(self, node: str, plugs: list[str]) -> None: ...

    @abstractmethod
    def mentions(self, text: str) -> bool: ...


# What each reference edit string holds, by edit kind: a node name ("n"), a
# plug ("p"), MEL values ("v"), or an attribute name or flags ("-", kept).
# Kind 5 depends on its side: both ends referenced (0), or one (3, 4)
_EDIT_ROLES = {0: "nn-", 1: "n---", 2: "n-v", 3: "pp-", 4: "n--", 8: "n-", 9: "n-"}
_CONNECT_ROLES_BOTH, _CONNECT_ROLES_ONE = "npppp-", "npp-"


class Replacer:
    """What `Scene.replace_strings` does to a string, by what it holds.
    `changed` counts the strings `replace` changed."""

    def __init__(
        self, replace: Callable[[str], str], nodes: Sequence[NodeRecord]
    ) -> None:
        self._replace = replace
        self._defaults = set(DEFAULT_NODES)
        for node in nodes:
            if node.is_default:
                self._defaults.add(node.name)
        self.changed = 0

    def text(self, text: str) -> str:
        new = self._replace(text)
        if new != text:
            self.changed += 1
        return new

    def node(self, name: str) -> str:
        # Name by name along a DAG path, keeping Maya's default nodes
        # (`:time1`, `|persp|perspShape`) wherever they are named
        parts = path_parts(name)
        for index in range(0, len(parts), 2):
            part = parts[index]
            if part and part.lstrip(":") not in self._defaults:
                parts[index] = self.text(part)
        return "".join(parts)

    def plug(self, plug: str) -> str:
        # Node names hold no ".": the rest is the attribute, kept
        node, dot, attribute = plug.partition(".")
        return self.node(node) + dot + attribute

    def _edit(self, edit: ReferenceEdit) -> ReferenceEdit:
        if edit.kind == 5:
            roles = _CONNECT_ROLES_BOTH if edit.side == 0 else _CONNECT_ROLES_ONE
        else:
            roles = _EDIT_ROLES[edit.kind]
        strings = []
        for role, string in zip(roles, edit.strings):
            if role == "n":
                string = self.node(string)
            elif role == "p":
                string = self.plug(string)
            elif role == "v":
                string = self.text(string)
            strings.append(string)
        return edit._replace(strings=strings)

    def edits(self, edits: ReferenceEdits) -> ReferenceEdits:
        owner = self.node(edits.owner)
        sections = []
        for section in edits.sections:
            groups = []
            for node, group in section:
                groups.append((self.node(node), [self._edit(e) for e in group]))
            sections.append(groups)
        return ReferenceEdits(owner, sections)


class SceneStorage(ABC):
    """A whole file."""

    codepage: str
    """Python encoding of the system code page the file was saved under."""

    internal_units: bool
    """True when values are stored in centimetres, radians and ticks (`.mb`),
    False when in the scene's units (`.ma`)."""

    @property
    @abstractmethod
    def version(self) -> str: ...

    @property
    @abstractmethod
    def units(self) -> Units:
        """Linear, angle and time units, Maya's defaults when the file names none."""

    @property
    @abstractmethod
    def file_info(self) -> dict[str, str]: ...

    @abstractmethod
    def set_file_info(self, key: str, value: str) -> None:
        """Store `value` for `key`, after the other entries when it is new."""

    @abstractmethod
    def remove_file_info(self, key: str) -> None: ...

    @property
    @abstractmethod
    def plugins(self) -> list[Plugin]: ...

    @abstractmethod
    def nodes(self) -> list[NodeRecord]: ...

    @abstractmethod
    def add_node(
        self,
        node_type: str,
        name: str,
        parent: str | None,
        uuid: str,
        transform: bool,
        shared: bool,
    ) -> NodeRecord:
        """Add a node after the last node the file creates, a DAG node when
        `parent` is a name or `transform` says so."""

    @abstractmethod
    def add_default(self, name: str) -> NodeRecord:
        """Name a default node of Maya, after the last one the file names."""

    @abstractmethod
    def remove_nodes(self, records: Collection[NodeRecord]) -> None: ...

    @abstractmethod
    def move_last(self, records: Sequence[NodeRecord]) -> None:
        """Put nodes after the last node the file creates, in the order given."""

    @abstractmethod
    def references(self) -> list[ReferenceRecord]:
        """References at every depth, in file order."""

    @abstractmethod
    def connections(self) -> list[ConnectionRecord]: ...

    @abstractmethod
    def add_connection(
        self, source: str, destination: str, next_available: bool
    ) -> ConnectionRecord:
        """Add a connection after the others, between plugs named as files
        name them."""

    @abstractmethod
    def remove_connections(self, records: Collection[ConnectionRecord]) -> None: ...

    @abstractmethod
    def relationships(self) -> list[RelationshipRecord]: ...

    @abstractmethod
    def add_relationship(
        self, kind: str, node: str, plugs: Sequence[str]
    ) -> RelationshipRecord:
        """Add a `relationship` after the last one."""

    @abstractmethod
    def remove_relationship(self, record: RelationshipRecord) -> None: ...

    @abstractmethod
    def instances(self) -> list[InstanceRecord]: ...

    @abstractmethod
    def instance_anchors(self) -> list[NodeRecord | None]:
        """For each record of `instances()`, the node the file creates right
        before it, None for one before every node."""

    @abstractmethod
    def add_instance(self, child: str, parent: str, after: NodeRecord) -> None:
        """Add a `parent -add` record right after the node `after` and the
        instance records already after it."""

    @abstractmethod
    def move_instances_last(self, records: Sequence[InstanceRecord]) -> None:
        """Put instance records after the last node the file creates, in
        the order given."""

    @abstractmethod
    def metadata(self) -> str | None:
        """Metadata text in Maya's raw format (externalContentTable), if any."""

    @abstractmethod
    def set_metadata(self, text: str) -> None: ...

    def check_text(self, text: str, path: bool) -> None:
        """Refuse a string the file cannot store. `path` for file paths, which
        the externalContentTable keeps a CRC of in the code page."""
        if "\x00" in text:
            raise ValueError(f"{text!r} holds a NUL character")
        if path:
            path_crc(text, self.codepage)

    @abstractmethod
    def replace_strings(self, replace: Callable[[str], str]) -> int:
        """Put names, paths and string values through `replace` (see
        `Scene.replace_strings`), the metadata excepted; return how many changed."""

    @abstractmethod
    def to_bytes(self) -> bytes: ...
