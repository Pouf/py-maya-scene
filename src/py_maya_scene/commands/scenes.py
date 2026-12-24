"""Commands on the scene itself, `file`, `fileInfo`, `currentUnit` and `namespaceInfo`."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any, Callable

from ..storage.base import MAYA_FILE_TYPES
from ..units import ANGLE_NAMES, LINEAR_NAMES
from .attributes import get_attr
from .flags import check_flags, strings
from .references import file_names, find_reference

if TYPE_CHECKING:
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names


_FILE_FLAGS = (
    "query",
    "sceneName",
    "type",
    "reference",
    "namespace",
    "referenceNode",
    "deferReference",
)


def file(scene: Scene, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("file", flags, _FILE_FLAGS)
    if not flags.get("query"):
        raise NotImplementedError("file without query")
    if args:
        (name,) = strings(args)
        reference, _ = find_reference(scene, name)
        if flags.get("namespace"):
            return reference.namespace
        if flags.get("referenceNode"):
            return reference.node
        if flags.get("deferReference"):
            # No reference is loaded
            return True
    elif flags.get("sceneName"):
        return "" if scene.path is None else scene.path.resolve().as_posix()
    elif flags.get("type"):
        return [MAYA_FILE_TYPES[scene._format]]
    elif flags.get("reference"):
        return [os.path.expandvars(path) for _, path in file_names(scene)]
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


def namespace_info(
    names: Names, args: tuple[Any, ...], flags: dict[str, Any]
) -> str | list[str] | None:
    check_flags(
        "namespaceInfo",
        flags,
        ("listOnlyNamespaces", "recurse", "currentNamespace", "absoluteName"),
    )
    if args:
        raise NotImplementedError("namespaceInfo of a namespace")
    listing = flags.get("listOnlyNamespaces") and flags.get("recurse")
    if not listing:
        if flags.get("listOnlyNamespaces") or flags.get("recurse"):
            raise NotImplementedError("namespaceInfo but to list every namespace")
        return names.namespace or ":"
    found = sorted(namespaces(names))
    if names.namespace:
        # The namespaces under the current one
        prefix = names.namespace + ":"
        found = [name for name in found if name.startswith(prefix)]
        if not found:
            return None
    if flags.get("absoluteName"):
        return [f":{name}" for name in found]
    return found


def namespaces(names: Names) -> set[str]:
    """Every namespace of the scene, the ones its nodes are in and Maya's own."""
    # Every scene has these two
    return {"UI", "shared"} | names.empty_namespaces | names.node_namespaces()
