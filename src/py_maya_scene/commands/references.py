"""Commands on references, `referenceQuery` and the reference flags of `file`."""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Any, Callable, List, Tuple

from ..binary.scene_chunks import ReferenceEdits
from .flags import check_flags, strings
from .nodes import long_name

if TYPE_CHECKING:
    from ..binary.scene_chunks import ReferenceEdit, ReferenceEdits
    from ..models.attribute import Attribute
    from ..models.reference import Reference
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names

_PLACEHOLDER = re.compile(r"(?:phl|placeHolderList)\[([0-9]+)\]")
# A string, or a number between spaces, in the arguments of a `setAttr` edit
_VALUE = re.compile(
    r'"[^"\\]*(?:\\.[^"\\]*)*"'
    r"|(?<=\s)-?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?(?=\s|$)"
)
# What an edit shows, its command then the nodes and the attributes it names
Shown = Tuple[str, List[str], List[str]]


def file_names(scene: Scene) -> list[tuple[Reference, str]]:
    """The references the file makes, each with its path as stored and the
    copy number Maya gives a file referenced before, as in `a.mb{1}`."""
    counts: dict[str, int] = {}
    found = []
    for reference in scene.references:
        count = counts.get(reference.path, 0)
        counts[reference.path] = count + 1
        copy = f"{{{count}}}" if count else ""
        found.append((reference, reference.path + copy))
    return found


def find_reference(scene: Scene, name: str) -> tuple[Reference, str]:
    """The reference a command names by its reference node or by its file,
    with the path of the file as stored and its copy number."""
    for reference, path in file_names(scene):
        if name in (reference.node, path, os.path.expandvars(path)):
            return reference, path
    raise RuntimeError(
        "Please specify a reference node, referenced file, or node from a "
        "referenced file."
    )


def _number(match: re.Match[str]) -> str:
    """A number as Maya shows it in an edit, with six decimals, and with six
    digits below one. The file stores it in full."""
    text = match[0]
    if text.startswith('"'):
        return text
    value = float(text)
    if abs(value) < 1:
        return f"{value:.6g}"
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _placeholders(
    names: Names, reference_node: str
) -> dict[tuple[str, str], tuple[str, bool]]:
    """What the file connects to each placeholder of the reference node, as
    edits name the plug, and whether it takes the next free element."""
    found = {}
    for connection in names.scene._links_naming([reference_node]):
        ends = (connection.source, connection.destination)
        for end, other in (ends, ends[::-1]):
            node_name, _, attribute = end.lstrip(":").partition(".")
            match = _PLACEHOLDER.fullmatch(attribute)
            if match is None:
                continue
            other_name, _, other_attribute = other.partition(".")
            named = names.find(other_name)
            if not named:
                continue
            node, path = named[0]
            shown = path if node.is_dag else node.name
            plug = f"{shown}.{long_name(node, other_attribute)}"
            found[(node_name, match[1])] = (plug, connection.next_available)
    return found


def _local(
    placeholders: dict[tuple[str, str], tuple[str, bool]], placeholder: str
) -> tuple[str, bool] | None:
    """What the file connects to a placeholder, None when nothing is."""
    node_name, _, attribute = placeholder.partition(".")
    match = _PLACEHOLDER.fullmatch(attribute)
    return placeholders.get((node_name, match[1] if match is not None else ""))


def _plugs(plugs: list[str]) -> tuple[list[str], list[str]]:
    """The nodes and the attributes of plugs."""
    nodes = []
    attributes = []
    for plug in plugs:
        node, _, attribute = plug.partition(".")
        nodes.append(node)
        attributes.append(attribute)
    return nodes, attributes


