"""Commands on references, `referenceQuery` and the reference flags of `file`."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, List, NamedTuple, Tuple

from ..binary.scene_chunks import NAMESPACE, ReferenceChunk, ReferenceEdits
from ..dag_paths import last_name, path_parts
from ..models.loaded import Loaded, Told, inward, outward
from ..models.loading import expanded, placeholder
from ..models.name_index import joined
from ..models.node import Node
from ..models.reference_saving import edit_path, live_edits
from ..storage.base import MAYA_FILE_TYPES
from .components import is_component
from .flags import check_flags, several, single, strings
from .names import parses
from .nodes import has_attribute, is_pattern, long_name

if TYPE_CHECKING:
    from ..binary.scene_chunks import ReferenceEdit
    from ..models.scene import Scene
    from .names import Names

# A string, or a number between spaces, in the arguments of a `setAttr` edit
_VALUE = re.compile(
    r'"[^"\\]*(?:\\.[^"\\]*)*"'
    r"|(?<=\s)-?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?(?=\s|$)"
)
# What an edit shows, its command then the nodes and the attributes it names
Shown = Tuple[str, List[str], List[str]]
# An edit with the namespace its names are relative to
Placed = Tuple[Told, str]
_NOT_FOUND = (
    "Please specify a reference node, referenced file, or node from a referenced file."
)


class Known(NamedTuple):
    """A reference of the scene or of a file it loads. `value` is what the
    file that makes it says, `loaded` its nodes, None while it is unloaded,
    and `parent` the reference of the file that makes it."""

    node: Node
    value: ReferenceChunk
    loaded: Loaded | None
    parent: Loaded | None

    @property
    def space(self) -> str:
        """The namespace its edits name nodes from."""
        above = "" if self.parent is None else self.parent.space
        return joined(above, self.value.node.lstrip(":").rpartition(":")[0])

    @property
    def namespace(self) -> str:
        """The namespace of its nodes, empty for the root one."""
        if self.value.flag != NAMESPACE:
            return self.space
        return joined(self.space, self.value.namespace.strip(":"))


def absolute(path: str) -> str:
    """The path from the drive, one with a variable stays."""
    if "$" in path or os.path.isabs(path):
        return path
    return os.path.abspath(path).replace("\\", "/")


def maya_type(path: str) -> str | None:
    """The type of a Maya file by its extension."""
    return MAYA_FILE_TYPES.get(os.path.splitext(path)[1].lower())


def all_references(names: Names) -> list[Known]:
    """The references the scene makes, then those of the files it loads."""
    scene = names.scene
    held = {id(top.node): top for top in scene._loaded}
    found = []
    tops = []
    for reference in scene.references:
        node = scene._find(reference.node.lstrip(":"))
        if node is None:
            continue
        loaded = held.get(id(node))
        found.append(Known(node, reference._record.value(), loaded, None))
        if loaded is not None:
            tops.append(loaded)
    for top in tops:
        for one in top.family():
            for value, node in one.made:
                found.append(Known(node, value, one.child(node), one))
    return found


def _copy_numbers(names: Names, references: list[Known]) -> list[int]:
    """The copy number of each reference. Maya gives one the first number no
    other reference of its file has, and it keeps it for the session."""
    held = names.copies
    names.copies = {}
    used: dict[str, set[int]] = {}
    for known in references:
        entry = held.get(id(known.node))
        if entry is not None and entry[0] is known.node:
            # One given another file frees its number once that is loaded
            used.setdefault(entry[1], set()).add(entry[2])
            if entry[1] == known.value.path:
                names.copies[id(known.node)] = entry
    found = []
    for known in references:
        entry = names.copies.get(id(known.node))
        if entry is None:
            path = known.value.path
            taken = used.setdefault(path, set())
            number = 0
            while number in taken:
                number += 1
            taken.add(number)
            entry = names.copies[id(known.node)] = (known.node, path, number)
        found.append(entry[2])
    return found


def file_names(names: Names) -> list[tuple[Known, str]]:
    """Every reference with its path as stored and the copy number Maya
    gives a file referenced before, as in `a.mb{1}`."""
    references = all_references(names)
    found = []
    for known, number in zip(references, _copy_numbers(names, references)):
        copy = f"{{{number}}}" if number else ""
        found.append((known, known.value.path + copy))
    return found


def shown_file(known: Known, path: str) -> str:
    """The file Maya shows for a path of `file_names`, the one that is loaded
    when it is not the one the path gives."""
    stored = known.value.path
    if known.loaded is not None:
        file = known.loaded.file
        if file != Path(expanded(stored)):
            return file.as_posix() + path[len(stored) :]
    return expanded(path)


def named_reference(
    names: Names, name: str, listed: list[tuple[Known, str]] | None = None
) -> tuple[Known, str] | None:
    """The reference of a reference node or of a file, with the path of the
    file as stored and its copy number. `listed` is what `file_names` gave."""
    if listed is None:
        listed = file_names(names)
    for known, path in listed:
        if name == known.node.name:
            return known, path
    file = expanded(name)
    for known, path in listed:
        if file == shown_file(known, path):
            return known, path
    return None


def find_reference(
    names: Names, name: str, listed: list[tuple[Known, str]] | None = None
) -> tuple[Known, str]:
    """The reference a command names by its reference node, by its file or
    by one of its nodes, with its path."""
    if listed is None:
        listed = file_names(names)
    found = named_reference(names, name, listed)
    if found is None:
        node = _node_asked(names, name)
        if node is None:
            raise RuntimeError(_NOT_FOUND)
        if node.type == "reference":
            raise RuntimeError(
                f"Reference node '{name}' is not associated with a reference file."
            )
        for one in listed:
            if node._reference is not None and one[0].node is node._reference.node:
                found = one
        if found is None:
            raise RuntimeError(
                f"Node '{names.name(node)}' is not from a referenced file."
            )
    return found


def _node_asked(names: Names, name: str) -> Node | None:
    """The node of a name, of a plug or of a component."""
    word, _, attribute = name.partition(".")
    if not parses(word) or is_pattern(word):
        return None
    found = names.find(word)
    if len(found) != 1:
        return None
    if (
        attribute
        and not is_component(names, name)
        and not has_attribute(found[0][0], attribute)
    ):
        return None
    return found[0][0]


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


def _held(names: Names, holder: Known) -> dict[int, tuple[Node, str, bool]]:
    """What the placeholders of a reference node are connected to, a node
    and its plug as edits name it, and whether that is the next free one of
    a multi."""
    found = {}
    scene = names.scene
    for index, record, other in scene._placeholder_links(holder.node):
        name, _, attribute = other.partition(".")
        named = names.find(name)
        if not named:
            continue
        node, path = named[0]
        shown = inward(path if node.is_dag else node.name, holder.space)
        plug = f"{shown}.{long_name(node, attribute)}"
        found[index] = (node, plug, record.next_available)
    return found


def _joins_a_node_of(
    names: Names, holder: Known, edit: ReferenceEdit, about: Loaded
) -> bool:
    """Whether an edit puts a node under another, or connects or disconnects
    two, one of them of `about`."""
    for word in edit.strings[:2] if edit.kind == 0 else edit.plugs:
        path = word.partition(".")[0]
        for node, _ in names.find(outward(last_name(path), holder.space)):
            if node._reference is about:
                return True
    return False


def _stored_edits(
    names: Names, holder: Known, node: Node, about: Loaded | None = None
) -> list[Told]:
    """The edits of a reference that wait in the node of `holder`, itself
    or the reference of a file above it. With `about`, those that join a node
    of that loaded reference, from it or from one under it."""
    edits = holder.node.attr("ed").value
    if not isinstance(edits, ReferenceEdits):
        return []
    owner = inward(node.name, holder.space)
    held = _held(names, holder)
    found = []
    for group_node, edit in edits.all_edits():
        if group_node != owner and (about is None or holder.node is not node):
            continue
        other = None
        next_available = False
        if edit.kind == 5 and edit.side:
            index = placeholder(edit.placeholders[0].partition(".")[2])
            end = None if index is None else held.get(index)
            if end is None:
                # Maya shows none the file connects to nothing
                continue
            _, other, next_available = end
            if about is not None and end[0]._reference is not about:
                continue
        elif about and not _joins_a_node_of(names, holder, edit, about):
            continue
        found.append(Told(edit, other, next_available, holder=holder.node))
    return found


# Edit kind > the strings that Maya tells the present place of
_PLACED = {0: (1,), 3: (0, 1), 5: ()}


def _placed(scene: Scene, told: Told, space: str, about: Loaded) -> Told:
    """An edit `about` a reference that a referenced file made, its nodes in
    the namespace `space`, with the nodes under what the scene has put them under. Maya
    leaves the node an edit moves and the ends that are named in a connection
    as the file says."""
    edit = told.edit
    outside = joined(space, told.outside or "")
    strings = list(edit.strings)
    for position in _PLACED.get(edit.kind, (0,)):
        if not strings[position].startswith("|"):
            continue
        first = path_parts(strings[position].partition(".")[0])[2]
        node = scene._known(outward(first, outside))
        if node is not None and node.parent is not None:
            above = inward(edit_path(scene, node.parent, about), outside)
            strings[position] = above + strings[position]
    other = told.other
    if told.joined is not None and other is not None:
        other = f"{inward(told.joined.path, outside)}.{other.partition('.')[2]}"
    placed = edit._replace(strings=strings)
    return told._replace(edit=placed, other=other, named=edit.strings)


def _plugs(plugs: list[str]) -> tuple[list[str], list[str]]:
    """The nodes and the attributes of plugs."""
    nodes = []
    attributes = []
    for plug in plugs:
        node, _, attribute = plug.partition(".")
        nodes.append(node)
        attributes.append(attribute)
    return nodes, attributes


def _worded(told: Told, flags: dict[str, Any]) -> Told:
    """An edit with its nodes named without their path, with `showDagPath`
    off, and without their namespace, with `showNamespace` off."""
    short = flags.get("showDagPath") is False
    bare = flags.get("showNamespace") is False
    if not short and not bare:
        return told

    def said(word: str) -> str:
        path, dot, attribute = word.partition(".")
        if short:
            path = last_name(path)
        if bare:
            path = re.sub(r"[^|:]*:", "", path)
        return f"{path}{dot}{attribute}"

    edit = told.edit
    strings = list(edit.strings)
    count = {0: 2, 3: 2, 5: 3 if edit.side == 0 else 2}.get(edit.kind, 1)
    for position in range(count):
        strings[position] = said(strings[position])
    named = None if told.named is None else [said(word) for word in told.named]
    other = None if told.other is None else said(told.other)
    return told._replace(edit=edit._replace(strings=strings), named=named, other=other)


def _shown(told: Told) -> Shown:
    """An edit as `referenceQuery` shows it. The nodes are those a
    referenced file names."""
    edit = told.edit
    kind = edit.kind
    words = edit.strings
    named = told.named or words
    if kind == 0:
        node, parent, flags = words
        return f'parent {flags}"{node}" "{parent}"', list(named[:2]), []
    if kind == 1:
        node, long, short, arguments = words
        if arguments.startswith(" -e "):
            node = f"{node}.{long}"
        command = f"addAttr -longName {long} -shortName {short}{arguments} {node}"
        return command, [named[0]], [long]
    if kind == 2:
        node, attribute, arguments = words
        arguments = _VALUE.sub(_number, arguments)
        return f"setAttr {node}.{attribute}{arguments}", [named[0]], [attribute]
    if kind == 3:
        source, destination, flags = words
        if flags:
            flags += " "
        nodes, attributes = _plugs(list(named[:2]))
        command = f'disconnectAttr {flags}"{source}" "{destination}"'
        return command, nodes, attributes
    if kind == 4 and not words[2]:
        node, attribute, _ = words
        return f'deleteAttr "{node}.{attribute}"', [named[0]], [attribute]
    if kind in (8, 9):
        node, attribute = words
        state = "on" if kind == 8 else "off"
        return f"setAttr {node}.{attribute} -lock {state} ", [named[0]], [attribute]
    if kind != 5:
        raise NotImplementedError(f"a reference edit of kind {kind}")
    flags = f' -referenceDest "{words[-1]}"' if words[-1] else ""
    if edit.side == 0:
        source, destination = edit.plugs
    elif told.other is None:
        # The scene lacks the other node
        source, destination = words[1:3]
    else:
        ends = (edit.plugs[0], told.other)
        source, destination = ends if edit.side in (1, 3) else ends[::-1]
    if told.next_available:
        flags += " -nextAvailable"
    if told.locked:
        flags += " -lock on"
    nodes, attributes = _plugs([source, destination])
    return f'connectAttr "{source}" "{destination}"{flags}', nodes, attributes


# Reference edit kind > the command `referenceQuery -editCommand` names it by
EDIT_COMMANDS = {
    0: "parent",
    1: "addAttr",
    2: "setAttr",
    3: "disconnectAttr",
    4: "deleteAttr",
    5: "connectAttr",
    8: "lock",
    9: "unlock",
}


def _holders(known: Known) -> list[Known]:
    """The references whose node may hold edits of one, itself and those of
    the files above it."""
    found = [known]
    above = known.parent
    while above is not None:
        found.append(Known(above.node, above.value, above, above.parent))
        above = above.parent
    return found


def _told_below(names: Names, maker: Loaded, about: Loaded) -> list[Told]:
    """The edits about the nodes of a loaded reference that join those of the
    references `maker` makes, those that wait too."""
    found = []
    for value, node in maker.made:
        child = maker.child(node)
        if child is None:
            first, *others = _holders(Known(node, value, None, maker))
            for holder in [*others, first]:
                found += _stored_edits(names, holder, node, about)
            continue
        if maker is about:
            for one in child.told_above:
                found.append(_placed(names.scene, one, about.space, about))
        found += _told_below(names, child, about)
    return found


def _edits(names: Names, known: Known, flags: dict[str, Any]) -> list[Placed]:
    """The edits of a reference, those of the files that lead to it before
    those of the scene. While the reference is not loaded Maya gives every
    edit as failed and as successful."""
    found: list[Placed] = []
    loaded = known.loaded
    if loaded is not None and flags.get("successfulEdits", True):
        # Those of its own file, about the references under it, come last
        maker = loaded.parent
        for one_file in loaded.told:
            space = "" if maker is None else maker.space
            for one in one_file:
                found.append((_placed(names.scene, one, space, loaded), space))
            maker = None if maker is None else maker.parent
        for one in _told_below(names, loaded, loaded):
            found.append((one, loaded.space))
        for one in live_edits(names.scene, loaded):
            found.append((one, ""))
    if loaded is None or flags.get("failedEdits"):
        for holder in _holders(known):
            for one in _stored_edits(names, holder, known.node):
                found.append((one, holder.space))
    return found


def _names_node(names: Names, placed: Placed, node: Node) -> bool:
    """Whether an edit names a node."""
    told, space = placed
    for path in _shown(told)[1]:
        for one, _ in names.find(outward(last_name(path), space)):
            if one is node:
                return True
    return False


def _edits_asked(names: Names, name: str, flags: dict[str, Any]) -> list[Shown]:
    """The edits of a reference, or those that name the node given. With
    `editCommand` the ones of that command, with `onReferenceNode` the ones
    that reference node holds, with `topReference` the one at the top."""
    listed = file_names(names)
    held = flags.get("onReferenceNode")
    holder = None
    if held is not None:
        for known, _ in listed:
            if known.node.name == held:
                holder = known.node
        if holder is None:
            raise RuntimeError("'orn/onReferenceNode' requires a valid reference node.")
    found = named_reference(names, name, listed)
    node = None if found is not None else _node_asked(names, name)
    if found is not None:
        asked = [found[0]]
    elif node is None or node.type == "reference":
        asked = [find_reference(names, name, listed)[0]]
    elif node._reference is not None:
        asked = [one for one, _ in listed if one.node is node._reference.node]
    else:
        asked = [one for one, _ in listed]
    if flags.get("topReference") and len(asked) == 1:
        above = asked[0].parent
        holder = asked[0].node if above is None else above.top.node
    command = flags.get("editCommand")
    shown = []
    for known in asked:
        for placed in _edits(names, known, flags):
            told = placed[0]
            if holder is not None and told.holder is not holder:
                continue
            if command is not None and EDIT_COMMANDS.get(told.edit.kind) != command:
                continue
            if node is None or _names_node(names, placed, node):
                shown.append(_shown(_worded(told, flags)))
    return shown


_QUERY_FLAGS = (
    "filename",
    "unresolvedName",
    "withoutCopyNumber",
    "shortName",
    "referenceNode",
    "namespace",
    "parentNamespace",
    "parent",
    "child",
    "isLoaded",
    "nodes",
    "isNodeReferenced",
    "editStrings",
    "showDagPath",
    "showNamespace",
    "showFullPath",
    "onReferenceNode",
    "editNodes",
    "editAttrs",
    "editCommand",
    "failedEdits",
    "successfulEdits",
    "topReference",
    "dagPath",
)


def _related(
    listed: list[tuple[Known, str]], known: Known, flags: dict[str, Any]
) -> list[tuple[Known, str]]:
    """The references asked about, that of the file that makes this one with
    `parent`, those its file makes with `child`, else itself."""
    if flags.get("child"):
        made = known.loaded.made if known.loaded is not None else []
        wanted = [node for _, node in made]
    elif flags.get("parent"):
        wanted = [] if known.parent is None else [known.parent.node]
    else:
        wanted = [known.node]
    found = []
    for node in wanted:
        found += [one for one in listed if one[0].node is node]
    return found


def _path_text(path: str, flags: dict[str, Any]) -> str:
    """The path of a reference as its flags ask it."""
    if flags.get("withoutCopyNumber"):
        path = re.sub(r"\{[0-9]+\}$", "", path)
    if flags.get("shortName"):
        path = re.split(r"[/\\]", path)[-1]
    return path


_EDIT_FLAGS = ("editStrings", "editNodes", "editAttrs")
_ASKING = (
    "filename",
    "parentNamespace",
    "namespace",
    "referenceNode",
    "isLoaded",
    "isNodeReferenced",
    "nodes",
    *_EDIT_FLAGS,
)
_RELATIVES = ("parent", "child", "topReference")
_PATH_FLAGS = ("shortName", "unresolvedName", "withoutCopyNumber")


def _check_query(flags: dict[str, Any]) -> None:
    """Raise Maya's error for flags that do not go together."""
    asked = [flag for flag in _ASKING if flags.get(flag)]
    if not asked:
        raise RuntimeError(
            "One of these flags must be used: 'f/filename', 'pns/parentNamespace', "
            "'rfn/referenceNode', 'il/isLoaded', 'inr/isNodeReferenced', 'n/nodes', "
            "'es/editStrings', 'en/editNodes', and 'ea/editAttrs'."
        )
    if len(asked) > 1 and asked != ["editNodes", "editAttrs"]:
        raise RuntimeError(
            "These flags are mutually exclusive (except for 'ea/editAttrs' and "
            "'en/editNodes' which may be used together): 'f/filename', "
            "'rfn/referenceNode', 'inr/isNodeReferenced', 'n/nodes', 'es/editStrings', "
            "'en/editNodes', and 'ea/editAttrs'."
        )
    main = asked[0]
    relatives = [flag for flag in _RELATIVES if flags.get(flag)]
    if relatives and main in ("isNodeReferenced", "nodes", "isLoaded"):
        raise RuntimeError(
            "These flags cannot be used with the 'inr/isNodeReferenced' and 'n/nodes' "
            "and 'il/isLoaded' flags: 'p/parent', 'ch/child' and 'tr/topReference'."
        )
    if main == "filename" and flags.get("topReference"):
        raise RuntimeError(
            "The 'tr/topReference' flag can not be used with the 'f/filename' flag."
        )
    if len(relatives) > 1:
        raise RuntimeError(
            "The 'p/parent', 'ch/child' and 'tr/topReference' flags can not be used "
            "together."
        )
    if flags.get("dagPath") and main != "nodes":
        raise RuntimeError(
            "The 'dp/dagPath' flag cannot be used without the 'n/nodes' flag."
        )
    if any(flags.get(flag) for flag in _PATH_FLAGS):
        if main not in ("filename", "namespace", "parentNamespace"):
            raise RuntimeError(
                "These flags cannot be used without the 'f/filename' flag: "
                "'shn/shortName', 'un/unresolvedName', 'wcn/withoutCopyNumber'."
            )
    if main not in _EDIT_FLAGS and flags.get("editCommand") is not None:
        raise RuntimeError(
            "The 'ec/editCommand' flag must be used with one of the following flags: "
            "'es/editStrings', 'en/editNodes', or 'ea/editAttrs'."
        )


