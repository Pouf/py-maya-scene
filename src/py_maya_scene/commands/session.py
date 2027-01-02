"""Commands about Maya's session rather than the scene: messages, undo,
refresh, deferred calls, preferences (`optionVar`) and plugins. They answer
as a batch session that opened the file would, with no preferences and the
plugins the file requires loaded."""

from __future__ import annotations

import logging
import tempfile
from typing import TYPE_CHECKING, Any

from ..resolvers.file_attributes import maya_year
from .flags import COMMAND_ERROR, NOT_ENOUGH, check_flags, strings

if TYPE_CHECKING:
    from ..models.scene import Scene
    from .names import Names

log = logging.getLogger(__name__)


def warning(args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    check_flags("warning", flags, ("noContext", "showLineNumber"))
    log.warning(" ".join(str(word) for word in args))


def error(args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    check_flags("error", flags, ("noContext", "showLineNumber"))
    raise RuntimeError(" ".join(str(word) for word in args))


def undo_info(scene: Scene, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """Undo chunks change nothing, a file has no undo. Queries answer that
    undo is on, as in a session, with something to undo once the scene was
    edited and no name for it, as in a batch session."""
    handled = (
        "query",
        "openChunk",
        "closeChunk",
        "chunkName",
        "state",
        "stateWithoutFlush",
        "redoQueueEmpty",
        "undoQueueEmpty",
        "undoName",
        "redoName",
    )
    check_flags("undoInfo", flags, handled)
    if flags.get("query"):
        # Nothing is ever undone, so nothing waits to be redone
        if flags.get("state") or flags.get("stateWithoutFlush"):
            return True
        if flags.get("redoQueueEmpty"):
            return True
        if flags.get("undoQueueEmpty"):
            return scene._edits == scene._opened
        if flags.get("undoName") or flags.get("redoName"):
            return ""
        raise NotImplementedError(f"undoInfo query of {sorted(flags)}")
    return None


def redo(args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    check_flags("redo", flags, ())
    raise RuntimeError("There are no more commands to redo.")


def eval_deferred(args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """Call a callable at once, a batch session has no idle time to wait for."""
    check_flags("evalDeferred", flags, ("lowestPriority", "lowPriority"))
    if len(args) != 1 or not callable(args[0]):
        raise NotImplementedError("evalDeferred of a string of code")
    args[0]()


def about(scene: Scene, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """The Maya the file was saved with, in a batch session."""
    handled = ("query", "version", "majorVersion", "batch", "apiVersion")
    check_flags("about", flags, handled)
    if flags.get("batch"):
        return True
    if flags.get("version") or flags.get("majorVersion"):
        return str(maya_year(scene.version))
    if flags.get("apiVersion"):
        # Files do not tell the update, this is the first release
        return maya_year(scene.version) * 10000
    raise NotImplementedError(f"about with {sorted(flags)}")


class AutoKeyframe:
    """Whether setting a plug keys it, off in a batch session. It only
    changes what Maya's tools do, `setAttr` keys nothing."""

    def __init__(self) -> None:
        self.state = False

    def run(self, args: tuple[Any, ...], flags: dict[str, Any]) -> bool:
        check_flags("autoKeyframe", flags, ("query", "state", "edit"))
        if flags.get("query"):
            if not flags.get("state"):
                raise NotImplementedError(f"autoKeyframe query of {sorted(flags)}")
            return self.state
        if "state" in flags:
            self.state = bool(flags["state"])
        return self.state


class Evaluation:
    """How Maya evaluates the scene, which changes nothing here. The
    evaluation manager is off at first as in a batch session. Its mode and
    the cycle check are kept."""

    def __init__(self) -> None:
        self.cycles = False
        self.mode = "off"

    def manager(self, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
        check_flags("evaluationManager", flags, ("query", "mode", "enabled"))
        if flags.get("query"):
            if flags.get("mode"):
                if self.mode == "off":
                    return ["off"]
                return [self.mode, "Evaluation graph is ready."]
            if flags.get("enabled"):
                return self.mode != "off"
            if list(flags) == ["query"]:
                return ["off", "serial", "parallel"]
            raise NotImplementedError(f"evaluationManager query of {sorted(flags)}")
        if flags.get("mode") is None:
            raise RuntimeError(
                "Use the 'mode' flag to change modes or the 'query' flag to check "
                "the current mode."
            )
        if flags["mode"] not in ("off", "serial", "parallel"):
            raise RuntimeError(
                f"'{flags['mode']}' mode is not a supported evaluation manager mode."
                "  Evaluation manager is not active."
            )
        self.mode = flags["mode"]
        return True

    def cycle_check(self, args: tuple[Any, ...], flags: dict[str, Any]) -> bool:
        check_flags("cycleCheck", flags, ("query", "evaluation"))
        if "evaluation" not in flags or strings(args):
            raise NotImplementedError(f"cycleCheck with {sorted(flags)}")
        if not flags.get("query"):
            self.cycles = bool(flags["evaluation"])
        return self.cycles


def select_mode(args: tuple[Any, ...], flags: dict[str, Any]) -> bool:
    """A batch session selects neither objects nor components, and takes
    no mode."""
    check_flags("selectMode", flags, ("query", "object", "component"))
    return False


def internal_var(args: tuple[Any, ...], flags: dict[str, Any]) -> str:
    """The folder of temporary files, with the slashes Maya gives it."""
    check_flags("internalVar", flags, ("userTmpDir",))
    if not flags or args:
        return ""
    if not flags.get("userTmpDir"):
        raise NotImplementedError(f"internalVar with {sorted(flags)}")
    return tempfile.gettempdir().replace("\\", "/") + "/"


class Interface:
    """What only Maya's windows and tools read, which no file keeps. A batch
    session starts with the popup of `help` on, materials loaded at once,
    `y` up, and tools that neither track the order of the selection nor
    change it with the kind of selection."""

    def __init__(self) -> None:
        self.popup = True
        self.materials = "immediate"
        self.up = "y"
        self.joints = 1.0
        self.selecting = {
            "trackSelectionOrder": False,
            "selectTypeChangeAffectsActive": False,
        }

    def up_axis(self, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
        check_flags("upAxis", flags, ("query", "axis", "rotateView"))
        if args:
            raise ValueError(f"No object matches name: {args[0]}")
        if "axis" not in flags:
            if flags.get("rotateView"):
                raise RuntimeError("Cannot rotate the view without changing Up-axis")
            raise RuntimeError("Not enough arguments")
        if flags.get("query"):
            return self.up
        axis = str(flags["axis"])
        if axis not in ("y", "z"):
            raise RuntimeError("Invalid Up-axis specification")
        if axis == self.up:
            log.warning("%s-axis is already the Up-axis", axis.upper())
        self.up = axis
        return None

    def joint_display_scale(
        self, args: tuple[Any, ...], flags: dict[str, Any]
    ) -> float | None:
        check_flags("jointDisplayScale", flags, ("query", "absolute"))
        if flags.get("query"):
            return self.joints
        if len(args) != 1:
            raise RuntimeError(NOT_ENOUGH)
        self.joints = float(args[0])
        return None

    def select_pref(self, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
        check_flags("selectPref", flags, ("query", *self.selecting))
        asked = [name for name in flags if name != "query"]
        if len(asked) != 1:
            raise NotImplementedError(f"selectPref with {sorted(flags)}")
        if flags.get("query"):
            return self.selecting[asked[0]]
        self.selecting[asked[0]] = bool(flags[asked[0]])
        return None

    def help(self, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
        handled = ("query", "popupMode", "popupDelay", "popupDisplayTime")
        check_flags("help", flags, handled)
        if strings(args):
            raise NotImplementedError("help of a command")
        if not flags.get("query") and "popupMode" not in flags:
            return None
        if "popupMode" not in flags:
            raise NotImplementedError("help of a command")
        if flags.get("query"):
            return self.popup
        self.popup = bool(flags["popupMode"])
        return None

    def display_pref(self, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
        check_flags("displayPref", flags, ("query", "materialLoadingMode"))
        if strings(args) or "materialLoadingMode" not in flags:
            raise NotImplementedError(f"displayPref with {sorted(flags)}")
        if flags.get("query"):
            return self.materials
        # Maya leaves a mode it does not know out
        if flags["materialLoadingMode"] in ("immediate", "deferred", "parallel"):
            self.materials = str(flags["materialLoadingMode"])
        return None


class Preferences:
    """`optionVar` values of the session, none at first."""

    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    def option_var(self, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
        handled = (
            "intValue",
            "floatValue",
            "stringValue",
            "query",
            "exists",
            "remove",
            "clearArray",
            "intValueAppend",
            "floatValueAppend",
            "stringValueAppend",
            "list",
        )
        check_flags("optionVar", flags, handled)
        if flags.get("list") and not flags.get("query"):
            return sorted(self.values) or None
        if flags.get("query") is not None and flags.get("query") is not True:
            # `optionVar(q="name")`, the name given to the flag
            return self.values.get(str(flags["query"]), 0)
        if flags.get("query"):
            (name,) = strings(args)
            return self.values.get(name, 0)
        if flags.get("exists") is not None:
            return str(flags["exists"]) in self.values
        if flags.get("remove") is not None:
            self.values.pop(str(flags["remove"]), None)
            return None
        if flags.get("clearArray") is not None:
            self.values[str(flags["clearArray"])] = []
            return None
        for flag in ("intValue", "floatValue", "stringValue"):
            if flags.get(flag) is not None:
                name, value = flags[flag]
                self.values[str(name)] = value
        for flag in ("intValueAppend", "floatValueAppend", "stringValueAppend"):
            if flags.get(flag) is not None:
                name, value = flags[flag]
                current = self.values.get(str(name))
                if not isinstance(current, list):
                    current = [] if current is None else [current]
                current.append(value)
                self.values[str(name)] = current
        return None


class Plugins:
    """The plugins of the session, those the file requires and those
    `loadPlugin` added. Maya's plugin path is not searched."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene
        self.loaded: list[str] = []

    def names(self) -> list[str]:
        found = [plugin.name for plugin in self.scene.plugins]
        for name in self.loaded:
            if name not in found:
                found.append(name)
        return found

    def load(self, args: tuple[Any, ...], flags: dict[str, Any]) -> list[str] | None:
        """Mark plugins loaded, the names loaded now, None when all were. A
        plugin's node types come from `add_node_types`."""
        check_flags("loadPlugin", flags, ("quiet", "name"))
        if flags.get("name"):
            raise NotImplementedError("loadPlugin with a name")
        loaded = []
        for word in strings(args):
            name = _plugin_name(word)
            if name in self.names():
                log.warning(f'Plug-in, "{word}", is already loaded.  Skipped.')
                continue
            self.loaded.append(name)
            loaded.append(name)
        return loaded or None

    def unload(self, args: tuple[Any, ...], flags: dict[str, Any]) -> list[str] | None:
        """Mark plugins `loadPlugin` added unloaded, the names unloaded now,
        None with a warning for one that was not loaded."""
        check_flags("unloadPlugin", flags, ("force",))
        unloaded = []
        required = {plugin.name for plugin in self.scene.plugins}
        for word in strings(args):
            name = _plugin_name(word)
            if name in required:
                raise NotImplementedError(
                    f"unloadPlugin of {name}, which the file requires"
                )
            if name not in self.loaded:
                log.warning(f'Plug-in, "{word}", is not loaded.')
                continue
            self.loaded.remove(name)
            unloaded.append(name)
        return unloaded or None


def _plugin_name(word: str) -> str:
    """A plugin's name, its file name without folders or extension."""
    name = word.replace("\\", "/").rpartition("/")[2]
    stem, dot, extension = name.rpartition(".")
    if dot and extension.lower() in ("mll", "py", "so", "bundle", "pyc"):
        return stem
    return name


# What only the plugin itself tells
_PLUGIN_DETAILS = ("path", "vendor", "command", "unloadOk")


def plugin_info(plugins: Plugins, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """What a session knows of plugins once it read the file: those the file
    requires, and those `loadPlugin` added, loaded."""
    states = ("query", "loaded", "registered", "version", "listPlugins", "name")
    handled = ("pluginsInUse", "dependNode", "edit", "remove", "autoload")
    handled += _PLUGIN_DETAILS
    check_flags("pluginInfo", flags, (*states, *handled))
    if not (flags.get("query") or flags.get("edit")):
        raise RuntimeError("Plug-in path must be specified in create mode")
    if flags.get("listPlugins"):
        return plugins.names() or None
    if flags.get("pluginsInUse"):
        used: list[str] = []
        for plugin in plugins.scene.plugins:
            if plugin.node_types:
                used += [plugin.name, plugin.version]
        return used or None
    words = strings(args)
    if not words:
        raise RuntimeError(NOT_ENOUGH)
    if len(words) > 1:
        raise NotImplementedError("pluginInfo of several plugins")
    name = words[0]
    required = {plugin.name: plugin for plugin in plugins.scene.plugins}
    known = required.get(name) or required.get(name.rpartition(".")[0])
    loaded = known is not None or _plugin_name(name) in plugins.loaded
    if flags.get("loaded") or flags.get("registered"):
        return loaded
    if flags.get("autoload") and flags.get("query"):
        return False
    if flags.get("name"):
        return known.name if known is not None else name
    if not loaded:
        raise RuntimeError("Invalid object or value:")
    if flags.get("version") and known is not None:
        return known.version
    if flags.get("dependNode") and known is not None:
        # The file names the types its nodes use, not every one
        return list(known.node_types) or None
    raise NotImplementedError(f"pluginInfo query of {sorted(flags)}")


def unknown_plugin(
    plugins: Plugins, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """The plugins a session did not find. Those the file requires count as
    loaded here, so there are none to list or to remove."""
    handled = ("query", "list", "remove", "version", "nodeTypes", "dataTypes")
    check_flags("unknownPlugin", flags, handled)
    if flags.get("query"):
        if set(flags) == {"query"}:
            raise RuntimeError("Invalid flag for query.")
        if flags.get("list"):
            return None
    elif not flags.get("remove"):
        raise RuntimeError("Invalid flag for create.")
    raise RuntimeError("No matching unknown plug-in.")


def unknown_node(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """The plugin of a node whose type a session does not know. The file
    names the type and the plugin of every node, so none is unknown here."""
    handled = ("query", "plugin", "realClassName", "realClassTag")
    check_flags("unknownNode", flags, handled)
    words = strings(args)
    if not words or not flags.get("query"):
        raise RuntimeError(COMMAND_ERROR)
    node, _ = names.one(words[0])
    raise RuntimeError(f"Node '{names.name(node)}' is not an unknown node.")


# The colour space the rules Maya starts with give files of these extensions
_RAW_FILES = ("exr", "hdr", "tx")


def color_space(path: str) -> str:
    """The colour space a file gets by the rules Maya starts with."""
    extension = path.rpartition(".")[2].lower()
    return "Raw" if extension in _RAW_FILES else "sRGB"


def file_rules(args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """What the rules Maya starts with give a file. Maya keeps the rules in
    its preferences, not in the scene."""
    check_flags(
        "colorManagementFileRules", flags, ("evaluate", "restoreDefaults", "listRules")
    )
    if flags.get("listRules"):
        return ["Default", *_RAW_FILES]
    if "evaluate" in flags:
        return color_space(str(flags["evaluate"]))
    return None
