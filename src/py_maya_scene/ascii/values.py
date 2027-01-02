"""Typed `setAttr` values, read from the words of a `.ma` statement into
what `.mb` stores, and written back as the words Maya writes. Lengths are in
centimetres in the stored values, `linear` is centimetres per scene unit."""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Sequence

from ..attribute_paths import index_text
from ..binary import geometry as geo
from ..binary import scene_chunks as sc
from ..binary.plugin_data import STRAND_WIDTHS, StrandChannel, StrandData
from ..mel import bare_word, float_literal, number, number_literal, quote
from ..units import scene_value

# The numbers Maya writes in one statement of a long list
NUMBERS_PER_STATEMENT = 500

if TYPE_CHECKING:
    from .document import Document

# Reference edit kind > the strings Maya writes as bare words before 2024, by position
_BARE_EDIT_STRINGS = {1: (0,)}
# Component data sections of a Maya 2022 mesh value > its index word and kind
_MESH_BLOCKS = {
    '"creaseEdges"': ('"e"', 2),
    '"creaseVerts"': ('"v"', 3),
    '"holeFaces"': ('"f"', 1),
}


class Words:
    """The words of a value, read in turn. `ValueError` past the last word,
    and for a count below 0 or beyond the words left."""

    def __init__(self, texts: list[str], what: str) -> None:
        self.texts = texts
        self.what = what
        self.position = 0

    def at_end(self) -> bool:
        return self.position >= len(self.texts)

    def take(self, count: int) -> list[str]:
        if count < 0 or self.position + count > len(self.texts):
            raise ValueError(f"{self.what} cut short")
        texts = self.texts[self.position : self.position + count]
        self.position += count
        return texts

    def word(self) -> str:
        if self.position >= len(self.texts):
            raise ValueError(f"{self.what} cut short")
        text = self.texts[self.position]
        self.position += 1
        return text

    def next_is(self, keyword: str) -> bool:
        return not self.at_end() and self.texts[self.position] == keyword

    def expect(self, keyword: str) -> None:
        if self.at_end() or self.word() != keyword:
            raise ValueError(f"{self.what} without {keyword}")

    def integer(self) -> int:
        return int(self.word())

    def boolean(self) -> bool:
        word = self.word()
        if word not in ("yes", "no"):
            raise ValueError(f"{self.what} with {word} for yes or no")
        return word == "yes"

    def count(self, size: int = 1) -> int:
        """A count of items of `size` words each, which must all follow."""
        count = self.integer()
        if count < 0 or self.position + count * size > len(self.texts):
            raise ValueError(f"{self.what} with a count of {count}")
        return count

    def integers(self, count: int) -> list[int]:
        return [int(t) for t in self.take(count)]

    def numbers(self, count: int) -> list[float]:
        return [number(t) for t in self.take(count)]

    def counted(self, size: int = 1) -> list[float]:
        """A count, then that many groups of `size` numbers."""
        return self.numbers(size * self.count(size))

    def end(self) -> None:
        if not self.at_end():
            raise ValueError(f"{self.what} with words left over")


# Strings


def read_strings(document: Document, texts: list[str]) -> list[str]:
    """A count then that many strings, or Maya 2022's `{"alias","attribute"}`."""
    if texts[:1] == ["{"]:
        return [document.read(t) for t in texts if t.startswith('"')]
    # Maya 2022 also writes an empty component list with no count
    if not texts:
        return []
    words = Words(texts, "string list")
    strings = [document.read(t) for t in words.take(words.count())]
    words.end()
    return strings


def strings_words(strings: list[str], braces: bool = False) -> str:
    if braces:
        return "{" + ",".join(quote(t) for t in strings) + "}"
    return " ".join([str(len(strings))] + [quote(t) for t in strings])


def array_words(value_type: str, data: Sequence[float | tuple[float, ...]]) -> str:
    """The words of an array of numbers, vectors, points or matrices, its
    count first."""
    numbers: list[float] = []
    for item in data:
        numbers += list(item) if isinstance(item, tuple) else [item]
    if value_type == "Int32Array":
        texts = [str(int(n)) for n in numbers]
    elif value_type == "floatArray":
        texts = [float_literal(n) for n in numbers]
    else:
        texts = [number_literal(n) for n in numbers]
    return " ".join([str(len(data))] + texts)


# Matrices


def read_matrix(texts: list[str]) -> sc.DataValue:
    """16 numbers, or `"xform"` then the 37 parts of a transform."""
    if texts[:1] == ['"xform"']:
        if len(texts) != 38:
            raise ValueError(f"xform matrix of {len(texts) - 1} numbers")
        return sc.xform_from_numbers([number(t) for t in texts[1:]])
    if len(texts) != 16:
        raise ValueError(f"matrix of {len(texts)} numbers")
    return [number(t) for t in texts]


