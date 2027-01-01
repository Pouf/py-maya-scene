"""`file -exportSelected` and `-exportAll`, which write a copy of the scene
or of a part of it to another file."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..attribute_paths import root_name
from ..models.loading import load
from ..models.referencing import import_nodes
from .connections import before_conversion, instanced
from .edits import _unwire
from .flags import strings
from .geometry import geometry_input, history, keep_made
from .nodes import is_a

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Plug, Wiring
    from .reference_files import ReferenceFiles

# The default nodes that bring what they list
_LISTS = ("defaultShaderList", "defaultTextureList", "ikSystem")
_KINDS = {"mayaAscii": ".ma", "mayaBinary": ".mb"}
# What Maya can leave behind, and takes unless told not to
_PARTS = ("constructionHistory", "channels", "constraints", "expressions", "shader")
# The flag that leaves out the nodes of a type, `constructionHistory` the
# others
_KINDS_OF_PARTS = {
    "animCurve": "channels",
    "expression": "expressions",
    "constraint": "constraints",
}
# The deformer that comes with what handles it
_HANDLES = {"lattice": "ffd", "clusterHandle": "cluster"}
_HANDLED = (*_HANDLES, *_HANDLES.values())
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
    # Maya takes the flags for an export of the whole scene and goes by none
    left = {part for part in _PARTS if not flags.get(part, True)}
    alone = action == "exportSelectedStrict"
    if alone:
        left.add("constructionHistory")
    if len(args) != 1:
        raise NotImplementedError(f"file -{action} with no file")
    (path,) = strings(args)
    picked = None
    if action != "exportAll":
        entries = files.selection.entries()
        if not entries:
            raise RuntimeError("Nothing is currently selected.")
        picked = []
        for entry in entries:
            if not entry.rest:
                picked.append(entry.node)
            elif not entry.component:
                raise NotImplementedError(f"an export of {entry.node.name}{entry.rest}")
    kind = str(flags.get("type") or "")
    target = Path(os.path.abspath(os.path.expandvars(path)))
    taken = target.exists() and not flags.get("force")
    if not kind and not taken:
        raise RuntimeError("Invalid file type specified: ")
    if kind and kind not in _KINDS:
        raise NotImplementedError(f"an export to {kind}")
    if not target.parent.is_dir():
        raise RuntimeError(f'Could not save file "{path}".')
    if taken:
        raise RuntimeError(f"File exists. Use -f to overwrite. : {path}")
    copy = _copy(files, picked, bool(flags.get("preserveReferences")), left, alone)
    origin = files.scene.path
    if picked is not None:
        for key in list(copy.file_info):
            if key not in _MAYA_KEYS:
                copy.remove_file_info(key)
    elif origin is not None:
        copy.set_file_info("exportedFrom", Path(os.path.abspath(origin)).as_posix())
    copy._write(target, _KINDS[kind])
    return path


def _copy(
    files: ReferenceFiles,
    picked: list[Node] | None,
    keep: bool,
    left: set[str],
    alone: bool,
) -> Scene:
    """A copy of the scene, with what the nodes `picked` need when some are
    given, but the parts `left` out. With `keep` it makes the references of
    the scene, else the nodes of those are its own."""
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
        reached = _reached(scene, wiring, picked, left, alone)
        for node in _of_the_file(scene, wiring, reached):
            wanted.append(copies[id(node)])
            foster = copy._foster_parent(wanted[-1])
            if node.type == "reference" and foster is not None:
                wanted.append(foster)
        _check_loaded(scene, wanted)
    else:
        by_path = {node.path: node for node in copy.nodes}
        # A reference node goes once its reference is imported
        starts = [by_path[n.path] for n in picked if n.path in by_path]
        wanted = _reached(copy, copy.cmds._connections(), starts, left, alone)
        _check_loaded(copy, wanted)
    if left:
        _settle(copy, wanted, bool(keep and scene._loaded))
    if alone:
        _free(copy, wanted)
    _keep_only(copy, wanted)
    return copy


def _settle(copy: Scene, wanted: list[Node], partial: bool) -> None:
    """Give the nodes of an export the values and the geometry they get from
    nodes it leaves out. A copy is `partial` when nodes of references are
    missing from it."""
    wiring = copy.cmds._connections()
    held = {id(node) for node in wanted}
    shapes: list[tuple[int, Node]] = []
    plugs: list[Attribute] = []
    for node in wanted:
        for position, source, destination in wiring.entries(node):
            driver = source.node
            if destination.node is not node or id(driver) in held or driver.is_default:
                continue
            if not _drives(source, destination):
                continue
            if partial:
                raise NotImplementedError(
                    f"an export of {node.name} without {driver.name}, "
                    "which keeps references"
                )
            if root_name(destination.attribute) in geometry_input(node):
                shapes.append((position, node))
            else:
                plugs.append(node.attr(instanced(destination)))
    # All computed before one of them is no longer driven
    histories = [(place, shape, history(wiring, shape)) for place, shape in shapes]
    for position, shape, given in histories:
        assert given is not None  # its geometry is driven
        _unwire(copy, wiring, position, given.plug, keep=False)
        keep_made(shape, given.created, given.rest)
    for plug in plugs:
        found = wiring.into(plug)
        if found is not None:
            _unwire(copy, wiring, found[0], plug)


def _free(copy: Scene, wanted: list[Node]) -> None:
    """Put the nodes of an export under the world when it has no parent of
    theirs."""
    held = {id(node) for node in wanted}
    for node in wanted:
        parent = node.parent if node.is_dag else None
        if parent is None or id(parent) in held:
            continue
        if node._is_shape or len(node._parents()) > 1:
            raise NotImplementedError(f"an export of {node.path} with no {parent.name}")
        copy.cmds.parent(node.path, world=True, relative=True)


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
    those what tells of them, a lattice or a cluster handle its deformer."""
    kind = destination.node.type
    if source.node.type == "shadingEngine":
        return kind in ("materialInfo", "lightLinker")
    if source.node.type in _HANDLES:
        return kind == _HANDLES[source.node.type]
    return kind == "shadingEngine" and root_name(destination.attribute) == "dsm"


