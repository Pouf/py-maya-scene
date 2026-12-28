"""Names of components (`box.vtx[0:3]`, `sheet.cv[1][2]`), what they pick
and where their points are. Measured in Maya 2022 and 2025."""

from __future__ import annotations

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

from ..attribute_paths import index_text
from ..binary import geometry as geo
from ..dag_paths import parent_path
from .flags import check_flags, single, strings
from .geometry import (
    _edge_vertices,
    _placed,
    _shape_named,
    _shape_type,
    _uv_set,
    faces_of,
    points_of,
    stored,
    topology,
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
from .primitives import ranges
from .transforms import parent_matrix, pivot_named, pivot_place

if TYPE_CHECKING:
    from ..models.node import Node
    from ..storage.base import Geometry
    from .connections import Wiring
    from .names import Names

# The kind Maya names the points of a shape by, their plugs too
_POINTS = {"mesh": "vtx", "nurbsCurve": "cv", "nurbsSurface": "cv"}
# Kinds given back as named, what they pick is not worked out
_AS_NAMED = ("vtxFace", "u", "v", "uv", "sf")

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
    # Their numbers, those of a surface by u then v, of a lattice by u, t, s
    picked: Sequence[int]

    def texts(self) -> list[str]:
        """What follows the name of the shape, as Maya writes it."""
        return component_texts(self.kind, self.counts, self.picked)

    def each(self) -> list[str]:
        """One text for each component."""
        found = []
        for number in self.picked:
            places = _places(number, self.counts)
            found.append(self.kind + "".join(f"[{place}]" for place in places))
        return found


def _places(number: int, counts: tuple[int, ...]) -> tuple[int, ...]:
    """The index along each direction of a component by its number."""
    if len(counts) == 3:
        across, up, _ = counts
        return number % across, number // across % up, number // (across * up)
    if len(counts) == 2:
        return divmod(number, counts[1])
    return (number,)


def _total(counts: tuple[int, ...]) -> int:
    total = 1
    for count in counts:
        total *= count
    return total


def component_texts(
    kind: str, counts: tuple[int, ...], picked: Iterable[int]
) -> list[str]:
    """Components as Maya writes them, consecutive ones as one range. Those
    with several indices keep the order they were picked in."""
    if len(counts) == 1:
        return ranges(kind, list(picked))
    chosen = [_places(number, counts) for number in dict.fromkeys(picked)]
    if len(chosen) == _total(counts):
        return [kind + "".join(index_text(0, n - 1) for n in counts)]
    found = []
    # A surface goes along v first, a lattice along s
    first, then = (0, 1) if len(counts) == 3 else (1, 0)
    start = 0
    while start < len(chosen):
        row = _run(chosen, start, first)
        rows, end = 1, start + row
        while True:
            same = 0
            while same < row and end + same < len(chosen):
                if chosen[end + same] != _beside(chosen[start + same], then, rows):
                    break
                same += 1
            if same < row:
                break
            rows, end = rows + 1, end + row
        if len(counts) == 3 and row == rows == 1:
            end = start + _run(chosen, start, 2)
        found.append((chosen[start], chosen[end - 1]))
        if 0 < same < row:
            # The part of a row that went on the block stands alone
            found.append((chosen[end], chosen[end + same - 1]))
            end += same
        start = end
    texts = []
    for low, high in found:
        texts.append(kind + "".join(index_text(a, b) for a, b in zip(low, high)))
    return texts


def _beside(place: tuple[int, ...], axis: int, step: int) -> tuple[int, ...]:
    return place[:axis] + (place[axis] + step,) + place[axis + 1 :]


def _run(chosen: list[tuple[int, ...]], start: int, axis: int) -> int:
    """How many components go up one by one along a direction."""
    count = 1
    while start + count < len(chosen) and chosen[start + count] == _beside(
        chosen[start], axis, count
    ):
        count += 1
    return count


def _numbers_in(bracket: str, count: int, text: str) -> range:
    """The indices one bracket of a component name picks among `count`. A
    side left out or `*` is that end, and so is a number past it."""
    sides = bracket_sides(bracket)
    if sides is None:
        raise TypeError(f"Object {text} is invalid")
    ends = []
    for side, end in zip(sides, (0, count - 1)):
        if side in ("", "*"):
            ends.append(end)
        elif re.fullmatch(r"-?\d+", side):
            ends.append(max(0, min(int(side), count - 1)))
        else:
            raise NotImplementedError(f"the component {text}")
    if ends[0] > ends[1] or not count:
        raise ValueError(f"No object matches name: {text}")
    return range(ends[0], ends[1] + 1)


def _sizes(found: Geometry, kind: str) -> tuple[int, ...]:
    """How many components of a kind a geometry has, along each direction.
    A periodic curve or direction names its first points only. Empty for a
    kind that is not worked out."""
    if isinstance(found, geo.Lattice) and kind == "pt":
        return tuple(found.divisions)
    if isinstance(found, geo.Mesh):
        if kind == "vtx":
            return (len(found.points) // 3,)
        if kind == "e":
            return (len(found.edges) // 2,)
        if kind == "f":
            return (sum(1 for word in found.faces if word & geo.FACE_END),)
        if kind == "map":
            return (len(_uv_set(found, None)[0]) // 2,)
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
    """`_sizes` of the geometry a shape has."""
    meshed = _shape_type(shape) == "mesh"
    return _sizes(topology(wiring, shape) if meshed else stored(wiring, shape), kind)


def _closed(wiring: Wiring, shape: Node) -> bool:
    """Whether a curve or a surface is periodic."""
    kind = _shape_type(shape)
    if kind not in ("nurbsCurve", "nurbsSurface"):
        return False
    found = stored(wiring, shape)
    if isinstance(found, geo.NurbsSurface):
        return 2 in (found.form_u, found.form_v)
    return isinstance(found, geo.NurbsCurve) and found.form == 2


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
        kind = _POINTS.get(_shape_type(node), kind)
    return node, path, kind, brackets


def components(
    wiring: Wiring, words: Iterable[str], known: Counts | None = None
) -> Iterator[Components]:
    """What each component name picks. `known` holds the counts read before."""
    known = {} if known is None else known
    for text in words:
        node, path, kind, brackets = component_of(wiring.names, text)
        counts = known.get((id(node), kind))
        if counts is None:
            counts = known[id(node), kind] = counts_of(wiring, node, kind)
        picked: Sequence[int]
        flat = len(brackets) == 1 and len(counts) > 1 and brackets[0].strip() != "*"
        if (flat or ".cp[" in text) and _closed(wiring, node):
            # Maya counts the points a periodic shape repeats too
            raise NotImplementedError(f"the component {text}")
        if len(brackets) == 1 and counts:
            # One number counts through every direction
            picked = _numbers_in(brackets[0], _total(counts), text)
        elif len(brackets) != len(counts):
            raise NotImplementedError(f"the component {text}")
        else:
            chosen = [_numbers_in(b, n, text) for b, n in zip(brackets, counts)]
            if len(counts) == 2:
                picked = [u * counts[1] + v for u in chosen[0] for v in chosen[1]]
            else:
                s, t, _ = counts
                across, up, deep = chosen
                picked = [i + s * (j + t * k) for k in deep for j in up for i in across]
        yield Components(node, path, kind, counts, picked)


def vertices_named(wiring: Wiring, words: list[str]) -> list[int]:
    """The vertices components of a mesh name, every vertex for a whole
    mesh."""
    found: list[int] = []
    known: Counts = {}
    for word in words:
        base, dot, _ = word.partition(".")
        if not dot:
            shape, _ = _shape_named(wiring.names, base)
            found += range(len(topology(wiring, shape).points) // 3)
            continue
        ((_, _, kind, _, picked),) = components(wiring, [word], known)
        if kind != "vtx":
            raise NotImplementedError(f"the component {word}")
        found += picked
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
    if isinstance(found, geo.Mesh) and kind != "vtx":
        vertices: set[int] = set()
        if kind == "e":
            for edge in picked:
                vertices.update(_edge_vertices(found, edge))
        elif kind == "f":
            faces = faces_of(found)
            for face in picked:
                for loop in faces[face]:
                    vertices.update(loop)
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
            u, v = _places(number, asked.counts)
            numbers.append(u * row + v)
        return numbers
    return picked


def positions(wiring: Wiring, text: str, world: bool) -> list[float]:
    """The points of components, in the world or in the shape's own space, in
    centimetres one after the other."""
    (asked,) = components(wiring, [text])
    geometry = stored(wiring, asked.node)
    # Maya holds the points of meshes as 32 bit floats
    found = points_of(asked.node, geometry, isinstance(geometry, geo.Mesh))
    matrix = parent_matrix(wiring, asked.path) if world else None
    flat: list[float] = []
    for index in point_numbers(geometry, asked):
        position = found[index]
        if matrix is not None:
            position = _placed(position, matrix)
        flat += position
    return flat


def point_position(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[float]:
    """The first point a component names, in the world, or in the shape's
    own space with `local`. A pivot named counts as a point."""
    check_flags("pointPosition", flags, ("world", "local"))
    text = single("pointPosition", args)
    linear = wiring.names.scene.units.size("linear")
    pivot = pivot_named(wiring.names, text)
    if pivot is not None:
        found = pivot_place(wiring, *pivot, not flags.get("local"))
        return [number / linear for number in found]
    if component_of(wiring.names, text)[2] in ("e", "f"):
        raise RuntimeError("Current selection doesn't match required selection type.")
    found = positions(wiring, text, not flags.get("local"))
    return [number / linear for number in found[:3]]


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
