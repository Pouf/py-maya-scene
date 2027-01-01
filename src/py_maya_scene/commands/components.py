"""Names of components (`box.vtx[0:3]`, `sheet.cv[1][2]`), what they pick
and where their points are. Measured in Maya 2022 and 2025."""

from __future__ import annotations

import logging
import re
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    Iterable,
    Iterator,
    NamedTuple,
    Sequence,
    Tuple,
)

from ..binary import geometry as geo
from ..binary.scene_chunks import float32_or_infinity
from ..dag_paths import parent_path
from .component_names import (
    bracket_numbers,
    component_texts,
    places_of,
    total_of,
)
from .flags import check_flags, one_string, strings
from .geometry import (
    POINTS,
    _placed,
    _shape_kind,
    _shape_named,
    _shape_type,
    _sides,
    _uv_set,
    edit_points,
    has_history,
    point_at,
    points_of,
    shown_tweaks,
    stored,
    topology,
    vertices_of,
)
from .names import parses
from .nodes import (
    _once,
    bracket_sides,
    is_pattern,
    part_name,
    plug_name,
    plug_owners,
    spread,
)
from .nurbs import span_ends
from .transforms import parent_matrix, pivot_named, pivot_place

if TYPE_CHECKING:
    from ..models.node import Node
    from ..storage.base import Geometry
    from .connections import Wiring
    from .names import Names

log = logging.getLogger(__name__)

# Kinds given back as named, what they pick is not worked out
_AS_NAMED = ("u", "v", "uv", "sf")

# How many components shapes have, by shape and by kind, kept by a command
# that names several components
Counts = Dict[Tuple[int, str], Tuple[int, ...]]


class Components(NamedTuple):
    """The components of a shape one name picks."""

    node: Node
    path: str
    kind: str
    # How many there are along each direction
    counts: tuple[int, ...]
    # Their numbers, those of a surface by u then v, of a lattice by u, t, s,
    # of the corners of a mesh by vertex then face
    picked: Sequence[int]

    def texts(self) -> list[str]:
        """What follows the name of the shape, as Maya writes it."""
        return component_texts(self.kind, self.counts, self.picked)

    def each(self) -> list[str]:
        """One text for each component."""
        found = []
        for number in self.picked:
            places = places_of(number, self.counts)
            found.append(self.kind + "".join(f"[{place}]" for place in places))
        return found


def _corners(mesh: geo.Mesh) -> list[tuple[int, int]]:
    """The vertex and the face of each corner, face after face."""
    found = []
    for face, loops in enumerate(geo.faces_of(mesh)):
        for loop in loops:
            found += [(vertex, face) for vertex in loop]
    return found


def _faces_at(wiring: Wiring, node: Node) -> dict[int, list[tuple[int, int]]]:
    """The corners of each vertex of a mesh with their faces."""

    def work() -> dict[int, list[tuple[int, int]]]:
        found: dict[int, list[tuple[int, int]]] = {}
        for corner, (vertex, face) in enumerate(_corners(topology(wiring, node))):
            found.setdefault(vertex, []).append((corner, face))
        return found

    return wiring.once(node, "faces at", work)


