"""`filePathEditor`, the files a scene reads and the folders they are in.
Maya knows the paths of `file`, `audio` and `imagePlane` nodes and of
references, and the types plugins add, which are not listed here."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Callable, NamedTuple

from .attributes import locked
from .edits import set_attr
from .flags import check_flags, strings
from .references import reference_query

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

# The attribute that holds the path, by node type
_PATHS = {"audio": "filename", "file": "fileTextureName", "imagePlane": "imageName"}
_TYPES = ["audio.filename", "file", "imagePlane.imageName", "reference"]
# Those Arnold adds
_ARNOLD_PATHS = {
    "aiImage": "filename",
    "aiPhotometricLight": "aiFilename",
    "aiStandIn": "dso",
    "aiVolume": "filename",
}


class _File(NamedTuple):
    """A file, by its folder and its name, and what reads it, a plug or a
    reference node."""

    folder: str
    name: str
    word: str


def _paths(names: Names) -> dict[str, str]:
    """The attribute that holds the path of each node type Maya knows with the
    plugins the scene requires."""
    if any(plugin.name == "mtoa" for plugin in names.scene.plugins):
        return {**_ARNOLD_PATHS, **_PATHS}
    return _PATHS


def _files(names: Names) -> list[_File]:
    found = []
    paths = _paths(names)
    for node in names.scene._nodes:
        if node.type == "reference":
            path = _referenced(names, node)
            word = names.name(node)
        elif node.type in paths:
            path = str(node.attr(paths[node.type]).value or "")
            word = f"{names.name(node)}.{paths[node.type]}"
        else:
            continue
        if not path:
            continue
        path = _tidy(path)
        folder, _, last = path.rpartition("/")
        whole = re.match(r"[A-Za-z]:/|/|[a-z]+:/", path) or node.type == "reference"
        if not last or not whole:
            # Maya looks for it in the project of its session
            raise NotImplementedError(f"the folder of {word}, {path}")
        found.append(_File(folder, last, word))
    return found


def _referenced(names: Names, node: Node) -> str:
    """The file of a reference node, nothing for the one all scenes have."""
    leaf = node.name.rpartition(":")[2]
    if leaf in ("sharedReferenceNode", "_UNKNOWN_REF_NODE_"):
        return ""
    flags = {"filename": True, "withoutCopyNumber": True}
    return str(reference_query(names, (names.name(node),), flags))


def _tidy(path: str) -> str:
    """A path as Maya splits it, slashes alone except those that start it."""
    path = path.replace("\\", "/")
    return path[:1] + re.sub(r"/+", "/", path[1:])


def file_path_editor(
    names: Names,
    wiring: Wiring,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    repath: Callable[[str, str], None],
) -> Any:
    """The folders with `listDirectories`, the files of one with `listFiles`,
    or with `replaceString` change the first text found in paths to the
    second one, with single slashes and none at the end. `repath` gives a
    reference another file."""
    if flags.get("query"):
        return _query(names, flags)
    check_flags("filePathEditor", flags, ("refresh", "replaceString"))
    if "replaceString" not in flags:
        # The files are read again each time they are asked
        return None
    words = strings(args)
    if not words:
        raise RuntimeError("filePathEditor: Maya object required, but not provided.")
    pair = flags["replaceString"]
    if isinstance(pair, str) or len(pair) != 2:
        raise TypeError("Invalid arguments for flag 'replaceString'.")
    old, new = str(pair[0]), str(pair[1])
    found = False
    changes = []
    for word in words:
        # Refused before a path changes
        path = _path_of(names, wiring, word)
        if not old or old not in path:
            continue
        found = True
        changed = _tidy(path.replace(old, new, 1)).rstrip("/")
        if changed == _tidy(path):
            continue
        if not re.match(r"/|[A-Za-z]:/", changed):
            # Maya puts it in the folder of the project
            raise NotImplementedError(f"filePathEditor of the relative path {path}")
        changes.append((word, changed))
    for word, path in changes:
        if "." in word:
            set_attr(wiring, (word, path), {"type": "string"})
        else:
            repath(word, path)
    return found


def _query(names: Names, flags: dict[str, Any]) -> Any:
    handled = (
        "query",
        "listDirectories",
        "listFiles",
        "listRegisteredTypes",
        "withAttribute",
        "attributeOnly",
    )
    check_flags("filePathEditor", flags, handled)
    if flags.get("listRegisteredTypes"):
        added = _paths(names).keys() - _PATHS.keys()
        return sorted(f"{name}.{_ARNOLD_PATHS[name]}" for name in added) + _TYPES
    if "listDirectories" in flags:
        if flags["listDirectories"]:
            raise NotImplementedError("filePathEditor -listDirectories of a folder")
        return list(dict.fromkeys(file.folder for file in _files(names))) or None
    if "listFiles" not in flags:
        return None
    folder = _tidy(str(flags["listFiles"])).rstrip("/")
    listed = []
    for file in _files(names):
        if folder and file.folder != folder:
            continue
        if not flags.get("attributeOnly"):
            listed.append(file.name)
        if flags.get("attributeOnly") or flags.get("withAttribute"):
            listed.append(file.word)
    return listed or None


def _path_of(names: Names, wiring: Wiring, word: str) -> str:
    """The path a plug or a reference node holds."""
    name, _, attribute = word.partition(".")
    found = names.find(name)
    kind = found[0][0].type if found else ""
    if kind == "reference" and not attribute:
        return _referenced(names, found[0][0])
    if attribute and _paths(names).get(kind) == attribute:
        plug = found[0][0].attr(attribute)
        if wiring.into(plug) is not None or locked(wiring, plug):
            raise NotImplementedError(f"filePathEditor of {word}, driven or locked")
        if plug.value:
            return str(plug.value).replace("\\", "/")
    raise RuntimeError(f"filePathEditor: Plug '{word}' is illegal or nonexistent.")
