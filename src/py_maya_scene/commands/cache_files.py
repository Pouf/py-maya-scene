"""`cacheFile` and `cacheFileCombine`, the nodes that play the files of a
geometry cache. The files themselves are only read."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from typing import Any, NamedTuple
from xml.etree import ElementTree

from ..models.node import Node
from ..units import CONVERSION_TICKS, frames_per_second
from .connections import Plug, Wiring
from .edits import alias_attr, connect_attr, default_name, set_attr, set_plug
from .flags import check_flags, several, strings
from .history import list_history
from .names import Names
from .node_edits import create_named
from .nodes import is_a

log = logging.getLogger(__name__)

_NO_FILE = "The file name flag is required when querying channel names."
_EXTENSIONS = (".xml", ".mcx", ".mcc")


class _Description(NamedTuple):
    folder: str  # ends with a slash
    name: str
    channels: list[str]
    start: int  # in ticks, like the two below
    end: int
    step: int
    per_frame: int
    one_file: bool
    extension: str
    notes: list[str]


def _description(folder: str, name: str) -> _Description:
    """What the XML file beside a cache tells of it."""
    path = os.path.expandvars(f"{folder}{name}.xml")
    if not os.path.isfile(path):
        # Maya then looks in the data folder of the session's project
        raise NotImplementedError(f"cacheFile of {path}, which is not there")
    try:
        root = ElementTree.parse(path).getroot()
    except ElementTree.ParseError:
        raise NotImplementedError(f"cacheFile of {path}, which is no XML") from None
    kind, per_frame = root.find("cacheType"), root.find("cacheTimePerFrame")
    channels = root.findall("Channels/*")
    if kind is None or per_frame is None or not channels:
        raise NotImplementedError(f"cacheFile of {path}, which tells no channels")
    # Maya goes by the channels, not by the range of the whole file
    starts = [int(channel.get("StartTime", "0")) for channel in channels]
    ends = [int(channel.get("EndTime", "0")) for channel in channels]
    return _Description(
        folder,
        name,
        [channel.get("ChannelName", "") for channel in channels],
        min(starts),
        max(ends),
        int(channels[0].get("SamplingRate", "0")),
        int(per_frame.get("TimePerFrame", "0")),
        kind.get("Type") == "OneFile",
        kind.get("Format", ""),
        [extra.text or "" for extra in root.findall("extra")],
    )


def _named_description(flags: dict[str, Any]) -> _Description:
    """That of the cache `fileName` and `directory` name."""
    path = str(flags.get("fileName") or "").replace("\\", "/")
    if flags.get("directory"):
        if "$" in str(flags["directory"]):
            raise NotImplementedError("cacheFile -directory with a variable")
        path = f"{str(flags['directory']).rstrip('/')}/{path}"
    folder, slash, name = path.rpartition("/")
    base, extension = os.path.splitext(name)
    if extension in _EXTENSIONS:
        name = base
    elif not flags.get("directory"):
        raise NotImplementedError(f"cacheFile of {path}, with no extension")
    return _description(folder + slash, name)


def _files(found: _Description) -> list[str]:
    """The files of a cache that are there, its description first."""
    start = found.folder + found.name
    names = [f"{start}.xml"]
    if found.one_file:
        names.append(f"{start}.{found.extension}")
    else:
        if not found.step or not found.per_frame:
            raise NotImplementedError("cacheFile -query -fileName with no rate")
        if found.step % found.per_frame or found.start % found.per_frame:
            raise NotImplementedError("cacheFile -query -fileName between frames")
        for ticks in range(found.start, found.end + 1, found.step):
            frame = ticks // found.per_frame
            names.append(f"{start}Frame{frame}.{found.extension}")
    for name in names:
        if not os.path.isfile(os.path.expandvars(name)):
            raise NotImplementedError(f"cacheFile -query -fileName without {name}")
    return names


def _shapes(wiring: Wiring, node: Node) -> list[str]:
    """The shapes the outputs of a cache reach, the first of each."""
    names = wiring.names
    found = []
    for _, source, destination in wiring.entries(node):
        if source.node is not node or not source.attribute.startswith("ocd["):
            continue
        taker = names.name(destination.node)
        for name in list_history(wiring, (taker,), {"future": True}) or []:
            if is_a(names.one(name)[0], "deformableShape"):
                if name not in found:
                    found.append(name)
                break
    return found


def _query(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    handled = ("query", "fileName", "channelName", "geometry", "cacheInfo")
    check_flags("cacheFile", flags, (*handled, "descriptionFileName"))
    given = flags.get("fileName")
    if flags.get("channelName") and isinstance(given, str):
        path = os.path.expandvars(given)
        if not given.endswith(_EXTENSIONS) or not os.path.isfile(path):
            raise RuntimeError(_NO_FILE)
        return _named_description({"fileName": given}).channels
    words = strings(args)
    if flags.get("channelName") and (not words or "." in words[0]):
        raise RuntimeError(_NO_FILE)
    nodes = [wiring.names.one(word)[0] for word in words]
    if not nodes or nodes[0].type != "cacheFile":
        raise RuntimeError("Must specify or select a cache file node.")
    node = nodes[0]
    if flags.get("geometry"):
        return _shapes(wiring, node) or None
    found = _description(node.attr("cachePath").value, node.attr("cacheName").value)
    if flags.get("channelName"):
        return found.channels
    if flags.get("fileName"):
        return _files(found)
    if flags.get("descriptionFileName"):
        return _files(found)[:1]
    if flags.get("cacheInfo"):
        return found.notes
    return None


def _taken(wiring: Wiring, words: list[str]) -> None:
    """Raise Maya's errors for plugs a cache can't drive."""
    names = wiring.names
    for word in words:
        node_name, _, attribute = word.partition(".")
        found = names.find(node_name)
        plug = found[0][0].attr(attribute) if found and attribute else None
        if plug is None or plug.spec is None:
            text = f"Attribute {word} not found."
            raise RuntimeError(f"{text}\n{text}")
        if plug.spec.kind != "other":
            raise RuntimeError(
                f"Attribute {word} is not a cachable type. Cachable attribute "
                f"types are: vectorArray.\nAttribute {word} not found."
            )
        if plug.locked or wiring.into(plug) is not None:
            raise RuntimeError(
                f"Cannot connect to {word}. It is locked or already connected."
            )


def cache_file(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Any:
    """Make the node that plays a cache, with `createCacheNode`, connected to
    the plugs of `inAttr` with `attachFile`, or query one."""
    if flags.get("query"):
        return _query(wiring(), args, flags)
    handled = ("createCacheNode", "attachFile", "fileName", "directory")
    check_flags("cacheFile", flags, (*handled, "channelName", "inAttr"))
    if not flags.get("createCacheNode") and not flags.get("attachFile"):
        raise NotImplementedError("cacheFile writing a cache")
    plugs = [str(word) for word in several(flags.get("inAttr"))]
    if flags.get("attachFile"):
        if not plugs:
            raise RuntimeError(
                "The -inAttr/-ia flag is required when the -attachFile flag is used."
            )
        _taken(wiring(), plugs)
        if len(plugs) > max(len(several(flags.get("channelName"))), 1):
            raise NotImplementedError("cacheFile of plugs with no channel")
    found = _named_description(flags)
    base = re.sub(r"\W", "_", found.name)
    default = default_name(names, f"{base}Cache")
    node = create_named(names, wiring, "cacheFile", default)
    name = names.name(node)
    set_plug(wiring(), node, "cacheName", found.name)
    set_plug(wiring(), node, "cachePath", found.folder)
    channels = [str(word) for word in several(flags.get("channelName"))]
    if flags.get("attachFile"):
        channels = channels[: len(plugs)]
    for index, channel in enumerate(channels):
        if channel not in found.channels:
            log.warning("Channel %s was not found.", channel)
            continue
        set_plug(wiring(), node, f"channel[{index}]", channel)
    rate = frames_per_second(names.scene.units.time)
    for attribute, ticks in (
        ("originalStart", found.start),
        ("originalEnd", found.end),
        ("sourceStart", found.start),
        ("sourceEnd", found.end),
        ("startFrame", found.start),
    ):
        frame = ticks * rate / CONVERSION_TICKS
        set_attr(wiring(), (f"{name}.{attribute}", frame), {})
    connect_attr(names.scene, wiring(), (":time1.outTime", f"{name}.time"), {})
    # Maya takes the time out of the history of what the cache gives
    set_attr(wiring(), (":time1.isHistoricallyInteresting", 0), {})
    if flags.get("attachFile"):
        for index, plug in enumerate(plugs):
            ends = (f"{name}.outCacheData[{index}]", plug)
            connect_attr(names.scene, wiring(), ends, {})
    return name


def _upstream(wiring: Wiring, word: str, kind: str) -> Node | None:
    """The first node of a type in the history of an object."""
    for name in list_history(wiring, (word,), {}) or []:
        node, _ = wiring.names.one(name)
        if node.type == kind:
            return node
    return None


def _joined(wiring: Callable[[], Wiring], blend: str, name: str, index: int) -> None:
    """Connect a cache to a blend, at a place of its own."""
    scene = wiring().names.scene
    for source, destination in (
        ("start", "start"),
        ("end", "end"),
        ("inRange", "range"),
    ):
        plug = f"{blend}.cacheData[{index}].{destination}"
        connect_attr(scene, wiring(), (f"{name}.{source}", plug), {})
    weight = f"{blend}.cacheData[{index}].weight"
    set_attr(wiring(), (weight,), {"keyable": True})
    set_attr(wiring(), (f"{name}.track", 1), {})


def _combine(
    names: Names, wiring: Callable[[], Wiring], cache: Node, chosen: Callable[..., None]
) -> str:
    """Put a blend between a cache and what it drives."""
    scene, name = names.scene, names.name(cache)
    outputs: list[tuple[int, Plug]] = []
    driven: list[Plug] = []
    for _, source, destination in wiring().entries(cache):
        if source.node is not cache:
            continue
        if source.attribute.startswith("ocd["):
            outputs.append((int(source.attribute[4:-1]), destination))
        elif source.attribute == "ir":
            driven.append(destination)
        else:
            raise NotImplementedError(f"cacheFileCombine of {name}, which drives more")
    made = create_named(names, wiring, "cacheBlend", default_name(names, "cacheBlend"))
    blend = names.name(made)
    for index, destination in outputs:
        taker = wiring().name(destination)
        output = f"{name}.outCacheData[{index}]"
        ends = (output, f"{blend}.inCache[{index}].vectorArray[0]")
        connect_attr(scene, wiring(), ends, {})
        ends = (f"{blend}.outCacheData[{index}]", taker)
        connect_attr(scene, wiring(), ends, {"force": True})
    for destination in driven:
        taker = wiring().name(destination)
        connect_attr(scene, wiring(), (f"{blend}.inRange", taker), {"force": True})
    _joined(wiring, blend, name, 0)
    if len(outputs) == 1:
        alias_attr(scene, wiring(), (name, f"{blend}.cacheData[0].weight"), {})
    chosen(made)
    return blend


def _held(node: Node) -> int:
    """How many caches a blend holds."""
    return len(node.attr("cacheData")._element_indices())


def cache_file_combine(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    chosen: Callable[..., None],
) -> Any:
    """Make the blend that combines the caches of objects, connect one more to
    it with `connectCache`, or with `query` name it. `chosen` selects."""
    words = strings(args)
    for word in words:
        names.one(word)
    if flags.get("query"):
        check_flags("cacheFileCombine", flags, ("query", "layerNode", "nextAvailable"))
        for word in words:
            found = _upstream(wiring(), word, "cacheBlend")
            if found is None:
                continue
            if flags.get("layerNode"):
                return [names.name(found)]
            if flags.get("nextAvailable"):
                return _held(found)
        return None
    if flags.get("edit"):
        check_flags("cacheFileCombine", flags, ("edit", "connectCache"))
        if "connectCache" not in flags:
            return None
        given = names.find(str(flags["connectCache"]))
        text = "Argument to the connectCache flag must be a cacheFile node."
        if not given:
            text = f"No match found for {flags['connectCache']}.\n{text}"
        if not given or given[0][0].type != "cacheFile":
            raise RuntimeError(text)
        if all(_upstream(wiring(), word, "cacheBlend") is None for word in words):
            return 0
        node, _ = names.one(words[0])
        if len(words) > 1 or node.type != "cacheBlend":
            raise NotImplementedError(f"cacheFileCombine edit of {words}")
        return _add(names, wiring, node, given[0][0])
    check_flags("cacheFileCombine", flags, ())
    made = []
    for word in words:
        if _upstream(wiring(), word, "cacheBlend") is not None:
            log.warning("Skipping %s. Already has a cache combine layer.", word)
            continue
        cache = _upstream(wiring(), word, "cacheFile")
        if cache is None:
            log.warning("Skipping %s since it has no cache file to be combined.", word)
            continue
        made.append(_combine(names, wiring, cache, chosen))
    return made or None


def _add(names: Names, wiring: Callable[[], Wiring], node: Node, cache: Node) -> int:
    """Connect a cache to a blend, which then plays it alone. Its place."""
    scene, blend, name = names.scene, names.name(node), names.name(cache)
    for _, source, _ in wiring().entries(cache):
        if source.node is cache:
            # Maya crashes on one the blend holds already
            raise NotImplementedError(f"cacheFileCombine of {name}, connected already")
    outputs = node.attr("inCache")._element_indices()
    if outputs not in ([], [0]):
        raise NotImplementedError(f"cacheFileCombine on {blend}, of several channels")
    index = _held(node)
    ends = (f"{name}.outCacheData[0]", f"{blend}.inCache[0].vectorArray[{index}]")
    connect_attr(scene, wiring(), ends, {})
    _joined(wiring, blend, name, index)
    weight = f"{blend}.cacheData[{index}].weight"
    alias_attr(scene, wiring(), (name, weight), {})
    for place in range(index + 1):
        plug = f"{blend}.cacheData[{place}].weight"
        set_attr(wiring(), (plug, 1 if place == index else 0), {})
    return index
