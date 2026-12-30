"""Renaming a node and every stored reference to it."""

from __future__ import annotations

import re
from functools import partial
from typing import TYPE_CHECKING, Collection, List, Sequence, Union

from ..attribute_paths import leaf_name
from ..binary.scene_chunks import ReferenceEdits
from ..dag_paths import SEPARATOR, ends_with, last_name
from ..data.node_types import DEFAULT_NODES
from ..mel import string_setattr_arguments, string_setattr_value

if TYPE_CHECKING:
    from typing import Callable

    from ..storage.base import ConnectionRecord, RelationshipRecord
    from .name_index import NameIndex
    from .node import Node
    from .scene import Scene

    Rewrite = Callable[[str], str]

NAME = re.compile(r"(?:[A-Za-z_][A-Za-z0-9_]*:)*[A-Za-z_][A-Za-z0-9_]*")
_SEGMENT = r"(?:[A-Za-z_]\w*:)*[A-Za-z_]\w*"
# A whole string naming a node or a plug: `box`, `|grp|box`, `ns:box.tx[0]`
_REFERENCE = re.compile(rf":?\|?{_SEGMENT}(?:{SEPARATOR}{_SEGMENT})*(?:\.[\w\[\].:]+)?")
# A node named before `.attribute` in MEL text (`getAttr box.ty`, `"box.rz"`);
# the look-behind skips variables (`$v.x`) and compiled references (`.O[0]`)
_MEL_PLUG_NODE = re.compile(
    rf"(?<![\w:|$.])(\|?{_SEGMENT}(?:{SEPARATOR}{_SEGMENT})*)(?=\.[A-Za-z_])"
)
# Attributes holding MEL: expression text, script node before and after scripts
_MEL_ATTRIBUTES = {"expression": ("ixp",), "script": ("b", "a")}
_DIGITS = "0123456789"

StringValue = Union[str, List[str], ReferenceEdits]


