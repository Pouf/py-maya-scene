# -*- coding: utf-8 -*-
"""Record which attributes affect which on common node types, for
`listHistory` (`<out>/maya<version>_affects.json`).

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" scripts/mayapy/dump_affects.py build/schema

One entry per node type: each attribute, by short name, with the short names
of the attributes that affect it, which `cmds.affects` gives. Types are the common ones of rigs and shading
networks, `listHistory` keeps to connections of no message for the others.
Runs under Python 2.7 (Maya 2018).
"""

from __future__ import print_function

import io
import json
import os
import sys

import maya.standalone

maya.standalone.initialize(name="python")
import maya.cmds as cmds  # noqa: E402

TYPES = [
    "transform",
    "animLayer",
    "animBlendNodeAdditiveDL",
    "animBlendNodeAdditiveDA",
    "animBlendNodeAdditive",
    "animBlendNodeAdditiveRotation",
    "animBlendNodeAdditiveScale",
    "animBlendNodeBoolean",
    "animBlendNodeEnum",
    "joint",
    "mesh",
    "nurbsCurve",
    "nurbsSurface",
    "lattice",
    "baseLattice",
    "locator",
    "skinCluster",
    "blendShape",
    "tweak",
    "groupParts",
    "groupId",
    "cluster",
    "ffd",
    "deltaMush",
    "softMod",
    "wire",
    "nonLinear",
    "ikHandle",
    "ikEffector",
    "ikRPsolver",
    "ikSCsolver",
    "parentConstraint",
    "pointConstraint",
    "orientConstraint",
    "aimConstraint",
    "scaleConstraint",
    "poleVectorConstraint",
    "animCurveTL",
    "animCurveTA",
    "animCurveTU",
    "animCurveUL",
    "animCurveUA",
    "animCurveUU",
    "multiplyDivide",
    "plusMinusAverage",
    "condition",
    "blendColors",
    "blendTwoAttr",
    "reverse",
    "clamp",
    "setRange",
    "remapValue",
    "unitConversion",
    "decomposeMatrix",
    "composeMatrix",
    "multMatrix",
    "inverseMatrix",
    "pairBlend",
    "choice",
    "multDoubleLinear",
    "addDoubleLinear",
    "distanceBetween",
    "vectorProduct",
    "closestPointOnMesh",
    "pointOnCurveInfo",
    "curveInfo",
    "follicle",
    "polyCube",
    "polySphere",
    "polyCylinder",
    "polyPlane",
    "makeNurbCircle",
    "transformGeometry",
    "shadingEngine",
    "materialInfo",
    "lambert",
    "blinn",
    "file",
    "place2dTexture",
    "bindPose",
    "dagPose",
    "objectSet",
    "camera",
    "displayLayer",
    "displayLayerManager",
]

found = {}
for node_type in TYPES:
    try:
        attributes = cmds.attributeInfo(allAttributes=True, type=node_type) or []
    except RuntimeError:
        continue
    affects = {}
    for attribute in attributes:
        try:
            short = cmds.attributeQuery(attribute, type=node_type, shortName=True)
            targets = cmds.affects(attribute, type=node_type) or []
        except RuntimeError:
            continue
        names = []
        for target in targets:
            try:
                names.append(
                    cmds.attributeQuery(target, type=node_type, shortName=True)
                )
            except RuntimeError:
                names.append(target)
        if names:
            affects[short] = sorted(set(names))
    found[node_type] = affects

out = sys.argv[1]
version = cmds.about(version=True)[:4]
path = os.path.join(out, "maya%s_affects.json" % version)
with io.open(path, "wb") as handle:
    handle.write(json.dumps(found, sort_keys=True, indent=0).encode("ascii"))
print("wrote", path, len(found), "types")
maya.standalone.uninitialize()
