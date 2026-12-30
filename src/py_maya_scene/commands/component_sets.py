"""The members of sets, components included. A shape has an object group for
each set and kind of component in it, with a `groupId` node of its own.
Measured in Maya 2022 and 2025."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, NamedTuple

from .component_names import ranges
from .components import component_of, components, counts_of, holder_name
from .connections import instanced
from .edits import _unwire, connect_attr
from .flags import (
    check_flags,
    single,
    strings,
)
from .geometry import has_history
from .node_edits import (
    create_node,
)
from .node_removal import delete, drop_groups
from .nodes import (
    has_attribute,
    is_a,
    makes_member,
    plug_owners,
    spread,
)

if TYPE_CHECKING:
    from ..models.node import Node
    from .components import Counts
    from .connections import Plug, Wiring

_RANGE = re.compile(r"(\w+)\[(\d+|\*)(?::(\d+))?\]")
# The elements of the object groups of a shape's first instance
_GROUP = re.compile(r"iog(?:\[0\])?\.og\[(\d+)(?::(\d+))?\]")
# Kinds of component a name can have that sets take in no measured way
_OTHERS = ("vtxFace", "pt", "cp", "sf", "u", "v", "uv", "ep")
_KINDS = {"mesh": ("f", "vtx", "e", "map"), "nurbsCurve": ("cv",)}


class Group(NamedTuple):
    """An object group of a shape, whose components are members of a set."""

    # Its attribute, as `iog[0].og[2]`, and its number
    element: str
    index: int
    # The place of its connection to the set
    position: int
    holder: Node
    kind: str
    picked: set[int]


class Components(NamedTuple):
    """Components of a shape, their numbers by kind."""

    shape: Node
    picked: dict[str, set[int]]


def _count(wiring: Wiring, shape: Node, kind: str) -> int:
    """How many components of a kind a shape has."""
    counts = counts_of(wiring, shape, kind)
    if len(counts) != 1:
        raise NotImplementedError(f"the {kind} components of {shape.name} in a set")
    return counts[0]


def _listed(shape: Node, element: str) -> list[str]:
    """The components of an object group, as the file lists them."""
    components = None
    for record in shape.attr(f"{element}.gcl")._exact_records():
        components = record.components()
    if components is None:
        raise NotImplementedError(f"{shape.name}.{element} holds no component list")
    return components


def _numbers(wiring: Wiring, shape: Node, texts: list[str]) -> tuple[str, set[int]]:
    """The kind and the numbers of a list of components."""
    kinds = set()
    picked: set[int] = set()
    for text in texts:
        match = _RANGE.fullmatch(text)
        if match is None:
            raise NotImplementedError(f"the components {text} of {shape.name} in a set")
        kind, first, last = match.groups()
        kinds.add(kind)
        if first == "*":
            picked.update(range(_count(wiring, shape, kind)))
        else:
            picked.update(range(int(first), int(last or first) + 1))
    if len(kinds) != 1:
        raise NotImplementedError(f"components of several kinds of {shape.name}")
    return kinds.pop(), picked


def groups_of(wiring: Wiring, shape: Node, instance: str = "iog[0]") -> list[Group]:
    """The object groups of a shape that are in sets, the first connected
    first."""
    found = []
    for position, source, destination in wiring.entries(shape):
        if source.node is not shape or not makes_member(source, destination):
            continue
        element = instanced(source)
        if not element.startswith(f"{instance}.og["):
            continue
        kind, picked = _numbers(wiring, shape, _listed(shape, element))
        index = int(element.rpartition("[")[2][:-1])
        found.append(Group(element, index, position, destination.node, kind, picked))
    return found


def _is_rest(source: Plug, destination: Plug) -> bool:
    """Whether a connection gives the faces that are in no shading group to
    a set. Maya makes it when a shading group that has a whole shape loses
    some of its faces."""
    return source.attribute.partition(".")[2].startswith("cog[") and (
        destination.attribute.startswith("dsm[")
    )


def _rest_link(wiring: Wiring, shape: Node) -> tuple[int, Node] | None:
    """The place of the connection `_is_rest` tells, and its set."""
    for position, source, destination in wiring.entries(shape):
        if source.node is shape and _is_rest(source, destination):
            return position, destination.node
    return None


def _rest(wiring: Wiring, shape: Node, groups: list[Group]) -> set[int]:
    """The faces that are in no shading group, none when all are out."""
    taken: set[int] = set()
    for group in groups:
        if group.kind == "f" and is_a(group.holder, "shadingEngine"):
            taken |= group.picked
    return set(range(_count(wiring, shape, "f"))) - taken if taken else set()


def sets(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | int | None:
    check_flags("sets", flags, ("query", "size", "nodesOnly"))
    name = single("sets", args)
    if "*" in name or "?" in name:
        raise NotImplementedError(f"sets query of the pattern {name}")
    node, _ = wiring.names.picked(name)[0]
    if flags.get("size"):
        return len(members_of(wiring, node, True))
    return members_of(wiring, node, bool(flags.get("nodesOnly"))) or None


def members_for(wiring: Wiring, words: list[str]) -> list[str]:
    """The nodes and components named, as `xform`, `move`, `rotate` and
    `scale` take them, each once and where it is named last. A set stands
    for its members, those of the sets in it too."""
    names = wiring.names
    found: list[str] = []
    for word in words:
        if "." in word:
            for each in strings(spread(names, (word,))):
                plug_owners(names, each)
                found.append(each)
            continue
        for node, path in names.pick(word):
            if is_a(node, "objectSet") and node.type != "animLayer":
                found += members_for(wiring, members_of(wiring, node))
            else:
                found.append(names.name(node, path))
    return list(dict.fromkeys(reversed(found)))[::-1]


def members_of(wiring: Wiring, holder: Node, nodes_only: bool = False) -> list[str]:
    """The members of a set as Maya names them, components on their
    transform, or with `nodes_only` their shape once."""
    names = wiring.names
    members: list[str] = []
    # The shapes and the kinds of component already listed, by path
    listed: set[tuple[str, str]] = set()
    for _, source, destination in wiring.entries(holder):
        if destination.node is not holder:
            continue
        member = source.node
        rest = _is_rest(source, destination)
        if not rest and not makes_member(source, destination):
            continue
        if member.type == "reference":
            # A node of a reference, which Maya has once it is loaded
            continue
        element = instanced(source)
        groups, _, group = element.partition(".")
        path = member.path
        if member.is_dag:
            # The element of `instObjGroups` tells the instance
            index = groups.rpartition("[")[2].rstrip("]")
            path = member.paths[int(index)] if index.isdigit() else source.path
        if not group:
            members.append(names.name(member, path))
            continue
        if rest:
            element = groups = "iog[0]"
        texts = _texts(wiring, member, holder, element, groups, path, listed)
        if nodes_only:
            if texts and (path, "") not in listed:
                listed.add((path, ""))
                members.append(names.name(member, path))
            continue
        if texts:
            owner = holder_name(names, member, path)
            members += [f"{owner}.{text}" for text in texts]
    return members


def _texts(
    wiring: Wiring,
    shape: Node,
    holder: Node,
    element: str,
    instance: str,
    path: str,
    listed: set[tuple[str, str]],
) -> list[str]:
    """The components an object group adds to the members `listed`, those of
    the other groups of the shape in the set with them. The instance alone
    stands for the faces of no shading group."""
    kind = "f"
    if element != instance:
        texts = _listed(shape, element)
        if not all(_RANGE.fullmatch(text) for text in texts):
            # Points of a surface or of a lattice
            return texts
        kind, _ = _numbers(wiring, shape, texts)
    if (path, kind) in listed:
        return []
    listed.add((path, kind))
    return ranges(kind, list(held_by(wiring, shape, kind, holder, instance)))


def picked_components(
    wiring: Wiring, text: str, known: Counts | None = None
) -> tuple[Node, str, set[int]]:
    """The shape a component name is of, the kind and the numbers of the
    components."""
    name, _, attribute = text.partition(".")
    missing = f"No object matches name: {text}"
    if not wiring.names.find(name):
        raise ValueError(missing)
    node, _ = wiring.names.one(name)
    if "[" not in attribute and has_attribute(node, attribute):
        raise NotImplementedError(f"sets of the plug {text}")
    if not node._is_shape and not any(child._is_shape for child in node.children):
        raise ValueError(missing)
    shape, _, kind, brackets = component_of(wiring.names, text)
    if shape.type not in _KINDS or kind in _OTHERS or has_attribute(shape, kind):
        raise NotImplementedError(f"sets of {text}")
    if kind not in _KINDS[shape.type]:
        raise ValueError(missing)
    if len(shape.paths) > 1:
        raise NotImplementedError(f"sets of components of the instanced {shape.name}")
    if has_history(wiring, shape):
        # Maya puts `groupParts` nodes in the history
        raise NotImplementedError(f"sets of {text}, which history makes")
    if len(brackets) != 1:
        raise ValueError(missing)
    (asked,) = components(wiring, [text], known)
    return shape, kind, set(asked.picked)


def held_by(
    wiring: Wiring, shape: Node, kind: str, holder: Node, instance: str = "iog[0]"
) -> set[int]:
    """The components of a kind that are members of a set."""
    groups = groups_of(wiring, shape, instance)
    found: set[int] = set()
    for group in groups:
        if group.holder is holder and group.kind == kind:
            found |= group.picked
    link = _rest_link(wiring, shape) if kind == "f" else None
    if link is not None and link[1] is holder:
        found |= _rest(wiring, shape, groups)
    return found


def shared_with(
    wiring: Wiring, found: Components, holder: Node, others: list[Node]
) -> list[str]:
    """The components, by name, that other sets have and the set has not."""
    shape = found.shape
    names = []
    for kind, picked in found.picked.items():
        taken: set[int] = set()
        for group in groups_of(wiring, shape):
            if group.kind == kind and any(group.holder is other for other in others):
                taken |= group.picked
        for _, source, destination in wiring.entries(shape):
            if source.node is shape and makes_member(source, destination):
                if ".og[" not in instanced(source) and destination.node in others:
                    taken = picked
        for text in ranges(
            kind, list(picked & taken - held_by(wiring, shape, kind, holder))
        ):
            names.append(f"{holder_name(wiring.names, shape, shape.path)}.{text}")
    return names


def connect(wiring: Wiring, source: str, destination: str, loose: bool) -> None:
    flags = {"nextAvailable": True} if loose else {}
    connect_attr(wiring.names.scene, wiring, (source, destination), flags)


def drop(wiring: Wiring, position: int) -> None:
    """Remove the connection at a place."""
    destination = wiring.links[position][1]
    element = destination.node.attr(instanced(destination))
    _unwire(wiring.names.scene, wiring, position, element, keep=False)


def _store(shape: Node, element: str, kind: str, picked: set[int]) -> None:
    texts = ranges(kind, list(picked))
    shape.attr(f"{element}.gcl")._store_data(texts, "componentList")


def _next_group(wiring: Wiring, shape: Node) -> int:
    """The number a new object group takes, after the highest the shape
    has had."""
    highest = wiring.groups.get((id(shape), "og"), -1)
    for record in shape._record.attributes():
        match = _GROUP.match(record.name)
        if match is not None:
            highest = max(highest, int(match.group(2) or match.group(1)))
    return highest + 1


def _group_id(wiring: Wiring, plug: str) -> Node:
    """A new `groupId` node that gives a plug its number."""
    names = wiring.names
    made = create_node(names.scene, names, lambda: wiring, ("groupId",), {})
    assert made is not None  # not a shared node
    made.attr("ihi")._write(0)
    connect(wiring, f"{made.name}.groupId", plug, False)
    return made


def _join(wiring: Wiring, shape: Node, element: str, made: Node, holder: Node) -> None:
    """Make an object group a member of a set."""
    name = wiring.names.name(holder)
    plug = f"{wiring.names.name(shape)}.{element}"
    connect(wiring, f"{name}.memberWireframeColor", f"{plug}.objectGrpColor", False)
    connect(wiring, f"{made.name}.message", f"{name}.groupNodes", True)
    connect(wiring, plug, f"{name}.dagSetMembers", True)


def _make(
    wiring: Wiring, shape: Node, holder: Node, kind: str, picked: set[int]
) -> None:
    """Put components in a set with an object group of their own."""
    element = f"iog[0].og[{_next_group(wiring, shape)}]"
    _store(shape, element, kind, picked)
    plug = f"{wiring.names.name(shape)}.{element}.objectGroupId"
    _join(wiring, shape, element, _group_id(wiring, plug), holder)


def _leave(wiring: Wiring, shape: Node, group: Group) -> Node:
    """Take an object group out of its set. Returns its `groupId` node."""
    made = None
    for position, source, destination in wiring.entries(shape):
        if destination.node is shape:
            name = instanced(destination)
            if name == f"{group.element}.gid":
                made = source.node
            elif name == f"{group.element}.gco":
                drop(wiring, position)
        elif instanced(source) == group.element:
            drop(wiring, position)
    if made is None:
        raise NotImplementedError(f"{shape.name}.{group.element}, with no groupId")
    for position, _, destination in wiring.entries(made):
        if destination.node is group.holder:
            drop(wiring, position)
    return made


def _dissolve(wiring: Wiring, shape: Node, group: Group) -> None:
    """Remove an object group, with its `groupId` node."""
    made = _leave(wiring, shape, group)
    delete(wiring.names.scene, wiring, (made.name,), {})
    drop_groups(shape, {group.element})


def _lose(wiring: Wiring, shape: Node, group: Group, gone: set[int]) -> None:
    """Take components out of an object group."""
    left = group.picked - gone
    if left:
        _store(shape, group.element, group.kind, left)
    else:
        _dissolve(wiring, shape, group)


def _gain(
    wiring: Wiring, shape: Node, holder: Node, kind: str, picked: set[int]
) -> None:
    """Add components to the first group of their kind the shape has in the
    set, or to a new one."""
    for group in groups_of(wiring, shape):
        if group.holder is holder and group.kind == kind:
            _store(shape, group.element, kind, group.picked | picked)
            return
    _make(wiring, shape, holder, kind, picked)


def _give_rest(wiring: Wiring, shape: Node, holder: Node, index: int) -> None:
    """Give a shading group the faces of a shape that are in none."""
    plug = f"{wiring.names.name(shape)}.ciog.cog[{index}]"
    made = _group_id(wiring, f"{plug}.compObjectGroupId")
    name = wiring.names.name(holder)
    connect(wiring, f"{made.name}.message", f"{name}.groupNodes", True)
    connect(wiring, plug, f"{name}.dagSetMembers", True)


def copy_groups(wiring: Wiring, original: Node, copy: Node) -> None:
    """Put the components of the copy of a shape in the sets those of the
    shape are in, by the object groups the copy has as it."""
    found = []
    for _, source, destination in wiring.entries(original):
        if source.node is original and makes_member(source, destination):
            element = instanced(source)
            if ".og[" in element:
                index = int(element.rpartition("[")[2][:-1])
                found.append((index, element, destination.node))
    for _, element, holder in sorted(found, key=lambda group: group[0]):
        plug = f"{wiring.names.name(copy)}.{element}.objectGroupId"
        _join(wiring, copy, element, _group_id(wiring, plug), holder)
    link = _rest_link(wiring, original)
    if link is not None:
        index = wiring.groups[id(original), "cog"] + 1
        _give_rest(wiring, copy, link[1], index)


def split(wiring: Wiring, shape: Node, holder: Node, position: int) -> None:
    """Give a shading group the faces of a shape it has as a whole, by the
    connection at `position`, with the faces that will be in none."""
    drop(wiring, position)
    faces = set(range(_count(wiring, shape, "f")))
    _make(wiring, shape, holder, "f", faces)
    _give_rest(wiring, shape, holder, wiring.groups.get((id(shape), "cog"), -1) + 1)


def add(wiring: Wiring, holder: Node, found: Components) -> None:
    """Add components to a set, out of no other."""
    for kind, picked in found.picked.items():
        new = picked - held_by(wiring, found.shape, kind, holder)
        if new:
            _gain(wiring, found.shape, holder, kind, new)


def force(wiring: Wiring, holder: Node, shape: Node, faces: set[int]) -> None:
    """Move faces to a shading group from the others. A group whose faces
    all go moves with them, unless some of them were in no shading group."""
    wanted = faces - held_by(wiring, shape, "f", holder)
    others = []
    taken: set[int] = set()
    for group in sorted(groups_of(wiring, shape), key=lambda group: group.index):
        if group.holder is not holder and is_a(group.holder, "shadingEngine"):
            others.append(group)
            taken |= group.picked
    loose = wanted - taken
    moved = []
    for group in others:
        gone = group.picked & wanted
        if not gone:
            continue
        if gone == group.picked and not loose:
            made = _leave(wiring, shape, group)
            _join(wiring, shape, group.element, made, holder)
            continue
        _lose(wiring, shape, group, gone)
        if loose:
            moved.append(gone)
        else:
            _gain(wiring, shape, holder, "f", gone)
    if loose:
        _gain(wiring, shape, holder, "f", loose.union(*moved))


def remove(wiring: Wiring, holder: Node, found: Components) -> None:
    """Take components out of a set, out of the first of its groups that
    has some, as Maya does."""
    for kind, picked in found.picked.items():
        for group in groups_of(wiring, found.shape):
            if group.holder is not holder or group.kind != kind:
                continue
            if group.picked & picked:
                _lose(wiring, found.shape, group, picked)
                break


def leave(wiring: Wiring, shape: Node, holder: Node) -> None:
    """Take the first object group of a shape out of a set, as Maya does.
    The faces of no shading group stay in it."""
    for group in groups_of(wiring, shape):
        if group.holder is holder:
            _dissolve(wiring, shape, group)
            return


def leave_shading(wiring: Wiring, shape: Node) -> None:
    """Take every face of a shape out of its shading groups."""
    for group in groups_of(wiring, shape):
        if is_a(group.holder, "shadingEngine"):
            _dissolve(wiring, shape, group)
    link = _rest_link(wiring, shape)
    if link is None:
        return
    for position, source, destination in wiring.entries(shape):
        if destination.node is shape and instanced(destination).startswith("ciog["):
            made = source.node
            drop(wiring, position)
            for other, _, end in wiring.entries(made):
                if end.node is link[1]:
                    drop(wiring, other)
    drop(wiring, link[0])
