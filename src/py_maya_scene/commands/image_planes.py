"""`imagePlane`, which shows an image in front of a camera or in the scene."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from ..models.attribute import Attribute
from ..models.node import Node
from .attributes import value_of
from .connections import Wiring
from .edits import connect_attr, next_name, set_plug
from .flags import check_flags, strings
from .names import Names, in_namespace
from .node_edits import create_named
from .nodes import is_a
from .session import color_space

# What Maya reads the size of an image from, the first bytes of the file
_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8"
_EXR = b"\x76\x2f\x31\x01"


def _jpeg_size(data: bytes) -> tuple[int, int]:
    at = 2
    while at + 9 < len(data) and data[at] == 0xFF:
        kind = data[at + 1]
        # The start of a frame, other than the tables that share its range
        if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
            height = int.from_bytes(data[at + 5 : at + 7], "big")
            return int.from_bytes(data[at + 7 : at + 9], "big"), height
        at += 2 + int.from_bytes(data[at + 2 : at + 4], "big")
    raise NotImplementedError("imagePlane of a JPEG that tells no size")


def _exr_size(data: bytes) -> tuple[int, int]:
    mark = b"\0dataWindow\0box2i\0"
    start = data.find(mark)
    if start < 0:
        raise NotImplementedError("imagePlane of an EXR that tells no size")
    start += len(mark) + 4
    box = []
    for at in range(start, start + 16, 4):
        box.append(int.from_bytes(data[at : at + 4], "little", signed=True))
    return box[2] - box[0] + 1, box[3] - box[1] + 1


def _pixels(path: str) -> tuple[int, int] | None:
    """The width and height of an image, None when there is no such file."""
    path = os.path.expandvars(path)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as file:
        data = file.read(1 << 20)
    if data.startswith(_PNG):
        width = int.from_bytes(data[16:20], "big")
        return width, int.from_bytes(data[20:24], "big")
    if data.startswith(_JPEG):
        return _jpeg_size(data)
    if data.startswith(_EXR):
        return _exr_size(data)
    raise NotImplementedError(f"imagePlane of {path}, not a PNG, JPEG or EXR")


def computes(attribute: Attribute) -> bool:
    spec = attribute.spec
    if spec is None or attribute.node.type != "imagePlane":
        return False
    return spec.short_name in ("cvx", "cvy")


def output(wiring: Wiring, attribute: Attribute) -> int:
    """How many pixels of its image a plane shows along one side, all of them
    while it says -1, which Maya does not save."""
    node = attribute.node
    kept = attribute.value
    if kept != -1:
        return kept
    found = _pixels(str(value_of(wiring, node, "imageName") or ""))
    return kept if found is None else found[attribute.name == "cvy"]


def _camera(names: Names, word: str) -> Node:
    """The shape of a camera."""
    found = names.find(word)
    if len(found) == 1:
        node = found[0][0]
        for shape in [node] if node._is_shape else node.children:
            if is_a(shape, "camera"):
                return shape
    raise RuntimeError(f"Camera '{word}' is not a valid camera.")


def image_plane(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> list[Node]:
    """A plane that shows an image, under a camera or on its own, its
    transform and its shape."""
    handled = (
        *("name", "camera", "fileName", "width", "height"),
        *("lookThrough", "showInAllViews"),
    )
    check_flags("imagePlane", flags, handled)
    if strings(args):
        raise NotImplementedError("imagePlane of a node")
    image = str(flags.get("fileName") or "")
    sized = flags.get("width") is not None or flags.get("height") is not None
    if image and sized:
        raise RuntimeError("Can't use -fileName and -width/-height flags at same time.")
    camera = None
    if flags.get("camera"):
        camera = _camera(names, str(flags["camera"]))
    through = ":perspShape"
    if flags.get("lookThrough"):
        through = names.name(_camera(names, str(flags["lookThrough"])))
    # 100 pixels of the image for a unit
    found = _pixels(image) or (1000, 1000)
    size = found[0] / 100.0, found[1] / 100.0
    if flags.get("width") is not None:
        size = float(flags["width"]), size[1]
    if flags.get("height") is not None:
        size = size[0], float(flags["height"])

    name = str(flags.get("name") or "imagePlane")
    if name[-1].isdigit():
        # Maya then numbers the transform by the names the session has seen
        raise NotImplementedError("imagePlane with a name that ends with a digit")
    scene = names.scene
    named = next_name(scene, in_namespace(names, f"{name}1"))
    # A plane of a camera lies in the space of its shape
    transform = scene._create_node("transform", named, camera)
    number = int(named[len(named.rstrip("0123456789")) :])
    if flags.get("name"):
        number += 1
    shape_name = in_namespace(names, f"{name}Shape{number}")
    path = names.name(transform)
    shape = create_named(names, wiring, "imagePlane", shape_name, path)
    shown = names.name(shape)
    if image:
        set_plug(wiring(), shape, "imageName", image)
    if flags.get("showInAllViews") is False:
        set_plug(wiring(), shape, "displayOnlyIfCurrent", True)
    if camera is not None:
        for side, film in (("sizeX", "hfa"), ("sizeY", "vfa")):
            set_plug(wiring(), shape, side, value_of(wiring(), camera, film))
    linear = scene.units.size("linear")
    set_plug(wiring(), shape, "width", size[0] / linear)
    set_plug(wiring(), shape, "height", size[1] / linear)
    set_plug(wiring(), shape, "colorSpace", color_space(image))
    if camera is None:
        set_plug(wiring(), shape, "lockedToCamera", False)
        ends = (f"{through}.message", f"{shown}.lookThroughCamera")
        connect_attr(scene, wiring(), ends, {})
    else:
        ends = (f"{shown}.message", f"{names.name(camera)}.imagePlane")
        connect_attr(scene, wiring(), ends, {"nextAvailable": True})
    return [transform, shape]
