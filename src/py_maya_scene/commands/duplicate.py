"""`duplicate`: copies of nodes with what is under them, their values and
their set memberships, and `instance`, measured in Maya 2022 and 2025."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, NamedTuple

from ..dag_paths import parent_path
from ..models.rename import shape_names, taken_elsewhere
from ..resolvers.default_nodes import default_node_names
from ..resolvers.file_attributes import maya_year
from ..storage.base import RecordFlags
from .attributes import resolved
from .component_sets import connect, copy_groups, dag_objects
from .components import is_component
from .connections import instanced
from .edits import (
    _new_name,
    _used,
    connect_attr,
    given_by,
    next_name,
    resolved_name,
)
from .flags import NOT_ENOUGH, check_flags, strings
from .geometry import TWEAKS, has_history, history, keep_made, keep_tags, own_tags
from .names import in_namespace
from .node_edits import (
    ONLY_TRANSFORMS,
    _free_name,
    check_apart,
    dag_place,
    last_in_dag,
)
from .nodes import _intermediate, is_a, is_member, makes_member, plug_owners
from .set_edits import light_group, material_info
from .transforms import PIVOT_NAMES

if TYPE_CHECKING:
    from ..models.node import Node
    from ..models.scene import Scene
    from ..storage.base import NodeRecord
    from .connections import Wiring
    from .creators import Created
    from .geometry import History
    from .names import Names

log = logging.getLogger(__name__)

_FLAGS = (
    "name",
    "returnRootsOnly",
    "renameChildren",
    "parentOnly",
    "inputConnections",
    "upstreamNodes",
)
# What the Hypershade lists, which the copy of a listed node joins
_LISTS = {
    "defaultShaderList1": "shaders",
    "defaultTextureList1": "textures",
    "defaultRenderUtilityList1": "utilities",
}
# Shapes whose copy brings a copy of their deformer
_COPIED_ALONG = (("lattice", "ffd"), ("clusterHandle", "cluster"))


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
                if plug._path[0][0] != TWEAKS.get(node.type):
                    found.append((plug.name, resolved(wiring, plug)))
                elif node.type != "mesh" and not has_history(wiring, node):
                    raise NotImplementedError(f"{plug}, a point connections place")
    return found


def give_unlocked(
    copy: Node, form: NodeRecord, driven: list[tuple[str, Any]], shown: bool = True
) -> None:
    """Give a node what another one stores and is given without its locks, nor
    with `shown` off what it says of the channel box."""
    copy.scene._copy_records(copy, form)
    for record in copy._record.attributes():
        locked, keyable, listed = record.flags
        if locked or (not shown and (keyable, listed) != (None, None)):
            record.set_flags(RecordFlags(False, None, None))
    copy._forget_attributes()
    for plug, value in driven:
        copy.attr(plug)._write(value)


_LAYERS = ("displayLayer", "renderLayer")


def _locked_links(scene: Scene, node: Node) -> list[str]:
    """The plugs of a node locked by the connections into them, which its
    copy locks with no connection."""
    return [name for name, link in scene._driven_plugs(node) if link.locked]


class _Fed(NamedTuple):
    """What a copy made with the connections of its node gets in place of
    their values."""

    shaped: bool
    # The connections into the node, each a source and a destination
    sources: list[tuple[Any, Any]]
    tags: list[tuple[str, list[str]]]


def _feeding(wiring: Wiring, node: Node, given: History | None) -> _Fed:
    sources = []
    for source, destination in _inputs(wiring, node):
        # The copy joins the layer, and follows the joint above it, by itself
        joint = node.type == "joint" and instanced(destination) == "is"
        # A copy of a set is empty
        member = destination.attribute.partition("[")[0] in ("gn", "dnsm")
        if source.node.type not in _LAYERS and not joint and not member:
            sources.append((source, destination))
    tags: list[tuple[str, list[str]]] = []
    if given is not None:
        tags = given.created.tags
        if given.rest is not None:
            tags = own_tags(given.rest)
        year = maya_year(node.scene.version)
        if tags and 2023 <= year < 2025:
            raise NotImplementedError(f"duplicate of {node.name} in Maya {year}")
        if year < 2023:
            tags = []
    return _Fed(given is not None, sources, tags)


def _above(wiring: Wiring, nodes: list[Node]) -> tuple[list[Node], list[Node]]:
    """The nodes that feed those given, the default ones left out, each
    followed by what feeds it. Then all of them with what feeds a node before
    it, the order Maya connects their copies in."""
    waiting = [(node, False) for root in reversed(nodes) for node in _below(root)[::-1]]
    given = {id(node) for node, _ in waiting}
    seen = set()
    found = []
    order = []
    while waiting:
        node, fed = waiting.pop()
        if fed:
            order.append(node)
            continue
        if id(node) in seen:
            continue
        seen.add(id(node))
        if id(node) not in given:
            found.append(node)
        if node.type == "joint":
            holder = wiring.driver(node, "is", "inverseScale")
            if holder is not None and id(holder.node) not in given:
                # Maya copies the joints above it too
                raise NotImplementedError(f"duplicate of {node.name} upstream")
        waiting.append((node, True))
        for source, _ in reversed(_feeding(wiring, node, None).sources):
            taken = source.node
            if taken.is_default:
                continue
            if taken.is_dag and (taken.parent is not None or taken.children):
                raise NotImplementedError(f"duplicate of {taken.name} upstream")
            waiting.append((taken, False))
    return found, order


def _join_partition(wiring: Wiring, original: Node, name: str) -> None:
    for _, source, destination in list(wiring.entries(original)):
        if source.node is original and source.attribute == "pa":
            holder = wiring.names.name(destination.node)
            connect(wiring, f"{name}.partition", f"{holder}.sets", True)


def _join_lists(wiring: Wiring, original: Node, name: str, fed: bool) -> None:
    """Connect a copy to the nodes of the scene as the node it copies, the
    Hypershade's lists and, when it was not `fed`, the colour management."""
    for _, source, destination in list(wiring.entries(original)):
        listed = _LISTS.get(destination.node.name)
        if source.node is original and listed is not None:
            plug = f"{destination.node.name}.{listed}"
            connect(wiring, f"{name}.message", plug, True)
        elif source.node.name == "defaultColorMgtGlobals" and not fed:
            plug = f"{source.node.name}.{source.attribute}"
            connect(wiring, plug, f"{name}.{destination.attribute}", False)


