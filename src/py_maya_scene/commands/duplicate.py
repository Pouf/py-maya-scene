"""`duplicate`: copies of nodes with what is under them, their values and
their set memberships, and `instance`, measured in Maya 2022 and 2025."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..dag_paths import parent_path
from ..models.rename import shape_names
from ..resolvers.default_nodes import default_node_names
from ..resolvers.file_attributes import maya_year
from ..storage.base import RecordFlags
from .attributes import resolved
from .component_sets import copy_groups
from .connections import instanced
from .edits import _new_name, _used, connect_attr, given_by, next_name
from .flags import check_flags, strings
from .geometry import history, keep_made
from .names import in_namespace
from .node_edits import _free_name, dag_place, last_in_dag
from .nodes import is_member, makes_member

if TYPE_CHECKING:
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Wiring
    from .primitives import Created

_FLAGS = ("name", "returnRootsOnly", "renameChildren", "parentOnly", "inputConnections")


def _copy_name(scene: Scene, names: Any, name: str) -> str:
    """The name of a copy: the node's name in the current namespace when no
    node has it, else that name with the next number."""
    return scene._names().free(in_namespace(names, name.rpartition(":")[2]))


def _given_name(scene: Scene, names: Any, given: str, first: str, shaped: bool) -> str:
    """The name of a copy asked by name: the name made legal, then with
    the next number when a node has it. Maya names the copy `first` before
    it renames it, and that number counts for `#` and with shapes."""
    name = _new_name(names, given)
    if given.endswith("#"):
        return scene._names().numbered(name, besides=(first,))
    if not _used(scene, name):
        return name
    return scene._names().numbered(name, besides=(first,) if shaped else ())


def _inputs(wiring: Wiring, node: Node) -> list[tuple[Any, Any]]:
    """The connections into a node, set memberships left out."""
    found = []
    for _, source, destination in wiring.entries(node):
        if destination.node is node and not _membership(source, destination):
            found.append((source, destination))
    return found


def _driven(wiring: Wiring, node: Node, waiting: bool = False) -> list[tuple[str, Any]]:
    """The numbers and texts connections give plugs of a node, which its
    copy keeps with no connection, with `waiting` those the placeholders of
    a reference give."""
    found = []
    for source, destination in _inputs(wiring, node):
        if waiting:
            given = source.node.attr(instanced(source))
            if source.node.type != "reference" or given_by(wiring, given) is None:
                continue
        plug = node.attr(instanced(destination))
        spec = plug.spec
        if spec is not None and spec.storable:
            if plug._is_numeric() or spec.kind == "string":
                found.append((plug.name, resolved(wiring, plug)))
    return found


def _join_layer(scene: Scene, wiring: Wiring, original: Node, name: str) -> None:
    """Put the copy of a node in the display layer of the node."""
    for source, destination in _inputs(wiring, original):
        if source.node.type == "displayLayer":
            layer = f"{wiring.names.name(source.node)}.{source.attribute}"
            connect_attr(scene, wiring, (layer, f"{name}.{destination.attribute}"), {})


def _join_joint(scene: Scene, wiring: Wiring, original: Node, copy: Node) -> None:
    """Drive the inverse scale of the copy of a joint by the joint above it,
    when a connection drives the one of the joint copied."""
    if original.type != "joint":
        return
    if wiring.driver(original, "is", "inverseScale") is None:
        return
    above = copy.parent
    while above is not None and above.type != "joint":
        above = above.parent
    if above is not None:
        plugs = (
            f"{wiring.names.name(above)}.scale",
            f"{wiring.names.name(copy)}.inverseScale",
        )
        connect_attr(scene, wiring, plugs, {})


def _copied(shape: Node, made: Created) -> Created:
    """What the copy of a shape with history gets of it. Maya 2022 leaves
    the component tags out and Maya 2025 keeps them."""
    year = maya_year(shape.scene.version)
    if made.tags and year < 2023:
        return made._replace(tags=[])
    if made.tags and year < 2025:
        raise NotImplementedError(f"duplicate of {shape.name} in Maya {year}")
    return made


def _membership(source: Any, destination: Any) -> bool:
    return instanced(source).startswith("iog") or instanced(destination).startswith(
        "iog"
    )


def _below(node: Node) -> list[Node]:
    """A node then what is under it, as `duplicate` copies them."""
    found = [node]
    for child in node.children:
        found += _below(child)
    return found


def duplicate(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[list[str], list[tuple[Node, Node, str]]]:
    """Returns the names Maya answers, and what `Selection.follow` takes,
    each node named with its copy."""
    check_flags("duplicate", flags, _FLAGS)
    names = wiring.names
    # The node to copy for each word, and the node the word names
    roots: list[Node] = []
    asked: list[Node] = []
    internal = []
    defaults = default_node_names(scene.version)
    for word in strings(args):
        node, _ = names.one(word)
        if node.name in defaults:
            internal.append(node.name)
            continue
        asked.append(node)
        if node._is_shape:
            # Maya copies the shape's transform
            node, _ = names.one(parent_path(node.path))
        if len(node.paths) > 1 or "->" in node.path:
            raise NotImplementedError(
                f"duplicate of {word}, an instance or under a shape"
            )
        roots.append(node)
    if internal and not roots:
        raise RuntimeError(f"Cannot duplicate internal node - '{internal[0]}'.")
    single = [root for i, root in enumerate(roots) if root not in roots[:i]]
    if len(single) < len(roots):
        if flags.get("parentOnly") or "#" in str(flags.get("name") or ""):
            raise NotImplementedError("duplicate of a node named twice, with this flag")
    baked = {}
    driven = {}
    forms = {}
    for root in single:
        # Nothing is copied when a node of what was asked cannot be
        for original in [root] if flags.get("parentOnly") else _below(root):
            forms[id(original)] = scene._own_form(original)
            driven[id(original)] = _driven(wiring, original)
            given = history(wiring, original)
            if given is not None:
                # The copy keeps what the history makes, with no history
                baked[id(original)] = _copied(original, given.created)
            if flags.get("inputConnections") and _inputs(wiring, original):
                raise NotImplementedError(f"duplicate of the inputs of {original.name}")
    # A node under another one named is copied with it
    tops = []
    for root in single:
        if not any(root.path.startswith(other.path + "|") for other in single):
            tops.append(root)
        elif flags.get("parentOnly"):
            raise NotImplementedError(
                f"duplicate of {root.name} and of a parent of it, parents only"
            )
    made: list[tuple[Node, Node]] = []
    for position, root in enumerate(tops):
        given = flags.get("name") if position == 0 else None
        name = _copy_name(scene, names, root.name)
        if given:
            shaped = any(child._is_shape for child in root.children)
            name = _given_name(scene, names, str(given), name, shaped)
        copy = scene._create_node(root.type, name, root.parent)
        made.append((root, copy))
        if not flags.get("parentOnly"):
            rename = bool(flags.get("renameChildren"))
            _children(scene, names, root, copy, made, rename, True)
    for original, copy in made:
        scene._copy_records(copy, forms[id(original)])
        if id(original) in baked:
            keep_made(copy, baked[id(original)])
        for plug, value in driven[id(original)]:
            copy.attr(plug)._write(value)
        _join_sets(scene, wiring, original, names.name(copy))
        copy_groups(wiring, original, copy)
        _join_layer(scene, wiring, original, names.name(copy))
        _join_joint(scene, wiring, original, copy)
    copied = {id(original): copy for original, copy in made}
    # One name for each word given, then the copies no word names
    found = [copied[id(root)].name for root in roots]
    # Each node as it was named, a shape with the copy of its transform
    copies = [(named, copied[id(root)], "") for named, root in zip(asked, roots)]
    if flags.get("returnRootsOnly"):
        return found, copies
    for original, copy in made:
        if original not in single and not copy._is_shape:
            found.append(copy.name)
    return found, copies


def _children(
    scene: Scene,
    names: Any,
    original: Node,
    copy: Node,
    made: list[tuple[Node, Node]],
    rename: bool,
    root: bool,
) -> None:
    named: dict[str, str] = {}
    if root:
        # The shapes of the copied node follow its name, as `rename`
        children = [child.name for child in original.children]
        shapes = {child.name for child in original.children if child._is_shape}
        index = scene._names()
        named = shape_names(original.name, copy.name, children, shapes, index)
    for child in original.children:
        if child.name in named:
            name = named[child.name]
        elif rename:
            name = _copy_name(scene, names, child.name)
        else:
            name = in_namespace(names, child.name.rpartition(":")[2])
        made_child = scene._create_node(child.type, name, copy)
        made.append((child, made_child))
        _children(scene, names, child, made_child, made, rename, False)


def instance(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[list[Node], list[tuple[Node, Node, str]]]:
    """New transforms holding the children of the nodes as instances, with
    the values of the nodes but not their locks, connections or sets. Each
    new path of an instanced node joins the sets of the node. Returns the
    transforms made, and what `Selection.follow` takes, a transform named
    with the one made of it, a shape named with its own new path."""
    check_flags("instance", flags, ("name",))
    names = wiring.names
    words = strings(args)
    if not words:
        raise TypeError("Error retrieving default arguments")
    roots: list[Node] = []
    asked: list[Node] = []
    for word in words:
        node, _ = names.one(word)
        asked.append(node)
        if node._is_shape:
            # Maya instances the shape's transform
            node, _ = names.one(parent_path(node.path))
        if len(node.paths) > 1 or "->" in node.path:
            raise NotImplementedError(
                f"instance of {word}, an instance or under a shape"
            )
        for child in scene._child_nodes(node):
            for below in scene._subtree(child):
                for _, source, _ in wiring.entries(below):
                    if source.node is below and ".og[" in instanced(source):
                        raise NotImplementedError(
                            f"instance of {word}, with components in a set"
                        )
        roots.append(node)
    for root in roots:
        # The new paths come last in the DAG, where the model lists them
        if root.parent is None:
            count = len(scene._roots())
            holder_place = [count]
        else:
            count = len(scene._child_nodes(root.parent))
            holder_place = [*dag_place(scene, root.parent.path), count]
        for index, child in enumerate(scene._child_nodes(root)):
            if not last_in_dag(scene, child, [*holder_place, index], root, None):
                raise NotImplementedError(
                    f"instance of {root.name}, after which Maya lists {child.name} "
                    "by another of its paths"
                )
    made: list[Node] = []
    copies: list[tuple[Node, Node, str]] = []
    for position, root in enumerate(roots):
        given = flags.get("name") if position == 0 else None
        # An instance takes the next number, its own name free or not
        name = next_name(scene, in_namespace(names, root.name.rpartition(":")[2]))
        if not scene._child_nodes(root):
            # Maya then puts the node itself under a new transform
            raise NotImplementedError(f"instance of {root.name}, which has no child")
        form = scene._own_form(root)
        # Maya copies what the plugs were last given, which a file tells for
        # those of an unloaded reference alone
        driven = _driven(wiring, root, waiting=True)
        if given:
            name = _free_name(scene, _new_name(names, str(given)), True, root.parent)
        holder = scene._create_node(root.type, name, root.parent)
        scene._copy_records(holder, form)
        for record in holder._record.attributes():
            if record.flags.locked:
                record.set_flags(RecordFlags(False, None, None))
        holder._forget_attributes()
        for plug, value in driven:
            holder.attr(plug)._write(value)
        made.append(holder)
        named = asked[position]
        if named is root:
            copies.append((named, holder, ""))
        else:
            copies.append((named, named, f"{holder.path}|{named.name}"))
        for child in scene._child_nodes(root):
            scene._add_instance(child, holder)
        for child in scene._child_nodes(holder):
            for below in scene._subtree(child):
                for path in below.paths:
                    if path.startswith(holder.path + "|"):
                        _join_sets(scene, wiring, below, path)
    return made, copies


def add_parent(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[tuple[Node, str]]:
    """`parent -addObject`. The last node named becomes one more parent of
    the others, which keep their values and are then instances. Each new
    path joins the sets of its node. The nodes with their new paths."""
    check_flags("parent", flags, ("addObject", "shape", "relative", "noInvScale"))
    names = wiring.names
    found: list[Node] = []
    for word in strings(args):
        node, _ = names.one(word)
        if node not in found:
            found.append(node)
    if len(found) < 2:
        raise RuntimeError("Not enough objects or values.")
    target = found.pop()
    if target.is_referenced and any(node.is_referenced for node in found):
        raise RuntimeError(
            "Cannot parent a referenced object to another referenced object. "
            "Use the 'group' command."
        )
    if not target.is_transform or len(target.paths) > 1 or "->" in target.path:
        raise NotImplementedError(f"parent addObject under {target.name}")
    children: list[Node] = []
    for node in found:
        if node._is_shape and not flags.get("shape"):
            # Maya instances the transform of a shape
            holder = node.parent
            if holder is None:
                raise NotImplementedError(f"parent of the shape {node.path}")
            node = holder
        elif flags.get("shape") and not node._is_shape:
            raise NotImplementedError("parent of the shapes of a transform")
        if node.parent is target or node is target:
            raise NotImplementedError(
                f"parent addObject of {node.name} under {target.name}"
            )
        if any(child.name == node.name for child in scene._child_nodes(target)):
            raise NotImplementedError(
                f"parent addObject of {node.name}, a name {target.name} has under it"
            )
        for below in scene._subtree(node):
            if below is target or len(below.paths) > 1 or "->" in below.path:
                raise NotImplementedError(
                    f"parent addObject of {node.name}, with {below.name} under it"
                )
            for _, source, _ in wiring.entries(below):
                if source.node is below and ".og[" in instanced(source):
                    raise NotImplementedError(
                        f"parent addObject of {node.name}, with components in a set"
                    )
        if node not in children:
            children.append(node)
    count = len(scene._child_nodes(target))
    for index, node in enumerate(children):
        # The new path comes last in the DAG, where the model lists it
        place = [*dag_place(scene, target.path), count + index]
        if not last_in_dag(scene, node, place, target, None):
            raise NotImplementedError(
                f"parent addObject of {node.name}, after which Maya lists it by "
                "another of its paths"
            )
    made = []
    order = scene._order
    for node in children:
        # The file adds the parent once it made both nodes and what is under
        # them, so that the node comes last under its new parent
        both = [*scene._own_subtree(target), *scene._own_subtree(node)]
        own = [below for below in both if not below.is_referenced]
        last = max(own, key=lambda below: order[id(below)])
        scene._add_instance(node, target, last)
        path = f"{target.path}|{node.name}"
        for below in scene._subtree(node):
            for own in below.paths:
                if f"{own}|".startswith(f"{path}|"):
                    _join_sets(scene, wiring, below, own)
        made.append((node, path))
    return made


def _join_sets(scene: Scene, wiring: Wiring, node: Node, path: str) -> None:
    """The sets the node is a member of take its instance at `path`, or its
    copy named `path`."""
    names = wiring.names
    done = set()
    for _, source, destination in list(wiring.entries(node)):
        if source.node is not node or not makes_member(source, destination):
            continue
        if ".og[" in instanced(source) or id(destination.node) in done:
            continue
        done.add(id(destination.node))
        target = destination.attribute.partition("[")[0]
        # A node is a member by its message too
        start = "instObjGroups" if is_member(source) else source.attribute
        connect_attr(
            scene,
            wiring,
            (f"{path}.{start}", f"{names.name(destination.node)}.{target}"),
            {"nextAvailable": True},
        )
