# -*- coding: utf-8 -*-
"""Export the flags of Maya commands as JSON, from the text of `help`.

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" scripts/mayapy/dump_command_flags.py build/schema

Writes `maya<version>_commands.json`, which `scripts/gen_command_flags.py`
reads. Runs under Python 2.7 (Maya 2018).
"""

from __future__ import print_function, unicode_literals

import io
import json
import os
import re
import sys

import maya.standalone

maya.standalone.initialize(name="python")
import maya.cmds as cmds  # noqa: E402

COMMANDS = [
    "about",
    "addAttr",
    "aimConstraint",
    "aliasAttr",
    "allNodeTypes",
    "ambientLight",
    "animLayer",
    "arclen",
    "attachCurve",
    "attributeQuery",
    "autoKeyframe",
    "bakePartialHistory",
    "bakeResults",
    "blendShape",
    "cacheFile",
    "cacheFileCombine",
    "camera",
    "circle",
    "clearCache",
    "closeCurve",
    "cluster",
    "colorManagementFileRules",
    "colorManagementPrefs",
    "connectAttr",
    "connectDynamic",
    "connectionInfo",
    "container",
    "convertUnit",
    "copyAttr",
    "copyDeformerWeights",
    "copyKey",
    "copySkinWeights",
    "createDisplayLayer",
    "createNode",
    "createRenderLayer",
    "currentTime",
    "currentUnit",
    "curve",
    "cutKey",
    "cycleCheck",
    "cylinder",
    "dagPose",
    "deformer",
    "deformerWeights",
    "delete",
    "deleteAttr",
    "deltaMush",
    "dgdirty",
    "dgeval",
    "directionalLight",
    "disconnectAttr",
    "displayPref",
    "displaySmoothness",
    "duplicate",
    "duplicateCurve",
    "editDisplayLayerMembers",
    "editRenderLayerGlobals",
    "editRenderLayerMembers",
    "error",
    "evalDeferred",
    "evaluationManager",
    "exactWorldBoundingBox",
    "expression",
    "file",
    "fileInfo",
    "filePathEditor",
    "filterCurve",
    "filterExpand",
    "findKeyframe",
    "fitBspline",
    "flushUndo",
    "geometryConstraint",
    "getAttr",
    "gravity",
    "group",
    "help",
    "hide",
    "hilite",
    "hyperShade",
    "ikHandle",
    "imagePlane",
    "instance",
    "internalVar",
    "isConnected",
    "joint",
    "jointDisplayScale",
    "keyframe",
    "keyTangent",
    "lattice",
    "listAnimatable",
    "listAttr",
    "listCameras",
    "listConnections",
    "listHistory",
    "listRelatives",
    "listSets",
    "loadPlugin",
    "lockNode",
    "loft",
    "ls",
    "makeIdentity",
    "makePaintable",
    "matchTransform",
    "move",
    "mute",
    "namespace",
    "namespaceInfo",
    "nodeType",
    "nonLinear",
    "normalConstraint",
    "nurbsPlane",
    "nurbsToPolygonsPref",
    "objectCenter",
    "objectType",
    "objExists",
    "optionVar",
    "orientConstraint",
    "parent",
    "parentConstraint",
    "pasteKey",
    "percent",
    "pickWalk",
    "playbackOptions",
    "pluginInfo",
    "pointConstraint",
    "pointLight",
    "pointOnPolyConstraint",
    "pointOnSurface",
    "pointPosition",
    "poleVectorConstraint",
    "polyAutoProjection",
    "polyChipOff",
    "polyCircularize",
    "polyColorPerVertex",
    "polyColorSet",
    "polyCompare",
    "polyCone",
    "polyCopyUV",
    "polyCreateFacet",
    "polyCube",
    "polyCylinder",
    "polyDelFacet",
    "polyEditUV",
    "polyEvaluate",
    "polyExtrudeEdge",
    "polyExtrudeFacet",
    "polyForceUV",
    "polyHole",
    "polyInfo",
    "polyListComponentConversion",
    "polyMergeUV",
    "polyMergeVertex",
    "polyMoveEdge",
    "polyMoveVertex",
    "polyNormal",
    "polyNormalPerVertex",
    "polyOptions",
    "polyPlanarProjection",
    "polyPlane",
    "polyPoke",
    "polyProjection",
    "polySelect",
    "polySelectConstraint",
    "polySelectSp",
    "polySeparate",
    "polySmooth",
    "polySoftEdge",
    "polySphere",
    "polySplitEdge",
    "polySplitVertex",
    "polyToCurve",
    "polyTransfer",
    "polyTriangulate",
    "polyUnite",
    "polyUniteSkinned",
    "polyUVOverlap",
    "polyUVSet",
    "rebuildCurve",
    "rebuildSurface",
    "redo",
    "reference",
    "referenceEdit",
    "referenceQuery",
    "refresh",
    "removeMultiInstance",
    "rename",
    "renameAttr",
    "reorder",
    "reorderDeformers",
    "reverseCurve",
    "reverseSurface",
    "revolve",
    "rigidBody",
    "rotate",
    "scale",
    "scaleConstraint",
    "scaleKey",
    "scriptNode",
    "sculptTarget",
    "select",
    "selectKey",
    "selectMode",
    "selectPref",
    "sequenceManager",
    "setAttr",
    "setDrivenKeyframe",
    "setInfinity",
    "setKeyframe",
    "sets",
    "shadingNode",
    "shot",
    "showHidden",
    "skinCluster",
    "skinPercent",
    "snapKey",
    "softMod",
    "sound",
    "spaceLocator",
    "spotLight",
    "tangentConstraint",
    "tension",
    "textureDeformer",
    "timeEditor",
    "toggle",
    "transferAttributes",
    "transformLimits",
    "undo",
    "undoInfo",
    "ungroup",
    "unknownNode",
    "unknownPlugin",
    "unloadPlugin",
    "upAxis",
    "uvLink",
    "warning",
    "wire",
    "workspace",
    "xform",
]
# Commands with no quick help: the flags their documentation lists, each with
# a value to call it with, kept when Maya takes both its names
UNDOCUMENTED = {
    "shadingNode": [
        ("al", "asLight", True),
        ("app", "asPostProcess", True),
        ("ar", "asRendering", True),
        ("as", "asShader", True),
        ("at", "asTexture", True),
        ("au", "asUtility", True),
        ("icm", "isColorManaged", True),
        ("n", "name", "probe"),
        ("p", "parent", "persp"),
        ("s", "shared", True),
        ("ss", "skipSelect", True),
    ]
}
# `  -typ -type  String (multi-use)`, the argument types and notes are optional.
# A flag whose short and long names are the same has one (`  -add`)
FLAG = re.compile(r"^\s*-(\w+)(?:\s+-(\w+))?\s*(.*)$")


