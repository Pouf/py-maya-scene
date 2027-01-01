"""Commands that change the polygons of a mesh with no history, or make meshes
of others: `polyDelFacet`, `polyMergeVertex`, `polyUnite`, `polySeparate` and
the like. Measured in Maya 2022 and 2025."""

from __future__ import annotations

import math
import re
from itertools import chain
from typing import TYPE_CHECKING, Any, NamedTuple

from ..binary import geometry as geo
from ..binary.scene_chunks import encode_components
from ..resolvers.file_attributes import maya_year
from . import component_sets, extrusions, polygons, subdivisions
from .boxes import exact_world_bounding_box
from .component_names import ranges
from .component_sets import put, put_rest
from .components import component_of, is_component, sizes
from .edits import asked_name, next_name, set_attr
from .flags import COMMAND_ERROR, FAILED, check_flags, check_no_history, strings
from .geometry import has_history, keep_mesh, own_tags, shaped, stored, tweaks
from .mesh_edits import LOCKED_MESH, one_mesh
from .mesh_queries import converted, face_edges
from .names import in_namespace
from .node_edits import _taken, create_named
from .node_removal import delete
from .nodes import _hierarchy, _intermediate, is_a
from .point_edits import write_tweaks
from .shape_edits import dress_mesh, shade
from .transforms import parent_matrix

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from ..models.node import Node
    from ..storage.base import Geometry
    from .components import Components
    from .connections import Wiring
    from .names import Named, Names
    from .point_edits import Change

_TAGGED = re.compile(r"(\w+)\[(\d+)(?::(\d+))?\]")


class Left(NamedTuple):
    """The components a command leaves selected."""

    node: Node
    kind: str
    # How many the mesh had when they were named
    count: int
    # None for all of them, which Maya writes `[*]`
    picked: Collection[int] | None
    # Whether each is named alone
    apart: bool = False


class _Asked(NamedTuple):
    """The mesh a command is for."""

    command: str
    node: Node
    # With the tweaks of the shape in its points
    mesh: geo.Mesh
    # None for the mesh as a whole
    parts: list[Components] | None

    def picked(self, kind: str, *others: str) -> set[int] | None:
        """The components of a kind the words name or touch, by those of the
        kind itself or of `others`."""
        if self.parts is None:
            return None
        kinds: dict[str, set[Any]] = {}
        for part in self.parts:
            if part.kind != kind and part.kind not in others:
                raise NotImplementedError(f"{self.command} of {part.kind} components")
            kinds.setdefault(part.kind, set()).update(part.picked)
        return set(converted(self.mesh, kinds, kind, False, False))


def _mesh_of(wiring: Wiring, node: Node, command: str) -> geo.Mesh:
    if node.is_referenced:
        raise NotImplementedError(f"{command} of {node.name}, a referenced mesh")
    if has_history(wiring, node):
        raise NotImplementedError(f"{command} of {node.name}, a mesh with history")
    if len(node.paths) > 1:
        raise NotImplementedError(f"{command} of the instanced {node.name}")
    if node.attr("pt").locked:
        raise NotImplementedError(f"{command} of {node.name}, whose tweaks are locked")
    if node.locked:
        if command == "delete":
            raise RuntimeError(f"Cannot delete locked node '{node.name}'.")
        raise RuntimeError(f"{LOCKED_MESH}\n{FAILED.format(command)}")
    mesh = shaped(wiring, node)
    assert isinstance(mesh, geo.Mesh)  # told by the type of the shape
    if not mesh.faces:
        raise NotImplementedError(f"{command} of {node.name}, a mesh with no faces")
    return mesh


def _asked(
    wiring: Wiring,
    command: str,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    handled: tuple[str, ...] = (),
) -> _Asked:
    check_no_history(command, flags, handled)
    node, _, parts = one_mesh(wiring, args)
    return _Asked(command, node, _mesh_of(wiring, node, command), parts)


def _between_versions(node: Node) -> bool:
    """Whether the Maya of the scene is one between those measured."""
    return 2022 < maya_year(node.scene.version) < 2025


def _check_measured(node: Node, what: str, held: Collection[Any]) -> None:
    """Refuse the sets or the component tags of a mesh in a Maya between
    those measured."""
    if held and _between_versions(node):
        raise NotImplementedError(f"the {what} of {node.name} in this Maya")


# Component tags


def _tag_numbers(node: Node, texts: list[str]) -> tuple[str, set[int]]:
    """The kind and the numbers of the components of a tag, no kind for a
    tag of none."""
    kinds = set()
    picked: set[int] = set()
    for text in texts:
        match = _TAGGED.fullmatch(text)
        if match is None:
            raise NotImplementedError(f"the component tags {text} of {node.name}")
        kind, first, last = match.groups()
        kinds.add(kind)
        picked.update(range(int(first), int(last or first) + 1))
    if len(kinds) > 1:
        raise NotImplementedError(f"tags of several kinds of {node.name}")
    return (kinds.pop() if kinds else ""), picked


