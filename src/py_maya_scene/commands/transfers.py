"""`transferAttributes`, and the mesh its node gives, with points taken from the
closest ones of another mesh, or points and UVs from a mesh with the same
faces. Measured in Maya 2022 and 2025."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Sequence

from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity as rounded
from .attributes import resolved, value_of
from .closest import Triangles, flat, uv_places, vertex_places
from .deformer_making import check_made, deform_shapes, deformer_name, members_of
from .deformers import _elements
from .edits import connect_attr, set_attr
from .flags import check_flags, strings
from .geometry import shaped_mesh
from .mesh_queries import meshes_of
from .nurbs import blended
from .transforms import inverse, parent_matrix, point

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

# The attribute each flag sets
_VALUES = {
    "transferPositions": "pos",
    "transferNormals": "nml",
    "transferUVs": "uvs",
    "transferColors": "col",
    "sampleSpace": "spa",
    "sourceUvSet": "suv",
    "targetUvSet": "tuv",
    "sourceColorSet": "scs",
    "targetColorSet": "tcs",
    "sourceUvSpace": "sus",
    "targetUvSpace": "tus",
    "searchMethod": "mtd",
    "flipUVs": "fuv",
    "colorBorders": "clb",
}
# Sample spaces
_WORLD, _LOCAL, _UV, _COMPONENT, _TOPOLOGY = 0, 1, 3, 4, 5


def transfer_attributes(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> list[str]:
    """The node that gives the last mesh named what is asked of the others."""
    check_made(flags)
    check_flags("transferAttributes", flags, ("name", *_VALUES))
    words = strings(args)
    if not words:
        raise RuntimeError("At least one surface must be selected or specified")
    sources = []
    for word in words[:-1]:
        meshes = meshes_of(names, word.partition(".")[0])
        if len(meshes) != 1:
            raise NotImplementedError(f"transferAttributes from {word}, no mesh")
        sources += meshes
    if "." in words[-1]:
        raise NotImplementedError(f"transferAttributes to {words[-1]}, part of a mesh")
    members = members_of(wiring(), words[-1:])
    if not members:
        raise RuntimeError("No deformable objects selected.")
    if len(members) > 1 or members[0][0].type != "mesh":
        raise NotImplementedError(f"transferAttributes to {words[-1]}, not one mesh")
    target = members[0][0]
    name = deformer_name(names, flags, "transferAttributes")
    made = deform_shapes(names, wiring, "transferAttributes", name, members)
    node = names.name(made)
    for index, (source, path) in enumerate(reversed(sources)):
        plugs = f"{names.name(source, path)}.worldMesh[0]", f"{node}.src[{index}]"
        connect_attr(names.scene, wiring(), plugs, {})
    for flag, attribute in _VALUES.items():
        value = flags.get(flag)
        if value is not None:
            plug = f"{node}.{attribute}"
            if isinstance(value, str):
                set_attr(wiring(), (plug, value), {"type": "string"})
            else:
                # Maya takes numbers out of the range of the attribute
                made.attr(attribute)._write(value, bounded=False)
    set_attr(wiring(), (f"{names.name(target)}.displayColors", True), {})
    return [node]


def transferred(wiring: Wiring, node: Node, mesh: geo.Mesh, shape: Node) -> geo.Mesh:
    """The mesh a `transferAttributes` node makes of the one of a shape."""
    state = value_of(wiring, node, "nodeState")
    if state == 1:
        return mesh
    if state:
        raise NotImplementedError(f"{node.name} with another nodeState")
    given = []
    for index in _elements(wiring, node, "src"):
        found = wiring.into(node.attr(f"src[{index}]"))
        if found is not None:
            given.append(found[1].node)
    if not given:
        return mesh
    if len(given) > 1:
        raise NotImplementedError(f"{node.name}, which takes several meshes")
    taken = shaped_mesh(wiring, given[0])
    space = value_of(wiring, node, "spa")
    if value_of(wiring, node, "nml"):
        raise NotImplementedError(f"the normals {node.name} gives")
    if value_of(wiring, node, "col") and taken.colour_sets:
        raise NotImplementedError(f"the colours {node.name} gives")
    same = taken.faces == mesh.faces and taken.edges == mesh.edges
    if space in (_COMPONENT, _TOPOLOGY) and not same:
        names = {kept[0] for kept in taken.uv_sets} - {s[0] for s in mesh.uv_sets}
        added = names and value_of(wiring, node, "uvs") == 2
        if added or len(taken.faces) == len(mesh.faces):
            # Maya adds the sets with no UVs, and hides them from some queries
            raise NotImplementedError(f"{node.name} between meshes joined otherwise")
        # Maya then transfers nothing
        return mesh
    if value_of(wiring, node, "pos"):
        points = _points(wiring, node, mesh, taken, (shape, given[0]), space)
        mesh = mesh._replace(points=points)
    sets = value_of(wiring, node, "uvs")
    if sets:
        if space not in (_COMPONENT, _TOPOLOGY):
            raise NotImplementedError(f"the UVs {node.name} gives in this space")
        mesh = _with_uvs(wiring, node, mesh, taken, sets == 1)
    return mesh


def _points(
    wiring: Wiring,
    node: Node,
    mesh: geo.Mesh,
    taken: geo.Mesh,
    shapes: tuple[Node, Node],
    space: int,
) -> list[float]:
    if space in (_COMPONENT, _TOPOLOGY):
        return taken.points
    if value_of(wiring, node, "mtd") != 3:
        raise NotImplementedError(f"{node.name} with another searchMethod")
    found: list[float] = []
    places = vertex_places(mesh)
    if space == _UV:
        if len(mesh.uv_sets) != 1 or len(taken.uv_sets) != 1:
            raise NotImplementedError(f"{node.name} by the UVs of several sets")
        corners, uvs = flat(taken, 0)
        cut, points = Triangles(taken, uvs, corners), vertex_places(taken)
        for place in uv_places(mesh, 0):
            spot = cut.nearest(place)[0]
            around = [points[vertex] for vertex in cut.around(spot)]
            found += [rounded(number) for number in blended(around, 0, spot.shares)]
    elif space == _LOCAL:
        cut = Triangles(taken)
        for place in places:
            found += [rounded(number) for number in cut.nearest(place)[0].point]
    elif space == _WORLD:
        own, other = (parent_matrix(wiring, shape.paths[0]) for shape in shapes)
        back = inverse(own)
        cut = Triangles(taken, [_moved(place, other) for place in vertex_places(taken)])
        for place in places:
            spot = cut.nearest(_moved(place, own))[0]
            found += _moved([rounded(number) for number in spot.point], back)
    else:
        raise NotImplementedError(f"{node.name} in this sampleSpace")
    return found


def _moved(place: Sequence[float], matrix: Sequence[float]) -> list[float]:
    return [rounded(number) for number in point(list(place), list(matrix))]


def _with_uvs(
    wiring: Wiring, node: Node, mesh: geo.Mesh, taken: geo.Mesh, single: bool
) -> geo.Mesh:
    """A mesh with the UV sets of another, or its current one alone in place
    of the one of the mesh."""
    uv_sets = list(mesh.uv_sets)
    copied = taken.uv_sets
    if single:
        first = _set_index(taken, resolved(wiring, node.attr("suv")))
        copied = copied[first : first + 1]
    if not any(uvs for _, uvs, _ in copied):
        # Maya then gives numbers it never set
        raise NotImplementedError(f"the UVs {node.name} takes from none")
    if single:
        index = _set_index(mesh, resolved(wiring, node.attr("tuv")))
        uv_sets[index] = (uv_sets[index][0], *copied[0][1:])
        return mesh._replace(uv_sets=uv_sets)
    held = [kept[0] for kept in uv_sets]
    for kept in copied:
        if kept[0] in held:
            uv_sets[held.index(kept[0])] = kept
        else:
            uv_sets.append(kept)
    return mesh._replace(uv_sets=uv_sets)


def _set_index(mesh: geo.Mesh, name: str | None) -> int:
    if not name:
        return mesh.current_uv
    names = [kept[0] for kept in mesh.uv_sets]
    if name not in names:
        raise NotImplementedError(f"the UV set {name}, which a mesh lacks")
    return names.index(name)
