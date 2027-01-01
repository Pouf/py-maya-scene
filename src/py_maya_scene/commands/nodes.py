"""Commands on nodes, `ls`, `objExists`, `nodeType`, `lockNode` and `listRelatives`."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from ..attribute_paths import parse_path, root_name
from ..dag_paths import below, last_name, parent_path
from ..data.node_types import DEFAULT_NODES
from ..models.referencing import SHARED
from ..resolvers.attribute_names import long_attribute_name
from ..resolvers.default_nodes import default_node_names
from ..resolvers.file_attributes import maya_year, type_chain
from ..resolvers.type_details import attribute_details, plugin_attributes
from .flags import check_flags, no_more, strings
from .names import parses

if TYPE_CHECKING:
    from typing import Callable

    from ..models.node import Node
    from ..resolvers.attribute_specs import AttributeSpec
    from .connections import Plug, Wiring
    from .names import Named, Names

# `ls` flags that keep the nodes of a type, with that type
_KINDS = {
    "transforms": "transform",
    "shapes": "shape",
    "cameras": "camera",
    "lights": "light",
    "geometry": "geometryShape",
    "sets": "objectSet",
    "partitions": "partition",
    "references": "reference",
}
_LS_FLAGS = (
    "long",
    "showType",
    "dagObjects",
    "assemblies",
    "type",
    "exactType",
    "referencedNodes",
    "defaultNodes",
    "lockedNodes",
    "noIntermediate",
    "intermediateObjects",
    "allPaths",
    "materials",
    "textures",
    "readOnly",
    "objectsOnly",
    "flatten",
    "uuid",
    "recursive",
    "shortNames",
    "visible",
    "dependencyNodes",
    "showNamespace",
    *_KINDS,
)
_UUID = re.compile(r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}")
# The components Maya finds on each type of shape, points by their plugs too
_PARTS = {
    "mesh": ("vtx", "e", "f", "map", "vtxFace", "pt", "cp"),
    "nurbsCurve": ("cv", "ep", "u", "knot", "cp"),
    "nurbsSurface": ("cv", "ep", "u", "v", "uv", "sf", "cp"),
    "lattice": ("pt", "cp"),
}
_PART = re.compile(r"(\w+)((?:\[[^\]]*\])+)")
_INDEX = r"\s*(?:-?\d+(?:\.\d+)?|\*)?\s*"
_INDICES = re.compile(f"{_INDEX}(?::{_INDEX})?")
# The plugs of a transform Maya takes for components
_HANDLES = frozenset(("rp", "sp", "ra", "hdl"))


def is_a(node: Node, node_type: str) -> bool:
    """Whether the node is of `node_type` or of a type that inherits it."""
    if node_type == "transform":
        return node.is_transform
    if node_type == "dagNode":
        return node.is_dag
    return node_type in type_chain(node.type, node.scene.version)


def _children(node: Node, path: str) -> list[Named]:
    return [
        (child, below(path, node._is_shape) + child.name) for child in node.children
    ]


def _hierarchy(roots: list[Named]) -> list[Named]:
    """The nodes and what is under them, each node once, parents first.
    `ls -dagObjects` stops at shapes, it leaves out the nodes under them."""
    found = []
    seen = set()
    # Walk without recursing, rigs nest joints hundreds of levels deep
    stack = list(reversed(roots))
    while stack:
        node, path = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        found.append((node, path))
        if not node._is_shape:
            stack += reversed(_children(node, path))
    return found


def _descendants(node: Node, path: str, seen: set[int]) -> list[Named]:
    """What is under the node, the deepest first, as `listRelatives
    -allDescendents` lists it. The nodes under a shape are left out, but for
    the shape asked, and an instanced node comes once, by its first path.
    `seen` holds the `id` of the nodes listed."""
    found = []
    stack = _children(node, path)
    while stack:
        child, child_path = stack.pop()
        found.append((child, child_path))
        if not child._is_shape:
            stack += _children(child, child_path)
    found.reverse()
    listed = []
    for child, child_path in found:
        if id(child) not in seen:
            seen.add(id(child))
            listed.append((child, child_path))
    return listed


def _listed(wiring: Wiring | None, name: str, attribute: str) -> set[int]:
    """The nodes connected to one of Maya's default lists, by `id`. Maya
    takes its materials and textures from these lists, whatever their types."""
    assert wiring is not None  # given with the flags that read the lists
    holder, _ = wiring.names.one(name)
    found = set()
    for _, source, destination in wiring.entries(holder):
        if destination.node is not holder:
            continue
        if destination.attribute.partition("[")[0] == attribute:
            found.add(id(source.node))
    return found


def ls(
    names: Names,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    wiring: Wiring | None = None,
) -> list[str]:
    """`wiring` is needed for the `materials`, `textures` and `visible`
    flags only."""
    check_flags("ls", flags, _LS_FLAGS)
    if flags.get("showType") and flags.get("showNamespace"):
        raise RuntimeError(
            "The -st/showType and -sns/showNamespace flags are mutually exclusive "
            "and cannot be used together."
        )
    patterns = strings(args)
    found: list[Named] = []
    if patterns:
        for pattern in patterns:
            if _UUID.fullmatch(pattern):
                found += _with_uuid(names, pattern)
                continue
            if not parses(pattern):
                raise RuntimeError(f"Syntax error: {pattern}")
            found += names.find(pattern, bool(flags.get("recursive")))
    else:
        for node in names.nodes:
            found.append((node, node.path if node.is_dag else node.name))
    if flags.get("dagObjects"):
        if not patterns:
            found = [(n, p) for n, p in found if n.is_dag and n.parent_name is None]
            # The world lists last what was put under it since the file was read
            found.sort(key=lambda named: names.scene._attachment(named[0]))
        # An instanced node goes by its first path, whichever parent led to it
        found = [(node, node.path) for node, _ in _hierarchy(found)]
    types = []
    for flag in ("type", "exactType"):
        if flag in flags:
            types += strings((flags[flag],))
    for flag, node_type in _KINDS.items():
        if flags.get(flag):
            types.append(node_type)
    materials, textures = flags.get("materials"), flags.get("textures")
    if materials and textures or types and (materials or textures):
        # Maya then lists the nodes of each
        raise NotImplementedError("ls of materials or textures and other types")
    if types and flags.get("dependencyNodes"):
        # Every node is one. Their order next to a type depends on the version
        raise NotImplementedError("ls -dependencyNodes and types")
    if types and (patterns or flags.get("dagObjects")):
        found = [(n, p) for n, p in found if _of_types(n, types, "exactType" in flags)]
    elif types:
        # Type after type as asked, the nodes of each by name
        kept: list[Named] = []
        for node_type in types:
            of_type = [
                (n, p)
                for n, p in found
                if _of_types(n, [node_type], "exactType" in flags)
            ]
            kept += names.sorted(of_type)
        found = []
        seen = set()
        for node, path in kept:
            if id(node) not in seen:
                seen.add(id(node))
                found.append((node, path))
    if flags.get("references") and not patterns:
        found = [(n, p) for n, p in found if n.name != SHARED]
    if flags.get("assemblies"):
        found = [(n, p) for n, p in found if n.is_dag and n.parent_name is None]
        # In the world's order, which `reorder` and `parent` change
        found.sort(key=lambda named: names.scene._attachment(named[0]))
    if flags.get("defaultNodes"):
        defaults = set(default_node_names(names.scene.version))
        found = [(n, p) for n, p in found if n.is_default and n.name in defaults]
    if flags.get("lockedNodes"):
        found = [(n, p) for n, p in found if n.locked]
    if flags.get("materials"):
        listed = _listed(wiring, "defaultShaderList1", "s")
        found = [(n, p) for n, p in found if id(n) in listed]
    if flags.get("textures"):
        listed = _listed(wiring, "defaultTextureList1", "tx")
        found = [(n, p) for n, p in found if id(n) in listed]
    if flags.get("referencedNodes") or flags.get("readOnly"):
        found = [(n, p) for n, p in found if n.is_referenced]
    if flags.get("noIntermediate"):
        found = [(n, p) for n, p in found if not _intermediate(n)]
    if flags.get("intermediateObjects"):
        found = [(n, p) for n, p in found if not n.is_dag or _intermediate(n)]
    if flags.get("visible"):
        found = [(n, p) for n, p in found if _visible(names, wiring, n, p)]
    if flags.get("allPaths") and (patterns or types or flags.get("dagObjects")):
        # Every node of the scene comes by its first path all the same
        found = _all_paths(found)
    listed = []
    for node, path in found:
        if flags.get("uuid"):
            if node.uuid is None:
                # Maya draws one each session for a node the file does not store
                raise NotImplementedError(f"the UUID of {node.name}")
            listed.append(node.uuid)
        else:
            listed.append(path if flags.get("long") else names.name(node, path))
        if flags.get("showType"):
            listed.append(node.type)
        if flags.get("showNamespace"):
            listed.append(node.name.rpartition(":")[0] or ":")
    if patterns and not flags.get("showType") and not flags.get("showNamespace"):
        return _once(names, listed)
    return listed


def _all_paths(found: list[Named]) -> list[Named]:
    """Each node by the path it was found by, then by its others."""
    listed = []
    for node, path in found:
        listed.append((node, path))
        if node.is_dag:
            listed += [(node, other) for other in node.paths if other != path]
    return listed


def _once(names: Names, listed: list[str]) -> list[str]:
    """What `ls` gives for names that lead to the same thing. Maya 2022
    lists it each time, Maya 2025 once, and then everything by name. Maya
    2023 and 2024 were not measured and go by Maya 2022."""
    if maya_year(names.scene.version) >= 2025 and len(set(listed)) < len(listed):
        return sorted(set(listed))
    return listed


def _visible(names: Names, wiring: Wiring | None, node: Node, path: str) -> bool:
    """Whether a node shows, by its `visibility` and that of each node above
    it on its path. Display layers, overrides and templates hide nothing
    from `ls -visible`, and nodes outside the DAG all show."""
    if not node.is_dag:
        return True
    if "->" in path:
        raise NotImplementedError(f"ls visible of {path}, a node under a shape")
    assert wiring is not None
    prefix = ""
    for name in path.strip("|").split("|"):
        prefix += f"|{name}"
        above = names.scene._find(prefix)
        assert above is not None  # a path of a node of the scene
        if wiring.driver(above, "v", "visibility") is not None:
            raise NotImplementedError(
                f"ls visible of {path}, whose visibility is driven"
            )
        if not above.attr("visibility").value:
            return False
    return True


def _with_uuid(names: Names, uuid: str) -> list[Named]:
    node = names.with_uuid(uuid)
    if node is None:
        # Maya reads a UUID no node has as a name, which it cannot parse
        raise RuntimeError(f"Syntax error: {uuid}")
    return [(node, node.path if node.is_dag else node.name)]


def object_type(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("objectType", flags, ("isType", "isAType"))
    words = strings(args)
    if not words:
        raise RuntimeError("No object name specified.")
    if len(words) > 1:
        raise TypeError("Too many objects or values.")
    try:
        node = _typed(names, args)
    except RuntimeError:
        told = f"Object '{words[0]}' not found."
        if not is_pattern(words[0]) or not names.find(words[0]):
            told = f"No object matches name: {words[0]}\n{told}"
        raise RuntimeError(told) from None
    if "isType" in flags:
        return node.type == flags["isType"]
    if "isAType" in flags:
        return is_a(node, flags["isAType"])
    return node.type


def _of_types(node: Node, types: list[str], exact: bool) -> bool:
    if exact:
        return node.type in types
    return any(is_a(node, node_type) for node_type in types)


def _intermediate(node: Node) -> bool:
    return node._is_shape and bool(node.attr("intermediateObject").value)


def shown_shapes(node: Node) -> list[Node]:
    """The shapes of a transform that are no intermediate objects, hidden or
    not."""
    return [c for c in node.children if c._is_shape and not _intermediate(c)]


def first_shape(node: Node) -> Node:
    """The first shape of a transform that is no intermediate object, or the
    node."""
    shapes = shown_shapes(node) if node.is_transform else []
    return shapes[0] if shapes else node


def absent_attributes(node: Node) -> set[str]:
    """Short names of the attributes plugins add to the type of the node,
    for the plugins the scene does not require. Maya has them once the
    plugin is loaded."""
    required = {plugin.name for plugin in node.scene.plugins}
    absent = set()
    added = plugin_attributes(node.type, node.scene.version)
    for short_name, plugin in added.items():
        if plugin not in required:
            absent.add(short_name)
    return absent


def _leads(specs: Mapping[str, AttributeSpec], above: str, name: str) -> bool:
    """Whether an attribute is under another with no multi between the two,
    which a plug has to name."""
    parent = specs[name].parent
    while parent is not None and parent != above:
        if specs[parent].multi:
            return False
        parent = specs[parent].parent
    return parent is not None


def has_attribute(node: Node, attribute: str) -> bool:
    """Whether the node has the attribute, named by short or long names, each
    under the one before it."""
    specs = node._specs()
    short = node._short_name(attribute)
    try:
        path = parse_path(short)
    except ValueError:
        return False
    absent = absent_attributes(node)
    above = None
    for name, index in path:
        if name not in specs or name in absent:
            return False
        if index is not None and not specs[name].multi:
            return False
        if above is not None and not _leads(specs, above, name):
            return False
        above = name
    return True


def check_plug(text: str) -> None:
    """Refuse a plug whose attribute holds a character names cannot have
    or starts with a digit, as Maya does."""
    attribute = re.sub(r"\[[^\]]*\]", "", text.partition(".")[2])
    if re.search(r"[^A-Za-z0-9_.]", attribute) or attribute[:1].isdigit():
        raise TypeError(f"Object {text} is invalid")


def unaliased(node: Node, attribute: str) -> str:
    """`attribute` with the plug an alias of the node names in place of the
    alias at its start."""
    start = attribute.partition(".")[0].partition("[")[0]
    target = node.aliases().get(start)
    if target is None:
        return attribute
    return target + attribute[len(start) :]


def per_instance(node: Node, name: str) -> bool:
    """Whether a multi has an element per instance of the node, as
    `worldMatrix`. `instObjGroups`, `compInstObjGroups` and an effector's
    `handlePath` have one too, with no flag for it."""
    if name in ("iog", "ciog") or (name == "hp" and node.type == "ikEffector"):
        return True
    details = attribute_details(node.type, node.scene.version)
    return name in details and details[name].per_instance


def indexed(node: Node, attribute: str) -> bool:
    """Whether each multi on the way to a plug the node has is given an
    index. Maya finds no plug through a multi with none, but one that
    takes the index of the instance."""
    specs = node._specs()
    path = parse_path(node._short_name(attribute))
    spec = specs.get(path[0][0])
    above = spec.parent if spec is not None else None
    while above is not None:
        # A name alone says no index of what is above it
        path.insert(0, (above, None))
        above = specs[above].parent
    for name, index in path[:-1]:
        if specs[name].multi and index is None and not per_instance(node, name):
            return False
    return True


def having(names: Names, node_name: str, attribute: str) -> list[Named]:
    """The nodes `node_name` names that have the attribute."""
    found = []
    for named in names.find(node_name):
        if attribute and has_attribute(named[0], attribute):
            found.append(named)
    return found


def is_pattern(name: str) -> bool:
    return "*" in name or "?" in name


def _finds(names: Names, word: str) -> bool:
    """Whether a plug or a component is there."""
    try:
        plug_owners(names, word)
    except ValueError:
        return False
    return True


def spread(names: Names, args: tuple[Any, ...]) -> tuple[Any, ...]:
    """The arguments with each pattern replaced by the names of the nodes it
    finds. A pattern of plugs or components gives those of the nodes that
    have them, by their long names, the last node first as Maya takes them.
    One that finds nothing stays, for the command to refuse."""
    found: list[Any] = []
    for arg in args:
        if isinstance(arg, (list, tuple)):
            found.append(list(spread(names, tuple(arg))))
            continue
        name, dot, rest = arg.partition(".") if isinstance(arg, str) else ("", "", "")
        if not is_pattern(name) or not parses(name):
            found.append(arg)
            continue
        picked = []
        for node, path in names.find(name):
            if not dot:
                picked.append(names.name(node, path))
            elif "[" in rest:
                word = f"{names.name(node, path)}.{rest}"
                if _finds(names, word):
                    picked.append(word)
            else:
                plug = unaliased(node, rest)
                if _has_plug(node, plug):
                    full = long_name(node, plug)
                    picked.append(f"{names.name(node, path)}.{full}")
        if dot:
            picked.reverse()
        found += picked or [arg]
    return tuple(found)


def first_of(names: Names, args: tuple[Any, ...]) -> tuple[Any, ...]:
    """The arguments with each pattern replaced by the first of what it
    stands for, for the commands that take one plug."""
    found = []
    for arg in args:
        found += spread(names, (arg,))[:1]
    return tuple(found)


def owner(names: Names, node_name: str, attribute: str) -> Named:
    """The node a plug names. Of the nodes that share the name, Maya takes
    the one that has the attribute, and the shape of a transform for an
    attribute the transform does not have."""
    try:
        return _holder(names.one(node_name), attribute)
    except ValueError:
        found = having(names, node_name, attribute)
        if len(found) == 1:
            return found[0]
        if attribute and not names.find(node_name):
            text = f"{node_name}.{attribute}"
            raise ValueError(f"No object matches name: {text}") from None
        raise


def _holder(named: Named, attribute: str) -> Named:
    """The one shape of a transform that has the attribute when the
    transform does not."""
    node, path = named
    if not (attribute and node.is_transform):
        return named
    if has_attribute(node, unaliased(node, attribute)):
        return named
    shapes = [c for c in node.children if c._is_shape and has_attribute(c, attribute)]
    if len(shapes) > 1:
        shapes = [c for c in shapes if not _intermediate(c)]
    if len(shapes) != 1:
        return named
    return shapes[0], f"{path}|{shapes[0].name}"


def long_name(node: Node, attribute: str) -> str:
    """`attribute` of the node by long names."""
    added = node._added_long_names
    return long_attribute_name(node.type, attribute, added, node.scene.version)


def plug_name(node: Node, attribute: str) -> str:
    """A plug as `ls` and the selection give it, by long names, the multis
    that lead to it then its own, a multi with an element per instance
    without its index."""
    specs = node._specs()
    path = parse_path(node._short_name(attribute))
    found = []
    steps = zip(long_name(node, attribute).split("."), path)
    for place, (step, (name, index)) in enumerate(steps):
        if place < len(path) - 1 and not specs[name].multi:
            continue
        found.append(
            step.partition("[")[0]
            if index == (0, 0) and per_instance(node, name)
            else step
        )
    return ".".join(found)


def obj_exists(names: Names, args: tuple[Any, ...]) -> bool:
    given = [arg for arg in args if arg is not None]
    if not given:
        raise RuntimeError("Too few arguments given.")
    if isinstance(given[0], (list, tuple)):
        raise TypeError(
            f"Invalid argument 1, '{given[0]}'. Expected arguments of type string"
        )
    no_more(given, 1)
    name = str(given[0])
    if "." not in name:
        return bool(names.find(name))
    try:
        return bool(plug_owners(names, name)[0])
    except (ValueError, TypeError):
        return False


def bracket_sides(bracket: str) -> tuple[str, str] | None:
    """What is on each side of `0:3`, empty for a side left out, the same
    twice for one index, None for what is no index."""
    if not bracket.strip() or _INDICES.fullmatch(bracket) is None:
        return None
    first, colon, last = bracket.partition(":")
    return first.strip(), last.strip() if colon else first.strip()


def part_name(node: Node, rest: str) -> tuple[str, list[str]]:
    """The kind of component what follows a shape's name tells, by its short
    name, with what is between each pair of brackets, none for no component."""
    match = _PART.fullmatch(rest)
    if match is None:
        return "", []
    kind = node._short_name(match.group(1))
    return kind, re.findall(r"\[([^\]]*)\]", match.group(2))


def _is_part(node: Node, rest: str) -> bool:
    """Whether what follows a node's name is a component of the node."""
    if node.is_transform:
        return node._short_name(rest) in _HANDLES
    kind, brackets = part_name(node, rest)
    if kind not in _PARTS.get(node.type, ()):
        return False
    if kind == "sf" and len(brackets) < 2:
        return False
    if node.type == "nurbsCurve" and len(brackets) > 1:
        return False
    for bracket in brackets:
        sides = bracket_sides(bracket)
        if sides is None and re.fullmatch(r"(u|v|uv)n?", kind):
            raise NotImplementedError(f"{node.name}.{rest}, a place on a surface")
        if sides is None:
            raise TypeError(f"Object {node.name}.{rest} is invalid")
        if all(side.isdigit() for side in sides) and int(sides[0]) > int(sides[1]):
            return False
    return True


