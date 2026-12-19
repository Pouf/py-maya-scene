# -*- coding: utf-8 -*-
"""Record Maya's answers to query commands on scenes (`<scene>.commands.json`).

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" scripts/mayapy/dump_commands.py samples/models/maya2025/*.mb samples/models/maya2025/*.ma

One call per line, with the command, its arguments, its flags by long name
and what Maya returned or raised. The `.mb` and `.ma` files of a scene share
one file, a call whose answer depends on the format is under `formats`. Files
are opened without loading references, like `dump_scene.py`. The folder of
the file is written as `$PY_MAYA_SAMPLES`. Runs under Python 2.7 (Maya 2018).
"""

from __future__ import print_function, unicode_literals

import glob
import io
import json
import os
import sys

import maya.standalone

maya.standalone.initialize(name="python")
import maya.cmds as cmds  # noqa: E402

os.environ.setdefault("PY_MAYA_SAMPLES", "")

MISSING = "noSuchNode"
# `ls` flags that filter or format with no argument
LS_FLAGS = [
    "long",
    "showType",
    "dagObjects",
    "assemblies",
    "transforms",
    "shapes",
    "cameras",
    "lights",
    "materials",
    "textures",
    "geometry",
    "sets",
    "partitions",
    "referencedNodes",
    "readOnly",
    "defaultNodes",
    "lockedNodes",
]
# Patterns that leave out the nodes Maya hides from a plain `ls`, its
# object filters and selection list operators, which a wildcard finds
LS_PATTERNS = ["*Shape", "*:*", "|*", "p*", "?ersp", "*|*Shape"]
RELATIVES = [
    {},
    {"fullPath": True},
    {"path": True},
    {"parent": True},
    {"parent": True, "fullPath": True},
    {"allParents": True, "fullPath": True},
    {"shapes": True},
    {"shapes": True, "fullPath": True},
    {"allDescendents": True, "fullPath": True},
]
CONNECTIONS = [
    {"source": True, "destination": False},
    {"source": False, "destination": True},
    {"source": True, "destination": False, "plugs": True},
    {"source": False, "destination": True, "plugs": True},
    {"connections": True, "plugs": True},
]
ATTRIBUTE_LISTS = ["userDefined", "keyable", "locked", "channelBox"]
ATTRIBUTE_QUERIES = [
    "exists",
    "longName",
    "shortName",
    "attributeType",
    "multi",
    "keyable",
    "channelBox",
    "hidden",
    "storable",
    "writable",
    "readable",
    "connectable",
    "usedAsFilename",
    "usedAsColor",
    "listParent",
    "listChildren",
    "listEnum",
    "listDefault",
    "minExists",
    "maxExists",
    "softMinExists",
    "softMaxExists",
]
# Asked only where the matching `Exists` flag answers yes
LIMITS = [
    ("minExists", "minimum"),
    ("maxExists", "maximum"),
    ("softMinExists", "softMin"),
    ("softMaxExists", "softMax"),
]
PLUG_QUERIES = [
    {},
    {"type": True},
    {"settable": True},
    {"lock": True},
    {"keyable": True},
    {"channelBox": True},
]
REFERENCE_QUERIES = [
    {"filename": True},
    {"filename": True, "unresolvedName": True},
    {"filename": True, "withoutCopyNumber": True},
    {"filename": True, "shortName": True},
    {"namespace": True},
    {"referenceNode": True},
    {"referenceNode": True, "parent": True},
    {"referenceNode": True, "child": True},
    {"isLoaded": True},
    {"nodes": True},
    {"editStrings": True},
    {"editStrings": True, "showDagPath": True},
    {"editNodes": True},
    {"editAttrs": True},
]


def record(calls, command, *args, **flags):
    """Call the command, keep its answer, and return its result."""
    call = {"command": command, "args": list(args), "flags": flags}
    try:
        call["result"] = getattr(cmds, command)(*args, **flags)
    except (RuntimeError, ValueError, TypeError) as error:
        call["error"] = [type(error).__name__, ("%s" % error).strip()]
    calls.append(call)
    return call.get("result")


