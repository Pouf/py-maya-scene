"""`uvLink`, the UV set a texture takes from each mesh."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .component_sets import dag_members
from .edits import connect_attr, default_name, disconnect_attr
from .flags import COMMAND_ERROR, check_flags
from .node_edits import create_named
from .node_removal import discard
from .nodes import is_a

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Plug, Wiring

_NOTHING = "No UV set or texture was specified in invocation of uvLink."
_NO_TEXTURE = "Argument to -texture is not a valid texture."

# What a chooser gives the placement of a texture
_GIVEN = (
    ("outUv", "uvCoord"),
    ("outVertexUvOne", "vertexUvOne"),
    ("outVertexUvTwo", "vertexUvTwo"),
    ("outVertexUvThree", "vertexUvThree"),
    ("outVertexCameraOne", "vertexCameraOne"),
)


def _texture(wiring: Wiring, flags: dict[str, Any]) -> Node:
    found = wiring.names.find(str(flags["texture"]))
    if not found:
        if "uvSet" in flags:
            raise RuntimeError(COMMAND_ERROR)
        raise TypeError(f"No object matches name: {flags['texture']}")
    node, _ = found[0]
    if not is_a(node, "texture2d") and node.type != "place2dTexture":
        asked = "" if "uvSet" in flags else f"\n{_NOTHING}"
        raise RuntimeError(_NO_TEXTURE + asked)
    return node


def _placement(wiring: Wiring, texture: Node) -> Node:
    """The node that places a texture, the texture itself with none."""
    driver = wiring.driver(texture, "uv")
    if driver is not None and driver.node.type == "place2dTexture":
        return driver.node
    return texture


def _chooser(wiring: Wiring, placement: Node) -> Node | None:
    driver = wiring.driver(placement, "uv")
    if driver is not None and driver.node.type == "uvChooser":
        return driver.node
    return None


def _links(wiring: Wiring, chooser: Node | None) -> dict[Node, tuple[Plug, Plug]]:
    """The connection that links each mesh to a chooser."""
    found = {}
    if chooser is not None:
        for _, source, destination in wiring.entries(chooser):
            if destination.node is chooser:
                found[source.node] = (source, destination)
    return found


def _meshes(wiring: Wiring, texture: Node) -> list[Node]:
    """The meshes of the shading groups a texture leads to."""
    meshes: dict[Node, None] = {}
    seen = {texture}
    nodes = [texture]
    for node in nodes:
        if node.type == "shadingEngine":
            whole, partly = dag_members(wiring, node)
            for shape, _ in (*whole, *partly):
                if shape.type == "mesh":
                    meshes[shape] = None
            continue
        for _, source, destination in wiring.entries(node):
            led = source.node is node and source.attribute != "msg"
            if led and destination.node not in seen:
                seen.add(destination.node)
                nodes.append(destination.node)
    return list(meshes)


def _index(element: str) -> int:
    return int(element.partition("[")[2].partition("]")[0])


def _linked_sets(wiring: Wiring, texture: Node) -> list[str]:
    links = _links(wiring, _chooser(wiring, _placement(wiring, texture)))
    found = []
    for mesh in _meshes(wiring, texture):
        index = _index(links[mesh][0].attribute) if mesh in links else 0
        found.append(f"{wiring.names.name(mesh)}.uvSet[{index}].uvSetName")
    return found


def _cut(wiring: Wiring, source: Plug, destination: Plug) -> None:
    plugs = (wiring.name(source), wiring.name(destination))
    disconnect_attr(wiring.names.scene, wiring, plugs, {})


def _link(wiring: Wiring, texture: Node, text: str) -> None:
    """Link a texture to a UV set through the chooser of its placement,
    made when it has none. The first set of a mesh needs no link."""
    names = wiring.names
    try:
        plug = wiring.plug(text)
    except (ValueError, TypeError):
        raise TypeError(f"No object matches name: {text}") from None
    mesh = plug.node
    if mesh.type != "mesh" or not plug.attribute.startswith("uvst["):
        raise TypeError(f"No object matches name: {text}")
    index = _index(plug.attribute)
    if index not in mesh.attr("uvSet")._element_indices():
        raise NotImplementedError(f"uvLink to {text}, a UV set the mesh lacks")
    placement = _placement(wiring, texture)
    chooser = _chooser(wiring, placement)
    links = _links(wiring, chooser)
    held = links.get(mesh)
    if held is not None and _index(held[0].attribute) == index:
        return
    if index:
        if chooser is None:
            if wiring.driver(placement, "uv") is not None:
                raise NotImplementedError("uvLink of a texture placed by other nodes")
            name = default_name(names, "uvChooser")
            chooser = create_named(names, lambda: wiring, "uvChooser", name)
            for given, taken in _GIVEN:
                plugs = (
                    f"{names.name(chooser)}.{given}",
                    f"{names.name(placement)}.{taken}",
                )
                connect_attr(names.scene, wiring, plugs, {})
        element = 0
        while element in {_index(taken.attribute) for _, taken in links.values()}:
            element += 1
        plugs = (
            f"{names.name(mesh)}.uvSet[{index}].uvSetName",
            f"{names.name(chooser)}.uvSets[{element}]",
        )
        connect_attr(names.scene, wiring, plugs, {})
    if held is not None:
        _cut(wiring, *held)
        if not index and len(links) == 1:
            assert chooser is not None  # it holds the link
            discard(names.scene, wiring, chooser)


def uv_link(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """Links the UV set of a mesh to a texture, or with `query` the sets a
    texture is linked to, those of each mesh it shades."""
    check_flags("uvLink", flags, ("query", "make", "texture", "uvSet"))
    if args:
        raise NotImplementedError("uvLink of objects")
    if flags.get("make") and not ("texture" in flags and "uvSet" in flags):
        if "texture" in flags:
            _texture(wiring, flags)
        raise RuntimeError(COMMAND_ERROR)
    if "texture" not in flags and "uvSet" not in flags:
        raise RuntimeError(_NOTHING)
    if "texture" not in flags:
        raise NotImplementedError("uvLink of a UV set, the textures linked to it")
    if flags.get("query") and "uvSet" in flags:
        raise RuntimeError(
            "Both UV set and texture were specified as an argument for a query. "
            "Query can only be done on one item at a time."
        )
    texture = _texture(wiring, flags)
    if "uvSet" in flags:
        _link(wiring, texture, str(flags["uvSet"]))
        return None
    return _linked_sets(wiring, texture)