def matrix_words(value: sc.DataValue) -> str:
    if isinstance(value, sc.Xform):
        texts = [number_literal(n) for n in sc.xform_numbers(value)]
        compensate = " yes" if value.segment_scale_compensate else " no"
        return '"xform" ' + " ".join(texts) + compensate
    assert isinstance(value, list)
    return " ".join(number_literal(n) for n in value if isinstance(n, float))


# Arrays


def read_array(texts: list[str], size: int) -> list[float]:
    """A count of elements, then `size` numbers per element."""
    if not texts:
        return []
    words = Words(texts, "array")
    values = words.counted(size)
    words.end()
    return values


def _int64(low: int, high: int, where: str) -> int:
    """The number of two 32-bit halves. Maya reads the low half as a signed
    number, which sets every bit of the high half when its top bit is set."""
    if low & 0x80000000 and high != 0xFFFFFFFF:
        raise ValueError(
            f"Int64Array halves {low} {high} Maya reads otherwise in {where}"
        )
    value = high << 32 | low
    return value - (1 << 64) if value >> 63 else value


def read_int64s(texts: list[str], where: str) -> list[int]:
    """A count of 32-bit halves, then the low and high half of each number."""
    words = Words(texts, f"Int64Array in {where}")
    halves = words.integers(words.count())
    words.end()
    if len(halves) % 2:
        raise ValueError(f"Int64Array of {len(halves)} halves in {where}")
    values = []
    for half in halves:
        if not -(1 << 31) <= half < 1 << 32:
            raise ValueError(f"Int64Array half {half} in {where}")
    for low, high in zip(halves[::2], halves[1::2]):
        values.append(_int64(low & 0xFFFFFFFF, high & 0xFFFFFFFF, where))
    return values


def int64_words(values: list[int], where: str) -> str:
    """Int64Array numbers as Maya writes them, unsigned halves."""
    texts = [str(2 * len(values))]
    for value in values:
        low, high = value & 0xFFFFFFFF, value >> 32 & 0xFFFFFFFF
        _int64(low, high, where)
        texts += [str(low), str(high)]
    return " ".join(texts)


# Sparse lists, a multi child under a multi range with no `-type` (`wl[0:13].w`)


def read_sparse(texts: list[str]) -> list[list[tuple[int, float]]]:
    """Per element of the range, a count then that many index and value pairs."""
    words = Words(texts, "sparse list")
    elements = []
    while not words.at_end():
        pairs = []
        for _ in range(words.count(2)):
            index = words.integer()
            pairs.append((index, number(words.word())))
        elements.append(pairs)
    return elements


def sparse_words(
    elements: list[list[tuple[int, float]]], literal: Callable[[float], str]
) -> str:
    texts = []
    for pairs in elements:
        texts.append(str(len(pairs)))
        for index, value in pairs:
            texts += [str(index), literal(value)]
    return " ".join(texts)


# Reference edits


def read_edits(
    document: Document, texts: list[str]
) -> tuple[sc.ReferenceEdits, list[tuple[int, bool]]]:
    """Reference edits, and the position of each string with whether it is quoted.

    `.ma` writes the groups of both sections in one list, without counts. The
    first section names each reference node once, so the second starts with
    the first node named again. With no node named twice the first section
    ends with the owner's own group. Maya 2018 to 2022 write the node of an
    addAttr edit as a bare word (`1 |grp|ns:node "note" ...`).
    """
    words = Words(texts, "reference edits")
    slots: list[tuple[int, bool]] = []

    def string() -> str:
        position = words.position
        text = words.word()
        slots.append((position, text.startswith('"')))
        return document.read(text)

    owner = string()
    groups: list[tuple[str, list[sc.ReferenceEdit]]] = []
    while not words.at_end():
        node = string()
        edits = []
        for _ in range(words.count()):
            kind = words.integer()
            side = words.integer() if kind == 5 else None
            strings = [string() for _ in sc.edit_roles(kind, side)]
            edits.append(sc.ReferenceEdit(kind, side, strings))
        groups.append((node, edits))
    split = next((i + 1 for i, (node, _) in enumerate(groups) if node == owner), 0)
    seen = set()
    for position, (node, _) in enumerate(groups):
        if node in seen:
            split = position
            break
        seen.add(node)
    return sc.ReferenceEdits(owner, [groups[:split], groups[split:]]), slots


