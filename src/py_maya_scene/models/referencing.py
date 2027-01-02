"""References made, unloaded, emptied of their edits, imported and put in
another namespace, as Maya's `file` command does it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..binary.scene_chunks import NAMESPACE, ReferenceEdits
from ..convert import in_format
from .loaded import Changes, inward
from .loading import _store_lines, load
from .reference_saving import plan, write
from .reference_values import touch_numbers

if TYPE_CHECKING:
    from typing import Callable

    from ..binary.scene_chunks import EditGroup, ReferenceChunk
    from ..storage.base import SceneStorage
    from .loaded import Loaded
    from .loading import Choose
    from .node import Node
    from .reference_saving import Given
    from .scene import Scene

    # What a plug gives, None when that is not known
    Read = Callable[[str], "Given | None"]

SHARED = "sharedReferenceNode"


def create(scene: Scene, name: str, value: ReferenceChunk) -> Node:
    """Add a reference with its locked node. Its file is not loaded."""
    node = _reference_node(scene, name)
    node.locked = True
    scene._add_reference(value._replace(node=node.name, deferred=True))
    return node


def _reference_node(scene: Scene, name: str) -> Node:
    """A new reference node, with no edits."""
    node = scene._create_node("reference", name, None)
    empty = ReferenceEdits(node.name, [[], []])
    node._record.add_typed("ed", "dataReferenceEdits", empty)
    node._forget_attributes()
    return node


def _touch_driven(scene: Scene, loaded: Loaded) -> None:
    """Count the plugs of other references that a reference drives as set,
    as Maya does when a placeholder takes its place."""
    for one in loaded.family():
        for node in one.nodes:
            for record in scene._links_naming([node.name]):
                name, _, attribute = record.destination.partition(".")
                driven = scene._named(name)
                if driven is None or driven._reference is None:
                    continue
                if driven._reference.top is not loaded:
                    touch_numbers(driven, [attribute])


def unload(scene: Scene, loaded: Loaded, read: Read | None = None) -> None:
    """Take out the nodes of a reference the scene's own file makes. The
    edits made on them wait in the file, and what is under them goes under a
    foster parent. `read` tells what the plugs that go give the others."""
    _touch_driven(scene, loaded)
    _take_out(scene, loaded, read)


def _take_out(scene: Scene, loaded: Loaded, read: Read | None) -> None:
    main = scene._own_storage()
    wanted = plan(scene, [loaded], False)
    given: dict[int, dict[int, Given | None]] = {}
    for place, held in wanted.held.items():
        found = given[place] = {}
        for index, plug in held.items():
            told = None if read is None or plug is None else read(plug)
            found[index] = told
    scene._before_edit()
    records = main.nodes()
    places = {
        id(records[place]): rank for rank, (place, _) in enumerate(wanted.parents)
    }
    moved = [node for node in scene._nodes if id(node._record) in places]
    moved.sort(key=lambda node: places[id(node._record)])
    bound = scene._bound_names(moved)
    scene._loaded.remove(loaded)
    write(main, wanted, given)
    # Written without the scene's index of its connections
    scene._link_index.pop(id(main), None)
    for node in moved:
        scene._attach(node)
    scene._set_parts([one.storage for one in loaded.family()], [])
    scene._bind_again(bound)
    _store_lines(scene, loaded.node, None)


def close(scene: Scene, node: Node) -> None:
    """Leave a reference that is not loaded unloaded when the scene opens
    again, whatever the file says."""
    if scene._reference_of(node).deferred:
        return
    scene._before_edit()
    attribute = node.attr("ed")
    edits = attribute.value
    if isinstance(edits, ReferenceEdits):
        groups = edits.groups()
        own: list[EditGroup] = [(name, []) for name in groups if name == edits.owner]
        attribute._store(ReferenceEdits(edits.owner, [list(groups.items()), own]))
    _store_lines(scene, node, None)


def reload(
    scene: Scene,
    node: Node,
    choose: Choose,
    read: Read,
    again: tuple[str, ...] | None = None,
) -> Loaded:
    """Load the file of a loaded reference again, with the references of its
    file that `choose` takes. The nodes keep their place in the scene, but
    for those of the nested reference at the place `again`, which go last.
    `read` tells what the plugs of those that go give the others."""
    loaded = scene._loaded_of(node)
    assert loaded is not None  # asked for a loaded one
    late = set()
    family = {}
    for one in loaded.family():
        if again is None or one.place[: len(again)] != again:
            family[one.place] = one
        if one.place == again:
            late = {id(held) for each in one.family() for held in each.nodes}
    before = scene._all_nodes()
    places = {}
    for place, one in enumerate(before):
        if id(one) not in late:
            places[one.path] = place
    roots = {}
    for one in scene._roots():
        if id(one) not in late:
            roots[one.path] = scene._attachment(one)
    _take_out(scene, loaded, read)
    fresh = load(scene, node, choose)
    for one in fresh.family():
        if one.place in family:
            one.late = family[one.place].late
    listed = list(scene._all_nodes())
    listed.sort(key=lambda one: places.get(one.path, len(before)))
    scene._number(listed)
    for one in scene._roots():
        if one.path in roots:
            scene._attached[id(one)] = roots[one.path]
    return fresh


def clean(scene: Scene, node: Node) -> None:
    """Drop the edits of a reference that wait, whose placeholders drive
    nothing any more."""
    # One that joins two placeholders is listed twice
    links = {id(record): record for _, record, _ in scene._placeholder_links(node)}
    scene._disconnect_all(list(links.values()))
    scene._drop_attributes(node, ("phl",))
    empty: EditGroup = (inward(node.name, node.name.rpartition(":")[0]), [])
    node.attr("ed")._store(ReferenceEdits(node.name, [[empty], []]))


def rename_space(scene: Scene, old: str, new: str) -> None:
    """Move every node of a namespace to another, empty for the root. The
    references loaded in it take its name."""
    named = []
    for loaded in scene._loaded:
        if loaded.value.flag == NAMESPACE and loaded.space == old:
            named.append(loaded)
    scene._rename_space(old, new)
    for loaded in named:
        record = scene._reference_of(loaded.node)._record
        record.store(record.value()._replace(namespace=new.rpartition(":")[2]))
    for loaded in scene._loaded:
        loaded.value = scene._reference_of(loaded.node)._record.value()
        loaded.own_name = loaded.node.name
        _store_lines(scene, loaded.node, loaded)


def _merged(first: Changes | None, last: Changes | None) -> Changes | None:
    """What two files change of a node, that of the inner file first."""
    if first is None or last is None:
        return last or first
    found = Changes()
    found.values = {**first.values, **last.values}
    found.unread = first.unread | last.unread
    found.locks = {**first.locks, **last.locks}
    for name in first.added:
        if name not in last.removed:
            found.added[name] = None
    found.added.update(last.added)
    for name in [*first.edited, *last.edited]:
        if name not in found.added and name not in last.removed:
            found.edited[name] = None
    for name in [*first.removed, *last.removed]:
        if name not in first.added:
            found.removed[name] = None
    found.aliased = first.aliased or last.aliased
    return found


def _renamed(edits: ReferenceEdits, name: str) -> ReferenceEdits:
    """The edits of a reference node that has another name. They name their
    nodes from its namespace, but the reference node itself in full."""

    def full(role: str, text: str) -> str:
        node, dot, attribute = text.partition(".")
        if role not in "oh" or node != edits.owner:
            return text
        return name + dot + attribute

    sections = []
    for section in edits.sections:
        groups = [
            (owner, [edit.mapped(full) for edit in group]) for owner, group in section
        ]
        sections.append(groups)
    return ReferenceEdits(name, sections)


def _free(scene: Scene, loaded: Loaded) -> None:
    """Make a reference of an imported file one the scene's own file makes.
    What the imported file did to its nodes is the scene's doing now."""
    loaded.parent = None
    loaded.own_name = loaded.node.name
    for one in loaded.family():
        given, cuts = one.given.pop()
        for node in one.nodes:
            node._changes = _merged(given.get(id(node._record)), node._changes)
        one.cuts[:0] = cuts
        one.told.pop()
    scene._loaded.append(loaded)


