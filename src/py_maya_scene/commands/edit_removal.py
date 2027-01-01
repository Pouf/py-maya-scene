"""What `referenceEdit -removeEdits` takes back, the edits the scene makes on
the nodes of its references."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from ..attribute_paths import path_name
from ..binary.scene_chunks import ReferenceEdits
from ..models.loaded import outward
from ..models.loading import file_nodes, placeholder
from .attributes import _child
from .connections import instanced
from .edits import _drivers, _kept, _unwire, delete_attr, drop_targets, write_kept
from .flags import check_flags, strings
from .node_edits import _free_name
from .nodes import is_a
from .references import EDIT_COMMANDS, all_references, named_reference

if TYPE_CHECKING:
    from ..binary.scene_chunks import ReferenceEdit
    from ..models.attribute import Attribute
    from ..models.loaded import Loaded
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names


def reference_edit(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """Drop the edits the scene holds for a reference. Those that wait in the
    file, of a reference that is not loaded or that could not be made, go by
    reference node, node or plug, of one `editCommand` or of all. Maya counts
    every edit of a reference that is not loaded as successful. What was done
    to a loaded node or plug is undone, for one `editCommand` only."""
    handled = (
        "removeEdits",
        "failedEdits",
        "successfulEdits",
        "editCommand",
        "onReferenceNode",
    )
    if flags.get("removeEdits") and flags.get("applyFailedEdits"):
        raise RuntimeError(
            "These flags are mutually exclusive: '-r/-removeEdits',"
            " '-cet/-changeEditTarget', '-afe/-applyFailedEdits'."
        )
    check_flags("referenceEdit", flags, handled)
    if not flags.get("removeEdits"):
        raise RuntimeError(
            "One of these flags must be used: '-r/-removeEdits',"
            " '-cet/-changeEditTarget', '-afe/-applyFailedEdits'."
        )
    scene = names.scene
    references = {known.node.name: known for known in all_references(names)}
    only = flags.get("onReferenceNode")
    if only is not None:
        if only not in references:
            raise RuntimeError(
                "'-orn/-onReferenceNode' requires a valid reference node."
            )
        if references[only].parent is not None:
            raise RuntimeError(
                "'-orn/-onReferenceNode' requires a top-level reference node."
                f" '{only}' is from a referenced file."
            )
    command = flags.get("editCommand")
    if command is not None and command not in EDIT_COMMANDS.values():
        raise RuntimeError(f"referenceEdit: '{command}' is not a valid edit type.")
    words = strings(args)
    if not 0 < len(words) < 3:
        raise RuntimeError("Please specify a single node or file name.")
    known_file = named_reference(names, words[0])
    if known_file is not None:
        # A file stands for its reference node
        words[0] = known_file[0].node.name
    if flags.get("successfulEdits") and command is not None:
        nodes = [word.partition(".")[0] for word in words]
        if nodes[0] not in references and all(names.find(name) for name in nodes):
            _Undo(scene, names, wiring(), only).run(command, words)
    failed, successful = flags.get("failedEdits"), flags.get("successfulEdits")
    picked = set()
    for name, known in references.items():
        if failed if known.loaded is not None else successful:
            picked.add(name)
    if not picked:
        return
    targets = []
    local = []
    for target in words:
        node_name = target.partition(".")[0]
        found = [] if node_name in references else names.find(node_name)
        if found and not found[0][0].is_referenced:
            local.append(target)
        else:
            targets.append(target)
    if command in (None, "connectAttr", "disconnectAttr", "parent"):
        for target in local:
            if any(_waiting(scene, name, command, target, targets) for name in picked):
                # Maya then drops more than the connections of that plug
                raise NotImplementedError(f"referenceEdit of {target}, a local node")
    changed, loose, freed = _dropped(scene, picked, only, command, targets)
    if loose:
        _free_placeholders(names, wiring(), set(references), loose)
    for attribute, edits in changed:
        attribute._store(edits)
    for name, paths in freed.items():
        _free_children(scene, wiring(), scene.node(name), paths)


def _waiting(
    scene: Scene, name: str, command: str | None, local: str, targets: list[str]
) -> bool:
    """Whether a reference node holds edits that wait, of parents only those
    of a local node that the other targets leave."""
    edits = scene.node(name).attr("ed").value
    if not isinstance(edits, ReferenceEdits):
        return False
    for group_node, one in edits.all_edits():
        if command != "parent":
            return True
        if one.kind == 0 and _picked(one, group_node, [local]):
            if not _picked(one, group_node, targets):
                return True
    return False


class _Undo:
    """Undoes what the scene did to the nodes of a loaded reference its own
    file makes. Maya leaves those of nested references alone."""

    def __init__(
        self, scene: Scene, names: Names, wiring: Wiring, only: str | None
    ) -> None:
        self.scene = scene
        self.names = names
        self.wiring = wiring
        self.only = only
        # By reference node, the nodes its file has
        self.files: dict[int, dict[str, Node]] = {}

    def run(self, command: str, words: list[str]) -> None:
        node_name, dot, attribute = words[0].partition(".")
        node, _ = self.names.one(node_name)
        plug = None
        if dot:
            if node.attr(attribute).spec is None:
                return
            plug = node.attr(instanced(self.wiring.plug(words[0])))
            if plug._is_array():
                # An element of a multi needs its index
                return
        other = words[1] if len(words) > 1 else None
        if command == "connectAttr":
            self._disconnect(node, plug, other)
        elif not self._asked(node._reference):
            if command == "parent" and node.is_dag and self._under(node):
                # Maya puts it back under the parent it had before
                raise NotImplementedError(f"referenceEdit of {node.name}, moved")
        elif command == "setAttr":
            self._reset(node, plug)
        elif command == "disconnectAttr":
            self._join(node, plug, other)
        elif command == "parent":
            self._move(node, other)
        elif command == "addAttr":
            self._remove_added(node, plug)
        elif command == "deleteAttr":
            changes = node._changes
            if changes is not None and changes.removed:
                raise NotImplementedError(f"an attribute deleted from {node.name}")
        else:
            self._unlock(node, plug, command == "lock")

    def _asked(self, reference: Loaded | None) -> bool:
        if reference is None or reference.parent is not None:
            return False
        return self.only is None or reference.node.name == self.only

    def _under(self, node: Node) -> bool:
        return node.parent_name is not None and self._asked(
            None if node.parent is None else node.parent._reference
        )

    def _as_filed(self, node: Node) -> Node:
        """The node as its own file has it."""
        reference = node._reference
        assert reference is not None  # checked by the caller
        found = self.files.get(id(reference))
        if found is None:
            found = file_nodes(self.scene, reference)
            self.files[id(reference)] = found
        if node.uuid not in found:
            raise NotImplementedError(f"{node.name}, which its file lacks")
        return found[node.uuid]

    def _reset(self, node: Node, plug: Attribute | None) -> None:
        """Give the plugs of a node that were set the values its file has."""
        changes = node._changes
        if changes is None:
            return
        if plug is None and changes.aliased:
            raise NotImplementedError(f"the aliases of {node.name}")
        wanted = None if plug is None else _leaf_names(plug)
        kept: dict[str, bool] = {}
        gone = []
        for name, over in changes.values.items():
            leaves = _leaves(node.attr(name))
            out = []
            for leaf in leaves:
                if wanted is None or path_name(leaf._path) in wanted:
                    out.append(leaf)
            if not out:
                kept[name] = over
                continue
            gone += out
            for leaf in leaves:
                if leaf not in out:
                    kept[path_name(leaf._path)] = over
        values = []
        for leaf in gone:
            if leaf.locked:
                # Maya drops the edit and keeps the value for the session
                raise NotImplementedError(f"referenceEdit of {leaf}, locked")
            values.append(self._filed_value(leaf))
        for leaf, value in zip(gone, values):
            if value is None:
                self.scene._drop_records(node, leaf._exact_records())
            else:
                leaf._write(value)
        changes.values = kept

    def _filed_value(self, leaf: Attribute) -> Any:
        """The value of a plug in its file, None when it stores none."""
        filed = self._as_filed(leaf.node).attr(leaf.name)
        if filed.spec is not None:
            return filed.value
        # Added by the scene
        return leaf._default(leaf._path[-1][0]) if leaf._is_numeric() else None

    def _disconnect(
        self, node: Node, plug: Attribute | None, other: str | None
    ) -> None:
        """Remove the connections made from a plug, or into a node."""
        found = []
        for position, source, destination in self.wiring.entries(node):
            record = self.wiring.record(position)
            if record is None or self.scene._is_filed(record):
                continue
            if plug is None:
                if destination.node is not node:
                    continue
            elif source.node is not node:
                continue
            elif node.attr(instanced(source))._path != plug._path:
                continue
            elif other is not None:
                if not self.wiring.same(destination, self.wiring.plug(other)):
                    continue
            references = [source.node._reference, destination.node._reference]
            if not any(self._asked(reference) for reference in references):
                continue
            for reference in references:
                if reference is not None and reference.parent is not None:
                    raise NotImplementedError("referenceEdit of two references")
            found.append((position, source, destination))
        for position, source, destination in found:
            element = destination.node.attr(instanced(destination))
            changes = element.node._changed()
            # A value set stays, and Maya takes none from a curve
            held = is_a(source.node, "animCurve")
            before: dict[str, bool] = {}
            if changes is not None:
                name = path_name(element._path)
                if element.node._reference is not None:
                    for cut in element.node._reference.cuts:
                        if cut.destination is element.node:
                            end = element.node.attr(cut.destination_attribute)
                            if end._path == element._path:
                                # The value of the plug came with the cut
                                changes.values.setdefault(name, False)
                before = dict(changes.values)
                for changed in before:
                    held = held or name in _leaf_names(element.node.attr(changed))
            _unwire(self.scene, self.wiring, position, element, keep=not held)
            if changes is not None:
                changes.values = before

    def _join(self, node: Node, plug: Attribute | None, other: str | None) -> None:
        """Make the connections of the file into a plug or a node again."""
        reference = node._reference
        assert reference is not None  # checked by the caller
        found = []
        for cut in reference.cuts:
            if cut.destination is not node:
                continue
            destination = node.attr(cut.destination_attribute)
            if plug is not None and destination._path != plug._path:
                continue
            if other is not None:
                source = self.wiring.plug(other)
                wanted = source.node.attr(instanced(source))
                held = cut.source.attr(cut.source_attribute)
                if cut.source is not source.node or held._path != wanted._path:
                    continue
            if cut.next_available:
                raise NotImplementedError(f"the members of {node.name}")
            if not _drivers(self.wiring, destination):
                found.append(cut)
        if found:
            self._reset(node, plug)
        for cut in found:
            self.scene._join_again(reference, cut)

    def _move(self, node: Node, other: str | None) -> None:
        """Put a node back under the parent its file gives it."""
        if not node.is_dag:
            return
        if len(node.paths) > 1:
            raise NotImplementedError(f"referenceEdit of {node.name}, an instance")
        reference = node._reference
        assert reference is not None  # checked by the caller
        filed = self._as_filed(node)
        above = None
        if filed.parent_name is None:
            above = self.scene._group_of(reference.node)
        else:
            for one in reference.nodes:
                if filed.parent is not None and one.uuid == filed.parent.uuid:
                    above = one
        held = None if node.parent_name is None else node.parent
        if held is above:
            return
        if other is None or held is self.names.one(other)[0]:
            self.scene._reparent(node, above)

    def _remove_added(self, node: Node, plug: Attribute | None) -> None:
        changes = node._changes
        for long in [] if changes is None else list(changes.added):
            attribute = node.attr(long)
            if plug is None or plug._path == attribute._path:
                name = f"{self.names.name(node)}.{long}"
                delete_attr(self.scene, self.wiring, (name,), {})

    def _unlock(self, node: Node, plug: Attribute | None, locked: bool) -> None:
        """Lock or unlock the plugs that were unlocked or locked."""
        changes = node._changes
        if changes is None:
            return
        for name, state in list(changes.locks.items()):
            attribute = node.attr(name)
            if state is not locked or (
                plug is not None and plug._path != attribute._path
            ):
                continue
            filed = self._as_filed(node).attr(name)
            flags = None if filed.spec is None else filed._current_flags()
            attribute.locked = flags is not None and bool(flags.locked)
            changes.locks.pop(name, None)


def _leaf_names(attribute: Attribute) -> set[str]:
    return {path_name(leaf._path) for leaf in _leaves(attribute)}


def _leaves(attribute: Attribute) -> list[Attribute]:
    """The plugs of numbers of a compound, or the plug itself."""
    spec = attribute.spec
    if spec is None or not spec.children:
        return [attribute]
    found = []
    for child in spec.children:
        found += _leaves(_child(attribute, child))
    return found


def _ends(edit: ReferenceEdit) -> list[tuple[str, str | None]]:
    """The nodes an edit is about, each with its attribute if it names one."""
    if edit.kind == 0:
        return [(edit.strings[0], None), (edit.strings[1], None)]
    found: list[tuple[str, str | None]] = []
    for plug in edit.plugs:
        node, _, attribute = plug.partition(".")
        found.append((node, attribute))
    return found or [(edit.strings[0], edit.strings[1])]


def _named_by(target: str, node: str, attribute: str | None) -> bool:
    """Whether a name a command gives, of a node or a plug, by its path or
    the end of it, is that of a node of an edit."""
    wanted, dot, plug = target.partition(".")
    if dot and plug != attribute:
        return False
    if wanted.startswith("|"):
        return wanted == node
    return node.lstrip("|") == wanted or node.endswith("|" + wanted)


def _dropped(
    scene: Scene,
    holders: set[str],
    only: str | None,
    command: str | None,
    targets: list[str],
) -> tuple[list[tuple[Attribute, ReferenceEdits]], set[str], dict[str, set[str]]]:
    """Take the edits picked out of those the reference nodes `holders` hold.
    Returns the attributes to store again with their edits, the placeholders
    the connection edits taken went through, and by reference node what the
    parent edits taken move."""
    changed = []
    loose: set[str] = set()
    freed: dict[str, set[str]] = {}
    for name in sorted(holders):
        attribute = scene.node(name).attr("ed")
        edits = attribute.value
        if not isinstance(edits, ReferenceEdits):
            continue
        gone = False
        for section in edits.sections:
            for group_node, group in section:
                if only is not None and group_node != only:
                    continue
                kept = []
                for one in group:
                    wanted = command is None or EDIT_COMMANDS.get(one.kind) == command
                    if not (wanted and _picked(one, group_node, targets)):
                        kept.append(one)
                        continue
                    gone = True
                    loose.update(one.placeholders)
                    if one.kind == 0:
                        outside = name.rpartition(":")[0]
                        path = outward(one.strings[0], outside)
                        freed.setdefault(name, set()).add(path)
                group[:] = kept
        if gone:
            changed.append((attribute, edits))
    return changed, loose, freed


def _free_children(scene: Scene, wiring: Wiring, node: Node, paths: set[str]) -> None:
    """Put nodes under the foster parent of a reference under the world, the
    last first as Maya does."""
    foster = scene._foster_parent(node)
    if foster is None:
        return
    for child in reversed(list(scene._child_nodes(foster))):
        if child.path not in paths:
            continue
        name = _free_name(scene, child.name, True, None)
        if name != child.name:
            child.rename(name, shapes=not child._is_shape)
        scene._reparent(child, None)
        wiring.held.moved(child)


def _free_placeholders(
    names: Names, wiring: Wiring, references: set[str], loose: set[str]
) -> None:
    """The placeholders of the connections dropped lose what they held."""
    owners = {text.partition(".")[0] for text in loose}
    for name in sorted(owners & references):
        free_placeholders(names.scene, wiring, names.one(name)[0], loose)


def free_placeholders(
    scene: Scene, wiring: Wiring, node: Node, loose: set[str] | None
) -> None:
    """Break the connections of the placeholders of a reference node, those
    of the plugs `loose` names or all. The plugs they drove keep their
    value."""
    cut = []
    driven = []
    for position, source, destination in wiring.entries(node):
        held = False
        for plug in (source, destination):
            index = placeholder(plug.attribute)
            if plug.node is node and index is not None:
                name = f"{node.name}.placeHolderList[{index}]"
                held = held or loose is None or name in loose
        if held and wiring.record(position) is not None:
            cut.append(position)
            if destination.node is not node:
                driven.append(destination.node.attr(instanced(destination)))
    # Read before anything goes
    kept = [(element, _kept(wiring, element)) for element in driven]
    wiring.cut(cut)
    for element, value in kept:
        if value is not None and not _drivers(wiring, element):
            write_kept(element, value)
    lost = [element for element in driven if not element.node.is_referenced]
    drop_targets(scene, wiring, lost)


def _picked(edit: ReferenceEdit, group_node: str, targets: list[str]) -> bool:
    for target in targets:
        if target == group_node:
            return True
        for node, attribute in _ends(edit):
            if _named_by(target, node, attribute):
                return True
    return False
