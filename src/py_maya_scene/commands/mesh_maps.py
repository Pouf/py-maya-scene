"""`polyPlanarProjection`, `polyProjection`, `polyForceUV` and `polyTransfer`,
which lay out the UVs of a mesh, `polyHole` and `polyCompare`. Measured in Maya
2022 and 2025."""

from __future__ import annotations

import logging
from itertools import chain
from typing import TYPE_CHECKING, Any

from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity as rounded
from ..resolvers.file_attributes import maya_year
from . import polygons
from .components import components, is_component, sizes
from .flags import COMMAND_ERROR, check_flags, strings
from .geometry import shaped_mesh, stored, tweaks
from .mesh_edits import Left
from .mesh_queries import meshes_of
from .point_edits import write_tweaks
from .polygon_edits import _Asked, _asked, _edit, _mesh_of
from .transforms import parent_matrix, point

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ..models.node import Node
    from .components import Counts
    from .connections import Wiring
    from .selection import Selected

log = logging.getLogger(__name__)

# The axes U and V go along, and the way, by the axis projected along
_SIDES = {
    "x": ((2, -1.0), (1, 1.0)),
    "y": ((0, 1.0), (2, -1.0)),
    "z": ((0, 1.0), (1, 1.0)),
}
# The corners of a face `polyForceUV` spreads on the whole UV space
_UNIT = ([0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0])


class _Map:
    """The current UV set of a mesh, to lay out the faces `chosen` again."""

    def __init__(self, mesh: geo.Mesh, chosen: list[int]) -> None:
        if not mesh.uv_sets:
            raise NotImplementedError("new UVs for a mesh with no UV set")
        self.mesh = mesh
        self.chosen = chosen
        self.draft = polygons.Draft(mesh)
        _, uvs, ids = mesh.uv_sets[mesh.current_uv]
        self.uvs: list[list[float]] = [uvs[i : i + 2] for i in range(0, len(uvs), 2)]
        self.ids = list(ids) or [-1] * len(mesh.faces)

    def corners(self, face: int) -> list[polygons.Corner]:
        return list(chain(*self.draft.faces[face].loops))

    def edited(self) -> polygons.Edited:
        name = self.mesh.uv_sets[self.mesh.current_uv][0]
        flat = list(chain(*self.uvs))
        uv_sets = list(self.mesh.uv_sets)
        uv_sets[self.mesh.current_uv] = (
            name,
            *polygons._renumbered(flat, 2, self.ids),
        )
        return polygons.unchanged(self.mesh._replace(uv_sets=uv_sets))


def _faces(asked: _Asked) -> list[int]:
    picked = asked.picked("f", "vtx", "e")
    if picked is None:
        return list(range(sizes(asked.mesh, "f")[0]))
    return sorted(picked)


def _projected(asked: _Asked) -> tuple[_Map, dict[int, int]]:
    """The mesh with one UV for each vertex of the faces, and their numbers.
    The UVs no other face uses are taken again first."""
    faces = _faces(asked)
    made = _Map(asked.mesh, faces)
    sources = [corner.source for face in faces for corner in made.corners(face)]
    own = set(sources)
    others = {number for at, number in enumerate(made.ids) if at not in own}
    free = sorted({made.ids[at] for at in sources} - others - {-1})
    at: dict[int, int] = {}
    for face in faces:
        for corner in made.corners(face):
            vertex = made.draft.start(corner)
            if vertex not in at:
                if len(at) < len(free):
                    at[vertex] = free[len(at)]
                else:
                    at[vertex] = len(made.uvs)
                    made.uvs.append([0.0, 0.0])
            made.ids[corner.source] = at[vertex]
    return made, at


def _pair(flags: dict[str, Any], flag: str, usual: tuple[float, ...]) -> list[float]:
    value = flags.get(flag)
    return [float(number) for number in (usual if value is None else value)]