def edits_words(edits: sc.ReferenceEdits, version: str) -> str:
    """Reference edits as Maya `version` writes them."""
    words = [quote(edits.owner)]
    for section in edits.sections:
        for node, node_edits in section:
            words += [quote(node), str(len(node_edits))]
            for edit in node_edits:
                words.append(str(edit.kind))
                if edit.side is not None:
                    words.append(str(edit.side))
                bare: tuple[int, ...] = ()
                if version[:4] < "2024":
                    bare = _BARE_EDIT_STRINGS.get(edit.kind, ())
                for position, text in enumerate(edit.strings):
                    words.append(bare_word(text) if position in bare else quote(text))
    return " ".join(words)


# NURBS curves, surfaces and lattices


def _points(
    numbers: list[float], size: int, dimension: int, linear: float
) -> list[float]:
    """Control points in centimetres, weights as they are."""
    points = []
    for start in range(0, len(numbers), size):
        point = numbers[start : start + size]
        points += [v * linear for v in point[:dimension]] + point[dimension:]
    return points


def _point_words(
    points: list[float], size: int, dimension: int, linear: float
) -> list[str]:
    """Control points in the scene's linear unit, weights as they are."""
    texts: list[str] = []
    for start in range(0, len(points), size):
        point = points[start : start + size]
        for v in point[:dimension]:
            texts.append(number_literal(scene_value(v, "linear", linear)))
        texts += [number_literal(v) for v in point[dimension:]]
    return texts


def _read_curve(words: Words, linear: float) -> geo.NurbsCurve:
    degree, spans, form = words.integers(3)
    rational = words.boolean()
    dimension = words.integer()
    if dimension < 1:
        raise ValueError(f"{words.what} of dimension {dimension}")
    knots = words.counted()
    size = dimension + rational
    points = _points(words.counted(size), size, dimension, linear)
    return geo.NurbsCurve(degree, spans, form, rational, dimension, knots, points)


def read_curve(document: Document, texts: list[str], linear: float) -> geo.NurbsCurve:
    words = Words(texts, "nurbsCurve value")
    curve = _read_curve(words, linear)
    return curve._replace(sections=_read_tags(document, words))


def _read_tags(document: Document, words: Words) -> bytes:
    """The component tags a curve or a surface value ends with, if any."""
    if words.at_end():
        return b""
    words.expect('"gtag"')
    tags = _tags(document, words)
    words.end()
    return tags


def _tags(document: Document, words: Words) -> bytes:
    """What follows `"gtag"`, a count, then per tag its name, a count and
    its components."""
    tags = []
    for _ in range(words.count()):
        name = document.read(words.word())
        components = [document.read(words.word()) for _ in range(words.count())]
        tags.append((name, sc.encode_components(components, True)))
    return geo.encode_tags(tags)


def _tag_lines(sections: bytes) -> list[str]:
    """The `"gtag"` line of a geometry, then a line per tag."""
    tags = geo.decode_tags(sections)
    if not tags:
        return []
    lines = [f'"gtag" {len(tags)}']
    for name, raw in tags:
        components = sc.decode_components(raw)
        words = [quote(name), str(len(components))] + [quote(c) for c in components]
        lines.append(" ".join(words))
    return lines


