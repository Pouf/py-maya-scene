"""`polyEvaluate`, `polyListComponentConversion`, and the UV and colour sets
`polyUVSet` and `polyColorSet` query."""

from __future__ import annotations

import math
from itertools import chain
from typing import TYPE_CHECKING, Any, Iterable

from ..binary import geometry as geo
from .boxes import _box, _exact_box, box_corners
from .component_names import corner_texts, ranges
from .components import (
    component_of,
    components,
    holder_name,
    is_component,
)
from .flags import check_flags, single, strings
from .geometry import (
    _placed,
    _shape_named,
    _uv_set,
    points,
    points_of,
    topology,
)
from .nodes import _intermediate, plug_owners
from .transforms import (
    Point,
    face_vector,
    parent_matrix,
)

if TYPE_CHECKING:
    from ..models.node import Node
    from .components import Counts
    from .connections import Wiring
    from .names import Named, Names


def face_edges(mesh: geo.Mesh) -> list[list[int]]:
    """The edges of each face, all its loops."""
    found: list[list[int]] = []
    face: list[int] = []
    for word in mesh.faces:
        face.append(word & geo.EDGE_INDEX)
        if word & geo.FACE_END:
            found.append(face)
            face = []
    return found


class Roots:
    """Items joined in groups, each group by its lowest item."""

    def __init__(self, count: int) -> None:
        self._parents = list(range(count))

    def of(self, item: int) -> int:
        parents = self._parents
        while parents[item] != item:
            parents[item] = parents[parents[item]]
            item = parents[item]
        return item

    def join(self, a: int, b: int) -> bool:
        """Join the groups of two items. Returns whether they were apart."""
        a, b = self.of(a), self.of(b)
        self._parents[max(a, b)] = min(a, b)
        return a != b

    def groups(self) -> dict[int, list[int]]:
        found: dict[int, list[int]] = {}
        for item in range(len(self._parents)):
            found.setdefault(self.of(item), []).append(item)
        return found