def scene_calls(calls):
    record(calls, "ls")
    for flag in LS_FLAGS:
        record(calls, "ls", **{flag: True})
    record(calls, "ls", dagObjects=True, long=True)
    record(calls, "ls", long=True, allPaths=True)
    record(calls, "ls", shapes=True, noIntermediate=True)
    record(calls, "ls", dagObjects=True, shapes=True)
    record(calls, "ls", dagObjects=True, type="transform")
    record(calls, "ls", type=["camera", "objectSet"])
    record(calls, "ls", "persp", "top")
    record(calls, "ls", ["top", "persp"], long=True)
    record(calls, "listRelatives", "time1")
    record(calls, "listRelatives", "persp", "top", fullPath=True)
    for pattern in LS_PATTERNS:
        record(calls, "ls", pattern)
        record(calls, "ls", pattern, long=True)
    record(calls, "file", query=True, sceneName=True)
    record(calls, "file", query=True, type=True)
    record(calls, "file", query=True, reference=True)
    record(calls, "fileInfo", query=True)
    for unit in ("linear", "angle", "time"):
        record(calls, "currentUnit", query=True, **{unit: True})
        record(calls, "currentUnit", query=True, fullName=True, **{unit: True})
    record(calls, "namespaceInfo", listOnlyNamespaces=True, recurse=True)
    for objects in cmds.ls(type="objectSet") or []:
        record(calls, "sets", objects, query=True)


def type_calls(calls, nodes):
    """`ls` by every type the nodes have or inherit, and each type's chain."""
    own = {}
    for node in nodes:
        own.setdefault(cmds.nodeType(node), node)
    inherited = set()
    for node_type in sorted(own):
        chain = record(calls, "nodeType", own[node_type], inherited=True)
        inherited.update(chain or [])
        record(calls, "ls", exactType=node_type)
    for node_type in sorted(inherited):
        record(calls, "ls", type=node_type)


def name_calls(calls, nodes):
    """Nodes by their short name, which several nodes may share."""
    names = sorted({node.replace("->", "|").split("|")[-1] for node in nodes})
    for name in names:
        record(calls, "ls", name)
        record(calls, "ls", name, long=True)
        record(calls, "objExists", name)


def node_calls(calls, node, dag):
    record(calls, "nodeType", node)
    record(calls, "lockNode", node, query=True, lock=True)
    if dag:
        for flags in RELATIVES:
            record(calls, "listRelatives", node, **flags)
        record(calls, "listRelatives", node, type="transform", fullPath=True)
        record(calls, "ls", node, dagObjects=True)
        record(calls, "ls", node, dagObjects=True, long=True)
        record(calls, "ls", node, dagObjects=True, shapes=True)
    if record(calls, "listConnections", node):
        for flags in CONNECTIONS:
            record(calls, "listConnections", node, **flags)
        record(calls, "listConnections", node, shapes=True)
        record(calls, "listConnections", node, type="transform")
    if dag and cmds.attributeQuery("translate", node=node, exists=True):
        # The connections of a compound, with those of its children or not
        for flags in ({"connections": True, "plugs": True}, {"source": False}):
            record(calls, "listConnections", node + ".translate", **flags)
        record(calls, "connectionInfo", node + ".translate", isDestination=True)
        record(calls, "connectionInfo", node + ".translate", isSource=True)
        record(calls, "objExists", node + ".translate")
        record(calls, "objExists", node + ".tx")
    for flag in ATTRIBUTE_LISTS:
        record(calls, "listAttr", node, **{flag: True})
    # The value of each plug a connection drives
    driven = cmds.listConnections(
        node, source=True, destination=False, plugs=True, connections=True
    )
    multis = set()
    for plug in sorted(set((driven or [])[::2])):
        record(calls, "getAttr", plug)
        if plug.endswith("]"):
            multis.add(plug.rpartition("[")[0])
    # A multi named with no index answers for its elements
    for plug in sorted(multis):
        record(calls, "getAttr", plug)
    if dag and cmds.attributeQuery("instObjGroups", node=node, exists=True):
        # The object groups of the node, which hold the components sets take
        groups = node + ".instObjGroups[0].objectGroups"
        record(calls, "getAttr", node + ".instObjGroups")
        record(calls, "getAttr", groups)
        for index in cmds.getAttr(groups, multiIndices=True) or []:
            record(calls, "getAttr", "%s[%d]" % (groups, index))
            record(calls, "getAttr", "%s[%d].objectGrpCompList" % (groups, index))
        record(calls, "getAttr", groups + "[99].objectGrpCompList")