def check_name(name: object) -> None:
    """Refuse a name Maya would not give a node."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError(f"invalid node name: {name!r}")


def _shape_name(old: str, new: str, shape: str) -> str | None:
    """The name a shape takes when its transform is renamed, None when it
    keeps its own. A shape the old name starts takes the new name, a shape
    the old name without its trailing digits starts takes the new name's
    digits after it. The shape's own trailing digits go
    (`ballShape1` under `ball1` renamed `x2` becomes `xShape2`)."""
    if shape.startswith(old):
        return new + shape[len(old) :].rstrip(_DIGITS)
    base = old.rstrip(_DIGITS)
    if base == old or not shape.startswith(base):
        return None
    new_base = new.rstrip(_DIGITS)
    return new_base + shape[len(base) :].rstrip(_DIGITS) + new[len(new_base) :]


def taken_elsewhere(names: NameIndex, name: str) -> bool:
    """Whether a node outside the DAG, one of Maya's default nodes or a
    namespace has a name, which no DAG node can then take."""
    if name not in names:
        return names.used(name)
    if names.is_space(name):
        return True
    return any(not other.is_dag for other in names.get(name, ()))


def shape_names(
    old: str,
    new: str,
    children: Sequence[str],
    shapes: Collection[str],
    names: NameIndex,
) -> dict[str, str]:
    """The names the shapes under a transform take when it is renamed or
    copied from `old` to `new`, by the names they have. `children` are
    the names under the transform in order, `shapes` those of its shapes.
    Maya renames them in turn, a name a child has then takes the next
    number (`ctlShape5` and `ctlShape9` under `ctl` renamed `arm` become
    `armShape` and `armShape1`), and so does one a node outside the DAG
    has. `names` are those of the scene."""
    taken = set(children)
    found = {}
    for name in children:
        if name not in shapes:
            continue
        wanted = _shape_name(old, new, name)
        if wanted is None or wanted == name:
            continue
        taken.discard(name)
        if wanted in taken or taken_elsewhere(names, wanted):
            wanted = names.numbered(wanted, besides=taken)
        taken.add(wanted)
        found[name] = wanted
    return found


def rename_node(
    scene: Scene,
    node: Node,
    new_name: str,
    *,
    shapes: bool = True,
    in_strings: bool = False,
) -> None:
    """Rename `node` and rewrite every stored reference to it (see `Node.rename`)."""
    if node.is_default:
        raise ValueError(f"{node.name} is a default node, the file does not create it")
    old_name = node.name
    if node.type == "reference":
        check_name(new_name)
        moved = new_name.rpartition(":")[0] != old_name.rpartition(":")[0]
        for reference in scene.references:
            named = reference.node.lstrip(":") == old_name
            if moved and named and reference.prefixed:
                raise NotImplementedError(f"{old_name} in another namespace")
        if new_name != old_name:
            _check_free(scene._names(), node, new_name)
            scene._rename_reference(node, new_name)
        return
    plan = [(node, new_name)]
    if shapes and node.is_transform and new_name != old_name:
        # Like `maya.cmds.rename`, the shape children named after the
        # transform, instanced ones included
        children = scene._child_nodes(node)
        of_shapes = {c.name for c in children if c.is_dag and not c.is_transform}
        listed = [c.name for c in children]
        named = shape_names(old_name, new_name, listed, of_shapes, scene._names())
        for child in children:
            if child.name in named and child.name in of_shapes:
                plan.append((child, named[child.name]))
    for target, name in plan:
        check_name(name)
        if name != target.name:
            _check_free(scene._names(), target, name)
    scene._before_edit()
    for target, name in plan:
        if name != target.name:
            _rename_one(scene, target, name, in_strings)


def _under_loaded(node: Node | None) -> bool:
    """Whether a node, or one above it, belongs to a loaded reference or
    stands for one that is not loaded."""
    while node is not None:
        if node.is_referenced or node.type == "fosterParent":
            return True
        node = node.parent
    return False


def move_node(scene: Scene, node: Node, parent: Node | None) -> None:
    """Put the DAG node under another parent, or under the world, and rewrite
    every stored path to it and to what is under it."""
    scene._before_edit()
    _rename_one(scene, node, node.name, False, moved=True, under=parent)


def _rename_one(
    scene: Scene,
    node: Node,
    new_name: str,
    in_strings: bool,
    moved: bool = False,
    under: Node | None = None,
) -> None:
    old_name = node.name
    names = scene._names()
    # Every path of the node (instancing gives several) and what it becomes
    old_paths = node.paths
    new_paths = [p[: len(p) - len(old_name)] + new_name for p in old_paths]
    if moved:
        new_paths = [f"{'' if under is None else under.path}|{new_name}"]

    def renamed_path(path: str) -> str:
        for old, new in zip(old_paths, new_paths):
            if path == old or _is_below(path, old):
                return new + path[len(old) :]
        return path

    # The node and its descendants change path; nodes sharing the old or new
    # name may change between short and full names
    prefixes = []
    for old in old_paths:
        prefixes += [old + "|", old + "->|"]
    below = tuple(prefixes)
    stale = scene._subtree(node)
    affected = {id(n): n for n in stale}
    for name in (old_name, new_name):
        affected.update((id(n), n) for n in names.get(name, ()))
    affected_names = {n.name for n in affected.values()}

    def count_after(name: str) -> int:
        return len(names.get(name, ())) + (name == new_name) - (name == old_name)

    def full_name(target: Node, path: str | None) -> str:
        if not target.is_dag:
            return new_name if target is node else target.name
        return renamed_path(target.path if path is None else path)

    def shortest_name(target: Node, path: str | None) -> str:
        # A short name cannot tell the instances of an instanced node apart
        name = new_name if target is node else target.name
        unique = count_after(name) == 1 and len(target.paths) == 1
        return name if unique else full_name(target, path)

    def rewriters(render: Callable[[Node, str | None], str]) -> tuple[Rewrite, Rewrite]:
        def rewrite_node(text: str) -> str:
            prefix = ":" if text.startswith(":") else ""
            body = text[len(prefix) :]
            if last_name(body) in affected_names:
                target = scene._find(body)
                if target is not None and id(target) in affected:
                    # The path the text names: an instanced node has several
                    named = next((p for p in target.paths if ends_with(p, body)), None)
                    return prefix + render(target, named if "|" in body else None)
            if body.startswith(below):
                # A node outside this file (referenced) below the renamed one
                return prefix + renamed_path(body)
            return text

        def rewrite_plug(text: str) -> str:
            node_part, dot, attribute = text.partition(".")
            return rewrite_node(node_part) + dot + attribute if text else text

        return rewrite_node, rewrite_plug

    # Parents, connections and relationships name nodes by their shortest
    # unique name; reference edits by full DAG path (seen in Maya's own saves)
    rewrite_node, rewrite_plug = rewriters(shortest_name)
    edit_node, edit_plug = rewriters(full_name)

    def rewrite_keeping_form(text: str) -> str:
        # Strings written by people: keep a path a path, a short name short
        return (edit_plug if text.lstrip(":").startswith("|") else rewrite_plug)(text)

    # Any string naming an affected node contains the old or the new name
    # (a path to a descendant contains the old one): skip the others undecoded
    needles = (old_name,) if moved else (old_name, new_name)

    # Compute every new value against the current names, then write them all
    writes: list[Callable[[], object]] = []
    # The nodes whose stored parent can name an affected node, their
    # children, and those whose parent is outside the file
    parented: dict[int, Node] = {}
    for target in affected.values():
        for child in scene._child_nodes(target):
            parented[id(child)] = child
    for child in scene._dangling_children():
        parented[id(child)] = child
    for other in parented.values():
        parent_name = other.parent_name
        if parent_name is not None and any(n in parent_name for n in needles):
            new_parent = rewrite_node(parent_name)
            if new_parent != parent_name:
                writes.append(partial(other._record.set_parent_name, new_parent))
    storage = scene._storage
    links = scene._links_naming(needles)
    for connection in links:
        writes += _rewrite_connection(connection, rewrite_plug)
    for relationship in storage.relationships():
        if any(relationship.mentions(n) for n in needles):
            writes += _rewrite_relationship(relationship, rewrite_node, rewrite_plug)
    for instance in storage.instances():
        # The instanced node by full path, its extra parent like a CREA parent
        child, parent = instance.child, instance.parent
        if any(instance.mentions(n) for n in needles):
            new_child, new_parent = edit_node(child), rewrite_node(parent)
            if (new_child, new_parent) != (child, parent):
                writes.append(partial(instance.set_names, new_child, new_parent))
    held = []
    if not moved or not (_under_loaded(under) or _under_loaded(node.parent)):
        # The path of what a referenced node holds changes when that reference
        # is unloaded, and Maya finds the node by its name
        held = scene._edits_mentioning(needles)
    for attribute, edits in held:
        changed = _rewrite_edits(edits, edit_node, edit_plug)
        if in_strings:
            changed |= _rewrite_edit_strings(edits, rewrite_keeping_form)
        if changed:
            writes.append(partial(attribute._store, edits))
    if in_strings:
        for other in scene._nodes:
            mel = _MEL_ATTRIBUTES.get(other.type, ())
            for record in other._record.string_attributes():
                if not any(record.mentions(n) for n in needles):
                    continue
                value = record.get_value()
                new_value: StringValue
                if isinstance(value, str) and leaf_name(record.name) in mel:
                    new_value = _MEL_PLUG_NODE.sub(
                        lambda m: rewrite_keeping_form(m.group(1)), value
                    )
                elif isinstance(value, str):
                    new_value = _rewrite_reference(value, rewrite_keeping_form)
                elif isinstance(value, list):
                    new_value = [
                        _rewrite_reference(v, rewrite_keeping_form) for v in value
                    ]
                else:
                    continue
                if new_value != value:
                    writes.append(partial(record.set_value, new_value))
    if moved:
        stored = None if under is None else scene._stored_name(under, under.path)
        writes.append(partial(node._record.set_parent_name, stored))
    else:
        writes.append(partial(node._record.set_name, new_name))
    for link in links:
        scene._unindex_link(link)
    for write in writes:
        write()
    for link in links:
        scene._index_link(link)
    scene._renamed(node, old_name, stale)


def spell_out(scene: Scene, names: Collection[str]) -> None:
    """Name the DAG nodes of these names by their full path wherever the
    file names them by less."""

    def rewrite_node(text: str) -> str:
        body = text.lstrip(":")
        if last_name(body) not in names:
            return text
        target = scene._find(body)
        if target is None or not target.is_dag:
            return text
        path = target.path
        if "|" in body:
            path = next(p for p in target.paths if ends_with(p, body))
        return text[: len(text) - len(body)] + path

    def rewrite_plug(text: str) -> str:
        node_part, dot, attribute = text.partition(".")
        return rewrite_node(node_part) + dot + attribute if text else text

    writes: list[Callable[[], object]] = []
    for node in scene._nodes:
        parent_name = node.parent_name
        if parent_name is not None and last_name(parent_name) in names:
            writes.append(
                partial(node._record.set_parent_name, rewrite_node(parent_name))
            )
    links = scene._links_naming(names)
    for connection in links:
        writes += _rewrite_connection(connection, rewrite_plug)
    for relationship in scene._storage.relationships():
        writes += _rewrite_relationship(relationship, rewrite_node, rewrite_plug)
    for instance in scene._storage.instances():
        writes.append(
            partial(
                instance.set_names,
                rewrite_node(instance.child),
                rewrite_node(instance.parent),
            )
        )
    for link in links:
        scene._unindex_link(link)
    for write in writes:
        write()
    for link in links:
        scene._index_link(link)


def _is_below(path: str, ancestor: str) -> bool:
    return path.startswith((ancestor + "|", ancestor + "->|"))


def _rewrite_reference(text: str, rewrite: Rewrite) -> str:
    return rewrite(text) if _REFERENCE.fullmatch(text) else text


def _check_free(names: dict[str, list[Node]], node: Node, new_name: str) -> None:
    # Every scene has Maya's default nodes, the file names them or not
    if new_name in DEFAULT_NODES and new_name not in names:
        raise ValueError(f"a node named {new_name!r} already exists")
    parent_path = node.path.rsplit("|", 1)[0]
    for other in names.get(new_name, ()):
        if other is node:
            continue
        if not (node.is_dag and other.is_dag):
            raise ValueError(f"a node named {new_name!r} already exists")
        if other.path.rsplit("|", 1)[0] == parent_path:
            raise ValueError(f"{new_name!r} already names a sibling of {node.path}")


def _rewrite_connection(
    connection: ConnectionRecord, rewrite_plug: Rewrite
) -> list[Callable[[], None]]:
    source, destination = connection.source, connection.destination
    new_source, new_destination = rewrite_plug(source), rewrite_plug(destination)
    if (new_source, new_destination) == (source, destination):
        return []
    return [partial(connection.set_plugs, new_source, new_destination)]


def _rewrite_relationship(
    relationship: RelationshipRecord, rewrite_node: Rewrite, rewrite_plug: Rewrite
) -> list[Callable[[], None]]:
    owner, plugs = relationship.node, relationship.plugs
    new_owner, new_plugs = rewrite_node(owner), [rewrite_plug(p) for p in plugs]
    if (new_owner, new_plugs) == (owner, plugs):
        return []
    return [partial(relationship.set_names, new_owner, new_plugs)]


def _rewrite_edits(
    edits: ReferenceEdits, rewrite_node: Rewrite, rewrite_plug: Rewrite
) -> bool:
    def change(role: str, text: str) -> str:
        if role in "no":
            return rewrite_node(text)
        return rewrite_plug(text) if role in "phd" else text

    changed = False
    for section in edits.sections:
        for index, (group_node, group) in enumerate(section):
            renamed = rewrite_node(group_node)
            rewritten = [edit.mapped(change) for edit in group]
            if renamed != group_node or rewritten != group:
                section[index] = (renamed, rewritten)
                changed = True
    return changed


def edited_nodes(edits: ReferenceEdits) -> list[str]:
    """The nodes reference edits name, as they name them."""
    found = []

    def note_node(text: str) -> str:
        found.append(text)
        return text

    def note_plug(text: str) -> str:
        found.append(text.partition(".")[0])
        return text

    _rewrite_edits(edits, note_node, note_plug)
    return found


def _rewrite_edit_strings(edits: ReferenceEdits, rewrite: Rewrite) -> bool:
    # String values set on referenced nodes (kind 2, ` -type "string" "..."`)
    changed = False
    for _, edit in edits.all_edits():
        value = string_setattr_value(edit.strings[2]) if edit.kind == 2 else None
        if value is not None:
            new = _rewrite_reference(value, rewrite)
            if new != value:
                edit.strings[2] = string_setattr_arguments(new)
                changed = True
    return changed
