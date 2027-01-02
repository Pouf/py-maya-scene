"""Payload layouts of the geometry chunks `MESH`, `NRBC`, `NRBS` and `LATT`.

Decoders keep every field an encoder needs to rebuild the bytes. Layouts are
documented in `docs/file_format.md`.
"""

from __future__ import annotations

import struct
from collections import Counter
from typing import Any, List, NamedTuple, Tuple

from .scene_chunks import (
    Cursor,
    encode_string,
    encode_u32,
    float32_or_infinity,
    pack_numbers,
    read_components,
)

_U32 = struct.Struct(">I")

# Face word bits for an edge used in reverse, the end of a loop, the end of a face
REVERSED = 0x80000000
LOOP_END = 0x40000000
FACE_END = 0x20000000
EDGE_INDEX = 0x1FFFFFFF
# Edge word bit, on the first vertex of a hard edge
HARD = 0x80000000


def _counted(code: str, values: list[Any]) -> bytes:
    return _U32.pack(len(values)) + pack_numbers(code, values)


class ComponentData(NamedTuple):
    """One block of per-component data, edge or vertex creases, invisible
    faces or pinned UVs. `kind` is 2 for edges and UVs, 3 for vertices and 1
    for faces, which have no values."""

    kind: int
    indices: list[int]
    values: list[float] | None


# (name, u v floats, a UV index per face vertex)
UVSet = Tuple[str, List[float], List[int]]
# (name, representation 1 alpha 3 RGB 4 RGBA, R G B A floats, a colour index per face vertex)
ColourSet = Tuple[str, int, List[float], List[int]]


class Mesh(NamedTuple):
    """`MESH`, a mesh's geometry. Points in centimetres as 32-bit floats,
    2 words per edge, a word per face edge. `pins` has a block per UV set up
    to the first set without pins. `sections` are the trailing named sections
    (component tags), kept as stored. `normals_flag` follows the normals when
    there are any, its meaning is not known."""

    points: list[float]
    edges: list[int]
    faces: list[int]
    normals: list[float]
    normals_flag: int
    current_uv: int
    uv_sets: list[UVSet]
    current_colour: int
    colour_sets: list[ColourSet]
    edge_creases: ComponentData | None
    vertex_creases: ComponentData | None
    invisible_faces: ComponentData | None
    pins: list[ComponentData]
    sections: bytes


def _decode_block(cursor: Cursor) -> ComponentData | None:
    if not cursor.u32():
        return None
    if cursor.u32() != 1:
        raise ValueError("unexpected mesh component data layout")
    kind = cursor.u32()
    indices = cursor.array("I", cursor.u32())
    values = cursor.array("f", cursor.u32()) if kind != 1 else None
    return ComponentData(kind, indices, values)


def _encode_block(block: ComponentData | None) -> bytes:
    if block is None:
        return _U32.pack(0)
    parts = [_U32.pack(1), _U32.pack(1), _U32.pack(block.kind)]
    parts.append(_counted("I", block.indices))
    if block.values is not None:
        values = [float32_or_infinity(v) for v in block.values]
        parts.append(_counted("f", values))
    return b"".join(parts)


def _check_set(values: list[float], size: int, ids: list[int], corners: int) -> None:
    """Refuse a UV or colour set of partial items, or whose ids are not one
    per face corner."""
    if len(values) % size or len(ids) not in (0, corners):
        raise ValueError("mesh UV or colour set that does not match its faces")