def _project(
    wiring: Wiring,
    selected: list[Selected],
    asked: _Asked,
    axis: str,
    centre: list[float] | None = None,
    size: list[float] | None = None,
    square: bool = False,
) -> tuple[_Map, dict[int, int]]:
    """Lay faces out flat as seen along an axis of the world, in the box of
    `centre` and `size`, in the one of the faces selected before, or in their
    own."""
    made, numbers = _projected(asked)
    if not numbers:
        raise NotImplementedError(f"{asked.command} of no face")
    matrix = parent_matrix(wiring, asked.node.paths[0])
    boxed: set[int] = set()
    for entry in selected:
        if entry.node is asked.node and entry.rest == "f":
            for face in entry.picked:
                boxed.update(made.draft.start(corner) for corner in made.corners(face))
    places = {}
    for vertex in boxed.union(numbers):
        found = point(made.draft.points[vertex], matrix)
        places[vertex] = [rounded(number) for number in found]
    lows, highs = [], []
    for way in range(3):
        row = [places[vertex][way] for vertex in boxed or numbers]
        lows.append(min(row))
        highs.append(max(row))
    if centre is None:
        centre = [(low + high) / 2 for low, high in zip(lows, highs)]
    sides = _SIDES[axis]
    sizes = size or [highs[way] - lows[way] for way, _ in sides]
    if square:
        sizes = [max(sizes)] * 2
    for (_, sign), length in zip(sides, sizes):
        other_unit = asked.node.scene.units.size("linear") != 1
        if length < 1e-4 and (sign < 0 or boxed or other_unit):
            # Maya turns the faces first, and stretches what that leaves
            raise NotImplementedError(f"{asked.command} of faces seen edge on")
    for vertex, number in numbers.items():
        place = places[vertex]
        uv = []
        for (way, sign), length in zip(sides, sizes):
            offset = sign * (place[way] - centre[way])
            uv.append(rounded(0.5 + offset / length if length else 0.5))
        made.uvs[number] = uv
    return made, numbers


def _axis(asked: _Asked, flags: dict[str, Any]) -> str:
    axis = str(flags.get("mapDirection") or "z")
    if axis not in _SIDES:
        raise NotImplementedError(f"{asked.command} -mapDirection {axis}")
    return axis


def _edit_apart(wiring: Wiring, node: Node, made: polygons.Edited) -> None:
    """Give a shape a mesh of the points it has, its tweaks left apart."""
    held = tweaks(node)
    _edit(
        wiring,
        node,
        made._replace(mesh=made.mesh._replace(points=_points(wiring, node))),
    )
    if held:
        write_tweaks(node.attr("pt"), held)


def _points(wiring: Wiring, node: Node) -> list[float]:
    mesh = stored(wiring, node)
    assert isinstance(mesh, geo.Mesh)  # told by the type of the shape
    return mesh.points


def _laid(wiring: Wiring, asked: _Asked, made: _Map) -> Left:
    _edit(wiring, asked.node, made.edited())
    picked = None if asked.parts is None else made.chosen
    return Left(asked.node, "f", len(made.draft.faces), picked)


