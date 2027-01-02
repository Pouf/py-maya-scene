"""Scene records over a Maya Binary (`.mb`) chunk tree."""

from __future__ import annotations

import io
from typing import Any, Collection, Dict, List, Sequence, Tuple, Union, cast

from ..attribute_paths import (
    index_text,
    renamed_path,
    root_name,
    split_range,
)
from ..binary import AnyChunk, Chunk, GroupChunk, read_mb, walk, write_mb
from ..binary import geometry as geo
from ..binary.scene_chunks import (
    ARRAY_SIZES,
    CHANNEL_BOX_BIT,
    COMPOUND_TAGS,
    CREA_DAG,
    CREA_LOCKED,
    CREA_NO_PARENT,
    CREA_SHARED,
    CREA_TRANSFORM,
    DATA_TAGS,
    KEYABLE_BIT,
    LOCKED_BIT,
    NAMESPACE,
    SIZE_FLAG,
    AddedAttribute,
    Attr,
    Crea,
    DataValue,
    ReferenceChunk,
    ReferenceEdits,
    decode_added_attribute,
    decode_attr,
    decode_components,
    decode_connection,
    decode_crea,
    decode_data,
    decode_double,
    decode_file_info,
    decode_includes,
    decode_instance,
    decode_metadata,
    decode_numbers,
    decode_plugin,
    decode_reference_chunk,
    decode_reference_edits,
    decode_relationship,
    decode_sparse,
    decode_string,
    decode_string_array,
    decode_text,
    encode_attr,
    encode_components,
    encode_connection,
    encode_crea,
    encode_data,
    encode_file_info,
    encode_includes,
    encode_instance,
    encode_metadata,
    encode_number,
    encode_numbers,
    encode_plugin,
    encode_reference_chunk,
    encode_reference_edits,
    encode_relationship,
    encode_sparse,
    encode_string,
    encode_string_array,
    encode_text,
    encode_u32,
    flag_byte,
    format_uuid,
    is_data_tag,
    is_size_record,
    join_attribute,
    number_offset,
    parse_uuid,
    split_attribute,
    trailer_offset,
    type_id_of,
)
from ..data.node_types import DEFAULT_NODES, TYPE_NAMES
from ..metadata import CODEPAGE
from ..resolvers.attribute_specs import NUMBER_KINDS
from ..resolvers.schema import TYPE_IDS
from ..units import Units
from .base import (
    AttributeRecord,
    AttributeValue,
    ConnectionRecord,
    Geometry,
    InstanceRecord,
    NodeRecord,
    Numbers,
    Plugin,
    RecordFlags,
    ReferenceRecord,
    RelationshipRecord,
    Replacer,
    SceneStorage,
    data_type_names,
    file_type_for,
    merged_requires,
    remove_items,
)

# Root groups that are not nodes; PING holds the extra parents of instancing
_NOT_NODES = (b"HEAD", b"FRDI", b"FREF", b"PING")
# Chunks in a node group that are not attribute values: addAttr and aliasAttr
_NOT_VALUES = (b"ATTR", b"ATAL")

# By the id of a chunk, its data or the chunks it holds
_Held = Union[bytes, List[AnyChunk]]
_Mark = Dict[int, _Held]
# What they were, then what they became, None for a chunk that left the file
_Changes = Dict[int, Tuple[_Held, Union[_Held, None]]]
_STRING_TAGS = (b"STR ", b"STR#")
_REPLACED_TAGS = _STRING_TAGS + (b"REFE",)


class MbAttribute(AttributeRecord):
    def __init__(self, chunk: Chunk) -> None:
        self._chunk = chunk

    @property
    def name(self) -> str:
        return split_attribute(self._chunk.data)[0]

    @property
    def type(self) -> str:
        text = self._chunk.tag.decode("latin-1")
        if text.isascii() and text.isprintable():
            return text.rstrip()
        # Plugin data values are tagged with their data type id
        return f"0x{int.from_bytes(self._chunk.tag, 'big'):08X}"

    def size(self) -> int | None:
        _, byte, raw = split_attribute(self._chunk.data)
        if not is_size_record(self._chunk.tag, byte, raw):
            return None
        return int.from_bytes(raw, "big")

    def sparse(self) -> list[list[tuple[int, float]]]:
        if self._chunk.tag != b"DBLE":
            raise NotImplementedError(f"{self.name} holds no sparse lists")
        return decode_sparse(split_attribute(self._chunk.data)[2])

    def get_value(self) -> AttributeValue:
        _, _, raw = split_attribute(self._chunk.data)
        if self._chunk.tag == b"STR ":
            return decode_string(raw)
        if self._chunk.tag == b"STR#":
            return decode_string_array(raw)
        if self._chunk.tag == b"REFE":
            return decode_reference_edits(raw)
        raise NotImplementedError(f"{self.type} values are not decoded yet")

    def set_value(self, value: AttributeValue) -> None:
        name, flags, _ = split_attribute(self._chunk.data)
        if self._chunk.tag == b"STR " and isinstance(value, str):
            raw = encode_string(value)
        elif self._chunk.tag == b"STR#" and isinstance(value, list):
            raw = encode_string_array(value)
        elif self._chunk.tag == b"REFE" and isinstance(value, ReferenceEdits):
            raw = encode_reference_edits(value)
        else:
            raise TypeError(
                f"cannot store {type(value).__name__} in a {self.type} value"
            )
        self._chunk.data = join_attribute(name, flags, raw)

    def get_number(self) -> float:
        _, _, raw = split_attribute(self._chunk.data)
        if self._chunk.tag != b"DBLE" or len(raw) != 8:
            raise NotImplementedError(f"{self.type} values are not decoded yet")
        return decode_double(raw)

    @property
    def flags(self) -> RecordFlags:
        _, flags, _ = split_attribute(self._chunk.data)
        keyable: bool | None = bool(flags & KEYABLE_BIT)
        channel_box: bool | None = bool(flags & CHANNEL_BOX_BIT)
        if is_data_tag(self._chunk.tag):
            # A data record can leave the keyable bit of a keyable attribute
            # clear, as Maya 2022 does on aiImage `cs`, so only a set bit counts
            keyable = keyable or None
            channel_box = channel_box or None
        return RecordFlags(bool(flags & LOCKED_BIT), keyable, channel_box)

    def set_flags(self, flags: RecordFlags) -> None:
        name, byte, raw = split_attribute(self._chunk.data)
        # Maya keeps the lock off size records, in a flags record of its own
        size_only = is_size_record(self._chunk.tag, byte, raw)
        for bit, state in (
            (LOCKED_BIT, None if size_only else flags.locked),
            (KEYABLE_BIT, flags.keyable),
            (CHANNEL_BOX_BIT, flags.channel_box),
        ):
            if state is not None:
                byte = byte | bit if state else byte & ~bit
        self._chunk.data = join_attribute(name, byte, raw)

    def numbers(self, kinds: Sequence[str | None]) -> Numbers:
        _, flags, raw = split_attribute(self._chunk.data)
        return decode_numbers(self._chunk.tag, flags, raw, kinds)

    def set_number(self, position: int, kind: str | None, value: float) -> None:
        name, flags, raw = split_attribute(self._chunk.data)
        at = number_offset(self._chunk.tag, flags, position)
        encoded = encode_number(self._chunk.tag, kind, value)
        raw = raw[:at] + encoded + raw[at + len(encoded) :]
        self._chunk.data = join_attribute(name, flags, raw)

    def data(self) -> DataValue | None:
        _, _, raw = split_attribute(self._chunk.data)
        return decode_data(self._chunk.tag, raw)

    def components(self) -> list[str] | None:
        if self._chunk.tag != b"CMP#":
            return None
        _, _, raw = split_attribute(self._chunk.data)
        return decode_components(raw)

    def mentions(self, text: str) -> bool:
        return encode_text(text) in self._chunk.data


