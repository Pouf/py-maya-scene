"""`createRenderLayer`, the legacy render layers."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable

from .components import is_component
from .display import _recursed
from .edits import connect_attr, named, set_attr
from .flags import check_flags, strings
from .names import in_namespace
from .node_edits import create_named

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

log = logging.getLogger(__name__)


def _members(names: Names, words: list[str], recurse: bool) -> list[Node]:
    """The DAG nodes a layer takes for the words, with those under them when
    `recurse` is asked."""
    found: dict[Node, None] = {}
    for word in words:
        if is_component(names, word):
            log.warning("Only DAG nodes can be in a render layer. %s", word)
            continue
        node, _ = names.one(word)
        if not node.is_dag:
            continue
        for member in _recursed(node) if recurse else [node]:
            found[member] = None
    return list(found)


def _free(wiring: Wiring, node: Node, multi: str) -> int:
    """The first element of a multi with no connection."""
    taken = set()
    for _, source, destination in wiring.entries(node):
        for plug in (source, destination):
            if plug.node is node:
                taken.add(plug.attribute)
    index = 0
    while f"{multi}[{index}]" in taken:
        index += 1
    return index


def create_render_layer(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Node:
    """A render layer of the nodes given, unless `empty`. The default layer
    stays the current one with `makeCurrent`, as when Maya has no window, and
    the layers are numbered in turn whatever `number` asks."""
    handled = ("name", "empty", "noRecurse", "number", "makeCurrent", "global")
    check_flags("createRenderLayer", flags, handled)
    scene = names.scene
    manager, _ = names.one("renderLayerManager")
    members: list[Node] = []
    if not flags.get("empty") and not flags.get("global"):
        members = _members(names, strings(args), not flags.get("noRecurse"))
    layers = [node for node in scene.nodes if node.type == "renderLayer"]
    order = max((int(node.attr("displayOrder").value) for node in layers), default=0)
    # The first layer goes by the type's name, the others are numbered
    name = in_namespace(names, "renderLayer")
    if flags.get("name") or name in scene._names():
        name = named(names, flags, "renderLayer")
    layer = create_named(names, wiring, "renderLayer", name)
    links = wiring()
    name = names.name(layer)
    plug = f"{names.name(manager)}.renderLayerId[{_free(links, manager, 'rlmi')}]"
    connect_attr(scene, links, (plug, f"{name}.identification"), {})
    joined = (f"{name}.message", "defaultRenderingList1.rendering")
    connect_attr(scene, links, joined, {"nextAvailable": True})
    set_attr(links, (f"{name}.displayOrder", order + 1), {})
    if flags.get("global"):
        set_attr(links, (f"{name}.global", True), {})
    for member in members:
        place = _free(links, member, "rlio")
        plug = f"{names.name(member)}.renderLayerInfo[{place}]"
        connect_attr(scene, links, (f"{name}.renderInfo", plug), {})
    if flags.get("makeCurrent"):
        log.warning("Legacy render layer '%s' is not part of the render setup", name)
    return layer