def _unread(names: Names, name: str, rest: str) -> bool:
    """Whether Maya may find a plug these commands do not, every element of
    a multi or a plug of a vertex."""
    if re.match(r"(vtx|cv)\[[^\]]*\]\.", rest):
        return bool(names.find(name))
    if "[*]" not in rest:
        return False
    root = root_name(rest)
    for node, _ in names.find(name):
        spec = node._specs().get(node._short_name(root))
        if spec is not None and spec.multi:
            return True
    return False


def check_there(names: Names, word: str) -> None:
    """Raise Maya's error for a word that names nothing."""
    if not obj_exists(names, (word,)):
        raise ValueError(f"No object matches name: {word}")


def _has_plug(node: Node, attribute: str) -> bool:
    return has_attribute(node, attribute) and indexed(node, attribute)


def plug_owners(names: Names, word: str) -> tuple[list[Named], bool]:
    """The nodes the plug or the components `word` names are of, and whether
    it names components. The name of a transform stands for its shapes."""
    name, _, rest = word.partition(".")
    if re.search(r"[\[\]]", re.sub(r"\[[^\[\]]*\]", "", rest)):
        raise TypeError(f"Object {word} is invalid")
    parts: list[Named] = []
    plugs: list[Named] = []
    for node, path in names.find(name):
        found = [(node, path)]
        if node.is_transform and not (
            rest and has_attribute(node, unaliased(node, rest))
        ):
            found += [n for n in _children(node, path) if n[0]._is_shape]
        for one, place in found:
            if _is_part(one, rest):
                # A transform does not stand for its intermediate shapes
                if one is node or not _intermediate(one):
                    parts.append((one, place))
            elif not rest or _has_plug(one, unaliased(one, rest)):
                plugs.append((one, place))
                break
    if not parts and not plugs:
        if _unread(names, name, rest):
            raise NotImplementedError(f"the plug {word}")
        raise ValueError(f"No object matches name: {word}")
    return parts or plugs, bool(parts)


