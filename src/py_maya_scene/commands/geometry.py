"""The points and topology of shapes.

Points come from what a shape stores, its geometry and its tweaks. Maya
computes the points of a shape fed by another node, which is refused, but
history that keeps the topology (deformers, `groupParts`) leaves counts,
components and UVs to the original shape it starts from. The points deformers
give are worked out by `deformers.py`.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any, Iterable, NamedTuple, Sequence

from ..attribute_paths import parse_path, path_name, root_name
from ..binary import geometry as geo
from ..binary.scene_chunks import (
    decode_components,
    encode_components,
    float32_or_infinity,
)
from ..resolvers.file_attributes import type_chain
from .attributes import resolved
from .component_names import numbers_in, ranges
from .connections import instanced
from .creators import Created, created
from .deformers import (
    Rest,
    deform,
    matrix_into,
    target_moves,
)
from .nodes import _intermediate, is_a
from .nurbs import basis, bezier, blended, homogeneous, projected, repeats
from .primitives import Tag
from .transforms import (
    Point,
    inverse,
    point,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..storage.base import Geometry
    from .connections import Plug, Wiring
    from .deformers import Points
    from .names import Names

# The plug that feeds a shape's geometry, by shape type
_INPUTS = {
    "mesh": ("i", "inMesh"),
    "nurbsCurve": ("cr", "create"),
    "nurbsSurface": ("cr", "create"),
    "lattice": ("li", "latticeInput"),
}
# The plug a shape gives its geometry through, before its transform
_LOCAL = {"mesh": "o", "nurbsCurve": "l", "nurbsSurface": "l", "lattice": "lo"}
_GEOMETRY: dict[str, Any] = {
    "mesh": geo.Mesh,
    "nurbsCurve": geo.NurbsCurve,
    "nurbsSurface": geo.NurbsSurface,
}
# What names the points of a shape, by shape type
POINTS = {"mesh": "vtx", "nurbsCurve": "cv", "nurbsSurface": "cv", "lattice": "pt"}
# The tweaks a shape adds to the points it stores
TWEAKS = {"mesh": "pt", "nurbsCurve": "cp", "nurbsSurface": "cp", "lattice": "cp"}
# Nodes that keep the topology, by the plug their input geometry comes in,
# with the deformers
_KEEPING = {
    "groupParts": ("ig", "inputGeometry"),
    "transformGeometry": ("ig", "inputGeometry"),
    "polyTweak": ("ip", "inputPolymesh"),
}
# Deformers a new one can go after or before
DEFORMERS = (
    "skinCluster",
    "blendShape",
    "cluster",
    "deltaMush",
    "ffd",
    "nonLinear",
    "softMod",
    "tension",
    "wire",
)


def _keeping(node: Node) -> tuple[str, ...]:
    """The short and the long name of the plug the geometry a node changes
    the points of comes in, none for a node that may change the topology."""
    if is_a(node, "geometryFilter") and node.type != "historySwitch":
        return "ip", "input"
    return _KEEPING.get(node.type, ())


def geometry_into(wiring: Wiring, source: Plug) -> tuple[int, Plug] | None:
    """The connection that brings a node the geometry it gives through
    `source` once changed, its place and the plug it comes from."""
    node = source.node
    names = _keeping(node)
    if names[1] == "input":
        return wiring.into(node.attr(f"ip[{element(source)}].ig"))
    return wiring.into(node.attr(names[0]))


def _input(wiring: Wiring, node: Node, names: tuple[str, ...]) -> Any:
    """The plug that drives one of the node's plugs named `names`, or None."""
    for _, source, destination in wiring.entries(node):
        if destination.node is not node:
            continue
        base = root_name(destination.attribute)
        if base in names:
            return source
    return None


def geometry_input(shape: Node) -> tuple[str, ...]:
    """The short and the long name of the plug a shape takes its geometry
    from, none for another node."""
    kind = _shape_kind(shape)
    return () if kind is None else _INPUTS[kind]


def geometry_output(wiring: Wiring, shape: Node) -> str | None:
    """The plug a shape gives its geometry through, before its transform,
    None when nothing takes it."""
    kind = _shape_kind(shape)
    if kind is None:
        return None
    for _, source, _ in wiring.entries(shape):
        if source.node is shape and source.attribute == _LOCAL[kind]:
            return source.attribute
    return None


def has_history(wiring: Wiring, shape: Node) -> bool:
    """Whether another node makes the geometry of a shape."""
    return _input(wiring, shape, geometry_input(shape)) is not None


def _shape_type(node: Node) -> str:
    kind = _shape_kind(node)
    if kind is None:
        raise NotImplementedError(f"the geometry of {node.name}, a {node.type}")
    return kind


