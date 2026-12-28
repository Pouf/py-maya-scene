"""Commands on the scene itself, `file`, `fileInfo`, `currentUnit` and `namespaceInfo`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from ..storage.base import MAYA_FILE_TYPES
from ..units import ANGLE_NAMES, LINEAR_NAMES
from .attributes import get_attr
from .flags import check_flags, single, strings
from .references import file_names, find_reference, shown_file

if TYPE_CHECKING:
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names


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
        (key,) = strings(args)
        return [info[key]] if key in info else []
    listed = []
    for key, value in info.items():
        listed += [key, value]
    return listed


def current_time(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> float:
    check_flags("currentTime", flags, ("query",))
    if args or not flags.get("query"):
        raise NotImplementedError("currentTime without query")
    return get_attr(wiring, ("time1.outTime",), {})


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


# What `namespaceInfo` is asked for, one at a time
_NAMESPACE_ASKED = (
    "listOnlyNamespaces",
    "listNamespace",
    "listOnlyDependencyNodes",
    "currentNamespace",
    "parent",
    "baseName",
    "shortName",
    "fullName",
    "isRootNamespace",
)


def namespace_info(
    names: Names, args: tuple[Any, ...], flags: dict[str, Any]
) -> str | bool | list[str] | None:
    check_flags(
        "namespaceInfo",
        flags,
        (*_NAMESPACE_ASKED, "recurse", "absoluteName", "dagPath"),
    )
    asked = [flag for flag in _NAMESPACE_ASKED if flags.get(flag)]
    if asked == ["listOnlyNamespaces", "shortName"]:
        asked.pop()
    if asked == ["currentNamespace"]:
        # Whatever the namespace given
        if not names.namespace:
            return ":"
        return f":{names.namespace}" if flags.get("absoluteName") else names.namespace
    known = names.scene._names().spaces()
    space = names.namespace
    if args:
        space = single("namespaceInfo", args).strip(":")
        if space and space not in known:
            if f"{names.namespace}:{space}" in known:
                raise NotImplementedError("namespaceInfo of a relative namespace")
            raise RuntimeError(f"No namespace matches name: '{space}'.")
    absolute = bool(flags.get("absoluteName"))
    if absolute and any(flags.get(f) for f in ("shortName", "baseName", "fullName")):
        raise RuntimeError(
            'Format flags "shortName", "baseName", "fullName", "absoluteName" '
            "are mutually exclusive"
        )
    if not asked:
        if absolute and not flags.get("recurse") and not flags.get("dagPath"):
            return f":{space}"
        raise RuntimeError("A flag is required for this command.")
    if len(asked) > 1:
        raise NotImplementedError(f"namespaceInfo with {sorted(flags)}")
    (kind,) = asked
    above, _, base = space.rpartition(":")
    if kind == "isRootNamespace":
        return not space
    if kind in ("baseName", "shortName"):
        return base
    if kind == "fullName":
        return space
    if kind == "parent":
        if not space:
            return ""
        return f":{above}" if absolute or not above else above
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
    if flags.get("shortName"):
        listed = [name.rpartition(":")[2] for name in listed]
    if absolute:
        listed = [name if name.startswith("|") else f":{name}" for name in listed]
    return listed or None