def _feed(
    scene: Scene, wiring: Wiring, copy: Node, fed: _Fed, copied: dict[int, Node]
) -> None:
    """Connect a copy to what drives the node it copies, or to the copy of
    that."""
    if fed.shaped:
        if copy._record.geometry() is not None:
            scene._drop_geometry(copy)
        if "gtag" in copy._specs() and not copy.attr("gtag")._element_indices():
            keep_tags(copy, fed.tags)
    name = wiring.names.name(copy)
    for source, destination in fed.sources:
        giver = copied.get(id(source.node), source.node)
        plug = f"{wiring.names.name(giver)}.{source.attribute}"
        connect_attr(scene, wiring, (plug, f"{name}.{destination.attribute}"), {})


def _join_layers(scene: Scene, wiring: Wiring, original: Node, name: str) -> None:
    """Put the copy of a node in the layers of the node."""
    for source, destination in _inputs(wiring, original):
        if source.node.type in _LAYERS:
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


def _copied(shape: Node, given: History) -> tuple[Created, Node | None, bool]:
    """What the copy of a shape with history gets of it, the arguments of
    `keep_made`. Maya 2022 leaves the component tags out and Maya 2025 keeps
    them."""
    year = maya_year(shape.scene.version)
    made = given.created
    original = given.rest
    tagged = bool(made.tags)
    if original is not None:
        tagged = "gtag" in original._specs() and bool(
            original.attr("gtag")._element_indices()
        )
    if tagged and 2023 <= year < 2025:
        raise NotImplementedError(f"duplicate of {shape.name} in Maya {year}")
    if year < 2023 or _intermediate(shape):
        made = made._replace(tags=[])
    return made, original, year >= 2025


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