def connection_calls(calls, nodes):
    """The connections from and to the nodes, each asked from both ends."""
    flags = {"connections": True, "plugs": True}
    outgoing = cmds.listConnections(nodes, source=False, **flags) or []
    incoming = cmds.listConnections(nodes, destination=False, **flags) or []
    found = set()
    for index in range(0, len(outgoing), 2):
        found.add((outgoing[index], outgoing[index + 1]))
    for index in range(0, len(incoming), 2):
        found.add((incoming[index + 1], incoming[index]))
    plugs = set()
    for source, destination in sorted(found):
        plugs.update((source, destination))
        # A plug with children or elements answers for them, or does not
        for plug in (source, destination):
            if plug.endswith("]") or plug.count(".") > 1:
                plugs.add(plug.rpartition("[" if plug.endswith("]") else ".")[0])
    for plug in sorted(plugs):
        record(calls, "objExists", plug)
        record(calls, "listConnections", plug, connections=True, plugs=True)
        record(calls, "listConnections", plug, source=False)
    for source, destination in sorted(found):
        record(calls, "isConnected", source, destination)
        record(calls, "connectionInfo", source, isSource=True)
        record(calls, "connectionInfo", source, destinationFromSource=True)
        record(calls, "connectionInfo", destination, isDestination=True)
        record(calls, "connectionInfo", destination, sourceFromDestination=True)


def attribute_calls(calls, node, attributes):
    for attribute in attributes:
        answers = {}
        for flag in ATTRIBUTE_QUERIES:
            answers[flag] = record(
                calls, "attributeQuery", attribute, node=node, **{flag: True}
            )
        for exists, flag in LIMITS:
            if answers[exists]:
                record(calls, "attributeQuery", attribute, node=node, **{flag: True})
        plug = node + "." + attribute
        for flags in PLUG_QUERIES:
            record(calls, "getAttr", plug, **flags)
        if answers["attributeType"] == "enum":
            record(calls, "getAttr", plug, asString=True)
        if answers["multi"]:
            for index in cmds.getAttr(plug, multiIndices=True) or []:
                record(calls, "getAttr", "%s[%d]" % (plug, index))
                record(calls, "getAttr", "%s[%d]" % (plug, index), type=True)


def reference_calls(calls):
    for reference in cmds.ls(type="reference") or []:
        if reference == "sharedReferenceNode":
            continue
        if reference.endswith("_UNKNOWN_REF_NODE_"):
            continue
        for flags in REFERENCE_QUERIES:
            record(calls, "referenceQuery", reference, **flags)
        path = cmds.referenceQuery(reference, filename=True)
        record(calls, "file", path, query=True, namespace=True)
        record(calls, "file", path, query=True, referenceNode=True)
        record(calls, "file", path, query=True, deferReference=True)


def error_calls(calls, node):
    """What Maya answers for a node or an attribute the scene lacks."""
    record(calls, "ls", MISSING)
    record(calls, "objExists", MISSING)
    record(calls, "objExists", MISSING + ".tx")
    record(calls, "objExists", node + ".noSuchAttribute")
    record(calls, "ls", MISSING, "persp")
    record(calls, "ls", type="noSuchType")
    record(calls, "listConnections", node + ".noSuchAttribute")
    record(calls, "connectionInfo", node + ".noSuchAttribute", isSource=True)
    record(calls, "nodeType", MISSING)
    record(calls, "listRelatives", MISSING)
    record(calls, "listConnections", MISSING)
    record(calls, "listAttr", MISSING)
    record(calls, "getAttr", MISSING + ".tx")
    record(calls, "getAttr", node + ".noSuchAttribute")
    record(calls, "attributeQuery", "noSuchAttribute", node=node, exists=True)
    record(calls, "attributeQuery", "noSuchAttribute", node=node, longName=True)
    record(calls, "referenceQuery", MISSING, filename=True)
    record(calls, "referenceQuery", node, isNodeReferenced=True)
    record(calls, "isConnected", node + ".message", node + ".message")
    record(calls, "lockNode", MISSING, query=True, lock=True)


