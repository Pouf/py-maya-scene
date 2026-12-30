"""`file -import`, which makes the nodes of another file nodes of the scene."""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Any

from ..binary.scene_chunks import DEFAULT_NAMESPACE, NAMESPACE, ReferenceChunk
from ..models import referencing
from ..models.loading import (
    Unreadable,
    as_stored,
    clashing,
    load,
    shared_names,
)
from ..models.name_index import Numbers, joined
from ..storage.base import MAYA_FILE_TYPES
from .display import group_of_file, join_layers
from .edits import asked_name, default_name
from .node_removal import discard
from .references import absolute, maya_type

if TYPE_CHECKING:
    from ..models.loaded import Loaded
    from ..models.loading import Choose
    from ..models.node import Node
    from ..models.scene import Scene
    from .reference_files import ReferenceFiles

IMPORT_FLAGS = (
    "type",
    "options",
    "namespace",
    "defaultNamespace",
    "usingNamespaces",
    "mergeNamespacesOnClash",
    "renamingPrefix",
    "renameAll",
    "preserveReferences",
    "loadNoReferences",
    "loadReferenceDepth",
    "groupReference",
    "groupName",
    "returnNewNodes",
)
# Nodes every session has one of, which files name as they do any other
_RENDER_LAYERS = ("renderLayerManager", "renderLayer")
_SESSION = ("renderLayerManager", "defaultRenderLayer")


def legal(name: str) -> str:
    """The namespace Maya makes of a name."""
    found = re.sub(r"[^A-Za-z0-9_]", "_", name).lstrip("0123456789")
    if not found:
        raise NotImplementedError(f"the namespace {name!r}")
    return found


def import_file(files: ReferenceFiles, path: str, flags: dict[str, Any]) -> Any:
    """Make the nodes of a file nodes of the scene, and give the path or the
    names Maya answers. The references of the file become the scene's with
    `preserveReferences`, else their nodes do."""
    scene, names = files.scene, files.names
    if flags.get("defaultNamespace"):
        if flags.get("namespace"):
            raise NotImplementedError("file -import in two namespaces")
        # Maya numbers the names that are taken, whatever prefix is asked
        flags = {**flags, "namespace": ":", "mergeNamespacesOnClash": False}
        flags.update(renamingPrefix=None, renameAll=False)
    path = absolute(path)
    kind = maya_type(path)
    if kind is None:
        raise NotImplementedError(f"an import of {path}")
    if flags.get("type") not in (None, kind):
        if flags["type"] not in MAYA_FILE_TYPES.values():
            raise NotImplementedError(f"an import of type {flags['type']}")
        raise RuntimeError("Error reading file.")
    group_name = ""
    if flags.get("groupReference"):
        try:
            group_name = asked_name(names, str(flags.get("groupName") or "group"))
        except RuntimeError:
            group_name = default_name(names, "transform")
    space = _space(files, flags)
    given = _Names(files, path, flags, space)
    above, _, last = space.rpartition(":")
    flag = NAMESPACE if space else DEFAULT_NAMESPACE
    name = scene._names().numbered(joined(above, "importRN"))
    value = ReferenceChunk(1, path, last, flag, True, name, "", kind)
    before = files.ids()
    keep = bool(flags.get("preserveReferences"))
    node = referencing.create(scene, name, value)
    loaded = _loaded(files, node, flags, given, keep)
    if space:
        names.keep(f"{space}:")
    nested = list(loaded.children)
    own = list(loaded.nodes)
    referencing.import_nodes(scene, loaded, fresh=True)
    if not keep:
        for _, reference in loaded.made:
            own += _take_in(scene, reference)
    wiring = files.wiring()
    join_layers(names, wiring, own)
    if not nested:
        # Maya leaves the render layers of a file out
        for one in own:
            if one.type in _RENDER_LAYERS:
                discard(scene, wiring, one)
    files.selection.take()
    if group_name:
        # The nodes of its references stay where they are
        group_of_file(names, files.wiring, loaded.nodes, group_name)
        files.selection.take()
    if flags.get("returnNewNodes"):
        return files.new_names(before)
    if flags.get("type"):
        return path
    return nested[-1].value.path if nested else None


def _loaded(
    files: ReferenceFiles, node: Node, flags: dict[str, Any], given: _Names, keep: bool
) -> Loaded:
    """The file of a reference node made for the import, loaded. The node goes
    when its nodes cannot be the scene's own."""
    scene = files.scene
    loaded = None
    try:
        loaded = load(scene, node, _choice(flags), prepare=given.give)
        referencing.check_import(scene, loaded, nested=not keep)
    except (NotImplementedError, OSError, Unreadable) as problem:
        if loaded is not None:
            referencing.unload(scene, loaded, lambda plug: None)
        referencing.remove(scene, node)
        if isinstance(problem, FileNotFoundError):
            raise RuntimeError("File not found.") from None
        if isinstance(problem, NotImplementedError):
            raise
        raise RuntimeError("Error reading file.") from problem
    return loaded