def _tags_given(node: Node, mesh: geo.Mesh) -> list[tuple[str, list[str]]]:
    """The component tags the mesh of a shape gives along. That of a `.mb`
    may lack those the attributes of the shape hold."""
    held = {name for name, _ in geo.decode_tags(mesh.sections)}
    tags = [(name, texts) for name, texts in own_tags(node) if name in held]
    _check_measured(node, "component tags", tags)
    return tags


def _tags_now(node: Node, made: polygons.Edited) -> list[tuple[str, list[str]]]:
    """The component tags of a mesh once edited. Maya 2022 keeps their numbers
    and drops those past the end."""
    tags = own_tags(node)
    _check_measured(node, "component tags", tags)
    found = []
    for name, texts in tags:
        kind, picked = _tag_numbers(node, texts)
        if kind and kind not in made.origins:
            raise NotImplementedError(f"the component tags of {node.name}")
        if not kind:
            left = picked
        elif maya_year(node.scene.version) < 2025:
            count = len(made.origins[kind])
            left = {number for number in picked if number < count}
        else:
            left = made.now(kind, picked)
        found.append((name, ranges(kind, sorted(left)) if left else []))
    return found


def _tagged(mesh: geo.Mesh, tags: list[tuple[str, list[str]]]) -> geo.Mesh:
    """A mesh that holds component tags."""
    held = []
    for name, texts in sorted(tags):
        held.append((name, encode_components(texts, grouped=True)))
    return mesh._replace(sections=geo.encode_tags(held) if held else b"")


# Edits of one mesh


def _store(node: Node, mesh: geo.Mesh, tags: list[tuple[str, list[str]]]) -> None:
    """Give a shape another mesh."""
    node.scene._drop_geometry(node)
    for index, (_, texts) in zip(node.attr("gtag")._element_indices(), tags):
        node.attr(f"gtag[{index}].gtagcmp")._store_data(texts, "componentList")
    keep_mesh(node, mesh)


def _edit(wiring: Wiring, node: Node, made: polygons.Edited) -> None:
    """Give a shape the mesh an edit made of its own."""
    _change(wiring, node, made)()


def _change(
    wiring: Wiring, node: Node, made: polygons.Edited, current: bool = False
) -> Change:
    """What gives a shape the mesh an edit made of its own. The components in
    sets and in tags follow, and the object groups get new `groupId` nodes, in
    the namespace of the shape or in the `current` one."""
    groups = sorted(component_sets.groups_of(wiring, node), key=lambda g: g.index)
    _check_measured(node, "sets", groups)
    members: list[set[int] | None] = []
    for group in groups:
        if not group.picked:
            members.append(None)
        elif group.kind == "map" and "map" not in made.origins:
            # Maya keeps the numbers, and a group with none left
            count = sizes(made.mesh, "map")[0]
            members.append({number for number in group.picked if number < count})
        else:
            members.append(made.now(group.kind, group.picked) or None)
    component_sets.check_groups(wiring, node, groups)
    tags = _tags_now(node, made)
    _check_pins(node, stored(wiring, node), made.mesh)

    def change() -> None:
        _store(node, _tagged(made.mesh, tags), tags)
        component_sets.renew(wiring, node, groups, members, current)

    return change


def _check_pins(node: Node, before: Geometry, after: geo.Mesh) -> None:
    """Refuse other UVs for a mesh with pinned ones, which go by number."""
    assert isinstance(before, geo.Mesh)  # told by the type of the shape
    if before.pins and [s[1] for s in before.uv_sets] != [s[1] for s in after.uv_sets]:
        raise NotImplementedError(f"other UVs for {node.name}, which has pinned ones")


def faces_named(
    names: Names, args: tuple[Any, ...]
) -> tuple[dict[str, list[str]], tuple[str, ...]]:
    """The faces among what `delete` is given, by the path of their mesh, and
    the other words."""
    faces: dict[str, list[str]] = {}
    others = []
    for word in strings(args):
        if not is_component(names, word):
            names.pick(word.partition(".")[0])
            others.append(word)
            continue
        shape, path, kind, _ = component_of(names, word)
        if kind != "f" or shape.type != "mesh":
            raise NotImplementedError(f"delete of {word}")
        faces.setdefault(path, []).append(word)
    return faces, tuple(others)


def without_faces(wiring: Wiring, words: list[str]) -> Change:
    """What removes faces of a mesh for `delete`."""
    asked = _asked(wiring, "delete", tuple(words), {"constructionHistory": False})
    return _change(wiring, asked.node, _keep(asked, _left(asked)), True)