def _shown(
    edit: ReferenceEdit, placeholders: dict[tuple[str, str], tuple[str, bool]]
) -> Shown | None:
    """An edit as `referenceQuery` shows it. Maya shows none for a
    connection whose placeholder the file connects to nothing."""
    kind = edit.kind
    words = edit.strings
    if kind == 0:
        node, parent, flags = words
        return f'parent {flags}"{node}" "{parent}"', [node, parent], []
    if kind == 1:
        node, long, short, arguments = words
        command = f"addAttr -longName {long} -shortName {short}{arguments} {node}"
        return command, [node], [long]
    if kind == 2:
        node, attribute, arguments = words
        arguments = _VALUE.sub(_number, arguments)
        return f"setAttr {node}.{attribute}{arguments}", [node], [attribute]
    if kind == 3:
        source, destination, flags = words
        if flags:
            flags += " "
        nodes, attributes = _plugs([source, destination])
        command = f'disconnectAttr {flags}"{source}" "{destination}"'
        return command, nodes, attributes
    if kind == 4 and not words[2]:
        node, attribute, _ = words
        return f'deleteAttr "{node}.{attribute}"', [node], [attribute]
    if kind in (8, 9):
        node, attribute = words
        state = "on" if kind == 8 else "off"
        return f"setAttr {node}.{attribute} -lock {state} ", [node], [attribute]
    if kind != 5:
        raise NotImplementedError(f"a reference edit of kind {kind}")
    flags = ""
    if edit.side == 0 and not words[5]:
        source, destination = words[1:3]
    else:
        local = _local(placeholders, words[2])
        if local is None:
            return None
        if edit.side == 3:
            source, destination = words[1], local[0]
            if words[3]:
                flags += f' -referenceDest "{words[3]}"'
            if local[1]:
                flags += " -nextAvailable"
        elif edit.side == 4 and not words[3] and not local[1]:
            source, destination = local[0], words[1]
        else:
            raise NotImplementedError("a connection edit of this shape")
    nodes, attributes = _plugs([source, destination])
    return f'connectAttr "{source}" "{destination}"{flags}', nodes, attributes


# Reference edit kind > the command `referenceQuery -editCommand` names it by
_EDIT_COMMANDS = {
    0: "parent",
    1: "addAttr",
    2: "setAttr",
    3: "disconnectAttr",
    4: "deleteAttr",
    5: "connectAttr",
    8: "lock",
    9: "unlock",
}


def _edits(
    names: Names, reference: Reference, command: str | None
) -> list[tuple[str, Shown]]:
    """The edits the file holds for a reference, in file order, each with
    the command it is an edit of, those of `command` only when given."""
    placeholders = _placeholders(names, reference.node)
    found = []
    for node, record in names.scene._edit_records():
        edits = record.get_value() if node.name == reference.node else None
        if not isinstance(edits, ReferenceEdits):
            continue
        for section in edits.sections:
            for node, group in section:
                if node != reference.node:
                    # Edits on the references of the referenced file are
                    # those of reference nodes Maya has once it is loaded
                    continue
                for edit in group:
                    if command is not None and _EDIT_COMMANDS.get(edit.kind) != command:
                        continue
                    shown = _shown(edit, placeholders)
                    if shown is not None:
                        found.append((_EDIT_COMMANDS[edit.kind], shown))
    return found


def _ends(edit: ReferenceEdit) -> list[tuple[str, str | None]]:
    """The nodes an edit is about, each with its attribute if it names one."""
    texts = edit.strings
    if edit.kind == 0:
        return [(texts[0], None)]
    if edit.kind in (3, 5):
        plugs = texts[:2] if edit.kind == 3 else texts[1:2]
        if edit.kind == 5 and edit.side == 0:
            plugs = texts[1:3]
        found: list[tuple[str, str | None]] = []
        for plug in plugs:
            node, _, attribute = plug.partition(".")
            found.append((node, attribute))
        return found
    return [(texts[0], texts[1])]


def _named_by(target: str, node: str, attribute: str | None) -> bool:
    """Whether a name a command gives, of a node or a plug, by its path or
    the end of it, is that of a node of an edit."""
    wanted, dot, plug = target.partition(".")
    if dot and plug != attribute:
        return False
    if wanted.startswith("|"):
        return wanted == node
    return node.lstrip("|") == wanted or node.endswith("|" + wanted)


