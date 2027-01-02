"""Commands on the scene itself: `file`, `fileInfo`, its units, namespaces, time
and playback range."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, Callable

from ..storage.base import MAYA_FILE_TYPES
from ..units import ANGLE_NAMES, LINEAR_NAMES, short_unit_name, unit_size
from .attributes import get_attr
from .edits import set_attr
from .flags import COMMAND_ERROR, check_flags, no_more, single, strings
from .references import file_names, find_reference, shown_file

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names

log = logging.getLogger(__name__)

_FILE_FLAGS = (
    "query",
    "sceneName",
    "list",
    "type",
    "reference",
    "namespace",
    "parentNamespace",
    "referenceNode",
    "deferReference",
)


def file(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """What `file -query` tells of the scene, or of a referenced file."""
    check_flags("file", flags, _FILE_FLAGS)
    scene = names.scene
    if args:
        (name,) = strings(args)
        known, _ = find_reference(names, name)
        if flags.get("namespace"):
            return known.value.namespace
        if flags.get("parentNamespace"):
            return [known.space]
        if flags.get("referenceNode"):
            return known.node.name
        if flags.get("deferReference"):
            return known.loaded is None
        if flags.get("reference"):
            loaded = known.loaded
            made = [] if loaded is None else [node for _, node in loaded.made]
            return [
                shown_file(one, path)
                for one, path in file_names(names)
                if any(one.node is node for node in made)
            ]
    elif flags.get("sceneName"):
        return "" if scene.path is None else scene.path.resolve().as_posix()
    elif flags.get("list"):
        paths = [shown_file(one, path) for one, path in file_names(names)]
        return [
            "" if scene.path is None else scene.path.resolve().as_posix(),
            *paths,
        ]
    elif flags.get("type"):
        return [MAYA_FILE_TYPES[scene._format]]
    elif flags.get("reference"):
        return [
            shown_file(one, path)
            for one, path in file_names(names)
            if one.parent is None
        ]
    raise NotImplementedError("file query with none of its handled flags")


def file_info(scene: Scene, args: tuple[Any, ...], flags: dict[str, Any]) -> list[str]:
    check_flags("fileInfo", flags, ())
    info = scene.file_info
    if args:
        # One key, nothing when the file lacks it
        words = strings(args)
        if len(words) != 1:
            raise RuntimeError("In query mode, fileInfo expects only a keyword")
        key = words[0]
        return [info[key]] if key in info else []
    listed = []
    for key, value in info.items():
        listed += [key, value]
    return listed


def current_time(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> float:
    """The scene's time in its unit, `time1.outTime`, or set it."""
    check_flags("currentTime", flags, ("query", "edit", "update"))
    if "update" in flags and (flags.get("query") or not args):
        return get_attr(wiring, ("time1.outTime",), {})
    if flags.get("query") and flags.get("edit") and not args:
        raise RuntimeError("Query and edit flags cannot be combined")
    if flags.get("query"):
        if args or len(flags) > 1:
            raise RuntimeError("Query flag must appear alone")
        return get_attr(wiring, ("time1.outTime",), {})
    if not args:
        raise RuntimeError(
            "Edit flag requires an argument" if flags else "No flag or argument"
        )
    no_more(args, 1)
    given = "" if args[0] is None else args[0]
    try:
        time = float(given)
    except (TypeError, ValueError):
        raise TypeError(
            f"Invalid argument 1, '{given}'. Expected arguments of type time"
        ) from None
    set_attr(wiring, ("time1.outTime", time), {})
    # Maya reads the time a file opens at from the unwarped time
    set_attr(wiring, ("time1.unwarpedTime", time), {})
    return time


