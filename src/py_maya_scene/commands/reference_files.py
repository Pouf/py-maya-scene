"""What `file` changes. The references it makes, loads, unloads, removes,
imports and empties of their edits, and the exports it hands over."""

from __future__ import annotations

import logging
import os
import re
from typing import TYPE_CHECKING, Any, Callable, NamedTuple

from ..binary.scene_chunks import (
    DEFAULT_NAMESPACE,
    NAMESPACE,
    RENAMING_PREFIX,
    ReferenceChunk,
)
from ..models import referencing
from ..models.loading import Unreadable, as_stored, expanded, load
from ..models.name_index import joined
from ..storage.base import MAYA_FILE_TYPES
from .connections import instanced, plug_at
from .display import join_layers
from .edit_removal import free_placeholders
from .edits import _kept, _unwire, drop_targets, given_by
from .exports import EXPORT_FLAGS, export
from .flags import check_flags, strings
from .names import in_namespace
from .node_edits import (
    create_named,
)
from .node_removal import delete_reference
from .references import (
    Known,
    file_names,
    find_reference,
    named_reference,
    shown_file,
)
from .spaces import _forget, rename_space

if TYPE_CHECKING:
    from ..models.loaded import Loaded
    from ..models.loading import Choose
    from ..models.node import Node
    from ..models.reference_saving import Given
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names
    from .selection import Selection

log = logging.getLogger(__name__)

# What a command does with a reference, and the flags it takes with it
_ACTIONS = {
    "reference": (
        "namespace",
        "defaultNamespace",
        "renamingPrefix",
        "mergeNamespacesOnClash",
        "deferReference",
        "referenceNode",
        "groupReference",
        "groupName",
        "returnNewNodes",
        "loadReferenceDepth",
        "type",
        "options",
    ),
    "loadReference": ("loadReferenceDepth", "returnNewNodes", "type", "options"),
    "unloadReference": (),
    "removeReference": ("referenceNode",),
    "importReference": ("referenceNode",),
    "cleanReference": (),
    "edit": ("namespace",),
    "exportSelected": EXPORT_FLAGS,
    "exportSelectedStrict": EXPORT_FLAGS,
    "exportAll": EXPORT_FLAGS,
}
# Flags on what Maya asks or reads, which nothing here does
_IGNORED = ("force", "prompt", "ignoreVersion", "executeScriptNodes")
_UNKNOWN = "Please specify a reference node or referenced file to unload."


