"""`listAnimatable` and `mute`, on the plugs of nodes that can be animated."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ..attribute_paths import path_name
from .attributes import _aliased, _details, _indices, resolved
from .flags import check_flags, strings
from .nodes import plug_name

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from .connections import Wiring

log = logging.getLogger(__name__)


def _animatable(wiring: Wiring, args: tuple[Any, ...]) -> list[Attribute]:
    """The keyable plugs of the nodes and of their shapes, the elements that
    exist for a multi, without those that are locked or hold no number."""
    found = []
    for word in strings(args):
        if "." in word:
            plug = wiring.plug(word)
            found += _keyable(wiring, plug.node, plug.attribute)
            continue
        top, _ = wiring.names.one(word)
        shapes = [child for child in top.children if child._is_shape]
        for node in (top, *shapes):
            if node.type == "mesh":
                # Its other plugs are not listed, as what Maya hides
                found += _keyable(wiring, node, "clst")
                continue
            for short_name, spec in node._specs().items():
                if spec.parent is None:
                    found += _keyable(wiring, node, short_name)
    return found


def _keyable(wiring: Wiring, node: Node, path: str) -> list[Attribute]:
    """The keyable plugs with no lock at a path and under it."""
    attribute = node.attr(path)
    spec = attribute.spec
    if spec is None or spec.kind in ("string", "message", "other"):
        return []
    paths = [path]
    if spec.multi and not path.endswith("]"):
        paths = [f"{path}[{i}]" for i in _indices(wiring, attribute)]
    found = []
    for path in paths:
        if spec.children:
            for child in spec.children:
                found += _keyable(wiring, node, f"{path}.{child}")
            continue
        plug = node.attr(path)
        if plug.keyable and not plug.locked:
            details = _details(plug)
            if details.connectable and not details.hidden:
                found.append(plug)
    return found


def list_animatable(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    """The plugs of the nodes that can be keyed, by attribute name, or with
    `type` the types of their nodes."""
    check_flags("listAnimatable", flags, ("type",))
    plugs = _animatable(wiring, args)
    if flags.get("type"):
        return sorted({plug.node.type for plug in plugs}) or None
    listed = []
    for plug in plugs:
        node = plug.node
        place = node.path if node.is_dag else node.name
        name = plug_name(node, path_name(plug._path))
        listed.append((name, place, _aliased(node).get(name, name)))
    return [f"{place}.{shown}" for _, place, shown in sorted(listed)] or None


def mute(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> bool | None:
    """Whether the animation of a plug is muted, `None` for a plug with
    none. Muting plugs is refused."""
    check_flags("mute", flags, ("query",))
    if not flags.get("query"):
        raise NotImplementedError("mute without query")
    words = strings(args)
    if not words:
        raise RuntimeError("Objects to mute must be selected or specified.")
    if len(words) > 1 or "." not in words[0]:
        raise RuntimeError("Only one channel can be queried at a time.")
    plug = wiring.plug(words[0])
    attribute = plug.node.attr(plug.attribute)
    driven = wiring.into(attribute)
    if driven is None:
        log.warning("Skipping non-animated channel '%s'.", wiring.name(plug))
        return None
    source = driven[1].node
    return source.type == "mute" and bool(resolved(wiring, source.attr("mute")))