def decode_mesh(value: bytes) -> Mesh:
    cursor = Cursor(value)
    points = cursor.array("f", cursor.u32())
    edges = cursor.array("I", cursor.u32())
    faces = cursor.array("I", cursor.u32())
    normals = cursor.array("f", cursor.u32())
    if len(points) % 3 or len(edges) % 2 or len(normals) % 3:
        raise ValueError("mesh with partial points, edges or normals")
    normals_flag = cursor.u32() if normals else 0
    count = cursor.u32()
    # A mesh value can have no UV set, a shape keeps `map1`. Maya then writes
    # no current set and no pin block
    current_uv = cursor.u32() if count else 0
    uv_sets = []
    for _ in range(count):
        name = cursor.string()
        uvs = cursor.array("f", cursor.u32())
        ids = cursor.array("i", cursor.u32())
        _check_set(uvs, 2, ids, len(faces))
        uv_sets.append((name, uvs, ids))
    count = cursor.u32()
    current_colour = cursor.u32() if count else 0
    colour_sets = []
    for _ in range(count):
        name = cursor.string()
        representation = cursor.u32()
        colours = cursor.array("f", cursor.u32())
        ids = cursor.array("i", cursor.u32())
        # Maya stores every set as RGBA
        _check_set(colours, 4, ids, len(faces))
        colour_sets.append((name, representation, colours, ids))
    blocks = [_decode_block(cursor) for _ in range(3)]
    pins = []
    for _ in range(len(uv_sets)):
        block = _decode_block(cursor)
        if block is None:
            break
        pins.append(block)
    return Mesh(
        points,
        edges,
        faces,
        normals,
        normals_flag,
        current_uv,
        uv_sets,
        current_colour,
        colour_sets,
        blocks[0],
        blocks[1],
        blocks[2],
        pins,
        value[cursor.pos :],
    )


def encode_mesh(mesh: Mesh) -> bytes:
    parts = [
        _counted("f", mesh.points),
        _counted("I", mesh.edges),
        _counted("I", mesh.faces),
        _counted("f", mesh.normals),
    ]
    if mesh.normals:
        parts.append(_U32.pack(mesh.normals_flag))
    parts.append(_U32.pack(len(mesh.uv_sets)))
    if mesh.uv_sets:
        parts.append(encode_u32(mesh.current_uv))
    for name, uvs, ids in mesh.uv_sets:
        parts += [encode_string(name), _counted("f", uvs), _counted("i", ids)]
    parts.append(_U32.pack(len(mesh.colour_sets)))
    if mesh.colour_sets:
        parts.append(encode_u32(mesh.current_colour))
    for name, representation, colours, ids in mesh.colour_sets:
        parts += [encode_string(name), encode_u32(representation)]
        parts += [_counted("f", colours), _counted("i", ids)]
    for block in (mesh.edge_creases, mesh.vertex_creases, mesh.invisible_faces):
        parts.append(_encode_block(block))
    # A block per UV set, a 0 after the last one when it comes before the last set
    slots = len(mesh.uv_sets)
    if len(mesh.pins) > slots:
        raise ValueError("more pin blocks than UV sets")
    parts += [_encode_block(block) for block in mesh.pins]
    if len(mesh.pins) < slots:
        parts.append(_U32.pack(0))
    parts.append(mesh.sections)
    return b"".join(parts)


def edges_of(mesh: Mesh) -> list[tuple[int, int]]:
    """The two vertices of each edge."""
    ends = mesh.edges
    return [(a & ~HARD, b) for a, b in zip(ends[::2], ends[1::2])]


def faces_of(mesh: Mesh) -> list[list[list[int]]]:
    """The vertices of each loop of each face, in the face's order."""
    edges = edges_of(mesh)
    faces: list[list[list[int]]] = []
    face: list[list[int]] = []
    loop: list[int] = []
    for word in mesh.faces:
        edge = word & EDGE_INDEX
        first, second = edges[edge]
        loop.append(second if word & REVERSED else first)
        if word & LOOP_END:
            face.append(loop)
            loop = []
        if word & FACE_END:
            faces.append(face)
            face = []
    return faces


def corners_of(mesh: Mesh) -> list[list[int]]:
    """The corners of each face, which UV and colour ids follow."""
    found = []
    corner = 0
    for loops in faces_of(mesh):
        size = sum(len(loop) for loop in loops)
        found.append(list(range(corner, corner + size)))
        corner += size
    return found


def border_edges(mesh: Mesh) -> set[int]:
    """The edges a single face walks, and once."""
    uses = Counter(word & EDGE_INDEX for word in mesh.faces)
    return {edge for edge, count in uses.items() if count == 1}


def decode_tags(sections: bytes) -> list[tuple[str, bytes]]:
    """The component tags in the named sections of a geometry, as
    `encode_tags` takes them."""
    if not sections:
        return []
    cursor = Cursor(sections)
    if cursor.string() != "gtag":
        raise ValueError("unknown geometry section")
    tags = []
    for _ in range(cursor.u32()):
        name = cursor.string()
        start = cursor.pos
        read_components(cursor)
        tags.append((name, sections[start : cursor.pos]))
    if cursor.pos != len(sections):
        raise ValueError("unexpected bytes after the component tags")
    return tags


