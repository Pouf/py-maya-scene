"""`.ma` to `.mb`, one chunk per statement, in the statements' order, but
for the geometry statements of a mesh, which make one `MESH` chunk."""

from __future__ import annotations

import io
import re
import uuid
from typing import TYPE_CHECKING, List, cast

from ..ascii.values import (
    ARRAY_SIZES,
    read_array,
    read_component_data,
    read_curve,
    read_edits,
    read_int64s,
    read_lattice,
    read_matrix,
    read_mesh,
    read_poly_faces,
    read_sparse,
    read_strand_data,
    read_strings,
    read_surface,
    read_trim_face,
)
from ..attribute_paths import split_range
from ..binary import AnyChunk, Chunk, GroupChunk, write_mb
from ..binary import geometry as geo
from ..binary import scene_chunks as sc
from ..binary.plugin_data import encode_strand_data
from ..binary.scene_chunks import (
    ALTERED_BIT,
    COMPOUND_TAGS,
    CREA_DAG,
    CREA_LOCKED,
    CREA_LOCKED_UNPUBLISHED,
    CREA_NO_PARENT,
    CREA_SHARED,
    CREA_TRANSFORM,
    FLAG_BYTE,
    LOCKED_BIT,
    encode_text,
    join_attribute,
)
from ..data.node_types import DEFAULT_NODES
from ..mel import bare_word, number
from ..resolvers.attribute_specs import FLOAT_KINDS
from ..resolvers.schema import DATA_TYPE_IDS, TYPE_IDS
from ..storage.base import data_type_names
from ..storage.ma import (
    AddAttr,
    MaInstance,
    MaNode,
    MaReference,
    MaRelationship,
    SetAttr,
    _flag_text,
    _flag_value,
    _is_flag,
)
from ..units import TICKS_PER_SECOND
from .common import (
    DT_TAGS,
    MESH_ATTRIBUTES,
    Specs,
    attr_from_addattr,
    check_count,
    check_numbers,
    element_kinds,
    is_mesh,
    is_sparse,
    node_specs,
    spec_of,
    typed_kinds,
)

if TYPE_CHECKING:
    from ..ascii import Document, Token
    from ..storage.ma import MaScene

# Attributes the `MESH` chunk is built from, these and the sets, current sets and tags
_MESH_READS = MESH_ATTRIBUTES | {"uvst", "clst", "cuvs", "ccls", "gtag"}
# Data types whose empty value Maya leaves out when it saves either format
_EMPTY_DATA = ("TdataCompound", "newParticles")
_LAST_MODIFIED = re.compile(r"//Last modified: ([^\r\n]*)")


def to_mb(ma: MaScene) -> bytes:
    """A `.mb` file holding the scene of `ma`."""
    return _Builder(ma).build()


