"""`namespace`: add, set, rename, move and remove namespaces. Maya keeps the
current namespace and the namespaces no node is in for the session only,
files hold neither."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

from ..binary.scene_chunks import NAMESPACE
from ..models import referencing
from ..models.name_index import joined, spaces_of
from .edits import _free_name, asked_name
from .flags import COMMAND_ERROR, check_flags, no_more, short_flag, strings

if TYPE_CHECKING:
    from ..models.node import Node
    from ..models.scene import Scene
    from .names import Names

log = logging.getLogger(__name__)

# What `namespace` does, one at a time
_ACTIONS = (
    "addNamespace",
    "setNamespace",
    "exists",
    "rename",
    "removeNamespace",
    "moveNamespace",
    "collapseAncestors",
    "validateName",
    "relativeNames",
)
# What `removeNamespace` does with what is in the namespace
_REMOVALS = (
    "deleteNamespaceContent",
    "mergeNamespaceWithOther",
    "mergeNamespaceWithParent",
    "mergeNamespaceWithRoot",
)
_RESERVED = ("UI", "shared")
_NO_FLAG = (
    'A flag is required for this command.  Type "help namespace;" for proper command '
    "syntax."
)

_RECURSE = "The -recurse/-r flag can only be used with -exists/-ex."


def _absolute(names: Names, text: str) -> str:
    """A namespace as its full name with no colon at its ends, empty for
    the root. A name with no leading colon is in the current namespace."""
    if text.startswith(":") or not names.namespace:
        return text.strip(":")
    return f"{names.namespace}:{text}".strip(":")


def _in(node: Node, namespace: str) -> bool:
    return node.name.startswith(namespace + ":")


def _members(names: Names, namespace: str) -> list[Node]:
    """The nodes in a namespace or under it, in Maya's order."""
    found = []
    for node in names.nodes:
        if hasattr(node, "_record") and _in(node, namespace):
            found.append(node)
    return found


def _rename_into(scene: Scene, nodes: list[Node], old: str, new: str) -> None:
    """Move nodes from one namespace to another, `""` for the root."""
    for node in nodes:
        if node.type == "reference" or node.is_default:
            # Refused before a node is renamed
            raise NotImplementedError(f"namespace change of {node.name}")
    for node in nodes:
        rest = node.name[len(old) + 1 :]
        # A name a sibling has takes the next free number, as in Maya
        name = _free_name(scene, node, f"{new}:{rest}" if new else rest)
        node.rename(name, shapes=False)


def make_for(names: Names, name: str) -> None:
    """Make the namespace a new name is in, for the commands that make
    one the scene lacks."""
    names.settle(asked_name(names, name))


def rename_space(names: Names, old: str, new: str) -> None:
    """Give a namespace of references its new name, or put it in the root."""
    referencing.rename_space(names.scene, old, new)
    _forget(names, old, new or None)
    if new:
        names.keep(f"{new}:")


def _brought(names: Names, members: list[Node]) -> bool:
    """Whether references brought some of the nodes of a namespace, or
    reference nodes are among them."""
    return any(node.is_referenced or node.type == "reference" for node in members)


def _check_whole(names: Names, namespace: str) -> None:
    """Refuse a namespace that holds a part of a reference only."""
    for top in names.scene._loaded:
        inside = f"{top.space}:".startswith(f"{namespace}:")
        for node in top.nodes:
            if _in(node, namespace) and not inside:
                raise NotImplementedError(f"{namespace}, a part of {top.node.name}")


def _space_of(names: Names, namespace: str, nested: bool) -> bool:
    """Whether a loaded reference has the namespace, one of the scene's own
    file or one a referenced file makes."""
    for top in names.scene._loaded:
        for one in top.family():
            if one.value.flag == NAMESPACE and one.space == namespace:
                if nested == (one.parent is not None):
                    return True
    return False


def _legal(text: str) -> str:
    """The name Maya makes of one part of a namespace, empty when it holds
    nothing a name can."""
    if not text.isascii():
        raise NotImplementedError(f"the name {text}, with letters other than ASCII")
    return re.sub(r"[^A-Za-z0-9_]", "_", re.sub(r"^[^A-Za-z_]+", "", text))


