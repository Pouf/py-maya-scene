"""Commands about Maya's session rather than the scene: messages, undo,
refresh, deferred calls, preferences (`optionVar`) and plugins. They answer
as a batch session that opened the file would, with no preferences and the
plugins the file requires loaded."""

from __future__ import annotations

import logging
import tempfile
from typing import TYPE_CHECKING, Any

from ..resolvers.file_attributes import maya_year
from .flags import check_flags, strings

if TYPE_CHECKING:
    from ..models.scene import Scene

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
    check_flags("about", flags, ("query", "version", "majorVersion", "batch"))
    if flags.get("batch"):
        return True
    if flags.get("version") or flags.get("majorVersion"):
        return str(maya_year(scene.version))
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
            raise NotImplementedError(f"evaluationManager query of {sorted(flags)}")
        if flags.get("mode") not in ("off", "serial", "parallel"):
            raise NotImplementedError(f"evaluationManager with {sorted(flags)}")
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
        self.selecting = {
            "trackSelectionOrder": False,
            "selectTypeChangeAffectsActive": False,
        }

    def up_axis(self, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
        check_flags("upAxis", flags, ("query", "axis"))
        if "axis" not in flags:
            raise NotImplementedError(f"upAxis with {sorted(flags)}")
        if flags.get("query"):
            return self.up
        if flags["axis"] not in ("y", "z"):
            raise NotImplementedError(f"upAxis -axis {flags['axis']!r}")
        self.up = str(flags["axis"])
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
        check_flags("help", flags, ("query", "popupMode"))
        if strings(args) or "popupMode" not in flags:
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
        )
        check_flags("optionVar", flags, handled)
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


def plugin_info(plugins: Plugins, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """What a session knows of plugins once it read the file: those the file
    requires, and those `loadPlugin` added, loaded."""
    handled = ("query", "loaded", "registered", "version", "listPlugins", "name")
    check_flags("pluginInfo", flags, handled)
    if not flags.get("query"):
        raise NotImplementedError("pluginInfo edits")
    if flags.get("listPlugins"):
        return plugins.names() or None
    (name,) = strings(args)
    required = {plugin.name: plugin for plugin in plugins.scene.plugins}
    known = required.get(name) or required.get(name.rpartition(".")[0])
    if flags.get("loaded") or flags.get("registered"):
        return known is not None or _plugin_name(name) in plugins.loaded
    if flags.get("version"):
        if known is None:
            if _plugin_name(name) in plugins.loaded:
                raise NotImplementedError(f"the version of {name}, loaded by name")
            raise RuntimeError(
                f'Plug-in, "{name}", was not found on MAYA_PLUG_IN_PATH.'
            )
        return known.version
    if flags.get("name"):
        return known.name if known is not None else name
    raise NotImplementedError(f"pluginInfo query of {sorted(flags)}")