def encode_tags(tags: list[tuple[str, bytes]]) -> bytes:
    """The `gtag` section of a geometry, with per component tag its name and
    a component list laid out like a `CMP#` value."""
    if not tags:
        return b""
    parts = [encode_string("gtag"), _U32.pack(len(tags))]
    for name, components in tags:
        parts += [encode_string(name), components]
    return b"".join(parts)


class NurbsCurve(NamedTuple):
    """`NRBC`, control points in centimetres, as many coordinates per point
    as the dimension, plus the weight when rational. Form 0 open, 1 closed,
    2 periodic. `sections` as in a `Mesh`."""

    degree: int
    spans: int
    form: int
    rational: bool
    dimension: int
    knots: list[float]
    points: list[float]
    sections: bytes = b""


def _read_flag(cursor: Cursor, what: str) -> bool:
    byte = cursor.array("B", 1)[0]
    if byte > 1:
        raise ValueError(f"{what} byte {byte}")
    return bool(byte)


def _read_curve(cursor: Cursor) -> NurbsCurve:
    degree, spans, form = cursor.u32(), cursor.u32(), cursor.u32()
    rational = _read_flag(cursor, "NURBS curve rational")
    dimension = cursor.u32()
    if not dimension:
        raise ValueError("NURBS curve of dimension 0")
    knots = cursor.array("d", cursor.u32())
    count = cursor.u32() * (dimension + rational)
    points = cursor.array("d", count)
    return NurbsCurve(degree, spans, form, rational, dimension, knots, points)


def decode_nurbs_curve(value: bytes) -> NurbsCurve:
    cursor = Cursor(value)
    curve = _read_curve(cursor)
    sections = value[cursor.pos :]
    decode_tags(sections)
    return curve._replace(sections=sections)


