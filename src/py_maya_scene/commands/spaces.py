"""`namespace`: add, set, rename, move and remove namespaces. Maya keeps the
current namespace and the namespaces no node is in for the session only,
files hold neither."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..binary.scene_chunks import NAMESPACE
from ..models import referencing
from ..models.name_index import joined
from .edits import _free_name
from .flags import check_flags, strings
from .names import in_namespace

if TYPE_CHECKING:
    from ..models.node import Node
    from ..models.scene import Scene
    from .names import Names

_FLAGS = (
    "addNamespace",
    "parent",
    "setNamespace",
    "exists",
    "rename",
    "removeNamespace",
    "mergeNamespaceWithRoot",
    "mergeNamespaceWithParent",
    "deleteNamespaceContent",
    "moveNamespace",
    "force",
    "query",
    "relativeNames",
)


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
    names.settle(in_namespace(names, name).lstrip(":"))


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


def namespace(
    scene: Scene,
    names: Names,
    delete: Any,
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Any:
    """`delete` deletes nodes by name, for `-deleteNamespaceContent`."""
    check_flags("namespace", flags, _FLAGS)
    if strings(args):
        raise NotImplementedError("namespace of a name with no flag")
    if "relativeNames" in flags:
        # Names stay absolute, relative ones change what every command gives
        if flags.get("query"):
            return False
        if flags["relativeNames"]:
            raise NotImplementedError("namespace -relativeNames")
        return None
    if flags.get("query"):
        raise NotImplementedError(f"namespace query of {sorted(flags)}")
    index = names.scene._names()
    known = index.spaces()
    if flags.get("addNamespace") is not None:
        parent = names.namespace
        if flags.get("parent"):
            parent = _absolute(names, str(flags["parent"]))
            if parent and parent not in known:
                raise RuntimeError(
                    f"Parent namespace '{flags['parent']}' does not exist."
                )
        full = str(flags["addNamespace"]).lstrip(":")
        if parent:
            full = f"{parent}:{full}"
        if full in known:
            name = full.rpartition(":")[2]
            raise RuntimeError(
                f"A namespace of the given name '{name}' already exists."
            )
        # A nested name makes each namespace on the way
        return names.settle(f"{full}:").rstrip(":")
    if flags.get("setNamespace") is not None:
        given = str(flags["setNamespace"])
        target = _absolute(names, given)
        if target and target not in known:
            raise RuntimeError(f"No namespace matches name: '{given}'.")
        names.namespace = target
        return target
    if flags.get("exists") is not None:
        return _absolute(names, str(flags["exists"])) in known
    if flags.get("rename") is not None:
        given, new = (str(word) for word in flags["rename"])
        old = _absolute(names, given)
        if old not in known:
            raise RuntimeError(f"No namespace matches name: '{given}'.")
        # The new name goes under `parent`, or in the current namespace
        if flags.get("parent"):
            above = _absolute(names, str(flags["parent"]))
            new = joined(above, new.strip(":"))
        else:
            new = _absolute(names, new)
        if new in known:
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
            if index.used(new) or new.rpartition(":")[0] != old.rpartition(":")[0]:
                # Maya then saves the reference under another namespace
                raise NotImplementedError(f"{old} as {new}")
        new = index.free(new)
        if brought:
            _check_whole(names, old)
            rename_space(names, old, new)
        else:
            _rename_into(scene, members, old, new)
            _forget(names, old, new)
        return old
    if flags.get("moveNamespace") is not None:
        source, target = (
            _absolute(names, str(word)) for word in flags["moveNamespace"]
        )
        if source not in known or (target and target not in known):
            raise RuntimeError("No namespace matches name: ''.")
        if target.startswith(source + ":") or target == source:
            raise RuntimeError(
                f"The source namespace '{source}' contains the destination"
                f" namespace '{target}'."
            )
        members = _members(names, source)
        for node in members:
            if node.is_referenced and ":" not in node.name[len(source) + 1 :]:
                raise RuntimeError(
                    f"The source namespace '{source}' contains referenced nodes."
                )
        for node in members:
            rest = node.name[len(source) + 1 :]
            moved = f"{target}:{rest}" if target else rest
            if index.used(moved):
                raise NotImplementedError(f"namespace move onto the name {moved}")
        if _brought(names, members):
            _check_whole(names, source)
            rename_space(names, source, target)
        else:
            _rename_into(scene, members, source, target)
        # The source stays, empty, for the session
        names.keep(f"{source}:")
        return source
    if flags.get("removeNamespace") is not None:
        target = _absolute(names, str(flags["removeNamespace"]))
        if target not in known:
            raise RuntimeError(f"No namespace matches name: '{target}'.")
        members = _members(names, target)
        if members:
            merged = "mergeNamespaceWithRoot", "mergeNamespaceWithParent"
            into = None
            if flags.get(merged[0]):
                into = ""
            elif flags.get(merged[1]):
                into = target.rpartition(":")[0]
            emptied = into is not None or flags.get("deleteNamespaceContent")
            if emptied and _brought(names, members):
                for nested in (False, True):
                    if _space_of(names, target, nested):
                        raise RuntimeError(
                            f"The source namespace '{target}' is read-only."
                        )
                if into is None:
                    raise NotImplementedError(f"delete of what is in {target}")
                _check_whole(names, target)
                for node in members:
                    rest = node.name[len(target) + 1 :]
                    if index.used(f"{into}:{rest}" if into else rest):
                        raise NotImplementedError(f"another name for {node.name}")
                rename_space(names, target, into)
            elif into is not None:
                _rename_into(scene, members, target, into)
            elif flags.get("deleteNamespaceContent"):
                delete(tuple(names.name(node) for node in members))
            else:
                raise RuntimeError(f"The namespace '{target}' is not empty.")
        _forget(names, target, None)
        return None
    raise NotImplementedError(f"namespace with {sorted(flags)}")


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
