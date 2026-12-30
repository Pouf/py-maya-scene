"""`polyEvaluate`, `polyListComponentConversion`, and the UV and colour sets
`polyUVSet` and `polyColorSet` query."""

from __future__ import annotations

import math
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
    _edge_vertices,
    _placed,
    _shape_named,
    _uv_set,
    faces_of,
    points,
    topology,
)
from .nodes import _intermediate, plug_owners
from .transforms import (
    Point,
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


def _shells(count: int, links: list[tuple[int, int]]) -> list[list[int]]:
    """The groups of items the links join."""
    roots = list(range(count))

    def root(item: int) -> int:
        while roots[item] != item:
            roots[item] = roots[roots[item]]
            item = roots[item]
        return item

    for a, b in links:
        ra, rb = root(a), root(b)
        if ra != rb:
            roots[ra] = rb
    groups: dict[int, list[int]] = {}
    for item in range(count):
        groups.setdefault(root(item), []).append(item)
    return list(groups.values())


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
    counts: dict[int, int] = {}
    for part in components(wiring, picked):
        if part.kind == kind:
            shape = id(part.node)
            counts[shape] = counts.get(shape, 0) + len(part.picked)
    count = 0
    # A mesh selected twice counts twice
    for word in words or _meshes(names, selected):
        shape = id(_shape_named(names, word.partition(".")[0])[0])
        count += counts.get(shape, 0)
    return count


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
    if not args and len(words) > 1 and flag in _COUNTS:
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
    faces = faces_of(mesh)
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
        links = []
        for edge in range(len(mesh.edges) // 2):
            links.append(_edge_vertices(mesh, edge))
        return len(_shells(len(mesh.points) // 3, links))
    if flag in ("uvShell", "uvsInShell"):
        uvs, ids = _uv_set(mesh, flags.get("uvSetName"))
        links = []
        by_face = _uvs_of_faces(mesh, ids)
        for around in by_face:
            links += zip(around, around[1:])
        shells = _shells(len(uvs) // 2, links)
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
    for loops in faces_of(mesh):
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
            for node, path in _meshes_of(names, word):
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
        items = _converted(topology(wiring, node), chosen, target, inner, outer)
        texts = corner_texts(items) if target == "vtxFace" else ranges(target, items)
        found += [f"{owner}.{text}" for text in texts]
    return found


def _meshes_of(names: Names, word: str) -> list[Named]:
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
    for face, (loops, edges) in enumerate(zip(faces_of(mesh), face_edges(mesh))):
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


def _converted(
    mesh: geo.Mesh, kinds: dict[str, set[Any]], target: str, inner: bool, outer: bool
) -> list[Any]:
    """The components of a kind the corners of the given ones touch, with
    `inner` those with nothing else around them, with `outer` the others."""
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
            sides: dict[int, int] = {}
            for word in mesh.faces:
                edge = word & geo.EDGE_INDEX
                sides[edge] = sides.get(edge, 0) + 1
            beside.update(edge for edge, count in sides.items() if count == 1)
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