class _Builder:
    def __init__(self, ma: MaScene) -> None:
        self.ma = ma
        self.document: Document = ma._document
        self.version = ma.version
        self.units = ma.units
        nodes = cast(List[MaNode], ma.nodes())
        self.node_at = {node._index: node for node in nodes}
        # Paths of the top-level references, which the trailer lists
        self.top_paths: list[str] = []

    def text(self, token: Token) -> str:
        return self.document.read(token.text)

    def build(self) -> bytes:
        self.units.check()
        document = self.document
        references: list[GroupChunk] = []
        top_references: list[GroupChunk] = []
        groups: list[GroupChunk] = []
        links: list[Chunk] = []
        trailer: list[Chunk] = []
        created = 0
        index = 0
        # Statements added by edits come with their node
        while index < document.parsed:
            command = document.command(index)
            node = self.node_at.get(index)
            if node is not None:
                groups.append(self.node(node))
                if not node.is_default:
                    created += 1
                index += 1 + len(node._body)
                continue
            tokens = document.tokens(index)
            if command == "file":
                record = MaReference(document, index, self.ma)
                self.reference(tokens, record, references, top_references)
            elif command == "parent":
                instance = self.instance(tokens, MaInstance(document, index))
                groups.append(GroupChunk(b"FOR8", b"PING", [instance]))
            elif command == "connectAttr":
                links.append(self.connection(tokens))
            elif command == "relationship":
                record = MaRelationship(document, index)
                data = sc.encode_relationship(record.kind, record.node, record.plugs)
                links.append(Chunk(b"RELA", data))
            elif command == "dataStructure":
                kind = self.flag(tokens, "-fmt") or "raw"
                structure = self.flag(tokens, "-as") or ""
                trailer.append(
                    Chunk(b"DATS", sc.encode_data_structure(kind, structure))
                )
            elif command == "applyMetadata":
                text = self.flag(tokens, "-v")
                if text is None or not any(_is_flag(t, "-scn") for t in tokens):
                    raise NotImplementedError("applyMetadata other than the scene's")
                trailer.append(Chunk(b"SMTD", sc.encode_metadata(text)))
            elif command not in ("requires", "currentUnit", "fileInfo"):
                raise NotImplementedError(f"{command} statements")
            index += 1
        if links:
            connections: list[AnyChunk] = list(links)
            group = GroupChunk(b"FOR8", b"CONN", connections)
            groups.append(GroupChunk(b"LIS8", b"CONS", [group]))
        paths = self.top_paths
        tail: list[AnyChunk] = [
            Chunk(b"OBJN", encode_text(str(created))),
            Chunk(b"INCL", sc.encode_includes(paths) if paths else b"undef("),
        ]
        tail += trailer
        tail.append(Chunk(b"BCSZ", sc.encode_u32(sc.trailer_offset(tail))))
        children: list[AnyChunk] = [self.header()]
        children += references + top_references + groups
        children.append(GroupChunk(b"FOR8", b"HEAD", tail))
        buffer = io.BytesIO()
        write_mb(buffer, GroupChunk(b"FOR8", b"Maya", children))
        return buffer.getvalue()

    def flag(self, tokens: list[Token], flag: str) -> str | None:
        return _flag_text(self.document, tokens, flag)

    def header(self) -> GroupChunk:
        match = _LAST_MODIFIED.search(self.document.text[:4096])
        units = self.units
        fields = [
            (b"VERS", self.version),
            (b"UVER", "undef"),
            (b"MADE", "undef"),
            (b"CHNG", match.group(1) if match else ""),
            (b"ICON", "undef"),
            (b"INFO", "undef"),
            (b"OBJN", "undef"),
            (b"INCL", "undef("),
            (b"LUNI", units.linear),
            (b"TUNI", units.time),
            (b"AUNI", units.angle),
            (b"TDUR", str(TICKS_PER_SECOND)),
        ]
        chunks: list[Chunk] = [Chunk(tag, encode_text(value)) for tag, value in fields]
        for key, value in self.ma.file_info.items():
            chunks.append(Chunk(b"FINF", sc.encode_file_info(key, value)))
        for plugin in self.ma.plugins:
            node_types: dict[int, str] = {}
            for name in plugin.node_types:
                if name not in TYPE_IDS:
                    raise NotImplementedError(
                        f"node type {name} of plugin {plugin.name}"
                    )
                node_types[TYPE_IDS[name]] = name
            # Maya lists the data types whose ids it knows, none without the plugin
            for name in data_type_names(plugin.requires):
                if name in DATA_TYPE_IDS:
                    node_types[DATA_TYPE_IDS[name]] = name
            plug = sc.Plugin(plugin.name, plugin.version, plugin.requires, node_types)
            chunks.append(Chunk(b"PLUG", sc.encode_plugin(plug)))
        return GroupChunk(b"FOR8", b"HEAD", list(chunks))

    def reference(
        self,
        tokens: list[Token],
        record: MaReference,
        references: list[GroupChunk],
        top: list[GroupChunk],
    ) -> None:
        # The record gives depth 1 to `-r` statements too, whose FREF is deferred
        depth_text = self.flag(tokens, "-rdi")
        prefixed = any(_is_flag(t, "-dns") for t in tokens)
        reference = sc.ReferenceChunk(
            record.depth,
            record.path,
            record.namespace,
            sc.RENAMING_PREFIX if prefixed else sc.NAMESPACE,
            record.deferred or depth_text is None,
            record.node,
            record.options,
            record.file_type,
        )
        if depth_text is not None:
            data = sc.encode_reference_chunk(reference, True)
            references.append(GroupChunk(b"FOR8", b"FRDI", [Chunk(b"FRDI", data)]))
        elif any(_is_flag(t, "-r") for t in tokens):
            data = sc.encode_reference_chunk(reference, False)
            top.append(GroupChunk(b"FOR8", b"FREF", [Chunk(b"FREF", data)]))
            self.top_paths.append(reference.path)
        else:
            raise NotImplementedError("file statements other than references")

    def instance(self, tokens: list[Token], record: MaInstance) -> Chunk:
        known = ("-s", "-nc", "-r", "-add")
        flags: set[str] = set()
        for token in tokens[1:]:
            if token.text.startswith("-"):
                flags.add(next((f for f in known if _is_flag(token, f)), token.text))
        if flags != set(known):
            raise NotImplementedError(f"parent {' '.join(sorted(flags))}")
        return Chunk(b"PRNT", sc.encode_instance(2, record.child, record.parent))

    def connection(self, tokens: list[Token]) -> Chunk:
        flags = 0
        for position, token in enumerate(tokens[1:], 1):
            if _is_flag(token, "-na"):
                flags |= 1
            elif _is_flag(token, "-l"):
                if position + 1 == len(tokens):
                    raise ValueError("connectAttr -l with no value")
                flags |= 2 if number(tokens[position + 1].text) else 0
            elif token.text.startswith("-"):
                raise NotImplementedError(f"connectAttr {token.text}")
        source, destination = (self.text(t) for t in tokens if t.text.startswith('"'))
        return Chunk(b"CWFL", sc.encode_connection(flags, source, destination))

    # Nodes

    def node(self, node: MaNode) -> GroupChunk:
        document = self.document
        if node.is_default:
            word = bare_word(document.tokens(node._index)[-1].text)
            first = Chunk(b"SLCT", encode_text(word))
            node_type = DEFAULT_NODES.get(node.name, "")
            form_type = b"SLCT"
        else:
            node_type = node.type_name
            if node_type not in TYPE_IDS:
                raise NotImplementedError(f"node type {node_type} of {node.name}")
            form_type = TYPE_IDS[node_type].to_bytes(4, "big")
            first = Chunk(b"CREA", sc.encode_crea(self.crea(node)))
        specs = node_specs(node_type, self.version, node.added_attributes())
        chunks: list[Chunk] = [first]
        mesh: _MeshStatements | None = None
        if is_mesh(node_type):
            mesh = _MeshStatements()
        # A surface shape's `cc` record, which holds its `tf[n]` trim faces
        surface_at: int | None = None
        trim_faces: list[geo.TrimFace] = []
        # Maya writes the continuations of a long range with no `-type`. The
        # type of the last range of each attribute, and the index after it
        value_types: dict[str, tuple[str, int]] = {}
        for index in node._statements():
            command = document.command(index)
            if command in ("rename", "lockNode"):
                continue
            tokens = document.tokens(index)
            if command == "addAttr":
                attr = attr_from_addattr(AddAttr(document, tokens))
                chunks.append(Chunk(b"ATTR", sc.encode_attr(attr)))
                continue
            statement = _SetAttr(document, tokens)
            if statement.value_type in _EMPTY_DATA and not statement.values:
                continue
            base, start, last = split_range(statement.name)
            if start is not None and statement.values:
                previous = value_types.pop(base, None)
                continued = (
                    statement.value_type is None
                    and previous is not None
                    and previous[1] == start
                )
                if continued and previous is not None:
                    statement.value_type = previous[0]
                if statement.value_type is not None and (last != start or continued):
                    value_types[base] = (statement.value_type, last + 1)
            if mesh is not None and mesh.add(statement, chunks):
                continue
            if node_type == "nurbsSurface" and base == "tf":
                self.trim_face(statement, trim_faces)
                continue
            chunks.extend(self.setattr(statement, specs, node_type))
            if statement.name == "cc" and chunks[-1].tag == b"NRBS":
                surface_at = len(chunks) - 1
        if mesh is not None and mesh.position is not None:
            chunks[mesh.position] = mesh.chunk(self)
        if trim_faces:
            if surface_at is None:
                raise ValueError(f"trim faces with no surface in {node.name}")
            name, flags, raw = sc.split_attribute(chunks[surface_at].data)
            trim = geo.encode_trim(trim_faces)
            raw = geo.encode_nurbs_surface(
                geo.decode_nurbs_surface(raw)._replace(trim=trim)
            )
            chunks[surface_at] = Chunk(b"NRBS", join_attribute(name, flags, raw))
        return GroupChunk(b"FOR8", form_type, list(chunks))

    def trim_face(self, statement: _SetAttr, faces: list[geo.TrimFace]) -> None:
        """Keep a `tf[n]` trim face. A `-s` statement on `tf` gives nothing
        `.mb` keeps."""
        name = statement.name
        if (
            statement.locked
            or statement.altered
            or statement.keyable is not None
            or statement.channel_box is not None
        ):
            raise NotImplementedError(f"flags on {name}")
        if name == "tf" and statement.value_type is None and not statement.values:
            return
        if statement.value_type != "nurbsTrimface" or name != f"tf[{len(faces)}]":
            raise ValueError(f"unexpected trim face statement {name}")
        texts = [t.text for t in statement.values]
        faces.append(read_trim_face(texts, self.units.centimetres))

    def crea(self, node: MaNode) -> sc.Crea:
        tokens = self.document.tokens(node._index)
        parent = node.parent_name
        flags = CREA_NO_PARENT if parent is None else 0
        if any(_is_flag(t, "-s") for t in tokens[2:]):
            flags |= CREA_SHARED
        if node.is_dag:
            flags |= CREA_DAG
        if node.is_transform:
            flags |= CREA_TRANSFORM
        for index in node._statements():
            if self.document.command(index) != "lockNode":
                continue
            lock_tokens = self.document.tokens(index)
            for flag, bit in (("-l", CREA_LOCKED), ("-lu", CREA_LOCKED_UNPUBLISHED)):
                position = _flag_value(lock_tokens, flag)
                if position is not None and number(lock_tokens[position].text):
                    flags |= bit
        text = node.uuid
        raw = sc.parse_uuid(text) if text else uuid.uuid4().bytes
        return sc.Crea(flags, node.name, parent, raw)

    def setattr(self, statement: _SetAttr, specs: Specs, node_type: str) -> list[Chunk]:
        name = statement.name
        spec = spec_of(specs, name)
        keyable = statement.keyable
        if keyable is None:
            keyable = spec is not None and spec.keyable
        channel_box = statement.channel_box
        if channel_box is None:
            channel_box = spec is not None and spec.channel_box
        # Maya keeps them exclusive, channel box winning in one statement
        if statement.channel_box:
            keyable = False
        elif statement.keyable:
            channel_box = False
        byte = sc.flag_byte(statement.locked, keyable, channel_box)
        if statement.altered:
            byte |= ALTERED_BIT
        chunks = []
        values = statement.values
        if statement.size is not None:
            size = sc.encode_u32(statement.size)
            if not values and statement.value_type is None:
                # Maya keeps a lock off size records, in a flags record of its own
                size_byte = (byte & ~LOCKED_BIT) | sc.SIZE_FLAG
                chunks = [Chunk(b"FLGS", join_attribute(name, size_byte, size))]
                if statement.locked:
                    chunks.append(Chunk(b"FLGS", join_attribute(name, byte, b"")))
                return chunks
            # Maya's size record carries the keyable and channel box bits too
            base = split_range(name)[0]
            size_byte = sc.flag_byte(None, keyable, channel_box) | sc.SIZE_FLAG
            chunks.append(Chunk(b"FLGS", join_attribute(base, size_byte, size)))
        if not values and statement.value_type is None:
            return chunks + [Chunk(b"FLGS", join_attribute(name, byte, b""))]
        tag, raw = self.value(statement, specs, node_type)
        # Maya leaves FLAG_BYTE off Yeti's XML data
        if statement.value_type == "pgYetiMayaData":
            byte &= ~FLAG_BYTE
        return chunks + [Chunk(tag, join_attribute(name, byte, raw))]

    def value(
        self, statement: _SetAttr, specs: Specs, node_type: str
    ) -> tuple[bytes, bytes]:
        name = statement.name
        value_type = statement.value_type
        texts = [t.text for t in statement.values]
        where = f"{node_type}.{name}"
        if value_type is None:
            if is_sparse(specs, name):
                return b"DBLE", self.sparse(texts, specs, name)
            kinds = element_kinds(specs, name)
            numbers = [number(t) for t in texts]
            check_numbers(numbers, kinds, where)
            tag = b"CMPD" if len(kinds) > 1 else b"DBLE"
            return tag, self.pack(tag, numbers, kinds)
        if value_type in COMPOUND_TAGS:
            tag = COMPOUND_TAGS[value_type]
            kinds = typed_kinds(specs, name, value_type)
            check_count(len(texts), name, value_type, len(kinds), where)
            return tag, self.pack(tag, [number(t) for t in texts], kinds)
        if value_type == "string":
            if not texts:
                raise ValueError(f"no value for {where}")
            return b"STR ", sc.encode_string(self.text(statement.values[0]))
        if value_type in ("stringArray", "attributeAlias", "componentList"):
            strings = read_strings(self.document, texts)
            if value_type == "componentList":
                return b"CMP#", sc.encode_components(strings)
            tag = DT_TAGS[value_type]
            return tag, sc.encode_string_array(strings)
        if value_type in ARRAY_SIZES:
            tag = DT_TAGS[value_type]
            return tag, sc.encode_data(tag, read_array(texts, ARRAY_SIZES[value_type]))
        if value_type == "matrix":
            return b"MATR", sc.encode_data(b"MATR", read_matrix(texts))
        if value_type == "Int64Array":
            return b"I64#", sc.pack_numbers("q", read_int64s(texts, where))
        if value_type == "dataReferenceEdits":
            edits, _ = read_edits(self.document, texts)
            return b"REFE", sc.encode_reference_edits(edits)
        if value_type == "nurbsCurve":
            curve = read_curve(texts, self.units.centimetres)
            return b"NRBC", geo.encode_nurbs_curve(curve)
        if value_type == "nurbsSurface":
            surface = read_surface(texts, self.units.centimetres)
            return b"NRBS", geo.encode_nurbs_surface(surface)
        if value_type == "lattice":
            return b"LATT", geo.encode_lattice(read_lattice(texts))
        if value_type == "mesh":
            mesh = read_mesh(self.document, texts, self.units.centimetres, where)
            return b"MESH", geo.encode_mesh(mesh)
        if value_type == "pgYetiMayaData":
            if len(texts) != 1:
                raise ValueError(f"{len(texts)} words for {where}")
            text = self.text(statement.values[0])
            return _data_tag(value_type, where), sc.encode_text(text)
        if value_type == "pgYetiMayaStrandData":
            strands = read_strand_data(self.document, texts)
            return _data_tag(value_type, where), encode_strand_data(strands)
        raise NotImplementedError(f"{value_type} values of {where}")

    def pack(self, tag: bytes, numbers: list[float], kinds: list[str | None]) -> bytes:
        if not kinds:
            kinds = [None]
        sizes = [self.units.size(kind) for kind in kinds]
        values = []
        for position, value in enumerate(numbers):
            slot = position % len(kinds)
            values.append(_internal(value, kinds[slot], sizes[slot]))
        return sc.encode_numbers(tag, values, kinds)

    def sparse(self, texts: list[str], specs: Specs, name: str) -> bytes:
        kinds = element_kinds(specs, name)
        kind = kinds[0] if kinds else None
        size = self.units.size(kind)
        elements = []
        for pairs in read_sparse(texts):
            internal = []
            for index, value in pairs:
                internal.append((index, _internal(value, kind, size)))
            elements.append(internal)
        return sc.encode_sparse(elements)


