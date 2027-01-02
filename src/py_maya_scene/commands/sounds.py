"""`sound`, the `audio` nodes of a scene, and the length of the files they
play."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from ..binary.wave import wave_seconds
from ..models.loading import expanded
from ..units import frames_per_second
from .edits import named, rename, set_attr, set_plug
from .flags import check_flags, single
from .node_edits import create_named

if TYPE_CHECKING:
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names

# The queries a file answers, by the attribute that holds each. Maya answers
# `sourceEnd` and `endTime` with what it computed last
_QUERIES = {
    "offset": "offset",
    "file": "filename",
    "mute": "mute",
    "sourceStart": "sourceStart",
    "sourceEnd": "sourceEnd",
    "endTime": "endFrame",
}


def _duration(scene: Scene, path: str) -> float:
    """How many frames a file lasts, with Maya's errors for no sound file."""
    place = expanded(path)
    if not place or not Path(place).is_file():
        raise RuntimeError("file is not a sound file")
    seconds = wave_seconds(place)
    if seconds is None:
        raise RuntimeError("cannot find file")
    return seconds * frames_per_second(scene.units.time)


def length(node: Node) -> float:
    """How many frames the file of a sound lasts, 0 for one not there."""
    path = str(node.attr("filename").value or "")
    if not Path(expanded(path)).is_file():
        return 0.0
    return _duration(node.scene, path)


def _make(
    names: Names,
    wiring: Callable[[], Wiring],
    flags: dict[str, Any],
    name_locked: list[Node],
) -> str:
    check_flags("sound", flags, ("file", "offset", "name"))
    path = flags.get("file")
    if path is None and not flags.get("name"):
        raise NotImplementedError("sound with no file and no name")
    offset = float(flags.get("offset") or 0)
    if path is not None:
        _duration(names.scene, str(path))
        for node in names.scene.nodes:
            # A sound of the same file serves again
            if node.type == "audio" and node.attr("filename").value == str(path):
                again = {flag: v for flag, v in flags.items() if flag != "file"}
                return _edit(names, wiring, node, again, name_locked)
    stem = Path(str(path)).stem if path is not None else ""
    given = {"name": flags.get("name") or stem}
    node = create_named(names, wiring, "audio", named(names, given, "audio"))
    name = names.name(node)
    # Maya works out where the sound ends later
    if offset:
        set_attr(wiring(), (f"{name}.offset", offset), {})
        set_attr(wiring(), (f"{name}.endFrame", offset), {})
    if path is not None:
        set_plug(wiring(), node, "filename", str(path))
    return name


def _edit(
    names: Names,
    wiring: Callable[[], Wiring],
    node: Node,
    flags: dict[str, Any],
    name_locked: list[Node],
) -> str:
    handled = ("edit", "file", "offset", "sourceStart", "sourceEnd", "endTime")
    check_flags("sound", flags, handled + ("mute", "name"))
    if {"offset", "sourceStart", "sourceEnd"} & set(flags):
        if wiring().taker(node, "shot") is not None:
            raise NotImplementedError(
                "sound -edit of the times of a sound a shot plays"
            )
    if flags.get("file") is not None:
        _duration(names.scene, str(flags["file"]))
        set_attr(
            wiring(),
            (f"{names.name(node)}.filename", str(flags["file"])),
            {"type": "string"},
        )
    name = names.name(node)
    moved = False
    for flag in ("offset", "sourceStart", "sourceEnd"):
        if flags.get(flag) is not None:
            set_attr(wiring(), (f"{name}.{flag}", float(flags[flag])), {})
            moved = True
    end = flags.get("endTime")
    if end is None and moved:
        end = (
            node.attr("offset").value
            + node.attr("sourceEnd").value
            - node.attr("sourceStart").value
        )
    if end is not None:
        set_attr(wiring(), (f"{name}.endFrame", float(end)), {})
    if flags.get("mute") is not None:
        set_attr(wiring(), (f"{name}.mute", bool(flags["mute"])), {})
    if flags.get("name"):
        rename(names.scene, names, (name, str(flags["name"])), {}, name_locked)
    return names.name(node)


def sound(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    name_locked: list[Node],
) -> Any:
    if not flags.get("query") and not flags.get("edit"):
        if args:
            raise NotImplementedError("sound of a node without edit or query")
        return _make(names, wiring, flags, name_locked)
    word = single("sound", args)
    node, _ = names.one(word)
    if node.type != "audio":
        raise NotImplementedError(f"sound of {word}, no audio node")
    if flags.get("edit"):
        return _edit(names, wiring, node, flags, name_locked)
    asked = [flag for flag, value in flags.items() if value and flag != "query"]
    if len(asked) != 1:
        raise NotImplementedError(f"sound -query with {sorted(asked)}")
    if asked == ["name"]:
        return names.name(node)
    if asked == ["length"]:
        path = node.attr("filename").value
        return _duration(names.scene, path) if path else 0.0
    check_flags("sound", flags, ("query", *_QUERIES))
    value = node.attr(_QUERIES[asked[0]]).value
    return (value or "") if asked == ["file"] else value