def _asked(text: str) -> str:
    """The namespace Maya makes of the one `namespace` is given, with a
    warning when it changes a character."""
    given = text.strip(":")
    made = joined(*(_legal(part) for part in given.split(":")))
    if not made:
        raise RuntimeError("New name contains only illegal characters.")
    if made != given:
        log.warning(
            "New name contains invalid characters. Illegal characters were "
            'converted to "_".'
        )
    return made


def _parent(names: Names, flags: dict[str, Any]) -> str | None:
    """The namespace the `parent` flag names, None when it is not given."""
    if flags.get("parent") is None:
        return None
    text = str(flags["parent"])
    above = _absolute(names, text)
    if not text or above and not names.scene._names().is_space(above):
        raise RuntimeError(f"Parent namespace '{text}' does not exist.")
    return above


def _known(names: Names, text: str) -> str:
    """The full name of a namespace the scene has, by the name given."""
    found = _absolute(names, text)
    if text.strip(":") and names.scene._names().is_space(found):
        return found
    raise RuntimeError(f"No namespace matches name: '{text}'.")


def _untaken(names: Names, text: str, made: str) -> str | None:
    """The namespace made of the one asked, with the next number when it is
    taken and Maya changed a character. None when it is taken as asked."""
    index = names.scene._names()
    if not index.is_space(made):
        return made
    last = text.rstrip(":").rpartition(":")[2]
    return None if _legal(last) == last else index.numbered(made)


def _add(names: Names, flags: dict[str, Any]) -> str:
    text = str(flags["addNamespace"])
    above = _parent(names, flags)
    if text.startswith(":"):
        if above is not None:
            log.warning(
                "The input path is an absolute name, the specified parent "
                "(-p/-parent) is ignored"
            )
        above = ""
    elif above is None:
        above = names.namespace
    full = _untaken(names, text, joined(above, _asked(text)))
    if full is None:
        raise RuntimeError(f"A namespace of the given name '{text}' already exists.")
    # A nested name makes each namespace on the way
    return names.settle(f"{full}:").rstrip(":")


def _set(names: Names, text: str) -> str:
    names.namespace = _known(names, text) if text != ":" else ""
    return names.namespace


def _exists(names: Names, flags: dict[str, Any]) -> bool:
    text = str(flags["exists"])
    above = _parent(names, flags)
    if text in ("", ":"):
        return text == ":"
    full = _absolute(names, text) if above is None else joined(above, text)
    known = names.scene._names().spaces()
    if full in known or not flags.get("recurse"):
        return full in known
    under = f"{names.namespace if above is None else above}:".lstrip(":")
    for space in known:
        if space.startswith(under) and space.endswith(f":{text}"):
            return True
    return False


def _rename(scene: Scene, names: Names, flags: dict[str, Any]) -> str:
    given, new = (str(word) for word in flags["rename"])
    if given == ":" or _absolute(names, given) in _RESERVED:
        raise RuntimeError("Cannot rename a reserved namespace.")
    old = _known(names, given)
    above = _parent(names, flags)
    if above is None:
        if ":" in new:
            raise RuntimeError(
                "Cannot rename: arguments to the -rename flag contain ':'. To rename"
                " to a different namespace, also specify the -parent flag."
            )
        above = names.namespace
    elif f"{above}:".startswith(f"{old}:"):
        # Maya 2025 crashes
        raise NotImplementedError(f"namespace rename of {old} under itself")
    index = names.scene._names()
    made = _untaken(names, new, joined(above, _asked(new)))
    if made is None:
        raise RuntimeError(
            "Cannot rename: the destination namespace name already exists."
        )
    if _space_of(names, old, nested=True):
        raise RuntimeError(
            "Cannot rename namespace associated with reference file that is not"
            " a top-level reference."
        )
    members = _members(names, old)
    brought = _brought(names, members)
    if brought and _space_of(names, old, nested=False):
        if index.used(made) or made.rpartition(":")[0] != old.rpartition(":")[0]:
            # Maya then saves the reference under another namespace
            raise NotImplementedError(f"{old} as {made}")
    new = index.free(made)
    if brought:
        _check_whole(names, old)
        rename_space(names, old, new)
    else:
        _rename_into(scene, members, old, new)
        _forget(names, old, new)
    return old