def _data_tag(data_type: str, where: str) -> bytes:
    """The tag of a plugin data value, its type id."""
    if data_type not in DATA_TYPE_IDS:
        raise NotImplementedError(f"{data_type} values of {where}")
    return DATA_TYPE_IDS[data_type].to_bytes(4, "big")


def _internal(value: float, kind: str | None, size: float) -> float:
    """`value` in internal units. Maya rounds a 32-bit number as it reads
    it, then once more after scaling it, even when it stores a double."""
    if kind in FLOAT_KINDS:
        single = sc.float32_or_infinity(value)
        return sc.float32_or_infinity(single * size)
    return value * size


class _SetAttr:
    """A `setAttr` statement. Its value type is the one of the range it
    continues when it states none."""

    def __init__(self, document: Document, tokens: list[Token]) -> None:
        parts = SetAttr(document, tokens)
        if parts.unknown:
            raise NotImplementedError(f"setAttr {parts.unknown[0]}")
        self.locked = bool(parts.state("-l"))
        self.altered = "-av" in parts.flags
        self.keyable = parts.state("-k")
        self.channel_box = parts.state("-cb")
        size = parts.flags.get("-s")
        self.size = None if size is None else int(tokens[size].text)
        self.name = parts.name
        self.value_type, positions = parts.value()
        self.values = [tokens[p] for p in positions]

    def first(self) -> Token:
        """The first word of the value."""
        if not self.values:
            raise ValueError(f"no value in setAttr {self.name}")
        return self.values[0]