class History(NamedTuple):
    """The nodes that make the geometry of a shape, the last one first, with
    the plug they feed and what they make. `original` is the shape deformers
    take the geometry of, `creator` the node that makes the first geometry."""

    makers: list[Node]
    plug: Attribute
    created: Created
    creator: Node | None = None
    original: Node | None = None

    @property
    def rest(self) -> Node | None:
        """The original shape when it stores its geometry."""
        return self.original if self.creator is None else None


def history(wiring: Wiring, shape: Node) -> History | None:
    """What makes the geometry of a shape, None for a shape nothing makes,
    whatever drives its other plugs. Refused for a history that is more than
    a creator node and deformers this library computes."""
    kind = _shape_kind(shape)
    if kind is None:
        return None
    plug = shape.attr(_INPUTS[kind][0])
    found = wiring.into(plug)
    if found is None:
        return None
    _, source = found
    made = created(wiring, source.node)
    if made is not None and isinstance(made.geometry, _GEOMETRY.get(kind, ())):
        return History([source.node], plug, made, source.node)
    makers: list[Node] = []
    current = source.node
    while _keeping(current):
        makers.append(current)
        before = geometry_into(wiring, source)
        if before is None:
            break
        source = before[1]
        current = source.node
    made = created(wiring, current) if makers else None
    if made is not None and kind == "mesh" and isinstance(made.geometry, geo.Mesh):
        moved, _ = _given(wiring, found[1], shape)
        kept = Created(moved, made.tags)
        return History([*makers, current], plug, kept, current)
    if not makers or _shape_kind(current) != kind:
        raise NotImplementedError(f"the geometry of {shape.name}, which Maya computes")
    below = history(wiring, current)
    if below is not None and below.original is not None:
        raise NotImplementedError(f"the history of {current.name}, below deformers")
    geometry, _ = _given(wiring, found[1], shape)
    if isinstance(geometry, geo.Mesh) and geometry.normals:
        # Maya turns the normals the mesh was given too
        raise NotImplementedError(f"the geometry of {shape.name}, given normals")
    if below is None:
        kept = Created(geometry, [])
        return History(makers, plug, kept, None, current)
    own = own_tags(current)
    if own and not isinstance(geometry, geo.Lattice):
        held = geo.decode_tags(geometry.sections)
        held += [(name, encode_components(texts, grouped=True)) for name, texts in own]
        geometry = geometry._replace(sections=geo.encode_tags(sorted(held)))
    # Maya lists the tags by name
    kept = Created(geometry, sorted(below.created.tags + own))
    makers += below.makers
    return History(makers, plug, kept, below.creator, current)


def own_tags(shape: Node) -> list[tuple[str, list[str]]]:
    """The component tags in the attributes of a shape."""
    found = []
    if "gtag" in shape._specs():
        for index in shape.attr("gtag")._element_indices():
            name = shape.attr(f"gtag[{index}].gtagnm").value or ""
            found.append((name, shape.attr(f"gtag[{index}].gtagcmp").value or []))
    return found


# The mesh of a shape that nothing makes and that stores none
_NO_MESH = geo.Mesh([], [], [], [], 0, 0, [], 0, [], None, None, None, [], b"")


def _held(shape: Node) -> Geometry | None:
    """The geometry in the records of a shape."""
    found = shape._record.geometry()
    return _NO_MESH if found is None and shape.type == "mesh" else found


def stored(wiring: Wiring, node: Node) -> Geometry:
    """The geometry a shape stores, refused for one Maya computes."""
    if _shape_kind(node) is None:
        raise NotImplementedError(f"the geometry of {node.name}, a {node.type}")
    source = _input(wiring, node, geometry_input(node))
    if source is not None:
        given = source
        return wiring.once(node, "stored", lambda: _given(wiring, given, node)[0])
    found = wiring.kept(node, "geometry", lambda: _held(node))
    if found is None:
        raise NotImplementedError(f"the geometry of {node.name}, which the file lacks")
    return found


