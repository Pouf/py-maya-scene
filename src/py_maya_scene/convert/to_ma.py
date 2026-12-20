"""`.mb` to `.ma`, one statement per chunk, in the chunks' order."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..ascii.values import (
    component_data_words,
    curve_words,
    edits_words,
    int64_words,
    lattice_words,
    matrix_words,
    mesh_words,
    poly_faces_words,
    sparse_words,
    strand_data_words,
    strings_words,
    surface_words,
    trim_face_words,
)
from ..attribute_paths import check_path, element_width, index_text, split_range
from ..binary import Chunk, GroupChunk
from ..binary import geometry as geo
from ..binary import scene_chunks as sc
from ..binary.plugin_data import decode_strand_data
from ..binary.scene_chunks import (
    ALTERED_BIT,
    CREA_LOCKED,
    CREA_LOCKED_UNPUBLISHED,
    CREA_SHARED,
)
from ..data.node_types import DEFAULT_NODES, TYPE_NAMES
from ..mel import (
    bare_word,
    check_words,
    float_literal,
    number_literal,
    quote,
    raw_literal,
)
from ..resolvers.schema import DATA_TYPE_IDS
from ..storage.ma import DT_NAMES, addattr_words
from ..storage.mb import MbAttribute
from ..units import ANGLE_NAMES, LINEAR_NAMES, scene_value
from .common import (
    NUMBERS_PER_STATEMENT,
    TAG_TYPES,
    Specs,
    check_count,
    check_numbers,
    element_kinds,
    is_mesh,
    is_sparse,
    literal,
    node_specs,
    spec_of,
    typed_kinds,
)

if TYPE_CHECKING:
    from ..storage.mb import MbScene


def to_ma(mb: MbScene, name: str) -> bytes:
    """A `.ma` file holding the scene of `mb`, `name` its file name."""
    return _Writer(mb, name).write()


class _Writer:
    def __init__(self, mb: MbScene, name: str) -> None:
        self.mb = mb
        self.name = name
        self.units = mb.units
        self.version = mb.version
        self.lines: list[str] = []

    def add(self, text: str, indent: bool = False) -> None:
        self.lines.append(("\t" if indent else "") + text + ";")

    def write(self) -> bytes:
        units = self.units
        units.check()
        changed = self.mb._header_chunks(b"CHNG")
        modified = sc.decode_text(changed[0].data) if changed else ""
        for text in (self.version, self.name, modified):
            if "\n" in text or "\r" in text:
                raise ValueError(f"{text!r} spans more than one line")
        lines = [
            f"//Maya ASCII {self.version} scene",
            f"//Name: {self.name}",
            f"//Last modified: {modified}",
            "//Codeset: 1252",
        ]
        groups = [g for g in self.mb._root.chunks if isinstance(g, GroupChunk)]
        for group in groups:
            if group.form_type == b"FRDI":
                self.reference(group, True)
        for group in groups:
            if group.form_type == b"FREF":
                self.reference(group, False)
        self.add(f"requires maya {quote(self.version)}")
        for chunk in self.mb._header_chunks(b"PLUG"):
            plugin = sc.decode_plugin(chunk.data)
            check_words(plugin.requires)
            self.add(
                f"requires{plugin.requires} {quote(plugin.name)} {quote(plugin.version)}"
            )
        self.add(
            f"currentUnit -l {LINEAR_NAMES[units.linear]} -a {ANGLE_NAMES[units.angle]} -t {units.time}"
        )
        for key, value in self.mb.file_info.items():
            # Stored with their escapes, which `.ma` writes as they are
            self.add(f"fileInfo {raw_literal(key)} {raw_literal(value)}")
        header, trailer = self.mb._header, self.mb._trailer
        for group in groups:
            if (
                group is header
                or group is trailer
                or group.form_type in (b"FRDI", b"FREF")
            ):
                continue
            if group.form_type == b"PING":
                self.instances(group)
            elif group.form_type == b"CONS" or group.tag == b"LIS8":
                self.links(group)
            else:
                self.node(group)
        for item in trailer.chunks:
            if isinstance(item, Chunk) and item.tag == b"DATS":
                kind, structure = sc.decode_data_structure(item.data)
                self.add(f"dataStructure -fmt {quote(kind)} -as {quote(structure)}")
            elif isinstance(item, Chunk) and item.tag == b"SMTD":
                text = sc.decode_metadata(item.data)
                self.add(f'applyMetadata -fmt "raw" -v {quote(text)} -scn')
        text = "\n".join(lines + self.lines + [f"// End of {self.name}\n"])
        try:
            return text.encode("cp1252")
        except UnicodeEncodeError as error:
            raise ValueError(
                f"code page 1252 cannot hold {error.object[error.start : error.end]!r}"
            ) from error

    def reference(self, group: GroupChunk, with_depth: bool) -> None:
        chunk = group.chunks[0]
        assert isinstance(chunk, Chunk)
        ref = sc.decode_reference_chunk(chunk.data, with_depth)
        words = ["file", f"-rdi {ref.depth}" if with_depth else "-r"]
        if ref.flag == sc.RENAMING_PREFIX:
            words.append(f"-dns -rpr {quote(ref.namespace)}")
        else:
            words.append(f"-ns {quote(ref.namespace)}")
        if ref.deferred:
            words.append("-dr 1")
        words.append(f"-rfn {quote(ref.node)}")
        if ref.options:
            words.append(f"-op {quote(ref.options)}")
        words += [f"-typ {quote(ref.file_type)}", quote(ref.path)]
        self.add(" ".join(words))

    def instances(self, group: GroupChunk) -> None:
        for chunk in group.chunks:
            if isinstance(chunk, Chunk) and chunk.tag == b"PRNT":
                flags, child, parent = sc.decode_instance(chunk.data)
                if flags != 2:
                    raise ValueError(f"unknown instance flags {flags} of {child}")
                self.add(f"parent -s -nc -r -add {quote(child)} {quote(parent)}")

    def links(self, group: GroupChunk) -> None:
        for connection in group.chunks:
            if not isinstance(connection, GroupChunk):
                continue
            for chunk in connection.chunks:
                if not isinstance(chunk, Chunk):
                    continue
                if chunk.tag == b"CWFL":
                    flags, source, destination = sc.decode_connection(chunk.data)
                    if flags & ~3:
                        raise ValueError(f"unknown connection flags {flags}")
                    # 0x01 `-na`, 0x02 a locked connection
                    tail = (" -na" if flags & 1 else "") + (
                        " -l on" if flags & 2 else ""
                    )
                    self.add(f"connectAttr {quote(source)} {quote(destination)}{tail}")
                elif chunk.tag == b"RELA":
                    kind, node, plugs = sc.decode_relationship(chunk.data)
                    words = [quote(kind), quote(node)] + [quote(p) for p in plugs]
                    self.add("relationship " + " ".join(words))
                else:
                    raise ValueError(f"unknown connection chunk {chunk.tag!r}")

    def node(self, group: GroupChunk) -> None:
        first = group.chunks[0]
        assert isinstance(first, Chunk)
        attrs = [
            sc.decode_attr(c.data)
            for c in group.chunks[1:]
            if isinstance(c, Chunk) and c.tag == b"ATTR"
        ]
        added = [sc.added_attribute(attr) for attr in attrs]
        next_attr = iter(attrs)
        if group.form_type == b"SLCT":
            node_name = sc.decode_text(first.data)
            self.add(f"select -ne {bare_word(node_name)}")
            node_type = DEFAULT_NODES.get(node_name[1:], "")
            specs = node_specs(node_type, self.version, added)
            crea = None
        else:
            crea = sc.decode_crea(first.data)
            type_id = sc.type_id_of(group.form_type)
            node_type = self.mb._plugin_types.get(type_id) or TYPE_NAMES.get(
                type_id, ""
            )
            if not node_type:
                raise ValueError(f"unknown node type id 0x{type_id:08X} of {crea.name}")
            words = ["createNode", bare_word(node_type)]
            if crea.flags & CREA_SHARED:
                words.append("-s")
            words.append(f"-n {quote(crea.name)}")
            if crea.parent is not None:
                words.append(f"-p {quote(crea.parent)}")
            self.add(" ".join(words))
            self.add(f"rename -uid {quote(sc.format_uuid(crea.uuid))}", True)
            specs = node_specs(node_type, self.version, added)
        for chunk in group.chunks[1:]:
            if not isinstance(chunk, Chunk):
                raise ValueError("unexpected group inside a node")
            if chunk.tag == b"ATTR":
                self.add("addAttr " + " ".join(addattr_words(next(next_attr))), True)
            else:
                for statement in self.setattr(chunk, specs, group, node_type):
                    self.add(statement, True)
        if crea is not None and crea.flags & CREA_LOCKED_UNPUBLISHED:
            locked = 1 if crea.flags & CREA_LOCKED else 0
            self.add(f"lockNode -l {locked} -lu 1", True)
        elif crea is not None and crea.flags & CREA_LOCKED:
            self.add("lockNode -l 1 ", True)

    def flag_words(
        self, chunk: Chunk, name: str, flags: int, specs: Specs
    ) -> list[str]:
        stated = MbAttribute(chunk).flags
        words = []
        if stated.locked:
            words.append("-l on")
        if flags & ALTERED_BIT:
            words.append("-av")
        spec = spec_of(specs, name)
        for state, flag, default in (
            (stated.keyable, "-k", spec.keyable if spec is not None else None),
            (stated.channel_box, "-cb", spec.channel_box if spec is not None else None),
        ):
            if state is not None and state != default:
                words.append(f"{flag} {'on' if state else 'off'}")
        return words

    def setattr(
        self, chunk: Chunk, specs: Specs, group: GroupChunk, node_type: str
    ) -> list[str]:
        """The `setAttr` statements of an attribute chunk."""
        name, flags, raw = sc.split_attribute(chunk.data)
        # A name `.ma` would not read back
        check_path(name)
        words = ["setAttr"] + self.flag_words(chunk, name, flags, specs)
        tag = chunk.tag
        target = quote("." + name)
        if sc.is_size_record(tag, flags, raw):
            words.append(f"-s {int.from_bytes(raw, 'big')}")
            return [" ".join(words + [target])]
        if tag == b"FLGS":
            if raw:
                raise ValueError(f"unexpected FLGS value on {name}")
            return [" ".join(words + [target])]
        if tag == b"DBLE" and is_sparse(specs, name):
            return [" ".join(words + [target, self.sparse(name, raw, specs)])]
        if tag in (b"DBLE", b"CMPD") or tag in TAG_TYPES:
            return self.numbers(name, words, tag, flags, raw, specs)
        if tag == b"STR ":
            value = quote(sc.decode_string(raw))
        elif tag in (b"STR#", b"ATAL"):
            # Maya 2022 writes aliases as `{"alias","attribute",...}`
            braces = tag == b"ATAL" and self.version[:4] < "2025"
            value = strings_words(sc.decode_string_array(raw), braces)
        elif tag == b"CMP#":
            value = strings_words(sc.decode_components(raw))
        elif tag == b"I64#":
            value = int64_words(sc.decode_int64s(raw), name)
        elif tag in (b"I32#", b"DBL#", b"PNT#", b"VEC#", b"MAT#"):
            data = sc.decode_data(tag, raw)
            assert isinstance(data, list)
            numbers = []
            for item in data:
                numbers += list(item) if isinstance(item, tuple) else [item]
            text = [
                str(int(n)) if tag == b"I32#" else number_literal(n) for n in numbers
            ]
            value = " ".join([str(len(data))] + text)
        elif tag == b"FLT#":
            floats = sc.decode_floats(raw)
            value = " ".join([str(len(floats))] + [float_literal(f) for f in floats])
        elif tag == b"MATR":
            matrix = sc.decode_data(b"MATR", raw)
            assert matrix is not None
            value = matrix_words(matrix)
        elif tag == b"REFE":
            edits = sc.decode_reference_edits(raw)
            value = edits_words(edits, self.version)
            return [" ".join(words + [target, '-type "dataReferenceEdits"', value])]
        elif tag == b"MESH":
            return self.mesh(name, words, raw, group, node_type)
        elif tag == b"NRBC":
            curve = geo.decode_nurbs_curve(raw)
            value = curve_words(curve, self.units.centimetres)
        elif tag == b"NRBS":
            return self.surface(name, words, raw, node_type)
        elif tag == b"LATT":
            value = lattice_words(geo.decode_lattice(raw))
        else:
            # A plugin data value, tagged with its type id. Maya leaves the
            # data types out of PLUG when it saves without the plugin
            type_id = int.from_bytes(tag, "big")
            data_type = self.mb._plugin_types.get(type_id)
            if data_type is None:
                for known, known_id in DATA_TYPE_IDS.items():
                    if known_id == type_id:
                        data_type = known
                        break
            if data_type == "pgYetiMayaData":
                value = quote(sc.decode_text(raw))
            elif data_type == "pgYetiMayaStrandData":
                value = strand_data_words(decode_strand_data(raw))
            else:
                what = data_type or f"0x{type_id:08X}"
                raise NotImplementedError(f"{what} values of {name}")
            return [" ".join(words + [target, f"-type {quote(data_type)}", value])]
        return [" ".join(words + [target, f"-type {quote(DT_NAMES[tag])}", value])]

    def numbers(
        self,
        name: str,
        words: list[str],
        tag: bytes,
        flags: int,
        raw: bytes,
        specs: Specs,
    ) -> list[str]:
        value_type = TAG_TYPES.get(tag)
        if value_type is not None:
            kinds = typed_kinds(specs, name, value_type)
        else:
            kinds = element_kinds(specs, name)
        decoded = sc.decode_numbers(tag, flags, raw, kinds)
        assert decoded is not None
        numbers, found = decoded
        check_numbers(numbers, kinds, name)
        if value_type is not None:
            check_count(len(numbers), name, value_type, len(kinds), name)
        sizes: dict[str | None, float] = {}
        texts = []
        for value, kind in zip(numbers, found):
            if kind not in sizes:
                sizes[kind] = self.units.size(kind)
            texts.append(literal(scene_value(value, kind, sizes[kind]), kind))
        type_words = [f"-type {quote(value_type)}"] if value_type else []
        size = max(len(kinds), 1)
        per_statement = max(1, NUMBERS_PER_STATEMENT // size)
        path_name, first, last = split_range(name)
        if first is None or last - first < per_statement:
            return [" ".join(words + [quote("." + name)] + type_words + texts)]
        # Maya splits a colour set that is RGB or alpha only as if RGBA
        width = element_width(len(texts), (first, last), size)
        statements = []
        for start in range(first, last + 1, per_statement):
            end = min(start + per_statement - 1, last)
            part = texts[(start - first) * width : (end - first + 1) * width]
            target = quote(f".{path_name}{index_text(start, end)}")
            statements.append(" ".join(words + [target] + type_words + part))
        return statements

    def sparse(self, name: str, raw: bytes, specs: Specs) -> str:
        kinds = element_kinds(specs, name)
        kind = kinds[0] if kinds else None
        size = self.units.size(kind)

        def shown(value: float) -> str:
            return literal(scene_value(value, kind, size), kind)

        return sparse_words(sc.decode_sparse(raw), shown)

    def surface(
        self, name: str, words: list[str], raw: bytes, node_type: str
    ) -> list[str]:
        """The `setAttr` of a surface, then one per trim face. Maya's `.ma`
        keeps the trims of a surface shape's own `cc` only."""
        surface = geo.decode_nurbs_surface(raw)
        linear = self.units.centimetres
        value = surface_words(surface, linear)
        target = quote("." + name)
        statements = [" ".join(words + [target, '-type "nurbsSurface"', value])]
        faces = geo.decode_trim(surface.trim)
        if faces and (node_type != "nurbsSurface" or name != "cc"):
            raise ValueError(f"trimmed NURBS surface value in {name}")
        if len(faces) > 1:
            statements.append(f'setAttr -s {len(faces)} ".tf"')
        for index, face in enumerate(faces):
            value = trim_face_words(face, linear)
            statements.append(f'setAttr ".tf[{index}]" -type "nurbsTrimface" {value}')
        return statements

    def mesh(
        self, name: str, words: list[str], raw: bytes, group: GroupChunk, node_type: str
    ) -> list[str]:
        """`vt`, `ed`, `n`, `fc`, `cd`, `cvd`, `pd` and `hfd` statements of a
        `MESH` chunk, in the order Maya writes them, or the `mesh` value of
        an attribute other than a mesh shape's own."""
        mesh = geo.decode_mesh(raw)
        if name not in ("o", "ci") or not is_mesh(node_type):
            value = mesh_words(mesh, self.units.centimetres, self.version, name)
            return [" ".join(words + [quote("." + name), '-type "mesh"']) + value]
        if mesh.normals_flag:
            raise NotImplementedError(f"normals flag on the mesh {name}")
        set_names = _set_indices(group)
        uv_indices = [set_names["uvst"].get(n) for n, _, _ in mesh.uv_sets]
        colour_indices = [set_names["clst"].get(n) for n, _, _, _ in mesh.colour_sets]
        if None in uv_indices or None in colour_indices:
            raise ValueError(f"UV or colour set with no uvst or clst record in {name}")
        linear = self.units.centimetres
        statements = []

        def ranged(
            attribute: str,
            items: list[list[str]],
            per: int,
            extra: str = "",
            capacity: int | None = None,
        ) -> None:
            head = f"-s {len(items)} "
            if capacity is not None:
                head += f"-ch {capacity} "
            for start in range(0, len(items), per):
                part = items[start : start + per]
                target = quote(
                    f".{attribute}{index_text(start, start + len(part) - 1)}"
                )
                texts: list[str] = []
                for item in part:
                    texts += item
                size = head if start == 0 else ""
                statements.append(
                    " ".join(words) + f" {size}{target}{extra} " + " ".join(texts)
                )

        points = [
            [float_literal(v / linear) for v in mesh.points[i : i + 3]]
            for i in range(0, len(mesh.points), 3)
        ]
        ranged("vt", points, NUMBERS_PER_STATEMENT // 3)
        edges = []
        for i in range(0, len(mesh.edges), 2):
            first, second = mesh.edges[i], mesh.edges[i + 1]
            hard = bool(first & geo.HARD)
            edges.append([str(first & ~geo.HARD), str(second), "0" if hard else "1"])
        ranged("ed", edges, NUMBERS_PER_STATEMENT // 3)
        if mesh.normals:
            normals = [
                [float_literal(v) for v in mesh.normals[i : i + 3]]
                for i in range(0, len(mesh.normals), 3)
            ]
            ranged("n", normals, NUMBERS_PER_STATEMENT // 3, ' -type "float3"')
        faces = poly_faces_words(mesh, uv_indices, colour_indices)
        ranged("fc", faces, 500, ' -type "polyFaces"', len(mesh.faces))
        for attribute, label, block in (
            ("cd", "Edge", mesh.edge_creases),
            ("cvd", "Vertex", mesh.vertex_creases),
        ):
            statements.append(_component_data(words, attribute, label, block))
        pins: list[geo.ComponentData | None] = list(mesh.pins)
        for index in range(max(len(uv_indices), 1)):
            block = pins[index] if index < len(pins) else None
            statements.append(_component_data(words, f"pd[{index}]", "UV", block))
        statements.append(_component_data(words, "hfd", "Face", mesh.invisible_faces))
        return statements


def _set_indices(group: GroupChunk) -> dict[str, dict[str, int]]:
    """UV and colour set names of a mesh by their `uvst` and `clst` index."""
    found: dict[str, dict[str, int]] = {"uvst": {}, "clst": {}}
    for chunk in group.chunks[1:]:
        if isinstance(chunk, Chunk) and chunk.tag == b"STR ":
            name, _, raw = sc.split_attribute(chunk.data)
            for attribute, leaf in (("uvst", "uvsn"), ("clst", "clsn")):
                if name.startswith(attribute + "[") and name.endswith("]." + leaf):
                    index = int(name[len(attribute) + 1 : name.index("]")])
                    found[attribute][sc.decode_string(raw)] = index
    return found


def _component_data(
    words: list[str], attribute: str, label: str, block: geo.ComponentData | None
) -> str:
    target = quote(f".{attribute}")
    value = component_data_words(label, block)
    return " ".join(words + [target, '-type "dataPolyComponent"', value])