def _first_index(statement: _SetAttr) -> int:
    first = split_range(statement.name)[1]
    return 0 if first is None else first


class _MeshStatements:
    """The statements of a mesh that `.mb` gathers in its `MESH` chunk, and
    those its UV and colour sets, current sets, tweaks and component tags
    come from."""

    def __init__(self) -> None:
        self.position: int | None = None
        # By name without its last index (`vt`, `uvst[0].uvsp`), and by name
        self.statements: dict[str, list[_SetAttr]] = {}
        self.by_name: dict[str, _SetAttr] = {}
        self.tweaked = False

    def add(self, statement: _SetAttr, chunks: list[Chunk]) -> bool:
        """Keep the statements the `MESH` chunk is built from. True for those
        it holds, which have no record of their own."""
        name = statement.name
        root = name.split(".")[0].partition("[")[0]
        geometry = root in MESH_ATTRIBUTES
        if geometry and self.position is None:
            self.position = len(chunks)
            chunks.append(Chunk(b"MESH", b""))
        if root == "pt":
            self.tweaked = True
        if root in _MESH_READS:
            self.statements.setdefault(split_range(name)[0], []).append(statement)
            self.by_name[name] = statement
        return geometry

    def numbers(self, base: str, size: int) -> list[float]:
        """The numbers of a ranged attribute (`vt[0:165]`, ...), by element index."""
        found: dict[int, list[float]] = {}
        for statement in self.statements.get(base, []):
            values = [number(t.text) for t in statement.values]
            found[_first_index(statement)] = values[: len(values) - len(values) % size]
        count = 0
        for first, values in found.items():
            count = max(count, first + len(values) // size)
        numbers = [0.0] * (count * size)
        for first, values in found.items():
            numbers[first * size : first * size + len(values)] = values
        return numbers

    def strings(self, builder: _Builder, pattern: str) -> dict[int, str]:
        """Strings of `uvst[i].uvsn`-like statements, by index."""
        found = {}
        for base, statements in self.statements.items():
            match = re.fullmatch(pattern, base)
            if match:
                found[int(match.group(1))] = builder.text(statements[-1].first())
        return found

    def text(self, builder: _Builder, name: str) -> str | None:
        statement = self.by_name.get(name)
        return None if statement is None else builder.text(statement.first())

    def block(self, name: str, kind: int) -> geo.ComponentData | None:
        """A `dataPolyComponent` value, `Index_Data <component> <count>`, then
        index and value pairs, or indices alone for faces."""
        statement = self.by_name.get(name)
        if statement is None or not statement.values:
            return None
        return read_component_data([t.text for t in statement.values], kind)

    def faces(
        self, uv_order: list[int], colour_order: list[int]
    ) -> tuple[list[int], list[list[int]], list[list[int]]]:
        """Face words and per set UV and colour indices from the `polyFaces` statements."""
        words: list[str] = []
        for statement in sorted(self.statements.get("fc", []), key=_first_index):
            for token in statement.values:
                words.append(token.text)
        return read_poly_faces(words, uv_order, colour_order)

    def chunk(self, builder: _Builder) -> Chunk:
        linear = builder.units.centimetres
        points = [v * linear for v in self.numbers("vt", 3)]
        edges: list[int] = []
        numbers = self.numbers("ed", 3)
        for value in numbers:
            if not float(value).is_integer():
                raise ValueError(f"mesh edge word {value}")
        for start in range(0, len(numbers), 3):
            first, second, smooth = (int(v) for v in numbers[start : start + 3])
            edges += [first if smooth else first | geo.HARD, second]
        uv_names = self.strings(builder, r"uvst\[(\d+)\]\.uvsn")
        colour_names = self.strings(builder, r"clst\[(\d+)\]\.clsn")
        uv_order, colour_order = sorted(uv_names), sorted(colour_names)
        faces, uv_ids, colour_ids = self.faces(uv_order, colour_order)
        uv_sets = []
        for position, index in enumerate(uv_order):
            uvs = self.numbers(f"uvst[{index}].uvsp", 2)
            uv_sets.append((uv_names[index], uvs, uv_ids[position]))
        colour_sets = []
        for position, index in enumerate(colour_order):
            rprt = self.by_name.get(f"clst[{index}].rprt")
            stated = number(rprt.first().text) if rprt else 4.0
            # Alpha, RGB or RGBA
            if stated not in (1.0, 3.0, 4.0):
                raise ValueError(f"colour set representation {stated}")
            representation = int(stated)
            values = self.numbers(f"clst[{index}].clsp", representation)
            colours: list[float] = []
            for start in range(0, len(values), representation):
                colour = values[start : start + representation]
                if representation == 3:
                    colour = colour + [1.0]
                elif representation == 1:
                    colour = [0.0, 0.0, 0.0] + colour
                colours += colour
            colour_sets.append(
                (colour_names[index], representation, colours, colour_ids[position])
            )
        current_uv = self.text(builder, "cuvs")
        current_colour = self.text(builder, "ccls")
        uv_list = [uv_names[i] for i in uv_order]
        colour_list = [colour_names[i] for i in colour_order]
        # Maya loads the pin blocks that hold pins onto the sets in turn
        pins: list[geo.ComponentData] = []
        for pin in sorted(self.statements.get("pd", []), key=_first_index):
            block = self.block(pin.name, 2)
            if block is not None and len(pins) < len(uv_order):
                pins.append(block)
        tags = []
        tag_names = self.strings(builder, r"gtag\[(\d+)\]\.gtagnm")
        for index in sorted(tag_names):
            statement = self.by_name.get(f"gtag[{index}].gtagcmp")
            texts = [builder.text(t) for t in statement.values[1:]] if statement else []
            tags.append((tag_names[index], sc.encode_components(texts, True)))
        mesh = geo.Mesh(
            points,
            edges,
            faces,
            self.numbers("n", 3),
            0,
            uv_list.index(current_uv) if current_uv in uv_list else 0,
            uv_sets,
            colour_list.index(current_colour) if current_colour in colour_list else 0,
            colour_sets,
            self.block("cd", 2),
            self.block("cvd", 3),
            self.block("hfd", 1),
            pins,
            geo.encode_mesh_tags(tags),
        )
        name = "ci" if self.tweaked else "o"
        return Chunk(b"MESH", join_attribute(name, FLAG_BYTE, geo.encode_mesh(mesh)))