def reference_edit(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """`referenceEdit -removeEdits` drops the edits a file holds for a
    reference, those of a reference node, of a node or of a plug, of one
    `editCommand` or of all. A file's references are not loaded, and Maya
    then counts every edit as successful, so `successfulEdits` picks them
    and `failedEdits` none."""
    handled = (
        "removeEdits",
        "failedEdits",
        "successfulEdits",
        "editCommand",
        "onReferenceNode",
    )
    check_flags("referenceEdit", flags, handled)
    if not flags.get("removeEdits"):
        raise NotImplementedError(f"referenceEdit with {sorted(flags)}")
    scene = names.scene
    references = {reference.node for reference, _ in file_names(scene)}
    only = flags.get("onReferenceNode")
    if only is not None and only not in references:
        raise RuntimeError("'-orn/-onReferenceNode' requires a valid reference node.")
    command = flags.get("editCommand")
    known = set(_EDIT_COMMANDS.values()) - {"lock", "unlock"}
    if command is not None and command not in known:
        raise NotImplementedError(f"referenceEdit -editCommand {command}")
    targets = []
    for target in strings(args):
        node_name = target.partition(".")[0]
        if node_name not in references and names.find(node_name):
            if command in (None, "connectAttr", "disconnectAttr"):
                # Maya then drops more than the connections of that plug
                raise NotImplementedError(f"referenceEdit of {target}, a local node")
            continue
        targets.append(target)
    if not flags.get("successfulEdits"):
        return
    changed, loose = _dropped(scene, only, command, targets)
    if loose:
        _free_placeholders(names, wiring(), references, loose)
    for attribute, edits in changed:
        attribute._store(edits)


def _dropped(
    scene: Scene, only: str | None, command: str | None, targets: list[str]
) -> tuple[list[tuple[Attribute, ReferenceEdits]], set[str]]:
    """Take the edits picked out of the edits of the scene. Returns the
    attributes to store again with their edits, and the placeholders the
    connection edits taken went through."""
    changed = []
    loose: set[str] = set()
    for attribute, edits in scene.reference_edits():
        gone = False
        for section in edits.sections:
            for group_node, group in section:
                if only is not None and group_node != only:
                    continue
                kept = []
                for one in group:
                    wanted = command is None or _EDIT_COMMANDS.get(one.kind) == command
                    if not (wanted and _picked(one, group_node, targets)):
                        kept.append(one)
                        continue
                    gone = True
                    if one.kind == 5:
                        held = one.strings[3:5] if one.side == 0 else one.strings[2:3]
                        loose.update(held)
                group[:] = kept
        if gone:
            changed.append((attribute, edits))
    return changed, loose


def _free_placeholders(
    names: Names, wiring: Wiring, references: set[str], loose: set[str]
) -> None:
    """The placeholders of the connections dropped lose what they held."""
    records = []
    owners = {text.partition(".")[0] for text in loose}
    for name in sorted(owners & references):
        node, _ = names.one(name)
        for position, source, destination in list(wiring.entries(node)):
            held = False
            for plug in (source, destination):
                match = _PLACEHOLDER.fullmatch(plug.attribute)
                if plug.node is node and match is not None:
                    held = held or f"{name}.placeHolderList[{match[1]}]" in loose
            record = wiring.record(position)
            if held and record is not None:
                records.append(record)
                wiring.drop(position)
    if records:
        names.scene._disconnect_all(records)


def _picked(edit: ReferenceEdit, group_node: str, targets: list[str]) -> bool:
    for target in targets:
        if target == group_node:
            return True
        for node, attribute in _ends(edit):
            if _named_by(target, node, attribute):
                return True
    return False


_QUERY_FLAGS = (
    "filename",
    "unresolvedName",
    "withoutCopyNumber",
    "shortName",
    "referenceNode",
    "namespace",
    "parent",
    "child",
    "isLoaded",
    "nodes",
    "isNodeReferenced",
    "editStrings",
    "showDagPath",
    "editNodes",
    "editAttrs",
    "editCommand",
    "failedEdits",
    "successfulEdits",
    "topReference",
    "dagPath",
)


def reference_query(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("referenceQuery", flags, _QUERY_FLAGS)
    (name,) = strings(args)
    if flags.get("isNodeReferenced"):
        names.one(name)
        # A file holds its own nodes, those of a reference are in its file
        return False
    if flags.get("dagPath") and not flags.get("nodes"):
        raise RuntimeError(
            "The 'dp/dagPath' flag cannot be used without the 'n/nodes' flag."
        )
    reference, path = find_reference(names.scene, name)
    if flags.get("filename"):
        if flags.get("withoutCopyNumber"):
            path = reference.path
        if not flags.get("unresolvedName"):
            path = os.path.expandvars(path)
        if flags.get("shortName"):
            path = re.split(r"[/\\]", path)[-1]
        return path
    if flags.get("referenceNode"):
        if flags.get("parent") or flags.get("child"):
            # The file makes the reference, and Maya knows the references of
            # a referenced file once it is loaded
            return None
        # Also the top reference, which the file makes
        return reference.node
    if flags.get("namespace"):
        if not reference.prefixed:
            # The namespace exists once the reference is loaded
            raise RuntimeError("Cannot find the associated namespace.")
        return ":"
    if flags.get("isLoaded"):
        return False
    if flags.get("nodes"):
        return None
    listed: list[str] = []
    # While the reference is not loaded Maya gives every edit as failed and
    # as successful, so `failedEdits` and `successfulEdits` keep them all
    asked = flags.get("editCommand")
    for _, (command, nodes, attributes) in _edits(names, reference, asked):
        if flags.get("editStrings"):
            listed.append(command)
        elif flags.get("editNodes"):
            listed += nodes
        elif flags.get("editAttrs"):
            listed += attributes
        else:
            raise NotImplementedError("referenceQuery with none of its handled flags")
    return listed
