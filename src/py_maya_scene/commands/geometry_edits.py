"""Edits of the points of curves and surfaces, `curve` and `makeIdentity`,
and of the UV and colour sets of meshes, measured in Maya 2022 and 2025 on
`points`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity
from . import primitives
from .display import _create
from .edits import connect_attr, legal_name, named, next_name, set_attr
from .flags import check_flags, strings
from .geometry import _shape_named, faces_of, stored
from .names import in_namespace
from .node_edits import _free_name
from .nodes import _intermediate
from .set_edits import _connect, _member_plug
from .transforms import Placement, point, rotation, write

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

_CURVE_FLAGS = ("degree", "point", "knot", "name", "periodic")


def curve(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Node:
    """A NURBS curve through the points given, its knots clamped unless
    given, under a transform named `name` or `curve1`, its shape the next
    `curveShape`."""
    check_flags("curve", flags, _CURVE_FLAGS)
    if flags.get("periodic") or strings(args):
        raise NotImplementedError("curve that is periodic or edits a curve")
    degree = int(flags.get("degree", 3))
    given = [tuple(float(n) for n in p) for p in flags.get("point") or []]
    count = len(given)
    if count <= degree:
        raise RuntimeError("Not enough points for the degree.")
    if flags.get("knot") is not None:
        knots = [float(k) for k in flags["knot"]]
        if len(knots) != count + degree - 1:
            raise RuntimeError("Wrong number of knots.")
    else:
        spans = count - degree
        knots = (
            [0.0] * degree
            + [float(k) for k in range(1, spans)]
            + [float(spans)] * degree
        )
    scene = names.scene
    linear = scene.units.size("linear")
    numbers = []
    for position in given:
        numbers += [number * linear for number in position[:3]]
    shape_name = next_name(scene, "curveShape")
    holder_name = named(names, flags, "curve")
    holder = _create(names, wiring, "transform", holder_name)
    shape = _create(names, wiring, "nurbsCurve", shape_name, names.name(holder))
    value = geo.NurbsCurve(degree, count - degree, 0, False, 3, knots, numbers)
    scene._set_geometry(shape, value)
    return holder


_IDENTITY_FLAGS = ("apply", "translate", "rotate", "scale", "preserveNormals", "normal")


def make_identity(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """Reset the placing values of transforms, or with `apply` freeze them:
    the points of the curves and surfaces under the node take its matrix
    and its pivots stay where they are."""
    check_flags("makeIdentity", flags, _IDENTITY_FLAGS)
    if flags.get("normal"):
        raise NotImplementedError("makeIdentity normal")
    names = wiring.names
    asked = [bool(flags.get(f)) for f in ("translate", "rotate", "scale")]
    for word in strings(args):
        node, _ = names.one(word)
        if not node.is_transform or node.type == "joint":
            raise NotImplementedError(f"makeIdentity of {word}, no transform")
        if not flags.get("apply"):
            write(wiring, node, _reset({}))
            continue
        values = Placement(wiring, node).values
        kept = {"translate": [0.0] * 3, "rotate": [0.0] * 3, "scale": [1.0] * 3}
        for flag, attribute in zip(asked, ("translate", "rotate", "scale")):
            if any(asked) and not flag and list(values[attribute]) != kept[attribute]:
                # Maya moves the frozen part into the pivots its own way
                raise NotImplementedError("makeIdentity of some of the values")
        _freeze(wiring, node)


def _reset(pivots: dict[str, list[float]]) -> dict[str, list[float]]:
    zero = [0.0, 0.0, 0.0]
    values = {
        "translate": zero,
        "rotate": zero,
        "scale": [1.0, 1.0, 1.0],
        "shear": zero,
        "rotatePivot": zero,
        "scalePivot": zero,
        "rotatePivotTranslate": zero,
        "scalePivotTranslate": zero,
    }
    values.update(pivots)
    return values


def _freeze(wiring: Wiring, node: Node) -> None:
    placed = Placement(wiring, node)
    v = placed.values
    if any(v["rotateAxis"]):
        raise NotImplementedError(
            f"makeIdentity of {node.name}, which has a rotate axis"
        )
    shapes = []
    for child in node.children:
        if not child._is_shape:
            # Maya freezes the transforms under it too, and their meshes
            raise NotImplementedError(
                f"makeIdentity of {node.name}, which has children"
            )
        if _intermediate(child):
            continue
        geometry = stored(wiring, child)
        if (
            not isinstance(geometry, (geo.NurbsCurve, geo.NurbsSurface))
            or geometry.dimension != 3
        ):
            raise NotImplementedError(f"makeIdentity of the {child.type} {child.name}")
        if isinstance(geometry, geo.NurbsSurface) and geometry.trim != b"N":
            raise NotImplementedError(f"makeIdentity of {child.name}, which is trimmed")
        if child.attr("cp")._element_indices():
            raise NotImplementedError(f"makeIdentity of {child.name}, which has tweaks")
        shapes.append((child, geometry))
    matrix = placed.matrix()
    for shape, geometry in shapes:
        node.scene._set_geometry(shape, _moved(geometry, matrix))
    # The pivots stay where they are in the parent
    t, rpt = v["translate"], v["rotatePivotTranslate"]
    rp = list(v["rotatePivot"])
    rotate_pivot = [a + b + c for a, b, c in zip(rp, rpt, t)]
    turned = _about(rotation(v["rotate"], placed.order), rp)
    scale_point = [a + b for a, b in zip(v["scalePivot"], v["scalePivotTranslate"])]
    moved = point(scale_point, turned)
    scale_pivot = [a + b + c for a, b, c in zip(moved, rpt, t)]
    write(
        wiring, node, _reset({"rotatePivot": rotate_pivot, "scalePivot": scale_pivot})
    )


def _about(turn: list[float], pivot: list[float]) -> list[float]:
    """A rotation about a point."""
    moved = list(turn)
    origin = point([-p for p in pivot], turn)
    moved[12:15] = [a + b for a, b in zip(origin, pivot)]
    return moved


def _moved(geometry: Any, matrix: list[float]) -> Any:
    """The geometry with its points through the matrix, weights kept."""
    rational = geometry.rational
    size = geometry.dimension + rational
    numbers = list(geometry.points)
    for start in range(0, len(numbers), size):
        x, y, z = point(numbers[start : start + 3], matrix)
        numbers[start : start + 3] = [x, y, z]
    return geometry._replace(points=numbers)


# Colour set representations by name, as `polyColorSet` takes them
_REPRESENTATIONS = {"A": 1, "RGB": 3, "RGBA": 4}


class _Sets:
    """The UV or colour sets of a mesh shape with no history, by name with
    their index in `uvst` or `clst`."""

    def __init__(self, wiring: Wiring, node: Node, uv: bool) -> None:
        self.wiring = wiring
        self.node = node
        self.uv = uv
        self.multi, self.leaf, self.current = (
            ("uvst", "uvsn", "cuvs") if uv else ("clst", "clsn", "ccls")
        )
        mesh = stored(wiring, node)
        if not isinstance(mesh, geo.Mesh):
            raise NotImplementedError(f"the sets of {node.name}, no mesh")
        self.mesh = mesh
        self.indices: dict[str, int] = {}
        for index in node.attr(self.multi)._element_indices():
            name = node.attr(f"{self.multi}[{index}].{self.leaf}").value
            if name:
                self.indices[name] = index
        listed = [s[0] for s in (mesh.uv_sets if uv else mesh.colour_sets)]
        if sorted(listed) != sorted(self.indices):
            raise NotImplementedError(f"the sets of {node.name}, stored apart")

    def plug(self, text: str) -> str:
        return f"{self.wiring.names.name(self.node)}.{text}"

    def set_text(self, attribute: str, value: str) -> None:
        set_attr(self.wiring, (self.plug(attribute), value), {"type": "string"})

    def drop(self, attribute: str) -> None:
        """Remove the records of a plug."""
        node = self.node
        wanted = node.attr(attribute)._path
        records = []
        for record, path in node.attr(attribute)._records():
            if path == wanted:
                records.append(record)
        node.scene._remove_records(node, records)

    def resize(self) -> None:
        """Give the multi of the sets the size Maya writes."""
        node = self.node
        sizes = []
        for record, path in node.attr(self.multi)._records():
            if len(path) == 1 and path[0][1] is None and record.size() is not None:
                sizes.append(record)
        count = len(node.attr(self.multi)._element_indices())
        node.scene._remove_records(node, sizes)
        node.scene._add_size(node, self.multi, count)

    def current_name(self) -> str | None:
        attribute = self.node.attr(self.current)
        return attribute.value if attribute._exact_records() else None

    def write(self, sets: list[Any], current: int) -> None:
        """Store the sets in the mesh, once their attributes are set."""
        mesh = self.mesh
        if self.uv:
            mesh = mesh._replace(uv_sets=sets, current_uv=current)
        else:
            mesh = mesh._replace(colour_sets=sets, current_colour=current)
        uv_names, colour_names = (
            [s[0] for s in mesh.uv_sets],
            [s[0] for s in mesh.colour_sets],
        )
        uv = _Sets.indices_of(self.node, "uvst", "uvsn", uv_names)
        colour = _Sets.indices_of(self.node, "clst", "clsn", colour_names)
        if not self.uv:
            for kept, index in zip(mesh.colour_sets, colour):
                if kept[2] and kept[2] != self._colours(kept[0]):
                    self._store_colours(index, kept)
        self.node.scene._set_mesh(self.node, mesh, uv, colour)

    def _store_colours(self, index: int, kept: geo.ColourSet) -> None:
        """The colours of a set as the file holds them besides the mesh,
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
        self.node.attr(f"clst[{index}].clsp")._replace_elements(elements)

    def _colours(self, name: str) -> list[float]:
        for kept in self.mesh.colour_sets:
            if kept[0] == name:
                return kept[2]
        return []

    @staticmethod
    def indices_of(node: Node, multi: str, leaf: str, names: list[str]) -> list[int]:
        found = {}
        for index in node.attr(multi)._element_indices():
            name = node.attr(f"{multi}[{index}].{leaf}").value
            if name:
                found[name] = index
        return [found[name] for name in names]


