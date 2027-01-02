"""`gravity`, a field that pulls the objects connected to it."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from ..models.node import Node
from .components import is_component
from .connections import Wiring
from .edits import connect_attr, named, next_name, set_attr
from .flags import COMMAND_ERROR, check_flags, strings
from .names import Names, in_namespace
from .node_edits import create_named
from .nodes import _intermediate, is_a

log = logging.getLogger(__name__)

# The attribute each flag sets, with the value Maya gives it
_VALUES = {
    "magnitude": 9.8,
    "attenuation": 0.0,
    "directionX": 0.0,
    "directionY": -1.0,
    "directionZ": 0.0,
}


def _connector(names: Names, wiring: Callable[[], Wiring], shape: Node) -> Node:
    """The node that gives the fields of a mesh its points, made once."""
    taker = wiring().taker(shape, "geoConnector")
    if taker is not None:
        return taker
    scene = names.scene
    name = next_name(scene, in_namespace(names, "geoConnector1"))
    node = create_named(names, wiring, "geoConnector", name)
    made, owner = names.name(node), names.name(shape)
    for source, end in (
        (":time1.outTime", "currentTime"),
        (f"{owner}.outMesh", "localGeometry"),
        (f"{owner}.worldMatrix", "worldMatrix"),
        (f"{owner}.message", "owner"),
    ):
        connect_attr(scene, wiring(), (source, f"{made}.{end}"), {})
    return node


def _owner(names: Names, word: str) -> tuple[Node, str]:
    """The mesh a field is put on and the path of its transform."""
    node, path = names.one(word)
    shapes = node.children if node.is_transform else [node]
    for shape in shapes:
        if shape.type == "mesh" and not _intermediate(shape):
            return shape, path if node.is_transform else path.rpartition("|")[0]
        if shape.is_transform or is_a(shape, "controlPoint"):
            raise NotImplementedError(f"gravity on {word}, which holds {shape.name}")
    log.warning(
        "%s Selected object cannot own a field/emitter/collision. Object must be a "
        "surface, mesh, or (for fields or emitters) particle object.",
        word,
    )
    raise RuntimeError(COMMAND_ERROR)


def gravity(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> tuple[Node, list[str]]:
    """A gravity field, at a place of its own or under an object that it
    follows, and what Maya answers, the object before the field."""
    check_flags("gravity", flags, ("name", "position", *_VALUES))
    words = strings(args)
    if len(words) > 1 or (words and is_component(names, words[0])):
        raise NotImplementedError("gravity of several objects or of components")
    shape = parent = None
    if words:
        if flags.get("position") is not None:
            raise NotImplementedError("gravity of an object with a position")
        shape, parent = _owner(names, words[0])
    name = named(names, flags, "gravityField")
    node = create_named(names, wiring, "gravityField", name, parent)
    made = names.name(node)
    for flag, value in _VALUES.items():
        value = flags[flag] if flags.get(flag) is not None else value
        set_attr(wiring(), (f"{made}.{flag}", value), {})
    if shape is None or parent is None:
        if flags.get("position") is not None:
            set_attr(wiring(), (f"{made}.translate", *flags["position"]), {})
        return node, [made]
    given = names.name(_connector(names, wiring, shape))
    for source, end in (("ocd", "ocd"), ("ocl", "t"), ("pos", "opd"), ("vel", "ovd")):
        ends = (f"{given}.{source}", f"{made}.{end}")
        connect_attr(names.scene, wiring(), ends, {})
    owner = shape.parent
    assert owner is not None  # the transform of the shape
    return node, [names.name(owner), made]