def dirty(
    names: Names, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """Drop the values set on driven plugs, all of them with `allPlugs`, or
    those the nodes named take part in."""
    check_flags("dgdirty", flags, ("allPlugs", "propagation"))
    if flags.get("allPlugs"):
        wiring.held.clear()
    for word in strings(args):
        for node, _ in names.picked(word.partition(".")[0]):
            wiring.held.dirtied(node)


def current_unit(scene: Scene, args: tuple[Any, ...], flags: dict[str, Any]) -> str:
    check_flags("currentUnit", flags, ("query", "linear", "angle", "time", "fullName"))
    if not flags.get("query") or args:
        raise NotImplementedError("currentUnit without query")
    units = scene.units
    if flags.get("angle"):
        return ANGLE_NAMES[units.angle] if flags.get("fullName") else units.angle
    if flags.get("time"):
        # Time units have one name
        return units.time
    return LINEAR_NAMES[units.linear] if flags.get("fullName") else units.linear


# The attribute of `defaultColorMgtGlobals` each `colorManagementPrefs`
# flag reads
_COLOUR_FLAGS = {
    "cmEnabled": "cmEnabled",
    "cmConfigFileEnabled": "configFileEnabled",
    "configFilePath": "configFilePath",
    "viewTransformName": "viewTransformName",
    "renderingSpaceName": "workingSpaceName",
    "outputTransformEnabled": "outputTransformEnabled",
    "outputTransformName": "outputTransformName",
    "displayName": "displayName",
    "viewName": "viewName",
}


def color_management_prefs(
    get: Callable[[str], Any], put: Callable[[str, Any], None], flags: dict[str, Any]
) -> Any:
    """How the scene manages colours, read from and written to
    `defaultColorMgtGlobals` through `get` and `put`. Maya checks the names
    of spaces and views against its configuration, which is not read here,
    so only the two switches can change."""
    if "outputTarget" in flags:
        return _output_colours(get, put, flags)
    check_flags("colorManagementPrefs", flags, ("query", "edit", *_COLOUR_FLAGS))
    asked = [flag for flag in flags if flag in _COLOUR_FLAGS]
    if len(asked) != 1 or not (flags.get("query") or flags.get("edit")):
        raise NotImplementedError(f"colorManagementPrefs with {sorted(flags)}")
    plug = f"defaultColorMgtGlobals.{_COLOUR_FLAGS[asked[0]]}"
    if flags.get("query"):
        return get(plug)
    given = flags[asked[0]]
    if asked[0] in ("cmEnabled", "outputTransformEnabled"):
        put(plug, bool(given))
    elif asked[0] == "configFilePath" and given == "":
        # Maya keeps its configuration
        return None
    elif given != get(plug):
        raise NotImplementedError(f"colorManagementPrefs -{asked[0]} {given!r}")
    return None


# What the names of the output attributes start with, by `outputTarget`
_OUTPUTS = {"renderer": "output", "playblast": "playblastOutput"}


def _output_colours(
    get: Callable[[str], Any], put: Callable[[str, Any], None], flags: dict[str, Any]
) -> Any:
    """How colours are transformed in what is rendered or playblasted."""
    ends = {
        "outputTransformEnabled": "TransformEnabled",
        "outputUseViewTransform": "UseViewTransform",
        "outputTransformName": "TransformName",
    }
    check_flags("colorManagementPrefs", flags, ("query", "edit", "outputTarget", *ends))
    asked = [flag for flag in flags if flag in ends]
    start = _OUTPUTS.get(str(flags.get("outputTarget", "renderer")))
    if flags.get("edit") and not asked:
        raise RuntimeError("colorManagementPrefs:")
    if start is None or len(asked) != 1:
        raise NotImplementedError(f"colorManagementPrefs with {sorted(flags)}")
    flag = asked[0]
    plug = f"defaultColorMgtGlobals.{start}{ends[flag]}"
    if flags.get("query"):
        return get(plug)
    if not flags.get("edit"):
        raise NotImplementedError(f"colorManagementPrefs with {sorted(flags)}")
    given = flags[flag]
    if flag == "outputTransformEnabled":
        put(plug, bool(given))
    elif flag == "outputUseViewTransform":
        put(plug, True)
    elif given != get(plug):
        raise NotImplementedError(f"colorManagementPrefs -{flag} {given!r}")
    return None


def render_layer_globals(names: Names, flags: dict[str, Any]) -> Any:
    """The current render layer, which the default one is unless the file
    says otherwise."""
    check_flags("editRenderLayerGlobals", flags, ("query", "currentRenderLayer"))
    if "currentRenderLayer" not in flags:
        raise NotImplementedError(f"editRenderLayerGlobals with {sorted(flags)}")
    manager, _ = names.one("renderLayerManager")
    if manager.attr("currentRenderLayer").value:
        raise NotImplementedError(
            "a scene whose current render layer is not the default"
        )
    if flags.get("query"):
        return "defaultRenderLayer"
    given = str(flags["currentRenderLayer"])
    try:
        layer, _ = names.one(given)
    except ValueError:
        raise TypeError(f"No object matches name: {given}") from None
    if layer.name != "defaultRenderLayer":
        raise NotImplementedError(f"editRenderLayerGlobals to the layer {given}")
    return None


# What `namespaceInfo` is asked for, the first one given wins
_NAMESPACE_LISTS = ("listNamespace", "listOnlyNamespaces", "listOnlyDependencyNodes")
_NAMESPACE_ASKED = (
    "currentNamespace",
    "isRootNamespace",
    "parent",
    *_NAMESPACE_LISTS,
)
_NAME_FORMS = ("shortName", "baseName", "fullName", "absoluteName")


def namespace_info(
    names: Names, args: tuple[Any, ...], flags: dict[str, Any]
) -> str | bool | list[str] | None:
    check_flags(
        "namespaceInfo",
        flags,
        (*_NAMESPACE_ASKED, *_NAME_FORMS, "recurse", "dagPath", "internal"),
    )
    no_more(strings(args), 1)
    asked = [flag for flag in _NAMESPACE_ASKED if flags.get(flag)]
    kind = asked[0] if asked else None
    listed_nodes = flags.get("listOnlyDependencyNodes")
    listing = kind in _NAMESPACE_LISTS
    known = names.scene._names().spaces()
    space = names.namespace
    if args and kind != "currentNamespace":
        given = single("namespaceInfo", args)
        space = given.strip(":")
        if space and space not in known:
            if f"{names.namespace}:{space}" in known:
                raise NotImplementedError("namespaceInfo of a relative namespace")
            raise RuntimeError(f"No namespace matches name: '{given}'.")
    forms = [flag for flag in _NAME_FORMS if flags.get(flag)]
    if len(forms) > 1:
        raise RuntimeError(
            'Format flags "shortName", "baseName", "fullName", "absoluteName" '
            "are mutually exclusive"
        )
    if flags.get("recurse") and not listing:
        raise RuntimeError(
            "The -recurse flag can only be used with -ls/listNamespace, "
            "-lod/listOnlyDependencyNodes or -lon/listOnlyNamespaces."
        )
    if flags.get("internal") and not listed_nodes:
        raise RuntimeError(
            "The flag -internal can only used with flag -lod/-listOnlyDependencyNodes"
        )
    if flags.get("dagPath") and not (listed_nodes or flags.get("listNamespace")):
        raise RuntimeError(
            "The -dp/-dagPath flag must be used with the -ls/-listNamespace or "
            "-lod/-listOnlyDependencyNodes flag."
        )
    if kind is None and not forms:
        raise RuntimeError(
            'A flag is required for this command.  Type "help namespaceInfo;" for '
            "proper command syntax."
        )
    form = forms[0] if forms else None
    absolute = form == "absoluteName"
    if kind == "currentNamespace":
        # Whatever the namespace given
        if not space:
            return ":"
        return f":{space}" if absolute else space
    if kind == "isRootNamespace":
        return not space
    if kind == "parent":
        if not space:
            log.warning(
                "The current namespace is the root namespace, which has no parent."
            )
            return ""
        space = space.rpartition(":")[0]
        if not space:
            return ":"
    if not listing:
        if form in ("shortName", "baseName"):
            return space.rpartition(":")[2]
        return f":{space}" if absolute else space
    prefix = f"{space}:" if space else ""
    # Nodes that share a name come newest first
    found: list[tuple[list[str], int, str]] = []
    if kind != "listOnlyDependencyNodes":
        for name in known:
            under = name[len(prefix) :]
            if name.startswith(prefix) and (flags.get("recurse") or ":" not in under):
                found.append((name.split(":"), 0, name))
    if kind != "listOnlyNamespaces":
        for node in names.nodes:
            name = node.name
            under = name[len(prefix) :]
            if name.startswith(prefix) and (flags.get("recurse") or ":" not in under):
                shown = node.path if node.is_dag and flags.get("dagPath") else name
                found.append((name.split(":"), -names.order[id(node)], shown))
    # By each part of the name, `a:b` before `a1`
    found.sort(key=lambda entry: entry[:2])
    listed = [shown for _, _, shown in found]
    if form in ("shortName", "baseName"):
        listed = [name.rpartition(":")[2] for name in listed]
    if absolute:
        listed = [name if name.startswith("|") else f":{name}" for name in listed]
    return listed or None


# The playback flags the scene configuration script node sets, short names
_PLAYBACK = {
    "minTime": "min",
    "maxTime": "max",
    "animationStartTime": "ast",
    "animationEndTime": "aet",
}


# The playback options no file holds, as a session starts
PLAYBACK_SESSION = {
    "by": 1.0,
    "playbackSpeed": 0.0,
    "maxPlaybackSpeed": 0.0,
    "loop": "continuous",
    "view": "all",
}
_PLAYBACK_WORDS = {
    "loop": ("once", "continuous", "oscillate"),
    "view": ("all", "active"),
}
# The least step Maya plays by, in frames
_LEAST_STEP = 1.7006802721088437e-07


_PLAYBACK_WORD = re.compile(r"-(\w+) (-?[0-9.]+(?:e[-+]?[0-9]+)?)")


def _configuration(names: Names) -> Attribute:
    found = names.find("sceneConfigurationScriptNode")
    if len(found) != 1:
        raise NotImplementedError(
            "playback options of a file with no sceneConfigurationScriptNode"
        )
    return found[0][0].attr("before")


def _set_session(session: dict[str, Any], given: dict[str, Any]) -> Any:
    """Keep the playback options no file holds, and give `loop` or the
    first one."""
    for flag, value in given.items():
        if flag in _PLAYBACK_WORDS:
            if value not in _PLAYBACK_WORDS[flag]:
                raise RuntimeError(f"Invalid {flag} flag value.")
        elif flag != "by" and value < 0:
            raise RuntimeError(f"Invalid {flag} value.")
    for flag, value in given.items():
        if flag == "by" and value <= 0:
            log.warning(
                "Cannot support requested -by value of %g, using %g.",
                value,
                _LEAST_STEP,
            )
            value = _LEAST_STEP
        session[flag] = value if flag in _PLAYBACK_WORDS else float(value)
    return session["loop" if "loop" in given else next(iter(given))]


def playback_options(
    names: Names, session: dict[str, Any], args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """The playback range the scene configuration script node sets, which
    Maya runs when it opens the file, or with `query` one of its values."""
    check_flags(
        "playbackOptions", flags, ("query", "edit", *_PLAYBACK, *PLAYBACK_SESSION)
    )
    no_more([arg for arg in args if arg is not None])
    if not [flag for flag in flags if flag not in ("query", "edit")]:
        return None
    unsaved = {flag: flags[flag] for flag in PLAYBACK_SESSION if flag in flags}
    told = None
    if unsaved and not flags.get("query"):
        told = _set_session(session, unsaved)
        flags = {flag: value for flag, value in flags.items() if flag not in unsaved}
        if not any(flag in _PLAYBACK for flag in flags):
            return told
    script = _configuration(names)
    text = str(script.value or "")
    values = {}
    for word, number in _PLAYBACK_WORD.findall(text):
        values[word] = float(number)
    if flags.get("query"):
        asked = [flag for flag in flags if flag not in ("query", "edit")]
        if len(asked) != 1:
            raise NotImplementedError(f"playbackOptions query of {asked}")
        (flag,) = asked
        if flag in PLAYBACK_SESSION:
            return session[flag]
        if _PLAYBACK[flag] not in values:
            raise NotImplementedError(
                f"playbackOptions {flag}, which the file does not set"
            )
        return values[_PLAYBACK[flag]]
    given = {}
    for flag, short in _PLAYBACK.items():
        if flags.get(flag) is not None:
            given[short] = float(flags[flag])
    if any(short not in values for short in _PLAYBACK.values()):
        raise NotImplementedError("playbackOptions of a file with part of a range")
    _set_range(values, given)
    words = ["playbackOptions"]
    for short in _PLAYBACK.values():
        if short in values:
            value = float(values[short])
            words.append(f"-{short} {int(value) if value.is_integer() else value}")
    script._write(" ".join(words) + " ")
    if "loop" in unsaved:
        return told
    for short in _PLAYBACK.values():
        if short in given:
            return values[short]
    return values["min"]


def _set_range(values: dict[str, float], given: dict[str, float]) -> None:
    """Set ends of the playback range and of the animation range around it,
    by short name. Maya moves the others so that the first holds a frame at
    least and stays in the second, but for an end of the playback range
    pushed out by the other one."""
    if "min" in given and "max" in given:
        low, high = sorted((given["min"], given["max"]))
        given["min"], given["max"] = low, high if high > low else low + 1
    if "min" in given:
        values["min"] = given["min"]
        values["ast"] = min(values["ast"], values["min"])
        if values["max"] <= values["min"]:
            values["max"] = values["min"] + 1
    if "max" in given:
        values["max"] = given["max"]
        values["aet"] = max(values["aet"], values["max"])
        if values["min"] >= values["max"]:
            values["min"] = values["max"] - 1
    if "ast" in given:
        values["ast"] = given["ast"]
        if values["aet"] <= values["ast"]:
            values["aet"] = values["ast"] + 1
        values["min"] = max(values["min"], values["ast"])
        if values["max"] <= values["min"]:
            values["max"] = values["min"] + 1
    if "aet" in given:
        values["aet"] = given["aet"]
        if values["ast"] >= values["aet"]:
            values["ast"] = values["aet"] - 1
        values["max"] = min(values["max"], values["aet"])
        if values["min"] >= values["max"]:
            values["min"] = values["max"] - 1


# A number with the unit it carries
_MEASURE = re.compile(
    r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([a-zA-Z]*)\s*"
)


def convert_unit(scene: Scene, args: tuple[Any, ...], flags: dict[str, Any]) -> str:
    """A length or an angle in another unit, as text. The unit it carries
    goes before `fromUnit`, the units of the scene stand for those not
    given, and the unit of the scene is not written after the number."""
    check_flags("convertUnit", flags, ("fromUnit", "toUnit"))
    if len(args) != 1:
        raise NotImplementedError(f"convertUnit of {len(args)} values")
    match = _MEASURE.fullmatch(str(args[0]))
    if match is None:
        raise RuntimeError(COMMAND_ERROR)
    given = match.group(2) or flags.get("fromUnit")
    asked = flags.get("toUnit")
    if asked and unit_size(asked) is None:
        raise RuntimeError(COMMAND_ERROR)
    if given and unit_size(given) is None:
        if match.group(2):
            return "Unknown unit type"
        raise RuntimeError(COMMAND_ERROR)
    # A plain number is a length
    kind = (unit_size(given or asked or scene.units.linear) or ("linear", 1.0))[0]
    own = scene.units.linear if kind == "linear" else scene.units.angle
    source, target = unit_size(given or own), unit_size(asked or own)
    if source is None or target is None or source[0] != target[0]:
        raise RuntimeError(COMMAND_ERROR)
    number = float(match.group(1)) * source[1] / target[1]
    if abs(number) >= 1:
        text = f"{number:.6f}".rstrip("0").rstrip(".")
    else:
        text = f"{number:.6g}"
    text = "0" if text == "-0" else text
    name = short_unit_name(asked or own)
    return text if name == own else text + name