def _move(scene: Scene, names: Names, flags: dict[str, Any]) -> str:
    """Move what is in a namespace to another. The source stays, empty, for
    the session."""
    given, asked = (str(word) for word in flags["moveNamespace"])
    index = names.scene._names()
    source, target = _absolute(names, given), _absolute(names, asked)
    if source and not index.is_space(source):
        # Maya names the other one
        raise RuntimeError(f"No namespace matches name: '{asked}'.")
    if target and not index.is_space(target):
        raise RuntimeError("No namespace matches name: ''.")
    if source == target:
        log.warning("The source and the destination namespaces are the same.")
        return source
    if not source or target.startswith(source + ":"):
        raise RuntimeError(
            f"The source namespace '{source or ':'}' contains the destination"
            f" namespace '{target}'."
        )
    members = _members(names, source)
    for node in members:
        if node.is_referenced and ":" not in node.name[len(source) + 1 :]:
            raise RuntimeError(
                f"The source namespace '{source}' contains referenced nodes."
            )
    clash = False
    for node in members:
        clash = clash or index.used(joined(target, node.name[len(source) + 1 :]))
    if clash and not flags.get("force"):
        raise RuntimeError(
            f"The contents of '{source}' can't be moved into '{target or ':'}' as it"
            " would result in a name clash. Use the '-force' flag to override."
        )
    if _brought(names, members):
        if clash:
            raise NotImplementedError(f"namespace move of {source} onto taken names")
        _check_whole(names, source)
        rename_space(names, source, target)
    else:
        _rename_into(scene, members, source, target)
        for space in sorted(index.kept):
            if space.startswith(source + ":"):
                index.forget(space)
                index.keep(joined(target, space[len(source) + 1 :]))
    names.keep(f"{source}:")
    return source


def _remove(scene: Scene, names: Names, delete: Any, flags: dict[str, Any]) -> None:
    given = str(flags["removeNamespace"])
    modes = [flag for flag in _REMOVALS if flags.get(flag)]
    if len(modes) > 1:
        raise RuntimeError(_too_many("-removeNamespace"))
    if given == ":":
        raise RuntimeError("The namespace ':' is not empty.")
    target = _known(names, given)
    if target in _RESERVED:
        raise RuntimeError(COMMAND_ERROR)
    into = None
    if "mergeNamespaceWithParent" in modes:
        into = target.rpartition(":")[0]
    elif modes and modes != ["deleteNamespaceContent"]:
        if modes == ["mergeNamespaceWithOther"]:
            # Maya merges with the root whatever the other one is
            other = str(flags["mergeNamespaceWithOther"])
            if other != ":":
                _known(names, other)
        into = ""
    members = _members(names, target)
    if not modes:
        nested = any(name.startswith(f"{target}:") for name in scene._names().spaces())
        if members or nested:
            raise RuntimeError(f"The namespace '{target}' is not empty.")
    if members and _brought(names, members):
        for nested in (False, True):
            if _space_of(names, target, nested):
                raise RuntimeError(f"The source namespace '{target}' is read-only.")
        if into is None:
            raise NotImplementedError(f"delete of what is in {target}")
        _check_whole(names, target)
        for node in members:
            if scene._names().used(joined(into, node.name[len(target) + 1 :])):
                raise NotImplementedError(f"another name for {node.name}")
        rename_space(names, target, into)
    elif into is not None:
        _rename_into(scene, members, target, into)
        for space in sorted(scene._names().kept):
            if space.startswith(target + ":"):
                scene._names().keep(joined(into, space[len(target) + 1 :]))
    elif members:
        for node in members:
            if node.locked:
                name = names.name(node)
                raise RuntimeError(
                    f"The object: '{name}' is locked, can not remove it."
                )
        delete(tuple(names.name(node) for node in members))
    current = names.namespace
    _forget(names, target, None)
    if current and not names.namespace:
        log.warning('The current namespace is now ":".')