def _under(scene: Scene, loaded: Loaded) -> list[Node]:
    """The nodes of the scene's own file under those of a reference, parents
    first."""
    found = []
    for node in loaded.nodes:
        for child in scene._child_nodes(node):
            if child.parent is node and not child.is_referenced:
                found += [n for n in scene._own_subtree(child) if not n.is_referenced]
    ids = {id(node) for node in found}
    for node in loaded.nodes:
        above = None if node.parent_name is None else node.parent
        if above is not None and id(above) in ids:
            raise NotImplementedError(f"importing {node.name}, under {above.name}")
    return found


def _check_import(scene: Scene, loaded: Loaded) -> None:
    """Refuse the import of a reference some edits of which wait."""
    node = loaded.node
    foster = scene._foster_parent(node)
    if foster is not None:
        raise NotImplementedError(f"importing {node.name} with nodes in {foster.name}")
    edits = node.attr("ed").value
    if isinstance(edits, ReferenceEdits):
        for owner, _ in edits.all_edits():
            if owner != inward(loaded.own_name, loaded.outside):
                raise NotImplementedError(
                    f"importing {node.name} with edits of {owner} to make"
                )


def check_import(scene: Scene, loaded: Loaded, nested: bool) -> None:
    """Refuse, before a node is the scene's own, what keeps those of a
    reference from being, and of the ones under it with `nested`."""
    main = scene._own_storage()
    for one in loaded.family() if nested else [loaded]:
        _check_import(scene, one)
        one.converted = _in_format_of(main, one.storage)
        main.check_adoption(one.converted)


