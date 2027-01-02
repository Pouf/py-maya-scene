"""`shot`, the shots of the camera sequencer."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, Callable

from ..units import frames_per_second, round_half_away
from .attributes import value_of
from .edits import connect_attr, default_name, disconnect_attr, next_name, set_plug
from .flags import check_flags, strings
from .names import in_namespace
from .node_edits import create_named
from .sounds import length

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

log = logging.getLogger(__name__)

_MANAGER = "sequenceManager1"
_BAD_NAME = (
    "Invalid name, please use alpha numeric and _. The name cannot start with a number."
)
_INVALID = (
    "The given combination of flags is invalid. (see command documentation for details)"
)

# The flags that set an attribute of the shot as it is given
_PLAIN = {
    "startTime": "startFrame",
    "endTime": "endFrame",
    "sequenceStartTime": "sequenceStartFrame",
    "scale": "scale",
}
_KEPT = (
    *_PLAIN,
    "sequenceEndTime",
    "shotName",
    "track",
    "currentCamera",
    "linkAudio",
)
_SET = (*_KEPT, "unlinkAudio")
_ASKED = (*_KEPT, "sequenceDuration", "sourceDuration", "audio", "mute", "lock")
# The bits of `trackState`
_MUTE, _LOCK = 16, 32


def _frames(wiring: Wiring, node: Node) -> float:
    """How many frames of its camera a shot has."""
    return value_of(wiring, node, "endFrame") - value_of(wiring, node, "startFrame") + 1


def _span(wiring: Wiring, node: Node) -> tuple[float, float]:
    """The first and the last frame of a shot in the sequence. Maya rounds
    how long it lasts there."""
    first = value_of(wiring, node, "sequenceStartFrame")
    lasting = round_half_away(_frames(wiring, node) * value_of(wiring, node, "scale"))
    return first, first + lasting - 1


def _shots(wiring: Wiring, sequencer: Node) -> list[Node]:
    found = []
    for _, source, destination in wiring.entries(sequencer):
        if destination.node is sequencer and source.node.type == "shot":
            found.append(source.node)
    return found


def _sequencer(names: Names, wiring: Callable[[], Wiring]) -> Node:
    """The sequencer of the scene, made for its first shot."""
    found = [node for node in names.scene.nodes if node.type == "sequencer"]
    if len(found) > 1:
        raise NotImplementedError("shot in a scene of several sequencers")
    if found:
        return found[0]
    name = default_name(names, "sequencer")
    node = create_named(names, wiring, "sequencer", name)
    plugs = (f"{names.name(node)}.message", f"{_MANAGER}.sequences")
    connect_attr(names.scene, wiring(), plugs, {"nextAvailable": True})
    return node


def _count_tracks(names: Names, wiring: Callable[[], Wiring], track: int) -> None:
    """Give the track manager as many tracks as a new shot needs."""
    managers = [node for node in names.scene.nodes if node.type == "trackInfoManager"]
    if not managers:
        name = default_name(names, "trackInfoManager")
        managers.append(create_named(names, wiring, "trackInfoManager", name))
        plugs = (f"{names.name(managers[0])}.message", f"{_MANAGER}.trackInfoManager")
        connect_attr(names.scene, wiring(), plugs, {})
    there = managers[0].attr("trackInfo")._element_indices()
    for index in range(track):
        if index not in there:
            set_plug(wiring(), managers[0], f"trackInfo[{index}].title", "")


def _settle(wiring: Wiring, shot: Node) -> int:
    """Put a shot on the first track from its own up where no other shot is
    at the same time, and give the sequencer its range."""
    sequencer = wiring.taker(shot, "sequencer")
    shots = [shot] if sequencer is None else _shots(wiring, sequencer)
    first, last = _span(wiring, shot)
    taken = set()
    for other in shots:
        start, end = _span(wiring, other)
        if other is not shot and start <= last and end >= first:
            taken.add(value_of(wiring, other, "track"))
    track = own = value_of(wiring, shot, "track")
    while track in taken:
        track += 1
    if track != own:
        set_plug(wiring, shot, "track", track)
    if sequencer is not None:
        spans = [_span(wiring, other) for other in shots]
        set_plug(wiring, sequencer, "minFrame", min(start for start, _ in spans))
        set_plug(wiring, sequencer, "maxFrame", max(end for _, end in spans))
    return track


def _camera(names: Names, word: str) -> Node:
    """The camera shape of a name, the shape's or its transform's."""
    found = names.find(word)
    for node, _ in found[:1]:
        for shape in (node, *node.children):
            if shape.type == "camera":
                return shape
    raise RuntimeError(_INVALID)


def _sound(names: Names, word: str) -> Node:
    found = names.find(word)
    if not found or found[0][0].type != "audio":
        raise RuntimeError(_INVALID)
    return found[0][0]


def _link(wiring: Wiring, node: Node, shot: Node, plug: str) -> None:
    driver = wiring.driver(shot, shot._short_name(plug))
    if driver is not None and driver.node is node:
        return
    names = wiring.names
    plugs = (f"{names.name(node)}.message", f"{names.name(shot)}.{plug}")
    connect_attr(names.scene, wiring, plugs, {"force": True})


def _check_sound(wiring: Wiring, sound: Node, shot: Node) -> None:
    for _, source, destination in wiring.entries(sound):
        other = destination.node
        if source.node is sound and other.type == "shot" and other is not shot:
            raise NotImplementedError(f"shot with {sound.name}, which {other.name} has")


def _sound_follows(wiring: Wiring, shot: Node, longest: float | None) -> None:
    """Trim the sound of a shot to what the shot lasts in the sequence, from
    the start of its file when no `longest` is given. Else a sound linked
    before grows up to that length only."""
    driver = wiring.driver(shot, "aud")
    if driver is None:
        return
    sound = driver.node
    first, last = _span(wiring, shot)
    if longest is None:
        set_plug(wiring, sound, "sourceStart", 0)
    end = value_of(wiring, sound, "sourceStart") + last - first + 1
    if longest is not None:
        kept = value_of(wiring, sound, "sourceEnd")
        if end > kept:
            # Maya measures the place left in the sequence, not in the file
            end = kept if kept >= longest else min(last + 1, longest)
    for name, value in (("offset", first), ("sourceEnd", end), ("endFrame", last + 1)):
        set_plug(wiring, sound, name, value)


def _give(
    names: Names,
    wiring: Callable[[], Wiring],
    shot: Node,
    flags: dict[str, Any],
    longest: float | None = None,
) -> None:
    """Set what the flags give a shot, one after the other. The sound it has
    follows each time, `longest` the frames its file lasts."""
    for flag, name in _PLAIN.items():
        if flag in flags:
            set_plug(wiring(), shot, name, flags[flag])
            if longest is not None:
                _sound_follows(wiring(), shot, longest)
    frames = _frames(wiring(), shot)
    if "sequenceEndTime" in flags and frames:
        first = value_of(wiring(), shot, "sequenceStartFrame")
        # Maya counts in ticks
        frame = names.scene.units.size("time")
        end = round_half_away(float(flags["sequenceEndTime"]) * frame)
        lasting = end - round_half_away(first * frame) + frame
        scale = lasting / (frames * frame)
        if lasting > 0 and scale > 0:
            set_plug(wiring(), shot, "scale", scale)
            if longest is not None:
                _sound_follows(wiring(), shot, longest)
    if "shotName" in flags:
        set_plug(wiring(), shot, "shotName", flags["shotName"])
    if "track" in flags:
        set_plug(wiring(), shot, "track", flags["track"])
    if flags.get("unlinkAudio"):
        driver = wiring().driver(shot, "aud")
        if driver is not None:
            plugs = (f"{names.name(driver.node)}.message", f"{names.name(shot)}.audio")
            disconnect_attr(names.scene, wiring(), plugs, {})
    for flag, find, plug in (
        ("currentCamera", _camera, "currentCamera"),
        ("linkAudio", _sound, "audio"),
    ):
        if flag in flags:
            _link(wiring(), find(names, str(flags[flag])), shot, plug)


def _make(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    playback: Callable[[], tuple[float, float]],
) -> Node:
    """A new shot, over the playback range with no start and no end."""
    check_flags("shot", flags, _SET)
    words = strings(args)
    if len(words) > 1:
        raise NotImplementedError("shot of several names")
    if words and not re.match(r"[A-Za-z_][A-Za-z0-9_]+$", words[0]):
        raise RuntimeError(_BAD_NAME)
    # What they name is looked for before anything is made
    if "currentCamera" in flags:
        _camera(names, str(flags["currentCamera"]))
    if "linkAudio" in flags:
        _sound(names, str(flags["linkAudio"]))
    if "startTime" not in flags and "endTime" not in flags:
        start, end = playback()
        flags = {**flags, "startTime": start, "endTime": end}
    sequencer = _sequencer(names, wiring)
    name = default_name(names, "shot")
    if words:
        name = in_namespace(names, words[0])
        if name in names.scene._names():
            name = next_name(names.scene, name)
    shot = create_named(names, wiring, "shot", name)
    # The first frame at 24 frames per second
    first = frames_per_second(names.scene.units.time) / 24
    set_plug(wiring(), shot, "sequenceStartFrame", first)
    set_plug(wiring(), shot, "wResolution", 1024)
    # Maya passes over the name given
    flags = {**flags, "shotName": names.name(shot)}
    if "linkAudio" in flags and (
        "currentCamera" not in flags
        or wiring().taker(_sound(names, str(flags["linkAudio"])), "shot") is not None
    ):
        # Maya leaves it to the shot that has it, and gives none to a new shot
        # of no camera
        del flags["linkAudio"]
    _give(names, wiring, shot, flags)
    plugs = (f"{names.name(shot)}.message", f"{names.name(sequencer)}.shots")
    connect_attr(names.scene, wiring(), plugs, {"nextAvailable": True})
    _count_tracks(names, wiring, _settle(wiring(), shot))
    _sound_follows(wiring(), shot, None)
    return shot


def _ask(wiring: Wiring, shot: Node, flags: dict[str, Any]) -> Any:
    check_flags("shot", flags, ("query", *_ASKED))
    asked = [flag for flag in flags if flag != "query"]
    if not asked:
        log.warning("No valid query flags were specified.")
        return None
    if len(asked) > 1:
        raise NotImplementedError(f"shot -query with {sorted(asked)}")
    flag = asked[0]
    if flag in (*_PLAIN, "shotName", "track"):
        return value_of(wiring, shot, _PLAIN.get(flag, flag))
    if flag in ("mute", "lock"):
        bit = _MUTE if flag == "mute" else _LOCK
        return bool(value_of(wiring, shot, "trackState") & bit)
    if flag == "sourceDuration":
        return _frames(wiring, shot)
    first, last = _span(wiring, shot)
    if flag == "sequenceEndTime":
        return last
    if flag == "sequenceDuration":
        return last - first + 1
    driver = wiring.driver(shot, "ccm" if flag == "currentCamera" else "aud")
    if driver is None:
        return None
    node = driver.node
    if flag == "currentCamera" and node.parent is not None:
        node = node.parent
    return wiring.names.name(node)


def shot(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    playback: Callable[[], tuple[float, float]],
) -> Any:
    """Makes a shot, or with `edit` and `query` changes or tells what one
    holds. Maya also moves the current time to the shot, which is left."""
    if not flags.get("query") and not flags.get("edit"):
        return names.name(_make(names, wiring, args, flags, playback))
    words = strings(args)
    if not words and flags.get("query"):
        raise RuntimeError("No valid query flags were specified.")
    sound = None
    if flags.get("edit") and "linkAudio" in flags:
        sound = _sound(names, str(flags["linkAudio"]))
    found = names.find(words[0]) if len(words) == 1 else []
    if not found or found[0][0].type != "shot":
        raise RuntimeError("A single shot node must be specified.")
    node = found[0][0]
    if flags.get("query"):
        return _ask(wiring(), node, flags)
    check_flags("shot", flags, ("edit", *_SET))
    longest = None
    if sound is not None:
        _check_sound(wiring(), sound, node)
    elif {*_PLAIN, "sequenceEndTime"} & set(flags):
        driver = wiring().driver(node, "aud")
        if driver is not None:
            _check_sound(wiring(), driver.node, node)
            # Told first, since the length of some files is not read
            longest = length(driver.node)
    _give(names, wiring, node, flags, longest)
    _settle(wiring(), node)
    if sound is not None:
        _sound_follows(wiring(), node, None)
    return None