# What a shape stores of its own geometry, by chunk tag
def _geometry_data(name: str, tag: bytes) -> bool:
    """Whether a record of a shape holds its geometry rather than names."""
    if tag in _GEOMETRY:
        return name in ("o", "ci", "cc")
    return root_name(name) in ("pt", "cp") or ".uvsp" in name or ".clsp" in name


_GEOMETRY = {
    b"MESH": geo.decode_mesh,
    b"NRBC": geo.decode_nurbs_curve,
    b"NRBS": geo.decode_nurbs_surface,
    b"LATT": geo.decode_lattice,
}


class MbNode(NodeRecord):
    internal_units = True

    def __init__(self, group: GroupChunk, storage: MbScene) -> None:
        self._group = group
        self._storage = storage
        # Decoded CREA, kept because names are read millions of times on big files
        self._crea_cache: Crea | None = None

    def _first(self) -> Chunk:
        chunk = self._group.chunks[0]
        assert isinstance(chunk, Chunk)  # a node group starts with CREA or SLCT
        return chunk

    def _crea(self) -> Crea:
        if self._crea_cache is None:
            self._crea_cache = decode_crea(self._first().data)
        return self._crea_cache

    def _store_crea(self, crea: Crea) -> None:
        self._first().data = encode_crea(crea)
        self._crea_cache = crea

    @property
    def is_default(self) -> bool:
        return self._group.form_type == b"SLCT"

    @property
    def shared(self) -> bool:
        return not self.is_default and bool(self._crea().flags & CREA_SHARED)

    @property
    def name(self) -> str:
        if self.is_default:
            # Stored with the root namespace prefix (`:time1`)
            return decode_text(self._first().data)[1:]
        return self._crea().name

    def set_name(self, value: str) -> None:
        self._store_crea(self._crea()._replace(name=value))

    @property
    def parent_name(self) -> str | None:
        return None if self.is_default else self._crea().parent

    def set_parent_name(self, value: str | None) -> None:
        crea = self._crea()
        flags = crea.flags & ~CREA_NO_PARENT
        if value is None:
            flags |= CREA_NO_PARENT
        self._store_crea(crea._replace(parent=value, flags=flags))

    @property
    def type_id(self) -> int | None:
        return None if self.is_default else type_id_of(self._group.form_type)

    @property
    def type_name(self) -> str:
        type_id = self.type_id
        if type_id is None:
            return DEFAULT_NODES.get(self.name, "")
        name = self._storage._plugin_types.get(type_id) or TYPE_NAMES.get(type_id)
        return name if name is not None else f"0x{type_id:08X}"

    @property
    def uuid(self) -> str | None:
        return None if self.is_default else format_uuid(self._crea().uuid)

    @property
    def is_dag(self) -> bool:
        return not self.is_default and bool(self._crea().flags & CREA_DAG)

    @property
    def is_transform(self) -> bool:
        return not self.is_default and bool(self._crea().flags & CREA_TRANSFORM)

    @property
    def locked(self) -> bool:
        return not self.is_default and bool(self._crea().flags & CREA_LOCKED)

    def set_locked(self, value: bool) -> None:
        if self.is_default:
            raise NotImplementedError("Maya does not store the lock of a default node")
        crea = self._crea()
        flags = crea.flags | CREA_LOCKED if value else crea.flags & ~CREA_LOCKED
        self._store_crea(crea._replace(flags=flags))

    def attributes(self) -> list[AttributeRecord]:
        return [
            MbAttribute(chunk)
            for chunk in self._group.chunks[1:]
            if isinstance(chunk, Chunk) and chunk.tag not in _NOT_VALUES
        ]

    def string_attributes(self) -> list[AttributeRecord]:
        # Tag test first: decoding every attribute name is the cost on big files
        return [
            MbAttribute(chunk)
            for chunk in self._group.chunks[1:]
            if isinstance(chunk, Chunk) and chunk.tag in _STRING_TAGS
        ]

    def edit_attributes(self) -> list[AttributeRecord]:
        return [
            MbAttribute(chunk)
            for chunk in self._group.chunks[1:]
            if isinstance(chunk, Chunk) and chunk.tag == b"REFE"
        ]

    def added_attributes(self) -> list[AddedAttribute]:
        return [
            decode_added_attribute(chunk.data)
            for chunk in self._group.chunks[1:]
            if isinstance(chunk, Chunk) and chunk.tag == b"ATTR"
        ]

    def add_attribute(self, attr: Attr) -> None:
        chunks = self._group.chunks
        # After the node's other `ATTR` chunks, which come before its values
        position = 1
        for index, chunk in enumerate(chunks):
            if isinstance(chunk, Chunk) and chunk.tag == b"ATTR":
                position = index + 1
        chunks.insert(position, Chunk(b"ATTR", encode_attr(attr)))

    def _attr_chunk(self, long_name: str) -> Chunk | None:
        """The `ATTR` chunk of an attribute the file adds."""
        name = long_name.encode("utf-8")
        for chunk in self._group.chunks:
            if not isinstance(chunk, Chunk) or chunk.tag != b"ATTR":
                continue
            # Only the chunks that hold the name are worth decoding
            if name in chunk.data and decode_attr(chunk.data).long_name == long_name:
                return chunk
        return None

    def add_typed(self, name: str, value_type: str, value: Any) -> AttributeRecord:
        tag = DATA_TAGS.get(value_type, b"")
        if value_type == "matrix" or value_type in ARRAY_SIZES:
            raw = encode_data(tag, value)
        elif value_type == "componentList":
            raw = encode_components(value)
        elif value_type == "stringArray":
            tag = b"STR#"
            raw = encode_string_array(value)
        elif value_type == "dataReferenceEdits":
            tag = b"REFE"
            raw = encode_reference_edits(value)
        else:
            raise NotImplementedError(f"storing {value_type} values")
        byte = flag_byte(False, False, False)
        chunk = Chunk(tag, join_attribute(name, byte, raw))
        self._group.chunks.append(chunk)
        return MbAttribute(chunk)

    def aliases(self) -> list[str]:
        for chunk in self._group.chunks[1:]:
            if isinstance(chunk, Chunk) and chunk.tag == b"ATAL":
                return decode_string_array(split_attribute(chunk.data)[2])
        return []

    def set_aliases(self, pairs: list[str]) -> None:
        chunks = self._group.chunks
        for position, chunk in enumerate(chunks):
            if isinstance(chunk, Chunk) and chunk.tag == b"ATAL":
                if not pairs:
                    del chunks[position]
                    return
                name, flags, _ = split_attribute(chunk.data)
                record = join_attribute(name, flags, encode_string_array(pairs))
                chunks[position] = Chunk(b"ATAL", record, chunk.reserved)
                return
        if not pairs:
            return
        byte = flag_byte(False, False, False)
        chunks.append(
            Chunk(b"ATAL", join_attribute("aal", byte, encode_string_array(pairs)))
        )

    def drop_geometry(self) -> None:
        kept = []
        for chunk in self._group.chunks:
            if isinstance(chunk, Chunk) and chunk.tag not in (b"CREA", b"ATTR"):
                name = split_attribute(chunk.data)[0]
                if _geometry_data(name, chunk.tag):
                    continue
            kept.append(chunk)
        self._group.chunks = kept

    def add_sparse(self, name: str, elements: list[list[tuple[int, float]]]) -> None:
        record = join_attribute(name, 0, encode_sparse(elements))
        self._group.chunks.append(Chunk(b"DBLE", record))

    def add_size(self, name: str, count: int) -> None:
        byte = flag_byte(False, False, False) | SIZE_FLAG
        record = join_attribute(name, byte, count.to_bytes(4, "big"))
        self._group.chunks.append(Chunk(b"FLGS", record))

    def set_geometry(self, geometry: Geometry) -> None:
        if isinstance(geometry, geo.NurbsCurve):
            tag, data = b"NRBC", geo.encode_nurbs_curve(geometry)
        elif isinstance(geometry, geo.NurbsSurface) and geometry.trim == b"N":
            tag, data = b"NRBS", geo.encode_nurbs_surface(geometry)
        elif isinstance(geometry, geo.Lattice):
            tag, data = b"LATT", geo.encode_lattice(geometry)
        else:
            raise NotImplementedError(f"storing {type(geometry).__name__} geometry")
        chunks = self._group.chunks
        for position, chunk in enumerate(chunks):
            if isinstance(chunk, Chunk) and chunk.tag == tag:
                name, flags, _ = split_attribute(chunk.data)
                if name == "cc":
                    record = join_attribute(name, flags, data)
                    chunks[position] = Chunk(tag, record, chunk.reserved)
                    return
        byte = flag_byte(False, False, False)
        chunks.append(Chunk(tag, join_attribute("cc", byte, data)))

    def set_mesh(
        self, mesh: geo.Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        chunks = self._group.chunks
        for position, chunk in enumerate(chunks):
            if isinstance(chunk, Chunk) and chunk.tag == b"MESH":
                name, flags, _ = split_attribute(chunk.data)
                if name in ("o", "ci"):
                    record = join_attribute(name, flags, geo.encode_mesh(mesh))
                    chunks[position] = Chunk(b"MESH", record, chunk.reserved)
                    self._sets_before_geometry(position)
                    for index, uv_set in zip(uv_indices, mesh.uv_sets):
                        self._write_uvs(f"uvst[{index}].uvsp", uv_set[1])
                    return
        raise NotImplementedError("a mesh with no stored geometry")

    def _write_uvs(self, base: str, numbers: list[float]) -> None:
        """Write the UVs of a set the node stores besides its mesh, in one
        record as Maya does."""
        chunks = self._group.chunks
        held = []
        for chunk in chunks:
            if isinstance(chunk, Chunk) and chunk.tag == b"FLT2":
                name, flags, data = split_attribute(chunk.data)
                if split_range(name)[0] == base:
                    held.append((chunk, flags, data))
        written = encode_numbers(b"FLT2", numbers, ("float",))
        if not held or b"".join(data for _, _, data in held) == written:
            return
        first, flags, _ = held[0]
        name = f"{base}{index_text(0, len(numbers) // 2 - 1)}"
        record = join_attribute(name, flags, written)
        chunks[chunks.index(first)] = Chunk(b"FLT2", record, first.reserved)
        for chunk, _, _ in held[1:]:
            chunks.remove(chunk)

    def _sets_before_geometry(self, mesh: int) -> None:
        """Move the colour set records after the mesh's own record to before
        it, as Maya writes them, which a `.ma` made of the file needs."""
        chunks = self._group.chunks
        moving = []
        for chunk in chunks[mesh + 1 :]:
            if isinstance(chunk, Chunk):
                name, _, _ = split_attribute(chunk.data)
                if root_name(name) in ("clst", "ccls"):
                    moving.append(chunk)
        for chunk in moving:
            chunks.remove(chunk)
        chunks[mesh:mesh] = moving

    def add_mesh(
        self, mesh: geo.Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        byte = flag_byte(False, False, False)
        # Maya loses the tweaks a file holds before a mesh named `o`
        name = "ci" if self._has_tweaks() else "o"
        record = join_attribute(name, byte, geo.encode_mesh(mesh))
        self._group.chunks.append(Chunk(b"MESH", record))

    def keep_tweaks(self) -> None:
        for chunk in self._group.chunks[1:]:
            if isinstance(chunk, Chunk) and chunk.tag == b"MESH":
                name, flags, raw = split_attribute(chunk.data)
                if name == "o":
                    chunk.data = join_attribute("ci", flags, raw)

    def _has_tweaks(self) -> bool:
        for chunk in self._group.chunks[1:]:
            if isinstance(chunk, Chunk) and chunk.tag not in _NOT_VALUES:
                if root_name(split_attribute(chunk.data)[0]) == "pt":
                    return True
        return False

    def copy_record(self, record: AttributeRecord, name: str) -> None:
        assert isinstance(record, MbAttribute)  # a record of this storage
        _, flags, raw = split_attribute(record._chunk.data)
        self._group.chunks.append(
            Chunk(record._chunk.tag, join_attribute(name, flags, raw))
        )

    def copy_records(self, source: NodeRecord) -> None:
        assert isinstance(source, MbNode)  # a record of a `.mb` storage
        for chunk in source._group.chunks[1:]:
            if isinstance(chunk, Chunk):
                self._group.chunks.append(Chunk(chunk.tag, chunk.data))

    def geometry(self) -> Geometry | None:
        for chunk in self._group.chunks[1:]:
            if not isinstance(chunk, Chunk) or chunk.tag not in _GEOMETRY:
                continue
            name, _, raw = split_attribute(chunk.data)
            if name in ("o", "ci", "cc"):
                return _GEOMETRY[chunk.tag](raw)
        return None

    def added_attr(self, long_name: str) -> Attr | None:
        chunk = self._attr_chunk(long_name)
        return None if chunk is None else decode_attr(chunk.data)

    def rename_records(self, names: Collection[str], new: str) -> None:
        for chunk in self._group.chunks[1:]:
            if not isinstance(chunk, Chunk) or chunk.tag in _NOT_VALUES:
                continue
            name, flags, raw = split_attribute(chunk.data)
            renamed = renamed_path(name, names, new)
            if renamed != name:
                chunk.data = join_attribute(renamed, flags, raw)

    def replace_attribute(self, attr: Attr, old_long: str | None = None) -> None:
        chunk = self._attr_chunk(old_long or attr.long_name)
        assert chunk is not None  # an attribute the file adds
        chunk.data = encode_attr(attr)

    def remove_attributes(self, long_names: Collection[str]) -> None:
        kept = []
        for chunk in self._group.chunks:
            added = isinstance(chunk, Chunk) and chunk.tag == b"ATTR"
            if not added or decode_attr(chunk.data).long_name not in long_names:
                kept.append(chunk)
        self._group.chunks = kept

    def remove_records(self, records: Collection[AttributeRecord]) -> None:
        gone = set()
        for record in records:
            assert isinstance(record, MbAttribute)  # a record of this storage
            gone.add(id(record._chunk))
        self._group.chunks = [c for c in self._group.chunks if id(c) not in gone]

    def add_record(
        self,
        name: str,
        kind: str,
        kinds: Sequence[str | None],
        value: Sequence[float] | str | None,
        flags: RecordFlags,
        defaults: RecordFlags,
    ) -> AttributeRecord:
        if value is None:
            tag, raw = b"FLGS", b""
        elif isinstance(value, str):
            tag, raw = b"STR ", encode_string(value)
        else:
            # A plug that takes any data holds the number it was given
            if kind in NUMBER_KINDS or (kind == "other" and len(value) == 1):
                found: bytes | None = b"DBLE"
            elif kind == "compound":
                found = b"CMPD"
            else:
                found = COMPOUND_TAGS.get(kind)
            if found is None:
                raise NotImplementedError(f"storing {kind} values")
            tag = found
            raw = encode_numbers(tag, value, kinds)
        byte = flag_byte(flags.locked, flags.keyable, flags.channel_box)
        chunk = Chunk(tag, join_attribute(name, byte, raw))
        self._group.chunks.append(chunk)
        return MbAttribute(chunk)


# What `INCL` holds in a file with no reference
_NO_INCLUDE = ["undef"]


class MbReference(ReferenceRecord):
    """Backed by `FRDI` (every depth); depth 1 also has a `FREF` and an `INCL` entry."""

    def __init__(self, chunk: Chunk, storage: MbScene) -> None:
        self._chunk = chunk
        self._storage = storage

    def value(self) -> ReferenceChunk:
        return decode_reference_chunk(self._chunk.data, True)

    def store(self, value: ReferenceChunk) -> None:
        old = self.value()
        value = value._replace(depth=old.depth)
        if old.depth == 1:
            self._storage._store_top(old, value)
        self._chunk.data = encode_reference_chunk(value, True)

    @property
    def path(self) -> str:
        return self.value().path

    def set_path(self, value: str) -> None:
        old = self.value()
        file_type = file_type_for(value, old.file_type)
        self.store(old._replace(path=value, file_type=file_type))

    @property
    def namespace(self) -> str:
        return self.value().namespace

    @property
    def prefixed(self) -> bool:
        return self.value().flag != NAMESPACE

    @property
    def node(self) -> str:
        return self.value().node

    @property
    def depth(self) -> int:
        return self.value().depth

    @property
    def deferred(self) -> bool:
        return self.value().deferred

    @property
    def file_type(self) -> str:
        return self.value().file_type


class MbConnection(ConnectionRecord):
    def __init__(self, chunk: Chunk) -> None:
        self._chunk = chunk

    @property
    def source(self) -> str:
        return decode_connection(self._chunk.data)[1]

    @property
    def destination(self) -> str:
        return decode_connection(self._chunk.data)[2]

    @property
    def next_available(self) -> bool:
        return bool(self._chunk.data[0] & 1)

    @property
    def locked(self) -> bool:
        return bool(self._chunk.data[0] & 2)

    def set_plugs(self, source: str, destination: str) -> None:
        self._chunk.data = encode_connection(self._chunk.data[0], source, destination)

    def set_next_available(self, value: bool) -> None:
        self._set_flag(1, value)

    def set_locked(self, value: bool) -> None:
        self._set_flag(2, value)

    def _set_flag(self, bit: int, value: bool) -> None:
        flags = self._chunk.data[0] & ~bit | (bit if value else 0)
        self._chunk.data = encode_connection(flags, self.source, self.destination)

    def mentions(self, text: str) -> bool:
        return encode_text(text) in self._chunk.data


# The flag byte Maya writes for `parent -s -nc -r -add`
_ADDED_PARENT = 2


def _is_instance_group(chunk: AnyChunk) -> bool:
    return isinstance(chunk, GroupChunk) and chunk.form_type == b"PING"


class MbInstance(InstanceRecord):
    """`PRNT`, in a root `PING` group."""

    def __init__(self, chunk: Chunk) -> None:
        self._chunk = chunk

    @property
    def child(self) -> str:
        return decode_instance(self._chunk.data)[1]

    @property
    def parent(self) -> str:
        return decode_instance(self._chunk.data)[2]

    def set_names(self, child: str, parent: str) -> None:
        self._chunk.data = encode_instance(self._chunk.data[0], child, parent)

    def mentions(self, text: str) -> bool:
        return encode_text(text) in self._chunk.data


class MbRelationship(RelationshipRecord):
    def __init__(self, chunk: Chunk) -> None:
        self._chunk = chunk

    @property
    def kind(self) -> str:
        return decode_relationship(self._chunk.data)[0]

    @property
    def node(self) -> str:
        return decode_relationship(self._chunk.data)[1]

    @property
    def plugs(self) -> list[str]:
        return decode_relationship(self._chunk.data)[2]

    def set_names(self, node: str, plugs: list[str]) -> None:
        self._chunk.data = encode_relationship(self.kind, node, plugs)

    def mentions(self, text: str) -> bool:
        return encode_text(text) in self._chunk.data


class MbScene(SceneStorage):
    """A `.mb` file: header, references, node groups, connections, trailer."""

    codepage = CODEPAGE
    extension = ".mb"
    internal_units = True

    def __init__(self, data: bytes) -> None:
        self._root = read_mb(data)
        groups = [c for c in self._root.chunks if isinstance(c, GroupChunk)]
        heads = [g for g in groups if g.form_type == b"HEAD"]
        if not heads:
            raise ValueError("no header group")
        node_groups = [
            g for g in groups if g.tag == b"FOR8" and g.form_type not in _NOT_NODES
        ]
        references = [g for g in groups if g.form_type in (b"FREF", b"FRDI")]
        for group in node_groups + references:
            if not group.chunks or not isinstance(group.chunks[0], Chunk):
                raise ValueError(f"group {group.form_type!r} with no first chunk")
        for group in references:
            decode_reference_chunk(_only_chunk(group).data, group.form_type == b"FRDI")
        self._header, self._trailer = heads[0], heads[-1]
        self._plugins: list[Plugin] | None = None
        self._frefs = [_only_chunk(g) for g in groups if g.form_type == b"FREF"]
        self._references: list[ReferenceRecord] = [
            MbReference(_only_chunk(g), self) for g in groups if g.form_type == b"FRDI"
        ]
        self._nodes: list[NodeRecord] = [MbNode(g, self) for g in node_groups]
        self._instances: list[Chunk] = []
        self._instance_anchors: list[NodeRecord | None] = []
        self._scan_instances()
        # The `CONN` groups, which hold the connections and relationships
        self._link_groups: list[GroupChunk] = []
        for group in groups:
            if group.form_type == b"CONS":
                for conn in group.chunks:
                    if isinstance(conn, GroupChunk):
                        self._link_groups.append(conn)
        self._links = [
            chunk
            for conn in self._link_groups
            for chunk in conn.chunks
            if isinstance(chunk, Chunk)
        ]
        self._connection_records: list[ConnectionRecord] | None = None
        self._relationship_records: list[RelationshipRecord] | None = None
        self._plugin_types: dict[int, str] = {}
        for chunk in self._header_chunks(b"PLUG"):
            self._plugin_types.update(decode_plugin(chunk.data).node_types)

    def _header_chunks(self, tag: bytes) -> list[Chunk]:
        return [c for c in self._header.chunks if isinstance(c, Chunk) and c.tag == tag]

    def _trailer_chunk(self, tag: bytes) -> Chunk:
        for chunk in self._trailer.chunks:
            if isinstance(chunk, Chunk) and chunk.tag == tag:
                return chunk
        raise KeyError(f"no {tag!r} in the trailer")

    @property
    def version(self) -> str:
        chunks = self._header_chunks(b"VERS")
        if not chunks:
            raise ValueError("no version in the header")
        return decode_text(chunks[0].data)

    @property
    def units(self) -> Units:
        names = {}
        for tag, field in ((b"LUNI", "linear"), (b"AUNI", "angle"), (b"TUNI", "time")):
            chunks = self._header_chunks(tag)
            if chunks:
                names[field] = decode_text(chunks[0].data)
        return Units(**names)

    @property
    def file_info(self) -> dict[str, str]:
        return dict(decode_file_info(c.data) for c in self._header_chunks(b"FINF"))

    def set_file_info(self, key: str, value: str) -> None:
        self.check_text(key, False)
        self.check_text(value, False)
        chunks = self._header_chunks(b"FINF")
        for chunk in chunks:
            if decode_file_info(chunk.data)[0] == key:
                chunk.data = encode_file_info(key, value)
                return
        if not chunks:
            raise NotImplementedError("a first fileInfo entry")
        position = self._header.chunks.index(chunks[-1]) + 1
        added = Chunk(b"FINF", encode_file_info(key, value))
        self._header.chunks.insert(position, added)

    def remove_file_info(self, key: str) -> None:
        for chunk in self._header_chunks(b"FINF"):
            if decode_file_info(chunk.data)[0] == key:
                self._header.chunks.remove(chunk)

    @property
    def plugins(self) -> list[Plugin]:
        if self._plugins is not None:
            return list(self._plugins)
        plugins = []
        for chunk in self._header_chunks(b"PLUG"):
            plugin = decode_plugin(chunk.data)
            # PLUG lists the plugin's data types too
            data_types = data_type_names(plugin.requires)
            node_types = []
            for name in plugin.node_types.values():
                if name not in data_types:
                    node_types.append(name)
            plugins.append(
                Plugin(plugin.name, plugin.version, node_types, plugin.requires)
            )
        self._plugins = plugins
        return list(plugins)

    def adopt_plugins(self, source: SceneStorage) -> None:
        assert isinstance(source, MbScene)  # a file of this format
        held = {}
        for chunk in self._header_chunks(b"PLUG"):
            held[decode_plugin(chunk.data).name] = chunk
        for chunk in source._header_chunks(b"PLUG"):
            plugin = decode_plugin(chunk.data)
            self._plugin_types.update(plugin.node_types)
            own = held.get(plugin.name)
            if own is None:
                self._header.chunks.append(Chunk(b"PLUG", chunk.data))
                continue
            first = decode_plugin(own.data)
            merged = first._replace(
                requires=merged_requires(first.requires, plugin.requires),
                node_types={**first.node_types, **plugin.node_types},
            )
            if merged != first:
                own.data = encode_plugin(merged)
        self._plugins = None

    def nodes(self) -> list[NodeRecord]:
        return self._nodes

    def _after_nodes(self) -> tuple[int, int]:
        """Where the next node goes, in the root and in the records: after
        the last node the file creates and the parents added after it."""
        chunks = self._root.chunks
        for position in range(len(chunks) - 1, -1, -1):
            chunk = chunks[position]
            if not isinstance(chunk, GroupChunk) or not chunk.chunks:
                continue
            first = chunk.chunks[0]
            if isinstance(first, Chunk) and first.tag == b"CREA":
                break
        else:
            raise NotImplementedError("a first node")
        while position + 1 < len(chunks) and _is_instance_group(chunks[position + 1]):
            position += 1
        for record in range(len(self._nodes) - 1, -1, -1):
            if not self._nodes[record].is_default:
                break
        return position + 1, record + 1

    def _count_nodes(self, change: int) -> None:
        """Keep the trailer's count of the nodes the file creates."""
        chunk = self._trailer_chunk(b"OBJN")
        chunk.data = encode_text(str(int(decode_text(chunk.data)) + change))

    def add_node(
        self,
        node_type: str,
        name: str,
        parent: str | None,
        uuid: str,
        transform: bool,
        shared: bool,
    ) -> NodeRecord:
        self.check_text(name, False)
        type_id = TYPE_IDS.get(node_type)
        if type_id is None:
            raise NotImplementedError(f"node type {node_type}")
        flags = CREA_SHARED if shared else 0
        if parent is None:
            flags |= CREA_NO_PARENT
        if parent is not None or transform:
            flags |= CREA_DAG
        if transform:
            flags |= CREA_TRANSFORM
        crea = Crea(flags, name, parent, parse_uuid(uuid))
        first: list[AnyChunk] = [Chunk(b"CREA", encode_crea(crea))]
        group = GroupChunk(b"FOR8", type_id.to_bytes(4, "big"), first)
        position, at = self._after_nodes()
        self._root.chunks.insert(position, group)
        record = MbNode(group, self)
        self._nodes.insert(at, record)
        self._count_nodes(1)
        return record

    def add_default(self, name: str) -> NodeRecord:
        last = self._nodes[-1] if self._nodes else None
        if not isinstance(last, MbNode) or not last.is_default:
            raise NotImplementedError("a first default node")
        first: list[AnyChunk] = [Chunk(b"SLCT", encode_text(f":{name}"))]
        group = GroupChunk(b"FOR8", b"SLCT", first)
        chunks = self._root.chunks
        chunks.insert(chunks.index(last._group) + 1, group)
        record = MbNode(group, self)
        self._nodes.append(record)
        return record

    def remove_nodes(self, records: Collection[NodeRecord]) -> None:
        groups = []
        for record in records:
            assert isinstance(record, MbNode)  # a record of this storage
            groups.append(record._group)
        remove_items(self._root.chunks, groups)
        remove_items(self._nodes, records)
        self._count_nodes(-len(records))

    def move_last(self, records: Sequence[NodeRecord]) -> None:
        groups: list[AnyChunk] = []
        for record in records:
            assert isinstance(record, MbNode)  # a record of this storage
            groups.append(record._group)
        remove_items(self._root.chunks, groups)
        remove_items(self._nodes, records)
        position, at = self._after_nodes()
        self._root.chunks[position:position] = groups
        self._nodes[at:at] = records

    def references(self) -> list[ReferenceRecord]:
        return self._references

    def _top_position(self, node: str) -> int:
        nodes = [decode_reference_chunk(c.data, False).node for c in self._frefs]
        return nodes.index(node)

    def _store_top(self, old: ReferenceChunk, value: ReferenceChunk) -> None:
        """Write the `FREF` and the `INCL` entry of a reference again."""
        index = self._top_position(old.node)
        fref = self._frefs[index]
        fref.data = encode_reference_chunk(value._replace(deferred=True), False)
        include = self._trailer_chunk(b"INCL")
        paths = decode_includes(include.data)
        # The trailer lists the top-level references in FREF order; leave it
        # alone if a file ever breaks that rule rather than guess.
        if index < len(paths) and paths[index] == old.path != value.path:
            paths[index] = value.path
            include.data = encode_includes(paths)

    def _add_group(self, chunk: Chunk, after: Chunk | None) -> None:
        """Add a reference group after that of another chunk, or after the
        header."""
        chunks = self._root.chunks
        last: AnyChunk = self._header
        for group in chunks:
            if isinstance(group, GroupChunk) and after in group.chunks:
                last = group
        added = GroupChunk(b"FOR8", chunk.tag, [chunk])
        chunks.insert(chunks.index(last) + 1, added)

    def add_reference(
        self, value: ReferenceChunk, after: ReferenceRecord | None
    ) -> ReferenceRecord:
        references = self._references
        position = len(references)
        if after is not None:
            position = references.index(after) + 1
        last = cast(MbReference, references[position - 1])._chunk if position else None
        chunk = Chunk(b"FRDI", encode_reference_chunk(value, True))
        self._add_group(chunk, last)
        record = MbReference(chunk, self)
        references.insert(position, record)
        if value.depth == 1:
            top = value._replace(deferred=True)
            fref = Chunk(b"FREF", encode_reference_chunk(top, False))
            self._add_group(fref, self._frefs[-1] if self._frefs else chunk)
            self._frefs.append(fref)
            include = self._trailer_chunk(b"INCL")
            paths = decode_includes(include.data)
            if paths == _NO_INCLUDE:
                paths = []
            include.data = encode_includes([*paths, value.path])
        return record

    def remove_references(self, records: Collection[ReferenceRecord]) -> None:
        gone = []
        for record in records:
            assert isinstance(record, MbReference)  # a record of this storage
            gone.append(record._chunk)
            if record.depth == 1:
                index = self._top_position(record.node)
                gone.append(self._frefs.pop(index))
                include = self._trailer_chunk(b"INCL")
                paths = decode_includes(include.data)
                if index < len(paths) and paths[index] == record.path:
                    del paths[index]
                include.data = encode_includes(paths or _NO_INCLUDE)
        groups = []
        for group in self._root.chunks:
            if isinstance(group, GroupChunk) and any(c in group.chunks for c in gone):
                groups.append(group)
        remove_items(self._root.chunks, groups)
        remove_items(self._references, records)

    def connections(self) -> list[ConnectionRecord]:
        if self._connection_records is None:
            self._connection_records = [
                MbConnection(c) for c in self._links if c.tag == b"CWFL"
            ]
        return self._connection_records

    def add_connection(
        self, source: str, destination: str, next_available: bool
    ) -> ConnectionRecord:
        self.check_text(source, False)
        self.check_text(destination, False)
        groups = self._link_groups
        if not groups:
            raise NotImplementedError("a first connection")
        data = encode_connection(int(next_available), source, destination)
        chunk = Chunk(b"CWFL", data)
        records = self.connections()
        groups[-1].chunks.append(chunk)
        self._links.append(chunk)
        record = MbConnection(chunk)
        records.append(record)
        return record

    def _unlink(self, chunks: list[Chunk]) -> None:
        """Remove connection or relationship chunks from their groups."""
        if len(self._link_groups) == 1:
            remove_items(self._link_groups[0].chunks, chunks)
        else:
            leaving = set(chunks)
            for group in self._link_groups:
                group.chunks = [c for c in group.chunks if c not in leaving]
        remove_items(self._links, chunks)

    def remove_connections(self, records: Collection[ConnectionRecord]) -> None:
        chunks = []
        for record in records:
            assert isinstance(record, MbConnection)  # a record of this storage
            chunks.append(record._chunk)
        self._unlink(chunks)
        remove_items(self.connections(), records)

    def relationships(self) -> list[RelationshipRecord]:
        if self._relationship_records is None:
            self._relationship_records = [
                MbRelationship(c) for c in self._links if c.tag == b"RELA"
            ]
        return self._relationship_records

    def links(self) -> list[ConnectionRecord | RelationshipRecord]:
        connections = iter(self.connections())
        relationships = iter(self.relationships())
        found: list[ConnectionRecord | RelationshipRecord] = []
        for chunk in self._links:
            if chunk.tag == b"CWFL":
                found.append(next(connections))
            elif chunk.tag == b"RELA":
                found.append(next(relationships))
        return found

    def add_relationship(
        self, kind: str, node: str, plugs: Sequence[str]
    ) -> RelationshipRecord:
        for text in (node, *plugs):
            self.check_text(text, False)
        records = self.relationships()
        if not records:
            raise NotImplementedError("a first relationship")
        last = cast(MbRelationship, records[-1])._chunk
        chunk = Chunk(b"RELA", encode_relationship(kind, node, list(plugs)))
        # Right after the last one, in its group
        for group in self._link_groups:
            if last in group.chunks:
                group.chunks.insert(group.chunks.index(last) + 1, chunk)
                break
        self._links.insert(self._links.index(last) + 1, chunk)
        record = MbRelationship(chunk)
        records.append(record)
        return record

    def remove_relationship(self, record: RelationshipRecord) -> None:
        assert isinstance(record, MbRelationship)  # a record of this storage
        self._unlink([record._chunk])
        remove_items(self.relationships(), [record])

    def _scan_instances(self) -> None:
        """The `PRNT` chunks of the root `PING` groups in file order, with
        the node each comes after."""
        self._instances = []
        self._instance_anchors = []
        by_group = {id(cast(MbNode, record)._group): record for record in self._nodes}
        last: NodeRecord | None = None
        for group in self._root.chunks:
            if id(group) in by_group:
                last = by_group[id(group)]
            elif isinstance(group, GroupChunk) and group.form_type == b"PING":
                for chunk in group.chunks:
                    if isinstance(chunk, Chunk) and chunk.tag == b"PRNT":
                        self._instances.append(chunk)
                        self._instance_anchors.append(last)

    def instances(self) -> list[InstanceRecord]:
        return [MbInstance(chunk) for chunk in self._instances]

    def instance_anchors(self) -> list[NodeRecord | None]:
        return list(self._instance_anchors)

    def add_instance(self, child: str, parent: str, after: NodeRecord) -> None:
        self.check_text(child, False)
        self.check_text(parent, False)
        assert isinstance(after, MbNode)  # a record of this storage
        chunks = self._root.chunks
        position = chunks.index(after._group) + 1
        while position < len(chunks) and _is_instance_group(chunks[position]):
            position += 1
        data = encode_instance(_ADDED_PARENT, child, parent)
        chunks.insert(position, GroupChunk(b"FOR8", b"PING", [Chunk(b"PRNT", data)]))
        self._scan_instances()

    def remove_instances(self, records: Collection[InstanceRecord]) -> None:
        self._drop_instances(records)
        self._scan_instances()

    def _drop_instances(self, records: Collection[InstanceRecord]) -> list[Chunk]:
        """Take instance records out of the file and give their chunks."""
        moving = []
        for record in records:
            assert isinstance(record, MbInstance)  # a record of this storage
            moving.append(record._chunk)
        leaving = {id(chunk) for chunk in moving}
        kept: list[AnyChunk] = []
        for chunk in self._root.chunks:
            if _is_instance_group(chunk):
                assert isinstance(chunk, GroupChunk)
                chunk.chunks = [c for c in chunk.chunks if id(c) not in leaving]
                if not chunk.chunks:
                    continue
            kept.append(chunk)
        self._root.chunks[:] = kept
        return moving

    def move_instances_last(self, records: Sequence[InstanceRecord]) -> None:
        moving = self._drop_instances(records)
        position, _ = self._after_nodes()
        groups: list[AnyChunk] = []
        for chunk in moving:
            groups.append(GroupChunk(b"FOR8", b"PING", [chunk]))
        self._root.chunks[position:position] = groups
        self._scan_instances()

    def metadata(self) -> str | None:
        try:
            return decode_metadata(self._trailer_chunk(b"SMTD").data)
        except KeyError:
            return None

    def set_metadata(self, text: str) -> None:
        self._trailer_chunk(b"SMTD").data = encode_metadata(text)

    def swap_strings(self, replacer: Replacer) -> None:
        swap, swap_node, swap_plug = replacer.text, replacer.node, replacer.plug

        for chunk in self._header_chunks(b"FINF"):
            key, value = decode_file_info(chunk.data)
            chunk.data = encode_file_info(swap(key), swap(value))
        for chunk in self._header_chunks(b"INCL") + [
            c for c in self._trailer.chunks if isinstance(c, Chunk) and c.tag == b"INCL"
        ]:
            chunk.data = encode_includes([swap(p) for p in decode_includes(chunk.data)])
        for group in self._root.chunks:
            if isinstance(group, GroupChunk) and group.form_type in (b"FRDI", b"FREF"):
                chunk = _only_chunk(group)
                with_depth = group.form_type == b"FRDI"
                reference = decode_reference_chunk(chunk.data, with_depth)
                path = swap(reference.path)
                reference = reference._replace(
                    path=path,
                    namespace=swap(reference.namespace),
                    node=swap(reference.node),
                    options=swap(reference.options),
                    file_type=file_type_for(path, reference.file_type),
                )
                chunk.data = encode_reference_chunk(reference, with_depth)
        for node in cast(List[MbNode], self._nodes):
            if not node.is_default:
                crea = node._crea()
                name = swap_node(crea.name)
                parent = None if crea.parent is None else swap_node(crea.parent)
                if (name, parent) != (crea.name, crea.parent):
                    node._store_crea(crea._replace(name=name, parent=parent))
            for child in node._group.chunks[1:]:
                if not isinstance(child, Chunk) or child.tag not in _REPLACED_TAGS:
                    continue
                attribute, flags, raw = split_attribute(child.data)
                if child.tag == b"STR ":
                    new_raw = encode_string(swap(decode_string(raw)))
                elif child.tag == b"STR#":
                    new_raw = encode_string_array(
                        [swap(s) for s in decode_string_array(raw)]
                    )
                else:
                    edits = decode_reference_edits(raw)
                    new_raw = encode_reference_edits(replacer.edits(edits))
                if new_raw != raw:
                    child.data = join_attribute(attribute, flags, new_raw)
        for chunk in self._instances:
            flags, instanced, parent_name = decode_instance(chunk.data)
            chunk.data = encode_instance(
                flags, swap_node(instanced), swap_node(parent_name)
            )
        for chunk in self._links:
            if chunk.tag == b"CWFL":
                flags, source, destination = decode_connection(chunk.data)
                chunk.data = encode_connection(
                    flags, swap_plug(source), swap_plug(destination)
                )
            elif chunk.tag == b"RELA":
                kind, node_name, plugs = decode_relationship(chunk.data)
                chunk.data = encode_relationship(
                    kind, swap_node(node_name), [swap_plug(p) for p in plugs]
                )

    def mark(self) -> _Mark:
        held: _Mark = {id(self._root): list(self._root.chunks)}
        for _, chunk in walk(self._root):
            if isinstance(chunk, GroupChunk):
                held[id(chunk)] = list(chunk.chunks)
            else:
                held[id(chunk)] = chunk.data
        return held

    def changes_since(self, mark: _Mark) -> _Changes:
        found: _Changes = {}
        gone = set(mark)
        chunks = [chunk for _, chunk in walk(self._root)]
        for chunk in [self._root, *chunks]:
            held = mark.get(id(chunk))
            if held is None:
                continue
            gone.remove(id(chunk))
            if isinstance(chunk, Chunk):
                if chunk.data != held:
                    found[id(chunk)] = (held, chunk.data)
            elif chunk.chunks != held:
                found[id(chunk)] = (held, list(chunk.chunks))
        for key in gone:
            found[key] = (mark[key], None)
        return found

    def bytes_without(self, changes: _Changes) -> bytes | None:
        root = _without(self._root, changes)
        if root is None:
            return None
        assert isinstance(root, GroupChunk)  # as the root it is made from
        return _written(root)

    def to_bytes(self) -> bytes:
        return _written(self._root)


def _written(root: GroupChunk) -> bytes:
    """The bytes of a scene, with the size its trailer holds up to date."""
    trailer = root.chunks[-1]
    assert isinstance(trailer, GroupChunk)  # checked when the file was read
    chunks = trailer.chunks
    for index, chunk in enumerate(chunks):
        if isinstance(chunk, Chunk) and chunk.tag == b"BCSZ":
            chunk.data = encode_u32(trailer_offset(chunks[:index]))
            break
    buffer = io.BytesIO()
    write_mb(buffer, root)
    return buffer.getvalue()


def _without(chunk: AnyChunk, changes: _Changes) -> AnyChunk | None:
    """A chunk with what was changed after `changes` and not these, None when
    the same data was changed twice."""
    before, after = changes.get(id(chunk), (None, None))
    if isinstance(chunk, Chunk):
        data = chunk.data
        if before is not None:
            assert isinstance(before, bytes)  # as the chunk it is from
            if after is None or data == after:
                data = before
            elif chunk.tag == b"OBJN":
                # The count of nodes
                assert isinstance(after, bytes)
                added = int(decode_text(data)) - int(decode_text(after))
                data = encode_text(str(int(decode_text(before)) + added))
            else:
                return None
        return Chunk(chunk.tag, data, chunk.reserved)
    chunks = chunk.chunks
    if before is not None:
        assert not isinstance(before, bytes) and not isinstance(after, bytes)
        chunks = before if after is None else _merged(before, after, chunks)
    made = []
    for one in chunks:
        child = _without(one, changes)
        if child is None:
            return None
        made.append(child)
    return GroupChunk(chunk.tag, chunk.form_type, made, chunk.reserved)


def _merged(
    before: list[AnyChunk], after: list[AnyChunk], now: list[AnyChunk]
) -> list[AnyChunk]:
    """The chunks of `before` with those added, removed and moved from
    `after` to `now`. One added goes after all that came before it."""
    places = {id(chunk): place for place, chunk in enumerate(after)}
    stay = set()
    last = -1
    for chunk in now:
        place = places.get(id(chunk), -1)
        if place > last:
            stay.add(id(chunk))
            last = place
    found = [c for c in before if id(c) in stay or id(c) not in places]
    held = {id(chunk): place for place, chunk in enumerate(found)}
    added: dict[int, list[AnyChunk]] = {}
    last = -1
    for chunk in now:
        if id(chunk) in stay:
            last = max(last, held.get(id(chunk), -1))
        else:
            added.setdefault(last, []).append(chunk)
    merged = list(added.get(-1, ()))
    for place, chunk in enumerate(found):
        merged.append(chunk)
        merged += added.get(place, ())
    return merged


def _only_chunk(group: GroupChunk) -> Chunk:
    chunk = group.chunks[0]
    assert isinstance(chunk, Chunk)  # FREF and FRDI groups hold one data chunk
    return chunk