class ReferenceFiles(NamedTuple):
    """The scene as the reference flags of `file` need it."""

    scene: Scene
    names: Names
    wiring: Callable[[], Wiring]
    selection: Selection

    def run(self, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
        """Do what the flags ask, with a file or a reference node."""
        asked = [action for action in _ACTIONS if flags.get(action)]
        if len(asked) != 1:
            raise NotImplementedError(f"file with {sorted(flags)}")
        (action,) = asked
        check_flags("file", flags, (action, *_ACTIONS[action], *_IGNORED))
        if action.startswith("export"):
            return export(self, args, action, flags)
        # A reference keeps the copy number it has from here on
        file_names(self.names)
        words = strings(args)
        if len(words) > 1:
            raise NotImplementedError("file of several files")
        path = words[0].replace("\\", "/") if words else None
        if action == "reference":
            if path is None:
                raise RuntimeError("A file to reference must be named.")
            return self._create(path, flags)
        if action == "loadReference":
            return self._load(path, flags)
        if action == "unloadReference":
            return self._unload(path, flags[action])
        if action == "removeReference":
            self._remove(path, flags)
            self.selection.take()
            return None
        if action == "importReference":
            self._import(path, flags)
            self.selection.take()
            return None
        if action == "cleanReference":
            return self._clean(path, flags[action])
        return self._edit(path, flags)

    def _named(self, path: str | None, given: Any, missing: str) -> Known:
        """The reference of a reference node, or of a file with `True`."""
        name = path if given is True else str(given)
        found = None if name is None else named_reference(self.names, name)
        if found is None:
            raise RuntimeError(missing)
        return found[0]

    def _new_names(self, before: set[int]) -> list[str]:
        """The nodes the scene has since, by name, those of the DAG by path."""
        found = []
        for node in self.scene._all_nodes():
            if id(node) not in before:
                found.append(node.path if node.is_dag else node.name)
        return sorted(found)

    def _ids(self) -> set[int]:
        return {id(node) for node in self.scene._all_nodes()}

    def _free_space(self, name: str, above: str) -> str:
        """A namespace no namespace and no node of `above` has the name of."""
        return self.scene._names().free(joined(above, name)).rpartition(":")[2]

    def _create(self, path: str, flags: dict[str, Any]) -> Any:
        scene, names = self.scene, self.names
        if "$" not in path and not os.path.isabs(path):
            path = os.path.abspath(path).replace("\\", "/")
        extension = os.path.splitext(path)[1].lower()
        file_type = MAYA_FILE_TYPES.get(extension)
        if file_type is None or flags.get("type") not in (None, file_type):
            raise NotImplementedError(f"a reference to {path}")
        stem = os.path.splitext(path.rpartition("/")[2])[0]
        flag = RENAMING_PREFIX
        space = str(flags.get("namespace") or "")
        if space:
            flag = NAMESPACE
            if space != ":":
                stem = space.rpartition(":")[2]
        elif flags.get("defaultNamespace"):
            flag = DEFAULT_NAMESPACE
        if flag != NAMESPACE and flags.get("renamingPrefix"):
            # Maya names no node by it in the default namespace
            stem = str(flags["renamingPrefix"])
        stem = _legal(stem)
        if space != ":":
            space = stem
        if flag == NAMESPACE and space != ":":
            if not flags.get("mergeNamespacesOnClash"):
                space = self._free_space(space, names.namespace)
        name = str(flags.get("referenceNode") or f"{stem}RN")
        name = in_namespace(names, name).lstrip(":")
        if scene._names().used(name):
            name = scene._names().numbered(name)
        options = str(flags.get("options") or "")
        value = ReferenceChunk(1, path, space, flag, True, name, options, file_type)
        before = self._ids()
        node = referencing.create(scene, name, value)
        if flag == NAMESPACE and space != ":":
            names.keep(f"{in_namespace(names, space).lstrip(':')}:")
        if not flags.get("deferReference"):
            depth = flags.get("loadReferenceDepth")
            choose = as_stored
            if depth not in (None, "asPrefs"):
                choose = _choice(depth, path, False)
            try:
                load(scene, node, choose)
            except FileNotFoundError:
                # Maya keeps the reference, not loaded
                pass
            except Unreadable as problem:
                log.warning("%s is not loaded. %s", name, problem)
            except (NotImplementedError, OSError) as problem:
                referencing.remove(scene, node)
                if isinstance(problem, OSError):
                    raise RuntimeError("Maya command error") from problem
                raise
        self.selection.take()
        if flags.get("groupReference"):
            self._group(node, flags)
        if flags.get("returnNewNodes"):
            return self._new_names(before)
        return shown_file(*find_reference(names, name))

    def _group(self, node: Node, flags: dict[str, Any]) -> None:
        """Put the nodes a reference has under the world in a group."""
        if not flags.get("groupName"):
            raise NotImplementedError("file -groupReference with no groupName")
        name = str(flags["groupName"])
        group = create_named(self.names, self.wiring, "transform", name)
        loaded = self.scene._loaded_of(node)
        for reference in [] if loaded is None else loaded.family():
            for one in reference.nodes:
                if one.is_dag and one.parent_name is None:
                    self.scene._reparent(one, group)
        self.scene._connect_names(f"{group.name}.msg", f"{node.name}.asn[0]")
        self.selection.take(group)

    def _load(self, path: str | None, flags: dict[str, Any]) -> Any:
        given = flags["loadReference"]
        another = path is not None and given is not True
        missing = _UNKNOWN
        if given is True:
            missing = "Could not find the reference node True."
        found = self._named(path, given, missing)
        depth = flags.get("loadReferenceDepth")
        scene = self.scene
        if depth == "none":
            if found.loaded is not None:
                self._put_out(found.loaded)
                if found.parent is None:
                    self._point_to(found, path)
                elif another:
                    raise NotImplementedError("another file for a nested reference")
            elif another:
                raise NotImplementedError("another file with no reference loaded")
            return None
        before = self._ids()
        node = found.node
        if found.parent is not None:
            if another:
                raise NotImplementedError("another file for a nested reference")
            top = found.parent.top
            place = (*found.parent.place, found.value.node)
            late = found.value.node in found.parent.late
            choose = _choice(depth, found.value.path, late)
            chosen = _with(top, place, choose)
            read = self._reader()
            again = None if found.loaded is None else found.loaded.place
            if found.loaded is not None:
                # Maya unloads it first
                self._keep_spaces(found.loaded)
                referencing.share(scene, top.node)
            referencing.reload(scene, top.node, chosen, read, again)
            node = self.scene.node(node.name)
        else:
            if found.loaded is not None:
                self._put_away(found.loaded)
            self._point_to(found, path)
            reference = scene._reference_of(node)
            choose = _choice(depth, reference.path, reference in scene._late)
            try:
                load(scene, node, choose)
            except (OSError, Unreadable) as problem:
                log.warning("%s is not loaded. %s", node.name, problem)
                raise RuntimeError("Maya command error") from None
        self.selection.take()
        if flags.get("returnNewNodes"):
            return self._new_names(before)
        found, _ = find_reference(self.names, node.name)
        return shown_file(found, found.value.path)

    def _point_to(self, found: Known, path: str | None) -> None:
        """Give a reference of the scene another file, if `path` is one."""
        stored = found.value.path
        given = None if path is None else re.sub(r"\{[0-9]+\}$", "", path)
        if given is None or given in (stored, expanded(stored)):
            return
        if os.path.splitext(given)[1].lower() not in MAYA_FILE_TYPES:
            raise NotImplementedError(f"a reference to {given}")
        self.scene._reference_of(found.node).path = given

    def _keep_spaces(self, loaded: Loaded) -> None:
        """Namespaces stay for the session once their nodes are gone."""
        for one in loaded.family():
            for space in {node.name.rpartition(":")[0] for node in one.nodes}:
                self.names.keep(f"{space}:")

    def _unload(self, path: str | None, given: Any) -> str:
        found = self._named(path, given, _UNKNOWN)
        scene = self.scene
        stored = expanded(found.value.path)
        if found.loaded is None:
            if found.parent is None:
                referencing.close(scene, found.node)
            return stored
        self._put_out(found.loaded)
        return stored

    def _put_out(self, loaded: Loaded) -> None:
        """Unload a reference of the scene or of a file it loads."""
        self.selection.take()
        if loaded.parent is None:
            self._put_away(loaded)
            return
        self._keep_spaces(loaded)
        top = loaded.top
        chosen = _without(top, loaded.place)
        read = self._reader()
        referencing.reload(self.scene, top.node, chosen, read)
        referencing.share(self.scene, top.node)

    def _put_away(self, loaded: Loaded) -> None:
        """Unload a reference of the scene's own file."""
        self._keep_spaces(loaded)
        referencing.unload(self.scene, loaded, self._reader())
        referencing.share(self.scene, loaded.node)

    def _reader(self) -> referencing.Read:
        """Tells what the plugs of a reference that goes give, which its
        placeholders keep."""
        scene = self.scene
        wiring = self.wiring()

        def read(plug: str) -> Given | None:
            node, _, attribute = plug.partition(".")
            held = scene._named(node)
            if held is None:
                return None
            named = instanced(plug_at(held, node, attribute))
            return given_by(wiring, held.attr(named))

        return read

    def _top(self, path: str | None, flags: dict[str, Any], action: str) -> Known:
        """The reference to remove or to import."""
        if flags.get("referenceNode"):
            name = str(flags["referenceNode"])
            found = named_reference(self.names, name)
            if found is None or found[0].node.name != name:
                raise RuntimeError("A reference node was not created.")
            return found[0]
        if path is None:
            raise RuntimeError(f"Cannot {action} top-level scene file.")
        found = named_reference(self.names, path)
        if found is None or found[0].node.name == path:
            raise RuntimeError(f'File not found: "{path}"')
        return found[0]

    def _remove(self, path: str | None, flags: dict[str, Any]) -> None:
        found = self._top(path, flags, "remove")
        if found.parent is not None:
            raise RuntimeError(
                "This reference cannot be removed since its parent is a reference."
            )
        loaded = found.loaded
        if loaded is not None and self._holds_own(loaded):
            # Maya unloads it first
            self._put_away(loaded)
            loaded = None
        if loaded is None:
            delete_reference(self.scene, self.wiring(), found.node)
        else:
            # Its connections go and take nothing along
            self._cut_off([node for one in loaded.family() for node in one.nodes])
            referencing.unload(self.scene, loaded)
            referencing.remove(self.scene, found.node)
        if found.value.flag == NAMESPACE and found.namespace:
            _forget(self.names, found.namespace, None)

    def _holds_own(self, loaded: Loaded) -> bool:
        """Whether nodes of the scene are under those of a reference."""
        for one in loaded.family():
            for node in one.nodes:
                for child in self.scene._child_nodes(node):
                    if child._reference is None:
                        return True
        return False

    def _cut_off(self, sources: list[Node]) -> None:
        """Break the connections from `sources` to the nodes of the scene.
        Light links go with the file that has them."""
        wiring = self.wiring()
        gone = {id(node) for node in sources}
        cut = []
        for node in sources:
            for position, source, destination in wiring.entries(node):
                if source.node is not node or id(destination.node) in gone:
                    continue
                if destination.node.is_referenced or wiring.record(position) is None:
                    continue
                element = destination.node.attr(instanced(destination))
                # Refused before anything changes
                _kept(wiring, element)
                cut.append((position, element))
        for position, element in cut:
            _unwire(self.scene, wiring, position, element)
        drop_targets(self.scene, wiring, [element for _, element in cut])

    def _import(self, path: str | None, flags: dict[str, Any]) -> None:
        found = self._top(path, flags, "import")
        loaded = found.loaded
        if loaded is None or found.parent is not None:
            reason = "it is unloaded"
            if found.parent is not None:
                reason = "its parent file is not the top-level scene file"
            raise RuntimeError(
                f"The specified reference file cannot be imported because {reason}."
            )
        nodes = list(loaded.nodes)
        referencing.import_nodes(self.scene, loaded)
        join_layers(self.names, self.wiring(), nodes)

    def _clean(self, path: str | None, given: Any) -> None:
        """Drop the edits of a reference that wait, those about the ones
        under it that are not loaded too. Maya does nothing for a reference
        of another file."""
        found = self._named(path, given, _UNKNOWN)
        if found.parent is not None:
            return
        node = found.node
        free_placeholders(self.scene, self.wiring(), node, None)
        referencing.clean(self.scene, node)

    def _edit(self, path: str | None, flags: dict[str, Any]) -> None:
        if path is None or flags.get("namespace") is None:
            raise NotImplementedError(f"file edit with {sorted(flags)}")
        found, _ = find_reference(self.names, path)
        if found.loaded is None:
            raise RuntimeError(
                "Cannot edit the namespace because the reference is unloaded."
            )
        if found.parent is not None or found.value.flag != NAMESPACE:
            raise NotImplementedError("another namespace for this reference")
        old = found.loaded.space
        above = old.rpartition(":")[0]
        for other in self.scene._loaded:
            if other.space == old and other is not found.loaded:
                raise NotImplementedError(f"{old}, which two references share")
        if above != self.names.namespace:
            # Maya then puts the reference node in the current namespace too
            raise NotImplementedError(f"another namespace for {found.node.name}")
        name = _legal(str(flags["namespace"]).rpartition(":")[2])
        # The name it has is taken too
        free = self._free_space(name, above)
        # The empty namespaces in it stay behind
        index = self.scene._names()
        for space in [one for one in index.kept if one.startswith(f"{old}:")]:
            index.forget(space)
        rename_space(self.names, old, joined(above, free))


def _legal(name: str) -> str:
    """The namespace Maya makes of a name."""
    legal = re.sub(r"[^A-Za-z0-9_]", "_", name).lstrip("0123456789")
    if not legal:
        raise NotImplementedError(f"the namespace {name!r}")
    return legal


def _choice(depth: str | None, path: str, late: bool) -> Choose:
    """Which references of a file loaded to load too. With no depth asked a
    `.ma` says it of each itself. Those of a `.mb` all load, but none when
    the reference was there unloaded once what makes it was open, `late`."""
    if depth not in (None, "asPrefs"):
        return lambda place, stored: depth == "all"
    if path.lower().endswith(".mb"):
        return lambda place, stored: not late
    return as_stored


def _places(top: Loaded) -> set[tuple[str, ...]]:
    return {one.place for one in top.family()}


def _with(top: Loaded, place: tuple[str, ...], choose: Choose) -> Choose:
    """Load again what is loaded, and one more reference."""
    held = _places(top) | {place}

    def chosen(inside: tuple[str, ...], stored: bool) -> bool:
        if len(inside) > len(place) and inside[: len(place)] == place:
            return choose(inside, stored)
        return inside in held

    return chosen


def _without(top: Loaded, place: tuple[str, ...]) -> Choose:
    """Load again what is loaded but for one reference."""
    held = _places(top) - {place}
    return lambda inside, stored: inside in held
