"""Edits of the meshes shapes store: `polyEditUV`, `polyMoveVertex`, and the UV
and colour sets `polyUVSet`, `polyColorSet` and `polyColorPerVertex` change.
Measured in Maya 2022 and 2025."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity
from ..binary.scene_chunks import float32_or_infinity as rounded
from .components import (
    components,
    holder_name,
    is_component,
    point_numbers,
    points_named,
)
from .edits import set_attr
from .flags import check_flags, single, strings
from .geometry import (
    _shape_named,
    faces_of,
    points_of,
    set_indices,
    sets_by_name,
    stored,
)
from .mesh_queries import _converted, _meshes_of
from .transforms import cross, inverse, parent_matrix, point

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ..models.node import Node
    from .connections import Wiring


def uvs_named(
    wiring: Wiring, words: list[str], query: bool
) -> list[tuple[str, list[int]]]:
    """The meshes component names are of, each with its UVs in the order they
    are named. A query passes over every other kind of component."""
    names = wiring.names
    found: list[tuple[str, list[int]]] = []
    for word in words:
        if not is_component(names, word):
            # Objects have no UV of their own, but must exist
            names.one(word)
            continue
        ((node, path, kind, counts, picked),) = components(wiring, [word])
        if kind == "map" and not counts[0]:
            continue
        if kind != "map" and query:
            continue
        mesh = stored(wiring, node)
        if not isinstance(mesh, geo.Mesh):
            continue
        numbers = list(picked)
        if kind != "map":
            numbers = _converted(mesh, {kind: set(picked)}, "map", False, False)
        found.append((path, numbers))
    return found


def edit_uv(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """Where UVs are with `query`. Else move, turn and scale UVs of the
    current set about a pivot, or with `relative` off place them."""
    handled = (
        "query",
        "uValue",
        "vValue",
        "angle",
        "pivotU",
        "pivotV",
        "scaleU",
        "scaleV",
        "relative",
        "uvSetName",
    )
    check_flags("polyEditUV", flags, handled)
    query = bool(flags.get("query"))
    named = uvs_named(wiring, strings(args), query)
    if query:
        if "uvSetName" in flags:
            raise TypeError(
                "Flag 'uvSetName' must be passed a boolean argument when query flag"
                " is set"
            )
        numbers: list[float] = []
        for path, picked in named:
            mesh = stored(wiring, _shape_named(wiring.names, path)[0])
            assert isinstance(mesh, geo.Mesh)  # told by the kind of component
            uvs = mesh.uv_sets[mesh.current_uv][1]
            for index in picked:
                for number in uvs[index * 2 : index * 2 + 2]:
                    numbers.append(rounded(number))
        return numbers or None
    by_mesh: dict[int, tuple[str, dict[int, None]]] = {}
    for path, picked in named:
        # Instances share the UVs
        shape = _shape_named(wiring.names, path)[0]
        _, chosen = by_mesh.setdefault(id(shape), (path, {}))
        chosen.update(dict.fromkeys(picked))
    changes = []
    for path, chosen in by_mesh.values():
        sets = _Sets(wiring, _mesh_with_sets(wiring, path, "polyEditUV"), True)
        listed = list(sets.mesh.uv_sets)
        # Maya edits the current set whatever `uvSetName` says
        position = sets.mesh.current_uv
        name, uvs, ids = listed[position]
        uvs = list(uvs)
        for index in chosen:
            uvs[index * 2 : index * 2 + 2] = _moved(
                uvs[index * 2 : index * 2 + 2], flags
            )
        listed[position] = (name, uvs, ids)
        changes.append((sets, listed))
    for sets, listed in changes:
        sets.write(listed, sets.mesh.current_uv)
    return None


def _moved(uv: list[float], flags: dict[str, Any]) -> list[float]:
    """A UV scaled then turned about the pivot, then moved, in 32 bit
    floats."""
    values = {name: rounded(float(flags[name])) for name in flags if name in _NUMBERS}
    moves = (values.get("uValue"), values.get("vValue"))
    turning = "angle" in flags or "scaleU" in flags or "scaleV" in flags
    if not turning and not flags.get("relative", True):
        return [old if new is None else new for old, new in zip(uv, moves)]
    pivot = (values.get("pivotU", 0.0), values.get("pivotV", 0.0))
    scale = (values.get("scaleU", 1.0), values.get("scaleV", 1.0))
    placed = []
    for axis in range(2):
        reach = rounded(rounded(uv[axis] - pivot[axis]) * scale[axis])
        placed.append(rounded(reach + pivot[axis]))
    if "angle" in flags:
        angle = rounded(math.radians(flags["angle"]))
        cosine, sine = rounded(math.cos(angle)), rounded(math.sin(angle))
        u, v = (rounded(placed[axis] - pivot[axis]) for axis in range(2))
        turned = (
            rounded(rounded(u * cosine) - rounded(v * sine)),
            rounded(rounded(u * sine) + rounded(v * cosine)),
        )
        placed = [rounded(turned[axis] + pivot[axis]) for axis in range(2)]
    return [rounded(old + (new or 0.0)) for old, new in zip(placed, moves)]


_NUMBERS = ("uValue", "vValue", "pivotU", "pivotV", "scaleU", "scaleV")


def move_vertex(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """Move vertices of a mesh with no history along their normals in the
    world, the tweaks of the mesh put into its points. Returns the mesh and
    the names of the vertices, which Maya selects in place of its other
    components."""
    check_flags("polyMoveVertex", flags, ("constructionHistory", "localTranslateZ"))
    if flags.get("constructionHistory", True):
        raise NotImplementedError("polyMoveVertex with history")
    names = wiring.names
    words = strings(args)
    if not words:
        raise TypeError("Error retrieving default arguments")
    chosen: dict[str, set[int] | None] = {}
    for word in words:
        if is_component(names, word):
            (asked,) = components(wiring, [word])
            if asked.node.type != "mesh":
                raise RuntimeError(
                    "Current selection doesn't match required selection type."
                )
            mesh = stored(wiring, asked.node)
            had = chosen.setdefault(asked.path, set())
            if had is not None:
                had.update(point_numbers(mesh, asked))
            continue
        meshes = _meshes_of(names, word)
        if not meshes:
            raise RuntimeError(
                "Current selection doesn't match required selection type."
            )
        chosen[meshes[0][1]] = None
    if len(chosen) > 1:
        raise RuntimeError("Doesn't work with multiple objects selected.")
    ((path, vertices),) = chosen.items()
    node = _mesh_with_sets(wiring, path, "polyMoveVertex")
    mesh = stored(wiring, node)
    assert isinstance(mesh, geo.Mesh)  # told by the type of the shape
    if node.attr("pt").locked:
        raise NotImplementedError(
            f"polyMoveVertex of {node.name}, whose tweaks are locked"
        )
    found = [list(place) for place in points_of(node, mesh, True)]
    picked = range(len(found)) if vertices is None else sorted(vertices)
    distance = float(flags.get("localTranslateZ") or 0.0)
    if distance:
        distance *= node.scene.units.size("linear")
        matrix = parent_matrix(wiring, path)
        back = inverse(matrix)
        world = []
        for place in found:
            world.append([rounded(number) for number in point(place, matrix)])
        normals = _normals(world, faces_of(mesh), picked)
        for index in picked:
            moved = []
            for number, slope in zip(world[index], normals[index]):
                moved.append(rounded(number + slope * distance))
            found[index] = [rounded(number) for number in point(moved, back)]
    numbers = []
    for place in found:
        numbers += place
    uv, colour = _Sets(wiring, node, True), _Sets(wiring, node, False)
    plug = node.attr("pt")
    records = [record for record, _ in plug._records()]
    node.scene._remove_records(node, records)
    node.scene._set_mesh(
        node,
        mesh._replace(points=numbers),
        [uv.indices[kept[0]] for kept in mesh.uv_sets],
        [colour.indices[kept[0]] for kept in mesh.colour_sets],
    )
    holder = holder_name(names, node, path)
    if vertices is None:
        return node, [f"{holder}.vtx[*]"]
    return node, [f"{holder}.vtx[{index}]" for index in picked]


def _normals(
    places: list[list[float]], faces: list[list[list[int]]], picked: Iterable[int]
) -> dict[int, list[float]]:
    """The normals of vertices, those of the faces around weighted by their
    angles."""
    sums = {index: [0.0, 0.0, 0.0] for index in picked}
    for loops in faces:
        if not any(vertex in sums for loop in loops for vertex in loop):
            continue
        across = [0.0, 0.0, 0.0]
        for loop in loops:
            for before, after in zip(loop, loop[1:] + loop[:1]):
                turn = cross(places[before], places[after])
                across = [a + b for a, b in zip(across, turn)]
        normal = _unit(across)
        for loop in loops:
            for position, vertex in enumerate(loop):
                if vertex not in sums:
                    continue
                here = places[vertex]
                sides = []
                for other in (loop[position - 1], loop[(position + 1) % len(loop)]):
                    side = [a - b for a, b in zip(places[other], here)]
                    sides.append(_unit(side))
                along = sum(a * b for a, b in zip(*sides))
                angle = math.acos(max(-1.0, min(1.0, along)))
                sums[vertex] = [a + angle * b for a, b in zip(sums[vertex], normal)]
    return {index: _unit(total) for index, total in sums.items()}


def _unit(vector: list[float]) -> list[float]:
    size = math.sqrt(sum(number * number for number in vector))
    if not size:
        return [0.0, 0.0, 0.0]
    return [number / size for number in vector]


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
        self.indices = sets_by_name(node, self.multi, self.leaf)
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
        uv = set_indices(self.node, "uvst", "uvsn", uv_names)
        colour = set_indices(self.node, "clst", "clsn", colour_names)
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
    word = single("polyColorSet", args)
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
        if flags.get("currentColorSet"):
            raise RuntimeError("Maya command error")
        raise RuntimeError("Specified color set does not exist on the polygonal object")
    position = names.index(name)
    index = sets.indices[name]
    if flags.get("rename"):
        new = str(flags["newColorSet"])
        if new in names:
            raise NotImplementedError(f"polyColorSet -rename to {new}, a set it has")
        sets.set_text(f"clst[{index}].clsn", new)
        if current == name:
            sets.set_text("ccls", new)
        listed[position] = (new, *listed[position][1:])
        sets.write(listed, sets.mesh.current_colour)
        return None
    if flags.get("copy"):
        new = str(flags["newColorSet"])
        _, representation, colours, ids = listed[position]
        if colours or new in names:
            raise NotImplementedError(
                "polyColorSet -copy of a set with colours or onto another"
            )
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
        # Maya keeps the representation of the set and drops its name
        sets.drop(f"clst[{index}].clsn")
        del listed[position]
        left = [s[0] for s in listed]
        if not left:
            sets.drop("ccls")
        elif current == name:
            sets.set_text("ccls", left[0])
        sets.write(listed, left.index(current) if current in left else 0)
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
    word = single("polyUVSet", args)
    node = _mesh_with_sets(wiring, word, "polyUVSet")
    sets = _Sets(wiring, node, True)
    listed = list(sets.mesh.uv_sets)
    names = [s[0] for s in listed]
    name = str(flags.get("uvSet") or "")
    current = sets.current_name()
    corners = len(listed[0][2]) if listed else 0
    if flags.get("create"):
        if not name or (name in names and name[-1].isdigit()):
            raise NotImplementedError(f"polyUVSet -create of {name!r}")
        free, number = name, 0
        while free in names:
            number += 1
            free = f"{name}{number}"
        name = free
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
        if new in names:
            raise NotImplementedError(f"polyUVSet -rename to {new}, a set it has")
        sets.set_text(f"uvst[{index}].uvsn", new)
        if current == name:
            sets.set_text("cuvs", new)
        listed[position] = (new, *listed[position][1:])
        sets.write(listed, sets.mesh.current_uv)
        return None
    if flags.get("copy"):
        new = str(flags["newUVSet"])
        if new == name:
            raise NotImplementedError("polyUVSet -copy of a set onto itself")
        _, uvs, ids = listed[position]
        copied = (new, list(uvs), list(ids))
        if new in names:
            # The set of that name takes the UVs
            target = sets.indices[new]
            listed[names.index(new)] = copied
            stored_uvs = []
            for record, _ in node.attr(f"uvst[{target}]")._records():
                if record.name.startswith(f"uvst[{target}].uvsp"):
                    stored_uvs.append(record)
            node.scene._remove_records(node, stored_uvs)
        else:
            target = max(sets.indices.values()) + 1
            sets.set_text(f"uvst[{target}].uvsn", new)
            listed.append(copied)
        prefix = f"uvst[{index}].uvsp"
        for record, _ in list(node.attr(f"uvst[{index}]")._records()):
            if record.name.startswith(prefix):
                renamed = f"uvst[{target}].uvsp" + record.name[len(prefix) :]
                node.scene._copy_record(node, record, renamed)
        sets.resize()
        sets.write(listed, sets.mesh.current_uv)
        return [new]
    if flags.get("delete"):
        if index == min(sets.indices.values()):
            raise RuntimeError("The default uv set cannot be deleted.")
        # Maya keeps the size of the multi it wrote
        node.attr(f"uvst[{index}]")._remove_element_records()
        del listed[position]
        left = [s[0] for s in listed]
        if current == name:
            sets.set_text("cuvs", left[0])
        kept = names[sets.mesh.current_uv]
        sets.write(listed, left.index(kept) if kept in left else 0)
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


def color_per_vertex(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """Colour the vertices of a mesh with no history in its current colour
    set, made when there is none, or with `query` the colour of a vertex."""
    check_flags(
        "polyColorPerVertex", flags, ("query", "colorRGB", "alpha", "notUndoable")
    )
    word = single("polyColorPerVertex", args)
    node = _mesh_with_sets(wiring, word.partition(".")[0], "polyColorPerVertex")
    sets = _Sets(wiring, node, False)
    mesh = sets.mesh
    corners = _corners(mesh, word)
    # None for the whole mesh
    chosen: list[int] | None = points_named(wiring, [word])
    if chosen is not None and len(chosen) * 3 == len(mesh.points):
        chosen = None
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