def sizes(found: Geometry, kind: str) -> tuple[int, ...]:
    """How many components of a kind a geometry has, along each direction.
    A periodic curve or direction names its first points only by `cv`, and
    all those it stores by `cp`. Empty for a kind that is not worked out."""
    if isinstance(found, geo.Mesh):
        if kind == "vtx":
            return (len(found.points) // 3,)
        if kind == "e":
            return (len(found.edges) // 2,)
        if kind == "f":
            return (sum(1 for word in found.faces if word & geo.FACE_END),)
        if kind == "map":
            return (len(_uv_set(found, None)[0]) // 2,)
        if kind == "vtxFace":
            return (*sizes(found, "vtx"), *sizes(found, "f"))
    elif kind == ("pt" if isinstance(found, geo.Lattice) else "cp"):
        return tuple(count for count, _ in _sides(found))
    if isinstance(found, geo.NurbsCurve):
        if kind == "cv":
            return (found.spans + (0 if found.form == 2 else found.degree),)
        if kind == "ep":
            return (found.spans + (0 if found.form == 2 else 1),)
    if isinstance(found, geo.NurbsSurface) and kind in ("cv", "ep"):
        more = (found.degree_u, found.degree_v) if kind == "cv" else (1, 1)
        return (
            found.spans_u + (0 if found.form_u == 2 else more[0]),
            found.spans_v + (0 if found.form_v == 2 else more[1]),
        )
    return ()


def counts_of(wiring: Wiring, shape: Node, kind: str) -> tuple[int, ...]:
    """`sizes` of the geometry a shape has."""
    meshed = _shape_type(shape) == "mesh"
    return sizes(topology(wiring, shape) if meshed else stored(wiring, shape), kind)


def is_component(names: Names, text: str) -> bool:
    """Whether a word names components of a shape (`rope.cv[*]`)."""
    if "[" not in text.partition(".")[2]:
        return False
    try:
        found, parts = plug_owners(names, text)
    except ValueError:
        return False
    return parts and found[0][0]._is_shape


def component_of(names: Names, text: str) -> tuple[Node, str, str, list[str]]:
    """The shape a component name is of, its path, the kind of component and
    what is between each pair of brackets."""
    found, parts = plug_owners(names, text)
    if not parts or not found[0][0]._is_shape:
        raise ValueError(f"No object matches name: {text}")
    if len(found) > 1:
        names.one(text.partition(".")[0])
        raise NotImplementedError(f"{text}, which several shapes have")
    node, path = found[0]
    kind, brackets = part_name(node, text.partition(".")[2])
    if kind in ("pt", "cp"):
        kind = POINTS.get(_shape_type(node), kind)
    return node, path, kind, brackets


def components(
    wiring: Wiring, words: Iterable[str], known: Counts | None = None
) -> Iterator[Components]:
    """What each component name picks. `known` holds the counts read before."""
    known = {} if known is None else known
    for text in words:
        node, path, kind, brackets = component_of(wiring.names, text)
        sized = kind
        plug = False
        if kind == "cv":
            # A plug, or one number for a surface, counts the points a
            # periodic shape repeats too
            flat = len(brackets) == 1 and brackets[0].strip() != "*"
            plug = part_name(node, text.partition(".")[2])[0] == "cp"
            if plug or (flat and _shape_type(node) == "nurbsSurface"):
                sized = "cp"
        counts = known.get((id(node), sized))
        if counts is None:
            counts = known[id(node), sized] = counts_of(wiring, node, sized)
        picked: Sequence[int]
        if kind == "vtxFace":
            asked = [range(count) for count in counts]
            for place, bracket in enumerate(brackets):
                asked[place] = bracket_numbers(bracket, counts[place], text)
            sides = bracket_sides(brackets[0])
            if sides and sides[0].isdigit() and int(sides[0]) >= counts[0]:
                raise ValueError(f"No object matches name: {text}")
            faces = _faces_at(wiring, node)
            wanted = set(asked[1])
            # In the order of the faces
            corners = []
            for vertex in set(asked[0]):
                for corner, face in faces.get(vertex, ()):
                    if face in wanted:
                        corners.append((corner, vertex * counts[1] + face))
            picked = [number for _, number in sorted(corners)]
        elif kind == "ep" and len(brackets) < len(counts):
            raise ValueError(f"No object matches name: {text}")
        elif len(brackets) == 1 and counts:
            # One number counts through every direction
            total = total_of(counts)
            if not total and kind == "map" and any(counts_of(wiring, node, "f")):
                # Maya names a UV of a mesh with faces and no UV
                total = 1
            picked = bracket_numbers(brackets[0], total, text)
            if sized != kind and not plug:
                own = counts_of(wiring, node, kind)
                missed = [n for n in picked if places_of(n, counts)[1] >= own[1]]
                if missed and len(picked) > 1:
                    raise NotImplementedError(f"the component {text}")
                if missed:
                    raise ValueError(f"No object matches name: {text}")
        elif len(brackets) != len(counts):
            raise NotImplementedError(f"the component {text}")
        else:
            chosen = [bracket_numbers(b, n, text) for b, n in zip(brackets, counts)]
            if len(counts) == 2:
                picked = [u * counts[1] + v for u in chosen[0] for v in chosen[1]]
            else:
                s, t, _ = counts
                across, up, deep = chosen
                picked = [i + s * (j + t * k) for k in deep for j in up for i in across]
        yield Components(node, path, kind, counts, picked)


def points_picked(wiring: Wiring, words: list[str]) -> list[Components]:
    """The points words name, all of them for a shape."""
    found = []
    known: Counts = {}
    for word in words:
        if "." not in word:
            shape, path = _shape_named(wiring.names, word)
            kind = POINTS[_shape_type(shape)]
            counts = counts_of(wiring, shape, kind)
            picked = range(total_of(counts))
            found.append(Components(shape, path, kind, counts, picked))
            continue
        (asked,) = components(wiring, [word], known)
        if asked.kind != POINTS[_shape_type(asked.node)]:
            raise NotImplementedError(f"the component {word}")
        found.append(asked)
    return found


def points_named(wiring: Wiring, words: list[str]) -> list[int]:
    """The places in a geometry of the points words name, all of them for a
    shape, but for those a closed one repeats."""
    found: list[int] = []
    for asked in points_picked(wiring, words):
        if len(asked.counts) == 2:
            found += point_numbers(stored(wiring, asked.node), asked)
        else:
            found += asked.picked
    return list(dict.fromkeys(found))


def point_plugs(wiring: Wiring, words: Iterable[str]) -> list[str]:
    """What `listConnections` lists for words that may name components, the
    plugs of the points these are made of that are connected."""
    names = wiring.names
    found: list[str] = []
    known: Counts = {}
    for word in words:
        if not is_component(names, word):
            found.append(word)
            continue
        shape, path, _, _ = component_of(names, word)
        plugs: dict[int, str] = {}
        for _, source, destination in wiring.entries(shape):
            for plug in (source, destination):
                held = re.match(r"(?:pt|cp)\[([0-9]+)\]", plug.attribute)
                if plug.node is shape and held:
                    plugs[int(held.group(1))] = held.group()
        if plugs:
            (asked,) = components(wiring, [word], known)
            for number in point_numbers(stored(wiring, shape), asked):
                if number in plugs:
                    found.append(f"{path}.{plugs[number]}")
    return found


def point_numbers(found: Geometry, asked: Components) -> Sequence[int]:
    """The places in a geometry of the points components are, the vertices
    of the edges, faces and UVs of a mesh in their order."""
    kind, picked = asked.kind, asked.picked
    if isinstance(found, geo.Mesh) and kind == "vtxFace":
        return list(dict.fromkeys(number // asked.counts[1] for number in picked))
    if isinstance(found, geo.Mesh) and kind in ("e", "f"):
        return sorted(vertices_of(found, kind, picked))
    if isinstance(found, geo.Mesh) and kind != "vtx":
        vertices: set[int] = set()
        if kind == "map":
            _, ids = _uv_set(found, None)
            holders: dict[int, int] = {}
            for uv, (vertex, _) in zip(ids, _corners(found)):
                holders.setdefault(uv, vertex)
            vertices.update(holders[uv] for uv in picked if uv in holders)
        else:
            raise NotImplementedError(f"the points of {asked.node.name}.{kind}")
        return sorted(vertices)
    if kind == "ep":
        raise NotImplementedError(f"the points of {asked.node.name}.{kind}")
    if isinstance(found, geo.NurbsSurface):
        # A periodic direction stores more points than it names
        row = found.spans_v + found.degree_v
        numbers = []
        for number in picked:
            u, v = places_of(number, asked.counts)
            numbers.append(u * row + v)
        return numbers
    return picked


def positions(wiring: Wiring, text: str, world: bool) -> list[float]:
    """The points of components, in the world or in the shape's own space, in
    centimetres one after the other."""
    (asked,) = components(wiring, [text])
    geometry = stored(wiring, asked.node)
    if asked.kind == "ep" and isinstance(geometry, geo.NurbsCurve):
        found, numbers = edit_points(wiring, asked.node, geometry), asked.picked
    else:
        # Maya holds the points of meshes as 32 bit floats
        found = points_of(wiring, asked.node, geometry, isinstance(geometry, geo.Mesh))
        numbers = point_numbers(geometry, asked)
    matrix = parent_matrix(wiring, asked.path) if world else None
    flat: list[float] = []
    for index in numbers:
        position = found[index]
        if matrix is not None:
            position = _placed(position, matrix)
        flat += position
    return flat


# The names `getAttr` reads points by, and what follows for one coordinate
_POINT_PLUG = re.compile(
    r"(cv|ep|vtx|f|e|pt|pnts|cp|controlPoints|vt|vrts)((?:\[[^\]]*\])+)"
    r"(?:\.(?:pnt|p)?([xyz])(?:Value|v)?)?"
)


def point_values(wiring: Wiring, word: str) -> Any:
    """What `getAttr` gives for points of a shape. The points of a curve, a
    surface or a lattice with no history, else what the shape adds to the
    points, and those of a mesh without that for `vrts`. None for another
    plug."""
    names = wiring.names
    holder, _, rest = word.partition(".")
    match = _POINT_PLUG.fullmatch(rest)
    if match is None:
        return None
    kind, brackets, axis = match.groups()
    own = kind in ("vt", "vrts")
    kind = "vtx" if own else {"pnts": "pt", "controlPoints": "cp"}.get(kind, kind)
    named = f"{holder}.{kind}{brackets}"
    if not is_component(names, named):
        return None
    try:
        (asked,) = components(wiring, [named])
    except ValueError:
        raise RuntimeError("No attribute was specified.") from None
    node = asked.node
    found = stored(wiring, node)
    linear = node.scene.units.size("linear")
    values: list[tuple[float, float, float]] = []
    if own and isinstance(found, geo.Mesh):
        if axis is not None:
            return None
        if re.fullmatch(r"\[\d+\]", brackets) and int(brackets[1:-1]) > asked.picked[0]:
            raise RuntimeError("The value for the attribute could not be retrieved.")
        # Maya gives these in centimetres in every unit
        for index in asked.picked:
            x, y, z = found.points[index * 3 : index * 3 + 3]
            values.append(
                (float32_or_infinity(x), float32_or_infinity(y), float32_or_infinity(z))
            )
    elif isinstance(found, geo.NurbsCurve) and kind == "ep":
        places = edit_points(wiring, node, found)
        for index in asked.picked:
            x, y, z = places[index]
            values.append((x / linear, y / linear, z / linear))
    elif isinstance(found, geo.Mesh) or has_history(wiring, node):
        moved = shown_tweaks(wiring, node)
        for index in point_numbers(found, asked):
            x, y, z = moved.get(index, (0.0, 0.0, 0.0))
            if isinstance(found, geo.Mesh):
                x, y, z = (
                    float32_or_infinity(number * linear) / linear
                    for number in (x, y, z)
                )
            values.append((x, y, z))
    else:
        places = points_of(wiring, node, found)
        for index in point_numbers(found, asked):
            x, y, z = places[index]
            values.append((x / linear, y / linear, z / linear))
    if axis is None:
        return values
    if len(values) != 1:
        raise NotImplementedError(f"getAttr of {word}")
    return values[0]["xyz".index(axis)]


def point_indices(wiring: Wiring, word: str, size: bool) -> list[int] | int | None:
    """The indices of the points of a shape, those a periodic one repeats
    too, or how many with `size`, when a word names the plug of all of them.
    None for another plug and for the indices of points with history."""
    name = word.partition(".")[2]
    if name not in ("cp", "controlPoints", "vt", "vrts"):
        return None
    try:
        nodes = [node for node, _ in plug_owners(wiring.names, word)[0]]
    except (TypeError, ValueError):
        return None
    if len(nodes) != 1 or _shape_kind(nodes[0]) is None:
        return None
    kind = "vtx" if name[0] == "v" else "pt" if nodes[0].type == "lattice" else "cp"
    count = total_of(counts_of(wiring, nodes[0], kind))
    if size:
        return count
    if kind != "vtx" and has_history(wiring, nodes[0]):
        return None
    return list(range(count))


def point_position(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[float]:
    """The first point a component names, in the world, or in the shape's
    own space with `local`. A pivot named counts as a point, and so does a
    parameter of a curve or two of a surface."""
    check_flags("pointPosition", flags, ("world", "local"))
    text = one_string(args)
    unfit = "Current selection doesn't match required selection type."
    if "." not in text:
        raise RuntimeError(unfit)
    linear = wiring.names.scene.units.size("linear")
    pivot = pivot_named(wiring.names, text)
    if pivot is not None:
        found = pivot_place(wiring, *pivot, not flags.get("local"))
        return [number / linear for number in found]
    node, path, kind, brackets = component_of(wiring.names, text)
    surface = _shape_type(node) == "nurbsSurface"
    if kind in ("e", "f", "vtxFace") or (surface and kind in ("u", "v")):
        raise RuntimeError(unfit)
    if any(":" in bracket or bracket == "*" for bracket in brackets):
        log.warning("Only one item can be selected.  Using the first selection.")
    if kind not in ("u", "uv") and not (surface and kind == "ep"):
        found = positions(wiring, text, not flags.get("local"))
        return [number / linear for number in found[:3]]
    geometry = stored(wiring, node)
    if isinstance(geometry, geo.NurbsSurface) and kind == "ep":
        (asked,) = components(wiring, [text])
        u, v = places_of(asked.picked[0], asked.counts)
        values = [
            span_ends(geometry.knots_u, geometry.degree_u, geometry.spans_u)[u],
            span_ends(geometry.knots_v, geometry.degree_v, geometry.spans_v)[v],
        ]
    else:
        values = []
        for bracket in brackets:
            try:
                values.append(float(bracket))
            except ValueError:
                raise NotImplementedError(f"pointPosition of {text}") from None
    place = point_at(wiring, node, geometry, values)
    if not flags.get("local"):
        place = _placed(place, parent_matrix(wiring, path))
    return [number / linear for number in place]


def as_named(kind: str, text: str) -> str | None:
    """What follows the node in the name of components of a kind that is
    given back as named, None for the other kinds."""
    if kind not in _AS_NAMED:
        return None
    rest = text.partition(".")[2]
    if "*" in rest or "[:" in rest or ":]" in rest:
        raise NotImplementedError(f"the component {text}")
    return rest


def list_parts(
    names: Names,
    wiring: Callable[[], Wiring],
    given: list[str],
    flags: dict[str, Any],
) -> list[str]:
    """`ls` of names with plugs or components, the node first by Maya's name
    for it. `objectsOnly` gives the node of a plug and the shape of a
    component, `flatten` names components one by one."""
    if set(flags) - {"long", "objectsOnly", "flatten"}:
        raise NotImplementedError(f"ls of plugs with {sorted(flags)}")
    full_paths = bool(flags.get("long"))
    known: Counts = {}
    listed: list[str] = []
    for text in strings(spread(names, tuple(given))):
        node_name, dot, rest = text.partition(".")
        if not parses(node_name):
            raise NotImplementedError(f"ls of {text}")
        if is_pattern(node_name):
            # It found nothing
            continue
        found = names.find(node_name)
        # The nodes of a name newest first, their plugs oldest first
        for node, path in reversed(found) if dot else found:
            prefix = path if full_paths else names.name(node, path)
            if not dot:
                listed.append(prefix)
                continue
            word = f"{path}.{rest}"
            try:
                if is_component(names, word):
                    listed += _listed(names, wiring, word, flags, known)
                    continue
                owners, _ = plug_owners(names, word)
            except TypeError:
                raise RuntimeError(f"Syntax error: {text}") from None
            except ValueError:
                # Maya lists nothing for a plug no node has
                continue
            for owner, place in owners:
                name = place if full_paths else names.name(owner, place)
                if not flags.get("objectsOnly"):
                    name = f"{name}.{plug_name(owner, rest)}"
                listed.append(name)
    return _once(names, listed)


def _listed(
    names: Names,
    wiring: Callable[[], Wiring],
    word: str,
    flags: dict[str, Any],
    known: Counts,
) -> list[str]:
    """`ls` of one component name."""
    shape, path, kind, _ = component_of(names, word)
    full = bool(flags.get("long"))
    kept = as_named(kind, word)
    asked = None
    if kept is None:
        try:
            (asked,) = components(wiring(), [word], known)
        except NotImplementedError:
            if not flags.get("objectsOnly"):
                raise
    if flags.get("objectsOnly"):
        return [path if full else names.name(shape, path)]
    owner = holder_name(names, shape, path, full)
    if asked is None:
        if flags.get("flatten") and ":" in str(kept):
            raise NotImplementedError(f"ls of {word} with flatten")
        return [f"{owner}.{kept}"]
    texts = asked.each() if flags.get("flatten") else asked.texts()
    return [f"{owner}.{part}" for part in texts]


def holder_name(names: Names, shape: Node, path: str, full: bool = False) -> str:
    """The name the components of a shape go by, that of the transform when
    it has no other child but intermediate ones."""
    holder, place = shape, path
    for parent, above in names.find(parent_path(path)):
        others = [c for c in names.scene._child_nodes(parent) if c is not shape]
        if all(child.attr("intermediateObject").value for child in others):
            holder, place = parent, above
    return place if full else names.name(holder, place)


# `filterExpand` masks: the component kind they keep and the shapes it is on,
# no kind for whole objects
_MASKS = {
    9: (None, ("nurbsCurve",)),
    12: (None, ("mesh",)),
    28: ("cv", ("nurbsCurve", "nurbsSurface")),
    30: ("ep", ("nurbsCurve", "nurbsSurface")),
    31: ("vtx", ("mesh",)),
    32: ("e", ("mesh",)),
    34: ("f", ("mesh",)),
    35: ("map", ("mesh",)),
    46: ("pt", ("lattice",)),
    70: ("vtxFace", ("mesh",)),
}


def filter_expand(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    """The objects and components of kinds the masks name, each component
    on its own unless `expand` is off."""
    check_flags("filterExpand", flags, ("selectionMask", "expand", "fullPath"))
    given = flags.get("selectionMask")
    masks = [given] if isinstance(given, int) else list(given or [])
    for mask in masks:
        if mask not in _MASKS:
            raise NotImplementedError(f"filterExpand of the mask {mask}")
    full = bool(flags.get("fullPath"))
    names = wiring.names
    known: Counts = {}
    found: list[str] = []
    for word in strings(args):
        if is_component(names, word):
            node, path, kind, _ = component_of(names, word)
            if not any(_MASKS[m][0] == kind for m in masks):
                continue
            # A full path names components by their shape
            owner = path if full else holder_name(names, node, path)
            (asked,) = components(wiring, [word], known)
            texts = asked.each() if flags.get("expand", True) else asked.texts()
            for mask in masks:
                wanted, shapes = _MASKS[mask]
                if wanted == kind and node.type in shapes:
                    found += [f"{owner}.{text}" for text in texts]
            continue
        base, dot, rest = word.partition(".")
        if dot:
            plug_owners(names, word)
            continue
        node, path = _shape_named(names, base)
        for mask in masks:
            wanted, shapes = _MASKS[mask]
            if wanted is None and node.type in shapes:
                found.append(path if full else holder_name(names, node, path))
    return found or None