def curve_words(curve: geo.NurbsCurve, linear: float) -> str:
    size = curve.dimension + curve.rational
    words = [str(curve.degree), str(curve.spans), str(curve.form)]
    words += ["yes" if curve.rational else "no", str(curve.dimension)]
    words += [str(len(curve.knots))] + [number_literal(k) for k in curve.knots]
    words.append(str(len(curve.points) // size))
    words += _point_words(curve.points, size, curve.dimension, linear)
    return " ".join(words + _tag_lines(curve.sections))


def read_surface(
    document: Document, texts: list[str], linear: float
) -> geo.NurbsSurface:
    """A surface with no trim face, `.ma` gives them as `tf[n]` statements."""
    words = Words(texts, "nurbsSurface value")
    degree_u, degree_v, form_u, form_v = words.integers(4)
    rational = words.boolean()
    knots_u = words.counted()
    knots_v = words.counted()
    points = _points(words.counted(3 + rational), 3 + rational, 3, linear)
    sections = _read_tags(document, words)
    return geo.NurbsSurface(
        degree_u,
        degree_v,
        len(knots_u) - 2 * degree_u + 1,
        len(knots_v) - 2 * degree_v + 1,
        form_u,
        form_v,
        rational,
        3,
        knots_u,
        knots_v,
        points,
        b"N",
        sections,
    )


def surface_words(surface: geo.NurbsSurface, linear: float) -> str:
    """A surface without its trim faces."""
    size = surface.dimension + surface.rational
    words = [str(surface.degree_u), str(surface.degree_v)]
    words += [str(surface.form_u), str(surface.form_v)]
    words.append("yes" if surface.rational else "no")
    for knots in (surface.knots_u, surface.knots_v):
        words += [str(len(knots))] + [number_literal(k) for k in knots]
    words.append(str(len(surface.points) // size))
    words += _point_words(surface.points, size, surface.dimension, linear)
    return " ".join(words + _tag_lines(surface.sections))


def read_trim_face(texts: list[str], linear: float) -> geo.TrimFace:
    """A `tf[n]` value of a trimmed surface. Maya writes the points of the
    curves in UV space in the scene's linear unit too."""
    words = Words(texts, "nurbsTrimface value")
    flipped = words.boolean()
    boundaries = []
    for _ in range(words.count()):
        kind = words.integer()
        count = words.count()
        edge_numbers = words.integers(count)
        edges = []
        for _ in range(count):
            curves = [_read_curve(words, linear) for _ in range(words.count())]
            numbers = (number(words.word()), words.integer(), words.integer())
            uv_curves = [_read_curve(words, linear) for _ in range(words.count())]
            uv_numbers = (words.integer(), number(words.word()))
            edges.append(geo.TrimEdge(curves, numbers, uv_curves, uv_numbers))
        boundaries.append(geo.TrimBoundary(kind, edge_numbers, edges))
    words.end()
    return geo.TrimFace(flipped, boundaries)


def trim_face_words(face: geo.TrimFace, linear: float) -> str:
    words = ["yes" if face.flipped else "no", str(len(face.boundaries))]
    for boundary in face.boundaries:
        words += [str(boundary.kind), str(len(boundary.edges))]
        words += [str(n) for n in boundary.edge_numbers]
        for edge in boundary.edges:
            words.append(str(len(edge.curves)))
            words += [curve_words(curve, linear) for curve in edge.curves]
            value, first, second = edge.numbers
            words += [number_literal(value), str(first), str(second)]
            words.append(str(len(edge.uv_curves)))
            words += [curve_words(curve, linear) for curve in edge.uv_curves]
            first, value = edge.uv_numbers
            words += [str(first), number_literal(value)]
    return " ".join(words)


def read_lattice(texts: list[str]) -> geo.Lattice:
    words = Words(texts, "lattice value")
    s, t, u = words.integers(3)
    coordinates = words.counted(3)
    words.end()
    points: list[float] = []
    for start in range(0, len(coordinates), 3):
        points += coordinates[start : start + 3] + [1.0]
    return geo.Lattice((s, t, u), points)


def lattice_words(lattice: geo.Lattice) -> str:
    points = []
    for start in range(0, len(lattice.points), 4):
        points += [number_literal(v) for v in lattice.points[start : start + 3]]
    words = [str(d) for d in lattice.divisions] + [str(len(points) // 3)]
    return " ".join(words + points)


# Plugin data


def read_strand_data(document: Document, texts: list[str]) -> StrandData:
    """A format word, the groom's name and a channel count, then per channel
    its name, kind, flag, item count and numbers, all bare words."""
    words = Words(texts, "strand data")
    format_word = document.read(words.word())
    name = document.read(words.word())
    channels = []
    # A channel takes 4 words at least
    for _ in range(words.count(4)):
        channel = document.read(words.word())
        kind = words.integer()
        flag = words.integer()
        if kind not in STRAND_WIDTHS:
            raise ValueError(f"strand channel {channel} of kind {kind}")
        size = STRAND_WIDTHS[kind] * words.count(STRAND_WIDTHS[kind])
        values: Sequence[float]
        if kind == 0:
            values = words.integers(size)
        else:
            values = [float(t) for t in words.take(size)]
        channels.append(StrandChannel(channel, kind, flag, values))
    words.end()
    return StrandData(format_word, name, channels)


def strand_data_words(data: StrandData) -> str:
    """Floats with 6 significant digits, as Yeti writes them."""
    words = [bare_word(data.format), bare_word(data.name), str(len(data.channels))]
    for channel in data.channels:
        items = len(channel.values) // STRAND_WIDTHS[channel.kind]
        words += [
            bare_word(channel.name),
            str(channel.kind),
            str(channel.flag),
            str(items),
        ]
        if channel.kind == 0:
            words += [str(v) for v in channel.values]
        else:
            words += [f"{v:g}" for v in channel.values]
    return " ".join(words)


# Mesh faces, as `.mb` and `polyFaces` store them


def face_words(loops: list[list[int]]) -> list[int]:
    """The `MESH` words of a face from the edges of its loops, edges used in
    reverse written `-1 - index`."""
    words: list[int] = []
    for loop in loops:
        for edge in loop:
            words.append((-1 - edge) | geo.REVERSED if edge < 0 else edge)
        if loop:
            words[-1] |= geo.LOOP_END
    if words:
        words[-1] |= geo.FACE_END
    return words


def face_loops(mesh: geo.Mesh) -> list[list[list[int]]]:
    """The edges of each loop of each face, edges used in reverse as `-1 - index`."""
    faces: list[list[list[int]]] = []
    face: list[list[int]] = []
    loop: list[int] = []
    for word in mesh.faces:
        edge = word & geo.EDGE_INDEX
        loop.append(-1 - edge if word & geo.REVERSED else edge)
        if word & geo.LOOP_END:
            face.append(loop)
            loop = []
        if word & geo.FACE_END:
            faces.append(face)
            face = []
    return faces


def read_poly_faces(
    texts: list[str], uv_order: list[int], colour_order: list[int]
) -> tuple[list[int], list[list[int]], list[list[int]]]:
    """Face words and per set UV and colour indices from `polyFaces` words,
    the sets in the order of their `uvst` and `clst` indices."""
    uv_position = {index: p for p, index in enumerate(uv_order)}
    colour_position = {index: p for p, index in enumerate(colour_order)}
    faces: list[int] = []
    uv_ids: list[list[int]] = [[] for _ in uv_order]
    colour_ids: list[list[int]] = [[] for _ in colour_order]
    # Loops of the face being read, edges, then UV and colour ids by set position
    loops: list[tuple[list[int], dict[int, list[int]], dict[int, list[int]]]] = []

    def close_face() -> None:
        faces.extend(face_words([edges for edges, _, _ in loops]))
        for edges, uvs, colours in loops:
            for position, ids in enumerate(uv_ids):
                ids += uvs.get(position, [-1] * len(edges))
            for position, ids in enumerate(colour_ids):
                ids += colours.get(position, [-1] * len(edges))
        loops.clear()

    words = Words(texts, "polyFaces value")
    while not words.at_end():
        word = words.word()
        if word in ("f", "h"):
            if word == "f" and loops:
                close_face()
            edges = words.integers(words.count())
            loops.append((edges, {}, {}))
        elif word in ("mu", "mc"):
            index = words.integer()
            ids = words.integers(words.count())
            positions = uv_position if word == "mu" else colour_position
            if index not in positions or not loops:
                raise ValueError(f"polyFaces {word} {index} with no such set")
            if len(ids) != len(loops[-1][0]):
                raise ValueError(f"polyFaces {word} with {len(ids)} ids for a loop")
            loops[-1][1 if word == "mu" else 2][positions[index]] = ids
        else:
            raise NotImplementedError(f"polyFaces {word}")
    if loops:
        close_face()
    return faces, uv_ids, colour_ids


def poly_faces_words(
    mesh: geo.Mesh, uv_indices: list[int | None], colour_indices: list[int | None]
) -> list[list[str]]:
    """The `polyFaces` words of each face, `f` and `h` loops of edges, each
    followed by its `mu` UV and `mc` colour indices."""
    set_ids = (
        ([s[2] for s in mesh.uv_sets], uv_indices, "mu"),
        ([s[3] for s in mesh.colour_sets], colour_indices, "mc"),
    )
    faces: list[list[str]] = []
    corner = 0
    for loops in face_loops(mesh):
        face: list[str] = []
        for loop in loops:
            face += ["h" if face else "f", str(len(loop))] + [str(e) for e in loop]
            for sets, indices, tag in set_ids:
                for ids, index in zip(sets, indices):
                    part = ids[corner : corner + len(loop)]
                    if any(i >= 0 for i in part):
                        face += [tag, str(index), str(len(loop))]
                        face += [str(i) for i in part]
            corner += len(loop)
        faces.append(face)
    return faces


# Per component data of a mesh, `dataPolyComponent`


def read_component_data(texts: list[str], kind: int) -> geo.ComponentData | None:
    """`Index_Data <component> <count>`, then index and value pairs, or
    indices alone for faces. None when it holds no component."""
    words = Words(texts, "dataPolyComponent value")
    words.take(2)
    indices: list[int] = []
    values: list[float] | None = None
    if kind == 1:
        indices = words.integers(words.count())
    else:
        values = []
        for _ in range(words.count(2)):
            indices.append(words.integer())
            values.append(number(words.word()))
    words.end()
    return geo.ComponentData(kind, indices, values) if indices else None


def component_data_words(label: str, block: geo.ComponentData | None) -> str:
    texts = ["Index_Data", label]
    if block is None:
        texts.append("0")
    else:
        texts.append(str(len(block.indices)))
        if block.values is None:
            texts += [str(i) for i in block.indices]
        else:
            for index, value in zip(block.indices, block.values):
                texts += [str(index), float_literal(value)]
    return " ".join(texts)


# Mesh values, `-type "mesh"` on attributes other than a mesh shape's own


def read_mesh(
    document: Document, texts: list[str], linear: float, where: str
) -> geo.Mesh:
    """A `mesh` value in either grammar."""
    return _MeshValue(document, texts, where).read(linear)


def mesh_words(mesh: geo.Mesh, linear: float, version: str, where: str) -> str:
    """A `mesh` value in the grammar of Maya `version`."""
    if version[:4] < "2022":
        return _old_mesh_words(mesh, linear, where)
    return _mesh_words(mesh, linear, where)


class _MeshValue(Words):
    """A `-type "mesh"` value. Maya 2022 and later write `"verts"`,
    `"edges"` and `"faces"` then named sections, older versions `"v"`,
    `"vt"` and `"e"` then a `"face"` with its `"l"` and `"lt"` per face,
    with no `"vt"` and no `"lt"` when the mesh has no UV set."""

    def __init__(self, document: Document, texts: list[str], where: str) -> None:
        super().__init__(texts, f"mesh value in {where}")
        self.document = document
        self.where = where

    def string(self) -> str:
        return self.document.read(self.word())

    def read(self, linear: float) -> geo.Mesh:
        if self.next_is('"v"'):
            return self.read_old(linear)
        self.expect('"verts"')
        points = [v * linear for v in self.counted(3)]
        self.expect('"edges"')
        edges = []
        for _ in range(self.count(3)):
            first, second, smooth = self.integers(3)
            edges += [first if smooth else first | geo.HARD, second]
        faces = []
        # Maya leaves the faces out of an empty mesh
        if self.next_is('"faces"'):
            self.word()
            for _ in range(self.count()):
                faces += face_words([self.integers(self.count())])
        if self.position < len(self.texts) and self.texts[self.position][0] != '"':
            # Maya writes the holes of a face after it, but reads them as faces
            raise NotImplementedError(f"mesh value with holes in {self.where}")
        normals: list[float] = []
        current_uv = 0
        current_colour = 0
        uv_sets: list[geo.UVSet] = []
        colour_sets: list[geo.ColourSet] = []
        blocks: dict[str, geo.ComponentData] = {}
        pins = []
        sections = b""
        while self.position < len(self.texts):
            keyword = self.word()
            if keyword == '"normals"':
                normals = self.counted(3)
            elif keyword == '"uvMaps"':
                count = self.count()
                current_uv = self.integer()
                for _ in range(count):
                    self.expect('"mi"')
                    name = self.string()
                    self.expect('"uv"')
                    uvs = self.counted(2)
                    uv_sets.append((name, uvs, self.face_vertices(uvs, len(faces))))
            elif keyword == '"colorMaps"':
                count = self.count()
                current_colour = self.integer()
                for _ in range(count):
                    self.expect('"mi"')
                    name = self.string()
                    self.expect('"cc"')
                    colours = self.counted(4)
                    ids = self.face_vertices(colours, len(faces))
                    # Maya loads every set as RGBA
                    colour_sets.append((name, 4, colours, ids))
            elif keyword in _MESH_BLOCKS:
                index_word, kind = _MESH_BLOCKS[keyword]
                self.layout(1, kind)
                self.expect(index_word)
                indices = self.integers(self.count())
                values = None
                if kind != 1:
                    self.expect('"cr"')
                    values = self.counted()
                blocks[keyword] = geo.ComponentData(kind, indices, values)
            elif keyword == '"pinUVs"':
                count = self.count()
                self.layout(None, 2)
                for _ in range(count):
                    if self.next_is('"mi"'):
                        # Maya loads the blocks onto the sets in turn, whatever set they name
                        self.take(2)
                    self.expect('"uv"')
                    indices = self.integers(self.count())
                    self.expect('"pin"')
                    pins.append(geo.ComponentData(2, indices, self.counted()))
            elif keyword == '"gtag"':
                sections = _tags(self.document, self)
            else:
                raise NotImplementedError(f"mesh value word {keyword} in {self.where}")
        return geo.Mesh(
            points,
            edges,
            faces,
            normals,
            # Maya sets it when it reads normals from `.ma`
            1 if normals else 0,
            current_uv,
            uv_sets,
            current_colour if colour_sets else 0,
            colour_sets,
            blocks.get('"creaseEdges"'),
            blocks.get('"creaseVerts"'),
            blocks.get('"holeFaces"'),
            pins,
            sections,
        )

    def face_vertices(self, values: list[float], corners: int) -> list[int]:
        """The `"fv"` indices after UVs or colours, which Maya leaves out when
        there are none."""
        if not values and not self.next_is('"fv"'):
            return []
        self.expect('"fv"')
        ids = self.integers(self.count())
        if len(ids) != corners:
            raise ValueError(
                f"mesh value with {len(ids)} of {corners} face vertices in {self.where}"
            )
        return ids

    def layout(self, count: int | None, kind: int) -> None:
        """The words after a component data keyword, a block count then 1 and the kind."""
        first = self.integer() if count is not None else count
        if first != count or self.integers(2) != [1, kind]:
            raise ValueError(f"unexpected mesh component data layout in {self.where}")

    def read_old(self, linear: float) -> geo.Mesh:
        self.expect('"v"')
        points = [v * linear for v in self.counted(3)]
        if self.next_is('"vn"'):
            self.word()
            if self.counted(3):
                raise NotImplementedError(f"mesh value vn normals in {self.where}")
        uvs = None
        if self.next_is('"vt"'):
            self.word()
            uvs = self.counted(2)
        self.expect('"e"')
        edges = []
        for _ in range(self.count(3)):
            first, second = self.integers(2)
            smooth = self.word()
            if smooth not in ('"smooth"', '"hard"'):
                raise ValueError(f"mesh value edge {smooth} in {self.where}")
            edges += [first if smooth == '"smooth"' else first | geo.HARD, second]
        faces: list[int] = []
        ids: list[int] = []
        while self.position < len(self.texts):
            self.expect('"face"')
            self.expect('"l"')
            faces += face_words([self.integers(self.count())])
            if uvs is None:
                continue
            self.expect('"lt"')
            ids += self.integers(self.count())
            if len(ids) != len(faces):
                raise ValueError(
                    f"mesh value lt of another size than l in {self.where}"
                )
        uv_sets: list[geo.UVSet] = [] if uvs is None else [("map1", uvs, ids)]
        return geo.Mesh(
            points, edges, faces, [], 0, 0, uv_sets, 0, [],
            None, None, None, [], b"",
        )  # fmt: skip


def _wrapped(words: list[str], values: list[str]) -> list[str]:
    """`words` then `values`, twelve values a line."""
    lines = []
    for start in range(0, max(len(values), 1), 12):
        lines.append(" ".join(words + values[start : start + 12]))
        words = []
    return lines


def _mesh_words(mesh: geo.Mesh, linear: float, where: str) -> str:
    """A `mesh` value as Maya 2022 and later write it, with no holes since
    Maya reads one loop per face. The colour set representation and the
    normals flag are not written."""
    lines = _wrapped(
        ['"verts"', str(len(mesh.points) // 3)],
        [float_literal(v / linear) for v in mesh.points],
    )
    edges = []
    for i in range(0, len(mesh.edges), 2):
        first = mesh.edges[i]
        edges += [str(first & ~geo.HARD), str(mesh.edges[i + 1])]
        edges.append("0" if first & geo.HARD else "1")
    lines += _wrapped(['"edges"', str(len(mesh.edges) // 2)], edges)
    loops_of_faces = face_loops(mesh)
    faces = []
    for loops in loops_of_faces:
        if len(loops) != 1:
            raise ValueError(f"mesh value with holes in {where}")
        faces += [str(len(loops[0]))] + [str(e) for e in loops[0]]
    if loops_of_faces:
        lines += _wrapped(['"faces"', str(len(loops_of_faces))], faces)
    if mesh.normals:
        normals = [float_literal(v) for v in mesh.normals]
        lines += _wrapped(['"normals"', str(len(mesh.normals) // 3)], normals)
    for keyword, current, sets, size in (
        ('"uvMaps"', mesh.current_uv, mesh.uv_sets, 2),
        ('"colorMaps"', mesh.current_colour, mesh.colour_sets, 4),
    ):
        if not sets:
            continue
        lines.append(f"{keyword} {len(sets)} {current}")
        for item in sets:
            values, ids = item[-2], item[-1]
            lines.append(f'"mi" {quote(item[0])}')
            word = '"uv"' if size == 2 else '"cc"'
            literals = [float_literal(v) for v in values]
            lines += _wrapped([word, str(len(values) // size)], literals)
            if values:
                lines += _wrapped(['"fv"', str(len(ids))], [str(i) for i in ids])
    for keyword, word, block in (
        ('"creaseEdges"', '"e"', mesh.edge_creases),
        ('"creaseVerts"', '"v"', mesh.vertex_creases),
        ('"holeFaces"', '"f"', mesh.invisible_faces),
    ):
        if block is None:
            continue
        lines.append(f"{keyword} 1 1 {block.kind}")
        indices = [str(i) for i in block.indices]
        lines += _wrapped([word, str(len(indices))], indices)
        if block.values is not None:
            literals = [float_literal(v) for v in block.values]
            lines += _wrapped(['"cr"', str(len(literals))], literals)
    if mesh.pins:
        lines.append(f'"pinUVs" {len(mesh.pins)} 1 2')
        for position, block in enumerate(mesh.pins):
            if position:
                lines.append(f'"mi"  {position}')
            assert block.values is not None
            indices = [str(i) for i in block.indices]
            lines += _wrapped(['"uv"', str(len(indices))], indices)
            literals = [float_literal(v) for v in block.values]
            lines += _wrapped(['"pin"', str(len(literals))], literals)
    tags = _tag_lines(mesh.sections)
    if tags:
        lines += ["", *tags]
    return " \n" + "\n".join("\t\t" + line if line else line for line in lines)


def _old_mesh_words(mesh: geo.Mesh, linear: float, where: str) -> str:
    """A `mesh` value as Maya writes it before Maya 2022, which holds the
    points, at most one UV set, the edges and faces of one loop."""
    loops_of_faces = face_loops(mesh)
    uv_set = mesh.uv_sets[0] if mesh.uv_sets else None
    if (
        mesh.normals
        or mesh.colour_sets
        or len(mesh.uv_sets) > 1
        or mesh.edge_creases is not None
        or mesh.vertex_creases is not None
        or mesh.invisible_faces is not None
        or mesh.pins
        or mesh.sections
        or any(len(loops) != 1 for loops in loops_of_faces)
        or (
            uv_set is not None
            and (
                uv_set[0] != "map1"
                or len(uv_set[2]) != len(mesh.faces)
                or min(uv_set[2], default=0) < 0
            )
        )
    ):
        raise NotImplementedError(f"mesh value of {where} beyond the pre-2022 grammar")
    lines = ["", "", f'\t\t"v"\t{len(mesh.points) // 3}']
    for i in range(0, len(mesh.points), 3):
        point = [float_literal(v / linear) for v in mesh.points[i : i + 3]]
        lines.append("\t\t" + "\t".join(point))
    if uv_set is not None:
        uvs = uv_set[1]
        lines += ["", f'\t\t"vt"\t{len(uvs) // 2}']
        for i in range(0, len(uvs), 2):
            lines.append("\t\t" + "\t".join(float_literal(v) for v in uvs[i : i + 2]))
    lines += ["", f'\t\t"e"\t{len(mesh.edges) // 2}']
    for i in range(0, len(mesh.edges), 2):
        first = mesh.edges[i]
        smooth = '"hard"' if first & geo.HARD else '"smooth"'
        lines.append(f"\t\t{first & ~geo.HARD}\t{mesh.edges[i + 1]}\t{smooth}")
    corner = 0
    for loops in loops_of_faces:
        loop = loops[0]
        lines += ["", '\t\t"face"']
        lines.append(
            "\t\t" + "\t".join(['"l"', str(len(loop))] + [str(e) for e in loop])
        )
        if uv_set is None:
            continue
        face_ids = uv_set[2][corner : corner + len(loop)]
        corner += len(loop)
        lines.append(
            "\t\t" + "\t".join(['"lt"', str(len(loop))] + [str(i) for i in face_ids])
        )
    return " \n" + "\n".join(lines) + "\t"


def mesh_statements(
    words: list[str],
    mesh: geo.Mesh,
    linear: float,
    uv_indices: list[int | None],
    colour_indices: list[int | None],
) -> list[str]:
    """The `vt`, `ed`, `n`, `fc`, `cd`, `cvd`, `pd` and `hfd` statements of a
    mesh shape's own mesh, in the order Maya writes them, each starting with
    `words`. Points in centimetres, written in `linear` units."""
    statements: list[str] = []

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
            target = quote(f".{attribute}{index_text(start, start + len(part) - 1)}")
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
    ranged("fc", faces, NUMBERS_PER_STATEMENT, ' -type "polyFaces"', len(mesh.faces))

    def component_data(
        attribute: str, label: str, block: geo.ComponentData | None
    ) -> str:
        target = quote(f".{attribute}")
        value = component_data_words(label, block)
        return " ".join(words + [target, '-type "dataPolyComponent"', value])

    statements.append(component_data("cd", "Edge", mesh.edge_creases))
    statements.append(component_data("cvd", "Vertex", mesh.vertex_creases))
    pins: list[geo.ComponentData | None] = list(mesh.pins)
    for index in range(max(len(uv_indices), 1)):
        block = pins[index] if index < len(pins) else None
        statements.append(component_data(f"pd[{index}]", "UV", block))
    statements.append(component_data("hfd", "Face", mesh.invisible_faces))
    return statements