def _given(wiring: Wiring, source: Plug, taker: Node) -> tuple[Geometry, Node | None]:
    """The geometry a plug gives `taker`, with the shape it comes from, whose
    tags name parts of it, None for one a creator node made."""
    node = source.node
    if _shape_kind(node) is not None:
        return shaped(wiring, node), node
    made = created(wiring, node)
    if made is not None:
        return made.geometry, None
    names = _keeping(node)
    if not names:
        raise NotImplementedError(f"the geometry of {taker.name}, which Maya computes")
    index = element(source) if names[1] == "input" else 0
    before = geometry_into(wiring, source)
    if before is None:
        raise NotImplementedError(f"the geometry of {taker.name}, which Maya computes")
    found, shape = _given(wiring, before[1], taker)
    if node.type == "groupParts":
        return found, shape
    if node.type in ("transformGeometry", "polyTweak"):
        state = resolved(wiring, node.attr("nodeState"))
        if state in (1, 2):
            return found, shape
        if state:
            raise NotImplementedError(f"{node.name} with another nodeState")
        moved = [list(place) for place in _places(found)[1]]
        if node.type == "polyTweak":
            _tweak(node, moved)
        else:
            matrix = matrix_into(wiring, node, "transform")
            if resolved(wiring, node.attr("invertTransform")):
                matrix = inverse(matrix)
            moved = [point(place, matrix) for place in moved]
            if isinstance(found, geo.Mesh):
                # `polygons` takes helpers of this module, through others
                from .polygons import frozen_normals

                normal = resolved(wiring, node.attr("freezeNormals"))
                normals = frozen_normals(found, matrix, normal)
                found = found._replace(normals=normals)
        return _moved_to(found, moved), shape
    if shape is None:
        raise NotImplementedError(f"{node.name}, which deforms no shape")
    if node.type == "transferAttributes" and isinstance(found, geo.Mesh):
        # It takes helpers of this module, through others
        from .transfers import transferred

        return transferred(wiring, node, found, shape), shape
    sizes, places = _places(found)
    inside = _inside(wiring, node, index, shape, found, sizes)
    moved = deform(
        wiring, node, index, places, inside, shape, sizes,
        lambda other: _places(shaped(wiring, other))[1],
        found if isinstance(found, geo.Mesh) else None,
    )  # fmt: skip
    return _moved_to(found, moved), shape


def _tweak(node: Node, places: list[list[float]]) -> None:
    """Move points as a `polyTweak` does, which holds centimetres."""
    for index, tweak in node.attr("tk")._element_values().items():
        moved = tweak[0] if isinstance(tweak, list) else tweak
        if index < len(places):
            places[index] = [a + b for a, b in zip(places[index], moved)]


def element(source: Plug) -> int:
    """The element of `outputGeometry` a plug is."""
    index = parse_path(instanced(source))[-1][1]
    return 0 if index is None else index[0]


def geometry_outputs(wiring: Wiring, node: Node) -> list[tuple[int, Plug]]:
    """The plugs a deformer gives geometry to, each with its index."""
    found = []
    for _, source, destination in wiring.entries(node):
        if source.node is node and root_name(source.attribute) in (
            "og",
            "outputGeometry",
        ):
            found.append((element(source), destination))
    return found


def deformed_shapes(wiring: Wiring, node: Node) -> list[tuple[int, Node]]:
    """The shapes a deformer's geometry reaches, through the deformers after
    it, each with the index of the output it comes from, for the inputs that
    are given a geometry."""
    takers: dict[int, list[Plug]] = {}
    for index, taker in geometry_outputs(wiring, node):
        if wiring.into(node.attr(f"input[{index}].inputGeometry")) is not None:
            takers.setdefault(index, []).append(taker)
    found = []
    for index, plugs in takers.items():
        for plug in plugs:
            if plug.node.type not in DEFORMERS:
                found.append((index, plug.node))
                continue
            entered = parse_path(instanced(plug))[0][1]
            for left, shape in deformed_shapes(wiring, plug.node):
                if entered is not None and left == entered[0]:
                    found.append((index, shape))
    return found


def shaped(wiring: Wiring, shape: Node) -> Geometry:
    """The geometry a shape gives, its tweaks in its points, kept since many
    shapes can take theirs from the same one."""
    return wiring.once(shape, "shape", lambda: _shaped(wiring, shape))


def shaped_mesh(wiring: Wiring, shape: Node) -> geo.Mesh:
    """What `shaped` gives for a shape of type `mesh`."""
    found = shaped(wiring, shape)
    assert isinstance(found, geo.Mesh)  # told by the type of the shape
    return found


def _shaped(wiring: Wiring, shape: Node) -> Geometry:
    found = stored(wiring, shape)
    numbers: list[float] = []
    if isinstance(found, geo.Lattice):
        for place in _controls(wiring, shape, found):
            numbers += place
        return found._replace(points=numbers)
    if isinstance(found, geo.Mesh):
        for place in _controls(wiring, shape, found, True):
            numbers += place[:3]
        return found._replace(points=numbers)
    for place in _controls(wiring, shape, found):
        numbers += place if found.rational else place[:3]
    return found._replace(points=numbers, dimension=3)


def _sides(found: Geometry) -> list[tuple[int, int]]:
    """How many points a geometry holds along each side, and how many of
    them are its own, those a periodic one repeats left out."""
    if isinstance(found, geo.Mesh):
        count = len(found.points) // 3
        return [(count, count)]
    if isinstance(found, geo.Lattice):
        return [(count, count) for count in found.divisions]
    if isinstance(found, geo.NurbsCurve):
        return [_side(found.spans, found.degree, found.form)]
    return [
        _side(found.spans_u, found.degree_u, found.form_u),
        _side(found.spans_v, found.degree_v, found.form_v),
    ]


def _side(spans: int, degree: int, form: int) -> tuple[int, int]:
    return spans + degree, spans if form == 2 else spans + degree