def _drives(source: Plug, destination: Plug) -> bool:
    """Whether a node needs the one that drives it. A shading group does
    without its members."""
    kind = destination.node.type
    if kind == "shadingEngine":
        return root_name(destination.attribute) not in ("dsm", "gn")
    return kind not in ("lightLinker", "reference")


def _part(node: Node) -> str:
    """The flag that leaves out a node that drives another."""
    for kind, part in _KINDS_OF_PARTS.items():
        if is_a(node, kind):
            return part
    return "constructionHistory"


def _reached(
    scene: Scene, wiring: Wiring, starts: list[Node], left: set[str], alone: bool
) -> list[Node]:
    """The nodes an export takes. Those given come with all that is under
    them, every node with what is above it and what drives it, and a
    transform that drives with all that is under it. Of Maya's default nodes
    only the lists of shaders, textures and IK solvers give theirs. The
    parts `left` out are not followed, but all that drives a shading group
    comes with it. With `alone` nodes come with nothing above or under
    them."""
    taken: dict[int, Node] = {}
    # Those of a shading group, which nothing is left out of
    shading: set[int] = set()
    waiting: list[Node] = []
    # Conversions between a node taken and one that was not when it was met
    passed: list[tuple[Node, Node]] = []

    def take(first: Node, shades: bool) -> None:
        above = [first]
        while above:
            node = above.pop()
            known = id(node) in (shading if shades else taken)
            if known or node.is_default:
                continue
            taken[id(node)] = node
            if shades:
                shading.add(id(node))
            waiting.append(node)
            if alone:
                if node.type in _HANDLED:
                    raise NotImplementedError(f"an export of {node.name} alone")
                continue
            for _, parent in node._parents():
                if parent is None:
                    continue
                if parent._is_shape and id(parent) not in taken:
                    # Maya writes it under the world
                    raise NotImplementedError(
                        f"an export of {node.path} with no {parent.name}"
                    )
                above.append(parent)

    def take_whole(first: Node, shades: bool) -> None:
        if alone:
            take(first, shades)
            return
        for node in scene._subtree(first):
            if "constraints" in left and is_a(node, "constraint"):
                if not shades and node is not first:
                    continue
            take(node, shades)

    for start in starts:
        if not start.is_default:
            take_whole(start, start.type == "shadingEngine")
        elif start.type in _LISTS:
            waiting.append(start)
    while waiting:
        node = waiting.pop()
        shades = id(node) in shading
        for _, source, destination in wiring.entries(node):
            if destination.node is node:
                driver = source.node
                if not _drives(source, destination):
                    continue
                if id(driver) in (shading if shades else taken):
                    continue
                origin = before_conversion(wiring, source).node
                if not shades and _part(origin) in left:
                    if origin is not driver:
                        passed.append((driver, origin))
                elif driver.is_transform:
                    take_whole(driver, shades)
                else:
                    take(driver, shades)
            elif _brought(source, destination):
                taker = destination.node
                if taker.type != "shadingEngine":
                    take(taker, shades)
                elif not alone and "shader" not in left:
                    take(taker, True)
    for conversion, origin in passed:
        if id(origin) in taken:
            taken[id(conversion)] = conversion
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
