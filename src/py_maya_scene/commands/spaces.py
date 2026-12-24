"""`namespace`: add, set, rename, move and remove namespaces. Maya keeps the
current namespace and the namespaces no node is in for the session only,
files hold neither."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .edits import _free_name
from .flags import check_flags, strings
from .names import in_namespace
from .scenes import namespaces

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


def _add(names: Names, full: str) -> None:
    """A nested name makes each namespace on the way."""
    parts = full.split(":")
    for count in range(1, len(parts) + 1):
        names.empty_namespaces.add(":".join(parts[:count]))


def make_for(names: Names, name: str) -> None:
    """Make the namespace a new name is in, for the commands that make
    one the scene lacks."""
    space = in_namespace(names, name).rpartition(":")[0].lstrip(":")
    if space:
        _add(names, space)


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
    known = namespaces(names)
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
        _add(names, full)
        return full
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
            new = f"{above}:{new.strip(':')}" if above else new.strip(":")
        else:
            new = _absolute(names, new)
        if new in known:
            raise RuntimeError(
                "Cannot rename: the destination namespace name already exists."
            )
        _rename_into(scene, _members(names, old), old, new)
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
            rest = node.name[len(source) + 1 :]
            moved = f"{target}:{rest}" if target else rest
            if scene._names().get(moved) and not flags.get("force"):
                raise NotImplementedError(f"namespace move onto the name {moved}")
            if scene._names().get(moved):
                raise NotImplementedError(
                    f"namespace move onto the name {moved}, forced"
                )
        _rename_into(scene, members, source, target)
        # The source stays, empty, for the session
        names.empty_namespaces.add(source)
        return source
    if flags.get("removeNamespace") is not None:
        target = _absolute(names, str(flags["removeNamespace"]))
        if target not in known:
            raise RuntimeError(f"No namespace matches name: '{target}'.")
        members = _members(names, target)
        if members:
            if flags.get("mergeNamespaceWithRoot"):
                _rename_into(scene, members, target, "")
            elif flags.get("mergeNamespaceWithParent"):
                _rename_into(scene, members, target, target.rpartition(":")[0])
            elif flags.get("deleteNamespaceContent"):
                delete(tuple(names.name(node) for node in members))
            else:
                raise RuntimeError(f"The namespace '{target}' is not empty.")
        _forget(names, target, None)
        return None
    raise NotImplementedError(f"namespace with {sorted(flags)}")


def _forget(names: Names, old: str, new: str | None) -> None:
    """A namespace and those under it gone, or renamed."""
    for name in list(names.empty_namespaces):
        if name == old or name.startswith(old + ":"):
            names.empty_namespaces.discard(name)
            if new is not None:
                names.empty_namespaces.add(new + name[len(old) :])
    if names.namespace == old or names.namespace.startswith(old + ":"):
        names.namespace = "" if new is None else new + names.namespace[len(old) :]