def _left(asked: _Asked) -> list[int]:
    """The faces of a mesh other than those named."""
    gone = asked.picked("f")
    if gone is None:
        return []
    return [f for f in range(sizes(asked.mesh, "f")[0]) if f not in gone]


def _keep(asked: _Asked, kept: list[int]) -> polygons.Edited:
    """A mesh of some of its faces, of the last one when none is left."""
    count = sizes(asked.mesh, "f")[0]
    return polygons.keep_faces(asked.mesh, kept or [count - 1])


def delete_faces(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Left:
    """Remove faces of a mesh with the vertices and edges no other face uses.
    The last face of a mesh stays when all go."""
    asked = _asked(wiring, "polyDelFacet", args, flags)
    kept = _left(asked)
    _edit(wiring, asked.node, _keep(asked, kept))
    return Left(asked.node, "f", 1, [] if kept else [0])


def merge_vertices(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Left:
    handled = ("distance", "alwaysMergeTwoVertices", "texture", "mergeUVs")
    asked = _asked(wiring, "polyMergeVertex", args, flags, handled)
    chosen = asked.picked("vtx", "e", "f")
    distance = 0.01
    if flags.get("distance") is not None:
        # Maya leaves the sign out
        size = asked.node.scene.units.size("linear")
        distance = abs(float(flags["distance"])) * size
    both = bool(flags.get("alwaysMergeTwoVertices"))
    made = polygons.merge_vertices(asked.mesh, chosen, distance, both)
    before = sizes(asked.mesh, "vtx")[0]
    _edit(wiring, asked.node, made)
    count = sizes(made.mesh, "vtx")[0]
    if chosen is None:
        whole = None if count == before else range(count)
        return Left(asked.node, "vtx", count, whole)
    return Left(asked.node, "vtx", count, made.now("vtx", chosen))


def _degrees(node: Node, flags: dict[str, Any], flag: str) -> float:
    """The angle a flag gives in the unit of the scene, 30 when it gives none."""
    if flags.get(flag) is None:
        return 30.0
    return math.degrees(float(flags[flag]) * node.scene.units.size("angle"))


def soften_edges(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Left:
    asked = _asked(wiring, "polySoftEdge", args, flags, ("angle",))
    chosen = asked.picked("e", "f")
    made = polygons.soften(asked.mesh, chosen, _degrees(asked.node, flags, "angle"))
    _edit(wiring, asked.node, made)
    return Left(asked.node, "e", sizes(made.mesh, "e")[0], chosen)


def reverse(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Left:
    asked = _asked(wiring, "polyNormal", args, flags, ("normalMode",))
    if flags.get("normalMode"):
        raise NotImplementedError(f"polyNormal -normalMode {flags['normalMode']}")
    chosen = asked.picked("f")
    _edit(wiring, asked.node, polygons.turn_over(asked.mesh, chosen))
    return Left(asked.node, "f", sizes(asked.mesh, "f")[0], chosen)


def triangulate(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Left:
    asked = _asked(wiring, "polyTriangulate", args, flags)
    chosen = asked.picked("f")
    made = polygons.triangulate(asked.mesh, chosen)
    _edit(wiring, asked.node, made)
    faces = made.origins["f"]
    picked = [new for new, old in enumerate(faces) if chosen is None or old in chosen]
    return Left(asked.node, "f", len(faces), picked)


def merge_uvs(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Left:
    asked = _asked(wiring, "polyMergeUV", args, flags, ("distance", "uvSetName"))
    # With no distance every UV of a vertex merges
    distance = math.inf
    if flags.get("distance") is not None:
        distance = abs(float(flags["distance"]))
    mesh = asked.mesh
    if not mesh.uv_sets:
        raise NotImplementedError("polyMergeUV of a mesh with no UV set")
    names = [kept[0] for kept in mesh.uv_sets]
    position = mesh.current_uv
    if flags.get("uvSetName"):
        name = str(flags["uvSetName"])
        if name not in names:
            raise NotImplementedError(f"polyMergeUV in {name}, a set the mesh lacks")
        position = names.index(name)
    chosen = asked.picked("map", "vtx", "e", "f")
    count = sizes(mesh, "map")[0]
    within = range(len(mesh.uv_sets[position][1]) // 2) if chosen is None else chosen
    edited = polygons.merge_uvs(mesh, position, within, distance)
    # The set named is the current one from then on
    edited = edited._replace(current_uv=position)
    _edit(wiring, asked.node, polygons.unchanged(edited))
    if position != mesh.current_uv:
        current = f"{wiring.names.name(asked.node)}.currentUVSet"
        set_attr(wiring, (current, names[position]), {"type": "string"})
    return Left(asked.node, "map", count, chosen)


# New faces


# What the flags of extrusions are when they change nothing
_STILL = {
    "pivotX": 0,
    "pivotY": 0,
    "pivotZ": 0,
    "twist": 0,
    "taper": 1,
    "thickness": 0,
}
_EXTRUSION = (
    "divisions",
    "keepFacesTogether",
    "localTranslateZ",
    "offset",
    "smoothingAngle",
    # Extrusions are worked out in the world either way
    "worldSpace",
)


def _extrusion(
    wiring: Wiring, command: str, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[_Asked, extrusions.Extrusion]:
    asked = _asked(wiring, command, args, flags, (*_EXTRUSION, *_STILL))
    _check_values(command, flags, _STILL)
    divisions = _divisions(command, flags)
    push = _number(flags, "localTranslateZ", 0) * asked.node.scene.units.size("linear")
    return asked, extrusions.Extrusion(
        push,
        # In centimetres whatever the unit of the scene, as Maya takes it
        _number(flags, "offset", 0),
        divisions,
        _degrees(asked.node, flags, "smoothingAngle"),
        bool(_number(flags, "keepFacesTogether", 1)),
    )


def _number(flags: dict[str, Any], flag: str, usual: float) -> float:
    return usual if flags.get(flag) is None else float(flags[flag])


def _divisions(command: str, flags: dict[str, Any]) -> int:
    divisions = _number(flags, "divisions", 1)
    if divisions < 1 or divisions != int(divisions):
        raise NotImplementedError(f"{command} -divisions {flags['divisions']}")
    return int(divisions)


def _check_values(
    command: str, flags: dict[str, Any], usual: Mapping[str, float]
) -> None:
    """Refuse the flags that have another value than the usual one."""
    for flag, value in usual.items():
        if _number(flags, flag, value) != value:
            raise NotImplementedError(f"{command} -{flag} {flags[flag]}")


def extrude_faces(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Left:
    """Push faces along their normals with new faces around them."""
    asked, extrusion = _extrusion(wiring, "polyExtrudeFacet", args, flags)
    if extrusion.offset:
        raise NotImplementedError("polyExtrudeFacet -offset")
    chosen = asked.picked("f")
    matrix = parent_matrix(wiring, asked.node.path)
    made = extrusions.extrude_faces(asked.mesh, chosen, extrusion, matrix)
    _edit(wiring, asked.node, made)
    return Left(asked.node, "f", sizes(asked.mesh, "f")[0], chosen)


def extrude_edges(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Left:
    """Add faces that grow from edges."""
    asked, extrusion = _extrusion(wiring, "polyExtrudeEdge", args, flags)
    if _between_versions(asked.node):
        raise NotImplementedError("polyExtrudeEdge in this Maya")
    chosen = asked.picked("e")
    year = maya_year(asked.node.scene.version)
    matrix = parent_matrix(wiring, asked.node.path)
    made, lasts = extrusions.extrude_edges(asked.mesh, chosen, extrusion, year, matrix)
    _edit(wiring, asked.node, made)
    count = sizes(made.mesh, "e")[0]
    return Left(asked.node, "e", count, lasts, apart=True)


# What the flags of `polySmooth` are when it divides as Catmull and Clark do
_SMOOTH = {
    "continuity": 1,
    "keepBorder": 1,
    "keepHardEdge": 0,
    "method": 0,
    "osdCreaseMethod": 0,
    "osdFvarBoundary": 3,
    "osdFvarPropagateCorners": 0,
    "osdSmoothTriangles": 1,
    "osdVertBoundary": 1,
    "propagateEdgeHardness": 0,
    "subdivisionType": 0,
}
# Those of its other ways to divide
_SMOOTH_IDLE = (
    "divisionsPerEdge",
    "keepSelectionBorder",
    "keepTessellation",
    "pushStrength",
    "roundness",
    "subdivisionLevels",
)


def smooth(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Left:
    """Divide the faces of a mesh and smooth it."""
    handled = ("divisions", "smoothUVs", "keepMapBorders", "boundaryRule")
    handled += (*_SMOOTH, *_SMOOTH_IDLE)
    asked = _asked(wiring, "polySmooth", args, flags, handled)
    _check_values("polySmooth", flags, _SMOOTH)
    chosen = asked.picked("f")
    count = sizes(asked.mesh, "f")[0]
    if chosen is not None and len(chosen) < count:
        raise NotImplementedError("polySmooth of some of the faces of a mesh")
    divisions = _divisions("polySmooth", flags)
    if not _number(flags, "boundaryRule", 1):
        raise NotImplementedError("polySmooth -boundaryRule 0")
    uvs = bool(_number(flags, "smoothUVs", 0))
    if uvs and _number(flags, "keepMapBorders", 1) != 1:
        raise NotImplementedError("polySmooth -smoothUVs -keepMapBorders")
    made = subdivisions.smooth(asked.mesh, divisions, uvs)
    # The UVs in sets leave them
    made.origins["map"] = []
    _edit(wiring, asked.node, made)
    # Maya selects the faces of one division, nothing after several
    count = len(made.origins["f"])
    return Left(asked.node, "f", count, range(count) if divisions == 1 else ())


# Normals


_NORMALS = ("normalXYZ", "normalX", "normalY", "normalZ", "freezeNormal", "allLocked")


def normal_per_vertex(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """`polyNormalPerVertex`, the normals at the corners of vertices with
    `query`, else those a mesh keeps let go with `unFreezeNormal`."""
    if not flags.get("query"):
        _let_go(wiring, args, flags)
        return None
    check_flags("polyNormalPerVertex", flags, ("query", *_NORMALS))
    given = [flag for flag in _NORMALS if flags.get(flag)]
    if len(given) != 1:
        raise NotImplementedError(f"polyNormalPerVertex query of {sorted(flags)}")
    (flag,) = given
    node, _, parts = one_mesh(wiring, args)
    if parts is None or any(part.kind not in ("vtx", "vtxFace") for part in parts):
        raise RuntimeError(COMMAND_ERROR)
    mesh = shaped(wiring, node)
    assert isinstance(mesh, geo.Mesh)  # told by the type of the shape
    fans = wiring.once(node, "fans", lambda: polygons.Fans(mesh))
    corners = _corners_named(fans, parts)
    kept = wiring.once(node, "locked", lambda: polygons.locked_normals(mesh))
    if flag == "freezeNormal":
        return [kept[corner] is not None for corner in corners]
    if flag == "allLocked":
        return [all(kept[corner] is not None for corner in corners)]
    normals = wiring.once(node, "normals", lambda: polygons.corner_normals(mesh))
    if flag == "normalXYZ":
        found = []
        for corner in corners:
            found += normals[corner]
        return found
    axis = "XYZ".index(flag[-1])
    return [normals[corner][axis] for corner in corners]


def _let_go(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    check_flags("polyNormalPerVertex", flags, ("unFreezeNormal",))
    if not flags.get("unFreezeNormal"):
        raise NotImplementedError("polyNormalPerVertex that sets normals")
    words: dict[str, list[str]] = {}
    for word in strings(args):
        words.setdefault(word.partition(".")[0], []).append(word)
    # Each mesh named, with the components of it, None for the whole mesh
    asked: dict[int, tuple[Node, list[Components] | None]] = {}
    for named in words.values():
        node, _, parts = one_mesh(wiring, tuple(named))
        _, held = asked.get(id(node), (node, []))
        whole = parts is None or held is None
        asked[id(node)] = (node, None if whole else held + parts)
    freed = []
    for node, parts in asked.values():
        _mesh_of(wiring, node, "polyNormalPerVertex")
        # The tweaks stay out of the points
        mesh = stored(wiring, node)
        assert isinstance(mesh, geo.Mesh)  # told by the type of the shape
        corners = None
        if parts is not None:
            corners = _corners_named(polygons.Fans(mesh), parts)
        freed.append((node, polygons.free_normals(mesh, corners)))
    for node, mesh in freed:
        store_tweaked(node, mesh)


def store_tweaked(node: Node, mesh: geo.Mesh) -> None:
    """Give a shape its mesh with other normals, its tweaks kept."""
    moved = tweaks(node)
    _store(node, mesh, own_tags(node))
    if moved:
        write_tweaks(node.attr("pt"), moved)


def _corners_named(fans: polygons.Fans, parts: list[Components]) -> list[int]:
    """The corners of vertices or of corners named, in their order."""
    # The vertices named, with the face of a corner
    named: list[tuple[int, int | None]] = []
    for part in parts:
        if part.kind not in ("vtx", "vtxFace"):
            raise NotImplementedError(f"polyNormalPerVertex of {part.kind}")
        for number in part.picked:
            if part.kind == "vtx":
                named.append((number, None))
            else:
                named.append(divmod(number, part.counts[1]))
    around = {vertex: fans.around(vertex) for vertex, _ in named}
    corners = []
    for vertex, face in named:
        for corner, at in around[vertex]:
            if face is None or at == face:
                corners.append(corner)
    return corners


# New meshes


class _Group(NamedTuple):
    """The components of a new mesh in a set."""

    holder: Node
    kind: str
    picked: set[int]


def _groups(wiring: Wiring, node: Node, mesh: geo.Mesh) -> list[_Group]:
    """The components of a mesh in sets, then all its faces for each set the
    shape is in as a whole."""
    found = []
    groups = component_sets.groups_of(wiring, node)
    for group in sorted(groups, key=lambda group: group.index):
        if group.picked:
            found.append(_Group(group.holder, group.kind, group.picked))
    faces = set(range(sizes(mesh, "f")[0]))
    whole = [
        _Group(holder, "f", faces) for holder in component_sets.whole_sets(wiring, node)
    ]
    if len(whole) > 1:
        # The object sets come first, measured with one of them
        whole.sort(key=lambda group: is_a(group.holder, "shadingEngine"))
        if len(whole) > 2:
            raise NotImplementedError(f"{node.name}, a member of several sets")
    return found + whole


def _meshes_named(wiring: Wiring, command: str, args: tuple[Any, ...]) -> list[Named]:
    """The mesh shapes of the nodes named and of those under them, each once,
    intermediate ones left out."""
    roots: list[Named] = []
    for word in strings(args):
        if "." in word:
            raise NotImplementedError(f"{command} of {word}")
        roots += wiring.names.pick(word)
    found = []
    for node, path in _hierarchy(roots):
        if node.type == "mesh" and not _intermediate(node):
            found.append((node, path))
    return found


def _new_names(
    wiring: Wiring, flags: dict[str, Any], count: int
) -> list[tuple[str, str]]:
    """The names of new transforms and of their mesh shapes, from the `name`
    flag of a command."""
    names, scene = wiring.names, wiring.names.scene
    text = flags.get("name")
    if text is None:
        holder = next_name(scene, in_namespace(names, "polySurface"))
        shape = next_name(scene, in_namespace(names, "polySurfaceShape"))
        return list(zip(_from(holder, count), _from(shape, count)))
    if not text:
        raise NotImplementedError("a mesh of an empty name")
    name = first = asked_name(names, str(text))
    if _taken(scene, name, True, None):
        first = next_name(scene, name)
    second = scene._names().numbered(name, besides=[first])
    # The shape follows its transform but in a namespace or with characters
    # Maya changed
    follows = name == text and ":" not in name
    found = []
    for holder in [first, *_from(second, count - 1)]:
        found.append((holder, f"{holder if follows else name}Shape"))
    return found


def _from(name: str, count: int) -> list[str]:
    """Names from one that ends with a number on, with as many digits."""
    stem = name.rstrip("0123456789")
    digits = name[len(stem) :]
    found = []
    for number in range(int(digits), int(digits) + count):
        found.append(f"{stem}{number:0{len(digits)}d}")
    return found


def _new_mesh(
    wiring: Wiring,
    named: tuple[str, str],
    parent: str | None,
    mesh: geo.Mesh,
    tags: list[tuple[str, list[str]]],
    colour: str | None,
) -> tuple[Node, Node]:
    """A transform and its mesh shape, with the name of its current colour
    set."""
    names = wiring.names
    holder = create_named(names, lambda: wiring, "transform", named[0], parent)
    shape = create_named(names, lambda: wiring, "mesh", named[1], names.name(holder))
    dress_mesh(wiring, shape, _tagged(mesh, tags), tags, colour)
    return holder, shape


def _group_names(wiring: Wiring, maker: str, skipped: int, count: int) -> list[str]:
    """Names for `groupId` nodes, in the namespace of the node they are for,
    after some Maya made and deleted."""
    first = component_sets.id_name(wiring, maker)
    return _from(first, skipped + count)[skipped:]


def _united_tags(
    nodes: list[Node], meshes: list[geo.Mesh]
) -> list[tuple[str, list[str]]]:
    """The component tags of meshes joined, those of one name together. Maya
    2025 leaves out those of nothing."""
    late = maya_year(nodes[0].scene.version) >= 2025
    found: dict[str, tuple[str, set[int]]] = {}
    # How many vertices, edges and faces come before
    before = {"vtx": 0, "e": 0, "f": 0}
    for node, mesh in zip(nodes, meshes):
        for name, texts in _tags_given(node, mesh):
            kind, picked = _tag_numbers(node, texts)
            if not kind:
                if not late:
                    found.setdefault(name, ("", set()))
                continue
            if kind not in before:
                raise NotImplementedError(f"the component tags of {node.name}")
            held, numbers = found.get(name, ("", set()))
            if held and kind != held:
                if {kind, held} != {"e", "f"}:
                    raise NotImplementedError(
                        f"tags {name} of several kinds of component"
                    )
                if held == "e" and late:
                    held, numbers = "", set()
                elif held == "e":
                    sides = face_edges(mesh)
                    picked = set(chain(*(sides[face] for face in picked)))
                    kind = "e"
                else:
                    kind = ""
            if kind:
                numbers = numbers | {number + before[kind] for number in picked}
            found[name] = (kind or held, numbers)
        _count_on(before, mesh)
    tags = []
    for name in sorted(found):
        kind, numbers = found[name]
        tags.append((name, ranges(kind, sorted(numbers)) if numbers else []))
    return tags


def _named_set(shape: Node, attribute: str) -> str | None:
    """The current UV or colour set a shape names."""
    plug = shape.attr(attribute)
    return plug.value if plug._exact_records() else None


def _remove_united(wiring: Wiring, named: list[Named]) -> None:
    """Delete the meshes made one, then the transforms left with nothing
    under them, up to the first that has something else. The sets they are in
    stay, empty too."""
    names, scene = wiring.names, wiring.names.scene
    for shape, _ in named:
        gone: Node | None = shape
        while gone is not None and not list(scene._child_nodes(gone)):
            above = gone.parent
            component_sets.leave_all(wiring, gone)
            delete(scene, wiring, (names.name(gone),), {})
            gone = above


def unite(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> list[str]:
    """Make one mesh of several, in the world, in place of them. Returns the
    name of its transform."""
    check_no_history("polyUnite", flags, ("mergeUVSets", "name", "centerPivot"))
    named = _meshes_named(wiring, "polyUnite", args)
    if len(named) < 2:
        raise RuntimeError(
            "Invalid selection : polyUnite needs at least 2 polygonal objects.\n"
            + FAILED.format("polyUnite")
        )
    names, scene = wiring.names, wiring.names.scene
    nodes = [node for node, _ in named]
    if _between_versions(nodes[0]):
        raise NotImplementedError("polyUnite in this Maya")
    late = maya_year(scene.version) >= 2025
    given = []
    for node in nodes:
        _check_free("polyUnite", node)
        given.append(_mesh_of(wiring, node, "polyUnite"))
    if any(mesh.pins for mesh in given):
        raise NotImplementedError("polyUnite of meshes with pinned UVs")
    groups = _united_groups(wiring, nodes, given)
    whole = sum(len(component_sets.whole_sets(wiring, node)) for node in nodes)
    tags = _united_tags(nodes, given)
    placed = []
    for (_, path), mesh in zip(named, given):
        if placed:
            uv_sets = polygons.by_first_use(mesh).uv_sets
            mesh = mesh._replace(uv_sets=uv_sets)
        matrix = parent_matrix(wiring, path)
        placed.append(polygons.placed(mesh, matrix))
    made = polygons.join(placed, flags.get("mergeUVSets", 1) != 0)
    uv_sets = [kept[0] for kept in made.uv_sets]
    current = "map1" if "map1" in uv_sets else _named_set(nodes[0], "cuvs")
    if current in uv_sets:
        made = made._replace(current_uv=uv_sets.index(current))
    coloured = next((n for n, mesh in zip(nodes, given) if mesh.colour_sets), None)
    colour = None if coloured is None else _named_set(coloured, "ccls")
    for index, kept in enumerate(made.colour_sets):
        if kept[0] == colour:
            made = made._replace(current_colour=index)
    smooth = nodes[0].attr("displaySmoothMesh").value
    (own,) = _new_names(wiring, flags, 1)
    holder, shape = _new_mesh(wiring, own, None, made, tags, colour)
    if smooth:
        set_attr(wiring, (f"{names.name(shape)}.displaySmoothMesh", smooth), {})
    if flags.get("centerPivot"):
        # The center of the boxes of the meshes given
        box = exact_world_bounding_box(wiring, tuple(names.name(*n) for n in named), {})
        middle = [(low + high) / 2 for low, high in zip(box, box[3:])]
        for pivot in ("rotatePivot", "scalePivot"):
            set_attr(wiring, (f"{names.name(holder)}.{pivot}", *middle), {})
    if not late:
        _remove_united(wiring, named)
    # The first set with faces takes the faces in no group
    faces = [group.holder for group in groups if group.kind == "f"]
    rest = late and bool(faces)
    skipped = 2 * whole + len(groups) if late else 0
    numbered = _group_names(wiring, holder.name, skipped, len(groups) + rest)
    if rest:
        put_rest(wiring, shape, faces[0], numbered.pop(0))
    for index, group in enumerate(groups):
        texts = ranges(group.kind, sorted(group.picked))
        put(wiring, shape, index, group.holder, texts, numbered[index])
    if late:
        _remove_united(wiring, named)
    return [names.name(holder)]


def _check_free(command: str, node: Node) -> None:
    """Refuse a mesh the command could not delete."""
    above: Node | None = node
    while above is not None:
        if above.locked:
            raise NotImplementedError(f"{command} of {node.name}, under a locked node")
        above = above.parent


def _united_groups(
    wiring: Wiring, nodes: list[Node], meshes: list[geo.Mesh]
) -> list[_Group]:
    """The components of meshes made one in sets, one group for each set and
    kind. Maya leaves out the UVs."""
    groups: dict[tuple[int, str], _Group] = {}
    before = {"vtx": 0, "e": 0, "f": 0}
    for node, mesh in zip(nodes, meshes):
        for holder, kind, picked in _groups(wiring, node, mesh):
            if kind == "map":
                continue
            key = (id(holder), kind)
            joined = groups.setdefault(key, _Group(holder, kind, set()))
            joined.picked.update(number + before[kind] for number in picked)
        _count_on(before, mesh)
    return list(groups.values())


def _count_on(before: dict[str, int], mesh: geo.Mesh) -> None:
    """Add the components of a mesh to those counted."""
    for kind in before:
        before[kind] += sizes(mesh, kind)[0]


def separate(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> list[str]:
    """Make a mesh of each piece of a mesh, under its transform, in place of
    it. Returns the names of their transforms."""
    check_no_history("polySeparate", flags, ("name",))
    named = _meshes_named(wiring, "polySeparate", args)
    if len(named) != 1:
        raise RuntimeError(
            "Invalid selection : polySeparate needs exactly 1 polygonal object or "
            "polygonal faces from one object.\n" + FAILED.format("polySeparate")
        )
    names, scene = wiring.names, wiring.names.scene
    ((node, _),) = named
    _check_free("polySeparate", node)
    given = _mesh_of(wiring, node, "polySeparate")
    if given.pins:
        raise NotImplementedError("polySeparate of a mesh with pinned UVs")
    # A colour set with no colours goes
    given = given._replace(colour_sets=[one for one in given.colour_sets if one[2]])
    parent = node.parent
    assert parent is not None  # a mesh has a transform
    pieces = polygons.shells(given)
    if len(pieces) < 2:
        raise RuntimeError(
            f"{names.name(parent)} has only one piece. Ignored.\n"
            + FAILED.format("polySeparate")
        )
    groups = _groups(wiring, node, given)
    tags = _tags_given(node, given)
    if maya_year(scene.version) < 2025:
        tags = []
    _check_measured(node, "sets", groups)
    numbered_tags = [(tag, *_tag_numbers(node, texts)) for tag, texts in tags]
    parts = []
    for made in polygons.split(given, pieces):
        kept = []
        for holder, kind, picked in groups:
            if kind == "map":
                raise NotImplementedError(f"polySeparate of UVs of {node.name} in sets")
            left = made.now(kind, picked)
            if left:
                kept.append(_Group(holder, kind, left))
        own = []
        for tag, kind, picked in numbered_tags:
            own.append((tag, _each(kind, made.now(kind, picked) if kind else set())))
        mesh = polygons.by_first_use(made.mesh)
        parts.append((_with_first_set(mesh), own, kept))
    count = sum(len(kept) for _, _, kept in parts)
    named_now = _new_names(wiring, flags, len(parts))
    skipped = 2 * len(component_sets.whole_sets(wiring, node)) + count
    numbered = _group_names(wiring, named_now[0][0], skipped, count)
    above = names.name(parent)
    holders = []
    for own_name, (mesh, own, kept) in zip(named_now, parts):
        holder, shape = _new_mesh(wiring, own_name, above, mesh, own, None)
        holders.append(holder)
        for index, group in enumerate(kept):
            texts = _each(group.kind, group.picked)
            put(wiring, shape, index, group.holder, texts, numbered.pop(0))
    delete(scene, wiring, (names.name(node),), {})
    return [names.name(holder) for holder in holders]


def _each(kind: str, picked: set[int]) -> list[str]:
    """Components each on its own, as Maya lists those of a piece."""
    return [f"{kind}[{number}]" for number in sorted(picked)]


def _with_first_set(mesh: geo.Mesh) -> geo.Mesh:
    """A mesh with the UV set `map1` first."""
    sets = list(mesh.uv_sets)
    if "map1" not in [kept[0] for kept in sets]:
        sets.insert(0, ("map1", [], [-1] * len(mesh.faces)))
    first = [kept[0] for kept in sets].index("map1")
    sets.insert(0, sets.pop(first))
    return mesh._replace(uv_sets=sets, current_uv=0, current_colour=0)


def create_facet(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> str:
    """Make a mesh of one face from its points, an empty one before each
    hole. Returns the name of its transform."""
    check_no_history(
        "polyCreateFacet", flags, ("point", "name", "texture", "subdivision")
    )
    if args:
        raise NotImplementedError("polyCreateFacet of nodes")
    if flags.get("subdivision", 1) != 1:
        raise NotImplementedError("polyCreateFacet with subdivisions")
    # In centimetres whatever the unit of the scene, as Maya takes them
    loops: list[list[list[float]]] = [[]]
    for spot in flags.get("point") or ():
        if not spot:
            loops.append([])
            continue
        if len(spot) != 3:
            raise RuntimeError(
                f"Invalid number of arguments to point flag ({len(spot)}).  Need three "
                "arguments to specify a point, or no arguments to specify a hole"
            )
        loops[-1].append([float(number) for number in spot])
    if any(len(loop) < 3 for loop in loops):
        raise RuntimeError("Not enough points : minimum 3.")
    mesh = polygons.facet(loops, int(flags.get("texture", 1)))
    (own,) = _new_names(wiring, flags, 1)
    holder, shape = _new_mesh(wiring, own, None, mesh, [], None)
    shade(wiring, shape)
    return wiring.names.name(holder)