def _to_copy(names: Names, words: list[str]) -> list[str]:
    """The names of the nodes `duplicate` copies. Maya reads them up to the
    first that finds nothing, which it tells when no node before it can be
    copied. It passes over the nodes outside the DAG and the plugs, which
    stand for their nodes, when a node in the DAG is named."""
    inside: list[str] = []
    outside: list[str] = []
    copied = False
    for word in words:
        name, dot, part = word.partition(".")
        try:
            node, path = names.one(name)
            if dot and part not in PIVOT_NAMES:
                plug_owners(names, word)
        except ValueError:
            if copied and len(names.find(name)) < 2:
                break
            raise
        if part in PIVOT_NAMES or (dot and is_component(names, word)):
            # Maya then copies the node or nothing, by no rule found
            raise NotImplementedError(f"duplicate of {word}")
        name = names.name(node, path)
        copied = copied or not node.is_default
        if node.is_dag and not dot:
            inside.append(name)
        elif name not in outside:
            outside.append(name)
    if inside and outside:
        log.warning(
            "Cannot duplicate dagObjects and non-dagObjects in one command; "
            "Duplicating selected dagObject(s) only."
        )
    return inside or outside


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
    words = _to_copy(names, strings(args))
    if not words:
        raise RuntimeError("No object(s) to duplicate")
    for word in words:
        node, _ = names.one(word)
        if node.name in defaults or node.type == "lightLinker":
            internal.append(node.name)
            continue
        layered = node.type in _LAYERS
        if layered and wiring.driver(node, "id", "identification") is not None:
            raise NotImplementedError(f"duplicate of the layer {word}")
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
        raise RuntimeError(
            f"Cannot duplicate internal node - '{internal[0]}'.\n"
            "No object(s) to duplicate"
        )
    single = [root for i, root in enumerate(roots) if root not in roots[:i]]
    if len(single) < len(roots):
        if flags.get("parentOnly") or "#" in str(flags.get("name") or ""):
            raise NotImplementedError("duplicate of a node named twice, with this flag")
    upstream = bool(flags.get("upstreamNodes"))
    fed = upstream or bool(flags.get("inputConnections"))
    if upstream:
        if flags.get("parentOnly"):
            raise NotImplementedError("duplicate upstreamNodes with parentOnly")
        above, order = _above(wiring, single)
        single += above
    held = {}
    baked = {}
    driven = {}
    forms = {}
    # What feeds the copies in place of the values and the points they keep
    feeding: dict[int, _Fed] = {}
    for root in single:
        # Nothing is copied when a node of what was asked cannot be
        for original in [root] if flags.get("parentOnly") else _below(root):
            for _, _, taker in wiring.entries(original):
                if (original.type, taker.node.type) in _COPIED_ALONG:
                    # Maya copies the deformer too, for no shape
                    raise NotImplementedError(f"duplicate of {original.name}, in use")
            forms[id(original)] = scene._own_form(original)
            held[id(original)] = _locked_links(scene, original)
            given = history(wiring, original)
            if upstream and given is not None:
                raise NotImplementedError(
                    f"duplicate of {original.name} with its history"
                )
            if fed:
                feeding[id(original)] = _feeding(wiring, original, given)
                continue
            driven[id(original)] = _driven(wiring, original)
            if given is not None:
                # The copy keeps what the history makes, with no history
                baked[id(original)] = _copied(original, given)
    for _, sources, _ in feeding.values():
        for source, _ in sources:
            if id(source.node) in forms and not upstream:
                raise NotImplementedError(
                    f"duplicate of {source.node.name} and of what it drives"
                )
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
    infos: dict[int, Node] = {}
    for position, root in enumerate(tops):
        given = flags.get("name") if root in roots else None
        name = _copy_name(scene, names, root.name)
        if given and position:
            # The copies after the first take the next numbers
            name = _copy_name(scene, names, made[0][1].name)
        elif given:
            shaped = any(child._is_shape for child in root.children)
            name = _given_name(scene, names, str(given), name, shaped)
        copy = scene._create_node(root.type, name, root.parent)
        made.append((root, copy))
        if root.type == "shadingEngine":
            infos[id(root)] = material_info(wiring)
        if not flags.get("parentOnly"):
            rename = bool(flags.get("renameChildren"))
            _children(scene, names, root, copy, made, rename, True)
    copied = {id(original): copy for original, copy in made}
    joined = list(made)
    if upstream:
        places = {id(node): place for place, node in enumerate(order)}
        joined.sort(key=lambda pair: places[id(pair[0])])
    for original, copy in joined:
        scene._copy_records(copy, forms[id(original)])
        if id(original) in baked:
            keep_made(copy, *baked[id(original)])
        for plug, value in driven.get(id(original), ()):
            copy.attr(plug)._write(value)
        if original.type == "shadingEngine":
            light_group(wiring, copy, infos[id(original)])
        if id(original) in feeding:
            others = copied if upstream else {}
            _feed(scene, wiring, copy, feeding[id(original)], others)
        if is_a(original, "objectSet"):
            _join_partition(wiring, original, names.name(copy))
        for plug in held.get(id(original), ()):
            copy.attr(plug).locked = True
        _join_sets(scene, wiring, original, names.name(copy))
        copy_groups(wiring, original, copy)
        _join_layers(scene, wiring, original, names.name(copy))
        _join_joint(scene, wiring, original, copy)
    for original, copy in joined:
        _join_lists(wiring, original, names.name(copy), fed)
    # One name for each word given, then the copies no word names
    found = []
    for position, root in enumerate(roots):
        if root.is_dag or root not in roots[:position]:
            found.append(copied[id(root)].name)
        if id(root) in infos:
            found.append(infos.pop(id(root)).name)
    # Each node as it was named, a shape with the copy of its transform
    copies = [(named, copied[id(root)], "") for named, root in zip(asked, roots)]
    if flags.get("returnRootsOnly"):
        # Maya answers nothing for plugs nor for nodes outside the DAG
        if all("." in word for word in strings(args)):
            return [], copies
        return [copied[id(root)].name for root in roots if root.is_dag], copies
    for original, copy in made:
        if original not in roots and not copy._is_shape:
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
            if taken_elsewhere(scene._names(), name):
                name = scene._names().numbered(name)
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
    with the one made of it, a shape named with its own new path. A node with
    nothing under it goes itself under a new transform."""
    check_flags("instance", flags, ("name",))
    names = wiring.names
    roots: list[Node] = []
    # What goes under each new transform, a shape named alone
    insides: list[list[Node]] = []
    asked: list[Node] = []
    for node, path in dag_objects(names, lambda: wiring, strings(args))[0]:
        word = names.name(node, path)
        if node.locked and not scene._child_nodes(node):
            log.warning("'%s' is locked and cannot be instanced.", path)
            continue
        if any(child.locked for child in scene._child_nodes(node)):
            log.warning("'%s' has locked children and cannot be instanced.", path)
            continue
        asked.append(node)
        inside = scene._child_nodes(node)
        if node._is_shape:
            inside = [node]
            node, _ = names.one(parent_path(node.path))
        if len(node.paths) > 1 or "->" in node.path:
            raise NotImplementedError(
                f"instance of {word}, an instance or under a shape"
            )
        for child in inside:
            for below in scene._subtree(child):
                for _, source, _ in wiring.entries(below):
                    if source.node is below and ".og[" in instanced(source):
                        raise NotImplementedError(
                            f"instance of {word}, with components in a set"
                        )
        roots.append(node)
        insides.append(inside)
    if not roots:
        raise RuntimeError("No object(s) to instance")
    for root, inside in zip(roots, insides):
        # The new paths come last in the DAG, where the model lists them
        if root.parent is None:
            count = len(scene._roots())
            holder_place = [count]
        else:
            count = len(scene._child_nodes(root.parent))
            holder_place = [*dag_place(scene, root.parent.path), count]
        for index, child in enumerate(inside):
            if not last_in_dag(scene, child, [*holder_place, index], root, None):
                raise NotImplementedError(
                    f"instance of {root.name}, after which Maya lists {child.name} "
                    "by another of its paths"
                )
    made: list[Node] = []
    copies: list[tuple[Node, Node, str]] = []
    for position, root in enumerate(roots):
        given = flags.get("name")
        # An instance takes the next number, its own name free or not
        inside = insides[position]
        base = root.name.rpartition(":")[2] if inside else "transform"
        name = next_name(scene, in_namespace(names, base))
        form = scene._own_form(root)
        # Maya copies what the plugs were last given, which a file tells for
        # those of an unloaded reference alone
        driven = _driven(wiring, root, waiting=True)
        if given:
            name = resolved_name(names, str(given), True, root.parent)
            name = _free_name(scene, name, True, root.parent)
        if not inside:
            # Maya puts the node itself under a new transform
            holder = scene._create_node("transform", name, root.parent)
            made.append(holder)
            copies.append((asked[position], holder, ""))
            scene._add_instance(root, holder)
            for path in root.paths:
                if path.startswith(holder.path + "|"):
                    _join_sets(scene, wiring, root, path)
            continue
        holder = scene._create_node(root.type, name, root.parent)
        give_unlocked(holder, form, driven)
        made.append(holder)
        named = asked[position]
        if named is root:
            copies.append((named, holder, ""))
        else:
            copies.append((named, named, f"{holder.path}|{named.name}"))
        for child in inside:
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
    handled = ("addObject", "shape", "relative", "absolute", "noInvScale")
    check_flags("parent", flags, handled)
    if flags.get("absolute"):
        log.warning(
            "The -a/absolute flag is ignored when used with -add and -rm/remove flags."
        )
    names = wiring.names
    found: list[Node] = []
    for word in strings(args):
        node, _ = names.one(word)
        if node not in found:
            found.append(node)
    if len(found) < 2:
        raise RuntimeError(NOT_ENOUGH)
    target = found.pop()
    if target._is_shape and not flags.get("shape"):
        log.warning(ONLY_TRANSFORMS)
        target = target.parent or target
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
            log.warning(ONLY_TRANSFORMS)
            holder = node.parent
            if holder is None:
                raise NotImplementedError(f"parent of the shape {node.path}")
            node = holder
        elif flags.get("shape") and not node._is_shape:
            raise NotImplementedError("parent of the shapes of a transform")
        if node is target:
            raise NotImplementedError(f"parent addObject of {node.name} under itself")
        if node.parent is target:
            check_apart(node, target)
            continue
        if target.path.startswith(f"{node.path}|"):
            raise RuntimeError(
                f"Cannot parent an object to one of its children, '{target.name}'."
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
    order = {}
    for place, record in enumerate(scene._own_storage().nodes()):
        order[id(record)] = place
    for node in children:
        # The file adds the parent once it made both nodes and what is under
        # them, so that the node comes last under its new parent
        both = [*scene._own_subtree(target), *scene._own_subtree(node)]
        own = [below for below in both if not below.is_referenced]
        last = max(own, key=lambda below: order[id(below._record)])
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