def _in_format_of(main: SceneStorage, storage: SceneStorage) -> SceneStorage:
    try:
        return in_format(storage, main.extension, main.units)
    except ValueError as problem:
        raise NotImplementedError(f"an import, {problem}") from problem


def import_nodes(
    scene: Scene, loaded: Loaded, fresh: bool = False, leave: bool = False
) -> None:
    """Make the nodes of a reference those of the scene's own file, which
    now makes the references of the file they come from. The nodes take new
    UUIDs when they are `fresh`, the reference node stays with `leave`."""
    _check_import(scene, loaded)
    under = _under(scene, loaded)
    main = scene._own_storage()
    source = loaded.converted
    if source is None:
        source = _in_format_of(main, loaded.storage)
        main.check_adoption(source)
    scene._before_edit()
    bound = scene._bound_names(under)
    main.adopt_plugins(source)
    adopted = {}
    # In the order of the file, which its own edits may have changed
    places = {id(record): place for place, record in enumerate(loaded.storage.nodes())}
    nodes = sorted(loaded.nodes, key=lambda node: places[id(node._record)])
    for node, record in zip(nodes, list(source.nodes())):
        node._record = adopted[id(record)] = main.adopt_node(record, fresh)
        node._reference = None
        node._changes = None
    for link in source.connections():
        record = main.add_connection(link.source, link.destination, link.next_available)
        if link.locked:
            record.set_locked(True)
        scene._index_link(record)
    for relationship in source.relationships():
        main.add_relationship(relationship.kind, relationship.node, relationship.plugs)
    for instance, anchor in zip(source.instances(), source.instance_anchors()):
        after = main.nodes()[0] if anchor is None else adopted[id(anchor)]
        main.add_instance(instance.child, instance.parent, after)
    main.move_last([node._record for node in under])
    scene._loaded.remove(loaded)
    scene._set_parts([loaded.storage], [])
    scene._move_instances(under)
    scene._bind_again(bound)
    for child in loaded.children:
        _free(scene, child)
    if leave:
        clean(scene, loaded.node)
        forget(scene, loaded.node)
    else:
        remove(scene, loaded.node)
    for value, node in loaded.made:
        child_loaded = scene._loaded_of(node)
        line = value._replace(depth=1, node=node.name, deferred=child_loaded is None)
        scene._add_reference(line)
        edits = node.attr("ed").value
        if isinstance(edits, ReferenceEdits):
            node.attr("ed")._store(_renamed(edits, node.name))
        if child_loaded is not None:
            child_loaded.value = line
            _store_lines(scene, node, child_loaded)


def forget(scene: Scene, node: Node) -> None:
    """Remove a reference of the scene's own file that is not loaded and
    leave its node, which is then a reference node of no file."""
    scene._remove_reference(node, leave=True)


def remove(scene: Scene, node: Node) -> None:
    """Remove a reference of the scene's own file that is not loaded, with
    its node and the shared reference node when it was its last one. What is
    under the foster parent stays there."""
    held = scene._links_naming([SHARED])
    scene._remove_reference(node)
    shared = scene._named(SHARED)
    if shared is not None and held and not scene._links_naming([SHARED]):
        scene._remove_nodes([shared])


def share(scene: Scene, node: Node) -> None:
    """Connect a reference node to the shared one, which Maya makes when it
    unloads a reference."""
    shared = scene._named(SHARED)
    if shared is None:
        shared = _reference_node(scene, SHARED)
    for record in scene._links_naming([SHARED]):
        if scene._named(record.destination.partition(".")[0]) is node:
            return
    scene._connect_names(f"{SHARED}.sr", f"{node.name}.sr")