def _choice(flags: dict[str, Any]) -> Choose:
    depth = flags.get("loadReferenceDepth")
    if flags.get("loadNoReferences") or depth == "none":
        return lambda place, stored: False
    if depth not in (None, "asPrefs"):
        raise NotImplementedError(f"file -import -loadReferenceDepth {depth}")
    return as_stored


def _take_in(scene: Scene, node: Node) -> list[Node]:
    """Make the nodes of a reference an imported file makes the scene's own,
    with those of the references under it. Maya leaves the reference nodes."""
    loaded: Loaded | None = scene._loaded_of(node)
    if loaded is None:
        referencing.forget(scene, node)
        return []
    found = list(loaded.nodes)
    referencing.import_nodes(scene, loaded, leave=True)
    for _, reference in loaded.made:
        found += _take_in(scene, reference)
    return found


def _space(files: ReferenceFiles, flags: dict[str, Any]) -> str:
    """The namespace the nodes go in, empty for the root."""
    names = files.names
    asked = str(flags.get("namespace") or "")
    if not asked:
        return names.namespace
    if asked == ":":
        return ""
    above, _, last = asked.strip(":").rpartition(":")
    if above and names.namespace and not asked.startswith(":"):
        raise NotImplementedError(f"file -import in the namespace {asked}")
    index = names.scene._names()
    if above and not index.is_space(above):
        # Maya goes by the last one alone
        above = ""
    elif not above and not asked.startswith(":"):
        above = names.namespace
    space = joined(above, legal(last))
    return space if flags.get("mergeNamespacesOnClash") else index.free(space)


class _Names:
    """The names the nodes of a file take in the scene."""

    def __init__(
        self, files: ReferenceFiles, path: str, flags: dict[str, Any], space: str
    ) -> None:
        self.scene = files.scene
        self.space = space
        self.every = bool(flags.get("renameAll"))
        self.merged = bool(
            flags.get("namespace") and flags.get("mergeNamespacesOnClash")
        )
        # In a namespace that is asked for, a name that is taken is numbered
        self.prefix = ""
        if not flags.get("namespace"):
            asked = str(flags.get("renamingPrefix") or "").rpartition(":")[2]
            self.prefix = legal(asked or os.path.splitext(path.rpartition("/")[2])[0])

    def give(self, inner: Scene) -> None:
        """Rename in the file what has a name the scene has."""
        if _layered(self.scene) and _layered(inner):
            raise NotImplementedError("an import of animation layers next to others")
        shared = shared_names(inner)
        for node in inner.nodes:
            above = node.parent
            if above is not None and above.name in shared and node.name not in shared:
                # Maya puts it under a foster parent
                raise NotImplementedError(f"an import of {node.path}")
        index = self.scene._names()
        made = set()
        for reference in inner.references:
            made.add(reference.namespace.strip(":").partition(":")[0])
        spaces = {}
        for node in inner.nodes:
            first, colon, _ = node.name.partition(":")
            if colon:
                spaces[first] = None
        for name in spaces:
            place = joined(self.space, name)
            if not index.used(place):
                continue
            if name in made:
                raise NotImplementedError(
                    f"an import of references in {place}, which is taken"
                )
            if self.merged:
                continue
            free = index.free(place).rpartition(":")[2]
            if free in spaces or free in made:
                raise NotImplementedError(f"an import of {free} next to {name}")
            inner._rename_space(name, free)
        if self.prefix:
            self._prefix(inner, shared)

    def _prefix(self, inner: Scene, kept: set[str]) -> None:
        index = self.scene._names()
        within = inner._names()
        # The names in the file and those given, as the scene has them
        besides = Numbers(joined(self.space, name) for name in within)
        for node, name in [(node, node.name) for node in inner.nodes]:
            # A shape was renamed with its transform
            if name in kept or ":" in name or node.name != name:
                continue
            place = joined(self.space, name)
            if (
                not self.every
                and place not in _SESSION
                and not clashing(index, node, place)
            ):
                continue
            if node.type == "animLayer":
                # Maya names its blend nodes after it and may add a base layer
                raise NotImplementedError(f"an import of {name} with a prefix")
            if f"{self.prefix}_{name}" in within:
                raise NotImplementedError(f"an import of {name} next to its new name")
            new = joined(self.space, f"{self.prefix}_{name}")
            if index.is_space(new) or clashing(index, node, new):
                new = index.numbered(new, besides=besides)
            besides.add(new)
            node.rename(new.rpartition(":")[2])


def _layered(scene: Scene) -> bool:
    return any(node.type == "animLayer" for node in scene.nodes)