def _collapse(names: Names, text: str) -> str:
    if text and not text.strip(":"):
        return ""
    target = _known(names, text)
    for above in spaces_of(target):
        held = False
        for node in _members(names, above):
            held = held or ":" not in node.name[len(above) + 1 :]
        if not held:
            # Maya takes the empty namespaces above out
            raise NotImplementedError(f"namespace -collapseAncestors, {above} is empty")
    return target


def _valid(names: Names, text: str) -> str:
    """A name without the characters Maya refuses, and without its
    namespace when the scene lacks it."""
    above, _, name = text.rpartition(":")
    name = _legal(name)
    root = ":" if text.startswith(":") else ""
    space = joined(*above.split(":"))
    if space and not names.scene._names().is_space(_absolute(names, root + space)):
        return name
    return root + joined(space, name) if name else ""


def _too_many(command: str) -> str:
    return (
        f'Too many flags were given.  Type "help {command};" for proper command syntax.'
    )


def _query(flags: dict[str, Any]) -> bool:
    asked = [flag for flag in flags if flag != "query"]
    if not asked:
        raise RuntimeError(_NO_FLAG)
    if flags.get("isRootNamespace") is not None and flags.get("recurse"):
        raise RuntimeError(_RECURSE)
    for flag in asked:
        if flag not in ("exists", "isRootNamespace", "relativeNames"):
            short = short_flag("namespace", flag)
            raise RuntimeError(
                f"The namespace command does not support querying this flag: '-{short}'."
            )
    return flags.get("isRootNamespace") == ":"


def namespace(
    scene: Scene,
    names: Names,
    delete: Any,
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Any:
    """`delete` deletes nodes by name, for `-deleteNamespaceContent`."""
    check_flags(
        "namespace",
        flags,
        (
            *_ACTIONS,
            *_REMOVALS,
            "parent",
            "force",
            "recurse",
            "query",
            "isRootNamespace",
            "absoluteName",
        ),
    )
    no_more(strings(args))
    if flags.get("query"):
        return _query(flags)
    if "isRootNamespace" in flags:
        raise RuntimeError(
            "The namespace command only supports query mode for flag: '-ir'."
        )
    asked = [flag for flag in _ACTIONS if flags.get(flag) is not None]
    if flags.get("recurse") and "exists" not in asked:
        raise RuntimeError(_RECURSE)
    if len(asked) > 1:
        raise RuntimeError(_too_many("namespace"))
    if not asked:
        raise RuntimeError(_NO_FLAG)
    (action,) = asked
    above = _parent(names, flags)
    if above is not None and action not in (
        "addNamespace",
        "rename",
        "removeNamespace",
    ):
        log.warning(
            "The -p/-parent flag is only used with -add/-addNamespace or "
            "-ren/-renameNamespace."
        )
    if action == "exists":
        return _exists(names, flags)
    if action == "removeNamespace":
        return _remove(scene, names, delete, flags)
    if action == "validateName":
        return _valid(names, str(flags[action]))
    if action == "relativeNames":
        # Names stay absolute, relative ones change what every command gives
        if flags[action]:
            raise NotImplementedError("namespace -relativeNames")
        return None
    if action == "addNamespace":
        space = _add(names, flags)
    elif action == "setNamespace":
        space = _set(names, str(flags[action]))
    elif action == "rename":
        space = _rename(scene, names, flags)
    elif action == "moveNamespace":
        space = _move(scene, names, flags)
    else:
        space = _collapse(names, str(flags[action]))
    return f":{space}" if flags.get("absoluteName") else space


def _forget(names: Names, old: str, new: str | None) -> None:
    """A namespace and those under it gone, or renamed."""
    index = names.scene._names()
    for name in list(index.kept):
        if name == old or name.startswith(old + ":"):
            index.forget(name)
            if new is not None:
                index.keep(new + name[len(old) :])
    if names.namespace == old or names.namespace.startswith(old + ":"):
        names.namespace = "" if new is None else new + names.namespace[len(old) :]