def _typed(names: Names, args: tuple[Any, ...]) -> Node:
    """The one node `nodeType` and `objectType` name, itself or by a plug or
    a component."""
    (name,) = strings(args)
    try:
        if "." not in name:
            return names.one(name)[0]
        found, _ = plug_owners(names, name)
    except TypeError:
        raise RuntimeError(f"No object matches name: {name}") from None
    except ValueError as error:
        # Maya raises RuntimeError here, where most commands raise ValueError
        raise RuntimeError(str(error)) from None
    if len(found) > 1:
        raise RuntimeError(f"More than one object matches name: {name}")
    return found[0][0]


def node_type(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("nodeType", flags, ("inherited",))
    if len(strings(args)) != 1:
        # Maya answers nothing for several nodes or none
        return None
    try:
        node = _typed(names, args)
    except RuntimeError:
        if maya_year(names.scene.version) < 2023:
            raise
        raise RuntimeError(
            f"nodeType: No object or UFE path string matches name '{args[0]}'."
        ) from None
    if flags.get("inherited"):
        return list(reversed(type_chain(node.type, node.scene.version)))
    return node.type


def lockable(names: Names, args: tuple[Any, ...]) -> list[Node]:
    """The nodes `lockNode` is given, a plug standing for its node."""
    words = strings(args)
    if not words:
        raise RuntimeError(
            "You must either select the affected nodes or specify them on the"
            " command line."
        )
    found = []
    for word in words:
        name, dot, _ = word.partition(".")
        if dot and "[" in word and plug_owners(names, word)[1]:
            raise RuntimeError("You cannot lock components.")
        found += [node for node, _ in names.pick(name)]
    return found


def lock_node(
    names: Names,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    name_locked: Sequence[Node],
) -> list[bool]:
    """Whether nodes are locked, or with `lockName` whether their names are."""
    check_flags("lockNode", flags, ("lock", "lockName", "lockUnpublished"))
    found = []
    for node in lockable(names, args):
        if flags.get("lockUnpublished"):
            # A lock of containers, which no command here sets
            found.append(False)
        elif flags.get("lockName"):
            found.append(any(node is locked for locked in name_locked))
        else:
            found.append(node.locked)
    return found


_RELATIVES_FLAGS = (
    "children",
    "parent",
    "allParents",
    "shapes",
    "allDescendents",
    "fullPath",
    "path",
    "type",
    "noIntermediate",
)


def is_member(plug: Plug) -> bool:
    """Whether a plug connected to the DAG members of a set makes its node a
    member, an object group of the node."""
    first = root_name(plug.attribute)
    node = plug.node
    return node._short_name(first) == "iog"


def is_startup(node: Node) -> bool:
    """Whether the node is one of those Maya makes with every scene, which
    `rename` and `delete` leave."""
    return node.is_default or DEFAULT_NODES.get(node.name) == node.type


def makes_member(source: Plug, destination: Plug) -> bool:
    """Whether a connection makes its source's node a member of the set it
    goes to, from an object group into `dagSetMembers`, or into
    `dnSetMembers`."""
    first = destination.attribute.partition(".")[0].partition("[")[0]
    return first == "dnsm" or (first == "dsm" and is_member(source))


def list_relatives(
    names: Names,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    members: Callable[[Node], tuple[list[Named], list[Named]]],
) -> list[str] | None:
    """`members` gives the DAG nodes that are members of a set, then the
    shapes that are by some of their components."""
    check_flags("listRelatives", flags, _RELATIVES_FLAGS)
    above = flags.get("parent") or flags.get("allParents")
    # The nodes asked, `True` for one its components stand for, which counts
    # as their parent
    asked: list[tuple[Node, str, bool]] = []
    with_set = False
    for name in strings(args):
        if "." in name:
            owners, parts = plug_owners(names, name)
            if parts:
                asked += [(node, path, True) for node, path in owners]
            continue
        for node, path in names.pick(name):
            if node.is_dag or node.type == "animLayer" or not is_a(node, "objectSet"):
                asked.append((node, path, False))
                continue
            # Maya takes a set for its members
            with_set = True
            whole, partly = members(node)
            asked += [(member, place, False) for member, place in whole]
            if above:
                asked += [(member, place, True) for member, place in partly]
    if with_set:
        asked = list(dict.fromkeys(asked))
    found: list[Named] = []
    seen: set[int] = set()
    for node, path, partial in asked:
        if partial and above:
            found.append((node, path))
        elif flags.get("allParents"):
            for node_path in node.paths if node.is_dag else []:
                found += names.find(parent_path(node_path))
        elif flags.get("parent"):
            found += names.find(parent_path(path))
        elif flags.get("allDescendents"):
            found += _descendants(node, path, seen)
        else:
            found += _children(node, path)
    if flags.get("shapes"):
        found = [(n, p) for n, p in found if n._is_shape]
    if "type" in flags:
        types = strings((flags["type"],))
        found = [(n, p) for n, p in found if any(is_a(n, t) for t in types)]
    if flags.get("noIntermediate"):
        found = [(n, p) for n, p in found if not _intermediate(n)]
    listed = []
    for node, path in found:
        if flags.get("fullPath"):
            listed.append(path)
        elif flags.get("path"):
            listed.append(names.name(node, path))
        else:
            # The name alone, even when other nodes share it
            listed.append(last_name(path))
    return listed or None