def planar_projection(
    selected: list[Selected],
    wiring: Wiring,
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Left:
    """Lay faces out flat as seen along the axis `mapDirection` names, to fill
    the UV space. `projectionCenter` and `projectionScale` give a rectangle
    seen along z instead, whatever the axis named."""
    handled = (
        "imageCenter",
        "imageScale",
        "mapDirection",
        "projectionCenter",
        "projectionScale",
    )
    asked = _asked(wiring, "polyPlanarProjection", args, flags, handled)
    centre = size = None
    if flags.get("projectionCenter") is not None:
        centre = _pair(flags, "projectionCenter", ())
    if flags.get("projectionScale") is not None:
        size = [abs(length) for length in _pair(flags, "projectionScale", ())]
    if (centre or size) and asked.node.scene.units.size("linear") != 1:
        raise NotImplementedError("polyPlanarProjection in a box in this unit")
    axis = _axis(asked, flags)
    if centre or size:
        axis = "z"
        centre = centre or [0.0, 0.0, 0.0]
        size = size or [1.0, 1.0]
    made, numbers = _project(wiring, selected, asked, axis, centre, size)
    centre_u, centre_v = _pair(flags, "imageCenter", (0.5, 0.5))
    scale_u, scale_v = _pair(flags, "imageScale", (1.0, 1.0))
    for number in numbers.values():
        u, v = made.uvs[number]
        made.uvs[number] = [
            rounded(centre_u + scale_u * (u - 0.5)),
            rounded(centre_v + scale_v * (v - 0.5)),
        ]
    return _laid(wiring, asked, made)


def projection(
    selected: list[Selected],
    wiring: Wiring,
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Left:
    """Lay faces out flat as `planar_projection` does, their proportions kept
    with `keepImageRatio`."""
    handled = ("insertBeforeDeformers", "keepImageRatio", "mapDirection", "type")
    asked = _asked(wiring, "polyProjection", args, flags, handled)
    if str(flags.get("type") or "").lower() != "planar":
        raise NotImplementedError("polyProjection of another type than Planar")
    if asked.parts is None:
        raise NotImplementedError("polyProjection of an object, rather than its faces")
    square = bool(flags.get("keepImageRatio"))
    axis = _axis(asked, flags)
    made, _ = _project(wiring, selected, asked, axis, square=square)
    return _laid(wiring, asked, made)


def force_uv(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """Spread each face named on the whole UV space with `unitize`, in the
    order they are named."""
    check_flags("polyForceUV", flags, ("unitize",))
    if not flags.get("unitize"):
        raise NotImplementedError("polyForceUV without unitize")
    flags = {"constructionHistory": False}
    found: dict[Node, tuple[_Asked, dict[int, None]]] = {}
    for given in [(word,) for word in strings(args)] or [()]:
        asked = _asked(wiring, "polyForceUV", given, flags)
        if asked.parts is None:
            raise NotImplementedError("polyForceUV of an object, rather than its faces")
        _, faces = found.setdefault(asked.node, (asked, {}))
        faces.update(dict.fromkeys(sorted(asked.picked("f") or ())))
    edited = []
    for node, (asked, faces) in found.items():
        edited.append((node, _unitized(asked, list(faces))))
    for node, made in edited:
        _edit_apart(wiring, node, made)


def _unitized(asked: _Asked, faces: list[int]) -> polygons.Edited:
    made = _Map(asked.mesh, faces)
    uses: dict[int, set[int]] = {}
    for face in range(len(made.draft.faces)):
        for corner in made.corners(face):
            uses.setdefault(made.ids[corner.source], set()).add(face)
    for face in made.chosen:
        corners = made.corners(face)
        if len(corners) != 4:
            raise NotImplementedError("polyForceUV of a face with no four sides")
        for corner, place in zip(corners, _UNIT):
            number = made.ids[corner.source]
            if number < 0 or uses[number] != {face}:
                if number >= 0:
                    uses[number].discard(face)
                number = len(made.uvs)
                made.uvs.append([])
                uses[number] = {face}
                made.ids[corner.source] = number
            made.uvs[number] = list(place)
    return made.edited()


def transfer(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """Give a mesh the UV sets of `alternateObject`, which has the same
    faces."""
    flags = dict(flags)
    other = flags.pop("alternateObject", None)
    wanted = flags.pop("uvSets", False)
    asked = _asked(wiring, "polyTransfer", args, flags)
    meshes = []
    if other and wiring.names.find(str(other)):
        meshes = meshes_of(wiring.names, str(other))
    if not meshes:
        log.warning("Can't perform polyTransfer1 on selection")
        return
    if not wanted:
        raise NotImplementedError("polyTransfer without uvSets")
    mesh, source = asked.mesh, shaped_mesh(wiring, meshes[0][0])
    if source.faces != mesh.faces:
        raise NotImplementedError("polyTransfer between meshes joined otherwise")
    given = {kept[0]: kept for kept in source.uv_sets}
    uv_sets = []
    for name, _, _ in mesh.uv_sets:
        # The sets the other mesh lacks are emptied
        uv_sets.append(given.pop(name, (name, [], [-1] * len(mesh.faces))))
    made = mesh._replace(uv_sets=[*uv_sets, *given.values()])
    _edit(wiring, asked.node, polygons.unchanged(made))


# Holes


def _holes(mesh: geo.Mesh) -> list[int]:
    return list(mesh.invisible_faces.indices) if mesh.invisible_faces else []


def hole(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[int] | None:
    """Make faces holes, or whole again with `assignHole` off. With `query`,
    the faces of the first mesh that are."""
    check_flags("polyHole", flags, ("assignHole", "query"))
    names = wiring.names
    words = strings(args)
    if flags.get("query"):
        meshes = []
        for word in words:
            meshes += meshes_of(names, word.partition(".")[0])
        if not meshes:
            raise RuntimeError(COMMAND_ERROR)
        mesh = shaped_mesh(wiring, meshes[0][0])
        return _holes(mesh) or None
    chosen: Node | None = None
    faces: set[int] = set()
    known: Counts = {}
    for word in words:
        if not is_component(names, word):
            names.pick(word)
            raise RuntimeError(COMMAND_ERROR)
        (part,) = components(wiring, [word], known)
        if part.node.type != "mesh" or part.kind != "f":
            raise RuntimeError(COMMAND_ERROR)
        # Maya passes the faces of other meshes over
        chosen = chosen or part.node
        if part.node is chosen:
            faces.update(part.picked)
    if chosen is None:
        raise RuntimeError(COMMAND_ERROR)
    mesh = _mesh_of(wiring, chosen, "polyHole")
    found = set(_holes(mesh))
    if flags.get("assignHole", True):
        found |= faces
    else:
        found -= faces
    kept = geo.ComponentData(1, sorted(found), None) if found else None
    made = polygons.unchanged(mesh._replace(invisible_faces=kept))
    _edit_apart(wiring, chosen, made)
    return None


# Comparison


# How far apart two points can be, and two UVs on each axis
_NEAR = 1e-5
_NEAR_UV = rounded(1e-3)
_COMPARED = {
    "vertices": 1,
    "edges": 2,
    "faceDesc": 4,
    "uvSets": 8,
    "uvSetIndices": 16,
    "colorSets": 32,
    "colorSetIndices": 64,
    "userNormals": 128,
}


def _apart(a: Sequence[float], b: Sequence[float], size: int, reach: float) -> bool:
    """Whether rows of numbers differ in count or by more than `reach`."""
    if len(a) != len(b):
        return True
    for first in range(0, len(a), size):
        if (
            polygons.length_between(a[first : first + size], b[first : first + size])
            > reach
        ):
            return True
    return False


def compare(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> int:
    """What differs between two meshes, as the sum of 1 for the vertices, 2 for
    the edges, 4 for the faces, 8 and 16 for the UVs, 32 and 64 for the colours
    and 128 for the normals. All of it with no flag."""
    check_flags("polyCompare", flags, tuple(_COMPARED))
    names = wiring.names
    meshes = []
    for word in strings(args):
        meshes += meshes_of(names, word.partition(".")[0])
    if len(meshes) != 2 or len(args) != 2:
        raise RuntimeError(
            "polyCompare requires exactly 2 valid Polygonal Geometry objects."
        )
    a, b = (shaped_mesh(wiring, node) for node, _ in meshes)
    # Maya 2022 only counts the UVs
    year = maya_year(names.scene.version)
    uvs = uv_ids = False
    for (_, values, ids), (_, others, other_ids) in zip(a.uv_sets, b.uv_sets):
        if len(values) != len(others):
            uvs = True
        elif year > 2022 and _apart(values, others, 1, _NEAR_UV):
            if year < 2025:
                raise NotImplementedError(f"polyCompare of other UVs in {year}")
            uvs = True
        uv_ids |= ids != other_ids
    colours = colour_ids = False
    for kept, other in zip(a.colour_sets, b.colour_sets):
        colours |= _apart(kept[2], other[2], 1, _NEAR)
        colour_ids |= kept[3] != other[3]
    found = {
        "vertices": _apart(a.points, b.points, 3, _NEAR),
        "edges": a.edges != b.edges,
        "faceDesc": a.faces != b.faces,
        "uvSets": uvs,
        "uvSetIndices": uv_ids,
        "colorSets": colours,
        "colorSetIndices": colour_ids,
        "userNormals": _apart(a.normals, b.normals, 3, _NEAR),
    }
    asked = [flag for flag in _COMPARED if flags.get(flag)] or list(_COMPARED)
    given = {flag for flag in asked if found[flag]}
    for flag, kept, other in (
        ("uvSet", a.uv_sets, b.uv_sets),
        ("colorSet", a.colour_sets, b.colour_sets),
    ):
        if len(kept) != len(other):
            # Maya tells it whatever the flags, and no more of these sets
            given.add(f"{flag}s")
            given.discard(f"{flag}Indices")
    return sum(_COMPARED[flag] for flag in given)