def _one_given(flags: dict[str, Any], flag: str, error: str) -> str | None:
    """The value of a flag that may come several times, given once."""
    given = several(flags.get(flag))
    if len(given) > 1:
        raise RuntimeError(error)
    return given[0] if given else None


def is_node_referenced(
    names: Names, args: tuple[Any, ...], flags: dict[str, Any]
) -> bool | None:
    """What `reference -isNodeReferenced` answers, for the last node named."""
    check_flags("reference", flags, ("query", "isNodeReferenced"))
    if not flags.get("isNodeReferenced"):
        raise NotImplementedError(f"reference with {sorted(flags)}")
    answer = None
    for word in strings(args):
        name, _, attribute = word.partition(".")
        for node, _ in names.pick(name):
            if attribute and not is_component(names, word):
                if not has_attribute(node, attribute):
                    raise ValueError(f"No object matches name: {word}")
            answer = node.is_referenced
    return answer


def reference_query(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("referenceQuery", flags, _QUERY_FLAGS)
    if len(strings(args)) > 1:
        raise RuntimeError("Please specify a single node or file name.")
    _check_query(flags)
    if not strings(args):
        raise RuntimeError(
            "Please specify a reference node, referenced file, or node from a "
            "referenced file."
        )
    name = single("referenceQuery", args)
    if flags.get("isNodeReferenced"):
        node = _node_asked(names, name)
        if node is None:
            raise RuntimeError(f"No object matches name: {name}")
        return node.is_referenced
    if any(flags.get(flag) for flag in _EDIT_FLAGS):
        return _edits_told(names, name, flags)
    listed = file_names(names)
    known, _ = find_reference(names, name, listed)
    if flags.get("filename"):
        related = _related(listed, known, flags)
        if flags.get("parent") and not related:
            # The scene makes a top reference
            scene_path = names.scene.path
            if scene_path is None:
                raise NotImplementedError("referenceQuery -parent of an unsaved scene")
            return _path_text(scene_path.resolve().as_posix(), flags)
        paths = []
        for one, path in related:
            if not flags.get("unresolvedName"):
                path = shown_file(one, path)
            paths.append(_path_text(path, flags))
        if flags.get("child"):
            return paths or None
        return paths[0]
    if flags.get("referenceNode"):
        if flags.get("topReference"):
            return (
                known.node.name if known.parent is None else known.parent.top.node.name
            )
        nodes = [one.node.name for one, _ in _related(listed, known, flags)]
        if flags.get("child"):
            return nodes or None
        return nodes[0] if nodes else None
    if flags.get("namespace"):
        if flags.get("parent"):
            if known.parent is None:
                raise RuntimeError("Cannot find the associated namespace.")
            space = known.parent.space
            return space.rpartition(":")[2] if flags.get("shortName") else f":{space}"
        if flags.get("child") or flags.get("topReference"):
            raise NotImplementedError("referenceQuery -namespace of another reference")
        space = known.namespace
        if known.loaded is None and known.value.flag == NAMESPACE:
            # The namespace exists once the reference was loaded or made
            if not names.scene._names().is_space(space):
                raise RuntimeError("Cannot find the associated namespace.")
        return space.rpartition(":")[2] if flags.get("shortName") else f":{space}"
    if flags.get("parentNamespace"):
        return [known.space]
    if flags.get("isLoaded"):
        return known.loaded is not None
    if known.loaded is None:
        return None
    nodes = []
    for node in known.loaded.nodes:
        # Maya spells out the paths of instances only
        spelled = flags.get("dagPath") and len(node.paths) > 1
        nodes.append(node.path if spelled else node.name)
    return nodes


def _edits_told(names: Names, name: str, flags: dict[str, Any]) -> list[str]:
    """The commands of edits, the nodes they name, their attributes, or both
    as plugs."""
    command = _one_given(
        flags,
        "editCommand",
        "referenceQuery: Only one editCommand option can be provided.",
    )
    if command is not None and command not in EDIT_COMMANDS.values():
        raise RuntimeError(f"referenceQuery: '{command}' is not a valid edit type.")
    holder = _one_given(
        flags,
        "onReferenceNode",
        "'orn/onReferenceNode' can only be specified once with the referenceQuery "
        "command",
    )
    flags = dict(flags, editCommand=command, onReferenceNode=holder)
    told = []
    for text, edited, attributes in _edits_asked(names, name, flags):
        if flags.get("editStrings"):
            told.append(text)
        elif not flags.get("editAttrs"):
            told += edited
        elif not flags.get("editNodes"):
            told += attributes
        elif attributes:
            told += [".".join(plug) for plug in zip(edited, attributes)]
        else:
            told += edited
    return told