def takes(command, flag, value):
    """Whether Maya knows the flag of the command, whatever the call gives."""
    cmds.file(new=True, force=True)
    try:
        getattr(cmds, command)("lambert", **{flag: value})
    except (TypeError, RuntimeError, ValueError) as error:
        return "Invalid flag" not in ("%s" % error)
    return True


def flags(command):
    """Short name, long name, argument types, whether a flag can repeat and
    whether it takes its argument with `query`."""
    if command in UNDOCUMENTED:
        found = []
        for short, long_name, value in UNDOCUMENTED[command]:
            if takes(command, short, value) and takes(command, long_name, value):
                arguments = ["String"] if isinstance(value, ("".__class__, str)) else []
                found.append([short, long_name, arguments, False, False])
        return found
    found = []
    for line in cmds.help(command).splitlines():
        match = FLAG.match(line)
        if match is None:
            continue
        short, long_name, rest = match.groups()
        long_name = long_name or short
        multi = "(multi-use)" in rest
        asked = "(Query Arg" in rest
        arguments = re.sub(r"\(.*?\)", "", rest).split()
        found.append([short, long_name, arguments, multi, asked])
    return found


version = cmds.about(version=True)
data = {"maya": version, "commands": {c: flags(c) for c in COMMANDS}}
path = os.path.join(sys.argv[1], "maya" + version + "_commands.json")
with io.open(path, "wb") as f:
    f.write(json.dumps(data, indent=1, sort_keys=True).encode("ascii"))
print("wrote", path)
maya.standalone.uninitialize()