def encode_nurbs_curve(curve: NurbsCurve) -> bytes:
    size = curve.dimension + curve.rational
    return b"".join(
        (
            encode_u32(curve.degree),
            encode_u32(curve.spans),
            encode_u32(curve.form),
            bytes((curve.rational,)),
            encode_u32(curve.dimension),
            _counted("d", curve.knots),
            _U32.pack(len(curve.points) // size),
            struct.pack(f">{len(curve.points)}d", *curve.points),
            curve.sections,
        )
    )


class NurbsSurface(NamedTuple):
    """`NRBS`, degree, spans and form in u and v, control points in
    centimetres (x y z, plus the weight when rational). `trim` is `N` for an
    untrimmed surface, else `T` and the trim faces `decode_trim` reads.
    `sections` as in a `Mesh`."""

    degree_u: int
    degree_v: int
    spans_u: int
    spans_v: int
    form_u: int
    form_v: int
    rational: bool
    dimension: int
    knots_u: list[float]
    knots_v: list[float]
    points: list[float]
    trim: bytes
    sections: bytes = b""


def decode_nurbs_surface(value: bytes) -> NurbsSurface:
    cursor = Cursor(value)
    numbers = [cursor.u32() for _ in range(6)]
    rational = _read_flag(cursor, "NURBS surface rational")
    dimension = cursor.u32()
    if not dimension:
        raise ValueError("NURBS surface of dimension 0")
    knots_u = cursor.array("d", cursor.u32())
    knots_v = cursor.array("d", cursor.u32())
    count = cursor.u32() * (dimension + rational)
    points = cursor.array("d", count)
    start = cursor.pos
    _read_trim(cursor)
    trim, sections = value[start : cursor.pos], value[cursor.pos :]
    decode_tags(sections)
    degree_u, degree_v, spans_u, spans_v, form_u, form_v = numbers
    return NurbsSurface(
        degree_u,
        degree_v,
        spans_u,
        spans_v,
        form_u,
        form_v,
        rational,
        dimension,
        knots_u,
        knots_v,
        points,
        trim,
        sections,
    )


def encode_nurbs_surface(surface: NurbsSurface) -> bytes:
    size = surface.dimension + surface.rational
    head = (surface.degree_u, surface.degree_v, surface.spans_u, surface.spans_v)
    words = []
    for word in head + (surface.form_u, surface.form_v):
        words.append(encode_u32(word))
    return b"".join(
        (
            b"".join(words),
            bytes((surface.rational,)),
            encode_u32(surface.dimension),
            _counted("d", surface.knots_u),
            _counted("d", surface.knots_v),
            _U32.pack(len(surface.points) // size),
            struct.pack(f">{len(surface.points)}d", *surface.points),
            surface.trim,
            surface.sections,
        )
    )


class TrimEdge(NamedTuple):
    """An edge of a trim boundary, as curves in object space then as curves
    in the surface's UV space, each followed by numbers whose meaning is not
    known, a double, a u32 and an int32, then a u32 and a double."""

    curves: list[NurbsCurve]
    numbers: tuple[float, int, int]
    uv_curves: list[NurbsCurve]
    uv_numbers: tuple[int, float]


class TrimBoundary(NamedTuple):
    """`kind` 0 for the outer boundary of a face and 1 for a hole, then a
    number per edge whose meaning is not known."""

    kind: int
    edge_numbers: list[int]
    edges: list[TrimEdge]


class TrimFace(NamedTuple):
    """A region a trimmed surface keeps, `flipped` after a reverse."""

    flipped: bool
    boundaries: list[TrimBoundary]


def decode_trim(trim: bytes) -> list[TrimFace]:
    """The trim faces of a surface's `trim` bytes, none when untrimmed."""
    cursor = Cursor(trim)
    faces = _read_trim(cursor)
    if cursor.pos != len(trim):
        raise ValueError("unexpected bytes after the trim faces")
    return faces


def _read_trim(cursor: Cursor) -> list[TrimFace]:
    kind = cursor.take(1)
    if kind == b"N":
        return []
    if kind != b"T":
        raise ValueError("unexpected end of a NURBS surface")
    faces = []
    for _ in range(cursor.u32()):
        flipped = _read_flag(cursor, "trim face flipped")
        boundaries = []
        for _ in range(cursor.u32()):
            kind, count = cursor.u32(), cursor.u32()
            edge_numbers = cursor.array("I", count)
            edges = []
            for _ in range(count):
                curves = [_read_curve(cursor) for _ in range(cursor.u32())]
                numbers = (cursor.double(), cursor.u32(), cursor.array("i", 1)[0])
                uv_curves = [_read_curve(cursor) for _ in range(cursor.u32())]
                uv_numbers = (cursor.u32(), cursor.double())
                edges.append(TrimEdge(curves, numbers, uv_curves, uv_numbers))
            boundaries.append(TrimBoundary(kind, edge_numbers, edges))
        faces.append(TrimFace(flipped, boundaries))
    if not faces:
        raise ValueError("trimmed NURBS surface with no trim face")
    return faces


def encode_trim(faces: list[TrimFace]) -> bytes:
    if not faces:
        return b"N"
    parts = [b"T", encode_u32(len(faces))]
    for face in faces:
        parts += [bytes((face.flipped,)), encode_u32(len(face.boundaries))]
        for boundary in face.boundaries:
            parts += [encode_u32(boundary.kind), _counted("I", boundary.edge_numbers)]
            for edge in boundary.edges:
                parts.append(encode_u32(len(edge.curves)))
                parts += [encode_nurbs_curve(curve) for curve in edge.curves]
                number, first, second = edge.numbers
                parts += [pack_numbers("d", [number]), encode_u32(first)]
                parts.append(pack_numbers("i", [second]))
                parts.append(encode_u32(len(edge.uv_curves)))
                parts += [encode_nurbs_curve(curve) for curve in edge.uv_curves]
                first, number = edge.uv_numbers
                parts += [encode_u32(first), pack_numbers("d", [number])]
    return b"".join(parts)


class Lattice(NamedTuple):
    """`LATT`, division counts in s, t and u, then x y z and a weight of 1
    per point, in the lattice's normalised space."""

    divisions: tuple[int, int, int]
    points: list[float]


def decode_lattice(value: bytes) -> Lattice:
    cursor = Cursor(value)
    s, t, u = cursor.array("H", 3)
    if (len(value) - 6) % 8:
        raise ValueError(f"unexpected LATT size {len(value)}")
    points = cursor.array("d", (len(value) - 6) // 8)
    return Lattice((s, t, u), points)


def encode_lattice(lattice: Lattice) -> bytes:
    divisions = pack_numbers("H", lattice.divisions)
    return divisions + pack_numbers("d", lattice.points)