def vertices_joined(mesh: geo.Mesh, faces: list[list[list[int]]]) -> Roots:
    """The vertices of each piece of a mesh, from the loops of its faces."""
    joined = Roots(len(mesh.points) // 3)
    for start, end in geo.edges_of(mesh):
        joined.join(start, end)
    for outline, *holes in faces:
        # A hole goes with the outline of its face
        for hole in holes:
            joined.join(outline[0], hole[0])
    return joined


def _uvs_of_faces(mesh: geo.Mesh, ids: list[int]) -> list[list[int]]:
    """The UVs at the corners of each face, none for a corner with no UV."""
    found = []
    for corners in _face_corners(mesh):
        found.append([ids[c] for c in corners if ids and ids[c] >= 0])
    return found


def _area(found: list[Point], loops: list[list[int]]) -> float:
    """The area of a face, from its vector area, holes winding the other way."""
    normal = [0.0, 0.0, 0.0]
    for loop in loops:
        for index, current in enumerate(loop):
            a, b = found[current], found[loop[(index + 1) % len(loop)]]
            normal[0] += (a[1] - b[1]) * (a[2] + b[2])
            normal[1] += (a[2] - b[2]) * (a[0] + b[0])
            normal[2] += (a[0] - b[0]) * (a[1] + b[1])
    return math.sqrt(sum(x * x for x in normal)) / 2


def _meshes(names: Names, selected: list[str]) -> list[str]:
    """The meshes what is selected is of, one for each object selected and
    one for the components of a mesh in a row."""
    found = []
    # The mesh of the components before
    last = None
    for word in selected:
        node, path = names.one(word.partition(".")[0])
        part = path if "." in word else None
        if part is not None and part == last:
            continue
        last = part
        if node.type == "mesh" or any(_shown_mesh(c) for c in node.children):
            found.append(path)
    return found


def _of_meshes(names: Names, words: list[str]) -> list[str]:
    """Those of the words given that are a mesh, hold one or are a part of
    one."""
    found = []
    for word in words:
        node, _ = names.one(word.partition(".")[0])
        if "." in word and not is_component(names, word):
            continue
        if node.type == "mesh" or any(_shown_mesh(c) for c in node.children):
            found.append(word)
    return found


def _shown_mesh(node: Node) -> bool:
    return node.type == "mesh" and not _intermediate(node)


_NOTHING = "Nothing counted : no polygonal object is selected."
_COUNTS = ("vertex", "edge", "face", "uvcoord", "triangle", "shell")
# The kinds of component `polyEvaluate` counts in the selection
_COUNTED = {
    "faceComponent": "f",
    "vertexComponent": "vtx",
    "edgeComponent": "e",
    "uvComponent": "map",
}


def _count_selected(
    wiring: Wiring, kind: str, selected: list[str], words: list[str]
) -> int:
    """How many components of a kind are selected, on the meshes named or on
    all of them."""
    names = wiring.names
    # The components named must exist, whatever is counted
    list(components(wiring, [word for word in words if "." in word]))
    picked = [text for text in selected if is_component(names, text)]
    counted: dict[int, set[int]] = {}
    for part in components(wiring, picked):
        if part.kind == kind:
            counted.setdefault(id(part.node), set()).update(part.picked)
    count = 0
    # A mesh selected twice counts twice
    for word in words or _meshes(names, selected):
        shape = _shape_named(names, word.partition(".")[0])[0]
        count += len(counted.get(id(shape), set()) | _creased(wiring, shape, kind))
    return count


def _creased(wiring: Wiring, shape: Node, kind: str) -> set[int]:
    """The vertices or edges of a mesh with a crease, which Maya counts with
    those selected."""
    if kind not in ("vtx", "e"):
        return set()
    mesh = topology(wiring, shape)
    creases = mesh.vertex_creases if kind == "vtx" else mesh.edge_creases
    return set() if creases is None else set(creases.indices)


def poly_info(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    """The vertices of each face or edge of a mesh as `polyInfo` tells them,
    or the normals of its faces, None for components of another kind."""
    check_flags("polyInfo", flags, ("faceToVertex", "edgeToVertex", "faceNormals"))
    asked = [flag for flag in flags if flags[flag]]
    words = strings(args)
    if len(asked) != 1 or len(words) != 1:
        raise NotImplementedError(f"polyInfo of {words} with {sorted(flags)}")
    kind = "e" if asked == ["edgeToVertex"] else "f"
    if "." in words[0]:
        ((node, _, named, _, picked),) = components(wiring, words)
        if named != kind:
            return None
        numbers = list(picked)
    else:
        node = _shape_named(wiring.names, words[0])[0]
        numbers = []
    mesh = topology(wiring, node)
    edges = mesh.edges
    if kind == "e":
        told = []
        for number in numbers or range(len(edges) // 2):
            start, end = edges[2 * number : 2 * number + 2]
            hard = " Hard" if start & geo.HARD else ""
            told.append(f"EDGE{number:7}:{start & ~geo.HARD:7}{end:7} {hard}\n")
        return told
    faces = wiring.once(node, "faces", lambda: geo.faces_of(mesh))
    told = []
    if asked == ["faceNormals"]:
        places = points_of(node, mesh, True)
        for number in numbers or range(len(faces)):
            if len(faces[number]) != 1:
                raise NotImplementedError("polyInfo faceNormals of a face with holes")
            loop = [places[vertex] for vertex in faces[number][0]]
            normal = " ".join(f"{value:.6f}" for value in face_vector(loop))
            told.append(f"FACE_NORMAL{number:7}: {normal}\n")
        return told
    for number in numbers or range(len(faces)):
        text = "".join(f"{vertex:7}" for vertex in chain(*faces[number]))
        told.append(f"FACE{number:7}:{text} \n")
    return told


def poly_evaluate(
    wiring: Wiring, selected: list[str], args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    handled = (
        "vertex",
        "edge",
        "face",
        "uvcoord",
        "triangle",
        "shell",
        "boundingBox",
        "boundingBox2d",
        "area",
        "worldArea",
        "uvShell",
        "uvsInShell",
        "boundingBoxComponent2d",
        "faceComponent",
        "vertexComponent",
        "edgeComponent",
        "uvComponent",
        "uvSetName",
        "accurateEvaluation",
    )
    check_flags("polyEvaluate", flags, handled)
    if args:
        args = tuple(_of_meshes(wiring.names, strings(args)))
        if not args:
            return _NOTHING
    if not flags:
        words = strings(args) or _meshes(wiring.names, selected)
        if not words:
            return _NOTHING
        # The components are those selected, and Maya counts no UV shell here
        found = dict.fromkeys(("uvShell", "triangleComponent"), 0)
        for flag in (*_COUNTS, *_COUNTED):
            found[flag] = poly_evaluate(wiring, selected, args, {flag: True})
        return found
    asked = [f for f in flags if f not in ("uvSetName", "accurateEvaluation")]
    exact = bool(flags.get("accurateEvaluation"))
    if exact and asked not in (["boundingBox"], ["area"], ["worldArea"]):
        raise NotImplementedError(f"polyEvaluate of {sorted(flags)}")
    if len(asked) > 1 and all(flag in (*_COUNTS, *_COUNTED) for flag in asked):
        if not args and not _meshes(wiring.names, selected):
            return _NOTHING
        # Maya answers several counts by flag
        found = {}
        for flag in asked:
            alone = {flag: True}
            if flags.get("uvSetName") is not None:
                alone["uvSetName"] = flags["uvSetName"]
            found[flag] = poly_evaluate(wiring, selected, args, alone)
        return found
    if len(asked) != 1:
        raise NotImplementedError(f"polyEvaluate of {sorted(flags)}")
    (flag,) = asked
    words = strings(args)
    if not words:
        words = _meshes(wiring.names, selected)
        if not words:
            return _NOTHING
        if flag == "boundingBoxComponent2d":
            words = selected
    if flag in _COUNTED:
        return _count_selected(wiring, _COUNTED[flag], selected, strings(args))
    if len(words) > 1 and flag in (*_COUNTS, "uvShell"):
        return sum(poly_evaluate(wiring, [], (word,), flags) for word in words)
    names = wiring.names
    if exact and flag == "boundingBox":
        return _exact_box(wiring, words)
    if len(words) != 1:
        raise NotImplementedError("polyEvaluate of several meshes")
    if flag == "boundingBoxComponent2d":
        ((node, _, kind, _, picked),) = components(wiring, words)
        if kind != "f":
            raise NotImplementedError(
                f"polyEvaluate boundingBoxComponent2d of {words[0]}"
            )
        mesh = topology(wiring, node)
        uvs, ids = _uv_set(mesh, flags.get("uvSetName"))
        by_face = _uvs_of_faces(mesh, ids)
        chosen = [uv for face in picked for uv in by_face[face]]
        return _uv_box([uvs[i * 2 : i * 2 + 2] for i in chosen])
    if "." in words[0]:
        # A component counts for its whole mesh
        node, path = component_of(names, words[0])[:2]
    else:
        node, path = _shape_named(names, words[0])
    mesh = topology(wiring, node)
    if flag == "vertex":
        return len(mesh.points) // 3
    if flag == "edge":
        return len(mesh.edges) // 2
    faces = geo.faces_of(mesh)
    if flag == "face":
        return len(faces)
    if flag == "uvcoord":
        return len(_uv_set(mesh, flags.get("uvSetName"))[0]) // 2
    if flag == "triangle":
        count = 0
        for loops in faces:
            count += sum(len(loop) for loop in loops) - 2 + 2 * (len(loops) - 1)
        return count
    if flag == "shell":
        return len(vertices_joined(mesh, faces).groups())
    if flag in ("uvShell", "uvsInShell"):
        uvs, ids = _uv_set(mesh, flags.get("uvSetName"))
        joined = Roots(len(uvs) // 2)
        by_face = _uvs_of_faces(mesh, ids)
        for around in by_face:
            for uv, following in zip(around, around[1:]):
                joined.join(uv, following)
        shells = list(joined.groups().values())
        if flag == "uvShell":
            return len(shells)
        # Maya numbers the shells by their first face
        first: dict[int, int] = {}
        for around in by_face:
            for uv in around:
                first.setdefault(uv, len(first))
        shells = [shell for shell in shells if shell[0] in first]
        shells.sort(key=lambda shell: min(first[uv] for uv in shell))
        index = int(flags[flag])
        if not 0 <= index < len(shells):
            return None
        holder = holder_name(names, node, path)
        return [f"{holder}.{text}" for text in ranges("map", shells[index])]
    if flag == "boundingBox2d":
        uvs, _ = _uv_set(mesh, flags.get("uvSetName"))
        return _uv_box([uvs[i : i + 2] for i in range(0, len(uvs), 2)])
    found = points(wiring, node)
    linear = names.scene.units.size("linear")
    if flag == "boundingBox":
        if not found:
            return [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]
        # The mesh's own box taken to the world corner by corner
        box = _box(box_corners(found, parent_matrix(wiring, path)), linear)
        return [[box[axis], box[axis + 3]] for axis in range(3)]
    if flag == "worldArea":
        matrix = parent_matrix(wiring, path)
        found = [_placed(p, matrix) for p in found]
    # Areas in square centimetres, as Maya gives them
    return sum((_area(found, loops) for loops in faces), 0.0)


def _face_corners(mesh: geo.Mesh) -> list[list[int]]:
    """The face-vertex indices of each face, which UV and colour ids follow."""
    found = []
    corner = 0
    for loops in geo.faces_of(mesh):
        size = sum(len(loop) for loop in loops)
        found.append(list(range(corner, corner + size)))
        corner += size
    return found


def _uv_box(found: list[list[float]]) -> list[list[float]]:
    if not found:
        return [[0.0, 0.0], [0.0, 0.0]]
    return [
        [min(p[0] for p in found), max(p[0] for p in found)],
        [min(p[1] for p in found), max(p[1] for p in found)],
    ]


# The flags that name what a conversion gives and what it reads
_TARGETS = {
    "toVertex": "vtx",
    "toEdge": "e",
    "toFace": "f",
    "toUV": "map",
    "toVertexFace": "vtxFace",
}
_SOURCES = {"fromVertex": "vtx", "fromEdge": "e", "fromFace": "f", "fromUV": "map"}


def component_conversion(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str]:
    """`polyListComponentConversion` of meshes and their components. A mesh
    named whole gives all its components, whatever the flags."""
    # Maya reads every kind with `fromVertexFace` alone
    check_flags(
        "polyListComponentConversion",
        flags,
        (*_TARGETS, *_SOURCES, "fromVertexFace", "internal", "border"),
    )
    targets = [kind for flag, kind in _TARGETS.items() if flags.get(flag)]
    sources = [kind for flag, kind in _SOURCES.items() if flags.get(flag)]
    inner, outer = bool(flags.get("internal")), bool(flags.get("border"))
    if inner and outer:
        raise RuntimeError("Cannot combine -inside and -border")
    if len(targets) != 1:
        raise NotImplementedError(f"polyListComponentConversion with {sorted(flags)}")
    target = targets[0]
    names = wiring.names
    # What is asked of each mesh, nothing for a mesh named whole
    asked: list[tuple[Node, str, dict[str, set[Any]] | None]] = []
    parts: dict[int, dict[str, set[Any]]] = {}
    known: Counts = {}
    for word in strings(args):
        if is_component(names, word):
            ((node, path, kind, counts, numbers),) = components(wiring, [word], known)
            if node.type != "mesh":
                continue
            picked: Iterable[Any] = numbers
            if kind == "vtxFace":
                picked = [divmod(number, counts[1]) for number in numbers]
            if id(node) not in parts:
                parts[id(node)] = {}
                asked.append((node, path, parts[id(node)]))
            if not sources or kind in sources:
                parts[id(node)].setdefault(kind, set()).update(picked)
        elif "." in word:
            plug_owners(names, word)
        else:
            for node, path in meshes_of(names, word):
                asked.append((node, path, None))
    found: list[str] = []
    for node, path, chosen in asked:
        if _intermediate(node):
            # Maya converts nothing on an intermediate object
            continue
        owner = holder_name(names, node, path)
        if chosen is None:
            whole = "[*][*]" if target == "vtxFace" else "[*]"
            found.append(f"{owner}.{target}{whole}")
            continue
        items = converted(topology(wiring, node), chosen, target, inner, outer)
        texts = corner_texts(items) if target == "vtxFace" else ranges(target, items)
        found += [f"{owner}.{text}" for text in texts]
    return found


def meshes_of(names: Names, word: str) -> list[Named]:
    """The mesh a name leads to, none for another kind of node."""
    node, path = names.one(word)
    if node._is_shape:
        return [(node, path)] if node.type == "mesh" else []
    if not any(child._is_shape and not _intermediate(child) for child in node.children):
        return []
    node, path = _shape_named(names, word)
    return [(node, path)] if node.type == "mesh" else []


def _touched(mesh: geo.Mesh) -> list[dict[str, tuple[Any, ...]]]:
    """What each corner of each face touches, by kind of component."""
    _, uv_ids = _uv_set(mesh, None)
    found = []
    corner = 0
    for face, (loops, edges) in enumerate(zip(geo.faces_of(mesh), face_edges(mesh))):
        first = 0
        for loop in loops:
            around = edges[first : first + len(loop)]
            first += len(loop)
            for position, vertex in enumerate(loop):
                uv = uv_ids[corner] if uv_ids else -1
                corner += 1
                touched = {
                    "vtx": (vertex,),
                    "e": (around[position - 1], around[position]),
                    "f": (face,),
                    "map": (uv,) if uv >= 0 else (),
                    "vtxFace": ((vertex, face),),
                }
                found.append(touched)
    return found


def converted(
    mesh: geo.Mesh, kinds: dict[str, set[Any]], target: str, inner: bool, outer: bool
) -> list[Any]:
    """The components of a kind the corners of the given ones touch, with
    `inner` those with nothing else around them, with `outer` the others."""
    corners: list[dict[str, tuple[Any, ...]]] = []
    if any(kind != target or kind == "vtxFace" for kind in kinds):
        corners = _touched(mesh)
    found: list[Any] = []
    for kind, chosen in kinds.items():
        if kind not in _TARGETS.values():
            raise NotImplementedError(f"polyListComponentConversion of {kind}")
        if kind == target == "vtxFace":
            for touched in corners:
                found += [corner for corner in touched[kind] if corner in chosen]
            continue
        if kind == target:
            found += sorted(chosen)
            continue
        reached = {}
        beside = set()
        for touched in corners:
            inside = [item in chosen for item in touched[kind]]
            items = touched[target]
            if kind == "vtxFace" and target == "e":
                # A corner touches the edge that starts at it
                items = items[1:]
            if any(inside):
                reached.update(dict.fromkeys(items))
            if not all(inside):
                beside.update(items)
        if kind == "f" and target == "e":
            # The edges of one face are on its border
            beside.update(geo.border_edges(mesh))
        for item in reached:
            if not (inner and item in beside) and not (outer and item not in beside):
                found.append(item)
    return list(dict.fromkeys(found))


def color_set(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags(
        "polyColorSet",
        flags,
        ("query", "allColorSets", "currentColorSet", "representation"),
    )
    word = single("polyColorSet", args)
    node, _ = _shape_named(wiring.names, word)
    mesh = topology(wiring, node)
    sets = mesh.colour_sets
    if flags.get("allColorSets"):
        return [name for name, _, _, _ in sets] or None
    if flags.get("currentColorSet"):
        if not sets:
            return None
        name, representation, _, _ = sets[mesh.current_colour]
        if flags.get("representation"):
            return {1: "A", 3: "RGB", 4: "RGBA"}[representation]
        return [name]
    raise NotImplementedError(f"polyColorSet query of {sorted(flags)}")


def uv_set(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    handled = (
        "query",
        "allUVSets",
        "allUVSetsWithCount",
        "currentUVSet",
        "allUVSetsIndices",
    )
    check_flags("polyUVSet", flags, handled)
    word = single("polyUVSet", args)
    node, _ = _shape_named(wiring.names, word)
    mesh = topology(wiring, node)
    sets = mesh.uv_sets
    if flags.get("allUVSets") or flags.get("allUVSetsWithCount"):
        return [name for name, _, _ in sets] or None
    if flags.get("currentUVSet"):
        return [sets[mesh.current_uv][0]] if sets else None
    if flags.get("allUVSetsIndices"):
        if not sets:
            return None
        # The `uvst` element of each set, which `.ma` names
        indices = node.attr("uvst")._element_indices()
        return indices or list(range(len(sets)))
    raise NotImplementedError(f"polyUVSet query of {sorted(flags)}")