def _places(found: Geometry) -> tuple[tuple[int, ...], Points]:
    """The points of a geometry, those a periodic one repeats included, and
    how many there are along each side."""
    if isinstance(found, geo.Mesh):
        size = 3
    elif isinstance(found, geo.Lattice):
        size = 4
    else:
        size = found.dimension + found.rational
    numbers = found.points
    result = []
    for start in range(0, len(numbers), size):
        result.append(list(numbers[start : start + 3]))
    return tuple(count for count, _ in _sides(found)), result


def _moved_to(found: Geometry, places: Points) -> Geometry:
    """A geometry with other points, a periodic one repeating its first ones,
    its weights kept."""
    numbers: list[float] = []
    if isinstance(found, geo.Mesh):
        for place in places:
            numbers += [float32_or_infinity(value) for value in place]
        return found._replace(points=numbers)
    if isinstance(found, geo.Lattice):
        for place in places:
            numbers += [*place, 1.0]
        return found._replace(points=numbers)
    size = found.dimension + found.rational
    sides = _sides(found)
    for start in range(len(found.points) // size):
        if len(sides) == 2:
            u, v = divmod(start, sides[1][0])
            number = u % sides[0][1] * sides[1][0] + v % sides[1][1]
        else:
            number = start % sides[0][1]
        numbers += places[number]
        numbers += found.points[start * size + 3 : (start + 1) * size]
    return found._replace(points=numbers)


def _inside(
    wiring: Wiring,
    node: Node,
    index: int,
    shape: Node,
    found: Geometry,
    sizes: tuple[int, ...],
) -> set[int] | None:
    """The points of its input `index` a deformer moves, None for all."""
    texts = None
    held = wiring.into(node.attr(f"ip[{index}].gi"))
    if held is not None:
        texts = _grouped(wiring, node, index, held[1].node)
    else:
        specs = node._specs()
        tag = node.attr(f"ip[{index}].gtg").value if "gtg" in specs else None
        if not tag or tag == "*":
            return None
        texts = _tagged(shape, found, tag)
    if texts is None:
        raise NotImplementedError(f"the part of {shape.name} {node.name} deforms")
    if not texts:
        return set()
    # Maya reads one kind of components, the first
    kind = texts[0].partition("[")[0]
    texts = [text for text in texts if text.partition("[")[0] == kind]
    if kind in ("vtx", "cv", "pt"):
        return set(numbers_in(texts, sizes))
    if kind not in ("e", "f") or not isinstance(found, geo.Mesh):
        raise NotImplementedError(f"{node.name} on {texts[0]}")
    if kind == "e":
        size = len(found.edges) // 2
    else:
        size = sum(1 for word in found.faces if word & geo.FACE_END)
    return vertices_of(found, kind, numbers_in(texts, (size,)))


def vertices_of(mesh: geo.Mesh, kind: str, numbers: Iterable[int]) -> set[int]:
    """The vertices of edges, `e`, or of faces, `f`, of a mesh."""
    vertices: set[int] = set()
    if kind == "e":
        ends = mesh.edges
        for edge in numbers:
            vertices.update((ends[edge * 2] & ~geo.HARD, ends[edge * 2 + 1]))
        return vertices
    faces = geo.faces_of(mesh)
    for face in numbers:
        for loop in faces[face]:
            vertices.update(loop)
    return vertices


def _tagged(shape: Node, found: Geometry, tag: str) -> list[str] | None:
    """The components a tag of a shape holds, None for a tag it has not."""
    for index in shape.attr("gtag")._element_indices():
        if shape.attr(f"gtag[{index}].gtagnm").value == tag:
            return shape.attr(f"gtag[{index}].gtagcmp").value or []
    if not isinstance(found, geo.Lattice):
        for name, value in geo.decode_tags(found.sections):
            if name == tag:
                return decode_components(value)
    return None


def _grouped(wiring: Wiring, node: Node, index: int, group: Node) -> list[str] | None:
    """The components the `groupParts` of a `groupId` before a deformer
    holds, None when there is none."""
    before = wiring.into(node.attr(f"ip[{index}].ig"))
    while before is not None and _shape_kind(before[1].node) is None:
        source = before[1].node
        if source.type == "groupParts":
            held = wiring.into(source.attr("gi"))
            if held is not None and held[1].node is group:
                return source.attr("ic").value or []
            before = wiring.into(source.attr("ig"))
        elif _keeping(source)[:1] == ("ip",):
            before = wiring.into(source.attr(f"ip[{element(before[1])}].ig"))
        else:
            return None
    return None


def add_tag(shape: Node, index: int, texts: list[str], name: str) -> None:
    """Store the components of a tag of a shape, whose name is set, in its
    attribute and in its geometry, where the files hold them too but for a
    lattice."""
    shape.attr(f"gtag[{index}].gtagcmp")._store_data(texts, "componentList")
    found = shape._record.geometry()
    if found is None or isinstance(found, geo.Lattice):
        return
    tags = geo.decode_tags(found.sections)
    if name in [held for held, _ in tags]:
        return
    tags.append((name, encode_components(texts, grouped=True)))
    tagged = found._replace(sections=geo.encode_tags(tags))
    if isinstance(tagged, geo.Mesh):
        shape.scene._set_mesh(shape, tagged, [], [])
    else:
        shape.scene._set_geometry(shape, tagged)


def keep_tags(shape: Node, tags: list[Tag]) -> None:
    """Store the component tags a creator gives its mesh."""
    if not tags:
        return
    shape.scene._add_size(shape, "gtag", len(tags))
    for index, (tag, texts) in enumerate(tags):
        shape.attr(f"gtag[{index}].gtagnm")._write(tag)
        shape.attr(f"gtag[{index}].gtagcmp")._store_data(texts, "componentList")


def keep_uvs(shape: Node, mesh: geo.Mesh, position: int = 0, index: int = 0) -> None:
    """Store the UVs of a set of a mesh in its shape, by the place of the set
    in the mesh and the element of the shape that holds it."""
    spread = mesh.uv_sets[position][1]
    if spread:
        pairs = [(spread[i], spread[i + 1]) for i in range(0, len(spread), 2)]
        shape.attr(f"uvst[{index}].uvsp")._replace_elements(pairs)


def keep_colours(shape: Node, kept: geo.ColourSet, index: int) -> None:
    """Store the colours of a set as the file holds them besides the mesh,
    with as many numbers per colour as the set's representation."""
    _, representation, colours, _ = kept
    elements = []
    for start in range(0, len(colours), 4):
        colour = colours[start : start + 4]
        if representation == 3:
            colour = colour[:3]
        elif representation == 1:
            colour = colour[3:]
        elements.append(tuple(colour))
    if elements:
        shape.attr(f"clst[{index}].clsp")._replace_elements(elements)


def keep_mesh(shape: Node, mesh: geo.Mesh) -> None:
    """Store a mesh in a shape that has none, its sets in the elements of
    the shape that have their names."""
    uv = set_indices(shape, "uvst", "uvsn", [s[0] for s in mesh.uv_sets])
    colour = set_indices(shape, "clst", "clsn", [s[0] for s in mesh.colour_sets])
    for position, index in enumerate(uv):
        keep_uvs(shape, mesh, position, index)
    for kept, index in zip(mesh.colour_sets, colour):
        keep_colours(shape, kept, index)
    shape.scene._add_mesh(shape, mesh, uv, colour)


# A point of a curve, a surface or a lattice moved by less stays in place
_STILL = 1e-10


class Target(NamedTuple):
    """A target of a blend shape as the node stores one no shape gives, the
    names of the points it moves and their moves."""

    components: list[str]
    moves: list[tuple[float, float, float, float]]


def target_rest(wiring: Wiring, plug: Attribute) -> tuple[Geometry, Rest]:
    """The geometry the target of a blend shape that has `plug` starts
    from."""
    node = plug.node
    index = plug._path[0][1]
    assert index is not None  # the plug of a target
    before = wiring.into(node.attr(f"ip[{index[0]}].ig"))
    if before is None:
        raise NotImplementedError(f"the target {plug}, of a shape not given")
    found, shape = _given(wiring, before[1], node)
    if shape is None:
        raise NotImplementedError(f"the target {plug}, of no shape")
    sizes, places = _places(found)

    def take(other: Node) -> Points:
        return _places(shaped(wiring, other))[1]

    return found, Rest(shape, places, sizes, take)


def target_kept(wiring: Wiring, plug: Attribute) -> Target:
    """What a blend shape stores of the target a shape gives it through
    `plug`, once the shape is gone."""
    node = plug.node
    found, rest = target_rest(wiring, plug)
    sizes, sides = rest.sizes, _sides(found)
    name = path_name(plug._path[:-1])
    if node.attr(f"{path_name(plug._path[:-2])}.postDeformersMode").value:
        raise NotImplementedError(f"the target {plug}, by the tangents of the shape")
    moves = target_moves(wiring, node, name, rest)
    values = []
    meshed = isinstance(found, geo.Mesh)
    numbers = []
    for number in sorted(moves):
        if not meshed and max(abs(part) for part in moves[number]) < _STILL:
            continue
        # A periodic shape repeats its first points
        place, kept = number, True
        for count, own in reversed(sides):
            place, along = divmod(place, count)
            kept = kept and along < own
        if kept:
            numbers.append(number)
    for number in numbers:
        x, y, z = moves[number]
        if meshed:
            x, y, z = (float32_or_infinity(part) for part in (x, y, z))
        values.append((x, y, z, 1.0))
    kind = "vtx" if meshed else "pt" if isinstance(found, geo.Lattice) else "cv"
    if len(sizes) == 1:
        return Target(ranges(kind, numbers), values)
    # Names of points go by the geometry this module reads
    from .components import component_texts

    return Target(
        component_texts(kind, tuple(own for _, own in sides), numbers), values
    )


def keep_target(plug: Attribute, target: Target) -> None:
    """Store a target in a blend shape, next to the plug it came through."""
    name = path_name(plug._path[:-1])
    plug.node.attr(f"{name}.ipt")._store_data(target.moves, "pointArray")
    plug.node.attr(f"{name}.ict")._store_data(target.components, "componentList")


def sets_by_name(node: Node, multi: str, leaf: str) -> dict[str, int]:
    """The elements of `uvst` or `clst` by the name of the set they hold."""
    found = {}
    for index in node.attr(multi)._element_indices():
        name = node.attr(f"{multi}[{index}].{leaf}").value
        if name:
            found[name] = index
    return found


def set_indices(node: Node, multi: str, leaf: str, names: list[str]) -> list[int]:
    """The elements of `uvst` or `clst` that hold the sets of these names, new
    ones for those the node lacks."""
    held = sets_by_name(node, multi, leaf)
    missing = [name for name in names if name not in held]
    for name in missing:
        held[name] = max(held.values(), default=-1) + 1
        node.attr(f"{multi}[{held[name]}].{leaf}")._write(name)
    if missing:
        resize(node, multi)
    return [held[name] for name in names]


def resize(node: Node, multi: str) -> None:
    """Give the multi of the UV or colour sets the size Maya writes."""
    sizes = []
    for record, path in node.attr(multi)._records():
        if len(path) == 1 and path[0][1] is None and record.size() is not None:
            sizes.append(record)
    count = len(node.attr(multi)._element_indices())
    node.scene._remove_records(node, sizes)
    node.scene._add_size(node, multi, count)


# What a mesh shape stores of its mesh besides the mesh itself
_MESH_PARTS = ("uvst", "cuvs", "clst", "ccls", "gtag")


def _keep_points(
    shape: Node, found: geo.NurbsCurve | geo.NurbsSurface | geo.Lattice
) -> None:
    """Store in a curve, a surface or a lattice its geometry, with the tweaks
    of the shape in the points. A shape with no history tweaks no point."""
    scene = shape.scene
    moved = tweaks(shape)
    if moved:
        values: list[float] = []
        size, weighted = 3, True
        if not isinstance(found, geo.Lattice):
            size, weighted = found.dimension, found.rational
        for place in _tweaked(shape, found, moved):
            if size == 2 and abs(place[2]) > 1e-12:
                raise NotImplementedError("a flat curve that leaves its plane")
            values += place[:size]
            if weighted:
                values.append(place[3])
        found = found._replace(points=values)
    scene._drop_attributes(shape, ("cp", "tw"))
    scene._set_geometry(shape, found)


def _keep_deformed(shape: Node, found: Geometry, original: Node, tags: bool) -> None:
    """Store in a shape its deformed geometry, with the sets and the tags of
    the shape it comes from."""
    scene = shape.scene
    if shape._record.geometry() is not None:
        scene._drop_geometry(shape)
    form = scene._own_form(original)
    scene._drop_attributes(shape, _MESH_PARTS)
    # Maya then lists the tags by name
    if not isinstance(found, geo.Lattice):
        held = sorted(geo.decode_tags(found.sections))
        found = found._replace(sections=geo.encode_tags(held) if tags else b"")
    names = {}
    for index in original.attr("gtag")._element_indices():
        names[index] = original.attr(f"gtag[{index}].gtagnm").value or ""
    listed = sorted(names.values())
    places = {index: listed.index(name) for index, name in names.items()}
    for record in form.attributes():
        path = parse_path(record.name)
        root, index = path[0]
        name = record.name
        if root not in _MESH_PARTS or (root == "gtag" and not tags):
            continue
        if root == "gtag" and index is not None:
            if index[0] != index[1]:
                raise NotImplementedError(f"the component tags of {original.name}")
            name = f"gtag[{places[index[0]]}]{name[name.index(']') + 1 :]}"
        scene._copy_record(shape, record, name)
    if not isinstance(found, geo.Mesh):
        _keep_points(shape, found)
        return
    mesh = found
    uv = set_indices(shape, "uvst", "uvsn", [s[0] for s in mesh.uv_sets])
    colour = set_indices(shape, "clst", "clsn", [s[0] for s in mesh.colour_sets])
    scene._add_mesh(shape, mesh, uv, colour)


def keep_made(
    shape: Node, made: Created, original: Node | None = None, tags: bool = True
) -> None:
    """Store in a shape the geometry nodes made of it, as Maya writes a
    primitive made with no history. With no tags a mesh loses those it came
    with. `original` is the shape deformers took the geometry of, whose
    component tags are kept with `tags`."""
    geometry, own_tags = made
    scene = shape.scene
    if original is not None:
        _keep_deformed(shape, geometry, original, tags)
        return
    if not own_tags and not isinstance(geometry, geo.Lattice):
        geometry = geometry._replace(sections=b"")
    keep_tags(shape, own_tags)
    if not isinstance(geometry, geo.Mesh):
        _keep_points(shape, geometry)
        return
    keep_uvs(shape, geometry)
    scene._add_mesh(shape, geometry, [0], [])


def topology(wiring: Wiring, node: Node) -> geo.Mesh:
    """The mesh a mesh shape's topology comes from: its own, or the one of
    the original shape history that keeps the topology starts from."""
    if _shape_type(node) != "mesh":
        raise NotImplementedError(f"the topology of {node.name}, no mesh")
    current = node
    plug = _input(wiring, current, _INPUTS["mesh"])
    while plug is not None:
        source = plug.node
        if source.type == "mesh":
            current = source
            plug = _input(wiring, current, _INPUTS["mesh"])
            continue
        if not _keeping(source):
            made = created(wiring, source)
            if made is not None and isinstance(made.geometry, geo.Mesh):
                return made.geometry
            raise NotImplementedError(
                f"the topology of {node.name}, which {source.type} {source.name} makes"
            )
        if source.type == "transferAttributes":
            given = [resolved(wiring, source.attr(name)) for name in ("uvs", "col")]
            if any(given):
                return shaped_mesh(wiring, current)
        before = geometry_into(wiring, plug)
        plug = None if before is None else before[1]
    found = wiring.kept(current, "geometry", lambda: _held(current))
    if not isinstance(found, geo.Mesh):
        raise NotImplementedError(f"the topology of {node.name}, which the file lacks")
    return found


def tweaks(node: Node) -> dict[int, Point]:
    """What a shape adds to its points, by index, in the scene's unit."""
    found = {}
    for index, moved in node.attr(TWEAKS[_shape_type(node)])._element_values().items():
        x, y, z = moved[0] if isinstance(moved, list) else moved
        found[index] = (x, y, z)
    return found


def _driven_tweaks(wiring: Wiring, node: Node) -> dict[int, list[float | None]]:
    """What connections give the tweaks of a shape, by index, None for an axis
    they leave."""
    return wiring.once(node, "driven tweaks", partial(_read_driven, wiring, node))


def _read_driven(wiring: Wiring, node: Node) -> dict[int, list[float | None]]:
    multi = TWEAKS[_shape_type(node)]
    driven = []
    for _, _, destination in wiring.entries(node):
        if destination.node is node and destination.attribute.startswith(f"{multi}["):
            driven.append(node.attr(instanced(destination)))
    found: dict[int, list[float | None]] = {}
    for plug in driven:
        given = resolved(wiring, plug)
        (_, index), *child = plug._path
        assert index is not None  # the connection goes into an element
        if child:
            # One axis, `px` of a mesh and `xv` of the others
            place = found.setdefault(index[0], [None, None, None])
            place["xyz".index(child[0][0].strip("pv"))] = given
        else:
            found[index[0]] = list(given)
    return found


def _changed(
    place: Sequence[float], given: list[float | None], size: float = 1.0
) -> Point:
    """A place with the numbers given, None leaving those it has."""
    x, y, z = [a if b is None else b * size for a, b in zip(place, given)]
    return x, y, z


def shown_tweaks(wiring: Wiring, node: Node) -> dict[int, Point]:
    """`tweaks` with what connections give in place of what the shape keeps."""
    found = tweaks(node)
    for index, given in _driven_tweaks(wiring, node).items():
        found[index] = _changed(found.get(index, (0.0, 0.0, 0.0)), given)
    return found


def _controls(
    wiring: Wiring, node: Node, found: Geometry, single: bool = False
) -> list[tuple[float, float, float, float]]:
    """The points of a shape in its own space with their weights, in
    centimetres, tweaks added, with `single` as Maya adds them, in 32 bit
    floats. What connections give a curve, a surface or a lattice with no
    history is the place of its points."""
    if isinstance(found, geo.Mesh) or has_history(wiring, node):
        return _tweaked(node, found, shown_tweaks(wiring, node), single)
    result = _tweaked(node, found, tweaks(node), single)
    size = node.scene.units.size("linear")
    for index, given in _driven_tweaks(wiring, node).items():
        for place in _with_repeats(found, index):
            if place < len(result):
                x, y, z, weight = result[place]
                result[place] = (*_changed((x, y, z), given, size), weight)
    return result


def _with_repeats(found: Geometry, index: int) -> list[int]:
    """The points that go with one, those a closed shape repeats too, none for
    one that goes with an earlier one."""
    if not isinstance(found, (geo.NurbsCurve, geo.NurbsSurface)):
        return [index]
    places = list(repeats(found, index))
    return places if index == places[0] else []


def _tweaked(
    node: Node, found: Geometry, moved: dict[int, Point], single: bool = False
) -> list[tuple[float, float, float, float]]:
    """`_controls` with the tweaks given."""
    rounded = float32_or_infinity if single else float
    if isinstance(found, geo.Mesh):
        dimension, size = 3, 3
    elif isinstance(found, geo.Lattice):
        dimension, size = 3, 4
    else:
        dimension, size = found.dimension, found.dimension + found.rational
    numbers = found.points
    result = []
    for start in range(0, len(numbers), size):
        x, y = numbers[start], numbers[start + 1]
        z = numbers[start + 2] if dimension == 3 else 0.0
        weight = numbers[start + dimension] if size > dimension else 1.0
        result.append((x, y, z, weight))
    linear = node.scene.units.size("linear")
    added: dict[int, Point] = {}
    for index, tweak in moved.items():
        added.update(dict.fromkeys(_with_repeats(found, index), tweak))
    for index, (x, y, z) in added.items():
        if index >= len(result):
            continue
        px, py, pz, weight = result[index]
        result[index] = (
            rounded(rounded(px) + rounded(x * linear)),
            rounded(rounded(py) + rounded(y * linear)),
            rounded(rounded(pz) + rounded(z * linear)),
            weight,
        )
    if single:
        return [(rounded(x), rounded(y), rounded(z), w) for x, y, z, w in result]
    return result


def points(wiring: Wiring, node: Node, single: bool = False) -> list[Point]:
    """The points of a shape in its own space, in centimetres, tweaks added,
    with `single` in 32 bit floats as Maya holds them."""
    return points_of(wiring, node, stored(wiring, node), single)


def points_of(
    wiring: Wiring, node: Node, found: Geometry, single: bool = False
) -> list[Point]:
    """`points` of a shape whose geometry was read before."""
    return [(x, y, z) for x, y, z, _ in _controls(wiring, node, found, single)]


def _shape_named(names: Names, word: str) -> tuple[Node, str]:
    """The shape a name or a component names, the one shape of a transform
    that is no intermediate object."""
    node, path = names.one(word)
    if node._is_shape:
        return node, path
    shapes = []
    for child in node.children:
        if child._is_shape and not _intermediate(child):
            shapes.append((child, f"{path}|{child.name}"))
    if len(shapes) != 1:
        raise NotImplementedError(f"the shape of {word}, which has none or several")
    return shapes[0]


def _shape_kind(node: Node) -> str | None:
    chain = type_chain(node.type, node.scene.version)
    for kind in _INPUTS:
        if kind in chain:
            return kind
    return None


def _placed(position: Point, matrix: list[float]) -> Point:
    x, y, z = point(position, matrix)
    return x, y, z


def point_at(wiring: Wiring, node: Node, found: Geometry, values: list[float]) -> Point:
    """Where a curve or a surface is at a parameter, or at two, in its own
    space, in centimetres."""
    controls = homogeneous(_controls(wiring, node, found))
    if isinstance(found, geo.NurbsCurve) and len(values) == 1:
        shares = basis(found.knots, found.degree, len(controls), values[0])
        place = blended(controls, *shares)
    elif isinstance(found, geo.NurbsSurface) and len(values) == 2:
        count = found.spans_v + found.degree_v
        shares = basis(found.knots_v, found.degree_v, count, values[1])
        along = []
        for start in range(0, len(controls), count):
            along.append(blended(controls[start : start + count], *shares))
        shares = basis(found.knots_u, found.degree_u, len(along), values[0])
        place = blended(along, *shares)
    else:
        raise NotImplementedError(f"a point of {node.name} at {values}")
    return projected([place])[0]


def edit_points(wiring: Wiring, node: Node, found: geo.NurbsCurve) -> list[Point]:
    """Where a curve is at the ends of its spans, in its own space, in
    centimetres. The end of a closed curve is its start."""
    ends = bezier(
        found.knots, homogeneous(_controls(wiring, node, found)), found.degree
    )
    ends = ends[:: found.degree]
    if len(ends) != found.spans + 1:
        raise NotImplementedError(f"the edit points of {node.name}, knots repeated")
    return projected(ends[:-1] if found.form == 2 else ends)


def shown(wiring: Wiring, node: Node) -> bool:
    """Whether a node is visible by itself and no intermediate object,
    whatever hides what is above it."""
    if not resolved(wiring, node.attr("visibility")):
        return False
    return not (node._is_shape and _intermediate(node))


def _uv_set(mesh: geo.Mesh, name: str | None) -> tuple[list[float], list[int]]:
    """The UVs of a set and those of each corner, of the current set for none
    or a name the mesh lacks."""
    if not mesh.uv_sets:
        return [], []
    if name is None:
        _, uvs, ids = mesh.uv_sets[mesh.current_uv]
        return uvs, ids
    for set_name, uvs, ids in mesh.uv_sets:
        if set_name == name:
            return uvs, ids
    return _uv_set(mesh, None)
