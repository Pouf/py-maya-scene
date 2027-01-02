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
    {"editStrings": True, "editCommand": "setAttr"},
    {"editStrings": True, "editCommand": "connectAttr"},
    {"editStrings": True, "editCommand": "parent"},
    {"editStrings": True, "editCommand": "addAttr"},
    {"editNodes": True, "editCommand": "setAttr"},
    {"editAttrs": True, "editCommand": "connectAttr"},
    {"editStrings": True, "failedEdits": True},
    {"editStrings": True, "successfulEdits": True},
    {"editStrings": True, "failedEdits": True, "successfulEdits": True},
    {"editNodes": True, "dagPath": True},
    {"nodes": True, "dagPath": True},
    {"referenceNode": True, "topReference": True},
]
# `xform -query` flags asked of each transform, in object and world space
XFORMS = [
    {"matrix": True},
    {"translation": True},
    {"rotation": True},
    {"scale": True},
    {"shear": True},
    {"rotatePivot": True},
    {"scalePivot": True},
    {"rotateOrder": True},
    {"boundingBox": True},
]
MATRICES = [
    "matrix",
    "inverseMatrix",
    "worldMatrix[0]",
    "worldInverseMatrix[0]",
    "parentMatrix[0]",
    "parentInverseMatrix[0]",
    "xformMatrix",
]
# `listAttr` flags asked once per node type of the detailed scenes
ATTRIBUTE_FILTERS = [
    {"multi": True},
    {"shortNames": True},
    {"unlocked": True},
    {"scalar": True},
    {"settable": True},
    {"hasData": True},
    {"string": "t*"},
    {"string": ["t*", "*X"], "keyable": True},
    {"userDefined": True, "shortNames": True},
    {"multi": True, "keyable": True},
]
# `addAttr -query` flags asked of each attribute the file added
ADDED_QUERIES = [
    "exists",
    "longName",
    "shortName",
    "niceName",
    "attributeType",
    "dataType",
    "defaultValue",
    "minValue",
    "maxValue",
    "softMinValue",
    "softMaxValue",
    "hasMinValue",
    "hasMaxValue",
    "hasSoftMinValue",
    "hasSoftMaxValue",
    "enumName",
    "keyable",
    "hidden",
    "storable",
    "readable",
    "writable",
    "usedAsColor",
    "usedAsFilename",
    "numberOfChildren",
    "parent",
    "multi",
    "indexMatters",
    "cachedInternally",
    "internalSet",
    "disconnectBehaviour",
    "category",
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
    record(calls, "namespaceInfo", currentNamespace=True)
    record(calls, "namespaceInfo", currentNamespace=True, absoluteName=True)
    record(calls, "namespaceInfo", absoluteName=True)
    record(
        calls, "namespaceInfo", listOnlyNamespaces=True, recurse=True, absoluteName=True
    )
    record(calls, "currentTime", query=True)
    record(calls, "ls", selection=True)
    record(calls, "ls", references=True)
    record(calls, "ls", shortNames=True)
    record(calls, "ls", dagObjects=True, shortNames=True)
    for pattern in LS_PATTERNS:
        record(calls, "ls", pattern, recursive=True)
    for objects in cmds.ls(type="objectSet") or []:
        found = record(calls, "sets", objects, query=True)
        if found:
            # The formats may order the members their own way
            found = sorted(found)
            record(calls, "ls", found)
            record(calls, "ls", found, flatten=True)
            record(calls, "ls", found, objectsOnly=True)
            record(calls, "ls", found, flatten=True, long=True)


def type_calls(calls, nodes):
    """`ls` by every type the nodes have or inherit, and each type's chain."""
    own = {}
    for node in nodes:
        own.setdefault(cmds.nodeType(node), node)
    inherited = set()
    for node_type in sorted(own):
        chain = record(calls, "nodeType", own[node_type], inherited=True)
        inherited.update(chain or [])
        record(calls, "objectType", own[node_type])
        record(calls, "objectType", own[node_type], isType=node_type)
        record(calls, "objectType", own[node_type], isType="transform")
        record(calls, "objectType", own[node_type], isAType="dagNode")
        record(calls, "objectType", own[node_type], isAType="transform")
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
    for bare in sorted({name.split(":")[-1] for name in names}):
        record(calls, "ls", bare, recursive=True)


# `listHistory` flags, measured on the nodes that have connections
HISTORY = [
    {},
    {"breadthFirst": True},
    {"pruneDagObjects": True},
    {"future": True},
    {"allFuture": True},
    {"levels": 1},
    {"allConnections": True},
    {"leaf": False},
    {"interestLevel": 1},
    {"groupLevels": True},
    {"groupLevels": True, "future": True},
    {"allConnections": True, "levels": 2},
    {"allConnections": True, "future": True},
    {"future": True, "levels": 2},
]


def node_calls(calls, node, dag):
    record(calls, "nodeType", node)
    record(calls, "lockNode", node, query=True, lock=True)
    record(calls, "ls", node, objectsOnly=True)
    # Maya draws the UUID of a node the file does not store each session
    if (cmds.ls(node, uuid=True) or [None])[0] in STORED_UUIDS:
        uuid = record(calls, "ls", node, uuid=True)
        record(calls, "ls", uuid)
        record(calls, "ls", uuid, long=True)
    if cmds.objectType(node, isAType="animCurve"):
        curve_calls(calls, node)
    rig_calls(calls, node)
    if dag:
        transform_calls(calls, node)
        for flags in RELATIVES:
            record(calls, "listRelatives", node, **flags)
        record(calls, "listRelatives", node, type="transform", fullPath=True)
        record(calls, "ls", node, dagObjects=True)
        record(calls, "ls", node, dagObjects=True, long=True)
        record(calls, "ls", node, dagObjects=True, shapes=True)
    connected = record(calls, "listConnections", node)
    if connected or dag:
        for flags in HISTORY:
            record(calls, "listHistory", node, **flags)
    if connected:
        for flags in CONNECTIONS:
            record(calls, "listConnections", node, **flags)
        record(calls, "listConnections", node, shapes=True)
        record(calls, "listConnections", node, type="transform")
        record(calls, "listConnections", node, skipConversionNodes=True)
        record(
            calls,
            "listConnections",
            node,
            connections=True,
            plugs=True,
            skipConversionNodes=True,
        )
    if dag and cmds.attributeQuery("translate", node=node, exists=True):
        # The connections of a compound, with those of its children or not
        for flags in ({"connections": True, "plugs": True}, {"source": False}):
            record(calls, "listConnections", node + ".translate", **flags)
        record(calls, "connectionInfo", node + ".translate", isDestination=True)
        record(calls, "connectionInfo", node + ".translate", isSource=True)
        record(calls, "objExists", node + ".translate")
        record(calls, "objExists", node + ".tx")
        record(calls, "ls", node + ".translate")
        record(calls, "ls", node + ".tx", objectsOnly=True)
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


# What `keyTangent -query` tells of each key
KEY_TANGENTS = [
    "inTangentType",
    "outTangentType",
    "ix",
    "iy",
    "ox",
    "oy",
    "inAngle",
    "outAngle",
    "inWeight",
    "outWeight",
    "lock",
    "weightLock",
    "weightedTangents",
]
KEYFRAMES = [
    "timeChange",
    "floatChange",
    "valueChange",
    "keyframeCount",
    "indexValue",
    "breakdown",
]


CONSTRAINTS = [
    "parentConstraint",
    "pointConstraint",
    "orientConstraint",
    "aimConstraint",
    "scaleConstraint",
]
CAMERA = [
    "aspectRatio",
    "horizontalFilmAperture",
    "verticalFilmAperture",
    "horizontalFieldOfView",
    "verticalFieldOfView",
    "orthographic",
    "nearClipPlane",
    "farClipPlane",
    "centerOfInterest",
    "focalLength",
    "lensSqueezeRatio",
    "orthographicWidth",
]
TRANSFORM_LIMITS = [
    "translationX",
    "enableTranslationX",
    "rotationY",
    "enableRotationY",
    "scaleZ",
    "enableScaleZ",
]


def rig_calls(calls, node):
    """What scripts ask of skin clusters, constraints, IK handles, joints,
    cameras, blend shapes and transform limits."""
    kind = cmds.nodeType(node)
    if kind == "skinCluster":
        for flag in (
            "influence",
            "weightedInfluence",
            "geometry",
            "maximumInfluences",
            "normalizeWeights",
            "dropoffRate",
            "skinMethod",
        ):
            record(calls, "skinCluster", node, query=True, **{flag: True})
        shapes = cmds.skinCluster(node, query=True, geometry=True) or []
        for shape in shapes:
            record(calls, "skinCluster", shape, query=True, influence=True)
            for vertex in (0, 1, 5):
                component = "%s.vtx[%d]" % (shape, vertex)
                record(calls, "skinPercent", node, component, query=True, value=True)
                record(
                    calls, "skinPercent", node, component, query=True, transform=None
                )
                for joint in cmds.skinCluster(node, query=True, influence=True) or []:
                    record(
                        calls,
                        "skinPercent",
                        node,
                        component,
                        query=True,
                        transform=joint,
                    )
    if kind in CONSTRAINTS:
        for flag in ("targetList", "weightAliasList", "maintainOffset"):
            record(calls, kind, node, query=True, **{flag: True})
    if kind == "ikHandle":
        for flag in ("startJoint", "endEffector", "solver", "jointList", "sticky"):
            record(calls, "ikHandle", node, query=True, **{flag: True})
    if kind == "joint":
        for flag in (
            "position",
            "orientation",
            "radius",
            "absolute",
            "relative",
            "scaleCompensate",
        ):
            record(calls, "joint", node, query=True, **{flag: True})
    if kind == "camera":
        for flag in CAMERA:
            record(calls, "camera", node, query=True, **{flag: True})
    if kind == "blendShape":
        for flag in ("target", "weight", "weightCount", "envelope"):
            record(calls, "blendShape", node, query=True, **{flag: True})
    if kind == "transform":
        for flag in TRANSFORM_LIMITS:
            record(calls, "transformLimits", node, query=True, **{flag: True})


def curve_calls(calls, node):
    """The keys and tangents of an animation curve, and its value at times
    around and between its keys."""
    for flag in KEY_TANGENTS:
        record(calls, "keyTangent", node, query=True, **{flag: True})
    for flag in KEYFRAMES:
        record(calls, "keyframe", node, query=True, **{flag: True})
    for which in ("first", "last", "next", "previous"):
        record(calls, "findKeyframe", node, which=which)
    # animCurveU* curves take a number for input, animCurveT* a time
    unitless = cmds.nodeType(node)[len("animCurve")] == "U"
    change = "floatChange" if unitless else "timeChange"
    inputs = cmds.keyframe(node, query=True, **{change: True}) or []
    if not inputs:
        return
    first, last = inputs[0], inputs[-1]
    span = (last - first) or 1.0
    times = set(inputs)
    for step in range(41):
        times.add(round(first - 1.5 * span + step * span * 4.0 / 40, 4))
    for value in inputs:
        times.add(value - 0.5)
        times.add(value + 0.25)
    for value in sorted(times):
        if unitless:
            record(calls, "keyframe", node, query=True, eval=True, float=(value, value))
        else:
            record(calls, "getAttr", node + ".output", time=value)
            record(calls, "keyframe", node, query=True, eval=True, time=(value, value))
    driven = cmds.listConnections(node + ".output", plugs=True, source=False) or []
    for plug in driven[:1]:
        for value in inputs:
            if not unitless:
                record(calls, "getAttr", plug, time=value + 0.5)


def transform_calls(calls, node):
    """Where the node is, in its parent and in the world."""
    if cmds.objectType(node, isAType="transform"):
        for flags in XFORMS:
            record(calls, "xform", node, query=True, **flags)
            record(calls, "xform", node, query=True, worldSpace=True, **flags)
        for plug in MATRICES:
            record(calls, "getAttr", node + "." + plug)
    if cmds.objectType(node, isAType="shape") or cmds.listRelatives(node, shapes=True):
        record(calls, "exactWorldBoundingBox", node)
        record(calls, "exactWorldBoundingBox", node, calculateExactly=True)
        record(calls, "exactWorldBoundingBox", node, ignoreInvisible=True)
    if cmds.objectType(node, isAType="transform"):
        record(calls, "xform", node, query=True, boundingBox=True)
        record(calls, "xform", node, query=True, worldSpace=True, boundingBox=True)
    geometry_calls(calls, node)


# The first and last points of each kind of shape, by component name
POINTS = {
    "mesh": ("vtx[0]", "vtx[%d]", "vertex"),
    "nurbsCurve": ("cv[0]", "cv[%d]", None),
    "nurbsSurface": ("cv[0][0]", "cv[1][1]", None),
    "lattice": ("pt[0][0][0]", "pt[1][1][1]", None),
}
POLY_EVALUATE = [
    "vertex",
    "edge",
    "face",
    "uvcoord",
    "triangle",
    "shell",
    "boundingBox",
    "boundingBox2d",
    "area",
    "worldArea",
    "uvShell",
]
CONVERSIONS_ASKED = [
    ("f[0]", {"toVertex": True}),
    ("f[0]", {"toEdge": True}),
    ("f[0]", {"toUV": True}),
    ("f[0]", {"toVertexFace": True}),
    ("vtx[0]", {"toFace": True}),
    ("vtx[0]", {"toEdge": True}),
    ("e[0]", {"toVertex": True}),
    ("e[0]", {"toFace": True}),
    ("f[0:1]", {"toEdge": True, "internal": True}),
    ("f[0:1]", {"toEdge": True, "border": True}),
    ("f[0:1]", {"toVertex": True, "internal": True}),
    ("vtx[0:1]", {"toEdge": True, "internal": True}),
    ("map[0]", {"toVertex": True}),
]


def geometry_calls(calls, node):
    """The points and topology of a shape."""
    node_type = cmds.nodeType(node)
    if node_type not in POINTS:
        return
    first, last, count_flag = POINTS[node_type]
    if count_flag:
        count = cmds.polyEvaluate(node, vertex=True)
        last = last % max(int(count) - 1, 0) if isinstance(count, int) else first
    elif "%d" in last:
        spans = cmds.getAttr(node + ".spans") + cmds.getAttr(node + ".degree") - 1
        last = last % spans
    for component in (first, last):
        for flags in ({}, {"world": True}, {"local": True}):
            record(calls, "pointPosition", node + "." + component, **flags)
    if node_type != "mesh":
        return
    for flag in POLY_EVALUATE:
        record(calls, "polyEvaluate", node, **{flag: True})
    record(calls, "polyEvaluate", node + ".f[0]", boundingBoxComponent2d=True)
    record(calls, "polyEvaluate", node + ".f[0:1]", faceComponent=True)
    record(calls, "polyEvaluate", node + ".vtx[0:2]", vertexComponent=True)
    for component, flags in CONVERSIONS_ASKED:
        record(calls, "polyListComponentConversion", node + "." + component, **flags)
    record(calls, "polyColorSet", node, query=True, allColorSets=True)
    record(calls, "polyColorSet", node, query=True, currentColorSet=True)
    record(
        calls,
        "polyColorSet",
        node,
        query=True,
        currentColorSet=True,
        representation=True,
    )
    record(calls, "polyUVSet", node, query=True, allUVSets=True)
    record(calls, "polyUVSet", node, query=True, currentUVSet=True)
    record(calls, "polyUVSet", node, query=True, allUVSetsIndices=True)
    record(calls, "polyEvaluate", node, uvcoord=True, uvSetName="map1")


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


def attribute_calls(calls, node, attributes, added):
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
        if attribute in added:
            for flag in ADDED_QUERIES:
                record(calls, "addAttr", plug, query=True, **{flag: True})
        if answers["multi"]:
            record(calls, "getAttr", plug, multiIndices=True)
            record(calls, "getAttr", plug, size=True)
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
    record(calls, "objectType", MISSING)
    record(calls, "objectType", node, isType="noSuchType")
    record(calls, "ls", MISSING, uuid=True)
    record(calls, "ls", "00000000-0000-0000-0000-000000000000")
    record(calls, "addAttr", node + ".translateX", query=True, minValue=True)
    record(calls, "addAttr", node + ".noSuchAttribute", query=True, exists=True)
    record(calls, "getAttr", node + ".translate", multiIndices=True)
    record(calls, "getAttr", node + ".translate", size=True)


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
    # The UUIDs both files of the scene store, from their `dump_scene.py` JSON
    STORED_UUIDS.clear()
    for extension in (".ma", ".mb"):
        with io.open(os.path.splitext(path)[0] + extension + ".json") as handle:
            found = {node["uuid"] for node in json.load(handle)["nodes"]}
        if extension == ".ma":
            STORED_UUIDS.update(found)
        else:
            STORED_UUIDS.intersection_update(found)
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
        added = set(attributes)
        if detailed and node not in NEW_SCENE and node_type not in seen_types:
            seen_types.add(node_type)
            record(calls, "listAttr", node)
            for flags in ATTRIBUTE_FILTERS:
                record(calls, "listAttr", node, **flags)
            attributes = (cmds.listAttr(node, keyable=True) or []) + attributes
        attribute_calls(calls, node, attributes, added)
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
STORED_UUIDS = set()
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