def _mesh_with_sets(wiring: Wiring, word: str, command: str) -> Node:
    node, _ = _shape_named(wiring.names, word)
    if node.type != "mesh":
        raise NotImplementedError(f"{command} of {word}, no mesh")
    if wiring.driver(node, "i", "inMesh") is not None:
        # Maya adds a node to the history of the mesh
        raise NotImplementedError(f"{command} of {word}, a mesh with history")
    return node


def color_set_edit(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """Make, copy, rename or delete a colour set of a mesh with no history,
    or make one current."""
    handled = (
        "create",
        "delete",
        "rename",
        "copy",
        "colorSet",
        "newColorSet",
        "currentColorSet",
        "representation",
        "edit",
    )
    check_flags("polyColorSet", flags, handled)
    (word,) = strings(args)
    node = _mesh_with_sets(wiring, word, "polyColorSet")
    sets = _Sets(wiring, node, False)
    listed = list(sets.mesh.colour_sets)
    names = [s[0] for s in listed]
    name = str(flags.get("colorSet") or "")
    current = sets.current_name()
    if flags.get("create"):
        if not name or name in names:
            raise NotImplementedError(f"polyColorSet -create of {name!r}")
        representation = _REPRESENTATIONS[str(flags.get("representation", "RGBA"))]
        index = max(sets.indices.values(), default=-1) + 1
        sets.set_text(f"clst[{index}].clsn", name)
        if representation != 4:
            set_attr(wiring, (sets.plug(f"clst[{index}].rprt"), representation), {})
        sets.resize()
        sets.set_text("ccls", name)
        listed.append((name, representation, [], []))
        sets.write(listed, len(listed) - 1)
        return [name]
    if name not in names:
        raise RuntimeError(f"Color set {name} does not exist.")
    position = names.index(name)
    index = sets.indices[name]
    if flags.get("rename"):
        new = str(flags["newColorSet"])
        sets.set_text(f"clst[{index}].clsn", new)
        if current == name:
            sets.set_text("ccls", new)
        listed[position] = (new, *listed[position][1:])
        sets.write(listed, sets.mesh.current_colour)
        return None
    if flags.get("copy"):
        new = str(flags["newColorSet"])
        _, representation, colours, ids = listed[position]
        if colours:
            raise NotImplementedError("polyColorSet -copy of a set with colours")
        target = max(sets.indices.values()) + 1
        sets.set_text(f"clst[{target}].clsn", new)
        if representation != 4:
            set_attr(wiring, (sets.plug(f"clst[{target}].rprt"), representation), {})
        sets.resize()
        listed.append((new, representation, [], list(ids)))
        sets.write(listed, sets.mesh.current_colour)
        return [new]
    if flags.get("delete"):
        if listed[position][2]:
            raise NotImplementedError("polyColorSet -delete of a set with colours")
        if current == name and len(listed) > 1:
            raise NotImplementedError("polyColorSet -delete of the current set")
        # Maya keeps the representation of the set and drops its name
        sets.drop(f"clst[{index}].clsn")
        if current == name:
            sets.drop("ccls")
        del listed[position]
        sets.write(listed, 0)
        return None
    if flags.get("currentColorSet"):
        sets.set_text("ccls", name)
        sets.write(listed, position)
        return None
    raise NotImplementedError(f"polyColorSet with {sorted(flags)}")


def uv_set_edit(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """Make, copy, rename or delete a UV set of a mesh with no history, or
    make one current."""
    handled = (
        "create",
        "delete",
        "rename",
        "copy",
        "uvSet",
        "newUVSet",
        "currentUVSet",
        "edit",
    )
    check_flags("polyUVSet", flags, handled)
    (word,) = strings(args)
    node = _mesh_with_sets(wiring, word, "polyUVSet")
    sets = _Sets(wiring, node, True)
    listed = list(sets.mesh.uv_sets)
    names = [s[0] for s in listed]
    name = str(flags.get("uvSet") or "")
    current = sets.current_name()
    corners = len(listed[0][2]) if listed else 0
    if flags.get("create"):
        if not name or name in names:
            raise NotImplementedError(f"polyUVSet -create of {name!r}")
        index = max(sets.indices.values(), default=-1) + 1
        sets.set_text(f"uvst[{index}].uvsn", name)
        sets.resize()
        listed.append((name, [], [-1] * corners))
        sets.write(listed, sets.mesh.current_uv)
        return [name]
    if name not in names:
        raise RuntimeError(f"UV set {name} does not exist.")
    position = names.index(name)
    index = sets.indices[name]
    if flags.get("rename"):
        new = str(flags["newUVSet"])
        sets.set_text(f"uvst[{index}].uvsn", new)
        if current == name:
            sets.set_text("cuvs", new)
        listed[position] = (new, *listed[position][1:])
        sets.write(listed, sets.mesh.current_uv)
        return None
    if flags.get("copy"):
        new = str(flags["newUVSet"])
        target = max(sets.indices.values()) + 1
        sets.set_text(f"uvst[{target}].uvsn", new)
        prefix = f"uvst[{index}].uvsp"
        for record, _ in list(node.attr(f"uvst[{index}]")._records()):
            if record.name.startswith(prefix):
                renamed = f"uvst[{target}].uvsp" + record.name[len(prefix) :]
                node.scene._copy_record(node, record, renamed)
        sets.resize()
        _, uvs, ids = listed[position]
        listed.append((new, list(uvs), list(ids)))
        sets.write(listed, sets.mesh.current_uv)
        return [new]
    if flags.get("delete"):
        if index == min(sets.indices.values()):
            raise RuntimeError("The default uv set cannot be deleted.")
        if current == name:
            raise NotImplementedError("polyUVSet -delete of the current set")
        # Maya keeps the size of the multi it wrote
        node.attr(f"uvst[{index}]")._remove_element_records()
        del listed[position]
        current_name = names[sets.mesh.current_uv]
        sets.write(listed, [s[0] for s in listed].index(current_name))
        return None
    if flags.get("currentUVSet"):
        sets.set_text("cuvs", name)
        sets.write(listed, position)
        return None
    raise NotImplementedError(f"polyUVSet with {sorted(flags)}")


def _corners(mesh: geo.Mesh, word: str) -> list[int]:
    """The vertex of each face corner, in the order colours are given."""
    corners = []
    for face in faces_of(mesh):
        if len(face) != 1:
            raise NotImplementedError(
                f"polyColorPerVertex of {word}, a mesh with holes"
            )
        corners += face[0]
    return corners


def _vertices(part: str, count: int, word: str) -> list[int] | None:
    """The vertices a component names, None for the whole mesh."""
    if not part:
        return None
    if not (part.startswith("vtx[") and part.endswith("]")):
        raise NotImplementedError(f"polyColorPerVertex of {word}")
    bracket = part[4:-1]
    if bracket in (":", "*"):
        return None
    first, colon, last = bracket.partition(":")
    chosen = list(range(int(first), int(last) + 1)) if colon else [int(first)]
    if not chosen or chosen[-1] >= count:
        raise ValueError(f"No object matches name: {word}")
    return chosen


def color_per_vertex(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """Colour the vertices of a mesh with no history in its current colour
    set, made when there is none, or with `query` the colour of a vertex."""
    check_flags(
        "polyColorPerVertex", flags, ("query", "colorRGB", "alpha", "notUndoable")
    )
    (word,) = strings(args)
    base, _, part = word.partition(".")
    node = _mesh_with_sets(wiring, base, "polyColorPerVertex")
    sets = _Sets(wiring, node, False)
    mesh = sets.mesh
    corners = _corners(mesh, word)
    chosen = _vertices(part, len(mesh.points) // 3, word)
    listed = list(mesh.colour_sets)
    if flags.get("query"):
        if chosen is None or len(chosen) != 1:
            raise NotImplementedError(f"polyColorPerVertex query of {word}")
        if not listed:
            raise RuntimeError("No components were found to query.")
        _, _, colours, ids = listed[mesh.current_colour]
        found = []
        for position, vertex in enumerate(corners):
            if vertex == chosen[0] and ids and ids[position] >= 0:
                start = ids[position] * 4
                found.append(
                    [float32_or_infinity(v) for v in colours[start : start + 4]]
                )
        colour = [0.0, 0.0, 0.0, 0.0]
        if found:
            if any(other != found[0] for other in found):
                raise NotImplementedError(
                    f"polyColorPerVertex query of {word}, its corners differ"
                )
            # Maya sums the corners and divides as 32 bit floats
            for axis in range(4):
                total = 0.0
                for other in found:
                    total = float32_or_infinity(total + other[axis])
                colour[axis] = float32_or_infinity(total / len(found))
        if flags.get("colorRGB"):
            return colour[:3]
        if flags.get("alpha"):
            return [colour[3]]
        raise NotImplementedError(f"polyColorPerVertex query of {sorted(flags)}")
    if flags.get("colorRGB") is None:
        raise NotImplementedError("polyColorPerVertex with no colorRGB")
    given = [float(v) for v in flags["colorRGB"]]
    alpha = float(flags["alpha"]) if flags.get("alpha") is not None else None
    if not listed:
        name = "colorSet1"
        index = max(sets.indices.values(), default=-1) + 1
        sets.set_text(f"clst[{index}].clsn", name)
        sets.resize()
        sets.set_text("ccls", name)
        listed.append((name, 4, [], []))
        current = 0
    else:
        current = mesh.current_colour
    name, representation, colours, ids = listed[current]
    if representation != 4:
        raise NotImplementedError("polyColorPerVertex of a set that is not RGBA")
    colours = list(colours)
    ids = list(ids)
    if chosen is None:
        if ids and ids != list(range(len(corners))):
            raise NotImplementedError(
                "polyColorPerVertex of a mesh whose corners share colours"
            )
        if not ids:
            colours = [0.0, 0.0, 0.0, 1.0] * len(corners)
            ids = list(range(len(corners)))
        picked = set(corners)
    else:
        picked = set(chosen)
        if not ids:
            ids = [-1] * len(corners)
        users: dict[int, int] = {}
        for position, vertex in enumerate(corners):
            if ids[position] >= 0 and vertex not in picked:
                users[ids[position]] = vertex
        for position, vertex in enumerate(corners):
            if vertex in picked and ids[position] in users:
                raise NotImplementedError(
                    "polyColorPerVertex of corners that share colours"
                )
    for position, vertex in enumerate(corners):
        if vertex not in picked:
            continue
        if ids[position] < 0:
            ids[position] = len(colours) // 4
            colours += [0.0, 0.0, 0.0, 1.0]
        start = ids[position] * 4
        kept = colours[start + 3] if alpha is None else alpha
        colours[start : start + 4] = [*given, kept]
    listed[current] = (name, representation, colours, ids)
    sets.write(listed, current)
    return None


# `polyPlane` flags and the plugs of the creator node they set
_PLANE_VALUES = {
    "width": "width",
    "height": "height",
    "subdivisionsX": "subdivisionsWidth",
    "subdivisionsY": "subdivisionsHeight",
    "axis": "axis",
    "createUVs": "createUVs",
}


def poly_plane(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A plane mesh as `polyPlane` makes it, made by a `polyPlane` node with
    `constructionHistory`, Maya's default, stored in the mesh without, in
    the initial shading group. Returns the transform to select and what
    Maya returns."""
    check_flags("polyPlane", flags, ("name", "constructionHistory", *_PLANE_VALUES))
    linear = names.scene.units.size("linear")
    axis = [float(v) for v in flags.get("axis", (0, 1, 0))]
    mesh, tags = primitives.plane(
        float(flags.get("width", 1.0)) * linear,
        float(flags.get("height", 1.0)) * linear,
        int(flags.get("subdivisionsX", 10)),
        int(flags.get("subdivisionsY", 10)),
        (axis[0], axis[1], axis[2]),
        int(flags.get("createUVs", 1)),
    )
    return _primitive(names, wiring, flags, "polyPlane", "pPlane", mesh, tags)


# `polyCube` flags and the plugs of the creator node they set
_CUBE_VALUES = {
    "width": "width",
    "height": "height",
    "depth": "depth",
    "subdivisionsX": "subdivisionsWidth",
    "subdivisionsY": "subdivisionsHeight",
    "subdivisionsZ": "subdivisionsDepth",
    "axis": "axis",
    "createUVs": "createUVs",
}
# `polySphere` flags and the plugs of the creator node they set
_SPHERE_VALUES = {
    "radius": "radius",
    "subdivisionsX": "subdivisionsAxis",
    "subdivisionsY": "subdivisionsHeight",
    "subdivisionsAxis": "subdivisionsAxis",
    "subdivisionsHeight": "subdivisionsHeight",
    "axis": "axis",
    "createUVs": "createUVs",
}
_VALUES = {
    "polyPlane": _PLANE_VALUES,
    "polyCube": _CUBE_VALUES,
    "polySphere": _SPHERE_VALUES,
}


def _check_axis(command: str, flags: dict[str, Any]) -> None:
    """Refuse a primitive along another axis than y."""
    if [float(v) for v in flags.get("axis", (0, 1, 0))] != [0.0, 1.0, 0.0]:
        raise NotImplementedError(f"{command} along another axis")


def poly_sphere(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A sphere mesh as `polySphere` makes it, as `polyPlane` makes a plane."""
    check_flags("polySphere", flags, ("name", "constructionHistory", *_SPHERE_VALUES))
    _check_axis("polySphere", flags)
    around = flags.get("subdivisionsAxis", flags.get("subdivisionsX", 20))
    high = flags.get("subdivisionsHeight", flags.get("subdivisionsY", 20))
    linear = names.scene.units.size("linear")
    mesh = primitives.sphere(
        float(flags.get("radius", 1.0)) * linear,
        int(around),
        int(high),
        int(flags.get("createUVs", 2)),
    )
    return _primitive(names, wiring, flags, "polySphere", "pSphere", mesh, [])


def poly_cube(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A cube mesh of one subdivision as `polyCube` makes it, as `polyPlane`
    makes a plane."""
    check_flags("polyCube", flags, ("name", "constructionHistory", *_CUBE_VALUES))
    for flag in ("subdivisionsX", "subdivisionsY", "subdivisionsZ"):
        if int(flags.get(flag, 1)) != 1:
            raise NotImplementedError("polyCube of several subdivisions")
    _check_axis("polyCube", flags)
    linear = names.scene.units.size("linear")
    mesh, tags = primitives.cube(
        float(flags.get("width", 1.0)) * linear,
        float(flags.get("height", 1.0)) * linear,
        float(flags.get("depth", 1.0)) * linear,
        int(flags.get("createUVs", 3)),
    )
    return _primitive(names, wiring, flags, "polyCube", "pCube", mesh, tags)


def _primitive(
    names: Names,
    wiring: Callable[[], Wiring],
    flags: dict[str, Any],
    kind: str,
    default: str,
    mesh: geo.Mesh,
    tags: list[primitives.Tag],
) -> tuple[Node, list[str]]:
    """The transform and mesh shape a polygon primitive command makes, the
    creator node of `kind` with history. Returns the transform to select and
    what Maya returns."""
    scene = names.scene
    history = flags.get("constructionHistory", True)
    creator = None
    if history:
        _check_name(flags)
        # Maya makes the creator node first
        creator = _create(names, wiring, kind, next_name(scene, kind))
    holder, shape = _transform_and_shape(names, wiring, flags, default, "mesh")
    name = names.name(shape)
    set_attr(wiring(), (f"{name}.visibility",), {"keyable": False})
    set_attr(wiring(), (f"{name}.visibleInReflections", True), {})
    set_attr(wiring(), (f"{name}.visibleInRefractions", True), {})
    if not history and tags:
        scene._add_size(shape, "gtag", len(tags))
        for index, (tag, texts) in enumerate(tags):
            plug = f"{name}.componentTags[{index}].componentTagName"
            set_attr(wiring(), (plug, tag), {"type": "string"})
            shape.attr(f"gtag[{index}].gtagcmp")._store_data(texts, "componentList")
    set_attr(wiring(), (f"{name}.uvSet[0].uvSetName", "map1"), {"type": "string"})
    spread = mesh.uv_sets[0][1]
    if not history and spread:
        pairs = [(spread[i], spread[i + 1]) for i in range(0, len(spread), 2)]
        shape.attr("uvst[0].uvsp")._replace_elements(pairs)
    set_attr(wiring(), (f"{name}.currentUVSet", "map1"), {"type": "string"})
    set_attr(wiring(), (f"{name}.displayColorChannel", "Diffuse"), {"type": "string"})
    for multiplier in (
        "collisionOffsetVelocityMultiplier",
        "collisionDepthVelocityMultiplier",
    ):
        set_attr(wiring(), (f"{name}.{multiplier}[0]", 0.0, 1.0, 1), {})
    if not history:
        scene._add_mesh(shape, mesh, [0], [])
    # Maya writes a normal type below the limits `setAttr` keeps
    shape.attr("normalType")._write(0)
    target = "initialShadingGroup.dagSetMembers"
    _connect(wiring(), _member_plug(wiring(), shape), target, True)
    made = [names.name(holder)]
    if creator is not None:
        creator_name = names.name(creator)
        _set_given(wiring(), creator_name, flags, _VALUES[kind])
        plugs = (f"{creator_name}.output", f"{name}.inMesh")
        connect_attr(scene, wiring(), plugs, {})
        made.append(creator_name)
    return holder, made


# `circle` flags and the plugs of the creator node they set
_CIRCLE_VALUES = {
    "radius": "radius",
    "normal": "normal",
    "normalX": "normalX",
    "normalY": "normalY",
    "normalZ": "normalZ",
    "center": "center",
    "centerX": "centerX",
    "centerY": "centerY",
    "centerZ": "centerZ",
    "sections": "sections",
    "degree": "degree",
}


def make_circle(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A circle curve as `circle` makes it, made by a `makeNurbCircle` node
    with `constructionHistory`, Maya's default, stored without. Returns the
    transform to select and what Maya returns."""
    check_flags("circle", flags, ("name", "constructionHistory", *_CIRCLE_VALUES))
    scene = names.scene
    linear = scene.units.size("linear")
    normal = [float(v) for v in flags.get("normal", (0, 0, 1))]
    center = [float(v) * linear for v in flags.get("center", (0, 0, 0))]
    for index, axis in enumerate("XYZ"):
        if flags.get(f"normal{axis}") is not None:
            normal[index] = float(flags[f"normal{axis}"])
        if flags.get(f"center{axis}") is not None:
            center[index] = float(flags[f"center{axis}"]) * linear
    curve = primitives.circle(
        float(flags.get("radius", 1.0)) * linear,
        (normal[0], normal[1], normal[2]),
        (center[0], center[1], center[2]),
        int(flags.get("sections", 8)),
        int(flags.get("degree", 3)),
    )
    creator = None
    if flags.get("constructionHistory", True):
        _check_name(flags)
        # Maya makes the creator node first
        creator = _create(
            names, wiring, "makeNurbCircle", next_name(scene, "makeNurbCircle")
        )
    holder, shape = _transform_and_shape(
        names, wiring, flags, "nurbsCircle", "nurbsCurve"
    )
    name = names.name(shape)
    set_attr(wiring(), (f"{name}.visibility",), {"keyable": False})
    made = [names.name(holder)]
    if not flags.get("constructionHistory", True):
        scene._set_geometry(shape, curve)
        return holder, made
    set_attr(wiring(), (f"{name}.tweak", True), {})
    assert creator is not None  # made above with history
    creator_name = names.name(creator)
    _set_given(wiring(), creator_name, flags, _CIRCLE_VALUES)
    connect_attr(scene, wiring(), (f"{creator_name}.outputCurve", f"{name}.create"), {})
    made.append(creator_name)
    return holder, made


def _check_name(flags: dict[str, Any]) -> None:
    """Refuse a name no node can have, before a node is made."""
    if flags.get("name"):
        legal_name(str(flags["name"]))


def _transform_and_shape(
    names: Names,
    wiring: Callable[[], Wiring],
    flags: dict[str, Any],
    default: str,
    shape_type: str,
) -> tuple[Node, Node]:
    """A transform named after `name` or `default` with a number, and its
    shape named as Maya names it, `Shape` before the number."""
    scene = names.scene
    if flags.get("name"):
        # A name only a node under another parent has is kept
        base = in_namespace(names, legal_name(str(flags["name"])))
        transform = _free_name(scene, base, True, None)
    else:
        transform = next_name(scene, in_namespace(names, default))
    stem = transform.rstrip("0123456789")
    holder = _create(names, wiring, "transform", transform)
    shape_name = f"{stem}Shape{transform[len(stem) :]}"
    if flags.get("name"):
        # A name given goes whole before `Shape`, with the number it got
        shape_name = f"{transform}Shape"
    return holder, _create(names, wiring, shape_type, shape_name, names.name(holder))


def _set_given(
    wiring: Wiring, node: str, flags: dict[str, Any], values: dict[str, str]
) -> None:
    """Set the plugs of a creator node the flags given name."""
    for flag, plug in values.items():
        if flags.get(flag) is None:
            continue
        value = flags[flag]
        given = tuple(value) if isinstance(value, (list, tuple)) else (value,)
        set_attr(wiring, (f"{node}.{plug}", *given), {})