def new_scene():
    """A new scene with the plugins Maya started with. A plugin an earlier
    file loaded would add its default nodes to every file opened after it."""
    cmds.file(new=True, force=True)
    for plugin in cmds.pluginInfo(query=True, listPlugins=True) or []:
        if plugin not in STARTUP_PLUGINS:
            cmds.unloadPlugin(plugin, force=True)


def dump(path):
    """The calls and answers of one scene file."""
    folder = os.path.dirname(os.path.abspath(path)).replace("\\", "/")
    os.environ["PY_MAYA_SAMPLES"] = folder
    new_scene()
    cmds.file(path, open=True, force=True, loadReferenceDepth="none")
    nodes = cmds.ls(long=True) or []
    dag = set(cmds.ls(dagObjects=True, long=True) or [])
    # The plug of a member of a set holds nothing until Maya has read the
    # member, which the calls would do or not by their order
    for node in sorted(dag):
        if cmds.attributeQuery("instObjGroups", node=node, exists=True):
            cmds.getAttr(node + ".instObjGroups")
    name = os.path.basename(path)
    # The nodes of a new scene answer the same in every scene, `units` asks them
    asked = [n for n in nodes if n not in NEW_SCENE or name.startswith("units.")]
    detailed = name.startswith(("units.", "flags.", "queries."))
    calls = []
    scene_calls(calls)
    type_calls(calls, asked)
    name_calls(calls, asked)
    seen_types = set()
    for node in asked:
        node_calls(calls, node, node in dag)
        attributes = cmds.listAttr(node, userDefined=True) or []
        node_type = cmds.nodeType(node)
        if detailed and node not in NEW_SCENE and node_type not in seen_types:
            seen_types.add(node_type)
            record(calls, "listAttr", node)
            attributes = (cmds.listAttr(node, keyable=True) or []) + attributes
        attribute_calls(calls, node, attributes)
    connection_calls(calls, asked)
    reference_calls(calls)
    error_calls(calls, "persp")
    text = json.dumps(calls, sort_keys=True, default=repr)
    text = text.replace(folder, "$PY_MAYA_SAMPLES")
    if "/Users/" in text:
        raise RuntimeError("a home folder in the answers of " + path)
    return json.loads(text)


def write(scene, answers):
    """One line per call, the calls the formats answer differently by format."""
    formats = sorted(answers)
    lines = []
    for index, call in enumerate(answers[formats[0]]):
        by_format = {}
        for extension in formats:
            if index >= len(answers[extension]):
                raise RuntimeError("fewer calls in the " + extension + " of " + scene)
            by_format[extension] = other = answers[extension][index]
            if other["command"] != call["command"] or other["args"] != call["args"]:
                found = json.dumps([call, other], sort_keys=True)[:600]
                raise RuntimeError("the formats of " + scene + " differ, " + found)
        if any(other != call for other in by_format.values()):
            call = {"formats": by_format}
        lines.append(json.dumps(call, sort_keys=True))
    text = "[\n" + ",\n".join(lines) + "\n]\n"
    # ASCII JSON in binary mode: the same bytes from Python 2.7 (Maya 2018) and 3
    with io.open(scene + ".commands.json", "wb") as f:
        f.write(text.encode("ascii"))
    print("wrote", scene + ".commands.json", len(lines), "calls")


STARTUP_PLUGINS = set(cmds.pluginInfo(query=True, listPlugins=True) or [])
cmds.file(new=True, force=True)
NEW_SCENE = set(cmds.ls(long=True) or [])
scenes = {}
for pattern in sys.argv[1:]:
    for path in glob.glob(pattern):
        scenes.setdefault(os.path.splitext(path)[0], []).append(path)
for scene in sorted(scenes):
    answers = {}
    for path in sorted(scenes[scene]):
        answers[os.path.splitext(path)[1][1:]] = dump(path)
    write(scene, answers)
maya.standalone.uninitialize()
