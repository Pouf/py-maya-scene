"""`file -exportSelected` and `-exportAll`, which write a copy of the scene
or of a part of it to another file."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..attribute_paths import root_name
from ..models.loading import load
from ..models.referencing import import_nodes
from .flags import strings

if TYPE_CHECKING:
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Plug, Wiring
    from .reference_files import ReferenceFiles

# The default nodes that bring what they list
_LISTS = ("defaultShaderList", "defaultTextureList", "ikSystem")
_KINDS = {"mayaAscii": ".ma", "mayaBinary": ".mb"}
# What Maya can leave behind, and takes unless told not to
_PARTS = ("constructionHistory", "channels", "constraints", "expressions", "shader")
EXPORT_FLAGS = ("type", "options", "preserveReferences", *_PARTS)
# The `fileInfo` keys of Maya itself, an export of a part has no other
_MAYA_KEYS = (
    "application",
    "product",
    "version",
    "cutIdentifier",
    "osv",
    "license",
    "UUID",
)


def export(
    files: ReferenceFiles, args: tuple[Any, ...], action: str, flags: dict[str, Any]
) -> str:
    """Write the file and give its path as it was given."""
    for part in _PARTS:
        if not flags.get(part, True):
            raise NotImplementedError(f"file -{action} with no {part}")
    if len(args) != 1:
        raise NotImplementedError(f"file -{action} with no file")
    (path,) = strings(args)
    picked = None
    if action == "exportSelected":
        entries = files.selection.entries()
        if not entries:
            raise RuntimeError("Nothing is currently selected.")
        picked = []
        for entry in entries:
            if not entry.rest:
                picked.append(entry.node)
            elif not entry.component:
                raise NotImplementedError(f"an export of {entry.node.name}{entry.rest}")
    kind = flags.get("type")
    if not kind:
        raise RuntimeError("Invalid file type specified: ")
    if kind not in _KINDS:
        raise NotImplementedError(f"an export to {kind}")
    target = Path(os.path.abspath(os.path.expandvars(path)))
    if not target.parent.is_dir():
        raise RuntimeError(f'Could not save file "{path}".')
    if target.exists() and not flags.get("force"):
        raise RuntimeError(f"File exists. Use -f to overwrite. : {path}")
    copy = _copy(files, picked, bool(flags.get("preserveReferences")))
    origin = files.scene.path
    if picked is not None:
        for key in list(copy.file_info):
            if key not in _MAYA_KEYS:
                copy.remove_file_info(key)
    elif origin is not None:
        copy.set_file_info("exportedFrom", Path(os.path.abspath(origin)).as_posix())
    copy._write(target, _KINDS[kind])
    return path


def _copy(files: ReferenceFiles, picked: list[Node] | None, keep: bool) -> Scene:
    """A copy of the scene, with what the nodes `picked` need when some are
    given. With `keep` it makes the references of the scene, else the nodes
    of those are its own."""
    scene = files.scene
    copy, copies = scene._copy()
    if not keep:
        for top in scene._loaded:
            places = {one.place for one in top.family()}
            _load(copy, copy.node(top.node.name), places)
        while copy._loaded:
            import_nodes(copy, copy._loaded[0])
    if picked is None:
        _check_loaded(scene if keep else copy, copy.nodes)
        return copy
    if keep:
        wiring = files.wiring()
        wanted = []
        for node in _of_the_file(scene, wiring, _reached(scene, wiring, picked)):
            wanted.append(copies[id(node)])
            foster = copy._foster_parent(wanted[-1])
            if node.type == "reference" and foster is not None:
                wanted.append(foster)
        _check_loaded(scene, wanted)
    else:
        by_path = {node.path: node for node in copy.nodes}
        # A reference node goes once its reference is imported
        starts = [by_path[n.path] for n in picked if n.path in by_path]
        wanted = _reached(copy, copy.cmds._connections(), starts)
        _check_loaded(copy, wanted)
    _keep_only(copy, wanted)
    return copy


def _load(copy: Scene, node: Node, places: set[tuple[str, ...]]) -> None:
    load(copy, node, lambda inside, stored: inside in places)


def _check_loaded(scene: Scene, nodes: list[Node]) -> None:
    """Refuse a reference that is not loaded, which Maya leaves out with all
    it holds."""
    loaded = {top.node.name for top in scene._loaded}
    made = {reference.node.lstrip(":") for reference in scene.references}
    for node in nodes:
        if node.name in made and node.name not in loaded:
            raise NotImplementedError(f"an export of {node.name}, which is not loaded")


def _brought(source: Plug, destination: Plug) -> bool:
    """Whether a node brings the one it drives, a shape its shading groups,
    those what tells of them and a lattice its deformer."""
    kind = destination.node.type
    if source.node.type == "shadingEngine":
        return kind in ("materialInfo", "lightLinker")
    if source.node.type == "lattice":
        return kind == "ffd"
    return kind == "shadingEngine" and root_name(destination.attribute) == "dsm"


def _drives(source: Plug, destination: Plug) -> bool:
    """Whether a node needs the one that drives it. A shading group does
    without its members."""
    kind = destination.node.type
    if kind == "shadingEngine":
        return root_name(destination.attribute) not in ("dsm", "gn")
    return kind not in ("lightLinker", "reference")


def _reached(scene: Scene, wiring: Wiring, starts: list[Node]) -> list[Node]:
    """The nodes an export takes. Those given come with all that is under
    them, every node with what is above it and what drives it, and a
    transform that drives with all that is under it. Of Maya's default nodes
    only the lists of shaders, textures and IK solvers give theirs."""
    taken: dict[int, Node] = {}
    waiting: list[Node] = []

    def take(first: Node) -> None:
        above = [first]
        while above:
            node = above.pop()
            if id(node) in taken or node.is_default:
                continue
            taken[id(node)] = node
            waiting.append(node)
            for _, parent in node._parents():
                if parent is None:
                    continue
                if parent._is_shape and id(parent) not in taken:
                    # Maya writes it under the world
                    raise NotImplementedError(
                        f"an export of {node.path} with no {parent.name}"
                    )
                above.append(parent)

    def take_whole(first: Node) -> None:
        for node in scene._subtree(first):
            take(node)

    for start in starts:
        if not start.is_default:
            take_whole(start)
        elif start.type in _LISTS:
            waiting.append(start)
    while waiting:
        node = waiting.pop()
        for _, source, destination in wiring.entries(node):
            if destination.node is node:
                driver = source.node
                if not _drives(source, destination) or id(driver) in taken:
                    continue
                if driver.is_transform:
                    take_whole(driver)
                else:
                    take(driver)
            elif _brought(source, destination):
                take(destination.node)
    return list(taken.values())


def _of_the_file(scene: Scene, wiring: Wiring, nodes: list[Node]) -> list[Node]:
    """The nodes of the scene's own file, with the reference node for those
    of a reference and the light links of the shading groups it has."""
    found = {}
    for node in nodes:
        own = node if node._reference is None else node._reference.top.node
        if id(own) in found:
            continue
        found[id(own)] = own
        top = scene._loaded_of(own)
        for one in [] if top is None else top.family():
            for held in one.nodes:
                if held.type != "shadingEngine":
                    continue
                for _, _, destination in wiring.entries(held):
                    linker = destination.node
                    if linker.type == "lightLinker" and not linker.is_referenced:
                        found[id(linker)] = linker
    return list(found.values())


def _keep_only(copy: Scene, wanted: list[Node]) -> None:
    """Remove the other nodes of a copy, with their connections."""
    held = {id(node) for node in wanted}
    gone = {}
    for node in copy.nodes:
        if id(node) not in held and not node.is_default:
            gone[id(node)] = node
    cut = []
    for record in copy._storage.connections():
        for plug in (record.source, record.destination):
            node = copy._named(plug.partition(".")[0])
            if node is not None and id(node) in gone:
                cut.append(record)
                break
    copy._disconnect_all(cut)
    for reference in copy.references:
        node = copy.node(reference.node.lstrip(":"))
        if id(node) in gone:
            copy._remove_reference(node)
            del gone[id(node)]
    copy._remove_instances(list(gone.values()))
    copy._remove_nodes(list(gone.values()))
